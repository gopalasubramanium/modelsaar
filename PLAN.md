# ModelSaar transformation plan (five phases)

Status: **authored 2026-12-06 (Work Order 0.3); Phase 1 complete, all 13 orders committed locally: WO 1.1 complete (`4b4f6dc`); WO 1.2
complete (`940a905`); WO 1.3 complete (`f7b2a26`); WO 1.4 complete (`47a59cc`, `7d597a2`, `2a6a28a`, `c16b2ea`);
WO 1.5 complete (`e59e952`, `f02bc86`, `f8cdbb3`, `2d471ab`); WO 1.6 complete (`ad697d2`); WO 1.7 complete
(`d33291d`); WO 1.8 complete (`4a36dfa`); WO 1.9 complete (`7b3e30c`); WO 1.10 complete (`80e5910`); WO 1.11
complete (`834858c`); WO 1.12 complete (`71407f8`); WO 1.13 complete (the local Phase 1 closeout commit, "Document
Phase 1 onboarding changes and record the phase", `2c7c15e`). Phase 2 in progress on `feat/phase-2-eval`, branched
from `2c7c15e`: WO 2.1 complete (`9692e26`); WO 2.2 complete (committed locally as "Add general chat and
strict JSON evaluation tasks"; not pushed); WO 2.3 complete (committed locally as "Add coding-with-tools
evaluation tasks with pinned follow-ups"; not pushed); WO 2.4 complete (committed locally as "Add synthetic vision
evaluation tasks"; not pushed); WO 2.5 complete (committed locally as "Add long-context evaluation tasks with
explicit budgets"; not pushed); WO 2.5a complete (committed locally as "Keep evaluator outcome details free of task and answer text"; not
pushed); WO 2.6 complete (committed locally as "Add offline research evaluation tasks with source checks"; not
pushed); WO 2.7 complete (committed locally as "Add seeded bootstrap intervals and latency percentiles"; not
pushed); WO 2.8 complete (committed locally as "Compare auto with the strongest single-model baseline"; not
pushed); WO 2.9 complete (committed locally as "Render reproducible Markdown and HTML evaluation reports"; not
pushed); WO 2.10 complete (committed locally as "Document the stratified evaluation suite and record Phase 2"; not
pushed); Phase 2 complete.** This file is the
authoritative execution plan for the five-phase transformation. The atomic work orders live in
[`docs/work-orders/`](docs/work-orders/).
A phase starts only when the orchestrator issues its first work order, and each work order runs only after
the previous one passes independent validation.

This plan is separate from the product roadmap in [`docs/roadmap.md`](docs/roadmap.md) (milestones R1–R5:
research receipts, replay, portable checks, session budgets, learning what to measure). That roadmap and its
history are not overwritten here. Where a phase touches the same area, the work order says so. Phase numbers
(1–5) and roadmap milestones (R1–R5) are different things and must not be confused in commits or docs.

## 1. Starting point (validated baseline)

| fact | value |
|---|---|
| Base commit | `main` at `b5fa190` ("Point the public installer and website to ModelSaar 1.2.0 (#70)"); no tracked diff |
| Released version | **1.2.0**. Tag `v1.2.0` → `2dc41e7`; PyPI 1.2.0; `site/facts.py` `INSTALL_SHA`/`STABLE_COMMIT` = `2dc41e7`. The published tag pin intentionally differs from HEAD `b5fa190`, which only updated the site and installer pointers after the tag. |
| Known doc defect | `docs/roadmap.md:3` says "Current release: 1.1.0". This is wrong: 1.2.0 is the package and site fact. Corrected in WO 1.2 without rewriting R1–R5. |
| Lint | `ruff check src tests`: passed (ruff 0.17.6) |
| Tests | `pytest -rs`: **790 passed, 32 skipped, 0 failed**, 354.71 s (independent validation; pytest 9.2.0, CPython 3.12.15) |
| Local skips (NOT RUN on this Mac) | 19 Playwright (`tests/test_admin_console_browser.py`), 7 isolation backend (`tests/test_evaluation.py` ×6, `tests/test_operator_workflows.py` ×1), 6 `onnx` optional extra (`tests/test_layout_onnx.py`). CI covers all three on Linux. |
| Frozen tests | `tests/independent_review_2026_10_11/` and `tests/independent_review_2026_10_12/` are kept byte-for-byte (checksums in their READMEs; excluded from ruff). **Never edit them.** |

## 2. Execution environment

* The checkout is in iCloud-synced `~/Documents`. macOS marks files in an in-repo `.venv` hidden, and CPython
  3.12 then skips the editable-install `.pth` file. **Run every test from the external venv
  `/private/tmp/modelsaar-venv-b5fa190`** (uv-managed CPython 3.12.15, `pip install -e '.[dev]'`). The in-repo
  `.venv` is left in place and must not be used for evidence.
* `/private/tmp` is cleared on reboot. If the venv is missing, recreate it with the same two commands, but only
  under an order that authorises it:
  `~/.local/share/uv/python/cpython-3.12-macos-aarch64-none/bin/python3.12 -m venv /private/tmp/modelsaar-venv-b5fa190`
  and `/private/tmp/modelsaar-venv-b5fa190/bin/python -m pip install -e '.[dev]'`.
* Standard gate, from the repo root:
  ```bash
  V=/private/tmp/modelsaar-venv-b5fa190
  $V/bin/ruff check src tests
  $V/bin/pytest -rs
  git status --short --branch && git diff --stat
  ```
* Extra tools some orders need (`markdown` for `site/build.py`; `pyyaml` is already a core dependency) are
  installed into the external venv only when the order explicitly authorises it. Otherwise the check is
  reported **NOT RUN**.
* The four untracked `.DS_Store` files (`./`, `docs/`, `src/`, `tests/`) belong to the user. Never stage, edit or delete
  them. Stage paths explicitly; never use `git add -A` or `git add .`.

## 3. Non-negotiable invariants (repeated in every atomic order)

1. **No content in records.** Logs, decision records and exports contain no prompt or completion text by
   default.
2. **Tri-state capabilities.** Capability values are `supported` / `unsupported` / `unknown`, and `unknown`
   never qualifies. An unserviceable request returns HTTP 422 naming its blockers and remedies. Images, tools
   and schemas are never silently dropped.
3. **Tool-turn affinity.** Tool follow-up turns stay pinned to the originating deployment with
   `failover_allowed=false`.
4. **Lean core.** Core dependencies stay lean (starlette, uvicorn, httpx, pydantic, pyyaml). Heavy PII, cloud
   and tray dependencies are optional extras.
5. **Evidence for claims.** Every site or docs claim is backed by passing fixture or live evidence, or is
   labelled **NOT RUN**.
6. **Tests are never weakened.** Never delete, skip or weaken tests or assertions to get green. Fix the code.
7. **One branch per phase.** Each phase has one feature branch. Commits are small and imperative, and made only
   after independent validation. No remote writes or pushes.

## 4. Process rules

* **Branch per phase:** `feat/phase-1-triage`, `feat/phase-2-eval`, `feat/phase-3-vram-clients`,
  `feat/phase-4-cloud-burst`, `feat/phase-5-enterprise-tray`. Each later branch starts from the previous phase's
  validated branch tip, or from `main` if the orchestrator merges first. That is the orchestrator's decision.
* **One atomic order at a time.** Read the named files first, do only the stated objective, run the stated
  commands, record the evidence, then stop and report. Do not commit until the orchestrator has validated the
  order. The commit gate in each order names the commit subject.
* **Commits:** imperative subject of 72 characters or fewer, reasoning in the body, and explicit paths only;
  the repository instructions require no attribution trailer. Record each material decision in
  `docs/progress.md` (CONTRIBUTING.md).
* **Three-attempt limit:** if the same atomic order fails its acceptance criteria three consecutive times
  (an attempt is one implementation followed by the gate), stop. Report the three failures with their exact
  output, and pause for the orchestrator. No fourth attempt without a new instruction.
* **Phase report:** after the last order of a phase, give a brief report: orders completed, commits, test
  counts versus the baseline, new NOT RUN items, and open risks.
* **Stop for the user's decision** before anything that needs credentials, real cloud API calls or egress to an
  inference provider, any GX10 access or change, publication (PyPI, GHCR, `gh-pages`, Homebrew tap, winget-pkgs
  pull request, GitHub Release), any push or remote write, or editing a frozen test suite.
* **Evidence:** each order's evidence goes into its report: commands, exit codes, pass/skip/fail counts, and
  relevant output excerpts without prompt text. Durable evidence that a docs or site claim depends on goes under
  `docs/live-runs/<date>-<topic>/` with a README. Unrun checks are written **NOT RUN** with the reason.
* **Claim status:** a site or docs claim has exactly one of three statuses.
  * `fixture`: a test that passed in the validated local gate.
  * `live`: a recorded run under `docs/live-runs/`.
  * **NOT RUN**: everything else.
  A claim backed only by a CI job is **NOT RUN**. "CI-only" may appear as a secondary note but never as a
  passing status.

## 5. Phases

### Phase 1: triage, site sync and onboarding (`docs/work-orders/phase-1-triage.md`)
Deliverables:
* An evidence map for every v1.2.0 site claim, with statuses `fixture` / `live` / NOT RUN only.
* Outcome-focused copy that only states mapped claims.
* Removal of the stale banner in both known wordings: "Development preview — no stable release yet" and
  "Development preview — open source, no stable release yet". Remove every present-tense "development preview"
  status as well. A check fails the build if either wording, or any present-tense variant, appears in site
  source or built output (WO 1.4).
* The live public site is out of scope for this run. A stale external snapshot of https://modelsaar.com/,
  crawled November 2026, still showed the "open source" wording. That is not a current check, and the current
  public deployment is **NOT RUN / unverified**. Fixing the live site requires publishing a new build, which
  needs the user's later publication approval.
* A truthful native-platform support matrix (Windows, macOS, Linux) in `docs/site-claims.md` (WO 1.1). Site
  copy and `site/facts.py` describe native OS support only where a row is `fixture` or `live` (WO 1.4).
  * Each row names the OS, architecture, scope (install, gateway, tests, real inference), the ModelSaar version
    or commit the evidence was recorded at, and its status.
  * Evidence recorded at an older version is labelled with that version. It does not establish 1.2.0 support
    unless the claim says so.
  * CI-only rows are NOT RUN.
  * Provisional matrix from the WO 0.6 survey, to be confirmed in WO 1.1:

    | platform | scope | evidence found at `b5fa190` | provisional status |
    |---|---|---|---|
    | macOS arm64 | full non-live test suite | validated local gate today, 1.2.0 tree (790 passed / 32 skipped) | `fixture` |
    | macOS arm64 | installer → gateway → real backend | `docs/live-runs/2026-10-11-installer/macos-arm64-uv.txt` (source of `91f9e6c`, pre-1.0) | `live` at that commit only; NOT RUN for 1.2.0 |
    | Linux x86_64 | installer → gateway (fixture backend) | `docs/live-runs/2026-10-11-installer/linux-*.txt` (pre-1.0) | `live` at that commit only; NOT RUN for 1.2.0 |
    | Linux arm64 (GX10) | gateway with real Ollama and clients | `docs/live-runs/2026-12-06-zimaos-clients/` says ModelSaar **1.1.0** | `live` for 1.1.0; 1.2.0 needs a version check (the v1.2.0 notes cite this run) |
    | Linux (CI) | unit suite, wheel e2e, installer, container | `ci.yml` jobs only | NOT RUN (note: CI-only) |
    | **native Windows** | wheel e2e, unit suite, llama.cpp inference | `ci.yml` `os-wheel`/`os-unit` and `native-inference.yml` only; no record under `docs/live-runs/`; the 2026-10-11 installer README says native Windows was not executed | **NOT RUN: an explicit gap** |
    | Windows WSL2 | installer | none | NOT RUN |

  * **Native Windows is a known gap.** `site/facts.py` currently labels its native-Windows row "fixture, live"
    on the strength of CI. Under this plan that is an overclaim: WO 1.4 relabels it NOT RUN with the CI jobs
    as a note. It stays NOT RUN until a passing local fixture run on Windows or a recorded live run exists.
    Neither can be produced on this Mac, and producing one is the user's decision.
* Removal of outdated 501 messaging for the Responses and Anthropic Messages APIs.
  * WO 1.1 inventories Chat Completions, Responses and Messages support: route, method and feature, current
    handler behaviour at `b5fa190`, fixture evidence, and live evidence with its version.
  * WO 1.4 corrects every site-facing and README-facing API statement to match that inventory. Each sentence is
    mapped to the registry. Support is never claimed without passing fixture or live evidence.
  * A `501` statement survives only for a specific sub-route (for example `count_tokens`, batches, `cancel`,
    `input_items`, stored Responses with the store off) whose 501 a passing fixture asserts.
  * Known stale item: `docs/clients/sdk-protocols.md` says "there is no response store", although an opt-in
    store exists.
* Strict locality verified end to end.
* Decision transparency in the admin console: blockers, remedies, failover pinning and locality.
* Site build automation for tagged releases (build and check only, no publication).
* Opt-in `--trust-loopback`, valid only for a 127.0.0.1 bind on a single-user desktop. `msk_` keys stay
  mandatory for every non-loopback bind and every non-loopback peer.
* Homebrew formula template, winget manifest scaffolding, and a GitHub Release workflow job. All three stay
  unpublished.

Exit criteria:
* Every site claim is mapped as `fixture` or `live`, or is labelled NOT RUN. CI-only evidence counts as NOT RUN.
* Both banner wordings are absent from site source, which a fixture test proves. They are also absent from
  built output, which `check_site.py` proves if the build is authorised; otherwise the build-output half is
  NOT RUN.
* The live public site stays NOT RUN / unverified until the user approves publication (outside this run).
* No site-facing or README-facing source describes Responses or Messages as returning 501, not implemented, or
  lacking a response store. Every remaining `501` mention maps to a sub-route row backed by a passing fixture.
* Every native-platform claim on the site, in `site/facts.py` and in `docs/platforms.md` matches a
  platform-matrix row. Native Windows is shown as NOT RUN unless new evidence exists. No page claims native
  support at a status higher than its row.
* `check_site.py` passes, or is NOT RUN because `markdown` is not authorised.
* New tests cover trust-loopback refusal and acceptance paths.
* The full gate is green.

### Phase 2: rigorous evaluation (`docs/work-orders/phase-2-eval.md`)
Deliverables:
* A stratified synthetic suite of at least 300 tasks across six strata: `general_chat`, `coding_with_tools`,
  `vision`, `strict_json`, `long_context` and `research`. Each stratum has at least 50 tasks, with calibration
  and test splits drawn from different template families.
* Realistic per-stratum token budgets.
* Seeded bootstrap 95% CIs, including a paired comparison against the strongest single-model baseline.
* Median and p95 latency, and the capability-violation rate.
* A reproducible Markdown and HTML report.

The existing `evaluation/fixtures/tasks.jsonl` (47 tasks) and its published results stay unchanged.

Exit criteria:
* A simulated run produces byte-stable reports.
* Statistics are unit-tested against known distributions.
* Live runs are NOT RUN (they need GX10, so stop for the user).

### Phase 3: VRAM awareness and agent clients (`docs/work-orders/phase-3-vram-clients.md`)
Deliverables:
* Configurable Ollama `keep_alive`, only where the inference path verifiably honours it.
* A tunable cold-load penalty, visible in decision records.
* `modelsaar client-config` targets for Claude Code (Anthropic Messages API), Cursor, Cline and OpenCode.
* Protocol tests for each target.

Exit criteria:
* Fixture tests cover keep_alive forwarding and the cold penalty, and show that pinned tool turns are unaffected.
* Every client config has a protocol test.
* Real-client runs are labelled NOT RUN unless the user records them.

### Phase 4: local-first with cloud burst (`docs/work-orders/phase-4-cloud-burst.md`)
Deliverables:
* `local_only` remains the default.
* An explicit opt-in mode, `local_first_burst`.
* Allow-listed cloud deployments, used only under this precise rule (ADR-002, WO 4.1 and WO 4.3).
  * Each local candidate is classified as one of four kinds:
    * **H (hard-ineligible):** a required capability is `unsupported` or `unknown`, or the context check fails.
    * **B (cannot meet the budget):** the candidate cannot serve within the request's **remaining**
      queue/latency budget, by a measured estimate or by an admission wait that actually reached the remaining
      budget. An unknown or unmeasured estimate is **not** B.
    * **O (otherwise excluded):** a health or circuit, memory-admission, operator-disable or non-cloud
      locality exclusion. **O is neither H nor B.**
    * **Q (qualifies):** none of the above.
  * Cloud may be considered only when every local candidate is H or B: all H, all B, or a mix of H and B with no
    Q and no O. The only other case is no local deployment at all (`no_local_candidate`).
  * In every other case there is no cloud:
    * one H plus another Q
    * one B (for example a timeout) plus another Q, after the remaining local candidates are re-evaluated
    * any O, including health, memory or disable-only exclusions
    * a dispatched-then-failed local request
  * Tool follow-ups, continuations and pinned sessions never escalate.
* Optional pre-dispatch PII redaction, with heavy engines as an extra.
* Hard daily and monthly spend caps and request caps.
* A provenance field, `escalated_to_cloud`.

Exit criteria:
* Fixture-only cloud backend; no real API calls or credentials.
* Tool follow-up turns, continuations and pinned sessions never escalate.
* Fixture cases cover every row of the ADR-002 case table, each asserting the fake cloud's request count and
  the per-candidate classification:
  * one H plus another Q → no cloud
  * one B (timeout) plus another Q → no cloud
  * all local candidates H (capability, or context) → cloud may be considered
  * all local candidates B → cloud may be considered
  * mixed H and B with no Q → cloud may be considered
  * health, memory or disable-only exclusions (O), alone or alongside H → no cloud
  * an unknown latency estimate (not B) → no cloud
  * a dispatched-then-failed local request → no cloud
* Cap exhaustion returns 422 with blockers and remedies.

### Phase 5: audit export and tray companion (`docs/work-orders/phase-5-enterprise-tray.md`)
Deliverables:
* Date-range audit export in JSON and CSV, with a SHA-256 hash chain and a `verify` command.
* An allow-list projection that excludes prompt text.
* A minimal cross-platform tray companion, behind an optional `tray` extra (tray and UI dependencies stay out
  of core), with three features:
  * **Gateway health:** healthy, degraded or down, polled from `/admin/status` on loopback.
  * **A live "Why Model X answered" feed:** built only from the sanitised decision metadata of the audit
    allow-list projection (chosen deployment, reasons, runner-up, blocker kinds, pin and failover status,
    escalation, outcome, latency). Never prompt, completion, tool or reasoning content, even when
    `log_prompts` is on.
  * **One-click app setup:** pick an app, preview the target app, file path and a masked diff, then confirm
    deliberately (Cancel is the default). It applies locally through the existing mode-preserving
    `apply_patch` with a backup, and offers undo.
  * Keys are never displayed or copied by the companion.
* The audit export deliverable above is unchanged.

Exit criteria:
* Tamper tests detect edits, deletions and reordering.
* Canary-string tests prove no content reaches the store, logs or exports.
* Feed privacy fixtures prove no canary content reaches the feed or its rendering, and the feed's fields equal
  the documented allow-list.
* Setup fixtures cover golden preview output, no write without confirm, stale-preview abort, mode-preserving
  apply and byte-exact undo. Tests never stat, read or write a real app configuration path: every path
  resolves under `tmp_path`, and an autouse write guard fails any write outside it.
* `import modelsaar` pulls in no tray, PII or cloud dependency.

## 6. Dependencies between phases

* Phase 1 WO 1.1 (claim map) feeds every later docs or site claim: each phase adds its claims to the same map.
* Phase 2's report format is reused by Phase 3 (cold-penalty comparison) and Phase 4 (burst versus local),
  in simulated mode.
* Phase 4's decision fields (`escalated_to_cloud`, spend) are inputs to Phase 5's audit projection.
* Phase 5's canary leak test covers the redaction path from Phase 4.

## 7. Known risks

| risk | mitigation |
|---|---|
| iCloud flags files hidden during long runs | external venv only; check `find $V -flags hidden \| wc -l` = 0 before evidence runs |
| Site build needs `markdown`, which is not in the `dev` extra | ask for authorisation to install it into the external venv; otherwise NOT RUN |
| Ollama's OpenAI-compatible layer may ignore `keep_alive` | WO 3.1 verifies against current Ollama docs and a fixture; if unverified, apply `keep_alive` via the native lifecycle call and label the claim |
| Cursor sends custom-model traffic through its own servers, so a 127.0.0.1 gateway may be unreachable | WO 3.6 documents this honestly and labels real use NOT RUN. WO 3.6 attempt 1: confirmed by Cursor's docs (routing) and staff forum answers (localhost/LAN unsupported, public HTTPS tunnel as workaround); the tunnel's exposure, Cursor-side prompt routing, and that key authentication protects a tunnelled gateway only while `security.trust_loopback` stays disabled are documented; no tunnel shipped; passed independent review; real use NOT RUN |
| Trust-loopback weakens authentication on shared machines | refuse unless host is exactly `127.0.0.1`, `allow_lan` is false and the peer is 127.0.0.1; admin endpoints still need the admin key; the decision record shows `caller=loopback-trusted` |
| Retention (`observability.retention_days`, default 7) limits the audit range | the export reports the retained window and flags requests outside it; it never fabricates history |

## 8. Status

| phase | branch | state |
|---|---|---|
| 1 | `feat/phase-1-triage` | complete: plan committed as `a1cf9f6`; WO 1.1 passed independent review, committed locally as `4b4f6dc`; WO 1.2 passed independent review, committed locally as `940a905`; WO 1.3 passed independent review, committed locally as `f7b2a26`; WO 1.4 passed independent review, committed locally as `47a59cc`, `7d597a2`, `2a6a28a`, `c16b2ea`; WO 1.5 as `e59e952`, `f02bc86`, `f8cdbb3`, `2d471ab`; WO 1.6 as `ad697d2`; WO 1.7 as `d33291d`; WO 1.8 as `4a36dfa`; WO 1.9 as `7b3e30c`; WO 1.10 as `80e5910`; WO 1.11 as `834858c`; WO 1.12 as `71407f8`; each passed independent review before its commit; WO 1.13 (onboarding docs and Phase 1 closeout) passed independent review, committed locally as the Phase 1 closeout commit "Document Phase 1 onboarding changes and record the phase" (`2c7c15e`); all 13 orders committed locally (see the Phase 1 report in `docs/progress.md`) (not pushed) |
| 2 | `feat/phase-2-eval` | complete: branched from the Phase 1 tip `2c7c15e`; WO 2.1 (suite 2 schema, strata and splits) passed independent review (focused 80 passed; collection 1173; full suite 1141 passed, 32 baseline skips), committed locally as `9692e26`; WO 2.2 (general_chat and strict_json tasks, 60 each, generated by `scripts/gen_suite2.py`) passed independent review (focused 97 passed; full suite 1158 passed, 32 baseline skips; generator `--check` exit 0), committed locally as "Add general chat and strict JSON evaluation tasks"; WO 2.3 (coding_with_tools: 60 tasks with a two-request follow-up path in the harness, pinned turn 2 checked in the harness) passed independent review (full suite 1202 passed, 32 baseline skips), committed locally as "Add coding-with-tools evaluation tasks with pinned follow-ups"; WO 2.4 (vision: 60 tasks with synthetic inline PNGs, value-free vision details in the harness) passed independent review (full suite 1229 passed, 32 baseline skips), committed locally as "Add synthetic vision evaluation tasks"; WO 2.5 (long_context: 60 tasks, 8k/16k/32k/64k estimate classes, budgets declared not applied, value-free details and a budget table in report conditions) passed independent review in attempt 1 of 3 (full suite: Claude 1251 passed, 32 skipped in 414.09s, run before the final validator error-message and assertion-only correction; independent 1251 passed, 32 skipped in 412.63s on the final corrected tree), committed locally as "Add long-context evaluation tasks with explicit budgets"; WO 2.5a (value-free evaluator outcome details; inserted after the WO 2.6 audit found raw scorer details in general_chat, strict_json, code_exec and legacy records) passed independent review in attempt 1 of 3 (full suite: Claude 1261 passed, 32 skipped in 414.43s; independent 1261 passed, 32 skipped in 414.67s), committed locally as "Keep evaluator outcome details free of task and answer text"; WO 2.6 (research: 60 tasks, 48 answerable and 12 unanswerable, `json_schema` answer and source checks, `abstained` and `research_outcomes`, guarded all-loopback no-network test) passed independent review in attempt 1 of 3 (full suite: Claude 1298 passed, 32 skipped in 415.91s; independent 1298 passed, 32 skipped in 418.04s, both on the final code and tests), committed locally as "Add offline research evaluation tasks with source checks"; WO 2.7 (standard-library `stats.py`: seeded percentile bootstrap, paired difference, stratified pooling with stated weights, linear/nearest-rank percentiles, Wilson violation rate; a `statistics` report block beside unchanged existing numbers) passed independent review in attempt 1 of 3 (full suite: Claude 1323 passed, 32 skipped in 425.89s; independent 1323 passed, 32 skipped in 422.48s, both on the final code and tests), committed locally as "Add seeded bootstrap intervals and latency percentiles"; WO 2.8 (calibration-selected strongest single-model baseline, paired bootstrap comparison per stratum and pooled with "not established" unless the CI excludes 0, fixed-fast second baseline, no-test-tuning record with config hashes, deterministic simulated config SHA-256) passed independent review in attempt 1 of 3 (full suite: Claude 1335 passed, 32 skipped in 432.20s; independent 1335 passed, 32 skipped in 429.94s, both on the final code and tests), committed locally as "Compare auto with the strongest single-model baseline"; WO 2.9 (reproducible Markdown and HTML report: `--suite suite2`, `--report-md`, `--report-html`; latency-decided policies and wall-clock or machine-specific values excluded and named in the report; two same-seed suite 2 CLI runs byte-identical, Markdown `75990f0a…635c`, HTML `dc59d826…cedd`; renderer deterministic for a fixed report projection, no universal fixed-seed guarantee since auto keeps a calib-p50 latency term, stable in a 7-run sample) passed independent review in attempt 1 of 3 (full suite: Claude 1342 passed, 32 skipped in 459.13s; independent 1342 passed, 32 skipped in 459.55s, both on the final code and tests), committed locally as "Render reproducible Markdown and HTML evaluation reports"; WO 2.10 (Phase 2 closeout: suite 2 commands documented, 13 claims EV01–EV13 registered, 11 fixture with simulated evidence only and 2 NOT RUN, the live suite 2 comparison NOT RUN pending the user's decision on a GX10 window; Phase 2 report in `docs/progress.md`) passed independent review in attempt 1 of 3 (final tree, independent: ruff passed; `gen_suite2.py --check` passed; focused 40 passed; full suite 1344 passed, 32 skipped in 457.24s; registry validator 441 entries, no errors; `git diff --check` clean; site build/check NOT RUN, `markdown` unavailable), committed locally as "Document the stratified evaluation suite and record Phase 2"; all 6 strata exist (360 tasks) and run in simulated mode through `modelsaar eval --suite suite2`; a live GX10 suite 2 evaluation and real per-stratum model accuracy NOT RUN (not pushed) |
| 3 | `feat/phase-3-vram-clients` | complete: all 9 orders committed locally (see the Phase 3 report in `docs/progress.md`); branched from the Phase 2 tip `b2cd3fb`; WO 3.1 (operator `keep_alive_s` for Ollama chat, managed Ollama backends only, applied after the answer by the native prompt-less `POST /api/generate` only after a fresh residency listing under the lifecycle lock and inside a reservation taken without queueing or eviction; path, sources checked 2026-12-07 and the design correction in `docs/clients/ollama.md`) passed independent review in attempt 1 of 3 (independent: ruff clean, `-k keep_alive` 36 passed, registry 441 entries with 0 errors, `git diff --check` clean, full suite 1379 passed, 32 skipped in 469.15s), committed locally as `07c5140` ("Let operators set Ollama keep_alive for inference"); WO 3.2 (`routing.cold_load_penalty`, 0 to 600000 ms, default 0: added to a non-resident candidate's load estimate in `residency_cost`, shown per candidate as `cold_load` with measured or estimate provenance; hard filters, pinned sessions, tool round trips and continuations unaffected) passed independent review in attempt 1 of 3 (independent, on the corrected tree: ruff clean, focused `-k 'cold or residency or load_aware'` 60 passed, 1372 deselected, claim/console tests 123 passed, `git diff --check` clean, full suite 1400 passed, 32 skipped in 471.62s, tree hash identical before and after; a docs wording correction in `docs/routing.md` before review: the 600000 ms ceiling is justified by matching `routing.load.min_gain_ms` and bounding operator configuration), committed locally as `8325989` ("Make the cold-load penalty tunable and visible"); WO 3.3 (residency and the pool memory budget recorded per candidate at decision time and explained by `modelsaar explain` and the console: resident set, budget and use with and without the choice, estimated load cost, whether the choice would evict; "unknown", never 0, where the runtime does not report; no new admission rule) passed independent review in attempt 1 of 3 on the exact corrected tree (review follow-up applied before it: an already-counted candidate of unknown size makes the use unknown; independent: ruff passed, `git diff --check` clean, focused `-k "memory or resident"` 8 passed, 91 deselected, claim/console/cold-load/auto-evict tests 169 passed, full suite 1408 passed, 32 skipped in 474.97s, `git diff` SHA-256 identical before and after; Claude's first full run had one failure in the existing timing-sensitive repeatability test in `test_eval_stats.py`, then 15/15 isolated passes and a passing full rerun, not proven unrelated), committed locally as `2b7f422` ("Explain residency and memory budget in each decision"); WO 3.4 (`modelsaar client-config claude-code`: `ANTHROPIC_BASE_URL` at the gateway root without `/v1`, `ANTHROPIC_AUTH_TOKEN`, and alias-valued model settings, by environment variables or merged into the `env` object of `~/.claude/settings.json`; sources on code.claude.com read 2026-12-08; key read from the key file at render time, masked in all printed output including `--apply` and `--dry-run`, written only into the settings file; existing backup and mode-preserving `--apply` rules) passed independent review in attempt 1 of 3 (independent: ruff passed, tracked and new-file whitespace checks clean, `-k 'client_config and claude'` 10 passed, 1440 deselected, claim/site/unit/hardening/new neighbour tests passed, full suite 1418 passed, 32 skipped in 475.94s, SHA-256 over `git diff` plus the two new files identical before and after), committed locally as `3506c6b` ("Add a Claude Code target to client-config"); WO 3.5 (fixture tests of Claude Code-shaped Anthropic Messages traffic: block system prompts, several tools and `tool_choice` forms, a streamed `tool_use` whose `tool_result` follow-up stays pinned with `failover_allowed=false` and gets `502` with no failover under an injected HTTP 500, image blocks, `thinking` fields, `count_tokens` kept as a typed `501`; every 400 refusal of an untranslated feature now carries `error.modelsaar.remedies`; documentation finding: Claude Code sends `thinking: {"type": "adaptive"}` for unrecognised model ids, which ModelSaar refuses) passed independent review in attempt 1 of 3 (independent: ruff passed, `git diff --check` clean, `tests/test_protocol_translations.py` 61 passed, registry 441 entries with 0 errors, full suite 1440 passed, 32 skipped in 487.48s, `git diff` SHA-256 identical before and after; orchestrator decision: keep refusing `thinking: {"type": "adaptive"}` with the typed 400 and remedy, the Claude Code alias compatibility risk stays open and NOT RUN; `count_tokens` stays the typed 501, real client behaviour NOT RUN), committed locally as `53b0d66` ("Cover Claude Code's Messages traffic with protocol tests"); WO 3.6 (`modelsaar client-config cursor`, text only: the base URL with `/v1`, a key placeholder with the key file's path, and the alias names; Cursor's official docs, now redirected from cursor.com/docs to docs.grok.com, say every request is routed through the vendor's servers and no longer document a base-URL field; Cursor staff answers on the official forum (2026-01-08 to 2026-05-25, accessed 2026-12-08) name "Override OpenAI Base URL", say custom-URL requests still go through Cursor's backend and localhost/LAN is unsupported, and give a public HTTPS tunnel as the workaround; the output and `docs/clients/cursor.md` explain that a tunnel exposes the gateway beyond the machine and sends prompts through Cursor, so it is not local-only, and that ordinary API-key authentication protects a tunnelled gateway only while `security.trust_loopback` stays disabled (the default), which is why the two must never be combined; exact UI, `/v1` suffix and custom-model behaviour unverified; no tunnel, no auth change) passed independent review in attempt 1 of 3 (final tree: ruff passed, `git diff --check` clean, `-k "client_config and cursor"` 7 passed, 1472 deselected, neighbour tests 71 passed, registry 441 entries with 0 errors, collection 1479, full suite 1447 passed, 32 skipped in 486.97s, SHA-256 over `git diff` plus the two new files `5269e53b2909f688e2241f246b9a66f98f0ed0aa58c257dafb8201bdd32bffc8` identical before and after; real Cursor use, any tunnel and the site build NOT RUN), committed locally as "Add a Cursor client-config target"; WO 3.7 (`modelsaar client-config cline`, text only: Cline's "OpenAI Compatible" provider, chosen after reading Cline's source because its docs do not state the wire format: `@ai-sdk/openai-compatible` with the configured base URL, streamed with usage, native API tools, tool results as `role: "tool"`; prints the base URL with `/v1`, a key placeholder with the key file's path, the model id and per-alias context window, image support and "Computer Use (tool/function calling)", where only a verified capability shows "yes"; the Anthropic provider not chosen because Cline applies prompt caching and reasoning signatures there and offers extended thinking, which the Messages translation records as advisory or refuses; protocol fixture tests replay Cline-shaped streamed tool turns and a pinned follow-up with an injected HTTP 500 and no failover; sources docs.cline.bot and github.com/cline/cline branch `main` read 2026-12-08, no commit pinned; whether the base URL needs `/v1` unverified; localhost reachability inferred) passed independent review in attempt 1 of 3 (review correction before approval: the per-alias tool column renamed to Cline's "Computer Use (tool/function calling)" label, unsupported and unknown both "no"; independent final check: ruff passed, whitespace checks clean, `-k "cline"` 12 passed; corrected tree: ruff passed, tracked and new-file whitespace checks clean, `-k "cline"` 12 passed, 1479 deselected, neighbour tests 114 passed, registry 441 entries with 0 errors, collection 1491, full suite 1459 passed, 32 skipped in 489.13s, SHA-256 over `git diff` plus the three new files `e4a14d2c4aadf97c58aa06c75fed49d65dd476bc5e2809eb2b924a788f395a2d` identical before and after; mutation checks 8 of 9 caught, the missed one equivalent, and a tenth for the renamed field caught; real Cline, Cline's Anthropic provider and the site build NOT RUN), committed locally as "Add a Cline target to client-config"; WO 3.8 (refresh of `client-config opencode` and `opencode-v2`: sources re-read 2026-12-08, where opencode.ai/v2/docs now redirects to opencode.ai/docs, which describes V2, and the config schema accepts both shapes and marks the V1 top-level `provider` key deprecated while the migration guide says the V1 format remains supported; every emitted key is still in the schema, so both emitted JSON configurations are byte-for-byte unchanged and `opencode-v2` is kept; only the source, date and explanatory text changed: V1 labelled deprecated but still supported, V2 recommended for new configs, the V1 Responses wording aligned with the guide (a subset exists, NOT RUN with OpenCode); a pinned schema subset fixture and OpenCode-shaped protocol fixture tests for streamed native tools and a pinned follow-up with no failover under an injected HTTP 500) passed independent review in attempt 1 of 3 (independent: `ruff check src tests` passed, `-k opencode` 11 passed, 1491 deselected, `git diff --check` clean, full suite 1470 passed, 32 skipped in 487.64s, exit 0, SHA-256 over the tracked diff plus the three new files `d73338beba9f6ffe6cdcb1c40549178f32b20201e3e66b8bc5a4443d2ed0a66c` identical before and after; eight-file scope checked, generated V1/V2 JSON confirmed unchanged and `opencode-v2` retained; Claude: mutation checks 10 of 10 caught, full suite 1470 passed, 32 skipped in 490.84s; no GX10 contact, no remote write), committed locally as "Refresh the OpenCode client target and its protocol tests"; collection 1502; WO 3.9 (Phase 3 closeout: claim rows VC01–VC11 registered as "WO 3.9 supplemental", eight fixture and three NOT RUN (VC04 a real Ollama `keep_alive` run, VC10 real use of Claude Code, Cursor and Cline and of OpenCode beyond the 2026-12-05 run, with Claude Code's adaptive-thinking risk stated, VC11 a Cursor-shaped protocol test); registry 441 to 452 rows; cited in `docs/lifecycle.md`, `docs/routing.md`, the four client guides and `/integrations/`; the integrations page, docs index, site build page list and `site/facts.py` client commands and support rows updated; `I03` kept NOT RUN; two existing registry assertions updated to the new exact values (452 rows; origins with "WO 3.9 supplemental"; exact VC01–VC11 set); one Phase 3 claim-coverage test appended; Phase 3 report in `docs/progress.md`) passed independent review in attempt 1 of 3 (review correction before approval: the integrations lede no longer implies a Cursor protocol test; it says the Claude Code, Cline and OpenCode configs are generated and their protocol shapes fixture-tested, that Cursor's config output is fixture-tested, and "NOT RUN: Cursor-shaped protocol testing" under VC11; independent, on the corrected tree: ruff passed, `git diff --check` clean, claim/site/stale-phrase tests 52 passed, full suite 1471 passed, 32 skipped in 490.60s, exit 0, `git diff` SHA-256 `0aaa4025393b166129b47e2dd3471c216b757f84937388088a23779db86285f` identical before and after; Claude: full suite 1471 passed, 32 skipped in 490.71s), committed locally as "Document client targets and VRAM controls; record Phase 3"; collection 1503; Phase 3 exit criterion "every client config has a protocol test" met for Claude Code, Cline and OpenCode and not for Cursor (VC11, NOT RUN); real Ollama, real Claude Code, real Cursor, real Cline, real OpenCode (beyond the recorded 2026-12-05 V2 run), real client and live hardware runs NOT RUN; site build and check NOT RUN (not pushed) |
| 4 | `feat/phase-4-cloud-burst` | complete locally: all 8 orders committed locally (see the Phase 4 report in `docs/progress.md`); branched from the Phase 3 tip ("Document client targets and VRAM controls; record Phase 3"); WO 4.1 (design record only: `docs/decisions/ADR-002-local-first-burst.md`, accepted; the work order's H/B/O/Q predicate and case table reproduced verbatim (42 lines) and the WO 4.3 case list verbatim (31 lines); stricter refinements in §3.1; refinement 7: a request naming a `cloud` deployment id directly is refused with `422 no_eligible_deployment`, an alias, including one whose members are all `cloud`, always goes through the predicate and considers only its own `cloud` members, a non-cloud alias member that is not registered or whose backend failed discovery or health counts in L as O, and `no_local_candidate` applies only when the alias names no local or `remote` member; the WO 4.3 case 9 fixture shape and companion assertions recorded; no code, configuration or test changed) passed independent review in attempt 1 of 3 (review correction before approval: the duplicated §3.3 intro fragment removed, and refinement 7 rewritten as above in place of the earlier all-cloud-alias refusal, which conflicted with case 9; independent: ruff passed, diff whitespace check passed, full loopback-enabled suite 1471 passed, 32 skipped in 490.53s, exit 0, SHA-256 over `git diff` plus the ADR `fe2aa48b302c26ba61afc71c7f8b785fb8bbc1c50d897c928aa49718be11c4ab` identical before and after; the reviewer's first, sandbox-blocked run was environmental, not a code failure; Claude: full suite 1471 passed, 32 skipped, exit 0, the same hash before and after); committed locally as `81225d4` ("Record the local-first cloud-burst design"); WO 4.2 (configuration and load-time validation only: `security.locality_mode: local_first_burst`, backend `locality: cloud`, and a `burst:` section with providers and their allowed hosts, a credential reference (`env` name or `file` path only), a price table, `daily_spend_cap`, `monthly_spend_cap`, `daily_request_cap`, `pii_redaction` and `require_redaction`; refusals with blocker and remedy for a cloud backend outside burst mode, a cloud host off the allow-list, missing caps and an inline secret; `Config()` defaults, default YAML and the example config's `config_hash` identical to the Phase 3 tip, checked against a digest fixture) passed independent review in attempt 1 of 3 (independent: ruff, whitespace, focused tests and the Phase 3 golden checks passed; a malformed scalar credential is refused and the sample secret is absent from the rendered error; Claude: focused `-k "burst and config"` 24 passed, full suite 1495 passed, 32 skipped in 493.05s, exit 0), committed locally as `5b0dd0c8e1edac963d7e14298ff2141737564418` ("Add the opt-in cloud-burst configuration with hard caps"); WO 4.3 (the ADR-002 escalation predicate: ordinary routing, discovery and health checks in burst mode exactly as under `local_only`; cloud backends never contacted except by an escalated dispatch, their deployments taken from `models` declarations; each local candidate classed H, B, O or Q, with B only by a fully measured estimate beyond the remaining `max_latency_ms` (`on_miss: reject`) or by an admission wait that reached the remaining budget, and local re-evaluation before any cloud; cloud considered only when every local candidate is H or B, or the alias names no local or `remote` member; only the alias's own cloud members, each needing every required capability `supported`, an allow-listed host and a price entry; a cloud deployment id requested directly is refused with 422; tool follow-ups, continuations and pinned sessions never escalate; decisions record `escalated_to_cloud`, `escalation_reason`, `local_classification` and `cloud` in burst mode only; `modelsaar doctor` reports a cloud backend as not contacted, and burst-mode diagnostics name `local_first_burst` with `local_only` wording unchanged; fixture tests cover all 13 ADR-002 cases, each asserting the fake cloud's request count and the per-candidate classification) passed independent review in attempt 1 of 3 (review correction before approval: the diagnostic wording, and `doctor` no longer probing a cloud backend, proved by a loopback counter; independent: ruff clean, `git diff --check` clean, 51 targeted tests passed, full suite 1527 passed, 32 skipped, 0 failed, exit 0; Claude, on the corrected tree: focused `-k "burst or escalat"` 58 passed, locality and diagnostics neighbours 199 passed, full suite 1527 passed, 32 skipped, 0 failed in 524.22s, exit 0, SHA-256 over `git diff` plus the two new test files `64a6a7472a87cb7c7887c4d15dd509f1ad9c700ea990d334d9b4ee9d28b8cd32` identical before and after; the 32 skips are local: Playwright not installed (19), no isolation backend (7), `onnx` not installed (6)), committed locally as `c7081bf67a165ae3db018af8fd4e4452f500e0a4` ("Escalate to allow-listed cloud only after local options fail"); collection 1559; WO 4.4 (hard caps: a `burst_ledger` table in the SQLite state store, one row per UTC day and per UTC month, amounts in integer micro-units of the price-table currency; before a cloud dispatch the maximum cost (the input estimate plus the request's `max_tokens`, else the deployment's `max_output_tokens`, else its `context_length` minus the input estimate, at the declared prices) and one request are reserved atomically in one `BEGIN IMMEDIATE` transaction; the reported `usage` replaces the reservation, missing usage leaves it standing as spent, and a dispatch that provably sent nothing (admission refused, connection failed, deadline or `cache_prompt` refusal before dispatch) releases it; a cloud member whose reservation would exceed `daily_spend_cap`, `monthly_spend_cap` or `daily_request_cap` is excluded with a cap blocker, and with nothing else eligible the answer is `422 burst_cap_exhausted` naming the cap, its limit, use, outstanding reservations, this request's amount and `resets_at` (the next UTC day or month boundary), with the local blockers and the remedies; without a state store no cloud member qualifies; the UTC clock is injected in tests; `tests/test_burst_caps.py`, 14 tests, covers the daily and monthly rollover, concurrent reservations (32 threads, one and two SQLite connections, and 6 concurrent gateway requests), missing usage, restart persistence, and the request-cap and spend-cap 422 bodies; the release on connection failure, the dry run reserving nothing and the refusal without a state store are implemented but not covered by a test, and the micro-unit conversion and rounding are implemented but their boundary behaviour is not directly tested) passed independent review in attempt 1 of 3 (independent: ruff and `git diff --check` clean, full suite 1541 passed, 32 skipped, exit 0, tree hash identical before and after; Claude: ruff clean, `git diff --check` and new-file whitespace checks clean, focused `-k "spend or cap"` 42 passed, 1531 deselected, `-k "burst or escalat"` 72 passed, 1501 deselected, claim/site tests 52 passed, full suite 1541 passed, 32 skipped in 531.47s, exit 0, SHA-256 over `git diff` plus the two new files `d69d4b3380f2fc12fb54c8414e20d64189ad68e1b175aa150df028cde12a4a3d` identical before and after; the 32 skips are local: Playwright not installed (19), no isolation backend (7), `onnx` not installed (6)), committed locally as `7461a7ff4d3a882821682d2be06860b60ee96877` ("Enforce daily and monthly caps on cloud burst"); collection 1573, matching `site/facts.py`; the WO 4.4 records committed locally as `c6204a1` ("Record Phase 4.4 progress"); WO 4.5 (optional pre-dispatch PII redaction, applied only to the body of a request escalated to a `locality: cloud` deployment, after escalation and before that attempt's admission and dispatch; local requests never redacted; `builtin` (standard library only, `src/modelsaar/pii.py`): email addresses, phone numbers (international with `+`, or grouped with separators; bare digit runs are not matched), payment-card numbers passing Luhn, and IBANs of the registered length for the countries in its table passing mod-97, with false-positive cases tested; no claim of complete coverage; redacted: message `content` strings, `text` parts, `reasoning_content` and assistant `tool_calls` arguments (still valid JSON); tools and `response_format` schemas pass unchanged; images, audio and video are never dropped; `engine`: a pluggable `RedactionEngine` loaded lazily from `modelsaar.pii_engine` (a Presidio-analyzer adapter) behind the new optional extra `pii = ["presidio-analyzer>=2.2"]`, never imported by core; with `require_redaction: true` a missing engine, an engine error, an image, audio or video part, or `pii_redaction: off` is refused with `422 redaction_unavailable` (`error.modelsaar.redaction` with the mode and cause, the local blockers, the remedies), the cap reservation is released and nothing is sent; without it a missing or failing engine falls back to `builtin`, and unredactable parts are sent as they are and counted; decision records carry only the mode and counts per entity type, never matched text; `[project].dependencies` unchanged, only the extra added; `tests/test_burst_pii.py`, 18 tests: each entity type with false positives, body fields, the refusals, a fake engine module through the same interface, a subprocess check that `import modelsaar` imports neither the engine nor Presidio, the core dependency list, and loopback gateway tests (the fake cloud receives redacted text; canary values absent from the decision record, `/admin/decisions` and logs; local requests unchanged; required-redaction 422s release the cap reservation and send nothing)) passed independent review in attempt 1 of 3 (review question before approval: whether a redaction refusal leaves a local admission slot held; redaction already runs before the attempt's admission acquire, so no control flow changed; a comment states the ordering and two regression tests prove the admission pools return to baseline on the cloud-only route and after a local admission wait (class B), with the cap reservation released, nothing sent to the cloud and no canary leak; independent: full suite 1559 passed, 32 skipped, source hash unchanged before and after; Claude, on the final tree: ruff clean, `git diff --check` and new-file whitespace checks clean, `-k "pii or redact"` 18 passed, 1573 deselected, `-k "burst or escalat or spend or cap or admission"` 120 passed, 1471 deselected, neighbouring site, claim, protocol, hardening, trust-loopback and eval-privacy tests 182 passed; Claude's own full-suite run was stopped before it finished and is not evidence), committed locally as `c3abc1b55a8810e1ef6a0bbb891abd7014e84b50` ("Redact common PII before cloud dispatch when enabled"); collection 1591, matching `site/facts.py`; Presidio itself NOT RUN (the `pii` extra is not installed; the engine path is tested through a fake engine module); docs follow-up found in this review: comments in `src/modelsaar/config.py` (`locality_mode`) and the `local_first_burst` section of `src/modelsaar/routing/router.py` described the caps and/or redaction as future work (corrected in WO 4.6); the WO 4.5 records committed locally as `3b06cff` ("Record Phase 4.5 progress"); WO 4.6 (cloud dispatch through the existing OpenAI-compatible adapter, fixture only: an escalated request is dispatched to the `locality: cloud` deployment with the credential read from its `env` or `file` reference at dispatch and sent only as that request's `Authorization` header, never stored on the adapter, the decision or any record; the URL is confined to a host on the burst provider's allow-list (`burst.providers[].hosts`), and a cloud backend's own `base_url` host is no longer added to the generic allow-list; an absent, empty, unreadable or unusable credential, a host off the allow-list, or a cloud backend type other than `openai_compatible` is refused with 422 (`burst_credential_unavailable`, `burst_host_not_allowed`, `burst_dispatch_unavailable`) naming the blockers and remedies, before the admission acquire, with the cap reservation released and nothing sent; any 3xx from a cloud dispatch is refused as `502 upstream_redirect_refused`, not followed and not failed over, recording only the redirect target's host, with the cap reservation standing because the request reached the upstream; the exact credential value is scrubbed from upstream error bodies, adapter errors, failover entries, outcome details and the gateway's own log lines, and from the HTTP client libraries' (`httpx`, `httpcore`) log records by a filter that reads only the credential of the dispatch running in the current context (a `ContextVar` set around the HTTP exchange, stream setup included, and reset in `finally`; no credential kept in process-wide state; concurrent dispatches isolated); in burst mode every chat outcome carries `X-ModelSaar-Escalated-To-Cloud: true|false`, and no response carries it in any other mode; the stale comments in `config.py` and `routing/router.py` corrected; `tests/test_burst_dispatch.py`, 23 tests: escalated requests answered by the fake cloud (streamed and non-streamed, credential from `env` and from a `tmp_path` file, read again per dispatch), the header true, false and absent, five absent-or-unusable credential cases, redirects to an off-list host and a relative target (streamed and non-streamed), a provider echoing the credential in its error body and a response header, allow-list confinement, the log scope and its concurrency isolation; the credential is a synthetic canary checked against every captured log record at DEBUG (httpcore and httpx included), the response, the decision record and `/admin/decisions`; the 8 canary tests fail with the log filter disabled and with the dispatch scope removed (checked with throwaway probes, no repository change); `tests/test_burst_escalation.py`, `tests/test_burst_caps.py` and `tests/test_burst_pii.py` gained only an autouse fixture setting a synthetic credential through `monkeypatch.setenv` and a corrected module docstring, no assertion changed; `testing/fakebackend.py` gained a `redirect_to` field and records only a SHA-256 of the `Authorization` header) passed independent review in attempt 1 of 3 (review corrections before approval: httpcore/httpx DEBUG records brought under the credential canary instead of excluded, and the process-wide credential cache of the first log filter replaced by the per-dispatch context scope; independent: `ruff check src tests` clean, `git diff --check` clean, full suite 1582 passed, 32 skipped, 0 failed in 538.11s, exit 0, SHA-256 over `git diff` plus the two new files `90503dbbdc35a0e6b49fb12cc19cd4e2581d25a7ef5d0aebedd9b3ab6f64748e` identical before and after; Claude, on the same tree: `-k "burst and dispatch"` 24 passed, 1590 deselected, burst neighbours plus site claims 106 passed, full suite 1582 passed, 32 skipped in 544.79s, exit 0, the same hash before and after; the 32 skips are local: Playwright not installed (19), no isolation backend (7), `onnx` not installed (6)), committed locally as `84bc7f2774b259b95c81616c3af773ae7b0616b6` ("Dispatch escalated requests to allow-listed cloud backends"); collection 1614, matching `site/facts.py`; limits: httpcore's DEBUG trace still prints a redirect's non-credential path and query (decisions, errors and the gateway's own log lines record the host only), a 200 cloud completion body is relayed unchanged, and a response that ends in an exception escaping the chat core carries no escalation header; docs follow-up for the WO 4.8 closeout: the module docstring of `tests/test_burst_caps.py` still says redaction is WO 4.5 and host confinement, credentials and the response header are WO 4.6; no production-readiness claim: cloud dispatch is exercised only against loopback fixtures; a real cloud provider, real credentials and TLS to a real host, live hardware/GX10/LAN, Presidio and the site build NOT RUN, and browser tests skipped (Playwright not installed); no provider, GX10 or LAN contact; WO 4.7 (operator visibility of cloud burst: the requests list, the request explanation, the console dashboard and `modelsaar status` show `escalated_to_cloud`, the escalation reason, redaction counts per entity type and cap use against each limit, in burst mode only; each request row and its explanation show the cap use recorded for the relevant cloud deployment (the chosen one of an escalation, or the one a cap refused), with limit, used, reserved, this request's amount and reset time, labelled as a snapshot of the moment the cap was reserved or checked, not current use; the dashboard and `modelsaar status` read current use from the ledger without reserving; `modelsaar decisions` adds `cloud=yes|no:<reason>` to burst records; a record from another locality mode has no burst section, and a burst-mode record older than these fields is explained as "not recorded"; no console control changes a cap; tests in `tests/test_admin_console.py`, one per surface, including a canary proving the prompt text, an email address and the synthetic credential reach no console or CLI output) attempt 1 of 3 rejected on acceptance (request rows showed no per-request cap use against the limit, and a non-burst record's detail showed a burst section), attempt 2 of 3 corrected both and passed independent review (independent: ruff clean, `git diff --check` clean, `pytest -rs tests/test_admin_console.py -k burst` 10 passed, 99 deselected, site claim, coverage and stale-phrase tests 52 passed, `node --check src/modelsaar/static/console.js` exit 0, full suite 1592 passed, 32 skipped, 0 failed in 551.30s, SHA-256 over `git diff` `5d9e8d0061eec67f2ed16978d75abb741d4cf50ecaae8dfcbd5ca6ee457b3663` identical before and after; Claude, on the same tree: the focused command 10 passed, 99 deselected, console, lifecycle, acceptance, burst and site-claim neighbours 294 passed, 19 skipped, ruff and `git diff --check` clean, full suite 1592 passed, 32 skipped in 553s, exit 0, the same hash before and after; the 32 skips are local: Playwright not installed (19), no isolation backend (7), `onnx` not installed (6)), committed locally as `109bd5af88ec7d58b2d3211b149579c9bed535fb` ("Show cloud escalation and cap use to operators"); collection 1624, matching `site/facts.py`; browser tests NOT RUN (Playwright not installed; the console script passed a Node syntax check but no browser rendered it); site build NOT RUN (`markdown` not installed); no provider, GX10, LAN, real credential or Presidio activity; the `tests/test_burst_caps.py` docstring follow-up remains for WO 4.8; the WO 4.7 records committed locally as `2b8264d` ("Record Phase 4.7 progress"); WO 4.8 (Phase 4 closeout, docs and records only, no application code: `docs/privacy.md` gains a "Cloud burst (opt-in)" defaults row and a "Local-first cloud burst (opt-in)" section, `docs/routing.md` a "Cloud escalation (`local_first_burst`, opt-in)" section and `site/content/privacy.html` one list item, each opening with "`local_only` is the default"; claim registry rows CB01–CB08 (origin "WO 4.8 supplemental"; six fixture rows citing 67 burst test nodes, 89 tests with parameters, all passing, none skipped; two NOT RUN rows: CB07 use with a real cloud provider, CB08 redaction beyond the four built-in kinds and the Presidio engine), registry 452 to 460 rows, 0 validator errors; `tests/test_claim_coverage.py` gains `test_phase_4_docs_and_privacy_page_cite_exactly_their_registered_claims` (4 of 4 mutation probes caught); two exact registry assertions in `tests/test_site_claims.py` updated to the new values, as in WO 3.9; the stale `tests/test_burst_caps.py` module-docstring sentence corrected, no assertion changed; collection 1625) attempt 1 of 3, committed locally only after independent review as the Phase 4 closeout commit "Document local-first cloud burst and record Phase 4" (its own hash cannot be recorded inside it; see `git log`); a real cloud provider, real credentials, Presidio, browser tests and the site build NOT RUN (`markdown` not installed); no provider, GX10 or LAN contact; Phase 4 complete locally; Phase 5 next, not started (not pushed) |
| 5 | `feat/phase-5-enterprise-tray` | not started |
