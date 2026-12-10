# Phase 3: VRAM awareness and agent clients

Branch: `feat/phase-3-vram-clients`. Plan: [`PLAN.md`](../../PLAN.md) §5.

Standard gate: `V=/private/tmp/modelsaar-venv-b5fa190`; `$V/bin/ruff check src tests`; `$V/bin/pytest -rs`;
`git status --short --branch && git diff --stat`.

**Constraint for the whole phase:**
* Client facts (config file locations, environment variables, endpoints) must be checked against the client's
  current official documentation.
* Record the URL and the check date in `docs/clients/<client>.md`.
* If the documentation cannot be reached, label the config **unverified** and say so.
* A real client run is **NOT RUN** unless the user records one.

Each order is limited to three attempts.

---

### WO 3.1: Configurable Ollama `keep_alive` on inference

* **Read first:**
  * `src/modelsaar/adapters/ollama.py` (`load_model`, `_lifecycle_call`, the note near line 565 that
    `keep_alive` is not forwarded)
  * `config.py` (`LifecycleConfig.keep_alive_s`, `BackendConfig`, `DeploymentOverride`)
  * `docs/lifecycle.md`, `tests/test_lifecycle.py`, `tests/test_ollama_fields.py`
* **Objective:**
  * Add an operator setting, `backends[].keep_alive_s` with a per-deployment override, applied to inference
    requests on the Ollama path.
  * First establish from Ollama's current docs whether the OpenAI-compatible endpoint honours `keep_alive`.
    * If it does, forward it.
    * If it does not, or this can't be verified, apply it through the native lifecycle call after dispatch and
      document which path is used.
  * Client-sent `keep_alive` remains refused or ignored exactly as today.
* **Non-goals:**
  * per-request keep_alive from clients
  * eviction policy changes
* **Acceptance criteria:**
  * Fixture tests using `testing/fakebackend.py` show:
    * the configured value reaches the fake backend
    * no setting means no field is sent
    * a client-supplied `keep_alive` is still not forwarded
  * Doc citation with date.
* **Commands:**
  * `$V/bin/pytest -rs -k keep_alive`
  * the standard gate
* **Evidence:**
  * test output
  * doc URL and date
  * which path was chosen and why
* **Commit gate:** one commit. Subject: `Let operators set Ollama keep_alive for inference`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 3.2: Tunable cold-load penalty

* **Read first:**
  * `routing/scoring.py` (`residency_cost`, tie handling near line 210)
  * `config.py` (`ProfileWeights.residency`, `RoutingProfiles`, `LoadConfig.allow_cold`)
  * `routing/latency.py`, `routing/router.py` (load band near lines 1056–1057)
  * `tests/test_load_aware_routing.py`, `tests/test_auto_evict.py`
* **Objective:**
  * Add `routing.cold_load_penalty`: a value in estimated milliseconds, or a multiplier, whichever the order's
    design note chooses and justifies. It feeds `residency_cost` for non-resident candidates.
  * Use measured `load_ms` when available and an estimate otherwise, labelled with its provenance.
  * Show the penalty per candidate in the decision record.
* **Non-goals:**
  * overriding hard filters
  * moving pinned tool turns or continuations, which must not move under any penalty
* **Acceptance criteria:** fixture tests show that:
  * raising the penalty switches the choice to a resident candidate of slightly lower quality
  * a zero penalty reproduces current behaviour (existing tests unchanged and passing)
  * a pinned tool follow-up stays on its deployment with `failover_allowed=false` regardless of the penalty
* **Commands:**
  * `$V/bin/pytest -rs -k "cold or residency or load_aware"`
  * the standard gate
* **Evidence:**
  * test output
  * a decision-record excerpt with the penalty fields
* **Commit gate:** one commit. Subject: `Make the cold-load penalty tunable and visible`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 3.3: VRAM state in explanations

* **Read first:**
  * `routing/admission.py` (memory budget)
  * `registry.py` (residency)
  * `admin_console.py` (`explain`, `deployments_view`)
  * `doctor.py`, `docs/routing.md`
* **Objective:**
  * Add to `modelsaar explain` and the console explanation: the resident set at decision time, the pool memory
    budget and use, the estimated load cost, and whether the choice would evict.
  * Report "unknown" where the runtime does not report residency.
* **Non-goals:** new admission rules.
* **Acceptance criteria:**
  * Tests assert the fields for resident and cold cases.
  * Unknown memory shows `unknown`, never `0`.
  * There is no prompt text in the output.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_admin_console.py -k "memory or resident"`
  * the standard gate
* **Evidence:** an explanation excerpt.
* **Commit gate:** one commit. Subject: `Explain residency and memory budget in each decision`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 3.4: `client-config claude-code`

* **Read first:**
  * `src/modelsaar/clientconfig/__init__.py` (`CLIENTS`, `render`, `default_path`, `proposed_patch`,
    `apply_patch`, `_write_with_mode`)
  * `docs/clients/sdk-protocols.md`, `docs/protocols.md`
  * `protocol/anthropic.py`
* **Objective:**
  * Add a `claude-code` target that prints the settings Claude Code reads to use a custom Anthropic-compatible
    endpoint: base URL and auth token through environment variables or its settings file, as the current docs
    say. Record the docs URL and date.
  * `--apply` follows the existing mode-preserving and backup rules.
  * The key is read from the key file at render time and never written to logs.
* **Non-goals:** a Claude Code plugin; changing Anthropic translation.
* **Acceptance criteria:** unit tests cover:
  * the rendered output
  * the dry-run patch
  * the preserved file mode
  * the key not appearing in stdout when `--apply` is used, if the order decides to mask it there; state the
    choice
* **Commands:**
  * `$V/bin/pytest -rs -k "client_config and claude"`
  * the standard gate
* **Evidence:**
  * test output
  * docs URL and date
* **Commit gate:** one commit. Subject: `Add a Claude Code target to client-config`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 3.5: Anthropic Messages protocol tests for Claude Code traffic

* **Read first:**
  * `tests/test_protocol_translations.py` (`test_messages_*`)
  * `protocol/anthropic.py`, `protocol/sse.py`
  * `scripts/protocol_sdk_check.py`
* **Objective:**
  * Add fixture tests modelled on what Claude Code sends:
    * system prompt blocks
    * multiple tools with `tool_choice`
    * streamed `tool_use` followed by a `tool_result` turn, pinned to the same deployment with
      `failover_allowed=false`
    * image blocks
    * `thinking` request fields
    * `/v1/messages/count_tokens` if Claude Code calls it, with a decision on support or a typed refusal
  * Unsupported fields are refused, never silently dropped.
* **Non-goals:** a real Claude Code run (**NOT RUN**).
* **Acceptance criteria:**
  * Each case has a test.
  * An unsupported case returns a typed error with a remedy.
  * The pinned tool follow-up proven with 500-error injection shows no failover.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_protocol_translations.py`
  * the standard gate
* **Evidence:** the test list and output.
* **Commit gate:** one commit. Subject: `Cover Claude Code's Messages traffic with protocol tests`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 3.6: `client-config cursor`

* **Read first:**
  * `clientconfig/__init__.py`
  * `docs/clients/opencode.md` (style reference)
  * Cursor's current docs on custom OpenAI base URLs
* **Objective:**
  * Add a `cursor` target that prints the base URL, key and model names to enter.
  * Document honestly whether Cursor sends custom-model requests from its own servers. If so, a 127.0.0.1
    gateway is unreachable without a tunnel, and the page must say so with the remedy and the security
    trade-off.
* **Non-goals:**
  * shipping a tunnel
  * changing auth
* **Acceptance criteria:**
  * Unit test of the rendered output.
  * `docs/clients/cursor.md` with docs URL and date.
  * Real use labelled **NOT RUN**.
* **Commands:**
  * `$V/bin/pytest -rs -k "client_config and cursor"`
  * the standard gate
* **Evidence:** test output; the doc page.
* **Commit gate:** one commit. Subject: `Add a Cursor target to client-config`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 3.7: `client-config cline`

* **Read first:**
  * `clientconfig/__init__.py`
  * Cline's current provider docs (OpenAI-compatible and Anthropic providers)
  * `protocol/openai.py`, `protocol/anthropic.py`
* **Objective:**
  * Add a `cline` target that prints settings for the provider type the order chooses and justifies, after
    checking Cline's tool-call format.
  * Add protocol tests replaying Cline-shaped requests: tools, streaming and a follow-up turn.
* **Non-goals:** a real Cline run (**NOT RUN**).
* **Acceptance criteria:**
  * Unit and protocol tests pass.
  * `docs/clients/cline.md` with docs URL and date.
* **Commands:**
  * `$V/bin/pytest -rs -k "cline"`
  * the standard gate
* **Evidence:** test output.
* **Commit gate:** one commit. Subject: `Add a Cline target to client-config`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 3.8: Refresh the OpenCode target and its tests

* **Read first:**
  * `clientconfig/__init__.py` (`opencode_v1`, `opencode_v2`)
  * `docs/clients/opencode.md`
  * `tests/test_units.py`, `tests/test_hardening_2026_10_11.py` (client-config tests)
* **Objective:**
  * Re-check OpenCode's current config schema against its docs. Update the target if the schema changed,
    keeping backwards compatibility.
  * Add protocol tests for OpenCode's streamed tool calls with a pinned follow-up.
* **Non-goals:** removing `opencode-v2`; a real OpenCode run (**NOT RUN** unless recorded).
* **Acceptance criteria:**
  * Existing client-config tests stay unchanged and passing.
  * The new tests pass.
  * The docs date is updated.
* **Commands:**
  * `$V/bin/pytest -rs -k opencode`
  * the standard gate
* **Evidence:** test output; schema diff notes.
* **Commit gate:** one commit. Subject: `Refresh the OpenCode client target and its protocol tests`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 3.9: Phase 3 closeout

* **Read first:**
  * `docs/clients/*.md`, `docs/lifecycle.md`, `docs/routing.md`
  * `site/content/integrations.html`, `site/claims.json`
  * `docs/progress.md`, `PLAN.md`
* **Objective:**
  * Register the new claims. Client support is stated as "config generated and protocol-tested with
    fixtures"; real use stays NOT RUN.
  * Update the integrations page copy through registry ids.
  * Update `PLAN.md` §8 and `docs/progress.md`.
* **Non-goals:** publication.
* **Acceptance criteria:**
  * The full gate is green.
  * The registry validator passes.
  * The phase report is delivered.
* **Commands:**
  * the standard gate
  * the site check (if authorised)
* **Evidence:** the Phase 3 report.
* **Commit gate:** one commit. Subject: `Document client targets and VRAM controls; record Phase 3`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.
