#!/usr/bin/env python3
"""Static checks for the built site (run after `python site/build.py`).

    python site/check_site.py [site/dist]

Checks: every internal link and asset resolves; exactly one <h1>, a <title>, a description and a
canonical on every page; JSON-LD parses; the sitemap lists every indexable page and only those; robots
and 404 exist; no placeholder text; the installer embeds the pinned SHA and passes `sh -n`; the
commands the pages show match site/facts.py; the CLI commands mentioned in copy exist in the real CLI;
no page contradicts the recorded release state (stale "nothing is published" claims); the claim registry
(site/claims.json) cites only existing evidence paths, every `fixture` claim cites a test node, every
data-claim id on a page is in the registry and every NOT RUN claim on a page shows a visible "NOT RUN" label.
Exit 1 on any failure. This is the durable regression check for the website.
"""

from __future__ import annotations

import html as _html
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "site"))
import claim_registry  # noqa: E402
import facts  # noqa: E402

DIST = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "site/dist"
errors: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)


class Scan(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []
        self.assets: list[str] = []
        self.h1 = 0
        self.title = ""
        self.in_title = False
        self.desc = False
        self.canonical = ""
        self.jsonld: list[str] = []
        self._in_ld = False
        self._buf = ""
        self.imgs_without_alt = 0

    def handle_starttag(self, tag, attrs):  # type: ignore[no-untyped-def]
        a = dict(attrs)
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag in ("img", "script", "link") and (a.get("src") or a.get("href")):
            if tag == "link" and a.get("rel") == "canonical":
                self.canonical = a["href"]
            elif tag == "link" and a.get("rel") in ("stylesheet", "icon", "apple-touch-icon", "preload", "sitemap"):
                self.assets.append(a["href"])
            elif tag != "link":
                self.assets.append(a.get("src") or a.get("href"))
        if tag == "img" and "alt" not in a:
            self.imgs_without_alt += 1
        if tag == "h1":
            self.h1 += 1
        if tag == "title":
            self.in_title = True
        if tag == "meta" and a.get("name") == "description" and a.get("content"):
            self.desc = True
        if tag == "script" and a.get("type") == "application/ld+json":
            self._in_ld = True
            self._buf = ""

    def handle_endtag(self, tag):  # type: ignore[no-untyped-def]
        if tag == "title":
            self.in_title = False
        if tag == "script" and self._in_ld:
            self.jsonld.append(self._buf)
            self._in_ld = False

    def handle_data(self, data):  # type: ignore[no-untyped-def]
        if self.in_title:
            self.title += data
        if self._in_ld:
            self._buf += data


def resolve(href: str, page: Path) -> Path | None:
    href = href.split("#", 1)[0].split("?", 1)[0]
    if not href or href.startswith(("http:", "https:", "mailto:")):
        return None
    if href.startswith("/"):
        p = DIST / href.lstrip("/")
    else:
        p = page.parent / href
    if href.endswith("/"):
        p = p / "index.html"
    return p


pages = sorted(DIST.rglob("*.html"))
if not pages:
    err(f"no pages in {DIST}")
site_paths: set[str] = set()
for page in pages:
    text = page.read_text(encoding="utf-8")
    rel = "/" + str(page.relative_to(DIST)).replace("index.html", "")
    site_paths.add(rel)
    s = Scan()
    s.feed(text)
    if s.h1 != 1:
        err(f"{rel}: {s.h1} <h1> elements (want 1)")
    if not s.title.strip():
        err(f"{rel}: missing <title>")
    if not s.desc:
        err(f"{rel}: missing meta description")
    if not s.canonical.startswith(facts.REPO_URL.split("//")[0] + "//"):
        err(f"{rel}: canonical not absolute ({s.canonical!r})")
    if "TODO" in text or re.search(r"\{\{\s", text):
        err(f"{rel}: placeholder text left in page")
    # The public site must not expose the owner's inference host or any key: Tailscale CGNAT addresses
    # (100.64.0.0/10), LAN addresses and ModelSaar/OpenAI-style key literals are refused.
    leak = re.search(
        r"\b(?:100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}"  # 100.64.0.0/10 (Tailscale CGNAT)
        r"|10\.\d{1,3}\.\d{1,3}"  # 10.0.0.0/8
        r"|192\.168\.\d{1,3}"  # 192.168.0.0/16
        r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}"  # 172.16.0.0/12
        r"|169\.254\.\d{1,3})"  # 169.254.0.0/16 (link-local)
        r"\.\d{1,3}\b"
        r"|\b(ms[ka]|sk)-[A-Za-z0-9]{24,}\b|\bmsk_[A-Za-z0-9]{16,}\b|\bmsa_[A-Za-z0-9]{16,}\b",
        text,
    )
    if leak:
        err(f"{rel}: private host address or key literal in page ({leak.group(0)})")
    if s.imgs_without_alt:
        err(f"{rel}: {s.imgs_without_alt} <img> without alt")
    for ld in s.jsonld:
        try:
            json.loads(ld)
        except ValueError as e:
            err(f"{rel}: invalid JSON-LD ({e})")
    for href in s.links + s.assets:
        p = resolve(href, page)
        if p is not None and not p.exists():
            err(f"{rel}: broken link/asset {href}")
    # external links must be absolute http(s) or mailto; relative protocol links are not allowed
    for href in s.links:
        if href.startswith("//"):
            err(f"{rel}: protocol-relative link {href}")

# claim registry: evidence exists, fixture claims name a test, pages reference only registered claims and
# label NOT RUN claims visibly (site/claim_registry.py holds the checks; tests/test_site_claims.py covers them)
try:
    claims = claim_registry.load()
except (OSError, ValueError, KeyError) as e:
    claims = []
    err(f"claim registry {claim_registry.REGISTRY.relative_to(ROOT)} unreadable: {e}")
for e in claim_registry.validate_registry(claims, ROOT):
    err(f"claim registry: {e}")
for e in claim_registry.validate_pages({"/" + str(p.relative_to(DIST)): p.read_text(encoding="utf-8") for p in pages}, claims):
    err(e)

# sitemap / robots / 404
sm = DIST / "sitemap.xml"
if not sm.exists():
    err("sitemap.xml missing")
else:
    try:
        tree = ET.parse(sm)
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = [u.find("s:loc", ns).text for u in tree.getroot().findall("s:url", ns)]  # type: ignore[union-attr]
        mods = [u.find("s:lastmod", ns) for u in tree.getroot().findall("s:url", ns)]
        if any(m is None or not re.match(r"\d{4}-\d{2}-\d{2}", m.text or "") for m in mods):
            err("sitemap: a url lacks a valid lastmod")
        listed = {loc.replace("https://modelsaar.com", "") for loc in locs}
        indexable = {p for p in site_paths if not p.startswith("/404")}
        if listed != indexable:
            err(f"sitemap mismatch: missing {sorted(indexable - listed)}, extra {sorted(listed - indexable)}")
        if any("/modelsaar/" in loc for loc in locs):
            err("sitemap: contains preview base path")
    except ET.ParseError as e:
        err(f"sitemap.xml invalid: {e}")
if not (DIST / "robots.txt").exists():
    err("robots.txt missing")
if not (DIST / "404.html").exists():
    err("404.html missing")
if not (DIST / "llms.txt").exists():
    err("llms.txt missing")
for asset in ("assets/og.png", "assets/favicon.svg", "assets/site.css", "assets/site.js", "assets/where-it-fits.svg"):
    if not (DIST / asset).exists():
        err(f"asset missing: {asset}")

# installer
inst = DIST / "install.sh"
if not inst.exists():
    err("install.sh missing")
else:
    t = inst.read_text(encoding="utf-8")
    if "__PINNED_SHA__" in t or facts.INSTALL_SHA not in t:
        err("install.sh does not embed the pinned SHA")
    if subprocess.run(["sh", "-n", str(inst)], capture_output=True).returncode != 0:
        err("install.sh fails `sh -n`")
    if not re.fullmatch(r"[0-9a-f]{40}", facts.INSTALL_SHA):
        err("facts.INSTALL_SHA is not a full 40-hex SHA")

# commands shown on pages must be the ones in facts (no drift) and name real CLI subcommands
home = (DIST / "index.html").read_text(encoding="utf-8")
gs = (DIST / "get-started/index.html").read_text(encoding="utf-8")
def shown(c: str, text: str) -> bool:
    return c in text or _html.escape(c) in text


for c in (facts.INSTALL_ONE_LINER, facts.FIRST_USE_CHECK):
    if not shown(c, home) or not shown(c, gs):
        err(f"command not shown on home/get-started: {c}")
if not shown(facts.FIRST_USE, home):
    err(f"command not shown on home: {facts.FIRST_USE}")
for c in facts.install_cmds().values():
    if not shown(c, gs):
        err(f"manual install command not shown on get-started: {c}")
# CLI help and test discovery must use the source tree being published.
source_env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
help_out = subprocess.run([sys.executable, "-m", "modelsaar.cli", "--help"], capture_output=True, text=True, cwd=ROOT, env=source_env).stdout
subs = set(re.findall(r"\{([a-z0-9,-]+)\}", help_out)[0].split(",")) if "{" in help_out else set()
mentioned = set(re.findall(r"modelsaar (init|serve|test|doctor|probe|discover|explain|decisions|status|client-config|keys|config|eval|demo|uninstall)\b", home + gs))
for m in mentioned - subs:
    err(f"copy mentions `modelsaar {m}` which the CLI does not have")
# a literal shell substitution is not a value a person can paste into a GUI field
for name, page in (("home", home), ("get-started", gs)):
    if re.search(r"API key:\s*\$\(", _html.unescape(page)):
        err(f"{name}: an API key field shows a shell substitution instead of the printed value")
if "client-config open-webui | " in _html.unescape(home + gs):
    err("client-config alternatives are written as a shell pipeline")
for c in facts.CLIENT_CONFIG_COMMANDS.values():
    if not shown(c, gs):
        err(f"client command not shown on get-started: {c}")
# Current-state claims must not contradict the published release. Once a version tag and a PyPI version are
# recorded in facts, no page, llms.txt or the installer may still say (in the present tense) that nothing is
# tagged or published, or that the installer predates released features. Dated history is exempt by page
# (the changelog and the review/progress records), not by phrase.
# The old status phrase, assembled from two parts so that this file does not itself contain it: the acceptance grep
# for it over site/ must find only the dated history lines of the launch drafts.
_DEV_PREVIEW = "development" + " preview"
STALE_CLAIMS = (
    "no stable release", "no release has been tagged", "no package is published", "no pypi package is published",
    "no package or image is published", "is published yet", "not published yet", "still predates",
    "installer pin is unchanged", "installer still pins", "remain separate owner decisions", "remains a separate owner decision",
    "pinned candidate commit", "pins one candidate commit", "newer candidate commit", "staged candidate",
    "the released ollama embedding path accepts text", "on main the conversations api exists as an opt-in",
    "the one place where the gateway keeps prompts and answers at rest",
    # protocol surfaces that exist since 0.2 must not be described as missing
    "anthropic messages return an explicit 501", "anthropic messages (explicit 501)", "returns 501 for /v1/responses",
    "which modelsaar does not implement", "ocr and decision-model pipelines not implemented", "not run with a real model or a real agent client",
    # the opt-in response store exists since 0.2
    "there is no response store",
    # the stale status banner, in both known wordings and with an em dash, an en dash or a hyphen, and the bare status
    *(f"{_DEV_PREVIEW} {dash} {rest}no stable release yet" for dash in ("\u2014", "\u2013", "-") for rest in ("", "open source, ")),
    _DEV_PREVIEW,
)
# The same banner however it is spaced or dashed (checked on whitespace-normalised, lower-cased text).
STALE_PATTERNS = (re.compile(_DEV_PREVIEW + r"\s*[\u2014\u2013-]\s*(open source,\s*)?no stable release yet"),)
DATED_HISTORY = ("changelog", "review-", "progress", "verification-report", "backlog")
if getattr(facts, "STABLE_TAG", "") and getattr(facts, "PYPI_VERSION", ""):
    def _plain(text: str) -> str:
        return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", text))).lower()
    targets = [f for f in sorted(DIST.rglob("*.html")) if not any(h in f.relative_to(DIST).as_posix() for h in DATED_HISTORY)]
    targets += [DIST / "llms.txt", DIST / "install.sh"]
    for f in targets:
        if not f.exists():
            continue
        body = _plain(f.read_text(encoding="utf-8"))
        for phrase in STALE_CLAIMS:
            if phrase in body:
                k = body.index(phrase)
                err(f"stale release claim in {f.relative_to(DIST)}: \"{phrase}\" (…{body[max(0, k - 60):k + len(phrase) + 40]}…)")
        for pattern in STALE_PATTERNS:
            for m in pattern.finditer(body):
                err(f"stale release claim in {f.relative_to(DIST)}: \"{m.group(0)}\"")
    llms = (DIST / "llms.txt").read_text(encoding="utf-8") if (DIST / "llms.txt").exists() else ""
    for must in (facts.STABLE_TAG, f"modelsaar=={facts.PYPI_VERSION}", facts.STABLE_COMMIT):
        if must not in llms:
            err(f"llms.txt does not state {must}")
    if f"modelsaar=={facts.PYPI_VERSION}" not in gs:
        err("get-started does not show the PyPI install command for the recorded version")
# The recorded release versus the source tree the site is built from. While they differ (between a release
# preparation and the post-tag update of facts.py), every page that sends a reader to the installer must say
# which version the installer provides; once they are equal that note must be gone. Either way the notes of
# the source version exist, the home page links to them, and the recorded release facts agree with each other.
notes_page = DIST / facts.SOURCE_NOTES_PATH.strip("/") / "index.html"
if not notes_page.exists():
    err(f"no release notes page for the source version {facts.SOURCE_VERSION} ({facts.SOURCE_NOTES_PATH})")
if facts.SOURCE_NOTES_PATH not in home:
    err(f"home does not link the notes of the source version ({facts.SOURCE_NOTES_PATH})")
if facts.STABLE_TAG != f"v{facts.PYPI_VERSION}" or not facts.VERSION_STRING.startswith(facts.PYPI_VERSION):
    err(f"release facts disagree: STABLE_TAG={facts.STABLE_TAG}, PYPI_VERSION={facts.PYPI_VERSION}, VERSION_STRING={facts.VERSION_STRING!r}")
for name, page in (("home", home), ("get-started", gs)):
    has_gap = 'id="release-gap"' in page
    if has_gap == facts.SOURCE_IS_RELEASED:
        err(f"{name}: the release-in-progress note is {'shown although' if has_gap else 'missing although'} the source is {facts.SOURCE_VERSION} and the recorded release is {facts.PYPI_VERSION}")
    if not facts.SOURCE_IS_RELEASED and (facts.SOURCE_VERSION not in page or facts.PYPI_VERSION not in page):
        err(f"{name}: the release-in-progress note does not name both versions")
if not facts.SOURCE_IS_RELEASED and f"modelsaar=={facts.SOURCE_VERSION}" in home + gs:
    err(f"a site page shows an install command for {facts.SOURCE_VERSION}, which the release facts do not record as published")
# The production example is published without anything that identifies the machine or the conversation.
ex = facts.PRODUCTION_EXAMPLE
if ex["chosen"] is not None and ex["chosen"] not in [c_["label"] for c_ in ex["candidates"]]:
    err("PRODUCTION_EXAMPLE.chosen is not one of its candidates")
figure = re.search(r'<figure class="decision real".*?</figure>', home, re.S)
if not figure:
    err("home: the real-request figure is missing")
elif re.search(r"req_[0-9a-z]|\b[a-z0-9-]+\.(?:ts\.net|local|lan|internal)\b|https?://(?!www\.rfc-editor\.org/)", figure.group(0)):
    err("home: the real-request figure contains a request id, a host name or a link other than the RFC Editor's")
elif "not a measurement of answer quality" not in figure.group(0) or "does not check citations" not in figure.group(0):
    err("home: the real-request figure lost its label")
# test counts quoted on the site must equal what pytest collects at this revision
collect = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-m", "not live", "-p", "no:cacheprovider", "-o", "addopts="],
                         capture_output=True, text=True, cwd=ROOT, env=source_env)
if collect.returncode:
    err("pytest collection failed:\n" + (collect.stdout + collect.stderr)[-1500:])
m_total = re.search(r"(\d+) tests? collected", collect.stdout + collect.stderr)
if not m_total or int(m_total.group(1)) != facts.TEST_COUNTS.total:
    err(f"facts.TEST_COUNTS.total={facts.TEST_COUNTS.total} but pytest collects {m_total.group(1) if m_total else '?'} tests")

if errors:
    print("\n".join(f"FAIL {e}" for e in errors))
    sys.exit(1)
print(f"ok: {len(pages)} pages, sitemap/robots/404/llms.txt present, installer pinned to {facts.INSTALL_SHA[:12]}, {len(mentioned)} CLI subcommands verified")
