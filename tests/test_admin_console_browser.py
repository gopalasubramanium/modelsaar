"""The admin console in a real browser (Chromium through Playwright).

What only a browser can show: the key stays in the tab, nothing is loaded from or sent to another origin,
the strict content-security policy is not violated, values chosen by clients are rendered as text, the
three views work by keyboard and at phone width, and the settings flow is preview → explicit apply → undo.
With ``--axe`` available (``AXE_PATH`` or node_modules/axe-core) every view is also checked for serious
accessibility violations, in light and dark.

Skipped when Playwright or a Chromium is not installed — unless ``MODELSAAR_REQUIRE_BROWSER=1`` (CI), where
a missing browser is a failure, not a skip.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from test_admin_console import CODER, SCOUT, SECRET, TOOLS, ask, measure, start

from modelsaar import admin_console as ac
from modelsaar.config import load_config
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

REQUIRED = os.environ.get("MODELSAAR_REQUIRE_BROWSER") == "1"
XSS = '<img src=x onerror="window.__xss=1"><script>window.__xss=1</script>'
COMMIT = "1b28303fd58c20e1f325e647679624aebb50943f"
VIEWPORTS = [(320, 640), (390, 800), (768, 900), (1280, 900)]


def _missing(why: str):
    if REQUIRED:
        pytest.fail(f"a browser is required here (MODELSAAR_REQUIRE_BROWSER=1) but {why}")
    pytest.skip(why)


@pytest.fixture(scope="module")
def chromium():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        _missing("Playwright is not installed (pip install playwright && playwright install chromium)")
    pw = sync_playwright().start()
    browser, errors = None, []
    for kwargs in ({}, {"channel": "chrome"}, {"executable_path": os.environ.get("MODELSAAR_CHROME", "/usr/bin/google-chrome")}):
        try:
            browser = pw.chromium.launch(args=["--no-sandbox"], **kwargs)
            break
        except Exception as e:  # noqa: BLE001 - try the next way to find a Chromium
            errors.append(str(e).splitlines()[0][:120])
    if browser is None:
        pw.stop()
        _missing("no Chromium could be started: " + " | ".join(errors))
    yield browser
    browser.close()
    pw.stop()


@pytest.fixture(scope="module")
def console():
    """One gateway with a little history: ordinary requests, a research request with imported counts, a tool
    call, a refusal, a record from an older version, and one whose client-chosen strings are markup."""
    backend = FakeBackend([
        FakeModel("coder:32b", ["completion", "tools"], 32768, parameter_size="32B", loaded=True),
        FakeModel("scout:14b", ["completion", "tools"], 32768, parameter_size="14B", loaded=True),
    ])  # fmt: skip
    backend.start()
    g = start(backend)
    measure(g, CODER, 4, 85)
    measure(g, SCOUT, 19, 92)
    g.refresh()
    # What production shows: a full commit and a long configuration path, the two longest unbreakable
    # strings on the dashboard and the settings page.
    real_revision = ac.revision_info
    ac.revision_info = lambda: {"version": real_revision()["version"], "commit": COMMIT, "basis": "installed by pip from the canonical repository's archive of this commit (the URL pip recorded names the full SHA)"}
    ids = {
        "chat": ask(g, "hello there"),
        "coding": ask(g, "Fix the bug in utils.py and add a unit test"),
        "tools": ask(g, "what is the weather", tools=TOOLS),
        "research": ask(g, "do deep web research on Bitcoin"),
    }
    r = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}]})
    ids["refused"] = r.json()["error"]["modelsaar"]["request_id"]
    g.router.store.save_decision("req_markup", {
        "request_id": "req_markup", "created_at": time.time(), "requested_model": XSS, "chosen": XSS, "outcome": XSS, "reasons": [XSS], "evidence": XSS,
        "requirements": {"primary_task": XSS, "signals": [XSS], "tasks": {XSS: 1}},
        "candidates": [{"deployment": XSS, "quality": 0.5, "evidence": XSS, "notes": [XSS], "research": {"status": XSS, "why": XSS}}],
        "exclusions": {XSS: [XSS]}, "response": {"form": "complete", "tool_calls": 1, "tool_names": [XSS]}, "outcome_detail": XSS,
    })  # fmt: skip
    g.router.store.save_decision("req_legacy", {"request_id": "req_legacy", "created_at": time.time() - 7200, "requested_model": "auto", "chosen": "ollama/old:7b", "outcome": "completed_legacy"})
    yield g, ids
    ac.revision_info = real_revision
    g.gw.stop()
    backend.stop()


def wait(page, expression: str, timeout: float = 10.0) -> None:
    """Poll a JavaScript expression until it is truthy. (Playwright's own wait_for_function evaluates its
    string inside the page with eval, which the console's content-security policy rightly refuses.)"""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if page.evaluate(expression):
            return
        page.wait_for_timeout(25)
    raise AssertionError(f"still false after {timeout}s: {expression}")


# Statuses the tests provoke on purpose (a wrong key, an unknown id, an invalid value, a conflict). Chromium
# logs every failed fetch on the console; anything else there — a 5xx, a script error, a CSP report — is a defect.
EXPECTED = tuple(f"the server responded with a status of {code} " for code in (400, 403, 404, 409))


class Tab:
    """A page plus everything that would betray a problem: console errors, CSP violations, failed or
    foreign requests."""

    def __init__(self, context, base):
        self.base, self.problems, self.requests = base, [], []
        self.page = context.new_page()
        self.page.add_init_script("document.addEventListener('securitypolicyviolation', e => console.error('CSP violation: ' + e.violatedDirective + ' ' + e.blockedURI))")
        self.page.on("console", lambda m: self.problems.append(f"console {m.type}: {m.text}") if m.type == "error" else None)
        self.page.on("pageerror", lambda e: self.problems.append(f"page error: {e}"))
        self.page.on("request", lambda r: self.requests.append(r))
        self.page.on("dialog", lambda d: (self.problems.append("a dialog opened: " + d.message), d.dismiss()))

    def open(self, key=None, hash_=""):
        self.page.goto(self.base + "/admin/ui" + hash_)
        if key:
            self.page.fill("#key", key)
            self.page.click("#signin-form button[type=submit]")
            self.page.wait_for_selector("#nav:not([hidden])")
        return self.page

    def go(self, hash_, wait):
        self.page.evaluate("h => { location.hash = h }", hash_)
        self.page.wait_for_selector(wait)
        return self.page


@pytest.fixture
def tab(chromium, console):
    g, _ = console
    ctx = chromium.new_context(viewport={"width": 1280, "height": 900})
    t = Tab(ctx, g.url)
    yield t
    foreign = [r.url for r in t.requests if not r.url.startswith(g.url) and not r.url.startswith("data:")]
    ctx.close()
    real = [p for p in t.problems if not any(e in p for e in EXPECTED)]
    assert real == [], real
    assert foreign == [], f"the console talked to another origin: {foreign}"


def test_the_key_lives_in_the_tab_and_travels_in_a_header_only(tab, console, chromium):
    g, _ = console
    page = tab.open()
    assert page.is_visible("#signin") and not page.is_visible("#nav") and page.evaluate("document.activeElement.id") == "key"
    page.fill("#key", "msa_not-the-key")
    page.click("#signin-form button[type=submit]")
    wait(page, "document.querySelector('#key-error').textContent.length > 0")
    assert "not accepted" in page.text_content("#key-error") and page.evaluate("sessionStorage.length") == 0 and page.is_visible("#signin")
    page.fill("#key", g.admin_key)
    page.press("#key", "Enter")
    page.wait_for_selector("#dash-body .card")
    assert page.evaluate("sessionStorage.getItem('modelsaar_admin_key')") == g.admin_key
    assert page.evaluate("localStorage.length") == 0 and page.evaluate("document.cookie") == "" and page.context.cookies() == []
    assert page.input_value("#key") == "" and g.admin_key not in page.content(), "the key is not left in the page"
    assert g.admin_key not in page.url
    calls = [r for r in tab.requests if "/admin/console/" in r.url]
    assert calls and all(r.headers.get("authorization") == "Bearer " + g.admin_key for r in calls[1:]) and all("cookie" not in r.headers for r in calls)
    assert all(g.admin_key not in r.url for r in tab.requests)
    # Same tab, reload: still signed in. Another tab of the same browser: not signed in.
    page.reload()
    page.wait_for_selector("#dash-body .card")
    other = page.context.new_page()
    other.goto(g.url + "/admin/ui#/settings")
    other.wait_for_selector("#signin:not([hidden])")
    assert other.evaluate("sessionStorage.length") == 0 and not other.is_visible("#view-settings")
    other.close()
    # Forget key: gone from the tab, and the views with it.
    page.click("#signout")
    assert page.is_visible("#signin") and page.evaluate("sessionStorage.length") == 0 and not page.is_visible("#view-dashboard")
    page.reload()
    assert page.is_visible("#signin")


def test_a_key_that_stops_working_returns_to_sign_in(tab, console):
    g, _ = console
    page = tab.open(g.admin_key)
    page.evaluate("sessionStorage.setItem('modelsaar_admin_key', 'msa_revoked')")
    page.reload()
    page.wait_for_selector("#signin:not([hidden])")
    assert "not accepted" in page.text_content("#key-error") and page.evaluate("sessionStorage.length") == 0


def test_dashboard_shows_health_build_traffic_and_deployments(tab, console):
    g, _ = console
    page = tab.open(g.admin_key)
    page.wait_for_selector("#dash-body .card")
    body = page.inner_text("#dash-body")
    assert "Healthy" in body and "2 of 2 generative deployments are healthy" in body and "no inference is run to check health" in body
    assert "Running build" in body and COMMIT in body and "canonical repository's archive" in body
    assert "Requests in the last 24 hours" in body and "Refused before dispatch" in body and "Answered" in body
    assert "searched 19/20, claims 92/100, joint 0.874" in body and "other tasks: prior (assumption) operator" in body and "32,768 tokens" in body and "0 of 2 busy" in body
    assert SECRET not in page.content()
    widths = page.eval_on_selector_all("#dash-body .bars .fill", "els => els.map(e => e.getBoundingClientRect().width)")
    assert widths and max(widths) > 20, "the bars are drawn"
    # The window is the operator's choice, and the request says which.
    with page.expect_request(lambda r: "dashboard?window=1h" in r.url):
        page.check("#dash-window input[value='1h']", force=True)
    wait(page, "document.querySelector('#dash-body h2:nth-of-type(1), #dash-body').innerText.includes('last hour')")
    page.click("details:has-text('What these figures cover') summary")
    assert "Records are kept for 7 days" in page.inner_text("#dash-body") and "reset on restart" in page.inner_text("#dash-body")
    assert page.get_attribute("#nav a[data-view=dashboard]", "aria-current") == "page" and page.title().startswith("Dashboard")


def test_requests_can_be_listed_filtered_looked_up_and_explained(tab, console):
    g, ids = console
    page = tab.open(g.admin_key)
    page.click("#nav a[data-view=requests]")
    page.wait_for_selector("#req-table tbody tr th a")
    assert page.evaluate("document.activeElement.id") == "req-h", "focus moves to the view's heading"
    rows = page.locator("#req-table tbody tr")
    assert rows.count() == 7 and "newest first" in page.inner_text("#req-coverage") and "routing metadata only" in page.inner_text("#req-coverage")
    # Filter on the server: refused only.
    page.select_option("#f-class", "refused")
    with page.expect_request(lambda r: "class=refused" in r.url):
        page.click("#filters button[type=submit]")
    wait(page, "document.querySelectorAll('#req-table tbody tr').length === 1")
    assert ids["refused"] in page.inner_text("#req-table tbody") and "no_eligible" in page.inner_text("#req-table tbody")
    page.click("#f-clear")
    wait(page, "document.querySelectorAll('#req-table tbody tr').length === 7")
    page.fill("#f-task", "research")
    page.press("#f-task", "Enter")
    wait(page, "document.querySelectorAll('#req-table tbody tr').length === 1")
    # Open it: an explanation in sentences, with every number's kind named.
    page.click("#req-table tbody tr th a")
    page.wait_for_selector("#detail-h")
    assert page.evaluate("document.activeElement.id") == "detail-h" and ids["research"] in page.url
    text = page.inner_text("#req-detail")
    assert f"auto → {SCOUT} · answered" in text and "Why this deployment" in text and "a fresh web search was executed in 19 of 20" in text
    assert "ModelSaar did not check the citations of this answer, and never does." in text and "Research trial counts (imported by the operator)" in text
    assert "4 of 20 (20 %)" in text and "92 of 100 (92 %)" in text and "0.874 — product of rates" in text
    assert "The answer contains no structured tool call" in text and "Alternatives that qualified (1)" in text and "Not eligible (0)" in text
    assert page.locator("#req-detail .cand.chosen .kind.measured").count() == 1 and page.locator("#req-detail .kind.estimate").count() >= 2
    page.click("#req-detail details:has-text('Raw record') summary")
    assert json.loads(page.inner_text("#req-detail details:has-text('Raw record') pre"))["request_id"] == ids["research"]
    page.click("#req-detail a.back")
    page.wait_for_selector("#req-list:not([hidden])")
    # Lookup by id; the tool-call answer is described as exactly that.
    page.fill("#lookup-id", ids["tools"])
    page.press("#lookup-id", "Enter")
    page.wait_for_selector("#detail-h")
    assert "The answer contains 1 structured tool call(s) (web_search)." in page.inner_text("#req-detail")
    assert "prior (assumption)" in page.inner_text("#req-detail .cand.chosen")
    # An id that does not exist: a clear message and a way back.
    page.goto(g.url + "/admin/ui#/requests/req_nope")
    page.wait_for_selector("#req-detail .notice.bad")
    assert "kept for 7 days" in page.inner_text("#req-detail") and page.is_visible("#req-detail a.back")
    # A record from an older version opens too, and claims nothing it does not have.
    page.goto(g.url + "/admin/ui#/requests/req_legacy")
    page.wait_for_selector("#detail-h")
    text = page.inner_text("#req-detail")
    assert "completed_legacy" in text and "Other" in text and "No timing was recorded" in text and "structured tool call" not in text


def test_strings_chosen_by_clients_are_shown_as_text_never_run(tab, console):
    g, _ = console
    page = tab.open(g.admin_key)
    page.goto(g.url + "/admin/ui#/requests")
    page.wait_for_selector("#req-table tbody tr th a")
    assert "<img src=x" in page.inner_text("#req-table tbody"), "the markup is visible as text in the list"
    page.goto(g.url + "/admin/ui#/requests/req_markup")
    page.wait_for_selector("#detail-h")
    page.click("#req-detail details:has-text('Raw record') summary")
    assert page.inner_text("#req-detail").count("<img src=x") >= 6
    assert page.evaluate("window.__xss") is None and page.locator("#main img, #main script").count() == 0


def test_the_dry_run_explains_a_body_without_sending_it(tab, console):
    g, _ = console
    before = len(g.router.store.recent_decisions(100))
    page = tab.open(g.admin_key, "#/requests")
    page.wait_for_selector("#req-table tbody tr")
    page.click("#dry summary")
    page.fill("#dry-body", "{not json")
    page.click("#dry-form button[type=submit]")
    assert "not valid JSON" in page.inner_text("#dry-error")
    page.fill("#dry-body", json.dumps({"model": "auto", "messages": [{"role": "user", "content": "do deep web research on Bitcoin"}]}))
    page.click("#dry-form button[type=submit]")
    page.wait_for_selector("#detail-h")
    text = page.inner_text("#req-detail")
    assert "Dry run: this is what routing would do" in text and "no model, no tokenizer endpoint and no classifier was asked" in text and f"auto → {SCOUT} · dry run" in text
    assert len(g.router.store.recent_decisions(100)) == before
    # Plain words are enough: they are sent as a user message to the alias auto.
    page.click("#req-detail a.back")
    page.wait_for_selector("#req-list:not([hidden])")
    if not page.evaluate("document.querySelector('#dry').open"):
        page.click("#dry summary")
    page.fill("#dry-body", "do deep web research on Bitcoin")
    page.click("#dry-form button[type=submit]")
    page.wait_for_selector("#detail-h")
    assert f"auto → {SCOUT} · dry run" in page.inner_text("#req-detail") and len(g.router.store.recent_decisions(100)) == before


def test_settings_preview_apply_and_undo(tab, console):
    g, _ = console
    path = g.tmp / "config.yaml"
    page = tab.open(g.admin_key, "#/settings")
    page.wait_for_selector("#set-form")
    text = page.inner_text("#set-body")
    assert "same as the file on disk" in text and "no restart is needed" in text and "Comments in config.yaml are not preserved" in text
    assert SECRET not in page.content() and "[set — not shown]" in page.content()
    mode = page.locator("[data-key='routing.load.mode']")
    assert mode.input_value() == "observe" and page.locator("#set-form [data-key]").count() >= 11
    # Every control has a label and a description.
    assert page.eval_on_selector_all("#set-form [data-key]", "els => els.every(e => document.querySelector(`label[for='${e.id}']`) && document.getElementById(e.getAttribute('aria-describedby')))")
    # Nothing changed yet: preview says so and asks the server nothing.
    page.click("#set-form button[type=submit]")
    assert "Nothing is changed yet" in page.inner_text("#set-error")
    # A value the server refuses: named, and nothing applied.
    page.fill("[data-key='routing.load.max_quality_drop']", "3")
    page.click("#set-form button[type=submit]")
    wait(page, "document.querySelector('#set-error').textContent.includes('must be between 0 and 1')")
    page.fill("[data-key='routing.load.max_quality_drop']", "0.05")
    # A real change: marked, previewed, and only then applicable.
    mode.select_option("prefer")
    page.fill("[data-key='routing.load.min_gain_ms']", "400")
    assert page.locator(".field.changed").count() == 2 and "Running value: observe" in page.inner_text(".field.changed >> nth=0")
    before = path.read_text()
    page.click("#set-form button[type=submit]")
    page.wait_for_selector("#apply")
    assert page.evaluate("document.activeElement.id") == "preview-h"
    prev = page.inner_text("#preview-card")
    assert "nothing has been changed yet" in prev and "observe" in prev and "prefer" in prev and "routing.load.mode" in prev and "may now go to a deployment of comparable quality" in prev
    assert path.read_text() == before and g.router.cfg.routing.load.mode == "observe", "a preview writes nothing"
    # Editing after a preview withdraws it: what is applied is always what was last previewed.
    page.fill("[data-key='routing.load.min_gain_ms']", "500")
    assert page.locator("#apply").count() == 0
    page.click("#set-form button[type=submit]")
    page.wait_for_selector("#apply")
    assert page.inner_text("#apply") == "Apply 2 changes"
    page.click("#apply")
    page.wait_for_selector("#set-body .notice.ok")
    assert "Applied 2 changes" in page.inner_text("#set-body .notice.ok") and "no restart is needed" in page.inner_text("#set-body .notice.ok")
    assert g.router.cfg.routing.load.mode == "prefer" and g.router.cfg.routing.load.min_gain_ms == 500.0
    on_disk = load_config(path)
    assert on_disk.routing.load.mode == "prefer" and on_disk.config_hash == g.router.cfg.config_hash and len(list(g.tmp.glob("config.yaml.bak-*"))) == 1
    assert page.locator("[data-key='routing.load.mode']").input_value() == "prefer"
    assert "Load-aware selection: observe → prefer" in page.inner_text("#set-body")
    # Undo asks first.
    page.click("#undo")
    assert "Undo will set these back" in page.inner_text("#undo-box") and g.router.cfg.routing.load.mode == "prefer"
    page.click("#undo-confirm")
    wait(page, "document.querySelector('#set-body .notice.ok') && document.querySelector('#set-body .notice.ok').textContent.startsWith('Undone')")
    assert g.router.cfg.routing.load.mode == "observe" and load_config(path).routing.load.min_gain_ms == 250.0
    assert page.locator("[data-key='routing.load.mode']").input_value() == "observe"


def test_a_preview_can_compare_a_sample_request_under_both_settings(tab, console):
    g, _ = console
    stored, cfg = len(g.router.store.recent_decisions(100)), g.router.cfg
    page = tab.open(g.admin_key, "#/settings")
    page.wait_for_selector("#set-form")
    page.uncheck("[data-key='routing.research.detect']")
    page.click("#sample summary")
    page.fill("#sample-body", "{not json")
    page.click("#set-form button[type=submit]")
    assert "sample request is not valid JSON" in page.inner_text("#set-error") and page.locator("#apply").count() == 0
    page.fill("#sample-body", "do deep web research on Bitcoin")
    page.click("#set-form button[type=submit]")
    page.wait_for_selector("#sample-result")
    text = page.inner_text("#sample-result")
    assert f"This sample would go to {SCOUT} now and to {CODER} with the change." in text and "different deployment" in text
    assert "Running settings" in text and "Proposed settings" in text and "a fresh web search was executed in 19 of 20" in text
    assert "no model, no tokenizer endpoint and no classifier was asked" in text and "running configuration" in page.inner_text("#sample-help")
    assert g.router.cfg is cfg and cfg.routing.research.detect is True and len(g.router.store.recent_decisions(100)) == stored
    assert page.is_enabled("#apply"), "the sample is information; applying is still a separate, explicit step"
    # Changing the sample withdraws the preview, like changing a setting does.
    page.fill("#sample-body", "hello")
    assert page.locator("#apply").count() == 0


def test_a_change_made_elsewhere_is_noticed_instead_of_overwritten(tab, console):
    g, _ = console
    page = tab.open(g.admin_key, "#/settings")
    page.wait_for_selector("#set-form")
    page.select_option("[data-key='routing.default_profile']", "fast")
    page.click("#set-form button[type=submit]")
    page.wait_for_selector("#apply")
    # Meanwhile another admin applies something.
    r = g.admin.post("/admin/console/settings/apply", json={"changes": {"routing.replica_scheduling": "least_loaded"}, "base_hash": g.router.cfg.config_hash, "confirm": True})
    assert r.status_code == 200
    page.click("#apply")
    page.wait_for_selector("#set-message.warn")
    assert "changed since this preview" in page.inner_text("#set-message") and "Nothing was applied" in page.inner_text("#set-message")
    assert page.evaluate("document.activeElement.id") == "set-message" and g.router.cfg.routing.default_profile == "quality"
    wait(page, "document.querySelector(\"[data-key='routing.replica_scheduling']\").value === 'least_loaded'")
    g.admin.post("/admin/console/settings/undo", json={"base_hash": g.router.cfg.config_hash, "confirm": True})


def test_the_console_works_from_the_keyboard(tab, console):
    g, _ = console
    page = tab.open(g.admin_key)
    page.wait_for_selector("#dash-body .card")
    page.reload()
    page.wait_for_selector("#dash-body .card")
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.className") == "skip", "the first stop is the skip link"
    page.keyboard.press("Enter")
    assert page.evaluate("location.hash") == "#main"
    page.goto(g.url + "/admin/ui#/dashboard")
    page.focus("#nav a[data-view=requests]")
    outline = page.evaluate("getComputedStyle(document.activeElement).outlineStyle")
    assert outline != "none", "keyboard focus is visible"
    page.keyboard.press("Enter")
    page.wait_for_selector("#req-table tbody tr th a")
    assert page.get_attribute("#nav a[data-view=requests]", "aria-current") == "page" and page.get_attribute("#nav a[data-view=dashboard]", "aria-current") is None
    page.focus("#req-table tbody tr th a")
    page.keyboard.press("Enter")
    page.wait_for_selector("#detail-h")
    page.focus("#req-detail details summary")
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.parentElement.open") is True
    # Scrollable regions can be reached and scrolled without a mouse.
    assert page.eval_on_selector_all(".table-wrap", "els => els.length > 0 && els.every(e => e.tabIndex === 0 && e.getAttribute('role') === 'region' && !!(e.getAttribute('aria-label') || e.getAttribute('aria-labelledby')))")


@pytest.mark.parametrize("width, height", VIEWPORTS)
def test_no_view_overflows_from_phone_to_desktop(chromium, console, width, height):
    g, ids = console
    ctx = chromium.new_context(viewport={"width": width, "height": height})
    t = Tab(ctx, g.url)
    try:
        page = t.open(g.admin_key)
        for hash_, wait in (("#/dashboard", "#dash-body .card"), ("#/requests", "#req-table tbody tr"), (f"#/requests/{ids['research']}", "#detail-h"), ("#/settings", "#set-form")):
            t.go(hash_, wait)
            over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert over <= 1, f"{hash_} overflows by {over}px at {width}px"
            if hash_ == "#/settings":  # with a preview and a sample comparison open: the widest the page gets
                page.select_option("[data-key='routing.load.mode']", "prefer")
                page.click("#sample summary")
                page.fill("#sample-body", "do deep web research on Bitcoin")
                page.click("#set-form button[type=submit]")
                page.wait_for_selector("#sample-result")
                assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 1, f"settings preview overflows at {width}px"
            wide = page.evaluate(
                "() => [...document.querySelectorAll('main *')].filter(e => !e.closest('.table-wrap, pre') && e.getBoundingClientRect().right > document.documentElement.clientWidth + 1).map(e => e.tagName + '.' + e.className).slice(0, 5)"
            )
            assert wide == [], f"{hash_} at {width}px: wider than the viewport: {wide}"
            cards = page.evaluate("() => [...document.querySelectorAll('main .card')].map(e => Math.round(e.getBoundingClientRect().right)).filter(r => r > document.documentElement.clientWidth)")
            assert cards == [], f"{hash_} at {width}px: cards extend to {cards}"
        t.go("#/requests", "#req-table tbody tr")
        stacked = page.evaluate("getComputedStyle(document.querySelector('#req-table tbody tr')).display") == "block"
        assert stacked == (width <= 760), "the requests table is one card per row on a phone, a table otherwise"
        if stacked:
            assert page.eval_on_selector("#req-table tbody td", "e => getComputedStyle(e, '::before').content").strip('"').startswith("Time"), "each cell names its column"
        assert [p for p in t.problems if not any(e in p for e in EXPECTED)] == []
    finally:
        ctx.close()


def test_text_can_be_doubled_without_losing_anything(chromium, console):
    g, _ = console
    ctx = chromium.new_context(viewport={"width": 1280, "height": 900})
    t = Tab(ctx, g.url)
    try:
        page = t.open(g.admin_key)
        for hash_, wait in (("#/dashboard", "#dash-body .card"), ("#/requests", "#req-table tbody tr"), ("#/settings", "#set-form")):
            t.go(hash_, wait)
            page.evaluate("document.documentElement.style.fontSize = '200%'")
            assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 1, hash_
            clipped = page.evaluate("() => [...document.querySelectorAll('main button, main .pill, main label, nav a')].filter(e => e.scrollWidth > e.clientWidth + 2 && getComputedStyle(e).overflow !== 'visible').length")
            assert clipped == 0, hash_
    finally:
        ctx.close()


# Contrast of an element's text against the first opaque background behind it, as rendered right now
# (WCAG relative luminance), and whether the element declares a transition.
CONTRAST_JS = """
(sel) => {
  const lum = (c) => { const v = c.map((x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); }); return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
  const rgba = (s) => { const m = s.match(/[\\d.]+/g).map(Number); return m.length > 3 ? m : m.concat([1]); };
  return [...document.querySelectorAll(sel)].filter((e) => e.offsetParent !== null).map((e) => {
    const cs = getComputedStyle(e);
    let bg = null;
    for (let n = e; n && !bg; n = n.parentElement) { const b = rgba(getComputedStyle(n).backgroundColor); if (b[3] === 1) bg = b; else if (b[3] !== 0) return { text: e.textContent.trim().slice(0, 30), ratio: 0, why: 'translucent background' }; }
    bg = bg || [255, 255, 255, 1];
    const a = lum(rgba(cs.color)), b = lum(bg);
    return { text: e.textContent.trim().slice(0, 30), ratio: Math.round(100 * (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)) / 100, filter: cs.filter, moving: cs.transitionDuration.split(',').some((d) => parseFloat(d) > 0) };
  });
}
"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_links_and_buttons_keep_their_contrast_in_every_state_and_while_navigating(chromium, console, scheme):
    """The current-page link swaps text and background colour. Sampled immediately after each navigation
    (no settling time), hovered and focused, and for visited links, every link and button stays at 4.5:1
    or better — and nothing in the console animates between states."""
    g, ids = console
    ctx = chromium.new_context(viewport={"width": 1280, "height": 900}, color_scheme=scheme)
    t = Tab(ctx, g.url)

    def low(sel, when):
        found = t.page.evaluate(CONTRAST_JS, sel)
        assert found, f"nothing matched {sel} ({when})"
        bad = [f for f in found if f["ratio"] < 4.5 or f.get("moving")]
        assert bad == [], f"{scheme}, {when}: {bad}"

    try:
        page = t.open(g.admin_key)
        page.wait_for_selector("#dash-body .card")
        for view in ("requests", "settings", "dashboard", "requests"):
            # Measured right after the click, with no settling time; "moving" flags any declared transition.
            page.click(f"#nav a[data-view={view}]")
            page.wait_for_selector(f"#nav a[data-view={view}][aria-current=page]")
            low("#nav a, #signout", f"immediately after going to {view}")
            for other in ("dashboard", "requests", "settings"):
                page.hover(f"#nav a[data-view={other}]")
                low(f"#nav a[data-view={other}]", f"{other} hovered while on {view}")
                page.focus(f"#nav a[data-view={other}]")
                low(f"#nav a[data-view={other}]", f"{other} focused while on {view}")
            page.mouse.move(0, 0)
        # Every nav link has been visited by now; so have request links after opening one.
        page.wait_for_selector("#req-table tbody tr th a")
        page.click("#req-table tbody tr th a")
        page.wait_for_selector("#detail-h")
        low("#req-detail a.back, #nav a", "on a request (the back link shares the list's address)")
        page.hover("#req-detail a.back")
        low("#req-detail a.back", "back link hovered")
        page.click("#req-detail a.back")
        page.wait_for_selector("#req-table tbody tr th a")
        low("#req-table tbody a, #nav a", "list with a visited request link")
        # Buttons: resting, hovered, and the primary and danger kinds on the settings page.
        low("#view-requests button:not(:disabled)", "requests buttons")
        for b in page.locator("#view-requests button:visible:not(:disabled)").all():
            b.hover()
            low("#view-requests button:not(:disabled)", "a requests button hovered")
        t.go("#/settings", "#set-form")
        page.select_option("[data-key='routing.load.mode']", "prefer")
        page.click("#set-form button[type=submit]")
        page.wait_for_selector("#apply")
        for sel in ("#apply", "#set-form button[type=submit]", "#preview-card button:not(.primary)"):
            low(sel, f"{sel} resting")
            page.hover(sel)
            low(sel, f"{sel} hovered")
        page.click("#apply")
        page.wait_for_selector("#undo")
        low("#undo", "undo (danger) resting")
        page.hover("#undo")
        low("#undo", "undo (danger) hovered")
        page.click("#undo")
        page.click("#undo-confirm")
        page.wait_for_selector("#set-message")
        moving = page.evaluate("() => [...document.querySelectorAll('*')].filter((e) => getComputedStyle(e).transitionDuration.split(',').some((d) => parseFloat(d) > 0) || getComputedStyle(e).animationName !== 'none').map((e) => e.tagName + '.' + e.className).slice(0, 5)")
        assert moving == [], f"nothing animates between states: {moving}"
    finally:
        ctx.close()


def _axe_source() -> str | None:
    for p in (os.environ.get("AXE_PATH"), "node_modules/axe-core/axe.min.js", "/tmp/node_modules/axe-core/axe.min.js"):
        if p and Path(p).is_file():
            return Path(p).read_text(encoding="utf-8")
    return None


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_no_serious_accessibility_violations_in_any_view(chromium, console, scheme):
    axe = _axe_source()
    if axe is None:
        _missing("axe-core is not available (npm install --no-save axe-core, or set AXE_PATH)")
    g, ids = console
    # axe is injected by the test; the page's policy rightly forbids that, so this context bypasses it.
    ctx = chromium.new_context(viewport={"width": 1280, "height": 900}, color_scheme=scheme, bypass_csp=True)
    t = Tab(ctx, g.url)
    try:
        page = t.open()
        states = [("sign-in", None, "#signin:not([hidden])")]
        states += [("dashboard", "#/dashboard", "#dash-body .card"), ("requests", "#/requests", "#req-table tbody tr th a"), ("detail", f"#/requests/{ids['research']}", "#detail-h"), ("settings", "#/settings", "#set-form")]
        for name, hash_, wait in states:
            if hash_ == "#/dashboard":
                page.fill("#key", g.admin_key)
                page.click("#signin-form button[type=submit]")
            if hash_:
                t.go(hash_, wait)
            else:
                page.wait_for_selector(wait)
            if name == "settings":
                page.select_option("[data-key='routing.load.mode']", "prefer")
                page.click("#set-form button[type=submit]")
                page.wait_for_selector("#apply")
            page.evaluate(axe)
            res = page.evaluate("async () => await axe.run(document, {runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'best-practice']}})")
            bad = [(v["id"], v["impact"], [n["target"] for n in v["nodes"]][:3]) for v in res["violations"] if v["impact"] in ("serious", "critical")]
            assert bad == [], f"{name} ({scheme}): {bad}"
    finally:
        ctx.close()
