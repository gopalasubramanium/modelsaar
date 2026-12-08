"""Hash-chained audit export of the decision log (WO 5.2; specification: docs/audit-export.md).

Reads only the ``decisions`` table, reduces every record to the ``projection.v1`` allow-list, chains the projected
records with SHA-256 and writes JSON Lines or CSV plus a manifest. It never writes a stored record as it is, never
reconstructs a missing record or field, and never changes retention (reads only).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import tempfile
import time
from collections.abc import Iterable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO

from . import __version__
from .admin_console import scrub_text
from .security import LOOPBACK_CALLER, redact
from .store import AUDIT_PAGE_SIZE, decision_snapshot

FORMAT = "modelsaar.audit.v1"
PROJECTION = "projection.v1"
GENESIS_DOMAIN = b"modelsaar.audit.genesis.v1"
TEXT_CAP = 300
MICRO = 1_000_000
SPEND_STATES = ("reconciled", "stood", "reserved", "released")
ENDPOINT_FILE_NAMES = {"json": "audit-export.jsonl", "csv": "audit-export.csv"}

# (field, type) in projection order (section 3). Types: string, int, bool, json.
FIELDS: tuple[tuple[str, str], ...] = (
    ("request_id", "string"),
    ("created_at", "string"),
    ("recorded_at", "string"),
    ("endpoint", "string"),
    ("caller_hash", "string"),
    ("caller_hash_status", "string"),
    ("requested_model", "string"),
    ("alias", "string"),
    ("explicit", "bool"),
    ("primary_task", "string"),
    ("chosen", "string"),
    ("outcome", "string"),
    ("stream", "bool"),
    ("failover_allowed", "bool"),
    ("failover_note", "string"),
    ("pin_reason", "string"),
    ("failover_attempts", "json"),
    ("blockers", "json"),
    ("remedies", "json"),
    ("locality_mode", "string"),
    ("escalated_to_cloud", "bool"),
    ("escalation_reason", "string"),
    ("redaction_mode", "string"),
    ("redaction_counts", "json"),
    ("spend_micros", "int"),
    ("spend_state", "string"),
    ("cap_exhausted", "string"),
    ("routing_ms", "int"),
    ("admission_wait_ms", "int"),
    ("service_ms", "int"),
    ("first_byte_ms", "int"),
    ("config_hash", "string"),
)
FIELD_NAMES = tuple(f for f, _ in FIELDS)
CSV_COLUMNS = ("seq", "hash", *FIELD_NAMES)
_HEX64 = re.compile(r"[0-9a-f]{64}")


class AuditExportError(ValueError):
    """A usage error (bad range, bad format): nothing is written."""


# --------------------------------------------------------------------------- #
# Time
# --------------------------------------------------------------------------- #
def parse_instant(text: str) -> datetime:
    """A UTC instant from ISO 8601. A bare date is 00:00:00Z that day; a time with an offset is converted to UTC;
    a time without an offset is read as UTC (section 2)."""
    t = str(text).strip()
    if not t:
        raise AuditExportError("a date or time is required")
    try:
        if len(t) == 10:
            d = date.fromisoformat(t)
            return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
        dt = datetime.fromisoformat(t[:-1] + "+00:00" if t[-1:] in ("Z", "z") else t)
    except ValueError as e:
        raise AuditExportError(f"not an ISO 8601 date or time: {t[:40]!r}") from e
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def iso(value: datetime | float) -> str:
    """UTC ISO 8601 with microseconds and ``Z``."""
    dt = value if isinstance(value, datetime) else datetime.fromtimestamp(value, timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_range(start: str, end: str) -> tuple[datetime, datetime]:
    a, b = parse_instant(start), parse_instant(end)
    if b <= a:
        raise AuditExportError("--to must be later than --from (the range is from <= recorded_at < to)")
    return a, b


# --------------------------------------------------------------------------- #
# Canonical JSON and the chain
# --------------------------------------------------------------------------- #
def canonical(x: Any) -> bytes:
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def genesis_hash(start: datetime, end: datetime) -> str:
    params = {"format": FORMAT, "from": iso(start), "projection": PROJECTION, "to": iso(end)}
    return hashlib.sha256(GENESIS_DOMAIN + b"\x00" + canonical(params)).hexdigest()


# --------------------------------------------------------------------------- #
# Projection (section 3)
# --------------------------------------------------------------------------- #
def _str(v: Any) -> str | None:
    return v if isinstance(v, str) and v else None


def _bool(v: Any) -> bool | None:
    return v if isinstance(v, bool) else None


def _num(v: Any) -> float | int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v if math.isfinite(v) else None


def _ms(v: Any) -> int | None:
    n = _num(v)
    return None if n is None else int(round(n))


def _iso_or_none(v: Any) -> str | None:
    n = _num(v)
    if n is None:
        return None
    try:
        return iso(float(n))
    except (OverflowError, OSError, ValueError):
        return None


def _recognised_names(rec: dict[str, Any]) -> set[str]:
    names = {"auto"}
    for k in ("alias", "chosen"):
        if isinstance(rec.get(k), str):
            names.add(rec[k])
    if isinstance(rec.get("exclusions"), dict):
        names.update(k for k in rec["exclusions"] if isinstance(k, str))
    for c in rec.get("candidates") or []:
        if isinstance(c, dict) and isinstance(c.get("deployment"), str):
            names.add(c["deployment"])
    return names


def _sanitiser(raw_model: str | None):  # type: ignore[no-untyped-def]
    """Section 3.3: the unrecognised requested_model (as written and as quoted by ``repr``) is replaced first,
    then URL scrubbing, key redaction and the 300-character cut."""
    needles: list[str] = []
    if raw_model:
        needles = sorted({raw_model, repr(raw_model)[1:-1]}, key=len, reverse=True)

    def clean(v: Any) -> str | None:
        if not isinstance(v, str) or not v:
            return None
        for n in needles:
            if n:
                v = v.replace(n, "[requested_model]")
        v = redact(scrub_text(v, limit=len(v) * 4 + 64))[:TEXT_CAP]
        return v or None

    return clean


def _spend(rec: dict[str, Any]) -> tuple[int | None, str | None]:
    chosen, cloud = rec.get("chosen"), rec.get("cloud")
    if not isinstance(chosen, str) or not isinstance(cloud, dict):
        return None, None
    entry = cloud.get(chosen)
    res = entry.get("reservation") if isinstance(entry, dict) else None
    if not isinstance(res, dict) or not res:
        return None, None
    state = _str(res.get("state"))
    amount = {"reconciled": "reconciled_cost", "stood": "cost", "reserved": "cost"}.get(state or "")
    n = _num(res.get(amount)) if amount else None
    return (None if n is None else int(round(n * MICRO))), state


def project(rec: dict[str, Any], recorded_at: float) -> dict[str, Any]:
    """The ``projection.v1`` record: exactly the 32 fields of section 3, in order, never an empty string."""
    rec = rec if isinstance(rec, dict) else {}
    raw_model = rec.get("requested_model") if isinstance(rec.get("requested_model"), str) else None
    recognised = raw_model is not None and raw_model in _recognised_names(rec)
    if not raw_model:
        model = None
    elif recognised:
        model = raw_model
    else:
        model = "unrecognised:sha256:" + hashlib.sha256(raw_model.encode("utf-8")).hexdigest()
    clean = _sanitiser(None if recognised else raw_model)

    ch = rec.get("caller_hash")
    if isinstance(ch, str) and _HEX64.fullmatch(ch):
        caller_hash, status = ch, "recorded"
    else:
        caller_hash, status = None, ("loopback_trusted" if rec.get("caller") == LOOPBACK_CALLER else "not_recorded")

    attempts = None
    if isinstance(rec.get("failover"), list):
        attempts = [{"deployment": _str(f.get("deployment")), "retryable": _bool(f.get("retryable"))} for f in rec["failover"] if isinstance(f, dict)]
    blockers = None
    if isinstance(rec.get("exclusions"), dict):
        blockers = {str(k): [clean(r) for r in v] if isinstance(v, list) else None for k, v in rec["exclusions"].items()}
    remedies = [clean(r) for r in rec["remedies"]] if isinstance(rec.get("remedies"), list) else None
    req = rec.get("requirements") if isinstance(rec.get("requirements"), dict) else {}
    timing = rec.get("timing") if isinstance(rec.get("timing"), dict) else {}
    redaction = rec.get("redaction") if isinstance(rec.get("redaction"), dict) else {}
    counts = redaction.get("counts")
    counts = {str(k): v for k, v in counts.items() if isinstance(v, int) and not isinstance(v, bool)} if isinstance(counts, dict) else None
    cap = rec.get("cap_exhausted") if isinstance(rec.get("cap_exhausted"), dict) else {}
    spend, spend_state = _spend(rec)

    out: dict[str, Any] = {
        "request_id": _str(rec.get("request_id")),
        "created_at": _iso_or_none(rec.get("created_at")),
        "recorded_at": _iso_or_none(recorded_at),
        "endpoint": _str(rec.get("endpoint")),
        "caller_hash": caller_hash,
        "caller_hash_status": status,
        "requested_model": model,
        "alias": _str(rec.get("alias")),
        "explicit": _bool(rec.get("explicit")),
        "primary_task": _str(req.get("primary_task")),
        "chosen": _str(rec.get("chosen")),
        "outcome": _str(rec.get("outcome")),
        "stream": _bool(rec.get("stream")),
        "failover_allowed": _bool(rec.get("failover_allowed")),
        "failover_note": clean(rec.get("failover_note")),
        "pin_reason": _str(rec.get("pin_reason")),
        "failover_attempts": attempts,
        "blockers": blockers,
        "remedies": remedies,
        "locality_mode": _str(rec.get("locality_mode")),
        "escalated_to_cloud": _bool(rec.get("escalated_to_cloud")),
        "escalation_reason": _str(rec.get("escalation_reason")),
        "redaction_mode": _str(redaction.get("mode")),
        "redaction_counts": counts,
        "spend_micros": spend,
        "spend_state": spend_state,
        "cap_exhausted": _str(cap.get("name")),
        "routing_ms": _ms(rec.get("overhead_ms")),
        "admission_wait_ms": _ms(timing.get("admission_wait_ms")),
        "service_ms": _ms(timing.get("service_ms")),
        "first_byte_ms": _ms(timing.get("ttft_ms")),
        "config_hash": _str(rec.get("config_hash")),
    }
    if tuple(out) != FIELD_NAMES:  # pragma: no cover - a programming error, never data-dependent
        raise RuntimeError("projection.v1 field order drifted")
    return out


# --------------------------------------------------------------------------- #
# Rendering (section 6), one record at a time
# --------------------------------------------------------------------------- #
def _cell(value: Any, kind: str) -> str:
    if value is None:
        return ""
    if kind == "bool":
        return "true" if value else "false"
    if kind == "json":
        return canonical(value).decode("utf-8")
    return str(value)


def _csv_line(cells: list[str]) -> bytes:
    buf = io.StringIO(newline="")
    csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL).writerow(cells)
    return buf.getvalue().encode("utf-8")


def _line(fmt: str, seq: int, h: str, rec: dict[str, Any]) -> bytes:
    if fmt == "json":
        return canonical({"hash": h, "record": rec, "seq": seq}) + b"\n"
    return _csv_line([str(seq), h, *(_cell(rec[f], kind) for f, kind in FIELDS)])


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #
def stream_export(
    rows: Iterable[tuple[str, float, str]],
    start: datetime,
    end: datetime,
    fmt: str,
    sink: BinaryIO,
    *,
    source: str,
    retention_days: int,
    oldest_retained_at: float | None,
    data_file_name: str,
    notes: list[str] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Project, chain and write ``rows`` (selected and ordered as in section 2) to ``sink`` one record at a time,
    and return the manifest. Memory is bounded by one record, whatever the size of the range."""
    if fmt not in ENDPOINT_FILE_NAMES:
        raise AuditExportError("--format must be json or csv")
    lo, hi = start.timestamp(), end.timestamp()
    digest = hashlib.sha256()

    def put(b: bytes) -> None:
        digest.update(b)
        sink.write(b)

    if fmt == "csv":
        put(_csv_line(list(CSV_COLUMNS)))
    genesis = genesis_hash(start, end)
    prev, count, first = bytes.fromhex(genesis), 0, None
    for _rid, recorded_at, raw in rows:
        if not (lo <= recorded_at < hi):  # the store selects this range; a row outside it is never exported
            continue
        try:
            rec = json.loads(raw)
        except (TypeError, ValueError):
            rec = {}
        proj = project(rec, recorded_at)
        prev = hashlib.sha256(prev + canonical(proj)).digest()
        count += 1
        first = first or prev.hex()
        put(_line(fmt, count, prev.hex(), proj))
    generated = time.time() if now is None else now
    window_start = generated - retention_days * 86400
    before = lo < window_start
    warnings = list(notes or [])
    if before:
        warnings.append(
            f"The range starts at {iso(start)}, before the retained window that starts at {iso(window_start)} "
            f"(observability.retention_days = {retention_days}): records before {iso(window_start)} may have been deleted "
            "by retention, and this export holds only what the store still retains."
        )
    return {
        "format": FORMAT,
        "projection": PROJECTION,
        "tool": {"name": "modelsaar", "version": __version__},
        "generated_at": iso(generated),
        "source": source,
        "range": {"from": iso(start), "to": iso(end), "basis": "recorded_at", "start": "inclusive", "end": "exclusive", "timezone": "UTC"},
        "count": count,
        "genesis_hash": genesis,
        "first_hash": first,
        "last_hash": prev.hex() if count else None,
        "retention_days": retention_days,
        "retained_window_start": iso(window_start),
        "oldest_retained_at": None if oldest_retained_at is None else iso(oldest_retained_at),
        "range_starts_before_retained_window": before,
        "warnings": warnings,
        "data_file": {"name": data_file_name, "format": fmt, "sha256": digest.hexdigest()},
    }


def export_db(db: Path | None, start: datetime, end: datetime, fmt: str, sink: BinaryIO, *, source: str, retention_days: int,
              data_file_name: str, notes: list[str] | None = None, now: float | None = None,
              page_size: int = AUDIT_PAGE_SIZE) -> dict[str, Any]:
    """Export from the state database at ``db`` in one read snapshot (keyset pages). ``db`` None or missing: an
    empty export, with ``notes`` saying why; no database is ever created."""
    kw: dict[str, Any] = {"source": source, "retention_days": retention_days, "data_file_name": data_file_name, "notes": notes, "now": now}
    if db is None or not Path(db).exists():
        return stream_export([], start, end, fmt, sink, oldest_retained_at=None, **kw)
    try:
        with decision_snapshot(db) as snap:
            oldest = snap.oldest()
            return stream_export(snap.rows(start.timestamp(), end.timestamp(), page_size), start, end, fmt, sink, oldest_retained_at=oldest, **kw)
    except sqlite3.Error as e:
        raise AuditExportError(f"cannot read the state database read-only: {e}") from e


def store_notes(cfg: Any, db_exists: bool) -> list[str]:
    """Plain sentences for the manifest when the configuration means nothing is (or was) retained."""
    notes = []
    if not db_exists:
        notes.append("No state database exists, so no decisions are retained and the export is empty.")
    if not cfg.observability.decision_log:
        notes.append(
            "observability.decision_log is off: no new decision rows are being recorded. Rows already retained are still "
            "exported until retention prunes them (pruning runs only when a decision is written)."
        )
    return notes


def manifest_path(out: Path) -> Path:
    return out.with_name(out.name + ".manifest.json")


def _refuse_existing(out: Path, force: bool) -> None:
    if not force:
        for p in (out, manifest_path(out)):
            if p.exists():
                raise AuditExportError(f"{p} already exists; pass --force to replace it")


def _atomic(p: Path, write: Any) -> Any:
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix="." + p.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            result = write(f)
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return result


def write_manifest(out: Path, manifest: dict[str, Any]) -> Path:
    mpath = manifest_path(out)
    _atomic(mpath, lambda f: f.write(canonical(manifest) + b"\n"))
    return mpath


def export_db_to_files(db: Path | None, start: datetime, end: datetime, fmt: str, out: Path, *, force: bool = False,
                       **kw: Any) -> tuple[dict[str, Any], Path]:
    """The CLI's direct path: stream the data file to disk (atomically), then write the manifest beside it."""
    _refuse_existing(out, force)
    manifest = _atomic(out, lambda f: export_db(db, start, end, fmt, f, data_file_name=out.name, **kw))
    return manifest, write_manifest(out, manifest)


def write_files(out: Path, data: bytes, manifest: dict[str, Any], *, force: bool = False) -> Path:
    """The gateway path: write received data bytes, then the manifest, each atomically."""
    _refuse_existing(out, force)
    _atomic(out, lambda f: f.write(data))
    return write_manifest(out, manifest)
