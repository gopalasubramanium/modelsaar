"""Stateful Responses through the opt-in local response store: real state, caller-scoped, TTL-bound."""

from __future__ import annotations

import json
import time

import httpx

from modelsaar.config import ProtocolsConfig, ResponsesStoreConfig, generate_key
from tests.conftest import build_gateway
from tests.test_protocol_translations import TOOL, sse


def _gw(fake, **kw):
    return build_gateway(f"http://127.0.0.1:{fake.port}", protocols=ProtocolsConfig(responses_store=ResponsesStoreConfig(enabled=True, **kw)))


def test_disabled_by_default_everything_stateful_stays_refused(gateway):
    assert gateway.client.post("/v1/responses", json={"model": "auto", "input": "hi", "store": True}).status_code == 400
    assert gateway.client.post("/v1/responses", json={"model": "auto", "input": "hi", "previous_response_id": "resp_x"}).status_code == 400
    assert gateway.client.get("/v1/responses/resp_x").status_code == 501
    r = gateway.client.post("/v1/responses", json={"model": "auto", "input": "hi"})
    assert r.json()["store"] is False


def test_store_retrieve_continue_and_delete(fake):
    g = _gw(fake)
    try:
        r0 = g.client.post("/v1/responses", json={"model": "auto", "input": "hi"})
        assert r0.json()["store"] is False and g.client.get(f"/v1/responses/{r0.json()['id']}").status_code == 404, "not stored unless asked"
        r1 = g.client.post("/v1/responses", json={"model": "auto", "input": "What is the weather in Paris?", "tools": [TOOL], "store": True, "instructions": "be brief"})
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        call = [o for o in b1["output"] if o["type"] == "function_call"][0]
        assert b1["store"] is True and g.client.get(f"/v1/responses/{b1['id']}").json() == b1
        # Turn 2 sends ONLY the tool output; the stored turn supplies the question and the tool call.
        n = len(fake.requests)
        r2 = g.client.post("/v1/responses", json={"model": "auto", "tools": [TOOL], "store": True, "previous_response_id": b1["id"], "input": [{"type": "function_call_output", "call_id": call["call_id"], "output": "sunny\n21C"}]})
        assert r2.status_code == 200, r2.text
        b2 = r2.json()
        assert b2["previous_response_id"] == b1["id"] and call["call_id"] in b2["output"][-1]["content"][0]["text"] and "2 entries" in b2["output"][-1]["content"][0]["text"]
        assert r2.headers["x-modelsaar-deployment"] == r1.headers["x-modelsaar-deployment"] and len(fake.requests) == n + 1
        dec = g.decision(r2.headers["x-modelsaar-request-id"])
        assert "continued from stored response" in dec["compat"]["protocol_notes"] and dec["requirements"]["is_tool_result_turn"] is True
        # Turn 3 continues the chain of two.
        r3 = g.client.post("/v1/responses", json={"model": "auto", "previous_response_id": b2["id"], "input": "Reply with a single word: ready"})
        assert r3.status_code == 200 and r3.json()["output"][-1]["content"][0]["text"] == "ready" and r3.json()["store"] is False
        # Delete: the object and any continuation from it are gone.
        assert g.client.delete(f"/v1/responses/{b1['id']}").json() == {"id": b1["id"], "object": "response", "deleted": True}
        assert g.client.get(f"/v1/responses/{b1['id']}").status_code == 404
        r = g.client.post("/v1/responses", json={"model": "auto", "previous_response_id": b2["id"], "input": "again"})
        assert r.status_code == 404 and r.json()["error"]["code"] == "previous_response_not_found"
    finally:
        g.gw.stop()


def test_store_is_caller_scoped_ttl_bound_and_streams_are_stored_complete(fake):
    g = _gw(fake, ttl_s=1.0)
    try:
        with g.client.stream("POST", "/v1/responses", json={"model": "auto", "input": "hello", "stream": True, "store": True}) as r:
            events = sse(r)
        final = events[-1][1]["response"]
        assert events[-1][0] == "response.completed" and final["store"] is True
        got = g.client.get(f"/v1/responses/{final['id']}").json()
        assert got["status"] == "completed" and got["output"] == final["output"]
        # Another API key cannot read, continue or delete it.
        from modelsaar.config import write_key_file

        other = generate_key("msk")
        write_key_file(g.tmp / "keys/api_keys", [g.api_key, other])
        g.gw.auth.api_keys.append(other)
        oc = httpx.Client(base_url=g.url, headers={"Authorization": f"Bearer {other}"}, timeout=30)
        assert oc.get(f"/v1/responses/{final['id']}").status_code == 404
        assert oc.delete(f"/v1/responses/{final['id']}").status_code == 404
        assert oc.post("/v1/responses", json={"model": "auto", "previous_response_id": final["id"], "input": "x"}).status_code == 404
        time.sleep(1.2)
        assert g.client.get(f"/v1/responses/{final['id']}").status_code == 404, "expired"
        # A failed stream is not stored.
        for m in fake.models.values():
            m.behaviour = "fail_mid_stream"
        with g.client.stream("POST", "/v1/responses", json={"model": "auto", "input": "tell me a long story please now", "stream": True, "store": True}) as r:
            ev = sse(r)
        assert ev[-1][0] == "response.failed" and g.client.get(f"/v1/responses/{ev[-1][1]['response']['id']}").status_code == 404
    finally:
        g.gw.stop()


def test_what_is_still_not_state(fake):
    g = _gw(fake, max_chain=1)
    try:
        for extra in ({"conversation": "conv_1"}, {"background": True}, {"prompt": {"id": "pmpt_1"}}, {"input": [{"type": "item_reference", "id": "msg_1"}]}, {"tools": [{"type": "web_search"}]}):
            r = g.client.post("/v1/responses", json={"model": "auto", "input": "hi", "store": True, **extra})
            assert r.status_code == 400, extra
        a = g.client.post("/v1/responses", json={"model": "auto", "input": "one", "store": True}).json()
        b = g.client.post("/v1/responses", json={"model": "auto", "input": "two", "store": True, "previous_response_id": a["id"]}).json()
        r = g.client.post("/v1/responses", json={"model": "auto", "input": "three", "previous_response_id": b["id"]})
        assert r.status_code == 400 and r.json()["error"]["code"] == "response_chain_too_long"
        for path in (f"/v1/responses/{a['id']}/input_items", f"/v1/responses/{a['id']}/cancel"):
            assert g.client.request("GET" if path.endswith("items") else "POST", path, json=None if path.endswith("items") else {}).status_code == 501
        assert json.loads(g.client.get(f"/v1/responses/{a['id']}").text)["id"] == a["id"]
    finally:
        g.gw.stop()


def test_a_stored_chain_is_one_affinity_session(fake):
    g = _gw(fake)
    try:
        a = g.client.post("/v1/responses", json={"model": "auto", "input": "hello there", "store": True})
        b = g.client.post("/v1/responses", json={"model": "auto", "input": "Write a python def to parse dates", "store": True, "previous_response_id": a.json()["id"]})
        c = g.client.post("/v1/responses", json={"model": "auto", "input": "and again", "previous_response_id": b.json()["id"]})
        assert a.headers["x-modelsaar-deployment"] == b.headers["x-modelsaar-deployment"] == c.headers["x-modelsaar-deployment"]
        d = g.decision(c.headers["x-modelsaar-request-id"])
        assert d["affinity"]["status"] == "found" and d["affinity"]["pinned"] == a.headers["x-modelsaar-deployment"]
    finally:
        g.gw.stop()
