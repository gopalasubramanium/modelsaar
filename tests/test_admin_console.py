"""The admin console's server side: what it serves, what it explains, what it lets an admin change.

These tests pin the promises the console makes: nothing without the admin key, metadata only, a prior never
labelled as a measurement, research counts and structured tool calls shown only where they exist, records
from older versions still readable, and settings that are a short validated allowlist — previewed, applied
only on explicit confirmation against an unchanged configuration, persisted with a backup, undoable.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

import httpx
import pytest
import yaml
from conftest import Gateway

from modelsaar import admin_console as ac
from modelsaar import cli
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
    ResourcePool,
    SecurityConfig,
    generate_key,
    load_config,
    write_config_atomic,
    write_key_file,
)
from modelsaar.routing import research as rs
from modelsaar.runtime import GatewayThread, free_port
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

CODER, SCOUT = "ollama/coder:32b", "ollama/scout:14b"
SECRET = "sk-inline-backend-secret-0123456789"
TOOLS = [{"type": "function", "function": {"name": "web_search", "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}]
PRIVATE = "the-user-typed-this-PRIVATE-sentence"


@pytest.fixture
def backend():
    f = FakeBackend([
        FakeModel("coder:32b", ["completion", "tools"], 32768, parameter_size="32B", loaded=True),
        FakeModel("scout:14b", ["completion", "tools"], 32768, parameter_size="14B", loaded=True),
        FakeModel("embed:0.6b", ["embedding"], 2048, parameter_size="0.6B", embedding_dimensions=8),
    ])  # fmt: skip
    f.start()
    yield f
    f.stop()


def start(backend, **extra) -> Gateway:
    """A gateway started the way an operator starts one: from a config.yaml on disk (so settings can be
    persisted), with an inline backend secret in it (so redaction has something to hide)."""
    tmp = Path(tempfile.mkdtemp(prefix="modelsaar-console-"))
    api_key, admin_key = generate_key("msk"), generate_key("msa")
    write_key_file(tmp / "keys/api_keys", [api_key])
    write_key_file(tmp / "keys/admin_key", [admin_key])
    url = f"http://127.0.0.1:{backend.port}"
    server = extra.pop("server", {})
    cfg = Config(**{
        "resource_pools": (ResourcePool(id="pool", max_concurrent=2, max_queue=4, queue_timeout_s=5.0),),
        "backends": (BackendConfig(id="ollama", type="ollama", base_url=url, resource_pool="pool", api_key=SECRET),),
        "deployments": (
            DeploymentOverride(backend="ollama", model="coder:32b", quality_prior={"general": 0.90}),
            DeploymentOverride(backend="ollama", model="scout:14b", quality_prior={"general": 0.60}),
        ),
        **extra,
    })  # fmt: skip
    cfg = cfg.model_copy(update={"server": cfg.server.model_copy(update={"port": free_port(), "residency_refresh_s": 0.5, "discovery_refresh_s": 3600, **server})})
    write_config_atomic(cfg, tmp / "config.yaml")
    gw = GatewayThread(load_config(tmp / "config.yaml"))
    gw.start()
    return Gateway(gw, api_key, admin_key, tmp)


@pytest.fixture
def g(backend):
    gw = start(backend)
    yield gw
    gw.gw.stop()


def ask(g, content="hello there", **extra):
    r = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": content}], **extra})
    assert r.status_code == 200, r.text
    return r.headers["x-modelsaar-request-id"]


def get(g, path, **params):
    r = g.admin.get(path, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def post(g, op, **body):
    return g.admin.post(f"/admin/console/settings/{op}", json=body)


# --------------------------------------------------------------------------- #
# The page, and who may see what
# --------------------------------------------------------------------------- #
def test_the_page_is_static_locked_down_and_carries_no_data(g):
    r = httpx.get(g.url + "/admin/ui")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "script-src 'self'" in csp and "style-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-inline" not in csp
    assert r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"
    html = r.text
    assert "<script src=\"/admin/ui/console.js\" defer></script>" in html and "<style" not in html and " style=" not in html and "onclick" not in html
    assert g.admin_key not in html and g.api_key not in html and SECRET not in html
    for asset, kind in (("console.js", "text/javascript"), ("console.css", "text/css")):
        a = httpx.get(g.url + "/admin/ui/" + asset)
        assert a.status_code == 200 and a.headers["content-type"].startswith(kind) and a.headers["x-content-type-options"] == "nosniff"
    js = httpx.get(g.url + "/admin/ui/console.js").text
    assert "innerHTML" not in js and "localStorage" not in js and "document.cookie" not in js and "eval(" not in js, "values are placed as text; the key is kept in sessionStorage only"
    assert "sessionStorage" in js and "credentials: 'omit'" in js
    assert httpx.get(g.url + "/admin/ui/config.yaml").status_code == 404 and httpx.get(g.url + "/admin/ui/..%2Fserver.py").status_code == 404
    assert httpx.get(g.url + "/admin/ui/classic").status_code == 200, "the previous status page is still there"


@pytest.mark.parametrize("path", ["/admin/console/dashboard", "/admin/console/requests", "/admin/console/requests/req_x", "/admin/console/settings"])
def test_every_console_endpoint_needs_the_admin_key(g, path):
    assert httpx.get(g.url + path).status_code == 403
    assert httpx.get(g.url + path, headers={"Authorization": "Bearer " + g.api_key}).status_code == 403, "an API key is not an admin key"
    assert httpx.get(g.url + path, cookies={"modelsaar_admin_key": g.admin_key}).status_code == 403, "a cookie is never a credential"
    assert httpx.get(g.url + path + "?key=" + g.admin_key).status_code == 403, "nor is a URL parameter"


def test_state_changing_calls_refuse_cross_site_and_non_json_requests(g):
    body = {"changes": {"routing.load.mode": "prefer"}}
    auth = {"Authorization": "Bearer " + g.admin_key}
    for op in ("preview", "apply", "undo"):
        assert httpx.post(f"{g.url}/admin/console/settings/{op}", json=body).status_code == 403
        r = httpx.post(f"{g.url}/admin/console/settings/{op}", json=body, headers={**auth, "Sec-Fetch-Site": "cross-site"})
        assert r.status_code == 403 and r.json()["error"]["code"] == "cross_site_request"
        r = httpx.post(f"{g.url}/admin/console/settings/{op}", json=body, headers={**auth, "Origin": "https://evil.example"})
        assert r.status_code == 403 and r.json()["error"]["code"] == "cross_site_request"
        r = httpx.post(f"{g.url}/admin/console/settings/{op}", content=json.dumps(body), headers={**auth, "Content-Type": "text/plain"})
        assert r.status_code == 415, "a form-style request, which a browser sends without a preflight, is refused"
    ok = httpx.post(f"{g.url}/admin/console/settings/preview", json=body, headers={**auth, "Origin": g.url, "Sec-Fetch-Site": "same-origin"})
    assert ok.status_code == 200
    assert get(g, "/admin/console/settings")["editable"][2]["value"] == "observe", "none of the refused calls changed anything"


# --------------------------------------------------------------------------- #
# Requests & Logs
# --------------------------------------------------------------------------- #
def test_recent_requests_can_be_listed_filtered_paged_and_looked_up(g, backend):
    ids = [ask(g, "hello there"), ask(g, "Fix the bug in utils.py and add a unit test"), ask(g, "do deep web research on Bitcoin")]
    backend.models["coder:32b"].behaviour = backend.models["scout:14b"].behaviour = "error_500"
    bad = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": "hello again"}]})
    assert bad.status_code >= 500
    backend.models["coder:32b"].behaviour = backend.models["scout:14b"].behaviour = "ok"
    d = get(g, "/admin/console/requests")
    assert [r["request_id"] for r in d["requests"]][1:] == ids[::-1], "newest first"
    assert d["decision_log"] == {"enabled": True, "retention_days": 7} and d["more"] is False and d["classes"]["answered"] == "Answered"
    row = d["requests"][-1]
    assert row["outcome"] == "ok" and row["outcome_class"] == "answered" and row["chosen"] == CODER and row["task"] == "conversation"
    assert row["answer_ms"] is not None and row["admission_wait_ms"] is not None and row["evidence_kind"] == "prior"
    assert d["requests"][0]["outcome_class"] == "backend_failed" and "failover" in d["requests"][0]["flags"]
    assert "research" in d["requests"][1]["flags"]
    # Filters run on the server.
    assert [r["request_id"] for r in get(g, "/admin/console/requests", **{"class": "backend_failed"})["requests"]] == [bad.headers["x-modelsaar-request-id"]]
    assert [r["request_id"] for r in get(g, "/admin/console/requests", task="research")["requests"]] == [ids[2]]
    assert len(get(g, "/admin/console/requests", deployment=CODER, **{"class": "answered"})["requests"]) == 3
    assert [r["request_id"] for r in get(g, "/admin/console/requests", q=ids[1][4:12])["requests"]] == [ids[1]]
    assert get(g, "/admin/console/requests", outcome="ok", window="1h")["window"] == "1h"
    assert get(g, "/admin/console/requests", task="translation")["requests"] == []
    # Paging: a full page says where to continue, and the next page continues there.
    p1 = get(g, "/admin/console/requests", limit=2)
    assert len(p1["requests"]) == 2 and p1["more"] is True and p1["next_before"]
    p2 = get(g, "/admin/console/requests", limit=2, before=p1["next_before"])
    assert [r["request_id"] for r in p1["requests"] + p2["requests"]] == [r["request_id"] for r in d["requests"]]
    for bad_params in ({"limit": "many"}, {"window": "1y"}, {"class": "nonsense"}):
        assert g.admin.get("/admin/console/requests", params=bad_params).status_code == 400
    # Lookup by id; an unknown id says how long records are kept.
    assert get(g, f"/admin/console/requests/{ids[0]}")["request_id"] == ids[0]
    r = g.admin.get("/admin/console/requests/req_does_not_exist")
    assert r.status_code == 404 and "kept for 7 days" in r.json()["error"]["message"]


def test_an_explanation_says_what_each_number_rests_on(g):
    x = get(g, f"/admin/console/requests/{ask(g, 'Fix the bug in utils.py and add a unit test')}")
    assert x["headline"] == f"auto → {CODER} · answered"
    assert x["asked"]["task"] == "coding" and x["asked"]["alias"] == "auto" and x["asked"]["explicit"] is False and x["asked"]["needs"] == []
    assert f"{CODER} had the highest score among the 2 eligible candidate(s) under the quality profile." in x["why"]
    q = x["chosen"]["quality"]
    assert q["kind"] == "prior" and "an assumption from operator, not a measurement" in q["basis"] and q["value"] == 0.9
    assert any("is a prior — an assumption" in s for s in x["why"]), "the sentence about the chosen deployment names the kind of evidence"
    est = x["chosen"]["estimates"]
    assert est["latency_cost"]["basis"] == "a parameter-count heuristic" and "resident" in est["residency_cost"]["basis"] and est["overhead_cost"]["value"] is not None
    assert "size heuristic" in x["chosen"]["time_estimate"]["basis"] and "not what happened" in x["chosen"]["time_estimate"]["basis"]
    alt = x["alternatives"]
    assert [a["deployment"] for a in alt] == [SCOUT] and alt[0]["rank"] == 2 and alt[0]["summary"].startswith("Ranked 2 of 2, score ")
    assert [e["deployment"] for e in x["excluded"]] == ["ollama/embed:0.6b"] and "role mismatch" in x["excluded"][0]["reasons"][0]
    hp = x["happened"]
    assert hp["class"] == "answered" and hp["served_by"] == CODER and set(hp["measured"]) == {"admission_wait_ms", "service_ms"} and "gateway's own clock" in hp["timing_note"]
    assert hp["response"] == ["The answer contains no structured tool call: the model answered in text (finish reason stop)."]
    assert set(x["legend"]) == {"measured", "learned", "borrowed", "prior", "heuristic", "estimate"} and "not in this record" in x["privacy"]
    assert x["record"]["request_id"] == x["request_id"]


def test_research_counts_and_tool_calls_are_stated_only_when_they_exist(g):
    # Nothing imported: the explanation says so, and claims no counts.
    x = get(g, f"/admin/console/requests/{ask(g, 'do deep web research on Bitcoin', tools=TOOLS)}")
    assert any("has no usable research measurement (missing)" in s for s in x["why"])
    assert "No research trial counts are recorded for any candidate. ModelSaar does not check the citations of an answer." in x["why"]
    assert not any("imported trials a fresh web search was executed" in s for s in x["why"])
    assert x["chosen"]["research"]["status"] == "missing" and "trials" not in x["chosen"]["research"]
    # The answer did carry a structured tool call, and that is all that is claimed about it.
    assert x["record"]["response"] == {"form": "complete", "finish_reason": "tool_calls", "tool_calls": 1, "tool_names": ["web_search"]}
    assert x["happened"]["response"][0].startswith("The answer contains 1 structured tool call(s) (web_search).") and "is not checked by ModelSaar" in x["happened"]["response"][0]
    # Imported counts: stated as the operator's earlier trials, with the numbers, never as a check of this answer.
    for dep_id, searched, supported in ((CODER, 4, 85), (SCOUT, 19, 92)):
        dep = g.router.registry.get(dep_id)
        doc = {"research_measurement": 1, "deployment": dep_id, "fingerprint": dep.fingerprint, "measured_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 86400)),
               "counts": {"trials": 20, "search_executed": searched, "claims_checked": 100, "claims_supported": supported}}  # fmt: skip
        g.router.store.save_measurement(dep_id, dep.fingerprint, rs.parse_file(doc).measurement())
    g.refresh()
    x = get(g, f"/admin/console/requests/{ask(g, 'do deep web research on Bitcoin')}")
    assert x["chosen"]["deployment"] == SCOUT and x["chosen"]["quality"]["kind"] == "measured" and "20 samples" in x["chosen"]["quality"]["basis"]
    line = next(s for s in x["why"] if "imported trials" in s)
    assert "a fresh web search was executed in 19 of 20" in line and "92 of 100 checked claims were supported" in line and "Joint score 0.874 (product_of_rates)" in line
    assert "These counts describe earlier trials that the operator ran and imported. ModelSaar did not check the citations of this answer, and never does." in x["why"]
    assert x["alternatives"][0]["research"]["search_execution"] == {"rate": 0.2, "executed": 4, "trials": 20, "interval95": x["alternatives"][0]["research"]["search_execution"]["interval95"]}
    # Streams: only the number of tool call ids the gateway saw.
    with g.client.stream("POST", "/v1/chat/completions", json={"model": "auto", "stream": True, "messages": [{"role": "user", "content": "hello"}]}) as s:
        b"".join(s.iter_bytes())
        rid = s.headers["x-modelsaar-request-id"]
    x = get(g, f"/admin/console/requests/{rid}")
    assert x["record"]["response"] == {"form": "stream", "tool_calls": 0} and "ttft_ms" in x["happened"]["measured"]
    assert x["happened"]["response"] == ["No structured tool call was seen in the streamed answer: the model answered in text."]
    # The dashboard shows the imported counts per deployment as well.
    dep = next(d for d in get(g, "/admin/console/dashboard")["deployments"] if d["id"] == SCOUT)
    assert dep["research"]["used_for_ranking"] is True and dep["research"]["search_execution"]["executed"] == 19 and dep["quality_evidence"]["measured_tasks"] == ["research"]


def test_pins_explicit_choices_and_refusals_are_explained_as_what_they_are(g):
    sess = {"X-ModelSaar-Session": "conv-1"}
    body = {"model": "auto", "messages": [{"role": "user", "content": "hello there"}]}
    g.client.post("/v1/chat/completions", json=body, headers=sess)
    rid = g.client.post("/v1/chat/completions", json=body, headers=sess).headers["x-modelsaar-request-id"]
    x = get(g, f"/admin/console/requests/{rid}")
    assert x["why"][0].startswith(f"The session was already pinned to {CODER}") and "continuity outranks score" in x["why"][0]
    assert any("Failover to another model was not allowed" in s for s in x["continuity"])
    assert "conv-1" not in json.dumps(x), "the session id itself is not in the record"
    rid = g.client.post("/v1/chat/completions", json={**body, "model": SCOUT}).headers["x-modelsaar-request-id"]
    x = get(g, f"/admin/console/requests/{rid}")
    assert x["asked"]["explicit"] is True and x["why"][0].startswith(f"The request named {SCOUT} itself")
    # A tool round trip.
    r1 = g.client.post("/v1/chat/completions", json={**body, "tools": TOOLS})
    calls = r1.json()["choices"][0]["message"]["tool_calls"]
    msgs = [*body["messages"], {"role": "assistant", "content": None, "tool_calls": calls}, {"role": "tool", "tool_call_id": calls[0]["id"], "content": "results"}]
    rid = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": msgs, "tools": TOOLS}).headers["x-modelsaar-request-id"]
    x = get(g, f"/admin/console/requests/{rid}")
    assert "A tool round trip always stays on the deployment that started it." in x["why"][0]
    # Nothing eligible: refused before dispatch, with the reason per deployment and what would help.
    r = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": [{"type": "text", "text": "what is this"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}]})
    assert r.status_code == 422
    x = get(g, f"/admin/console/requests/{r.json()['error']['modelsaar']['request_id']}")
    assert x["happened"]["class"] == "refused" and "nothing was dispatched" in x["happened"]["meaning"] and x["chosen"] is None and x["why"][0] == "No deployment was chosen."
    assert {e["deployment"] for e in x["excluded"]} >= {CODER, SCOUT} and any("vision" in r_ for e in x["excluded"] for r_ in e["reasons"]) and x["alternatives"] == []
    assert x["happened"]["served_by"] is None and x["happened"]["response"] == []


def test_nothing_the_user_typed_reaches_the_console(g):
    rid = ask(g, f"Please summarise: {PRIVATE}", tools=TOOLS)
    blobs = [g.admin.get(p).text for p in ("/admin/console/requests", f"/admin/console/requests/{rid}", "/admin/console/dashboard", "/admin/console/settings")]
    assert all(PRIVATE not in b for b in blobs)
    assert all(g.admin_key not in b and g.api_key not in b and SECRET not in b for b in blobs), "no credential either"
    rec = get(g, f"/admin/console/requests/{rid}")["record"]
    assert rec["response"]["tool_names"] == ["web_search"] and "arguments" not in json.dumps(rec["response"]), "tool names are structure; arguments are content"


def test_records_from_older_versions_are_listed_and_explained_with_what_they_have(g):
    """A 0.1-era record: no load / budget / timing / research / response blocks, and an outcome this version
    no longer produces. It is listed, classified honestly and explained without invented detail."""
    old = {
        "request_id": "req_legacy0001", "created_at": time.time() - 3600, "requested_model": "auto", "alias": "auto", "explicit": False, "profile": "quality",
        "requirements": {"primary_task": "coding", "tasks": {"coding": 0.7}, "needs_tools": True},
        "candidates": [{"deployment": "ollama/old:7b", "quality": 0.55, "uncertainty": 0.35, "evidence": "uncalibrated:size-heuristic", "latency_cost": 1.0, "residency_cost": 0.0, "overhead_cost": 1.0, "affinity_adjust": 0.0, "score": 0.4, "notes": ["latency:size-heuristic"]}],
        "exclusions": {"ollama/tiny:1b": ["context too small"]}, "chosen": "ollama/old:7b", "evidence": "uncalibrated:size-heuristic", "reasons": ["ranked first"],
        "outcome": "completed_legacy", "outcome_detail": "", "affinity": {"status": "stateless"},
    }  # fmt: skip
    g.router.store.save_decision(old["request_id"], old)
    g.router.store.save_decision("req_garbled", {"request_id": "req_garbled"})  # almost nothing in it
    rows = {r["request_id"]: r for r in get(g, "/admin/console/requests")["requests"]}
    leg = rows["req_legacy0001"]
    assert leg["outcome"] == "completed_legacy" and leg["outcome_class"] == "other" and leg["evidence_kind"] == "heuristic" and leg["answer_ms"] is None and leg["flags"] == []
    assert rows["req_garbled"]["outcome_class"] == "other" and rows["req_garbled"]["chosen"] is None
    assert [r["request_id"] for r in get(g, "/admin/console/requests", **{"class": "other"})["requests"]] == ["req_garbled", "req_legacy0001"]
    x = get(g, "/admin/console/requests/req_legacy0001")
    assert x["happened"]["class_label"] == "Other" and "no description for" in x["happened"]["meaning"] and x["happened"]["measured"] == {}
    assert "No timing was recorded" in x["happened"]["timing_note"] and x["happened"]["response"] == [], "no claim about tool calls for a record that has none"
    assert x["chosen"]["quality"]["kind"] == "heuristic" and "time_estimate" not in x["chosen"] and "research" not in x["chosen"]
    nr = "not recorded"  # WO 1.6 fields the 0.1-era record predates: said so, never guessed
    assert x["asked"]["needs"] == ["tool support"] and x["excluded"] == [{"deployment": "ollama/tiny:1b", "reasons": ["context too small"], "remedies": nr, "locality": nr, "capabilities": nr}]
    assert x["pinning"]["failover_allowed"] == nr and x["pinning"]["pin_reason"] == nr and x["pinning"]["failover_note"] == nr and x["locality"] == {"mode": nr}
    assert x["chosen"]["locality"] == nr and x["chosen"]["capabilities"] == nr
    assert get(g, "/admin/console/requests/req_garbled")["why"] == ["No deployment was chosen."]
    t = get(g, "/admin/console/dashboard")["traffic"]
    assert t["by_class"]["other"] == 2 and t["by_outcome"]["completed_legacy"] == 1


# --------------------------------------------------------------------------- #
# WO 1.6: blockers, remedies, pinning, locality and capability evidence, from the record alone
# --------------------------------------------------------------------------- #
CANARY = "canary-WO16-must-never-surface-7f3a"
KINDS = set(ac.CAPABILITY_EVIDENCE)


def _tool_follow_up(g, *, canary: str = "", first_body: dict | None = None):
    """Start a tool round trip on the deployment ``auto`` picks, then send its follow-up. ``canary`` is put
    in every content field the follow-up has (system, user, tool arguments, tool result) and in no
    identifier or tool name. Returns the first answer's tool calls and the follow-up's body."""
    body = first_body or {"model": "auto", "messages": [{"role": "user", "content": f"look this up {canary}"}], "tools": TOOLS}
    r1 = g.client.post("/v1/chat/completions", json=body)
    assert r1.status_code == 200, r1.text
    calls = r1.json()["choices"][0]["message"]["tool_calls"]
    sent = [{**c, "function": {**c["function"], "arguments": json.dumps({"q": f"search for {canary}"})}} for c in calls]
    msgs = [
        {"role": "system", "content": f"you are helpful {canary}"},
        {"role": "user", "content": f"look this up {canary}"},
        {"role": "assistant", "content": None, "tool_calls": sent},
        {"role": "tool", "tool_call_id": calls[0]["id"], "content": f"result: {canary}"},
    ]
    return calls, {"model": "auto", "messages": msgs, "tools": TOOLS}


def test_a_tool_follow_up_explains_its_pin_failover_locality_and_capability_evidence(g):
    _, follow = _tool_follow_up(g)
    r = g.client.post("/v1/chat/completions", json=follow)
    assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == CODER
    rid = r.headers["x-modelsaar-request-id"]
    rec = g.decision(rid)
    # The invariant, on the stored record: a tool follow-up is pinned and may not fail over.
    assert rec["failover_allowed"] is False and rec["pin_reason"] == "tool_round_trip" and rec["affinity"]["tool_round_trip"] == CODER
    x = get(g, f"/admin/console/requests/{rid}")
    p = x["pinning"]
    assert p["failover_allowed"] is False and p["pin_reason"] == "tool_round_trip" and p["pinned_deployment"] == CODER
    assert p["failover_note"] == rec["failover_note"] == "tool round trip in progress; cross-model handover refused"
    assert "tool round trip" in p["reasons"]["tool_round_trip"]
    assert x["locality"] == {"mode": "local_only"} and x["chosen"]["locality"] == "local"
    assert x["chosen"]["capabilities"] == rec["deployment_facts"][CODER]["capabilities"]
    tools = x["chosen"]["capabilities"]["tools"]
    assert tools["value"] == "supported" and tools["evidence"] == "runtime claim", "Ollama's /api/show list is the runtime's claim, not a catalogue card or a probe"
    assert set(x["capability_evidence"]) == KINDS >= {"probe", "operator", "catalogue", "unknown"}
    for v in [x["chosen"], *x["alternatives"]]:
        assert v["locality"] in ("local", "remote", "unknown") and all(c["evidence"] in KINDS for c in v["capabilities"].values())


def test_a_refusal_explains_every_blocker_and_remedy_and_the_422_body_is_unchanged(g):
    img = [{"type": "text", "text": "what is this"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
    r = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": img}]})
    assert r.status_code == 422
    err = r.json()["error"]["modelsaar"]
    rec = g.decision(err["request_id"])
    # The client contract: blockers are the record's exclusions, remedies its de-duplicated list.
    assert err["blockers"] == rec["exclusions"] and err["remedies"] == rec["remedies"] and isinstance(err["remedies"], list)
    assert "exclusion_remedies" not in err and "deployment_facts" not in err
    x = get(g, f"/admin/console/requests/{err['request_id']}")
    assert {e["deployment"] for e in x["excluded"]} == set(err["blockers"]) >= {CODER, SCOUT}
    for e in x["excluded"]:
        assert e["reasons"] == err["blockers"][e["deployment"]], "blockers verbatim"
        assert e["remedies"] == rec["exclusion_remedies"][e["deployment"]] and set(e["remedies"]) <= set(err["remedies"]), "remedies verbatim, per deployment"
    assert sorted({m for e in x["excluded"] for m in e["remedies"]}) == err["remedies"] == x["remedies"]
    by = {e["deployment"]: e for e in x["excluded"]}
    assert any("vision" in m for m in by[CODER]["reasons"]) and by[CODER]["remedies"], "an exclusion with a remedy shows it"
    vis = by[CODER]["capabilities"]["vision"]
    assert vis["value"] != "supported" and vis["evidence"] in KINDS and by[CODER]["locality"] == "local"
    assert x["locality"] == {"mode": "local_only"} and x["pinning"]["failover_allowed"] is True and x["pinning"]["pin_reason"] == "none"


def test_a_locality_exclusion_names_the_mode_the_deployment_and_the_remedy():
    f = FakeBackend([
        FakeModel("coder:32b", ["completion", "tools"], 32768, parameter_size="32B", loaded=True),
        FakeModel("relay:120b", ["completion", "tools"], 131072, parameter_size="120B", remote=True),
    ])  # fmt: skip
    f.start()
    g = start(f)
    try:
        rid = ask(g, "hello there")
        rec = g.decision(rid)
        remote = next(d for d in rec["exclusions"] if d.endswith("relay:120b"))
        assert rec["locality_mode"] == "local_only" and rec["chosen"] == CODER
        x = get(g, f"/admin/console/requests/{rid}")
        e = next(e for e in x["excluded"] if e["deployment"] == remote)
        assert e["locality"] == "remote" and any("local" in m for m in e["reasons"]), e
        assert e["remedies"] == rec["exclusion_remedies"][remote] and e["remedies"] and any("allow_remote" in m or "local" in m for m in e["remedies"])
        assert x["locality"] == {"mode": "local_only"} and x["chosen"]["locality"] == "local"
        assert not any(c["deployment"] == remote for c in rec["candidates"]), "nothing remote is ranked under local_only"
    finally:
        g.gw.stop()
        f.stop()


def test_a_broken_tool_round_trip_is_recorded_pinned_with_failover_refused(g):
    """Regression: the follow-up whose deployment no longer qualifies is refused, and its record must not
    claim that failover was allowed (it used to keep the default ``failover_allowed=True``)."""
    _, follow = _tool_follow_up(g)
    dep = g.router.registry.get(CODER)
    dep.enabled = False
    try:
        r = g.client.post("/v1/chat/completions", json=follow)
    finally:
        dep.enabled = True
    assert r.status_code == 422 and "cross-model handover" in r.json()["error"]["message"]
    rid = r.json()["error"]["modelsaar"]["request_id"]
    rec = g.decision(rid)
    assert rec["outcome"] == "affinity_broken" and rec["affinity"]["tool_round_trip"] == CODER
    assert rec["failover_allowed"] is False and rec["pin_reason"] == "tool_round_trip" and "handover refused" in rec["failover_note"]
    p = get(g, f"/admin/console/requests/{rid}")["pinning"]
    assert p["failover_allowed"] is False and p["pin_reason"] == "tool_round_trip" and p["pinned_deployment"] == CODER


def test_a_canary_in_every_content_field_reaches_no_explanation_route(g):
    """The canary is in system, user, tool-argument and tool-result content, never in a model name, a
    tool name or an identifier. It must not appear in any console or raw admin response, for a request
    that was answered and one that was refused (422), stored or dry-run."""
    _, follow = _tool_follow_up(g, canary=CANARY)
    ok = g.client.post("/v1/chat/completions", json=follow)
    assert ok.status_code == 200
    img = [{"type": "text", "text": f"what is this {CANARY}"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
    refused_body = {"model": "auto", "messages": [{"role": "system", "content": f"be brief {CANARY}"}, {"role": "user", "content": img}]}
    bad = g.client.post("/v1/chat/completions", json=refused_body)
    assert bad.status_code == 422 and CANARY not in bad.text
    rids = [ok.headers["x-modelsaar-request-id"], bad.json()["error"]["modelsaar"]["request_id"]]
    texts = [g.admin.get("/admin/console/requests").text, g.admin.get("/admin/decisions").text]
    for rid in rids:
        texts += [g.admin.get(f"/admin/console/requests/{rid}").text, g.admin.get(f"/admin/decisions/{rid}").text]
    for body in (follow, refused_body):
        texts += [g.admin.post("/admin/console/explain", json=body).text, g.admin.post("/admin/explain", json=body).text]
    assert len(texts) == 10 and all(CANARY not in t for t in texts)
    assert all(json.loads(t) for t in texts), "every route answered with JSON"
    # The routes do carry the new metadata, so the absence of the canary is not the absence of an answer.
    raw = json.loads(texts[-1])  # raw /admin/explain of the refused body
    assert raw["locality_mode"] == "local_only" and set(raw["exclusion_remedies"]) == set(raw["exclusions"]) and raw["deployment_facts"]
    stored = json.loads(texts[3])  # /admin/decisions/{id} of the answered follow-up
    assert stored["pin_reason"] == "tool_round_trip" and stored["failover_allowed"] is False and CODER in stored["deployment_facts"]
    dry = json.loads(texts[-4])  # /admin/console/explain of the follow-up (dry run)
    assert dry["locality"] == {"mode": "local_only"} and dry["chosen"]["capabilities"]["tools"]["evidence"] in KINDS


def test_hand_built_embedding_blockers_carry_their_remedy_per_deployment(backend):
    """The embeddings route builds three blockers itself, outside the eligibility filter: a contract member
    that is not discovered, a dimension mismatch, and an identity mismatch. Each excluded deployment's
    remedy is recorded verbatim; the flat list (and so the 422 body) is what it was."""
    from modelsaar.config import EmbeddingContract
    from modelsaar.routing.router import EMBED_CONTRACT_REMEDY, EMBED_IDENTITY_REMEDY

    emb, missing = "ollama/embed:0.6b", "ollama/not-here:1b"
    g = start(backend, embeddings=(EmbeddingContract(alias="docs", deployments=(emb, missing), dimensions=16),))
    try:
        r = g.client.post("/v1/embeddings", json={"model": "docs", "input": ["a"]})
        assert r.status_code == 422, r.text
        err = r.json()["error"]["modelsaar"]
        rec = g.decision(err["request_id"])
        assert rec["exclusions"] == {missing: ["deployment not discovered"], emb: ["embedding dimensions 8 differ from contract 16"]}
        assert rec["exclusion_remedies"] == {missing: [EMBED_CONTRACT_REMEDY], emb: [EMBED_CONTRACT_REMEDY]}
        assert err["remedies"] == rec["remedies"] == [EMBED_CONTRACT_REMEDY] and err["blockers"] == rec["exclusions"], "flat list and 422 body unchanged"
        x = get(g, f"/admin/console/requests/{err['request_id']}")
        assert {e["deployment"]: e["remedies"] for e in x["excluded"]} == rec["exclusion_remedies"]
        assert {e["deployment"]: e["locality"] for e in x["excluded"]} == {missing: "not recorded", emb: "local"}, "an undiscovered member has no registry facts"
    finally:
        g.gw.stop()
    f = FakeBackend([
        FakeModel("embed:0.6b", ["embedding"], 2048, parameter_size="0.6B", embedding_dimensions=8, loaded=False, store_digest="sha256:" + "a" * 64),
        FakeModel("embed-twin:0.6b", ["embedding"], 2048, parameter_size="0.6B", embedding_dimensions=8, loaded=True, store_digest="sha256:" + "b" * 64),
    ])  # fmt: skip
    f.start()
    twin = "ollama/embed-twin:0.6b"
    g = start(f, embeddings=(EmbeddingContract(alias="docs", deployments=(emb, twin), dimensions=8),))
    try:
        r = g.client.post("/v1/embeddings", json={"model": "docs", "input": ["a"]})
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == emb, r.text
        rec = g.decision(r.headers["x-modelsaar-request-id"])
        assert "identity" in " ".join(rec["exclusions"][twin]) and rec["exclusion_remedies"] == {twin: [EMBED_IDENTITY_REMEDY]}
        assert EMBED_IDENTITY_REMEDY in rec["remedies"]
        e = next(e for e in get(g, f"/admin/console/requests/{rec['request_id']}")["excluded"] if e["deployment"] == twin)
        assert e["remedies"] == [EMBED_IDENTITY_REMEDY] and e["reasons"] == rec["exclusions"][twin]
    finally:
        g.gw.stop()
        f.stop()


def test_role_route_image_blockers_carry_the_vision_remedy_only_where_it_applies():
    """OCR (``route_role``) and decision models (``route_decisions``) build their image blocker by hand.
    Unsupported vision gets the eligibility filter's remedy verbatim, and the flat list keeps its old text.
    Unknown vision gets an empty list: no deployment-specific remedy, since ``modelsaar probe`` probes only
    generative deployments."""
    import base64

    from modelsaar.routing.eligibility import unsupported_remedy

    f = FakeBackend([
        FakeModel("coder:32b", ["completion", "tools"], 32768, parameter_size="32B", loaded=True),
        FakeModel("ocr:3b", ["completion"], 8192, parameter_size="3B", loaded=True),
        FakeModel("dec:9b", ["decision"], 8192, parameter_size="9B", loaded=True, decides="bug"),
    ])  # fmt: skip
    f.start()
    ocr, dm = "ollama/ocr:3b", "ollama/dec:9b"
    g = start(f, deployments=(DeploymentOverride(backend="ollama", model="ocr:3b", role="ocr"),))
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64).decode()
    decide = {"model": "auto", "state": "Checkout returns 500.", "questions": {"label": {"type": "choice", "instructions": "Which label fits?", "criteria": {"bug": "Errors", "billing": "Payments"}}}, "images": [png]}
    try:
        for path, body, dep in (("/v1/ocr", {"model": "auto", "image": "data:image/png;base64," + png}, ocr), ("/v1/decisions", decide, dm)):
            for value in ("unsupported", "unknown"):
                d = g.router.registry.get(dep)
                if value == "unknown":
                    d.capabilities.pop("vision", None)
                assert d.cap("vision") == value
                r = g.client.post(path, json=body)
                assert r.status_code == 422, (path, r.text)
                err = r.json()["error"]["modelsaar"]
                rec = g.decision(err["request_id"])
                assert rec["exclusions"][dep][0].startswith(("request carries an image;", "request carries images;")) and f"vision is {value}" in rec["exclusions"][dep][0]
                want = [unsupported_remedy("vision")] if value == "unsupported" else []
                assert rec["exclusion_remedies"][dep] == want, (path, value)
                assert unsupported_remedy("vision") not in rec["remedies"] and err["remedies"] == rec["remedies"], "the flat list and 422 body are unchanged"
                e = next(e for e in get(g, f"/admin/console/requests/{err['request_id']}")["excluded"] if e["deployment"] == dep)
                assert e["remedies"] == want and e["capabilities"] == {"vision": {"value": value, "evidence": "runtime claim" if value == "unsupported" else "unknown"}}
    finally:
        g.gw.stop()
        f.stop()


def test_every_excluded_deployment_has_a_remedy_entry_even_without_a_remedy():
    """``exclusion_remedies`` has a key for every excluded deployment; an empty list means the exclusion
    carries no deployment-specific remedy (never that it was not recorded)."""
    from modelsaar.routing.decision import Decision

    class _Reg:
        def get(self, _):
            return None

    class _Sec:
        locality_mode = "local_only"

    r = type("R", (), {"registry": _Reg(), "cfg": type("C", (), {"security": _Sec()})()})()
    from modelsaar.routing.router import Router

    dec = Decision(exclusions={"a": ["x"], "b": ["y"]}, exclusion_remedies={"a": ["fix a"]})
    Router.annotate(r, dec)
    assert dec.exclusion_remedies == {"a": ["fix a"], "b": []} and dec.locality_mode == "local_only"
    x = ac.explain(dec.as_dict())
    assert [e["remedies"] for e in x["excluded"]] == [["fix a"], []]


@pytest.mark.parametrize(
    "evidence, kind",
    [("measured:20", "measured"), ("measured:5 (blend: coding=measured:5)", "measured"), ("learned:v3:40", "learned"), ("measured-other-task:12", "borrowed"),
     ("prior:catalogue", "prior"), ("prior-general:operator", "prior"), ("uncalibrated:size-heuristic", "heuristic"), ("uncalibrated", "heuristic"), ("", "unknown"), (None, "unknown")],
)  # fmt: skip
def test_a_prior_is_never_labelled_as_a_measurement(evidence, kind):
    got, words = ac.evidence_kind(evidence)
    assert got == kind and words
    if kind in ("prior", "heuristic", "borrowed"):
        assert "measured on this installation" not in words


def test_the_dry_run_explains_without_dispatching_or_storing(g, backend):
    n, before = len(backend.requests), len(get(g, "/admin/console/requests")["requests"])
    r = g.admin.post("/admin/console/explain", json={"model": "auto", "messages": [{"role": "user", "content": f"do deep web research on {PRIVATE}"}]})
    x = r.json()
    assert r.status_code == 200 and x["happened"]["class"] == "dry_run" and x["asked"]["task"] == "research" and x["chosen"]["deployment"] == CODER
    assert PRIVATE not in r.text and len(backend.requests) == n and len(get(g, "/admin/console/requests")["requests"]) == before
    assert g.admin.post("/admin/console/explain", json={"model": "auto"}).status_code == 400
    assert httpx.post(g.url + "/admin/console/explain", json={"model": "auto", "messages": []}).status_code == 403


def test_a_dry_run_asks_no_tokenizer_and_no_classifier_and_leaves_no_record():
    """A live request near a context limit asks the runtime's tokenizer, and an ambiguous one asks the
    classifier: both receive request text. A dry run does neither, says so, and stores nothing — also when
    the request would be refused, which a live request records."""
    from modelsaar.config import Capabilities, ClassifierConfig, DeclaredModel, RoutingConfig

    fake = FakeBackend([FakeModel("small:1b", ["completion", "tools"], 8192, parameter_size="1B", loaded=True)])
    fake.start()
    g = start(
        fake,
        backends=(BackendConfig(id="oai", type="openai_compatible", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool",
                                models=(DeclaredModel(name="small:1b", context_length=8192, capabilities=Capabilities(tools="supported")),)),),
        deployments=(), routing=RoutingConfig(classifier=ClassifierConfig(enabled=True, backend="oai", model="small:1b", only_when_ambiguous=False)),
    )  # fmt: skip
    try:
        body = {"model": "auto", "messages": [{"role": "user", "content": "word " * 700 + PRIVATE}], "max_tokens": 3000}
        # The control: the same body as a live request does reach both.
        assert g.client.post("/v1/chat/completions", json=body).status_code == 200
        assert len(fake.tokenize_requests) == 1 and len(fake.requests) == 2, "tokenizer asked, classifier asked, then the answer"
        fake.tokenize_requests.clear()
        fake.requests.clear()
        stored = g.router.store.count_decisions(0)
        r = g.admin.post("/admin/console/explain", json=body)
        x = r.json()
        assert r.status_code == 200 and x["happened"]["class"] == "dry_run" and x["chosen"]["deployment"] == "oai/small:1b"
        assert fake.tokenize_requests == [] and fake.requests == [], "nothing left the gateway"
        assert g.router.store.count_decisions(0) == stored and PRIVATE not in r.text
        assert "no tokenizer endpoint and no classifier was asked" in x["dry_run"]["note"]
        d = x["dry_run"]["differences"]
        assert len(d) == 2 and "tokenizer endpoint for oai/small:1b" in d[0] and "close to a context limit" in d[0] and "classifier" in d[1]
        assert x["record"]["classifier"] == {"used": False, "status": "skipped", "note": "dry run: the classifier receives an excerpt of the message, so it was not asked"}
        assert "requirements_note" not in x["record"] or "tokenizer counts used" not in x["record"]["requirements_note"]
        # Closer to the limit the gateway's estimate alone says "too long" where the tokenizer says it fits:
        # the dry run reports its own verdict and names the step that could change it.
        tight = {**body, "messages": [{"role": "user", "content": "word " * 1400}], "max_tokens": 6000}
        assert g.client.post("/v1/chat/completions", json=tight).status_code == 200
        fake.tokenize_requests.clear()
        fake.requests.clear()
        stored = g.router.store.count_decisions(0)
        x = g.admin.post("/admin/console/explain", json=tight).json()
        assert x["happened"]["class"] == "refused" and "may be judged differently" in x["dry_run"]["differences"][0] and fake.tokenize_requests == []
        # A dry run that would be refused: explained, not recorded.
        r = g.admin.post("/admin/console/explain", json={"model": "auto", "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}]})
        assert r.json()["happened"]["class"] == "refused" and r.json()["dry_run"]["note"] and g.router.store.count_decisions(0) == stored
        r = g.admin.post("/admin/console/explain", json={"model": "no-such-model", "messages": [{"role": "user", "content": "hi"}]})
        assert r.json()["happened"]["outcome"] == "unknown_model" and g.router.store.count_decisions(0) == stored
        assert fake.tokenize_requests == [] and fake.requests == []
        # A dry run with nothing to skip lists no difference.
        x = g.admin.post("/admin/console/explain", json={"model": "oai/small:1b", "messages": [{"role": "user", "content": "hi"}]}).json()
        assert x["dry_run"]["differences"] == [d[1]] or x["dry_run"]["differences"] == []
    finally:
        g.gw.stop()
        fake.stop()


def test_console_bodies_are_read_incrementally_and_bounded(g, backend):
    """Both POST endpoints stop reading at their limit: a declared length is refused unread, and a chunked
    upload (no length) is cut off as soon as it passes the limit."""

    def chunks(total, piece=1024):
        sent = 0
        yield b'{"changes": {"x": "'
        while sent < total:
            yield b"a" * piece
            sent += piece
        yield b'"}}'

    h = {"content-type": "application/json"}
    small = ac.SETTINGS_BODY_MAX
    for op in ("apply", "undo"):
        r = g.admin.post(f"/admin/console/settings/{op}", content=chunks(small + 1), headers=h)
        assert r.status_code == 413 and r.json()["error"]["code"] == "request_too_large", (op, r.text)
        assert g.admin.post(f"/admin/console/settings/{op}", content=b"x" * (small + 1), headers=h).status_code == 413
    assert g.admin.post("/admin/console/settings/apply", content=chunks(small - 4096), headers=h).status_code == 400, "under the limit it is read and then judged"
    # The explain endpoint and a preview (which may carry a sample request) are bounded by the server's request limit.
    gw = start(backend, server={"max_request_bytes": 100_000})
    try:
        assert gw.admin.post("/admin/console/explain", content=chunks(120_000), headers=h).status_code == 413
        assert gw.admin.post("/admin/console/explain", content=chunks(60_000), headers=h).status_code == 400
        assert gw.admin.post("/admin/console/settings/preview", content=chunks(100_000 + small + 1), headers=h).status_code == 413
        assert gw.admin.post("/admin/console/settings/preview", content=chunks(120_000), headers=h).status_code == 400
        assert gw.admin.post("/admin/console/explain", content=b"[1, 2]", headers=h).status_code == 400
        assert gw.admin.post("/admin/console/explain", content=b"{nope", headers=h).status_code == 400
    finally:
        gw.gw.stop()


def measure(g, dep_id, searched, supported, trials=20):
    dep = g.router.registry.get(dep_id)
    doc = {"research_measurement": 1, "deployment": dep_id, "fingerprint": dep.fingerprint, "measured_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 86400)),
           "counts": {"trials": trials, "search_executed": searched, "claims_checked": 100, "claims_supported": supported}}  # fmt: skip
    g.router.store.save_measurement(dep_id, dep.fingerprint, rs.parse_file(doc).measurement())


def test_equal_measured_quality_says_which_estimates_decided(g):
    """Two deployments with the same imported research counts have the same quality. The explanation says
    in one sentence that quality did not decide and which operational estimates did."""
    measure(g, CODER, 19, 92)
    measure(g, SCOUT, 19, 92)
    g.refresh()
    x = g.admin.post("/admin/console/explain", json={"model": "auto", "messages": [{"role": "user", "content": "do deep web research on Bitcoin"}]}).json()
    chosen, other = x["chosen"], x["alternatives"][0]
    assert chosen["quality"]["value"] == other["quality"]["value"] == 0.874 and chosen["quality"]["kind"] == other["quality"]["kind"] == "measured"
    assert chosen["deployment"] == SCOUT, "the smaller model: lower estimated latency and memory footprint"
    tie = [w for w in x["why"] if "same quality figure" in w]
    assert len(tie) == 1 and other["tie"] == tie[0]
    t = tie[0]
    assert t.startswith(f"{CODER} has the same quality figure (0.874), so quality did not decide between them: {SCOUT} came first on operational estimates made before dispatch")
    lat = (chosen["estimates"]["latency_cost"]["value"], other["estimates"]["latency_cost"]["value"])
    assert lat[0] < lat[1] and f"a lower latency cost ({lat[0]:g} against {lat[1]:g}; a parameter-count heuristic)" in t
    assert "loading cost" not in t and t.endswith("heuristic)."), "both are loaded: an equal estimate is not named; one sentence"
    # Different quality: no such sentence; quality is the explanation.
    measure(g, CODER, 4, 85)
    g.refresh()
    x = g.admin.post("/admin/console/explain", json={"model": "auto", "messages": [{"role": "user", "content": "do deep web research on Bitcoin"}]}).json()
    assert not any("same quality figure" in w for w in x["why"]) and "tie" not in x["alternatives"][0]


def test_the_tie_sentence_covers_every_shape():
    def cand(name, q, lat, res, over, aff=0.0):
        return ac._cand_view({"deployment": name, "quality": q, "evidence": "measured", "latency_cost": lat, "residency_cost": res, "overhead_cost": over, "affinity_adjust": aff, "score": 0, "notes": ["latency:measured", "load:measured"]}, 1)

    a = cand("x/a", 0.8, 0.2, 0.0, 0.5)
    assert ac._tie_sentence(a, cand("x/b", 0.7, 0.9, 0.9, 0.9)) is None, "quality differs"
    t = ac._tie_sentence(a, cand("x/b", 0.8, 0.2, 0.0, 0.5))
    assert "every recorded operational estimate is equal as well" in t and "order of the registry" in t
    t = ac._tie_sentence(a, cand("x/b", 0.8, 0.6, 0.4, 0.1))
    assert "x/a came first" in t and "a lower latency cost (0.2 against 0.6; measured by a probe)" in t and "a lower loading cost (0 against 0.4; whether the model is already loaded)" in t
    assert "x/b has a lower memory-footprint cost (0.1 against 0.5" in t and "weighed less under this profile" in t
    t = ac._tie_sentence(cand("x/a", 0.8, 0.2, 0.0, 0.5, aff=0.05), cand("x/b", 0.8, 0.2, 0.0, 0.5, aff=-0.05))
    assert "the session's affinity (+0.05 against -0.05)" in t
    t = ac._tie_sentence(a, cand("x/b", 0.8, 0.1, 0.0, 0.5))
    assert "x/b has a lower latency cost (0.1 against 0.2" in t and "yet x/a is first" in t
    legacy = ac._cand_view({"deployment": "x/old"}, 2)
    assert ac._tie_sentence(a, legacy) is None, "a record without figures claims nothing"


# --------------------------------------------------------------------------- #
# Dashboard
# --------------------------------------------------------------------------- #
def test_the_dashboard_reports_health_traffic_and_deployments_with_their_coverage(g, backend):
    for _ in range(3):
        ask(g)
    with g.client.stream("POST", "/v1/chat/completions", json={"model": "auto", "stream": True, "messages": [{"role": "user", "content": "hello"}]}) as s:
        b"".join(s.iter_bytes())
    g.admin.post("/admin/console/explain", json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]})
    d = get(g, "/admin/console/dashboard", window="1h")
    h = d["health"]
    assert h["status"] == "ok" and h["reasons"] == [] and h["generative"] == {"total": 2, "healthy": 2} and "no inference is run to check health" in h["basis"]
    assert h["backends"] == [{"id": "ollama", "type": "ollama", "deployments": 3, "healthy": 3, "last_error": "", "circuit": "closed"}]
    gw = d["gateway"]
    assert gw["revision"]["version"] and gw["revision"]["basis"] and gw["config_hash"] == g.router.cfg.config_hash and gw["since_start"]["requests_total"] >= 4
    assert gw["revision"]["commit"] is None or len(gw["revision"]["commit"]) == 40
    t = d["traffic"]
    assert t["window"] == "1h" and t["decision_log_enabled"] is True and t["records"] == t["scanned"] == 4 and t["truncated"] is False
    assert t["counted"] == 4 and t["by_class"] == {"answered": 4} and t["failures"] == 0 and t["failure_rate"] == 0.0
    assert t["latency"]["answer_ms"]["n"] == 4 and t["latency"]["first_byte_ms"]["n"] == 1 and t["latency"]["routing_ms"]["n"] == 4, "a complete stream has both a first byte and an end"
    assert t["latency_coverage"]["answered"] == 4 and t["latency_coverage"]["with_timing"] == 4 and t["by_deployment"] == {CODER: {"requests": 4, "answered": 4, "failed": 0}}
    assert "not a failure of a model" in t["definitions"]["failures"]
    dep = {x["id"]: x for x in d["deployments"]}
    c = dep[CODER]
    assert c["healthy"] and c["context"]["tokens"] == 32768 and c["context"]["source"] and c["residency"]["loaded"] is True and c["residency"]["observed_age_s"] is not None
    assert c["queue"]["pool"] == {"active": 0, "waiting": 0, "uncertain": 0, "limit": 2} and c["observed_latency"]["total_samples"] == 3
    assert c["quality_evidence"] == {"measured_tasks": [], "prior": True, "prior_source": "operator"} and c["research"]["status"] == "missing"
    assert dep["ollama/embed:0.6b"]["role"] == "embedding" and "research" not in dep["ollama/embed:0.6b"]
    assert d["aliases"]["auto"]["deployments"] and g.admin.get("/admin/console/dashboard", params={"window": "1y"}).status_code == 400
    # A backend that fails shows up as failures and as health, and a refusal is not counted as a failure.
    backend.models["coder:32b"].behaviour = backend.models["scout:14b"].behaviour = "error_500"
    g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": "hello"}]})
    backend.models["coder:32b"].behaviour = backend.models["scout:14b"].behaviour = "ok"
    g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}]})
    t = get(g, "/admin/console/dashboard", window="24h")["traffic"]
    assert t["by_class"] == {"answered": 4, "backend_failed": 1, "refused": 1} and t["failures"] == 1 and t["counted"] == 6 and t["failure_rate"] == round(1 / 6, 4)


def test_the_dashboard_says_when_it_has_nothing_to_count(backend):
    from modelsaar.config import ObservabilityConfig

    g = start(backend, observability=ObservabilityConfig(decision_log=False, retention_days=1))
    try:
        ask(g)
        t = get(g, "/admin/console/dashboard", window="7d")["traffic"]
        assert t["records"] == 0 and t["failure_rate"] is None and t["decision_log_enabled"] is False
        assert any("decision_log is off" in n for n in t["notes"]) and any("kept for 1 days, less than this window" in n for n in t["notes"])
        assert get(g, "/admin/console/requests")["decision_log"]["enabled"] is False
    finally:
        g.gw.stop()


def test_health_degrades_and_says_why(g, backend):
    backend.stop()
    g.refresh()
    h = get(g, "/admin/console/dashboard")["health"]
    assert h["status"] == "down" and any("no generative deployment is healthy" in r for r in h["reasons"]) and any("last discovery refresh reported" in r for r in h["reasons"])


class Dist:
    """Installation metadata as importlib.metadata presents it: ``direct_url.json`` and where files live."""

    def __init__(self, direct, site):
        self.direct, self.site = direct, site

    def read_text(self, name):
        return json.dumps(self.direct) if self.direct is not None and name == "direct_url.json" else None

    def locate_file(self, path):
        return self.site / path


GX10_URL = "https://github.com/gopalasubramanium/modelsaar/archive/1b28303fd58c20e1f325e647679624aebb50943f.tar.gz"


def test_the_running_revision_is_only_claimed_when_it_can_be_proven(tmp_path):
    site = tmp_path / "site-packages"
    pkg = site / "modelsaar"
    pkg.mkdir(parents=True)
    rev = lambda direct, where=site, loaded=pkg: ac.revision_info(loaded, Dist(direct, where))  # noqa: E731
    # A wheel or an sdist: no commit anywhere. The console says so instead of guessing.
    info = rev(None)
    assert info["commit"] is None and "no commit is recorded" in info["basis"] and info["version"]
    # pip recorded a VCS commit.
    info = rev({"url": "https://github.com/x/y", "vcs_info": {"vcs": "git", "commit_id": "a" * 40}})
    assert info["commit"] == "a" * 40 and "recorded by pip" in info["basis"]
    assert rev({"url": "https://github.com/x/y", "vcs_info": {"vcs": "git", "commit_id": "main"}})["commit"] is None, "a branch name is not a commit"
    # The installer's path, exactly as pip records it on the GX10: an archive of the canonical repository at
    # one full SHA, and no vcs_info.
    info = rev({"url": GX10_URL, "archive_info": {}})
    assert info["commit"] == "1b28303fd58c20e1f325e647679624aebb50943f" and "canonical repository's archive" in info["basis"]
    # Metadata of another installation proves nothing about the code that is loaded (two installations on the path).
    elsewhere = tmp_path / "other" / "site-packages"
    for direct in ({"url": GX10_URL, "archive_info": {}}, {"url": "https://github.com/x/y", "vcs_info": {"vcs": "git", "commit_id": "a" * 40}}):
        info = rev(direct, where=elsewhere)
        assert info["commit"] is None and "different installation" in info["basis"]


@pytest.mark.parametrize("url", [
    GX10_URL.replace("gopalasubramanium/modelsaar", "someone-else/modelsaar"),                # another repository
    GX10_URL.replace("gopalasubramanium/modelsaar", "gopalasubramanium/modelsaar-fork"),
    GX10_URL.replace("1b28303fd58c20e1f325e647679624aebb50943f", "main"),                       # a branch moves
    GX10_URL.replace("1b28303fd58c20e1f325e647679624aebb50943f", "refs/tags/v1.0.0"),           # a tag can be moved
    GX10_URL.replace("1b28303fd58c20e1f325e647679624aebb50943f", "1b28303"),                    # not a full SHA
    GX10_URL.replace("1b28303fd58c20e1f325e647679624aebb50943f", "1B28303FD58C20E1F325E647679624AEBB50943F"),
    GX10_URL.replace(".tar.gz", ".zip"), GX10_URL + "?x=1", GX10_URL + "#frag", GX10_URL.replace("https://", "http://"),
    GX10_URL.replace("github.com", "github.com.example.org"), GX10_URL.replace("https://github.com", "https://user@github.com"),
    "https://example.org/mirror/" + GX10_URL, GX10_URL + "\n", "",
])  # fmt: skip
def test_only_the_canonical_archive_of_a_full_sha_names_a_commit(tmp_path, url):
    pkg = tmp_path / "site-packages" / "modelsaar"
    pkg.mkdir(parents=True)
    info = ac.revision_info(pkg, Dist({"url": url, "archive_info": {}}, pkg.parent))
    assert info["commit"] is None and "does not name an immutable commit" in info["basis"]


def test_a_checkout_shows_its_own_head_whatever_other_metadata_says(tmp_path):
    repo = tmp_path / "repo"
    pkg = repo / "src" / "modelsaar"
    pkg.mkdir(parents=True)
    (repo / ".git" / "refs" / "heads").mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (repo / ".git" / "refs" / "heads" / "main").write_text("b" * 40 + "\n")
    # Editable metadata from a second installation that points at an unrelated checkout: not trusted. The
    # loaded code's own checkout is what is read.
    unrelated = tmp_path / "unrelated"
    (unrelated / ".git").mkdir(parents=True)
    (unrelated / ".git" / "HEAD").write_text("d" * 40 + "\n")
    stray = Dist({"url": unrelated.as_uri(), "dir_info": {"editable": True}}, tmp_path / "venv" / "site-packages")
    info = ac.revision_info(pkg, stray)
    assert info["commit"] == "b" * 40 and "loaded code runs from" in info["basis"] and "uncommitted changes" in info["basis"]
    assert ac.revision_info(pkg, Dist({"url": GX10_URL, "archive_info": {}}, tmp_path / "venv" / "site-packages"))["commit"] == "b" * 40
    # Through packed-refs, and a detached HEAD.
    (repo / ".git" / "refs" / "heads" / "main").unlink()
    (repo / ".git" / "packed-refs").write_text("# pack-refs\n" + "c" * 40 + " refs/heads/main\n")
    assert ac.revision_info(pkg, stray)["commit"] == "c" * 40
    (repo / ".git" / "HEAD").write_text("e" * 40 + "\n")
    assert ac.revision_info(pkg, stray)["commit"] == "e" * 40
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/gone\n")
    info = ac.revision_info(pkg, stray)
    assert info["commit"] is None and "could not be read" in info["basis"]
    # Loaded code that is no checkout, with that same stray editable metadata on the path: nothing is claimed.
    plain = tmp_path / "copy" / "modelsaar"
    plain.mkdir(parents=True)
    info = ac.revision_info(plain, stray)
    assert info["commit"] is None and "different installation" in info["basis"]
    # An editable install of a plain directory (no git): said as it is.
    info = ac.revision_info(plain, Dist({"url": (tmp_path / "copy").as_uri(), "dir_info": {"editable": True}}, tmp_path / "venv" / "site-packages"))
    assert info["commit"] is None and "not a git checkout" in info["basis"]


def test_this_process_reports_its_own_checkout():
    """Run from the repository (as CI does), the console shows the commit that is checked out."""
    info = ac.revision_info()
    root = Path(ac.__file__).resolve().parents[2]
    if (root / ".git").exists():
        assert info["commit"] and len(info["commit"]) == 40 and "checkout" in info["basis"]
    else:
        assert info["version"]


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def test_settings_show_the_effective_configuration_without_secrets(g):
    s = get(g, "/admin/console/settings")
    assert s["can_apply"] is True and s["in_sync"] is True and s["writable"] is True and s["blockers"] == [] and s["config_hash"] == g.router.cfg.config_hash
    eff = s["effective"]
    assert eff["backends"][0]["api_key"] == "[set — not shown]" and SECRET not in json.dumps(s)
    assert eff["server"]["admin_key_file"] == "keys/admin_key", "a path is not a secret"
    assert eff["routing"]["load"]["mode"] == "observe" and eff["routing"]["research"]["min_trials"] == 5, "defaults are shown, not only what the file sets"
    assert "config_path" not in eff and s["history"] == [] and s["can_undo"] is False and any("no restart is needed" in x for x in s["semantics"])
    keys = [e["key"] for e in s["editable"]]
    assert keys[:10] == [
        "routing.default_profile", "routing.replica_scheduling", "routing.load.mode", "routing.load.max_quality_drop", "routing.load.min_gain_ms",
        "routing.load.allow_cold", "routing.research.detect", "routing.research.min_trials", "routing.research.max_age_days", "routing.research.override_session_pin",
    ]  # fmt: skip
    assert all(k.startswith("aliases.") and k.endswith(".profile") for k in keys[10:]) and "aliases.auto.profile" in keys
    assert all(e["help"] and e["label"] and e["applies"].startswith("to new requests") for e in s["editable"])
    assert not any(part in k for k in keys for part in ("server", "security", "backends", "key", "host", "locality", "hosted_tools", "lifecycle")), "nothing about access, secrets or where requests may go is editable"
    mode = s["editable"][2]
    assert mode["value"] == "observe" and mode["default"] == "observe" and mode["choices"] == ["off", "observe", "prefer"]


@pytest.mark.parametrize(
    "changes, key, needle",
    [
        ({"security.locality_mode": "allow_remote"}, "security.locality_mode", "is not an editable setting"),
        ({"server.host": "0.0.0.0"}, "server.host", "is not an editable setting"),
        ({"backends": [{"id": "x", "base_url": "http://evil.example"}]}, "backends", "is not an editable setting"),
        ({"routing.load": {"mode": "prefer"}}, "routing.load", "is not an editable setting"),
        ({"aliases.new-alias.profile": "fast"}, "aliases.new-alias.profile", "is not an editable setting"),
        ({"routing.classifier.enabled": True}, "routing.classifier.enabled", "is not an editable setting"),
        ({"routing.load.mode": "turbo"}, "routing.load.mode", "must be one of off, observe, prefer"),
        ({"routing.load.mode": True}, "routing.load.mode", "must be one of"),
        ({"routing.load.max_quality_drop": 1.5}, "routing.load.max_quality_drop", "must be between 0 and 1"),
        ({"routing.load.max_quality_drop": "0.1"}, "routing.load.max_quality_drop", "must be a number"),
        ({"routing.load.allow_cold": 1}, "routing.load.allow_cold", "must be true or false"),
        ({"routing.research.min_trials": 0}, "routing.research.min_trials", "must be between 1 and 100000"),
        ({"routing.research.min_trials": 2.5}, "routing.research.min_trials", "must be a whole number"),
        ({"routing.research.max_age_days": float("1e9")}, "routing.research.max_age_days", "must be between"),
    ],
)
def test_only_allowlisted_settings_with_valid_values_are_accepted(g, changes, key, needle):
    for op in ("preview", "apply"):
        r = post(g, op, changes=changes, base_hash=g.router.cfg.config_hash, confirm=True)
        assert r.status_code == 400 and r.json()["error"]["code"] == "settings_invalid" and needle in r.json()["fields"][key], r.text
    assert g.router.cfg.config_hash == load_config(g.tmp / "config.yaml").config_hash, "nothing was written"


def test_preview_changes_nothing_and_apply_needs_confirmation_and_an_unchanged_configuration(g):
    before_text = (g.tmp / "config.yaml").read_text()
    h0 = g.router.cfg.config_hash
    changes = {"routing.load.mode": "prefer", "routing.load.min_gain_ms": 400, "routing.research.min_trials": 5}
    p = post(g, "preview", changes=changes).json()
    assert p["valid"] is True and p["can_apply"] is True and p["base_hash"] == h0 and p["writes"].startswith("nothing")
    assert [(c["key"], c["from"], c["to"]) for c in p["changes"]] == [("routing.load.mode", "observe", "prefer"), ("routing.load.min_gain_ms", 250.0, 400.0)], "an unchanged value is not a change"
    assert any("may now go to a deployment of comparable quality" in e for e in p["effects"]) and p["applies"].startswith("to new requests, immediately")
    assert (g.tmp / "config.yaml").read_text() == before_text and g.router.cfg.routing.load.mode == "observe" and not list(g.tmp.glob("config.yaml.bak-*"))
    assert post(g, "preview", changes={"routing.load.mode": "observe"}).json()["nothing_to_change"] is True
    for bad in ({}, {"changes": {}}, {"changes": "routing.load.mode=prefer"}, {"changes": changes, "yaml": "x: 1"}):
        assert post(g, "preview", **bad).status_code == 400
    # Apply: not without confirmation, not against a configuration that moved on.
    r = post(g, "apply", changes=changes, base_hash=h0)
    assert r.status_code == 400 and r.json()["error"]["code"] == "confirmation_required"
    r = post(g, "apply", changes=changes, base_hash="0000000000000000", confirm=True)
    assert r.status_code == 409 and r.json()["error"]["code"] == "settings_conflict"
    r = post(g, "apply", changes=changes, confirm=True)
    assert r.status_code == 409, "a missing base hash is a conflict, not a wildcard"
    assert (g.tmp / "config.yaml").read_text() == before_text and g.router.cfg.routing.load.mode == "observe"


def test_apply_persists_with_a_backup_takes_effect_at_once_and_can_be_undone(g):
    path = g.tmp / "config.yaml"
    before_text, h0 = path.read_text(), g.router.cfg.config_hash
    r = post(g, "apply", changes={"routing.load.mode": "off", "routing.research.detect": False, "aliases.auto.profile": "fast"}, base_hash=h0, confirm=True)
    a = r.json()
    assert r.status_code == 200 and a["restart_required"] is False and a["config_hash"] != h0 and [c["key"] for c in a["applied"]] == ["routing.load.mode", "routing.research.detect", "aliases.auto.profile"]
    # Persisted: the file on disk is the new configuration, the old file is the backup, both private.
    backup = g.tmp / a["backup"]
    assert backup.read_text() == before_text and a["backup"].startswith("config.yaml.bak-") and "/" not in a["backup"]
    on_disk = load_config(path)
    assert on_disk.config_hash == a["config_hash"] and on_disk.routing.load.mode == "off" and on_disk.routing.research.detect is False and on_disk.aliases["auto"].profile == "fast"
    data, old = yaml.safe_load(path.read_text()), yaml.safe_load(before_text)
    assert data["backends"] == old["backends"] and data["backends"][0]["api_key"] == SECRET and data["server"] == old["server"], "nothing but the changed keys was touched"
    import os
    import stat

    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(backup.stat().st_mode) == 0o600
    # Live: the next request is routed under the new values, and says under which configuration.
    assert g.router.cfg.config_hash == a["config_hash"] and g.router.latency.enabled is False
    rec = get(g, f"/admin/console/requests/{ask(g, 'do deep web research on Bitcoin')}")["record"]
    assert rec["config_hash"] == a["config_hash"] and rec["profile"] == "fast" and rec["requirements"]["primary_task"] != "research" and rec["load"] == {}
    s = get(g, "/admin/console/settings")
    assert s["config_hash"] == a["config_hash"] and s["in_sync"] is True and s["can_undo"] is True and len(s["history"]) == 1
    hist = s["history"][0]
    assert hist["kind"] == "apply" and hist["backup"] == a["backup"] and len(hist["by"]) == 12 and g.admin_key not in json.dumps(s)
    assert {c["key"]: (c["from"], c["to"]) for c in hist["changes"]}["routing.load.mode"] == ("observe", "off")
    # A second admin working from the old state is told so, and nothing is overwritten.
    stale = post(g, "apply", changes={"routing.load.mode": "prefer"}, base_hash=h0, confirm=True)
    assert stale.status_code == 409 and "changed since this preview" in stale.json()["error"]["message"] and g.router.cfg.routing.load.mode == "off"
    # Undo: only with confirmation; sets exactly those keys back, through the same guarded path.
    assert post(g, "undo", base_hash=a["config_hash"]).status_code == 400
    assert post(g, "undo", base_hash=a["config_hash"], history_id="set_nope", confirm=True).status_code == 409
    u = post(g, "undo", base_hash=a["config_hash"], history_id=hist["id"], confirm=True).json()
    assert {c["key"]: c["to"] for c in u["applied"]} == {"routing.load.mode": "observe", "routing.research.detect": True, "aliases.auto.profile": "quality"}
    assert g.router.cfg.routing.load.mode == "observe" and g.router.latency.enabled is True and load_config(path).routing.research.detect is True
    assert get(g, f"/admin/console/requests/{ask(g, 'do deep web research on Bitcoin')}")["record"]["requirements"]["primary_task"] == "research"
    s = get(g, "/admin/console/settings")
    assert [h["kind"] for h in s["history"]] == ["undo", "apply"] and len(list(g.tmp.glob("config.yaml.bak-*"))) == 2
    # A restart reads the same file: the settings survive it.
    assert load_config(path).config_hash == s["config_hash"]


def test_two_applies_at_once_cannot_both_win(g):
    import threading

    h0, out = g.router.cfg.config_hash, []
    go = threading.Barrier(2)

    def one(mode):
        c = httpx.Client(base_url=g.url, headers={"Authorization": "Bearer " + g.admin_key}, timeout=30)
        go.wait()
        out.append((mode, c.post("/admin/console/settings/apply", json={"changes": {"routing.default_profile": mode}, "base_hash": h0, "confirm": True}).status_code))

    ts = [threading.Thread(target=one, args=(m,)) for m in ("fast", "balanced")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(code for _, code in out) == [200, 409]
    winner = next(m for m, code in out if code == 200)
    assert g.router.cfg.routing.default_profile == winner == load_config(g.tmp / "config.yaml").routing.default_profile
    assert len(get(g, "/admin/console/settings")["history"]) == 1 and len(list(g.tmp.glob("config.yaml.bak-*"))) == 1


def test_settings_are_read_only_when_they_could_not_be_saved_or_the_file_was_edited(g):
    path = g.tmp / "config.yaml"
    original = path.read_text()
    h0 = g.router.cfg.config_hash
    # Someone edited config.yaml after the gateway started: the console will not overwrite or activate that.
    path.write_text(original + "\n# edited by hand\n")
    s = get(g, "/admin/console/settings")
    assert s["in_sync"] is False and s["can_apply"] is False and any("edited after the gateway started" in b for b in s["blockers"])
    assert post(g, "preview", changes={"routing.load.mode": "prefer"}).json()["can_apply"] is False
    r = post(g, "apply", changes={"routing.load.mode": "prefer"}, base_hash=h0, confirm=True)
    assert r.status_code == 409 and r.json()["error"]["code"] == "settings_out_of_sync" and g.router.cfg.routing.load.mode == "observe"
    assert path.read_text().endswith("# edited by hand\n") and not list(g.tmp.glob("config.yaml.bak-*"))
    # The file is gone: nothing can be persisted, so nothing is applied in memory either.
    path.unlink()
    r = post(g, "apply", changes={"routing.load.mode": "prefer"}, base_hash=h0, confirm=True)
    assert r.status_code == 409 and r.json()["error"]["code"] == "settings_not_persistable" and "nothing was changed" in r.json()["error"]["message"]
    assert g.router.cfg.routing.load.mode == "observe" and get(g, "/admin/console/settings")["can_apply"] is False
    path.write_text(original)
    assert get(g, "/admin/console/settings")["can_apply"] is True
    assert post(g, "undo", base_hash=h0, confirm=True).json()["error"]["code"] == "nothing_to_undo"


def test_undo_refuses_to_overwrite_a_later_change(g):
    a = post(g, "apply", changes={"routing.load.mode": "prefer"}, base_hash=g.router.cfg.config_hash, confirm=True).json()
    b = post(g, "apply", changes={"routing.load.min_gain_ms": 500}, base_hash=a["config_hash"], confirm=True).json()
    # The most recent change is the second one; undoing it restores min_gain_ms only.
    u = post(g, "undo", base_hash=b["config_hash"], confirm=True).json()
    assert [(c["key"], c["to"]) for c in u["applied"]] == [("routing.load.min_gain_ms", 250.0)] and g.router.cfg.routing.load.mode == "prefer"
    # Now the most recent entry is that undo; change the same key again by another route and undo is refused.
    c = post(g, "apply", changes={"routing.load.min_gain_ms": 900}, base_hash=u["config_hash"], confirm=True).json()
    d = post(g, "apply", changes={"routing.load.min_gain_ms": 100}, base_hash=c["config_hash"], confirm=True).json()
    hist = get(g, "/admin/console/settings")["history"]
    assert post(g, "undo", base_hash=d["config_hash"], history_id=hist[1]["id"], confirm=True).status_code == 409, "only the most recent change can be undone"
    assert g.router.cfg.routing.load.min_gain_ms == 100.0


def test_a_preview_can_route_a_sample_under_both_configurations_without_touching_the_running_one(g, backend):
    """The research pair: with imported counts the research request goes to the deployment that searches;
    with recognition switched off it would go by prior. The preview shows both, sends nothing, stores
    nothing and leaves the running configuration exactly as it was."""
    measure(g, CODER, 4, 85)
    measure(g, SCOUT, 19, 92)
    g.refresh()
    cfg_before, latency_cfg, sent, stored, disk = g.router.cfg, g.router.latency.cfg, len(backend.requests), g.router.store.count_decisions(0), (g.tmp / "config.yaml").read_text()
    sample = {"model": "auto", "messages": [{"role": "user", "content": f"do deep web research on {PRIVATE}"}]}
    r = post(g, "preview", changes={"routing.research.detect": False}, sample=sample)
    p = r.json()
    assert r.status_code == 200 and p["can_apply"] is True and PRIVATE not in r.text
    sm = p["sample"]
    assert sm["available"] is True and sm["changed"] is True and sm["summary"] == f"This sample would go to {SCOUT} now and to {CODER} with the change."
    now, after = sm["current"], sm["proposed"]
    assert now["chosen"] == SCOUT and now["task"] == "research" and now["class"] == "dry_run" and any("a fresh web search was executed in 19 of 20" in w for w in now["why"])
    assert after["chosen"] == CODER and after["task"] != "research" and not any("web search" in w for w in after["why"])
    assert any("research request" in x for x in now["reasons"]) and after["reasons"] and not any("research request" in x for x in after["reasons"])
    assert [c["deployment"] for c in now["candidates"]] == [SCOUT, CODER] and now["candidates"][0]["kind"] == "measured" and after["candidates"][0]["kind"] == "prior"
    assert "nothing was written to the decision log" in sm["note"] and "of this instant" in sm["note"]
    # Isolation: the very same configuration objects are still in place, nothing was sent, stored or written.
    assert g.router.cfg is cfg_before and g.router.latency.cfg is latency_cfg and g.gw.app.state.gw.cfg is cfg_before and cfg_before.routing.research.detect is True
    assert len(backend.requests) == sent and g.router.store.count_decisions(0) == stored and (g.tmp / "config.yaml").read_text() == disk
    assert not any(PRIVATE in json.dumps(h) for h in get(g, "/admin/console/settings")["history"])
    # A live request still routes under the running configuration.
    rid = ask(g, "do deep web research on Bitcoin")
    assert get(g, f"/admin/console/requests/{rid}")["chosen"]["deployment"] == SCOUT
    # A change that does not affect the sample says so; so does one that only moves the estimates.
    sm = post(g, "preview", changes={"routing.research.min_trials": 6}, sample=sample).json()["sample"]
    assert sm["changed"] is False and sm["summary"].startswith(f"This sample would go to {SCOUT} either way, for the same reasons")
    sm = post(g, "preview", changes={"routing.default_profile": "fast", "aliases.auto.profile": "fast"}, sample={"model": "auto", "messages": [{"role": "user", "content": "hello"}]}).json()["sample"]
    assert sm["current"]["profile"] == "quality" and sm["proposed"]["profile"] == "fast" and (sm["changed"] or "but not for the same reasons" in sm["summary"])
    # Same deployment, different classification: not presented as "unaffected".
    sm = post(g, "preview", changes={"routing.research.detect": False}, sample={"model": CODER, "messages": [{"role": "user", "content": "do deep web research on Bitcoin"}]}).json()["sample"]
    assert sm["changed"] is False and sm["current"]["task"] == "research" and sm["proposed"]["task"] != "research" and "but not for the same reasons" in sm["summary"]
    # A sample that would be refused is shown as refused on both sides.
    sm = post(g, "preview", changes={"routing.load.mode": "prefer"}, sample={"model": "nope", "messages": [{"role": "user", "content": "x"}]}).json()["sample"]
    assert sm["current"]["chosen"] is None and sm["current"]["class"] == "refused" and sm["summary"].startswith("This sample would be refused either way")
    # Not a chat request: refused as such. A sample is a preview matter only.
    assert post(g, "preview", changes={"routing.load.mode": "prefer"}, sample={"model": "auto"}).status_code == 400
    assert post(g, "preview", changes={"routing.load.mode": "prefer"}, sample="hello").status_code == 400
    assert post(g, "apply", changes={"routing.load.mode": "prefer"}, base_hash=g.router.cfg.config_hash, confirm=True, sample=sample).status_code == 400
    assert g.router.cfg.routing.load.mode == "observe"


def test_an_alias_whose_name_contains_dots_is_edited_as_that_alias(backend):
    from modelsaar.config import AliasConfig

    g = start(backend, aliases={"auto": AliasConfig(profile="quality"), "auto.team.fast": AliasConfig(profile="balanced"), "auto.team": AliasConfig(profile="quality")})
    try:
        s = get(g, "/admin/console/settings")
        items = {e["key"]: e for e in s["editable"]}
        assert items["aliases.auto.team.fast.profile"]["value"] == "balanced" and items["aliases.auto.team.fast.profile"]["path"] == ["aliases", "auto.team.fast", "profile"]
        assert items["aliases.auto.team.profile"]["value"] == "quality" and items["aliases.auto.team.fast.profile"]["label"] == "Profile of alias auto.team.fast"
        p = post(g, "preview", changes={"aliases.auto.team.fast.profile": "fast"}).json()
        assert p["can_apply"] is True and p["changes"] == [{"key": "aliases.auto.team.fast.profile", "label": "Profile of alias auto.team.fast", "from": "balanced", "to": "fast", "unit": None}]
        a = post(g, "apply", changes={"aliases.auto.team.fast.profile": "fast"}, base_hash=p["base_hash"], confirm=True)
        assert a.status_code == 200, a.text
        raw = yaml.safe_load((g.tmp / "config.yaml").read_text())
        assert raw["aliases"]["auto.team.fast"]["profile"] == "fast" and set(raw["aliases"]) == {"auto", "auto.team.fast", "auto.team"}, "no nested alias was invented"
        assert raw["aliases"]["auto.team"] == yaml.safe_load((g.tmp / a.json()["backup"]).read_text())["aliases"]["auto.team"]
        live = g.router.cfg.aliases
        assert live["auto.team.fast"].profile == "fast" and live["auto.team"].profile == "quality" and live["auto"].profile == "quality"
        s = get(g, "/admin/console/settings")
        assert s["can_undo"] is True and s["history"][0]["changes"][0]["key"] == "aliases.auto.team.fast.profile"
        assert post(g, "undo", base_hash=s["config_hash"], confirm=True).status_code == 200 and g.router.cfg.aliases["auto.team.fast"].profile == "balanced"
        # A key is looked up, never split: nothing that merely looks like a path is accepted.
        for bogus in ("aliases.auto.team.fast", "aliases.auto.team.fast.description", "aliases.nope.profile", "aliases.auto.profile.profile", "aliases..profile"):
            r = post(g, "preview", changes={bogus: "fast"})
            assert r.status_code == 400 and r.json()["fields"] == {bogus: "is not an editable setting"}
    finally:
        g.gw.stop()


def test_a_change_the_file_cannot_express_without_side_effects_is_refused(backend):
    """A config.yaml that leaves ``aliases`` unstated runs on six default aliases. Setting one alias's
    profile in the file would state ``aliases`` and thereby drop the other five: refused, nothing written."""
    g = start(backend)
    try:
        g.gw.stop()
        path = g.tmp / "config.yaml"
        raw = yaml.safe_load(path.read_text())
        del raw["aliases"]
        path.write_text("# hand-written\n" + yaml.safe_dump(raw, sort_keys=False))
        gw = GatewayThread(load_config(path))
        gw.start()
        try:
            admin = httpx.Client(base_url=f"http://127.0.0.1:{gw.cfg.server.port}", headers={"Authorization": f"Bearer {g.admin_key}"}, timeout=10)
            h = admin.get("/admin/console/settings").json()["config_hash"]
            before = path.read_text()
            p = admin.post("/admin/console/settings/preview", json={"changes": {"aliases.auto-fast.profile": "balanced"}}).json()
            assert p["valid"] is False and p["can_apply"] is False and "would alter other settings as well" in p["problem"]
            r = admin.post("/admin/console/settings/apply", json={"changes": {"aliases.auto-fast.profile": "balanced"}, "base_hash": h, "confirm": True})
            assert r.status_code == 400 and r.json()["error"]["code"] == "settings_invalid" and "nothing was changed" in r.json()["error"]["message"]
            assert path.read_text() == before and not list(g.tmp.glob("config.yaml.bak-*")) and len(gw.app.state.gw.cfg.aliases) == 6
            # A routing key the file leaves unstated is no such problem: only that key is added.
            r = admin.post("/admin/console/settings/apply", json={"changes": {"routing.load.mode": "prefer"}, "base_hash": h, "confirm": True})
            assert r.status_code == 200 and len(load_config(path).aliases) == 6 and load_config(path).routing.load.mode == "prefer"
        finally:
            gw.stop()
    finally:
        pass


def test_applying_keeps_the_files_permissions_and_leaves_its_folder_alone(g):
    import os
    import stat

    if os.name != "posix":
        pytest.skip("POSIX permission bits")
    path = g.tmp / "config.yaml"
    os.chmod(path, 0o640)
    os.chmod(g.tmp, 0o750)
    a = post(g, "apply", changes={"routing.load.mode": "prefer"}, base_hash=g.router.cfg.config_hash, confirm=True)
    assert a.status_code == 200, a.text
    assert stat.S_IMODE(path.stat().st_mode) == 0o640, "as readable as before, not more and not less"
    assert stat.S_IMODE((g.tmp / a.json()["backup"]).stat().st_mode) == 0o600, "the backup is for the owner"
    assert stat.S_IMODE(g.tmp.stat().st_mode) == 0o750, "the folder is the operator's"
    assert not [p.name for p in g.tmp.iterdir() if p.name.endswith(".tmp")]


@pytest.mark.parametrize("url, shown", [
    ("http://127.0.0.1:11434", "http://127.0.0.1:11434"),
    ("https://svc:hunter2@api.example.org/v1", "https://[credentials not shown]@api.example.org/v1"),
    ("https://token-only@api.example.org:8443/v1", "https://[credentials not shown]@api.example.org:8443/v1"),
    ("https://api.example.org/v1?api-key=QUERYSECRET&region=eu", "https://api.example.org/v1?api-key=[not shown]&region=[not shown]"),
    ("https://api.example.org/search?q={query}&key=QUERYSECRET&n={count}", "https://api.example.org/search?q={query}&key=[not shown]&n={count}"),
    ("https://api.example.org/s?QUERYSECRET", "https://api.example.org/s?[not shown]"),
    ("https://u:p@[::1]:8080/x?k=v#frag", "https://[credentials not shown]@[::1]:8080/x?k=[not shown]"),
    ("https://api.example.org/{id}/items", "https://api.example.org/{id}/items"),
    ("http://host:notaport/x?k=QUERYSECRET", "[a URL that could not be parsed — not shown]"),
])  # fmt: skip
def test_urls_are_shown_without_credentials_or_query_values(url, shown):
    assert ac.safe_url(url) == shown
    assert ac.scrub_text(f"connect to {url} failed") == f"connect to {shown} failed"
    assert ac.redacted({"backends": [{"base_url": url, "api_key_env": "MY_KEY"}], "tools": ({"url": url},)}) == {"backends": [{"base_url": shown, "api_key_env": "MY_KEY"}], "tools": [{"url": shown}]}


def test_secret_bearing_urls_never_reach_the_browser(backend):
    """A backend URL with credentials in its authority and a key in its query: the effective configuration,
    the dashboard (which quotes the last discovery error) and validation messages show neither."""
    leaky = BackendConfig(id="leaky", type="openai_compatible", base_url="http://svc-user:hunter2-pass@127.0.0.1:9/v1?api-key=QUERYSECRET", resource_pool="pool")
    g = start(backend, backends=(BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{backend.port}", resource_pool="pool", api_key=SECRET), leaky))
    try:
        s = g.admin.get("/admin/console/settings")
        assert s.json()["effective"]["backends"][1]["base_url"] == "http://[credentials not shown]@127.0.0.1:9/v1?api-key=[not shown]"
        d = g.admin.get("/admin/console/dashboard")
        pages = s.text + d.text + g.admin.get("/admin/console/requests").text + post(g, "preview", changes={"routing.load.mode": "prefer"}).text
        for secret in ("hunter2-pass", "QUERYSECRET", "svc-user", SECRET):
            assert secret not in pages, secret
        # An error that quotes the URL (as HTTP client errors do) is scrubbed where it is shown.
        g.router.last_refresh_error = "leaky: ConnectError for url 'http://svc-user:hunter2-pass@127.0.0.1:9/v1/models?api-key=QUERYSECRET'"
        for dep in g.router.registry.all():
            dep.last_error = "GET http://svc-user:hunter2-pass@127.0.0.1:9/v1/models?api-key=QUERYSECRET refused"
        d = g.admin.get("/admin/console/dashboard")
        assert "hunter2-pass" not in d.text and "QUERYSECRET" not in d.text and "[credentials not shown]@127.0.0.1:9/v1/models?api-key=[not shown]" in d.text
    finally:
        g.gw.stop()


def test_validation_messages_do_not_echo_configuration_values():
    from pydantic import ValidationError

    with pytest.raises(ValidationError) as e:
        Config.model_validate({"backends": [{"id": "x", "type": "ollama", "base_url": "ftp://u:SECRETPW@h/?k=SECRETQ", "api_key": "sk-SECRETKEY", "nope": "SECRETEXTRA"}]})
    assert "SECRET" in str(e.value), "pydantic's own text quotes the input, which is why it is not used"
    text = ac._validation_text(e.value)
    assert "SECRET" not in text and "backends.0.base_url" in text and "backends.0.nope" in text
    with pytest.raises(yaml.YAMLError) as y:
        yaml.safe_load("a: [1, 2\nkey: sk-SECRETKEY: x")
    assert ac._validation_text(y.value).startswith("the configuration could not be processed (") and "SECRET" not in ac._validation_text(y.value)
    assert ac._validation_text(ac._SettingsProblem("would alter other settings")) == "would alter other settings"
    assert "SECRET" not in ac._validation_text(ValueError("url http://u:SECRETPW@h/ is bad"))


# --------------------------------------------------------------------------- #
# WO 3.3: residency and the memory budget in each explanation
# --------------------------------------------------------------------------- #
GB = 1_000_000_000
HOT8, COLD14 = "ollama/hot:8b", "ollama/cold:14b"
MEM_CANARY = "WO33-CANARY-res1dent-7f3c9a"
MEMORY_KEYS = {"resident", "residency_basis", "residency_observed_age_s", "scope", "resident_set", "residency_not_reported", "budget", "load_estimate", "would_evict", "evict", "evict_basis", "summary"}


@pytest.fixture
def vram_backend():
    f = FakeBackend([
        FakeModel("hot:8b", ["completion", "tools"], 8192, parameter_size="8B", loaded=True, ps_size_bytes=6 * GB),
        FakeModel("cold:14b", ["completion", "tools"], 8192, parameter_size="14B", size_bytes=9 * GB),
    ])  # fmt: skip
    f.start()
    yield f
    f.stop()


def _vram_gateway(fake, memory_gb: float | None = 24.0, **lifecycle) -> Gateway:
    from modelsaar.config import LifecycleConfig

    return start(fake, **{
        "resource_pools": (ResourcePool(id="pool", max_concurrent=2, max_queue=4, queue_timeout_s=5.0, memory_gb=memory_gb, memory_margin_gb=1.0),),
        "backends": (BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool", lifecycle=LifecycleConfig(**lifecycle)),),
        "deployments": (
            DeploymentOverride(backend="ollama", model="hot:8b", quality_prior={"general": 0.60}),
            DeploymentOverride(backend="ollama", model="cold:14b", quality_prior={"general": 0.90}, memory_gb_estimate=9.0),
        ),
    })  # fmt: skip


def _dry(g, model: str, content: str = "hello") -> dict:
    r = g.admin.post("/admin/console/explain", json={"model": model, "messages": [{"role": "user", "content": content}]})
    assert r.status_code == 200, r.text
    return r.json()


def test_a_resident_choice_explains_its_resident_set_budget_use_and_no_eviction(vram_backend):
    g = _vram_gateway(vram_backend)
    try:
        x = _dry(g, HOT8, MEM_CANARY)
        m = x["memory"]
        assert x["chosen"]["deployment"] == HOT8 and m == x["chosen"]["memory"] and set(m) == MEMORY_KEYS
        assert m["resident"] == "yes" and m["residency_basis"] == "the runtime's own list of resident models"
        assert m["scope"] == "pool pool" and m["resident_set"] == [HOT8] and m["residency_not_reported"] == []
        b = m["budget"]
        assert b["memory_gb"] == 24.0 and b["margin_gb"] == 1.0 and b["kind"] == "unified" and b["fits"] == "yes"
        assert b["this_model_gb"] == 6.0 and b["this_model_source"].startswith("observed") and b["already_counted"] is True
        assert b["in_use_gb"] == 6.0 and b["with_choice_gb"] == 6.0, "a resident model adds nothing to the count"
        assert m["load_estimate"] == {"ms": 0, "basis": "resident: nothing to load"}
        assert m["would_evict"] == "no" and m["evict"] == [] and "fits" in m["evict_basis"]
        assert m["summary"] == (
            f"{HOT8}: resident yes (the runtime's own list of resident models); resident in pool pool: {HOT8}; "
            f"memory budget 24.0 GB (margin 1.0 GB): in use 6.0 GB, 6.0 GB with this model (6.0 GB, {b['this_model_source']}); "
            "estimated load 0 ms (resident: nothing to load); would evict: no."
        )
        rec = x["record"]["candidates"][0]["memory"]
        assert rec["resident"] is True and rec["would_evict"] is False and rec["budget"]["in_use_gb"] == 6.0
        assert MEM_CANARY not in json.dumps(x)
    finally:
        g.gw.stop()


def test_a_cold_choice_explains_the_memory_it_adds_and_its_estimated_load_cost(vram_backend):
    g = _vram_gateway(vram_backend)
    try:
        x = _dry(g, COLD14, MEM_CANARY)
        m = x["memory"]
        assert x["chosen"]["deployment"] == COLD14 and set(m) == MEMORY_KEYS
        assert m["resident"] == "no" and m["resident_set"] == [HOT8], "the resident set is what is loaded at decision time, not the choice"
        assert m["residency_basis"] == "the runtime's own list of resident models", "absent from a successful listing is observed, not unknown"
        b = m["budget"]
        assert b["in_use_gb"] == 6.0 and b["this_model_gb"] == 9.0 and b["with_choice_gb"] == 15.0 and b["already_counted"] is False
        assert b["this_model_source"].startswith("operator") and b["fits"] == "yes" and b["unknown"] == []
        cl = x["record"]["candidates"][0]["cold_load"]
        assert m["load_estimate"]["ms"] == cl["load_estimate_ms"] > 0 and m["load_estimate"]["basis"] == f"estimate, from {cl['load_source']}"
        assert m["would_evict"] == "no" and m["evict"] == []
        assert "resident no" in m["summary"] and "in use 6.0 GB, 15.0 GB with this model" in m["summary"] and f"estimated load {cl['load_estimate_ms']} ms" in m["summary"]
        assert MEM_CANARY not in json.dumps(x)
    finally:
        g.gw.stop()


def test_a_cold_choice_that_needs_room_names_the_resident_model_it_would_evict_without_evicting(vram_backend):
    g = _vram_gateway(vram_backend, memory_gb=12.0, managed=True, auto_evict=True)  # 6 resident + 9 + 1 margin > 12
    try:
        x = _dry(g, COLD14)
        m = x["memory"]
        assert m["budget"]["fits"] == "no" and m["budget"]["with_choice_gb"] == 15.0
        assert m["would_evict"] == "yes" and m["evict"] == [HOT8] and "auto_evict" in m["evict_basis"]
        assert f"would evict: yes ({HOT8})" in m["summary"]
        # A dry run asks the plan; it never carries it out.
        assert vram_backend.lifecycle_requests == [] and vram_backend.models["hot:8b"].loaded
        assert "evictions" not in x["record"] or x["record"]["evictions"] == []
    finally:
        g.gw.stop()


def test_unknown_residency_and_memory_are_shown_as_unknown_never_zero():
    fake = FakeBackend([FakeModel("vl:7b", ["completion", "tools"], 8192, parameter_size="7B")], flavor="vllm")
    fake.start()
    try:
        for memory_gb in (24.0, None):
            g = start(fake, **{
                "resource_pools": (ResourcePool(id="pool", max_concurrent=2, max_queue=4, queue_timeout_s=5.0, memory_gb=memory_gb),),
                "backends": (BackendConfig(id="oai", type="openai_compatible", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool"),),
                "deployments": (),
            })  # fmt: skip
            try:
                x = _dry(g, "auto", MEM_CANARY)
                m = x["memory"]
                assert x["chosen"]["deployment"] == "oai/vl:7b"
                assert m["resident"] == "unknown" and m["residency_basis"] == "not reported by this runtime"
                assert m["resident_set"] == "unknown" and m["residency_not_reported"] == ["oai/vl:7b"] and m["residency_observed_age_s"] is None
                assert "only if it is not resident" in m["load_estimate"]["basis"]
                if memory_gb is None:
                    assert m["budget"] == "not configured" and m["would_evict"] == "no" and "no memory budget" in m["evict_basis"]
                    assert "memory budget not configured" in m["summary"]
                else:
                    b = m["budget"]
                    assert b["this_model_gb"] == "unknown" and b["in_use_gb"] == "unknown" and b["with_choice_gb"] == "unknown" and b["unknown"] == ["oai/vl:7b"]
                    assert m["would_evict"] == "unknown" and "unknown" in m["evict_basis"]
                    assert "in use unknown GB, unknown GB with this model (unknown GB, unknown)" in m["summary"]
                    rec = x["record"]["candidates"][0]["memory"]["budget"]
                    assert rec["this_model_gb"] == "unknown" and rec["in_use_gb"] == "unknown" and rec["with_choice_gb"] == "unknown"
                assert "resident unknown" in m["summary"] and "resident in pool pool: unknown" in m["summary"]
                assert MEM_CANARY not in json.dumps(x)
            finally:
                g.gw.stop()
    finally:
        fake.stop()


def test_memory_figures_from_a_record_are_unknown_when_missing_and_older_records_say_not_recorded():
    assert ac.memory_explanation({"deployment": "a/b"}) == "not recorded"
    m = ac.memory_explanation({"deployment": "a/b", "memory": {"resident": "unknown", "residency_basis": "not_reported", "scope": "pool p", "resident_set": "unknown",
                                                               "budget": {"memory_gb": 24.0, "margin_gb": 0.0, "in_use_gb": None, "with_choice_gb": None, "this_model_gb": None, "fits": True},
                                                               "would_evict": "unknown", "evict": [], "evict_basis": "memory_unknown"}})  # fmt: skip
    assert m["budget"]["in_use_gb"] == "unknown" and m["budget"]["with_choice_gb"] == "unknown" and m["budget"]["this_model_gb"] == "unknown"
    assert m["load_estimate"] == {"ms": "unknown", "basis": "not recorded"} and m["would_evict"] == "unknown"
    # An older record (before WO 3.3) is explained with what it has.
    x = ac.explain({"request_id": "req_old", "chosen": "a/b", "candidates": [{"deployment": "a/b", "score": 0.5, "quality": 0.5}], "outcome": "ok"})
    assert x["memory"] == "not recorded" and x["chosen"]["memory"] == "not recorded"


def test_modelsaar_explain_prints_the_resident_set_and_memory_budget_without_the_prompt(vram_backend):
    import os
    import subprocess
    import sys

    g = _vram_gateway(vram_backend)
    try:
        env = {**os.environ, "MODELSAAR_CONFIG": str(g.tmp / "config.yaml"), "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
        r = subprocess.run([sys.executable, "-m", "modelsaar.cli", "explain", "--model", HOT8, "--message", MEM_CANARY], capture_output=True, text=True, env=env, timeout=120)
        assert r.returncode == 0, r.stderr
        line = next(ln for ln in r.stdout.splitlines() if ln.startswith("memory: "))
        assert line.startswith(f"memory: {HOT8}: resident yes") and f"resident in pool pool: {HOT8}" in line and "memory budget 24.0 GB" in line and "would evict: no." in line
        assert MEM_CANARY not in r.stdout and MEM_CANARY not in r.stderr
    finally:
        g.gw.stop()


def test_an_unknown_resident_neighbour_makes_the_pool_use_unknown_not_zero(vram_backend):
    """The candidate's own figure is known (9 GB), but a model on a runtime that reports neither residency nor
    memory is assumed resident after it answered: the pool's use is then unknown, not counted as 0."""
    from modelsaar.config import LifecycleConfig

    other = FakeBackend([FakeModel("vl:7b", ["completion", "tools"], 8192, parameter_size="7B")], flavor="vllm")
    other.start()
    g = start(vram_backend, **{
        "resource_pools": (ResourcePool(id="pool", max_concurrent=2, max_queue=4, queue_timeout_s=5.0, memory_gb=24.0),),
        "backends": (
            BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{vram_backend.port}", resource_pool="pool", lifecycle=LifecycleConfig()),
            BackendConfig(id="oai", type="openai_compatible", base_url=f"http://127.0.0.1:{other.port}", resource_pool="pool"),
        ),
        "deployments": (DeploymentOverride(backend="ollama", model="cold:14b", quality_prior={"general": 0.90}, memory_gb_estimate=9.0),),
    })  # fmt: skip
    try:
        before = _dry(g, COLD14)["memory"]
        assert before["budget"]["in_use_gb"] == 6.0 and before["residency_not_reported"] == ["oai/vl:7b"], "not counted before it ever answered"
        r = g.client.post("/v1/chat/completions", json={"model": "oai/vl:7b", "messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 200, r.text
        m = _dry(g, COLD14, MEM_CANARY)["memory"]
        b = m["budget"]
        assert b["this_model_gb"] == 9.0 and "oai/vl:7b" in b["unknown"]
        assert b["in_use_gb"] == "unknown" and b["with_choice_gb"] == "unknown" and m["would_evict"] == "unknown"
        assert m["resident_set"] == [HOT8], "the reporting runtime's resident set stays known"
    finally:
        g.gw.stop()
        other.stop()


def test_an_unknown_memory_candidate_already_counted_after_it_answered_makes_its_use_unknown_not_a_number():
    """Review follow-up: a runtime that reports neither residency nor memory answers once, so admission assumes
    its model resident and counts it (at an unknown size). The next explanation of that same model must not show
    the pool's use as a number that silently leaves out the unknown size."""
    fake = FakeBackend([FakeModel("vl:7b", ["completion", "tools"], 8192, parameter_size="7B")], flavor="vllm")
    fake.start()
    g = start(fake, **{
        "resource_pools": (ResourcePool(id="pool", max_concurrent=2, max_queue=4, queue_timeout_s=5.0, memory_gb=24.0),),
        "backends": (BackendConfig(id="oai", type="openai_compatible", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool"),),
        "deployments": (),
    })  # fmt: skip
    try:
        r = g.client.post("/v1/chat/completions", json={"model": "oai/vl:7b", "messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 200, r.text
        x = _dry(g, "oai/vl:7b", MEM_CANARY)
        m, rec = x["memory"], x["record"]["candidates"][0]["memory"]
        assert rec["budget"]["already_counted"] is True, "assumed resident after it answered"
        assert rec["budget"]["unknown"] == ["oai/vl:7b"]
        b = m["budget"]
        assert b["this_model_gb"] == "unknown" and b["in_use_gb"] == "unknown" and b["with_choice_gb"] == "unknown"
        assert rec["budget"]["in_use_gb"] == "unknown" and rec["budget"]["with_choice_gb"] == "unknown"
        assert m["would_evict"] == "unknown" and m["resident"] == "unknown"
        assert "in use unknown GB, unknown GB with this model" in m["summary"]
        assert MEM_CANARY not in json.dumps(x)
    finally:
        g.gw.stop()
        fake.stop()



# --------------------------------------------------------------------------- #
# local_first_burst (WO 4.7): escalation, redaction counts and cap use on every operator surface
#
# Loopback fixtures only: the "cloud" is a FakeBackend declared `locality: cloud`; its credential is a synthetic
# value set by monkeypatch.setenv. No provider is contacted. Browser rendering of these views is NOT RUN here
# (tests/test_admin_console_browser.py needs Playwright).
# --------------------------------------------------------------------------- #
CLOUD = "cloud/cloud-large"
BURST_ENV = "MODELSAAR_TEST_CONSOLE_CLOUD_KEY"
EMAIL_CANARY = "console.canary@example.org"
BURST_PROMPT = f"Please summarise: {PRIVATE}. Reply to {EMAIL_CANARY}."


@pytest.fixture
def burst_g(backend, monkeypatch):
    monkeypatch.setenv(BURST_ENV, "fixture-synthetic-console-credential")
    cloud = FakeBackend([FakeModel("cloud-large", ["completion", "tools"], 128_000, loaded=True)], flavor="vllm")
    cloud.start()
    g = start(backend, **{
        "security": SecurityConfig(locality_mode="local_first_burst"),
        "backends": (
            BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{backend.port}", resource_pool="pool", api_key=SECRET),
            BackendConfig(id="cloud", type="openai_compatible", base_url=f"http://127.0.0.1:{cloud.port}/v1", locality="cloud", discover=False,
                          models=(DeclaredModel(name="cloud-large", context_length=128_000, capabilities=Capabilities(tools="supported")),)),
        ),
        "aliases": {"auto": AliasConfig(), "auto-cloud": AliasConfig(deployments=(CLOUD,))},
        "burst": BurstConfig(
            providers=(BurstProvider(name="fixture-cloud", hosts=(f"127.0.0.1:{cloud.port}",), credential=BurstCredential(env=BURST_ENV)),),
            prices=(BurstPrice(backend="cloud", model="cloud-large", input_per_million=1, output_per_million=2),),
            daily_spend_cap=1.0, monthly_spend_cap=10.0, daily_request_cap=2, pii_redaction="builtin",
        ),
    })  # fmt: skip
    g.cloud = cloud  # type: ignore[attr-defined]
    yield g
    g.gw.stop()
    cloud.stop()


def _burst_ask(g, model: str, content: str = BURST_PROMPT, status: int = 200) -> str:
    r = g.client.post("/v1/chat/completions", json={"model": model, "messages": [{"role": "user", "content": content}], "max_tokens": 50})
    assert r.status_code == status, r.text
    return r.headers["x-modelsaar-request-id"]


def _row(g, rid: str) -> dict:
    return next(r for r in get(g, "/admin/console/requests")["requests"] if r["request_id"] == rid)


def _cli(g, capsys, *argv: str) -> str:
    cli.main(["--config", str(g.tmp / "config.yaml"), *argv])
    return capsys.readouterr().out


def test_burst_request_list_shows_escalation_reason_and_redaction_counts(burst_g):
    up = _burst_ask(burst_g, "auto-cloud")
    down = _burst_ask(burst_g, "auto", "hello there")
    cloud_row, local_row = _row(burst_g, up), _row(burst_g, down)
    assert cloud_row["chosen"] == CLOUD and "escalated to cloud" in cloud_row["flags"]
    cap_use = cloud_row["burst"]["cap_use"]
    assert cloud_row["burst"] == {"escalated_to_cloud": True, "escalation_reason": "no_local_candidate",
                                  "redaction": {"mode": "builtin", "counts": {"email": 1}, "refused": False}, "cap_exhausted": None,
                                  "cap_use": cap_use}
    assert local_row["burst"]["escalated_to_cloud"] is False and local_row["burst"]["escalation_reason"] == "local_qualified"
    assert local_row["burst"]["redaction"] is None and "escalated to cloud" not in local_row["flags"]
    assert local_row["burst"]["cap_use"] is None, "no cloud deployment was reserved or checked for a local answer"


def test_burst_request_list_shows_cap_use_against_the_limit_for_an_escalated_row(burst_g):
    rid = _burst_ask(burst_g, "auto-cloud")
    cu = _row(burst_g, rid)["burst"]["cap_use"]
    assert cu["deployment"] == CLOUD and cu["when"] == "reserved"
    assert cu["basis"] == ac.CAP_SNAPSHOT_BASIS["reserved"] and "snapshot" in cu["basis"] and "not current use" in cu["basis"]
    caps = {c["cap"]: c for c in cu["caps"]}
    assert list(caps) == ["monthly_spend_cap", "daily_spend_cap", "daily_request_cap"]
    assert {k: caps["daily_request_cap"][k] for k in ("limit", "used", "reserved", "requested")} == {"limit": 2, "used": 0, "reserved": 0, "requested": 1}
    assert caps["daily_spend_cap"]["limit"] == 1.0 and caps["daily_spend_cap"]["requested"] > 0 and caps["daily_spend_cap"]["resets_at"]
    assert caps["monthly_spend_cap"]["limit"] == 10.0 and caps["monthly_spend_cap"]["resets_at"]
    # The snapshot is the reservation-time figure: a later request does not change this row, while current use moves.
    _burst_ask(burst_g, "auto-cloud")
    assert _row(burst_g, rid)["burst"]["cap_use"] == cu
    assert {c["cap"]: c for c in get(burst_g, "/admin/console/dashboard")["burst"]["caps"]}["daily_request_cap"]["used"] == 2


def test_burst_request_list_shows_cap_use_against_the_limit_for_a_cap_refused_row(burst_g):
    _burst_ask(burst_g, "auto-cloud")
    _burst_ask(burst_g, "auto-cloud")
    refused = _burst_ask(burst_g, "auto-cloud", status=422)
    b = _row(burst_g, refused)["burst"]
    assert b["escalated_to_cloud"] is False and b["escalation_reason"] == "burst_cap_exhausted" and b["cap_exhausted"] == "daily_request_cap"
    cu = b["cap_use"]
    assert cu["deployment"] == CLOUD and cu["when"] == "refused"
    assert cu["basis"] == ac.CAP_SNAPSHOT_BASIS["refused"] and "snapshot" in cu["basis"] and "not current use" in cu["basis"]
    req = {c["cap"]: c for c in cu["caps"]}["daily_request_cap"]
    assert {k: req[k] for k in ("limit", "used", "reserved", "requested")} == {"limit": 2, "used": 2, "reserved": 0, "requested": 1}
    assert req["resets_at"]
    x = get(burst_g, f"/admin/console/requests/{refused}")["burst"]
    assert x["cap_use"] == cu["caps"] and x["cap_use_basis"] == ac.CAP_SNAPSHOT_BASIS["refused"] and x["cloud_deployment"] == CLOUD


def test_burst_explanation_states_reason_redaction_and_cap_use_against_the_limit(burst_g):
    rid = _burst_ask(burst_g, "auto-cloud")
    x = get(burst_g, f"/admin/console/requests/{rid}")
    b = x["burst"]
    assert b["escalated_to_cloud"] is True and b["escalation_reason"] == "no_local_candidate"
    assert b["reason_words"] == ac.ESCALATION_REASONS["no_local_candidate"] and b["cloud_deployment"] == CLOUD
    assert b["redaction"] == {"mode": "builtin", "counts": {"email": 1}, "applied": True, "refused": None}
    caps = {c["cap"]: c for c in b["cap_use"]}
    assert list(caps) == ["monthly_spend_cap", "daily_spend_cap", "daily_request_cap"]
    assert caps["daily_request_cap"]["limit"] == 2 and caps["daily_request_cap"]["used"] == 0 and caps["daily_request_cap"]["requested"] == 1
    assert caps["daily_spend_cap"]["limit"] == 1.0 and caps["daily_spend_cap"]["resets_at"]
    assert b["reservation"]["state"] == "reconciled"
    assert b["dispatch"] == {"provider": "fixture-cloud", "credential_reference": "env", "host": f"127.0.0.1:{burst_g.cloud.port}"}
    assert any(s.startswith("Escalated to the cloud deployment") for s in b["sentences"])
    assert any("1 email" in s and "counts only" in s for s in b["sentences"])
    assert any(w.startswith("Cloud escalation:") for w in x["why"])
    local = get(burst_g, f"/admin/console/requests/{_burst_ask(burst_g, 'auto', 'hello there')}")["burst"]
    assert local["escalated_to_cloud"] is False and local["escalation_reason"] == "local_qualified" and local["redaction"] == "not recorded"


def test_burst_dashboard_shows_cap_use_against_the_limit_and_window_counts(burst_g):
    _burst_ask(burst_g, "auto-cloud")
    _burst_ask(burst_g, "auto", "hello there")
    d = get(burst_g, "/admin/console/dashboard")
    caps = {c["cap"]: c for c in d["burst"]["caps"]}
    assert caps["daily_request_cap"] == {"cap": "daily_request_cap", "limit": 2, "used": 1, "reserved": 0, "resets_at": caps["daily_request_cap"]["resets_at"]}
    assert caps["daily_spend_cap"]["used"] > 0 and caps["daily_spend_cap"]["limit"] == 1.0 and "requested" not in caps["daily_spend_cap"]
    assert d["burst"]["pii_redaction"] == "builtin" and d["burst"]["providers"] == [{"name": "fixture-cloud", "hosts": [f"127.0.0.1:{burst_g.cloud.port}"]}]
    t = d["traffic"]["burst"]
    assert (t["records"], t["escalated"], t["not_escalated"]) == (2, 1, 1)
    assert t["by_reason"] == {"no_local_candidate": 1, "local_qualified": 1} and t["redaction_counts"] == {"email": 1}
    # The cap is reached: the next cloud request is refused, and every surface says so.
    _burst_ask(burst_g, "auto-cloud")
    refused = _burst_ask(burst_g, "auto-cloud", status=422)
    d = get(burst_g, "/admin/console/dashboard")
    assert {c["cap"]: c for c in d["burst"]["caps"]}["daily_request_cap"]["used"] == 2
    assert d["traffic"]["burst"]["cap_refused"] == 1
    assert _row(burst_g, refused)["burst"]["cap_exhausted"] == "daily_request_cap"
    x = get(burst_g, f"/admin/console/requests/{refused}")["burst"]
    assert x["cap_exhausted"]["name"] == "daily_request_cap" and any("hard cap daily_request_cap" in s for s in x["sentences"])
    assert burst_g.cloud.requests and len(burst_g.cloud.requests) == 2, "the refused request reached no cloud"


def test_burst_modelsaar_status_and_decisions_show_cap_use_and_escalation(burst_g, capsys):
    rid = _burst_ask(burst_g, "auto-cloud")
    out = _cli(burst_g, capsys, "status")
    assert "cloud burst (security.locality_mode=local_first_burst; redaction=builtin):" in out
    assert "daily_request_cap  used 1 + reserved 0 of limit 2  (resets " in out
    assert "monthly_spend_cap" in out and "daily_spend_cap" in out
    js = json.loads(_cli(burst_g, capsys, "status", "--json"))
    assert {c["cap"]: c for c in js["burst"]["caps"]}["daily_request_cap"]["used"] == 1
    lines = [ln for ln in _cli(burst_g, capsys, "decisions").splitlines() if ln.startswith(rid)]
    assert len(lines) == 1 and lines[0].endswith("cloud=yes:no_local_candidate")


def test_burst_canary_prompt_text_reaches_no_console_or_cli_surface(burst_g, capsys):
    rid = _burst_ask(burst_g, "auto-cloud")
    local = _burst_ask(burst_g, "auto", BURST_PROMPT)
    blobs = [burst_g.admin.get(p).text for p in (
        "/admin/console/requests", f"/admin/console/requests/{rid}", f"/admin/console/requests/{local}", "/admin/console/dashboard",
        "/admin/status", "/admin/decisions", f"/admin/decisions/{rid}",
    )]  # fmt: skip
    blobs += [_cli(burst_g, capsys, "status"), _cli(burst_g, capsys, "status", "--json"), _cli(burst_g, capsys, "decisions"),
              _cli(burst_g, capsys, "decisions", rid)]
    for b in blobs:
        for canary in (PRIVATE, EMAIL_CANARY, "console.canary", "fixture-synthetic-console-credential"):
            assert canary not in b, canary
    assert json.loads(blobs[1])["burst"]["redaction"]["counts"] == {"email": 1}, "the counts are there; the text is not"


def test_burst_surfaces_are_absent_outside_burst_mode(g, capsys):
    rid = ask(g)
    assert _row(g, rid)["burst"] is None
    x = get(g, f"/admin/console/requests/{rid}")
    assert x["burst"] is None, "a record from another locality mode has no cloud-escalation section"
    assert not any("Cloud escalation" in w for w in x["why"])
    for blob in (json.dumps(_row(g, rid)), json.dumps(x), json.dumps(get(g, "/admin/console/dashboard"))):
        for word in ("escalat", "cap_use", "redaction_counts", "Cloud burst", "not in burst mode"):
            assert word not in blob, word
    assert "burst" not in get(g, "/admin/console/dashboard") and "burst" not in get(g, "/admin/console/dashboard")["traffic"]
    assert "burst" not in get(g, "/admin/status")
    assert "cloud burst" not in _cli(g, capsys, "status")
    assert "cloud=" not in _cli(g, capsys, "decisions")


def test_burst_records_written_before_these_fields_are_explained_as_not_recorded():
    assert ac.burst_explanation({"locality_mode": "local_first_burst"}) == "not recorded"
    assert ac.burst_summary({"locality_mode": "local_first_burst"}) is None
    assert ac.burst_explanation({"locality_mode": "local_only"}) is None and ac.burst_explanation({}) is None
    assert ac.recorded_cap_use({"escalated_to_cloud": True, "chosen": CLOUD, "cloud": {CLOUD: {}}}) is None
    x = ac.burst_explanation({"escalated_to_cloud": True, "escalation_reason": "a_future_reason", "chosen": CLOUD})
    assert x["reason_words"] == "not recorded" and x["cap_use"] == "not recorded" and x["redaction"] == "not recorded"
    assert x["sentences"][0].startswith("Escalated to the cloud deployment") and "recorded reason a_future_reason" in x["sentences"][0]


def test_burst_caps_have_no_console_control():
    """Non-goal of WO 4.7: caps are read-only on every surface; only the configuration file changes them."""
    assert not any(item["key"].startswith("burst") for item in ac.EDITABLE)
    js = (Path(ac.__file__).parent / "static" / "console.js").read_text(encoding="utf-8")
    assert "Cloud burst" in js and "there is no control for them here" in js
    assert "(snapshot, not current)" in js and "capSnapshot(r.burst.cap_use)" in js, "the row labels recorded cap use as a snapshot"
    assert "not in burst mode" not in js and "typeof bu === 'string'" in js, "only a burst-mode record without these fields gets a fallback line"
    assert "burst" not in js.split("async function previewSettings")[1], "the settings flow never touches burst caps"
