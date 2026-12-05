"""Operator workflows around evaluation: verifying isolation on this host, and seeing which quality
evidence routing actually has (``modelsaar sandbox check``, ``modelsaar measurements``)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time

import pytest

from modelsaar.evaluation import isolation_check, sandbox
from modelsaar.evaluation.coverage import THIN_SAMPLES, coverage, format_coverage
from modelsaar.registry import Deployment, Measurement


def _unisolated_runner(code: str, harness: str, timeout_s: float):
    """NEGATIVE CONTROL: runs the check's own harmless probe program as an ordinary subprocess, with no
    isolation at all. The check must notice. (Never used for model code; this is the check's fixed probe.)"""
    nonce = "n" * 32
    _unisolated_runner.last_nonce = nonce  # type: ignore[attr-defined]
    with tempfile.TemporaryDirectory() as d:
        prog = os.path.join(d, "prog.py")
        with open(prog, "w", encoding="utf-8") as f:
            f.write(sandbox._program(code, harness))
        try:
            p = subprocess.run([sys.executable, "-I", prog], input=(nonce + "\n").encode(), capture_output=True, timeout=min(timeout_s, 2.0))
        except subprocess.TimeoutExpired:
            return "", "timeout", 0, "none"  # a runner that does not enforce the limit reports no timeout code
        return p.stdout.decode(), p.stderr.decode(), p.returncode, "none"


def test_check_detects_a_runner_that_does_not_isolate():
    rep = isolation_check.run_checks(runner=_unisolated_runner)
    by = {c["name"]: c for c in rep["checks"]}
    assert by["runner"]["ok"]
    assert not by["host_file_read"]["ok"] and "READ a host file" in by["host_file_read"]["detail"]
    assert not by["host_file_write"]["ok"] and not by["network"]["ok"] and not by["timeout"]["ok"]
    assert rep["ok"] is False and "NOT VERIFIED" in isolation_check.format_report(rep)


def test_no_backend_means_skip_with_the_operators_own_command(monkeypatch, capsys):
    monkeypatch.setattr(sandbox, "available", lambda: (None, sandbox.NO_BACKEND_REASON + "; docker daemon reachable but image is not pulled"))
    rep = isolation_check.run_checks()
    assert rep == {**rep, "backend": None, "checks": [], "ok": False} and "docker pull" in rep["remedy"]
    text = isolation_check.format_report(rep)
    assert "SKIPPED" in text and "never run without isolation" in text
    # The CLI exits 2 (nothing to verify) and installs or pulls nothing.
    from modelsaar.cli import main

    monkeypatch.setattr(sys, "argv", ["modelsaar", "sandbox", "check"])
    with pytest.raises(SystemExit) as e:
        main()
    assert e.value.code == 2 and "SKIPPED" in capsys.readouterr().out


def test_real_backend_passes_every_check_where_one_exists():
    sandbox.available.cache_clear()
    backend, _ = sandbox.available()
    if backend is None:
        pytest.skip("no isolation backend on this host (the check itself is covered by the two tests above)")
    rep = isolation_check.run_checks()
    assert rep["ok"], json.dumps(rep, indent=2)
    assert {c["name"] for c in rep["checks"]} == {"runner", "host_file_read", "host_file_write", "network", "timeout"}


def _gen(did: str, **kw) -> Deployment:
    b, m = did.split("/", 1)
    return Deployment(id=did, backend_id=b, backend_type="ollama", model=m, healthy=True, **kw)


def test_coverage_separates_measured_thin_prior_and_nothing():
    now = time.time()
    a = _gen("o/a", quality_prior={"coding": 0.7, "general": 0.5}, quality_prior_provenance="catalogue")
    a.measurements = {
        "math": Measurement(task="math", quality=1.0, samples=1, source="eval", measured_at=now, conditions={"split": "calib"}),
        "conversation": Measurement(task="conversation", quality=0.8, samples=12, source="eval", measured_at=now - 86400 * 3),
        "latency_probe": Measurement(task="latency_probe", samples=2, source="probe", p50_ms=100.0),
        "token_estimate": Measurement(task="token_estimate", samples=5, source="probe", conditions={"max_ratio": 0.7}),
    }
    b = _gen("o/b", quality_prior={"general": 0.4}, quality_prior_provenance="catalogue")
    c = _gen("o/c")
    emb = _gen("o/e", role="embedding")
    off = _gen("o/off", enabled=False)
    rep = coverage([a, b, c, emb, off])
    assert list(rep["deployments"]) == ["o/a", "o/b", "o/c"]  # generative and enabled only
    ta = rep["deployments"]["o/a"]["tasks"]
    assert ta["math"] == {**ta["math"], "evidence": "measured", "samples": 1, "thin": True, "split": "calib"}
    assert ta["conversation"]["evidence"] == "measured" and ta["conversation"]["thin"] is False and ta["conversation"]["age_days"] == 3.0
    assert ta["coding"]["evidence"] == "other-task"  # what routing really falls back to: not the prior
    assert rep["deployments"]["o/b"]["tasks"]["coding"]["evidence"] == "prior"
    assert rep["deployments"]["o/c"]["tasks"]["coding"] == {"evidence": "heuristic", "quality": None, "samples": 0, "thin": True}
    t = rep["totals"]
    # Eleven labels since the research label exists. Its cell never borrows another task's measurement:
    # o/a falls back to its prior there, not to "other-task" (routing/research.py).
    assert ta["research"]["evidence"] == "prior" and ta["research"]["research_status"] == "missing"
    assert rep["deployments"]["o/c"]["tasks"]["research"]["evidence"] == "heuristic"
    assert t["cells"] == 33 and t["measured"] == 2 and t["measured_thin"] == 1 and t["other_task"] == 8 and t["prior"] == 12 and t["heuristic"] == 11
    text = format_coverage(rep)
    assert "M1.00/1!" in text and "M0.80/12" in text and f"fewer than {THIN_SAMPLES} samples" in text and "measured 2/33" in text


def test_measurements_command_runs_without_inference(fake, monkeypatch, capsys):
    from conftest import build_gateway

    g = build_gateway(f"http://127.0.0.1:{fake.port}")
    try:
        from modelsaar.cli import cmd_measurements
        from modelsaar.config import Config

        n = len(fake.requests)
        import modelsaar.cli as cli

        monkeypatch.setattr(cli, "_load", lambda args: g.router.cfg)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_measurements(type("A", (), {"json": True})())
        rep = json.loads(buf.getvalue())
        assert "ollama/small:1b" in rep["deployments"] and rep["totals"]["measured"] == 0
        assert len(fake.requests) == n and isinstance(g.router.cfg, Config)
    finally:
        g.gw.stop()
