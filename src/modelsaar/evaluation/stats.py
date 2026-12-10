"""Evaluation statistics (WO 2.7), standard library only.

* :func:`bootstrap_ci`: seeded percentile bootstrap confidence interval for a mean (10,000 resamples by default).
* :func:`paired_bootstrap_diff`: the mean difference between two arms over the same tasks, resampling task ids
  jointly so each resample keeps the pairing.
* :func:`stratified_bootstrap`: per-stratum means pooled with stated weights; each resample draws every stratum
  independently with its own size.
* :func:`percentile` and :func:`latency_percentiles`: median and p95 by a named method.
* :func:`violation_rate`: the capability-violation rate with a Wilson score interval.

Methods, stated once here and in ``docs/evaluation.md``:

* **Percentile bootstrap.** For ``B`` resamples, each draws ``n`` values with replacement (``random.Random(seed)``,
  ``choices``) and takes the mean. The interval is the ``(1 - c) / 2`` and ``(1 + c) / 2`` quantiles of the ``B``
  means, read with the ``linear`` percentile method below. The same seed, values and ``B`` give the same interval
  on the same Python ``random`` implementation (Mersenne Twister).
* **Percentiles.** ``linear`` (the default) is Hyndman and Fan type 7, the default of R and NumPy: rank
  ``h = (n - 1) * q / 100`` and linear interpolation between the values either side; its median equals
  :func:`statistics.median`. ``nearest_rank`` returns the ``ceil(q / 100 * n)``-th smallest value (the first for
  ``q = 0``); it always returns an observed value.
* **Wilson score interval** (``z = 1.96``) for the violation rate: a binomial proportion, where a percentile
  bootstrap would collapse to ``[0, 0]`` whenever no violation was observed.

An empty input gives ``None`` for every estimate; nothing is invented.
"""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from typing import Any

DEFAULT_RESAMPLES = 10_000
DEFAULT_SEED = 7  # the evaluator's default seed (EvalRun)
DEFAULT_CONFIDENCE = 0.95
PERCENTILE_METHODS = ("linear", "nearest_rank")


def percentile(values: Sequence[float], q: float, method: str = "linear") -> float | None:
    """The ``q``-th percentile (0 <= q <= 100) of ``values`` by ``method``; None for no values."""
    if method not in PERCENTILE_METHODS:
        raise ValueError(f"unknown percentile method {method!r}; use one of {PERCENTILE_METHODS}")
    if not 0 <= q <= 100:
        raise ValueError(f"percentile must be between 0 and 100, not {q!r}")
    xs = sorted(float(v) for v in values)
    n = len(xs)
    if n == 0:
        return None
    if method == "nearest_rank":
        rank = max(1, math.ceil(q / 100 * n))
        return xs[rank - 1]
    h = (n - 1) * q / 100
    lo = math.floor(h)
    hi = min(lo + 1, n - 1)
    return xs[lo] + (h - lo) * (xs[hi] - xs[lo])


def latency_percentiles(latencies_ms: Sequence[float], method: str = "linear") -> dict[str, Any]:
    """Median and p95 of latencies with the method named in the result."""
    return {
        "n": len(latencies_ms),
        "p50": percentile(latencies_ms, 50, method),
        "p95": percentile(latencies_ms, 95, method),
        "method": method,
    }


def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs)


def _interval(means: list[float], confidence: float) -> list[float]:
    tail = (1 - confidence) / 2 * 100
    lo, hi = percentile(means, tail), percentile(means, 100 - tail)
    return [lo, hi]  # type: ignore[list-item]


def _check(resamples: int, confidence: float) -> None:
    if not isinstance(resamples, int) or isinstance(resamples, bool) or resamples < 1:
        raise ValueError(f"resamples must be a positive integer, not {resamples!r}")
    if not 0 < confidence < 1:
        raise ValueError(f"confidence must be between 0 and 1, not {confidence!r}")


def bootstrap_ci(
    values: Sequence[float],
    *,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int = DEFAULT_SEED,
    confidence: float = DEFAULT_CONFIDENCE,
) -> dict[str, Any]:
    """Seeded percentile bootstrap interval for the mean of ``values`` (for example 1/0 task outcomes)."""
    _check(resamples, confidence)
    xs = [float(v) for v in values]
    out: dict[str, Any] = {"n": len(xs), "mean": None, "ci95": None, "confidence": confidence, "resamples": resamples, "seed": seed}
    if not xs:
        return out
    rng = random.Random(seed)
    n = len(xs)
    means = [sum(rng.choices(xs, k=n)) / n for _ in range(resamples)]
    out["mean"] = _mean(xs)
    out["ci95"] = _interval(means, confidence)
    return out


def paired_bootstrap_diff(
    arm: Mapping[str, float],
    baseline: Mapping[str, float],
    *,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int = DEFAULT_SEED,
    confidence: float = DEFAULT_CONFIDENCE,
) -> dict[str, Any]:
    """Mean of ``arm[t] - baseline[t]`` over the same task ids, with a paired percentile bootstrap interval.

    Both mappings must hold exactly the same task ids; each resample draws task ids with replacement and uses
    both arms' outcomes for every drawn task."""
    _check(resamples, confidence)
    if set(arm) != set(baseline):
        only_arm, only_base = sorted(set(arm) - set(baseline)), sorted(set(baseline) - set(arm))
        raise ValueError(f"paired comparison needs the same tasks in both arms: only in arm {only_arm}, only in baseline {only_base}")
    ids = sorted(arm)
    diffs = [float(arm[t]) - float(baseline[t]) for t in ids]
    out: dict[str, Any] = {"n": len(diffs), "difference": None, "ci95": None, "confidence": confidence, "resamples": resamples, "seed": seed}
    if not diffs:
        return out
    rng = random.Random(seed)
    n = len(diffs)
    means = [sum(rng.choices(diffs, k=n)) / n for _ in range(resamples)]
    out["difference"] = _mean(diffs)
    out["ci95"] = _interval(means, confidence)
    return out


def stratified_bootstrap(
    strata: Mapping[str, Sequence[float]],
    *,
    weights: Mapping[str, float] | None = None,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int = DEFAULT_SEED,
    confidence: float = DEFAULT_CONFIDENCE,
) -> dict[str, Any]:
    """Pooled mean ``sum(w_s * mean_s)`` over the non-empty strata, with a stratified percentile bootstrap
    interval (each resample redraws every stratum from its own values, keeping its size).

    ``weights`` default to each stratum's share of the values (so the pooled mean equals the overall mean);
    explicit weights must name exactly the non-empty strata, be positive, and are normalised to sum to 1."""
    _check(resamples, confidence)
    data = {s: [float(v) for v in strata[s]] for s in sorted(strata)}
    present = {s: xs for s, xs in data.items() if xs}
    empty = sorted(s for s, xs in data.items() if not xs)
    if weights is None:
        total = sum(len(xs) for xs in present.values())
        raw = {s: len(xs) / total for s, xs in present.items()} if total else {}
        weighting = "proportional to the number of values in each stratum"
    else:
        if set(weights) != set(present):
            raise ValueError(f"weights must name exactly the non-empty strata {sorted(present)}, not {sorted(weights)}")
        if any(not (isinstance(w, (int, float)) and not isinstance(w, bool) and w > 0) for w in weights.values()):
            raise ValueError("weights must be positive numbers")
        total_w = sum(weights.values())
        raw = {s: weights[s] / total_w for s in present}
        weighting = "stated by the caller, normalised to sum to 1"
    out: dict[str, Any] = {
        "weighting": weighting,
        "weights": raw,
        "empty_strata": empty,
        "mean": None,
        "ci95": None,
        "confidence": confidence,
        "resamples": resamples,
        "seed": seed,
    }
    if not present:
        return out
    out["mean"] = sum(raw[s] * _mean(xs) for s, xs in present.items())
    rng = random.Random(seed)
    order = sorted(present)
    means = []
    for _ in range(resamples):
        means.append(sum(raw[s] * sum(rng.choices(present[s], k=len(present[s]))) / len(present[s]) for s in order))
    out["ci95"] = _interval(means, confidence)
    return out


def wilson_interval(k: int, n: int, z: float = 1.96) -> list[float] | None:
    """Wilson score interval for ``k`` events in ``n`` trials; None when ``n`` is 0."""
    if n == 0:
        return None
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return [max(0.0, centre - half), min(1.0, centre + half)]


def violation_rate(violations: int, n: int) -> dict[str, Any]:
    """Capability-violation rate over ``n`` requests with its own Wilson score interval."""
    if not (isinstance(violations, int) and isinstance(n, int)) or violations < 0 or n < 0 or violations > n:
        raise ValueError(f"need 0 <= violations <= n, not {violations!r} of {n!r}")
    return {
        "violations": violations,
        "n": n,
        "rate": violations / n if n else None,
        "ci95": wilson_interval(violations, n),
        "method": "wilson score, z = 1.96",
    }
