"""`modelsaar audit verify PATH` (WO 5.3; specification: docs/audit-export.md sections 4 to 6).

Recomputes the hash chain of an export from its records and checks it, the ``seq`` envelope and the data file
against the manifest ``PATH.manifest.json``. The first failure is reported with its kind and, for a record, its
1-based position in chain order. There are no signatures or keys: an intact result proves the files agree with each
other, not who produced them (section 5).

Streams the data file one record at a time. Besides that pass it reads the file once for its SHA-256 and once for
the ``seq`` column alone (one integer per record), which lets a seq fault be named precisely: a gap versus a
reordering.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .audit_export import (
    CSV_COLUMNS,
    FIELD_NAMES,
    FIELDS,
    FORMAT,
    PROJECTION,
    AuditExportError,
    canonical,
    genesis_hash,
    manifest_path,
    parse_instant,
)

MANIFEST_KEYS = frozenset({
    "format", "projection", "tool", "generated_at", "source", "range", "count", "genesis_hash", "first_hash",
    "last_hash", "retention_days", "retained_window_start", "oldest_retained_at", "range_starts_before_retained_window",
    "warnings", "data_file",
})
RANGE_CONSTANTS = {"basis": "recorded_at", "start": "inclusive", "end": "exclusive", "timezone": "UTC"}
_HEX64 = re.compile(r"[0-9a-f]{64}")
_CSV_INT = re.compile(r"-?(0|[1-9][0-9]*)")
_ISO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z")
# Bytes that are not UTF-8, as Python's "surrogateescape" decoder represents them (U+DC80 to U+DCFF).
_UNDECODABLE = re.compile("[\udc80-\udcff]")

# Failure kinds. Record-level kinds carry the position of the first bad record.
KINDS = (
    "manifest_missing", "manifest_invalid", "manifest_mismatch", "data_missing", "format_error", "record_invalid",
    "out_of_range", "seq_invalid_type", "seq_wrong_start", "seq_gap", "seq_duplicate", "seq_out_of_order",
    "seq_end_mismatch", "hash_mismatch", "truncated", "extra_records",
)


@dataclass
class VerifyResult:
    ok: bool
    count: int = 0
    kind: str | None = None
    index: int | None = None  # 1-based record position in chain order; None for a file- or manifest-level failure
    detail: str = ""
    last_hash: str | None = None
    format: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "count": self.count, "kind": self.kind, "index": self.index, "detail": self.detail,
                "last_hash": self.last_hash, "format": self.format}

    def line(self) -> str:
        if self.ok:
            return f"intact: {self.count} record(s), {self.format}, last hash {self.last_hash}"
        where = f" at record {self.index}" if self.index is not None else ""
        return f"FAILED: {self.kind}{where}: {self.detail}"


class _Fail(Exception):
    def __init__(self, kind: str, detail: str, index: int | None = None) -> None:
        super().__init__(detail)
        self.kind, self.detail, self.index = kind, detail, index


# --------------------------------------------------------------------------- #
# Manifest
# --------------------------------------------------------------------------- #
def _iso_ok(v: Any) -> bool:
    return isinstance(v, str) and bool(_ISO.fullmatch(v))


def _hex_or_none(v: Any) -> bool:
    return v is None or (isinstance(v, str) and bool(_HEX64.fullmatch(v)))


def _int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _load_manifest(mpath: Path) -> dict[str, Any]:
    try:
        raw = mpath.read_bytes()
    except FileNotFoundError as e:
        raise _Fail("manifest_missing", f"no manifest at {mpath.name}") from e
    try:
        m = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise _Fail("manifest_invalid", f"the manifest is not JSON ({type(e).__name__})") from e
    if not isinstance(m, dict):
        raise _Fail("manifest_invalid", "the manifest is not a JSON object")
    if set(m) != MANIFEST_KEYS:
        missing, extra = sorted(MANIFEST_KEYS - set(m)), sorted(set(m) - MANIFEST_KEYS)
        raise _Fail("manifest_invalid", f"manifest keys differ from the specification (missing {missing}, unexpected {extra})")
    try:
        canon = canonical(m) + b"\n"
    except ValueError as e:
        raise _Fail("manifest_invalid", "the manifest holds a value canonical JSON cannot represent") from e
    if raw != canon:
        raise _Fail("manifest_invalid", "the manifest is not in canonical form (section 4), one line ending in LF")
    checks: list[tuple[bool, str]] = [
        (m["format"] == FORMAT, f"format is not {FORMAT}"),
        (m["projection"] == PROJECTION, f"projection is not {PROJECTION}"),
        (isinstance(m["tool"], dict) and set(m["tool"]) == {"name", "version"} and m["tool"].get("name") == "modelsaar", "tool is not {name: modelsaar, version}"),
        (_iso_ok(m["generated_at"]), "generated_at is not a UTC ISO 8601 time with microseconds"),
        (m["source"] in ("store", "admin_endpoint"), "source is not store or admin_endpoint"),
        (_int(m["count"]) and m["count"] >= 0, "count is not a non-negative integer"),
        (_hex_or_none(m["genesis_hash"]) and m["genesis_hash"] is not None, "genesis_hash is not 64 hex"),
        (_hex_or_none(m["first_hash"]) and _hex_or_none(m["last_hash"]), "first_hash or last_hash is not 64 hex or null"),
        (_int(m["retention_days"]), "retention_days is not an integer"),
        (_iso_ok(m["retained_window_start"]), "retained_window_start is not a UTC ISO 8601 time"),
        (m["oldest_retained_at"] is None or _iso_ok(m["oldest_retained_at"]), "oldest_retained_at is not a time or null"),
        (isinstance(m["range_starts_before_retained_window"], bool), "range_starts_before_retained_window is not a boolean"),
        (isinstance(m["warnings"], list) and all(isinstance(w, str) for w in m["warnings"]), "warnings is not a list of sentences"),
        (isinstance(m["data_file"], dict) and set(m["data_file"]) == {"name", "format", "sha256"}, "data_file is not {name, format, sha256}"),
        (isinstance(m["range"], dict) and set(m["range"]) == {"from", "to", *RANGE_CONSTANTS}, "range keys differ from the specification"),
    ]
    for good, why in checks:
        if not good:
            raise _Fail("manifest_invalid", why)
    df, rng = m["data_file"], m["range"]
    if df["format"] not in ("json", "csv") or not isinstance(df["name"], str) or not _hex_or_none(df["sha256"]) or df["sha256"] is None:
        raise _Fail("manifest_invalid", "data_file holds an unknown format, a bad name or a bad sha256")
    for k, v in RANGE_CONSTANTS.items():
        if rng[k] != v:
            raise _Fail("manifest_invalid", f"range.{k} is not {v!r}")
    if not (_iso_ok(rng["from"]) and _iso_ok(rng["to"])):
        raise _Fail("manifest_invalid", "range.from or range.to is not a UTC ISO 8601 time with microseconds")
    if parse_instant(rng["to"]) <= parse_instant(rng["from"]):
        raise _Fail("manifest_invalid", "range.to is not later than range.from")
    if (m["count"] == 0) != (m["first_hash"] is None) or (m["count"] == 0) != (m["last_hash"] is None):
        raise _Fail("manifest_mismatch", "first_hash and last_hash must be null exactly when count is 0")
    before = parse_instant(rng["from"]) < parse_instant(m["retained_window_start"])
    if m["range_starts_before_retained_window"] != before:
        raise _Fail("manifest_mismatch", "range_starts_before_retained_window does not match range.from and retained_window_start")
    if before and not m["warnings"]:
        raise _Fail("manifest_mismatch", "the range starts before the retained window but warnings is empty")
    expected = genesis_hash(parse_instant(rng["from"]), parse_instant(rng["to"]))
    if m["genesis_hash"] != expected:
        raise _Fail("manifest_mismatch", "genesis_hash does not match format, projection and range (section 5)")
    return m


# --------------------------------------------------------------------------- #
# Records
# --------------------------------------------------------------------------- #
def _check_record(rec: Any, index: int, lo: float, hi: float) -> dict[str, Any]:
    if not isinstance(rec, dict):
        raise _Fail("record_invalid", "the record is not a JSON object", index)
    if set(rec) != set(FIELD_NAMES):
        missing, extra = sorted(set(FIELD_NAMES) - set(rec)), sorted(set(rec) - set(FIELD_NAMES))
        raise _Fail("record_invalid", f"record fields differ from projection.v1 (missing {missing}, unexpected {extra})", index)
    for f, kind in FIELDS:
        v = rec[f]
        if v is None:
            continue
        good = (
            (kind == "string" and isinstance(v, str) and v != "")
            or (kind == "bool" and isinstance(v, bool))
            or (kind == "int" and _int(v))
            or (kind == "json" and isinstance(v, (dict, list)))
        )
        if not good:
            raise _Fail("record_invalid", f"field {f} is not a {kind} or null", index)
    if not _iso_ok(rec["recorded_at"]):
        raise _Fail("record_invalid", "recorded_at is not a UTC ISO 8601 time with microseconds", index)
    try:
        t = parse_instant(rec["recorded_at"]).timestamp()
    except (AuditExportError, OverflowError, OSError, ValueError) as e:  # e.g. 2026-99-99: the right shape, no such date
        raise _Fail("record_invalid", f"recorded_at {rec['recorded_at']} is not a real date and time", index) from e
    if not (lo <= t < hi):
        raise _Fail("out_of_range", f"recorded_at {rec['recorded_at']} is outside the manifest range [from, to)", index)
    return rec


def _jsonl_entries(path: Path) -> Iterator[tuple[Any, Any, Any]]:
    """(seq, hash, record) per line; each line must be the canonical JSON of {hash, record, seq} plus LF."""
    with path.open("rb") as f:
        for n, line in enumerate(f, 1):
            if not line.endswith(b"\n"):
                raise _Fail("format_error", "the last line does not end in LF (a cut file?)", n)
            body = line[:-1]
            try:
                text = body.decode("utf-8")
            except UnicodeDecodeError as e:
                raise _Fail("format_error", f"line {n} is not valid UTF-8", n) from e
            try:
                obj = json.loads(text)
            except ValueError as e:
                raise _Fail("format_error", f"line {n} is not JSON", n) from e
            if not isinstance(obj, dict) or set(obj) != {"hash", "record", "seq"}:
                raise _Fail("format_error", f"line {n} is not an object with exactly hash, record and seq", n)
            try:
                if canonical(obj) != body:
                    raise _Fail("format_error", f"line {n} is not in canonical form (section 4)", n)
            except ValueError as e:
                raise _Fail("format_error", f"line {n} holds a value canonical JSON cannot represent", n) from e
            yield obj["seq"], obj["hash"], obj["record"]


def _csv_cell(value: str, f: str, kind: str, index: int) -> Any:
    if value == "":
        return None
    if kind == "string":
        return value
    if kind == "bool":
        if value not in ("true", "false"):
            raise _Fail("record_invalid", f"field {f} is not true, false or empty", index)
        return value == "true"
    if kind == "int":
        if not _CSV_INT.fullmatch(value):
            raise _Fail("record_invalid", f"field {f} is not a plain decimal integer", index)
        return int(value)
    try:
        v = json.loads(value)
    except ValueError as e:
        raise _Fail("record_invalid", f"field {f} is not JSON", index) from e
    if not isinstance(v, (dict, list)) or canonical(v).decode("utf-8") != value:
        raise _Fail("record_invalid", f"field {f} is not canonical JSON of an array or object", index)
    return v


def _csv_entries(path: Path) -> Iterator[tuple[Any, Any, Any]]:
    """(seq, hash, record) per CSV row, each record rebuilt from its cells with the column types of section 3.
    Bytes that are not UTF-8 are decoded with ``surrogateescape`` and then rejected per row, so the failure names
    the row that holds them (a strict decoder fails per buffered chunk, not per row)."""
    with path.open("r", encoding="utf-8", errors="surrogateescape", newline="") as f:
        reader = csv.reader(f, strict=True)
        try:
            header = next(reader)
        except StopIteration as e:
            raise _Fail("format_error", "the CSV file has no header row") from e
        except csv.Error as e:
            raise _Fail("format_error", f"the CSV header is malformed: {e}") from e
        if any(_UNDECODABLE.search(c) for c in header):
            raise _Fail("format_error", "the CSV header is not valid UTF-8")
        if tuple(header) != CSV_COLUMNS:
            raise _Fail("format_error", "the CSV header is not seq, hash and the 32 projection fields in order")
        pos = 0
        while True:
            try:
                row = next(reader)
            except StopIteration:
                return
            except csv.Error as e:
                raise _Fail("format_error", f"CSV row {pos + 1} is malformed: {e}", pos + 1) from e
            pos += 1
            if any(_UNDECODABLE.search(c) for c in row):
                raise _Fail("format_error", f"CSV row {pos} is not valid UTF-8", pos)
            if len(row) != len(CSV_COLUMNS):
                raise _Fail("format_error", f"CSV row {pos} has {len(row)} cells, not {len(CSV_COLUMNS)}", pos)
            seq_cell, hash_cell, cells = row[0], row[1], row[2:]
            seq: Any = int(seq_cell) if re.fullmatch(r"[0-9]+", seq_cell) and not (len(seq_cell) > 1 and seq_cell[0] == "0") else seq_cell
            rec = {f: _csv_cell(v, f, kind, pos) for (f, kind), v in zip(FIELDS, cells, strict=True)}
            yield seq, hash_cell, rec


def _seq_failure(seq: Any, n: int, seen: set[int], later: list[Any], last: bool) -> _Fail:
    """Why record ``n`` (1-based) does not carry seq ``n``. ``later`` is the seq column after it."""
    if not _int(seq):
        return _Fail("seq_invalid_type", f"seq {str(seq)[:20]!r} is not an integer", n)
    if n == 1:
        return _Fail("seq_wrong_start", f"the first seq is {seq}, not 1", n)
    if seq in seen:
        return _Fail("seq_duplicate", f"seq {seq} repeats an earlier seq", n)
    if seq < n or n in later:
        return _Fail("seq_out_of_order", f"seq {seq} where {n} was expected; seq {n} comes later or earlier", n)
    if last:
        return _Fail("seq_end_mismatch", f"the last seq is {seq}, not {n}", n)
    return _Fail("seq_gap", f"seq {seq} where {n} was expected; seq {n} is missing", n)


def _seq_column(path: Path, fmt: str) -> list[Any]:
    """The seq of every readable record, stopping quietly at the first unreadable one (the checking pass reports
    it at its own position)."""
    out: list[Any] = []
    try:
        for seq, _, _ in (_jsonl_entries(path) if fmt == "json" else _csv_entries(path)):
            out.append(seq)
    except _Fail:
        pass
    return out


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(path: Path | str) -> VerifyResult:
    """Verify the export whose data file is ``path`` against ``path.manifest.json``. Never raises for a bad
    export: every problem is a failed result naming its kind and, for a record, its position."""
    path = Path(path)
    res = VerifyResult(ok=False)
    try:
        m = _load_manifest(manifest_path(path))
        fmt = m["data_file"]["format"]
        res.format = fmt
        if not path.is_file():
            raise _Fail("data_missing", f"no data file at {path.name}")
        if m["data_file"]["name"] != path.name:
            raise _Fail("manifest_mismatch", f"data_file.name is {m['data_file']['name']!r}, not {path.name!r}")
        lo, hi = parse_instant(m["range"]["from"]).timestamp(), parse_instant(m["range"]["to"]).timestamp()
        count = m["count"]
        # Read the seq column ahead of time only to name a seq fault precisely (a gap versus a reorder); it holds one
        # small integer per record.
        seqs = _seq_column(path, fmt)
        prev = bytes.fromhex(m["genesis_hash"])
        seen: set[int] = set()
        n = 0
        first = None
        for n, (seq, h, rec) in enumerate(_entries(path, fmt, lo, hi), 1):
            if n > count:
                raise _Fail("extra_records", f"record {n} is beyond the manifest count {count}", n)
            if seq != n or not _int(seq):
                raise _seq_failure(seq, n, seen, seqs[n:], last=n == len(seqs))
            seen.add(seq)
            if not (isinstance(h, str) and _HEX64.fullmatch(h)):
                raise _Fail("format_error", "hash is not 64 lower-case hex", n)
            prev = hashlib.sha256(prev + canonical(rec)).digest()
            if prev.hex() != h:
                raise _Fail("hash_mismatch", "the record or a record before it was changed, removed, added or moved: its hash does not follow the chain", n)
            first = first or h
        if n < count:
            raise _Fail("truncated", f"the file ends after {n} record(s); the manifest counts {count}", n + 1)
        if (first, (prev.hex() if n else None)) != (m["first_hash"], m["last_hash"]):
            raise _Fail("manifest_mismatch", "first_hash or last_hash differs from the recomputed chain")
        if _sha256(path) != m["data_file"]["sha256"]:
            raise _Fail("manifest_mismatch", "data_file.sha256 differs from the data file's bytes")
    except _Fail as e:
        res.kind, res.index, res.detail = e.kind, e.index, e.detail
        return res
    except (OSError, AuditExportError) as e:
        res.kind, res.detail = "data_missing" if isinstance(e, OSError) else "manifest_invalid", str(e)
        return res
    res.ok, res.count, res.last_hash = True, n, m["last_hash"]
    return res


def _entries(path: Path, fmt: str, lo: float, hi: float) -> Iterator[tuple[Any, Any, dict[str, Any]]]:
    for i, (seq, h, rec) in enumerate(_jsonl_entries(path) if fmt == "json" else _csv_entries(path), 1):
        yield seq, h, _check_record(rec, i, lo, hi)
