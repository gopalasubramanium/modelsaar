# Phase 1: triage, site sync and onboarding

Branch: `feat/phase-1-triage` (created from `main` at `b5fa190`). Plan: [`PLAN.md`](../../PLAN.md) §5.

Every order uses the external venv `V=/private/tmp/modelsaar-venv-b5fa190`. The **standard gate**, run from the
repo root, is:
`$V/bin/ruff check src tests` → exit 0; `$V/bin/pytest -rs` → 0 failed, no new skips beyond the baseline 32
unless the order says so; `git status --short --branch && git diff --stat`.

Each order is limited to three attempts (PLAN.md §4). Stop for the user before any publication, push, GX10 or
credential step.

---

### WO 1.1: Site claim inventory and evidence map (docs only)

* **Read first:**
  * `site/facts.py`, `site/components.py`, `site/content/*.html` (home, get-started, how-it-works,
    integrations, benchmarks, privacy, roadmap, preview-decision-models, docs-index, 404)
  * `site/static/llms.txt`, `site/VALIDATION.md`, `site/check_site.py`
  * `README.md`, `docs/releases/v1.2.0.md`, `docs/roadmap-matrix.md`, `docs/verification-report.md`
  * the `docs/live-runs/2026-12-0*/README.md` files
  * platform evidence:
    * `docs/platforms.md`
    * `site/facts.py`, support-matrix rows of kind `Platform` (near lines 171–172)
    * `docs/live-runs/2026-10-11-installer/README.md`, `docs/live-runs/2026-10-11-mac-tests/README.md`,
      `docs/live-runs/2026-12-06-zimaos-clients/README.md`
    * `.github/workflows/ci.yml` (`os-unit`, `os-wheel`), `.github/workflows/native-inference.yml`
    * `PLAN.md` §5 Phase 1 (the provisional platform matrix)
  * API endpoint evidence (Chat Completions, Responses, Messages):
    * `src/modelsaar/server.py`:
      * the route table near lines 2595–2611 (`/v1/chat/completions`, `/v1/responses`,
        `/v1/responses/{response_id}`, `/v1/responses/{rest:path}`, `/v1/messages`, `/v1/messages/{rest:path}`)
      * `unsupported_protocol` near line 1738
      * `stored_response` near line 2269
    * `src/modelsaar/protocol/openai.py`, `protocol/responses.py`, `protocol/anthropic.py`, `protocol/sse.py`,
      `src/modelsaar/responses_store.py`
    * `docs/protocols.md` (support tables near lines 36–37 and 174), `docs/clients/sdk-protocols.md`
    * `site/content/how-it-works.html` (protocol table near lines 107–113), `site/content/integrations.html`
      (near lines 42 and 51)
    * `site/facts.py` `Interface` rows (near lines 154–156), `site/static/llms.txt`, and the protocol statements
      in `README.md` (near lines 55, 251–253 and 383)
    * `site/check_site.py`, `STALE_CLAIMS` (the existing protocol 501 phrases)
    * `tests/test_protocol_translations.py`, `tests/test_responses_store.py`, `tests/test_acceptance.py`,
      `tests/test_conversations.py`, `tests/test_hosted_tools.py`
    * `scripts/protocol_sdk_check.py`, `docs/live-runs/2026-12-04-roadmap/protocol-sdk-check.txt`,
      `docs/live-runs/2026-12-05-gx10-0.2.0-canary/README.md`
* **Objective:**
  * Create `docs/site-claims.md`. Make one row per factual claim the site or README states, covering behaviour,
    support, numbers, privacy and platforms.
  * Columns: page and anchor | claim (paraphrased, at most 15 words) | status | evidence | note.
  * **Status** takes exactly one of three values:
    * `fixture`: backed by a test node id that passed in the validated local gate.
    * `live`: backed by a recorded run under `docs/live-runs/...` that shows the claimed outcome.
    * **NOT RUN**: no passing fixture or live evidence exists. This includes claims backed only by a CI job, and
      claims with no evidence at all.
  * **Evidence** gives the test node id or the live-run path for `fixture` and `live` rows, and is empty for
    NOT RUN rows.
  * **Note** is optional and secondary. It may say `CI-only: <workflow>/<job>` or `no evidence`. A note never
    changes the status: a CI-only claim is NOT RUN.
  * Add a **native platform support matrix** section to `docs/site-claims.md`, confirming or correcting the
    provisional matrix in `PLAN.md`.
    * Use one row per OS × architecture × scope (install, gateway, test suite, real inference).
    * Each row gives the ModelSaar version or commit the evidence was recorded at, the status
      (`fixture` / `live` / NOT RUN), the evidence, and a note.
    * Evidence from an older version supports only that version. Write it as, for example, "`live` at
      `91f9e6c`", and mark the 1.2.0 row NOT RUN unless 1.2.0 evidence exists.
    * Record that native Windows has no passing local fixture run and no recorded live run. It is evidenced
      only by CI (`os-wheel`, `os-unit`, `native-inference`), so it is **NOT RUN: an explicit gap**.
    * Record the conflicting current labels as gaps:
      * the `site/facts.py` platform row says "fixture, live" for native Windows
      * `docs/platforms.md`'s present-tense "runs on … Windows"
      * the version cited by `docs/releases/v1.2.0.md` for its GX10 check, where the run README says 1.1.0
  * Add an **API endpoint support inventory** section to `docs/site-claims.md`, covering Chat Completions,
    Responses and Messages.
    * Make one row per route × method × feature:
      * `POST /v1/chat/completions`: plain, streamed, tools, images, `json_schema`
      * `POST /v1/responses`: stateless subset, streamed, function tools
      * `store`/`previous_response_id` and `GET`/`DELETE /v1/responses/{id}`: default off, and with the opt-in
        store
      * `/v1/responses/{id}/cancel` and `/input_items`
      * `POST /v1/messages`: plain, streamed, `tool_use` round trip, image
      * `/v1/messages/count_tokens` and `/v1/messages/batches`
      * legacy `/v1/completions`
    * Columns: route and method | feature | current behaviour at `b5fa190` (HTTP status and error `code`, read
      from the handler in `server.py`) | fixture evidence (node ids asserting that status or shape) | live
      evidence (path and the ModelSaar version it ran) | status (`fixture` / `live` / NOT RUN) | note.
    * Then list every API-support sentence in the sources above, including every sentence that mentions `501`
      or says a protocol is unsupported or missing. Map each one to an inventory row, and record whether it
      matches current behaviour.
    * **Known state from the WO 0.7 survey, to be confirmed:**
      * Rendered site source has no blanket "Responses/Messages return 501" claim. Commit `cc6bae1` removed it,
        and `STALE_CLAIMS` bans that phrasing.
      * The remaining `501` mentions concern specific sub-routes: `count_tokens`, batches, `cancel`,
        `input_items`, and stored Responses while the store is off by default.
      * `docs/clients/sdk-protocols.md:23` says "there is no response store", which contradicts the opt-in store
        (`responses_store.py`, `docs/protocols.md:36`, how-it-works line 108). This is a stale statement.
      * The live API evidence (`2026-12-05-gx10-0.2.0-canary`, SDK check) was recorded at 0.2.0. It is `live` at
        0.2.0 only, and does not establish 1.2.0.
      * Whether the public site still shows older 501 messaging is NOT RUN / unverified (see WO 1.4).
* **Non-goals:**
  * changing any page copy, code or test
  * deciding new wording (WO 1.4)
  * running anything on Windows or Linux hosts
  * calling any real backend or SDK against a live endpoint
* **Acceptance criteria:**
  * Every claim-bearing sentence in the listed sources is covered.
  * Every row's status is exactly `fixture`, `live` or `NOT RUN`. No other status value, including `CI-only`,
    appears in the status column.
  * Every `fixture` row cites a test node id that exists (`$V/bin/pytest --collect-only -q <ids>` exits 0) and
    passed in the validated baseline run. The failure and skip lists of that run name none of them.
  * Every `live` row cites a path that exists and that records the claimed outcome.
  * Every claim backed only by a CI job is NOT RUN, with the job named in its note.
  * Every NOT RUN claim is listed in a final "gaps" table. WO 1.4 must either label the claim visibly as
    NOT RUN on its page or remove it.
  * `docs/roadmap.md`'s 1.1.0 error is recorded as a gap.
  * The platform matrix covers Windows, macOS and Linux.
    * Every row names a version or commit.
    * No row is `fixture` or `live` on CI evidence alone.
    * Native Windows is NOT RUN, listed as a gap, unless a passing local fixture run on Windows or a recorded
      live run is cited.
    * Every platform claim in `site/facts.py`, `site/content/*.html` and `docs/platforms.md` maps to a matrix
      row.
  * The API inventory covers every route registered in `server.py` under `/v1/chat/completions`,
    `/v1/responses*` and `/v1/messages*`, plus legacy `/v1/completions`.
    * Each row's current behaviour cites its handler.
    * A row is `fixture` only when a passing test asserts that status code or response shape.
    * A stated `501`, or a stated "unsupported", with no test asserting it is NOT RUN and listed as a gap.
    * Every API-support sentence found by the commands below maps to a row. Every sentence that contradicts
      current behaviour, such as "no response store", is listed as a gap for WO 1.4.
* **Commands:**
  * the standard gate
  * `$V/bin/pytest --collect-only -q <every cited node id>`
  * `test -e` for every cited path, via a short loop shown in the report
  * `grep -nE 'Route\("/v1/(chat/completions|responses|messages|completions)' src/modelsaar/server.py`
  * `grep -rniE "\b501\b|not implemented|does not implement|no response store|unsupported_protocol" site/content site/facts.py site/components.py site/static README.md docs/protocols.md docs/clients`
  * `$V/bin/pytest -rs tests/test_protocol_translations.py tests/test_responses_store.py` (confirms the cited
    protocol fixtures pass at the branch tip)
* **Evidence:**
  * counts of claims by status (`fixture`, `live`, NOT RUN), with NOT RUN split by note (CI-only or no evidence)
  * the collect-only output summary
  * the gaps table
  * the API inventory table
  * the route-table grep output
  * the 501 and "unsupported" sentence grep, with each hit mapped to a row
  * the protocol test pass counts
* **Commit gate:** after validation, commit `docs/site-claims.md` only. Subject: `Map every website claim to its evidence`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 1.2: Correct the roadmap's release fact and add a version-consistency check

* **Read first:**
  * `docs/roadmap.md` (keep R1–R5 text unchanged)
  * `site/facts.py` (`SOURCE_VERSION`, `PYPI_VERSION`, `STABLE_TAG`)
  * `src/modelsaar/__init__.py`, `pyproject.toml`
  * `site/check_site.py`, `tests/test_units.py`
* **Objective:**
  * Change only the "Current release" line in `docs/roadmap.md` to 1.2.0 (link `releases/v1.2.0.md`).
  * Add a fixture test, `tests/test_release_facts.py`, asserting all of these:
    * `pyproject.toml` version == `__version__`
    * `facts.PYPI_VERSION` == the version named in the roadmap's "Current release" line
    * `docs/releases/v<PYPI_VERSION>.md` exists
    * `STABLE_TAG == "v" + PYPI_VERSION`
* **Non-goals:**
  * rewording R1–R5
  * changing the tag pin `2dc41e7` or `INSTALL_SHA`
  * editing release notes
* **Acceptance criteria:**
  * The new test fails on `b5fa190`'s roadmap. Show this by running it against `git show b5fa190:docs/roadmap.md`
    through a temp copy or a parametrised fixture.
  * The new test passes after the fix.
  * The roadmap diff is one line.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_release_facts.py`
  * the standard gate
* **Evidence:**
  * fail-before / pass-after output
  * `git diff docs/roadmap.md`
* **Commit gate:** one commit. Subject: `Correct the roadmap's current release and guard it with a test`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 1.3: Make site claims checkable at build time

* **Read first:**
  * `site/check_site.py`, `site/facts.py`, `site/build.py`
  * `docs/site-claims.md` (from WO 1.1)
* **Objective:**
  * Add a machine-readable claim registry, `site/claims.json`. It holds an id, a page, a status, and evidence
    paths and node ids.
  * Extend `check_site.py` to fail when:
    * a cited evidence path is missing
    * a claim marked `fixture` cites no test node id
    * a page carries `data-claim="<id>"` with no registry entry
  * NOT RUN claims must render a visible "NOT RUN" label.
* **Non-goals:**
  * rewriting copy (WO 1.4)
  * running the site build if `markdown` is not authorised
* **Acceptance criteria:**
  * A unit test, `tests/test_site_claims.py`, exercises the registry validator on good and bad fixtures without
    needing `markdown`.
  * The registry covers every row of `docs/site-claims.md`.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_site_claims.py`
  * the standard gate
  * `$V/bin/python site/build.py && $V/bin/python site/check_site.py`, **only if** installing `markdown` into
    the external venv is authorised; otherwise report NOT RUN
* **Evidence:**
  * validator test output
  * `check_site.py` output, or NOT RUN with the reason
* **Commit gate:** one commit. Subject: `Validate site claims against a registry at build time`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 1.4: Outcome-focused copy for the v1.2.0 site

* **Read first:**
  * `site/content/home.html`, `get-started.html`, `how-it-works.html`, `integrations.html`
  * `site/facts.py` (`TAGLINE*`, `SOURCE_ADDS`)
  * `site/claims.json`, `docs/site-claims.md`
  * `site/launch/*.md`: brand, show-hn, linkedin, launch-article, x-thread, video-script, paid-search-plan
  * `site/check_site.py`, especially `STALE_CLAIMS` and `DATED_HISTORY` near lines 227–245
  * `site/build.py` (which `site/` inputs are rendered)
  * the platform matrix in `docs/site-claims.md` (WO 1.1)
  * `docs/platforms.md`
  * `site/content/get-started.html` (Windows section near lines 13 and 27–28), `site/content/home.html` (Windows
    notes near lines 11 and 79)
  * the API endpoint inventory in `docs/site-claims.md` (WO 1.1)
  * the API statements:
    * `site/content/how-it-works.html` (near lines 107–113), `site/content/integrations.html` (near lines 42
      and 51)
    * `site/facts.py` `Interface` rows (near lines 154–156), `site/static/llms.txt` (near lines 34 and 53)
    * `README.md` (near lines 55, 251–253 and 383)
    * `docs/protocols.md` (near lines 36–37 and 174), `docs/clients/sdk-protocols.md` (near lines 20–24 and 44)
* **Known state at `b5fa190` (WO 0.4 survey):**
  * The banner exists in two known wordings:
    * "Development preview — no stable release yet", as specified in WO 0.4
    * "Development preview — open source, no stable release yet", as observed in the stale external snapshot
      below
  * Neither wording is in `site/content/`,
    `site/facts.py`, `site/components.py`, `site/static/` or `site/assets/`.
  * It is also not in the stale local `site/dist/`.
  * `STALE_CLAIMS` already bans "no stable release" in built pages, but not "development preview".
  * Present-tense "development preview" status lines remain in the unbuilt launch drafts under `site/launch/`.
  * The observed variant was last present in tracked source before commit `6f5d285`
    (`git log -S"open source, no stable release yet"` → `6f5d285`, `329ff11`).
  * **Stale external evidence (WO 0.5 cross-check):**
    * A read-only web result for https://modelsaar.com/ showed the homepage line "Development preview — open
      source, no stable release yet" (line 12 of the result).
    * That result says the page was crawled last month (November 2026). It is a **stale snapshot**, not a check
      of the current deployment, so it neither proves nor disproves what the site serves today.
  * **The current public deployment is NOT RUN / unverified.** No current fetch of the live site was made in
    this run.
  * Fixing the live website means publishing a new site build (`site/publish_pages.py build` and pushing
    `gh-pages`). That needs the user's later publication approval and is **outside this run**. Phase 1 fixes
    and guards source and local build output only.
* **Objective:**
  * Rewrite the hero and the first section of each page around outcomes the user gets: one address for all
    apps; the right model per request; tool turns that stay on one model; local by default; a decision you can
    inspect.
  * Use only registry claims, each tagged with `data-claim`.
  * Remove anything unsupported, or label it NOT RUN.
  * **Remove the stale banner.** Ensure both banner wordings ("Development preview — no stable release yet" and
    "Development preview — open source, no stable release yet") and every
    present-tense "development preview" status are gone from all site source, built pages, `llms.txt` and the
    installer, stating the current status as 1.2.0 stable from `facts.py`.
  * In the `site/launch/` drafts, replace present-tense status lines with the current status, or mark them
    explicitly as dated history (for example "At the time of writing (October 2026) …"). Do not silently delete
    them.
  * **Add the check:**
    * Add "development preview — no stable release yet" and "development preview — open source, no stable
      release yet" to `STALE_CLAIMS` in `site/check_site.py`, so the built output is checked. Include each
      wording's en-dash and hyphen variants, plus the bare phrase "development preview".
    * Make the detector match the pattern `development preview\s*[—–-]\s*(open source,\s*)?no stable release yet`
      after whitespace normalisation, so both known wordings and their dash variants are caught.
    * Add a fixture test, `tests/test_site_stale_phrases.py`. It scans every text file under `site/` except
      `site/dist/`, case-insensitively and normalising whitespace and dash variants, and fails if either
      banner wording appears anywhere.
    * In the same test, fail if "development preview" appears in rendered sources: `site/content/`,
      `site/facts.py`, `site/components.py`, `site/static/`, `site/assets/`.
    * Also scan the launch drafts, allowing only lines that are explicitly dated history.
  * **Native platform support copy.**
    * Rewrite the platform statements on the site (get-started "Before you start", the Windows section, the home
      page's Windows notes), in `site/facts.py`'s `Platform` support-matrix rows and in `docs/platforms.md`, so
      that each one states exactly its WO 1.1 matrix row.
    * Name native support for an OS only for a `fixture` or `live` row, and give the version the evidence was
      recorded at.
    * Native Windows is shown as **NOT RUN**: say the wheel install path exists and is exercised by CI (as a
      note), and that no local or recorded live run backs it for 1.2.0.
    * Keep the Windows install instructions, labelled accordingly. Do not remove a working path; label its
      evidence honestly.
    * Add the platform rows to `site/claims.json` so that `check_site.py` (WO 1.3) rejects a platform claim
      whose page status is higher than its registry status.
  * **API support copy (remove outdated 501 messaging).**
    * Correct every site-facing and README-facing statement about Chat Completions, Responses and Messages so it
      matches the verified v1.2.0 behaviour in the WO 1.1 inventory. This covers `site/content`, `site/facts.py`,
      `site/components.py`, `llms.txt`, `README.md`, and the docs pages the site renders: `docs/protocols.md`
      and `docs/clients/*.md`.
    * Remove or reword any statement that Responses or Messages return `501`, are not implemented, or lack a
      response store. That includes `docs/clients/sdk-protocols.md`'s "there is no response store".
    * Keep a `501` statement only for the specific sub-routes whose inventory row is `fixture`, with a passing
      test asserting the 501.
    * State support for each endpoint and feature only at its inventory status. Write `fixture` claims plainly.
      Name the version on `live` claims (for example "run live at 0.2.0"). Label NOT RUN claims visibly.
    * Tag every changed sentence with its registry id: `data-claim` in HTML, a registry reference for Markdown and
      `facts.py`.
    * Add "there is no response store" to `STALE_CLAIMS`, keeping the existing protocol entries.
    * Extend `tests/test_site_stale_phrases.py` to fail on blanket protocol-501 phrasing and on "no response
      store" in the rendered sources, `README.md`, `docs/protocols.md` and `docs/clients/`. Dated history is
      exempt: `CHANGELOG.md`, `docs/releases/`, `docs/progress.md`.
* **Non-goals:**
  * new features
  * benchmark numbers beyond those already read from `docs/live-runs/` at build time
  * design or CSS changes beyond what new copy needs
  * publishing the site
  * fetching the live site without authorisation
  * running ModelSaar on Windows or Linux hosts to create new platform evidence (the user's decision)
* **Acceptance criteria:**
  * Every changed sentence maps to a registry id.
  * No claim of cloud, tray, Homebrew, winget or new client support appears before its phase delivers it.
  * The copy states local-only as the default.
  * `tests/test_site_stale_phrases.py` passes on the branch.
  * The test's detector is proven by test cases that feed it in-memory files and assert that each one fails.
    The cases cover both wordings ("Development preview — no stable release yet" and "Development preview —
    open source, no stable release yet"), each in its em-dash, en-dash and hyphen variant. Real files are never
    modified for this.
  * `grep -rniE "development preview" site --exclude-dir=dist` returns only dated-history lines in
    `site/launch/`, each named in the report.
  * `grep -rniE "development preview\s*[—–-]\s*(open source,\s*)?no stable release yet" site --exclude-dir=dist` returns
    nothing.
  * If the site build is authorised: after `site/build.py`, `check_site.py` passes, and
    `grep -rniE "development preview" site/dist` returns nothing. If the build is not authorised, the
    built-output criteria are reported **NOT RUN**.
  * `check_site.py` passes, or is NOT RUN.
  * Every platform statement in `site/content/*.html`, `site/facts.py` and `docs/platforms.md` carries a
    `data-claim` id, or a registry reference for non-HTML sources, matching a WO 1.1 matrix row. Its displayed
    status is not higher than the row's.
  * The native-Windows `Platform` row in `site/facts.py` no longer says "fixture, live" on CI evidence. It
    shows NOT RUN, with the CI jobs in its note.
  * A fixture test in `tests/test_site_claims.py` asserts that no `Platform` row in `site/facts.py` has
    `fixture` or `live` evidence unless the registry row for that platform has that status.
  * **API statements:**
    * Every Chat Completions, Responses or Messages statement in the listed sources maps to a registry id
      backed by a WO 1.1 inventory row.
    * No sentence claims support above its row's status.
    * Every remaining mention of `501` maps to a row whose current behaviour is 501 and whose evidence is a
      passing fixture.
  * `grep -rniE "no response store|(responses|messages)[^.]{0,40}\b501\b|explicit 501" site/content site/facts.py site/components.py site/static README.md docs/protocols.md docs/clients`
    returns only sub-route lines that are mapped to `fixture` rows, each named in the report.
  * `tests/test_site_stale_phrases.py` includes in-memory detector cases proving that blanket protocol-501
    phrasing and "there is no response store" fail.
  * The protocol fixtures cited by the inventory still pass:
    `$V/bin/pytest -rs tests/test_protocol_translations.py tests/test_responses_store.py`.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_site_stale_phrases.py tests/test_site_claims.py`
  * `$V/bin/pytest -rs tests/test_protocol_translations.py tests/test_responses_store.py`
  * `grep -rniE "no response store|(responses|messages)[^.]{0,40}\b501\b|explicit 501" site/content site/facts.py site/components.py site/static README.md docs/protocols.md docs/clients`
  * `grep -niE "windows" site/content/*.html site/facts.py docs/platforms.md` (each hit is mapped in the report)
  * `grep -rniE "development preview" site --exclude-dir=dist`
  * `grep -rniE "development preview\s*[—–-]\s*(open source,\s*)?no stable release yet" site --exclude-dir=dist; echo "exit=$?"`
    (expect exit=1)
  * the site build and check, plus `grep -rniE "development preview" site/dist; echo "exit=$?"` (expect
    exit=1), if authorised
  * the standard gate
  * `grep -n 'data-claim' site/content/*.html | wc -l`
* **Evidence:**
  * a before/after excerpt per page
  * the list of claim ids per page
  * the stale-phrase test output, including the detector cases
  * both grep results with exit codes
  * the built-output grep result, or NOT RUN
  * the list of launch-draft lines kept as dated history
  * the platform statements before and after, each with its matrix row and status
  * the API statements before and after, each with its inventory row, registry id and status
  * the 501 grep output, with each remaining hit mapped
* **Commit gate:**
  * First, one commit for the banner removal and its check (`site/check_site.py`,
    `tests/test_site_stale_phrases.py`, and the affected `site/` sources). Subject:
    `Remove the stale development-preview banner and guard against it`.
  * Second, one commit for the platform statements (`site/facts.py`, `docs/platforms.md`, the affected pages,
    and the `site/claims.json` and `tests/test_site_claims.py` additions). Subject:
    `Label native platform support by its recorded evidence`.
  * Third, one commit for the API statements (the affected site, README and docs sources, `site/check_site.py`,
    `tests/test_site_stale_phrases.py` and `site/claims.json`). Subject:
    `Align API support statements with verified endpoint behaviour`.
  * Then one commit per page, or one commit for all pages if the orchestrator prefers. Subject:
    `Rewrite the home page around verified outcomes` (and the matching subject for each other page).
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 1.5: Strict locality, audited end to end

* **Read first:**
  * `src/modelsaar/config.py` (`SecurityConfig`, `allowed_backend_hosts`, `McpTool` loopback check)
  * `src/modelsaar/routing/eligibility.py`, `routing/router.py` (tokenizer, classifier)
  * `src/modelsaar/probes.py`, `hosted_tools.py`, `pipelines.py` (layout `locality`)
  * `server.py` lines near 1536 and 2462
  * `tests/test_hardening_2026_10_11.py` (`test_local_only_sends_no_message_text_to_remote_tokenizer`)
  * `docs/privacy.md`
* **Objective:**
  * Enumerate every outbound path: inference, tokenize, classifier, probe, judge, layout, OCR, hosted tools,
    media fetch, pulls and discovery.
  * For each path, prove with a fixture test that under `local_only` no request reaches a non-local host.
  * Add regression tests only where coverage is missing. Fix code only if a test exposes a leak.
* **Non-goals:**
  * the cloud-burst mode (Phase 4)
  * changing defaults
* **Acceptance criteria:**
  * There is a table in the report and in `docs/privacy.md`: path → enforcing code → test node id.
  * Each new test fails when its guard is removed. Demonstrate this with a temporary local patch that is not
    committed, and include its output.
* **Commands:**
  * `$V/bin/pytest -rs -k "local_only or locality"`
  * the standard gate
* **Evidence:**
  * the path table
  * new test ids
  * mutation-check output
* **Commit gate:** one commit for tests and docs, plus a separate commit for each code fix if any. Subject:
  `Prove local-only mode on every outbound path`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 1.6: Decision transparency in the admin console

* **Read first:**
  * `src/modelsaar/admin_console.py` (`summarize`, `explain`, `_cand_view`, `list_requests`)
  * `src/modelsaar/static/console.js`, `console.html`
  * `routing/decision.py`, `routing/eligibility.py` (`Exclusion` reasons and remedies)
  * `tests/test_admin_console.py`, `docs/admin-console.md`
* **Objective:**
  * In the request explanation, show for every excluded candidate its blockers and remedies verbatim.
  * Show `failover_allowed`, `failover_note` and the pin reason (tool round trip, continuation or session).
  * Show the locality mode and each candidate's locality.
  * Show the evidence kind behind each capability: probe, operator, catalogue or unknown.
  * The data comes only from the stored decision record.
* **Non-goals:**
  * changing routing
  * storing new content
  * redesigning the console
* **Acceptance criteria:**
  * New tests in `tests/test_admin_console.py` assert that the fields appear in the `explain()` output for:
    * a tool follow-up (`failover_allowed=false`)
    * a 422 with blockers
    * a locality exclusion
  * A canary string sent in the request body never appears in `/admin/requests` or `/admin/explain` responses.
  * Browser tests stay as they are (19 skips locally, NOT RUN).
* **Commands:**
  * `$V/bin/pytest -rs tests/test_admin_console.py`
  * the standard gate
* **Evidence:**
  * test output
  * an excerpt of the JSON for the three cases, with no prompt text
* **Commit gate:** one commit. Subject: `Show blockers, remedies and pinning in request explanations`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 1.7: Build and check the site automatically for tagged releases

* **Read first:**
  * `.github/workflows/site.yml`, `.github/workflows/release.yml`
  * `site/publish_pages.py`, `site/README.md` ("Hosting and deployment")
  * `site/facts.py` (the "source tree versus the recorded release" comment)
* **Objective:**
  * Add a workflow, `.github/workflows/site-release.yml`, triggered by pushes of version tags. The trigger
    is a GitHub filter glob (`v[0-9]*.[0-9]*.[0-9]*`), not a regular expression, and is deliberately broad;
    a tag with a `-` suffix does not start the job. The workflow:
    * checks out the tag, with full history and without persisting credentials
    * before installing anything, verifies the candidate tag exactly: it must fully match
      `v(\d+)\.(\d+)\.(\d+)` (ASCII digits), and `tag == "v" + pyproject [project] version ==
      "v" + facts.SOURCE_VERSION` (the version in `src/modelsaar/__init__.py`)
    * verifies the recorded release: `facts.STABLE_TAG` and `facts.PYPI_VERSION` still describe the
      already-published release, so they must agree with each other (`STABLE_TAG == "v" + PYPI_VERSION`), and
      `STABLE_TAG` must be a stable tag equal to or earlier than the candidate, compared numerically
      (a later `STABLE_TAG` is refused)
    * builds production
    * runs `check_site.py`
    * uploads `site/dist` as an artifact
  * Why the recorded release may be earlier than the tag: the documented release sequence
    (`docs/release.md`, "Stable release `v0.2.0` (procedure of 2026-12-05)", the step table) pushes the tag at step 4 and updates `site/facts.py` (`STABLE_TAG`,
    `STABLE_COMMIT`, `PYPI_VERSION`, `INSTALL_SHA`) only at step 6, after the artifacts exist and were checked.
    The tagged commit therefore still records the previous release, as it did at every tag from `v0.3.0` to
    `v1.2.0`. In that state the build shows the release-in-progress note and `check_site.py` requires it. The
    workflow reads `site/facts.py` and never rewrites it: overlaying the candidate tag would make the site
    claim a release, a PyPI package and an installer pin that do not exist yet.
  * The workflow never pushes `gh-pages`: publication stays the manual `publish_pages.py build` step.
* **Non-goals:**
  * enabling automatic publication
  * changing `site.yml` triggers
  * running the workflow remotely
* **Acceptance criteria:**
  * The YAML parses (`yaml.safe_load`).
  * The workflow has `permissions: contents: read` and no `pages`, `id-token` or `contents: write` permission.
  * Actions are pinned by SHA like the existing workflows.
  * A fixture test, `tests/test_workflows.py`, asserts those properties.
  * The same test runs the tag check itself, taken from the workflow. It covers:
    * acceptance of a recorded release equal to or earlier than the candidate;
    * refusal of a later `STABLE_TAG`, with a numeric comparison (`v1.10.0` against `v1.9.0`);
    * refusal of tag, package and source version mismatches;
    * refusal of malformed tags that the trigger glob still lets through.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_workflows.py`
  * the standard gate
  * running the workflow on GitHub: **NOT RUN** (no push)
* **Evidence:**
  * test output
  * the workflow diff
* **Commit gate:** one commit. Subject: `Build and check the site for every stable tag`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 1.8: `--trust-loopback`: configuration and refusal rules

* **Read first:**
  * `src/modelsaar/cli.py` (`cmd_serve`, parser for `serve`)
  * `src/modelsaar/config.py` (`ServerConfig.host`, `SecurityConfig.allow_lan`, validator near line 1013)
  * `src/modelsaar/security.py` (`Auth`)
  * `src/modelsaar/localaddr.py`, `docs/installation.md`, `SECURITY.md`
* **Objective:**
  * Add `security.trust_loopback: bool = False` and `modelsaar serve --trust-loopback`, which sets it for that
    run.
    * The flag is applied to the loaded configuration, which is then validated again as a whole, so the
      refusals below apply to it too.
    * The file is not written, and `config_hash` stays the file's own.
    * An admin console settings change applied during that run keeps the flag live and does not write it to
      the file. `trust_loopback` is not an editable console setting.
  * Configuration validation (`Config._check`, which `load_config` and the run-only override both use) refuses
    the setting, naming the blocker and the remedy, unless all of these hold:
    * `server.host` is exactly `127.0.0.1`. `localhost`, `::1` and `0.0.0.0` are refused.
    * `allow_lan` is false.
    * No container marker is present. No single signal is reliable everywhere, so any one of these refuses:
      * `MODELSAAR_IN_CONTAINER=1` (the project's Dockerfile)
      * `/.dockerenv` (Docker)
      * `/run/.containerenv` (Podman)
      * `KUBERNETES_SERVICE_HOST` (every Kubernetes pod)
      * a non-empty `container` variable (systemd-nspawn, LXC, Podman)

      The detector is a module function that tests replace. A runtime that sets none of these is not
      detected; the documentation says so.
    * Refusal diagnostics give locations and messages only. They never quote the configuration's values;
      pydantic's own error text would quote them.
  * When the setting is on, `serve` prints a one-line warning that is accurate for this build:
    * the setting is on and limited to 127.0.0.1;
    * an API key is still required on every request, because the request path does not use the setting
      yet;
    * the admin key is always required.

    WO 1.9 changes the wording together with the behaviour: key checks relaxed for 127.0.0.1 peers on a
    single-user desktop.
* **Non-goals:**
  * the request-path behaviour (WO 1.9)
  * changing key generation
  * making trust-loopback the default
* **Acceptance criteria:**
  * Unit tests cover each refusal: `0.0.0.0`, LAN IP, `localhost`, `::1`, `allow_lan=true`.
  * A unit test covers acceptance at `127.0.0.1`.
  * The default remains false.
  * `serve` still requires the key files to exist. Trust-loopback relaxes checks per request; it does not
    remove the keys.
  * Unit tests cover each container marker, the run-only override (file and hash unchanged), the warning,
    the console keeping the run-only flag, and refusal diagnostics that do not echo an inline secret.
* **Commands:**
  * `$V/bin/pytest -rs -k trust_loopback`
  * the standard gate
* **Evidence:** test output listing each refusal message.
* **Commit gate:** one commit. Subject: `Add an opt-in trust-loopback setting limited to 127.0.0.1`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 1.9: `--trust-loopback`: request-path enforcement

* **Read first:**
  * `src/modelsaar/server.py` (`_require_caller` near line 199, admin guard near line 207, every
    `_require_caller` call site)
  * `src/modelsaar/security.py`, `src/modelsaar/admin_console.py` (`_admin`, `_guard_mutation`)
  * auth tests: `tests/test_acceptance.py`, `tests/test_decisions_endpoint.py`, `tests/test_review_regressions.py`,
    `tests/test_admin_console.py`
* **Objective:**
  * When `trust_loopback` is true and the TCP peer (`request.client.host`) is `127.0.0.1`, an API request
    without an `msk_` key is accepted as caller `loopback-trusted`.
  * Any other peer still needs a valid key.
  * `X-Forwarded-For` and similar headers are ignored.
  * Admin endpoints and the admin console **still require the admin key**.
  * Decision records carry `caller: "loopback-trusted"`.
* **Non-goals:**
  * per-user identity
  * changing admin authentication
  * proxy support
* **Acceptance criteria:**
  * Fixture tests show:
    * a keyless request from 127.0.0.1 with the flag on → 200
    * the same request with the flag off → 401
    * a forged `X-Forwarded-For: 127.0.0.1` from a non-loopback peer → 401. Simulate it through an ASGI scope
      `client` tuple.
    * an admin endpoint without the admin key → 403, even with the flag on
  * The decision record for the 200 case has the trusted caller and no prompt text.
* **Commands:**
  * `$V/bin/pytest -rs -k "trust_loopback or authentication"`
  * the standard gate
* **Evidence:**
  * test output
  * a decision-record excerpt
* **Commit gate:** one commit. Subject: `Accept keyless loopback callers only when trust-loopback is on`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 1.10: Homebrew formula template (unpublished)

* **Read first:**
  * `pyproject.toml` (dependencies, scripts)
  * `docs/installation.md`, `site/static/install.sh` (uv pin pattern)
  * `.github/workflows/release.yml`
* **Objective:**
  * Add `packaging/homebrew/modelsaar.rb.template`: a Python virtualenv formula with `@VERSION@`,
    `@SDIST_URL@`, `@SDIST_SHA256@` and resource placeholders.
  * Add `packaging/homebrew/README.md` explaining how a maintainer renders and tests it.
  * Add a renderer, `scripts/render_homebrew.py`, that reads the version and an sdist checksum given on the
    command line.
* **Non-goals:**
  * creating a tap
  * running `brew` against the real formula
  * any publication
* **Acceptance criteria:**
  * `tests/test_packaging_templates.py` renders the template with fixture values.
  * The test asserts there are no leftover placeholders, the version equals the package version, and the
    formula's `test do` block runs `modelsaar --version`.
  * Core dependencies are unchanged.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_packaging_templates.py`
  * the standard gate
  * `brew audit`: **NOT RUN** (no tap, no publication)
* **Evidence:**
  * test output
  * the rendered formula excerpt
* **Commit gate:** one commit. Subject: `Add an unpublished Homebrew formula template`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 1.11: winget manifest scaffolding (unpublished)

* **Read first:**
  * `packaging/homebrew/` (WO 1.10), `pyproject.toml`
  * `docs/installation.md` (Windows section)
  * `.github/workflows/ci.yml` (`os-wheel` Windows job)
* **Objective:**
  * Add `packaging/winget/` with version, installer and defaultLocale manifest templates (schema 1.6 or later;
    record the schema version used).
  * Add a README that states the open question: winget needs an installer artifact (MSI, MSIX or a portable
    exe) that ModelSaar does not produce today.
  * Add renderer support in `scripts/render_winget.py`.
* **Non-goals:**
  * building a Windows installer
  * submitting to `winget-pkgs`
* **Acceptance criteria:**
  * `tests/test_packaging_templates.py` renders the manifests and parses them as YAML.
  * The test asserts the required keys (`PackageIdentifier`, `PackageVersion`, `ManifestType`,
    `ManifestVersion`, `Installers`) and the version match.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_packaging_templates.py`
  * the standard gate
  * `winget validate`: **NOT RUN** (macOS host)
* **Evidence:**
  * test output
  * the README's open-question text
* **Commit gate:** one commit. Subject: `Scaffold winget manifests without publishing them`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 1.12: GitHub Release job in the release workflow

* **Read first:**
  * `.github/workflows/release.yml` (jobs `build`, `pypi`, `image`, `image-manifest`)
  * `docs/release.md`, `CHANGELOG.md`, `docs/releases/v1.2.0.md`
* **Objective:**
  * Add a job, `github-release`, that runs after `build` on stable tags only. It downloads the `dist` artifact,
    writes `SHA256SUMS`, and creates a **draft** GitHub Release with `gh release create --draft`. The body
    comes from `docs/releases/<tag>.md`.
  * The job has `permissions: contents: write` and needs nothing else.
  * Do not change the `pypi` or `image` jobs.
* **Non-goals:**
  * publishing a release
  * pushing a tag
  * running the workflow
* **Acceptance criteria:**
  * `tests/test_workflows.py` asserts all of these:
    * the job exists
    * it is guarded by `!contains(github.ref_name, '-')`
    * it depends on `build`
    * it uses `--draft`
    * actions are pinned by SHA
    * permissions are limited to `contents: write`
    * the existing jobs are byte-identical to `b5fa190`
* **Commands:**
  * `$V/bin/pytest -rs tests/test_workflows.py`
  * the standard gate
  * running the workflow on GitHub: **NOT RUN**
* **Evidence:**
  * test output
  * the workflow diff
* **Commit gate:** one commit. Subject: `Draft a GitHub Release with checksums for stable tags`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 1.13: Onboarding docs and Phase 1 closeout

* **Read first:**
  * `docs/installation.md`, `README.md` (install and first request)
  * `docs/site-claims.md`, `site/claims.json`
  * `docs/progress.md`, `PLAN.md`
* **Objective:**
  * Document trust-loopback (when to use it and when not to), the packaging templates (unpublished) and the
    release draft job in `docs/installation.md` and `docs/release.md`. Add each claim to the registry with its
    test ids.
  * Update `PLAN.md` §8 and add the Phase 1 entry to `docs/progress.md`.
* **Non-goals:**
  * new features
  * publishing the site
* **Acceptance criteria:**
  * The registry validator passes.
  * The full gate is green with the pass count ≥ 790 plus the new tests.
  * The skips are the same 32 baseline skips plus any explicitly justified new ones. A new skip needs the
    orchestrator's agreement.
* **Commands:**
  * the standard gate
  * the site build and check (if authorised)
* **Evidence:**
  * the Phase 1 report (PLAN.md §4)
  * final counts
  * the NOT RUN list
* **Commit gate:** one commit. Subject: `Document Phase 1 onboarding changes and record the phase`. Then stop
  for the phase review.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.
