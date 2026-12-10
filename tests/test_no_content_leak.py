"""WO 5.4: cross-cutting content-leak tests (invariant 1: no prompt or completion text in logs, records or exports
by default).

Unique canary strings are placed in request and response *content* (prompts, system and instruction text,
assistant reasoning, tool-call arguments, tool results and completions) and sent through every request path the
work order names: Chat Completions, Responses and Messages (each also streamed), tools (a model's tool call and the
follow-up turn with its arguments and result), an image with a text part, the local_first_burst path to the
fixture cloud, and PII redaction. The fixture backends answer with canary completions, so completion text flows
through the gateway too. Identifiers (tool names, call ids, tool definitions, session ids, the ``user`` field) are
fixed ordinary values: they are structure, not the content this invariant covers. Then every
sink is swept for every canary:

* every byte of every file in the gateway's temporary directory, the SQLite database with its WAL and shared-memory
  files included, while the gateway runs and again after it stops;
* all log records at DEBUG level from every logger, and everything written to stdout and stderr;
* every ``GET /admin/*`` response (every request id for the routes that take one) and the admin explain endpoints;
* audit exports in both formats, through the admin endpoint and the CLI's direct store read.

Fixture backends on loopback and synthetic keys only: no real provider, credential, configuration or network.
Each test name contains ``no_content_leak``."""

from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path

import httpx
import pytest
from conftest import build_gateway, make_models
from starlette.routing import Route

# The WO 4.5 redaction fixtures: a capturing fake cloud and a fake local host on loopback, a synthetic credential,
# and PII canaries. Only fixtures, helpers and constants are imported, never a test.
from test_burst_pii import CANARIES as PII_CANARIES
from test_burst_pii import (  # noqa: F401
    CLOUD,
    EMAIL,
    IBAN,
    PHONE,
    PNG,
    T0,
    Captured,
    _synthetic_cloud_credential,
    cloud,
    local,
)

from modelsaar import audit_export as ax
from modelsaar import cli
from modelsaar.audit_verify import verify
from modelsaar.config import (
    AliasConfig,
    BackendConfig,
    BurstConfig,
    BurstCredential,
    BurstPrice,
    BurstProvider,
    Capabilities,
    Config,
    DeclaredModel,
    DeploymentOverride,
    HostedToolsConfig,
    HttpTool,
    ResourcePool,
    SecurityConfig,
)
from modelsaar.doctor import run_doctor_sync
from modelsaar.testing.fakebackend import FakeBackend

RUN = uuid.uuid4().hex[:10]


def canary(name: str) -> str:
    return f"LEAK-{name}-{RUN}"


# --------------------------------------------------------------------------- #
# The sweep
# --------------------------------------------------------------------------- #
def _files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def admin_responses(g, rids: list[str], explain_body: dict) -> dict[str, bytes]:
    """Every GET /admin/* route the gateway serves (each request id for routes that take one), plus the two admin
    explain endpoints given a canary-bearing body. Only the static console assets ({asset}) are not enumerated."""
    out: dict[str, bytes] = {}
    frm, to = ax.iso(0), ax.iso(4_102_444_800)  # 1970 .. 2100: the whole store
    skipped = []
    for route in g.gw.app.routes:
        if not isinstance(route, Route) or not route.path.startswith("/admin/") or "GET" not in (route.methods or ()):
            continue
        if "{request_id}" in route.path:
            paths = [route.path.replace("{request_id}", rid) for rid in rids]
        elif "{" in route.path:
            skipped.append(route.path)
            continue
        else:
            paths = [route.path]
        for p in paths:
            variants = [{"from": frm, "to": to, "format": f} for f in ("json", "csv")] if p == "/admin/audit/export" else [{"limit": 500} if p == "/admin/decisions" else {}]
            for params in variants:
                r = g.admin.get(p, params=params)
                # 501: hosted tools are off, so their document list is not implemented; its body is still swept.
                assert r.status_code < 500 or (r.status_code == 501 and p == "/admin/hosted-tools/documents"), (p, r.status_code)
                out[f"GET {p} {params}"] = r.content
    assert skipped == ["/admin/ui/{asset}"], skipped
    assert any(k.startswith("GET /admin/audit/export") for k in out) and any(k.startswith("GET /admin/decisions/") for k in out)
    for p in ("/admin/explain", "/admin/console/explain"):
        r = g.admin.post(p, json=explain_body)
        out[f"POST {p}"] = r.content
    return out


def exports(g, tmp_path: Path, monkeypatch) -> dict[str, bytes]:
    """Audit exports read directly from the store by the CLI, both formats, with their manifests; each verifies."""
    monkeypatch.setattr(cli, "_load", lambda args: g.gw.cfg)
    out: dict[str, bytes] = {}
    for fmt in ("json", "csv"):
        path = tmp_path / f"leak-export.{fmt}"
        cli.main(["audit", "export", "--from", "1970-01-01", "--to", "2100-01-01", "--format", fmt, "--out", str(path), "--force"])
        assert verify(path).ok
        out[path.name] = path.read_bytes()
        out[path.name + ".manifest.json"] = ax.manifest_path(path).read_bytes()
    return out


def leaks(sinks: dict[str, bytes], canaries: dict[str, str]) -> list[str]:
    """Every (sink, canary) pair where the canary occurs, as UTF-8 or as a JSON \\u-escaped form."""
    found = []
    for sink, blob in sinks.items():
        for name, value in canaries.items():
            forms = {value.encode(), json.dumps(value).encode()[1:-1], value.encode("utf-16-le")}
            if any(f in blob for f in forms):
                found.append(f"{name} in {sink}")
    return found


def sweep(g, rids: list[str], canaries: dict[str, str], caplog, capfd, tmp_path: Path, monkeypatch) -> dict[str, bytes]:
    explain = {"model": "auto", "messages": [{"role": "user", "content": canaries["admin_explain_prompt"]}]}
    sinks: dict[str, bytes] = {}
    sinks.update({f"disk:{k}": v for k, v in _files(g.tmp).items()})
    sinks.update({f"admin:{k}": v for k, v in admin_responses(g, rids, explain).items()})
    sinks.update({f"export:{k}": v for k, v in exports(g, tmp_path, monkeypatch).items()})
    return sinks


def final_sinks(g, sinks: dict[str, bytes], caplog, capfd) -> dict[str, bytes]:
    """After the gateway stopped: the files again (the WAL checkpointed into the database), and all output."""
    sinks.update({f"disk-after-stop:{k}": v for k, v in _files(g.tmp).items()})
    assert any(r.levelno == logging.DEBUG and r.threadName != "MainThread" for r in caplog.records), "DEBUG records from the gateway's server thread are captured"
    sinks["logs:DEBUG records"] = "\n".join(f"{r.name} {r.levelname} {r.getMessage()} {r.args!r} {r.exc_text or ''}" for r in caplog.records).encode()
    sinks["logs:caplog text"] = caplog.text.encode()
    out, err = capfd.readouterr()
    sinks["stdout"], sinks["stderr"] = out.encode(), err.encode()
    return sinks


def assert_no_leak(sinks: dict[str, bytes], canaries: dict[str, str]) -> None:
    assert any(k.startswith("disk:") and k.endswith(".db") for k in sinks), "the SQLite database is swept"
    assert sum(1 for k in sinks if k.startswith("admin:")) >= 10, "the admin routes are swept"
    found = leaks(sinks, canaries)
    assert found == [], "request content reached a record, log or export:\n" + "\n".join(found)


# --------------------------------------------------------------------------- #
# Local paths: chat, Responses, Messages, streaming, tools, image
# --------------------------------------------------------------------------- #
@pytest.fixture
def backend():
    c = Captured(FakeBackend(make_models()))
    c.fake.start()
    yield c
    c.fake.stop()


def _local_gateway(backend: Captured, **overrides):
    # big:27b is also declared to support reasoning continuation, so a reasoning_content turn is served.
    return build_gateway(f"http://127.0.0.1:{backend.fake.port}", deployments=(
        DeploymentOverride(backend="ollama", model="big:27b", tags=("code",),
                           capabilities=Capabilities(json_schema="supported", parallel_tools="supported", continuation="supported")),
        DeploymentOverride(backend="ollama", model="small:1b", capabilities=Capabilities(json_schema="unsupported")),
    ), **overrides)


def drive_local_paths(g, backend: Captured, c: dict[str, str]) -> list[str]:
    """Send every local path with its canaries; check the canaries really flowed (prompts reached the backend,
    completions reached the client). Returns the request ids."""
    script = backend.fake.script
    rids: list[str] = []

    def keep(r: httpx.Response, *completion: str) -> str:
        assert r.status_code == 200, r.text
        body = r.text
        for name in completion:
            assert c[name] in body, f"{name} did not reach the client: the path was not exercised"
        rids.append(r.headers["x-modelsaar-request-id"])
        return body

    # Chat Completions, with a system message, the user field and both session id forms.
    script.append({"content": c["chat_completion"]})
    keep(g.client.post("/v1/chat/completions", headers={"X-ModelSaar-Session": "session-fixed-1"}, json={
        "model": "auto", "user": "user-fixed-1", "session_id": "session-fixed-1",
        "messages": [{"role": "system", "content": c["chat_system"]}, {"role": "user", "content": c["chat_prompt"]}],
    }), "chat_completion")
    # Chat Completions, streamed.
    script.append({"content": c["stream_completion"]})
    keep(g.client.post("/v1/chat/completions", json={"model": "auto", "stream": True, "messages": [{"role": "user", "content": c["stream_prompt"]}]}),
         "stream_completion")
    # Responses, plain and streamed.
    script.append({"content": c["responses_completion"]})
    keep(g.client.post("/v1/responses", json={"model": "auto", "instructions": c["responses_instructions"],
                                              "input": [{"role": "user", "content": [{"type": "input_text", "text": c["responses_input"]}]}]}),
         "responses_completion")
    script.append({"content": c["responses_stream_completion"]})
    keep(g.client.post("/v1/responses", json={"model": "auto", "stream": True, "input": c["responses_stream_input"]}),
         "responses_stream_completion")
    # Messages, plain and streamed.
    script.append({"content": c["messages_completion"]})
    keep(g.client.post("/v1/messages", json={"model": "auto", "max_tokens": 64, "system": c["messages_system"],
                                             "messages": [{"role": "user", "content": [{"type": "text", "text": c["messages_prompt"]}]}]}),
         "messages_completion")
    script.append({"content": c["messages_stream_completion"]})
    keep(g.client.post("/v1/messages", json={"model": "auto", "max_tokens": 64, "stream": True,
                                             "messages": [{"role": "user", "content": c["messages_stream_prompt"]}]}),
         "messages_stream_completion")
    # Tools: the model calls a client tool (canary arguments), then the follow-up turn carries the call, its
    # result and reasoning text, and the model answers. Tool names, call ids and definitions are fixed, ordinary
    # identifiers (structure, recorded by design); the canaries are only in the content: arguments, result, text.
    tools = [{"type": "function", "function": {"name": "lookup", "description": "Look a term up.", "parameters": {
        "type": "object", "properties": {"q": {"type": "string", "description": "the term"}}}}}]
    call = {"id": "call_lookup_1", "type": "function", "function": {"name": "lookup", "arguments": json.dumps({"q": c["tool_arguments"]})}}
    script.append({"tool_calls": [call]})
    keep(g.client.post("/v1/chat/completions", json={"model": "ollama/big:27b", "tools": tools,
                                                     "messages": [{"role": "user", "content": c["tool_prompt"]}]}), "tool_arguments")
    script.append({"content": c["tool_final_completion"]})
    keep(g.client.post("/v1/chat/completions", json={"model": "ollama/big:27b", "tools": tools, "messages": [
        {"role": "user", "content": c["tool_prompt"]},
        {"role": "assistant", "content": None, "reasoning_content": c["tool_reasoning"], "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "call_lookup_1", "content": c["tool_result"]},
    ]}), "tool_final_completion")
    # An image with a text part.
    script.append({"content": c["image_completion"]})
    keep(g.client.post("/v1/chat/completions", json={"model": "ollama/big:27b", "messages": [{"role": "user", "content": [
        {"type": "text", "text": c["image_text"]}, {"type": "image_url", "image_url": {"url": PNG}}]}]}), "image_completion")
    assert script == [], "every scripted completion was served"
    sent = json.dumps(backend.chat_bodies())
    for name in ("chat_prompt", "chat_system", "stream_prompt", "responses_input", "responses_instructions", "responses_stream_input",
                 "messages_prompt", "messages_system", "messages_stream_prompt", "tool_prompt", "tool_arguments", "tool_reasoning",
                 "tool_result", "image_text"):
        assert c[name] in sent, f"{name} never reached the backend: the path was not exercised"
    return rids


LOCAL_NAMES = (
    "chat_prompt", "chat_system", "chat_completion",
    "stream_prompt", "stream_completion", "responses_instructions", "responses_input", "responses_completion",
    "responses_stream_input", "responses_stream_completion", "messages_system", "messages_prompt", "messages_completion",
    "messages_stream_prompt", "messages_stream_completion", "tool_arguments", "tool_prompt", "tool_reasoning", "tool_result",
    "tool_final_completion",
    "image_text", "image_completion", "admin_explain_prompt",
)


@pytest.mark.parametrize("log_prompts", [False, True], ids=["default", "log_prompts_on"])
def test_no_content_leak_local_paths(backend, caplog, capfd, tmp_path, monkeypatch, log_prompts):
    """All local paths. With ``security.log_prompts: true`` the result is the same: that setting only adds
    arguments and results to the hosted-tools call audit (docs/privacy.md), never to decision records, logs or
    exports."""
    caplog.set_level(logging.DEBUG)
    c = {n: canary(n) for n in LOCAL_NAMES}
    g = _local_gateway(backend, security=SecurityConfig(log_prompts=log_prompts))
    try:
        assert g.gw.cfg.security.log_prompts is log_prompts
        rids = drive_local_paths(g, backend, c)
        assert len(rids) == 9 and all(g.router.store.get_decision(r) for r in rids), "every path left a decision record"
        sinks = sweep(g, rids, c, caplog, capfd, tmp_path, monkeypatch)
    finally:
        g.gw.stop()
    assert_no_leak(final_sinks(g, sinks, caplog, capfd), c)


# --------------------------------------------------------------------------- #
# Burst to the fixture cloud, with redaction
# --------------------------------------------------------------------------- #
def _burst_gateway(local_host: Captured, cloud_host: Captured):
    """The WO 4.5 redaction gateway (tests/test_burst_pii.py), with the fixture cloud also declared to stream, so the
    streamed burst path is covered: the alias names only the cloud member, builtin redaction, synthetic credential."""
    burst = BurstConfig(
        providers=(BurstProvider(name="fixture-cloud", hosts=(f"127.0.0.1:{cloud_host.fake.port}",),
                                 credential=BurstCredential(env="MODELSAAR_TEST_FIXTURE_CLOUD_KEY_UNSET")),),
        prices=(BurstPrice(backend="cloud", model="cloud-large", input_per_million=1, output_per_million=2),),
        daily_spend_cap=1.0, monthly_spend_cap=10.0, daily_request_cap=100, pii_redaction="builtin",
    )
    g = build_gateway(
        f"http://127.0.0.1:{local_host.fake.port}",
        security=SecurityConfig(locality_mode="local_first_burst"),
        resource_pools=(ResourcePool(id="host-a", max_concurrent=1, max_queue=4, queue_timeout_s=5.0),),
        backends=(
            BackendConfig(id="a", type="ollama", base_url=f"http://127.0.0.1:{local_host.fake.port}", resource_pool="host-a"),
            BackendConfig(id="cloud", type="openai_compatible", base_url=f"http://127.0.0.1:{cloud_host.fake.port}/v1", locality="cloud",
                          discover=False, models=(DeclaredModel(name="cloud-large", context_length=128_000, capabilities=Capabilities(
                              tools="supported", vision="supported", streaming="supported")),)),
        ),
        deployments=(DeploymentOverride(backend="a", model="alpha:8b"),),
        aliases={"auto": AliasConfig(deployments=(CLOUD,))},
        burst=burst,
    )
    g.gw.router.burst_ledger.clock = lambda: T0
    return g


BURST_NAMES = ("burst_prompt", "burst_system", "burst_completion", "burst_stream_prompt", "burst_stream_completion", "admin_explain_prompt")


def test_no_content_leak_burst_to_fixture_cloud_with_redaction(local, cloud, caplog, capfd, tmp_path, monkeypatch):  # noqa: F811
    """local_first_burst escalates to the fixture cloud with builtin redaction. Non-PII canaries are sent to the cloud
    as the client wrote them (that is the dispatch) but reach no record, log or export; PII canaries are redacted
    before dispatch and appear nowhere, the cloud-bound body included."""
    caplog.set_level(logging.DEBUG)
    c = {n: canary(n) for n in BURST_NAMES}
    pii_text = f"Contact {EMAIL} or {PHONE}; card 4111 1111 1111 1111; IBAN {IBAN}."
    g = _burst_gateway(local, cloud)
    rids = []
    try:
        cloud.fake.script.append({"content": c["burst_completion"]})
        r = g.client.post("/v1/chat/completions", json={"model": "auto", "max_tokens": 100, "messages": [
            {"role": "system", "content": c["burst_system"]}, {"role": "user", "content": f"{c['burst_prompt']} {pii_text}"}]})
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == CLOUD and c["burst_completion"] in r.text, r.text
        rids.append(r.headers["x-modelsaar-request-id"])
        cloud.fake.script.append({"content": c["burst_stream_completion"]})
        r = g.client.post("/v1/chat/completions", json={"model": "auto", "max_tokens": 100, "stream": True,
                                                        "messages": [{"role": "user", "content": f"{c['burst_stream_prompt']} {pii_text}"}]})
        assert r.status_code == 200 and c["burst_stream_completion"] in r.text, r.text
        rids.append(r.headers["x-modelsaar-request-id"])
        for rid in rids:
            dec = g.router.store.get_decision(rid)
            assert dec["escalated_to_cloud"] is True and dec["redaction"]["applied"] is True and dec["redaction"]["counts"]["email"] == 1
        sent = json.dumps(cloud.chat_bodies())
        assert c["burst_prompt"] in sent and c["burst_stream_prompt"] in sent, "the burst path was exercised"
        assert "[REDACTED:email]" in sent
        for value in PII_CANARIES:
            assert value not in sent, f"PII {value!r} reached the cloud unredacted"
        assert local.chat_bodies() == []
        sinks = sweep(g, rids, c, caplog, capfd, tmp_path, monkeypatch)
    finally:
        g.gw.stop()
    sinks = final_sinks(g, sinks, caplog, capfd)
    assert_no_leak(sinks, {**c, **{f"pii:{v}": v for v in PII_CANARIES}})


# --------------------------------------------------------------------------- #
# The sweep itself finds content where it is
# --------------------------------------------------------------------------- #
def test_no_content_leak_sweep_finds_a_planted_canary(backend, caplog, capfd, tmp_path, monkeypatch):
    """A positive control: a canary planted in a stored record (an unknown key) and in a DEBUG log line is found in
    the database bytes, the admin record views and the logs, so an empty result above means absence, not a blind
    sweep. The audit export's allow-list keeps the planted key out of the export."""
    caplog.set_level(logging.DEBUG)
    c = {"planted": canary("planted"), "admin_explain_prompt": canary("admin_explain_prompt")}
    g = _local_gateway(backend)
    try:
        r = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]})
        rid = r.headers["x-modelsaar-request-id"]
        rec = g.router.store.get_decision(rid)
        g.router.store.save_decision(rid, {**rec, "planted": c["planted"]}, 7)
        logging.getLogger("modelsaar.test").debug("planted %s", c["planted"])
        sinks = sweep(g, [rid], c, caplog, capfd, tmp_path, monkeypatch)
    finally:
        g.gw.stop()
    sinks = final_sinks(g, sinks, caplog, capfd)
    found = leaks(sinks, c)
    assert any(f.startswith("planted in disk:") and ".db" in f for f in found), found
    assert f"planted in admin:GET /admin/decisions/{rid} {{}}" in found, found
    assert "planted in logs:DEBUG records" in found, found
    assert not any("export:" in f for f in found), found


# ---- doctor: the log_prompts warning states only what the setting does -------------------------------------------

_HOSTED = HostedToolsConfig(
    enabled=True, allowed_hosts=("127.0.0.1:9",),
    http=(HttpTool(name="lookup", description="Look a term up.", url="http://127.0.0.1:9/v1/lookup"),),
)


def _privacy_findings(backend: Captured, tmp_path: Path, log_prompts: bool, hosted: bool) -> list[tuple[str, str, str]]:
    # Doctor probes every non-cloud backend, so the only backend is the loopback fixture: no LAN or remote address.
    local_backend = BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{backend.fake.port}")
    extra = {"hosted_tools": _HOSTED} if hosted else {}
    cfg = Config(backends=(local_backend,), security=SecurityConfig(log_prompts=log_prompts), **extra)
    rep = run_doctor_sync(cfg, None, tmp_path / "config.yaml")
    return [(f.level, f.message, f.remedy) for f in rep.findings if f.area == "privacy"]


@pytest.mark.parametrize("hosted", [False, True], ids=["hosted_tools_off", "hosted_tools_on"])
def test_doctor_log_prompts_warning_names_only_the_hosted_tool_audit(backend: Captured, tmp_path: Path, hosted: bool):
    """The setting never logs prompts or completions (the sweeps above, run with it on); doctor must not say it does."""
    on = _privacy_findings(backend, tmp_path, log_prompts=True, hosted=hosted)
    texts = " ".join(m for _, m, _ in on).lower()
    assert "raw prompts" not in texts and "responses will be logged" not in texts, on
    assert not any(w in texts for w in ("prompts will", "completions will", "will be logged")), on
    mentions = [f for f in on if "security.log_prompts" in f[1]]
    assert len(mentions) == 1, on
    level, message, remedy = mentions[0]
    assert level == "warn" and remedy == "disable unless debugging a hosted tool"
    if hosted:
        assert message == "hosted tool arguments and results are written to the audit (security.log_prompts)"
    else:
        assert message == (
            "security.log_prompts is enabled but has no effect while hosted tools are disabled: "
            "it only adds hosted tool arguments and results to the hosted-tool audit"
        )
    assert not any("log_prompts" in m for _, m, _ in _privacy_findings(backend, tmp_path, log_prompts=False, hosted=hosted))
