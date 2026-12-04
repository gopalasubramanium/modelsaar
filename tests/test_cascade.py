"""Cascades: opt-in per alias, structural escalation only, never after commitment or across continuity."""

from __future__ import annotations

import json

from modelsaar.config import AliasConfig, CascadeConfig
from modelsaar.routing.cascade import acceptance_problem
from tests.conftest import build_gateway, chat

SCHEMA = {"type": "json_schema", "json_schema": {"name": "city", "schema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}


def _gw(fake, **cas):
    aliases = {
        "auto": AliasConfig(profile="quality"),
        "auto-cascade": AliasConfig(profile="quality", cascade=CascadeConfig(enabled=True, **cas)),
    }
    return build_gateway(f"http://127.0.0.1:{fake.port}", aliases=aliases)


def test_acceptance_checks_are_structural():
    ok = {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}]}
    all_t = ("length", "empty", "invalid_json", "missing_tool_call")
    assert acceptance_problem({}, ok, all_t) is None
    assert acceptance_problem({}, {"choices": [{"message": {"content": "hi"}, "finish_reason": "length"}]}, all_t).startswith("length")
    assert acceptance_problem({}, {"choices": [{"message": {"content": "  "}, "finish_reason": "stop"}]}, all_t).startswith("empty")
    assert acceptance_problem({"tool_choice": "required"}, ok, all_t).startswith("missing_tool_call")
    assert acceptance_problem({"response_format": {"type": "json_object"}}, ok, all_t).startswith("invalid_json")
    assert acceptance_problem({"response_format": SCHEMA}, {"choices": [{"message": {"content": '{"town": "x"}'}}]}, all_t) == "invalid_json: required keys missing: ['city']"
    assert acceptance_problem({"response_format": SCHEMA}, {"choices": [{"message": {"content": '{"city": "Paris"}'}}]}, all_t) is None
    assert acceptance_problem({"response_format": SCHEMA}, {"choices": [{"message": {"content": "nope"}}]}, ("length",)) is None  # trigger not enabled
    # A fluent wrong answer is accepted: this is not a quality judgement.
    assert acceptance_problem({}, {"choices": [{"message": {"content": "2 + 2 = 5"}, "finish_reason": "stop"}]}, all_t) is None


def test_first_stage_answer_is_used_when_it_is_structurally_fine(fake):
    g = _gw(fake)
    try:
        r = chat(g, "auto-cascade", "hello there")
        assert r.status_code == 200 and r.headers["x-modelsaar-cascade"] == "stages=1; accepted=true"
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        stages = dec["cascade"]["stages"]
        assert len(stages) == 2 and r.headers["x-modelsaar-deployment"] == stages[0]
        assert dec["cascade"]["trace"] == [{"deployment": stages[0], "accepted": True, "reason": "", "ms": dec["cascade"]["trace"][0]["ms"]}]
        assert len([x for x in fake.requests if not x["stream"]]) == 1
        # The plain alias is untouched by the feature.
        r = chat(g, "auto", "hello there")
        assert "x-modelsaar-cascade" not in r.headers and g.decision(r.headers["x-modelsaar-request-id"])["cascade"] == {}
    finally:
        g.gw.stop()


def test_truncated_first_answer_escalates_and_only_the_second_is_returned(fake):
    g = _gw(fake)
    try:
        first = g.decision(chat(g, "auto-cascade", "hello there").headers["x-modelsaar-request-id"])["cascade"]["stages"][0]
        fake.models[first.split("/", 1)[1]].thinking_tokens = 100_000  # every answer hits the output limit
        r = chat(g, "auto-cascade", "hello there", max_tokens=64)
        assert r.status_code == 200, r.text
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert [t["accepted"] for t in dec["cascade"]["trace"]] == [False, True]
        assert dec["cascade"]["trace"][0]["reason"].startswith("length")
        assert r.headers["x-modelsaar-deployment"] == dec["cascade"]["stages"][1] != first
        assert r.headers["x-modelsaar-cascade"] == "stages=2; accepted=true"
        body = r.json()
        assert body["choices"][0]["finish_reason"] == "stop" and first.split("/", 1)[1] not in body["choices"][0]["message"]["content"]
        assert any("escalating" in x for x in dec["reasons"]) and dec["outcome"] == "ok"
    finally:
        g.gw.stop()


def test_invalid_json_escalates_within_the_same_hard_filters(fake):
    # Two deployments verified for json_schema; the fast one returns prose instead of JSON.
    from modelsaar.config import Capabilities, DeploymentOverride

    fake.models["small:1b"].json_schema_ok = False
    g = build_gateway(
        f"http://127.0.0.1:{fake.port}",
        aliases={"auto-cascade": AliasConfig(cascade=CascadeConfig(enabled=True))},
        deployments=(
            DeploymentOverride(backend="ollama", model="big:27b", capabilities=Capabilities(json_schema="supported")),
            DeploymentOverride(backend="ollama", model="small:1b", capabilities=Capabilities(json_schema="supported")),
        ),
    )
    try:
        r = chat(g, "auto-cascade", "Paris facts", response_format=SCHEMA)
        assert r.status_code == 200, r.text
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert set(dec["cascade"]["stages"]) == {"ollama/small:1b", "ollama/big:27b"}, "stages come only from deployments that passed the schema filter"
        assert "ollama/plain:3b" in dec["exclusions"]
        if dec["cascade"]["stages"][0] == "ollama/small:1b":
            assert dec["cascade"]["trace"][0]["reason"] == "invalid_json: the content is not valid JSON"
            assert r.headers["x-modelsaar-deployment"] == "ollama/big:27b"
        assert json.loads(r.json()["choices"][0]["message"]["content"])["city"] == "Paris"
    finally:
        fake.models["small:1b"].json_schema_ok = True
        g.gw.stop()


def test_last_stage_answer_is_returned_unrepaired(fake):
    g = _gw(fake)
    try:
        for m in fake.models.values():
            m.thinking_tokens = 100_000
        r = chat(g, "auto-cascade", "hello there", max_tokens=64)
        assert r.status_code == 200 and r.headers["x-modelsaar-cascade"] == "stages=2; accepted=false"
        assert r.json()["choices"][0]["finish_reason"] == "length"
        assert [t["accepted"] for t in g.decision(r.headers["x-modelsaar-request-id"])["cascade"]["trace"]] == [False, False]
    finally:
        for m in fake.models.values():
            m.thinking_tokens = 0
        g.gw.stop()


def test_cascade_is_not_applied_to_streams_tool_round_trips_or_pinned_sessions(fake):
    g = _gw(fake)
    try:
        with g.client.stream("POST", "/v1/chat/completions", json={"model": "auto-cascade", "stream": True, "messages": [{"role": "user", "content": "hi"}]}) as r:
            rid = r.headers["x-modelsaar-request-id"]
            b"".join(r.iter_bytes())
        assert "streaming request" in g.decision(rid)["cascade"]["not_applied"]
        tool = {"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object"}}}
        r1 = chat(g, "auto-cascade", "weather in Paris?", tools=[tool])
        call = r1.json()["choices"][0]["message"]["tool_calls"][0]
        msgs = [{"role": "user", "content": "weather in Paris?"}, {"role": "assistant", "content": None, "tool_calls": [call]}, {"role": "tool", "tool_call_id": call["id"], "content": "sunny"}]
        r2 = g.client.post("/v1/chat/completions", json={"model": "auto-cascade", "messages": msgs, "tools": [tool]})
        d2 = g.decision(r2.headers["x-modelsaar-request-id"])
        assert "tool round trip" in d2["cascade"]["not_applied"] and r2.headers["x-modelsaar-deployment"] == r1.headers["x-modelsaar-deployment"]
        h = {"X-ModelSaar-Session": "s1"}
        a = g.client.post("/v1/chat/completions", json={"model": "auto-cascade", "messages": [{"role": "user", "content": "hi"}]}, headers=h)
        b = g.client.post("/v1/chat/completions", json={"model": "auto-cascade", "messages": [{"role": "user", "content": "again"}]}, headers=h)
        assert "session pinned" in g.decision(b.headers["x-modelsaar-request-id"])["cascade"]["not_applied"]
        assert a.headers["x-modelsaar-deployment"] == b.headers["x-modelsaar-deployment"]
    finally:
        g.gw.stop()
