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
* one writer at a time per conversation. A response that names a conversation holds its *turn* from
  before the history is read until its items are committed; a second response, an append, an item
  delete or the conversation's own delete during that time is refused with ``409`` — nothing can alter
  the history a running response was given. A streaming turn renews its hold with every frame, so a long
  stream keeps it; the hold expires ``turn_timeout_s`` after the last sign of life, so a request that
  dies cannot block a conversation forever;
* a turn is committed atomically and only by its owner: the turn's input and output items are inserted
  in one transaction, after checking that this request still owns the turn. A turn whose hold was lost
  to another writer is **not** stored and the response says so (``409 conversation_turn_lost`` /
  ``response.failed``) — a committed turn is never interleaved with another and never dropped silently;
* a conversation with a turn in progress does not expire under it;
* one stored representation: an item is serialised once (compact UTF-8 JSON); ``max_item_bytes`` is the
  size of exactly those bytes, and those bytes are what is stored.

This is **content at rest** (prompts, answers, tool arguments and results) in the gateway's state database,
which is why it is opt-in, time-limited and deletable. Not provided: background runs, items
of types the Responses translation cannot replay (files, audio, encrypted reasoning).
"""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from .config import ConversationsConfig
from .protocol.responses import HOSTED_ITEM_PREFIX, HOSTED_ITEM_TYPES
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
# Hosted tool items (hosted_tools.py) are replayable too: each carries its call and its result.
REPLAYABLE = ("message", "function_call", "function_call_output", *HOSTED_ITEM_TYPES)
_PREFIX = {"message": "msg", "function_call": "fc", "function_call_output": "fco", **HOSTED_ITEM_PREFIX}
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class ConversationError(Exception):
    def __init__(self, message: str, status: int, code: str, param: str | None = None) -> None:
        super().__init__(message)
        self.message, self.status, self.code, self.param = message, status, code, param


def encode_item(item: dict[str, Any]) -> str:
    """The one stored representation of an item: compact JSON, non-ASCII kept as is (UTF-8 on disk)."""
    return json.dumps(item, ensure_ascii=False, separators=(",", ":"))


def stored_bytes(blob: str) -> int:
    """Size of the stored representation in bytes (UTF-8), which is what ``max_item_bytes`` limits."""
    return len(blob.encode("utf-8"))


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

    @contextmanager
    def _tx(self) -> Iterator[Any]:
        """One atomic unit of work on the state database: everything inside commits together or not at all."""
        with self.store._lock:  # type: ignore[union-attr]
            conn = self.store._conn  # type: ignore[union-attr]
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def _active(self) -> set[str]:
        now = time.monotonic()
        return {cid for cid, (_, exp) in self._turns.items() if exp > now}

    def _expire(self) -> None:
        active = self._active()  # a conversation does not expire under a turn in progress
        with self._tx() as conn:
            dead = [r[0] for r in conn.execute("SELECT id FROM conversations WHERE expires_at < ?", (time.time(),)).fetchall() if r[0] not in active]
            for cid in dead:
                conn.execute("DELETE FROM conversation_items WHERE conversation_id=?", (cid,))
                conn.execute("DELETE FROM conversations WHERE id=?", (cid,))
        for cid in dead:
            self._turns.pop(cid, None)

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
    def normalise(self, items: Any, where: str = "items", keep_ids: bool = False) -> list[dict[str, Any]]:
        """Validate items for storage and give each one an id. Only replayable types; bounded size.
        Whether the *content* of an item can be replayed is checked by the caller with the Responses
        translation (the one definition of what a history may contain).

        ``keep_ids`` is for the gateway's own response output: those items already carry the ids the
        caller was given in the response, and the stored item must be the same object under the same id
        (retrievable, deletable, usable as a pagination cursor). Ids supplied by a caller are never kept."""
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
                    "reasoning, files and audio items are not replayed by this gateway)",
                    400, "unsupported_conversation_item", loc,
                )  # fmt: skip
            item = {k: v for k, v in it.items() if k not in ("id", "status")}
            item["type"] = t
            own = it.get("id") if keep_ids else None
            item["id"] = own if isinstance(own, str) and _ID.fullmatch(own) else f"{_PREFIX[t]}_{uuid.uuid4().hex[:24]}"
            size = stored_bytes(encode_item(item))  # the bytes that would be stored, not a character count
            if size > self.cfg.max_item_bytes:
                raise ConversationError(
                    f"{loc}: the item is {size} bytes as stored (UTF-8); the limit is protocols.conversations.max_item_bytes={self.cfg.max_item_bytes}",
                    413, "conversation_item_too_large", loc,
                )  # fmt: skip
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
        with self._tx() as conn:  # the conversation and its initial items exist together or not at all
            conn.execute("INSERT INTO conversations VALUES (?,?,?,?,?)", (cid, caller, now, now + self.cfg.ttl_s, json.dumps(md)))
            self._insert(conn, cid, items)
        return {"id": cid, "object": "conversation", "created_at": int(now), "metadata": md}

    def get(self, cid: str, caller: str) -> dict[str, Any]:
        return self._obj(self._row(cid, caller))

    def update(self, cid: str, caller: str, metadata: Any) -> dict[str, Any]:
        self._row(cid, caller)
        self._q("UPDATE conversations SET metadata=? WHERE id=?", (json.dumps(check_metadata(metadata)), cid))
        self._touch(cid)
        return self.get(cid, caller)

    def delete(self, cid: str, caller: str) -> dict[str, Any]:
        with self.exclusive(cid, caller), self._tx() as conn:  # never under a running turn
            conn.execute("DELETE FROM conversation_items WHERE conversation_id=?", (cid,))
            conn.execute("DELETE FROM conversations WHERE id=?", (cid,))
        return {"id": cid, "object": "conversation.deleted", "deleted": True}

    # ------------------------------------------------------------------ #
    def _insert(self, conn: Any, cid: str, items: list[dict[str, Any]]) -> None:
        """Insert items inside the caller's transaction, in the one stored representation."""
        now = time.time()
        for it in items:
            blob = encode_item(it)
            if stored_bytes(blob) > self.cfg.max_item_bytes:
                raise ConversationError(f"item {it.get('id')!r} exceeds protocols.conversations.max_item_bytes={self.cfg.max_item_bytes}", 413, "conversation_item_too_large")
            conn.execute("INSERT INTO conversation_items (conversation_id, item_id, created_at, item) VALUES (?,?,?,?)", (cid, it["id"], now, blob))

    def count(self, cid: str) -> int:
        return int(self._q("SELECT COUNT(*) FROM conversation_items WHERE conversation_id=?", (cid,))[0][0])

    def room(self, cid: str, caller: str, adding: int) -> None:
        """Refuse before any work when ``adding`` more items would exceed the conversation's bound."""
        self._row(cid, caller)
        if self.count(cid) + adding > self.cfg.max_items:
            raise self._full(cid)

    def _full(self, cid: str) -> ConversationError:
        return ConversationError(
            f"conversation {cid!r} would exceed protocols.conversations.max_items={self.cfg.max_items}; "
            "start a new conversation (the gateway does not truncate or summarise history)",
            400, "conversation_full", "conversation",
        )  # fmt: skip

    def _commit(self, cid: str, caller: str, items: list[dict[str, Any]]) -> None:
        """All of ``items`` or none: existence and ownership of the conversation, the item bound, the inserts
        and the TTL renewal are one transaction."""
        with self._tx() as conn:
            if not conn.execute("SELECT 1 FROM conversations WHERE id=? AND caller=?", (cid, caller)).fetchall():
                raise _not_found(cid)
            n = conn.execute("SELECT COUNT(*) FROM conversation_items WHERE conversation_id=?", (cid,)).fetchall()[0][0]
            if n + len(items) > self.cfg.max_items:
                raise self._full(cid)
            self._insert(conn, cid, items)
            conn.execute("UPDATE conversations SET expires_at=? WHERE id=?", (time.time() + self.cfg.ttl_s, cid))

    def append(self, cid: str, caller: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Append outside a response (the items route). Refused while a turn is running."""
        with self.exclusive(cid, caller):
            self._commit(cid, caller, items)
        return items

    def commit_turn(self, cid: str, caller: str, token: str, items: list[dict[str, Any]]) -> None:
        """Store a finished turn (its input and output items) atomically — only if this request still owns
        the conversation's turn. A hold that was lost to another writer means the history this response was
        given may no longer be the stored one: the turn is not stored and the caller is told."""
        cur = self._turns.get(cid)
        if cur is None or cur[0] != token:
            raise ConversationError(
                f"this response lost its turn on conversation {cid!r} (it outlived protocols.conversations.turn_timeout_s="
                f"{self.cfg.turn_timeout_s:g}s without a sign of life and another request used the conversation); "
                "the answer was produced but NOT stored — retry the turn",
                409, "conversation_turn_lost", "conversation",
            )  # fmt: skip
        self._commit(cid, caller, items)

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
        with self.exclusive(cid, caller):  # never under a running turn: its history must not change mid-response
            self.get_item(cid, caller, item_id)
            with self._tx() as conn:
                conn.execute("DELETE FROM conversation_items WHERE conversation_id=? AND item_id=?", (cid, item_id))
                conn.execute("UPDATE conversations SET expires_at=? WHERE id=?", (time.time() + self.cfg.ttl_s, cid))
        return self.get(cid, caller)

    # ------------------------------------------------------------------ #
    # One writer at a time
    # ------------------------------------------------------------------ #
    def begin_turn(self, cid: str, caller: str, hold_s: float | None = None) -> str:
        """Take the conversation's turn. ``404`` for a conversation that is not this caller's; ``409`` while
        another writer holds it. The hold expires ``hold_s`` (default ``turn_timeout_s``) after the last
        ``renew_turn``; check-and-set has no suspension point, so two requests cannot both get it."""
        self._row(cid, caller)
        now = time.monotonic()
        cur = self._turns.get(cid)
        if cur is not None and cur[1] > now:
            raise ConversationError(
                f"conversation {cid!r} has a response or a change in progress; one writer runs at a time so that two "
                "histories are never interleaved. Retry when it has finished",
                409, "conversation_locked", "conversation",
            )  # fmt: skip
        token = uuid.uuid4().hex
        self._turns[cid] = (token, now + (self.cfg.turn_timeout_s if hold_s is None else hold_s))
        return token

    def renew_turn(self, cid: str, token: str, hold_s: float | None = None) -> bool:
        """A sign of life from the turn's owner (every stream frame): push the expiry out. False when the turn
        is no longer this request's — the owner finds out for certain at ``commit_turn``."""
        cur = self._turns.get(cid)
        if cur is None or cur[0] != token:
            return False
        self._turns[cid] = (token, time.monotonic() + (self.cfg.turn_timeout_s if hold_s is None else hold_s))
        return True

    def end_turn(self, cid: str, token: str) -> None:
        cur = self._turns.get(cid)
        if cur is not None and cur[0] == token:
            self._turns.pop(cid, None)

    @contextmanager
    def exclusive(self, cid: str, caller: str) -> Iterator[None]:
        """A short write outside a response (append, delete): holds the turn for its duration."""
        token = self.begin_turn(cid, caller, 30.0)
        try:
            yield
        finally:
            self.end_turn(cid, token)
