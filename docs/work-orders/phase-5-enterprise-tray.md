# Phase 5: audit export and tray companion

Branch: `feat/phase-5-enterprise-tray`. Plan: [`PLAN.md`](../../PLAN.md) §5.

Standard gate: `V=/private/tmp/modelsaar-venv-b5fa190`; `$V/bin/ruff check src tests`; `$V/bin/pytest -rs`;
`git status --short --branch && git diff --stat`.

**Constraint for the whole phase:**
* Exports read only what the decision store already retains (`observability.retention_days`, default 7).
  They never reconstruct or invent history.
* Tray and UI dependencies live only in the optional extra `tray`.
* The companion has three features: gateway health (WO 5.6), a "Why Model X answered" feed from sanitised
  metadata only (WO 5.7), and one-click app setup that writes only after a preview and an explicit confirm
  (WO 5.8). Tests never stat, read or write a real app configuration path; they run under `tmp_path`
  with a write guard.
* A GUI run on a real desktop is **NOT RUN** unless the user records one.

Each order is limited to three attempts.

---

### WO 5.1: Audit export format and hash-chain specification (docs only)

* **Read first:**
  * `store.py` (`decisions` table, `save_decision`, retention)
  * `protocol/decisions.py`, `routing/decision.py` (record fields)
  * `admin_console.py` (`summarize`)
  * `docs/privacy.md`
* **Objective:** write `docs/audit-export.md`, specifying:
  * an allow-list projection of decision fields. Request id, timestamps, caller hash, requested model, chosen
    deployment, outcome, blockers and remedies, `failover_allowed`, `escalated_to_cloud`, redaction counts,
    spend and latency are included. Prompt, completion, tool arguments and reasoning are excluded.
  * canonical JSON: sorted keys, UTF-8, no insignificant whitespace
  * the chain: `hash_i = sha256(hash_{i-1} || canonical(record_i))`, with a genesis value derived from the export
    parameters
  * a CSV column order
  * a manifest containing the range, the count, the first and last hashes, the tool version, and the
    retained-window start
* **Non-goals:** code.
* **Acceptance criteria:**
  * Each projected field is justified.
  * Each excluded field class is listed.
  * The orchestrator approves the spec before WO 5.2.
* **Commands:** the standard gate.
* **Evidence:** the spec.
* **Commit gate:** one commit. Subject: `Specify the hash-chained audit export`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 5.2: `modelsaar audit export`

* **Read first:**
  * `docs/audit-export.md`
  * `store.py`, `cli.py` (parser structure, `decisions`)
  * `server.py` (admin routes and the admin guard)
* **Objective:**
  * Add `modelsaar audit export --from DATE --to DATE --format json|csv --out PATH`. It reads the store directly
    or through `GET /admin/audit/export` (admin key required).
  * The JSON and CSV outputs share one hash chain.
  * Add a manifest file.
  * When the requested range starts before the retained window, warn and say so in the manifest.
* **Non-goals:**
  * changing retention
  * streaming export to remote targets
* **Acceptance criteria:** tests cover:
  * range boundaries in UTC, inclusive start and exclusive end, documented
  * an empty range
  * JSON and CSV agreeing on hashes
  * the admin key being required on the endpoint
  * the manifest fields
  * a canary string sent in requests that is absent from every output byte
* **Commands:**
  * `$V/bin/pytest -rs -k audit_export`
  * the standard gate
* **Evidence:**
  * test output
  * a sample manifest built from fixture data
* **Commit gate:** one commit. Subject: `Export decision history as a hash-chained audit trail`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 5.3: `modelsaar audit verify` and tamper tests

* **Read first:** `docs/audit-export.md`, the WO 5.2 code.
* **Objective:** add `modelsaar audit verify PATH`, which recomputes the chain and checks it against the
  manifest. Exit 0 means intact; a non-zero exit names the first bad index and the kind of failure.
* **Non-goals:** signatures or keys (a possible later item, not in scope).
* **Acceptance criteria:**
  * Tests detect a modified field, a deleted row, an inserted row, reordered rows, a truncated tail and a
    manifest mismatch, for both JSON and CSV.
  * An intact export verifies.
* **Commands:**
  * `$V/bin/pytest -rs -k audit_verify`
  * the standard gate
* **Evidence:** the test output table.
* **Commit gate:** one commit. Subject: `Verify audit exports and detect tampering`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 5.4: Cross-cutting content-leak tests

* **Read first:**
  * `security.py`, `config.py` (`log_prompts`)
  * `store.py`, `admin_console.py`
  * the Phase 4 redaction module
  * `tests/conftest.py`
* **Objective:**
  * Add `tests/test_no_content_leak.py`. It sends requests containing unique canary strings through these
    paths:
    * chat, Responses and Messages
    * streaming
    * tools
    * an image with a text part
    * the burst path against the fixture cloud
    * redaction
  * Then assert the canaries are absent from the SQLite file bytes, captured logs at DEBUG level, the
    `/admin/*` responses and audit exports.
* **Non-goals:**
  * changing the `log_prompts=true` opt-in behaviour, apart from documenting it
* **Acceptance criteria:**
  * All paths are covered.
  * The test fails if a deliberate temporary leak is introduced. Demonstrate this with an uncommitted local
    patch.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_no_content_leak.py`
  * the standard gate
* **Evidence:**
  * test output
  * mutation-check output
* **Commit gate:** one commit. Subject: `Prove no request content reaches records, logs or exports`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 5.5: Tray companion design and core-isolation guard

* **Read first:**
  * `pyproject.toml` (extras, scripts)
  * `cli.py` (`status`)
  * `admin_console.py` (`health`, `summarize`, `explain`, `scrub_text`)
  * `clientconfig/__init__.py` (`CLIENTS`, `render`, `default_path`, `proposed_patch`, `apply_patch`,
    `_write_with_mode`)
  * `static/status.html`, `docs/admin-console.md`
  * `docs/audit-export.md` (the allow-list projection from WO 5.1)
* **Objective:**
  * Write `docs/tray.md`, designing a minimal companion with three features:
    * **(a) Gateway health.** It polls `GET /admin/status` on loopback and shows healthy, degraded or down
      (WO 5.6).
    * **(b) A live "Why Model X answered" feed.**
      * It shows the most recent decisions: chosen deployment, requested alias, task label, the top ranking
        reasons, the runner-up, counts of excluded candidates with their blocker kinds, pin or failover status
        (`failover_allowed`, `failover_note`), `escalated_to_cloud`, outcome and latency (WO 5.7).
      * It uses only sanitised decision metadata from the WO 5.1 allow-list projection: never prompt,
        completion, tool arguments, tool results or reasoning text.
      * Client-chosen strings (alias, session ids) are shown only through `scrub_text` or as hashes.
    * **(c) One-click app setup.** It configures a supported client app (WO 5.8). The flow is:
      1. pick a target app
      2. see a preview showing the target app, the exact file path, and a diff of the proposed change with the
         key masked
      3. deliberately confirm (Cancel is the default; no write without an explicit confirm action)
      4. apply locally through the existing mode-preserving `apply_patch` with a unique backup
      5. offer an undo that restores the backup
    * Menu items open the admin console and the status page in a browser, and there is a quit item.
  * It never displays or copies keys. It reads the admin key file only to authenticate its loopback calls.
    A key written into an app's config during setup is shown masked in the preview.
  * Add a `tray` extra (the order chooses the library and records the decision) and an entry point,
    `modelsaar-tray`.
  * Add `tests/test_core_isolation.py`, asserting that `import modelsaar` and `modelsaar --help` import no
    `tray`, `pii` or cloud SDK module, and that `[project].dependencies` equals the baseline five.
* **Non-goals:**
  * starting or stopping the gateway from the tray
  * notifications
  * auto-start installers
  * implementing the feed or setup (WO 5.7, WO 5.8)
* **Acceptance criteria:**
  * The isolation test passes.
  * The design states the platform matrix (macOS, Windows, Linux with AppIndicator) and labels each platform
    NOT RUN until exercised.
  * `docs/tray.md` lists the exact feed fields, each traced to the WO 5.1 projection, and the excluded content
    classes.
  * It also gives the setup flow as a state diagram (pick → preview → confirm or cancel → apply → undo
    available) and the rule that tests never stat, read or write a real app configuration path.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_core_isolation.py`
  * the standard gate
* **Evidence:** test output; the design doc.
* **Commit gate:** one commit. Subject: `Design the optional tray companion and guard the lean core`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 5.6: Tray companion implementation: gateway health (model layer tested headlessly)

* **Read first:** `docs/tray.md`, `security.py`, `config.py` (key paths).
* **Objective:**
  * Implement feature (a), gateway health. Implement `src/modelsaar/tray/` in two layers:
    * a pure model layer: a poll state machine with backoff, mapping status JSON to a state and a tooltip, and
      deciding which menu actions are enabled
    * a thin GUI adapter, imported only when the entry point runs
  * A missing extra prints the install remedy and exits non-zero.
* **Non-goals:** packaging the tray as an app bundle.
* **Acceptance criteria:**
  * Model-layer tests use a fake HTTP transport and cover the healthy, degraded, down, auth-failure and
    backoff states.
  * The entry point without the extra exits with the remedy message.
  * A GUI smoke test runs only where the extra is installed and is **NOT RUN** on CI unless the orchestrator
    adds it.
  * Adding it later must not weaken existing tests.
* **Commands:**
  * `$V/bin/pytest -rs -k tray`
  * the standard gate
* **Evidence:** test output.
* **Commit gate:** one commit. Subject: `Add a minimal optional tray companion`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 5.7: "Why Model X answered" feed (sanitised decision metadata only)

* **Read first:**
  * `docs/tray.md` (feed fields), `docs/audit-export.md` (projection)
  * the audit projection code from WO 5.2
  * `admin_console.py` (`summarize`, `explain`, `_cand_view`, `_tie_sentence`, `scrub_text`, `list_requests`)
  * `server.py` (admin routes and the admin guard)
  * `tests/test_admin_console.py`
* **Objective:**
  * Add an admin-key endpoint, `GET /admin/decisions/feed?since=<cursor>&limit=<n>`. It returns, newest first,
    one entry per decision with a one-line "Why <deployment> answered" sentence plus the structured fields
    listed in `docs/tray.md`.
  * Every field is produced from the WO 5.1 allow-list projection, reusing that code, not a second projection.
  * Add the tray feed view to the tray model layer: a bounded list (default 20), refreshed by poll, rendered as
    text.
* **Non-goals:**
  * showing any request or response content, even with `log_prompts=true`. The feed ignores that setting.
  * filters, search or export (the audit export covers export)
* **Acceptance criteria:** focused fixture tests in `tests/test_decision_feed.py` show:
  * **Feed privacy:** requests carrying unique canary strings go through chat, streaming, tools (arguments and
    results), an image with text, a reasoning field, and a client-chosen session id and alias. The canaries
    appear nowhere in the feed JSON or the rendered tray text. Session ids appear only hashed or scrubbed.
  * **Allow-list enforcement:** a decision record given an extra unknown field containing a canary does not
    leak it. The feed's key set equals the documented field list exactly.
  * **Behaviour:**
    * a pinned tool follow-up shows `failover_allowed=false` and its note
    * a 422 shows blocker kinds
    * the admin key is required (401/403 without it)
    * the cursor paging is stable
  * Tray model-layer tests render the feed from a fake transport.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_decision_feed.py`
  * `$V/bin/pytest -rs -k tray`
  * the standard gate
* **Evidence:**
  * test output
  * a feed JSON excerpt from fixture data with no content
* **Commit gate:** one commit. Subject: `Add a sanitised "why this model answered" decision feed`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 5.8: One-click app setup with preview and confirmation

* **Read first:**
  * `docs/tray.md` (setup flow)
  * `clientconfig/__init__.py` (`render`, `default_path`, `proposed_patch`, `apply_patch`, `_write_with_mode`,
    backup naming)
  * the Phase 3 client targets
  * `tests/test_units.py`, `tests/test_hardening_2026_10_11.py`
    (`test_apply_patch_preserves_mode_private_tmp_unique_backups`)
* **Objective:**
  * Add a setup controller to the tray model layer, using no GUI library, with the states
    `pick → preview → (confirm | cancel) → applied → (undo)`.
  * **Preview** returns the target app, the resolved config path, whether the file exists, and a unified diff
    of the proposed change with the API key masked.
  * **Apply** is reachable only from preview through an explicit `confirm()` call carrying the preview's
    token. A stale token, or a file changed since the preview, aborts and requires a new preview.
  * Apply uses the existing local, mode-preserving `apply_patch` with a unique backup and returns the backup
    path.
  * **Undo** restores that backup byte-for-byte.
  * Targets without a file patch (for example environment-variable clients) show copy-ready instructions only
    and write nothing.
  * The GUI adapter shows the preview and defaults focus to Cancel.
* **Non-goals:**
  * editing app configs outside `clientconfig`'s supported targets
  * remote or network actions
  * auto-applying without confirmation
  * restarting client apps
* **Acceptance criteria:** focused fixture tests in `tests/test_tray_setup.py`, with **real app configs never
  touched**, show:
  * **Isolation: tests never stat, read or write a real app configuration path.**
    * Every test sets `HOME`, `USERPROFILE`, `APPDATA`, `XDG_CONFIG_HOME` and `MODELSAAR_HOME` to directories
      under `tmp_path` before any `clientconfig` call, and passes explicit target paths under `tmp_path`.
    * Default-path resolution is checked by comparing path strings only (the resolved path starts with
      `tmp_path`). The test performs no filesystem call on a path outside `tmp_path`.
    * An autouse write guard rejects, with an assertion failure, any write-mode `open`, `os.replace`,
      `os.rename`, `os.chmod`, `os.remove`/`os.unlink`, `shutil.copy*`, `Path.write_text` or
      `Path.write_bytes` on a path that does not resolve under `tmp_path`.
    * There is no before/after comparison of real paths, and no test references a real home directory.
  * **Setup output:**
    * a golden preview per target (path, diff, masked key)
    * the full key never appears in the preview, logs or the returned result
    * instructions-only targets write nothing
  * **Confirmation:** apply without confirm is impossible through the API; a stale token aborts; cancel writes
    nothing.
  * **Guard proof:** an in-test case shows that the write guard raises when asked to write a path outside
    `tmp_path`. It uses a synthetic path string and does not touch that path.
  * **Reversibility:** after apply, the file mode is preserved and a backup exists. Undo restores the original
    bytes. A new file created by apply is removed by undo.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_tray_setup.py`
  * the standard gate
* **Evidence:**
  * test output
  * one golden preview excerpt with the key masked
* **Commit gate:** one commit. Subject: `Set up client apps from the tray after a confirmed preview`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 5.9: Phase 5 closeout and transformation summary

* **Read first:**
  * `docs/audit-export.md`, `docs/tray.md`, `docs/installation.md`
  * `site/claims.json`, `docs/progress.md`, `PLAN.md`
* **Objective:**
  * Document audit export, verification and the tray extra: health, the decision feed and app setup.
  * Register claims: feed privacy and setup behaviour are `fixture`. Tray real-desktop runs are **NOT RUN**
    unless recorded.
  * Update `PLAN.md` §8 to final status and add the `docs/progress.md` entry.
  * Deliver a cross-phase summary: test counts against the baseline (790 passed / 32 skipped), every NOT RUN
    item, and the items awaiting the user's decision (publication, live evaluation, real providers, real
    clients).
* **Non-goals:**
  * releasing or tagging
  * pushing
* **Acceptance criteria:**
  * The full gate is green.
  * The registry validator passes.
  * The final report is delivered.
* **Commands:**
  * the standard gate
  * the site check (if authorised)
* **Evidence:** the final report.
* **Commit gate:** one commit. Subject: `Document audit export and tray; record Phase 5`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.
