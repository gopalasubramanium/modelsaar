"""WO 5.7: the "why this model answered" decision feed (``feed.v1``, docs/tray.md section 7).

* Privacy: canaries sent through chat, streaming, Responses, Messages, tool arguments and results, an image with
  text, a reasoning field, client-chosen session ids, the ``user`` field and a client-chosen model name appear
  nowhere in the feed JSON or in the tray's rendered text, with ``security.log_prompts`` off and on.
* Allow-list: canaries in an unknown record field, the free-text ``reasons``, blocker sentences, remedies,
  candidate text and every other record key outside the table never leak; the key set equals the table exactly.
* Behaviour: a pinned tool follow-up shows ``failover_allowed=false`` and its note, a 422 shows blocker kinds, the
  admin key is required, cursor paging is stable, and the tray model layer renders the feed from a fake transport.

Everything runs on loopback fixtures and ``tmp_path`` stores: no LAN, provider or real configuration.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

import httpx
import pytest
from conftest import make_models

# The WO 5.4 content-leak fixtures and path driver: only fixtures, helpers and constants, never a test.
from test_no_content_leak import LOCAL_NAMES, Captured, _local_gateway, canary, drive_local_paths, leaks

from modelsaar import audit_export as ax
from modelsaar import decision_feed as df
from modelsaar.config import SecurityConfig
from modelsaar.store import Store
from modelsaar.testing.fakebackend import FakeBackend
from modelsaar.tray.feed import DEFAULT_SIZE, LINE_MAX, FeedView, render_entry
from modelsaar.tray.health import Unreachable
from modelsaar.tray.transport import FEED_PATH, LoopbackTransport

FEED = "/admin/decisions/feed"

# docs/tray.md section 7.1, in table order: projection-sourced and derived fields, then the two feed-only ones.
DOCUMENTED_FIELDS = (
    "request_id", "created_at", "endpoint", "requested_model", "alias", "explicit", "task", "chosen", "outcome",
    "stream", "failover_allowed", "failover_note", "pin_reason", "failover_attempts", "excluded_count",
    "blocker_kinds", "escalated_to_cloud", "escalation_reason", "routing_ms", "first_byte_ms", "service_ms",
    "runner_up", "top_factors", "why",
)
DOCUMENTED_KINDS = ("capability_unsupported", "capability_unknown", "context", "health", "disabled", "role", "tags",
                    "field_support", "locality", "budget", "redaction", "other")


@pytest.fixture
def backend():
    c = Captured(FakeBackend(make_models()))
    c.fake.start()
    yield c
    c.fake.stop()


class FakeFeed:
    """The tray's transport for the feed, answering from a list of canned ``(status, payload)`` replies."""

    def __init__(self, *replies) -> None:  # type: ignore[no-untyped-def]
        self.replies = list(replies)
        self.calls: list[tuple[str | None, int]] = []

    def get_feed(self, since, limit):  # type: ignore[no-untyped-def]
        self.calls.append((since, limit))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def rendered(payload: dict) -> str:
    view = FeedView(FakeFeed((200, payload)), size=100)
    view.poll()
    return "\n".join(view.render())


def assert_entries_exact(payload: dict) -> None:
    assert payload["format"] == "feed.v1"
    for e in payload["entries"]:
        assert tuple(e) == DOCUMENTED_FIELDS, sorted(set(e) ^ set(DOCUMENTED_FIELDS))
        assert set(e["blocker_kinds"]) <= set(DOCUMENTED_KINDS)
        assert all(set(f) == {"factor", "value"} and f["factor"] in df.FACTORS for f in e["top_factors"])


# --------------------------------------------------------------------------- #
# Privacy through the gateway
# --------------------------------------------------------------------------- #
EXTRA_NAMES = ("session_header", "session_body", "session_id_field", "user_field", "client_alias", "session_prompt",
               "session_completion")


@pytest.mark.parametrize("log_prompts", [False, True], ids=["default", "log_prompts_on"])
def test_decision_feed_carries_no_content_through_any_path(backend, caplog, log_prompts):
    caplog.set_level(logging.DEBUG)
    c = {n: canary(n) for n in (*LOCAL_NAMES, *EXTRA_NAMES)}
    g = _local_gateway(backend, security=SecurityConfig(log_prompts=log_prompts))
    try:
        assert g.gw.cfg.security.log_prompts is log_prompts
        rids = drive_local_paths(g, backend, c)  # chat, stream, Responses, Messages, tools, reasoning, image text
        # Client-chosen session ids (header, prompt_cache_key, session_id) and user field; the second turn is pinned.
        for _ in range(2):
            backend.fake.script.append({"content": c["session_completion"]})
            r = g.client.post("/v1/chat/completions", headers={"X-ModelSaar-Session": c["session_header"]}, json={
                "model": "auto", "user": c["user_field"], "session_id": c["session_id_field"], "prompt_cache_key": c["session_body"],
                "messages": [{"role": "user", "content": c["session_prompt"]}]})
            assert r.status_code == 200 and c["session_completion"] in r.text
            rids.append(r.headers["x-modelsaar-request-id"])
        # A client-chosen model name that is neither an alias nor a deployment: refused before routing, so it leaves
        # no decision (the stored-record test below covers an unrecognised name that is recorded: only its hash).
        r = g.client.post("/v1/chat/completions", json={"model": c["client_alias"], "messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 404 and g.router.store.get_decision(r.headers["x-modelsaar-request-id"]) is None

        resp = g.admin.get(FEED, params={"limit": 100})
    finally:
        g.gw.stop()
    assert resp.status_code == 200
    payload = resp.json()
    assert_entries_exact(payload)
    assert [e["request_id"] for e in payload["entries"]] == list(reversed(rids)), "every request is in the feed, newest first"
    text = rendered(payload)
    found = leaks({"feed JSON": resp.content, "tray text": text.encode()}, c)
    assert found == [], "content reached the feed:\n" + "\n".join(found)
    # The pinned session turn shows its pin, never its id.
    pinned = payload["entries"][0]
    assert (pinned["pin_reason"], pinned["failover_allowed"]) == ("session", False)
    assert len(text.splitlines()) == len(rids) and all(len(line) <= LINE_MAX for line in text.splitlines())


# --------------------------------------------------------------------------- #
# Allow-list enforcement on a stored record
# --------------------------------------------------------------------------- #
def _record(c: dict[str, str]) -> dict:
    """A record shaped like the gateway's, with a canary in every key the feed must not carry."""
    return {
        "request_id": "req_feed_fixture_01", "created_at": 1_765_263_600.5, "endpoint": "chat", "requested_model": "auto",
        "alias": "auto", "explicit": False, "chosen": "ollama/big:27b", "outcome": "ok", "stream": True,
        "failover_allowed": True, "failover_note": None, "pin_reason": None,
        "failover": [{"deployment": "ollama/small:1b", "retryable": True, "error": c["upstream_error"]}],
        "requirements": {"primary_task": "code", "summary": c["requirements_text"]},
        "exclusions": {"ollama/plain:3b": [f"tool calling required; capability tools is unsupported ({c['blocker_text']})"],
                       "ollama/embed:0.6b": ["role mismatch: request needs generative, deployment role is embedding"]},
        "exclusion_remedies": {"ollama/plain:3b": [c["remedy_text"]]},
        "remedies": [c["remedy_text"]],
        "reasons": [c["reasons_text"], f"model '{c['reasons_text']}' is neither an alias nor a known deployment"],
        # Failover: candidates keep the ranking order; chosen is the deployment that actually answered.
        "candidates": [
            {"deployment": "ollama/small:1b", "quality": 0.9, "latency_cost": 0.1, "reasons": [c["candidate_reasons"]]},
            {"deployment": "ollama/big:27b", "quality": 0.82, "latency_cost": float("nan"), "residency_cost": True,
             "affinity_adjust": -0.05, "note": c["candidate_note"], "label": c["candidate_label"]},
        ],
        "caller": c["caller"], "caller_hash": "ab" * 32, "compat": {"session_id": c["compat_session"]},
        "affinity": {"session_source": "header:X-ModelSaar-Session", "pinned": c["affinity_key"]},
        "messages": [{"role": "user", "content": c["prompt"]}], "completion": c["completion"],
        "unknown_future_field": c["unknown_field"], "nested_unknown": {"deeper": [c["unknown_nested"]]},
        "overhead_ms": 1.6, "timing": {"service_ms": 210.4, "ttft_ms": 48.2, "secret": c["timing_extra"]},
        "config_hash": "cfg",
    }


ALLOW_LIST_NAMES = ("upstream_error", "requirements_text", "blocker_text", "remedy_text", "reasons_text", "candidate_reasons",
                    "candidate_note", "candidate_label", "caller", "compat_session", "affinity_key", "prompt", "completion",
                    "unknown_field", "unknown_nested", "timing_extra")


def test_decision_feed_allow_list_drops_unknown_fields_and_free_text(tmp_path):
    c = {n: canary(n) for n in ALLOW_LIST_NAMES}
    store = Store(tmp_path / "state.db")
    rec = _record(c)
    store.save_decision(rec["request_id"], rec)
    payload = df.page(store, None, df.DEFAULT_LIMIT)
    store.close()
    blob = json.dumps(payload).encode()
    assert_entries_exact(payload)
    assert leaks({"feed JSON": blob, "tray text": rendered(payload).encode()}, c) == []
    (e,) = payload["entries"]
    # The blocker sentences are reduced to their kinds; the factors are the answering candidate's, never estimated.
    assert (e["excluded_count"], e["blocker_kinds"]) == (2, {"capability_unsupported": 1, "role": 1})
    assert e["runner_up"] == "ollama/small:1b"
    assert e["top_factors"] == [{"factor": "quality", "value": 0.82}, {"factor": "affinity_adjust", "value": -0.05}]
    assert e["failover_attempts"] == [{"deployment": "ollama/small:1b", "retryable": True}]
    assert (e["routing_ms"], e["first_byte_ms"], e["service_ms"]) == (2, 48, 210)


def test_decision_feed_reuses_the_projection_and_leaves_the_export_unchanged(tmp_path):
    c = {n: canary(n) for n in ALLOW_LIST_NAMES}
    rec = _record(c)
    before = json.dumps(rec, sort_keys=True, default=str)
    projected = ax.project(rec, 1_765_263_601.0)
    e = df.entry(rec, 1_765_263_601.0)
    assert json.dumps(rec, sort_keys=True, default=str) == before, "the record is not modified"
    assert ax.project(rec, 1_765_263_601.0) == projected and tuple(projected) == ax.FIELD_NAMES
    for feed_key, proj_key in (("task", "primary_task"), ("chosen", "chosen"), ("requested_model", "requested_model"),
                               ("failover_attempts", "failover_attempts"), ("routing_ms", "routing_ms")):
        assert e[feed_key] == projected[proj_key]
    assert not set(df.FEED_ONLY) & set(ax.FIELD_NAMES), "the feed-only fields never enter projection.v1"


def test_decision_feed_unrecognised_model_is_hashed_and_strings_are_scrubbed(tmp_path):
    raw = canary("client_model")
    rec = {"request_id": "req_feed_fixture_02", "requested_model": raw, "outcome": "model_not_found",
           "failover_allowed": False, "pin_reason": "tool_round_trip",
           "failover_note": f"tool round trip in progress; see http://user:pw@127.0.0.1:9/x?token={canary('url_secret')}"}
    e = df.entry(rec, 1_765_263_601.0)
    assert e["requested_model"] == "unrecognised:sha256:" + hashlib.sha256(raw.encode()).hexdigest()
    blob = json.dumps(e)
    assert raw not in blob and "pw@" not in blob and "url_secret" not in blob
    assert e["why"] == "No deployment answered (model_not_found): pinned (tool_round_trip), no failover"


@pytest.mark.parametrize("reason, kind", [
    ("tool calling required; capability tools is unsupported (operator)", "capability_unsupported"),
    ("image input required; capability vision is unknown (treated conservatively as not eligible)", "capability_unknown"),
    ("request carries an image; capability vision is unknown for this deployment", "capability_unknown"),
    ("alias requires vision; capability vision is not supported/verified", "capability_unknown"),
    ("effective context length unknown (treated conservatively as not eligible)", "context"),
    ("effective context 4096 < required 9000 (input~8000 + output 1000; estimate)", "context"),
    ("backend unhealthy: connection refused", "health"),
    ("deployment not discovered", "health"),
    ("deployment disabled by configuration", "disabled"),
    ("role mismatch: request needs generative, deployment role is embedding", "role"),
    ("alias requires tags ['code']; deployment has []", "tags"),
    ("backend path cannot honour request field(s) ['logprobs']", "field_support"),
    ("locality policy local_only; deployment locality is remote (declared)", "locality"),
    ("cannot answer within the remaining budget: 0.00", "budget"),
    ("embedding dimensions 8 differ from contract 16", "other"),
    (None, "other"),
])
def test_decision_feed_blocker_kinds_are_fixed_labels(reason, kind):
    assert df.blocker_kind(reason) == kind
    assert set(df.KIND_NAMES) == set(DOCUMENTED_KINDS)


# --------------------------------------------------------------------------- #
# Behaviour through the gateway: pinned tool follow-up, 422, admin key
# --------------------------------------------------------------------------- #
TOOLS = [{"type": "function", "function": {"name": "lookup", "description": "Look a term up.",
                                           "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}]
CALL = {"id": "call_lookup_1", "type": "function", "function": {"name": "lookup", "arguments": "{\"q\": \"term\"}"}}


def test_decision_feed_shows_the_pinned_tool_follow_up_and_422_blocker_kinds(backend):
    g = _local_gateway(backend)
    try:
        backend.fake.script.append({"tool_calls": [CALL]})
        first = g.client.post("/v1/chat/completions", json={"model": "auto", "tools": TOOLS, "messages": [{"role": "user", "content": "look"}]})
        backend.fake.script.append({"content": "done"})
        follow = g.client.post("/v1/chat/completions", json={"model": "auto", "tools": TOOLS, "messages": [
            {"role": "user", "content": "look"}, {"role": "assistant", "content": None, "tool_calls": [CALL]},
            {"role": "tool", "tool_call_id": "call_lookup_1", "content": "result"}]})
        unserviceable = g.client.post("/v1/chat/completions", json={
            "model": "ollama/small:1b", "messages": [{"role": "user", "content": "x"}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "x", "schema": {"type": "object"}}}})
        payload = g.admin.get(FEED).json()
    finally:
        g.gw.stop()
    assert (first.status_code, follow.status_code, unserviceable.status_code) == (200, 200, 422)
    by_id = {e["request_id"]: e for e in payload["entries"]}
    pinned = by_id[follow.headers["x-modelsaar-request-id"]]
    assert (pinned["failover_allowed"], pinned["pin_reason"]) == (False, "tool_round_trip")
    assert pinned["failover_note"] == "tool round trip in progress; cross-model handover refused"
    assert pinned["why"].endswith("pinned (tool_round_trip), no failover")
    assert by_id[first.headers["x-modelsaar-request-id"]]["failover_allowed"] is True
    blocked = by_id[unserviceable.headers["x-modelsaar-request-id"]]
    assert (blocked["chosen"], blocked["outcome"], blocked["blocker_kinds"]) == (None, "no_eligible", {"capability_unsupported": 1})
    assert blocked["why"].startswith("No deployment answered (no_eligible)")
    lines = {e["request_id"]: render_entry(e) for e in payload["entries"]}
    assert "note: tool round trip in progress; cross-model handover refused" in lines[pinned["request_id"]]
    assert "1 capability_unsupported" in lines[blocked["request_id"]]
    assert "json_schema" not in json.dumps(blocked), "the blocker sentence itself is not in the feed"


def test_decision_feed_requires_the_admin_key(backend):
    g = _local_gateway(backend)
    try:
        for headers in ({}, {"Authorization": f"Bearer {g.api_key}"}, {"Authorization": "Bearer msa_not_the_admin_key"}):
            with httpx.Client(base_url=g.url, headers=headers, timeout=10) as c:
                r = c.get(FEED)
            assert r.status_code in (401, 403) and r.json()["error"]["code"] == "permission_error", (headers, r.text)
            assert "entries" not in r.text
        assert g.admin.get(FEED).status_code == 200
    finally:
        g.gw.stop()


def test_decision_feed_rejects_a_malformed_cursor_or_limit(backend):
    g = _local_gateway(backend)
    try:
        for params in ({"since": "not-a-cursor"}, {"since": "v1~nan~req_x"}, {"since": "v1~1.0~a b"}, {"limit": "many"}):
            r = g.admin.get(FEED, params=params)
            assert r.status_code == 400, (params, r.text)
        assert g.admin.get(FEED, params={"limit": 10_000}).json()["limit"] == df.MAX_LIMIT
        assert g.admin.get(FEED, params={"limit": 0}).json()["limit"] == 1
        assert g.admin.get(FEED).json()["limit"] == df.DEFAULT_LIMIT == DEFAULT_SIZE == 20
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# Cursor paging
# --------------------------------------------------------------------------- #
def _store_with(tmp_path: Path, monkeypatch, stamps: list[tuple[str, float]]) -> Store:
    store = Store(tmp_path / "state.db")
    add(store, monkeypatch, stamps)
    return store


def add(store: Store, monkeypatch, stamps: list[tuple[str, float]]) -> None:
    import modelsaar.store as store_mod

    for rid, ts in stamps:
        monkeypatch.setattr(store_mod.time, "time", lambda ts=ts: ts)
        store.save_decision(rid, {"request_id": rid, "chosen": "ollama/small:1b", "outcome": "ok"})
    monkeypatch.undo()


def test_decision_feed_paging_is_newest_first_bounded_and_stable(tmp_path, monkeypatch):
    t = 1_765_263_600.0
    # 25 decisions; several share a timestamp, so the order needs the request id as tie-break.
    stamps = [(f"req_{i:02d}", t + (i // 3)) for i in range(25)]
    store = _store_with(tmp_path, monkeypatch, stamps)
    first = df.page(store, None, df.DEFAULT_LIMIT)
    assert [e["request_id"] for e in first["entries"]] == [f"req_{i:02d}" for i in range(24, 4, -1)]
    assert first["more"] is False and first["cursor"] == df.make_cursor(t + 8, "req_24")
    assert df.page(store, None, df.DEFAULT_LIMIT) == first, "the same request returns the same page"

    # Eleven newer decisions arrive, four of them at the cursor's own timestamp (ids after req_24).
    newer = [(f"req_{i:02d}", t + 8) for i in (25, 26, 27, 28)] + [(f"req_{i:02d}", t + 9 + i) for i in range(29, 36)]
    add(store, monkeypatch, newer)
    seen, cursor, pages = [], first["cursor"], []
    while True:
        p = df.page(store, cursor, 4)
        assert p == df.page(store, cursor, 4), "a cursor always names the same page"
        ids = [e["request_id"] for e in p["entries"]]
        assert ids == sorted(ids, reverse=True), "each page is newest first"
        pages.append(ids)
        seen.extend(reversed(ids))
        cursor = p["cursor"]
        if not p["more"]:
            break
    assert seen == [rid for rid, _ in newer], "polling forward covers every new decision exactly once, in order"
    assert [len(x) for x in pages] == [4, 4, 3]
    # Nothing newer: the cursor stays and the page is empty.
    idle = df.page(store, cursor, 4)
    assert (idle["entries"], idle["cursor"], idle["more"]) == ([], cursor, False)
    store.close()


def test_decision_feed_cursor_round_trips_exactly():
    ts = 1_765_263_600.123456789
    assert df.parse_cursor(df.make_cursor(ts, "req_ab-12_c")) == (ts, "req_ab-12_c")
    for bad in ("", "v1~1.0", "v2~1.0~req", "v1~inf~req", "v1~1.0~req~x", "v1~1.0~" + "r" * 129):
        with pytest.raises(df.FeedError):
            df.parse_cursor(bad)


# --------------------------------------------------------------------------- #
# The tray model layer
# --------------------------------------------------------------------------- #
def _entry(rid: str, **kw) -> dict:  # type: ignore[no-untyped-def]
    e = df.entry({"request_id": rid, "created_at": 1_765_263_600.0, "endpoint": "chat", "alias": "auto", "chosen": "ollama/big:27b",
                  "outcome": "ok", "requirements": {"primary_task": "code"}, "timing": {"service_ms": 120},
                  "candidates": [{"deployment": "ollama/big:27b", "quality": 0.82, "latency_cost": 0.1},
                                 {"deployment": "ollama/small:1b", "quality": 0.5}], **kw}, 1_765_263_600.0)
    return e


def test_tray_feed_renders_the_documented_text_from_a_fake_transport():
    entries = [_entry("req_b", failover_allowed=False, pin_reason="tool_round_trip",
                      failover_note="tool round trip in progress; cross-model handover refused"),
               _entry("req_a", explicit=True, stream=True, failover=[{"deployment": "ollama/small:1b", "retryable": True}])]
    transport = FakeFeed((200, {"format": "feed.v1", "entries": entries, "cursor": "v1~1765263600.0~req_b", "more": False}))
    view = FeedView(transport)
    assert view.poll() == entries and view.status == "ok" and view.cursor == "v1~1765263600.0~req_b"
    assert transport.calls == [(None, 20)]
    lines = view.render(now=1_765_263_612.0)
    assert lines[0] == ("12 s ago [chat] Why ollama/big:27b answered: alias auto; task code; pinned (tool_round_trip), no failover"
                        " · note: tool round trip in progress; cross-model handover refused · runner-up ollama/small:1b"
                        " · quality 0.82, latency_cost 0.1 · 120 ms")
    assert lines[1] == ("12 s ago [chat] Why ollama/big:27b answered: alias auto; task code · named directly · stream"
                        " · runner-up ollama/small:1b · quality 0.82, latency_cost 0.1 · tried after 1 other(s) · 120 ms")
    assert "req_a" not in "\n".join(lines), "the request id is not shown"


def test_tray_feed_polls_with_the_cursor_and_stays_bounded():
    page1 = [_entry(f"req_{i:02d}") for i in range(30, 10, -1)]
    page2 = [_entry(f"req_{i:02d}") for i in range(35, 30, -1)]
    transport = FakeFeed((200, {"entries": page1, "cursor": "v1~1.0~req_30", "more": False}),
                         (200, {"entries": page2, "cursor": "v1~2.0~req_35", "more": True}),
                         (200, {"entries": [], "cursor": "v1~2.0~req_35", "more": False}))
    view = FeedView(transport)
    view.poll(), view.poll(), view.poll()
    assert transport.calls == [(None, 20), ("v1~1.0~req_30", 20), ("v1~2.0~req_35", 20)]
    ids = [e["request_id"] for e in view.entries]
    assert len(ids) == DEFAULT_SIZE == 20 and ids == [f"req_{i:02d}" for i in range(35, 15, -1)]
    assert view.behind is False and view.status == "ok"


@pytest.mark.parametrize("reply, status", [
    ((403, {"error": {"message": "admin key required"}}), "admin key refused"),
    ((401, None), "admin key refused"),
    (Unreachable("http://127.0.0.1:8484 (ConnectError)"), "gateway not reachable"),
    ((500, {"entries": "x"}), "unexpected response (HTTP 500)"),
    ((200, {"format": "feed.v1"}), "unexpected response (HTTP 200)"),
])
def test_tray_feed_keeps_its_entries_when_a_poll_fails(reply, status):
    kept = [_entry("req_keep")]
    view = FeedView(FakeFeed((200, {"entries": kept, "cursor": "v1~1.0~req_keep"}), reply))
    view.poll()
    assert view.poll() == [] and view.status == status
    assert view.entries == kept and view.cursor == "v1~1.0~req_keep"


def test_tray_feed_without_an_admin_key_requests_nothing():
    view = FeedView(None)
    assert view.poll() == [] and view.render() == ["no decisions yet (no admin key)"]


def test_tray_feed_rendering_scrubs_and_bounds_every_line():
    e = _entry("req_x", failover_allowed=False, pin_reason="session",
               failover_note="session pinned; see http://admin:hunter2@127.0.0.1:9/p?key=" + canary("scrub") + " " + "x" * 400)
    line = render_entry(e, now=1_765_263_600.0)
    assert "hunter2" not in line and canary("scrub") not in line and "\n" not in line and len(line) <= LINE_MAX
    hostile = dict(e, why="line one\nline two", runner_up="http://u:p@127.0.0.1:1/?token=abc")
    line = render_entry(hostile, now=1_765_263_600.0)
    assert "\n" not in line and "u:p@" not in line


def test_tray_transport_requests_the_feed_on_loopback_with_the_key():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"format": "feed.v1", "entries": [], "cursor": None, "more": False})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    t = LoopbackTransport("http://localhost:8484", "msa_synthetic_test_key", client=client)
    assert t.get_feed(None, 20) == (200, {"format": "feed.v1", "entries": [], "cursor": None, "more": False})
    t.get_feed("v1~1.5~req_a", 5)
    assert [str(r.url) for r in seen] == [f"http://127.0.0.1:8484{FEED_PATH}?limit=20",
                                          f"http://127.0.0.1:8484{FEED_PATH}?limit=5&since=v1~1.5~req_a"]
    assert all(r.headers["authorization"] == "Bearer msa_synthetic_test_key" for r in seen)
