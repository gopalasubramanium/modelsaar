"""WO 2.9: reproducible Markdown and HTML evaluation reports.

* Two real same-seed simulated suite2 runs through the CLI entry point give byte-identical Markdown and HTML
  (compared by SHA-256, strict equality), although latencies (and so fixed-fast) can differ between runs. This is
  evidence for these runs, not a universal guarantee: auto's ranking has a latency term (report.AUTO_NOTE).
* The HTML is self-contained: no script, no external asset, no link.
* A canary embedded in a task prompt is absent from both renderings, the JSON report and the checkpoint records.
* Excluded values are named in the report body, and the exclusion rule follows calibration ties.

Generated files go to a fresh directory under /private/tmp when it exists (the platform's temp directory otherwise)
and are removed afterwards. No network: the simulated run uses loopback fake backends only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from modelsaar.evaluation.harness import FIXTURES, SUITES, load_suite, run_eval_cli
from modelsaar.evaluation.report import (
    AUTO,
    FIXED_FAST,
    FIXED_STRONG,
    RULES,
    STRONGEST,
    policy_selection,
    render_html,
    render_markdown,
)

CANARY = "WO29-CANARY-7f3c1e9a5d2b4c60"


@pytest.fixture
def outdir() -> Iterator[Path]:
    base = Path("/private/tmp")
    d = Path(tempfile.mkdtemp(prefix="modelsaar-wo29-", dir=base if base.is_dir() else None))
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _args(**kw: object) -> argparse.Namespace:
    base = {
        "mode": "simulated",
        "tasks": None,
        "suite": None,
        "out": None,
        "limit": 0,
        "seed": 7,
        "checkpoint": None,
        "resume": False,
        "report_md": None,
        "report_html": None,
    }
    base.update(kw)
    return argparse.Namespace(**base)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _section(md: str, heading: str) -> str:
    start = md.index(f"## {heading}\n")
    nxt = md.find("\n## ", start + 1)
    return md[start : nxt if nxt != -1 else len(md)]


def test_suite2_markdown_and_html_are_byte_identical_across_two_same_seed_runs(outdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    hashes = []
    for i in (1, 2):
        md, page = outdir / f"r{i}.md", outdir / f"r{i}.html"
        run_eval_cli(_args(suite="suite2", report_md=str(md), report_html=str(page)))
        hashes.append((_sha(md), _sha(page)))
    capsys.readouterr()
    (md1, html1), (md2, html2) = hashes
    assert md1 == md2, f"Markdown SHA-256 differs between same-seed runs: {md1} vs {md2}"
    assert html1 == html2, f"HTML SHA-256 differs between same-seed runs: {html1} vs {html2}"
    assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in (md1, html1))

    md = (outdir / "r1.md").read_text(encoding="utf-8")
    page = (outdir / "r1.html").read_text(encoding="utf-8")
    # The suite's identity is in the body: every file's hash, the combined hash and the run hash.
    assert "| tasks_suite | suite2 |" in md
    for fname in SUITES["suite2"]:
        assert re.search(rf"\| task file {re.escape(fname)} \| [0-9a-f]{{64}} \|", md), fname
    assert re.search(r"\| tasks_file_sha256 \| [0-9a-f]{64} \|", md)
    assert re.search(r"\| tasks_run_sha256 \| [0-9a-f]{64} \|", md)
    assert re.search(r"\| simulated_config_sha256 \| [0-9a-f]{64} \|", md)
    # Every test task of the suite has a per-task score row.
    test_ids = [t["id"] for t in load_suite("suite2") if t.get("split") == "test"]
    per_task = _section(md, "Per-task scores (test split)")
    for tid in test_ids:
        assert f"| {tid} |" in per_task, tid
    for body in (md, page):
        assert not re.search(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", body), "a timestamp is in the report"
        assert "generated_at" not in body or "| generated_at | wall-clock time of the run |" in md


def test_excluded_policies_and_values_are_stated_and_absent_from_the_tables(outdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    md_path = outdir / "r.md"
    out_path = outdir / "r.json"
    run_eval_cli(_args(suite="suite2", limit=60, report_md=str(md_path), out=str(out_path)))
    capsys.readouterr()
    md = md_path.read_text(encoding="utf-8")
    rep = json.loads(out_path.read_text(encoding="utf-8"))
    excluded = _section(md, "Excluded from this report")
    assert f"| {FIXED_FAST} | chosen by the lowest measured calibration p50 latency" in excluded
    assert f"| {RULES} | sends some categories to fixed-fast" in excluded
    for item in ("generated_at", "p50 and p95 latency, routing overhead", "checkpoint and task file paths", "deployment fingerprints"):
        assert f"| {item} |" in excluded, item
    before = md[: md.index("## Excluded from this report")]
    assert FIXED_FAST not in before and RULES not in before
    assert "auto vs fixed-fast" not in md
    assert rep["generated_at"] not in md
    assert "p50" not in _section(md, "Results (test split)")
    shown, _ = policy_selection(rep)
    assert AUTO in shown and FIXED_FAST not in shown and RULES not in shown


def test_html_is_self_contained(outdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    page_path = outdir / "r.html"
    run_eval_cli(_args(suite="suite2", limit=40, report_html=str(page_path)))
    capsys.readouterr()
    page = page_path.read_text(encoding="utf-8")
    assert page.startswith("<!DOCTYPE html>\n")
    lowered = page.lower()
    for banned in ("<script", "http:", "https:", "src=", "href=", "url(", "@import", "<link", "<iframe", "<img", " on"):
        if banned == " on":
            assert not re.search(r"<[^>]*\son[a-z]+\s*=", lowered), "an inline event handler is in the HTML"
        else:
            assert banned not in lowered, banned


def test_canary_in_a_task_prompt_is_absent_from_reports_json_and_records(outdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tasks = [json.loads(ln) for ln in FIXTURES.read_text(encoding="utf-8").splitlines() if ln.strip()]
    planted = 0
    for t in tasks:
        if t["id"] in ("conv-01", "conv-03"):  # one calib task and one test task
            t["messages"][0]["content"] += f" Reference {CANARY}."
            planted += 1
    assert planted == 2
    tasks_path = outdir / "canary-tasks.jsonl"
    tasks_path.write_text("".join(json.dumps(t) + "\n" for t in tasks), encoding="utf-8")
    assert CANARY in tasks_path.read_text(encoding="utf-8")
    out, md, page = outdir / "r.json", outdir / "r.md", outdir / "r.html"
    run_eval_cli(_args(tasks=str(tasks_path), out=str(out), report_md=str(md), report_html=str(page)))
    printed = capsys.readouterr().out
    records = Path(str(out) + ".records.jsonl")
    assert records.exists() and records.stat().st_size > 0
    rep = json.loads(out.read_text(encoding="utf-8"))
    assert {r["task"] for r in rep["records"]} >= {"conv-01", "conv-03"}
    for p in (md, page, out, records):
        assert CANARY not in p.read_text(encoding="utf-8"), p.name
    assert CANARY not in printed
    assert "| conv-03 |" in md.read_text(encoding="utf-8")


def test_policy_selection_excludes_latency_decided_choices_on_a_calibration_tie() -> None:
    results = {n: {} for n in (AUTO, STRONGEST, FIXED_STRONG, FIXED_FAST, RULES)}

    def rep(per: dict[str, float], pooled: dict[str, float]) -> dict:
        return {
            "results": results,
            "calibration": {
                "per_deployment": {d: {"success": s} for d, s in per.items()},
                "strongest_single": {"candidates": {d: {"pooled_success": s} for d, s in pooled.items()}},
            },
        }

    shown, excluded = policy_selection(rep({"a": 0.5, "b": 0.2}, {"a": 0.5, "b": 0.2}))
    assert shown == [AUTO, STRONGEST, FIXED_STRONG]
    assert [n for n, _ in excluded] == [FIXED_FAST, RULES]

    shown, excluded = policy_selection(rep({"a": 0.5, "b": 0.5}, {"a": 0.5, "b": 0.5}))
    assert shown == [AUTO]
    assert [n for n, _ in excluded] == [FIXED_FAST, RULES, FIXED_STRONG, STRONGEST]
    assert all(why for _, why in excluded)


def test_renderers_read_no_record_text() -> None:
    rep = {
        "mode": "simulated",
        "results": {AUTO: {"success": 1.0, "ci95": [0.2, 1.0], "n_scored": 1, "skipped": 0, "completion_rate": 1.0, "capability_violations": 0}},
        "calibration": {},
        "routing": {"choices": {"t1": "d"}, "routing_mistakes": [], "task_label_accuracy": 1.0},
        "records": [{"policy": "auto", "task": "t1", "ok": True, "detail": CANARY, "deployment": "d"}],
        "conditions": {"seed": 7, "note": CANARY},
    }
    tasks = [{"id": "t1", "split": "test", "messages": [{"role": "user", "content": CANARY}]}]
    for body in (render_markdown(rep, tasks), render_html(rep, tasks)):
        assert CANARY not in body
        assert "t1" in body


def test_suite_and_tasks_together_are_refused() -> None:
    with pytest.raises(SystemExit, match="--suite and --tasks"):
        run_eval_cli(_args(suite="suite2", tasks=str(FIXTURES)))


def test_suite_limit_keeps_the_first_tasks_in_suite_file_order() -> None:
    every = load_suite("suite2")
    first = load_suite("suite2", 60)
    assert [t["id"] for t in first] == [t["id"] for t in every[:60]]
    assert {t["stratum"] for t in first} == {"general_chat"}
    assert sorted(t["split"] for t in first) == ["calib"] * 30 + ["test"] * 30
    assert [t["stratum"] for t in every[::60]] == [f.removeprefix("suite2-").removesuffix(".jsonl") for f in SUITES["suite2"]]
