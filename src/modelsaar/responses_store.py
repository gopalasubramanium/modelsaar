"""Opt-in local response store: the *stateful* part of the Responses API, implemented as real state.

Off by default (``protocols.responses_store.enabled: false``) — then ``store: true`` and
``previous_response_id`` are refused and nothing is kept, as before. When an operator enables it:

* ``store: true`` persists the finished response object and that turn's input in the gateway's own state
  database (mode 0600), scoped to the calling API key and bounded by a TTL. This is **content at rest**:
  it is the one place where the gateway keeps prompts and answers, which is why it is opt-in, per request,
  time-limited and deletable (``DELETE /v1/responses/{id}``).
* ``previous_response_id`` continues from a stored response of the same caller: the stored turns are
  replayed as ordinary conversation history (text and tool calls) in front of the new input, and the
  request is then routed, filtered and admitted like any other — nothing is renamed to look stateful.
  A reference that is unknown, expired or owned by another key is ``404``; a chain longer than
  ``max_chain`` is refused.
* Not state the gateway has: the Conversations API, background runs, hosted tools, encrypted reasoning.
  Stored reasoning items are returned on retrieval but are **not** replayed into the next turn.
"""

from __future__ import annotations

import json
import time
from typing import Any

from .config import ResponsesStoreConfig
from .protocol.openai import ProtocolError
from .protocol.responses import HOSTED_ITEM_TYPES, hosted_item_messages
from .store import Store

_SCHEMA = """
CREATE TABLE IF NOT EXISTS responses (
  id TEXT PRIMARY KEY, caller TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL,
  previous_id TEXT, deployment TEXT, messages TEXT NOT NULL, response TEXT NOT NULL);
"""


class ResponseStoreError(Exception):
    def __init__(self, message: str, status: int, code: str, param: str | None = None) -> None:
        super().__init__(message)
        self.message, self.status, self.code, self.param = message, status, code, param


def output_to_messages(resp: dict[str, Any]) -> list[dict[str, Any]]:
    """A stored response's output as chat history: an assistant message (text + tool calls). A hosted
    tool item (hosted_tools.py) is replayed as the call and the tool result the model saw, in order."""
    out: list[dict[str, Any]] = []
    text, calls = "", []

    def flush() -> None:
        nonlocal text, calls
        if text or calls:
            msg: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        text, calls = "", []

    for item in resp.get("output") or []:
        if item.get("type") == "message":
            text += "".join(p.get("text", "") for p in item.get("content") or [] if p.get("type") == "output_text")
        elif item.get("type") == "function_call":
            calls.append({"id": item.get("call_id"), "type": "function", "function": {"name": item.get("name"), "arguments": item.get("arguments") or "{}"}})
        elif item.get("type") in HOSTED_ITEM_TYPES:
            try:
                call, tool_msg = hosted_item_messages(item)
            except ProtocolError:
                continue
            calls.append(call)
            flush()
            out.append(tool_msg)
    flush()
    return out


class ResponseStore:
    def __init__(self, store: Store | None, cfg: ResponsesStoreConfig) -> None:
        self.store, self.cfg = store, cfg
        if self.enabled:
            with store._lock:  # type: ignore[union-attr]
                store._conn.executescript(_SCHEMA)  # type: ignore[union-attr]
                store._conn.commit()  # type: ignore[union-attr]

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.enabled and self.store is not None)

    def _q(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self.store._lock:  # type: ignore[union-attr]
            rows = self.store._conn.execute(sql, args).fetchall()  # type: ignore[union-attr]
            self.store._conn.commit()  # type: ignore[union-attr]
            return rows

    def _row(self, rid: str, caller: str) -> tuple | None:
        self._q("DELETE FROM responses WHERE expires_at < ?", (time.time(),))
        rows = self._q("SELECT id, previous_id, deployment, messages, response FROM responses WHERE id=? AND caller=?", (rid, caller))
        return rows[0] if rows else None

    def get(self, rid: str, caller: str) -> dict[str, Any] | None:
        row = self._row(rid, caller)
        return json.loads(row[4]) if row else None

    def delete(self, rid: str, caller: str) -> bool:
        if not self._row(rid, caller):
            return False
        self._q("DELETE FROM responses WHERE id=? AND caller=?", (rid, caller))
        return True

    def history(self, rid: str, caller: str) -> tuple[list[dict[str, Any]], str]:
        """Conversation history up to and including response ``rid`` (oldest first) and the chain's root id."""
        chain: list[tuple] = []
        cur: str | None = rid
        while cur:
            row = self._row(cur, caller)
            if row is None:
                raise ResponseStoreError(
                    f"previous_response_id {cur!r} was not found for this API key (never stored, deleted, or older than "
                    f"protocols.responses_store.ttl_s={self.cfg.ttl_s:g}s); send the conversation in `input` instead",
                    404, "previous_response_not_found", "previous_response_id",
                )  # fmt: skip
            chain.append(row)
            if len(chain) > self.cfg.max_chain:
                raise ResponseStoreError(f"response chain is longer than protocols.responses_store.max_chain={self.cfg.max_chain}", 400, "response_chain_too_long", "previous_response_id")
            cur = row[1]
        msgs: list[dict[str, Any]] = []
        for row in reversed(chain):
            msgs.extend(json.loads(row[3]))
            msgs.extend(output_to_messages(json.loads(row[4])))
        return msgs, chain[-1][0]

    def save(self, caller: str, resp: dict[str, Any], turn_messages: list[dict[str, Any]], previous_id: str | None, deployment: str | None) -> None:
        blob, msgs = json.dumps(resp, ensure_ascii=False), json.dumps(turn_messages, ensure_ascii=False)
        if len(blob) + len(msgs) > self.cfg.max_bytes:
            raise ResponseStoreError(f"response is larger than protocols.responses_store.max_bytes={self.cfg.max_bytes}; it was answered but not stored", 413, "response_too_large_to_store")
        now = time.time()
        self._q("INSERT OR REPLACE INTO responses VALUES (?,?,?,?,?,?,?,?)", (resp["id"], caller, now, now + self.cfg.ttl_s, previous_id, deployment, msgs, blob))
