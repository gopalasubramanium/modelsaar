"""Strict locality (WO 1.5): under ``security.locality_mode: local_only`` (the default) no request content
reaches a deployment declared remote, on every payload-bearing path that the existing tests did not already
cover. docs/privacy.md lists every path, its enforcing code and its test.

Two kinds of remote deployment are used:

* Cloud-forwarded models: a second fake Ollama on loopback (backend ``relay``) lists models of every role
  (generative, embedding, decision, guardrail, OCR) with ``remote_model``/``remote_host``, as Ollama does for
  models it forwards to Ollama Cloud. The gateway discovers them and classifies them ``remote`` from that
  evidence. Each test names one explicitly and asserts that the gateway refuses with a locality reason and
  that the relay records no inference, tokenizer or embedding request for it. Each deployment is otherwise
  eligible, so removing the path's locality guard sends it the request and fails the test.
* A backend declared ``locality: remote`` (backend ``far``): under ``local_only`` the gateway never contacts it at
  all, which the control-plane tests at the end observe on every outbound HTTP request.

Fixture evidence only: no real model, no real remote host and no network beyond loopback.
"""

from __future__ import annotations

import base64
import json
import socket
import threading

import pytest
from conftest import build_gateway, make_models
from hosted_fixtures import ToolApi

from modelsaar.config import (
    AliasConfig,
    BackendConfig,
    Capabilities,
    DeploymentOverride,
    HostedToolsConfig,
    HttpTool,
    ProtocolsConfig,
    ResponsesStoreConfig,
    SecurityConfig,
    ToolAccess,
    write_config_atomic,
)
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

FAR = "far"  # a backend declared locality: remote
RELAY = "relay"  # a local Ollama whose models are forwarded to the cloud
GEN, ALT, EMB, DEC, GUARD, OCR = (f"{RELAY}/{m}" for m in ("gen:8b", "alt:8b", "emb:1b", "dec:9b", "guard:8b", "ocr:3b"))
FAR_PAIR = "auto-relay-pair"  # a chat alias of two remote deployments: voting needs at least two voters
PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64).decode()
MSGS = [{"role": "user", "content": "Is this ticket about billing, a bug, or something else?"}]


def _remote_models() -> list[FakeModel]:
    """Models a local Ollama forwards to Ollama Cloud (listed with remote_model/remote_host)."""
    return [
        FakeModel("gen:8b", ["completion", "tools", "vision"], 32768, parameter_size="8B", loaded=True, remote=True),
        FakeModel("alt:8b", ["completion", "tools"], 32768, parameter_size="8B", loaded=True, remote=True),
        FakeModel("emb:1b", ["embedding"], 2048, parameter_size="1B", embedding_dimensions=8, loaded=True, remote=True),
        FakeModel("dec:9b", ["decision"], 8192, parameter_size="9B", loaded=True, decides="bug", remote=True),
        FakeModel("guard:8b", ["completion"], 8192, parameter_size="8B", loaded=True, remote=True),
        FakeModel("ocr:3b", ["completion", "vision"], 8192, parameter_size="3B", loaded=True, remote=True),
    ]


@pytest.fixture
def remote():
    f = FakeBackend(_remote_models())
    f.start()
    yield f
    f.stop()


def _gw(fake, remote, **overrides):
    """The local fake plus ``remote`` as the cloud-forwarding Ollama ``relay``. Every remote deployment carries the
    capabilities its endpoint needs, so the locality policy is the only thing that keeps a request off it."""
    return build_gateway(
        f"http://127.0.0.1:{fake.port}",
        backends=(
            BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool", max_concurrent=4),
            BackendConfig(id=RELAY, type="ollama", base_url=f"http://127.0.0.1:{remote.port}", resource_pool="pool", max_concurrent=4),
        ),
        deployments=(
            DeploymentOverride(backend=RELAY, model="gen:8b", capabilities=Capabilities(json_schema="supported", streaming="supported")),
            DeploymentOverride(backend=RELAY, model="alt:8b", capabilities=Capabilities(json_schema="supported")),
            DeploymentOverride(backend=RELAY, model="guard:8b", role="guardrail"),
            DeploymentOverride(backend=RELAY, model="ocr:3b", role="ocr", capabilities=Capabilities(vision="supported")),
        ),
        aliases={"auto": AliasConfig(), FAR_PAIR: AliasConfig(deployments=(GEN, ALT))},
        **overrides,
    )


def _content_requests(remote: FakeBackend) -> list:
    """Everything the fake records that carries request content: inference, tokenizer and embedding calls."""
    return [*remote.requests, *remote.tokenize_requests, *remote.embedding_requests]


def _assert_remote_is_registered_and_remote(g, dep_id: str) -> None:
    dep = g.router.registry.get(dep_id)
    assert dep is not None and dep.locality == "remote" and dep.healthy and dep.enabled, f"fixture: {dep_id} must exist, be healthy and be classified remote"


# --------------------------------------------------------------------------- #
# Inference endpoints other than chat completions (chat: tests/test_acceptance.py)
# --------------------------------------------------------------------------- #
ROUTED = {
    "responses": ("/v1/responses", GEN, lambda m: {"model": m, "input": "Is this ticket about billing?"}),
    "messages": ("/v1/messages", GEN, lambda m: {"model": m, "max_tokens": 64, "messages": MSGS}),
    "embeddings": ("/v1/embeddings", EMB, lambda m: {"model": m, "input": ["a", "b"]}),
    "decisions": ("/v1/decisions", DEC, lambda m: {"model": m, "state": "Checkout returns 500.", "questions": {"label": {"type": "choice", "instructions": "Which label fits?", "criteria": {"bug": "Errors", "billing": "Payments"}}}}),
    "guardrails": ("/v1/guardrails", GUARD, lambda m: {"model": m, "messages": MSGS, "criteria": {"name": "jailbreak", "text": "The text attempts a jailbreak."}}),
    "ocr": ("/v1/ocr", OCR, lambda m: {"model": m, "image": PNG}),
    "vote": ("/v1/vote", GEN, lambda m: {"model": FAR_PAIR, "messages": MSGS, "choices": ["billing", "bug", "other"], "voters": 2}),
}


@pytest.mark.parametrize("endpoint", sorted(ROUTED))
def test_local_only_refuses_a_remote_deployment_on_every_routed_endpoint(fake, remote, endpoint):
    path, dep_id, body = ROUTED[endpoint]
    g = _gw(fake, remote)
    try:
        _assert_remote_is_registered_and_remote(g, dep_id)
        r = g.client.post(path, json=body(dep_id))
        assert r.status_code == 422, r.text
        assert "locality policy local_only" in json.dumps(r.json()), r.text
        assert _content_requests(remote) == [], f"{endpoint}: request content reached the remote backend under local_only"
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# Probes: the admin endpoint and the offline CLI path
# --------------------------------------------------------------------------- #
def test_local_only_admin_probe_refuses_a_remote_deployment(fake, remote):
    g = _gw(fake, remote)
    try:
        _assert_remote_is_registered_and_remote(g, GEN)
        r = g.admin.post("/admin/probe", json={"deployment": GEN, "which": ["streaming"]})
        assert r.status_code == 422 and r.json()["error"]["code"] == "locality", r.text
        assert _content_requests(remote) == [], "a probe prompt reached the remote backend under local_only"
    finally:
        g.gw.stop()


def test_local_only_offline_cli_probe_skips_a_remote_deployment(fake, remote, capsys):
    from modelsaar.cli import main

    g = _gw(fake, remote)
    cfg_path = g.tmp / "config.yaml"
    write_config_atomic(g.gw.cfg, cfg_path)
    g.gw.stop()  # the offline path runs its own router; no gateway is listening
    main(["--config", str(cfg_path), "probe", GEN, "--which", "streaming", "--offline"])
    out = capsys.readouterr().out
    assert "no matching generative deployments" in out, out
    assert _content_requests(remote) == [], "the offline probe sent a prompt to the remote backend under local_only"


def test_local_only_cli_probe_through_the_gateway_never_asks_for_a_remote_deployment(fake, remote, capsys):
    """``modelsaar probe`` with a gateway listening: the CLI filters remote deployments before it asks the gateway,
    whose ``/admin/probe`` would refuse them as well (tested above)."""
    from modelsaar.cli import main

    g = _gw(fake, remote)
    try:
        _assert_remote_is_registered_and_remote(g, GEN)
        cfg_path = g.tmp / "config.yaml"
        write_config_atomic(g.gw.cfg, cfg_path)
        main(["--config", str(cfg_path), "probe", GEN, "--which", "streaming"])
        out = capsys.readouterr().out
        assert "no matching generative deployments" in out and f"probing {GEN}" not in out, out
        assert _content_requests(remote) == [], "a probe prompt reached the remote deployment under local_only"
    finally:
        g.gw.stop()


def test_local_only_evaluation_probe_pass_skips_remote_deployments(fake, remote):
    """The evaluation harness's in-process probe pass (``evaluation/harness.py`` ``probe_all``)."""
    from modelsaar.evaluation.harness import probe_all

    g = _gw(fake, remote)
    try:
        _assert_remote_is_registered_and_remote(g, GEN)
        reports = probe_all(g.gw)
        probed = {r["deployment_id"] for r in reports}
        assert "ollama/small:1b" in probed, "fixture: local generative deployments are probed"
        assert not any(i.startswith(f"{RELAY}/") or i == "ollama/cloud:latest" for i in probed), sorted(probed)
        assert _content_requests(remote) == [], "a probe prompt reached a remote deployment under local_only"
        assert not any(q["model"] == "cloud:latest" for q in fake.requests), "a probe prompt reached a cloud-forwarded model"
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# Hosted tools: the model turns of the tool loop are routed like any request
# --------------------------------------------------------------------------- #
def test_local_only_hosted_tool_loop_never_runs_on_a_remote_deployment(fake, remote):
    import hashlib

    api = ToolApi()
    api.start()
    params = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}

    def configure(api_key):
        return {
            "protocols": ProtocolsConfig(responses_store=ResponsesStoreConfig(enabled=True)),
            "hosted_tools": HostedToolsConfig(
                enabled=True,
                allowed_hosts=(api.host,),
                access=(ToolAccess(caller=hashlib.sha256(api_key.encode()).hexdigest(), tools=("weather",)),),
                http=(HttpTool(name="weather", description="Current weather for a city.", url=f"http://{api.host}/v1/weather/{{city}}", parameters=params),),
            ),
        }

    g = _gw(fake, remote, configure=configure)
    try:
        _assert_remote_is_registered_and_remote(g, GEN)
        r = g.client.post("/v1/responses", json={"model": GEN, "input": "Weather in Paris?", "tools": [{"type": "modelsaar_http", "name": "weather"}]})
        assert r.status_code == 422, r.text
        assert "locality policy local_only" in json.dumps(r.json()), r.text
        assert _content_requests(remote) == [], "a hosted-tool model turn reached the remote backend under local_only"
        assert api.requests == [], "no tool may run when no model turn can"
    finally:
        g.gw.stop()
        api.stop()


# --------------------------------------------------------------------------- #
# Judges: `modelsaar judge` asks its judge through the gateway, by explicit deployment id
# --------------------------------------------------------------------------- #
def test_local_only_judge_run_cannot_use_a_remote_judge(fake, remote):
    from modelsaar.evaluation.harness import load_tasks
    from modelsaar.evaluation.judge import RUBRIC_TYPES, run_judge

    tasks = [t for t in load_tasks() if t["expected"]["type"] in RUBRIC_TYPES and not t.get("tools")][:2]
    assert tasks, "fixture: the bundled task set has rubric tasks"
    g = _gw(fake, remote)
    try:
        _assert_remote_is_registered_and_remote(g, GEN)
        rep = run_judge(g.url, g.api_key, g.admin_key, GEN, ["ollama/small:1b"], tasks, simulated=True, calibration_per_category=0)
        assert rep["cost"]["judge_calls"] >= 1, "fixture: the local candidate must answer so that the judge is asked"
        assert rep["cost"]["unparseable"] == rep["cost"]["judge_calls"], "every judge call must be refused"
        assert _content_requests(remote) == [], "a judge prompt reached the remote backend under local_only"
    finally:
        g.gw.stop()


def test_local_only_evaluation_lists_only_local_deployments(fake, remote):
    from modelsaar.evaluation.harness import EvalRun

    g = _gw(fake, remote)
    try:
        _assert_remote_is_registered_and_remote(g, GEN)
        run = EvalRun(g.url, g.api_key, g.admin_key, simulated=True)
        ids = {d["id"] for d in run.deployments()}
        assert "ollama/small:1b" in ids, "fixture: local generative deployments are listed"
        assert not any(i.startswith(f"{RELAY}/") or i == "ollama/cloud:latest" for i in ids), f"remote deployments offered for evaluation: {sorted(ids)}"
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# Media: a remote image URL is neither fetched by the gateway nor forwarded to a backend
# --------------------------------------------------------------------------- #
class _Listener:
    """A loopback TCP listener that counts connections: a stand-in for a remote media host."""

    def __init__(self) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        self.connections = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            self.connections += 1
            conn.close()

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self.sock.close()


def test_local_only_remote_image_url_is_neither_fetched_nor_forwarded(gateway, fake):
    media = _Listener()
    try:
        n = len(fake.requests)
        content = [{"type": "text", "text": "colour?"}, {"type": "image_url", "image_url": {"url": f"http://127.0.0.1:{media.port}/cat.png"}}]
        r = gateway.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": content}]})
        assert r.status_code == 422, r.text
        assert "remote image URL" in json.dumps(r.json())
        assert len(fake.requests) == n, "the remote image URL was forwarded to a backend"
        assert media.connections == 0, "the gateway connected to the media host"
    finally:
        media.close()


def test_fixture_default_policy_is_local_only():
    """The tests above rely on the default policy; this keeps that assumption visible."""
    assert SecurityConfig().locality_mode == "local_only"
    assert [m.name for m in make_models() if m.remote] == ["cloud:latest"]


# --------------------------------------------------------------------------- #
# Control-plane paths: every HTTP request the gateway process makes is observed
# --------------------------------------------------------------------------- #
def _loopback(host: str) -> bool:
    import ipaddress

    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return host == "localhost"


@pytest.fixture
def outbound(monkeypatch):
    """Every request sent through ``httpx.AsyncClient`` in this process (the gateway's backends, hosted tools
    and layout service all use it) as ``(method, host, port, path)``. A request to a non-loopback host is
    recorded and refused here, so nothing in these tests can reach a real network."""
    import httpx

    seen: list[tuple[str, str, int | None, str]] = []
    real = httpx.AsyncClient.send

    async def send(self, request, *args, **kwargs):
        seen.append((request.method, request.url.host, request.url.port, request.url.path))
        if not _loopback(request.url.host):
            raise httpx.ConnectError(f"test fixture: refused a connection to non-loopback host {request.url.host}", request=request)
        return await real(self, request, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    return seen


def _to(seen, port: int) -> list:
    return [s for s in seen if s[1] in ("127.0.0.1", "localhost") and s[2] == port]


def test_local_only_hosted_http_tool_targets_stay_on_loopback(fake, outbound):
    """An ``http`` tool on an allow-listed non-loopback host: under local_only the configuration is refused, so
    no tool call can be sent there. Under allow_remote the same catalogue stays valid."""
    import hashlib

    from pydantic import ValidationError

    from modelsaar.config import Config

    params = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
    far_tool = HttpTool(name="weather", description="Current weather for a city.", url="http://10.0.0.5:8080/v1/weather/{city}", parameters=params)
    hosted = HostedToolsConfig(enabled=True, allowed_hosts=("10.0.0.5:8080",), default_tools=("weather",), http=(far_tool,))
    with pytest.raises(ValidationError, match="local_only"):
        Config(hosted_tools=hosted)
    assert Config(hosted_tools=hosted, security=SecurityConfig(locality_mode="allow_remote")).hosted_tools.http[0].name == "weather"

    # A loopback tool still works under local_only, and every request the gateway makes stays on loopback.
    api = ToolApi()
    api.start()

    def configure(api_key):
        return {
            "protocols": ProtocolsConfig(responses_store=ResponsesStoreConfig(enabled=True)),
            "hosted_tools": HostedToolsConfig(
                enabled=True,
                allowed_hosts=(api.host,),
                access=(ToolAccess(caller=hashlib.sha256(api_key.encode()).hexdigest(), tools=("weather",)),),
                http=(HttpTool(name="weather", description="Current weather for a city.", url=f"http://{api.host}/v1/weather/{{city}}", parameters=params),),
            ),
        }

    g = build_gateway(f"http://127.0.0.1:{fake.port}", configure=configure)
    try:
        r = g.client.post("/v1/responses", json={"model": "ollama/small:1b", "input": "Weather in Paris?", "tools": [{"type": "modelsaar_http", "name": "weather"}]})
        assert r.status_code == 200, r.text
        assert api.requests, "fixture: the local model called the loopback tool"
        assert outbound and all(_loopback(s[1]) for s in outbound), f"non-loopback request: {[s for s in outbound if not _loopback(s[1])]}"
    finally:
        g.gw.stop()
        api.stop()


def test_local_only_refuses_a_model_pull_on_a_remote_backend(fake, remote, outbound):
    from modelsaar.config import LifecycleConfig, PullAllow

    remote.pullable["new:1b"] = {"digest": "sha256:" + "a" * 64, "layers": [1_000_000]}
    lc = LifecycleConfig(managed=True, allow_pull=True, pull_allowlist=(PullAllow(model="new:1b"),))
    g = build_gateway(
        f"http://127.0.0.1:{fake.port}",
        backends=(
            BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool", max_concurrent=4),
            BackendConfig(id=FAR, type="ollama", base_url=f"http://127.0.0.1:{remote.port}", resource_pool="pool", max_concurrent=4, locality="remote", lifecycle=lc),
        ),
        deployments=(),
    )
    try:
        before = len(_to(outbound, remote.port))
        r = g.admin.post("/admin/lifecycle/pull", json={"backend": FAR, "model": "new:1b"})
        assert r.status_code == 422 and r.json()["error"]["code"] == "locality", r.text
        assert remote.pull_requests == [], "the pull reached the remote runtime under local_only"
        assert _to(outbound, remote.port)[before:] == [], "the pull request sent something to the remote backend"
    finally:
        g.gw.stop()


def test_local_only_never_contacts_a_backend_declared_remote(fake, remote, outbound):
    """Discovery, health and residency: under local_only a backend declared remote is never contacted. Its
    configured deployments are still listed, unhealthy and remote, so a request naming one is refused with its
    locality reason (422 with blockers and remedies), not reported as an unknown model."""
    import time

    g = build_gateway(
        f"http://127.0.0.1:{fake.port}",
        backends=(
            BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool", max_concurrent=4),
            BackendConfig(id=FAR, type="ollama", base_url=f"http://127.0.0.1:{remote.port}", resource_pool="pool", max_concurrent=4, locality="remote"),
        ),
        deployments=(DeploymentOverride(backend=FAR, model="gen:8b", capabilities=Capabilities(tools="supported")),),
    )
    try:
        r = g.client.post("/v1/chat/completions", json={"model": "ollama/small:1b", "messages": MSGS})
        assert r.status_code == 200, r.text
        g.refresh()
        time.sleep(1.2)  # residency checks run every 0.5 s in these gateways
        r = g.client.post("/v1/chat/completions", json={"model": f"{FAR}/gen:8b", "messages": MSGS})
        assert r.status_code == 422, r.text
        blockers = r.json()["error"]["modelsaar"]["blockers"][f"{FAR}/gen:8b"]
        assert any("locality policy local_only" in b for b in blockers) and any("not contacted" in b for b in blockers), blockers
        dep = g.router.registry.get(f"{FAR}/gen:8b")
        assert dep is not None and dep.locality == "remote" and not dep.healthy
        assert _to(outbound, fake.port), "fixture: the local backend is discovered through the observed client"
        assert _to(outbound, remote.port) == [], f"requests to the remote-declared backend: {sorted(set(_to(outbound, remote.port)))}"
        assert remote.requests == [] and remote.tokenize_requests == [] and remote.ps_requests == 0
    finally:
        g.gw.stop()
