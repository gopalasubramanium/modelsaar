"""Gateway health for the tray companion: the pure model layer (WO 5.6; docs/tray.md section 6).

No GUI library and no network library is imported here. The poller calls a *transport*, an object with
``get_status() -> (http_status, payload)`` that raises ``Unreachable`` when no connection is made. In use that
is ``transport.LoopbackTransport``; in tests it is a fake. Everything the GUI shows is decided here:

* the state (healthy, degraded, down, auth failure), with the same rule as the admin console's health
  (``admin_console.health``), from the fields ``GET /admin/status`` returns;
* the tooltip text, in which every free-text value passes ``admin_console.scrub_text`` and
  ``security.redact``;
* the poll interval: 5 s after a success, doubling after each failure up to 60 s;
* which menu actions are enabled.

Nothing here reads a key, a configuration file or the clock: the caller passes them in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from ..admin_console import scrub_text
from ..security import redact

HEALTHY = "healthy"
DEGRADED = "degraded"
DOWN = "down"
AUTH_FAILURE = "auth_failure"
CHECKING = "checking"  # before the first poll
STATES = (CHECKING, HEALTHY, DEGRADED, DOWN, AUTH_FAILURE)

LABELS = {
    CHECKING: "checking",
    HEALTHY: "healthy",
    DEGRADED: "degraded",
    DOWN: "down",
    AUTH_FAILURE: "admin key refused",
}

BASE_INTERVAL_S = 5.0
MAX_INTERVAL_S = 60.0
TOOLTIP_MAX = 120  # the shortest common limit is Windows' 127 characters
AUTH_REMEDY = "run `modelsaar keys rotate --admin`, then restart the tray"


class Unreachable(Exception):
    """No HTTP response: the connection was refused, timed out or failed. The message is shown scrubbed."""


class Transport(Protocol):
    def get_status(self) -> tuple[int, Any]: ...


def safe_text(value: Any, limit: int = 160) -> str:
    """Free text as it may be shown: URLs scrubbed, key-like strings removed, one line, cut to ``limit``."""
    text = redact(scrub_text(value, limit=500))
    return " ".join(text.split())[:limit]


@dataclass(frozen=True)
class Health:
    state: str
    reasons: tuple[str, ...] = ()
    remedy: str = ""
    version: str | None = None
    generative_total: int | None = None
    generative_healthy: int | None = None

    @property
    def failed(self) -> bool:
        """Whether this result counts as a failure for the backoff (docs/tray.md section 6)."""
        return self.state in (DOWN, AUTH_FAILURE)

    def tooltip(self) -> str:
        """One line of at most ``TOOLTIP_MAX`` characters: the state, the version and counts when known, the first
        reason and, when there is one (auth failure, missing key, unreachable), the remedy. The remedy is always
        shown whole; only the reason is shortened to make room for it."""
        sep = " · "
        head = [f"ModelSaar: {LABELS[self.state]}"]
        if self.version:
            head.append(f"v{self.version}")
        if self.generative_total is not None:
            head.append(f"{self.generative_healthy}/{self.generative_total} generative healthy")
        tail = [self.remedy] if self.remedy else []
        fixed = sep.join(head + tail)
        if self.reasons:
            room = TOOLTIP_MAX - len(fixed) - len(sep)
            reason = self.reasons[0]
            if room < len(reason):
                reason = reason[: max(room - 1, 0)] + "…" if room > 1 else ""
            if reason:
                return sep.join(head + [reason] + tail)
        text = fixed
        return text if len(text) <= TOOLTIP_MAX else text[: TOOLTIP_MAX - 1] + "…"


INITIAL = Health(CHECKING)


def _version(v: Any) -> str | None:
    if isinstance(v, str) and v and len(v) <= 32 and all(c.isalnum() or c in ".+-_" for c in v):
        return v
    return None


def classify(http_status: int, payload: Any) -> Health:
    """The health shown for one ``GET /admin/status`` response (docs/tray.md section 6)."""
    if http_status in (401, 403):
        return Health(AUTH_FAILURE, (f"the gateway refused the admin key (HTTP {http_status})",), AUTH_REMEDY)
    if http_status != 200:
        return Health(DOWN, (f"the status request returned HTTP {int(http_status)}",))
    if not isinstance(payload, dict) or not isinstance(payload.get("deployments"), list) or "ready" not in payload:
        return Health(DOWN, ("the status response was not in the expected form",))
    version = _version(payload.get("version"))
    gen = [
        d for d in payload["deployments"]
        if isinstance(d, dict) and d.get("role") == "generative" and d.get("enabled", True) is not False
    ]
    healthy = [d for d in gen if isinstance(d.get("state"), dict) and d["state"].get("healthy") is True]
    reasons: list[str] = []
    if payload.get("ready") is not True:
        reasons.append("the gateway has not finished its first discovery")
    if payload.get("last_refresh_error"):
        reasons.append(f"last discovery refresh reported: {safe_text(payload['last_refresh_error'])}")
    if gen and not healthy:
        reasons.append("no generative deployment is healthy")
    elif len(healthy) < len(gen):
        reasons.append(f"{len(gen) - len(healthy)} of {len(gen)} generative deployments are unhealthy")
    if not gen:
        reasons.append("no generative deployment is configured or discovered")
    state = DOWN if (payload.get("ready") is not True or not healthy) else DEGRADED if reasons else HEALTHY
    return Health(state, tuple(reasons), "", version, len(gen), len(healthy))


def unreachable(message: Any) -> Health:
    return Health(DOWN, (f"gateway not reachable: {safe_text(message)}",), "start it with `modelsaar serve`")


NO_KEY = Health(
    AUTH_FAILURE, ("the admin key file is missing or empty",), "run `modelsaar keys rotate --admin` or `modelsaar init`",
)


@dataclass
class Poller:
    """The poll state machine. ``poll()`` makes one request through the transport and returns the new health;
    ``interval`` is how long to wait before the next poll. It never sleeps: the GUI adapter waits."""

    transport: Transport | None  # None when there is no admin key: nothing is requested
    health: Health = INITIAL
    failures: int = 0
    interval: float = BASE_INTERVAL_S
    history: list[str] = field(default_factory=list, repr=False)  # states, newest last (bounded)

    def poll(self) -> Health:
        if self.transport is None:
            result = NO_KEY
        else:
            try:
                code, payload = self.transport.get_status()
            except Unreachable as e:
                result = unreachable(e)
            else:
                result = classify(code, payload)
        self.health = result
        if result.failed:
            self.failures += 1
            self.interval = min(BASE_INTERVAL_S * (2 ** self.failures), MAX_INTERVAL_S)
        else:
            self.failures = 0
            self.interval = BASE_INTERVAL_S
        self.history = (self.history + [result.state])[-20:]
        return result


def menu_actions(health: Health, gateway_is_loopback: bool) -> dict[str, bool]:
    """Which menu items are enabled (docs/tray.md section 6). The browser items need a loopback gateway, not a
    healthy one: the page explains a gateway that is down. Quit is always enabled."""
    del health  # the rule does not depend on the state; kept in the signature for the adapter
    return {"open_console": gateway_is_loopback, "open_status": gateway_is_loopback, "quit": True}
