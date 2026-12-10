"""Strongest single-model baseline and paired comparison (WO 2.8; docs/evaluation.md).

* The baseline is chosen on the calib split only: highest pooled success, ties broken by lower p95 latency.
* ``auto`` is compared with it, and with fixed-fast as a second baseline, on the test split by paired bootstrap,
  per stratum and pooled; a difference is called only when the 95% CI excludes 0, otherwise "not established".
* The report records that no routing weight was tuned on the test split, with config hashes. In simulated mode the
  config hash is a deterministic SHA-256 of the simulated inputs, which identifies the fixture config only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from modelsaar.config import BackendConfig, Config, ResourcePool
from modelsaar.evaluation import harness
from modelsaar.evaluation.harness import (
    AUTO_HIGHER,
    BASELINE_HIGHER,
    NO_PAIRS,
    NOT_ESTABLISHED,
    STRONGEST_POLICY,
    EvalRun,
    comparison_label,
    evaluate,
    load_tasks,
    paired_comparison,
    render_report,
    run_simulated,
    simulated_config_sha256,
    strongest_single,
)
from modelsaar.testing.fakebackend import FakeModel

FIXTURES = Path(harness.__file__).parent / "fixtures"


def _rec(ok: bool | None, latency: float = 10.0, status: int = 200, skipped: bool = False) -> dict[str, Any]:
    r: dict[str, Any] = {"ok": ok, "status": status, "latency_ms": latency}
    if skipped:
        r["skipped"] = True
    return r


def _tasks(n: int, split: str = "calib", stratum: str | None = None) -> list[dict[str, Any]]:
    return [{"id": f"{split}-{stratum}-{i}", "split": split, "category": "conversation", **({"stratum": stratum} if stratum else {})} for i in range(n)]


# ---------------------------------------------------------------------------------------------- selection


def test_the_strongest_single_model_is_the_highest_calibration_success() -> None:
    calib = _tasks(4)
    cal = {
        "local/a": {t["id"]: _rec(i < 3, 50.0) for i, t in enumerate(calib)},  # 3/4
        "local/b": {t["id"]: _rec(i < 2, 1.0) for i, t in enumerate(calib)},  # 2/4, faster
    }
    sel = strongest_single(cal, calib, ["local/b", "local/a"])
    assert sel["chosen"] == "local/a" and sel["split"] == "calib"
    assert sel["candidates"]["local/a"] == {"n_scored": 4, "successes": 3, "pooled_success": 0.75, "p95_ms": 50.0}
    assert "ties broken by lower calibration p95" in sel["rule"]


def test_a_success_tie_is_broken_by_lower_p95_then_by_id() -> None:
    calib = _tasks(4)
    slow = {t["id"]: _rec(i % 2 == 0, latency=[10.0, 10.0, 10.0, 90.0][i]) for i, t in enumerate(calib)}
    fast = {t["id"]: _rec(i % 2 == 1, latency=[10.0, 10.0, 10.0, 20.0][i]) for i, t in enumerate(calib)}
    assert strongest_single({"local/slow": slow, "local/fast": fast}, calib, ["local/slow", "local/fast"])["chosen"] == "local/fast"
    same = {t["id"]: _rec(True, 5.0) for t in calib}
    assert strongest_single({"local/z": dict(same), "local/m": dict(same)}, calib, ["local/z", "local/m"])["chosen"] == "local/m"
    # 2/3 and 4/6 are the same success exactly (compared as fractions), so p95 decides
    three, six = _tasks(3), _tasks(6, stratum="x")
    a = {t["id"]: _rec(i < 2, 30.0) for i, t in enumerate(three)}
    b = {t["id"]: _rec(i < 4, 20.0) for i, t in enumerate(six)}
    assert strongest_single({"local/a": a, "local/b": b}, three + six, ["local/a", "local/b"])["chosen"] == "local/b"


def test_skipped_tasks_are_outside_the_success_and_a_model_with_nothing_scored_ranks_last() -> None:
    calib = _tasks(3)
    skipper = {calib[0]["id"]: _rec(None, skipped=True), calib[1]["id"]: _rec(True), calib[2]["id"]: _rec(None, skipped=True)}
    none = {t["id"]: _rec(None, skipped=True) for t in calib}
    weak = {t["id"]: _rec(False) for t in calib}
    sel = strongest_single({"local/s": skipper, "local/n": none, "local/w": weak}, calib, ["local/n", "local/w", "local/s"])
    assert sel["chosen"] == "local/s" and sel["candidates"]["local/s"]["n_scored"] == 1
    assert sel["candidates"]["local/n"]["pooled_success"] is None
    assert strongest_single({"local/n": none, "local/w": weak}, calib, ["local/n", "local/w"])["chosen"] == "local/w"


# ---------------------------------------------------------------------------------------------- paired comparison


def test_a_difference_is_called_only_when_the_ci_excludes_zero() -> None:
    assert comparison_label(None) == NO_PAIRS
    assert comparison_label([0.0, 0.0]) == comparison_label([-0.2, 0.3]) == comparison_label([0.0, 0.4]) == NOT_ESTABLISHED
    assert comparison_label([-0.4, 0.0]) == NOT_ESTABLISHED
    assert comparison_label([0.001, 0.4]) == AUTO_HIGHER and comparison_label([-0.4, -0.001]) == BASELINE_HIGHER
    assert NOT_ESTABLISHED == "not established (CI includes 0)"


def test_the_paired_comparison_is_per_stratum_and_pooled_over_tasks_scored_in_both() -> None:
    tasks = _tasks(10, "test", "research") + _tasks(10, "test", "general_chat")
    auto = {t["id"]: _rec(True) for t in tasks}
    base = {t["id"]: _rec(t["stratum"] == "general_chat") for t in tasks}  # research: auto 10/10, baseline 0/10
    base[tasks[0]["id"]] = _rec(None, skipped=True)
    del auto[tasks[19]["id"]]
    comp = paired_comparison(auto, base, tasks, seed=7)
    rs, gc = comp["per_stratum"]["research"], comp["per_stratum"]["general_chat"]
    assert (rs["n_paired"], rs["excluded"], rs["difference"], rs["ci95"], rs["label"]) == (9, 1, 1.0, [1.0, 1.0], AUTO_HIGHER)
    assert (gc["n_paired"], gc["excluded"], gc["difference"], gc["ci95"], gc["label"]) == (9, 1, 0.0, [0.0, 0.0], NOT_ESTABLISHED)
    pooled = comp["pooled"]
    assert pooled["n_paired"] == 18 and pooled["excluded"] == 2 and pooled["weights"] == {"general_chat": 0.5, "research": 0.5}
    assert pooled["difference"] == 0.5 and pooled["ci95"] == [0.5, 0.5] and pooled["label"] == AUTO_HIGHER
    same = paired_comparison(auto, dict(auto), tasks, seed=7)
    assert same["pooled"]["difference"] == 0.0 and same["pooled"]["label"] == NOT_ESTABLISHED
    empty = paired_comparison({}, {}, tasks, seed=7)
    assert empty["pooled"]["label"] == NO_PAIRS and all(c["label"] == NO_PAIRS for c in empty["per_stratum"].values())


# ---------------------------------------------------------------------------------------------- evaluate (mocked gateway)

DEPS = ("local/a", "local/b")


def _suite2_tasks() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for stratum in ("strict_json", "research"):
        rows = load_tasks(FIXTURES / f"suite2-{stratum}.jsonl")
        out += [t for t in rows if t["split"] == "calib"][:6] + [t for t in rows if t["split"] == "test"][:6]
    return out


def _evaluate(auto_like: str, hash_changes: bool = False) -> dict[str, Any]:
    """Calib: local/a answers every task right, local/b none. Test: the reverse. ``auto`` answers as
    ``auto_like`` ("right" or "local/a")."""
    tasks = _suite2_tasks()
    by_messages = {json.dumps(t["messages"]): t for t in tasks}
    state = {"auto_seen": False}
    n = iter(range(100_000))

    def right(t: dict[str, Any]) -> str:
        return json.dumps(t["expected"]["checks"])

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        t = by_messages[json.dumps(body["messages"])]
        model = body["model"]
        if model == "auto":
            state["auto_seen"] = True
            dep = "local/b"
            ok = auto_like == "right" or (auto_like == "local/a" and t["split"] == "calib")
        else:
            dep = model
            ok = (dep == "local/a") == (t["split"] == "calib")
        content = right(t) if ok else "not json"
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": content}}]},
                              headers={"x-modelsaar-deployment": dep, "x-modelsaar-request-id": f"r{next(n)}"})  # fmt: skip

    def admin(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/status":
            deps = [{"id": d, "role": "generative", "state": {"healthy": True}, "enabled": True, "locality": "local", "family": "f",
                     "parameter_size": "8B", "quantization": "Q4", "backend_type": "ollama", "context_length": 32768, "fingerprint": f"fp-{d}",
                     "capabilities": {"vision": {"value": "unsupported"}}, "tags": []} for d in DEPS]  # fmt: skip
            config_hash = "cfg-2" if hash_changes and state["auto_seen"] else "cfg-1"
            return httpx.Response(200, json={"deployments": deps, "config_hash": config_hash})
        return httpx.Response(200, json={"requirements": {"primary_task": "extraction"}})

    run = EvalRun("http://127.0.0.1:9", "k", "a", simulated=False)
    run.c = httpx.Client(base_url="http://127.0.0.1:9", transport=httpx.MockTransport(respond))
    run.admin = httpx.Client(base_url="http://127.0.0.1:9", transport=httpx.MockTransport(admin))
    try:
        return evaluate(run, tasks)
    finally:
        run.c.close()
        run.admin.close()


def test_the_baseline_comes_from_calibration_even_when_the_test_split_favours_another_model() -> None:
    rep = _evaluate("right")
    sel = rep["calibration"]["strongest_single"]
    assert sel["chosen"] == "local/a" and sel["candidates"]["local/a"]["pooled_success"] == 1.0
    assert sel["candidates"]["local/b"]["pooled_success"] == 0.0
    assert rep["results"][STRONGEST_POLICY]["success"] == 0.0, "local/a fails the test split, and stays the baseline"
    assert rep["per_deployment_test"]["local/b"]["success"] == 1.0
    comp = rep["baseline_comparison"]["comparisons"]["auto vs strongest single model"]
    assert set(comp["per_stratum"]) == {"strict_json", "research"}
    for c in comp["per_stratum"].values():
        assert (c["n_paired"], c["difference"], c["ci95"], c["label"]) == (6, 1.0, [1.0, 1.0], AUTO_HIGHER)
    assert comp["pooled"]["difference"] == 1.0 and comp["pooled"]["label"] == AUTO_HIGHER
    assert rep["baseline_comparison"]["baselines"]["strongest single model"] == "local/a"
    assert "auto vs fixed-fast" in rep["baseline_comparison"]["comparisons"]


def test_no_difference_is_claimed_when_auto_matches_the_baseline() -> None:
    rep = _evaluate("local/a")
    comp = rep["baseline_comparison"]["comparisons"]["auto vs strongest single model"]
    assert comp["pooled"]["difference"] == 0.0 and comp["pooled"]["label"] == NOT_ESTABLISHED
    assert all(c["label"] == NOT_ESTABLISHED and c["ci95"] == [0.0, 0.0] for c in comp["per_stratum"].values())
    assert "auto higher" not in render_report(rep).split("strongest single model (chosen on calib)")[1].split("routing weights")[0]


def test_the_tuning_record_states_no_test_tuning_and_catches_a_config_change_during_the_test_split() -> None:
    steady = _evaluate("right")["baseline_comparison"]["tuning"]
    assert steady["routing_weights_tuned_on_test"] is False and steady["calibration_evidence_saved"] is False
    assert steady["routing_config_hash_before_test"] == steady["routing_config_hash_after_test"] == "cfg-1"
    assert steady["config_unchanged_during_test"] is True and steady["config_identity"] == "live: the gateway config file"
    assert steady["config_hash_method"] == harness.LIVE_HASH_METHOD
    changed = _evaluate("right", hash_changes=True)["baseline_comparison"]["tuning"]
    assert (changed["routing_config_hash_before_test"], changed["routing_config_hash_after_test"]) == ("cfg-1", "cfg-2")
    assert changed["config_unchanged_during_test"] is False


# ---------------------------------------------------------------------------------------------- simulated mode


def _mixed() -> list[dict[str, Any]]:
    tasks = [t for t in load_tasks() if t["category"] != "coding"]
    for stratum in ("general_chat", "strict_json", "research"):
        rows = load_tasks(FIXTURES / f"suite2-{stratum}.jsonl")
        tasks += [t for t in rows if t["split"] == "calib"][:3] + [t for t in rows if t["split"] == "test"][:4]
    return tasks


@pytest.fixture(scope="module")
def sim_report() -> dict[str, Any]:
    return run_simulated(_mixed(), seed=5)


def test_simulated_mode_selects_the_baseline_from_calibration_records(sim_report) -> None:
    rep = sim_report
    tasks = _mixed()
    calib = [t for t in tasks if t["split"] == "calib"]
    deps = [d["id"] for d in rep["deployments"]]
    cal = {d: {r["task"]: r for r in rep["records"] if r["policy"] == f"calib:{d}"} for d in deps}
    assert all(len(cal[d]) == len(calib) for d in deps)
    again = strongest_single(cal, calib, deps)
    sel = rep["calibration"]["strongest_single"]
    assert again == sel and sel["split"] == "calib" and sel["chosen"] in deps
    for d in deps:
        assert sel["candidates"][d]["pooled_success"] == rep["calibration"]["per_deployment"][d]["success"]
    assert STRONGEST_POLICY in rep["results"] and STRONGEST_POLICY in rep["statistics"]["policies"]
    assert rep["baseline_comparison"]["baselines"] == {"strongest single model": sel["chosen"], "fixed-fast": rep["calibration"]["fixed_fast"]}


def test_simulated_mode_reports_paired_comparisons_per_stratum_with_honest_labels(sim_report) -> None:
    rep = sim_report
    test_strata = {t.get("stratum") or "legacy" for t in _mixed() if t["split"] == "test"}
    labels = []
    for name in ("auto vs strongest single model", "auto vs fixed-fast"):
        comp = rep["baseline_comparison"]["comparisons"][name]
        assert set(comp["per_stratum"]) == test_strata == {"legacy", "general_chat", "strict_json", "research"}
        for c in [*comp["per_stratum"].values(), comp["pooled"]]:
            lo, hi = c["ci95"]
            assert lo <= c["difference"] <= hi
            assert (c["label"] == NOT_ESTABLISHED) == (lo <= 0 <= hi), c
            assert c["label"] in (NOT_ESTABLISHED, AUTO_HIGHER, BASELINE_HIGHER)
            labels.append(c["label"])
        assert sum(comp["pooled"]["weights"].values()) == pytest.approx(1.0, abs=1e-3)
    assert NOT_ESTABLISHED in labels, "this simulated run includes at least one comparison whose CI includes 0"
    text = render_report(rep)
    assert "strongest single model (chosen on calib)" in text and "not established (CI includes 0)" in text
    assert "routing weights tuned on test: no" in text


def test_simulated_mode_records_a_deterministic_config_sha256_for_the_fixture_inputs(sim_report) -> None:
    rep = sim_report
    sha = rep["conditions"]["simulated_config_sha256"]
    assert len(sha) == 64 and int(sha, 16) >= 0 and sha != "eval-sim"
    tuning = rep["baseline_comparison"]["tuning"]
    assert rep["conditions"]["routing_config_hash"] == tuning["routing_config_hash_before_test"] == tuning["routing_config_hash_after_test"] == sha
    assert tuning["config_unchanged_during_test"] is True and tuning["routing_weights_tuned_on_test"] is False
    assert tuning["config_identity"] == harness.SIMULATED_CONFIG_IDENTITY and "not any live deployment or GX10 state" in tuning["config_identity"]
    assert tuning["config_hash_method"] == harness.SIMULATED_HASH_METHOD
    assert tuning["calibration_evidence_saved"] is True
    assert run_simulated(_mixed()[:8], seed=1)["conditions"]["simulated_config_sha256"] == sha, "same inputs, other ports and paths"


def _cfg(url: str, port: int, pool: int = 2) -> Config:
    cfg = Config(resource_pools=(ResourcePool(id="sim", max_concurrent=pool),),
                 backends=(BackendConfig(id="sim", type="ollama", base_url=url, resource_pool="sim"),), deployments=())  # fmt: skip
    return cfg.model_copy(update={"server": cfg.server.model_copy(update={"port": port}), "config_path": f"/tmp/{port}/config.yaml", "config_hash": "x"})


def test_the_simulated_hash_covers_config_and_fake_models_but_not_ports_or_paths() -> None:
    models = [FakeModel("sim-small:1b", ["completion"], 8192, good_at=["conversation"])]
    base = simulated_config_sha256(_cfg("http://127.0.0.1:1111", 2222), models)
    assert simulated_config_sha256(_cfg("http://127.0.0.1:3333", 4444), models) == base
    assert simulated_config_sha256(_cfg("http://127.0.0.1:1111", 2222, pool=3), models) != base
    assert simulated_config_sha256(_cfg("http://127.0.0.1:1111", 2222), [FakeModel("sim-small:1b", ["completion"], 8192, good_at=["math"])]) != base
    assert simulated_config_sha256(_cfg("http://127.0.0.1:1111", 2222), [FakeModel("sim-small:1b", ["completion"], 16384, good_at=["conversation"])]) != base
