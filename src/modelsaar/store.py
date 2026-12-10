"""Lightweight local persistence (SQLite, stdlib only).

Stores probe evidence and measurements keyed by deployment fingerprint, and a
bounded decision log containing *metadata only* (never prompts).
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

# Evidence scheme. Bump when the fingerprint inputs or the evaluator/scorer semantics change so
# that rows written under the old scheme can no longer be trusted. Old rows are kept (for audit)
# but never loaded; `modelsaar doctor` reports them.
#   1: 0.1.0 (fingerprint without endpoint/identity; evaluator with lenient scorers)
#   2: hardening 2026-10-11 (endpoint + identity in fingerprint; strict scorers; conditions column)
EVIDENCE_SCHEME = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS probes (
  deployment_id TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  capability TEXT NOT NULL,
  value TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  checked_at REAL NOT NULL,
  scheme INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (deployment_id, fingerprint, capability)
);
CREATE TABLE IF NOT EXISTS measurements (
  deployment_id TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  task TEXT NOT NULL,
  quality REAL,
  samples INTEGER NOT NULL DEFAULT 0,
  p50_ms REAL, p95_ms REAL, ttft_ms REAL, load_ms REAL,
  source TEXT NOT NULL DEFAULT 'eval',
  measured_at REAL NOT NULL,
  scheme INTEGER NOT NULL DEFAULT 1,
  conditions TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY (deployment_id, fingerprint, task, source)
);
CREATE TABLE IF NOT EXISTS decisions (
  request_id TEXT PRIMARY KEY,
  created_at REAL NOT NULL,
  record TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS decisions_created ON decisions(created_at);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS burst_ledger (
  period TEXT PRIMARY KEY,
  settled_micros INTEGER NOT NULL DEFAULT 0,
  reserved_micros INTEGER NOT NULL DEFAULT 0,
  requests INTEGER NOT NULL DEFAULT 0,
  updated_at REAL NOT NULL
);
"""


class Store:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        self._migrate()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.chmod(str(self.path) + suffix, 0o600)
            except OSError:
                pass

    def _migrate(self) -> None:
        """Add columns introduced after 0.1.0 and record the evidence scheme. Rows that predate the
        current scheme keep scheme=<old> and are excluded from every load."""
        with self._lock:
            for table, col, ddl in (
                ("probes", "scheme", "ALTER TABLE probes ADD COLUMN scheme INTEGER NOT NULL DEFAULT 1"),
                ("measurements", "scheme", "ALTER TABLE measurements ADD COLUMN scheme INTEGER NOT NULL DEFAULT 1"),
                ("measurements", "conditions", "ALTER TABLE measurements ADD COLUMN conditions TEXT NOT NULL DEFAULT '{}'"),
            ):
                cols = {r[1] for r in self._conn.execute(f"PRAGMA table_info({table})").fetchall()}
                if col not in cols:
                    self._conn.execute(ddl)
            row = self._conn.execute("SELECT value FROM meta WHERE key='evidence_scheme'").fetchone()
            previous = int(row[0]) if row else 1
            if previous < EVIDENCE_SCHEME:
                self._conn.execute(
                    "INSERT OR REPLACE INTO meta VALUES ('evidence_scheme_migrated_at', ?)", (f"{time.time():.0f}:from {previous}",)
                )
            self._conn.execute("INSERT OR REPLACE INTO meta VALUES ('evidence_scheme', ?)", (str(EVIDENCE_SCHEME),))
            self._conn.commit()

    def invalidated_counts(self) -> dict[str, int]:
        """Rows written under an older evidence scheme (kept for audit, never loaded)."""
        with self._lock:
            p = self._conn.execute("SELECT COUNT(*) FROM probes WHERE scheme<>?", (EVIDENCE_SCHEME,)).fetchone()[0]
            m = self._conn.execute("SELECT COUNT(*) FROM measurements WHERE scheme<>?", (EVIDENCE_SCHEME,)).fetchone()[0]
        return {"probes": int(p), "measurements": int(m), "scheme": EVIDENCE_SCHEME}

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # probes ---------------------------------------------------------------
    def save_probe(self, deployment_id: str, fingerprint: str, capability: str, value: str, note: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO probes (deployment_id, fingerprint, capability, value, note, checked_at, scheme) "
                "VALUES (?,?,?,?,?,?,?)",
                (deployment_id, fingerprint, capability, value, note, time.time(), EVIDENCE_SCHEME),
            )
            self._conn.commit()

    def load_probes(self, deployment_id: str, fingerprint: str) -> dict[str, dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT capability, value, note, checked_at FROM probes WHERE deployment_id=? AND fingerprint=? AND scheme=?",
                (deployment_id, fingerprint, EVIDENCE_SCHEME),
            ).fetchall()
        return {r[0]: {"value": r[1], "note": r[2], "checked_at": r[3]} for r in rows}

    def stale_probe_fingerprints(self, deployment_id: str, current_fp: str) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT fingerprint FROM probes WHERE deployment_id=? AND fingerprint<>? AND scheme=?",
                (deployment_id, current_fp, EVIDENCE_SCHEME),
            ).fetchall()
        return [r[0] for r in rows]

    # measurements ---------------------------------------------------------
    def save_measurement(self, deployment_id: str, fingerprint: str, m: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO measurements (deployment_id, fingerprint, task, quality, samples, p50_ms, p95_ms, "
                "ttft_ms, load_ms, source, measured_at, scheme, conditions) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    deployment_id,
                    fingerprint,
                    m["task"],
                    m.get("quality"),
                    int(m.get("samples", 0)),
                    m.get("p50_ms"),
                    m.get("p95_ms"),
                    m.get("ttft_ms"),
                    m.get("load_ms"),
                    m.get("source", "eval"),
                    m.get("measured_at") or time.time(),
                    EVIDENCE_SCHEME,
                    json.dumps(m.get("conditions") or {}, sort_keys=True, separators=(",", ":")),
                ),
            )
            self._conn.commit()

    def load_measurements(self, deployment_id: str, fingerprint: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT task, quality, samples, p50_ms, p95_ms, ttft_ms, load_ms, source, measured_at, conditions "
                "FROM measurements WHERE deployment_id=? AND fingerprint=? AND scheme=?",
                (deployment_id, fingerprint, EVIDENCE_SCHEME),
            ).fetchall()
        keys = ["task", "quality", "samples", "p50_ms", "p95_ms", "ttft_ms", "load_ms", "source", "measured_at", "conditions"]
        out = []
        for r in rows:
            d = dict(zip(keys, r, strict=True))
            try:
                d["conditions"] = json.loads(d["conditions"] or "{}")
            except ValueError:
                d["conditions"] = {}
            out.append(d)
        return out

    def count_other_fingerprints(self, deployment_id: str, fingerprint: str, task: str, source: str) -> int:
        """How many fingerprints other than ``fingerprint`` have a ``task`` measurement from ``source`` for
        this deployment id: evidence that exists but belongs to a model or configuration that was replaced."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(DISTINCT fingerprint) FROM measurements WHERE deployment_id=? AND fingerprint<>? AND task=? AND source=? AND scheme=?",
                (deployment_id, fingerprint, task, source, EVIDENCE_SCHEME),
            ).fetchone()
        return int(row[0])

    def delete_measurements(self, deployment_id: str, task: str, source: str) -> int:
        """Remove every ``task`` measurement from ``source`` for a deployment id, whatever its fingerprint."""
        with self._lock:
            cur = self._conn.execute("DELETE FROM measurements WHERE deployment_id=? AND task=? AND source=?", (deployment_id, task, source))
            self._conn.commit()
        return int(cur.rowcount)

    # decisions ------------------------------------------------------------
    def save_decision(self, request_id: str, record: dict[str, Any], retention_days: int = 7) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO decisions VALUES (?,?,?)",
                (request_id, time.time(), json.dumps(record, separators=(",", ":"))),
            )
            cutoff = time.time() - retention_days * 86400
            self._conn.execute("DELETE FROM decisions WHERE created_at < ?", (cutoff,))
            self._conn.commit()

    def get_decision(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT record FROM decisions WHERE request_id=?", (request_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def recent_decisions(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT record FROM decisions ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def scan_decisions(self, before: float | None = None, after: float | None = None, limit: int = 1000) -> list[tuple[str, float, str]]:
        """Newest-first ``(request_id, created_at, record_json)`` rows in a time range, at most ``limit``.
        The record stays a string: callers parse only what they need to look at."""
        q, args = "SELECT request_id, created_at, record FROM decisions WHERE 1=1", []
        if before is not None:
            q, args = q + " AND created_at < ?", [*args, before]
        if after is not None:
            q, args = q + " AND created_at >= ?", [*args, after]
        with self._lock:
            rows = self._conn.execute(q + " ORDER BY created_at DESC LIMIT ?", (*args, int(limit))).fetchall()
        return [(r[0], float(r[1]), r[2]) for r in rows]

    def decision_feed(self, after: tuple[float, str] | None, limit: int) -> tuple[list[tuple[str, float, str]], bool]:
        """Rows for the decision feed (WO 5.7), newest first, in ``(created_at, request_id)`` order.

        Without ``after``: the newest ``limit`` rows, and ``False``. With ``after`` (a position in that order): the
        ``limit`` rows that follow it, returned newest first, and whether more rows follow those (a keyset page, so
        a page never skips or repeats a row)."""
        cols = "SELECT request_id, created_at, record FROM decisions"
        with self._lock:
            if after is None:
                rows = self._conn.execute(cols + " ORDER BY created_at DESC, request_id DESC LIMIT ?", (int(limit),)).fetchall()
                more = False
            else:
                rows = self._conn.execute(
                    cols + " WHERE created_at > ? OR (created_at = ? AND request_id > ?)"
                    " ORDER BY created_at ASC, request_id ASC LIMIT ?",
                    (after[0], after[0], after[1], int(limit) + 1),
                ).fetchall()
                more = len(rows) > limit
                rows = list(reversed(rows[:limit]))
        return [(r[0], float(r[1]), r[2]) for r in rows], more

    def count_decisions(self, after: float | None = None) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM decisions" + (" WHERE created_at >= ?" if after is not None else ""), (() if after is None else (after,))).fetchone()
        return int(row[0])

    # burst ledger (local_first_burst, ADR-002 section 4) -------------------
    # One row per UTC period: "day:YYYY-MM-DD" and "month:YYYY-MM". Spend is in micro-units of the operator's
    # price-table currency (integers, so cap comparisons are exact). ``reserved_micros`` is cost held for cloud
    # dispatches not yet settled; ``settled_micros`` is reconciled cost, or a reservation that stood because
    # usage was missing. Only totals are kept: no request, prompt or caller text.
    _LEDGER_COLS = "settled_micros, reserved_micros, requests"

    def _ledger_rows(self, periods: tuple[str, ...]) -> dict[str, tuple[int, int, int]]:
        marks = ",".join("?" * len(periods))
        rows = self._conn.execute(f"SELECT period, {self._LEDGER_COLS} FROM burst_ledger WHERE period IN ({marks})", periods).fetchall()
        out = {p: (0, 0, 0) for p in periods}
        out.update({r[0]: (int(r[1]), int(r[2]), int(r[3])) for r in rows})
        return out

    def burst_ledger_read(self, periods: tuple[str, ...]) -> dict[str, tuple[int, int, int]]:
        """``period -> (settled_micros, reserved_micros, requests)``; a period with no row reads as zeros."""
        with self._lock:
            return self._ledger_rows(periods)

    def burst_ledger_reserve(self, day: str, month: str, micros: int, admit: Any) -> tuple[bool, dict[str, tuple[int, int, int]]]:
        """Atomically: read the day and month rows, ask ``admit(rows)`` whether ``micros`` and one request fit,
        and only then add them as reserved (the day row also counts the request). ``BEGIN IMMEDIATE`` takes the
        database write lock before the read, so concurrent reservations, in this process or another process
        on the same file, are serialised and cannot together exceed a cap. Returns (reserved, rows read)."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self._ledger_rows((day, month))
                ok = bool(admit(rows))
                if ok:
                    now = time.time()
                    for period, requests in ((day, 1), (month, 0)):
                        self._conn.execute(
                            "INSERT INTO burst_ledger (period, settled_micros, reserved_micros, requests, updated_at) VALUES (?,0,?,?,?) "
                            "ON CONFLICT(period) DO UPDATE SET reserved_micros=reserved_micros+excluded.reserved_micros, "
                            "requests=requests+excluded.requests, updated_at=excluded.updated_at",
                            (period, micros, requests, now),
                        )
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
        return ok, rows

    def burst_ledger_adjust(self, day: str, month: str, reserved_delta: int, settled_delta: int, requests_delta: int) -> None:
        """Move a reservation: reconcile it (reserved down, settled up) or release it (reserved and the request
        count down). Applied to the periods the reservation was made in, whatever the date is now; those rows
        exist because the reservation created them."""
        with self._lock:
            now = time.time()
            for period, requests in ((day, requests_delta), (month, 0)):
                self._conn.execute(
                    "UPDATE burst_ledger SET reserved_micros=MAX(0, reserved_micros+?), settled_micros=MAX(0, settled_micros+?), "
                    "requests=MAX(0, requests+?), updated_at=? WHERE period=?",
                    (reserved_delta, settled_delta, requests, now, period),
                )
            self._conn.commit()

    # meta -----------------------------------------------------------------
    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value))
            self._conn.commit()

    def get_meta(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None


# --------------------------------------------------------------------------- #
# Audit export reader (WO 5.2; docs/audit-export.md section 2)
# --------------------------------------------------------------------------- #
AUDIT_PAGE_SIZE = 500


class DecisionSnapshot:
    """One read transaction on its own connection: every page and the oldest-row query see the same snapshot of
    the ``decisions`` table (WAL isolation), so a gateway writing meanwhile neither blocks the export nor changes
    what it contains. Read-only: it never writes, prunes or migrates."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def rows(self, start: float, end: float, page_size: int = AUDIT_PAGE_SIZE) -> Iterator[tuple[str, float, str]]:
        """Every row with ``start <= created_at < end``, ordered by ``(created_at, request_id)``, fetched in pages
        of ``page_size`` with a keyset cursor on that order: complete, never truncated, memory bounded by a page."""
        base = "SELECT request_id, created_at, record FROM decisions WHERE created_at >= ? AND created_at < ?"
        order = " ORDER BY created_at ASC, request_id ASC LIMIT ?"
        cursor: tuple[float, str] | None = None
        while True:
            if cursor is None:
                page = self._conn.execute(base + order, (start, end, int(page_size))).fetchall()
            else:
                page = self._conn.execute(
                    base + " AND (created_at > ? OR (created_at = ? AND request_id > ?))" + order,
                    (start, end, cursor[0], cursor[0], cursor[1], int(page_size)),
                ).fetchall()
            for r in page:
                yield r[0], float(r[1]), r[2]
            if len(page) < page_size:
                return
            cursor = (float(page[-1][1]), page[-1][0])

    def oldest(self) -> float | None:
        row = self._conn.execute("SELECT MIN(created_at) FROM decisions").fetchone()
        return None if row is None or row[0] is None else float(row[0])


@contextlib.contextmanager
def decision_snapshot(path: Path | str) -> Iterator[DecisionSnapshot]:
    """Open an existing state database read-only (URI ``mode=ro``: a missing file is an error and is never created,
    and any write through this connection is refused) for one consistent read. SQLite may create the WAL sidecar
    files (``-wal``, ``-shm``) beside a database in WAL mode; the database file itself is not written. The
    transaction is rolled back and the connection closed however the caller exits."""
    conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, isolation_level=None, check_same_thread=False)
    try:
        conn.execute("BEGIN")
        yield DecisionSnapshot(conn)
    finally:
        try:
            conn.execute("ROLLBACK")
        finally:
            conn.close()
