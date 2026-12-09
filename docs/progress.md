# Progress and decision log

Compact state so another session can continue without repeating finished work.

## State (2026-12-09, Phase 5 complete locally: WO 5.9 closeout)

* Branch `feat/phase-5-enterprise-tray`, branched from the Phase 4 tip `7411c04`. WO 5.9 is the Phase 5 closeout,
  attempt 1 of 3, passed independent review and is committed locally as `e60b278` ("Document audit export and tray;
  record Phase 5", parent `503bfa4`). Claude staged and committed nothing; the user made the commit. Not
  pushed. The eight untracked `.DS_Store` files are untouched. No provider, GX10 or LAN contact; no network; no real
  credential or real app configuration; no package installed. No progress records were written during WO 5.1–5.8,
  so this entry is the first for Phase 5.
* **WO 5.9 (Phase 5 closeout): docs, claims, records and one coverage test; no application code changed.**
  * *Docs:* `docs/audit-export.md` gains "Using it (Phase 5 summary)" (the two commands, export, verify, no content,
    evidence); `docs/tray.md` is retitled "(design and implementation)", its order table gains WO 5.6, and it gains
    "Using it (Phase 5 summary)" (install from a source checkout, optional and separate, health, the decision feed,
    client setup, real desktop NOT RUN, real client apps NOT RUN); `docs/installation.md` gains "Optional tray
    companion and audit export" (both unreleased; the extra; real desktop NOT RUN; audit export needs no extra).
    Each statement carries a `<!-- claim: ID -->` comment. No site HTML changed.
  * *Claims registered:* `site/claims.json` and a new "Supplemental rows (added in WO 5.9; Phase 5 audit export and
    tray companion)" subsection of `docs/site-claims.md` gain ten rows, origin "WO 5.9 supplemental". Seven fixture:
    AE01 export (range, formats, projection, shared chain, admin key), AE02 verify and tamper detection (not a
    signature), AE03 no content in records, logs, admin responses or exports, UI01 the optional extra and core
    isolation, UI02 tray health and the loopback-only transport, UI03 feed privacy, UI04 setup behaviour. Three NOT
    RUN: AE04 an export of a real gateway's history, UI05 the tray on a real desktop (the extra installed, icon,
    menus, dialog, Copy control), UI06 setup of a real client app. No row cites a live run, and no fixture row cites
    the GUI smoke test, which is skipped where the extra is absent. The registry grows from 460 to 470 rows; the
    counts table and the inventory-scope note are updated. The ids are `UI`, not `TR`: the existing Phase 1 test
    counts every cited id starting with "T" as a Phase 1 id, and that assertion was left unchanged.
  * *Tests:* `tests/test_claim_coverage.py` gains one appended test,
    `test_phase_5_docs_cite_exactly_their_registered_claims_and_label_not_run` (origin, status and tests of AE/UI rows;
    the NOT RUN set; both citation directions per page; every statement of the three Phase 5 sections tagged; no
    fixture row resting on the GUI smoke test; all four tray platform rows NOT RUN). Three assertions in
    `tests/test_site_claims.py` were updated to new exact values, following the WO 4.8 precedent: the inventory count
    460 to 470, the exact origin sets now including "WO 5.9 supplemental", and an exact `{AE01…AE04, UI01…UI06}` line.
    Nothing was deleted, skipped or weakened.
  * `PLAN.md` §8: the Phase 5 row now records every order and commit.
  * Collection 1921 to 1922; `site/facts.py` `TEST_COUNTS.total` 1922.
* Evidence, Claude (attempt 1):
  * `$V/bin/ruff check src tests`: All checks passed. `git diff --check`: clean (WO 5.9 adds no new file).
    `site/claims.json` changes by appended rows only (204 insertions, 0 deletions).
  * Registry validator: 470 entries, 0 errors (258 fixture, 46 live, 166 NOT RUN). Claim and coverage tests: 35
    passed. Every test node cited by AE01–AE03 and UI01–UI04: 64 node ids, 174 tests with parameters, 174 passed,
    none skipped.
  * Collection 1922 = `TEST_COUNTS.total` 1922.
  * Mutation checks on the new test, each restored byte for byte (`cmp`): 6 of 6 caught (the UI05 NOT RUN label
    dropped from `tray.md`; the UI06 comment dropped; a tray platform row set to "supported"; the skipped GUI smoke
    test cited by UI02; an untagged statement added to the audit summary; AE01 uncited in `installation.md`).
  * Full suite `$V/bin/pytest -rs`: 1889 passed, 33 skipped, 0 failed in 546.69s, exit 0; SHA-256 over `git diff`
    `2cbf5a1870e6d070ff81f5e5919e7a2918e3eb4470583763a672e900b84300d6` identical before and after. Only
    `docs/progress.md` changed after that run, to record this evidence; no test reads it. Skips: Playwright not
    installed (19), no isolation backend (7), `onnx` not installed (6), `optional extra 'tray' not installed: GUI
    smoke test NOT RUN` (1).
  * NOT RUN: `site/build.py` and `site/check_site.py` (`markdown` is not installed in the gate venv or the system
    Python; nothing was installed); browser tests (Playwright not installed).
* Evidence, independent (attempt 1, final tree): ruff clean; `git diff --check` clean; claim registry 470 rows, 0
  errors (258 fixture, 46 live, 166 NOT RUN); claim coverage and site-claims tests 35 passed; collection 1922 equal
  to `site/facts.py` `TEST_COUNTS.total`; full suite 1889 passed, 33 skipped, 0 failed in 584.73s; tree hash
  identical before and after the run. The 33 skips were 19 Playwright unavailable, 7 no isolation backend, 6 onnx
  unavailable, and 1 optional tray extra unavailable (GUI smoke test NOT RUN). Final-tree `git diff` SHA-256:
  `27c6347c1ac97a7f4b015e2465bd3f4ee150f72b3f5fab4c8a8a2d6d6efe542e`. WO 5.9 was accepted on this evidence and
  committed locally as `e60b278`.

### Phase 5 report (PLAN.md §4)

* **Orders:** all 9, WO 5.1–5.9, committed locally on `feat/phase-5-enterprise-tray`, each after independent
  review; WO 5.9 passed in attempt 1 of 3. WO 5.6 and WO 5.8 each passed in attempt 2 of 3; the attempt and
  review details of the other orders are in their reviews and are not reconstructed here.
* **Commits** (local only, not pushed), with `TEST_COUNTS.total` (the collection) recorded at each:

  | order | commit | subject | collected |
  |---|---|---|---|
  | Phase 4 tip | `7411c04` | Document local-first cloud burst and record Phase 4 | 1625 |
  | WO 5.1 | `7bcb2f4` | Specify the hash-chained audit export | 1625 |
  | WO 5.2 | `850733f` | Export decision history as a hash-chained audit trail | 1656 |
  | WO 5.3 | `401dd26` | Verify audit exports and detect tampering | 1762 |
  | WO 5.4 | `8d66b21` | Prove no request content reaches records, logs or exports | 1768 |
  | WO 5.5 | `c4438b5` | Design the optional tray companion and guard the lean core | 1777 |
  | WO 5.6 | `22223a0` | Add a minimal optional tray companion | 1830 |
  | WO 5.7 | `8f85d1a` | Add a sanitised decision feed | 1867 |
  | WO 5.8 | `503bfa4` | Set up client apps from the tray after a confirmed preview | 1921 |
  | WO 5.9 | `e60b278` | Document audit export and tray; record Phase 5 | 1922 |

* **Exit criteria (PLAN.md §5 Phase 5):**
  * Tamper tests detect edits, deletions and reordering: met (`tests/test_audit_verify.py`, AE02), for JSON and CSV,
    with `seq` tampering and truncation too.
  * Canary tests prove no content reaches the store, logs or exports: met (`tests/test_no_content_leak.py` and the
    export canary test, AE03), with `security.log_prompts` off and on.
  * Feed privacy fixtures prove no canary reaches the feed or its rendering, and the feed's fields equal the
    documented allow-list: met (`tests/test_decision_feed.py`, UI03).
  * Setup fixtures cover golden preview output, no write without confirm, stale-preview abort, mode-preserving
    apply and byte-exact undo, under `tmp_path` with an autouse write guard: met (`tests/test_tray_setup.py`, UI04).
  * `import modelsaar` pulls in no tray, PII or cloud dependency: met (`tests/test_core_isolation.py`, UI01).
* **Test counts against the baseline:** Phase 4 end: 1593 passed, 32 skipped, 1625 collected. Phase 5 final tree:
  1889 passed, 33 skipped, 0 failed (Claude, WO 5.9 attempt 1), 1922 collected: 296 more passing tests. The one new skip is the tray GUI smoke test (`optional extra 'tray' not installed: GUI smoke test NOT
  RUN`). The claim registry grew from 460 to 470 rows (AE01–AE04, UI01–UI06).
* **NOT RUN in Phase 5:** an export and verification of a real gateway's history (AE04); the tray on any real
  desktop, including installing the `tray` extra, the pystray icon and menus on macOS, Windows and Linux, the
  `tkinter` setup dialog, its Copy control and its coexistence with pystray's event loop (UI05); setup of a real
  client app's configuration and that app then using the gateway (UI06); a re-check of pystray's licence and
  version at first install; `site/build.py` and `site/check_site.py` (`markdown` not installed); browser tests
  (Playwright not installed).
* **Known limits and open risks:**
  * The hash chain is not a signature: a consistently rewritten data file and manifest verify. Keep the manifest's
    hashes apart from the data.
  * `caller_hash` is a stable pseudonym with no per-installation secret: it links one key's requests across exports
    until the key is rotated, and a short operator-chosen key could be guessed.
  * Exports hold only what retention (`observability.retention_days`, default 7) kept; `GET /admin/audit/export`
    returns the whole export in one response body; CSV cells are written verbatim (a name starting with `=`, `+`,
    `-` or `@` may be read as a formula by a spreadsheet).
  * `apply_patch`'s backup of a CRLF file holds LF endings; tray undo restores the exact bytes regardless.
  * Some Linux Python builds omit `tkinter`; pystray's AppIndicator backend needs system packages pip does not
    install.
  * The built site has not been checked; the Phase 5 text is verified only in source.
* **Invariants:** all seven held. (1) No prompt or completion text in records, logs, admin responses, exports or
  the feed: canary tests in WO 5.2, 5.4 and 5.7, with `log_prompts` on as well. (2) Tri-state capabilities and 422
  blockers are unchanged; the feed shows a 422 decision's blocker kinds. (3) Tool follow-ups stay pinned with
  `failover_allowed=false`, exported and shown in the feed as recorded. (4) Core dependencies unchanged; the tray
  lives only in the optional `tray` extra and core imports none of it (`tests/test_core_isolation.py`). (5) Every
  new docs claim is a fixture row or labelled NOT RUN (AE01–AE04, UI01–UI06). (6) No test deleted, skipped or
  weakened: three registry assertions updated to new exact values. (7) One branch, local commits only after
  independent review, no remote writes, no GX10 or LAN contact.

### Cross-phase summary (Phases 1–5)

* **Test counts against the baseline** (`b5fa190`, 790 passed, 32 skipped):

  | point | passed | skipped | collected |
  |---|---|---|---|
  | Baseline `b5fa190` (WO 1.1) | 790 | 32 | not recorded |
  | Phase 1 end | 1062 | 32 | 1094 |
  | Phase 2 end | 1344 | 32 | 1376 |
  | Phase 3 end | 1471 | 32 | 1503 |
  | Phase 4 end | 1593 | 32 | 1625 |
  | Phase 5 end (WO 5.9, Claude) | 1889 | 33 | 1922 |

  1099 more passing tests than the baseline; one more skip (the tray GUI smoke test). The 32 baseline skips are unchanged throughout: Playwright not installed (19), no isolation backend
  (7), `onnx` not installed (6). The claim registry grew from 388 rows (WO 1.1) to 470: 166 NOT RUN, 258 fixture,
  46 live.
* **Every NOT RUN item still open:**
  * *Publication and release:* any release, tag, PyPI or GHCR publication of Phases 1–5; the release workflow's
    `github-release` job and a release draft (T10); `actionlint`; GitHub Actions on these branches; the live public
    site; `site/build.py` and `site/check_site.py` in every phase (`markdown` not installed); the CI-only checks
    listed in `docs/site-claims.md`.
  * *Packaging:* `brew audit`, `install` and `test`, and any tap (T06); `winget validate` and `install`, a
    `winget-pkgs` submission, Windows on ARM and any Windows installer (T08); no Windows run at any version.
  * *Live evaluation and hardware:* any suite 2 run against real models, including the GX10 comparison of auto with
    the baselines (EV12); real per-stratum accuracy (EV13); suite 2 `code_exec` on this host (no isolation
    backend); report byte identity in live mode; a real Ollama `keep_alive` run (VC04); a live cold-load penalty
    run and live memory explanations on real hardware; all GX10 and LAN contact.
  * *Real providers:* use with a real cloud provider, its credentials, TLS, answers, usage and billing (CB07);
    redaction beyond the four built-in kinds and the Presidio engine (CB08).
  * *Real clients:* real Claude Code, Cursor and Cline use, and OpenCode beyond the 2026-12-05 V2 run (VC10); a
    Cursor-shaped protocol test (VC11); whether Cline's base URL needs `/v1`; Cline's Anthropic provider; OpenCode
    V2 `compatibility` fields; any Cursor tunnel; a trust-loopback run through a real tunnel or proxy (T04); setup
    of a real client app from the tray (UI06).
  * *Desktop and audit:* the tray on any real desktop (UI05); an export of a real gateway's history (AE04).
  * *Local skips:* browser tests (Playwright, 19), isolation-backend tests (7), `onnx` tests (6) and the tray GUI
    smoke test (1) are skipped on this Mac.
* **Decisions awaiting the owner:**
  1. *Publication:* whether and when to push the five phase branches, open pull requests and merge (each phase
     branched from the previous tip), and then whether to tag, release to PyPI and GHCR, and update the public
     site. Authorising `markdown` (and Playwright) in the external venv would let the site check and browser tests
     run first.
  2. *Live evaluation:* a GX10 window for suite 2 live runs (EV12, EV13) and the live Phase 3 checks (VC04, the
     cold-load penalty, memory explanations).
  3. *Real providers:* whether to run cloud burst against a real provider with real credentials and caps (CB07),
     and whether to install the `pii` extra to test the Presidio engine (CB08).
  4. *Real clients:* runs of Claude Code (which may be refused for adaptive thinking), Cursor (needs a tunnel),
     Cline and OpenCode against the gateway (VC10), and tray runs on real desktops with real client setup (UI05,
     UI06).
* **Status:** Phase 5 and the five-phase plan are complete locally (WO 5.9 committed as `e60b278`; not pushed).
  Nothing beyond that is started without the owner's decision.

## State (2026-12-08, Phase 4 complete locally: WO 4.8 closeout)

* Branch `feat/phase-4-cloud-burst`. WO 4.8 is the Phase 4 closeout, attempt 1 of 3, committed locally only after
  independent review as "Document local-first cloud burst and record Phase 4" (parent `2b8264d`, the WO 4.7
  records; its own hash cannot be recorded inside it). Not pushed. The eight untracked `.DS_Store` files are
  untouched. No provider, GX10 or LAN contact; no real credential; no Presidio; no package installed.
* **WO 4.8 (Phase 4 closeout): docs and records only; no application code changed.**
  * *Docs, each burst section opening with "`local_only` is the default":* `docs/privacy.md` gains a "Cloud burst
    (opt-in)" row in the defaults table and a "Local-first cloud burst (opt-in)" section (configuration, when a
    request may go to the cloud, hard caps, optional redaction and its limits, dispatch, what is recorded and
    shown, evidence and known limits); `docs/routing.md` gains "Cloud escalation (`local_first_burst`, opt-in)"
    under the hard filters (the H/B/O/Q classes, when cloud is considered, caps, decision-record fields and the
    response header).
  * *Site copy (source only):* `site/content/privacy.html` gains one list item, "Cloud burst is opt-in and off by
    default", whose first statement is the `local_only` default, each statement tagged with `data-claim`, and the
    real-provider statement written as "NOT RUN: use with a real cloud provider; the evidence is loopback fixtures
    only."
  * *Claims registered:* `site/claims.json` and a new "Supplemental rows (added in WO 4.8; Phase 4 local-first
    cloud burst)" subsection of `docs/site-claims.md` gain CB01–CB08, origin "WO 4.8 supplemental". Six fixture
    rows: CB01 the default and the opt-in configuration with its load-time refusals, CB02 the escalation
    predicate, CB03 the hard caps, CB04 optional redaction, CB05 confined, credentialed dispatch, CB06 records,
    header and operator visibility. Two NOT RUN rows: CB07 use with a real cloud provider (real credentials, TLS to
    a real host, a provider's own answers, usage reports and billing); CB08 redaction beyond the four built-in
    kinds and the Presidio engine itself. No row cites a live run. The registry grows from 452 to 460 rows; the
    counts table and the inventory-scope note are updated.
  * *Tests:* `tests/test_claim_coverage.py` gains one appended test,
    `test_phase_4_docs_and_privacy_page_cite_exactly_their_registered_claims` (CB origin, status and tests; the
    NOT RUN set; both citation directions per page; "`local_only` is the default" first in each burst section and
    in the site item; the real provider labelled NOT RUN). Two existing assertions in `tests/test_site_claims.py`
    were updated to the new exact values, following the WO 3.9 precedent: the inventory count 452 to 460, and the
    exact origin sets now including "WO 4.8 supplemental", plus an exact `{CB01…CB08}` line. The stale module
    docstring sentence of `tests/test_burst_caps.py` ("redaction is WO 4.5 and host confinement, credentials and
    the response header are WO 4.6") is corrected; no assertion changed. Nothing was deleted, skipped or weakened.
  * Collection 1624 to 1625; `site/facts.py` `TEST_COUNTS.total` 1625.
* **Review correction (still attempt 1 of 3).** The site's CB02 sentence ("no local deployment that can serve it")
  was too broad: it could imply that a disabled, unhealthy, memory-blocked or otherwise O-class local candidate
  permits cloud, which ADR-002 forbids, and it omitted continuations and already-dispatched local requests. It now
  states the predicate: cloud only when every local candidate is hard-ineligible (a required capability
  `unsupported` or `unknown`, or too little context) or over budget (a measured estimate beyond the remaining
  budget, or an admission wait that reached it), or when the alias names no local or remote member; any
  qualifying or otherwise-excluded local candidate keeps the request local; tool follow-ups, continuations,
  pinned sessions and requests already dispatched locally never escalate. The same broad phrase in the
  `docs/privacy.md` defaults row was replaced (the row now also cites CB02), the `docs/privacy.md` predicate
  bullet gained "or remote member", "that reached it" and the already-dispatched rule, and the CB02 registry text
  says "no local or remote member". The WO 4.8 coverage test gained assertions that these conditions appear in
  the site's CB02 statement and that the broad phrase is absent from the page and from `docs/privacy.md`; 3 of 3
  mutation probes caught (the old sentence restored; continuations and already-dispatched requests dropped; the
  O-class exclusions dropped), the page restored byte for byte. No assertion was removed or weakened.
* Evidence, Claude (attempt 1):
  * `$V/bin/ruff check src tests`: All checks passed. `git diff --check`: clean (WO 4.8 adds no new file).
  * Claim, coverage and stale-phrase tests: 53 passed (before and after the review correction); the CB02 nodes:
    15 node ids, 24 tests with parameters, 24 passed after the correction. Registry validator: 460 entries, 0 errors (251 fixture,
    46 live, 163 NOT RUN).
  * Every test node cited by CB01–CB06: 67 node ids, 89 tests with parameters, 89 passed, none skipped.
  * Mutation checks on the new test, each restored byte for byte (hash of the four touched sources identical
    before and after): 4 of 4 caught (the CB07 NOT RUN span removed from `/privacy/`, the CB02 tag dropped from
    `routing.md`, a burst sentence placed before the default in `privacy.md`, the real-provider NOT RUN label
    replaced by "supported").
  * Full suite `$V/bin/pytest -rs -q`, before the review correction: 1593 passed, 32 skipped, 0 failed in 551s,
    exit 0; SHA-256 over `git diff` `02811b707ab9139315ce03c5da292e4201f67c9061c3afa93181f0c77e649999` identical
    before and after.
  * Full suite again on the corrected tree: 1593 passed, 32 skipped, 0 failed in 549s, exit 0; SHA-256 over
    `git diff` `59681f09a107e4f76aee5feb897e5939813b024ff9b2b9e045a3866df1771509` identical before and after. That
    hash is of the corrected code and test tree before this file recorded the rerun's numbers; only
    `docs/progress.md` changed after that run, and no test reads it. The 32 skips in Claude's runs: Playwright not
    installed (19), no isolation backend (7), `onnx` not installed (6).
* Evidence, independent (attempt 1, after the review correction and Claude's records update): command
  `/private/tmp/modelsaar-venv-b5fa190/bin/pytest -o addopts= -rs -q -p no:cacheprovider`; exit 0; 1593 passed,
  32 skipped in 550.30s; SHA-256 over `git diff` `dbad2bc2cecb8953f7efe7e6fc1ef18e01cd533d34a179dbdcd1b4cd3ceba05b`
  identical before and after. The run used a loopback allowance because the reviewer's sandbox denies loopback
  binding. No skip breakdown is recorded for this run. The suite passed on the corrected code and test tree; only
  `docs/progress.md` changed after it, to record this evidence.
  * NOT RUN: `site/build.py` and `site/check_site.py` (`markdown` is not installed in the gate venv or the system
    Python; nothing was installed); browser tests (Playwright not installed).

### Phase 4 report (PLAN.md §4)

* **Orders completed:** all 8, WO 4.1–4.8, committed locally on `feat/phase-4-cloud-burst` from the Phase 3 tip
  `eb6d69f`. WO 4.1–4.6 and WO 4.8 passed independent review in attempt 1 of 3 (WO 4.1, 4.3, 4.5 and 4.6 with review
  corrections inside attempt 1); WO 4.7 passed in attempt 2 of 3, after attempt 1 was rejected on acceptance.
* **Commits** (local only, not pushed): WO 4.1 `81225d4` ("Record the local-first cloud-burst design"); WO 4.2
  `5b0dd0c` ("Add the opt-in cloud-burst configuration with hard caps"); WO 4.3 `c7081bf` ("Escalate to
  allow-listed cloud only after local options fail"); records `fbc177a`; WO 4.4 `7461a7f` ("Enforce daily and
  monthly caps on cloud burst"); records `c6204a1`; WO 4.5 `c3abc1b` ("Redact common PII before cloud dispatch
  when enabled"); records `3b06cff`; WO 4.6 `84bc7f2` ("Dispatch escalated requests to allow-listed cloud
  backends"); records `20eb568`; WO 4.7 `109bd5a` ("Show cloud escalation and cap use to operators"); records
  `2b8264d`; WO 4.8 the closeout commit "Document local-first cloud burst and record Phase 4" (see `git log`).
* **The eight orders:**
  * *WO 4.1, design (attempt 1; corrections: a duplicated §3.3 fragment removed, refinement 7 rewritten to agree
    with case 9).* ADR-002 accepted: `local_only` stays the default; the opt-in mode; the H/B/O/Q predicate and
    case table verbatim with stricter refinements; caps, redaction, provenance and error shapes. Evidence:
    independent full suite 1471 passed, 32 skipped in 490.53s.
  * *WO 4.2, configuration (attempt 1).* `local_first_burst`, backend `locality: cloud`, the `burst:` section
    (providers and hosts, credential references only, prices, three required caps, redaction settings) and the
    load-time refusals; `Config()` defaults and `config_hash` identical to the Phase 3 tip. Evidence: focused 24
    passed; full suite 1495 passed, 32 skipped in 493.05s.
  * *WO 4.3, escalation predicate (attempt 1; correction: diagnostic wording, and `doctor` no longer probing a
    cloud backend).* All 13 ADR-002 cases tested, each asserting the fake cloud's request count and the
    per-candidate class; pinned turns never escalate; direct cloud ids refused with 422. Evidence: full suite
    1527 passed, 32 skipped in 524.22s; collection 1559.
  * *WO 4.4, hard caps (attempt 1).* A SQLite ledger per UTC day and month; atomic reservation of the maximum cost
    and one request; reconciliation with reported usage; `422 burst_cap_exhausted`. Evidence: full suite 1541
    passed, 32 skipped (independent; Claude 531.47s); collection 1573. Limits: the release on connection failure,
    the dry run reserving nothing and the refusal without a state store are implemented but untested; micro-unit
    rounding boundaries are not directly tested.
  * *WO 4.5, optional redaction (attempt 1; review question on admission slots answered with two regression
    tests, no control-flow change).* `builtin` (email, phone, Luhn card, mod-97 IBAN) or a pluggable engine behind
    the optional `pii` extra; counts only in records; `require_redaction` fails closed with `422
    redaction_unavailable`; core dependencies unchanged. Evidence: independent full suite 1559 passed, 32 skipped;
    collection 1591. Presidio NOT RUN.
  * *WO 4.6, dispatch (attempt 1; corrections: `httpx`/`httpcore` DEBUG records brought under the credential
    canary, and the process-wide credential cache replaced by a per-dispatch context scope).* Allow-list
    confinement, per-dispatch credential reads, exact-value scrubbing (client log records included), redirects
    refused with 502, `X-ModelSaar-Escalated-To-Cloud`. Evidence: full suite 1582 passed, 32 skipped in 538.11s
    (independent); collection 1614.
  * *WO 4.7, operator visibility (attempt 1 rejected: request rows lacked per-request cap use, and a non-burst
    record's detail showed a burst section; attempt 2 corrected both).* Requests list, explanation, dashboard,
    `modelsaar status` and `modelsaar decisions` show escalation, reason, redaction counts and cap use against
    each limit (a row's cap use labelled as the recorded snapshot); no cap control. Evidence: independent full
    suite 1592 passed, 32 skipped in 551.30s; `node --check` on the console script exit 0; collection 1624.
  * *WO 4.8, closeout (attempt 1).* Docs, site source, claims CB01–CB08 and this report; see above.
* **Exit criteria (PLAN.md §5 Phase 4):**
  * Fixture-only cloud backend; no real API calls or credentials: met. Every cloud is a `FakeBackend` declared
    `locality: cloud` on loopback; credentials are synthetic values set by the tests (CB01–CB06; CB07 NOT RUN).
  * Tool follow-up turns, continuations and pinned sessions never escalate: met
    (`test_burst_escalation_case11_pinned_turns_never_escalate`, CB02).
  * Fixture cases cover every row of the ADR-002 case table with the fake cloud's request count and the
    per-candidate class: met (`tests/test_burst_escalation.py`, cases 1–13, CB02).
  * Cap exhaustion returns 422 with blockers and remedies: met
    (`test_burst_spend_cap_gateway_request_cap_422_body`, `test_burst_spend_cap_gateway_spend_cap_422_body`, CB03).
* **Test counts against the baseline:** Phase 3 end: 1471 passed, 32 skipped, 1503 collected. Phase 4 final tree:
  1593 passed, 32 skipped, 0 failed (Claude, WO 4.8 attempt 1), 1625 collected: 122 more passing tests. The 32 skips are the same baseline skips: Playwright not installed (19), no isolation
  backend (7), `onnx` not installed (6). The claim registry grew from 452 to 460 rows (CB01–CB08).
* **NOT RUN in Phase 4:** use with a real cloud provider (real credentials, TLS to a real host, a provider's own
  answers, usage reports and billing; CB07); redaction beyond the four built-in kinds and the Presidio engine
  (CB08); live hardware, GX10 and LAN; browser tests (Playwright not installed; the console script passed only a
  Node syntax check); `site/build.py` and `site/check_site.py` throughout the phase (`markdown` not installed).
* **Known limits and open risks:**
  * No production-readiness claim: cloud dispatch is exercised only against loopback fixtures.
  * `builtin` redaction finds only four kinds of value; names, postal addresses and other personal data are sent
    as written.
  * A successful cloud answer is relayed as the provider sent it; `httpcore`'s DEBUG trace can print a redirect's
    path and query (not the credential); a response ending in an exception that escapes the chat core carries no
    escalation header.
  * Cap paths implemented but untested: the release on connection failure, the dry run, the refusal without a
    state store, and micro-unit rounding at its boundaries.
  * `/admin/status` reads the cap ledger on the event loop (the dashboard reads it on a worker thread).
  * The built site has not been checked; the new privacy and routing text is verified only in source.
* **Invariants:** all seven held. (1) No prompt or completion text in logs, decisions or exports: canary tests in
  the redaction, dispatch and console suites, credential canaries at DEBUG included. (2) Tri-state capabilities:
  cloud members need every required capability `supported`, `unknown` never qualifies, every refusal is a 422 with
  blockers and remedies, and redaction never drops images, tools or schemas. (3) Tool follow-ups, continuations
  and pinned sessions never escalate and keep `failover_allowed=false`; an escalated request is dispatched once.
  (4) Core dependencies unchanged; the Presidio engine sits behind the optional `pii` extra, which core never
  imports. (5) Every new docs or site claim is a fixture row or labelled NOT RUN (CB01–CB08). (6) No test deleted,
  skipped or weakened: two registry assertions updated to new exact values (as in WO 3.9), WO 4.6 test files
  gained only a synthetic-credential fixture, and the WO 4.7 absence assertion was replaced by stricter ones as
  directed. (7) One branch, local commits only after independent review, no remote writes, no GX10 or LAN contact.
* **Next:** Phase 5 (`feat/phase-5-enterprise-tray`), not started.

## Earlier checkpoint before WO 4.8 (2026-12-08, Phase 4: WO 4.7 passed independent review, committed locally; historical)

* Branch `feat/phase-4-cloud-burst`. Local commits since the previous checkpoint: the WO 4.6 records `20eb568`
  ("Record Phase 4.6 progress") and WO 4.7 `109bd5af88ec7d58b2d3211b149579c9bed535fb` ("Show cloud escalation and
  cap use to operators"). Not pushed. The eight untracked `.DS_Store` files are untouched. No provider, GX10 or LAN
  contact; no real credential (the tests set a synthetic one through `monkeypatch.setenv`); no Presidio. Phase 4 is
  in progress; WO 4.7 is complete and WO 4.8 is next, not started.
* **WO 4.7 (visibility in the console and CLI).** In burst mode only:
  * Requests list: each row shows `escalated_to_cloud` (an "escalated to cloud" flag), the escalation reason,
    redaction counts per entity type, the cap that refused it, if any, and the cap use recorded for the relevant
    cloud deployment (the chosen one of an escalation, or the one a cap refused): limit, used, reserved, this
    request's amount and reset time, labelled as a snapshot of the moment the cap was reserved or checked, not
    current use.
  * Explanation: the reason in plain words, the local classification, redaction mode and counts, the same recorded
    cap use, the reservation state, the dispatch provider and host, and any cap refusal.
  * Dashboard and `modelsaar status`: current cap use against each limit, read from the ledger without reserving;
    the dashboard adds escalation, reason and redaction totals for the window. `modelsaar decisions` adds
    `cloud=yes|no:<reason>` to burst records.
  * A record from another locality mode has no burst section; a burst-mode record older than these fields is
    explained as "not recorded". No console control changes a cap (the WO's non-goal).
  * Tests: `tests/test_admin_console.py`, 10 tests selected by `-k burst`, one or more per surface, including a
    canary proving the prompt text, an email address and the synthetic credential reach no console or CLI output.
* Attempts: attempt 1 of 3 was rejected on acceptance (request rows showed no per-request cap use against the
  limit, and a non-burst record's detail showed a burst section); attempt 2 of 3 corrected both, passed independent
  review and was committed.
* Evidence, independent (attempt 2 tree): `ruff check src tests` clean; `git diff --check` clean;
  `pytest -rs tests/test_admin_console.py -k burst` 10 passed, 99 deselected; site claim, coverage and stale-phrase
  tests 52 passed; `node --check src/modelsaar/static/console.js` exit 0; full suite 1592 passed, 32 skipped,
  0 failed in 551.30s; SHA-256 over `git diff` `5d9e8d0061eec67f2ed16978d75abb741d4cf50ecaae8dfcbd5ca6ee457b3663`
  identical before and after.
* Evidence, Claude (same tree): the focused command 10 passed, 99 deselected; console, lifecycle, acceptance, burst
  and site-claim neighbours 294 passed, 19 skipped; ruff and `git diff --check` clean; full suite 1592 passed,
  32 skipped in 553s, exit 0, the same hash before and after. Collection 1624, matching `site/facts.py`
  `TEST_COUNTS.total`. The 32 skips are local: Playwright not installed (19), no isolation backend (7), `onnx` not
  installed (6).
* Limits: the console script passed a Node syntax check, but no browser rendered it; `/admin/status` reads the
  ledger on the event loop (the dashboard reads it on a worker thread).
* NOT RUN: browser tests (Playwright not installed); the site build (`markdown` not installed); a real cloud
  provider, real credentials and TLS to a real host; live hardware/GX10/LAN; Presidio.
* Docs follow-up still open for WO 4.8: the module docstring of `tests/test_burst_caps.py` still says redaction is
  WO 4.5 and host confinement, credentials and the response header are WO 4.6. Left unchanged here.
* Next: WO 4.8.

## Earlier checkpoint before WO 4.7 (2026-12-08, Phase 4: WO 4.6 passed independent review, committed locally; historical)

* Branch `feat/phase-4-cloud-burst`. Local commits: WO 4.1 `81225d4`, WO 4.2 `5b0dd0c`, WO 4.3 `c7081bf`, the
  WO 4.2 and 4.3 records `fbc177a`, WO 4.4 `7461a7f`, the WO 4.4 records `c6204a1`, WO 4.5 `c3abc1b`, the WO 4.5
  records `3b06cff` ("Record Phase 4.5 progress"), and WO 4.6 `84bc7f2774b259b95c81616c3af773ae7b0616b6`
  ("Dispatch escalated requests to allow-listed cloud backends"). Not pushed. The eight untracked `.DS_Store` files
  are untouched. No GX10 or LAN contact, no provider contact; only synthetic credentials set by the tests were used;
  no gateway was started in burst mode outside in-process loopback test fixtures. Phase 4 is in progress; ready for
  WO 4.7, and WOs 4.7 and 4.8 remain.
* **No production-readiness claim.** Caps (WO 4.4), redaction (WO 4.5) and confined, credentialed dispatch (WO 4.6)
  are implemented, but cloud dispatch has been exercised only against loopback fixtures; a real provider is NOT RUN.
* **WO 4.6 passed independent review in attempt 1 of 3** (cloud dispatch through the OpenAI-compatible adapter,
  fixture only).
  * Dispatch: an escalated request goes to the `locality: cloud` deployment through the existing OpenAI-compatible
    adapter; no provider SDK was added.
  * Credential: read from its `env` or `file` reference at dispatch (again for every dispatch) and sent only as
    that request's `Authorization` header; never stored on the adapter, the decision or any record. The decision
    records the provider, the kind of reference (`env` or `file`) and the host only.
  * Confinement: the URL must be on the burst provider's allow-list (`burst.providers[].hosts`); a cloud backend's
    own `base_url` host is no longer added to the generic allow-list, and an adapter for an off-list cloud host
    cannot be built.
  * Refusals before dispatch, 422 with blockers and remedies, before the admission acquire, cap reservation
    released, nothing sent: `burst_credential_unavailable` (absent, empty, unreadable or unusable credential),
    `burst_host_not_allowed`, `burst_dispatch_unavailable` (a cloud backend type other than `openai_compatible`).
  * Redirects: any 3xx from a cloud dispatch is `502 upstream_redirect_refused`; it is not followed and not failed
    over; only the target's host is recorded; the cap reservation stands, because the request reached the upstream.
  * Scrubbing: the exact credential value is removed from upstream error bodies, adapter errors, failover entries,
    outcome details and the gateway's own log lines. A logging filter on the `httpx` and `httpcore` loggers rewrites
    (never drops) any record carrying the credential of the dispatch running in the current context: a `ContextVar`
    set around the HTTP exchange (request, response headers, stream setup) and reset in `finally`. No credential is
    kept in process-wide state, and concurrent dispatches are isolated. Log levels are unchanged.
  * Provenance header: in burst mode every chat outcome carries `X-ModelSaar-Escalated-To-Cloud: true|false`; no
    response carries it in any other mode.
  * The stale comments in `src/modelsaar/config.py` and `src/modelsaar/routing/router.py` were corrected.
  * Tests: `tests/test_burst_dispatch.py` (23): escalated requests answered by the fake cloud (streamed and
    non-streamed; credential from `env` and from a `tmp_path` file, re-read per dispatch); the header true, false
    and absent outside burst mode; five absent-or-unusable credential cases; redirects to an off-list host and to a
    relative target (streamed and non-streamed); a provider echoing the credential in its error body and in a
    response header; allow-list confinement; the log scope and its concurrency isolation. The credential is a
    synthetic canary checked against every captured log record at DEBUG (httpcore and httpx included), the
    response, the decision record and `/admin/decisions`. The 8 canary tests fail with the log filter disabled and
    with the dispatch scope removed (throwaway probes; no repository change).
  * Existing tests: `tests/test_burst_escalation.py`, `tests/test_burst_caps.py` and `tests/test_burst_pii.py`
    gained only an autouse fixture setting a synthetic credential through `monkeypatch.setenv` and a corrected
    module docstring; no assertion changed. `testing/fakebackend.py` gained a `redirect_to` field and records only
    a SHA-256 of the `Authorization` header.
  * Review corrections before approval (still attempt 1 of 3): httpcore/httpx DEBUG records were brought under the
    credential canary instead of being excluded; the first log filter's process-wide credential cache was replaced
    by the per-dispatch context scope.
* Evidence, independent: `ruff check src tests` clean; `git diff --check` clean; full suite 1582 passed, 32 skipped,
  0 failed in 538.11s, exit 0; SHA-256 over `git diff` plus the two new files
  `90503dbbdc35a0e6b49fb12cc19cd4e2581d25a7ef5d0aebedd9b3ab6f64748e` identical before and after.
* Evidence, Claude (same tree): `-k "burst and dispatch"` 24 passed, 1590 deselected; burst neighbours plus site
  claims 106 passed; ruff and whitespace checks clean; full suite 1582 passed, 32 skipped in 544.79s, exit 0, the
  same hash before and after. Collection 1614, matching `site/facts.py` `TEST_COUNTS.total`. The 32 skips are local:
  Playwright not installed (19), no isolation backend (7), `onnx` not installed (6).
* Limits: httpcore's DEBUG trace still prints a redirect's non-credential path and query (decisions, errors and the
  gateway's own log lines record the host only); a 200 cloud completion body is relayed unchanged; a response that
  ends in an exception escaping the chat core carries no escalation header.
* NOT RUN: a real cloud provider, real credentials and TLS to a real host; live hardware/GX10/LAN; Presidio; the site
  build (`site/build.py`, `site/check_site.py`; `markdown` not installed). Browser tests skipped (Playwright not
  installed).
* Docs follow-up for the WO 4.8 closeout: the module docstring of `tests/test_burst_caps.py` still says redaction is
  WO 4.5 and host confinement, credentials and the response header are WO 4.6. Left unchanged in this records
  update.
* Next: WO 4.7 (visibility in the console and CLI).

## Earlier checkpoint before WO 4.6 (2026-12-08, Phase 4: WO 4.5 passed independent review, committed locally; historical)

* Branch `feat/phase-4-cloud-burst`. Local commits: WO 4.1 `81225d4`, WO 4.2 `5b0dd0c`, WO 4.3 `c7081bf`, the
  WO 4.2 and 4.3 records `fbc177a`, WO 4.4 `7461a7f`, the WO 4.4 records `c6204a1` ("Record Phase 4.4 progress"),
  and WO 4.5 `c3abc1b55a8810e1ef6a0bbb891abd7014e84b50` ("Redact common PII before cloud dispatch when enabled").
  Not pushed. The eight untracked `.DS_Store` files are untouched. No GX10 or LAN contact, no provider contact, no
  credential used; no gateway was started in burst mode outside in-process loopback test fixtures. Phase 4 is in
  progress; ready for WO 4.6, and WOs 4.6 to 4.8 remain.
* **Still not production-usable.** Caps (WO 4.4) and redaction (WO 4.5) are in place, but cloud dispatch gets host
  confinement, credential reading and the `X-ModelSaar-Escalated-To-Cloud` header only in WO 4.6.
* **WO 4.5 passed independent review in attempt 1 of 3** (optional pre-dispatch PII redaction).
  * Scope: only the body of a request escalated to a `locality: cloud` deployment, after escalation and before
    that attempt's admission and dispatch. Local requests are never redacted.
  * `builtin` (standard library only, `src/modelsaar/pii.py`): email addresses; phone numbers (international with
    `+`, or grouped with separators; bare digit runs are not matched); payment-card numbers passing Luhn; IBANs of
    the registered length for the countries in its table, passing mod-97. No claim of complete coverage.
  * Redacted fields: message `content` strings, `text` parts, `reasoning_content`, and assistant `tool_calls`
    arguments (still valid JSON). Tools and `response_format` schemas pass unchanged; images, audio and video are
    never dropped.
  * `engine`: a pluggable `RedactionEngine` loaded lazily from `modelsaar.pii_engine` (a Presidio-analyzer
    adapter) behind the new optional extra `pii = ["presidio-analyzer>=2.2"]`. Core never imports it.
    `[project].dependencies` is unchanged; only the extra was added.
  * Refusal: with `require_redaction: true`, a missing engine, an engine error, an image, audio or video part, or
    `pii_redaction: off` gives `422 redaction_unavailable` (`error.modelsaar.redaction` with the mode and cause,
    the local blockers and the remedies); the cap reservation is released and nothing is sent. Without it, a
    missing or failing engine falls back to `builtin`, and unredactable parts are sent as they are and counted.
  * Decision records carry the mode and counts per entity type only, never matched text.
  * Tests: `tests/test_burst_pii.py` (18): each entity type with false positives; body fields; the refusals; a fake
    engine module through the same interface (pluggability, error refusal and fallback); a subprocess check that
    `import modelsaar` imports neither the engine nor Presidio; the core dependency list; loopback gateway tests
    (the fake cloud receives redacted text; canary values absent from the decision record, `/admin/decisions` and
    logs; local requests unchanged; required-redaction 422s release the cap reservation and send nothing).
  * Review question (still attempt 1 of 3): whether a redaction refusal leaves a local admission slot held.
    Redaction already runs before the attempt's admission acquire, so no control flow changed; a comment states
    the ordering, and two regression tests prove the admission pools return to baseline on the cloud-only route
    and after a local admission wait (class B), with the cap reservation released, nothing sent and no canary leak.
* Evidence, independent: full suite 1559 passed, 32 skipped; source hash unchanged before and after.
* Evidence, Claude (final tree): `$V/bin/ruff check src tests` passed; `git diff --check` and new-file whitespace
  checks clean; `-k "pii or redact"` 18 passed, 1573 deselected; `-k "burst or escalat or spend or cap or
  admission"` 120 passed, 1471 deselected; neighbouring site, claim, protocol, hardening, trust-loopback and
  eval-privacy tests 182 passed. Claude's own full-suite run was stopped before it finished and is not evidence.
  Collection 1591, matching `site/facts.py` `TEST_COUNTS.total`. The independent run's 32 skips equal the earlier
  local count (Playwright, isolation backend, `onnx`); their breakdown for this run was not itemised.
* NOT RUN: Presidio itself (the `pii` extra is not installed; the engine path is tested only through a fake engine
  module); a real cloud provider, credentials, live hardware/GX10/LAN; `site/build.py` and `site/check_site.py`
  (`markdown` not installed, not authorised to install).
* Docs follow-up found in this review: comments in `src/modelsaar/config.py` (`locality_mode`) and in the
  `local_first_burst` section of `src/modelsaar/routing/router.py` still describe the caps and/or redaction as
  future work. Left unchanged; to be corrected in the next relevant docs work order.
* Next: WO 4.6 (cloud dispatch through the OpenAI-compatible adapter, fixture only).

## Earlier checkpoint before WO 4.5 (2026-12-08, Phase 4: WO 4.4 passed independent review, committed locally; historical)

* Branch `feat/phase-4-cloud-burst`. Local commits: WO 4.1 `81225d4`, WO 4.2 `5b0dd0c`, WO 4.3 `c7081bf`, the
  WO 4.2 and 4.3 records `fbc177a` ("Record Phase 4.2 and 4.3 progress"), and WO 4.4
  `7461a7ff4d3a882821682d2be06860b60ee96877` ("Enforce daily and monthly caps on cloud burst"). Not pushed. The eight
  untracked `.DS_Store` files are untouched. No GX10 contact, no provider contact, no credential used; no gateway
  was started in burst mode outside in-process loopback test fixtures. Phase 4 is in progress: WOs 4.5 to 4.8
  remain.
* **Still not production-usable.** The caps are now enforced, but redaction is WO 4.5, and cloud dispatch gets
  host confinement, credential reading and the `X-ModelSaar-Escalated-To-Cloud` header only in WO 4.6.
* **WO 4.4 passed independent review in attempt 1 of 3** (hard spend and request caps).
  * Ledger: a `burst_ledger` table in the existing SQLite state store, one row per UTC day (`day:YYYY-MM-DD`) and
    per UTC month (`month:YYYY-MM`), holding settled and reserved amounts in integer micro-units of the
    price-table currency (costs rounded up, caps rounded down) and the day's request count. Only totals; no
    prompt, completion or caller text. `src/modelsaar/burst_ledger.py` holds the periods, reset times, costs and
    the injectable UTC clock.
  * Reserve: before a cloud dispatch, the maximum cost (input estimate plus the request's `max_tokens`, else the
    deployment's `max_output_tokens`, else its `context_length` minus the input estimate, at the declared prices)
    and one request, checked and added in one `BEGIN IMMEDIATE` transaction, so concurrent reservations, in one
    process or across connections to the same file, cannot exceed a cap.
  * Settle: the reported `usage` replaces the reservation; missing or malformed usage leaves it standing as spent;
    a dispatch that provably sent nothing (admission refused, connection failed, deadline or `cache_prompt`
    refusal before dispatch) releases it. A settlement after midnight adjusts the period it was reserved in.
  * Exhaustion: a cloud member whose reservation would exceed `daily_spend_cap`, `monthly_spend_cap` or
    `daily_request_cap` is excluded with a `burst_cap_exhausted` blocker. With nothing else eligible the answer is
    `422 burst_cap_exhausted`; `error.modelsaar.cap` gives the cap, its limit, use, outstanding reservations,
    this request's amount, `resets_at` (the next UTC day or month boundary) and every exceeded cap (monthly named
    first), with the local blockers and the remedies (wait for the reset, or raise the cap). Without a state
    store no cloud member qualifies (`burst_ledger_unavailable`).
  * Decision records (burst mode) carry the reservation, its state (`reserved`, `reconciled`, `stood`,
    `released`), the reconciled cost and token counts, and the cap use.
  * Tests: `tests/test_burst_caps.py` (14): daily and monthly rollover, concurrent reservations (32 threads with
    one and with two SQLite connections; 6 concurrent gateway requests), missing usage, restart persistence, and
    the request-cap and spend-cap 422 bodies. Not covered by a test: the release on connection failure, the dry
    run reserving nothing, and the refusal without a state store. The micro-unit conversion and rounding are
    implemented, but their boundary behaviour is not directly tested.
* Evidence, independent: ruff and `git diff --check` clean; full suite 1541 passed, 32 skipped, exit 0; tree
  hash identical before and after.
* Evidence, Claude: `$V/bin/ruff check src tests` passed; `git diff --check` and new-file whitespace checks clean;
  `-k "spend or cap"` 42 passed, 1531 deselected; `-k "burst or escalat"` 72 passed, 1501 deselected; claim and
  site tests 52 passed; full suite `PYTHONPATH=src $V/bin/pytest -rs` 1541 passed, 32 skipped in 531.47s, exit 0,
  SHA-256 over `git diff` plus the two new files
  `d69d4b3380f2fc12fb54c8414e20d64189ad68e1b175aa150df028cde12a4a3d` identical before and after. The 32 skips are
  local: Playwright not installed (19), no isolation backend (7), `onnx` not installed (6). Collection 1573,
  matching `site/facts.py` `TEST_COUNTS.total`.
* NOT RUN: a real cloud provider, credentials, live hardware/GX10, and `site/build.py` and `site/check_site.py`
  (`markdown` not installed, not authorised to install).
* Next: WO 4.5 (optional pre-dispatch PII redaction), only after the orchestrator validates these records.

## Earlier checkpoint before WO 4.4 (2026-12-08, Phase 4: WO 4.2 and WO 4.3 passed independent review, committed locally; historical)

* Branch `feat/phase-4-cloud-burst`. Local commits: WO 4.1 `81225d4` ("Record the local-first cloud-burst
  design"), WO 4.2 `5b0dd0c8e1edac963d7e14298ff2141737564418` ("Add the opt-in cloud-burst configuration with
  hard caps"), WO 4.3 `c7081bf67a165ae3db018af8fd4e4452f500e0a4` ("Escalate to allow-listed cloud only after local
  options fail"). Not pushed. The eight untracked `.DS_Store` files are untouched. No GX10 contact, no provider
  contact, no credential used; no gateway was started in burst mode outside in-process loopback test fixtures.
  Phase 4 is in progress; WO 4.4 is not started.
* **Not production-usable yet.** Burst mode can escalate to a cloud deployment, but the spend and request caps are
  enforced only from WO 4.4, redaction only from WO 4.5, and cloud dispatch gets host confinement, credential
  reading and the `X-ModelSaar-Escalated-To-Cloud` header only in WO 4.6. Until then the mode is for fixtures.
* **WO 4.2 passed independent review in attempt 1 of 3** (configuration and load-time validation only).
  * `security.locality_mode` accepts `local_first_burst` (default still `local_only`); backends accept
    `locality: cloud`; a `burst:` section holds providers with their allowed hosts, a credential reference
    (`env` name or `file` path, never the key), a price table, `daily_spend_cap`, `monthly_spend_cap`,
    `daily_request_cap`, `pii_redaction` (`off`, `builtin`, `engine`) and `require_redaction`.
  * Refused with blocker and remedy: a cloud backend under `local_only` or `allow_remote`; a cloud host off the
    allow-list; missing caps (each, all, or no section); an inline secret (in a credential, a provider, the
    section, or `api_key` on a cloud backend), whose value is never repeated. Further refusals: a `burst:`
    section outside burst mode, `api_key_env` on a cloud backend, duplicate providers, hosts or prices, and a
    price for a non-cloud backend.
  * Defaults unchanged: an absent `burst:` is left out of every dump, so `Config()`, its YAML, the example
    config's YAML and `examples/config.example.yaml`'s `config_hash` (`6cf151ea32b4b25d`) match the Phase 3 tip
    `eb6d69f`, checked against `tests/fixtures/config_defaults_phase3_eb6d69f.json` (digests only).
  * Evidence: independent: ruff, whitespace, focused tests and the Phase 3 golden checks passed, and a separate
    check confirmed a malformed scalar credential is refused with the sample secret absent from the error.
    Claude: focused `-k "burst and config"` 24 passed; full suite 1495 passed, 32 skipped in 493.05s, exit 0.
* **WO 4.3 passed independent review in attempt 1 of 3** (the escalation predicate).
  * Burst mode routes, discovers and health-checks exactly as `local_only` for ordinary routing (a
    `local_only_routing` helper used by every existing `local_only` check). Cloud backends are never contacted
    except by an escalated dispatch; their deployments come from `models` declarations.
  * Each local candidate in L is classed H (required capability `unsupported`/`unknown`, alias vision, context
    exceeded), O (every other exclusion, plus unregistered alias members and backends with nothing registered),
    B (a fully measured estimate beyond the remaining `max_latency_ms` with `on_miss: reject`, or an admission
    wait that reached the remaining budget) or Q. After a B the remaining local candidates are re-evaluated in
    ranking order. Cloud is considered only when every candidate is H or B, or the alias names no local or
    `remote` member, and only among the alias's own cloud members that have every required capability
    `supported`, an allow-listed host and a price entry. A cloud deployment id requested directly gets 422.
    Tool follow-ups, continuations and pinned sessions never escalate. Escalated dispatch is once, with
    `failover_allowed=false`.
  * Decision records in burst mode carry `escalated_to_cloud`, `escalation_reason`, `local_classification` and
    `cloud` (metadata only); other modes' records are unchanged.
  * Review correction (still attempt 1 of 3): burst-mode diagnostics now name `local_first_burst` (doctor,
    pulls, hosted tools, layout and probe refusals, the not-contacted note), with `local_only` wording
    unchanged; `modelsaar doctor` no longer probes a cloud backend, proved by a loopback counter.
  * Tests: `tests/test_burst_escalation.py` covers all 13 ADR-002 cases, each asserting the fake cloud's
    request count (every path) and the per-candidate classification; `tests/test_burst_diagnostics.py` (6).
* Evidence, independent (WO 4.3): ruff clean; `git diff --check` clean; 51 targeted tests passed; full suite
  1527 passed, 32 skipped, 0 failed, exit 0. The reviewer's own environment cannot bind loopback sockets, so the
  full run used the approved local checkout and venv.
* Evidence, Claude (WO 4.3, corrected tree): `$V/bin/ruff check src tests` passed; `git diff --check` clean;
  new-file whitespace checks clean; focused `-k "burst or escalat"` 58 passed, 1501 deselected; locality and
  diagnostics neighbours 199 passed; full suite `PYTHONPATH=src $V/bin/pytest -rs` 1527 passed, 32 skipped,
  0 failed in 524.22s, exit 0, SHA-256 over `git diff` plus the two new test files
  `64a6a7472a87cb7c7887c4d15dd509f1ad9c700ea990d334d9b4ee9d28b8cd32` identical before and after. The 32 skips
  are local: Playwright not installed (19), no isolation backend (7), `onnx` not installed (6). Collection 1559.
* NOT RUN: a real cloud provider, credentials, live hardware/GX10, and `site/build.py` and `site/check_site.py`
  (`markdown` not installed, not authorised to install).
* Next: WO 4.4 (hard spend and request caps), only after the orchestrator validates these records.

## Earlier checkpoint before WO 4.2 and WO 4.3 (2026-12-08, Phase 4: WO 4.1 passed independent review, not yet committed; historical, WO 4.1 since committed as `81225d4`)

* Branch `feat/phase-4-cloud-burst`, created locally from the Phase 3 tip ("Document client targets and VRAM
  controls; record Phase 3"). Not pushed. The eight untracked `.DS_Store` files are untouched; no GX10 contact, no
  provider contact, no credential used.
* **WO 4.1 passed independent review in attempt 1 of 3.** The orchestrator approved ADR-002, now `accepted`.
  * *Scope:* one new design record, `docs/decisions/ADR-002-local-first-burst.md`; no code, configuration, test or
    site change. Everything it names is to be built by WO 4.2–4.7 and is NOT RUN until then.
  * *Content:* the `local_first_burst` mode and the `cloud` locality, distinct from `remote`; the provider and host
    allow-list; the work order's H/B/O/Q predicate and case table reproduced verbatim (42 lines); stricter
    refinements in §3.1; the flow; the WO 4.3 case list reproduced verbatim (31 lines); spend and request caps;
    redaction; provenance fields; error shapes; invariants; consequences, rejected alternatives and approval
    record.
  * *Review correction (still attempt 1 of 3):* the §3.3 intro and a duplicated fragment were replaced by one
    sentence. Refinement 7 dropped the earlier refusal of all-cloud aliases, which left case 9 with no valid
    request shape. It now refuses only a request that names a `cloud` deployment id directly
    (`422 no_eligible_deployment`, cloud count 0); an alias always goes through the predicate and considers only
    its own `cloud` members; a non-cloud alias member that is not registered, or whose backend failed discovery
    or health, counts in L as O; `no_local_candidate` applies only when the alias names no local or `remote`
    member. The case 9 fixture shape and its companion assertions (direct cloud id refused; an unregistered
    local member added gives O and no cloud) are recorded for WO 4.3. The predicate text did not change.
* Evidence, independent (the reviewer, on the corrected ADR): ruff passed; diff whitespace check passed; the
  predicate and case table reproduced exactly (42 lines) and the WO 4.3 case list exactly (31 lines); full
  loopback-enabled suite 1471 passed, 32 skipped in 490.53s, exit 0; SHA-256 over `git diff` plus the ADR
  `fe2aa48b302c26ba61afc71c7f8b785fb8bbc1c50d897c928aa49718be11c4ab`, identical before and after. The reviewer's
  first run was blocked by the sandbox; that is environmental, not a code failure.
* Evidence, Claude (attempt 1, corrected ADR): `$V/bin/ruff check src tests` passed; `git diff --check` clean;
  `git diff --no-index --check /dev/null` on the ADR clean; full suite 1471 passed, 32 skipped, exit 0 (1503
  collected; the duration line was suppressed by an extra `-q`), the same SHA-256 before and after. After the
  full-suite run, only the ADR status and approval-record wording, `PLAN.md` and this file changed to record the
  review; no test reads these files.
* NOT RUN: a real cloud provider, credentials, live hardware/GX10, and `site/build.py` and `site/check_site.py`
  (`markdown` not installed, not authorised to install).
* Next: WO 4.2, only after the orchestrator validates these records and the local commit.

## State (2026-12-08, Phase 3 complete: WO 3.9 passed independent review, committed locally)

* Branch `feat/phase-3-vram-clients`; WO 3.9 is committed locally as the Phase 3 closeout commit "Document client
  targets and VRAM controls; record Phase 3" (parent `6927395`, WO 3.8). Not pushed. The eight untracked
  `.DS_Store` files are untouched; no user settings file was read or written; no GX10 contact.
* **WO 3.9 passed independent review in attempt 1 of 3**, on the corrected tree (the integrations lede correction
  below). The reviewer's results: ruff passed; `git diff --check` clean; claim, site and stale-phrase tests 52
  passed; full suite 1471 passed, 32 skipped in 490.60s, exit 0; `git diff` SHA-256
  `0aaa4025393b166129b47e2dd3471c216b757f84937388088a23779db86285f`, identical before and after. The Cursor
  protocol gap stays NOT RUN. The orchestrator approved the Phase 3 closeout. (Claude's hash below, `dd7c0b62…`,
  was taken before this file was edited to record the evidence.)
* **WO 3.9 (Phase 3 closeout), attempt 1 of 3.**
  * *Claims registered:* `site/claims.json` and a new "Supplemental rows (added in WO 3.9 …)" subsection of
    `docs/site-claims.md` gain VC01–VC11, origin "WO 3.9 supplemental". Eight fixture rows cite existing Phase 3
    test nodes: VC01 operator `keep_alive` after chat, VC02 the cold-load penalty, VC03 residency and memory in each
    explanation, VC05 the Claude Code config, VC06 Claude Code-shaped Messages traffic, VC07 the Cursor text
    output, VC08 the Cline config and traffic, VC09 the OpenCode configs against the pinned schema subset and
    OpenCode-shaped traffic. Three are NOT RUN: VC04 a real Ollama `keep_alive` run; VC10 real use of Claude Code,
    Cursor and Cline, and of OpenCode beyond the 2026-12-05 V2 run, including whether Claude Code works given that
    it may send adaptive thinking, which ModelSaar refuses; VC11 a Cursor-shaped protocol test (Cursor's request
    shape is undocumented; none was invented). No row cites a live run. The registry grows from 441 to 452 rows;
    the counts table is updated. `I03` stays NOT RUN.
  * *Cited:* `docs/lifecycle.md` (VC01, VC04), `docs/routing.md` (VC02, VC03), `docs/clients/claude-code.md`
    (VC05, VC06, VC10), `docs/clients/cursor.md` (VC07, VC10, VC11; a new sentence states the missing Cursor
    protocol test as NOT RUN), `docs/clients/cline.md` (VC08, VC10), `docs/clients/opencode.md` (VC09, VC10).
  * *Site copy (source only; build and check NOT RUN):* `site/content/integrations.html` adds Claude Code, Cline
    and Cursor entries and corrects the OpenCode entry (V2 `@opencode/ai/providers/openai-compatible` recommended;
    V1 `@ai-sdk/openai-compatible` deprecated but still supported), each statement through `data-claim` VC ids,
    with NOT RUN written into each NOT RUN element. `site/content/docs-index.html` and `site/build.py` `DOC_PAGES`
    add the three client guides, so the new links resolve. `site/facts.py` adds the three `client-config`
    commands and three Client support rows with `fixture` evidence bound to VC06, VC07 and VC08 and NOT RUN
    notes.
  * *Tests:* `tests/test_claim_coverage.py` gains one appended test,
    `test_phase_3_docs_and_integrations_cite_exactly_their_registered_claims` (VC origin, status and tests; the
    NOT RUN set; both citation directions per page; the Cursor and Claude Code NOT RUN statements on the
    integrations page). Two existing assertions in `tests/test_site_claims.py` were updated to the new exact
    values, as the orchestrator directed: the inventory count 441 to 452, and the exact origin sets now including
    "WO 3.9 supplemental", plus an exact `{VC01…VC11}` line. Nothing was broadened, skipped or weakened.
  * Collection 1502 to 1503; `site/facts.py` `TEST_COUNTS.total` 1503.
* **Review correction (still attempt 1 of 3).** The integrations lede said Claude Code, Cursor, Cline and OpenCode
  were all "config generated and protocol-tested with fixtures", which implied a Cursor protocol test. It now says
  the Claude Code, Cline and OpenCode configs are generated and their protocol shapes fixture-tested, that Cursor's
  config output is fixture-tested, and, under VC11, "NOT RUN: Cursor-shaped protocol testing." Nothing else
  changed.
* Evidence (Claude, attempt 1, on the corrected tree): SHA-256 over `git diff` (WO 3.9 adds no new file)
  `dd7c0b62c6a3f2bf4cf9b6500d08e72cb3f32f2c8bd91767c5c40e95570cd4f5`:
  * `$V/bin/ruff check src tests`: All checks passed. `git diff --check`: clean.
  * `tests/test_claim_coverage.py`, `tests/test_site_claims.py`, `tests/test_site_stale_phrases.py`: 52 passed;
    the rendered integrations page validates with no errors.
  * Phase 3 focused (before the correction, which changed only page copy) (`-k "keep_alive or cold_load or memory or resident or client_config or claude_code or cline
    or opencode or cursor or phase_3"`): 158 passed, 1345 deselected.
  * Claim registry: 452 entries, 0 errors. Collection: 1503.
  * Mutation checks on the new test (before the correction), each restored byte for byte: 5 of 5 caught (Cursor NOT RUN span removed, a
    VC10 tag dropped, Claude Code real use claimed, VC11 marked fixture, the NOT RUN label dropped in
    `cursor.md`).
  * Full suite `$V/bin/pytest -rs`: 1471 passed, 32 skipped in 490.71s (the 32 baseline skips), the SHA-256
    identical before and after the run. Only this file was edited afterwards, to record these numbers; no test
    reads it.
  * NOT RUN: `site/build.py` and `site/check_site.py` (`markdown` not installed, not authorised to install).

### Phase 3 report (PLAN.md §4)

* **Orders completed:** all 9, WO 3.1–3.9, each passed independent review in attempt 1 of 3 and is committed
  locally.
* **Commits on `feat/phase-3-vram-clients`** (local only, not pushed), from the Phase 2 tip `b2cd3fb`: WO 3.1
  `07c5140`; WO 3.2 `8325989`; WO 3.3 `2b7f422`; WO 3.4 `3506c6b`; WO 3.5 `53b0d66`; WO 3.6 `6ac3e98`; WO 3.7
  `7a51783`; WO 3.8 `6927395`; WO 3.9 the closeout commit "Document client targets and VRAM controls; record
  Phase 3" (its own hash cannot be recorded inside it; see `git log`).
* **What Phase 3 built:** operator `keep_alive` after chat on managed Ollama backends; a tunable, visible
  cold-load penalty; residency and memory budget in every explanation; `client-config` targets for Claude Code,
  Cursor (text only) and Cline, and a refreshed OpenCode target; protocol fixture tests for Claude Code-shaped
  Messages traffic and for Cline- and OpenCode-shaped Chat Completions traffic.
* **Exit criteria (PLAN.md §5 Phase 3):**
  * Fixture tests cover `keep_alive` forwarding and the cold penalty, and show that pinned tool turns are
    unaffected: met (VC01, VC02).
  * Every client config has a protocol test: met for Claude Code (VC06), Cline (VC08) and OpenCode (VC09); **not
    met for Cursor** (VC11, NOT RUN): Cursor's request shape is undocumented and its requests come from Cursor's
    servers, so no shape was invented.
  * Real-client runs are labelled NOT RUN unless recorded: met (VC10; the one recorded run is OpenCode 2.3.0 V2 on
    2026-12-05).
* **Test counts against the baseline:** Phase 2 end: 1344 passed, 32 skipped, 1376 collected. Phase 3 final
  tree (independent run): 1471 passed, 32 skipped in 490.60s, 1503 collected, 127 more passing tests. The 32 skips are the same baseline skips. The claim registry grew from
  441 to 452 rows (VC01–VC11).
* **New NOT RUN items in Phase 3:** a real Ollama `keep_alive` run (VC04); real Claude Code, Cursor and Cline use
  and OpenCode beyond the 2026-12-05 run (VC10); a Cursor-shaped protocol test (VC11); a live cold-load penalty
  run and live memory explanations on real hardware; whether Cline's base URL needs `/v1`; Cline's Anthropic
  provider; the effect of OpenCode V2 `compatibility` fields; any Cursor tunnel; `site/build.py` and
  `site/check_site.py` throughout the phase (`markdown` not installed).
* **Open risks:**
  * Claude Code may send `thinking: {"type": "adaptive"}` for alias model ids; ModelSaar refuses it, so a real
    Claude Code session may be refused (orchestrator decision in WO 3.5: keep refusing with a typed 400 and remedy).
  * Cursor cannot reach a gateway on `127.0.0.1`; the only documented workaround (a public tunnel) exposes the
    gateway and sends prompts through Cursor's servers.
  * Client docs drift: Cursor's docs moved to docs.grok.com and OpenCode's moved to V2 within the phase; the
    sources are dated 2026-12-08.
  * The built site has not been checked; the new docs pages and links are verified only in source.
* **Invariants:** all seven held. No prompt text in logs, decisions or claims (canary tests in every new protocol
  test file); tri-state capabilities and 422 behaviour unchanged ("Computer Use" and image support show "yes"
  only for supported); tool follow-ups pinned with `failover_allowed=false` in every client-shaped test; no
  dependency added; every new docs or site claim is fixture-backed or labelled NOT RUN; no test deleted, skipped or
  weakened (two registry assertions updated to new exact values as directed); one branch, local commits only
  after validation, no remote writes, no GX10 contact.

## State (2026-12-08, Phase 3: WO 3.8 passed independent review, committed locally)

* Branch `feat/phase-3-vram-clients`; WO 3.8 is committed locally as "Refresh the OpenCode client target and its
  protocol tests" (parent `7a51783`, WO 3.7, "Add a Cline target to client-config"). Not pushed. The eight
  untracked `.DS_Store` files are untouched; no user settings file was read or written.
* **WO 3.8 passed independent review in attempt 1 of 3.** The reviewer's results on the final tree:
  * `ruff check src tests` passed; `git diff --check` clean.
  * `pytest -rs -k opencode`: 11 passed, 1491 deselected.
  * Full suite: 1470 passed, 32 skipped in 487.64s, exit 0. SHA-256 over the tracked diff plus the three new
    files `d73338beba9f6ffe6cdcb1c40549178f32b20201e3e66b8bc5a4443d2ed0a66c`, identical before and after.
  * The eight-file scope checked; the generated V1/V2 JSON confirmed unchanged and `opencode-v2` retained. No GX10
    contact and no remote write.

  (Claude's own hash below, `b52dada2…`, was taken before this file was edited to record the evidence, so it
  differs from the reviewer's final-tree hash.)
* **WO 3.8 (refresh the OpenCode target and its tests), attempt 1 of 3.**
  * *Emitted JSON unchanged.* Both `client-config opencode` (V1) and `opencode-v2` emit byte-for-byte the same JSON
    as before: SHA-256 `3d75692d67d70c7f1852e9f883a80242237e672a92b489d9135196c5216a96d5` over the V1, V2 and
    proposed-patch JSON for three targets, identical before and after the change. `opencode-v2` is kept.
  * *Wording only.* The V1 output now says the V1 top-level `provider` key is "DEPRECATED BUT STILL SUPPORTED"
    and recommends `opencode-v2` for new configs. Its Responses wording now matches `docs/clients/opencode.md`:
    ModelSaar's Responses subset has not been run with OpenCode (NOT RUN); it no longer says ModelSaar "does not
    implement" it. The V2 output names the 2026-12-08 sources, the redirect, the recorded 2026-12-05 OpenCode 2.3.0
    run, and labels other releases NOT RUN. Both headers carry the 2026-12-08 check date.
* **Sources (read 2026-12-08), and the schema diff since 2026-10-11:**
  * `opencode.ai/v2/docs/providers/` and `/v2/docs/migrate-v1/` redirect (301) to the same paths under
    `opencode.ai/docs/`, which now describe the V2 shape and list `@opencode/ai/providers/openai-compatible` for
    OpenAI-format APIs, with `/v1` in every example base URL. V1 keys appear only in the migration guide, which
    says "The V1 config format remains supported".
  * The config schema (`opencode.ai/config.json`, 75,825 bytes, SHA-256 `6fd8a9c8…c9be9b9`) accepts both shapes
    and marks top-level `provider` `"deprecated": true`. Every key either target emits is still present; V1
    `limit` and `cost` still require `context`/`output` and `input`/`output`, which are emitted. New V2
    `compatibility` fields exist; none is emitted. The migration guide maps `setCacheKey` to
    `compatibility.supportsPromptCacheKey`; ModelSaar does not emit it and its effect with OpenCode is unverified.
  * A subagent also reported a `streamUsage` statement in the docs; it was not found on the pages Claude read, so
    it is not used.
* **Tests (all new, no existing test changed):**
  * `tests/fixtures/opencode_schema_subset_2026-12-08.json`: a pinned subset of the schema (source, fetch date,
    full-schema SHA-256; only the property names and required lists the targets depend on). Tests never fetch.
  * `tests/test_client_config_opencode.py`, 7 tests: dated sources and `opencode-v2` kept; the fixture is pinned
    and records the deprecation; every V1 and V2 key emitted (three targets) is in the subset, with required
    `limit`/`cost` keys present, no V1 keys in a V2 entry and no `compatibility`; the exact emitted JSON; the V1
    text's deprecation label, V2 recommendation and Responses NOT RUN wording; the V2 text's sources and run record.
  * `tests/test_protocol_opencode.py`, 4 tests, with only the fields the 2026-10-11 source notes support (native
    `tools`, `stream: true`, no `tool_choice`; the system prompt and tool definitions are illustrative):
    the shape is accepted; a streamed turn returns reassembled native tool calls, a `tool_calls` finish and
    `[DONE]`, with `tools` forwarded and no `tool_choice` added; the `role: "tool"` follow-up stays pinned with
    `failover_allowed=false`, gets `502` with no other model asked under an injected HTTP 500 while a control
    turn fails over, and is served streamed after recovery with the `tool_call_id` intact; no canary reaches logs
    or decisions.
* **Mutation checks:** 120 s timeout per mutation, byte-for-byte backup restored, SHA-256 over `git diff` plus the
  three new files identical before and after. All 10 were caught:
  * V1 deprecation label dropped;
  * V2 not recommended in the V1 text;
  * Responses claim not labelled NOT RUN;
  * an extra V1 option key emitted;
  * a V2 `compatibility` field emitted;
  * a V1 key in a V2 model;
  * V1 `limit.output` dropped;
  * V2 releases not labelled NOT RUN;
  * tool round trip allowing failover;
  * tools not forwarded by the Ollama adapter.
* **Docs:** `docs/clients/opencode.md`: the check date, "Use V2 for new configs", V1 headed "deprecated but still
  supported", a "Sources and schema changes (2026-12-08)" section and an "OpenCode-shaped traffic (fixture tests)"
  section. Its API-mentioning units cite A02, A03 and A03a, or E03 with NOT RUN in their own text. No claim registry
  entry changed. `README.md` unchanged.
* Collection 1491 to 1502 (+11); `site/facts.py` `TEST_COUNTS.total` 1502.
* Evidence (Claude, attempt 1): on the tree whose SHA-256 over `git diff` plus the three new files is
  `b52dada27621170a5fbb2cb37a48a5b3819d3de48d00a8f77705ab6aef42cbb6`:
  * `$V/bin/ruff check src tests`: All checks passed.
  * `git diff --check`: clean; no whitespace errors in the three new files.
  * `$V/bin/pytest -rs -k opencode`: 11 passed, 1491 deselected.
  * Neighbour tests (`test_claim_coverage.py`, `test_site_claims.py`, `test_client_config_claude_code.py`,
    `test_client_config_cursor.py`, `test_client_config_cline.py`, `test_protocol_cline.py`,
    `test_hardening_2026_10_11.py`, `test_acceptance.py`, `test_site_stale_phrases.py`,
    `test_units.py::test_client_config_generation_and_idempotent_apply`,
    `test_units.py::test_cli_init_discover_explain_doctor`): 146 passed.
  * Claim registry: 441 entries, 0 errors. Collection: 1502.
  * Full suite `$V/bin/pytest -rs`: 1470 passed, 32 skipped in 490.84s (the 32 baseline skips), the SHA-256
    identical before and after the run. Only this file was edited afterwards, to record these numbers; no test
    reads it.
* NOT RUN: real OpenCode use beyond the recorded 2026-12-05 V2 run (OpenCode 2.3.0), including the V1 config and
  other releases; the effect of V2 `compatibility` fields; live hardware (no GX10); the site build/check
  (`markdown` unavailable).

## State (2026-12-08, Phase 3: WO 3.7 passed independent review, committed locally)

* Branch `feat/phase-3-vram-clients`; WO 3.7 is committed locally as "Add a Cline target to client-config"
  (parent `6ac3e98`, WO 3.6, "Add a Cursor client-config target"). Not pushed. The eight untracked `.DS_Store`
  files are untouched; no user settings file was read or written.
* **WO 3.7 passed independent review in attempt 1 of 3**, after the review correction below (the "Computer Use
  (tool/function calling)" label). Final reviewed tree: SHA-256 over `git diff` plus the three new files
  `e4a14d2c4aadf97c58aa06c75fed49d65dd476bc5e2809eb2b924a788f395a2d`, identical before and after the full run. On
  that tree:
  * `ruff check src tests` passed; `git diff --check` and the new-file whitespace checks clean.
  * `-k "cline"`: 12 passed, 1479 deselected. Neighbour tests: 114 passed.
  * Claim registry 441 entries, 0 errors; collection 1491.
  * Full pytest: 1459 passed, 32 skipped in 489.13s.
  * Independent final check by the reviewer: ruff passed, whitespace checks clean, `-k "cline"` 12 passed.

  The mutation results below stand: 8 of 9 caught (the missed one is equivalent), and the tenth, for the renamed
  field, caught. Real Cline, live hardware (no GX10), Cline's Anthropic provider and the site build remain NOT RUN.
* **WO 3.7 (`modelsaar client-config cline`), attempt 1 of 3.** Text only, like `cursor` and `open-webui`. It prints:
  * the provider type, Cline's "OpenAI Compatible", and why;
  * the base URL with `/v1`;
  * a key placeholder and the key file's path (the key is not read);
  * the model id;
  * each alias's context window, image support and "Computer Use (tool/function calling)", the labels of Cline's
    Model Configuration. "yes" appears only for a capability verified as supported; unsupported and unknown both
    show "no";
  * the sources, with the check date.

  `--apply`/`--dry-run` stop with "configured through its UI/env; nothing to apply" and write nothing.
* **Sources (read 2026-12-08):**
  * *Official docs:* docs.cline.bot pages for the OpenAI-compatible provider, the Anthropic provider, local models,
    and configuration. They give the setting labels and an example base URL with `/v1`, and say provider settings
    live in `~/.cline/data/settings/providers.json`. They do not state the tool-call wire format or streaming.
  * *Source:* github.com/cline/cline, branch `main`, no commit pinned. The provider code now lives in the SDK
    (`sdk/packages/llms/src/providers`). The OpenAI-compatible provider is `@ai-sdk/openai-compatible`'s
    `createOpenAICompatible` with `baseURL` and `includeUsage: true`. Requests go through `streamText`. Tools are
    native AI SDK tools, and tool results go back as `role: "tool"`. No XML tool-tag path was found in the files
    read; the agent loop package was not read.
  * *Unverified:* the request path and `stream_options` come from `@ai-sdk/openai-compatible`'s behaviour, and that
    package was not read. Which optional fields a given release sends, and whether `/v1` belongs in the base URL,
    are not confirmed.
* **Decision:** the OpenAI Compatible provider. Its traffic is ModelSaar's Chat Completions path: native tools,
  streamed relay with usage, and tool round trips pinned with `failover_allowed=false`. The Anthropic provider was
  not chosen, because Cline applies prompt caching and reasoning signatures there and offers extended thinking. The
  Messages translation records caching as advisory and refuses `thinking`. No protocol translation changed.
* **Tests:**
  * `tests/test_client_config_cline.py`, 7 unit tests: sources and dates, no patch, the provider type and why, the
    settings and per-alias configuration, no key printed, the `--docker` host, `--apply` refused, and the CLI end to
    end with HOME isolated.
  * `tests/test_protocol_cline.py`, 5 protocol tests:
    * the Cline request shape is accepted as sent;
    * a streamed turn returns native tool calls, a `tool_calls` finish, a usage chunk and `[DONE]`, with the tools,
      stream options, token limit and temperature reaching the backend;
    * the follow-up with `tool_calls` and `role: "tool"` messages stays pinned. Under an injected HTTP 500 it gets
      `502` and no other model is asked, while a control turn fails over. After recovery it is served, streamed,
      with the `tool_call_id` intact;
    * an image part goes to the vision deployment;
    * no canary reaches logs or decisions.

  No existing test was changed.
* **Mutation checks:** 120 s timeout per mutation, byte-for-byte backup restored, working diff SHA identical before
  and after. 8 of 9 were caught:
  * target not rendered;
  * base URL without `/v1`;
  * key printed when set;
  * image support claimed for every alias;
  * reachability not labelled;
  * key file path not shown;
  * tool round trip allowing failover;
  * tools not forwarded by the Ollama adapter.

  Missed: `stream_options` not forwarded. This mutant is equivalent on this path: the Ollama adapter always sets
  `stream_options.include_usage` on streamed requests (`adapters/ollama.py`), so the usage chunk still reaches the
  client.

  After the review correction below, the same 9 mutations were rerun on the corrected tree: the result was again
  8 of 9, each caught by the same test, with the same equivalent mutant missed. A tenth, added for the renamed field
  ("Computer Use" claimed "yes" for every alias), was caught.
* **Docs:**
  * new `docs/clients/cline.md`. Its API-mentioning units cite the fixture claims A02, A03, A03a and A04, or E03 with
    NOT RUN in their own text.
  * `README.md`: the `client-config cline` line and the guide link.

  No claim registry entry changed.
* Collection 1479 to 1491 (+12); `site/facts.py` `TEST_COUNTS.total` 1491.
* **Review correction (still attempt 1 of 3).** Cline's docs label the per-model tool capability "Computer Use"
  (for models with tool/function calling). The rendered alias row now reads "Computer Use (tool/function calling)
  yes/no" instead of "tools yes/no", so it matches Cline's panel. A note under the rows says "yes" appears only for
  a capability verified as supported, and unsupported and unknown both show "no" (unknown never qualifies). The
  value still comes from the alias contract's `supported` state, as before. Updated with it:
  * the focused assertions in `tests/test_client_config_cline.py`, plus one for the note. The rows are now sliced up
    to the note line, since the re-wrapped text no longer starts a line with "Set ";
  * the example and the field description in `docs/clients/cline.md`;
  * the wording here and in `PLAN.md`.
* Evidence (Claude, attempt 1 as first submitted, before the review correction): on the tree whose SHA-256 over
  `git diff` plus the three new files is
  `bd2c398b122111fed9220b6e50f3cd67b68ff7cbc932e6fd2f8ec3cdd2e0b59d`:
  * `$V/bin/ruff check src tests`: All checks passed.
  * `git diff --check`: clean; no whitespace errors in the new files.
  * `$V/bin/pytest -rs -k "cline"`: 12 passed, 1479 deselected in 2.75s.
  * Neighbour tests (`test_claim_coverage.py`, `test_site_claims.py`, `test_client_config_claude_code.py`,
    `test_client_config_cursor.py`, `test_hardening_2026_10_11.py`, `test_acceptance.py`,
    `test_units.py::test_client_config_generation_and_idempotent_apply`): 114 passed in 39.04s.
  * Claim registry: 441 entries, 0 errors. Collection: 1491.
  * Full suite `$V/bin/pytest -rs`: 1459 passed, 32 skipped in 482.72s (the 32 baseline skips), the SHA-256
    identical before and after the run. Only this file was edited afterwards, to record these numbers; no test
    reads it.
* Evidence (Claude, attempt 1 after the review correction): on the tree whose SHA-256 over `git diff` plus the
  three new files is `e4a14d2c4aadf97c58aa06c75fed49d65dd476bc5e2809eb2b924a788f395a2d`:
  * `$V/bin/ruff check src tests`: All checks passed.
  * `git diff --check`: clean; no whitespace errors in the new files.
  * `$V/bin/pytest -rs -k "cline"`: 12 passed, 1479 deselected in 2.95s.
  * Neighbour tests (the same seven targets as above): 114 passed in 38.99s.
  * Claim registry: 441 entries, 0 errors. Collection: 1491.
  * Full suite `$V/bin/pytest -rs`: 1459 passed, 32 skipped in 489.13s (the 32 baseline skips), the SHA-256
    identical before and after the run. Only this file was edited afterwards, to record these numbers; no test
    reads it.
* NOT RUN: a real Cline run; whether the base URL needs `/v1`; reachability of `127.0.0.1` from Cline (inferred from
  the docs' localhost examples); Cline's Anthropic provider against ModelSaar; live hardware (no GX10); the site
  build/check (`markdown` unavailable).

## State (2026-12-08, Phase 3: WO 3.6 passed independent review, committed as `6ac3e98`)

* Branch `feat/phase-3-vram-clients`; WO 3.6 is committed locally as "Add a Cursor client-config target" (parent
  `53b0d66`, WO 3.5, "Cover Claude Code's Messages traffic with protocol tests"). Not pushed. The eight untracked
  `.DS_Store` files are untouched; no user settings file was read or written.
* **WO 3.6 passed independent review in attempt 1 of 3.** Final reviewed tree: SHA-256 over `git diff` plus the
  two new files `5269e53b2909f688e2241f246b9a66f98f0ed0aa58c257dafb8201bdd32bffc8`, identical before and after the
  full run. On that tree:
  * `ruff check src tests` passed; `git diff --check` clean; no whitespace errors in the new files.
  * `-k "client_config and cursor"`: 7 passed, 1472 deselected. Neighbour tests: 71 passed.
  * Claim registry 441 entries, 0 errors; collection 1479.
  * Full pytest: 1447 passed, 32 skipped in 486.97s.

  Two review changes came before it: two long lines of the rendered text re-wrapped (meaning unchanged), and the
  security wording made precise in both the rendered text and the guide. Ordinary API-key authentication protects a
  tunnelled gateway only while `security.trust_loopback` stays disabled (the default); that is why the output and
  the guide say never to combine a tunnel or proxy with it, since forwarded requests arrive from `127.0.0.1` and a
  credential-less request from there is accepted when it is on. Two assertions in the new test file were updated
  to that wording. The attempt as first submitted is recorded below.
* **WO 3.6 (`modelsaar client-config cursor`), attempt 1 of 3.** Text only, like `open-webui`. It prints:
  * the base URL with `/v1`;
  * a key placeholder and the key file's path (the key is not read);
  * the alias names;
  * the sources, with the check date;
  * why `127.0.0.1` is unreachable;
  * the tunnel workaround and what it costs.

  `--apply`/`--dry-run` stop with the existing "configured through its UI/env; nothing to apply" and write
  nothing. No tunnel, no auth change, no plugin.
* **Sources (read 2026-12-08), kept apart in the output and in `docs/clients/cursor.md`:**
  * *Official docs.* `cursor.com/docs` and `docs.cursor.com` now redirect to `docs.grok.com` ("Cursor is now Grok
    Build"). The bring-your-own-key page says all requests are routed through the vendor's servers for final prompt
    building, and that the key is sent with every request. It does not document a base-URL field, `/v1` or custom
    model names. `cursor.com/security` was last updated 2026-08-25.
  * *Cursor support statements.* Staff answers on the official forum, threads 148311 (2026-01-08) and 152419
    (2026-02-22, 2026-05-22, 2026-05-25). They name Settings > Models > "Override OpenAI Base URL", and say that
    custom-URL requests still go through Cursor's backend. They say direct localhost and LAN connections are not
    supported, and give a public HTTPS endpoint (ngrok or Cloudflare Tunnel) as the workaround. The poster carries
    the forum's team flair; the forum's "staff" flag is not set. The orchestrator supplied these threads mid-attempt;
    Claude read both before citing them.
  * *Unverified:* the exact current UI, whether the base URL needs `/v1`, and how custom models are added and
    behave.
* **Tunnel trade-off, as documented.** A tunnel is not local-only:
  * it exposes the gateway beyond the machine; ordinary API-key authentication protects it only while
    `security.trust_loopback` stays disabled (the default);
  * every prompt and the key pass through Cursor's servers and the tunnel provider's network;
  * the docs say zero data retention does not apply with your own key;
  * that is why a tunnel must never be combined with `security.trust_loopback`: forwarded requests arrive from
    `127.0.0.1`, where a request without a credential is accepted when the setting is on;
  * forward only `/v1` paths;
  * use a dedicated, revocable key.

  The remedy is labelled NOT RUN.
* **Tests:** `tests/test_client_config_cursor.py`, 7 new tests named `test_client_config_cursor_*`:
  * target registration, sources and dates, no settings file, no patch;
  * the exact rendered output, with docs and support listed apart;
  * reachability, workaround and trade-off text;
  * no key printed when one is set;
  * `--docker` host;
  * `--apply` refused, with nothing written;
  * the CLI end to end against the fixture backend, with HOME isolated: no key in stdout or stderr, and no file
    written.

  No existing test was changed.
* **Mutation checks:** 120 s timeout per mutation, byte-for-byte backup restored, working diff SHA identical before
  and after. All 11 were caught:
  * target not rendered;
  * base URL without `/v1`;
  * key printed when set;
  * `trust_loopback` warning dropped;
  * workaround not labelled NOT RUN;
  * support URLs mixed into the docs list;
  * tunnel implied to stay local;
  * staff statement attributed to the docs;
  * exposure beyond the machine not stated;
  * only the first alias listed;
  * key file path not shown.
* **Docs:**
  * new `docs/clients/cursor.md`;
  * `README.md`: the `client-config cursor` line and the guide link.

  No claim registry entry changed; the API-mentioning units cite E03 with NOT RUN in their own text.
* Collection 1472 to 1479 (+7); `site/facts.py` `TEST_COUNTS.total` 1479.
* Evidence (Claude, attempt 1 as first submitted, before the review changes above): on the tree whose SHA-256 over
  `git diff` plus the two new files is
  `315fcd1966801bea25811934779697ff709acc326ad965dc62c59794758ee41c`:
  * `$V/bin/ruff check src tests`: All checks passed.
  * `git diff --check`: clean. `git diff --no-index --check /dev/null` on each new file: no whitespace errors
    reported.
  * `$V/bin/pytest -rs -k "client_config and cursor"`: 7 passed, 1472 deselected in 1.18s.
  * Neighbour tests (`test_claim_coverage.py`, `test_site_claims.py`, `test_client_config_claude_code.py`,
    `test_hardening_2026_10_11.py`, `test_units.py::test_client_config_generation_and_idempotent_apply`): 71 passed
    in 20.08s.
  * Claim registry: 441 entries, 0 errors. Collection: 1479.
  * Full suite `$V/bin/pytest -rs`: 1447 passed, 32 skipped in 483.10s (the 32 baseline skips), the SHA-256
    identical before and after the run. Only this file was edited afterwards, to record these numbers; no test
    reads it.
* NOT RUN: real Cursor use; any tunnel; live hardware (no GX10); the site build/check (`markdown` unavailable). The
  exact current Cursor UI, whether the base URL needs `/v1` and custom-model behaviour remain unverified.

## State (2026-12-08, Phase 3: WO 3.5 passed independent review, committed as `53b0d66`)

* Branch `feat/phase-3-vram-clients` at `3506c6b` (WO 3.4, "Add a Claude Code target to client-config", parent
  `2b7f422`; independently validated). Not pushed. The eight untracked `.DS_Store` files are untouched; no user
  settings file was read or written.
* **WO 3.5 passed independent review in attempt 1 of 3, and awaits its local commit.** Independent results on the
  exact reviewed tree:
  * `ruff check src tests` passed; `git diff --check` clean.
  * `PYTHONPATH=src pytest -rs -p no:cacheprovider tests/test_protocol_translations.py`: 61 passed.
  * Claim registry: 441 entries, 0 errors.
  * Full pytest: 1440 passed, 32 skipped in 487.48s.
  * SHA-256 of `git diff` before and after the full run:
    `3031e7003f2d8288ed91183a6eab18643fd6fb02f597afa63ccaef73bd913e19`, unchanged.

  The reviewer's first launch, in a restricted process, failed before any test ran because binding a local loopback
  port was denied. The same protocol command then passed with local test-network access. That launch is not a test
  failure.
* **Orchestrator decision:** keep refusing `thinking: {"type": "adaptive"}` with the typed 400 and its remedy (no
  translation change). The documented Claude Code alias compatibility risk (the finding below) stays open; a real
  Claude Code session is NOT RUN. `count_tokens` stays the existing typed 501; real client behaviour is NOT RUN.
  There was no GX10 or live hardware run and no site build. After the review only `PLAN.md` and this file were
  edited, to record it. The record below is the attempt as reviewed.
* **WO 3.5 (Anthropic Messages protocol tests for Claude Code traffic).** Evidence and decisions:
  * Source: <https://code.claude.com/docs/en/llm-gateway-protocol>, read 2026-12-08. It says token counting is
    optional ("falls back to a character-based estimate"), that Claude Code sends `thinking: {"type": "adaptive"}` for
    unrecognised model ids, and that it may send `output_config`, `context_management`, `cache_control`, tool
    `strict`/`defer_loading` and `role: "system"` entries. On a `400` naming the thinking type, Claude Code retries
    once with the other type.
  * `count_tokens`: kept as the existing typed `501 unsupported_protocol` (claim A17), not implemented. The docs call
    the endpoint optional, and an estimate here would be a ModelSaar guess presented as the model's count. How a real
    Claude Code reacts to the `501` is NOT RUN.
  * Refusals: every `400` refusal of something the gateway does not translate now carries
    `error.modelsaar.remedies` (`ProtocolError(remedies=…)`, `anthropic._bad`, with explicit remedies at each refusal
    and a default "remove `<param>`"). Which requests are accepted or refused is unchanged. Error bodies without a
    remedy are byte-identical (unit-tested). This answers the order's "typed error with a remedy" for Messages
    refusals.
  * Not changed: `thinking: {"type": "adaptive"}` is still refused (with a remedy). Accepting it as "the deployment
    decides its own reasoning" is a translation change for the orchestrator to decide, not made here.
  * **Finding (documentation, not a run):** because ModelSaar aliases are unrecognised model ids to Claude Code, a
    real Claude Code turn may be refused unless client-side thinking is off. The only switch the page names applies to
    specific Anthropic models. NOT RUN. Recorded in `docs/clients/claude-code.md`.
* Pinned-turn evidence (`test_messages_claude_code_streamed_tool_use_then_tool_result_stays_pinned_with_no_failover`):
  * A streamed turn with three tools returns two `tool_use` blocks from `ollama/small:1b`, with the full event
    sequence through `message_stop`.
  * That model is then set to answer HTTP 500. An ordinary turn fails over (control: `failover[0]` names it, and
    another deployment answers).
  * The streamed `tool_result` follow-up gets `502` (Anthropic envelope, `api_error`, `upstream_error`), and the
    fixture saw exactly one request, to `small:1b`. The decision has `failover_allowed: false`, `pin_reason:
    tool_round_trip`, `affinity.tool_round_trip` set to the issuing deployment, and only that deployment's own
    failure in `failover`.
  * After recovery, the same follow-up is served there, streamed.
* Tests: 22 new cases (10 test functions) appended to `tests/test_protocol_translations.py`, selected by
  `-k "claude_code or remedies_unit"`:
  * system blocks and three tools (translation exact; the backend gets the system role and the tools);
  * `tool_choice` `auto` with parallel disabled (the Ollama adapter's documented not-forwarded note is recorded),
    `none` (tools withheld, recorded), and `any` or a named tool (refused, not weakened);
  * the pinned streamed tool follow-up with the injected 500;
  * image blocks (vision-only routing, exact translation, refusals for images in tool results and file-id images);
  * `thinking` `adaptive` and `enabled` (typed `400` with a remedy);
  * `thinking` `disabled` served; replayed thinking history gets `422` with continuation blockers and remedies;
  * 12 unsupported-field cases, each a typed `400` with an exact remedy and nothing dispatched;
  * `count_tokens` (`501`, nothing dispatched);
  * no canary prompt text in any log record or decision;
  * a remedies unit test, including byte-identical bodies without a remedy.

  No existing test was changed.
* Mutation checks (120 s timeout per mutation, byte-for-byte backup restored, working diff SHA identical before and
  after): all 9 caught. They were: a tool round trip allowing failover, remedies omitted from the body, adaptive
  thinking silently accepted, `output_config`/`context_management` accepted, no default remedy (missed by the first
  run; explicit remedies for citations and metadata plus a unit test were added), citations silently dropped, tool
  `strict` accepted, later system blocks dropped, and an image silently dropped.
* Docs:
  * `docs/protocols.md`: one sentence on `error.modelsaar.remedies`.
  * `docs/clients/claude-code.md`: the fixture-verified Claude Code-shaped behaviour, the pinned-turn result, the
    `count_tokens` decision and the adaptive-thinking finding, all with NOT RUN labels.

  No claim registry entry changed.
* Collection 1450 to 1472 (+22); `site/facts.py` `TEST_COUNTS.total` 1472.
* Evidence (Claude, attempt 1): on the tree whose `git diff` SHA-256 is
  `f0e92b4828b4c278b841263f15c624513e541caafcf99aa808fc748a39e86f3d` (no new untracked files):
  * `$V/bin/ruff check src tests`: All checks passed. `git diff --check`: clean, after whitespace-only blank
    lines in the two docs were fixed.
  * `$V/bin/pytest -rs tests/test_protocol_translations.py`: 61 passed in 24.88s (39 existing + 22 new).
  * Focused `-k "claude_code or remedies_unit"`: 22 passed, 39 deselected in 8.58s.
  * Neighbour tests (`test_claim_coverage.py`, `test_site_claims.py`, `test_acceptance.py`,
    `test_hardening_2026_10_11.py`, `test_conversations.py`, `test_hosted_tools.py`): 149 passed in 86.69s;
    registry validator 441 entries, 0 errors (no claim changed); collection 1472.
  * Full suite `$V/bin/pytest -rs`: 1440 passed, 32 skipped in 485.35s (the 32 baseline skips), the SHA-256
    identical before and after the run. Only this file was edited afterwards, to record these numbers; no test
    reads it.
* NOT RUN: a real Claude Code session (the adaptive-thinking finding is from documentation only); live hardware (no
  GX10); the site build/check (`markdown` unavailable).

## State (2026-12-08, Phase 3: WO 3.4 passed independent review, committed as `3506c6b`)

* Branch `feat/phase-3-vram-clients` at `2b7f422` (WO 3.3, "Explain residency and memory budget in each decision",
  parent `8325989`; independently validated). Not pushed. The eight untracked `.DS_Store` files are untouched.
* **WO 3.4 passed independent review in attempt 1 of 3, and awaits its local commit.** Independent results on the
  recorded tree: ruff passed; tracked and new-file whitespace checks clean; `pytest -rs -k 'client_config and
  claude'` 10 passed, 1440 deselected; neighbour tests passed (claim, site, unit, hardening and the new tests); full
  suite `pytest -rs` 1418 passed, 32 skipped in 475.94s; SHA-256 over `git diff` plus `docs/clients/claude-code.md`
  and `tests/test_client_config_claude_code.py`
  `3a889bd4d388c083a9b0ff61ab79956b2ede27a41652e26d6ad8e87dc3e67da4`, unchanged before and after. After the review
  only `PLAN.md` and this file were edited, to record it. The NOT RUN items below stand. The record below is the
  attempt as reviewed.
* **WO 3.4 (`client-config claude-code`).** Design (chosen by Claude; reasons):
  * Sources, read 2026-12-08 (no "last updated" date shown on the pages):
    <https://code.claude.com/docs/en/llm-gateway-connect>, <https://code.claude.com/docs/en/llm-gateway-protocol>,
    <https://code.claude.com/docs/en/settings>, <https://code.claude.com/docs/en/env-vars>. They document:
    `ANTHROPIC_BASE_URL` without `/v1` (Claude Code appends `/v1/messages`); `ANTHROPIC_AUTH_TOKEN` sent as
    `Authorization: Bearer`; `~/.claude/settings.json` strict JSON with an `env` object; `ANTHROPIC_MODEL` and
    `ANTHROPIC_DEFAULT_{OPUS,SONNET,HAIKU}_MODEL`. Recorded in `docs/clients/claude-code.md` and in
    `clientconfig.CLAUDE_CODE_DOCS` / `CLAUDE_CODE_CHECKED`.
  * Token variable: `ANTHROPIC_AUTH_TOKEN` (Bearer), not `ANTHROPIC_API_KEY`. The gateway accepts both headers. The
    docs say `ANTHROPIC_API_KEY` replaces a subscription and needs a one-time approval in interactive mode.
  * Models: the model settings name ModelSaar aliases (first usable alias; haiku, used for background work, gets
    `auto-fast` when it exists), because Anthropic model names get `404 model_not_found` here.
  * Key: read from `server.api_keys_file` (first key) when the command runs. It is masked in everything printed,
    including `--apply` and `--dry-run`: that is the order's stated choice for `--apply`. The mask shows the key
    file path and the 12-character SHA-256 caller id. Only the settings file `--apply` writes holds the key.
    `ClientTarget.api_key` is excluded from the repr. The environment-variable form reads the key in the shell
    (`awk` over the key file), so it is never printed. With no key, a placeholder is printed and
    `--apply`/`--dry-run` stop, writing nothing.
  * `--apply`: the existing `apply_patch` path, unchanged for every other client: strict JSON, deep merge (other
    settings and other `env` variables kept), backup with the file's mode, an existing mode preserved, new files
    0600, `O_EXCL` temp file and rename, idempotent. The one addition is a warning when the file is readable by
    other users, because it holds the key; the mode is not changed. `apply_patch` results now also carry `mode`.
  * Not done (non-goals): no Claude Code plugin; the Anthropic translation is unchanged.
* Tests: new `tests/test_client_config_claude_code.py`, 10 tests, fixture only, temporary directories with `HOME`
  pointed at them (no real user settings file read or written; a test asserts the default `~/.claude` was not
  created). They cover:
  * the target, its default path and its sources;
  * the rendered output: base URL without `/v1` (docker host too), the six env keys, the docs URLs and date, the
    masked key, the shell form, the haiku fallback and the no-key placeholder;
  * the dry-run patch: merged, the file and its mode untouched, no backup, the key masked when shown, no key
    refused, a JSONC file refused;
  * a preserved mode for 0600, 0640 and 0644 with same-mode backups, plus idempotency;
  * a new file created 0600;
  * the key absent from a `DEBUG` log capture;
  * the CLI `--dry-run` and `--apply` with the key absent from stdout and stderr and present in the written file,
    the loose-mode warning, and an idempotent re-apply;
  * the CLI without a key.
  No existing test was changed.
* Mutation checks (120 s timeout per mutation, byte-for-byte backup restored, working diff SHA identical before and
  after): 9 of 10 caught. They were: dry-run output unmasked, `render` revealing the key, `/v1` added to the base
  URL, mode not preserved, the masked key written to the file, apply without a key, a shallow merge dropping `env`
  variables, the loose-mode warning removed, and haiku not using `auto-fast`. The one not caught, removing the
  CLI's `redact()` around `render()`, is equivalent: `render()` already masks the key, so the outer `redact()` is
  defence in depth.
* Docs: new `docs/clients/claude-code.md`; `README.md` (the client-config list and the client-guide links). No
  claim registry entry changed; the guide cites E03 (NOT RUN, client settings), A15 and A17.
* Collection 1440 to 1450 (+10); `site/facts.py` `TEST_COUNTS.total` 1450.
* Evidence (Claude, attempt 1): on the tree whose `git diff` plus the two new files hash to `fe80bc0f…`:
  * `$V/bin/ruff check src tests`: All checks passed. `git diff --check`: clean (the new files checked too).
  * `$V/bin/pytest -rs -k "client_config and claude"`: 10 passed, 1440 deselected in 1.95s.
  * Claim and client-config neighbour tests (`test_claim_coverage.py`, `test_site_claims.py`, `test_units.py`,
    `test_hardening_2026_10_11.py`, `test_client_config_claude_code.py`): 82 passed; registry validator 441
    entries, 0 errors (no claim changed); collection 1450.
  * Full suite `$V/bin/pytest -rs`: 1418 passed, 32 skipped in 477.78s (the 32 baseline skips), the hash identical
    before and after the run. Only this file was edited afterwards, to record these numbers; no test reads it.
* NOT RUN: a real Claude Code session through ModelSaar (WO 3.5 covers protocol tests for its traffic); live
  hardware (no GX10); the site build/check (`markdown` unavailable).

## State (2026-12-08, Phase 3: WO 3.3 passed independent review, committed as `2b7f422`)

* Branch `feat/phase-3-vram-clients` at `8325989` (WO 3.2, "Make the cold-load penalty tunable and visible", parent
  `07c5140`; independently verified: exact eight paths, no tracked changes). Not pushed. The eight untracked
  `.DS_Store` files are untouched.
* **WO 3.3 passed independent review in attempt 1 of 3, on the exact corrected tree (after the review follow-up
  below), and awaits its local commit.** Independent results: ruff passed; `git diff --check` clean;
  `pytest -rs tests/test_admin_console.py -k "memory or resident"` 8 passed, 91 deselected; claim, console,
  cold-load and auto-evict tests 169 passed; full suite 1408 passed, 32 skipped in 474.97s; `git diff` SHA-256
  identical before and after the run (`6e5c600a1eb691b54b598753420daf072e1a79c2b19592f8dc79f8f6bd9f10b9`).
  Claude's own record below is kept as it was: its first full run on that tree had one failure in the existing
  timing-sensitive repeatability test (`test_eval_stats.py`, policy "auto (live routing)"), followed by 15 of 15
  isolated passes and a passing full rerun; that failure is not proven unrelated. After the review only `PLAN.md`
  and this file were edited, to record it; no code, test or site file changed. The record below is the attempt as
  reviewed.
* **WO 3.3 (VRAM state in explanations).** Design (chosen by Claude; reasons):
  * Recorded at decision time, explained from the record. The router adds `memory` to each eligible candidate
    (`Candidate.memory`, `Router._memory_explanation`), next to the existing per-candidate `memory:` note, from
    `Admission.memory_view` (the same figures admission uses) and the adapters' residency reports. The console's
    `explain()` and `modelsaar explain` read only the record, as every other part of the explanation does, so a
    stored decision is explained with what was true then, not with today's residency.
  * Read-only: no new admission rule. The only addition to admission is `memory_holders(dep)`, an accessor. The
    eviction plan (`admission.eviction_plan`, set only with opt-in `auto_evict`) is asked when the choice does
    not fit, never carried out; what was really unloaded stays `Decision.evictions`.
  * Fields: `resident` (true/false/"unknown") and its basis (`observed`, `carried_forward`, `not_reported`,
    `not_yet_observed`); the resident set of the pool (or backend) and `residency_not_reported`; `budget` (null
    without `memory_gb`; else `memory_gb`, `margin_gb`, `in_use_gb`, `with_choice_gb`, `this_model_gb` and its
    source, `already_counted`, `fits`, `unknown`, `unattributed`, `observation_age_s`); `would_evict`
    (false/true/"unknown"), `evict`, `evict_basis`. The estimated load cost comes from the existing `cold_load`
    (0 when resident).
  * Unknown is "unknown", never 0: a runtime that does not report residency is never read as "not resident"; an
    unknown own figure makes `this_model_gb` and `with_choice_gb` unknown, an unknown other member makes
    `in_use_gb` unknown as well, and so does the candidate's own unknown figure once it is already counted, and `would_evict` is "unknown" whenever a counted figure is unknown (admission
    under `unknown_memory_policy: allow` still counts 0; the explanation does not show it).
  * Shown: `explain()` returns `memory` (the chosen candidate's) and each candidate view has one, with a one-line
    `summary`; `modelsaar explain` prints a `memory:` line for the chosen deployment; the console page has a
    "Memory and residency at decision time" section. Records from before WO 3.3 say "not recorded".
* Excerpt (fixture `hot:8b` resident at 6 GB by `/api/ps`, `cold:14b` declared 9 GB; budget 24 GB, then 12 GB with
  `auto_evict`; 1 GB margin):
  `ollama/cold:14b: resident no (the runtime's own list of resident models); resident in pool pool: ollama/hot:8b;
  memory budget 24.0 GB (margin 1.0 GB): in use 6.0 GB, 15.0 GB with this model (9.0 GB, operator override);
  estimated load 7200 ms (estimate, from memory-heuristic); would evict: no.` With the 12 GB budget:
  `... memory budget 12.0 GB ... would evict: yes (ollama/hot:8b).` A dry run never unloaded it.
* Review follow-up (attempt 1, before any commit): independent review found that a candidate of unknown size that
  admission already counts (assumed resident after it answered on a runtime with no memory report) got a numeric
  `in_use_gb` that silently left out its unknown size. Fixed in `Router._memory_explanation`: `in_use_gb` is
  "unknown" when an unknown figure is already in use, the candidate's own included. Admission is unchanged. A
  regression test (the 8th) dispatches once to such a runtime and checks `in_use_gb`, `with_choice_gb` and
  `would_evict` are "unknown"; it failed on the earlier code (`in_use_gb` was a number) and passes now.
* Tests: 8 new tests appended (7 in the reviewed attempt, then the regression test) to `tests/test_admin_console.py` (selected by `-k "memory or resident"`), fixture
  only: a resident choice (resident set, budget, use 6.0 GB with and without the choice, load 0, no eviction, exact
  summary); a cold choice (use 6.0 GB, 15.0 GB with it, its 9.0 GB, the `cold_load` estimate); a cold choice that
  does not fit under `auto_evict` naming the resident model it would evict, with no lifecycle request sent; a vLLM
  runtime without residency or memory reports, with and without a budget (resident, resident set, figures and
  `would_evict` all "unknown", budget "not configured"); an unknown neighbour assumed resident after it answered
  makes the pool's use unknown while the candidate's 9 GB stays known; recorded figures missing from a record show
  "unknown" and an older record says "not recorded"; `modelsaar explain` prints the `memory:` line. The 8th: an
  unknown-size candidate already counted after it answered shows its use as unknown. Each checks that a canary
  prompt appears in no output. No existing test was changed.
* Mutation checks (120 s timeout per mutation, byte-for-byte backup restored, working diff SHA identical before and
  after): all 10 caught - an unknown neighbour counted as 0 (missed by the first six tests; the seventh test was
  added for it), with-choice unknown shown as a number, own unknown as 0, a cold model's in-use including itself,
  unreported residency read as not resident, the eviction plan ignored, memory not recorded, a resident load not 0,
  the console showing unknown as 0, the explanation omitting memory.
* Docs: `docs/routing.md` (subsection "Residency and the memory budget in each explanation (WO 3.3)" with the
  excerpt), `docs/admin-console.md` (one bullet). No claim in `site/claims.json` changed.
* Collection 1432 to 1440 (+8); `site/facts.py` `TEST_COUNTS.total` 1440.
* Evidence (Claude, attempt 1, after the review follow-up): on the tree whose `git diff` hashes to `f81e8f9a…` (no new
  untracked files):
  * `$V/bin/ruff check src tests`: All checks passed. `git diff --check`: clean.
  * `$V/bin/pytest -rs tests/test_admin_console.py -k "memory or resident"`: 8 passed, 91 deselected in 3.72s (the
    regression test was renamed to contain "memory" so this selection includes it; it was first run as
    `-k already_counted_after` and failed on the code before the fix).
  * Claim, console and neighbour tests (`test_claim_coverage.py`, `test_site_claims.py`, `test_admin_console.py`,
    `test_cold_load_penalty.py`, `test_auto_evict.py`): 169 passed in 42.05s; registry validator 441 entries, 0
    errors (no claim changed); collection 1440.
  * Full suite `$V/bin/pytest -rs`, first run: 1 failed, 1407 passed, 32 skipped in 476.87s. The failure was
    `tests/test_eval_stats.py::test_the_report_statistics_repeat_across_runs_apart_from_measured_latency`, policy
    "auto (live routing)": two same-seed simulated runs differed. That policy keeps a wall-clock latency term (see
    WO 2.9 above: no universal fixed-seed guarantee). The test then passed 15 of 15 runs in isolation on the same
    tree, and a second full run passed: 1408 passed, 32 skipped in 476.11s. The tree hash was identical before
    and after each run. Read as a timing-dependent failure of an existing test under full-suite load; not proven
    unrelated, but the memory explanation is read-only and does not feed ranking. No test was changed for it.
  * Only this file was edited after these runs, to record them; no test reads it.
* Earlier evidence, before the review follow-up (superseded): focused 7 passed; neighbours 168 passed; full suite
  1407 passed, 32 skipped in 476.27s on the tree whose `git diff` hashed to `9fc06936…`.
* NOT RUN: a live run on real hardware (no GX10), a browser render of the console page (`console.js` was parsed
  with macOS JavaScriptCore via `osascript -l JavaScript`; no browser), the site build/check (`markdown`
  unavailable).

## State (2026-12-08, Phase 3: WO 3.2 complete)

* Branch `feat/phase-3-vram-clients`, WO 3.2 committed locally on top of `07c5140` (WO 3.1) as `8325989` ("Make the
  cold-load penalty tunable and visible"). Not pushed. The eight untracked `.DS_Store` files are untouched.
* **WO 3.2 (tunable cold-load penalty) passed independent review in attempt 1 of 3.** Independent results on the
  corrected tree: ruff clean; `pytest -rs -k 'cold or residency or load_aware'` 60 passed, 1372 deselected;
  claim/console tests 123 passed; `git diff --check` clean; full standard suite 1400 passed, 32 skipped in
  471.62s; tree hash identical before and after (`24ab51b6af723a3356e89acef7001c18e02babe9`).
  * Documentation precision correction before review (no code or test change): `docs/routing.md` no longer says
    "Ten minutes is more than any model load the gateway expects; the bound keeps the arithmetic finite", which
    nothing in the repository supports. It now says the 600000 ms ceiling matches `routing.load.min_gain_ms`
    (`config.py`, `le=600_000.0`) and bounds what an operator can configure. After it: `git diff --check` clean;
    `test_claim_coverage.py` and `test_site_claims.py` 32 passed; validator 441 entries, no errors. Claude's full
    suite below ran before this wording change; the independent full suite ran after it.
  * The record below is the attempt as reviewed.
  * Design (chosen by Claude as the order asks, with the reasons recorded in `docs/routing.md`):
    * `routing.cold_load_penalty`: milliseconds, not a multiplier, so it adds to the load estimate in that
      estimate's own units and still acts when the estimate is a default. Range 0 to 600000 (10 minutes, the
      ceiling `routing.load.min_gain_ms` already uses), `StrictInt | StrictFloat` (booleans and strings refused);
      negative values would reward cold models and are refused. Default 0.
    * In `rank()`: a non-resident candidate's `residency_cost` is `(load estimate + penalty) / largest unpenalised
      load estimate`. The divisor excludes the penalty so it always counts, even with a single cold candidate. With
      0 the earlier expression `load / max_load` is evaluated unchanged (a separate branch), so every residency cost,
      score and choice is bit-identical. Resident candidates: 0, untouched.
    * Load estimate: measured `load_ms` when a measurement has one, else the memory heuristic, else the default
      (`load_estimate_ms`, unchanged). Provenance per candidate: `measured` or `estimate`.
    * Visible: each candidate in the decision record carries `cold_load` = `{resident, load_estimate_ms,
      load_source, load_provenance, penalty_ms}` (numbers and fixed labels; `penalty_ms` 0 when resident); a
      penalised candidate gets the note `cold-load penalty: +N ms on the measured|estimate load`; the admin
      console's `residency_cost` basis names the penalty. The time-to-answer estimates (`timing.load_ms`, `eta_ms`)
      do not include it: they stay estimates of time.
    * Not changed: hard filters (ranking sees only eligible candidates); the pin step after ranking, which puts a
      pinned session, tool round trip or continuation first whatever the scores, and `failover_allowed=false`;
      `routing.load` selection and `allow_cold`; eviction; the admin console's editable settings list (the key is
      not made console-editable).
  * Decision-record excerpt (fixture: hot:8b resident, quality 0.82, 20 GB; cold:8b not resident, 0.86, 2 GB;
    penalty 20000 ms; chosen `ollama/hot:8b`; generated by a scratch script from the test helpers):
    `{"deployment": "ollama/cold:8b", "quality": 0.86, "residency_cost": 1.35, "score": 0.57, "notes":
    ["latency:size-heuristic", "load:memory-heuristic", "cold-load penalty: +20000 ms on the estimate load"],
    "cold_load": {"resident": false, "load_estimate_ms": 1600, "load_source": "memory-heuristic",
    "load_provenance": "estimate", "penalty_ms": 20000}}`; hot:8b: `residency_cost` 0.0, score 0.62,
    `cold_load` `{"resident": true, "load_estimate_ms": 16000, ..., "penalty_ms": 0}`. With penalty 0 the same
    pair chooses cold:8b.
  * Tests: new `tests/test_cold_load_penalty.py`, 21 tests, fixture only: 0 reproduces the earlier ranking exactly
    (all three profiles, against the earlier formula, and explicit 0 equals the default); a higher penalty switches
    to the resident candidate 0.04 lower in quality (5000 ms does not, 20000 ms does), in `rank()` and through the
    gateway; resident candidates are untouched by any penalty; measured, memory-heuristic and default provenance;
    bounds 0 to 600000 accepted and round-tripped through `model_dump` and YAML, -1, -0.5, 600001, `true`,
    `"5000"`, `null` refused; the default is 0 in the effective config; the per-candidate record, its fixed labels,
    no canary prompt text in the decision; timing excludes the penalty; the console wording; a hard filter (vision)
    keeps the only eligible cold model at the maximum penalty; a tool follow-up stays on its deployment with
    `failover_allowed` false and `pin_reason` `tool_round_trip` at 0, 20000 and 600000 ms while the same text
    without the tool result moves; a pinned session stays at the maximum penalty. No existing test was changed.
  * Mutation checks (120 s timeout per mutation, byte-for-byte backup restored, working diff SHA identical before
    and after): all 10 caught - penalty ignored, penalty on resident candidates, penalty renormalised away, a
    resident candidate showing a penalty, the provenance label, the record omitted, bounds and strictness, the upper
    bound, the pin not forced after ranking, the console wording.
  * Docs: `docs/routing.md` (the `residency_cost` row, a "Cold-load penalty" subsection with the config, units,
    range and reasons, default, what it never changes, the record, and the excerpt). No claim in `site/claims.json`
    changed; a live run with a penalty is NOT RUN.
  * Collection 1411 to 1432 (+21); `site/facts.py` `TEST_COUNTS.total` 1432.
  * Evidence (Claude, attempt 1): on the tree whose `git diff` plus `tests/test_cold_load_penalty.py` hash to `1259bec7…`:
    * `$V/bin/ruff check src tests`: All checks passed.
    * `$V/bin/pytest -rs -k "cold or residency or load_aware"`: 60 passed, 1372 deselected in 31.79s.
    * Claim and console tests (`test_claim_coverage.py`, `test_site_claims.py`, `test_admin_console.py`): 123 passed
      in 22.62s; registry validator 441 entries, no errors (no claim changed); `git diff --check` clean.
    * Full suite `$V/bin/pytest -rs`: 1400 passed, 32 skipped in 471.95s (1432 collected; the 32 baseline skips), the
      hash identical before and after the run. Only `PLAN.md` and this file were edited afterwards, to record these
      numbers; no test reads them.
    * NOT RUN: a live run with a penalty (no GX10), the site build/check (`markdown` unavailable).

## State (2026-12-07, Phase 3: WO 3.1 complete)

* **WO 3.1 passed independent review in attempt 1 of 3** (independent, on the exact corrected tree: ruff clean;
  `-k keep_alive` 36 passed, 1375 deselected; claim registry 441 entries, 0 errors; `git diff --check` clean; full suite
  1379 passed, 32 skipped in 469.15s) and was committed locally as `07c5140` ("Let operators set Ollama keep_alive for
  inference", parent `b2cd3fb`, 13 files). Not pushed. The record below is the attempt as reviewed.

* Branch `feat/phase-3-vram-clients`, created from the Phase 2 tip `b2cd3fbf96082d0a8f82bc9a532b39112473a9e1`
  ("Document the stratified evaluation suite and record Phase 2"). Nothing staged or committed; not pushed. The eight
  untracked `.DS_Store` files are untouched.
* **WO 3.1 (configurable Ollama `keep_alive` on inference), attempt 1 of 3: implemented with a design correction,
  awaiting independent review.**
  * Sources (given by the orchestrator, checked 2026-12-07, cited in `docs/clients/ollama.md`):
    <https://github.com/ollama/ollama/blob/main/docs/api/openai-compatibility.mdx> lists the supported fields for
    `/v1/chat/completions` without `keep_alive`; <https://github.com/ollama/ollama/blob/main/docs/faq.mdx> documents
    `keep_alive` on native `/api/chat` and `/api/generate`; <https://github.com/ollama/ollama/blob/main/api/types.go>
    defines `ChatRequest.keep_alive`.
  * Path chosen and why: the endpoint conclusion (the OpenAI-compatible chat endpoint does not honour `keep_alive`) is an
    inference from the published supported-field list, not verified on a runtime, so the order's fallback applies. The
    chat request is unchanged; the configured value is sent afterwards by the documented prompt-less native
    `POST /api/generate` with `keep_alive: "<N>s"` (the call explicit loads already use). That call loads a model that
    is not resident (the FAQ's preload); Ollama documents no refresh-only request.
  * Design, as confirmed and then corrected:
    * values: whole seconds 1 to 604800 (`KEEP_ALIVE_MAX_S`), strict integers (a bool or `"5m"` is refused); omitted
      means nothing is sent; `0` and negatives are config errors (confirmed before implementation);
    * timing: in the background after a status 200 answer, or when a status 200 stream is closed; the answer never
      waits (confirmed);
    * scope: every chat through the Ollama adapter on generative deployments; not embeddings, not `/v1/decisions`
      (confirmed);
    * safety, **corrected**: first confirmed as "any Ollama backend, no `lifecycle.managed` needed, skip while draining
      or locked, max with the remaining lease". The orchestrator's review of the remaining edge (the call can load a
      model that is no longer resident, outside admission, on a backend the gateway promises never to load on)
      superseded that choice. Now: `keep_alive_s` requires `lifecycle.managed: true` (config error otherwise, for the
      backend and for a `deployments[]` override), and the refresh is sent only (1) on a managed backend, checked again
      at run time, (2) with no lifecycle lock held and no alias draining, (3) under the lock, after a fresh `/api/ps`
      listing (bounded to 10 s) shows the model resident, (4) inside a reservation from the new synchronous
      `Admission.try_acquire`: no queueing (a full slot or one with requests waiting refuses), no `make_room`, within
      the pool's slots and memory budget. Otherwise it is skipped with a fixed outcome code. The reservation is
      released with `record_use=False`, so the eviction LRU time is unchanged. The value is still the larger of the
      configured seconds and the longest remaining lease. An adapter without the guard sends nothing.
    * remaining window, documented: between the listing and the call (one local round trip) the runtime's own expiry,
      an `ollama stop` or another client could unload the model, and the call would load it again; it is then inside a
      held reservation, so counted in the pool's slots and budget.
  * Config: `BackendConfig.keep_alive_s` (validator: `type: ollama` and `lifecycle.managed: true`),
    `DeploymentOverride.keep_alive_s`, and a `Config` check that an override with `keep_alive_s` names a configured,
    managed Ollama backend. Precedence in `Router._apply_overrides`: deployment, else backend, else None, stored as
    `Deployment.keep_alive_s` (not a fingerprint input). `LifecycleConfig.keep_alive_s` (explicit loads) and the
    per-backend lifecycle status are unchanged.
  * Code: `OllamaAdapter.chat` schedules the refresh (`_schedule_keep_alive`; tasks tracked, cancelled in `aclose`;
    `settle_keep_alive` for tests); `UpstreamStream.on_close` hook in `adapters/base.py`;
    `LifecycleManager.keep_alive_after_chat` / `_keep_alive_refresh` is the guard, installed on every Ollama adapter;
    `Admission.try_acquire` and `Reservation.release(record_use=...)` in `routing/admission.py` (additive: existing
    callers are unchanged). Outcomes: logged with the deployment id and code only, counted and kept (last 50,
    `{at, deployment, outcome}`) under `keep_alive_refresh` in `GET /admin/lifecycle`; not in the lifecycle `history`,
    decision records or exports. Client `keep_alive` handling in `protocol/openai.py` and `protocol/decisions.py` is
    unchanged (no edit).
  * Tests: `tests/test_keep_alive.py`, 35 tests, all fixture (`testing/fakebackend.py`). Configured value reaches the
    fake as `{"keep_alive": "300s", "has_prompt": false}` and forwarded chat fields never contain `keep_alive`;
    deployment override wins, and alone applies to that deployment only; streamed chat sends it after close; a failed
    answer sends nothing; no setting sends no call and no field; non-generative roles never; client `keep_alive` still
    400 "unsupported request field(s)" with and without the setting, streamed and not, nothing reaches the backend;
    range, type, backend-type and **managed** config errors (backend and override); lifecycle status and fingerprints
    unchanged; **skip codes**: draining, lifecycle operation (lock), not resident (also when the registry still says
    loaded), residency unreadable, unmanaged at run time, no guard; **no queue** (a full one-slot pool refuses at once
    with `waiting` 0, and a free slot with a request waiting is not taken); **no eviction** (a resident model over the
    pool budget with `auto_evict` on is skipped as `skipped_memory_budget`, `make_room` is never called, no
    load/unload reaches the fake); the LRU time is unchanged; the refresh reservation is released; a later unload's
    `keep_alive: 0` comes after it; a 900 s lease raises a 60 s setting to 880 to 900 s; logs and the status record
    carry ids and codes only (a canary prompt and a canary in an upstream error are absent); a failure logs
    `failed_connect`. One fixture adjustment: the fake Ollama does not mark a model resident when it answers chat (a
    real runtime has it loaded), so the override test marks `big:27b` resident first. Nothing removed, skipped or
    weakened; the 26 attempt-1 tests are kept (adapted to managed backends and the outcome codes) and 9 added.
  * Found by tests in this attempt and fixed in the code: `keep_alive_s: true` was accepted as 1 s (pydantic lax int);
    the fields are now `StrictInt`.
  * Mutation checks (harness with a 120 s per-mutation timeout, a byte-for-byte backup restored in `finally`, the
    working diff's SHA compared before and after: identical). All 19 caught: accepting any status, dropping the stream
    hook, the drain/lock skip, the lease maximum, the override, the backend-type validator, the role check, sending
    without the lock, the residency check, treating an unreadable listing as resident, the run-time managed check, a
    blocking/evicting `acquire` instead of `try_acquire`, `record_use`, not releasing the reservation, overtaking a
    queue, the memory budget, both managed validators, and an unguarded fallback send. Incident: an earlier harness had
    no timeout; the drain/lock mutation deadlocked a test (the test holds the lock and the mutated refresh waits for
    it), the run was stopped on the orchestrator's instruction, the one leftover mutation (the deleted lock/draining
    checks in `_keep_alive_refresh`) was found and restored exactly, and the two runs before it (non-200 guard, stream
    hook) had lost their output. The test now bounds those calls with `asyncio.wait_for(..., 5)`, so the drain/lock
    and lock mutations fail instead of hanging (rechecked: both caught by failure).
  * Docs: `docs/clients/ollama.md` (sources with the check date, path and why, configuration with
    `lifecycle.managed: true`, timing, the guard and its skip codes, the remaining window, value-free records, and a
    "Design correction" section with the reason); `docs/lifecycle.md` "Operator `keep_alive` after chat" section.
    Endpoint statements on the client page cite existing claims F07 (fixture) and E03 (NOT RUN, labelled in the
    text); no claim was added (registry 441 entries).
  * Collection 1376 to 1411 (+35); `site/facts.py` `TEST_COUNTS.total` 1411.
  * Evidence (Claude):
    * Pre-correction tree (the design before the correction, 26 keep_alive tests, collection 1402): full suite
      `$V/bin/pytest -rs` 1370 passed, 32 skipped in 466.84s; `-k keep_alive` 27 passed, 1375 deselected in 8.35s.
      These belong to that tree only, not to the corrected one.
    * Corrected final tree: tree hash `4c487e46…` of `git diff` (the untracked new files are covered by their own runs below):
      * `$V/bin/ruff check src tests`: All checks passed.
      * `$V/bin/pytest -rs -k keep_alive`: 36 passed, 1375 deselected in 12.10s (35 in `tests/test_keep_alive.py`
        plus the existing `tests/test_decisions_endpoint.py` refusal test).
      * Neighbouring suites (every test file that mentions admission, plus `test_ollama_fields.py`,
        `test_claim_coverage.py`, `test_site_claims.py`; 24 files): 516 passed in 276.75s.
      * Registry validator: 441 entries, no errors. `git diff --check`: clean.
      * Full suite `$V/bin/pytest -rs`: 1379 passed, 32 skipped in 469.54s (1411 collected; the 32 skips are the
        baseline skips). The working diff's SHA was identical before and after the run. Only `PLAN.md` and this file
        were edited afterwards, to record these numbers; no test reads them.
    * NOT RUN: a real Ollama run, a real client run through ModelSaar with `keep_alive_s`, and the site build/check
      (`markdown` unavailable). No GX10, live service, network or credentials were used.

## State (2026-12-07, Phase 2 complete)

* Branch `feat/phase-2-eval`, created from the Phase 1 tip `2c7c15e` ("Document Phase 1 onboarding changes and
  record the phase"). No other branch was created or changed. Not pushed.
* **WO 2.10 complete.** It passed independent review in attempt 1 of 3 and was committed locally on
  feat/phase-2-eval as "Document the stratified evaluation suite and record Phase 2", the Phase 2 closeout commit.
  Not pushed, no remote writes. Phase 2 closeout (WO 2.10 section of `docs/work-orders/phase-2-eval.md`):
  documentation and evidence only. No source file changed.
  * `docs/evaluation-suite2.md`: stale statements corrected ("planned"; "no command-line option loads suite 2";
    "running suite 2 through `modelsaar eval` is NOT RUN" now reads: simulated via `--suite suite2`, live NOT RUN).
    New "Commands" section (generator check, the suite 2 tests, `--suite suite2 --limit 60`, the report command,
    live NOT RUN) and "Phase 2 claims" section; "Not covered here" links the WO 2.8 and 2.9 sections.
  * Claims: 13 rows EV01–EV13, origin "WO 2.10 supplemental", in `docs/site-claims.md` (new supplemental
    subsection; Counts 428 to 441: fixture 226 to 237, NOT RUN 156 to 158, live 46 unchanged) and
    `site/claims.json`. EV01–EV11 are fixture with simulated (fake loopback) test evidence only; EV12 (live suite 2
    comparison, pending the user's decision on a GX10 window) and EV13 (real per-stratum model accuracy) are
    NOT RUN and say so in every sentence that cites them. Each sentence carries `<!-- claim: ID -->`; EV12 is also
    cited in `docs/evaluation.md` (WO 2.9 evidence), whose WO 2.9 test list now says 8 tests (the new `--limit`
    test). No site page, benchmark number or live-run record changed.
    The WO 1.1 gap list and its "NOT RUN by note" line are kept as written (they describe the WO 1.1 rows).
  * Tests (exact-value updates and additions only; nothing removed, skipped or weakened):
    * `tests/test_site_claims.py`: inventory 428 to 441, the origin set gains "WO 2.10 supplemental", and the WO
      2.10 ids are exactly EV01–EV13.
    * `tests/test_claim_coverage.py`: new `test_phase_2_docs_tag_their_statements_with_registered_simulated_or_not_run_claims`
      (ids registered; NOT RUN cited only with the visible label; every unit of "Phase 2 claims" but its intro
      carries a claim; each EV id cited on every registered page; fixture rows cite tests and no live record; EV12
      and EV13 are the NOT RUN ones). Mutation checks, each on a copy restored byte for byte (`cmp`): an untagged
      EV08 bullet, an EV12 bullet without its NOT RUN label, and an untagged sentence added to the section each
      fail it. Orchestrator steering during attempt 1: a first draft added an assertion that could never fail
      (`untagged_md(section, None)`), and the draft then removed it; it is replaced by the meaningful check above
      (every unit but the intro is tagged), keeping the regression intent.
    * `tests/test_eval_report.py`: new `test_suite_limit_keeps_the_first_tasks_in_suite_file_order`, backing the
      documented `--limit` behaviour (EV03).
    * Collection 1374 to 1376; `site/facts.py` `TEST_COUNTS.total` updated to 1376.
  * Independent review gap (attempt 1, fixed before re-review): `docs/evaluation.md` also states Phase 2 claims, but
    only EV12 named it. Audit and fix, using the existing ids only (no new row, no benchmark number):
    * tags added at the statements: EV09 (intro, the WO 2.7 methods bullets, "Unchanged"), EV13 ("Real-model
      statistics are NOT RUN"), EV10 (WO 2.8 selection, labels, no test tuning, simulated config hash), EV12 (WO 2.8
      "Live runs are NOT RUN"), EV03 (WO 2.9 `--suite` bullet), EV11 (WO 2.9 report flags, determinism, auto caveat,
      content), EV06 (WO 2.5a value-free details), EV08 (the skipped `code_exec` sentence);
    * `docs/evaluation.md` added to the pages, with accurate `where` text, of EV03, EV06, EV08, EV09, EV10, EV11
      and EV13 in `site/claims.json` and `docs/site-claims.md` (EV12 already had it);
    * `test_phase_2_docs_tag_their_statements_with_registered_simulated_or_not_run_claims` extended: per page, the
      EV ids cited equal the EV ids registered for it (both directions); the `docs/evaluation.md` set is exactly
      those eight; the WO 2.7, 2.8 and 2.9 sections each cite exactly their rows. Mutation checks on a copy restored
      with `cmp`: removing every EV10 or every EV03 tag, or adding an EV01 tag to `docs/evaluation.md`, each fail it.
      Removing a single EV10 tag while others remain in the section passes: the check is per page and section, not
      per sentence.
    * Reruns: `ruff check src tests` passed; registry, coverage and report tests 40 passed; validator 441 entries,
      no errors; collection 1376. These focused tests and the validator passed on the final tree. Claude's full
      suite (1344 passed, 32 skipped) ran before this fix, which changed only docs, the registry and one test
      function; no full suite has been run by Claude on the final tree.
  * Exact command `$V/bin/modelsaar eval --mode simulated --suite suite2 --limit 60` (run from `/private/tmp`,
    git `bad166c`): exit 0 in 1.2 s. `--limit 60` keeps the first 60 suite tasks, which are all `general_chat` (30
    calib, 30 test); every policy scored 0.000 [0.0, 0.114] over 30 test tasks with 0 violations; auto against
    the strongest single model (`sim/sim-code:7b`) 0.0 [0.0, 0.0], "not established (CI includes 0)"; routing
    config hash `6a2f15d4…2e9a` before and after the test split. Simulated: fake backends, not model quality.
  * Registry validator (`site/claim_registry.py` `validate_registry` on `site/claims.json`): 441 entries, no
    errors (fixture 237, live 46, NOT RUN 158). `gen_suite2.py --check` exit 0. Focused
    `tests/test_site_claims.py tests/test_claim_coverage.py tests/test_eval_report.py`: 40 passed.
  * Full suite (Claude, not on the final tree): `ruff check src tests` passed; `pytest -rs` 1344 passed, 32
    skipped in 459.62s (the baseline skips); `git diff --check` clean. That run preceded two doc-only edits (the
    `docs/evaluation.md` test count and one progress line) and the docs/registry/test-only fix for the review gap
    below. On the final tree: `ruff check src tests` passed, the focused registry, coverage and report tests passed
    (40), the registry validator passed (441 entries, no errors), and `git diff --check` is clean.
  * Independent review of the final tree (passed, attempt 1 of 3): `ruff check src tests` passed;
    `python scripts/gen_suite2.py --check` passed for all six suite files; focused claim coverage, registry and
    report tests 40 passed; full `pytest` **1344 passed, 32 skipped in 457.24s** (the skips: optional Playwright
    browser tests, sandbox backend tests because this Mac has no enabled isolation backend, and ONNX tests because
    `onnx` is not installed); registry validator 441 entries, no errors; `git diff --check` clean. This is the
    standard gate on the final tree.
  * NOT RUN: a live GX10 suite 2 evaluation (EV12) and real per-stratum model accuracy (EV13); the site build and
    check (`markdown` unavailable); publishing; pushing.
* **WO 2.9 complete.** It passed independent review in attempt 1 of 3 and was committed locally on
  feat/phase-2-eval as "Render reproducible Markdown and HTML evaluation reports". Not pushed, no remote writes.
  Reproducible Markdown and HTML report (WO 2.9 section of `docs/work-orders/phase-2-eval.md`).
  * New `src/modelsaar/evaluation/report.py`: `policy_selection`, `report_sections`, `render_markdown`,
    `render_html` (inline style only; no script, asset or link). Reads only outcome fields from the records.
  * `harness.py` (sha256 `e1e14367274d73408385f2971c70624db4b50dba6c409910fc0f363743733518`): `SUITES`,
    `load_suite`, `suite_revision` (per-file, combined and run SHA-256s), and `run_eval_cli` handling `--suite`
    (refused with `--tasks`), `--report-md` and `--report-html`. The text report, `evaluate` and every policy are
    unchanged. `tests/test_judge.py` pin updated exactly (now `..._wo_2_9_version`). `cli.py`: the three flags.
  * Determinism rule (orchestrator steering during attempt 1: choose a conservative rule, never fake timings or
    force a policy). fixed-fast (lowest measured calib p50) was `sim/sim-small:1b` in one same-seed suite 2 run and
    `sim/sim-code:7b` in the others, so fixed-fast and rules are always left out. fixed-strong and the strongest single
    model are left out on a top-calibration-success tie, along with `generated_at`, latencies, overhead, paths and
    deployment fingerprints (they hash the per-run loopback port in simulated mode). The report's "Excluded from
    this report" section names each item with its reason. auto is kept: its ranking includes a latency cost from the
    calib p50, but its per-task deployment, outcome and status were identical in a sample of 7 same-seed suite 2
    runs (seed 7). Wording made precise after code review: the renderer is deterministic for a fixed report
    projection; the exact same-seed CLI pair was byte-identical; the 7-run sample found auto stable, but timing
    could still change it, so there is no universal fixed-seed guarantee (stated in the module, the report's
    intro and Routing section, and `docs/evaluation.md`).
  * Exact CLI twice (`--suite suite2 --seed 7`, outputs in `/private/tmp`): Markdown
    `75990f0abd15ea3ae73669653a3816e9bc7ffbbadcaa455a8e7c51ec7c29635c` both runs, HTML
    `dc59d826d4d80df5c07d47079518b59a7adb66d359374baf7641528863dfcedd` both runs; `cmp` identical. A first
    version that listed fingerprints differed in exactly those three lines.
  * `tests/test_eval_report.py` (7 tests): two-run byte identity, exclusions stated, self-contained HTML, canary
    absent from Markdown/HTML/JSON/checkpoint/stdout, tie rule, renderers ignore record text, `--suite` with
    `--tasks` refused. Collection 1374 (`site/facts.py` updated). Docs: `docs/evaluation.md` WO 2.9 section.
  * Gates on the final tree (Claude): `ruff check src tests` passed; `gen_suite2.py --check` exit 0; focused
    report/judge/site-claims tests 29 passed; full suite 1342 passed, 32 skipped in 459.13s; `git diff --check`
    clean.
  * Independent review (attempt 1 of 3, passed): renderer, CLI wiring, canary coverage, filters and final docs
    reviewed; `ruff check src tests` passed; `gen_suite2.py --check` exit 0; focused
    `pytest -k "eval_report or judge or site_claims"` 33 passed, 1341 deselected; exact CLI twice plus `cmp`:
    Markdown `75990f0abd15ea3ae73669653a3816e9bc7ffbbadcaa455a8e7c51ec7c29635c` and HTML
    `dc59d826d4d80df5c07d47079518b59a7adb66d359374baf7641528863dfcedd` in both runs (the same hashes as Claude's);
    full suite 1342 passed, 32 skipped in 459.55s; `git diff --check` clean. Both full runs were on the final code
    and tests.
  * Limitations kept: byte identity is evidence for these same-seed runs, not a universal guarantee (auto's
    ranking has a calib-p50 latency term; stable in the 7-run sample only); the hashes hold for this tree only (the
    report states `git_commit`); fixed-fast, rules and tie-decided baselines are not in the Markdown/HTML reports.
  * NOT RUN: a live suite 2 run, the site build/check (`markdown` absent).
* **WO 2.8 complete.** It passed independent review in attempt 1 of 3 and was committed locally on
  feat/phase-2-eval as "Compare auto with the strongest single-model baseline". Not pushed, no remote writes.
  Strongest single-model baseline and paired comparison (WO 2.8 section of `docs/work-orders/phase-2-eval.md`).
  * `harness.py` (sha256 `798d7db5bd2bfe51d38afb12c3864e94c6bc6092b173ba2b9e27cf7c541a7ab7`):
    * `strongest_single`: calib only; highest pooled success as an exact fraction, then lower linear p95, then
      id.
    * The new policy "strongest single model (calibrated)", which reuses the chosen deployment's test-sweep
      records (no extra request).
    * `paired_comparison`: per-stratum paired bootstrap and pooled stratified bootstrap of differences, labelled by
      `comparison_label` ("not established (CI includes 0)" unless the rounded CI excludes 0), for auto against
      the strongest single model and against fixed-fast.
    * `baseline_comparison.tuning`: `routing_weights_tuned_on_test: false`, with config hashes at start, before
      and after the test split, and `config_identity`/`config_hash_method`.
    * `simulated_config_inputs` and `simulated_config_sha256`.
    * The existing fixed-strong rule (best calib success, p50 tie-break), `_wilson`, `summarize`, the routing
      weights and every existing results row are unchanged. `tests/test_judge.py` pin updated exactly;
      `scoring.py` unchanged.
  * Config hash (orchestrator steering during attempt 1): simulated runs used the fixed label `eval-sim`, which is
    not a hash. `run_simulated` now sets the gateway's `config_hash` to `simulated_config_sha256`. That is the full
    SHA-256 of canonical JSON of the effective config, with the free port and the fake backend URL normalised,
    plus every fake model's specification: `6a2f15d4203a1e5827613df9d8a1064b79478a11082b4657ba164e7b4c7e2e9a`,
    the same across runs. Docs state that it identifies the fixture config, not live GX10 state. The live identity
    is unchanged: the first 16 hex characters of the SHA-256 of the config file text. Consequence: a simulated
    checkpoint written with `eval-sim` is re-run rather than resumed.
  * Simulated evidence (one run, seed 5; excerpt in `docs/evaluation.md`): the strongest single model is
    `sim/sim-large:27b` (calib success 0.455 over 22, against 0.227 and 0.227). Auto against it: pooled +0.128
    [-0.026, 0.282], "not established (CI includes 0)"; legacy +0.185 [-0.037, 0.407]; general_chat,
    strict_json and research 0.0 [0.0, 0.0]; all "not established". Routing weights tuned on test: no; config hash
    the same before and after the test split.
  * `tests/test_suite2_baseline.py` (12 tests). Mutation checks:
    * higher p95 wins ties (1 failure);
    * no success ranking (3);
    * a label claimed when the CI touches 0 (1);
    * skipped tasks compared (1);
    * selection on the test split (3);
    * the hash keeping the volatile port (2);
    * a hard-coded unchanged-config flag (1).
  * Gates (Claude): `pytest -rs -k "suite2 and baseline"` 12 passed (and twice more); `ruff check src tests`
    passed; generator `--check` exit 0; suite 2, evaluation, stats and judge 318 passed, 6 skipped; site claims 18
    passed; frozen review tests 29 passed; collection 1367 (`site/facts.py` 1355 → 1367); `git diff --check`
    clean; full suite 1335 passed,
    32 skipped in 432.20s (the same 32 baseline skips), run on the final code and tests; only this result was written
    afterwards.
  * Independent review (orchestrator), green: the full diff inspected (`strongest_single`, `paired_comparison`,
    tuning and hash capture, `simulated_config_sha256`, report rendering, the new tests); `ruff check src tests`
    passed; `python scripts/gen_suite2.py --check` exit 0; `pytest -rs -p no:cacheprovider -k "suite2 and baseline"`
    12 passed, 1355 deselected; full `pytest -rs -p no:cacheprovider` 1335 passed, 32 skipped in 429.94s;
    `git diff --check` clean.
  * Limitations:
    * Live runs, and with them the live config identity, are NOT RUN (no GX10, no live model).
    * The fixed-fast pick follows measured calibration p50 and can differ between runs (existing behaviour).
    * A p95 tie-break on measured latency can likewise vary between runs when successes tie exactly.
    * NOT RUN: the site build/check (`markdown` absent).
* **WO 2.7 complete.** It passed independent review in attempt 1 of 3 and was committed locally on
  feat/phase-2-eval as "Add seeded bootstrap intervals and latency percentiles". Not pushed, no remote writes.
  Seeded bootstrap
  intervals, latency percentiles and the violation rate (WO 2.7 section of `docs/work-orders/phase-2-eval.md`).
  * New `src/modelsaar/evaluation/stats.py` (standard library only; imports `math`, `random`, `collections`,
    `typing`): `bootstrap_ci`, `paired_bootstrap_diff`, `stratified_bootstrap`, `percentile`,
    `latency_percentiles`, `wilson_interval`, `violation_rate`; 10,000 resamples, confidence 0.95 and seed 7 by
    default. Method choices (Claude, for review): percentile bootstrap read with the `linear` method; `linear`
    (Hyndman-Fan type 7) as the default percentile method, with `nearest_rank` available; Wilson score for the
    violation rate (a bootstrap collapses to `[0, 0]` with no violation); pooled strata weighted by their share
    of scored tasks, so the pooled success equals the existing overall success.
  * `harness.py` (sha256 `82de695176fc37b93ad1b9edee6e1baf55b47daa1bbe91229652eec25ea23f52`): `statistics_method`,
    `policy_statistics` and `report["statistics"]` (per policy: per stratum, pooled with weights, latency
    percentiles, violation rate), plus one rendered table. `_wilson`, `summarize` and all existing report
    numbers are unchanged; `paired_bootstrap_diff` is not called by `evaluate` (the baseline comparison is
    WO 2.8). `tests/test_judge.py` pin updated exactly; `scoring.py` unchanged.
  * Findings recorded in `docs/evaluation.md`: the existing `p95_ms` index rule matches neither stated method
    (for n = 2 it is the smaller value) and is kept; the new `latency_ms.p95` is the stated linear value. The
    fixed-fast pick follows measured calibration p50, so it changed between two simulated runs in 1 of 6 probe
    pairs, with fixed-fast and rules results (existing behaviour, not changed here).
  * `tests/test_eval_stats.py` (25 tests). Orchestrator steering during attempt 1: the two-run determinism test
    keeps the oracle equality (and auto and random) with only measured latency normalised, compares fixed-strong,
    fixed-fast and rules when both runs made the same calibration picks, and checks p50/p95 present,
    non-negative and ordered; a separate test recomputes the block from the records. 5 consecutive runs of the
    file passed. Mutation checks on `stats.py`: unseeded bootstrap (2 failures), nearest-rank off by one (2),
    linear without interpolation (3), unpaired differences (2), equal default weights (2), a collapsing
    violation interval (2).
  * Gates (Claude): `pytest -rs tests/test_eval_stats.py` 25 passed; `ruff check src tests` passed; generator
    `--check` exit 0; suite 2, evaluation, stats and judge 306 passed, 6 skipped; site claims 18 passed; frozen
    review tests 29 passed; collection 1355 (`site/facts.py` 1330 → 1355); `git diff --check` clean; full suite
    1323 passed, 32 skipped in 425.89s (the same 32 baseline skips), run on the final code and tests; only this
    result was written afterwards.
  * Independent validation (orchestrator), green on the final WO 2.7 tree: `ruff check src tests` passed;
    `scripts/gen_suite2.py --check` exit 0; `pytest tests/test_eval_stats.py` 25 passed; full
    `pytest -rs -p no:cacheprovider` 1323 passed, 32 skipped in 422.48s; `git diff --check` clean;
    `stats.py`, `harness.py`, the tests and the docs reviewed independently.
  * NOT RUN: the site build/check (`markdown` absent); real-model statistics (no model, network or GX10).
* **WO 2.6 complete.** It passed independent review in attempt 1 of 3 and was committed locally on
  feat/phase-2-eval as "Add offline research evaluation tasks with source checks". Not pushed, no remote
  writes. Research tasks over
  offline passages in the request (decisions D1–D6 and clarifications in the WO 2.6 section of
  `docs/work-orders/phase-2-eval.md`).
  * `suite2-research.jsonl` (sha256 `f5135c901861e29d194981e3ba2567da9a8da22662fbce749c8ae174f5a085d3`, 105,825
    bytes): 60 tasks, six families, 48 answerable and 12 unanswerable (8/2 per family, 24/6 per split); 3–5
    passages per task; `json_schema` with exact checks on `answer` and `source_id`; category `rag`; no
    research-intent phrase; no tools, `response_format` or URL. The five earlier fixture hashes are unchanged.
  * `harness.py` (sha256 `d545f3f49f0da168cf77efa6efa5744509848339e0c06107d7f01f8dc33e3fed`): boolean `abstained`
    on research records (in memory from the reply; false on non-JSON, non-200 and transport failures) and the
    report's `research_outcomes` (separate answerable/unanswerable denominators, false- and correct-abstention
    counts and rates). `scoring.py` and `SCORER_VERSION` unchanged; `tests/test_judge.py` pin updated exactly.
  * Validator: `answerable` must be a real boolean and match the gold (the UNANSWERABLE/NONE pair exactly when
    false); a corrupted copy in `tmp_path` is refused and the fixture is unchanged. The real-file count rule now
    runs (six strata, 60 each, 360). One existing id-duplicate test's research record gained `answerable: true`
    and a `json_schema` expectation (fixture data only; its assertion is unchanged).
  * Independent review of attempt 1 (orchestrator) found a validator gap: research tasks were not required to
    use `json_schema` with the declared schema, so `contains` or a weak schema could pass. Fixed in attempt 1:
    research tasks must use `json_schema`, exactly the two-string `answer`/`source_id` object (both required,
    `additionalProperties` false, no other schema key) and checks on exactly those two keys, each a string.
    17 new schema-test cases cover another scorer, a missing or extra check key, a non-string check, a wrong
    property type, an extra or missing property, a missing or duplicated required key, `additionalProperties`
    true, missing or non-boolean, an extra schema key, the weak `{"type": "object"}` schema, and a corrupted copy
    of the real file in `tmp_path` (fixture unchanged). Test helpers now carry the declared schema (fixture data
    only), and two existing exact error lists each gained the new checked-fields error (nothing removed).
    Mutation checks on the new validator: disabling it (17 failures) or each branch (scorer 2, property types 4,
    required 6, additionalProperties 6, checks as a subset 2).
  * Second review finding (orchestrator), fixed in attempt 1: `run_one`'s resume branch returned before `_bind`,
    so a reused research record from a checkpoint without the field had no boolean `abstained`. A resumed
    research record without a boolean `abstained` (missing, or a non-boolean value) now gets `false` in memory
    only; the checkpoint is not rewritten. A regression in `tests/test_suite2_research.py` (4 cases: missing,
    a string, `null`, a number) resumes a full `evaluate` run: no request sent, every record resumed with
    `abstained` false, checkpoint bytes unchanged, `research_outcomes` abstention records equal to the task
    counts (24 and 6). Mutation checks: removing the default (4 failures) or applying it only when the key is
    missing (3).
  * `tests/test_suite2_research.py` (13 tests, including the 4 resume cases), including the guarded all-loopback run of all 60 tasks with the
    192.0.2.1 negative control. `tests/test_eval_record_privacy.py` sweeps research tasks too. Mutation checks:
    storing reply text in `abstained` (6 failures), treating any JSON object as abstention (4), and a wrong rate
    denominator (1).
  * Gates (Claude, before the review fix): full suite 1277 passed, 32 skipped in 416.17s.
  * Gates (Claude, after both review fixes): `ruff check src tests` passed (`ruff check .` reports 3 existing
    errors in the unchanged `site/build.py`); generator `--check` exit 0 (research sha256 unchanged);
    `-k "suite2 and research"` 35 passed; the five touched test files 191 passed; suite 2, evaluation and judge
    281 passed, 6 skipped; site claims 18 passed; frozen review tests 29 passed; collection 1330
    (`site/facts.py` 1293 → 1330); `git diff --check` clean; full suite 1298 passed, 32 skipped in 415.91s (the same 32 baseline skips), run on the final code and tests;
    only this result line was written afterwards.
  * Independent review (orchestrator), green on the final code and tests: full suite 1298 passed, 32 skipped
    in 418.04s; focused suite 2, evaluation and judge tests 281 passed, 6 skipped; Ruff and generator `--check`
    passed; `git diff --check` clean. The only changes after that review were the progress result updates.
  * NOT RUN: the site build/check (`markdown` absent); suite 2 through `modelsaar eval`; live evaluation (no
    model, network or GX10).
* **WO 2.5a complete.** It passed independent review in attempt 1 of 3 and was committed locally on
  feat/phase-2-eval as "Keep evaluator outcome details free of task and answer text". Not pushed, no remote
  writes.
  Value-free evaluator outcome details (invariant 1 remediation, inserted by the orchestrator after the WO 2.6
  audit; its own order and commit, before WO 2.6). Scope and audit: the WO 2.5a section of
  `docs/work-orders/phase-2-eval.md`. The two WO 2.6 clarifications (required `abstained` boolean with
  false/correct-abstention counts; the expanded no-network criterion) are recorded there.
  * Confirmed raw paths before the fix: `general_chat` (contains, contains_any, number), `strict_json`
    (json_schema field values), `coding_with_tools` `code_exec` (captured output, stderr, runner errors), and
    every legacy `tasks.jsonl` scorer; possible path: relayed `upstream_*` error text in non-200 details.
  * `harness.py` (sha256 `57737e408a346fd76f2882c5b68fa1b59b39b3d1d0f33e64df25bb86e5bbea54`): one mapping
    (`value_free_detail`, `_record_detail`) applied to single requests, both turns of a two-turn task, and
    records reused by `--resume` (`_resumed_detail`); `_http_detail` withholds `upstream_*` message text. Existing
    value-free strings are byte-identical: `answer: correct|incorrect` (vision, long_context),
    `tool call <name>: <reason>` (suite 2 tool tasks) and the two-turn `final answer: correct|incorrect`
    (WO 2.3). `checkpoint_format` stays 2 (a frozen test pins it); checkpoint files already on disk are not
    rewritten.
  * Unchanged: `scoring.py` (sha256 `a06604e8…0073`), `SCORER_VERSION`, `tasks.jsonl`, the five suite 2 fixtures
    (generator `--check` exit 0, same hashes), the generator, gateway logging and decision records,
    `docs/live-runs/` (their record details remain raw; the docs say so).
  * `tests/test_eval_record_privacy.py` (10 tests; `httpx.MockTransport` and a stub sandbox, nothing listens or
    connects): `evaluate` over all 47 legacy tasks and two calib and two test tasks per suite 2 stratum, scorer
    and turn kind, in four reply modes (right, wrong, near, upstream) with sentinel words. Every record detail
    fully matches the vocabulary; no sentinel, prompt opening, tool result, expected text or expected output in
    the checkpoint, report JSON, rendered report, stdout or stderr. A raw-detail comparison run gives identical
    `ok` values and summaries. Also: skipped code tasks, a resumed raw record (no request sent, file not
    rewritten), idempotence and the gateway/upstream message rule. Mutation checks: disabling the mapping, the
    upstream rule or the resume mapping each makes the tests fail (5, 2 and 1 failures).
  * `tests/test_judge.py`: harness pin updated exactly and the pin test renamed and redocumented for WO 2.5a;
    the scoring pin is unchanged.
  * Docs: `docs/evaluation.md` (record vocabulary, older checkpoints, published runs), `docs/evaluation-suite2.md`
    (records paragraph), `docs/verification-report.md` (one sentence).
  * Gates (Claude): Ruff passed; generator `--check` exit 0; record-privacy 10 passed; evaluation and judge
    45 passed, 6 skipped; suite 2 tests 189 passed; site claims 18 passed; frozen review tests 29 passed;
    collection 1293 (`site/facts.py` total 1283 → 1293); `git diff --check` clean; full suite: 1261 passed, 32 skipped in 414.43s (the same 32 baseline skips).
  * Independent review (orchestrator): one doc correction (the two-turn `final answer: correct|incorrect`
    detail added to the documented vocabulary); the pin-test rename approved. Independent validation, green:
    Ruff clean; `gen_suite2.py --check` clean with the five prior fixture hashes unchanged; focused
    privacy/evaluation/judge/schema/generation/coding/vision/long_context set 244 passed, 6 skipped; full
    pytest 1261 passed, 32 skipped in 414.67s; `git diff --check` clean; collection 1293 matching
    `site/facts.py`; diff limited to the nine allowed tracked files plus `tests/test_eval_record_privacy.py`.
  * NOT RUN: the site build/check (`markdown` absent); live evaluation (no model, network or GX10).
* **WO 2.5 complete.** It passed independent review and was committed locally on feat/phase-2-eval as "Add
  long-context evaluation tasks with explicit budgets". Not pushed, no remote writes. Attempt 1 of 3.
  Long-context retrieval tasks within the approved decisions 1–5 (WO 2.5 section of
  `docs/work-orders/phase-2-eval.md`).
  * Steering correction (orchestrator, during attempt 1): the D2 sentence that every task needs a context above
    its class ceiling was false for the approved 85–95% targets, and is replaced in the work order.
    `input_size_class` is an input-estimate bucket only, not a fit guarantee. A deployment fits exactly when its
    context reaches input + output (400 sent) + 2048 reasoning on a thinking deployment. Class ranges and target
    ranges are unchanged.
  * `scripts/gen_suite2.py` writes `suite2-long_context.jsonl`: 60 tasks, six 10-task families (calib
    `lc-code-lookup`, `lc-number-lookup`, `lc-two-hop`; test `lc-serial-lookup`, `lc-reading-lookup`,
    `lc-chain-lookup`), 18/18/12/12 across 8k/16k/32k/64k, 9/9/6/6 per split. Each task declares
    `budget.max_tokens` 64 and `max_input_tokens` = class ceiling. The file is 4,259,806 bytes, SHA-256
    `08e91d77e87ab8a2f90cb48db96fdfe016b3a16dc99d2a70c47634990ec24838`.
  * The four earlier suite 2 files are byte-identical: general_chat `f4a1959d…2f55`, strict_json
    `9535161b…a7`, coding_with_tools `13383586…643f`, vision `37dff0a4…9b13` (generator `--check` exit 0; exact
    pins in `tests/test_suite2_generation.py`, now including the WO 2.4 vision file).
  * Size and fit, by class:

    | class | tasks | estimates (no marker) | share of ceiling | file bytes | fit a plain deployment at the ceiling | fit a thinking deployment at the ceiling |
    |---|---|---|---|---|---|---|
    | 8k | 18 | 7058–7697 | 86.2–94.0% | 393,867 | 18 | 0 |
    | 16k | 18 | 14135–15365 | 86.3–93.8% | 774,340 | 18 | 0 |
    | 32k | 12 | 28382–30713 | 86.6–93.7% | 1,040,325 | 12 | 8 |
    | 64k | 12 | 56715–60875 | 86.5–92.9% | 2,051,274 | 12 | 12 |

  * Budgets: declared, not applied. The harness still sends `max_tokens` 400 (a test checks the sent body and
    the decision's output allowance 400).
  * Harness (`harness.py`, sha256 `35673307bb36a7667ab910853e1faaa1c53a615a2f4e82b5e2669f056dd44e5e`): value-free
    `answer: correct|incorrect` details for `long_context`, and `long_context_budgets` in report conditions
    (request `max_tokens` 400, `budgets_applied` false, per class: tasks, ceilings, declared `max_tokens`).
    These are merged before the caller's conditions, so the caller's value wins a clash. The `tests/test_judge.py`
    harness pin was updated exactly; the scoring pin `a06604e8…0073` and `SCORER_VERSION` are unchanged.
  * Schema validator: `max_tokens` is accepted as an exclusive alias of `max_output_tokens` (neither or both is
    refused). A `long_context` task needs a valid `input_size_class`, and `max_input_tokens` must equal the
    class ceiling.
  * `tests/test_suite2_long_context.py` (14 tests, fake backends on loopback) covers:
    * exact-boundary fit: for the smallest- and largest-estimate task per class, a plain deployment at exactly
      input + 400 and a thinking one at input + 400 + 2048 serve the task, while one token less gives 422 with
      the exact blocker and no backend request;
    * a ceiling and 131072 context matrix;
    * context-only 422 (second steering correction): a controlled gateway with four local fake deployments and
      no remote model, every context below each 64k task's exact required total (the largest plain one 1 below
      the smallest input + 400, the thinking one 1 below the smallest input + 400 + 2048). Every 64k task gets
      422 with exactly one context blocker per deployment, the context remedy alone, and no backend request;
    * kept separately: against all six default fake deployments every 64k task also gets 422, with exact
      blockers. The local ones serve at most 32768; the remote 128000 `cloud:latest` is blocked only by
      `local_only`, and the remedies are the locality and context remedies;
    * the conditions table and its merge;
    * privacy of the checkpoint, logs and decisions.
  * Gates:
    * Ruff `check` on `src tests scripts/gen_suite2.py` passed. `ruff format --check` was not used as a gate:
      it would reformat 106 files repo-wide.
    * Generator `--check` exit 0.
    * `-k "suite2 and long_context"` 20 passed.
    * `tests/test_suite2_long_context.py` 14 passed.
    * Schema, generation and judge tests: 144 passed.
    * Those plus the vision, coding_with_tools and site-claims tests: 211 passed.
    * Collection 1283 (`site/facts.py` total 1261 → 1283).
    * `git diff --check` clean.
    * Full suite (Claude): 1251 passed, 32 skipped in 414.09s (the same 32 baseline skips as WO 2.4). This ran
      after the controlled 64k test was added and before the later validator error-message and assertion-only
      correction below, so it is not a run of the final tree.
  * Independent review: one correction within scope. A budget with neither output key is now refused with
    "budget lacks an output allowance: max_output_tokens or its alias max_tokens", with the exact assertions in
    `tests/test_suite2_schema.py` updated; after it, the schema, generation and judge tests passed (144).
  * Independent validation (orchestrator), green:
    * generator `--check` exit 0, all five exact hashes match;
    * Ruff clean;
    * collection 1283, matching `site/facts.py`;
    * focused relevant set: 211 passed;
    * full `pytest -rs -p no:cacheprovider` on the final corrected tree (after the error-message correction):
      1251 passed, 32 skipped in 412.63s, exit 0 (19 Playwright, 7 isolation, 6 ONNX);
    * `git diff --check` clean.
  * NOT RUN:
    * the site build/check (`markdown` absent);
    * the real-file count check (5 of 6 strata exist);
    * running suite 2 through `modelsaar eval`;
    * real long-context accuracy and live runs (no model, network or GX10).
* **WO 2.4 complete.** It passed independent review and was committed locally on feat/phase-2-eval as "Add
  synthetic vision evaluation tasks". Not pushed, no remote writes. Attempt 1 of 3. Synthetic vision tasks.
  * Approved scope (orchestrator, after the read-only audit: G1(a), G2(a), G3; recorded in
    `docs/work-orders/phase-2-eval.md`):
    * 60 tasks in six disjoint 10-task families, 30 calib and 30 test; category `document_vision`;
      `max_output_tokens` 64; one synthetic inline PNG per task;
    * counts and printed numbers use `number` with `tol` 0; colours and printed codes use `contains`, with
      sole-word or digits-only instructions and answer sets where no answer is a substring of another;
    * `score()` and `SCORER_VERSION` unchanged; the docs state the limits of the last-number and substring rules.
  * `scripts/gen_suite2.py`:
    * Pillow (the `dev` extra, imported only for vision) draws axis-aligned rectangles and a fixed 5x7 glyph
      table on 128x64 images with a fixed 8-colour palette;
    * a standard-library PNG encoder writes the bytes: filter 0 on every row; one IHDR, PLTE, IDAT and IEND
      chunk; zlib level 0; CRC32; no metadata. Pillow's PNG writer is not used. Nothing is read from outside the
      repository.
    * New `suite2-vision.jsonl`: 60 tasks, 697,573 bytes (limit 2 MiB), SHA-256
      `37dff0a4f0250ad1111f120c85a1f05ac0e5caeb5cd80a0138ea60dfbf299b13`. Calib families: `vi-count-squares`,
      `vi-colour-block`, `vi-token-print`. Test families: `vi-count-mixed`, `vi-colour-position`,
      `vi-token-label`.
    * The three earlier files are byte-identical: general_chat `f4a1959d…2f55`, strict_json `9535161b…d7a7`,
      coding_with_tools `13383586…643f`.
  * `src/modelsaar/evaluation/harness.py` (value-free detail handling only): a suite 2 vision task stores and
    logs `answer: correct` or `answer: incorrect` in place of the scorer's detail, which names the expected
    colour or code or the answer's number. New SHA-256
    `9d4914c4eb29c4fbee59f6ea783ed06fced405b65a801124057bbe0b16e0dd1d`.
  * `tests/test_judge.py`: the exact-hash test is renamed
    `test_the_judge_leaves_scoring_unchanged_and_the_harness_is_the_reviewed_wo_2_4_version` and re-documented;
    the harness pin is the value above; the `scoring.py` pin stays
    `a06604e8236096899d6d45e164427592aa31d07737f51de8da7ae8d7ce000073`; both exact assertions stay.
  * `tests/test_suite2_schema.py` (additive): an image part (`image_url`, `input_image`, `image`) must carry
    inline `data:image/png;base64` PNG data, so remote, protocol-relative and `file:` URLs are refused; each task
    in `suite2-vision.jsonl` needs exactly one image part. 13 new fixture tests. The cross-strata family test's
    vision task now carries a minimal valid inline PNG part (orchestrator clarification), with its assertion
    unchanged; a wrong stratum in another file still reports only the mismatch. Docstrings: four files.
  * `tests/test_suite2_generation.py`: `GENERATED` holds four files; new exact-hash test for the WO 2.3 file.
  * New `tests/test_suite2_vision.py` (13 tests): data mix; one inline PNG per task, no remote or file
    reference, every image distinct, at most 2 MiB; every PNG decoded with the standard library (chunk list,
    CRC32, palette, filter-0 rows, stored blocks) and Pillow, and re-encoded to the same bytes; every image's
    pixels read back to its answer; gold answers pass and wrong counts, colours and codes fail the real
    `score()`; the documented scorer limits; HTTP 422 with vision blockers and remedies and no backend request
    for all 60 tasks with vision `unsupported` and, separately, `unknown`; the image part forwarded byte for
    byte; no prompt, image data or answer value in decision, checkpoint or log records.
  * Within attempt 1: two colour-position images were identical (same colours, different side asked); the
    generator now draws distinct colour pairs, so all 60 images differ. Mutation check: with the vision sanitizer
    bypassed by a scratch pytest plugin, the records test failed.
  * `site/facts.py` `TEST_COUNTS.total` 1234 -> 1261, from collection. `PLAN.md`: header and §8 Phase 2 row.
  * Validation (Claude's run):
    * `python scripts/gen_suite2.py --check`: exit 0, the four SHA-256 values above.
    * `pytest -rs -k "suite2 and vision"`: **17 passed**, 1244 deselected. `tests/test_suite2_vision.py`:
      **13 passed**. The four suite 2 test files: **167 passed**. `tests/test_judge.py`: **4 passed**.
    * Ruff on `src tests scripts/gen_suite2.py`: clean.
    * Collection: 1261; the site test-count check passed.
    * `pytest -rs -p no:cacheprovider`: **1229 passed, 32 skipped** in 392.36s, exit 0. The skips are the
      baseline: 19 Playwright, 7 isolation, 6 ONNX.
    * `git diff --check`: clean.
  * Independent validation (the validator's run, separate from Claude's run above):
    * `python scripts/gen_suite2.py --check`: exit 0 with the four expected SHA-256 values.
    * Ruff on `src tests scripts/gen_suite2.py`: clean. Collection: 1261.
    * `pytest tests/test_judge.py tests/test_suite2_schema.py tests/test_suite2_generation.py
      tests/test_suite2_vision.py`: **149 passed**.
    * `pytest -rs -p no:cacheprovider`: **1229 passed, 32 skipped** in 391.43s, exit 0. The validator reported
      32 skips; Claude's run attributes them to the same baseline (19 Playwright, 7 isolation, 6 ONNX).
    * `git diff --check`: clean.
  * Unchanged: `scoring.py`, protocol, routing, eligibility, `fakebackend.py`, `pyproject.toml` and
    dependencies, `tasks.jsonl`, published reports.
  * **NOT RUN:** the real-file count check (4 of 6 strata exist); running suite 2 through `modelsaar eval`;
    real vision accuracy, live or GX10 runs (the fake vision model answers "red" to every image); site build and
    check (`markdown` absent); push, publish, Actions.
  * Open: the WO 2.5 per-stratum budget question; the harness still sends `max_tokens` 400.
* **WO 2.3 complete.** It passed independent review and was committed locally on feat/phase-2-eval as "Add
  coding-with-tools evaluation tasks with pinned follow-ups". Not pushed, no remote writes. Attempt 1 of 3.
  coding_with_tools tasks and the two-request follow-up path.
  * Approved scope (orchestrator clarification after the read-only audit; recorded in
    `docs/work-orders/phase-2-eval.md`):
    * 60 tasks in six families of 10: 20 single tool calls, 20 two-turn follow-ups, 20 `code_exec`; three
      families wholly calib, three wholly test; categories `agent` and `coding`; `max_output_tokens` 512 only;
    * `messages`/`tools`/`expected` describe turn 1; an additive, strictly validated `follow_up`
      {`tool_result`, `expected`} describes turn 2;
    * `score()` and `SCORER_VERSION` unchanged; continuity is checked in the harness.
  * `scripts/gen_suite2.py`: new families, per-family seeds; the two WO 2.2 files are byte-identical.
    * `suite2-general_chat.jsonl` SHA-256 `f4a1959d5863af0d79e1bfe4298eb825f8ed81ad591339774cabb70e846d2f55`
      (unchanged).
    * `suite2-strict_json.jsonl` SHA-256 `9535161be2ba076ffb5f4e8a3b416bad91ca409e27c994dee3b5323bff39d7a7`
      (unchanged).
    * New `suite2-coding_with_tools.jsonl`: 60 tasks, SHA-256
      `13383586acb96d1a55363160a456e89d272da4aaaf605572b16e80fe7164643f`. Calib families: `ct-shell-call`,
      `ct-read-followup`, `ct-code-func`. Test families: `ct-search-call`, `ct-grep-followup`,
      `ct-code-transform`. No tool-call ids appear in the fixture.
  * `src/modelsaar/evaluation/harness.py` (multi-turn orchestration and checkpoint identity only):
    * turn 1 is a real request; its tool call is scored; the harness appends the actual assistant tool call and
      a tool message carrying the actual call id plus `tool_result`, then sends turn 2;
    * `rec["turn2"]` records status, deployment, request id, latency and fingerprint; a different deployment
      (`continuity` "moved") or a non-200 turn 2 fails the task; no affinity is invented from fixture ids;
    * resume checks the fingerprint of both turns; `task_identity` covers `follow_up`;
    * details stored for suite 2 tool tasks are value-free (review correction, below).
  * `tests/test_suite2_schema.py`: additive `tools` and `follow_up` validation and fixture tests.
    `tests/test_suite2_generation.py`: three generated files; new exact-hash test for the two WO 2.2 files.
  * New `tests/test_suite2_coding_with_tools.py` (22 tests):
    * data mix, tool schemas, gold and malformed tool calls through the real `score()`;
    * `code_exec` through an injected trusted-record runner (no host execution); with no sandbox the 20 tasks
      count as skipped (`summarize`: n 21, skipped 20), never passed;
    * all 20 follow-ups through `EvalRun` and the fake gateway: the turn-2 decision has
      `failover_allowed` False, `pin_reason` `tool_round_trip`, and both turns on the same deployment;
    * negative controls: an invented call id is not pinned; a disabled turn-1 deployment gives HTTP 422
      `affinity_broken` and a failed task; moved, refused and invalid turn-1 paths fail;
    * resume of both turns; a `run_simulated` subset; HTTP 422 for all 40 tool tasks when tools are
      unsupported;
    * privacy: for all 40 tool tasks, no prompt, `tool_result`, `args_contains` value or answer text in
      decision records, checkpoints or captured logs.
  * Review corrections within attempt 1:
    * `docs/evaluation-suite2.md`: the budget paragraph now says the harness still sends `max_tokens` 400 on
      both turns and WO 2.3 changed it only to run two-turn tool tasks; the statement that the CLI does not
      load suite 2 is unchanged.
    * The `tool_call` scorer's detail names `args_contains` values. Without changing `scoring.py`, the harness
      now stores a value-free reason ("tool call bash: arguments lack the expected content", "final answer:
      incorrect") for single and two-turn suite 2 tool tasks. Mutation check: with the sanitizer disabled by a
      scratch pytest plugin, both new privacy tests failed.
  * `site/facts.py` `TEST_COUNTS.total` 1190 -> 1234, from collection. `PLAN.md`: header and §8 Phase 2 row.
  * Validation (Claude's run, after the review corrections and before the hash-pin update):
    * `python scripts/gen_suite2.py --check`: exit 0, the three SHA-256 values above.
    * `pytest -rs -k 'suite2 and (tool or code)'`: **44 passed**, 1190 deselected.
    * `tests/test_suite2_coding_with_tools.py`: **22 passed**.
    * Ruff on `src tests` and `scripts/gen_suite2.py`: clean.
    * Collection: 1234; the site test-count check passed.
    * `pytest -rs -p no:cacheprovider`: **1 failed, 1201 passed, 32 skipped** in 384.61s, exit 1 (the hash pin
      below). The skips are the baseline: 19 Playwright, 7 isolation, 6 ONNX.
  * Hash-pin blocker, resolved by the orchestrator as Option A:
    * `tests/test_judge.py::test_the_evaluation_harness_and_scorer_are_not_modified` pinned the SHA-256 of
      `harness.py` to `eca0a0f01a8807a4b55e9d2dc8a4a4be40624ab0b7c94a208c591f39a41b47d2` (the value at
      `251dd0a`), so the approved harness change failed it (full run: 1 failed, 1201 passed, 32 skipped in
      384.61s, exit 1).
    * `tests/test_judge.py` was added to the WO 2.3 allowed files for this update only. The test keeps exact
      full-file hashes: `scoring.py` stays at `a06604e8236096899d6d45e164427592aa31d07737f51de8da7ae8d7ce000073`;
      `harness.py` now pins the reviewed value
      `cf34d1fdcac865c6934ce03a6f63a350feba7b66b31daa62222b24d8a810f14e`. Renamed to
      `test_the_judge_leaves_scoring_unchanged_and_the_harness_is_the_reviewed_wo_2_3_version`; its docstring
      says the judge leaves the scoring rules unchanged and WO 2.3 adds the approved two-turn path. No
      assertion was removed or loosened.
  * Validation after the hash-pin update (Claude's run):
    * The renamed test: **1 passed**; `tests/test_judge.py`: **4 passed**.
    * `pytest -rs -k 'suite2 and (tool or code)'`: **44 passed**, 1190 deselected; the three suite 2 test files:
      **140 passed**.
    * Ruff on `src tests scripts/gen_suite2.py`: clean. Generator `--check`: exit 0, same three SHA-256 values.
    * Collection: 1234; the site test-count check passed.
    * `pytest -rs -p no:cacheprovider`: **1202 passed, 32 skipped** in 389.56s, exit 0. The skips are the
      baseline: 19 Playwright, 7 isolation, 6 ONNX.
    * `git diff --check`: clean.
  * Independent validation (the validator's run, separate from Claude's run above):
    * `pytest -rs -p no:cacheprovider`: **1202 passed, 32 skipped** in 389.30s, exit 0. The skips are the same
      baseline: 19 Playwright, 7 isolation, 6 ONNX.
  * Unchanged: `scoring.py`, routing, affinity, sandbox, `fakebackend.py`, `tasks.jsonl`, dependencies,
    published reports.
  * **NOT RUN:** the real-file count check (3 of 6 strata exist); running suite 2 through `modelsaar eval` (the
    CLI still reads only `tasks.jsonl`); live or GX10 runs; `code_exec` in a real sandbox on this host (the
    isolation tests stay skipped); site build and check (`markdown` absent); push, publish, Actions.
  * Open: the WO 2.5 per-stratum budget question noted in the audit; the harness does not read budgets yet.
* **WO 2.2 complete.** It passed independent review and was committed locally on feat/phase-2-eval as "Add
  general chat and strict JSON evaluation tasks". Not pushed, no remote writes. Attempt 1 of 3. General chat and
  strict JSON tasks.
  * Approved scope:
    * six template families per stratum, 10 tasks each; 30 calib and 30 test per stratum; families disjoint
      between splits;
    * categories `conversation` and `extraction`; `max_output_tokens` 128 and 256 (WO 2.1 budget fields
      unchanged);
    * general_chat scorers `contains`, `contains_any`, `number` only (no `nonempty`, no LLM judge);
    * strict_json: `json_schema`, with a strict `response_format` whose schema is identical to `expected.schema`.
  * New `scripts/gen_suite2.py`:
    * standard library; templates and word lists in the script; per-family `random.Random("<seed>:<family>")`,
      default seed 20261207;
    * sorted-key UTF-8 JSON Lines in a fixed id order; prints SHA-256 per file;
    * `--check` is read-only and exits 1 naming each missing or differing file;
    * refuses a strict task whose `checks` do not cover every required property.
  * New generated files:
    * `suite2-general_chat.jsonl`: 60 tasks, SHA-256
      `f4a1959d5863af0d79e1bfe4298eb825f8ed81ad591339774cabb70e846d2f55`. Calib families: `gc-echo-word`,
      `gc-capital`, `gc-list-count`. Test families: `gc-plural`, `gc-opposite`, `gc-word-count`.
    * `suite2-strict_json.jsonl`: 60 tasks, SHA-256
      `9535161be2ba076ffb5f4e8a3b416bad91ca409e27c994dee3b5323bff39d7a7`. Calib families: `sj-contact`,
      `sj-order`, `sj-parity`. Test families: `sj-event`, `sj-reading`, `sj-colours`.
    * Names are invented combinations; email addresses use `example.org` and `example.com` only.
  * Review correction within attempt 1:
    * `checks` now cover every extracted property, including name, item, title and the colour list. `score()`
      verifies schema shape plus `checks` only, so an unchecked property could have passed with a wrong value.
    * Only the strict_json file changed (its earlier SHA-256 was
      `19defe2b881be774dcd91c42fc5477d4da328be7ea830f4fc4cb5d24fb889406`). The general_chat file is unchanged.
    * List and string checks are exact: order and case must match.
  * New `tests/test_suite2_generation.py` (17 tests):
    * determinism, files equal to generator output, read-only `--check` with printed SHA-256, and drift and
      missing-file detection;
    * counts, splits, families, budgets, unique and new prompts (none copied from `tasks.jsonl`), and reserved
      email domains;
    * general_chat scorer set;
    * strict schemas: identical, strict, top-level object, `additionalProperties: false`, only keywords
      `_basic_schema_check` enforces, `checks` equal to `required`;
    * every gold answer passes the real `score()` and a wrong answer fails;
    * each checked strict property mutated one at a time fails on that field (150 mutations); reordered or
      recased extractions fail; fenced, extra-key, missing-key and array answers fail;
    * all 60 strict tasks with big/small `json_schema` unsupported and plain `unknown`: HTTP 422
      `no_eligible_deployment`, a `json_schema` blocker for each local generative deployment, non-empty
      remedies, no backend request, and no prompt text (or distinctive extracted value) in the decision record
      or error body;
    * positive control: a strict task routes to `ollama/big:27b` (`json_schema` supported) with
      `response_format` forwarded.
  * `docs/evaluation-suite2.md`: new "Generated files" section; intro and count note updated. The
    `tests/test_suite2_schema.py` docstrings now say two stratum files exist (docstrings only; no assertion
    changed).
  * Unchanged: harness, scoring and all other `src` code; `tasks.jsonl`; `pyproject.toml`; dependencies;
    published evaluation reports.
  * `site/facts.py` `TEST_COUNTS.total` 1173 -> 1190, from collection. `PLAN.md`: header and §8 Phase 2 row.
  * Validation (Claude's run, on the corrected data and tests):
    * `python scripts/gen_suite2.py --check`: exit 0, the SHA-256 values above.
    * `pytest -rs tests/test_suite2_generation.py tests/test_suite2_schema.py`: **96 passed**.
    * `ruff check src tests`: clean. `ruff check scripts/gen_suite2.py`: clean.
    * Collection: 1190.
    * `pytest -rs`: **1158 passed, 32 skipped** in 387.14s, exit 0. The skips are the baseline: 19 Playwright, 7
      sandbox/isolation, 6 ONNX.
    * `git diff --check`: clean.
  * Independent validation (Codex's run, separate from Claude's run above):
    * `PYTHONPATH=src .venv/bin/pytest -rs -p no:cacheprovider`: **1158 passed, 32 skipped** in 384.03s, exit 0.
      Skips: 19 Playwright, 7 isolation/sandbox, 6 ONNX.
    * `.venv/bin/ruff check --no-cache src tests scripts/gen_suite2.py`: clean.
    * `PYTHONPATH=src .venv/bin/python scripts/gen_suite2.py --check`: exit 0, with the same two SHA-256 values.
    * `git diff --check`: clean.
    * Focused suite: **97 passed**.
  * **For the WO 2.5 audit:** WO 2.5's text uses `budget.max_tokens` and an input-size class, which conflict
    with the WO 2.1 budget schema (`max_output_tokens`, optional `max_input_tokens`, no other keys). Not changed
    here.
  * **NOT RUN:** the real-file count check (2 of 6 strata exist); running suite 2 through `modelsaar eval` (the
    harness reads only `tasks.jsonl`); any live model run (needs GX10 or another real backend);
    `site/build.py` and `site/check_site.py` (`markdown` is not installed); pushing, publishing and GitHub
    Actions.
* **WO 2.1 complete.** It passed independent review and is committed locally on feat/phase-2-eval as "Define the
  stratified evaluation suite and its schema" (its own hash cannot be recorded inside it; see `git log`). Not
  pushed, no remote writes. Attempt 1 of 3. Suite 2 schema, strata and split design.
  * Approved decisions (from the read-only audit):
    * splits stay `calib`/`test`;
    * required fields: `id`, `stratum`, `template_family`, `split`, `category`, `messages`, `budget`, `expected`;
      `category` must be an existing routing label (`TASKS`);
    * exactly six strata: `general_chat`, `coding_with_tools`, `vision`, `strict_json`, `long_context`,
      `research`;
    * `budget` is an object: `max_output_tokens` (required) and `max_input_tokens` (optional), both positive
      integers, no other keys;
    * only the seven existing scorer types;
    * a template family stays in one split across all suite 2 files, and ids are unique across files;
    * the count rule (>= 50 per stratum, >= 300 in total) is unit-tested and applies to the real files once all
      six exist;
    * the validator lives only in the test file, standard library only;
    * provenance is documented, not a record field.
  * New `docs/evaluation-suite2.md`: the strata and the scorers each is expected to use, the record schema, the
    budget (declared per task; the harness does not read it yet), disjoint template families, provenance (original
    synthetic content, Apache-2.0, no third-party data) and the validator's refusals.
  * New `tests/test_suite2_schema.py` (79 tests):
    * the validator, plus fixtures that accept a valid two-task suite and a valid two-file suite;
    * a refusal test for each rule: every missing required field (including stratum and budget), an unknown or
      mismatched stratum, a family in both splits (within a stratum and across strata), an unknown scorer or a
      missing scorer type, an unknown split or category, empty or mistyped values, ten malformed budgets, an id
      repeated across files, non-object lines and file names that name no stratum;
    * count-rule fixtures; validation of every real `suite2-*.jsonl` (none exists);
    * a guard that the package-data glob still matches suite 2 file names and the harness still reads only
      `tasks.jsonl`.
  * Defensive hardening prompted by review, within attempt 1. No crash was reproduced or fixed: `TASKS` is a
    tuple, and the earlier membership check already reported a list or object category as an unknown category.
    The review prompted:
    * clearer validation: the category rule now checks the type before membership, so a non-string category
      (list, object, number, null, boolean) is reported as "category must be a string naming a routing label";
    * regression coverage: 7 cases.
  * Scope of scorer validation: the WO 2.1 validator checks only that `expected.type` is one of the seven
    scorers. Scorer-specific fields follow `scoring.py` and are exercised by the task fixtures of later orders;
    field-level scorer validation is not part of WO 2.1.
  * Unchanged: harness, scoring and all other `src` code; `tasks.jsonl`; `pyproject.toml` and its package-data
    glob; dependencies; published evaluation reports and dataset revisions.
  * `site/facts.py` `TEST_COUNTS.total` 1094 -> 1173, from collection. `PLAN.md`: header and §8 Phase 2 row.
  * Validation (Claude's run):
    * `pytest -rs tests/test_suite2_schema.py`: **79 passed**; with the site-count test, **80 passed**.
    * `ruff check src tests`: clean.
    * Collection: 1173.
    * `pytest -rs`: **1141 passed, 32 skipped** in 380.16s, exit 0. The skips are the baseline: 19 Playwright, 7
      sandbox/isolation, 6 ONNX. An earlier full run was stopped before it finished, for the review fix; it has
      no result.
    * `git diff --check`: clean.
  * Independent validation (the user's run): focused schema and count validation **80 passed**; `ruff check src
    tests` clean; collection 1173; full `pytest -rs` **1141 passed, 32 skipped** in 384.31s. The 32 skips are the
    same baseline skips (19 Playwright, 7 sandbox/isolation, 6 ONNX).
  * **NOT RUN:** the real-file count check (no suite 2 task file exists until WO 2.2–2.6); live evaluation
    (needs GX10 or another real backend); `site/build.py` and `site/check_site.py` (`markdown` is not installed);
    pushing, publishing and GitHub Actions.

### Phase 2 report (PLAN.md §4)

* **Orders completed:** all 11, WO 2.1–2.10 and 2.5a, committed locally after independent validation. WO 2.5–2.10
  and 2.5a each passed in attempt 1 of 3; the attempt numbers of
  WO 2.1–2.4 are not recorded here.
* **Commits on `feat/phase-2-eval`** (local only, not pushed), from the Phase 1 tip `2c7c15e`:
  * WO 2.1 `9692e26`; WO 2.2 `251dd0a`; WO 2.3 `add3616`; WO 2.4 `4cdcfb7`; WO 2.5 `6c6da61`; WO 2.5a `a68023f`.
  * WO 2.6 `ca931aa`; WO 2.7 `d03448f`; WO 2.8 `8f484ff`; WO 2.9 `bad166c`.
  * WO 2.10: the local closeout commit "Document the stratified evaluation suite and record Phase 2" (its own hash
    cannot be recorded inside it; see `git log`).
* **What Phase 2 built:** suite 2 (six strata, 360 original synthetic tasks, generated deterministically); a
  two-turn pinned tool path; value-free evaluator records; standard-library statistics (seeded bootstrap,
  paired and stratified, Wilson); a calibration-chosen strongest single-model baseline with honest "not
  established" labels and a deterministic simulated config SHA-256; `--suite suite2` and reproducible Markdown and
  HTML reports.
* **Test counts against the baseline:**
  * Phase 1 end: **1062 passed, 32 skipped**, 1094 collected.
  * Final tree (independent run): **1344 passed, 32 skipped** in 457.24s, 1376 collected. That is 282 more
    passing tests than at the end of Phase 1.
  * The 32 skips are the same baseline skips (19 Playwright, 7 sandbox/isolation, 6 ONNX). No new skip.
  * The claim registry grew from 428 to 441 rows (EV01–EV13).
* **New NOT RUN items in Phase 2:**
  * any suite 2 run against a real model, including the live comparison of auto against the baselines on the
    GX10 (EV12), pending the user's decision on a GX10 window;
  * real per-stratum model accuracy: vision, long_context, research accuracy and abstention (EV13);
  * suite 2 `code_exec` tasks on this host (no isolation backend: skipped, outside every denominator);
  * Markdown and HTML report byte identity in live mode;
  * `site/build.py` and `site/check_site.py` throughout the phase (`markdown` not installed).
* **Open risks:**
  * The report's byte identity is observed, not guaranteed: auto's ranking keeps a latency cost from the measured
    calibration p50; it was stable in a 7-run sample only.
  * fixed-fast is chosen by measured latency and varies between same-seed runs (existing behaviour, kept).
  * Simulated suite 2 scores are low (auto 0.059 over 170 scored test tasks at seed 7, WO 2.9) because the fake
    backends do not read the tasks; they exercise mechanics only, and `--limit 60` covers `general_chat` alone.
  * `tests/test_judge.py` pins `harness.py` by SHA-256; every harness change needs an exact pin update.
  * A repository-wide `ruff check` still reports three existing issues in `site/build.py`, outside `src tests`.
  * Built site output has not been checked in this phase.
* **Invariants:** all seven held. No prompt or completion text in records, reports, logs or claims (canary
  tests); capability, 422 and pinning behaviour unchanged (tool follow-ups pinned with `failover_allowed`
  false); no dependency added; every new docs claim is fixture-backed (simulated) or labelled NOT RUN; no test
  deleted, skipped or weakened (registry and pin assertions updated only to new exact values); one branch, commits
  only after validation, no remote writes. The eight untracked `.DS_Store` files were left untouched.

## State (2026-12-06, Phase 1 complete; Phase 2 next)

* Branch `feat/phase-1-triage`. Plan committed as `a1cf9f6`. Phase 1 is **complete**: all 13 orders passed
  independent validation and are committed locally; WO 1.13 is the closeout commit (Phase 1 report below). Not
  pushed. Phase 2 (`feat/phase-2-eval`, WO 2.1) is next.
* **WO 1.1 complete.** It passed independent review and was committed locally as `4b4f6dc`
  ("Map every website claim to its evidence"). Not pushed.
  * `docs/site-claims.md` has 388 rows: 209 `fixture`, 43 `live`, 136 NOT RUN.
  * Full baseline: `ruff check src tests` clean; `pytest -rs` **790 passed, 32 skipped, 0 failed**.
  * Cited test selectors collect 319 items and match passing cases in the baseline JUnit.
  * Required protocol subset (`tests/test_protocol_translations.py`, `tests/test_responses_store.py`): 44/44 passed.
* **WO 1.2 complete.** It passed independent review and was committed locally as `940a905`
  ("Correct the roadmap's current release and guard it with a test"). Not pushed.
  * `docs/roadmap.md`: only the "Current release" line changed, from 1.1.0 to
    [1.2.0](releases/v1.2.0.md). R1–R5 are unchanged.
  * New `tests/test_release_facts.py`, a four-test version-consistency guard: `pyproject.toml` version ==
    `__version__`; `site/facts.py` `PYPI_VERSION` == the roadmap's current release; `docs/releases/v<PYPI_VERSION>.md`
    exists; `STABLE_TAG == "v" + PYPI_VERSION`.
  * Fail before, on a temp copy of the `b5fa190` tree: 1 failed, 3 passed (stale roadmap 1.1.0 vs `PYPI_VERSION` 1.2.0).
  * Pass after: 4 passed.
  * Claude's gate: `ruff check src tests` clean; `pytest -rs` **794 passed, 32 skipped, 0 failed**.
  * Independent validation: `ruff check src tests` clean; `pytest -rs` **794 passed, 32 skipped**.
* **WO 1.3 complete.** It passed independent review and was committed locally as `f7b2a26`
  ("Validate site claims against a registry at build time"). Not pushed.
  * Implementation files:
    * `site/claims.json` (new): the machine-readable claim registry, 388 rows (209 `fixture`, 43 `live`,
      136 NOT RUN), one per row of `docs/site-claims.md`.
    * `site/claim_registry.py` (new): standard-library checks for missing evidence paths, `fixture` claims with
      no test node, `data-claim` ids absent from the registry, and NOT RUN claims without a visible label.
    * `site/build.py`: renders a visible NOT RUN label on elements tagged with a NOT RUN claim.
    * `site/check_site.py`: applies the registry and page checks.
  * Test file: `tests/test_site_claims.py` (new), 13 tests on good and bad fixtures, without `markdown`.
  * Claude's gate: `ruff check src tests` clean; `pytest -rs` **807 passed, 32 skipped, 0 failed**.
  * Independent validation: `tests/test_site_claims.py` 13 passed; `ruff check src tests` clean;
    `pytest -rs` **807 passed, 32 skipped**.
  * **NOT RUN:** `site/build.py` and `site/check_site.py`. `markdown` is not installed in the external venv and
    was not installed, so the integration output is unverified.
* **Observed issue for WO 1.4 (site-copy review):** `site/facts.py` `TEST_COUNTS.total` is 822, while the current
  non-live collection is 839. `site/check_site.py` compares the two and is expected to fail; it was not run.
  `site/facts.py` was not edited. Resolved in WO 1.4 (below).
* **WO 1.4 complete.** Outcome-focused copy for the v1.2.0 site. It passed independent review and was
  committed locally on `feat/phase-1-triage` in four commits. Not pushed; there are no remote writes.
  * `47a59cc` Remove the stale development-preview banner and guard against it
  * `7d597a2` Label native platform support by its recorded evidence
  * `2a6a28a` Align API support statements with verified endpoint behaviour
  * `c16b2ea` Rewrite the site around verified outcomes
  * Scope:
    * Rewritten openings for home, get-started, how-it-works and integrations, with registry tags.
    * The status banner is removed from every site source; the launch drafts keep it only as dated history.
    * Platform and API statements are status-honest and version-scoped.
    * Windows is NOT RUN, with the CI note.
    * A 501 is stated only for named sub-routes.
    * `docs/site-claims.md` now has 418 rows: the 388-row WO 1.1 inventory and 30 supplemental WO 1.4 rows. The
      supplemental rows sit in their own subsections, and `site/claims.json` records each row's origin.
    * `TEST_COUNTS.total` is 874, enforced by a test.
  * Independent validation:
    * `ruff check src tests` clean.
    * `pytest -rs` **842 passed, 32 skipped** (874 collected).
    * Focused stale-phrase, claim, coverage and release tests: 52 passed.
    * Protocol subset (translations, response store, conversations): 63 passed.
    * `git diff --check` clean.
    * The banner phrase grep exits 1 (no hits).
    * The API 501 grep lists only mapped, route-specific statements.
  * **NOT RUN:** `site/build.py` and `site/check_site.py`. `markdown` is not installed and was not installed, so
    the built output is unverified.
  * Open after WO 1.4:
    * G-API-4: the stale 501 message in `src/modelsaar/server.py` needs a code order.
    * Live badges with no version on unrelated rows: FL04, FL06–FL08, FL10, FL12–FL15, I09, I11, I13, M24L, M26,
      M30L, M32L–M34L, M49 and M55L.
    * Broader coverage of unchanged sentences: WO 1.4 tagged every factual sentence it changed and every API and
      platform mention, but not every sentence on the site.
* **WO 1.5 complete.** Strict locality, audited end to end. It was completed in attempt 1 and passed
  independent review. It was committed locally on `feat/phase-1-triage` in four commits. Not pushed; there are
  no remote writes.
  * `e59e952` Prove local-only mode on every outbound path
  * `f02bc86` Refuse remote HTTP tools in local-only mode
  * `f8cdbb3` Block model pulls on remote backends in local-only mode
  * `2d471ab` Skip remote backend contact in local-only mode
  * The path → enforcing code → test table is in `docs/privacy.md` ("Outbound paths under `local_only`").
  * New tests: `tests/test_locality_paths.py`, 19 test functions (25 with parameters). The control-plane tests
    observe every outbound HTTP request of the gateway process and refuse non-loopback destinations, so nothing
    reached a real network. Fixture evidence only.
  * Leaks the new tests exposed, and the fixes (`local_only` only; `allow_remote` behaviour and all defaults
    unchanged):
    * An `http` hosted tool could target an allow-listed non-loopback host. Configuration is now refused under
      `local_only` (`config.py`). Still accepted under `allow_remote`.
    * A model pull could be sent to a backend declared remote. Now `422 locality` before anything is sent
      (`pulls.py`).
    * Discovery, health and residency requests reached a backend declared remote, carrying metadata requests
      and its configured key. Such a backend is now never contacted (`routing/router.py` `not_contacted`). Its
      configured deployments stay listed, unhealthy and remote, so a request naming one is still refused with
      its locality blocker and remedy. The classifier check now reports locality before health.
  * Existing tests: none edited. The three that depend on a remote-declared backend under `local_only`
    (free-text ensemble synthesiser, classifier, load-aware privacy case) pass unchanged.
  * Mutation check (M1–M10). Each guard was disabled by a temporary local patch (`if False and …`, or the
    locality condition removed from a filter). The affected tests were run with `pytest -rA -k …`, and the file
    was then restored from a copy taken just before the patch. Every restore was checked with `git diff --stat`:
    M1–M5, M9 and M10 show no diff against `HEAD`, and M6–M8 show only the intended fix. No mutation is in the
    tree. M1–M8 ran when the file held 17 tests and M9–M10 when it held 19, hence the different deselected
    counts.

    | mutation | guard disabled | failing test node(s) | pytest summary |
    |---|---|---|---|
    | M1 | `routing/eligibility.py:101` locality exclusion | `tests/test_locality_paths.py::test_local_only_refuses_a_remote_deployment_on_every_routed_endpoint[decisions]`, `[embeddings]`, `[guardrails]`, `[messages]`, `[ocr]`, `[responses]`, `[vote]`; `tests/test_locality_paths.py::test_local_only_hosted_tool_loop_never_runs_on_a_remote_deployment`; `tests/test_locality_paths.py::test_local_only_judge_run_cannot_use_a_remote_judge` | `9 failed, 8 deselected in 5.81s` |
    | M2 | `server.py:2461` `admin_probe` locality check | `tests/test_locality_paths.py::test_local_only_admin_probe_refuses_a_remote_deployment` | `1 failed, 16 deselected in 0.64s` |
    | M3 | `cli.py:261` offline probe filter | `tests/test_locality_paths.py::test_local_only_offline_cli_probe_skips_a_remote_deployment` | `1 failed, 16 deselected in 0.74s` |
    | M4 | `evaluation/harness.py:194` `EvalRun.deployments` filter | `tests/test_locality_paths.py::test_local_only_evaluation_lists_only_local_deployments` | `1 failed, 16 deselected in 0.63s` |
    | M5 | `routing/eligibility.py:125` remote image URL exclusion | `tests/test_locality_paths.py::test_local_only_remote_image_url_is_neither_fetched_nor_forwarded` | `1 failed, 16 deselected in 0.63s` |
    | M6 | `config.py:1018` loopback rule for `http` tools (new) | `tests/test_locality_paths.py::test_local_only_hosted_http_tool_targets_stay_on_loopback` | `1 failed, 16 deselected in 0.23s` |
    | M7 | `pulls.py:174` remote-backend pull refusal (new) | `tests/test_locality_paths.py::test_local_only_refuses_a_model_pull_on_a_remote_backend` | `1 failed, 16 deselected in 0.63s` |
    | M8 | `routing/router.py:152` `not_contacted` (new) | `tests/test_locality_paths.py::test_local_only_never_contacts_a_backend_declared_remote` | `1 failed, 16 deselected in 1.84s` |
    | M9 | `cli.py:234` probe-via-gateway filter | `tests/test_locality_paths.py::test_local_only_cli_probe_through_the_gateway_never_asks_for_a_remote_deployment` | `1 failed, 18 deselected in 0.73s` |
    | M10 | `evaluation/harness.py:414` `probe_all` filter | `tests/test_locality_paths.py::test_local_only_evaluation_probe_pass_skips_remote_deployments` | `1 failed, 18 deselected in 0.63s` |
  * `site/facts.py` `TEST_COUNTS.total` is 893 (the non-live collection), as its test requires.
  * Independent validation (reviewer's run):
    * `pytest -rs -k "local_only or locality"`: 25 passed, 868 deselected.
    * `ruff check src tests`: clean.
    * `pytest -rs`: **861 passed, 32 skipped** (893 collected). The 32 skips are the baseline: 19 Playwright cases,
      7 sandbox/isolation cases and 6 ONNX cases.
    * `git diff --check`: clean.
  * **NOT RUN:** `site/build.py` and `site/check_site.py` (`markdown` is not installed and was not installed).
* **WO 1.6 complete; independently validated; committed locally on feat/phase-1-triage; not pushed, no remote writes.** Decision transparency in the admin console.
  Attempt 1 of 3.
  * Stored decision record, metadata only (`routing/decision.py`). The new fields are filled from the
    eligibility result, config and registry, never from request content:
    * `pin_reason`: `tool_round_trip`, `continuation` or `session`.
    * `locality_mode`.
    * `exclusion_remedies`: each excluded deployment's remedies verbatim. Every excluded deployment has
      a key; an empty list means its exclusion has no deployment-specific remedy.
    * `deployment_facts`: locality, plus value and evidence kind of each *required* capability, for every
      candidate and excluded deployment.
    * `Router.annotate` fills the last three for recorded decisions, console dry runs and raw
      `POST /admin/explain`. `exclusions` and `remedies` are unchanged, so the 422 body (`blockers`,
      `remedies`) is unchanged.
  * Edge case fixed: a tool follow-up whose original deployment no longer qualifies (outcome
    `affinity_broken`) was recorded with the default `failover_allowed=true`. It is now recorded with
    `failover_allowed=false`, the handover note and `pin_reason=tool_round_trip` (`routing/router.py`).
    Routing behaviour is unchanged; the request was already refused.
  * Hand-built blockers (correction before independent validation). An audit of every manual
    `dec.exclusions[...]` in `routing/router.py` found five sites outside `filter_deployments()`. Each
    now records its existing remedy verbatim in `exclusion_remedies`, from a shared constant or function, so
    the text cannot drift. The flat `Decision.remedies` and the 422 body are unchanged; tests assert both.

    | site | blocker | per-deployment remedy |
    |---|---|---|
    | `route_embeddings` | contract member not discovered | `EMBED_CONTRACT_REMEDY` (restore the contract's model or re-index) |
    | `route_embeddings` | dimensions differ from the contract | `EMBED_CONTRACT_REMEDY` |
    | `route_embeddings` | identity mismatch | `EMBED_IDENTITY_REMEDY` |
    | `route_role` (guardrail, OCR) | image, vision not supported | `unsupported_remedy("vision")` when unsupported; `[]` when unknown |
    | `route_decisions` | images, vision not supported | same as `route_role` |

    Unknown vision on a role deployment gets an empty list on purpose. The filter's "unknown" remedy
    points at `modelsaar probe`, and `probes.py` probes only generative deployments, so that remedy would
    not apply. `routing/decision.py` and `docs/admin-console.md` document what an empty list means. The
    console shows it as "no deployment-specific remedy", which is distinct from "not recorded".
  * Evidence kinds (`registry.capability_evidence`): `probe`, `operator`, `catalogue` (a model-card
    `source_claim`), `unknown`, plus `runtime claim` (a runtime `source_claim`, such as Ollama `/api/show`)
    and `adapter`. The extra two are kept apart rather than mislabelled. The mapping is documented in
    `docs/admin-console.md`.
  * Explanation (`admin_console.explain`):
    * new `pinning` block (`failover_allowed`, `failover_note`, `pin_reason`, `pinned_deployment`);
    * new `locality` block (`mode`);
    * each `excluded` entry gains `remedies`, `locality` and `capabilities`;
    * each candidate view gains `locality` and `capabilities`;
    * a top-level `capability_evidence` legend.
    * Older records show `"not recorded"` for each new field.
  * Console UI (`static/console.js`), minimal: the not-eligible table gains remedies, locality and
    capability columns; a pinning/locality list under "Pins, moves and failures"; a locality and capability
    line in each candidate's details; the evidence legend. JavaScriptCore parse check: `SYNTAX_OK`.
    Browser tests unchanged.
  * Tests (`tests/test_admin_console.py`), eight new:
    * `test_a_tool_follow_up_explains_its_pin_failover_locality_and_capability_evidence`
    * `test_a_refusal_explains_every_blocker_and_remedy_and_the_422_body_is_unchanged`
    * `test_a_locality_exclusion_names_the_mode_the_deployment_and_the_remedy`
    * `test_a_broken_tool_round_trip_is_recorded_pinned_with_failover_refused`, the regression
    * `test_a_canary_in_every_content_field_reaches_no_explanation_route`: a canary in system, user,
      tool-argument and tool-result content, never in an identifier or tool name; 10 responses checked
      across `/admin/console/requests`, `/admin/console/requests/{id}`, `/admin/console/explain`,
      `/admin/explain`, `/admin/decisions` and `/admin/decisions/{id}`, for an answered and a 422 request.
    * `test_hand_built_embedding_blockers_carry_their_remedy_per_deployment`: a missing member and a
      dimension mismatch (422), then an identity mismatch (200).
    * `test_role_route_image_blockers_carry_the_vision_remedy_only_where_it_applies`: `/v1/ocr` and
      `/v1/decisions`, each with vision unsupported and unknown.
    * `test_every_excluded_deployment_has_a_remedy_entry_even_without_a_remedy`
  * One existing assertion extended, not weakened:
    `test_records_from_older_versions_are_listed_and_explained_with_what_they_have`. Its exact
    `excluded` equality now also requires the new keys to read `"not recorded"`. It also asserts the same
    for pinning, locality and the chosen candidate.
  * Mutation check: the three `affinity_broken` lines were removed from a temporary copy of
    `routing/router.py`. `-k broken_tool` failed with `assert (True is False)`. The file was restored from the
    copy, and the test passes again. No mutation is in the tree.
  * Mutation check, hand-built remedies: the five new `dec.exclusion_remedies[...] = …` lines were removed from
    a temporary copy of `routing/router.py`. Both
    `test_hand_built_embedding_blockers_carry_their_remedy_per_deployment` and
    `test_role_route_image_blockers_carry_the_vision_remedy_only_where_it_applies` FAILED (for example
    `assert [] == ['use a deplo...is supported']` for `/v1/ocr`). The file was restored and checked with
    `cmp`, and both pass again.
  * Explanation excerpts from a fixture run (`ollama/relay:120b` is a remote fake; long strings shortened):
    ```json
    {"tool_follow_up": {"pinning": {"failover_allowed": false, "failover_note": "tool round trip in progress; cross-model handover refused",
        "pin_reason": "tool_round_trip", "pinned_deployment": "ollama/coder:32b"}, "locality": {"mode": "local_only"},
      "chosen": {"deployment": "ollama/coder:32b", "locality": "local", "capabilities": {"tools": {"value": "supported", "evidence": "runtime claim"}}}},
     "refusal_422": {"excluded[ollama/relay:120b]": {"reasons": ["locality policy local_only; deployment locality is remote (…)",
        "image input required; capability vision is unsupported (source_claim)"],
        "remedies": ["set security.locality_mode: allow_remote only if remote inference is acceptable", "use a deployment whose vision capability is supported"],
        "locality": "remote", "capabilities": {"vision": {"value": "unsupported", "evidence": "runtime claim"}}},
      "body_remedies == explain remedies": true},
     "locality_exclusion": {"locality": {"mode": "local_only"}, "excluded[ollama/relay:120b]": {"remedies":
        ["set security.locality_mode: allow_remote only if remote inference is acceptable"], "locality": "remote", "capabilities": {}}}}
    ```
  * `site/facts.py` `TEST_COUNTS.total` is 901 (the non-live collection), as its test requires.
  * Claude's gate, rerun after the hand-built correction (the earlier 866-passed/898 run predates it):
    * `pytest -rs tests/test_admin_console.py`: 91 passed.
    * `ruff check src tests`: All checks passed!
    * `git diff --check`: clean.
    * `pytest -rs`: **869 passed, 32 skipped** (901 collected) in 368.01s. The 32 skips are the baseline: 19
      Playwright cases, 7 sandbox/isolation cases and 6 ONNX cases.
  * Independent validation (reviewer's run):
    * `pytest -rs tests/test_admin_console.py`: 91 passed.
    * `ruff check src tests`: clean.
    * `pytest -rs`: **869 passed, 32 skipped** (901 collected) in 372.04s.
    * `git diff --check`: clean.
  * **NOT RUN:** `site/build.py` and `site/check_site.py` (`markdown` is not installed and was not installed).
    The browser tests (`tests/test_admin_console_browser.py`, 19 cases) are unchanged and skipped (Playwright).
* **WO 1.7 complete; independently validated; committed locally on feat/phase-1-triage as "Build and check the
  site for every stable tag"; not pushed, no remote writes.** Attempt 1 of 3.
  * New `.github/workflows/site-release.yml`:
    * Trigger: tag pushes matching the GitHub filter glob `v[0-9]*.[0-9]*.[0-9]*`, which is broad on
      purpose. The job is skipped for a tag with a `-` suffix.
    * Permissions: `contents: read` only. No job-level permissions, environment or secrets.
    * Steps:
      1. Checkout with `fetch-depth: 0` and `persist-credentials: false`.
      2. Before anything is installed, a Python tag guard checks:
         * the tag fully matches `v(\d+)\.(\d+)\.(\d+)` (ASCII digits);
         * tag == `v` + pyproject `[project]` version == `v` + `facts.SOURCE_VERSION`;
         * `facts.STABLE_TAG` is a stable tag, agrees with `PYPI_VERSION`, and is equal to or earlier than the
           tag, compared as integer tuples.
      3. `pip install -e '.[dev]' markdown`.
      4. `site/build.py`.
      5. `site/check_site.py`.
      6. Upload `site/dist` as `site-dist-<tag>`.
    * Actions are pinned by SHA with version comments, as in the other workflows.
    * No publication, no push, no `gh-pages` write.
    * `site/facts.py` is read, never overlaid. The tagged commit records the previous release until the
      post-tag update (`docs/release.md`, steps 4 and 6), and `check_site.py` already requires the
      release-in-progress note in that state.
  * WO 1.7 objective and acceptance wording in `docs/work-orders/phase-1-triage.md` updated to that design.
    The seven invariants are unchanged.
  * New `tests/test_workflows.py`, 40 tests:
    * Static checks:
      * every workflow parses and is SHA-pinned;
      * the trigger is exactly the glob;
      * read-only permissions, with no forbidden permission, string or publication step;
      * pins and versions match the existing workflows;
      * the step order and inputs;
      * no step rewrites the facts.
    * The tag guard is taken from the workflow and executed (`python -`, tag in `GITHUB_REF_NAME`) against
      this repository and against fixture trees that hold a copy of the real `site/facts.py`:
      * a recorded release equal to or earlier than the candidate passes;
      * a later `STABLE_TAG` is refused (`v1.3.1`, `v1.4.0`, `v2.0.0`);
      * the comparison is numeric (`v1.10.0` against `v1.9.0`, both ways);
      * tag, package and source mismatches are refused;
      * a pre-release `STABLE_TAG` and a disagreeing `PYPI_VERSION` are refused;
      * a pyproject without a `[project]` version is refused;
      * 11 malformed tags are refused, including those the trigger glob lets through;
      * after every run the fixture tree is byte-identical: no facts overlay, no bytecode.
  * `site/facts.py` `TEST_COUNTS.total` 901 → 941. The change was made only after
    `test_the_site_test_count_is_what_pytest_collects` reported `assert 941 == 901` at the old value; it
    passes at 941.
  * Iteration history:
    * Before any test ran, two defects were found by reading the tests and corrected:
      * The pin comparison would have failed on the two `native-inference.yml` pins that have no version
        comment. SHAs and commented pins are now compared separately.
      * `tomllib` is missing on Python 3.10, which CI runs. The guard and the tests now read the version with
        a regular expression limited to the `[project]` table.
    * One `ruff check` and one collect-only run (40 tests, 941 in total) happened before review; nothing more
      was run until the review was complete.
    * First focused run after `ruff format`: `1 failed, 39 passed in 0.87s`. The failing test was
      `test_no_step_rewrites_the_release_facts`: its pattern `STABLE_TAG\s*=` also matched the guard's
      comparison `facts.STABLE_TAG == tag`. It now matches only assignments (`=(?!=)`), with an added assertion
      that it still catches `facts.STABLE_TAG = …`. The workflow did not change.
  * Claude's gate:
    * `ruff format tests/test_workflows.py`: 1 file reformatted.
    * `pytest -rs tests/test_workflows.py`: 40 passed in 0.80s.
    * `ruff check src tests`: All checks passed!
    * `pytest -rs`: **909 passed, 32 skipped** (941 collected) in 371.88s. The 32 skips are the baseline: 19
      Playwright cases, 7 sandbox/isolation cases and 6 ONNX cases.
    * `git diff --check`: clean. The two new untracked files have no trailing whitespace or tabs and end with
      a newline.
  * Independent validation (reviewer's run, loopback-enabled process):
    * `pytest -rs tests/test_workflows.py`: 40 passed.
    * `ruff check src tests`: clean.
    * `pytest -rs`: **909 passed, 32 skipped** (941 collected).
    * `git diff --check` and direct checks of both new files: clean.
  * **NOT RUN:**
    * `site/build.py` and `site/check_site.py`: `markdown` is not installed and was not installed.
    * The workflow on GitHub: no push, no publication.
  * No GX10, no network beyond loopback, no remote writes. The six untracked `.DS_Store` files (root,
    `.github/`, `docs/`, `site/`, `src/`, `tests/`) were left untouched and are not part of the change.
* **WO 1.8 complete; Claude's gate and independent gate passed; committed locally on feat/phase-1-triage;
  not pushed, no remote writes.** Attempt 1 of 3.
  * Process note: after the user accepted the three design recommendations, `src/modelsaar/config.py` was
    edited (+72 lines) before the read-only audit report had been delivered. The edit was disclosed. Work
    was paused and the full audit report delivered. The user explicitly approved keeping the edit before
    implementation continued.
  * Reviewed scope: the user approved the three design resolutions after the audit:
    1. The admin console keeps the run-only flag.
    2. The warning stays accurate for this build until WO 1.9.
    3. The container detector is a function that configuration validation calls and tests replace.
  * `src/modelsaar/config.py`:
    * `security.trust_loopback: bool = False`.
    * `Config._check`, only when the setting is on, and before the existing LAN rule, refuses with the blocker
      and the remedy:
      * a `server.host` other than exactly `127.0.0.1`;
      * `allow_lan: true`;
      * any container marker.
    * `container_signals()` reports markers by name, never by value: `MODELSAAR_IN_CONTAINER=1`,
      `/.dockerenv`, `/run/.containerenv`, `KUBERNETES_SERVICE_HOST`, and a non-empty `container` variable.
      A runtime that sets none of these is not detected; the docs say so.
    * `with_trust_loopback()` applies the setting for one run and validates the whole configuration again.
      `config_path` and `config_hash` stay those of the file, which is not written.
    * `validation_messages()` returns locations and messages, never pydantic's quoted input.
  * `src/modelsaar/cli.py`:
    * `serve --trust-loopback` applies the run-only override before the gateway is built. A refusal exits
      with `--trust-loopback refused: <message>`.
    * Both key files are still required.
    * When the setting is on, from the flag or the file, `serve` prints the one-line
      `TRUST_LOOPBACK_WARNING`, which is accurate for this build: an API key is still required on every
      request, and the admin key is always required. WO 1.9 changes the wording together with the
      behaviour.
    * Configuration diagnostics in `_load`, `doctor` and `config validate` give locations and messages only.
      `config validate` used to raise a traceback on an invalid file; it now exits 1 with the message.
  * `src/modelsaar/admin_console.py`: `_patched` keeps the run-only flag in the configuration a settings
    change produces, validated again. It is never written to the file and is not an editable setting.
  * Docs:
    * `docs/installation.md`: a "Trust loopback" section.
    * `SECURITY.md`: one paragraph.
    * `docs/work-orders/phase-1-triage.md`: the WO 1.8 objective and acceptance now state the run-only
      override, the loader, the container markers and their limits, the diagnostics that never quote values,
      and the warning for this build. The seven invariants are unchanged.
  * New `tests/test_trust_loopback.py`: 17 test functions, 38 cases. Every name contains `trust_loopback`.
    * The default is false everywhere.
    * Each host refusal (`0.0.0.0`, `::`, two LAN IPs, `localhost`, `::1`, `127.0.0.2`, `127.1`) is tested
      with `allow_lan` both false and true.
    * The `allow_lan` refusal.
    * Each of the five container markers, through the real detector, and the injected detector.
    * Acceptance at `127.0.0.1`.
    * No change while the setting is off.
    * The run-only override: file bytes and hash unchanged; validated again.
    * `serve` still requires both key files.
    * The warning: once, one line, binds `127.0.0.1`.
    * `serve` refusals on the command line.
    * Refused-config diagnostics do not echo an inline API key (`serve`, `serve --trust-loopback`,
      `config validate`, `doctor`).
    * The console keeps the run-only flag across a settings apply.
  * `site/facts.py` `TEST_COUNTS.total` 941 → 979, from collection (`--collect-only -m "not live"`: 979).
    `test_the_site_test_count_is_what_pytest_collects` passes at 979.
  * Refusal messages (evidence):
    * `0.0.0.0`, LAN IP, `localhost` and `::1`: `security.trust_loopback requires server.host to be exactly
      127.0.0.1, not '<host>' (…); set server.host: 127.0.0.1 or turn trust_loopback off`.
    * `allow_lan=true`: `security.trust_loopback cannot be combined with security.allow_lan: true; set
      security.allow_lan: false or turn trust_loopback off`.
    * Container: `security.trust_loopback is refused inside a container (found: <markers>): processes that
      share the container's network can reach it as 127.0.0.1; turn trust_loopback off and use the API key`.
  * Claude's gate:
    * `pytest -rs -k trust_loopback`: 38 passed, all on the first run.
    * `ruff format tests/test_trust_loopback.py`: line wrapping only; no assertion changed.
    * `ruff check src tests`: All checks passed!
    * `pytest -rs`: **947 passed, 32 skipped** (979 collected) in 373.44s. The 32 skips are the baseline: 19
      Playwright cases, 7 sandbox/isolation cases and 6 ONNX cases.
    * `git diff --check`: clean.
  * Independent gate (reviewer's run):
    * `ruff check src tests`: clean.
    * `pytest -rs -k trust_loopback`: 38 passed.
    * `pytest -rs`: **947 passed, 32 skipped** (979 total).
    * `git diff --check`: clean.
  * **NOT RUN:** `site/build.py` and `site/check_site.py`: `markdown` is not installed and was not installed.
  * No GX10, no network beyond loopback, no remote writes, no install, no push, no publication. The six
    untracked user `.DS_Store` files (root, `.github/`, `docs/`, `site/`, `src/`, `tests/`) were left untouched
    and are not part of the change.
* **WO 1.9 complete; independently validated; committed locally on feat/phase-1-triage as `7b3e30c`; not pushed,
  no remote writes.** Attempt 1 of 3. (This status line was corrected in WO 1.13; it said "local, uncommitted".)
  * The user approved these decisions after the read-only audit:
    1. A wrong credential always stays 401. The keyless path applies only when neither `Authorization` nor
       `x-api-key` was supplied.
    2. uvicorn's proxy-header rewriting is off only while `trust_loopback` is on, in both `cli.cmd_serve` and
       `GatewayThread`.
    3. Every decision a loopback-trusted request produces carries `caller: "loopback-trusted"`. Keyed records
       are unchanged and older records stay readable.
    4. Only assertions and docs whose wording became false are updated, with equally strict checks.
    5. The focused test names match both `-k` terms.
  * `src/modelsaar/security.py`:
    * `LOOPBACK_CALLER = "loopback-trusted"`.
    * `loopback_trusted(cfg, headers, peer)` is true only with the setting on, the TCP peer exactly
      `127.0.0.1`, and no credential header in any letter case.
    * `recorded_caller()` gives `"loopback-trusted"` for that caller and nothing for any other.
  * `src/modelsaar/server.py`:
    * `_require_caller` keeps the key path first, then the loopback rule on `request.client.host`, otherwise
      401. Admin guards are unchanged.
    * Guardrails and OCR pass the caller to `route_role`.
    * The `_late` fallback and the ensemble-deadline record carry the caller.
  * `src/modelsaar/routing/router.py`: `route_chat`, `route_embeddings`, `route_decisions` and `route_role` set
    the caller when the decision is created, so refusal records carry it too.
  * `src/modelsaar/routing/decision.py`: a `caller` field, emitted only when set.
  * `src/modelsaar/cli.py`, `runtime.py`: `proxy_headers=False` only with the setting on. The one-line warning
    now describes the request-path behaviour.
  * Wording corrected:
    * The `config.py` `SecurityConfig` comment.
    * The `config.py` `ToolAccess` docstring and error, and `docs/hosted-tools.md`: the 12-character id is the
      hosted-tool audit id; decision records carry no keyed caller id, only `"loopback-trusted"`.
    * The WO 1.9 "Read first" auth-test pointer, which now names `tests/test_acceptance.py`,
      `tests/test_decisions_endpoint.py`, `tests/test_review_regressions.py` and `tests/test_admin_console.py`.
  * Docs (`docs/installation.md`, `SECURITY.md`): the request-path behaviour, the one shared local identity,
    and that a local tunnel or reverse proxy makes remote clients appear as 127.0.0.1, so the setting is only
    for a single-user desktop with no such proxy.
  * `tests/test_trust_loopback.py`: only what became false. The docstring; the warning assertion, now four
    exact phrases; the uvicorn arguments, now `proxy_headers: False` with the setting on and the unchanged
    arguments with it off.
  * New `tests/test_trust_loopback_authentication.py`: 14 functions, 31 cases.
    * The rule over peers, credential headers and both settings.
    * Keyless chat from 127.0.0.1 with the setting on → 200; off → 401.
    * Five wrong or empty credentials from loopback → 401.
    * Valid keys keep their own identity, with no `caller` in their records.
    * 11 admin routes → 403 without the admin key.
    * Cluster jobs need a key.
    * Forged `X-Forwarded-For`, `X-Real-IP` and `Forwarded` from four non-loopback ASGI peers → 401.
    * A real loopback peer claiming 10.0.0.9 stays the TCP peer, with a uvicorn proxy-middleware control.
    * The caller is recorded, without prompt text, on chat, responses, messages, embeddings, decisions,
      guardrails, OCR, a no-eligible refusal, the `_late` fallback and the ensemble deadline.
    * Older records stay readable.
    * Keyless clients share stored responses and conversations; a keyed client does not see them.
  * `site/facts.py` `TEST_COUNTS.total` 979 → 1010, from collection.
  * Decision-record evidence (scratch script, keyless chat over real loopback, 200): `"caller":
    "loopback-trusted"`, `"outcome": "ok"`. Neither the prompt nor the answer text is in the record.
  * Validation:
    * `pytest -rs -k "trust_loopback or authentication"`: **70 passed**, all on the first run. One existing
      case is included, `tests/test_native_video_probe.py::test_probe_checks_native_video_order[401-authentication
      required-unknown]`, whose id contains "authentication".
    * After `ruff format` of the two test files (line wrapping only) and the count update: 71 passed with
      `test_the_site_test_count_is_what_pytest_collects`.
    * `ruff check src tests`: clean.
    * Collection: 1010.
    * `pytest -rs`: **978 passed, 32 skipped** (1010 collected) in 386.78s. The 32 skips are the baseline: 19
      Playwright cases, 7 sandbox/isolation cases and 6 ONNX cases.
    * `git diff --check`: clean.
    * These counts were confirmed independently in the user's review.
  * Follow-up wording corrections (WO 1.9 pointer, `ToolAccess`, `docs/hosted-tools.md`, this entry) were made
    after the gate. Independent post-follow-up validation (user's run):
    * `pytest -q tests/test_hosted_tools.py tests/test_trust_loopback.py tests/test_trust_loopback_authentication.py`:
      passed (exit 0). This includes the hosted-tools tests that match the `ToolAccess` error.
    * `ruff check` on every modified Python file: passed.
    * `git diff --check`: clean.
    * A repository-wide `ruff check` reports three issues, all in the unchanged `site/build.py`: its Python 3.10
      lint target rejects existing escaped quotes in an f-string, plus one B023. The required standard
      `ruff check src tests` passed in Claude's earlier gate.
  * **NOT RUN:** `site/build.py` and `site/check_site.py`: `markdown` is not installed and was not installed.
  * No GX10 or remote activity; network only on loopback; no install, push or publication. The six untracked
    user `.DS_Store` files (root, `.github/`, `docs/`, `site/`, `src/`, `tests/`) were left untouched and are not
    part of the change.
* **WO 1.10 implemented; committed locally on feat/phase-1-triage; unpublished; not pushed, no remote writes.**
  Attempt 1 of 3.
  * New files:
    * `packaging/homebrew/modelsaar.rb.template`
    * `packaging/homebrew/README.md`
    * `scripts/render_homebrew.py`
    * `tests/test_packaging_templates.py`
  * `site/facts.py` `TEST_COUNTS.total` 1010 → 1047, from collection.
  * Template: Homebrew's Python virtualenv pattern, with one `resource` block per dependency,
    `virtualenv_install_with_resources`, and a `test do` that asserts `modelsaar --version` prints
    `modelsaar <version>`. The sdist URL is the versioned PyPI source URL. `@VERSION@` appears only in comments;
    there is no `version` line. The default Python is `python@3.12`, as in `install.sh`.
  * Renderer, `scripts/render_homebrew.py`:
    * Requires `--version`, `--sdist-sha256` (64 lowercase hex) and `--resources`.
    * `--version` must be `MAJOR.MINOR.PATCH` and equal the `[project]` version in `pyproject.toml`, which is read
      without tomllib so Python 3.10 works.
    * Validates the resource entries: exactly name, url and sha256; distribution names; no duplicates; not
      `modelsaar` itself.
    * Validates the sdist and resource URLs: https only, safe inside a Ruby string, and no `@`, so no
      credential-bearing user-info can enter the formula. The refusal does not echo the URL. Percent-encoding
      such as `%40` stays accepted.
    * Validates the sdist file name, and the local sdist's checksum when `--sdist` is given. `--python` must be
      `python@3.10` to `python@3.13`.
    * Fails closed on a missing or leftover placeholder. Writes to stdout or `--out`.
    * Standard library only; no network.
  * Tests (37 cases, fixture-only, no network or brew):
    * The version comes from pyproject and equals `modelsaar.__version__`.
    * No placeholders are left.
    * Resources are rendered sorted, with their checksums.
    * The `test do` block.
    * stdout and `--out` give the same formula.
    * Malformed input is refused, including missing required arguments (`--version` among them).
    * Template drift.
    * The renderer imports only the standard library.
    * The five core dependencies are unchanged.
    * The URL guard, added after review: the user-info refusals for an sdist URL and for resource URLs (three
      cases), and the `%40` acceptance case.
  * Validation (after the final `--version` change):
    * `pytest -rs tests/test_packaging_templates.py`: **37 passed**.
    * `ruff check src tests` and `ruff check scripts/render_homebrew.py`: passed.
    * `ruff format --check` on the renderer and the test file: passed.
    * Collection: 1047. `test_the_site_test_count_is_what_pytest_collects`: passed.
    * `pytest -rs`: **1015 passed, 32 skipped** (1047 collected) in 386.11s. The 32 skips are the baseline.
    * `git diff --check`: clean.
  * Independent post-final-change validation (user's run): 37 focused tests passed; Ruff and format passed; no
    trailing whitespace.
  * **NOT RUN:**
    * `brew audit`, `brew install`, `brew test` and `brew update-python-resources`: no tap and no network.
    * `site/build.py` and `site/check_site.py`: `markdown` is not installed.
  * The resource pins and the formula's Homebrew conventions (`rust`, `libyaml`, the Python formula) need a
    maintainer's review before any submission. The README labels the template unpublished and not a supported
    install method.
  * No dependency changes; no GX10, remote, tap or publication activity. The six untracked user `.DS_Store` files
    were left untouched.
* **WO 1.11 implemented; committed locally on feat/phase-1-triage; unpublished; not pushed, no remote writes.**
  Attempt 1 of 3.
  * New files:
    * `packaging/winget/modelsaar.yaml.template`
    * `packaging/winget/modelsaar.installer.yaml.template`
    * `packaging/winget/modelsaar.locale.en-US.yaml.template`
    * `packaging/winget/README.md`
    * `scripts/render_winget.py`
  * Changed:
    * `tests/test_packaging_templates.py`: a new WO 1.11 section, `import yaml`, and the module docstring
      widened to name WO 1.11. No WO 1.10 test, assertion or helper changed.
    * `site/facts.py` `TEST_COUNTS.total` 1047 → 1082, from collection.
  * Manifests:
    * Multi-file: version, installer and defaultLocale.
    * Schema version **1.6.0** (`ManifestVersion: 1.6.0` in all three; recorded in the README and in each
      file's schema comment, never fetched).
    * `PackageIdentifier: GopalaSubramanium.ModelSaar`; `Publisher: Gopala Subramanium`; no email or support
      contact.
    * One installer, `Architecture: x64` only, with the command `modelsaar`.
  * Open question: ModelSaar does not produce an MSI, an MSIX or a portable EXE today. The README states this
    explicitly, leaves the choice of installer open, and labels the templates unpublished and not a supported
    install method.
  * Renderer, `scripts/render_winget.py`:
    * Standard library only; no network.
    * Requires `--version`, `--installer-type`, `--installer-url`, `--installer-sha256` and `--out-dir`.
    * `--version` must be `MAJOR.MINOR.PATCH` and equal the `[project]` version.
    * The installer type must be `msi`, `msix` or `portable`.
    * The installer URL must be https, contain no `@` (the refusal does not echo it), and end in the type's
      extension: `.msi`, `.msix`/`.msixbundle` or `.exe`. Wheel, sdist and zip URLs are refused.
    * The checksum must be 64 lowercase hex characters; it is written in upper case.
    * The output directory must exist. The renderer refuses before writing anything if any of the three
      manifests already exists there, and writes each file in exclusive-create mode.
    * Fails closed on a placeholder missing from the templates, a leftover placeholder, and a template without
      its identifier, version, `ManifestType` or `ManifestVersion: 1.6.0` line.
    * Its version, URL and checksum helpers are copies of `scripts/render_homebrew.py`'s, which is unchanged.
  * Tests (35 new cases, 72 in the file; fixture-only, no network or winget):
    * All three manifests are rendered and parsed with `yaml.safe_load`.
    * Each has the required keys as strings, the identifier, `PackageVersion` equal to
      `modelsaar.__version__`, its `ManifestType`, and `ManifestVersion` 1.6.0 with the schema comment.
    * The exact file names, the installer entry, `Commands`, the locale fields, and no email.
    * Each type with its extension; the printed paths.
    * Refusals: bad input; user-info in the URL; overwriting, with one existing file or all three; a missing
      output directory; each missing option; template drift.
    * The README's open-question text and NOT RUN labels.
    * The copied helpers agree with the Homebrew renderer's.
    * The renderer imports only the standard library.
  * Validation:
    * `pytest -rs tests/test_packaging_templates.py`: **72 passed**.
    * `ruff check src tests`, `ruff check scripts/render_winget.py` and `ruff check scripts/render_homebrew.py`:
      passed.
    * `ruff format --check`: passed.
    * Collection: 1082. `test_the_site_test_count_is_what_pytest_collects`: passed.
    * First full `pytest -rs`: **1 failed, 1049 passed, 32 skipped** in 385.68s.
      * The failure: `tests/test_portability.py::test_a_free_port_is_recognised_without_waiting_for_a_refusal`.
        `localaddr.port_state("0.0.0.0", port)` returned `'unknown'` instead of `'free'`.
      * The failing case then passed 5 of 5 isolated reruns, and the 18-test `tests/test_portability.py` file
        passed.
      * That it was a transient race for the free port, not caused by this change, is an **inference**: the
        failure was not reproduced. The test was not changed.
    * Second full `pytest -rs`: **1050 passed, 32 skipped** in 381.28s. The 32 skips are the baseline.
    * `git diff --check`: clean; no trailing whitespace in the new files.
  * Independent validation (user's run): full `pytest` **1050 passed, 32 skipped**.
  * **NOT RUN:**
    * `winget validate`, `winget install` and a `winget-pkgs` submission: macOS host, `winget` not installed,
      and no installer exists.
    * Windows on ARM.
    * `site/build.py` and `site/check_site.py`: `markdown` is not installed.
  * No dependency, installation-doc, site or workflow changes; no GX10, remote or publication activity. The seven
    untracked user `.DS_Store` files (root, `.github/`, `docs/`, `packaging/`, `site/`, `src/`, `tests/`) were
    left untouched.
* **WO 1.12 complete; independently validated; committed locally on feat/phase-1-triage as "Draft a GitHub
  Release with checksums for stable tags"; not pushed, no remote writes.** Attempt 1 of 3.
  * Approved decisions:
    1. The existing jobs' byte identity is proven by recorded SHA-256 digests of each job's text block at
       `b5fa190`, so CI needs no git history and nothing skips.
    2. Only the `release.yml` header comment and `docs/release.md` step 5 describe the new job.
    3. The title is `ModelSaar X.Y.Z`, from `GITHUB_REF_NAME`.
    4. Checkout uses `persist-credentials: false`; `GH_TOKEN` is set only in the `gh` step's `env`.
    5. Relative links in the notes stay as they are and need fixing during the draft review.
  * `.github/workflows/release.yml`: a new job, `github-release`, appended after `image-manifest`.
    * `needs: build`, the stable guard `${{ !contains(github.ref_name, '-') }}`, `ubuntu-latest`, and
      `permissions: contents: write` only.
    * Checkout and download-artifact use the same SHA pins and version comments as the existing jobs. It
      downloads the `dist` artifact into `dist/`.
    * `sha256sum dist/* > SHA256SUMS` at the repository root.
    * The notes file `docs/releases/${GITHUB_REF_NAME}.md` must exist before
      `gh release create "$GITHUB_REF_NAME" --draft --verify-tag --title "ModelSaar ${GITHUB_REF_NAME#v}"
      --notes-file "$NOTES" dist/* SHA256SUMS` runs.
    * A release that already exists for the tag makes the job fail; nothing is overwritten.
    * The `build`, `pypi`, `image` and `image-manifest` jobs, and the workflow-level `on` and `permissions`,
      are unchanged. Only the header comment gained the new job's description.
  * `docs/release.md`: step 5 describes the automatic draft release, its review, the fail-closed behaviour
    when a release already exists, and NOT RUN.
  * `tests/test_workflows.py`: 10 new tests; the docstring now names `release.yml`. They check:
    * the job order;
    * the four existing jobs' digests and line counts against `b5fa190`;
    * the unchanged `on` and `permissions`, and the guard on every job;
    * the new job's keys, `needs`, guard, runner and permissions;
    * the action pins and version comments;
    * the checkout credentials and the artifact name and path;
    * the exact checksum command;
    * the exact `gh` command and the token's scope;
    * no publishing, pushing or editing commands, and no expressions inside scripts;
    * that the current version's notes file exists.
  * `site/facts.py` `TEST_COUNTS.total` 1082 → 1092, from collection.
  * Validation:
    * `pytest -rs tests/test_workflows.py`: **50 passed**.
    * `ruff check src tests`: clean. `ruff format --check tests/test_workflows.py`: passed.
    * Collection: 1092. `test_the_site_test_count_is_what_pytest_collects`: passed.
    * Claude's full `pytest -rs`: **1060 passed, 32 skipped** in 384.16s. The 32 skips are the baseline.
    * The four existing job blocks were also compared directly with `git show b5fa190:…`: equal. A
      one-character change to any of them changes its digest.
    * `git diff --check`: clean.
  * Independent validation (user's run): full `pytest` **1060 passed, 32 skipped**.
  * **NOT RUN:**
    * the release workflow on GitHub, and GitHub Actions in general;
    * a tag push, `gh release create`, and publishing a release;
    * `actionlint`: not installed;
    * `site/build.py` and `site/check_site.py`: `markdown` is not installed.
  * No push, release, publication or GX10 activity. The seven untracked user `.DS_Store` files were left
    untouched and are not part of the commit.
* **WO 1.13 complete.** It passed independent validation and is committed locally on feat/phase-1-triage as the
  Phase 1 closeout commit ("Document Phase 1 onboarding changes and record the phase"). Not pushed, no remote
  writes. Attempt 1 of 3. Onboarding docs and Phase 1 closeout.
  * Approved scope:
    1. The registry tests stay exact while their totals, origins and per-origin id sets are updated; the 388 WO 1.1
       rows are unchanged.
    2. Ten Phase 1 claim rows, T01–T10.
    3. Claim-marker coverage extended to `docs/installation.md` and `docs/release.md`.
    4. The stale WO 1.9 status line corrected.
  * Claim registry (`docs/site-claims.md`, `site/claims.json`): a new subsection "Supplemental rows (added in WO
    1.13; Phase 1 onboarding docs)", origin `WO 1.13 supplemental`. 428 rows in total: 388 WO 1.1, 30 WO 1.4, 10
    WO 1.13.
    * Fixture, each citing existing test nodes:
      * T01: trust-loopback setting and refusals (`tests/test_trust_loopback.py`);
      * T02: who is accepted; T03: the `loopback-trusted` caller in records, and the shared identity
        (`tests/test_trust_loopback_authentication.py`);
      * T05: the Homebrew template and renderer; T07: the winget templates and renderer
        (`tests/test_packaging_templates.py`);
      * T09: the `github-release` job definition (`tests/test_workflows.py`).
    * NOT RUN, and each sentence says so:
      * T04: the local tunnel or reverse-proxy caveat;
      * T06: `brew audit`, `install` and `test`, and any tap;
      * T08: `winget validate` and `install`; no Windows installer exists;
      * T10: a run of the release job, and its failure when a release already exists.
    * The Counts table (226 fixture, 46 live, 156 NOT RUN) and the Limitations "Scope" bullet are updated. The
      WO 1.1 gap list is kept as written; the Counts paragraph names the four new NOT RUN rows.
    * No claim contains prompt or completion text.
  * `docs/installation.md`:
    * every unit of "Trust loopback" carries a T01–T04 comment. The one-line single-user-desktop
      recommendation before the two caveats carries both T03 and T04, and its tunnel/proxy clause is labelled
      NOT RUN;
    * the T04 caveat now says "No tunnel or proxy was tested: NOT RUN";
    * new section "Packaging templates (unpublished)": Homebrew and winget are not ways to install ModelSaar;
      the templates and fixture-tested renderers exist (T05, T07); brew, winget and the missing Windows
      installer are NOT RUN (T06, T08).
  * `docs/release.md`:
    * new section "Packaging templates (maintainer steps, unpublished)" with the render commands (T05, T07) and
      the NOT RUN checks (T06, T08);
    * the step-5 row cites T09 and T10.
  * `tests/test_site_claims.py`: exact updates only.
    * The inventory total is 418 → 428.
    * The origin set is exactly {WO 1.1, WO 1.4 supplemental, WO 1.13 supplemental}.
    * The union of supplemental ids still equals every "Supplemental" table.
    * A new helper checks each origin's ids against its own subsections: WO 1.4 exactly its 30 rows, WO 1.13
      exactly T01–T10.
    * 388 WO 1.1 rows, unchanged.
  * `tests/test_claim_coverage.py`: two new tests and a docstring line.
    * The Phase 1 detector is exercised on in-memory text: it must flag untagged statements and a NOT RUN claim
      without its label.
    * In both onboarding docs:
      * every unit mentioning trust loopback, Homebrew, winget, brew, `github-release`, `SHA256SUMS` or
        `packaging/` carries a claim comment;
      * every cited id is registered, and NOT RUN citations say NOT RUN;
      * each of T01–T10 is cited on every page its registry entry names.
    * Existing tests are unchanged. Neither test file was ruff-formatted before, and neither was reformatted.
  * `site/facts.py` `TEST_COUNTS.total` 1092 → 1094, from collection.
  * `PLAN.md`: the header status and the §8 table show WO 1.12 as `71407f8`, WO 1.13 as the local closeout
    commit, Phase 1 complete and Phase 2 next.
  * Validation (Claude's run):
    * The first registry run failed exactly the two assertions identified in the audit (418 total; the origin
      set). After the exact updates, a third check failed because the helper missed the second WO 1.4 subsection
      ("Supplemental API rows"). The helper was fixed; no assertion was relaxed.
    * The count test then failed at 1094 vs 1092, as expected, until the count was updated.
    * `pytest tests/test_claim_coverage.py tests/test_site_claims.py`: **31 passed**.
    * `ruff check src tests`: clean.
    * Collection: 1094. `test_the_site_test_count_is_what_pytest_collects`: passed.
    * `pytest -rs`: **1062 passed, 32 skipped** in 386.22s. The skips are the baseline: 19 Playwright, 7
      sandbox/isolation, 6 ONNX.
    * `git diff --check`: clean.
  * **NOT RUN:** `site/build.py` and `site/check_site.py` (`markdown` is not installed), so the built
    `/docs/installation/` page and the new in-page link anchor are unchecked. Also NOT RUN: publishing, pushing,
    GitHub Actions and GX10.

### Phase 1 report (PLAN.md §4)

* **Orders completed:** all 13, WO 1.1–1.13, committed locally after independent validation. Each
  order was completed in attempt 1 of 3.
* **Commits on `feat/phase-1-triage`** (local only, not pushed):
  * Plan: `a1cf9f6`; progress records `e23f530`, `11565eb`, `c73079a`.
  * WO 1.1 `4b4f6dc`; WO 1.2 `940a905`; WO 1.3 `f7b2a26`.
  * WO 1.4 `47a59cc`, `7d597a2`, `2a6a28a`, `c16b2ea`.
  * WO 1.5 `e59e952`, `f02bc86`, `f8cdbb3`, `2d471ab`.
  * WO 1.6 `ad697d2`; WO 1.7 `d33291d`; WO 1.8 `4a36dfa`; WO 1.9 `7b3e30c`.
  * WO 1.10 `80e5910`; WO 1.11 `834858c`; WO 1.12 `71407f8`.
  * WO 1.13: the local closeout commit "Document Phase 1 onboarding changes and record the phase" (its own hash
    cannot be recorded inside it; see `git log`).
* **Test counts against the baseline:**
  * Baseline (WO 1.1): **790 passed, 32 skipped**.
  * Now: **1062 passed, 32 skipped**, 1094 collected. That is 272 more passing tests.
  * The 32 skips are the same baseline skips (19 Playwright, 7 sandbox/isolation, 6 ONNX). No new skip.
  * The claim registry grew from 388 to 428 rows.
* **New NOT RUN items in Phase 1:**
  * the release workflow's `github-release` job on GitHub, and a release draft (T10);
  * `actionlint`;
  * `brew audit`, `install` and `test`, and any tap (T06);
  * `winget validate` and `install`, a `winget-pkgs` submission, Windows on ARM, and any Windows installer (T08);
  * a trust-loopback run through a real tunnel or proxy (T04);
  * `site/build.py` and `site/check_site.py` throughout the phase (`markdown` not installed);
  * the live public site;
  * the CI-only checks already listed in `docs/site-claims.md`.
* **Open risks:**
  * `tests/test_portability.py::test_a_free_port_is_recognised_without_waiting_for_a_refusal` failed once (WO
    1.11 first run) and passed on every rerun. That it is a transient port race is an inference.
  * The release notes' relative links do not resolve in a GitHub Release body; each draft needs review.
  * `SHA256SUMS` entries read `dist/<file>`; checking downloaded release assets needs that layout.
  * The winget fields were checked against the 1.6.0 schema by the user, not by `winget validate`.
  * No Windows run exists at any version.
  * A repository-wide `ruff check` reports three existing issues in `site/build.py`, outside `src tests`.
  * Built site output has not been checked in this phase.
  * Some test files are not ruff-formatted; format checking is not part of the gate.
* **Invariants:** all seven held. There is no prompt text in records or claims, and capability, 422 and pinning
  behaviour is unchanged. No dependency was added. Every new claim is fixture-backed or labelled NOT RUN. No test
  was deleted, skipped or weakened: registry assertions were updated only to new exact values. Work stayed on one
  branch, with commits only after validation and no remote writes. The seven untracked user `.DS_Store` files
  were left untouched.

## State (2026-12-06, baseline before the five-phase plan)

* Base: `main` at `b5fa190`, no tracked diff. Released version 1.2.0. Tag `v1.2.0` and the site/installer pin are
  at `2dc41e7`; that pin differs from HEAD on purpose (HEAD only re-pointed the site and installer after the tag).
  `docs/roadmap.md` still says "Current release: 1.1.0"; this is a known error, to be fixed in Phase 1 WO 1.2.
* Independently validated baseline:
  * from an external venv `/private/tmp/modelsaar-venv-b5fa190` (CPython 3.12.15, `pip install -e '.[dev]'`)
  * `ruff check src tests`: passed (ruff 0.17.6)
  * `pytest -rs`: **790 passed, 32 skipped, 0 failed** in 354.71 s (pytest 9.2.0)
* Local skips are **NOT RUN** on this Mac. CI covers them on Linux.
  * 19 Playwright (`tests/test_admin_console_browser.py`)
  * 7 isolation backend (`tests/test_evaluation.py` ×6, `tests/test_operator_workflows.py` ×1)
  * 6 `onnx` optional extra (`tests/test_layout_onnx.py`)
* Environment finding: the checkout is in iCloud-synced `~/Documents`. macOS flags files in an in-repo `.venv`
  hidden, and CPython 3.12 then skips the editable-install `.pth`. That caused 14 subprocess
  `ModuleNotFoundError: modelsaar` failures in a first in-repo run; none are code defects. Use the external
  venv for evidence.
* Plan: [`PLAN.md`](../PLAN.md) with atomic orders in [`docs/work-orders/`](work-orders/). This is separate from
  the R1–R5 product roadmap in `docs/roadmap.md`.

## State (2026-10-11, hardening pass)

* Branch `hardening/review-2026-10-11` (base `main` = `1122e1f`, the reviewed commit). Eleven commits;
  **157 passed, 4 skipped** at `80276bb` (`python -m pytest`, CPython 3.13.16, Linux; the 4 skips are `code_exec`
  sandbox tests: no bubblewrap/`sandbox-exec`/Docker daemon in that container — they run on macOS and on
  CI's Ubuntu once bubblewrap is present); `ruff check src tests` clean.
* Not done in this pass (per the task's authorization): no push, no tag, no PyPI/GHCR publication, no change
  to any live service. The branch is synced to the owner's Mac (`Model_Router/modelsaar`, checkout at
  `0f8af84`) and a live verification (`run_live_verify.command`) was started there; see
  docs/verification-report.md for what it produced.

### Finding → fix → regression (review of commit 1122e1f)

The reviewer's 18 grouped findings (F01–F18) are reconciled with the eight workstreams below in
[docs/review-2026-10-11-findings.md](review-2026-10-11-findings.md) (disposition, implementation, regression
test, execution evidence; `scripts/reproduce_review_baseline.sh` shows 26/28 regression tests failing at `1122e1f`: 22 on the behavioural assertion, 4 on a field or symbol the fix introduced; 2 positive controls pass — `docs/live-runs/2026-10-11-baseline/`).

Each regression test fails against 1122e1f (22 for the observed defect, 4 on a field/symbol the fix introduced) except the two positive controls, and all 28 pass on the branch
(`tests/test_hardening_2026_10_11.py` unless noted; run `python -m pytest tests/test_hardening_2026_10_11.py -q`).

| # | finding (confirmed at 1122e1f) | fix (files) | regression test |
|---|---|---|---|
| 1a | `_exact_counts` ran before policy filtering and POSTed the whole prompt to every deployment with `/tokenize`, incl. remote ones under `local_only` | two-pass eligibility: estimates first; tokenizer counts only for deployments that passed every non-context filter, under one deadline (`token_estimate.exact_count_deadline_s`), labelled `tokenize:<backend>+template-estimate`; `reasoning_content`/`response_format` included in the counted text (`routing/router.py`, `routing/eligibility.py`) | `test_local_only_sends_no_message_text_to_remote_tokenizer`, `test_exact_counts_only_for_policy_allowed_and_labelled_as_estimate` |
| 1b | classifier could be remote under `allow_remote` without a separate opt-in | local required unless `routing.classifier.allow_remote` **and** `security.locality_mode=allow_remote`; decision names the reason (`config.py`, `routing/router.py`) | `test_classifier_requires_local_deployment_under_local_only` |
| 1c | `audio_url`/`video_url`/`file` parts flattened and forwarded | typed content parts; unknown types/keys → `400 unsupported_content_type` before any dispatch (`protocol/openai.py`) | `test_unsupported_content_part_types_rejected_before_any_dispatch` |
| 2a | tool-result turn / pinned session replayed on another candidate after a 500 | `Decision.failover_allowed`/`failover_note`; no pre-commit failover for tool round trips, reasoning continuation or pinned sessions (`routing/router.py`, `server.py`) | `test_no_failover_for_tool_result_turn`, `test_no_failover_for_pinned_session` |
| 2b | timeout released the slot while the backend kept computing (classifier too) | `AdapterError(kind="timeout")` → `reservation.mark_uncertain()`; streaming read timeouts typed as timeout; classifier timeout holds its slot (`server.py`, `adapters/base.py`, `routing/classifier.py`, `routing/router.py`) | `test_timeout_holds_slot_uncertain_then_recovers` |
| 2c | HTTP 200 headers reset the circuit; 4 truncated streams left failures=1 | success recorded only after a validated non-stream envelope or a completed stream (`server.py`) | `test_circuit_opens_on_truncated_streams` |
| 2d | `response_model_field=deployment` named the failed deployment after failover | attribution computed per attempt (`server.py`) | `test_response_model_follows_failover_target` |
| 2e | upstream 200 HTML → downstream 200 with error body, `outcome=ok`, session pinned | envelope validation (`choices[0].message`) and `text/event-stream` check pre-commit → `502 upstream_bad_response`, no pin, no circuit success (`server.py`) | `test_html_200_is_a_typed_502_and_never_pins` |
| 3a | `memory_gb=1` dispatched a 20.7 GB deployment | pool memory budget as a hard admission check: resident weights + distinct reserved deployments + candidate (+ classifier) + `memory_margin_gb` ≤ `memory_gb`; weights-only estimates with provenance; `unknown_memory_policy allow/reject` labelled in the decision; check runs atomically with the pool slot; `/admin/status` shows reserved GB (`routing/admission.py`, `config.py`, `routing/router.py`) | `test_pool_memory_budget_is_enforced_before_dispatch`, `test_pool_memory_budget_counts_distinct_reservations_and_unknown_policy`, `test_unknown_memory_estimate_policy` |
| 3b | `modelsaar probe` ran inference through a separate Router next to a busy gateway | `POST /admin/probe` runs probes under the gateway's admission; the CLI uses it while a gateway listens, refuses direct probing next to a listener unless `--allow-concurrent`, and offline probes reserve through their own admission; live eval refuses to start next to a listener unless `--allow-concurrent` (`server.py`, `cli.py`, `evaluation/harness.py`) | `test_admin_probe_runs_under_gateway_admission`, `test_cli_probe_coordinates_through_running_gateway` |
| 4 | one alias interchanged two different models of equal dimensions; 4-d output accepted under an 8-d contract; prefix/normalized unenforced | deployment identity (Ollama digest or declared `backends[].models[].identity`); alias members must share the effective identity (declared → recorded on first use → first member); unknown identity is never a replica; changed identity needs `embeddings[].identity` after re-indexing; request `dimensions`/`encoding_format` that change the space → `400 unsupported_contract_option`; output count/indices/dims/finite/unit-norm validated → `502 embedding_contract_violation`; non-empty prefixes rejected at load (`registry.py`, adapters, `routing/router.py`, `server.py`, `config.py`) | `test_alias_never_interchanges_distinct_models_with_equal_dimensions`, `test_known_identical_replicas_share_an_alias`, `test_unknown_identity_is_not_a_verified_replica`, `test_wrong_output_shape_is_a_contract_error`, `test_request_level_contract_changes_rejected` |
| 5 | endpoint URL not in the fingerprint: a replacement server inherited a stored tools probe | fingerprint = backend, **endpoint**, model, digest, **identity**, runtime(+version), template, quant, pool; unknown inputs visible (`fingerprint_inputs`); load/unload still not an identity change; state DB evidence scheme 2 (scheme-1 rows kept, never loaded, reported by `doctor`); measurements carry `conditions` (`registry.py`, adapters, `store.py`, `probes.py`, `evaluation/harness.py`, `doctor.py`) | `test_endpoint_change_invalidates_stored_probe`, `test_load_unload_keeps_evidence`, `test_evidence_scheme_versioning_invalidates_old_rows` |
| 6 | evaluator: lenient scorers, host code execution, unvalidated classifier output, no resume | sandbox-or-skip `code_exec` (bubblewrap / sandbox-exec / Docker, limits; no unsandboxed path), strict `number`/`tool_call`/`code_exec` scorers, schema-validated classifier output, per-task checkpoint + `--checkpoint/--resume`, dataset/scorer revision in conditions (`evaluation/*`, `routing/classifier.py`) | `tests/test_evaluation.py`, `tests/test_classifier_schema.py` (69 tests) |
| 7 | `client-config --apply` turned a 0600 file into 0644; uninstall deleted arbitrary files under `keys/`/`state/`; container exited for missing keys; `init --profile fast` left `auto` on quality | mode-preserving apply with private temp files and unique backups; uninstall removes only owned files, refuses symlinked boundaries, leaves the rest; `modelsaar keys ensure` (idempotent) + container `CMD`; `scripts/compose-smoke.sh` in CI; `init --profile` sets `aliases.auto.profile` (`clientconfig/__init__.py`, `cli.py`, `Dockerfile`, `.github/workflows/ci.yml`) | `test_apply_patch_preserves_mode_private_tmp_unique_backups`, `test_uninstall_removes_only_owned_files_and_refuses_symlinks`, `test_keys_ensure_is_idempotent_and_serve_points_to_it`, `test_init_profile_applies_to_auto_alias`; `tests/test_review_regressions.py::test_uninstall_preserves_foreign_files` (updated to the refined behaviour) |
| 8 | `eval-live.json` absent from the tree (`.gitignore` matched `eval-*.json` at any depth); `30-eval-live.txt` is an interrupted run | `/eval-*.json`; both artefacts tracked; README of the run labels the interrupted log; `scripts/live_verify.sh` (resumable, redacting) + `scripts/live_client_checks.py` (wire-level client checks) + `run_live_verify.command` on the Mac | n/a (artefacts); dry run of the script against the fake backend documented in the verification report |

Deliberate non-changes: no catalogue expansion, no new API families beyond `POST /admin/probe` and
`modelsaar keys ensure`, no refactors outside the findings.

### Exact commands used

```
python -m venv .venv && .venv/bin/pip install -e .[dev]
.venv/bin/ruff check src tests
.venv/bin/python -m pytest                       # 157 passed, 4 skipped (sandbox) at 80276bb, 70 s; Mac: 161 passed, 0 skipped
scripts/install-check.sh                        # wheel install, loopback default, 0600 keys, scheme-1 DB migration: PASS
scripts/compose-smoke.sh                        # NOT RUN here (no Docker daemon); runs in CI job `container`
scripts/live_verify.sh http://127.0.0.1:23111 small:1b big:27b   # dry run against the fake backend: all steps exit 0, resume works
```

## Next actions

1. Read `Model_Router/live-verify-0f8af84/` on the Mac when `live-verify-DONE` appears; fold the numbers into
   docs/verification-report.md (do not touch the 2026-10-11 subset numbers; they stay labelled historical).
2. If the owner wants it on GitHub: push the branch, open a PR, let CI (incl. the new compose smoke) run,
   then merge. Tagging/PyPI/GHCR remain separate decisions.
3. Real clients (Open WebUI, OpenClaw, OpenCode, Hermes) are still NOT RUN unless installed on the Mac
   (`50-real-clients.txt` in the run folder says which); commands are in docs/verification-report.md.

## Decision log

| date | decision | why |
|---|---|---|
| 2026-10-11 | Names: ModelSaar / `modelsaar` (replacing `local-model-router` / `lmr`) | owner's context.md |
| 2026-10-11 | Build small purpose-built gateway; do not extend LiteLLM / vLLM-SR / RouteLLM | ADR-001; footprint, local operation, capability-aware routing, licence boundaries |
| 2026-10-11 | Python, Starlette+uvicorn+httpx+pydantic+PyYAML only; SQLite via stdlib | five deps; direct control of streaming/disconnects; contributor accessibility |
| 2026-10-11 | Forward Ollama inference through its OpenAI-compatible layer; discover via native API | preserves Ollama's own tool semantics; native API has the truthful metadata (`/api/show` capabilities, `/api/ps`, `remote_model`) |
| 2026-10-11 | `tool_choice=required/named`, `logit_bias`, `n`, `logprobs`, remote image URLs → ineligible/rejected on Ollama path | documented Ollama limits (docs.ollama.com, 2026-10-11); never silently altered |
| 2026-10-11 | Unknown capability or unknown context length ⇒ not eligible | spec: treat unknown conservatively; review finding 1 |
| 2026-10-11 | Served Ollama context assumed 4096 unless Modelfile/ps/override | Ollama exposes no served value for unloaded models; doctor warns |
| 2026-10-11 | Response `model` field = requested alias by default; deployment in `X-ModelSaar-Deployment` | clients that validate ids; diagnostics stay out of content |
| 2026-10-11 | Failover only pre-commit, max 1 attempt, same candidate list; stream truncation without finish_reason reported as error | spec §10; review finding 4 |
| 2026-10-11 | Session affinity pinned after successful dispatch; tool round trips keyed by the last assistant turn's ids only | review findings 3 and 21 |
| 2026-10-11 | Uncalibrated prior = 0.5 + 0.05·log10(1+params_B), capped 0.75, labelled; ties (±0.03 priors / ±unc/2 measured) resolve to lower overhead | spec: prefer lower overhead when effectively tied; size is a labelled hypothesis only |
| 2026-10-11 | Catalogue supplies priors/tags/roles/notes only; never served context or verified capabilities | separate claims from probes and measurements |
| 2026-10-11 | Decision models (clef, nimble, tev1, laya), guardian, OCR → roles that never receive chat | spec §11 |
| 2026-10-11 | Mistral Large 4 = announced weights; tev1 licence unresolved → disabled in catalogue | primary sources 2026-10-11 |
| 2026-10-11 | Tokenizer counts only after policy filtering, only for policy-allowed deployments, one deadline, labelled as partly estimated | hardening finding 1; privacy before payload operations |
| 2026-10-11 | No failover inside a tool round trip, with reasoning continuation, or on a pinned session | hardening finding 2a; continuity beats availability, the client decides |
| 2026-10-11 | Timeouts hold capacity as uncertain; success = validated completion only | hardening finding 2b/2c |
| 2026-10-12 | Uncertainty carried through streams, probes and embeddings; assumed residency counted until observed; embedding identity anchored before dispatch; SSE completion requires valid chunks; evaluator completion evidence from a nonce-keyed record; checkpoint identity; sandbox input allowlists; listener identification before any key is sent | second independent review R1–R8 (`tests/independent_review_2026_10_11/`) |
| 2026-10-11 | Pool `memory_gb` is a hard admission constraint on weights-only estimates + margin; unknown estimates follow an explicit policy; no OOM-prevention claim | hardening finding 3a |
| 2026-10-11 | Online probes go through `POST /admin/probe`; direct probing/eval next to a listening gateway needs `--allow-concurrent` | hardening finding 3b |
| 2026-10-11 | Embedding alias = one verified identity; name match is not identity; changed identity needs an explicit re-index decision | hardening finding 4 |
| 2026-10-11 | Fingerprint includes endpoint + identity; evidence scheme versioned (2); old rows kept but unused | hardening finding 5 |
| 2026-10-11 | Evaluation code execution is sandbox-or-skip, never host execution | hardening finding 6; owner constraint |
| 2026-10-11 | Uninstall removes only owned files; container bootstraps keys with `keys ensure` | hardening finding 7 |
| 2026-10-11 | No hot config reload in 0.1 (restart) | simplicity; docs corrected |
| 2026-10-11 | Evaluation: no LLM judge; executable/exact scoring; rules baseline is given the gold label (disclosed) | spec §14 |

## Research artefacts

docs/research/: foundations (build-vs-adapt), clients (four client configs), catalogue parts 1–2,
adversarial review — all dated 2026-10-11 with URLs.
