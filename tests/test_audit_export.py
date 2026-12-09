"""WO 5.2: `modelsaar audit export` and `GET /admin/audit/export` (specification: docs/audit-export.md).

Fixture data only: state databases under pytest's tmp_path or a test gateway's temporary directory, synthetic keys,
fake backends on loopback. No real configuration, key, provider or network is touched. Every test name contains
``audit_export`` (``pytest -k audit_export``)."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from conftest import build_gateway, make_models
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

# The local_first_burst fixtures of WO 4.4 (a fake cloud on loopback, a synthetic credential): imported so the
# spend cases come from real fixture cloud requests. Only fixtures and helpers are imported, never a test.
from test_burst_caps import CLOUD, TOOLS, _gw, _synthetic_cloud_credential, ask, cloud, fix_clock, hosts  # noqa: F401

from modelsaar import audit_export as ax
from modelsaar import cli
from modelsaar import config as config_mod
from modelsaar import store as store_mod
from modelsaar.config import Capabilities, Config, DeploymentOverride, ResourcePool, SecurityConfig
from modelsaar.routing.decision import Decision
from modelsaar.security import (
    AuditCallerScope,
    audit_caller_hash,
    bind_audit_caller,
    current_audit_caller_hash,
)
from modelsaar.store import Store, decision_snapshot
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

UTC = timezone.utc
NOW = datetime(2026, 1, 10, tzinfo=UTC).timestamp()  # fixed export time for manifest checks
JAN5 = datetime(2026, 1, 5, tzinfo=UTC).timestamp()
JAN6 = datetime(2026, 1, 6, tzinfo=UTC).timestamp()
CANARY = "CANARYwo52q7f3"
PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
MANIFEST_KEYS = {
    "format", "projection", "tool", "generated_at", "source", "range", "count", "genesis_hash", "first_hash",
    "last_hash", "retention_days", "retained_window_start", "oldest_retained_at", "range_starts_before_retained_window",
    "warnings", "data_file",
}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def put(store: Store, monkeypatch, rid: str, t: float, **rec) -> None:
    """Write one stored record whose row ``created_at`` (the export's ``recorded_at``) is exactly ``t``."""
    with monkeypatch.context() as mp:
        mp.setattr(store_mod, "time", SimpleNamespace(time=lambda: t))
        store.save_decision(rid, {"request_id": rid, "created_at": t - 0.25, "endpoint": "chat", "requested_model": "auto",
                                  "alias": "auto", "outcome": "ok", **rec}, retention_days=100_000)


def export(db, start: str, end: str, fmt: str = "json", **kw):
    buf = io.BytesIO()
    a, b = ax.parse_range(start, end)
    m = ax.export_db(db, a, b, fmt, buf, source="store", retention_days=kw.pop("retention_days", 7),
                     data_file_name=f"out.{fmt}", now=kw.pop("now", NOW), **kw)
    return buf.getvalue(), m


def jsonl(data: bytes) -> list[dict]:
    return [json.loads(line) for line in data.decode("utf-8").split("\n") if line]


def csv_records(data: bytes) -> list[tuple[int, str, dict]]:
    """Rebuild each CSV row into (seq, hash, record) using the column types of section 3, independently of the
    exporter's own code."""
    out = []
    for row in csv.DictReader(io.StringIO(data.decode("utf-8"), newline="")):
        rec = {}
        for f, kind in ax.FIELDS:
            cell = row[f]
            rec[f] = None if cell == "" else (cell == "true") if kind == "bool" else int(cell) if kind == "int" else json.loads(cell) if kind == "json" else cell
        out.append((int(row["seq"]), row["hash"], rec))
    return out


def rechain(manifest: dict, records: list[dict]) -> list[str]:
    """Recompute the chain from the specification (sections 4 and 5), not from the exporter."""
    params = {"format": "modelsaar.audit.v1", "from": manifest["range"]["from"], "projection": "projection.v1", "to": manifest["range"]["to"]}
    canon = lambda x: json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()  # noqa: E731
    prev = hashlib.sha256(b"modelsaar.audit.genesis.v1\x00" + canon(params)).digest()
    assert prev.hex() == manifest["genesis_hash"]
    out = []
    for r in records:
        prev = hashlib.sha256(prev + canon(r)).digest()
        out.append(prev.hex())
    return out


@pytest.fixture
def db(tmp_path) -> tuple[Path, Store]:
    s = Store(tmp_path / "state.db")
    yield tmp_path / "state.db", s
    s.close()


# --------------------------------------------------------------------------- #
# Range, chain, formats, manifest (direct store reads)
# --------------------------------------------------------------------------- #
def test_audit_export_utc_range_is_inclusive_start_exclusive_end(db, monkeypatch):
    path, s = db
    put(s, monkeypatch, "req_before", JAN5 - 0.000001)
    put(s, monkeypatch, "req_at_from", JAN5)
    put(s, monkeypatch, "req_inside_b", JAN5 + 60)
    put(s, monkeypatch, "req_inside_a", JAN5 + 60)  # same instant: ordered by request_id
    put(s, monkeypatch, "req_last", JAN6 - 0.001)
    put(s, monkeypatch, "req_at_to", JAN6)
    data, m = export(path, "2026-01-05", "2026-01-06")
    ids = [x["record"]["request_id"] for x in jsonl(data)]
    assert ids == ["req_at_from", "req_inside_a", "req_inside_b", "req_last"]
    assert [x["record"]["recorded_at"] for x in jsonl(data)][0] == "2026-01-05T00:00:00.000000Z"
    assert m["range"] == {"from": "2026-01-05T00:00:00.000000Z", "to": "2026-01-06T00:00:00.000000Z", "basis": "recorded_at",
                          "start": "inclusive", "end": "exclusive", "timezone": "UTC"}
    # The same instants written with an offset, or without one (read as UTC), select the same chain.
    _, m2 = export(path, "2026-01-05T05:30:00+05:30", "2026-01-06T00:00:00")
    assert (m2["genesis_hash"], m2["last_hash"], m2["count"]) == (m["genesis_hash"], m["last_hash"], 4)


def test_audit_export_empty_range(db, monkeypatch):
    path, s = db
    put(s, monkeypatch, "req_elsewhere", JAN6 + 3600)
    data, m = export(path, "2026-01-05", "2026-01-06")
    assert data == b"" and m["count"] == 0 and m["first_hash"] is None and m["last_hash"] is None
    assert rechain(m, []) == []  # rechain asserts the genesis hash from the specification
    csv_data, cm = export(path, "2026-01-05", "2026-01-06", "csv")
    assert csv_data == (",".join(ax.CSV_COLUMNS) + "\r\n").encode() and cm["genesis_hash"] == m["genesis_hash"]
    # No state database at all: still a valid, empty export; nothing is created.
    missing = path.parent / "absent.db"
    data, m = export(missing, "2026-01-05", "2026-01-06")
    assert data == b"" and m["count"] == 0 and m["oldest_retained_at"] is None and not missing.exists()


def test_audit_export_json_and_csv_share_one_hash_chain(db, monkeypatch):
    path, s = db
    for i in range(5):
        put(s, monkeypatch, f"req_{i:02d}", JAN5 + i, chosen="ollama/small:1b", stream=bool(i % 2), explicit=False,
            failover_allowed=True, overhead_ms=1.5 + i, exclusions={"ollama/big:27b": ["needs, \"quotes\"\nand a newline"]},
            remedies=["one remedy"], timing={"service_ms": 12.5, "admission_wait_ms": 0.5}, failover=[{"deployment": "x", "error": "e", "retryable": True}])
    jdata, jm = export(path, "2026-01-05", "2026-01-06", "json")
    cdata, cm = export(path, "2026-01-05", "2026-01-06", "csv")
    jl, cl = jsonl(jdata), csv_records(cdata)
    assert [x["seq"] for x in jl] == [1, 2, 3, 4, 5] == [x[0] for x in cl]
    assert [x["hash"] for x in jl] == [x[1] for x in cl] == rechain(jm, [x["record"] for x in jl]) == rechain(cm, [x[2] for x in cl])
    assert [x["record"] for x in jl] == [x[2] for x in cl]
    for k in ("genesis_hash", "first_hash", "last_hash", "count"):
        assert jm[k] == cm[k], k
    assert jm["last_hash"] == jl[-1]["hash"] and jm["first_hash"] == jl[0]["hash"]
    assert b"\r\n" in cdata and not cdata.startswith(b"\xef\xbb\xbf") and jdata.endswith(b"\n") and b"\r" not in jdata
    # Ties to even, no floats: 2.5 -> 2, 12.5 -> 12, 0.5 -> 0.
    assert jl[1]["record"]["routing_ms"] == 2 and jl[0]["record"]["service_ms"] == 12 and jl[0]["record"]["admission_wait_ms"] == 0
    assert jl[0]["record"]["failover_attempts"] == [{"deployment": "x", "retryable": True}]
    # Each JSON line is the canonical form.
    for line in jdata.decode().splitlines():
        assert line == json.dumps(json.loads(line), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def test_audit_export_manifest_fields(db, monkeypatch):
    path, s = db
    put(s, monkeypatch, "req_old", JAN5 - 86400)
    put(s, monkeypatch, "req_a", JAN5 + 1)
    data, m = export(path, "2026-01-05", "2026-01-06")
    assert set(m) == MANIFEST_KEYS
    assert m["format"] == "modelsaar.audit.v1" and m["projection"] == "projection.v1"
    assert m["tool"] == {"name": "modelsaar", "version": cli.__version__}
    assert m["generated_at"] == "2026-01-10T00:00:00.000000Z" and m["source"] == "store"
    assert m["count"] == 1 and m["first_hash"] == m["last_hash"] == jsonl(data)[0]["hash"]
    assert m["retention_days"] == 7 and m["retained_window_start"] == "2026-01-03T00:00:00.000000Z"
    assert m["oldest_retained_at"] == "2026-01-04T00:00:00.000000Z"
    assert m["range_starts_before_retained_window"] is False and m["warnings"] == []
    assert m["data_file"] == {"name": "out.json", "format": "json", "sha256": hashlib.sha256(data).hexdigest()}
    assert ax.canonical(m) == json.dumps(m, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def test_audit_export_warns_when_the_range_starts_before_the_retained_window(db, monkeypatch, tmp_path, capsys):
    path, s = db
    put(s, monkeypatch, "req_a", JAN5 + 1)
    _, m = export(path, "2026-01-01", "2026-01-06")
    assert m["range_starts_before_retained_window"] is True
    assert len(m["warnings"]) == 1 and "may have been deleted by retention" in m["warnings"][0]
    assert "2026-01-03T00:00:00.000000Z" in m["warnings"][0]
    # The CLI also says so on standard error (its window is relative to the real clock).
    cfg = Config().model_copy(update={"config_path": str(tmp_path / "config.yaml")})
    monkeypatch.setattr(cli, "_load", lambda args: cfg)
    cli.main(["audit", "export", "--from", "2000-01-01", "--to", "2000-01-02", "--out", str(tmp_path / "old.jsonl")])
    err = capsys.readouterr().err
    assert "warning: The range starts at 2000-01-01T00:00:00.000000Z" in err
    written = json.loads((tmp_path / "old.jsonl.manifest.json").read_text())
    assert written["range_starts_before_retained_window"] is True and written["warnings"]


def test_audit_export_complete_beyond_a_thousand_rows_with_keyset_pages(db, monkeypatch):
    """No silent truncation: 1203 rows (more than scan_decisions' default limit of 1000, and not a multiple of the
    page size) all reach the export, and the count and last hash cover every row."""
    path, s = db
    n = 1203
    with s._lock:  # bulk fixture insert: the same rows save_decision would write, without 1203 commits
        s._conn.executemany("INSERT INTO decisions VALUES (?,?,?)", [
            (f"req_{i:05d}", JAN5 + (i // 3) * 0.5, json.dumps({"request_id": f"req_{i:05d}", "endpoint": "chat", "outcome": "ok"}))
            for i in range(n)
        ])
        s._conn.commit()
    assert len(s.scan_decisions()) == 1000  # the limit an export must not inherit
    queries: list[str] = []
    real = store_mod.decision_snapshot

    def traced(p):  # count the page queries the export issues
        cm = real(p)
        snap = cm.__enter__()
        snap._conn.set_trace_callback(lambda q: queries.append(q) if q.lstrip().upper().startswith("SELECT REQUEST_ID") else None)
        return _Wrap(cm, snap)

    monkeypatch.setattr(ax, "decision_snapshot", traced)
    data, m = export(path, "2026-01-05", "2026-01-06")
    rows = jsonl(data)
    assert m["count"] == n == len(rows) and [r["seq"] for r in rows] == list(range(1, n + 1))
    assert len({r["record"]["request_id"] for r in rows}) == n
    assert m["last_hash"] == rows[-1]["hash"] == rechain(m, [r["record"] for r in rows])[-1]
    assert len(queries) == 3  # pages of 500, 500 and 203: memory bounded by a page
    # A different page size, with ties straddling page edges, yields the identical chain.
    monkeypatch.setattr(ax, "decision_snapshot", real)
    data7, m7 = export(path, "2026-01-05", "2026-01-06", page_size=7)
    assert data7 == data and m7["last_hash"] == m["last_hash"]


class _Wrap:
    def __init__(self, cm, snap):
        self.cm, self.snap = cm, snap

    def __enter__(self):
        return self.snap

    def __exit__(self, *exc):
        return self.cm.__exit__(*exc)


def test_audit_export_reads_one_snapshot_while_the_store_is_written(db, monkeypatch):
    path, s = db
    for i in range(10):
        put(s, monkeypatch, f"req_{i}", JAN5 + i)
    with decision_snapshot(path) as snap:
        it = snap.rows(JAN5, JAN6, page_size=3)
        first = [next(it) for _ in range(3)]
        put(s, monkeypatch, "req_late", JAN5 + 0.5)  # written mid-export by another connection
        rest = list(it)
    assert [r[0] for r in first + rest] == [f"req_{i}" for i in range(10)]
    assert [x["record"]["request_id"] for x in jsonl(export(path, "2026-01-05", "2026-01-06")[0])][1] == "req_late"


def test_audit_export_with_decision_log_off_still_exports_retained_rows(tmp_path, monkeypatch, capsys):
    """decision_log: false stops new rows only. A row already retained is exported, and the warning says that no new
    rows are recorded; it does not claim the export is empty."""
    cfg = _cfg(tmp_path)
    cfg = cfg.model_copy(update={"observability": cfg.observability.model_copy(update={"decision_log": False})})
    s = Store(cfg.resolve(cfg.server.state_db))
    now = time.time()
    s.save_decision("req_retained", {"request_id": "req_retained", "created_at": now, "endpoint": "chat", "outcome": "ok"}, 7)
    s.close()
    monkeypatch.setattr(cli, "_load", lambda args: cfg)
    out = tmp_path / "off.jsonl"
    cli.main(["audit", "export", "--from", ax.iso(now - 3600), "--to", ax.iso(now + 3600), "--out", str(out)])
    m = json.loads((tmp_path / "off.jsonl.manifest.json").read_text())
    assert m["count"] == 1 and [x["record"]["request_id"] for x in jsonl(out.read_bytes())] == ["req_retained"]
    assert len(m["warnings"]) == 1
    w = m["warnings"][0]
    assert "no new decision rows are being recorded" in w and "Rows already retained are still exported" in w
    assert "empty" not in w.lower()
    assert "warning: observability.decision_log is off" in capsys.readouterr().err


def test_audit_export_snapshot_is_read_only_and_never_creates_a_database(db, monkeypatch, tmp_path):
    path, s = db
    put(s, monkeypatch, "req_a", JAN5 + 1)
    s.close()  # a cleanly closed WAL database: no -wal or -shm left beside it
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    with decision_snapshot(path) as snap:
        assert [r[0] for r in snap.rows(JAN5, JAN6)] == ["req_a"]
        for write in ("DELETE FROM decisions", "INSERT INTO decisions VALUES ('req_x', 1.0, '{}')", "CREATE TABLE t (x)"):
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                snap._conn.execute(write)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before  # the database file itself is untouched
    missing = tmp_path / "nowhere" / "absent.db"
    with pytest.raises(sqlite3.OperationalError):
        with decision_snapshot(missing):
            pass
    assert not missing.exists() and not missing.parent.exists()
    # A database that cannot be opened read-only is a clean export error, not a traceback.
    bad = tmp_path / "not-a-db.db"
    bad.write_bytes(b"this is not sqlite" * 10)
    with pytest.raises(ax.AuditExportError, match="cannot read the state database"):
        export(bad, "2026-01-05", "2026-01-06")


# --------------------------------------------------------------------------- #
# Projection
# --------------------------------------------------------------------------- #
def test_audit_export_projection_is_exactly_the_allow_list(db, monkeypatch):
    path, s = db
    put(s, monkeypatch, "req_x", JAN5 + 1, future_key={"secret": CANARY}, reasons=[f"quoted {CANARY}"], outcome_detail=CANARY,
        classifier={"note": CANARY}, compat={"session_id": CANARY}, response={"tool_names": [CANARY]},
        requirements={"primary_task": "code", "outstanding_tool_call_ids": [CANARY], "signals": {"x": CANARY}})
    for fmt in ("json", "csv"):
        data, m = export(path, "2026-01-05", "2026-01-06", fmt)
        assert CANARY.encode() not in data and CANARY.encode() not in ax.canonical(m)
    rec = jsonl(export(path, "2026-01-05", "2026-01-06")[0])[0]["record"]
    # Canonical JSON sorts keys (section 4); the projection's own order is the section 3 order, used by the CSV.
    assert set(rec) == set(ax.FIELD_NAMES) and len(rec) == 32
    assert list(ax.project({}, JAN5)) == list(ax.FIELD_NAMES) and ax.CSV_COLUMNS == ("seq", "hash", *ax.FIELD_NAMES)
    assert rec["primary_task"] == "code"
    assert "" not in [v for v in rec.values()]


def test_audit_export_requested_model_and_sentences_are_sanitised(db, monkeypatch):
    path, s = db
    secretish = "sk-" + "A" * 24
    put(s, monkeypatch, "req_m", JAN5 + 1, requested_model=f"model-{CANARY}", alias=None, chosen=None, outcome="no_eligible",
        exclusions={"ollama/small:1b": [f"model '{CANARY}x' ok", "see https://user:pw@example.com/p?token=abc"]},
        remedies=[f"model 'model-{CANARY}' is neither an alias nor a known deployment", f"key {secretish}", "z" * 400],
        failover_note=f"pinned for model-{CANARY}")
    put(s, monkeypatch, "req_k", JAN5 + 2, requested_model="ollama/small:1b", candidates=[{"deployment": "ollama/small:1b"}])
    data, _ = export(path, "2026-01-05", "2026-01-06")
    rec, known = (x["record"] for x in jsonl(data))
    assert rec["requested_model"] == "unrecognised:sha256:" + hashlib.sha256(f"model-{CANARY}".encode()).hexdigest()
    assert known["requested_model"] == "ollama/small:1b"
    assert rec["remedies"][0] == "model '[requested_model]' is neither an alias nor a known deployment"
    assert secretish not in data.decode() and "[REDACTED]" in rec["remedies"][1]
    assert len(rec["remedies"][2]) == 300
    assert rec["failover_note"] == "pinned for [requested_model]"
    assert "pw@" not in data.decode() and "token=abc" not in data.decode()
    # Only the exact unrecognised model (as written or as quoted) is replaced; other text is left to the other steps.
    assert rec["blockers"]["ollama/small:1b"][0] == f"model '{CANARY}x' ok"


@pytest.mark.parametrize(
    ("reservation", "spend", "state"),
    [
        ({"state": "reconciled", "cost": 0.5, "reconciled_cost": 0.001234}, 1234, "reconciled"),
        ({"state": "stood", "cost": 0.25}, 250000, "stood"),
        ({"state": "reserved", "cost": 0.000007}, 7, "reserved"),
        ({"state": "released", "cost": 0.5}, None, "released"),
        ({"state": "reconciled", "cost": 0.5}, None, "reconciled"),  # matching amount missing: never falls back
        ({"state": "stood"}, None, "stood"),
        ({"state": "mystery", "cost": 0.5}, None, "mystery"),
        (None, None, None),
    ],
)
def test_audit_export_spend_by_reservation_state_from_stored_records(db, monkeypatch, reservation, spend, state):
    path, s = db
    cloud_entry = {"cloud/x": {"reservation": reservation}} if reservation else {}
    put(s, monkeypatch, "req_s", JAN5 + 1, chosen="cloud/x", cloud=cloud_entry)
    rec = jsonl(export(path, "2026-01-05", "2026-01-06")[0])[0]["record"]
    assert (rec["spend_micros"], rec["spend_state"]) == (spend, state)


def test_audit_export_historical_caller_status_is_never_back_filled(db, monkeypatch):
    path, s = db
    put(s, monkeypatch, "req_keyed_old", JAN5 + 1)
    put(s, monkeypatch, "req_loopback", JAN5 + 2, caller="loopback-trusted")
    put(s, monkeypatch, "req_bad", JAN5 + 3, caller_hash="not-a-hash")
    put(s, monkeypatch, "req_new", JAN5 + 4, caller_hash="ab" * 32)
    recs = [x["record"] for x in jsonl(export(path, "2026-01-05", "2026-01-06")[0])]
    assert [(r["caller_hash"], r["caller_hash_status"]) for r in recs] == [
        (None, "not_recorded"), (None, "loopback_trusted"), (None, "not_recorded"), ("ab" * 32, "recorded")]


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _cfg(tmp_path: Path) -> Config:
    return Config().model_copy(update={"config_path": str(tmp_path / "config.yaml")})


def test_audit_export_cli_writes_data_and_manifest_and_refuses_bad_usage(tmp_path, monkeypatch, capsys):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(cli, "_load", lambda args: cfg)
    s = Store(cfg.resolve(cfg.server.state_db))
    now = time.time()
    s.save_decision("req_cli", {"request_id": "req_cli", "created_at": now, "endpoint": "chat", "outcome": "ok"}, 7)
    s.close()
    start = datetime.fromtimestamp(now - 3600, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    end = datetime.fromtimestamp(now + 3600, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    for fmt in ("json", "csv"):
        out = tmp_path / f"audit.{fmt}"
        cli.main(["audit", "export", "--from", start, "--to", end, "--format", fmt, "--out", str(out)])
        m = json.loads((tmp_path / f"audit.{fmt}.manifest.json").read_bytes())
        raw = (tmp_path / f"audit.{fmt}.manifest.json").read_bytes()
        assert raw == ax.canonical(m) + b"\n"
        assert m["count"] == 1 and m["source"] == "store" and m["data_file"]["name"] == out.name
        assert m["data_file"]["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
    assert "wrote 1 record(s)" in capsys.readouterr().out
    # An existing file is not replaced without --force; --force replaces it.
    with pytest.raises(SystemExit, match="already exists"):
        cli.main(["audit", "export", "--from", start, "--to", end, "--out", str(tmp_path / "audit.json")])
    cli.main(["audit", "export", "--from", start, "--to", end, "--out", str(tmp_path / "audit.json"), "--force"])
    # to <= from, and an unparsable date, are usage errors and write nothing.
    for frm, to in ((end, start), (start, start), ("yesterday", end)):
        target = tmp_path / "never.json"
        with pytest.raises(SystemExit, match="audit export"):
            cli.main(["audit", "export", "--from", frm, "--to", to, "--out", str(target)])
        assert not target.exists() and not (tmp_path / "never.json.manifest.json").exists()
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith(".")) == []  # no temporary files left


# --------------------------------------------------------------------------- #
# Gateway: endpoint, CLI through it, capture, canaries, concurrency
# --------------------------------------------------------------------------- #
@pytest.fixture
def fake():
    f = FakeBackend(make_models())
    f.start()
    yield f
    f.stop()


@pytest.fixture
def gateway(fake):
    g = build_gateway(f"http://127.0.0.1:{fake.port}")
    yield g
    g.gw.stop()


def _window() -> tuple[str, str]:
    now = time.time()
    return ax.iso(now - 3600), ax.iso(now + 3600)


def test_audit_export_endpoint_requires_the_admin_key(gateway):
    g = gateway
    frm, to = _window()
    q = {"from": frm, "to": to}
    assert g.client.get("/admin/audit/export", params=q).status_code == 403  # inference key
    assert httpx.get(g.url + "/admin/audit/export", params=q).status_code == 403  # no key
    assert httpx.get(g.url + "/admin/audit/export", params=q, headers={"Authorization": "Bearer msa_wrong_" + "x" * 30}).status_code == 403
    assert g.admin.get("/admin/audit/export", params={"from": frm}).status_code == 400
    assert g.admin.get("/admin/audit/export", params={**q, "format": "xml"}).status_code == 400
    assert g.admin.get("/admin/audit/export", params={"from": to, "to": frm}).status_code == 400
    r = g.admin.get("/admin/audit/export", params=q)
    assert r.status_code == 200 and set(r.json()["manifest"]) == MANIFEST_KEYS and r.json()["manifest"]["source"] == "admin_endpoint"


def test_audit_export_endpoint_and_store_agree_and_cli_uses_the_endpoint(gateway, tmp_path, monkeypatch):
    g = gateway
    for _ in range(3):
        assert g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]}).status_code == 200
    frm, to = _window()
    db = g.router.store.path
    for fmt in ("json", "csv"):
        body = g.admin.get("/admin/audit/export", params={"from": frm, "to": to, "format": fmt}).json()
        direct, dm = export(db, frm, to, fmt)
        assert body["data"].encode() == direct and body["manifest"]["count"] == 3
        for k in ("genesis_hash", "first_hash", "last_hash", "range"):
            assert body["manifest"][k] == dm[k]
        assert body["manifest"]["data_file"] == {"name": ax.ENDPOINT_FILE_NAMES[fmt], "format": fmt, "sha256": hashlib.sha256(direct).hexdigest()}
    monkeypatch.setattr(cli, "_load", lambda args: g.gw.cfg)
    out = tmp_path / "via-gateway.csv"
    cli.main(["audit", "export", "--from", frm, "--to", to, "--format", "csv", "--via", "gateway", "--out", str(out)])
    m = json.loads((tmp_path / "via-gateway.csv.manifest.json").read_text())
    assert m["source"] == "admin_endpoint" and m["data_file"]["name"] == "via-gateway.csv"
    assert m["data_file"]["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest() and m["count"] == 3


@pytest.fixture
def continuation_gateway(fake):
    """The standard test gateway, with big:27b also declared to support reasoning continuation (operator
    provenance), so a request carrying ``reasoning_content`` is served rather than refused."""
    g = build_gateway(f"http://127.0.0.1:{fake.port}", deployments=(
        DeploymentOverride(backend="ollama", model="big:27b", tags=("code",), capabilities=Capabilities(json_schema="supported", parallel_tools="supported", continuation="supported")),
        DeploymentOverride(backend="ollama", model="small:1b", capabilities=Capabilities(json_schema="unsupported")),
    ))
    yield g
    g.gw.stop()


def test_audit_export_canaries_are_absent_from_every_output_byte(continuation_gateway, tmp_path, monkeypatch):
    g = continuation_gateway
    c = CANARY
    session_header = Config().affinity.session_headers[0]
    body = {
        "model": "ollama/big:27b",
        "user": f"USER-{c}",
        "session_id": f"SESSION-{c}",
        "tools": [{"type": "function", "function": {"name": f"tool_{c}", "description": f"DESC-{c}", "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}],
        "messages": [
            {"role": "system", "content": f"SYSTEM-{c}"},
            {"role": "user", "content": [{"type": "text", "text": f"IMAGE-TEXT-{c}"}, {"type": "image_url", "image_url": {"url": PNG}}]},
            {"role": "assistant", "content": None, "reasoning_content": f"REASONING-{c}",
             "tool_calls": [{"id": f"call_{c}", "type": "function", "function": {"name": f"tool_{c}", "arguments": json.dumps({"q": f"ARGUMENT-{c}"})}}]},
            {"role": "tool", "tool_call_id": f"call_{c}", "content": f"RESULT-{c}"},
            {"role": "user", "content": f"PROMPT-{c}"},
        ],
    }
    r1 = g.client.post("/v1/chat/completions", json=body, headers={session_header: f"HEADER-{c}"})
    assert r1.status_code == 200, r1.text
    r2 = g.client.post("/v1/chat/completions", json={"model": f"model-{c}", "messages": [{"role": "user", "content": f"PROMPT-{c}"}]})
    assert r2.status_code in (400, 404, 422), r2.text
    assert g.router.store.get_decision(r1.headers["x-modelsaar-request-id"]) is not None
    # An unknown model is refused before any record is written, so through the gateway its canary cannot reach the
    # store. To prove the export (not the gateway) keeps it out, a record holding the canary in the model field and
    # in every client-text-bearing field the projection excludes or sanitises is written to the same store.
    rid2 = r2.headers.get("x-modelsaar-request-id")
    assert rid2 is None or g.router.store.get_decision(rid2) is None
    g.router.store.save_decision("req_canary_fixture", {
        "request_id": "req_canary_fixture", "created_at": time.time(), "endpoint": "chat", "requested_model": f"model-{c}",
        "outcome": "unknown_model", "reasons": [f"model 'model-{c}' is neither an alias nor a known deployment"],
        "remedies": [f"model 'model-{c}' is unknown"], "failover_note": f"for model-{c}", "outcome_detail": f"upstream said {c}",
        "failover": [{"deployment": "ollama/small:1b", "error": f"err {c}", "retryable": True}],
        "exclusions": {"ollama/small:1b": [f"model 'model-{c}' excluded"]}, "classifier": {"note": c},
        "compat": {"session_id": f"SESSION-{c}"}, "affinity": {"session_source": f"header:{c}"},
        "requirements": {"primary_task": "conversation", "outstanding_tool_call_ids": [f"call_{c}"]},
        "response": {"tool_names": [f"tool_{c}"]}, "translation_notes": [c], "unknown_future_key": c,
    }, 7)
    assert c in json.dumps(g.router.store.get_decision("req_canary_fixture"))
    frm, to = _window()
    monkeypatch.setattr(cli, "_load", lambda args: g.gw.cfg)
    outputs: list[bytes] = []
    for fmt in ("json", "csv"):
        for via in ("store", "gateway"):
            out = tmp_path / f"{via}.{fmt}"
            cli.main(["audit", "export", "--from", frm, "--to", to, "--format", fmt, "--via", via, "--out", str(out)])
            outputs += [out.read_bytes(), (tmp_path / f"{via}.{fmt}.manifest.json").read_bytes()]
        outputs.append(g.admin.get("/admin/audit/export", params={"from": frm, "to": to, "format": fmt}).content)
    recs = [x["record"] for x in jsonl((tmp_path / "store.json").read_bytes())]
    assert len(recs) == 2 and recs[1]["request_id"] == "req_canary_fixture"
    assert recs[1]["requested_model"].startswith("unrecognised:sha256:") and recs[1]["remedies"] == ["model '[requested_model]' is unknown"]
    for blob in outputs:
        assert c.encode() not in blob and c.lower().encode() not in blob


def test_audit_export_caller_hash_is_captured_for_keyed_requests_only(gateway):
    g = gateway
    r = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]})
    rec = g.router.store.get_decision(r.headers["x-modelsaar-request-id"])
    digest = hashlib.sha256(g.api_key.encode()).hexdigest()
    assert rec["caller_hash"] == audit_caller_hash(digest)
    assert rec["caller_hash"] == hashlib.sha256(b"modelsaar.audit.caller.v1\x00" + digest.encode()).hexdigest()
    raw = json.dumps(rec)
    for forbidden in (g.api_key, digest, digest[:12]):
        assert forbidden not in raw
    assert "caller" not in rec  # the loopback marker stays absent for keyed requests
    frm, to = _window()
    exp = jsonl(export(g.router.store.path, frm, to)[0])[0]["record"]
    assert (exp["caller_hash"], exp["caller_hash_status"]) == (rec["caller_hash"], "recorded")
    # Operators see it wherever the stored record is shown, with the admin key only (docs/privacy.md).
    assert g.decision(rec["request_id"])["caller_hash"] == rec["caller_hash"]
    detail = g.admin.get(f"/admin/console/requests/{rec['request_id']}").json()
    assert detail["record"]["caller_hash"] == rec["caller_hash"]
    assert g.client.get(f"/admin/decisions/{rec['request_id']}").status_code == 403
    assert g.client.get(f"/admin/console/requests/{rec['request_id']}").status_code in (401, 403)
    # A Decision made outside any request has none.
    assert "caller_hash" not in Decision().as_dict()


@pytest.fixture
def no_container(monkeypatch):
    monkeypatch.setattr(config_mod, "container_signals", lambda: [])


def test_audit_export_two_overlapping_callers_never_exchange_hashes(no_container):
    """Three requests in flight at once on one gateway: key A, key B (the admin key, also accepted on inference
    routes) and a keyless loopback-trusted request. Each record carries only its own caller's pseudonym, and the
    loopback one none."""
    hold = threading.Event()
    models = [FakeModel("small:1b", ["completion", "tools"], 8192, parameter_size="1.0B", loaded=True, hold=hold),
              *[m for m in make_models() if m.name != "small:1b"]]
    fake = FakeBackend(models)
    fake.start()
    g = build_gateway(f"http://127.0.0.1:{fake.port}", security=SecurityConfig(trust_loopback=True),
                      resource_pools=(ResourcePool(id="pool", max_concurrent=4, max_queue=4, queue_timeout_s=10.0),))
    try:
        body = {"model": "ollama/small:1b", "messages": [{"role": "user", "content": "hi"}]}
        keyless = httpx.Client(base_url=g.url, timeout=30)
        clients = {"a": g.client, "b": g.admin, "loopback": keyless}
        with ThreadPoolExecutor(3) as pool:
            futures = {k: pool.submit(c.post, "/v1/chat/completions", json=body) for k, c in clients.items()}
            deadline = time.monotonic() + 15
            while fake.active < 3 and time.monotonic() < deadline:
                time.sleep(0.01)
            assert fake.active == 3, "all three requests must be in flight together"
            hold.set()
            resp = {k: f.result(timeout=30) for k, f in futures.items()}
        recs = {k: g.router.store.get_decision(r.headers["x-modelsaar-request-id"]) for k, r in resp.items()}
        assert all(r.status_code == 200 for r in resp.values())
        ha = audit_caller_hash(hashlib.sha256(g.api_key.encode()).hexdigest())
        hb = audit_caller_hash(hashlib.sha256(g.admin_key.encode()).hexdigest())
        assert ha != hb
        assert recs["a"]["caller_hash"] == ha and recs["b"]["caller_hash"] == hb
        assert "caller_hash" not in recs["loopback"] and recs["loopback"]["caller"] == "loopback-trusted"
        frm, to = _window()
        exp = {x["record"]["request_id"]: x["record"] for x in jsonl(export(g.router.store.path, frm, to)[0])}
        assert exp[recs["loopback"]["request_id"]]["caller_hash_status"] == "loopback_trusted"
        assert exp[recs["loopback"]["request_id"]]["caller_hash"] is None
        keyless.close()
    finally:
        hold.set()
        g.gw.stop()
        fake.stop()


class _TwoPartyBarrier:
    """``asyncio.Barrier(2)`` for one use; asyncio.Barrier exists only from Python 3.11 and the project supports 3.10."""

    def __init__(self) -> None:
        self.arrived = 0
        self.released = asyncio.Event()

    async def wait(self) -> None:
        self.arrived += 1
        if self.arrived >= 2:
            self.released.set()
        await asyncio.wait_for(self.released.wait(), timeout=10)


def test_audit_export_caller_scope_resets_in_finally_and_isolates_concurrent_requests():
    """The ASGI scope on its own: the binding is cleared at the start of every request and restored in ``finally``
    (after a normal response and after an exception), and two overlapping requests see only their own value."""
    barrier = _TwoPartyBarrier()

    async def ok(request: Request):
        bind_audit_caller(request.headers.get("x-digest") or None)
        await barrier.wait()  # both requests have bound their caller before either makes its decision
        return JSONResponse({"seen": Decision().caller_hash})

    async def boom(request: Request):
        bind_audit_caller("f" * 64)
        raise RuntimeError("after binding")

    async def leftover(request: Request):  # a request that binds nothing sees nothing
        return JSONResponse({"seen": current_audit_caller_hash()})

    app = Starlette(routes=[Route("/ok", ok), Route("/boom", boom), Route("/left", leftover)], middleware=[Middleware(AuditCallerScope)])

    async def go():
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            bind_audit_caller("0" * 64)  # whatever the surrounding context holds is restored, not replaced
            before = current_audit_caller_hash()
            ra, rb = await asyncio.gather(c.get("/ok", headers={"x-digest": "a" * 64}), c.get("/ok", headers={"x-digest": "b" * 64}))
            after_ok = current_audit_caller_hash()
            rboom = await c.get("/boom")
            after_boom = current_audit_caller_hash()
            rleft = await c.get("/left")
            return before, ra.json(), rb.json(), after_ok, rboom.status_code, after_boom, rleft.json()

    before, a, b, after_ok, boom_status, after_boom, left = asyncio.run(go())
    assert a == {"seen": audit_caller_hash("a" * 64)} and b == {"seen": audit_caller_hash("b" * 64)}
    assert after_ok == before == after_boom == audit_caller_hash("0" * 64)
    assert boom_status == 500 and left == {"seen": ""}


# --------------------------------------------------------------------------- #
# Spend from fixture cloud requests (local_first_burst on loopback fakes)
# --------------------------------------------------------------------------- #
def _spend_of(g, r) -> tuple[dict, dict]:
    rid = r.headers["x-modelsaar-request-id"]
    frm, to = _window()
    rec = next(x["record"] for x in jsonl(export(g.router.store.path, frm, to)[0]) if x["record"]["request_id"] == rid)
    return rec, g.router.store.get_decision(rid)


def test_audit_export_spend_reconciled_from_a_fixture_cloud_request(hosts, cloud):  # noqa: F811
    g = _gw(hosts, cloud)
    try:
        fix_clock(g)
        r = ask(g, tools=TOOLS)
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == CLOUD, r.text
        rec, stored = _spend_of(g, r)
        res = stored["cloud"][CLOUD]["reservation"]
        assert res["state"] == "reconciled"
        assert (rec["spend_micros"], rec["spend_state"]) == (round(res["reconciled_cost"] * 1_000_000), "reconciled")
        assert rec["spend_micros"] != round(res["cost"] * 1_000_000) and rec["escalated_to_cloud"] is True
    finally:
        g.gw.stop()


def test_audit_export_spend_stood_from_a_fixture_cloud_request(hosts, cloud):  # noqa: F811
    g = _gw(hosts, cloud, cloud_only=True)
    cloud.strip_usage = True
    try:
        fix_clock(g)
        r = ask(g, max_tokens=1000)
        assert r.status_code == 200, r.text
        rec, stored = _spend_of(g, r)
        res = stored["cloud"][CLOUD]["reservation"]
        assert res["state"] == "stood" and "reconciled_cost" not in res
        assert (rec["spend_micros"], rec["spend_state"]) == (round(res["cost"] * 1_000_000), "stood")
    finally:
        g.gw.stop()


def test_audit_export_spend_released_from_a_fixture_cloud_request(hosts, cloud, monkeypatch):  # noqa: F811
    monkeypatch.delenv("MODELSAAR_TEST_FIXTURE_CLOUD_KEY_UNSET")  # the dispatch fails closed: nothing is sent
    g = _gw(hosts, cloud, cloud_only=True)
    try:
        fix_clock(g)
        r = ask(g)
        assert r.status_code == 422 and cloud.chat_count == 0, r.text
        rec, stored = _spend_of(g, r)
        res = stored["cloud"][CLOUD]["reservation"]
        assert res["state"] == "released" and res["cost"] > 0  # an estimate exists and must not be exported
        assert (rec["spend_micros"], rec["spend_state"]) == (None, "released")
    finally:
        g.gw.stop()


def test_audit_export_spend_null_for_a_request_that_did_not_escalate(gateway):
    r = gateway.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]})
    frm, to = _window()
    rec = jsonl(export(gateway.router.store.path, frm, to)[0])[0]["record"]
    assert rec["request_id"] == r.headers["x-modelsaar-request-id"]
    assert (rec["spend_micros"], rec["spend_state"], rec["escalated_to_cloud"]) == (None, None, None)
