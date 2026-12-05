"""Observed serving latency per deployment, and the time-to-answer estimate built from it.

Backend-neutral: everything here is measured by the gateway on requests it actually dispatched — the time
from dispatch to the complete answer (non-streamed), from dispatch to the first byte of a stream, and how
long a request held its admission slot. No runtime-specific interface is used.

What the numbers are, and are not:

* An exponentially weighted mean of recent successful requests on one deployment (keyed by its fingerprint,
  so a changed model starts again). It follows the mix of requests that deployment recently served: long
  answers raise it, short ones lower it. It is a routing signal, not a benchmark.
* Three kinds of measurement, each with its own sample count and age: a kind is used only after
  ``min_samples`` samples of that kind and while its newest sample is younger than ``stale_after_s``
  (streamed traffic does not keep an old full-answer mean alive, and the reverse). Otherwise the estimate
  falls back to the probe measurement or the labelled size heuristic that ranking has always used, and
  says so. A kind that went stale starts again with its next sample instead of blending into the old mean.
* Failures, timeouts and requests cut by the caller are not latency observations (a cancelled stream still
  contributes its time to first byte, which was really observed).
* Kept in memory: a restart starts with no observations.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any

from ..config import LoadConfig
from ..registry import Deployment
from .scoring import latency_estimate_ms, load_estimate_ms


@dataclass
class Metric:
    """One kind of measurement on one deployment: its weighted mean, how many samples went into it, and when
    the newest one was taken. Freshness is per kind: a stream of first-byte samples says nothing about how
    current the full-answer mean is, so each kind goes stale on its own clock."""

    ms: float | None = None
    n: int = 0
    at: float = 0.0  # time.monotonic() of the newest sample of this kind

    def age_s(self, now: float) -> float | None:
        return round(now - self.at, 1) if self.n else None


@dataclass
class ServiceStats:
    fingerprint: str = ""
    total: Metric = field(default_factory=Metric)  # non-streamed: dispatch -> complete answer
    ttft: Metric = field(default_factory=Metric)  # streamed: dispatch -> first byte
    hold: Metric = field(default_factory=Metric)  # any completed request: how long it held its admission slot

    def as_dict(self, now: float) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name in ("total", "ttft", "hold"):
            m: Metric = getattr(self, name)
            out[f"{name}_ms"] = None if m.ms is None else round(m.ms, 1)
            out[f"{name}_samples"] = m.n
            out[f"{name}_age_s"] = m.age_s(now)
        return out


def ms_up(ms: float) -> int:
    """Milliseconds as reported: rounded up to a whole number (see ``Estimate.as_dict``)."""
    return math.ceil(ms - 1e-9)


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
        """Whole milliseconds, rounded up: a reported estimate never looks smaller than the number that was
        compared with a budget (1.4 ms against a 1 ms budget is reported as 2, not as a 1 that "fits")."""
        return {
            "service_ms": ms_up(self.service_ms), "service_source": self.service_source, "expected_wait_ms": ms_up(self.wait_ms),
            "load_ms": ms_up(self.load_ms), "eta_ms": ms_up(self.eta_ms), "queue": self.queue,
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

    def _add(self, m: Metric, value: float | None, now: float) -> None:
        if value is None or not 0 <= value < 24 * 3600 * 1000:
            return  # negative or absurd (clock trouble): not an observation
        if m.n and now - m.at > self.cfg.stale_after_s:
            m.ms, m.n = None, 0  # the old mean describes another time: start again rather than blend into it
        m.ms = float(value) if m.ms is None else m.ms + self.cfg.ewma_alpha * (float(value) - m.ms)
        m.n, m.at = m.n + 1, now

    def record(self, dep: Deployment | None, *, total_ms: float | None = None, ttft_ms: float | None = None, hold_ms: float | None = None) -> None:
        """One successful observation; each kind of measurement keeps its own count and age."""
        if dep is None or not self.enabled:
            return
        st, now = self._for(dep), time.monotonic()
        self._add(st.total, total_ms, now)
        self._add(st.ttft, ttft_ms, now)
        self._add(st.hold, hold_ms, now)

    def _usable(self, dep: Deployment, kind: str) -> Metric | None:
        """The ``kind`` measurement for ``dep`` when it may be used: same model as measured, at least
        ``min_samples`` samples of this kind, the newest of this kind younger than ``stale_after_s``."""
        st = self._stats.get(dep.id)
        if st is None or st.fingerprint != dep.fingerprint:
            return None
        m: Metric = getattr(st, kind)
        if m.ms is None or m.n < self.cfg.min_samples or time.monotonic() - m.at > self.cfg.stale_after_s:
            return None
        return m

    def service(self, dep: Deployment, task: str, stream: bool) -> tuple[float, str]:
        """(ms, source) for the part of the answer the caller waits for: first byte of a stream, or the whole
        non-streamed answer. Observed when there is enough fresh evidence of that kind; otherwise another
        kind of observation that bounds it, if that one is fresh; otherwise what ranking has always used."""
        m = self._usable(dep, "ttft" if stream else "total")
        if m is not None:
            return m.ms, f"observed:{m.n}"  # type: ignore[return-value]
        if stream:
            m = self._usable(dep, "total")
            if m is not None:
                return m.ms, f"observed-total:{m.n}"  # type: ignore[return-value]  # an upper bound for the first byte
        else:
            m = self._usable(dep, "hold")
            if m is not None:
                # No fresh non-streamed answers: a stream's slot-hold time is the length of a whole answer.
                return m.ms, f"observed-hold:{m.n}"  # type: ignore[return-value]
        return latency_estimate_ms(dep, task)

    def hold(self, dep: Deployment, task: str) -> tuple[float, str]:
        m = self._usable(dep, "hold")
        if m is not None:
            return m.ms, f"observed:{m.n}"  # type: ignore[return-value]
        return latency_estimate_ms(dep, task)

    def estimate(self, dep: Deployment, task: str, stream: bool, admission: Any) -> Estimate:
        service_ms, source = self.service(dep, task, stream)
        hold_ms, _ = self.hold(dep, task)
        wait_ms, queue = admission.expected_wait_ms(dep, hold_ms)
        load_ms = 0.0 if dep.loaded else load_estimate_ms(dep)[0]
        return Estimate(service_ms, source, hold_ms, wait_ms, load_ms, queue)

    def snapshot(self) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        return {k: v.as_dict(now) for k, v in sorted(self._stats.items()) if v.total.n or v.ttft.n or v.hold.n}
