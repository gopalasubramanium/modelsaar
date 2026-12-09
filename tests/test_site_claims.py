"""The site claim registry and its checks (site/claims.json, site/claim_registry.py).

These run without the site's ``markdown`` dependency: the validator is exercised on small good and bad
fixtures, and the real registry is compared with the evidence table in docs/site-claims.md.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _registry_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("modelsaar_site_claim_registry", ROOT / "site/claim_registry.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cr = _registry_module()


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_example.py").write_text(
        "def test_alpha():\n    assert True\n\n\nasync def test_beta():\n    assert True\n", encoding="utf-8"
    )
    (tmp_path / "docs/live-runs/2026-12-01-run").mkdir(parents=True)
    (tmp_path / "docs/live-runs/2026-12-01-run/README.md").write_text("run\n", encoding="utf-8")
    return tmp_path


def good_claims() -> list[dict]:
    return [
        {"id": "H01", "pages": ["/"], "status": "fixture", "tests": ["tests/test_example.py::test_alpha"], "evidence": []},
        {"id": "H02", "pages": ["/"], "status": "fixture", "tests": ["tests/test_example.py::test_beta[case0]"], "evidence": []},
        {"id": "B01", "pages": ["/benchmarks/"], "status": "live", "tests": [], "evidence": ["docs/live-runs/2026-12-01-run"]},
        {"id": "G01", "pages": ["/get-started/"], "status": "NOT RUN", "tests": [], "evidence": []},
    ]


def test_a_good_registry_has_no_errors(repo: Path):
    assert cr.validate_registry(good_claims(), repo) == []


def test_a_missing_evidence_path_fails(repo: Path):
    claims = good_claims()
    claims[2]["evidence"] = ["docs/live-runs/2026-12-02-missing"]
    errors = cr.validate_registry(claims, repo)
    assert any("B01" in e and "docs/live-runs/2026-12-02-missing does not exist" in e for e in errors), errors


def test_a_fixture_claim_without_a_test_node_fails(repo: Path):
    claims = good_claims()
    claims[0]["tests"] = []
    claims[0]["evidence"] = ["docs/live-runs/2026-12-01-run"]
    errors = cr.validate_registry(claims, repo)
    assert errors == ["H01: marked fixture but cites no test node id"]


def test_a_test_node_must_name_an_existing_file_and_test(repo: Path):
    claims = good_claims()
    claims[0]["tests"] = ["tests/test_missing.py::test_alpha"]
    claims[1]["tests"] = ["tests/test_example.py::test_gamma"]
    errors = cr.validate_registry(claims, repo)
    assert "H01: evidence path tests/test_missing.py does not exist" in errors
    assert "H02: tests/test_example.py defines no test test_gamma" in errors


def test_a_malformed_node_id_is_not_a_test_node(repo: Path):
    claims = good_claims()
    claims[0]["tests"] = ["tests/test_example.py"]
    errors = cr.validate_registry(claims, repo)
    assert any("H01" in e and "is not a test node id" in e for e in errors)
    assert "H01: marked fixture but cites no test node id" not in errors  # one clear message, not two


def test_status_ids_pages_and_live_records_are_checked(repo: Path):
    claims = good_claims()
    claims[1]["status"] = "fixture, live"
    claims[3]["id"] = "H01"
    claims[2]["evidence"] = []
    claims.append({"id": "X01", "pages": [], "status": "NOT RUN"})
    errors = cr.validate_registry(claims, repo)
    assert "H02: status 'fixture, live' is not one of fixture, live, NOT RUN" in errors
    assert "H01: duplicate registry id" in errors
    assert "B01: marked live but cites no docs/live-runs record" in errors
    assert "X01: names no page" in errors


def test_a_page_may_only_reference_registered_claims():
    pages = {"/index.html": '<p data-claim="H01">Routes each request.</p><p data-claim="Z99">Unregistered.</p>'}
    assert cr.validate_pages(pages, good_claims()) == ['/index.html: data-claim="Z99" has no entry in the claim registry']


def test_a_not_run_claim_needs_a_visible_label():
    claims = good_claims()
    missing = {"/get-started/index.html": '<p data-claim="G01">The installer pins a commit.</p>'}
    labelled = {"/get-started/index.html": f'<p data-claim="G01">{cr.NOT_RUN_LABEL} The installer pins a commit.</p>'}
    hidden = {
        "/a.html": '<p data-claim="G01"><span hidden>NOT RUN</span> The installer pins a commit.</p>',
        "/b.html": '<p data-claim="G01"><span aria-hidden="true">NOT RUN</span> Pins a commit.</p>',
        "/c.html": '<p data-claim="G01"><span style="display: none">NOT RUN</span> Pins a commit.</p>',
        "/d.html": '<p data-claim="G01" title="NOT RUN">Pins a commit.</p>',
    }
    assert cr.validate_pages(missing, claims) == ['/get-started/index.html: data-claim="G01" is NOT RUN but the element shows no visible "NOT RUN" label']
    assert cr.validate_pages(labelled, claims) == []
    assert len(cr.validate_pages(hidden, claims)) == 4


def test_rendering_labels_not_run_claims_only_and_is_idempotent():
    claims = good_claims()
    src = '<section><p data-claim="G01">Pins a commit.</p><p class="x" data-claim="H01">Routes.</p><img data-claim="G01" alt=""></section>'
    once = cr.render_not_run_labels(src, claims)
    assert once == src.replace('data-claim="G01">Pins', f'data-claim="G01">{cr.NOT_RUN_LABEL} Pins')
    assert cr.render_not_run_labels(once, claims) == once
    assert cr.validate_pages({"/x.html": once.replace('<img data-claim="G01" alt="">', "")}, claims) == []
    handwritten = '<p data-claim="G01">NOT RUN: pins a commit.</p>'
    assert cr.render_not_run_labels(handwritten, claims) == handwritten


def _inventory_rows() -> dict[str, str]:
    """id -> status for every row of the three evidence tables in docs/site-claims.md."""
    rows: dict[str, str] = {}
    section = ""
    for line in (ROOT / "docs/site-claims.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            section = line
        if not line.startswith("| ") or line.startswith("|---"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells[0] == "id":
            continue
        status_col = {"## Claim inventory": (6, 3), "## Native platform": (7, 4), "## API endpoint": (8, 6)}
        for prefix, (width, col) in status_col.items():
            if section.startswith(prefix) and len(cells) == width:
                assert cells[0] not in rows, f"duplicate inventory id {cells[0]}"
                rows[cells[0]] = cells[col]
    return rows


def test_the_registry_covers_every_inventory_row_with_its_status():
    inventory = _inventory_rows()
    registry = {c["id"]: c["status"] for c in cr.load()}
    assert len(inventory) == 470  # 388 WO 1.1 rows, 30 WO 1.4, 10 WO 1.13, 13 WO 2.10, 11 WO 3.9, 8 WO 4.8 and 10 WO 5.9 supplemental rows
    assert registry == inventory


def test_the_real_registry_is_valid():
    assert cr.validate_registry(cr.load(), ROOT) == []


def test_site_sources_reference_only_registered_claims_and_render_not_run_labels():
    claims = cr.load()
    rendered = {p.name: cr.render_not_run_labels(p.read_text(encoding="utf-8"), claims) for p in sorted((ROOT / "site/content").glob("*.html"))}
    assert rendered
    assert cr.validate_pages(rendered, claims) == []


def test_the_registry_module_does_not_need_markdown():
    source = (ROOT / "site/claim_registry.py").read_text(encoding="utf-8")
    assert not re.search(r"^\s*(import markdown|from markdown)", source, re.M)


def test_an_evidence_badge_may_not_state_more_than_its_registry_status():
    claims = good_claims()
    pages = {
        "/a.html": '<span class="evidence live" data-claim="H01">live</span>',
        "/b.html": '<span class="evidence fixture" data-claim="B01">fixture tests</span>',
        "/c.html": '<span class="evidence fixture" data-claim="G01">fixture tests</span>',
        "/ok.html": '<span class="evidence fixture" data-claim="H01">fixture tests</span> <span class="evidence live" data-claim="B01">live</span>'
        ' <span class="evidence not-run" data-claim="G01">NOT RUN</span>',
    }
    assert cr.validate_pages(pages, claims) == [
        '/a.html: data-claim="H01" is shown as live but its registry status is fixture',
        '/b.html: data-claim="B01" is shown as fixture but its registry status is live',
        '/c.html: data-claim="G01" is NOT RUN but the element shows no visible "NOT RUN" label',
        '/c.html: data-claim="G01" is shown as fixture but its registry status is NOT RUN',
    ]


def _site_facts() -> ModuleType:
    spec = importlib.util.spec_from_file_location("modelsaar_site_facts_for_claims", ROOT / "site/facts.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _support_row_errors(rows: list[dict], registry: dict[str, dict]) -> list[str]:
    errors = []
    for row in rows:
        parts = {p.strip() for p in row["evidence"].split(",")}
        if row["kind"] == "Platform" and not row.get("claim"):
            errors.append(f"Platform row without a registry claim: {row['item']}")
            continue
        if not row.get("claim"):
            continue
        for shown in ("fixture", "live"):
            if shown not in parts:
                continue
            cid = row.get("live_claim") if shown == "live" and row.get("live_claim") else row["claim"]
            status = registry.get(cid, {}).get("status")
            if status != shown:
                errors.append(f"{row['item'][:60]}: shown as {shown}, registry {cid} is {status}")
    return errors


def test_support_rows_are_not_shown_above_their_registry_status():
    """No Platform row in site/facts.py (and no other row that names its claim) shows fixture or live evidence
    unless the registry row it names has that status."""
    facts = _site_facts()
    registry = cr.by_id(cr.load())
    assert any(r["kind"] == "Platform" for r in facts.SUPPORT)
    assert _support_row_errors(facts.SUPPORT, registry) == []
    windows = [r for r in facts.SUPPORT if r["kind"] == "Platform" and "Windows" in r["item"]]
    assert windows and all(r["evidence"] == "not-run" and "os-wheel" in r["note"] for r in windows)


def test_the_support_row_check_rejects_an_overclaim():
    registry = cr.by_id(good_claims())
    rows = [
        {"kind": "Platform", "item": "Native Windows", "evidence": "fixture, live", "claim": "G01", "note": ""},
        {"kind": "Platform", "item": "Unlabelled platform", "evidence": "live", "note": ""},
        {"kind": "Interface", "item": "Chat", "evidence": "fixture, live", "claim": "H01", "live_claim": "B01", "note": ""},
    ]
    assert _support_row_errors(rows, registry) == [
        "Native Windows: shown as fixture, registry G01 is NOT RUN",
        "Native Windows: shown as live, registry G01 is NOT RUN",
        "Platform row without a registry claim: Unlabelled platform",
    ]


def test_the_site_test_count_is_what_pytest_collects():
    """site/check_site.py makes the same comparison on a built site; this runs it without the site's dependencies."""
    collect = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-m", "not live", "-p", "no:cacheprovider", "-o", "addopts="],
        capture_output=True, text=True, cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )
    assert collect.returncode == 0, (collect.stdout + collect.stderr)[-1500:]
    m = re.search(r"(\d+) tests? collected", collect.stdout + collect.stderr)
    assert m, collect.stdout[-500:]
    assert int(m.group(1)) == _site_facts().TEST_COUNTS.total


def _supplemental_ids() -> set[str]:
    """Ids of the rows in the "Supplemental" subsections of docs/site-claims.md."""
    ids, inside = set(), False
    for line in (ROOT / "docs/site-claims.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            inside = line.startswith("### Supplemental")
        elif inside and line.startswith("| ") and not line.startswith("| id ") and not line.startswith("|---"):
            ids.add(line.strip().strip("|").split("|")[0].strip())
    return ids


def _supplemental_ids_by_origin() -> dict[str, set[str]]:
    """Ids of the rows of the "Supplemental ... (added in WO x.y ...)" subsections, keyed by registry origin."""
    ids: dict[str, set[str]] = {}
    origin = None
    for line in (ROOT / "docs/site-claims.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            m = re.match(r"### Supplemental (?:API )?rows \(added in (WO \d+\.\d+)[;)]", line)
            origin = f"{m.group(1)} supplemental" if m else None
            assert origin or not line.startswith("### Supplemental"), f"unrecognised subsection: {line}"
            if origin:
                ids.setdefault(origin, set())
        elif origin and line.startswith("| ") and not line.startswith("| id ") and not line.startswith("|---"):
            ids[origin].add(line.strip().strip("|").split("|")[0].strip())
    return ids


def test_the_registry_keeps_the_wo_1_1_inventory_apart_from_supplemental_rows():
    claims = cr.load()
    origins = {c["id"]: c.get("origin") for c in claims}
    assert set(origins.values()) == {"WO 1.1", "WO 1.4 supplemental", "WO 1.13 supplemental", "WO 2.10 supplemental", "WO 3.9 supplemental",
                                     "WO 4.8 supplemental", "WO 5.9 supplemental"}
    supplemental = {cid for cid, o in origins.items() if o != "WO 1.1"}
    assert supplemental == _supplemental_ids()
    by_origin = _supplemental_ids_by_origin()
    assert set(by_origin) == {"WO 1.4 supplemental", "WO 1.13 supplemental", "WO 2.10 supplemental", "WO 3.9 supplemental", "WO 4.8 supplemental",
                              "WO 5.9 supplemental"}
    for origin, ids in by_origin.items():
        assert {cid for cid, o in origins.items() if o == origin} == ids, origin
    assert len(by_origin["WO 1.4 supplemental"]) == 30  # the WO 1.4 rows, unchanged
    assert by_origin["WO 1.13 supplemental"] == {f"T{n:02d}" for n in range(1, 11)}
    assert by_origin["WO 2.10 supplemental"] == {f"EV{n:02d}" for n in range(1, 14)}
    assert by_origin["WO 3.9 supplemental"] == {f"VC{n:02d}" for n in range(1, 12)}
    assert by_origin["WO 4.8 supplemental"] == {f"CB{n:02d}" for n in range(1, 9)}
    assert by_origin["WO 5.9 supplemental"] == {f"AE{n:02d}" for n in range(1, 5)} | {f"UI{n:02d}" for n in range(1, 7)}
    assert sum(o == "WO 1.1" for o in origins.values()) == 388  # the WO 1.1 inventory, unchanged in size
