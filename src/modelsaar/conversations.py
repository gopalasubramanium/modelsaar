"""Opt-in Conversations API: caller-isolated conversation state on top of the local response store.

Off by default (``protocols.conversations.enabled: false``; it also needs ``protocols.responses_store``).
A conversation is an ordered list of *items* — the same item shapes ``POST /v1/responses`` accepts as
``input`` and produces as ``output`` — owned by the API key that created it:

* another key gets ``404`` for every operation, exactly as if the conversation did not exist;
* everything is bounded: conversations per key, items per conversation, bytes per item, a TTL that every
  write renews;
* a response that names a conversation replays the stored items as ordinary history in front of the new
  input, in order and unmodified — no summarising, no truncation — and afterwards appends that turn's
  input and output items. A history that does not fit a deployment's context is a routing refusal, not
  something the gateway shortens;
* one turn at a time per conversation: a second response for the same conversation while one is running
  is refused with ``409`` instead of interleaving two histories. The turn lock expires on its own, so a
  request that dies without cleaning up cannot block a conversation forever.

This is **content at rest** (prompts, answers, tool arguments and results) in the gateway's state database,
which is why it is opt-in, time-limited and deletable. Not provided: background runs, hosted tools, items
of types the Responses translation cannot replay (files, audio, encrypted reasoning).
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from .config import ConversationsConfig
from .store import Store

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY, caller TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL, metadata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS conversation_items (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL, item_id TEXT NOT NULL, created_at REAL NOT NULL,
  item TEXT NOT NULL, UNIQUE (conversation_id, item_id));
CREATE INDEX IF NOT EXISTS conversation_items_conv ON conversation_items (conversation_id, seq);
"""

# Item types that can be stored: exactly what the Responses translation can replay as chat history.
REPLAYABLE = ("message", "function_call", "function_call_output")
_PREFIX = {"message": "msg", "function_call": "fc", "function_call_output": "fco"}


class ConversationError(Exception):
    def __init__(self, message: str, status: int, code: str, param: str | None = None) -> None:
        super().__init__(message)
        self.message, self.status, self.code, self.param = message, status, code, param


def _not_found(cid: str) -> ConversationError:
    return ConversationError(f"conversation {cid!r} was not found for this API key", 404, "conversation_not_found", "conversation")


def check_metadata(md: Any) -> dict[str, str]:
    if md is None:
        return {}
    if not isinstance(md, dict) or len(md) > 16 or not all(isinstance(k, str) and isinstance(v, str) and 0 < len(k) <= 64 and len(v) <= 512 for k, v in md.items()):
        raise ConversationError("metadata must be an object of at most 16 string pairs (keys up to 64, values up to 512 characters)", 400, "invalid_request_error", "metadata")
    return dict(md)


class ConversationStore:
    def __init__(self, store: Store | None, cfg: ConversationsConfig, responses_enabled: bool) -> None:
        self.store, self.cfg = store, cfg
        self._responses_enabled = responses_enabled
        # conversation id -> (turn token, monotonic expiry). In-process: one gateway process owns its state DB.
        self._turns: dict[str, tuple[str, float]] = {}
        if self.enabled:
            with store._lock:  # type: ignore[union-attr]
                store._conn.executescript(_SCHEMA)  # type: ignore[union-attr]
                store._conn.commit()  # type: ignore[union-attr]

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.enabled and self._responses_enabled and self.store is not None)

    def _q(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self.store._lock:  # type: ignore[union-attr]
            rows = self.store._conn.execute(sql, args).fetchall()  # type: ignore[union-attr]
            self.store._conn.commit()  # type: ignore[union-attr]
            return rows

    def _expire(self) -> None:
        dead = [r[0] for r in self._q("SELECT id FROM conversations WHERE expires_at < ?", (time.time(),))]
        for cid in dead:
            self._q("DELETE FROM conversation_items WHERE conversation_id=?", (cid,))
            self._q("DELETE FROM conversations WHERE id=?", (cid,))

    def _row(self, cid: str, caller: str) -> tuple:
        self._expire()
        rows = self._q("SELECT id, created_at, metadata FROM conversations WHERE id=? AND caller=?", (cid, caller))
        if not rows:
            raise _not_found(cid)
        return rows[0]

    @staticmethod
    def _obj(row: tuple) -> dict[str, Any]:
        return {"id": row[0], "object": "conversation", "created_at": int(row[1]), "metadata": json.loads(row[2])}

    def _touch(self, cid: str) -> None:
        self._q("UPDATE conversations SET expires_at=? WHERE id=?", (time.time() + self.cfg.ttl_s, cid))

    # ------------------------------------------------------------------ #
    def normalise(self, items: Any, where: str = "items") -> list[dict[str, Any]]:
        """Validate items for storage and give each one an id. Only replayable types; bounded size.
        Whether the *content* of an item can be replayed is checked by the caller with the Responses
        translation (the one definition of what a history may contain)."""
        if not isinstance(items, list):
            raise ConversationError(f"{where} must be a list of items", 400, "invalid_request_error", where)
        out: list[dict[str, Any]] = []
        for i, it in enumerate(items):
            loc = f"{where}[{i}]"
            if not isinstance(it, dict):
                raise ConversationError(f"{loc}: an item must be an object", 400, "invalid_request_error", loc)
            t = it.get("type") or ("message" if "role" in it else None)
            if t not in REPLAYABLE:
                raise ConversationError(
                    f"{loc}: item type {t!r} cannot be stored in a conversation (storable: {', '.join(REPLAYABLE)}; "
                    "reasoning, files, audio and hosted-tool items are not replayed by this gateway)",
                    400, "unsupported_conversation_item", loc,
                )  # fmt: skip
            item = {k: v for k, v in it.items() if k not in ("id", "status")}
            item["type"] = t
            item["id"] = f"{_PREFIX[t]}_{uuid.uuid4().hex[:24]}"
            if len(json.dumps(item, ensure_ascii=False)) > self.cfg.max_item_bytes:
                raise ConversationError(f"{loc}: item is larger than protocols.conversations.max_item_bytes={self.cfg.max_item_bytes}", 413, "conversation_item_too_large", loc)
            out.append(item)
        return out

    def create(self, caller: str, metadata: Any, items: list[dict[str, Any]]) -> dict[str, Any]:
        self._expire()
        md = check_metadata(metadata)
        n = self._q("SELECT COUNT(*) FROM conversations WHERE caller=?", (caller,))[0][0]
        if n >= self.cfg.max_conversations_per_key:
            raise ConversationError(f"this API key already has protocols.conversations.max_conversations_per_key={self.cfg.max_conversations_per_key} conversations; delete one first", 429, "conversation_limit")
        if len(items) > self.cfg.max_items:
            raise ConversationError(f"a conversation holds at most protocols.conversations.max_items={self.cfg.max_items} items", 400, "conversation_full", "items")
        cid, now = "conv_" + uuid.uuid4().hex[:24], time.time()
        self._q("INSERT INTO conversations VALUES (?,?,?,?,?)", (cid, caller, now, now + self.cfg.ttl_s, json.dumps(md)))
        self._insert(cid, items)
        return {"id": cid, "object": "conversation", "created_at": int(now), "metadata": md}

    def get(self, cid: str, caller: str) -> dict[str, Any]:
        return self._obj(self._row(cid, caller))

    def update(self, cid: str, caller: str, metadata: Any) -> dict[str, Any]:
        self._row(cid, caller)
        self._q("UPDATE conversations SET metadata=? WHERE id=?", (json.dumps(check_metadata(metadata)), cid))
        self._touch(cid)
        return self.get(cid, caller)

    def delete(self, cid: str, caller: str) -> dict[str, Any]:
        self._row(cid, caller)
        self._q("DELETE FROM conversation_items WHERE conversation_id=?", (cid,))
        self._q("DELETE FROM conversations WHERE id=?", (cid,))
        self._turns.pop(cid, None)
        return {"id": cid, "object": "conversation.deleted", "deleted": True}

    # ------------------------------------------------------------------ #
    def _insert(self, cid: str, items: list[dict[str, Any]]) -> None:
        now = time.time()
        for it in items:
            self._q("INSERT INTO conversation_items (conversation_id, item_id, created_at, item) VALUES (?,?,?,?)", (cid, it["id"], now, json.dumps(it, ensure_ascii=False)))

    def count(self, cid: str) -> int:
        return int(self._q("SELECT COUNT(*) FROM conversation_items WHERE conversation_id=?", (cid,))[0][0])

    def room(self, cid: str, caller: str, adding: int) -> None:
        """Refuse before any work when ``adding`` more items would exceed the conversation's bound."""
        self._row(cid, caller)
        if self.count(cid) + adding > self.cfg.max_items:
            raise ConversationError(
                f"conversation {cid!r} would exceed protocols.conversations.max_items={self.cfg.max_items}; "
                "start a new conversation (the gateway does not truncate or summarise history)",
                400, "conversation_full", "conversation",
            )  # fmt: skip

    def append(self, cid: str, caller: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.room(cid, caller, len(items))
        self._insert(cid, items)
        self._touch(cid)
        return items

    def all_items(self, cid: str, caller: str) -> list[dict[str, Any]]:
        self._row(cid, caller)
        return [json.loads(r[0]) for r in self._q("SELECT item FROM conversation_items WHERE conversation_id=? ORDER BY seq", (cid,))]

    def list_items(self, cid: str, caller: str, limit: int, after: str | None, order: str) -> dict[str, Any]:
        self._row(cid, caller)
        desc = order == "desc"
        cursor = None
        if after is not None:
            rows = self._q("SELECT seq FROM conversation_items WHERE conversation_id=? AND item_id=?", (cid, after))
            if not rows:
                raise ConversationError(f"after={after!r} is not an item of this conversation", 400, "invalid_request_error", "after")
            cursor = rows[0][0]
        cmp, direction = ("<", "DESC") if desc else (">", "ASC")
        where = "conversation_id=?" + (f" AND seq {cmp} ?" if cursor is not None else "")
        args: tuple = (cid, cursor, limit + 1) if cursor is not None else (cid, limit + 1)
        rows = self._q(f"SELECT item FROM conversation_items WHERE {where} ORDER BY seq {direction} LIMIT ?", args)  # noqa: S608 - fixed fragments only
        data = [json.loads(r[0]) for r in rows[:limit]]
        return {"object": "list", "data": data, "first_id": data[0]["id"] if data else None, "last_id": data[-1]["id"] if data else None, "has_more": len(rows) > limit}

    def get_item(self, cid: str, caller: str, item_id: str) -> dict[str, Any]:
        self._row(cid, caller)
        rows = self._q("SELECT item FROM conversation_items WHERE conversation_id=? AND item_id=?", (cid, item_id))
        if not rows:
            raise ConversationError(f"item {item_id!r} was not found in conversation {cid!r}", 404, "conversation_item_not_found", "item_id")
        return json.loads(rows[0][0])

    def delete_item(self, cid: str, caller: str, item_id: str) -> dict[str, Any]:
        self.get_item(cid, caller, item_id)
        self._q("DELETE FROM conversation_items WHERE conversation_id=? AND item_id=?", (cid, item_id))
        self._touch(cid)
        return self.get(cid, caller)

    # ------------------------------------------------------------------ #
    # One turn at a time
    # ------------------------------------------------------------------ #
    def begin_turn(self, cid: str, caller: str, hold_s: float) -> str:
        """Take the conversation's turn lock for at most ``hold_s`` seconds. ``404`` for a conversation that is
        not this caller's; ``409`` while another response for it is running."""
        self._row(cid, caller)
        now = time.monotonic()
        cur = self._turns.get(cid)
        if cur is not None and cur[1] > now:
            raise ConversationError(
                f"conversation {cid!r} has a response in progress; one turn runs at a time so that two histories are never "
                "interleaved. Retry when it has finished",
                409, "conversation_locked", "conversation",
            )  # fmt: skip
        token = uuid.uuid4().hex
        self._turns[cid] = (token, now + hold_s)
        return token

    def end_turn(self, cid: str, token: str) -> None:
        cur = self._turns.get(cid)
        if cur is not None and cur[0] == token:
            self._turns.pop(cid, None)
