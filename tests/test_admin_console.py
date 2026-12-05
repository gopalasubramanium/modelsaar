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
from modelsaar.config import (
    BackendConfig,
    Config,
    DeploymentOverride,
    ResourcePool,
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
    cfg = Config(
        resource_pools=(ResourcePool(id="pool", max_concurrent=2, max_queue=4, queue_timeout_s=5.0),),
        backends=(BackendConfig(id="ollama", type="ollama", base_url=url, resource_pool="pool", api_key=SECRET),),
        deployments=(
            DeploymentOverride(backend="ollama", model="coder:32b", quality_prior={"general": 0.90}),
            DeploymentOverride(backend="ollama", model="scout:14b", quality_prior={"general": 0.60}),
        ),
        **extra,
    )
    cfg = cfg.model_copy(update={"server": cfg.server.model_copy(update={"port": free_port(), "residency_refresh_s": 0.5, "discovery_refresh_s": 3600})})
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
    assert x["asked"]["needs"] == ["tool support"] and x["excluded"] == [{"deployment": "ollama/tiny:1b", "reasons": ["context too small"]}]
    assert get(g, "/admin/console/requests/req_garbled")["why"] == ["No deployment was chosen."]
    t = get(g, "/admin/console/dashboard")["traffic"]
    assert t["by_class"]["other"] == 2 and t["by_outcome"]["completed_legacy"] == 1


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


def test_the_running_revision_is_only_claimed_when_it_can_be_proven(monkeypatch, tmp_path):
    from importlib import metadata

    class Dist:
        def __init__(self, direct):
            self.direct = direct

        def read_text(self, name):
            return json.dumps(self.direct) if self.direct is not None and name == "direct_url.json" else None

    sha = "a" * 40
    monkeypatch.setattr(metadata, "distribution", lambda name: Dist({"url": "https://github.com/x/y", "vcs_info": {"vcs": "git", "commit_id": sha}}))
    info = ac.revision_info()
    assert info["commit"] == sha and "recorded by pip" in info["basis"]
    # An editable install of a git checkout: HEAD is read from the files, through a ref and through packed-refs.
    repo = tmp_path / "repo"
    (repo / ".git" / "refs" / "heads").mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (repo / ".git" / "refs" / "heads" / "main").write_text("b" * 40 + "\n")
    monkeypatch.setattr(metadata, "distribution", lambda name: Dist({"url": repo.as_uri(), "dir_info": {"editable": True}}))
    assert ac.revision_info()["commit"] == "b" * 40 and "uncommitted changes" in ac.revision_info()["basis"]
    (repo / ".git" / "refs" / "heads" / "main").unlink()
    (repo / ".git" / "packed-refs").write_text("# pack-refs\n" + "c" * 40 + " refs/heads/main\n")
    assert ac.revision_info()["commit"] == "c" * 40
    # A wheel: no commit anywhere. The console says so instead of guessing.
    monkeypatch.setattr(metadata, "distribution", lambda name: Dist({"url": (tmp_path / "nowhere").as_uri(), "dir_info": {"editable": True}}))
    info = ac.revision_info()
    assert info["commit"] is None and "no commit is recorded" in info["basis"] and info["version"]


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
