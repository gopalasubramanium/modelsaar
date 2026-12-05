"""Opt-in adaptive learning: metadata-only outcomes, versioned policies, holdout gate, rollback, purge."""

from __future__ import annotations

import sqlite3
import uuid
from itertools import count
from types import SimpleNamespace

import pytest
from conftest import build_gateway, chat

from modelsaar.config import LearningConfig
from modelsaar.routing import decision


@pytest.fixture
def stable_request_ids(monkeypatch):
    # The real train/holdout split hashes the request id. Reproducible ids keep a small test
    # population representative across CI runs without substituting the split or its gate.
    sequence = count()
    monkeypatch.setattr(decision, "uuid", SimpleNamespace(uuid4=lambda: uuid.uuid5(uuid.NAMESPACE_OID, str(next(sequence)))))


def _gw(fake, **kw):
    cfg = dict(enabled=True, min_samples=6, min_holdout=4, holdout_fraction=0.3)
    cfg.update(kw)
    return build_gateway(f"http://127.0.0.1:{fake.port}", learning=LearningConfig(**cfg))


def _ask(g, model, n, success, text="hello there"):
    for _ in range(n):
        r = chat(g, model, text)
        assert r.status_code == 200
        fb = g.client.post("/v1/feedback", json={"request_id": r.headers["x-modelsaar-request-id"], "success": success})
        assert fb.status_code == 200, fb.text


def test_disabled_by_default_records_nothing(gateway):
    r = chat(gateway, "auto", "hi")
    fb = gateway.client.post("/v1/feedback", json={"request_id": r.headers["x-modelsaar-request-id"], "success": True})
    assert fb.status_code == 409 and fb.json()["error"]["code"] == "learning_disabled"
    st = gateway.admin.get("/admin/learning").json()
    assert st == {"enabled": False, "active_version": None, "outcomes": {}, "policies": []}
    assert gateway.admin.post("/admin/learning/build", json={}).status_code == 409
    assert gateway.client.get("/admin/learning").status_code == 403


def test_only_metadata_is_stored_and_http_success_is_not_task_success(fake):
    g = _gw(fake)
    try:
        r = chat(g, "ollama/small:1b", "my secret prompt text 12345")
        assert g.admin.get("/admin/learning").json()["outcomes"] == {}, "a 200 alone is not an outcome"
        rid = r.headers["x-modelsaar-request-id"]
        assert g.client.post("/v1/feedback", json={"request_id": rid, "success": True, "comment": "great"}).status_code == 400
        assert g.client.post("/v1/feedback", json={"request_id": "req_unknown", "success": True}).status_code == 404
        assert g.admin.post("/v1/feedback", json={"request_id": rid, "success": True}).status_code == 404
        original = g.router.registry.get("ollama/small:1b").fingerprint
        fake.models["small:1b"].template = "replacement template"
        g.refresh()
        assert g.router.registry.get("ollama/small:1b").fingerprint != original
        fb = g.client.post("/v1/feedback", json={"request_id": rid, "success": False}).json()
        assert fb == {"recorded": True, "request_id": rid, "deployment": "ollama/small:1b", "task": fb["task"], "success": False}
        # A structural failure is recorded by the gateway itself, as a failure.
        fake.models["small:1b"].behaviour = "truncate_stream"
        with g.client.stream("POST", "/v1/chat/completions", json={"model": "ollama/small:1b", "stream": True, "messages": [{"role": "user", "content": "x"}]}) as s:
            b"".join(s.iter_bytes())
        fake.models["small:1b"].behaviour = "ok"
        assert g.admin.get("/admin/learning").json()["outcomes"] == {"feedback": 1, "structural_failure": 1}
        db = sqlite3.connect(g.gw.cfg.resolve(g.gw.cfg.server.state_db))
        assert db.execute("SELECT fingerprint FROM outcomes WHERE request_id=?", (rid,)).fetchone() == (original,)
        cols = [c[1] for c in db.execute("PRAGMA table_info(outcomes)")]
        assert cols == ["request_id", "deployment_id", "fingerprint", "task", "success", "source", "created_at"]
        dump = " ".join(str(v) for row in db.execute("SELECT * FROM outcomes") for v in row)
        assert "secret prompt" not in dump and g.api_key not in dump
    finally:
        g.gw.stop()


def test_build_holdout_gate_activate_changes_ranking_and_rollback_restores_it(fake, stable_request_ids):
    g = _gw(fake)
    try:
        before = chat(g, "auto", "hello there").headers["x-modelsaar-deployment"]
        other = "ollama/small:1b" if before != "ollama/small:1b" else "ollama/plain:3b"
        _ask(g, before, 40, False)  # the default choice keeps failing this kind of request
        _ask(g, other, 40, True)  # another deployment keeps succeeding
        built = g.admin.post("/admin/learning/build", json={}).json()
        rep = built["report"]
        assert built["status"] == "built" and rep["cells"] == 2 and rep["train"] + rep["holdout"] == 80 and rep["holdout_scored"] >= 4
        assert rep["verdict"] == "better" and rep["brier_learned"] < rep["brier_baseline"]
        est = {c["deployment"]: c["estimate"] for c in built["cells"]}
        assert est[before] < 0.2 < 0.8 < est[other]
        # Built is not active: ranking is unchanged until an administrator activates the version.
        assert chat(g, "auto", "hello there").headers["x-modelsaar-deployment"] == before
        act = g.admin.post("/admin/learning/activate", json={"version": built["version"]})
        assert act.status_code == 200 and act.json()["active"] == built["version"]
        r = chat(g, "auto", "hello there")
        assert r.headers["x-modelsaar-deployment"] == other
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["evidence"].startswith(f"learned:v{built['version']}"), dec["evidence"]
        assert not dec["evidence"].startswith("measured")
        # A changed model (new fingerprint) no longer matches the learned cells.
        dep = g.router.registry.get(other)
        assert dep.measurements[next(iter(dep.measurements))].source == f"learned:v{built['version']}"
        fake.models[other.split("/", 1)[1]].template = "{{ .System }} {{ .Prompt }}"
        g.refresh()
        assert all(not str(m.source).startswith("learned") for m in g.router.registry.get(other).measurements.values())
        fake.models[other.split("/", 1)[1]].template = "{{ .Prompt }}"
        g.refresh()
        # Rollback: the simpler router is back at once.
        rb = g.admin.post("/admin/learning/rollback", json={}).json()
        assert rb == {"rolled_back": built["version"], "active": None}
        assert chat(g, "auto", "hello there").headers["x-modelsaar-deployment"] == before
        st = g.admin.get("/admin/learning").json()
        assert st["active_version"] is None and st["policies"][0]["status"] == "rolled_back"
    finally:
        g.gw.stop()


def test_policy_that_does_not_beat_the_baseline_cannot_be_activated(fake, stable_request_ids):
    g = _gw(fake, min_improvement=0.5)  # demand an improvement the data cannot deliver
    try:
        _ask(g, "ollama/small:1b", 30, True)
        built = g.admin.post("/admin/learning/build", json={}).json()
        assert built["report"]["verdict"] == "not_better"
        r = g.admin.post("/admin/learning/activate", json={"version": built["version"]})
        assert r.status_code == 409 and r.json()["error"]["code"] == "holdout_not_passed"
        assert g.admin.post("/admin/learning/activate", json={"version": 999}).status_code == 404
        # Too little data: nothing to activate either.
        g.admin.post("/admin/learning/purge", json={})
        _ask(g, "ollama/small:1b", 3, True)
        assert g.admin.post("/admin/learning/build", json={}).json()["report"]["verdict"] == "insufficient_data"
    finally:
        g.gw.stop()


def test_purge_deletes_everything_and_cli_works(fake, capsys):
    import pytest

    from modelsaar import cli
    from modelsaar.config import write_config_atomic

    g = _gw(fake)
    try:
        _ask(g, "ollama/small:1b", 5, True)
        write_config_atomic(g.gw.cfg, g.tmp / "config.yaml")
        cli.main(["--config", str(g.tmp / "config.yaml"), "learn", "status"])
        assert '"feedback": 5' in capsys.readouterr().out
        cli.main(["--config", str(g.tmp / "config.yaml"), "learn", "build"])
        assert '"insufficient_data"' in capsys.readouterr().out
        with pytest.raises(SystemExit) as e:
            cli.main(["--config", str(g.tmp / "config.yaml"), "learn", "activate", "1"])
        assert "holdout_not_passed" in str(e.value)
        cli.main(["--config", str(g.tmp / "config.yaml"), "learn", "purge"])
        assert '"outcomes_deleted": 5' in capsys.readouterr().out
        assert g.admin.get("/admin/learning").json() == {"enabled": True, "active_version": None, "outcomes": {}, "policies": []}
    finally:
        g.gw.stop()
