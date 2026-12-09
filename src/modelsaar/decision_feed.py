"""The "why this model answered" decision feed (WO 5.7; docs/tray.md section 7): ``feed.v1``.

Each entry is built from the WO 5.1 allow-list projection (``audit_export.project``, ``projection.v1``), reused
here and not copied. Two fields are not in that projection and come from a separate, feed-only allow-list
(``FEED_ONLY``): ``runner_up`` and ``top_factors``. Both are keyed to the record's *actual* ``chosen``, because a
failover or a spill changes ``chosen`` while ``candidates`` keeps its ranked order.

What never appears, whatever ``security.log_prompts`` says: request or response content (prompts, messages,
completions, reasoning, tool arguments and results, media and their text), client-chosen identifiers (session
ids, the ``user`` field, an unrecognised ``requested_model`` except as its hash, tool names and call ids), the
caller, upstream error text, the free-text ranking ``reasons``, and any record key not listed in ``ENTRY_FIELDS``.
Every string in an entry passes ``admin_console.scrub_text``.

The audit export is not touched: ``projection.v1``, its fields, canonical bytes and hash chain are unchanged.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

from .admin_console import scrub_text
from .audit_export import project

FORMAT = "feed.v1"
DEFAULT_LIMIT = 20
MAX_LIMIT = 100

# The exact key set of one entry, in order (docs/tray.md section 7.1).
ENTRY_FIELDS: tuple[str, ...] = (
    "request_id", "created_at", "endpoint", "requested_model", "alias", "explicit", "task", "chosen", "outcome",
    "stream", "failover_allowed", "failover_note", "pin_reason", "failover_attempts", "excluded_count",
    "blocker_kinds", "escalated_to_cloud", "escalation_reason", "routing_ms", "first_byte_ms", "service_ms",
    "runner_up", "top_factors", "why",
)
FEED_ONLY = ("runner_up", "top_factors")
FACTORS = ("quality", "latency_cost", "residency_cost", "affinity_adjust")
TOP_FACTORS = 3

# Blocker kinds: the first matching pattern, applied to each *sanitised* blocker string from the projection.
# Only the label leaves this module; the sentence never does.
BLOCKER_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("capability_unsupported", re.compile(r"capability \w+ is unsupported")),
    ("capability_unknown", re.compile(r"capability \w+ is (unknown|not supported/verified)")),
    ("context", re.compile(r"context length unknown|effective context \d+ <|exceeds deployment max_output_tokens")),
    ("health", re.compile(r"^backend unhealthy|^deployment not discovered")),
    ("disabled", re.compile(r"^deployment disabled")),
    ("role", re.compile(r"^role mismatch")),
    ("tags", re.compile(r"^alias requires tags")),
    ("field_support", re.compile(r"^backend path cannot honour|remote image URL")),
    ("locality", re.compile(r"^locality policy|is a cloud deployment")),
    ("budget", re.compile(r"remaining budget|_cap\b|cap exhausted")),
    ("redaction", re.compile(r"^redaction_unavailable")),
)
KIND_NAMES = (*(k for k, _ in BLOCKER_KINDS), "other")


class FeedError(ValueError):
    """A malformed ``since`` or ``limit``: HTTP 400."""


def blocker_kind(reason: Any) -> str:
    if isinstance(reason, str):
        for kind, rx in BLOCKER_KINDS:
            if rx.search(reason):
                return kind
    return "other"


def _finite(v: Any) -> float | int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return v


def feed_only(rec: dict[str, Any], chosen: str | None) -> dict[str, Any]:
    """``feed.v1``'s own allow-list: exactly ``runner_up`` and ``top_factors`` (docs/tray.md section 7.1)."""
    cands = [c for c in rec.get("candidates") or [] if isinstance(c, dict) and isinstance(c.get("deployment"), str)]
    runner_up = None
    top: list[dict[str, Any]] = []
    if chosen is not None:
        runner_up = next((c["deployment"] for c in cands if c["deployment"] != chosen), None)
        mine = next((c for c in cands if c["deployment"] == chosen), None)
        if mine is not None:
            for name in FACTORS:
                value = _finite(mine.get(name))
                if value is not None:
                    top.append({"factor": name, "value": value})
                if len(top) == TOP_FACTORS:
                    break
    return {"runner_up": runner_up, "top_factors": top}


def _why(e: dict[str, Any]) -> str:
    """One line built only from fields of the entry (docs/tray.md section 7.1)."""
    head = f"Why {e['chosen']} answered" if e["chosen"] else f"No deployment answered ({e['outcome'] or 'unknown outcome'})"
    detail: list[str] = []
    if e["alias"]:
        detail.append(f"alias {e['alias']}")
    if e["task"]:
        detail.append(f"task {e['task']}")
    if e["excluded_count"]:
        detail.append(f"{e['excluded_count']} excluded")
    if e["failover_allowed"] is False:
        detail.append("pinned" + (f" ({e['pin_reason']})" if e["pin_reason"] else "") + ", no failover")
    if e["escalated_to_cloud"]:
        detail.append("escalated to cloud")
    if e["chosen"] and e["outcome"] and e["outcome"] != "ok":
        detail.append(f"outcome {e['outcome']}")
    return head + (": " + "; ".join(detail) if detail else "")


def _scrub(v: Any) -> Any:
    if isinstance(v, str):
        return scrub_text(v)
    if isinstance(v, list):
        return [_scrub(x) for x in v]
    if isinstance(v, dict):
        return {k: _scrub(x) for k, x in v.items()}
    return v


def entry(rec: dict[str, Any], recorded_at: float) -> dict[str, Any]:
    """One ``feed.v1`` entry: projected fields, counts derived from them, and the two feed-only fields."""
    rec = rec if isinstance(rec, dict) else {}
    p = project(rec, recorded_at)  # projection.v1: the only source of every field but the feed-only two
    blockers = p["blockers"] if isinstance(p["blockers"], dict) else {}
    kinds: dict[str, int] = {}
    for reasons in blockers.values():
        for reason in reasons or []:
            k = blocker_kind(reason)
            kinds[k] = kinds.get(k, 0) + 1
    e: dict[str, Any] = {
        "request_id": p["request_id"],
        "created_at": p["created_at"],
        "endpoint": p["endpoint"],
        "requested_model": p["requested_model"],
        "alias": p["alias"],
        "explicit": p["explicit"],
        "task": p["primary_task"],
        "chosen": p["chosen"],
        "outcome": p["outcome"],
        "stream": p["stream"],
        "failover_allowed": p["failover_allowed"],
        "failover_note": p["failover_note"],
        "pin_reason": p["pin_reason"],
        "failover_attempts": p["failover_attempts"],
        "excluded_count": len(blockers),
        "blocker_kinds": dict(sorted(kinds.items(), key=lambda kv: KIND_NAMES.index(kv[0]))),
        "escalated_to_cloud": p["escalated_to_cloud"],
        "escalation_reason": p["escalation_reason"],
        "routing_ms": p["routing_ms"],
        "first_byte_ms": p["first_byte_ms"],
        "service_ms": p["service_ms"],
        **feed_only(rec, p["chosen"]),
        "why": "",
    }
    e = _scrub(e)
    e["why"] = scrub_text(_why(e))
    if tuple(e) != ENTRY_FIELDS:  # pragma: no cover - a programming error, never data-dependent
        raise RuntimeError("feed.v1 key set drifted")
    return e


# --------------------------------------------------------------------------- #
# Cursor and paging
# --------------------------------------------------------------------------- #
_RID = re.compile(r"[A-Za-z0-9_\-]{1,128}")


def make_cursor(recorded_at: float, request_id: str) -> str:
    """An opaque position in ``(recorded_at, request_id)`` order. ``repr`` keeps the float exact."""
    return f"v1~{recorded_at!r}~{request_id}"


def parse_cursor(text: str) -> tuple[float, str]:
    parts = text.split("~")
    if len(parts) != 3 or parts[0] != "v1" or not _RID.fullmatch(parts[2]):
        raise FeedError("since must be a cursor returned by this endpoint")
    try:
        ts = float(parts[1])
    except ValueError:
        raise FeedError("since must be a cursor returned by this endpoint") from None
    if not math.isfinite(ts):
        raise FeedError("since must be a cursor returned by this endpoint")
    return ts, parts[2]


def parse_limit(text: str | None) -> int:
    if text is None or text == "":
        return DEFAULT_LIMIT
    try:
        n = int(text)
    except ValueError:
        raise FeedError("limit must be an integer") from None
    return max(1, min(n, MAX_LIMIT))


def page(store, since: str | None, limit: int) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    """One feed page, newest first.

    * Without ``since``: the newest ``limit`` decisions.
    * With ``since``: the ``limit`` decisions recorded next after that cursor (oldest of them first in the scan,
      returned newest first), and ``more`` says whether newer ones remain. Polling with the returned ``cursor``
      therefore never skips a decision, and the same cursor always returns the same page while those rows stand.
    """
    after = parse_cursor(since) if since else None
    rows, more = store.decision_feed(after, limit) if store is not None else ([], False)
    entries = []
    for _rid, recorded_at, raw in rows:
        try:
            rec = json.loads(raw)
        except ValueError:
            rec = {}
        entries.append(entry(rec, recorded_at))
    cursor = make_cursor(rows[0][1], rows[0][0]) if rows else since
    return {"format": FORMAT, "entries": entries, "cursor": cursor, "more": more, "limit": limit}
