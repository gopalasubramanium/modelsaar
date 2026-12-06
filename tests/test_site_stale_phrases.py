"""Stale status and protocol phrases must not come back into the site's sources.

* The old status banner ("Development preview — no stable release yet", and the variant with "open source,")
  must not appear in any text file under ``site/`` (built output in ``site/dist/`` excepted), however it is
  spaced or dashed.
* "development preview" must not appear in the sources the site is rendered from. In the unbuilt launch drafts
  it may appear only on a line that is explicitly dated history ("At the time of writing (October 2026) …").
* Responses and Messages are supported, and the opt-in response store exists: blanket "returns 501" phrasing
  about those protocols, and "no response store", must not appear in the rendered sources, the README,
  ``docs/protocols.md`` or ``docs/clients/``. A 501 statement is kept only for a named sub-route.

The detectors are exercised on in-memory text first, so a detector that matches nothing cannot pass silently.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"

_DASHES = "‐‑‒–—―−"
BANNER = re.compile(r"development preview\s*-\s*(open source,\s*)?no stable release yet")
DEV_PREVIEW = re.compile(r"development preview")
DATED = re.compile(
    r"at the time of writing \((?:january|february|march|april|may|june|july|august|september|october|november|december) 20\d\d\)"
)
PROTOCOL_501 = re.compile(r"(responses|messages)[^.]{0,40}\b501\b|explicit 501")
# A 501 statement may stay when it names the sub-route it is about.
SUB_ROUTE = re.compile(r"count_tokens|batches|/cancel|input_items|/v1/responses/\{id\}|/v1/completions|/v1/conversations")
NO_STORE = re.compile(r"no response store")

RENDERED = [SITE / "content", SITE / "facts.py", SITE / "components.py", SITE / "static", SITE / "assets"]
LAUNCH = SITE / "launch"
PROTOCOL_SOURCES = [*RENDERED, ROOT / "README.md", ROOT / "docs/protocols.md", ROOT / "docs/clients"]


def normalise(text: str) -> str:
    """Lower case, every dash variant as a hyphen, every run of whitespace as one space."""
    text = text.lower()
    for dash in _DASHES:
        text = text.replace(dash, "-")
    return re.sub(r"\s+", " ", text)


def banner_hits(files: dict[str, str]) -> list[str]:
    return [name for name, text in sorted(files.items()) if BANNER.search(normalise(text))]


def dev_preview_hits(files: dict[str, str], *, dated_lines_allowed: bool) -> list[str]:
    hits = []
    for name, text in sorted(files.items()):
        for n, line in enumerate(text.splitlines(), 1):
            norm = normalise(line)
            if DEV_PREVIEW.search(norm) and not (dated_lines_allowed and DATED.search(norm)):
                hits.append(f"{name}:{n}")
    return hits


def protocol_hits(files: dict[str, str]) -> list[str]:
    hits = []
    for name, text in sorted(files.items()):
        for n, line in enumerate(text.splitlines(), 1):
            norm = normalise(line)
            if NO_STORE.search(norm):
                hits.append(f"{name}:{n}: no response store")
            if PROTOCOL_501.search(norm) and not SUB_ROUTE.search(norm):
                hits.append(f"{name}:{n}: protocol 501 without a named sub-route")
    return hits


def _text_files(*roots: Path) -> dict[str, str]:
    """Readable text files under the given paths: never the built site, caches or Finder metadata."""
    out: dict[str, str] = {}
    for root in roots:
        candidates = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
        for path in candidates:
            rel = path.relative_to(ROOT)
            if rel.parts[:2] == ("site", "dist") or "__pycache__" in rel.parts or path.name == ".DS_Store":
                continue
            try:
                out[rel.as_posix()] = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
    return out


# ---- the detectors, on in-memory text --------------------------------------------------------------------
BANNERS = [
    f"Development preview {dash} {rest}no stable release yet"
    for rest in ("", "open source, ")
    for dash in ("—", "–", "-")
]


@pytest.mark.parametrize("banner", BANNERS)
def test_the_banner_detector_catches_each_wording_and_dash(banner: str):
    assert len(BANNERS) == 6
    page = f"<p class=\"status\">{banner}</p>"
    assert banner_hits({"site/content/home.html": page}) == ["site/content/home.html"]
    spaced = banner.replace(" ", "\n  ", 2)
    assert banner_hits({"site/static/llms.txt": spaced}) == ["site/static/llms.txt"]
    assert dev_preview_hits({"site/facts.py": banner}, dated_lines_allowed=False) == ["site/facts.py:1"]


def test_the_banner_detector_ignores_the_current_status():
    assert banner_hits({"site/content/home.html": "Stable release v1.2.0 · open source"}) == []


def test_launch_drafts_allow_only_dated_history():
    drafts = {
        "site/launch/a.md": "At the time of writing (October 2026) the status was development preview.\n",
        "site/launch/b.md": "Status: development preview, no release yet.\n",
        "site/launch/c.md": "Development preview (written in October).\n",
    }
    assert dev_preview_hits(drafts, dated_lines_allowed=True) == ["site/launch/b.md:1", "site/launch/c.md:1"]


@pytest.mark.parametrize(
    "line",
    [
        "The Responses and Messages endpoints return 501.",
        "Anthropic Messages return an explicit 501.",
        "POST /v1/responses answers 501 Not Implemented.",
        "Responses (explicit 501).",
        "Messages: 501",
    ],
)
def test_the_protocol_detector_catches_blanket_501(line: str):
    assert protocol_hits({"README.md": line}) == ["README.md:1: protocol 501 without a named sub-route"]


def test_the_protocol_detector_catches_no_response_store():
    line = "`store=True` is refused with 400 — there is no response store."
    assert protocol_hits({"docs/clients/sdk-protocols.md": line}) == ["docs/clients/sdk-protocols.md:1: no response store"]


def test_the_protocol_detector_keeps_named_sub_routes():
    lines = {
        "docs/protocols.md": (
            "| `POST /v1/messages/count_tokens`, `POST /v1/messages/batches` | **501 `unsupported_protocol`** |\n"
            "| `GET /v1/responses/{id}` | **501** while the response store is off |\n"
            "| `POST /v1/responses/{id}/cancel`, `GET /v1/responses/{id}/input_items` | **501** |\n"
        )
    }
    assert protocol_hits(lines) == []


# ---- the repository ------------------------------------------------------------------------------------------
def test_no_banner_anywhere_under_site():
    files = _text_files(SITE)
    assert files
    assert banner_hits(files) == []


def test_rendered_sources_never_say_development_preview():
    assert dev_preview_hits(_text_files(*RENDERED), dated_lines_allowed=False) == []


def test_launch_drafts_mention_development_preview_only_as_dated_history():
    drafts = _text_files(LAUNCH)
    assert drafts
    assert dev_preview_hits(drafts, dated_lines_allowed=True) == []


def test_protocol_sources_have_no_blanket_501_and_no_missing_store_claim():
    files = _text_files(*PROTOCOL_SOURCES)
    assert "README.md" in files and "docs/protocols.md" in files
    assert protocol_hits(files) == []
