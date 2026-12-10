"""Optional LLM judge: a separate, disclosed report; the harness and its scores are untouched."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from conftest import build_gateway

import modelsaar.evaluation as ev
from modelsaar.evaluation.harness import load_tasks
from modelsaar.evaluation.judge import JUDGE_REVISION, judge_body, parse_verdict, run_judge
from modelsaar.testing.fakebackend import FakeBackend, FakeModel


@pytest.fixture
def jfake():
    f = FakeBackend(
        [
            FakeModel("good:8b", ["completion", "tools"], 32768, parameter_size="8B", good_at=["conversation", "math", "translation", "rag", "decision", "summarization"]),
            FakeModel("weak:2b", ["completion"], 32768, parameter_size="2B", good_at=[]),
            FakeModel("judge:12b", ["completion"], 32768, parameter_size="12B", good_at=["conversation", "math"]),
        ]
    )
    f.start()
    yield f
    f.stop()


def _run(jfake, g, **kw):
    return run_judge(g.url, g.api_key, g.admin_key, kw.pop("judge", "ollama/judge:12b"), kw.pop("candidates", ["ollama/good:8b", "ollama/weak:2b"]), load_tasks(), simulated=True, **kw)


def test_verdict_parsing_is_strict():
    assert parse_verdict("VERDICT: PASS") is True and parse_verdict("<think>VERDICT: PASS</think>\nVERDICT: FAIL") is False
    assert parse_verdict("I think it passes") is None and parse_verdict("VERDICT: PASS\nVERDICT: FAIL") is None
    assert parse_verdict("The VERDICT: PASS is deserved") is None
    b = judge_body("ollama/judge:12b", {"messages": [{"role": "user", "content": "Say hi"}]}, "hi")
    assert b["model"] == "ollama/judge:12b" and b["temperature"] == 0 and "### Answer\nhi" in b["messages"][0]["content"]


def test_judge_report_discloses_identity_bias_cost_and_its_own_reliability(jfake):
    g = build_gateway(f"http://127.0.0.1:{jfake.port}", deployments=())
    try:
        rep = _run(jfake, g)
        j = rep["judge"]
        assert j["deployment"] == "ollama/judge:12b" and j["fingerprint"] and j["rubric_revision"] == JUDGE_REVISION and j["runtime"] == "ollama"
        assert rep["bias"]["judge_is_candidate"] is False and len(rep["bias"]["notes"]) >= 3
        c = rep["cost"]
        assert c["judge_calls"] > 0 and c["candidate_calls"] > c["judge_calls"] * 0 and c["judge_prompt_tokens"] == 10 * c["judge_calls"] and c["unparseable"] == 0
        rel = rep["judge_reliability"]
        assert rel["calibration_pairs"] >= 6 and rel["agreement_with_deterministic_scorers"] >= 0.8 and rel["usable"] is True
        good, weak = rep["candidates"]["ollama/good:8b"]["rubric_tasks"], rep["candidates"]["ollama/weak:2b"]["rubric_tasks"]
        assert good["judged"] == weak["judged"] > 0 and good["pass_rate"] == 1.0 and weak["pass_rate"] == 0.0
        assert rep["kind"] == "llm_judge_report" and "never merged" in rep["note"]
        # The judge was addressed explicitly, never through an alias.
        assert all(x["model"] in ("good:8b", "weak:2b", "judge:12b") for x in jfake.requests)
        with pytest.raises(SystemExit):
            _run(jfake, g, judge="auto")
    finally:
        g.gw.stop()


def test_unreliable_or_self_judging_runs_say_so(jfake):
    g = build_gateway(f"http://127.0.0.1:{jfake.port}", deployments=())
    try:
        jfake.models["judge:12b"].judge_always = "PASS"  # a lenient judge: passes the weak model's wrong answers too
        rep = _run(jfake, g, candidates=["ollama/weak:2b", "ollama/judge:12b"])
        rel = rep["judge_reliability"]
        assert rel["usable"] is False and rel["agreement_with_deterministic_scorers"] < 0.8 and rel["reading"].startswith("do not use")
        assert rep["bias"]["judge_is_candidate"] is True and rep["candidates"]["ollama/judge:12b"]["self_judged"] is True
        jfake.models["judge:12b"].judge_always = ""
        jfake.models["judge:12b"].behaviour = "bad_score"  # prose instead of a verdict line
        rep = _run(jfake, g, candidates=["ollama/good:8b"])
        assert rep["cost"]["unparseable"] == rep["cost"]["judge_calls"] > 0
        assert rep["candidates"]["ollama/good:8b"]["rubric_tasks"]["judged"] == 0 and rep["judge_reliability"]["usable"] is False
    finally:
        jfake.models["judge:12b"].behaviour = "ok"
        g.gw.stop()


def test_the_judge_leaves_scoring_unchanged_and_the_harness_is_the_reviewed_wo_2_9_version():
    """The judge is an addition next to the reviewed evaluator, not a change to it: scoring.py is
    byte-identical to main 6e3c2ea1 (its sha256 at that commit), so the scoring rules are unchanged.
    harness.py is pinned to its reviewed WO 2.9 version: the approved two-turn evaluation path for tool
    follow-up tasks (WO 2.3), value-free scorer details for suite 2 vision (WO 2.4) and long_context tasks,
    the long_context budget table in report conditions (WO 2.5), and value-free outcome details on every
    evaluator path, including resumed records and withheld upstream error text (WO 2.5a), and the in-memory
    ``abstained`` flag on research records, false on a resumed record that lacks a boolean one, with the aggregate
    ``research_outcomes`` counts (WO 2.6), and the ``statistics`` block from ``stats.py`` beside the unchanged
    existing numbers (WO 2.7), and the calibration-selected strongest single-model baseline with paired
    comparisons, the no-test-tuning record and the simulated config SHA-256 (WO 2.8), and the ``--suite``
    loader with per-file suite hashes and the Markdown/HTML report writers (WO 2.9), and the fixture routing
    evidence of simulated runs (``evidence_latency_ms``, ``simulated_evidence_latency_ms``; the 1.3.0 release fix
    for routes that drifted with measured wall-clock latency on a busy runner). Any other
    change to either file must update this exact full-file hash under review."""
    root = Path(ev.__file__).parent
    want = {
        "scoring.py": "a06604e8236096899d6d45e164427592aa31d07737f51de8da7ae8d7ce000073",
        "harness.py": "ed321fc1f6da378352198ed3b973fee8709e918a4dc29ef02cf84d473ad60637",
    }
    for name, sha in want.items():
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == sha, name
