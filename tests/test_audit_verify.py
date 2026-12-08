"""WO 5.3: `modelsaar audit verify PATH` and tamper tests (specification: docs/audit-export.md sections 5, 6.0 and
6.4).

Fixture exports only: each test writes a small state database under pytest's tmp_path, exports it with the WO 5.2
exporter, tampers with the files and verifies them. No gateway, key, provider or network is involved. Every test
name contains ``audit_verify`` (``pytest -k audit_verify``)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from modelsaar import audit_export as ax
from modelsaar import cli
from modelsaar import store as store_mod
from modelsaar.audit_verify import verify
from modelsaar.store import Store

UTC = timezone.utc
NOW = datetime(2026, 1, 10, tzinfo=UTC).timestamp()
JAN5 = datetime(2026, 1, 5, tzinfo=UTC).timestamp()
FORMATS = ("json", "csv")
N = 5


# --------------------------------------------------------------------------- #
# Fixture exports and tampering helpers
# --------------------------------------------------------------------------- #
def make(tmp_path: Path, fmt: str, n: int = N, name: str | None = None) -> Path:
    """An intact export of ``n`` fixture records (with commas, quotes and a newline in a blocker so CSV quoting is
    exercised) and its manifest. Returns the data file."""
    s = Store(tmp_path / "state.db")
    for i in range(n):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(store_mod, "time", SimpleNamespace(time=lambda i=i: JAN5 + 60 * i))
            s.save_decision(f"req_{i:02d}", {
                "request_id": f"req_{i:02d}", "created_at": JAN5 + 60 * i - 0.5, "endpoint": "chat", "requested_model": "auto",
                "alias": "auto", "chosen": "ollama/small:1b", "outcome": "ok", "stream": bool(i % 2), "explicit": False,
                "failover_allowed": True, "overhead_ms": 1.25 * i, "caller_hash": f"{i:02d}" * 32,
                "exclusions": {"ollama/big:27b": [f"reason {i}, with \"quotes\"\nand a newline"]}, "remedies": ["a remedy"],
            }, retention_days=100_000)
    s.close()
    out = tmp_path / (name or f"audit.{'jsonl' if fmt == 'json' else 'csv'}")
    a, b = ax.parse_range("2026-01-05", "2026-01-06")
    ax.export_db_to_files(tmp_path / "state.db", a, b, fmt, out, source="store", retention_days=7, now=NOW)
    return out


def fresh(tmp_path: Path, fmt: str, sub: str) -> Path:
    """Another intact export of the same fixture, in its own directory."""
    d = tmp_path / sub
    d.mkdir()
    return make(d, fmt)


def manifest_of(path: Path) -> dict:
    return json.loads(ax.manifest_path(path).read_text(encoding="utf-8"))


def write_manifest(path: Path, m: dict) -> None:
    ax.manifest_path(path).write_bytes(ax.canonical(m) + b"\n")


def entries(path: Path, fmt: str) -> list[dict]:
    """Each record as {"seq", "hash", "record"}, parsed independently of the verifier."""
    if fmt == "json":
        return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]
    out = []
    for row in csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"), newline="")):
        rec = {}
        for f, kind in ax.FIELDS:
            c = row[f]
            rec[f] = None if c == "" else (c == "true") if kind == "bool" else int(c) if kind == "int" else json.loads(c) if kind == "json" else c
        out.append({"seq": int(row["seq"]), "hash": row["hash"], "record": rec})
    return out


def write(path: Path, fmt: str, es: list[dict]) -> None:
    """Write entries back in the exporter's exact byte format. A ``seq`` given as a string is written verbatim (to
    forge a non-integer seq in CSV)."""
    if fmt == "json":
        path.write_bytes(b"".join(ax.canonical(e) + b"\n" for e in es))
        return
    data = ax._csv_line(list(ax.CSV_COLUMNS))
    for e in es:
        seq = e["seq"] if isinstance(e["seq"], str) else str(e["seq"])
        data += ax._csv_line([seq, e["hash"], *(ax._cell(e["record"][f], kind) for f, kind in ax.FIELDS)])
    path.write_bytes(data)


def reseal(path: Path, fmt: str, es: list[dict], **manifest_updates) -> None:
    """What anyone can do without a key: renumber, rechain, rewrite the data file and update the manifest."""
    m = {**manifest_of(path), **manifest_updates}
    prev = bytes.fromhex(ax.genesis_hash(ax.parse_instant(m["range"]["from"]), ax.parse_instant(m["range"]["to"])))
    for i, e in enumerate(es, 1):
        prev = hashlib.sha256(prev + ax.canonical(e["record"])).digest()
        e["seq"], e["hash"] = i, prev.hex()
    write(path, fmt, es)
    m.update(count=len(es), genesis_hash=ax.genesis_hash(ax.parse_instant(m["range"]["from"]), ax.parse_instant(m["range"]["to"])),
             first_hash=es[0]["hash"] if es else None, last_hash=es[-1]["hash"] if es else None)
    m["data_file"] = {**m["data_file"], "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    write_manifest(path, m)


def failed(path: Path, kind: str, index: int | None) -> None:
    r = verify(path)
    assert (r.ok, r.kind, r.index) == (False, kind, index), r.line()


# --------------------------------------------------------------------------- #
# Intact exports
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_intact_export_verifies(tmp_path, fmt, capsys):
    path = make(tmp_path, fmt)
    r = verify(path)
    m = manifest_of(path)
    assert r.ok and r.count == N == m["count"] and r.last_hash == m["last_hash"] and r.format == fmt, r.line()
    cli.main(["audit", "verify", str(path)])  # no SystemExit: exit status 0
    assert capsys.readouterr().out.startswith(f"intact: {N} record(s), {fmt}, last hash {m['last_hash']}")
    cli.main(["audit", "verify", "--json", str(path)])
    assert json.loads(capsys.readouterr().out) == {"ok": True, "count": N, "kind": None, "index": None, "detail": "",
                                                   "last_hash": m["last_hash"], "format": fmt}


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_empty_export_verifies(tmp_path, fmt):
    path = make(tmp_path, fmt, n=0)
    r = verify(path)
    assert r.ok and r.count == 0 and r.last_hash is None, r.line()


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_cli_exit_status_and_message_name_the_failure(tmp_path, fmt, capsys):
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    es[2]["record"]["outcome"] = "no_eligible"
    write(path, fmt, es)
    with pytest.raises(SystemExit) as e:
        cli.main(["audit", "verify", str(path)])
    assert e.value.code == 1
    assert capsys.readouterr().err.startswith("audit verify: FAILED: hash_mismatch at record 3: ")
    with pytest.raises(SystemExit):
        cli.main(["audit", "verify", "--json", str(path)])
    out = json.loads(capsys.readouterr().out)
    assert (out["ok"], out["kind"], out["index"]) == (False, "hash_mismatch", 3)


# --------------------------------------------------------------------------- #
# Tampering with records (manifest untouched unless stated)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_detects_a_modified_field(tmp_path, fmt):
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    es[2]["record"]["chosen"] = "ollama/big:27b"
    write(path, fmt, es)
    failed(path, "hash_mismatch", 3)


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_detects_a_modified_field_in_the_first_and_last_record(tmp_path, fmt):
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    es[0]["record"]["routing_ms"] = 99
    write(path, fmt, es)
    failed(path, "hash_mismatch", 1)
    path = fresh(tmp_path, fmt, "b")
    es = entries(path, fmt)
    es[-1]["record"]["blockers"] = {}
    write(path, fmt, es)
    failed(path, "hash_mismatch", N)


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_detects_a_deleted_row(tmp_path, fmt):
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    del es[2]
    write(path, fmt, es)
    failed(path, "seq_gap", 3)  # seq 4 where 3 was expected
    for i, e in enumerate(es, 1):  # renumbered to hide the gap: the chain still breaks there
        e["seq"] = i
    write(path, fmt, es)
    failed(path, "hash_mismatch", 3)


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_detects_an_inserted_row(tmp_path, fmt):
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    forged = json.loads(json.dumps(es[1]))
    forged["record"]["request_id"] = "req_forged"
    es.insert(2, forged)
    write(path, fmt, es)
    failed(path, "seq_duplicate", 3)  # the forged copy still says seq 2
    for i, e in enumerate(es, 1):
        e["seq"] = i
    write(path, fmt, es)
    failed(path, "hash_mismatch", 3)


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_detects_reordered_rows(tmp_path, fmt):
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    es[1], es[2] = es[2], es[1]
    write(path, fmt, es)
    failed(path, "seq_out_of_order", 2)
    for i, e in enumerate(es, 1):  # renumbered: the chain still breaks at the first moved record
        e["seq"] = i
    write(path, fmt, es)
    failed(path, "hash_mismatch", 2)


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_detects_a_truncated_tail(tmp_path, fmt):
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    write(path, fmt, es[:-1])
    failed(path, "truncated", N)
    write(path, fmt, es[:2])
    failed(path, "truncated", 3)
    write(path, fmt, [])
    failed(path, "truncated", 1)
    if fmt == "json":  # a file cut in the middle of a line
        path.write_bytes(b"".join(ax.canonical(e) + b"\n" for e in es)[:-10])
        failed(path, "format_error", N)


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_detects_an_appended_row_with_a_consistent_hash(tmp_path, fmt):
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    extra = json.loads(json.dumps(es[-1]))
    extra["record"]["request_id"] = "req_appended"
    extra["seq"] = N + 1
    extra["hash"] = hashlib.sha256(bytes.fromhex(es[-1]["hash"]) + ax.canonical(extra["record"])).hexdigest()
    write(path, fmt, [*es, extra])
    failed(path, "extra_records", N + 1)


# --------------------------------------------------------------------------- #
# The manifest
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize(
    ("change", "kind", "index"),
    [
        (lambda m: m.update(last_hash="0" * 64), "manifest_mismatch", None),
        (lambda m: m.update(first_hash="0" * 64), "manifest_mismatch", None),
        (lambda m: m.update(genesis_hash="0" * 64), "manifest_mismatch", None),
        (lambda m: m["range"].update({"from": "2026-01-04T00:00:00.000000Z"}), "manifest_mismatch", None),  # genesis no longer matches
        (lambda m: m["data_file"].update(sha256="0" * 64), "manifest_mismatch", None),
        (lambda m: m["data_file"].update(name="other.jsonl"), "manifest_mismatch", None),
        (lambda m: m.update(count=N + 1), "truncated", N + 1),
        (lambda m: m.update(count=N - 1), "extra_records", N),
        (lambda m: m.update(range_starts_before_retained_window=True), "manifest_mismatch", None),
        (lambda m: m.update(format="modelsaar.audit.v2"), "manifest_invalid", None),
        (lambda m: m.update(projection="projection.v2"), "manifest_invalid", None),
        (lambda m: m["data_file"].update(format="xml"), "manifest_invalid", None),
        (lambda m: m["range"].update(start="exclusive"), "manifest_invalid", None),
        (lambda m: m.update(extra_key=1), "manifest_invalid", None),
        (lambda m: m.pop("warnings"), "manifest_invalid", None),
        (lambda m: m.update(count="5"), "manifest_invalid", None),
    ],
)
def test_audit_verify_detects_a_manifest_mismatch(tmp_path, fmt, change, kind, index):
    path = make(tmp_path, fmt)
    m = manifest_of(path)
    change(m)
    write_manifest(path, m)
    failed(path, kind, index)


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_detects_manifest_form_and_presence(tmp_path, fmt):
    path = make(tmp_path, fmt)
    m = manifest_of(path)
    ax.manifest_path(path).write_text(json.dumps(m, indent=2), encoding="utf-8")  # same values, not canonical
    failed(path, "manifest_invalid", None)
    ax.manifest_path(path).write_bytes(ax.canonical(m))  # no trailing LF
    failed(path, "manifest_invalid", None)
    ax.manifest_path(path).write_text("not json", encoding="utf-8")
    failed(path, "manifest_invalid", None)
    ax.manifest_path(path).unlink()
    failed(path, "manifest_missing", None)
    write_manifest(path, m)
    path.unlink()
    failed(path, "data_missing", None)


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_detects_byte_changes_that_keep_every_value(tmp_path, fmt):
    """A rewrite that leaves every record value and hash in place still changes the data file's bytes: the
    manifest's data_file.sha256 catches it (CSV), or the canonical-form rule does (JSON)."""
    path = make(tmp_path, fmt)
    raw = path.read_bytes()
    if fmt == "csv":
        path.write_bytes(raw.replace(b",auto,", b',"auto",', 1))  # needless quotes: same cell value
        assert entries(path, fmt) == entries(fresh(tmp_path, fmt, "x"), fmt)
        failed(path, "manifest_mismatch", None)
    else:
        path.write_bytes(raw.replace(b'{"hash":', b'{ "hash":', 1))
        failed(path, "format_error", 1)


# --------------------------------------------------------------------------- #
# Records that are malformed or outside the range
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_rejects_malformed_records(tmp_path, fmt):
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    if fmt == "json":
        bad = json.loads(json.dumps(es))
        bad[1]["record"]["routing_ms"] = "fast"
        write(path, fmt, bad)
        failed(path, "record_invalid", 2)
        bad = json.loads(json.dumps(es))
        bad[1]["record"]["unexpected"] = 1
        write(path, fmt, bad)
        failed(path, "record_invalid", 2)
        bad = json.loads(json.dumps(es))
        bad[1]["record"]["alias"] = ""
        write(path, fmt, bad)
        failed(path, "record_invalid", 2)
    else:
        write(path, fmt, es)
        text = path.read_bytes().decode("utf-8").split("\r\n")
        cells = next(csv.reader([text[2]]))
        cells[ax.CSV_COLUMNS.index("stream")] = "yes"
        text[2] = ax._csv_line(cells).decode().rstrip("\r\n")
        path.write_bytes("\r\n".join(text).encode("utf-8"))
        failed(path, "record_invalid", 2)
        write(path, fmt, es)
        lines = path.read_bytes().split(b"\r\n")
        lines[0] = lines[0].replace(b"seq,hash", b"hash,seq")
        path.write_bytes(b"\r\n".join(lines))
        failed(path, "format_error", None)


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_rejects_a_record_outside_the_range_even_when_resealed(tmp_path, fmt):
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    # Narrow the range to end before the third record and reseal everything: the chain is consistent, but the
    # records recorded after the new end cannot belong to this export.
    reseal(path, fmt, es, range={**manifest_of(path)["range"], "to": "2026-01-05T00:02:00.000000Z"})
    failed(path, "out_of_range", 3)


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_a_fully_resealed_export_verifies_without_signatures(tmp_path, fmt):
    """Section 5: the chain is not a signature. A changed export whose chain and manifest are both recomputed
    verifies; the manifest's hashes prove something only when kept apart from the data (no keys in scope)."""
    path = make(tmp_path, fmt)
    original_last = manifest_of(path)["last_hash"]
    es = entries(path, fmt)
    es[2]["record"]["outcome"] = "rewritten"
    reseal(path, fmt, es)
    r = verify(path)
    assert r.ok and r.last_hash != original_last, r.line()


# --------------------------------------------------------------------------- #
# Strict seq checks: every record and hash left intact (section 6.0)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize(
    ("seqs", "kind", "index"),
    [
        ([0, 2, 3, 4, 5], "seq_wrong_start", 1),
        ([2, 3, 4, 5, 6], "seq_wrong_start", 1),
        ([1, 2, 4, 5, 6], "seq_gap", 3),
        ([1, 2, 2, 4, 5], "seq_duplicate", 3),
        ([1, 2, 3, 4, 4], "seq_duplicate", 5),
        ([1, 3, 2, 4, 5], "seq_out_of_order", 2),
        ([1, 2, 3, 5, 4], "seq_out_of_order", 4),
        ([1, 2, 3, 4, 6], "seq_end_mismatch", 5),
        ([1, 2, 3, 4, 50], "seq_end_mismatch", 5),
    ],
)
def test_audit_verify_strict_seq_checks(tmp_path, fmt, seqs, kind, index):
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    for e, s in zip(es, seqs, strict=True):
        e["seq"] = s
    write(path, fmt, es)
    failed(path, kind, index)


@pytest.mark.parametrize(
    ("fmt", "value"),
    [("json", "3"), ("json", 3.0), ("json", True), ("json", None), ("json", -3),
     ("csv", "3.0"), ("csv", "03"), ("csv", "three"), ("csv", ""), ("csv", "+3"), ("csv", "-3")],
)
def test_audit_verify_rejects_a_seq_that_is_not_an_integer(tmp_path, fmt, value):
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    es[2]["seq"] = value
    write(path, fmt, es)
    r = verify(path)
    assert not r.ok and r.index == 3, r.line()
    # -3 is an integer, but not a valid position: it is reported as the seq fault it is.
    assert r.kind == ("seq_out_of_order" if value == -3 else "seq_invalid_type"), r.line()


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_seq_faults_are_reported_even_when_every_hash_matches(tmp_path, fmt):
    """The chain does not cover seq (section 6.0): the seq check alone catches these, with every hash intact."""
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    hashes = [e["hash"] for e in es]
    es[3]["seq"] = 3
    write(path, fmt, es)
    assert [e["hash"] for e in entries(path, fmt)] == hashes
    failed(path, "seq_duplicate", 4)


# --------------------------------------------------------------------------- #
# Malformed input is a failed result, never an exception (WO 5.3 attempt 2)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_invalid_utf8_is_a_format_error_at_its_record(tmp_path, fmt, capsys):
    path = make(tmp_path, fmt)
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b"req_02", b"req_\xff2", 1))  # record 3 holds a byte that is not UTF-8
    r = verify(path)
    assert (r.ok, r.kind, r.index) == (False, "format_error", 3), r.line()
    assert "not valid UTF-8" in r.detail
    with pytest.raises(SystemExit) as e:  # the CLI reports it; no traceback
        cli.main(["audit", "verify", str(path)])
    assert e.value.code == 1 and "FAILED: format_error at record 3" in capsys.readouterr().err


@pytest.mark.parametrize("fmt", FORMATS)
def test_audit_verify_invalid_utf8_is_located_past_the_decoder_buffer(tmp_path, fmt):
    """Far beyond the first 8 KiB, where a buffered strict decoder would fail at a chunk rather than a row, the
    failure still names the exact record."""
    path = make(tmp_path, fmt, n=120)
    assert path.stat().st_size > 5 * 8192
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b"req_97", b"req_\xc3\x28", 1))  # an invalid two-byte sequence in record 98
    failed(path, "format_error", 98)


def test_audit_verify_invalid_utf8_in_the_csv_header_is_a_format_error(tmp_path):
    path = make(tmp_path, "csv")
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b"request_id", b"request_\xffid", 1))
    failed(path, "format_error", None)
    assert verify(path).detail == "the CSV header is not valid UTF-8"


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("bad", ["2026-99-99T00:00:00.000000Z", "2026-02-30T00:00:00.000000Z", "2026-01-05T25:00:00.000000Z", "0000-01-01T00:00:00.000000Z"])
def test_audit_verify_impossible_recorded_at_is_record_invalid(tmp_path, fmt, bad):
    path = make(tmp_path, fmt)
    es = entries(path, fmt)
    es[1]["record"]["recorded_at"] = bad  # the right shape, but no such instant
    write(path, fmt, es)
    r = verify(path)
    assert (r.ok, r.kind, r.index) == (False, "record_invalid", 2), r.line()
    assert bad in r.detail
