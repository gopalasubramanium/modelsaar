"""Evaluation statistics (WO 2.7): seeded bootstrap intervals, paired differences, percentiles, violation rate,
and their place in the evaluator report next to the unchanged existing numbers."""

from __future__ import annotations

import ast
import json
import random
import statistics
import types
from pathlib import Path

import pytest

from modelsaar.evaluation import harness, stats
from modelsaar.evaluation.harness import load_tasks, render_report, run_simulated, summarize
from modelsaar.evaluation.stats import (
    DEFAULT_RESAMPLES,
    bootstrap_ci,
    latency_percentiles,
    paired_bootstrap_diff,
    percentile,
    stratified_bootstrap,
    violation_rate,
    wilson_interval,
)
from modelsaar.store import Store

FIXTURES = Path(harness.__file__).parent / "fixtures"

# ---------------------------------------------------------------------------------------------- module shape


def test_stats_uses_the_standard_library_only() -> None:
    tree = ast.parse(Path(stats.__file__).read_text(encoding="utf-8"))
    imported = {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    imported |= {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported == {"__future__", "math", "random", "collections", "typing"}


def test_the_default_is_ten_thousand_resamples_at_95_percent() -> None:
    b = bootstrap_ci([1, 0, 1])
    assert DEFAULT_RESAMPLES == 10_000 and b["resamples"] == 10_000 and b["confidence"] == 0.95 and b["seed"] == stats.DEFAULT_SEED


# ---------------------------------------------------------------------------------------------- bootstrap CI


@pytest.mark.parametrize("n", [1, 2, 20, 200])
def test_an_all_success_or_all_failure_interval_collapses_to_the_point(n: int) -> None:
    ones = bootstrap_ci([1] * n)
    assert ones["n"] == n and ones["mean"] == 1.0 and ones["ci95"] == [1.0, 1.0]
    assert bootstrap_ci([0] * n)["mean"] == 0.0 and bootstrap_ci([0] * n)["ci95"] == [0.0, 0.0]
    assert bootstrap_ci([3.5] * n)["ci95"] == [3.5, 3.5]


def test_a_known_mean_lies_within_the_interval_at_the_stated_seed() -> None:
    draw = random.Random(20261207)
    sample = [1.0 if draw.random() < 0.7 else 0.0 for _ in range(400)]  # Bernoulli(0.7)
    b = bootstrap_ci(sample, seed=7)
    lo, hi = b["ci95"]
    assert lo < 0.7 < hi and lo < b["mean"] < hi
    se = (b["mean"] * (1 - b["mean"]) / len(sample)) ** 0.5
    assert abs((hi - lo) - 2 * 1.96 * se) < 0.2 * (2 * 1.96 * se), "width close to the normal approximation"
    uniform = bootstrap_ci(list(range(1, 101)), seed=7)  # discrete uniform on 1..100, mean 50.5
    assert uniform["mean"] == 50.5 and uniform["ci95"][0] < 50.5 < uniform["ci95"][1]


def test_the_interval_is_deterministic_under_a_seed() -> None:
    values = [1, 0, 1, 1, 0, 1, 0, 1, 1, 1, 0, 0, 1]
    a, b = bootstrap_ci(values, seed=11), bootstrap_ci(values, seed=11)
    assert a == b
    assert bootstrap_ci(values, seed=11, resamples=500) == bootstrap_ci(values, seed=11, resamples=500)
    assert bootstrap_ci(values, seed=12)["ci95"] != a["ci95"] or bootstrap_ci(values, seed=13)["ci95"] != a["ci95"]
    assert a["ci95"][0] <= a["mean"] <= a["ci95"][1]


def test_empty_input_gives_no_estimate_and_bad_parameters_are_refused() -> None:
    assert bootstrap_ci([])["mean"] is None and bootstrap_ci([])["ci95"] is None and bootstrap_ci([])["n"] == 0
    for kw in ({"resamples": 0}, {"resamples": 1.5}, {"resamples": True}, {"confidence": 1}, {"confidence": 0}):
        with pytest.raises(ValueError):
            bootstrap_ci([1, 0], **kw)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------------------------- paired difference


def test_the_paired_difference_is_zero_for_identical_arms() -> None:
    arm = {f"t{i}": float(i % 3 == 0) for i in range(30)}
    d = paired_bootstrap_diff(arm, dict(arm), seed=3)
    assert d["n"] == 30 and d["difference"] == 0.0 and d["ci95"] == [0.0, 0.0]


def test_the_paired_difference_keeps_task_pairs() -> None:
    base = {f"t{i}": float(i % 2) for i in range(40)}
    better = {t: 1.0 for t in base}
    d = paired_bootstrap_diff(better, base, seed=3)
    assert d["difference"] == 0.5 and d["ci95"][0] < 0.5 < d["ci95"][1]
    shifted = {t: v + 0.25 for t, v in base.items()}  # a constant paired shift: every resample sees exactly +0.25
    assert paired_bootstrap_diff(shifted, base, seed=3)["ci95"] == [0.25, 0.25]
    assert paired_bootstrap_diff(better, base, seed=3) == paired_bootstrap_diff(dict(reversed(list(better.items()))), base, seed=3)


def test_the_paired_difference_needs_the_same_tasks() -> None:
    with pytest.raises(ValueError, match="same tasks"):
        paired_bootstrap_diff({"a": 1.0, "b": 0.0}, {"a": 1.0, "c": 0.0})
    assert paired_bootstrap_diff({}, {})["difference"] is None


# ---------------------------------------------------------------------------------------------- percentiles


@pytest.mark.parametrize(
    ("values", "method", "p50", "p95"),
    [
        ([42.0], "linear", 42.0, 42.0),
        ([42.0], "nearest_rank", 42.0, 42.0),
        ([20.0, 10.0], "linear", 15.0, 19.5),
        ([20.0, 10.0], "nearest_rank", 10.0, 20.0),
        ([float(i) for i in range(20, 0, -1)], "linear", 10.5, 19.05),
        ([float(i) for i in range(20, 0, -1)], "nearest_rank", 10.0, 19.0),
    ],
)
def test_percentile_edge_cases(values: list[float], method: str, p50: float, p95: float) -> None:
    assert percentile(values, 50, method) == pytest.approx(p50, abs=1e-12)
    assert percentile(values, 95, method) == pytest.approx(p95, abs=1e-12)
    assert percentile(values, 0, method) == min(values) and percentile(values, 100, method) == max(values)
    assert latency_percentiles(values, method) == {"n": len(values), "p50": percentile(values, 50, method), "p95": percentile(values, 95, method), "method": method}


def test_the_linear_median_is_the_statistics_median_and_bad_input_is_refused() -> None:
    draw = random.Random(1)
    for n in range(1, 40):
        xs = [draw.uniform(1, 500) for _ in range(n)]
        assert percentile(xs, 50) == pytest.approx(statistics.median(xs), abs=1e-9)
    assert percentile([], 50) is None and latency_percentiles([])["p95"] is None
    with pytest.raises(ValueError):
        percentile([1.0], 50, "midpoint")
    with pytest.raises(ValueError):
        percentile([1.0], 101)


# ---------------------------------------------------------------------------------------------- pooled strata


def test_pooled_strata_state_their_weights_and_default_to_the_overall_mean() -> None:
    strata = {"general_chat": [1, 1, 0, 1], "research": [0, 1], "vision": []}
    p = stratified_bootstrap(strata, seed=5)
    assert p["weights"] == {"general_chat": 4 / 6, "research": 2 / 6} and p["empty_strata"] == ["vision"]
    assert p["mean"] == pytest.approx(4 / 6) and p["ci95"][0] <= p["mean"] <= p["ci95"][1]
    assert p["weighting"] == "proportional to the number of values in each stratum"
    assert stratified_bootstrap(strata, seed=5) == p
    equal = stratified_bootstrap(strata, weights={"general_chat": 1, "research": 1}, seed=5)
    assert equal["weights"] == {"general_chat": 0.5, "research": 0.5} and equal["mean"] == pytest.approx(0.5 * 0.75 + 0.5 * 0.5)
    assert stratified_bootstrap({"a": [1, 1], "b": [1]}, seed=5)["ci95"] == [1.0, 1.0]
    for bad in ({"general_chat": 1}, {"general_chat": 1, "research": 0}, {"general_chat": 1, "research": 1, "vision": 1}):
        with pytest.raises(ValueError):
            stratified_bootstrap(strata, weights=bad)
    assert stratified_bootstrap({"a": []})["mean"] is None


# ---------------------------------------------------------------------------------------------- violation rate


def test_the_violation_rate_has_its_own_wilson_interval() -> None:
    none = violation_rate(0, 30)
    assert none["rate"] == 0.0 and none["ci95"][0] == 0.0 and none["ci95"][1] > 0.1, "no observed violation is not certainty"
    some = violation_rate(3, 30)
    assert some["rate"] == 0.1 and some["ci95"][0] < 0.1 < some["ci95"][1] and some["method"] == "wilson score, z = 1.96"
    assert violation_rate(0, 0) == {"violations": 0, "n": 0, "rate": None, "ci95": None, "method": "wilson score, z = 1.96"}
    for bad in ((4, 3), (-1, 3), (1, -1)):
        with pytest.raises(ValueError):
            violation_rate(*bad)
    for n in range(1, 25):
        for k in range(n + 1):
            assert wilson_interval(k, n) == pytest.approx(list(harness._wilson(k, n)), abs=1e-12)


# ---------------------------------------------------------------------------------------------- the report


def _mixed_tasks() -> list[dict]:
    tasks = [t for t in load_tasks() if t["category"] != "coding"]
    for stratum in ("general_chat", "strict_json", "research"):
        rows = load_tasks(FIXTURES / f"suite2-{stratum}.jsonl")
        tasks += [t for t in rows if t["split"] == "calib"][:3] + [t for t in rows if t["split"] == "test"][:4]
    return tasks


def test_the_report_adds_per_stratum_and_pooled_statistics_and_keeps_existing_numbers() -> None:
    tasks = _mixed_tasks()
    rep = run_simulated(tasks, seed=5)
    st = rep["statistics"]
    assert st["method"]["resamples"] == 10_000 and st["method"]["seed"] == 5 and st["method"]["confidence"] == 0.95
    test = [t for t in tasks if t["split"] == "test"]
    by_stratum = {}
    for t in test:
        by_stratum.setdefault(t.get("stratum") or "legacy", []).append(t)
    assert set(st["policies"]) == set(rep["results"])
    for name, ps in st["policies"].items():
        res = rep["results"][name]
        assert set(ps["per_stratum"]) == set(by_stratum) == {"legacy", "general_chat", "strict_json", "research"}
        assert ps["pooled"]["success"] == res["success"], "proportional weights pool to the existing overall success"
        assert ps["pooled"]["n_scored"] == res["n_scored"] == sum(s["n_scored"] for s in ps["per_stratum"].values())
        assert sum(ps["pooled"]["weights"].values()) == pytest.approx(1.0, abs=1e-3)
        for stratum, s in ps["per_stratum"].items():
            assert ps["pooled"]["weights"].get(stratum, 0) == pytest.approx(s["n_scored"] / res["n_scored"], abs=1e-4)
            if s["n_scored"]:
                assert s["ci95"][0] <= s["success"] <= s["ci95"][1]
        lo, hi = ps["pooled"]["ci95"]
        assert lo <= res["success"] <= hi
        assert ps["latency_ms"]["p50"] == res["p50_ms"] and ps["latency_ms"]["method"] == "linear"
        assert ps["capability_violations"]["violations"] == res["capability_violations"]
    # existing numbers are what summarize() gives, unchanged by the new block
    recs = {r["task"]: r for r in rep["records"] if r["policy"] == "auto"}
    assert summarize(recs, test)["success"] == rep["results"]["auto (live routing)"]["success"]
    text = render_report(rep)
    assert "bootstrap 95% CI (10000 resamples, seed 5" in text and "stratum weights" in text
    assert "95% CI" in text.splitlines()[next(i for i, x in enumerate(text.splitlines()) if x.startswith("policy"))]


ORACLE = "oracle (offline upper bound, not available at runtime)"
# Policies built from the calibration picks: fixed-fast is the deployment with the lowest measured p50 (and
# fixed-strong breaks ties on it), so a pick can change between runs with wall-clock timing (existing behaviour).
LATENCY_PICKED = ("fixed-strong (calibrated)", "fixed-fast (calibrated)", "rules (gold label, specialist tags)")


def _stable(ps: dict) -> dict:
    """A policy's statistics without the measured wall-clock latency fields."""
    return {k: v for k, v in ps.items() if k != "latency_ms"}


def test_the_report_statistics_repeat_across_runs_apart_from_measured_latency() -> None:
    tasks = _mixed_tasks()
    a, b = run_simulated(tasks, seed=5), run_simulated(tasks, seed=5)
    pa, pb = a["statistics"]["policies"], b["statistics"]["policies"]
    assert _stable(pa[ORACLE]) == _stable(pb[ORACLE])
    for name in ("auto (live routing)", "random (diagnostic)", ORACLE):
        assert _stable(pa[name]) == _stable(pb[name]), name
    assert a["statistics"]["method"] == b["statistics"]["method"]
    same_picks = (a["calibration"]["fixed_strong"], a["calibration"]["fixed_fast"]) == (b["calibration"]["fixed_strong"], b["calibration"]["fixed_fast"])
    if same_picks:
        for name in LATENCY_PICKED:
            assert _stable(pa[name]) == _stable(pb[name]), name
    # Measured latencies are not compared between runs; they must be present and ordered for the 200 replies.
    for rep in (a, b):
        auto_200 = sum(1 for r in rep["records"] if r["policy"] == "auto" and r["status"] == 200)
        assert rep["statistics"]["policies"]["auto (live routing)"]["latency_ms"]["n"] == auto_200 > 0
        for name, ps in rep["statistics"]["policies"].items():
            lt = ps["latency_ms"]
            assert lt["n"] > 0 and lt["p50"] is not None and lt["p95"] is not None, name
            assert 0 <= lt["p50"] <= lt["p95"], (name, lt)


def test_the_report_statistics_are_recomputed_exactly_from_the_records_and_are_value_free() -> None:
    """Recomputing a policy's statistics from the same records and seed gives the reported block exactly."""
    tasks = _mixed_tasks()
    rep = run_simulated(tasks, seed=5)
    test = [t for t in tasks if t["split"] == "test"]
    auto = {r["task"]: r for r in rep["records"] if r["policy"] == "auto"}
    again = harness.policy_statistics(auto, test, 5)
    assert again == harness.policy_statistics(auto, test, 5) == rep["statistics"]["policies"]["auto (live routing)"]
    assert harness.policy_statistics(auto, test, 6)["pooled"]["success"] == again["pooled"]["success"]
    blob = json.dumps(rep["statistics"])
    for t in tasks:
        first = t["messages"][-1].get("content")
        if isinstance(first, str) and len(first) >= 20:
            assert first[:20] not in blob
        assert t["id"] not in blob


def test_a_report_without_the_statistics_block_still_renders() -> None:
    rep = run_simulated(_mixed_tasks()[:12], seed=5)
    rep.pop("statistics")
    assert "bootstrap 95% CI" not in render_report(rep)


# ---- reproducible simulated routing (the macOS CI drift fixed before 1.3.0) ------------------------------------
def _auto_routes(rep: dict) -> list[tuple]:
    return sorted((r["task"], r["deployment"], r["status"], r["ok"]) for r in rep["records"] if r["policy"] == "auto")


SLOWED = "sim/sim-small:1b"


def test_simulated_routes_and_statistics_repeat_when_one_deployment_measures_slower(monkeypatch) -> None:
    """Equal seeded inputs give equal auto routes and statistics even when a busy machine makes one deployment
    measure slower in calibration (CI's macOS runner flipped two routes this way: pooled 0.667 against 0.615).
    The simulated routing evidence is the fixture latency, never the measured one."""
    tasks = _mixed_tasks()
    saved: list[tuple[str, float, float]] = []
    real_save = Store.save_measurement

    def record(self, dep_id, fingerprint, m):  # type: ignore[no-untyped-def]
        saved.append((dep_id, m["p50_ms"], m["p95_ms"]))
        return real_save(self, dep_id, fingerprint, m)

    monkeypatch.setattr(Store, "save_measurement", record)
    a = run_simulated(tasks, seed=5)
    evidence_a = sorted(set(saved))
    saved.clear()
    real_run_one = harness.EvalRun.run_one

    def slower(self, task, model, policy, *args, **kwargs):  # type: ignore[no-untyped-def]
        rec = real_run_one(self, task, model, policy, *args, **kwargs)
        if model == SLOWED:
            rec["latency_ms"] += 40.0  # what a loaded runner adds to one deployment's replies
        return rec

    monkeypatch.setattr(harness.EvalRun, "run_one", slower)
    b = run_simulated(tasks, seed=5)
    monkeypatch.setattr(harness.EvalRun, "run_one", real_run_one)
    slowed = [r["latency_ms"] for r in b["records"] if r["policy"] == f"calib:{SLOWED}"]
    assert slowed and min(slowed) >= 40.0, "run b measured the slowed deployment 40 ms slower"
    recorded = a["conditions"]["simulated_evidence_latency_ms"]
    assert recorded == b["conditions"]["simulated_evidence_latency_ms"] and len(recorded) == 3
    expected = sorted((d, v["p50"], v["p95"]) for d, v in recorded.items())
    assert evidence_a == sorted(set(saved)) == expected, "routing evidence is the fixture latency in both runs"
    assert _auto_routes(a) == _auto_routes(b)
    for name in ("auto (live routing)", "random (diagnostic)", ORACLE):
        assert _stable(a["statistics"]["policies"][name]) == _stable(b["statistics"]["policies"][name]), name
    assert a["results"]["auto (live routing)"]["success"] == b["results"]["auto (live routing)"]["success"]


def test_simulated_evidence_latency_comes_from_the_fake_models_only() -> None:
    models = [types.SimpleNamespace(name="m-fast", token_delay_s=0.0), types.SimpleNamespace(name="m-slow", token_delay_s=0.005)]
    ev = harness.simulated_evidence_latency_ms(models)
    assert ev == {"sim/m-fast": (1.0, 1.5), "sim/m-slow": (41.0, 61.5)}
    assert ev == harness.simulated_evidence_latency_ms(models), "a pure function of the fixture"


def test_different_seeds_change_the_seeded_parts_and_not_the_routing() -> None:
    """The seed drives the random baseline and the bootstrap resampling; live routing does not read it. So two
    seeds give the same auto routes and success but a different random baseline and different intervals."""
    tasks = _mixed_tasks()
    a, b = run_simulated(tasks, seed=5), run_simulated(tasks, seed=6)
    assert _auto_routes(a) == _auto_routes(b)
    assert a["results"]["auto (live routing)"]["success"] == b["results"]["auto (live routing)"]["success"]
    rnd = "random (diagnostic)"
    assert _stable(a["statistics"]["policies"][rnd]) != _stable(b["statistics"]["policies"][rnd]), "the random baseline follows the seed"
    ci = lambda rep: rep["statistics"]["policies"]["auto (live routing)"]["pooled"]["ci95"]  # noqa: E731
    assert a["statistics"]["method"]["seed"] == 5 and b["statistics"]["method"]["seed"] == 6
    assert ci(a) != ci(b), "the bootstrap interval is resampled with the seed"
