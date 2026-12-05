"""Conversations API (expanded roadmap E4): opt-in, caller-isolated, bounded, one turn at a time.
State lives in the gateway's own database on top of the local response store."""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
from conftest import build_gateway
from pydantic import ValidationError
from test_protocol_translations import TOOL, sse

from modelsaar import conversations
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
    third = cs.begin_turn(cid, "key-a", hold_s=5)
    with pytest.raises(ConversationError) as e:
        cs.begin_turn(cid, "key-b", hold_s=5)
    assert e.value.status == 404, "another key cannot even learn that the conversation exists"
    cs.end_turn(cid, third)
    # State survives a restart of the gateway process (same database).
    cs.append(cid, "key-a", cs.normalise([_user("persisted")]))
    again = ConversationStore(store, ConversationsConfig(enabled=True), responses_enabled=True)
    assert [i["content"][0]["text"] for i in again.all_items(cid, "key-a")] == ["persisted"]
    assert ConversationStore(store, ConversationsConfig(enabled=True), responses_enabled=False).enabled is False
    store.close()


# --------------------------------------------------------------------------- #
# Review of #40: one stored representation, atomic commits, turn ownership, writers serialised
# --------------------------------------------------------------------------- #
def _store(tmp_path, **cfg):
    from modelsaar.conversations import ConversationStore
    from modelsaar.store import Store

    store = Store(tmp_path / "state.db")
    return store, ConversationStore(store, ConversationsConfig(enabled=True, **cfg), responses_enabled=True)


def test_item_limit_is_utf8_bytes_of_the_stored_representation(tmp_path):
    from modelsaar.conversations import ConversationError, encode_item, stored_bytes

    store, cs = _store(tmp_path, max_item_bytes=400)
    try:
        cid = cs.create("k", None, [])["id"]
        # 150 characters that are 3 bytes each: 150 "characters" would pass a character count, 450+ bytes must not.
        wide = cs_item = None
        with pytest.raises(ConversationError) as e:
            cs.normalise([_user("\u6f22" * 150)])
        assert e.value.status == 413 and "bytes as stored (UTF-8)" in e.value.message
        # The limit is exact for the bytes that are written: an item of exactly max_item_bytes is accepted ...
        probe = cs.normalise([_user("")])[0]
        overhead = stored_bytes(encode_item(probe))
        n = (400 - overhead) // 3
        pad = 400 - overhead - 3 * n
        wide = cs.normalise([_user("\u6f22" * n + "a" * pad)])[0]
        assert stored_bytes(encode_item(wide)) == 400
        cs.append(cid, "k", [wide])
        # ... and the stored bytes are that representation, byte for byte (non-ASCII is not escaped on disk).
        raw = store._conn.execute("SELECT item FROM conversation_items WHERE conversation_id=?", (cid,)).fetchall()[0][0]
        assert raw == encode_item(wide) and len(raw.encode("utf-8")) == 400 and "\\u" not in raw
        cs_item = cs.all_items(cid, "k")[0]
        assert cs_item == wide
        # ... one byte more is refused.
        with pytest.raises(ConversationError):
            cs.normalise([_user("\u6f22" * n + "a" * (pad + 1))])
    finally:
        store.close()


def test_a_turn_is_committed_atomically(tmp_path):
    from modelsaar.conversations import ConversationError

    store, cs = _store(tmp_path, max_items=5)
    try:
        cid = cs.create("k", None, cs.normalise([_user("kept")]))["id"]
        token = cs.begin_turn(cid, "k")
        items = cs.normalise([_user("in"), {"role": "assistant", "content": "out"}])
        dup = dict(items[0])  # the same item id twice: the second insert violates the unique key mid-transaction
        with pytest.raises(Exception):  # noqa: B017, PT011 - sqlite3.IntegrityError from the storage layer
            cs.commit_turn(cid, "k", token, [items[0], items[1], dup])
        assert [i["content"][0]["text"] for i in cs.all_items(cid, "k")] == ["kept"], "rolled back: no partial turn"
        # The bound is part of the same transaction: 1 stored + 5 new > max_items=5 -> nothing is added.
        many = cs.normalise([_user(f"m{i}") for i in range(5)])
        with pytest.raises(ConversationError) as e:
            cs.commit_turn(cid, "k", token, many)
        assert e.value.code == "conversation_full" and len(cs.all_items(cid, "k")) == 1
        cs.commit_turn(cid, "k", token, items)
        assert len(cs.all_items(cid, "k")) == 3
        cs.end_turn(cid, token)
    finally:
        store.close()


def test_only_the_owner_of_the_turn_commits(tmp_path):
    from modelsaar.conversations import ConversationError

    store, cs = _store(tmp_path, turn_timeout_s=0.1)
    try:
        cid = cs.create("k", None, [])["id"]
        slow = cs.begin_turn(cid, "k")
        time.sleep(0.15)  # the slow turn gave no sign of life for longer than turn_timeout_s
        fast = cs.begin_turn(cid, "k")  # another request takes the conversation ...
        cs.commit_turn(cid, "k", fast, cs.normalise([_user("fast turn")]))
        cs.end_turn(cid, fast)  # ... and finishes
        with pytest.raises(ConversationError) as e:
            cs.commit_turn(cid, "k", slow, cs.normalise([_user("slow turn")]))
        assert e.value.status == 409 and e.value.code == "conversation_turn_lost" and "NOT stored" in e.value.message
        assert [i["content"][0]["text"] for i in cs.all_items(cid, "k")] == ["fast turn"], "never interleaved, never half-stored"
        # While the other request still holds the turn, the stale owner cannot commit either.
        slow2 = cs.begin_turn(cid, "k")
        time.sleep(0.15)
        holder = cs.begin_turn(cid, "k")
        with pytest.raises(ConversationError):
            cs.commit_turn(cid, "k", slow2, cs.normalise([_user("x")]))
        assert cs.renew_turn(cid, slow2) is False and cs.renew_turn(cid, holder) is True
        cs.end_turn(cid, slow2)  # a stale release does not free the holder
        with pytest.raises(ConversationError):
            cs.begin_turn(cid, "k")
        cs.end_turn(cid, holder)
    finally:
        store.close()


def test_signs_of_life_keep_a_long_turn_and_an_expired_unclaimed_turn_still_commits(tmp_path):
    from modelsaar.conversations import ConversationError

    store, cs = _store(tmp_path, turn_timeout_s=0.2)
    try:
        cid = cs.create("k", None, [])["id"]
        token = cs.begin_turn(cid, "k")
        for _ in range(4):  # 0.4 s in total, twice the timeout, renewed every 0.1 s
            time.sleep(0.1)
            assert cs.renew_turn(cid, token) is True
            with pytest.raises(ConversationError):
                cs.begin_turn(cid, "k")
        # No sign of life for longer than the timeout, but nobody else used the conversation meanwhile:
        # the history this turn was given is still the stored one, so its commit is valid.
        time.sleep(0.25)
        cs.commit_turn(cid, "k", token, cs.normalise([_user("late but unchallenged")]))
        assert len(cs.all_items(cid, "k")) == 1
        cs.end_turn(cid, token)
    finally:
        store.close()


def test_writes_outside_a_response_wait_for_the_turn_and_expiry_does_not_run_under_it(tmp_path, monkeypatch):
    from modelsaar.conversations import ConversationError

    # Expiry is a property of elapsed time, independent of how long SQLite or CI takes.
    now = 100.0
    monkeypatch.setattr(conversations, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now))
    store, cs = _store(tmp_path, ttl_s=0.2, turn_timeout_s=5)
    try:
        cid = cs.create("k", None, cs.normalise([_user("first")]))["id"]
        first = cs.all_items(cid, "k")[0]["id"]
        token = cs.begin_turn(cid, "k")
        for write in (lambda: cs.append(cid, "k", cs.normalise([_user("meanwhile")])), lambda: cs.delete_item(cid, "k", first), lambda: cs.delete(cid, "k")):
            with pytest.raises(ConversationError) as e:
                write()
            assert e.value.status == 409 and e.value.code == "conversation_locked"
        assert [i["id"] for i in cs.all_items(cid, "k")] == [first], "the history the turn was given is unchanged"
        # The conversation's TTL passes while the turn runs: it is not expired under the turn, and the commit lands.
        now += 0.3
        assert cs.get(cid, "k")["id"] == cid
        cs.commit_turn(cid, "k", token, cs.normalise([_user("second")]))
        cs.end_turn(cid, token)
        assert len(cs.all_items(cid, "k")) == 2
        # Afterwards the writes work, and an idle conversation expires as before.
        cs.delete_item(cid, "k", first)
        now += 0.3
        with pytest.raises(ConversationError) as e:
            cs.get(cid, "k")
        assert e.value.status == 404
    finally:
        store.close()


def test_a_streamed_turn_that_lost_its_turn_fails_visibly_and_is_not_stored(fake):
    """A stream with gaps longer than turn_timeout_s is overtaken by another request. Its answer was
    produced, but its history is no longer the stored one: the stream ends as response.failed, nothing of
    it is stored, and the overtaking turn is intact."""
    g = _gw(fake, turn_timeout_s=0.2)
    try:
        cid = g.client.post("/v1/conversations", json={}).json()["id"]
        events: list = []

        def slow_stream():
            with g.client.stream("POST", "/v1/responses", json={"model": "ollama/small:1b", "conversation": cid, "stream": True, "input": "Reply with a single word: ready"}) as resp:
                events.extend(sse(resp))

        fake.models["small:1b"].token_delay_s = 2.0  # one long gap between the first frame and the answer
        cs = g.gw.app.state.gw.conversations
        t = threading.Thread(target=slow_stream)
        t.start()
        # Deterministic hand-over: wait until the stream holds the turn, then until that hold has run out
        # (no frame arrives during the 2 s gap), and only then send the overtaking request.
        deadline = time.monotonic() + 10
        while cid not in cs._turns and time.monotonic() < deadline:
            time.sleep(0.01)
        assert cid in cs._turns, "the stream took the turn"
        while cs._turns.get(cid, ("", 0.0))[1] > time.monotonic() and time.monotonic() < deadline:
            time.sleep(0.01)
        fake.models["plain:3b"].token_delay_s = 0.0
        r = g.client.post("/v1/responses", json={"model": "ollama/plain:3b", "conversation": cid, "input": "overtaking turn"})
        assert r.status_code == 200, r.text
        t.join()
        last = events[-1]
        assert last[0] == "response.failed" and last[1]["response"]["error"]["code"] == "conversation_turn_lost", last
        assert not any(name == "response.completed" for name, _ in events)
        texts = [i["content"][0]["text"] for i in g.client.get(f"/v1/conversations/{cid}/items", params={"order": "asc"}).json()["data"] if i["role"] == "user"]
        assert texts == ["overtaking turn"]
    finally:
        fake.models["small:1b"].token_delay_s = 0.0
        g.gw.stop()


def test_a_long_stream_with_regular_frames_keeps_its_turn(fake, monkeypatch):
    # Advance only the conversation lease clock. Network and test deadlines remain real.
    now = 100.0
    monkeypatch.setattr(conversations, "time", SimpleNamespace(time=time.time, monotonic=lambda: now))
    finish = threading.Event()
    original_stream = fake._stream

    async def paused_before_completion(*args, **kwargs):
        nonlocal now
        now += 0.75  # the first regular frame arrives before the one-second lease expires
        async for chunk in original_stream(*args, **kwargs):
            if chunk.startswith(b"data: [DONE]"):
                assert await asyncio.to_thread(finish.wait, 10), "contender did not finish"
            yield chunk

    monkeypatch.setattr(fake, "_stream", paused_before_completion)
    g = _gw(fake, turn_timeout_s=1.0)
    try:
        cid = g.client.post("/v1/conversations", json={}).json()["id"]
        request = {"model": "ollama/small:1b", "conversation": cid, "stream": True, "input": "tell me a story"}
        with g.client.stream("POST", "/v1/responses", json=request) as response:
            frames = response.iter_lines()
            assert any(line == "event: response.output_text.delta" for line in frames)
            now += 0.5  # the original lease expired; only a renewal can exclude the contender
            try:
                contender = g.client.post("/v1/responses", json={"model": "ollama/plain:3b", "conversation": cid, "input": "intruder"})
                assert contender.status_code == 409, contender.text
                assert contender.json()["error"]["code"] == "conversation_locked"
            finally:
                finish.set()
            assert "event: response.completed" in list(frames)
        items = g.client.get(f"/v1/conversations/{cid}/items", params={"order": "asc"}).json()["data"]
        assert [item["content"][0]["text"] for item in items if item["role"] == "user"] == [request["input"]]
    finally:
        finish.set()
        g.gw.stop()


def test_stored_output_items_keep_the_ids_the_response_carried(fake):
    """The caller holds the ids of the response's output items; the conversation must know them under the
    same ids (retrieve, delete, pagination cursor). Ids supplied by a caller on appended items are not kept."""
    g = _gw(fake)
    try:
        cid = g.client.post("/v1/conversations", json={"items": [{**_user("hello"), "id": "msg_callerchosen"}]}).json()["id"]
        r = g.client.post("/v1/responses", json={"model": "auto", "conversation": cid, "input": "Reply with a single word: ready"})
        assert r.status_code == 200, r.text
        out_ids = [it["id"] for it in r.json()["output"] if it["type"] in ("message", "function_call")]
        items = g.client.get(f"/v1/conversations/{cid}/items", params={"order": "asc"}).json()["data"]
        assert [i["id"] for i in items][-len(out_ids):] == out_ids and items[0]["id"] != "msg_callerchosen"
        got = g.client.get(f"/v1/conversations/{cid}/items/{out_ids[0]}")
        assert got.status_code == 200 and got.json()["content"][0]["text"] == "ready"
        page = g.client.get(f"/v1/conversations/{cid}/items", params={"order": "desc", "after": out_ids[0]}).json()
        assert [i["id"] for i in page["data"]] == [i["id"] for i in reversed(items[:-1])], "an output id is a valid cursor"
        # Streaming: the ids in the terminal event are the stored ids too.
        with g.client.stream("POST", "/v1/responses", json={"model": "auto", "conversation": cid, "input": "again", "stream": True}) as s:
            done = [d for name, d in sse(s) if name == "response.completed"][0]["response"]
        sid = [it["id"] for it in done["output"] if it["type"] == "message"][0]
        assert g.client.get(f"/v1/conversations/{cid}/items/{sid}").status_code == 200
        assert g.client.delete(f"/v1/conversations/{cid}/items/{out_ids[0]}").status_code == 200
        assert g.client.get(f"/v1/conversations/{cid}/items/{out_ids[0]}").status_code == 404
    finally:
        g.gw.stop()


def test_an_answer_that_cannot_be_replayed_is_not_stored(fake):
    """A refusal part cannot be replayed as chat history. Stored, it would make every later turn of the
    conversation fail; so the turn is refused visibly, with the refusal text, and nothing is stored."""
    g = _gw(fake)
    try:
        cid = g.client.post("/v1/conversations", json={"items": [_user("hello")]}).json()["id"]
        for m in fake.models.values():
            m.refusal = "I can't help with that."
        # Outside a conversation the refusal is an ordinary answer.
        r = g.client.post("/v1/responses", json={"model": "auto", "input": "do it"})
        assert r.status_code == 200 and r.json()["output"][-1]["content"] == [{"type": "refusal", "refusal": "I can't help with that."}]
        r = g.client.post("/v1/responses", json={"model": "auto", "conversation": cid, "input": "do it"})
        err = r.json()["error"]
        assert r.status_code == 422 and err["code"] == "conversation_output_not_replayable", r.text
        assert "I can't help with that." in err["message"] and "unchanged" in err["message"]
        items = g.client.get(f"/v1/conversations/{cid}/items", params={"order": "asc"}).json()["data"]
        assert len(items) == 1, "neither the input nor the refusal joined the conversation"
        # Streaming preserves the two refusal fragments. A refused turn must also stay out of history.
        for extra, terminal in [({}, "response.completed"), ({"conversation": cid}, "response.failed")]:
            with g.client.stream("POST", "/v1/responses", json={"model": "auto", "input": "do it", "stream": True, **extra}) as stream:
                events = list(sse(stream))
            assert events[-1][0] == terminal
            assert "".join(d["delta"] for name, d in events if name == "response.refusal.delta") == "I can't help with that."
            assert [d["refusal"] for name, d in events if name == "response.refusal.done"] == ["I can't help with that."]
            saved = events[-1][1]["response"]
            assert saved["output"][-1]["content"] == [{"type": "refusal", "refusal": "I can't help with that."}]
            if extra:
                assert saved["error"]["code"] == "conversation_output_not_replayable"
        assert len(g.client.get(f"/v1/conversations/{cid}/items").json()["data"]) == 1
        # The turn was released and the conversation still works.
        for m in fake.models.values():
            m.refusal = None
        r = g.client.post("/v1/responses", json={"model": "auto", "conversation": cid, "input": "Reply with a single word: ready"})
        assert r.status_code == 200, r.text
        assert len(g.client.get(f"/v1/conversations/{cid}/items").json()["data"]) == 3
    finally:
        for m in fake.models.values():
            m.refusal = None
        g.gw.stop()

def test_reasoning_only_incomplete_stream_releases_the_conversation_turn(fake):
    g = _gw(fake)
    try:
        cid = g.client.post("/v1/conversations", json={}).json()["id"]
        model = fake.models["small:1b"]
        model.thinking_tokens = 100
        req = {"model": "ollama/small:1b", "conversation": cid, "input": "Ready?", "max_output_tokens": 8}
        with g.client.stream("POST", "/v1/responses", json={**req, "stream": True}) as stream:
            events = list(sse(stream))
        assert events[-1][0] == "response.incomplete"
        items = g.client.get(f"/v1/conversations/{cid}/items").json()["data"]
        assert [it["role"] for it in items] == ["user"]
        model.thinking_tokens = 0
        assert g.client.post("/v1/responses", json=req).status_code == 200
    finally:
        fake.models["small:1b"].thinking_tokens = 0
        g.gw.stop()
