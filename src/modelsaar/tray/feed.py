"""The tray's "Why Model X answered" view: model layer (WO 5.7; docs/tray.md section 7).

A bounded list (default 20) of ``feed.v1`` entries, newest first, refreshed by polling
``GET /admin/decisions/feed`` through the transport with the last cursor, and rendered as text lines. No GUI and no
network library is imported here; tests use a fake transport.

Rendering uses only the documented entry fields, and every string passes ``health.safe_text``, which applies
``admin_console.scrub_text`` and ``security.redact`` and joins onto one line. The feed carries no request or
response content, so neither can the text.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from .health import Unreachable, safe_text

DEFAULT_SIZE = 20
LINE_MAX = 280


class FeedTransport(Protocol):
    def get_feed(self, since: str | None, limit: int) -> tuple[int, Any]: ...


def _ms(v: Any) -> str | None:
    return f"{v} ms" if isinstance(v, int) and not isinstance(v, bool) else None


def _ago(created_at: Any, now: float) -> str:
    """Relative time ("12 s ago") from the entry's ISO ``created_at``; ``?`` when it does not parse."""
    if not isinstance(created_at, str):
        return "?"
    try:
        t = datetime.fromisoformat(created_at.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return "?"
    s = max(0, int(now - t))
    if s < 60:
        return f"{s} s ago"
    if s < 3600:
        return f"{s // 60} min ago"
    if s < 86400:
        return f"{s // 3600} h ago"
    return f"{s // 86400} d ago"


def render_entry(e: dict[str, Any], now: float | None = None) -> str:
    """One line for one entry, following docs/tray.md section 7.1 ("Shown as"): the relative time and the endpoint,
    the "why" sentence, the pin note and the blocker kinds, then each marker only when present. ``request_id`` is
    not shown. A line longer than ``LINE_MAX`` is cut, so the least important markers go first."""
    now = time.time() if now is None else now
    parts: list[str] = [f"{_ago(e.get('created_at'), now)} [{e.get('endpoint') or '?'}] {e.get('why') or ''}".rstrip()]
    if e.get("failover_allowed") is False and e.get("failover_note"):
        parts.append(f"note: {e['failover_note']}")
    kinds = e.get("blocker_kinds")
    if isinstance(kinds, dict) and kinds:
        parts.append(", ".join(f"{n} {k}" for k, n in kinds.items()))
    if e.get("explicit") is True:
        parts.append("named directly")
    if e.get("stream") is True:
        parts.append("stream")
    if e.get("runner_up"):
        parts.append(f"runner-up {e['runner_up']}")
    factors = [f"{f.get('factor')} {f.get('value'):g}" for f in e.get("top_factors") or []
               if isinstance(f, dict) and isinstance(f.get("value"), (int, float)) and not isinstance(f.get("value"), bool)]
    if factors:
        parts.append(", ".join(factors))
    attempts = e.get("failover_attempts")
    if isinstance(attempts, list) and attempts:
        parts.append(f"tried after {len(attempts)} other(s)")
    if e.get("escalated_to_cloud"):
        parts.append("cloud" + (f" ({e['escalation_reason']})" if e.get("escalation_reason") else ""))
    latency = _ms(e.get("service_ms")) or _ms(e.get("first_byte_ms"))
    if latency:
        parts.append(latency)
    return safe_text(" · ".join(parts), limit=LINE_MAX)


@dataclass
class FeedView:
    transport: FeedTransport | None  # None when there is no admin key: nothing is requested
    size: int = DEFAULT_SIZE
    entries: list[dict[str, Any]] = field(default_factory=list)
    cursor: str | None = None
    behind: bool = False  # the last page said more decisions are waiting (the next poll continues)
    status: str = "not polled yet"

    def poll(self) -> list[dict[str, Any]]:
        """One request; merges new entries on top, keeps at most ``size``. Returns the entries that were new."""
        if self.transport is None:
            self.status = "no admin key"
            return []
        try:
            code, payload = self.transport.get_feed(self.cursor, self.size)
        except Unreachable:
            self.status = "gateway not reachable"
            return []
        if code in (401, 403):
            self.status = "admin key refused"
            return []
        if code != 200 or not isinstance(payload, dict) or not isinstance(payload.get("entries"), list):
            self.status = f"unexpected response (HTTP {int(code)})"
            return []
        new = [e for e in payload["entries"] if isinstance(e, dict) and isinstance(e.get("request_id"), str)]
        ids = {e["request_id"] for e in new}
        self.entries = (new + [e for e in self.entries if e.get("request_id") not in ids])[: self.size]
        if isinstance(payload.get("cursor"), str):
            self.cursor = payload["cursor"]
        self.behind = payload.get("more") is True
        self.status = "ok"
        return new

    def render(self, now: float | None = None) -> list[str]:
        if not self.entries:
            return [safe_text(f"no decisions yet ({self.status})")]
        return [render_entry(e, now) for e in self.entries]
