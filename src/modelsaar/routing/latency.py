"""Observed serving latency per deployment, and the time-to-answer estimate built from it.

Backend-neutral: everything here is measured by the gateway on requests it actually dispatched — the time
from dispatch to the complete answer (non-streamed), from dispatch to the first byte of a stream, and how
long a request held its admission slot. No runtime-specific interface is used.

What the numbers are, and are not:

* An exponentially weighted mean of recent successful requests on one deployment (keyed by its fingerprint,
  so a changed model starts again). It follows the mix of requests that deployment recently served: long
  answers raise it, short ones lower it. It is a routing signal, not a benchmark.
* Used only after ``min_samples`` observations and while the newest one is younger than ``stale_after_s``.
  Otherwise the estimate falls back to the probe measurement or the labelled size heuristic that ranking
  has always used, and says so.
* Failures, timeouts and requests cut by the caller are not latency observations (a cancelled stream still
  contributes its time to first byte, which was really observed).
* Kept in memory: a restart starts with no observations.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from ..config import LoadConfig
from ..registry import Deployment
from .scoring import latency_estimate_ms, load_estimate_ms


@dataclass
class ServiceStats:
    fingerprint: str = ""
    total_ms: float | None = None  # non-streamed: dispatch -> complete answer
    total_n: int = 0
    ttft_ms: float | None = None  # streamed: dispatch -> first byte
    ttft_n: int = 0
    hold_ms: float | None = None  # any request: how long it held its admission slot
    hold_n: int = 0
    updated_at: float = 0.0  # time.monotonic() of the newest observation

    def as_dict(self, now: float) -> dict[str, Any]:
        r = lambda v: None if v is None else round(v, 1)  # noqa: E731
        return {
            "total_ms": r(self.total_ms), "total_samples": self.total_n, "ttft_ms": r(self.ttft_ms), "ttft_samples": self.ttft_n,
            "hold_ms": r(self.hold_ms), "hold_samples": self.hold_n, "age_s": round(now - self.updated_at, 1) if self.updated_at else None,
        }  # fmt: skip


@dataclass
class Estimate:
    """Estimated time until an answer starts to arrive for one candidate, with where each part comes from."""

    service_ms: float  # non-streamed: the whole answer; streamed: the first byte
    service_source: str  # observed:<n> | measured | measured-other-task | size-heuristic | unknown-default
    hold_ms: float  # how long one request occupies a slot (drives the queue estimate)
    wait_ms: float  # expected admission wait right now
    load_ms: float  # model load if the deployment is not resident, else 0
    queue: str  # human-readable state of the tightest slot

    @property
    def eta_ms(self) -> float:
        return self.wait_ms + self.load_ms + self.service_ms

    def as_dict(self) -> dict[str, Any]:
        return {
            "service_ms": round(self.service_ms), "service_source": self.service_source, "expected_wait_ms": round(self.wait_ms),
            "load_ms": round(self.load_ms), "eta_ms": round(self.eta_ms), "queue": self.queue,
        }  # fmt: skip


class LatencyTracker:
    def __init__(self, cfg: LoadConfig) -> None:
        self.cfg = cfg
        self._stats: dict[str, ServiceStats] = {}

    @property
    def enabled(self) -> bool:
        return self.cfg.mode != "off"

    def _for(self, dep: Deployment) -> ServiceStats:
        st = self._stats.get(dep.id)
        if st is None or st.fingerprint != dep.fingerprint:
            st = self._stats[dep.id] = ServiceStats(fingerprint=dep.fingerprint)  # a changed model starts again
        return st

    def _mix(self, old: float | None, new: float) -> float:
        return new if old is None else old + self.cfg.ewma_alpha * (new - old)

    def record(self, dep: Deployment | None, *, total_ms: float | None = None, ttft_ms: float | None = None, hold_ms: float | None = None) -> None:
        """One successful observation. Negative or absurd values (clock trouble) are ignored."""
        if dep is None or not self.enabled:
            return
        st = self._for(dep)
        ok = lambda v: v is not None and 0 <= v < 24 * 3600 * 1000  # noqa: E731
        if ok(total_ms):
            st.total_ms, st.total_n = self._mix(st.total_ms, float(total_ms)), st.total_n + 1  # type: ignore[arg-type]
        if ok(ttft_ms):
            st.ttft_ms, st.ttft_n = self._mix(st.ttft_ms, float(ttft_ms)), st.ttft_n + 1  # type: ignore[arg-type]
        if ok(hold_ms):
            st.hold_ms, st.hold_n = self._mix(st.hold_ms, float(hold_ms)), st.hold_n + 1  # type: ignore[arg-type]
        if ok(total_ms) or ok(ttft_ms) or ok(hold_ms):
            st.updated_at = time.monotonic()

    def _fresh(self, dep: Deployment) -> ServiceStats | None:
        st = self._stats.get(dep.id)
        if st is None or st.fingerprint != dep.fingerprint or not st.updated_at:
            return None
        return st if time.monotonic() - st.updated_at <= self.cfg.stale_after_s else None

    def service(self, dep: Deployment, task: str, stream: bool) -> tuple[float, str]:
        """(ms, source) for the part of the answer the caller waits for: first byte of a stream, or the whole
        non-streamed answer. Observed when there is enough fresh evidence of that kind; otherwise the other
        kind of observation if there is one; otherwise what ranking has always used."""
        st = self._fresh(dep)
        if st is not None:
            want, other = (("ttft", "total") if stream else ("total", "ttft"))
            n, v = getattr(st, f"{want}_n"), getattr(st, f"{want}_ms")
            if n >= self.cfg.min_samples and v is not None:
                return v, f"observed:{n}"
            if not stream:
                # No non-streamed answers yet: a stream's slot-hold time is the length of a whole answer.
                if st.hold_n >= self.cfg.min_samples and st.hold_ms is not None:
                    return st.hold_ms, f"observed-hold:{st.hold_n}"
            else:
                n2, v2 = getattr(st, f"{other}_n"), getattr(st, f"{other}_ms")
                if n2 >= self.cfg.min_samples and v2 is not None:
                    return v2, f"observed-total:{n2}"  # an upper bound for the first byte
        return latency_estimate_ms(dep, task)

    def hold(self, dep: Deployment, task: str) -> tuple[float, str]:
        st = self._fresh(dep)
        if st is not None and st.hold_n >= self.cfg.min_samples and st.hold_ms is not None:
            return st.hold_ms, f"observed:{st.hold_n}"
        return latency_estimate_ms(dep, task)

    def estimate(self, dep: Deployment, task: str, stream: bool, admission: Any) -> Estimate:
        service_ms, source = self.service(dep, task, stream)
        hold_ms, _ = self.hold(dep, task)
        wait_ms, queue = admission.expected_wait_ms(dep, hold_ms)
        load_ms = 0.0 if dep.loaded else load_estimate_ms(dep)[0]
        return Estimate(service_ms, source, hold_ms, wait_ms, load_ms, queue)

    def snapshot(self) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        return {k: v.as_dict(now) for k, v in sorted(self._stats.items()) if v.updated_at}
