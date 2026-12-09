"""Every API and platform statement in the site's sources names its claim registry entry.

* ``site/content/*.html``: text that mentions Chat Completions, Responses, Messages, Conversations or an
  operating system sits inside an element with ``data-claim``.
* ``README.md``, ``docs/protocols.md`` and ``docs/clients/*.md``: every paragraph, list item or table row
  that mentions those APIs carries a ``<!-- claim: ID -->`` comment. ``docs/platforms.md``: every such unit
  that mentions an operating system, and every row of its two tables, does too.
* ``llms.txt`` (the static file and the generator in ``site/facts.py``): such a line carries
  ``[claims: …]``.
* ``site/facts.py`` ``SUPPORT``: an Interface row that mentions those APIs names its claim.
* ``docs/installation.md`` and ``docs/release.md`` (WO 1.13): every unit about the Phase 1 changes (trust
  loopback, the Homebrew and winget templates, the draft release job) carries a claim comment, and each of
  T01–T10 is cited on every page its registry entry names.
* ``docs/evaluation-suite2.md`` and ``docs/evaluation.md`` (WO 2.10): every statement in the suite page's "Phase 2
  claims" section carries a claim comment, and each of EV01–EV13 is cited on every page its registry entry names;
  the fixture ones cite test nodes only (simulated evidence, no live record).

Every id must be in ``site/claims.json``, and a Markdown or llms.txt statement citing a NOT RUN entry must say
"NOT RUN" in its own text (HTML gets the label from ``render_not_run_labels``). The detectors are exercised on
in-memory text first, so a detector that matches nothing cannot pass silently.
"""

from __future__ import annotations

import importlib.util
import re
from html.parser import HTMLParser
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent

API = re.compile(
    r"/v1/(?:chat/completions|completions|responses|messages|conversations)|Chat Completions|chat completions"
    r"|\bResponses\b|Anthropic Messages|Messages API|response store"
)
PLATFORM = re.compile(r"\b(?:Windows|macOS|Linux|WSL2?|PowerShell|arm64|x86_64|amd64|Debian|Ubuntu)\b")
MD_CLAIM = re.compile(r"<!-- claim: (\w+) -->")
LLMS_CLAIMS = re.compile(r"\[claims: ([\w, ]+)\]")


def _load(name: str, path: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cr = _load("modelsaar_site_claim_registry_cov", "site/claim_registry.py")


# ---- HTML -----------------------------------------------------------------------------------------------------
class _Untagged(HTMLParser):
    _VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    def __init__(self, pattern: re.Pattern[str]) -> None:
        super().__init__(convert_charrefs=True)
        self.pattern = pattern
        self.stack: list[tuple[str, bool]] = []
        self.hits: list[str] = []

    def handle_starttag(self, tag, attrs):  # type: ignore[no-untyped-def]
        if tag not in self._VOID:
            self.stack.append((tag, "data-claim" in dict(attrs)))

    def handle_endtag(self, tag):  # type: ignore[no-untyped-def]
        for k in range(len(self.stack) - 1, -1, -1):
            if self.stack[k][0] == tag:
                del self.stack[k:]
                return

    def handle_data(self, data):  # type: ignore[no-untyped-def]
        if any(t in ("script", "style") for t, _ in self.stack) or any(c for _, c in self.stack):
            return
        if self.pattern.search(data):
            self.hits.append(f"{self.getpos()[0]}: {data.strip()[:100]}")


def untagged_html(text: str, pattern: re.Pattern[str]) -> list[str]:
    scan = _Untagged(pattern)
    scan.feed(text)
    scan.close()
    return scan.hits


# ---- Markdown -------------------------------------------------------------------------------------------------
def md_units(text: str) -> list[tuple[int, str, bool]]:
    """(first line, text, is a table row) for each paragraph, list item and table row outside code blocks.
    Headings and table header and separator rows are not units."""
    lines = text.splitlines()
    units: list[tuple[int, str, bool]] = []
    cur: list[str] = []
    start = 0
    fence = False

    def flush() -> None:
        nonlocal cur
        if cur:
            units.append((start, "\n".join(cur), False))
        cur = []

    for i, line in enumerate(lines, 1):
        s = line.strip()
        if s.startswith("```"):
            fence = not fence
            flush()
            continue
        if fence:
            continue
        if not s or s.startswith("#"):
            flush()
            continue
        if s.startswith("|"):
            flush()
            nxt = lines[i].strip() if i < len(lines) else ""
            if not re.fullmatch(r"\|[-:| ]+\|", s) and not re.fullmatch(r"\|[-:| ]+\|", nxt):
                units.append((i, line, True))
            continue
        if re.match(r"(\*|-|\d+\.) ", s):
            flush()
            start = i
            cur = [line]
            continue
        if not cur:
            start = i
        cur.append(line)
    flush()
    return units


def untagged_md(text: str, pattern: re.Pattern[str] | None, *, every_table_row: bool = False) -> list[str]:
    return [
        f"{n}: {u.strip()[:100]}"
        for n, u, row in md_units(text)
        if ((pattern is not None and pattern.search(u)) or (every_table_row and row)) and not MD_CLAIM.search(u)
    ]


def _visible(unit: str) -> str:
    return MD_CLAIM.sub("", unit)


def not_run_without_label(text: str, claims: dict[str, dict]) -> list[str]:
    out = []
    for n, u, _ in md_units(text):
        ids = MD_CLAIM.findall(u)
        if any(claims.get(i, {}).get("status") == "NOT RUN" for i in ids) and "NOT RUN" not in _visible(u):
            out.append(f"{n}: {u.strip()[:100]}")
    return out


# ---- the detectors, on in-memory text --------------------------------------------------------------------
def test_the_html_detector_finds_the_reviewers_untagged_examples():
    integrations = "<p>Any application that speaks the OpenAI Chat Completions API can use ModelSaar.</p>"
    conversations = "<tr><td><code>/v1/conversations</code> and hosted tools in Responses</td><td>Available.</td></tr>"
    assert len(untagged_html(integrations, API)) == 1
    assert len(untagged_html(conversations, API)) == 2
    assert untagged_html('<p><span data-claim="A01">speaks the OpenAI Chat Completions API</span></p>', API) == []
    assert untagged_html('<td data-claim="W36"><code>/v1/conversations</code></td>', API) == []
    assert len(untagged_html("<p>Native Windows: four commands in PowerShell.</p>", PLATFORM)) == 1


def test_the_markdown_detector_needs_a_claim_per_unit_and_a_visible_not_run():
    text = (
        "Intro about `/v1/responses`. <!-- claim: A06 -->\n\n"
        "* Chat Completions is the default.\n"
        "* Plain text.\n\n"
        "| route | behaviour |\n|---|---|\n| `POST /v1/messages` | 200 |\n| home | `~/.modelsaar` |\n\n"
        "```\nPOST /v1/responses\n```\n"
    )
    assert [h.split(":")[0] for h in untagged_md(text, API)] == ["3", "8"]
    assert [h.split(":")[0] for h in untagged_md(text, None, every_table_row=True)] == ["8", "9"]
    claims = {"A12d": {"status": "NOT RUN"}, "A06": {"status": "fixture"}}
    assert not_run_without_label("DELETE with the store off. <!-- claim: A12d -->\n", claims) == ["1: DELETE with the store off. <!-- claim: A12d -->"]
    assert not_run_without_label("DELETE with the store off: NOT RUN. <!-- claim: A12d -->\n", claims) == []
    assert not_run_without_label("The `NOT RUN` text must not come from the comment. <!-- claim: A06 -->\n", claims) == []


# ---- the repository ------------------------------------------------------------------------------------------
def _claims() -> dict[str, dict]:
    return cr.by_id(cr.load())


def test_site_pages_tag_every_api_and_platform_statement():
    pages = sorted((ROOT / "site/content").glob("*.html"))
    assert pages
    hits = {p.name: untagged_html(p.read_text(encoding="utf-8"), re.compile(f"{API.pattern}|{PLATFORM.pattern}")) for p in pages}
    assert {k: v for k, v in hits.items() if v} == {}


def test_the_reviewers_examples_are_tagged():
    integrations = (ROOT / "site/content/integrations.html").read_text(encoding="utf-8")
    how = (ROOT / "site/content/how-it-works.html").read_text(encoding="utf-8")
    assert re.search(r'<span data-claim="A01">An application that speaks the OpenAI Chat Completions API', integrations)
    assert re.search(r'<td data-claim="W36"><code>/v1/conversations</code> and hosted tools in Responses</td><td data-claim="W36">', how)


MD_API_SOURCES = ["README.md", "docs/protocols.md", *sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "docs/clients").glob("*.md"))]


def test_markdown_api_statements_name_their_claims():
    hits = {f: untagged_md((ROOT / f).read_text(encoding="utf-8"), API) for f in MD_API_SOURCES}
    assert {k: v for k, v in hits.items() if v} == {}


def test_platforms_page_statements_and_table_rows_name_their_claims():
    text = (ROOT / "docs/platforms.md").read_text(encoding="utf-8")
    assert untagged_md(text, PLATFORM, every_table_row=True) == []


def test_markdown_claims_exist_and_not_run_claims_say_so():
    claims = _claims()
    files = [*MD_API_SOURCES, "docs/platforms.md"]
    unknown = {f: sorted(set(MD_CLAIM.findall((ROOT / f).read_text(encoding="utf-8"))) - set(claims)) for f in files}
    assert {k: v for k, v in unknown.items() if v} == {}
    unlabelled = {f: not_run_without_label((ROOT / f).read_text(encoding="utf-8"), claims) for f in files}
    assert {k: v for k, v in unlabelled.items() if v} == {}


def _llms_lines_ok(text: str, claims: dict[str, dict]) -> list[str]:
    bad = []
    for n, line in enumerate(text.splitlines(), 1):
        if not (API.search(line) or PLATFORM.search(line)):
            continue
        m = LLMS_CLAIMS.search(line)
        ids = [i.strip() for i in m.group(1).split(",")] if m else []
        if not ids or any(i not in claims for i in ids):
            bad.append(f"{n}: {line[:100]}")
        elif any(claims[i]["status"] == "NOT RUN" for i in ids) and "NOT RUN" not in line:
            bad.append(f"{n}: NOT RUN claim without the label: {line[:100]}")
    return bad


def test_llms_txt_names_the_claims_behind_api_and_platform_lines():
    claims = _claims()
    static = (ROOT / "site/static/llms.txt").read_text(encoding="utf-8")
    assert _llms_lines_ok("Chat Completions incl. streaming.", claims) == ["1: Chat Completions incl. streaming."]
    assert _llms_lines_ok(static, claims) == []
    facts = _load("modelsaar_site_facts_cov", "site/facts.py")
    pages = [
        (m.group(2), m.group(1), re.sub(r" \[claims: [^\]]*\]$", "", m.group(3)))
        for m in re.finditer(r"^- \[(.+?)\]\(https://modelsaar\.com(/[^)]*)\): (.*)$", static, re.M)
    ]
    assert pages
    generated = facts.llms_txt("https://modelsaar.com", pages)
    assert _llms_lines_ok(generated, claims) == []
    assert generated.rstrip("\n") == static.rstrip("\n")  # the static copy is what the generator produces


def test_support_interface_rows_about_the_apis_name_their_claims():
    facts = _load("modelsaar_site_facts_cov2", "site/facts.py")
    claims = _claims()
    rows = [r for r in facts.SUPPORT if r["kind"] == "Interface" and API.search(r["item"])]
    assert rows
    assert [r["item"][:60] for r in rows if r.get("claim") not in claims] == []


def test_support_notes_name_registered_claims_and_label_not_run():
    facts = _load("modelsaar_site_facts_cov3", "site/facts.py")
    claims = _claims()
    with_notes = [r for r in facts.SUPPORT if r.get("note_claims")]
    assert with_notes
    unknown = [(r["item"][:50], i) for r in with_notes for i in r["note_claims"] if i not in claims]
    assert unknown == []
    unlabelled = [
        r["item"][:50]
        for r in with_notes
        if r["evidence"] != "not-run" and any(claims[i]["status"] == "NOT RUN" for i in r["note_claims"]) and "NOT RUN" not in r["note"]
    ]
    assert unlabelled == []
    # every Platform row and every row this order changed names the claims behind its note
    assert all(r.get("note_claims") for r in facts.SUPPORT if r["kind"] == "Platform" or r.get("claim") in {"F01", "F02", "F03"})


def test_launch_drafts_cite_the_release_claim_wherever_they_state_the_current_release():
    facts = _load("modelsaar_site_facts_cov4", "site/facts.py")
    version = re.escape(facts.PYPI_VERSION)
    bad = []
    for path in sorted((ROOT / "site/launch").glob("*.md")):
        for n, unit, _ in md_units(path.read_text(encoding="utf-8")):
            if re.search(rf"(?<![\d.]){version}(?![\d])", unit) and "<!-- claim: H01s -->" not in unit:
                bad.append(f"{path.name}:{n}")
    assert bad == []


# ---- Phase 1 onboarding docs (WO 1.13) ------------------------------------------------------------------------
ONBOARDING_DOCS = ["docs/installation.md", "docs/release.md"]
PHASE1 = re.compile(
    r"trust.loopback|loopback-trusted|\bHomebrew\b|\bwinget\b|\bbrew\b|github-release|SHA256SUMS|packaging/"
)
PHASE1_IDS = {f"T{n:02d}" for n in range(1, 11)}


def test_the_phase_1_detector_flags_an_untagged_statement():
    text = (
        "Intro.\n\n"
        "* Homebrew templates exist.\n"
        "* winget too. <!-- claim: T07 -->\n"
        "* `serve --trust-loopback` applies it once.\n\n"
        "| step | `github-release` drafts it |\n"
    )
    assert untagged_md(text, PHASE1) == [
        "3: * Homebrew templates exist.",
        "5: * `serve --trust-loopback` applies it once.",
        "7: | step | `github-release` drafts it |",
    ]
    nr = {"T06": {"status": "NOT RUN"}}
    assert not_run_without_label("* No brew run. <!-- claim: T06 -->\n", nr) == ["1: * No brew run. <!-- claim: T06 -->"]
    assert not_run_without_label("* No brew run: NOT RUN. <!-- claim: T06 -->\n", nr) == []


def test_onboarding_docs_tag_phase_1_statements_with_registered_claims():
    claims = _claims()
    cited: dict[str, set[str]] = {}
    for f in ONBOARDING_DOCS:
        text = (ROOT / f).read_text(encoding="utf-8")
        assert untagged_md(text, PHASE1) == [], f
        ids = set(MD_CLAIM.findall(text))
        assert ids <= set(claims), (f, sorted(ids - set(claims)))
        assert not_run_without_label(text, claims) == [], f
        cited[f] = ids
    for cid in sorted(PHASE1_IDS):
        assert claims[cid]["origin"] == "WO 1.13 supplemental", cid
        for page in claims[cid]["pages"]:
            assert cid in cited[page], f"{cid} is registered for {page} but not cited there"
    assert set().union(*cited.values()) & {c for c in claims if c.startswith("T")} == PHASE1_IDS


PHASE2_DOCS = ["docs/evaluation-suite2.md", "docs/evaluation.md"]
PHASE2_IDS = {f"EV{n:02d}" for n in range(1, 14)}


def _section(text: str, heading: str) -> str:
    start = text.index(heading + "\n")
    nxt = text.find("\n## ", start + 1)
    return text[start : nxt if nxt != -1 else len(text)]


def test_phase_2_docs_tag_their_statements_with_registered_simulated_or_not_run_claims():
    claims = _claims()
    cited: dict[str, set[str]] = {}
    for f in PHASE2_DOCS:
        text = (ROOT / f).read_text(encoding="utf-8")
        ids = set(MD_CLAIM.findall(text))
        assert ids <= set(claims), (f, sorted(ids - set(claims)))
        assert not_run_without_label(text, claims) == [], f
        cited[f] = ids
    section = _section((ROOT / "docs/evaluation-suite2.md").read_text(encoding="utf-8"), "## Phase 2 claims")
    items = [u for _, u, _ in md_units(section) if u.lstrip().startswith("* ")]
    assert len(items) == len(PHASE2_IDS)
    # Every unit of the section but its one introductory paragraph is a statement and must carry a claim comment.
    untagged = untagged_md(section, re.compile(r"\S"))
    assert len(untagged) == 1 and "Each statement below is registered" in untagged[0], untagged
    assert [u for u in items if not MD_CLAIM.search(u)] == []
    assert set(MD_CLAIM.findall(section)) == PHASE2_IDS
    for cid in sorted(PHASE2_IDS):
        c = claims[cid]
        assert c["origin"] == "WO 2.10 supplemental", cid
        assert c["status"] in ("fixture", "NOT RUN"), cid
        assert not any(p.startswith("docs/live-runs") for p in c.get("evidence") or []), cid
        if c["status"] == "fixture":
            assert c["tests"], cid
        for page in c["pages"]:
            assert cid in cited[page], f"{cid} is registered for {page} but not cited there"
    assert {cid for cid in PHASE2_IDS if claims[cid]["status"] == "NOT RUN"} == {"EV12", "EV13"}
    # Both directions, per page: every EV id registered for a page is cited there, and every EV id cited on a page
    # is registered for it.
    for f in PHASE2_DOCS:
        registered = {cid for cid in PHASE2_IDS if f in claims[cid]["pages"]}
        assert cited[f] & PHASE2_IDS == registered, (f, sorted(registered ^ (cited[f] & PHASE2_IDS)))
    assert {cid for cid in PHASE2_IDS if "docs/evaluation.md" in claims[cid]["pages"]} == {
        "EV03", "EV06", "EV08", "EV09", "EV10", "EV11", "EV12", "EV13"
    }
    # The Phase 2 sections of docs/evaluation.md each cite the rows for what they state.
    evaluation = (ROOT / "docs/evaluation.md").read_text(encoding="utf-8")
    for heading, ids in {
        "## Statistics (WO 2.7)": {"EV09", "EV13"},
        "## Strongest single-model baseline (WO 2.8)": {"EV10", "EV12"},
        "## Reproducible Markdown and HTML report (WO 2.9)": {"EV03", "EV08", "EV11", "EV12"},
    }.items():
        assert set(MD_CLAIM.findall(_section(evaluation, heading))) == ids, heading


# ---- Phase 3 closeout (WO 3.9) ---------------------------------------------------------------------------------
PHASE3_DOCS = [
    "docs/lifecycle.md",
    "docs/routing.md",
    "docs/clients/claude-code.md",
    "docs/clients/cursor.md",
    "docs/clients/cline.md",
    "docs/clients/opencode.md",
]
PHASE3_IDS = {f"VC{n:02d}" for n in range(1, 12)}
HTML_CLAIM = re.compile(r'data-claim="(\w+)"')


def test_phase_3_docs_and_integrations_cite_exactly_their_registered_claims():
    claims = _claims()
    cited: dict[str, set[str]] = {}
    for f in PHASE3_DOCS:
        text = (ROOT / f).read_text(encoding="utf-8")
        ids = set(MD_CLAIM.findall(text))
        assert ids <= set(claims), (f, sorted(ids - set(claims)))
        assert not_run_without_label(text, claims) == [], f
        cited[f] = ids
    cited["/integrations/"] = set(HTML_CLAIM.findall((ROOT / "site/content/integrations.html").read_text(encoding="utf-8")))
    for cid in sorted(PHASE3_IDS):
        c = claims[cid]
        assert c["origin"] == "WO 3.9 supplemental", cid
        assert c["status"] in ("fixture", "NOT RUN"), cid
        assert not c.get("evidence"), f"{cid}: no Phase 3 row rests on a live run"
        if c["status"] == "fixture":
            assert c["tests"], cid
        else:
            assert not c["tests"], cid
    assert {cid for cid in PHASE3_IDS if claims[cid]["status"] == "NOT RUN"} == {"VC04", "VC10", "VC11"}
    # Both directions, per page: every VC id registered for a page is cited there, and every VC id cited there is
    # registered for it.
    for page, ids in cited.items():
        registered = {cid for cid in PHASE3_IDS if page in claims[cid]["pages"]}
        assert ids & PHASE3_IDS == registered, (page, sorted(registered ^ (ids & PHASE3_IDS)))
    # Real use stays NOT RUN for every Phase 3 client, the Cursor protocol gap is labelled, and Claude Code's
    # adaptive-thinking risk is stated where the claim is shown.
    assert set(claims["VC10"]["pages"]) == {"docs/clients/claude-code.md", "docs/clients/cursor.md", "docs/clients/cline.md", "docs/clients/opencode.md", "/integrations/"}
    integrations = (ROOT / "site/content/integrations.html").read_text(encoding="utf-8")
    assert re.search(r'<span data-claim="VC11">NOT RUN: a Cursor-shaped protocol test', integrations)
    assert re.search(r'<span data-claim="VC10">NOT RUN: a real Claude Code session\. [^<]*adaptive thinking[^<]*ModelSaar refuses', integrations)


# ---- Phase 4 closeout (WO 4.8) ---------------------------------------------------------------------------------
PHASE4_DOCS = ["docs/privacy.md", "docs/routing.md"]
PHASE4_IDS = {f"CB{n:02d}" for n in range(1, 9)}


def test_phase_4_docs_and_privacy_page_cite_exactly_their_registered_claims():
    claims = _claims()
    cited: dict[str, set[str]] = {}
    for f in PHASE4_DOCS:
        text = (ROOT / f).read_text(encoding="utf-8")
        ids = set(MD_CLAIM.findall(text))
        assert ids <= set(claims), (f, sorted(ids - set(claims)))
        assert not_run_without_label(text, claims) == [], f
        cited[f] = ids
    privacy = (ROOT / "site/content/privacy.html").read_text(encoding="utf-8")
    cited["/privacy/"] = set(HTML_CLAIM.findall(privacy))
    for cid in sorted(PHASE4_IDS):
        c = claims[cid]
        assert c["origin"] == "WO 4.8 supplemental", cid
        assert c["status"] in ("fixture", "NOT RUN"), cid
        assert not c.get("evidence"), f"{cid}: no Phase 4 row rests on a live run"
        if c["status"] == "fixture":
            assert c["tests"], cid
        else:
            assert not c["tests"], cid
    assert {cid for cid in PHASE4_IDS if claims[cid]["status"] == "NOT RUN"} == {"CB07", "CB08"}
    # Both directions, per page: every CB id registered for a page is cited there, and every CB id cited there is
    # registered for it.
    for page, ids in cited.items():
        registered = {cid for cid in PHASE4_IDS if page in claims[cid]["pages"]}
        assert ids & PHASE4_IDS == registered, (page, sorted(registered ^ (ids & PHASE4_IDS)))
    # "local_only is the default" comes first: before any burst-mode statement in each burst section, and a real
    # provider is labelled NOT RUN wherever burst mode is described.
    burst_li = re.search(r"<li><strong>Cloud burst is opt-in and off by default\.</strong>(.*?)</li>", privacy, re.S)
    assert burst_li and burst_li.group(1).lstrip().startswith('<span data-claim="CB01">Under the default <code>local_only</code>')
    assert '<span data-claim="CB07">NOT RUN: use with a real cloud provider' in burst_li.group(1)
    # The site states the ADR-002 predicate precisely (CB02): cloud only when every local candidate is H or B, or the
    # alias has no local or remote member; Q or O keeps the request local; these turns never escalate. The broad
    # wording that would let an O-class candidate permit cloud must not come back on the page or in the privacy doc.
    cb02 = re.search(r'<span data-claim="CB02">(.*?)</span>(?=\s*<span data-claim="CB03">)', burst_li.group(1), re.S)
    assert cb02, "the CB02 statement is on the privacy page"
    for phrase in (
        "only when every local candidate is hard-ineligible", "<code>unsupported</code> or <code>unknown</code>",
        "too little context", "a measured estimate beyond the remaining time budget", "an admission wait that reached it",
        "the alias names no local or remote member", "Any local candidate that qualifies, or is excluded for another reason",
        "disabled", "unhealthy", "memory admission", "keeps the request local",
        "Tool follow-ups, continuations, pinned sessions and requests already dispatched locally never escalate",
    ):
        assert phrase in cb02.group(1), phrase
    for f in ("site/content/privacy.html", "docs/privacy.md"):
        assert "no local deployment that can serve it" not in (ROOT / f).read_text(encoding="utf-8"), f
    for f, heading in (("docs/privacy.md", "## Local-first cloud burst (opt-in)"), ("docs/routing.md", "### Cloud escalation (`local_first_burst`, opt-in)")):
        section = (ROOT / f).read_text(encoding="utf-8").split(heading, 1)[1]
        assert section.lstrip().startswith("`local_only` is the default"), f
        assert "<!-- claim: CB07 -->" in section and "NOT RUN" in section, f


# ---- Phase 5 closeout (WO 5.9) ---------------------------------------------------------------------------------
PHASE5_DOCS = ["docs/audit-export.md", "docs/tray.md", "docs/installation.md"]
PHASE5_IDS = {f"AE{n:02d}" for n in range(1, 5)} | {f"UI{n:02d}" for n in range(1, 7)}
PHASE5_SECTIONS = {
    "docs/audit-export.md": "## Using it (Phase 5 summary)",
    "docs/tray.md": "## Using it (Phase 5 summary)",
    "docs/installation.md": "## Optional tray companion and audit export",
}


def test_phase_5_docs_cite_exactly_their_registered_claims_and_label_not_run():
    claims = _claims()
    cited: dict[str, set[str]] = {}
    for f in PHASE5_DOCS:
        text = (ROOT / f).read_text(encoding="utf-8")
        ids = set(MD_CLAIM.findall(text))
        assert ids <= set(claims), (f, sorted(ids - set(claims)))
        assert not_run_without_label(text, claims) == [], f
        cited[f] = ids
        # Every statement of the Phase 5 summary section carries a claim comment.
        section = text.split(PHASE5_SECTIONS[f], 1)[1].split("\n## ", 1)[0]
        assert md_units(section), f
        assert untagged_md(section, re.compile(r"\S")) == [], f
    for cid in sorted(PHASE5_IDS):
        c = claims[cid]
        assert c["origin"] == "WO 5.9 supplemental", cid
        assert c["status"] in ("fixture", "NOT RUN"), cid
        assert not c.get("evidence"), f"{cid}: no Phase 5 row rests on a live run"
        if c["status"] == "fixture":
            assert c["tests"], cid
        else:
            assert not c["tests"], cid
        # The GUI smoke test is skipped where the extra is absent, so it never backs a fixture claim.
        assert not any("test_tray_gui_smoke" in t for t in c["tests"]), cid
    assert {cid for cid in PHASE5_IDS if claims[cid]["status"] == "NOT RUN"} == {"AE04", "UI05", "UI06"}
    # Both directions, per page: every AE/UI id registered for a page is cited there, and every one cited there is
    # registered for it.
    for page, ids in cited.items():
        registered = {cid for cid in PHASE5_IDS if page in claims[cid]["pages"]}
        assert ids & PHASE5_IDS == registered, (page, sorted(registered ^ (ids & PHASE5_IDS)))
    # Every desktop platform of the tray stays NOT RUN until a run is recorded.
    tray = (ROOT / "docs/tray.md").read_text(encoding="utf-8")
    matrix = tray.split("## 4. Platform matrix", 1)[1].split("\n## ", 1)[0]
    rows = [u for _, u, row in md_units(matrix) if row]
    assert len(rows) == 4 and all(r.rstrip().endswith("| **NOT RUN** |") for r in rows), rows
