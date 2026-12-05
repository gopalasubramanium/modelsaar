"""Conversations API (expanded roadmap E4): opt-in, caller-isolated, bounded, one turn at a time.
State lives in the gateway's own database on top of the local response store."""

from __future__ import annotations

import threading
import time

import httpx
import pytest
from conftest import build_gateway
from pydantic import ValidationError
from test_protocol_translations import TOOL, sse

from modelsaar.config import (
    ConversationsConfig,
    ProtocolsConfig,
    ResponsesStoreConfig,
    generate_key,
    write_key_file,
)


def _gw(fake, **kw):
    return build_gateway(
        f"http://127.0.0.1:{fake.port}",
        protocols=ProtocolsConfig(responses_store=ResponsesStoreConfig(enabled=True), conversations=ConversationsConfig(enabled=True, **kw)),
    )


def _user(text: str) -> dict:
    return {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}


def test_off_by_default_and_needs_the_response_store(gateway):
    assert gateway.client.post("/v1/conversations", json={}).status_code == 501
    assert gateway.client.get("/v1/conversations/conv_x").status_code == 501
    r = gateway.client.post("/v1/responses", json={"model": "auto", "input": "hi", "conversation": "conv_x"})
    assert r.status_code == 400 and "conversation is not supported" in r.text
    with pytest.raises(ValidationError, match="requires protocols.responses_store.enabled"):
        ProtocolsConfig(conversations=ConversationsConfig(enabled=True))


def test_create_append_respond_list_delete(fake):
    g = _gw(fake)
    try:
        c = g.client.post("/v1/conversations", json={"metadata": {"topic": "demo"}, "items": [_user("My code word is NEBULA.")]})
        assert c.status_code == 200, c.text
        conv = c.json()
        cid = conv["id"]
        assert conv["object"] == "conversation" and conv["metadata"] == {"topic": "demo"} and cid.startswith("conv_")
        assert g.client.get(f"/v1/conversations/{cid}").json() == conv
        # Append: items get ids, the list answer is in insertion order.
        a = g.client.post(f"/v1/conversations/{cid}/items", json={"items": [{"role": "assistant", "content": "Noted."}, _user("Remember it.")]})
        assert a.status_code == 200 and [i["type"] for i in a.json()["data"]] == ["message", "message"] and all(i["id"].startswith("msg_") for i in a.json()["data"])
        # Respond inside the conversation: the three stored items are replayed in front of the new input.
        n = len(fake.requests)
        r = g.client.post("/v1/responses", json={"model": "auto", "conversation": cid, "input": "Reply with a single word: ready", "instructions": "be brief"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["conversation"] == {"id": cid} and body["output"][-1]["content"][0]["text"] == "ready" and body["store"] is False
        assert fake.requests[n]["roles"] == ["system", "user", "assistant", "user", "user"] and len(fake.requests) == n + 1
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert f"conversation {cid}: 3 stored item(s) replayed as history, unmodified" in dec["compat"]["protocol_notes"]
        # The turn's input and output joined the conversation, in order; the instruction did not.
        items = g.client.get(f"/v1/conversations/{cid}/items", params={"order": "asc", "limit": 100}).json()
        assert [(i["type"], i.get("role")) for i in items["data"]] == [("message", "user"), ("message", "assistant"), ("message", "user"), ("message", "user"), ("message", "assistant")]
        assert items["has_more"] is False and items["data"][-1]["content"][0]["text"] == "ready"
        # A second turn sees five items; the object form of the parameter works too.
        r2 = g.client.post("/v1/responses", json={"model": "auto", "conversation": {"id": cid}, "input": "again"})
        assert r2.status_code == 200 and fake.requests[-1]["roles"] == ["user", "assistant", "user", "user", "assistant", "user"]
        assert r2.headers["x-modelsaar-deployment"] == r.headers["x-modelsaar-deployment"]  # one conversation, one affinity session
        # Item retrieval and deletion; conversation deletion; afterwards everything is 404.
        first = items["data"][0]["id"]
        assert g.client.get(f"/v1/conversations/{cid}/items/{first}").json()["id"] == first
        assert g.client.delete(f"/v1/conversations/{cid}/items/{first}").json()["id"] == cid
        assert g.client.get(f"/v1/conversations/{cid}/items/{first}").status_code == 404
        assert g.client.delete(f"/v1/conversations/{cid}").json() == {"id": cid, "object": "conversation.deleted", "deleted": True}
        for call in (lambda: g.client.get(f"/v1/conversations/{cid}"), lambda: g.client.get(f"/v1/conversations/{cid}/items"), lambda: g.client.post("/v1/responses", json={"model": "auto", "conversation": cid, "input": "x"})):
            assert call().status_code == 404
    finally:
        g.gw.stop()


def test_pagination_is_stable_in_both_orders(fake):
    g = _gw(fake)
    try:
        cid = g.client.post("/v1/conversations", json={"items": [_user(f"m{i}") for i in range(7)]}).json()["id"]

        def walk(order: str) -> list[str]:
            seen, after = [], None
            while True:
                page = g.client.get(f"/v1/conversations/{cid}/items", params={"limit": 3, "order": order, **({"after": after} if after else {})}).json()
                seen += [i["content"][0]["text"] for i in page["data"]]
                assert page["first_id"] == page["data"][0]["id"] and page["last_id"] == page["data"][-1]["id"]
                if not page["has_more"]:
                    return seen
                after = page["last_id"]

        assert walk("asc") == [f"m{i}" for i in range(7)] and walk("desc") == [f"m{i}" for i in reversed(range(7))]
        assert len(g.client.get(f"/v1/conversations/{cid}/items").json()["data"]) == 7  # default limit 20, newest first
        for bad in ({"limit": 0}, {"limit": 101}, {"order": "sideways"}, {"after": "msg_unknown"}):
            assert g.client.get(f"/v1/conversations/{cid}/items", params=bad).status_code == 400, bad
    finally:
        g.gw.stop()


def test_another_key_sees_nothing(fake):
    g = _gw(fake)
    try:
        other = generate_key("msk")
        write_key_file(g.tmp / "keys/api_keys", [g.api_key, other])
        g.gw.auth.api_keys.append(other)
        oc = httpx.Client(base_url=g.url, headers={"Authorization": f"Bearer {other}"}, timeout=30)
        cid = g.client.post("/v1/conversations", json={"items": [_user("private")]}).json()["id"]
        assert oc.get("/v1/models").status_code == 200  # a valid key of its own
        for call in (
            lambda: oc.get(f"/v1/conversations/{cid}"),
            lambda: oc.delete(f"/v1/conversations/{cid}"),
            lambda: oc.get(f"/v1/conversations/{cid}/items"),
            lambda: oc.post(f"/v1/conversations/{cid}/items", json={"items": [_user("intrusion")]}),
            lambda: oc.post("/v1/responses", json={"model": "auto", "conversation": cid, "input": "x"}),
        ):
            r = call()
            assert r.status_code == 404 and "not found for this API key" in r.text
        assert len(g.client.get(f"/v1/conversations/{cid}/items").json()["data"]) == 1, "nothing was added or removed"
        assert g.client.get("/v1/conversations/x", headers={"Authorization": "Bearer nope"}).status_code == 401
    finally:
        g.gw.stop()


def test_one_turn_at_a_time(fake):
    fake.models["small:1b"].behaviour = "slow"
    g = _gw(fake)
    try:
        cid = g.client.post("/v1/conversations", json={}).json()["id"]
        results: list[int] = []
        t = threading.Thread(target=lambda: results.append(g.client.post("/v1/responses", json={"model": "ollama/small:1b", "conversation": cid, "input": "first"}).status_code))
        t.start()
        time.sleep(0.3)
        r = g.client.post("/v1/responses", json={"model": "ollama/small:1b", "conversation": cid, "input": "second"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "conversation_locked"
        assert g.client.post(f"/v1/conversations/{cid}/items", json={"items": [_user("meanwhile")]}).status_code == 409
        t.join()
        assert results == [200]
        texts = [i["content"][0]["text"] for i in g.client.get(f"/v1/conversations/{cid}/items", params={"order": "asc"}).json()["data"] if i["role"] == "user"]
        assert texts == ["first"], "the refused turn left no trace"
        # The lock is released: the next turn runs.
        assert g.client.post("/v1/responses", json={"model": "ollama/small:1b", "conversation": cid, "input": "third"}).status_code == 200
    finally:
        fake.models["small:1b"].behaviour = "ok"
        g.gw.stop()


def test_failed_turn_adds_nothing_and_releases_the_turn(fake):
    g = _gw(fake)
    try:
        cid = g.client.post("/v1/conversations", json={"items": [_user("kept")]}).json()["id"]
        fake.models["small:1b"].behaviour = "error_500"
        r = g.client.post("/v1/responses", json={"model": "ollama/small:1b", "conversation": cid, "input": "lost"})
        assert r.status_code >= 500
        fake.models["small:1b"].behaviour = "ok"
        assert [i["content"][0]["text"] for i in g.client.get(f"/v1/conversations/{cid}/items").json()["data"]] == ["kept"]
        # Refused before dispatch (two ways to continue at once): nothing added, turn free.
        r = g.client.post("/v1/responses", json={"model": "auto", "conversation": cid, "previous_response_id": "resp_x", "input": "x"})
        assert r.status_code == 400 and "two different ways to continue" in r.text
        assert g.client.post("/v1/responses", json={"model": "auto", "conversation": cid, "input": "works"}).status_code == 200
    finally:
        fake.models["small:1b"].behaviour = "ok"
        g.gw.stop()


def test_bounds_and_storable_item_types(fake):
    g = _gw(fake, max_items=4, max_item_bytes=400, max_conversations_per_key=2)
    try:
        cid = g.client.post("/v1/conversations", json={"items": [_user("a"), _user("b"), _user("c")]}).json()["id"]
        n = len(fake.requests)
        # One input item plus at least one output item would exceed max_items=4: refused before any dispatch.
        r = g.client.post("/v1/responses", json={"model": "auto", "conversation": cid, "input": "d"})
        assert r.status_code == 400 and r.json()["error"]["code"] == "conversation_full" and "does not truncate or summarise" in r.text and len(fake.requests) == n
        assert g.client.post(f"/v1/conversations/{cid}/items", json={"items": [_user("x"), _user("y")]}).status_code == 400
        assert g.client.post(f"/v1/conversations/{cid}/items", json={"items": [_user("z" * 500)]}).status_code == 413
        for bad in ({"type": "reasoning", "content": [{"type": "reasoning_text", "text": "t"}]}, {"type": "item_reference", "id": "x"}, {"type": "file_search_call"}, "text"):
            r = g.client.post(f"/v1/conversations/{cid}/items", json={"items": [bad]})
            assert r.status_code == 400, bad
        # Content the Responses translation cannot replay is refused at the door, not at the next turn.
        r = g.client.post(f"/v1/conversations/{cid}/items", json={"items": [{"type": "message", "role": "user", "content": [{"type": "input_file", "file_id": "f"}]}]})
        assert r.status_code == 400 and len(g.client.get(f"/v1/conversations/{cid}/items").json()["data"]) == 3
        assert g.client.post("/v1/conversations", json={"metadata": {"k": 1}}).status_code == 400
        assert g.client.post("/v1/conversations", json={}).status_code == 200
        assert g.client.post("/v1/conversations", json={}).status_code == 429  # max_conversations_per_key=2
    finally:
        g.gw.stop()


def test_tool_round_trip_and_streaming_inside_a_conversation(fake):
    g = _gw(fake)
    try:
        cid = g.client.post("/v1/conversations", json={}).json()["id"]
        r1 = g.client.post("/v1/responses", json={"model": "auto", "conversation": cid, "tools": [TOOL], "input": "What is the weather in Paris?"})
        assert r1.status_code == 200, r1.text
        call = [o for o in r1.json()["output"] if o["type"] == "function_call"][0]
        # The client sends only the tool output; the stored call supplies the rest.
        r2 = g.client.post("/v1/responses", json={"model": "auto", "conversation": cid, "tools": [TOOL], "input": [{"type": "function_call_output", "call_id": call["call_id"], "output": "sunny"}]})
        assert r2.status_code == 200, r2.text
        assert fake.requests[-1]["roles"] == ["user", "assistant", "tool"]
        kinds = [i["type"] for i in g.client.get(f"/v1/conversations/{cid}/items", params={"order": "asc"}).json()["data"]]
        assert kinds == ["message", "function_call", "function_call_output", "message"]
        # Streamed turn: stored when the stream completes, and the turn lock is released by the stream's end.
        with g.client.stream("POST", "/v1/responses", json={"model": "auto", "conversation": cid, "stream": True, "input": "Reply with a single word: ready"}) as resp:
            assert resp.status_code == 200
            events = sse(resp)
        assert events[-1][0] == "response.completed" and events[-1][1]["response"]["conversation"] == {"id": cid}
        after = g.client.get(f"/v1/conversations/{cid}/items", params={"order": "asc"}).json()["data"]
        assert len(after) == 6 and after[-1]["content"][0]["text"] == "ready"
        assert g.client.post("/v1/responses", json={"model": "auto", "conversation": cid, "input": "next"}).status_code == 200
    finally:
        g.gw.stop()


def test_ttl_expiry_and_turn_lock_expiry(fake, tmp_path):
    g = _gw(fake, ttl_s=1.0)
    try:
        cid = g.client.post("/v1/conversations", json={"items": [_user("short-lived")]}).json()["id"]
        assert g.client.get(f"/v1/conversations/{cid}").status_code == 200
        time.sleep(1.3)
        assert g.client.get(f"/v1/conversations/{cid}").status_code == 404, "expired with its items"
        assert g.client.get(f"/v1/conversations/{cid}/items").status_code == 404
    finally:
        g.gw.stop()
    # A turn that never reports back (a process that died mid-request) cannot block a conversation forever.
    from modelsaar.conversations import ConversationError, ConversationStore
    from modelsaar.store import Store

    store = Store(tmp_path / "state.db")
    cs = ConversationStore(store, ConversationsConfig(enabled=True), responses_enabled=True)
    cid = cs.create("key-a", None, [])["id"]
    token = cs.begin_turn(cid, "key-a", hold_s=0.1)
    with pytest.raises(ConversationError) as e:
        cs.begin_turn(cid, "key-a", hold_s=0.1)
    assert e.value.status == 409
    time.sleep(0.15)
    second = cs.begin_turn(cid, "key-a", hold_s=5)
    cs.end_turn(cid, token)  # the stale holder's release must not free the new holder's turn
    with pytest.raises(ConversationError):
        cs.begin_turn(cid, "key-a", hold_s=5)
    cs.end_turn(cid, second)
    assert cs.begin_turn(cid, "key-a", hold_s=5)
    with pytest.raises(ConversationError) as e:
        cs.begin_turn(cid, "key-b", hold_s=5)
    assert e.value.status == 404, "another key cannot even learn that the conversation exists"
    # State survives a restart of the gateway process (same database).
    cs.append(cid, "key-a", cs.normalise([_user("persisted")]))
    again = ConversationStore(store, ConversationsConfig(enabled=True), responses_enabled=True)
    assert [i["content"][0]["text"] for i in again.all_items(cid, "key-a")] == ["persisted"]
    assert ConversationStore(store, ConversationsConfig(enabled=True), responses_enabled=False).enabled is False
    store.close()
