"""The site claim registry (site/claims.json) and its checks.

Every claim the site, README and docs make about ModelSaar has one entry, mapped from the evidence table in
docs/site-claims.md. An entry has an id, the pages it appears on, a status (``fixture``, ``live`` or
``NOT RUN``), the test node ids behind it and the repository paths of any other evidence.

This module uses the standard library only, so the checks run without the site's ``markdown`` dependency:
``site/check_site.py`` applies them to the built pages and ``tests/test_site_claims.py`` exercises them on
small fixtures.
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "site/claims.json"
STATUSES = ("fixture", "live", "NOT RUN")
NOT_RUN = "NOT RUN"
NOT_RUN_LABEL = '<span class="evidence not-run claim-not-run">NOT RUN</span>'

_NODE = re.compile(r"^(tests/[\w/]+\.py)::(\w+)(\[[^\]]+\])?$")


def load(path: Path = REGISTRY) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data["claims"])


def by_id(claims: list[dict]) -> dict[str, dict]:
    return {c["id"]: c for c in claims if isinstance(c, dict) and isinstance(c.get("id"), str)}


def validate_registry(claims: list[dict], root: Path = ROOT) -> list[str]:
    """Problems with the registry itself: status, missing evidence paths, fixture claims without a test node."""
    errors: list[str] = []
    seen: set[str] = set()
    for i, c in enumerate(claims):
        cid = c.get("id") if isinstance(c, dict) else None
        if not isinstance(cid, str) or not cid:
            errors.append(f"registry entry {i} has no id")
            continue
        if cid in seen:
            errors.append(f"{cid}: duplicate registry id")
        seen.add(cid)
        status = c.get("status")
        if status not in STATUSES:
            errors.append(f"{cid}: status {status!r} is not one of {', '.join(STATUSES)}")
        if not c.get("pages"):
            errors.append(f"{cid}: names no page")
        tests = c.get("tests") or []
        evidence = c.get("evidence") or []
        for path in evidence:
            if not (root / path).exists():
                errors.append(f"{cid}: evidence path {path} does not exist")
        for node in tests:
            m = _NODE.match(node)
            if not m:
                errors.append(f"{cid}: {node!r} is not a test node id (tests/<file>.py::<test>)")
                continue
            test_file = root / m.group(1)
            if not test_file.is_file():
                errors.append(f"{cid}: evidence path {m.group(1)} does not exist")
            elif not re.search(rf"^(?:async )?def {re.escape(m.group(2))}\(", test_file.read_text(encoding="utf-8"), re.M):
                errors.append(f"{cid}: {m.group(1)} defines no test {m.group(2)}")
        if status == "fixture" and not tests:
            errors.append(f"{cid}: marked fixture but cites no test node id")
        if status == "live" and not any(p.startswith("docs/live-runs") for p in evidence):
            errors.append(f"{cid}: marked live but cites no docs/live-runs record")
    return errors


class _ClaimScan(HTMLParser):
    """Collects each element carrying data-claim and the text a reader would see inside it."""

    _VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
    _INVISIBLE = {"script", "style", "template", "noscript"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[dict] = []
        self._stack: list[tuple[str, int | None, bool]] = []  # (tag, index into found, hides content)

    def _hidden(self) -> bool:
        return any(h for _, _, h in self._stack)

    def handle_starttag(self, tag, attrs):  # type: ignore[no-untyped-def]
        a = dict(attrs)
        style = (a.get("style") or "").replace(" ", "").lower()
        hides = (
            tag in self._INVISIBLE
            or "hidden" in a
            or a.get("aria-hidden") == "true"
            or "display:none" in style
            or "visibility:hidden" in style
        )
        idx = None
        if "data-claim" in a:
            self.found.append({"id": (a.get("data-claim") or "").strip(), "tag": tag, "text": "", "hidden": self._hidden() or hides, "class": a.get("class") or ""})
            idx = len(self.found) - 1
        if tag in self._VOID:
            return
        self._stack.append((tag, idx, hides))

    def handle_startendtag(self, tag, attrs):  # type: ignore[no-untyped-def]
        a = dict(attrs)
        if "data-claim" in a:
            self.found.append({"id": (a.get("data-claim") or "").strip(), "tag": tag, "text": "", "hidden": self._hidden(), "class": a.get("class") or ""})

    def handle_endtag(self, tag):  # type: ignore[no-untyped-def]
        for k in range(len(self._stack) - 1, -1, -1):
            if self._stack[k][0] == tag:
                del self._stack[k:]
                return

    def handle_data(self, data):  # type: ignore[no-untyped-def]
        if self._hidden():
            return
        for _, idx, _ in self._stack:
            if idx is not None:
                self.found[idx]["text"] += data


def page_claims(html_text: str) -> list[dict]:
    """Every element with a data-claim attribute: its id, tag, visible text and whether it is hidden."""
    scan = _ClaimScan()
    scan.feed(html_text)
    scan.close()
    return scan.found


# An evidence badge (class "evidence live" or "evidence fixture", as rendered by components.support_matrix) states a
# status; it may not state more than the registry entry it names.
_BADGE_STATUS = {"live": "live", "fixture": "fixture"}


def validate_pages(pages: dict[str, str], claims: list[dict]) -> list[str]:
    """Problems with claim references in pages: unknown ids, NOT RUN claims shown without a visible label, and
    evidence badges that state a higher status than their registry entry."""
    known = by_id(claims)
    errors: list[str] = []
    for name, text in sorted(pages.items()):
        for el in page_claims(text):
            cid = el["id"]
            entry = known.get(cid)
            if entry is None:
                errors.append(f'{name}: data-claim="{cid}" has no entry in the claim registry')
                continue
            if entry.get("status") == NOT_RUN and not el["hidden"] and NOT_RUN not in re.sub(r"\s+", " ", el["text"]):
                errors.append(f'{name}: data-claim="{cid}" is NOT RUN but the element shows no visible "NOT RUN" label')
            classes = el.get("class", "").split()
            if "evidence" in classes:
                for cls, shown in _BADGE_STATUS.items():
                    if cls in classes and entry.get("status") != shown:
                        errors.append(f'{name}: data-claim="{cid}" is shown as {shown} but its registry status is {entry.get("status")}')
    return errors


def render_not_run_labels(html_text: str, claims: list[dict]) -> str:
    """Prefix the content of every element tagged with a NOT RUN claim with a visible NOT RUN label.

    An element that already shows "NOT RUN" is left alone, so rendering twice changes nothing.
    """
    known = by_id(claims)
    tag_re = re.compile(r'<([a-zA-Z][\w-]*)\b[^<>]*?\bdata-claim=(["\'])\s*([^"\']+?)\s*\2[^<>]*>')
    matches = list(tag_re.finditer(html_text))
    scanned = page_claims(html_text)
    # The parser and the pattern see the same tags in the same order unless a tag-like string sits inside a
    # script or comment; only then is the per-element "already labelled" check limited to the label itself.
    shown = [NOT_RUN in el["text"] for el in scanned] if len(scanned) == len(matches) else [False] * len(matches)
    out, last = [], 0
    for m, already in zip(matches, shown, strict=True):
        tag, cid = m.group(1).lower(), m.group(3)
        out.append(html_text[last:m.end()])
        last = m.end()
        if tag in _ClaimScan._VOID or already or known.get(cid, {}).get("status") != NOT_RUN:
            continue
        if html_text[m.end():].lstrip().startswith(NOT_RUN_LABEL):
            continue
        out.append(NOT_RUN_LABEL + " ")
    out.append(html_text[last:])
    return "".join(out)
