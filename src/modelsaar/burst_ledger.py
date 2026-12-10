"""Hard spend and request caps on cloud burst (ADR-002 section 4, WO 4.4).

The caps are gateway-wide limits over all callers per UTC calendar day and UTC calendar month:
``daily_spend_cap`` and ``monthly_spend_cap`` in the price table's one currency unit (no conversion), and
``daily_request_cap`` in requests. Before a cloud dispatch the gateway *reserves* the maximum cost the request
can have (its input estimate plus its maximum output, at the declared prices) and one request. The
reservation is atomic in the SQLite store, so concurrent reservations cannot exceed a cap, and the counters
survive a restart. After the answer it is *reconciled*: replaced by the cost of the reported ``usage``. When
usage is missing the reservation stands as spent. When nothing was sent (the dispatch provably never left the
gateway) it is released.

Amounts are kept as integer micro-units (one millionth of the currency unit), so comparisons with a cap are
exact; a cost is rounded up and a cap down. The UTC clock is injectable (``BurstLedger.clock``) for tests.
Nothing here sees prompt or completion text: only token counts and prices.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import BurstConfig, BurstPrice
from .store import Store

MICRO = 1_000_000
# Order in which an exceeded cap is reported: the one with the latest reset first, so waiting for the reported
# reset actually helps.
CAP_ORDER = ("monthly_spend_cap", "daily_spend_cap", "daily_request_cap")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_micros_up(x: float) -> int:
    """A cost in micro-units, rounded up (after removing float noise below a micro-unit's millionth)."""
    return int(math.ceil(round(x, 6)))


def cap_micros(cap: float) -> int:
    """A spend cap in micro-units, rounded down."""
    return int(math.floor(round(cap * MICRO, 6)))


def units(micros: int) -> float:
    return round(micros / MICRO, 6)


def cost_micros(price: BurstPrice, input_tokens: int, output_tokens: int) -> int:
    """Price is per million tokens, so tokens x price is already micro-units."""
    return to_micros_up(input_tokens * float(price.input_per_million) + output_tokens * float(price.output_per_million))


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Periods:
    day: str
    month: str
    day_resets_at: str
    month_resets_at: str

    @classmethod
    def at(cls, now: datetime) -> Periods:
        if now.tzinfo is None:
            raise ValueError("the burst ledger clock must return a timezone-aware datetime")
        now = now.astimezone(timezone.utc)
        day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        month_next = (day0.replace(day=1) + timedelta(days=32)).replace(day=1)
        return cls(
            day=f"day:{now:%Y-%m-%d}",
            month=f"month:{now:%Y-%m}",
            day_resets_at=_iso(day0 + timedelta(days=1)),
            month_resets_at=_iso(month_next),
        )


@dataclass
class Reservation:
    """A reservation made for one cloud dispatch. ``day``/``month`` are the periods it was booked in: a
    settlement after midnight still adjusts the period the cost was reserved against."""

    deployment: str
    day: str
    month: str
    micros: int
    state: str = "reserved"  # reserved | reconciled | stood | released
    detail: dict[str, Any] = field(default_factory=dict)


class BurstLedger:
    def __init__(self, store: Store, clock: Callable[[], datetime] | None = None) -> None:
        self.store = store
        self.clock = clock or utc_now

    def periods(self) -> Periods:
        return Periods.at(self.clock())

    # ------------------------------------------------------------------ #
    @staticmethod
    def _use(burst: BurstConfig, p: Periods, rows: dict[str, tuple[int, int, int]], micros: int) -> dict[str, dict[str, Any]]:
        """Each cap's limit, settled use, outstanding reservations and the amount this request would add."""
        d_settled, d_reserved, d_requests = rows[p.day]
        m_settled, m_reserved, _ = rows[p.month]
        return {
            "monthly_spend_cap": {"limit": burst.monthly_spend_cap, "used": units(m_settled), "reserved": units(m_reserved),
                                  "requested": units(micros), "resets_at": p.month_resets_at,
                                  "_over": m_settled + m_reserved + micros > cap_micros(float(burst.monthly_spend_cap or 0))},
            "daily_spend_cap": {"limit": burst.daily_spend_cap, "used": units(d_settled), "reserved": units(d_reserved),
                                "requested": units(micros), "resets_at": p.day_resets_at,
                                "_over": d_settled + d_reserved + micros > cap_micros(float(burst.daily_spend_cap or 0))},
            "daily_request_cap": {"limit": burst.daily_request_cap, "used": d_requests, "reserved": 0, "requested": 1,
                                  "resets_at": p.day_resets_at, "_over": d_requests + 1 > int(burst.daily_request_cap or 0)},
        }

    @staticmethod
    def _public(use: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        return {k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")} for k, v in use.items()}

    @staticmethod
    def exceeded(use: dict[str, dict[str, Any]]) -> list[str]:
        return [name for name in CAP_ORDER if use[name]["_over"]]

    def check(self, burst: BurstConfig, micros: int) -> tuple[list[str], dict[str, dict[str, Any]]]:
        """Non-reserving: which caps one more request of ``micros`` would exceed now, and the cap use."""
        p = self.periods()
        use = self._use(burst, p, self.store.burst_ledger_read((p.day, p.month)), micros)
        return self.exceeded(use), self._public(use)

    def reserve(self, burst: BurstConfig, deployment: str, micros: int) -> tuple[Reservation | None, list[str], dict[str, dict[str, Any]]]:
        """Atomically reserve ``micros`` and one request if every cap has room. Returns the reservation (None
        when refused), the exceeded caps and the cap use as read inside the same transaction."""
        p = self.periods()
        seen: dict[str, Any] = {}

        def admit(rows: dict[str, tuple[int, int, int]]) -> bool:
            seen["use"] = self._use(burst, p, rows, micros)
            return not self.exceeded(seen["use"])

        ok, _ = self.store.burst_ledger_reserve(p.day, p.month, micros, admit)
        over = self.exceeded(seen["use"])
        return (Reservation(deployment, p.day, p.month, micros) if ok else None), over, self._public(seen["use"])

    def reconcile(self, res: Reservation, actual_micros: int) -> None:
        """Replace the reservation by the reported usage's cost."""
        if res.state != "reserved":
            return
        self.store.burst_ledger_adjust(res.day, res.month, -res.micros, actual_micros, 0)
        res.state = "reconciled"

    def stand(self, res: Reservation) -> None:
        """Usage missing: the reservation stands as spent."""
        if res.state != "reserved":
            return
        self.store.burst_ledger_adjust(res.day, res.month, -res.micros, res.micros, 0)
        res.state = "stood"

    def release(self, res: Reservation) -> None:
        """Nothing was sent: give back the reserved cost and the request."""
        if res.state != "reserved":
            return
        self.store.burst_ledger_adjust(res.day, res.month, -res.micros, 0, -1)
        res.state = "released"


def usage_tokens(usage: Any) -> tuple[int, int] | None:
    """(prompt_tokens, completion_tokens) from an OpenAI-shaped ``usage`` object, or None when either is
    missing or not a non-negative integer (then the reservation stands)."""
    if not isinstance(usage, dict):
        return None
    p, c = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if type(p) is not int or type(c) is not int or p < 0 or c < 0:
        return None
    return p, c
