# Phase 4: local-first with cloud burst

Branch: `feat/phase-4-cloud-burst`. Plan: [`PLAN.md`](../../PLAN.md) §5.

Standard gate: `V=/private/tmp/modelsaar-venv-b5fa190`; `$V/bin/ruff check src tests`; `$V/bin/pytest -rs`;
`git status --short --branch && git diff --stat`.

**Constraint for the whole phase:**
* There are no credentials, no real cloud API calls and no provider egress.
* Every cloud path is exercised against `testing/fakebackend.py` (or an extension of it) on loopback, declared
  with `locality: cloud` for the test.
* `security.locality_mode` defaults to `local_only` and stays the default.
* A real-provider check is **NOT RUN**. Stop for the user's decision before any step that needs one.

Each order is limited to three attempts.

---

### WO 4.1: Design record ADR-002, local-first burst (docs only)

* **Read first:**
  * `docs/decisions/ADR-001-build-vs-adapt.md`
  * `config.py` (`SecurityConfig.locality_mode`, `allowed_backend_hosts`, `BudgetConfig`, `AdmissionConfig`)
  * `routing/eligibility.py`, `routing/router.py` (failover and continuity block near lines 697–706)
  * `routing/admission.py`, `docs/privacy.md`, `docs/routing.md`
  * `docs/roadmap.md` (R4 budgets, to stay distinct)
* **Objective:** write `docs/decisions/ADR-002-local-first-burst.md`, covering:
  * the new mode `local_first_burst`, opt-in only
  * cloud deployments, which must be on an explicit allow-list of providers and hosts
  * the escalation predicate, stated exactly as follows (the ADR may not loosen it).
    * Let **L** be the set of local candidates for the request: local deployments that are members of the
      requested alias, or the explicitly requested deployment. Each candidate in L is classified as exactly one
      of:
      * **H (hard-ineligible):** excluded by a hard capability check (a required capability `unsupported` or
        `unknown`) or by a context check (the input plus reserved output exceeds the served context).
      * **B (cannot meet the budget):** it cannot serve within the request's **remaining** queue and latency
        budget (`queue_timeout_s`, `max_wait_ms`, `max_latency_ms`, whichever applies, minus time already
        spent). That is established either by a measured estimate (expected wait plus service time beyond the
        remaining budget) or by an admission-queue wait for that candidate that actually reached the remaining
        budget. An unknown or unmeasured estimate does **not** count as B.
      * **O (otherwise excluded):** excluded only for a reason that is neither H nor B. These reasons are health
        or circuit state, memory admission, an operator disable, and locality policy for non-cloud remotes.
        **O is not H and not B.**
      * **Q (qualifies):** none of H, B or O.
    * **Cloud may be considered only when L is non-empty and every candidate in L is H or B.** That covers all
      H, all B, or a mix of H and B. Any Q or any O in L means no cloud.
      * A single candidate's timeout or budget miss never bypasses another Q candidate.
      * After a candidate becomes B, the router re-evaluates the remaining local candidates against the
        remaining budget, in ranking order, before any cloud candidate is considered.
      * Treating O as an escalation trigger needs a later, orchestrator-approved ADR change.
    * If L is empty (no local deployment exists), escalation is allowed with reason `no_local_candidate`, and
      the ADR records this explicitly.
    * **Case table.** The ADR must reproduce it, and WO 4.3 tests each row:

      | local candidates | cloud |
      |---|---|
      | any Q (for example one H plus one Q, or one B plus one Q) | no |
      | all H | may be considered |
      | all B | may be considered |
      | mixed H and B, no Q, no O | may be considered |
      | any O (for example one H plus one O, or all O) | no |
      | a candidate whose latency estimate is unknown or unmeasured (so it is not B), with no other blocker | it is Q, so no |
      | L empty | may be considered (`no_local_candidate`) |
      | tool follow-up, continuation or pinned session (any local state) | never |
      | dispatched locally, then failed | never |
    * A local request that was already dispatched and then failed never escalates. It follows the existing
      pre-commit local failover rules only, so no request is executed twice across local and cloud.
    * **Never escalate** a tool follow-up turn, a reasoning continuation or a pinned session, whatever the
      local state. These keep `failover_allowed=false` and fail as today.
    * When cloud is considered, cloud candidates still need `supported` capabilities (`unknown` never
      qualifies), the allow-list and cap headroom. If none qualifies → 422 naming every local blocker (H or B
      with its numbers) and every cloud blocker, with remedies.
  * spend and request caps, as daily and monthly hard limits from an operator-declared price table
  * PII redaction: optional, pre-dispatch, with a fail-closed option
  * the provenance fields
  * the 422 shapes for cap exhaustion and for redaction being required but unavailable
* **Non-goals:** any code.
* **Acceptance criteria:**
  * The ADR states, for each invariant, how the design preserves it.
  * The ADR contains the H/B/O/Q predicate and the case table above verbatim, or stricter, and the WO 4.3
    acceptance-case list.
  * The orchestrator approves the ADR before WO 4.2.
* **Commands:** the standard gate (no code change expected).
* **Evidence:** the ADR.
* **Commit gate:** one commit. Subject: `Record the local-first cloud-burst design`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 4.2: Configuration schema and validation

* **Read first:**
  * ADR-002
  * `config.py` (`StrictModel`, `SecurityConfig`, `BackendConfig`, validators near line 1013)
  * `tests/test_units.py` (config tests), `examples/`
* **Objective:**
  * Add `locality_mode: "local_first_burst"` and a `burst:` section, containing:
    * allowed providers and hosts
    * a credential reference given as an environment-variable name or a file path, never an inline secret
    * a price table
    * `daily_spend_cap`, `monthly_spend_cap`, `daily_request_cap`
    * `pii_redaction: off | builtin | engine`, plus `require_redaction`
  * The loader refuses the configuration, naming blockers and remedies, when:
    * a cloud backend is configured under `local_only`
    * a cloud host is not on the allow-list
    * caps are missing in burst mode
    * an inline secret is present
* **Non-goals:**
  * routing changes
  * a cloud adapter
* **Acceptance criteria:**
  * There is a unit test per refusal.
  * The default config is unchanged: a golden test compares `Config()` defaults with those at the Phase 3 tip.
  * `config_hash` is stable for unchanged configs.
* **Commands:**
  * `$V/bin/pytest -rs -k "burst and config"`
  * the standard gate
* **Evidence:** test output with each refusal message.
* **Commit gate:** one commit. Subject: `Add the opt-in cloud-burst configuration with hard caps`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 4.3: Escalation predicate in the router

* **Read first:**
  * `routing/router.py`, `routing/eligibility.py`, `routing/admission.py`, `routing/latency.py`
  * `routing/decision.py`
  * `tests/test_load_aware_routing.py`, `tests/test_hardening_2026_10_11.py` (failover tests)
* **Objective:**
  * In `local_first_burst`, first rank local candidates exactly as today.
  * Classify each local candidate as H, B, O or Q per ADR-002.
  * On a budget miss, re-evaluate the remaining local candidates against the remaining budget before
    considering cloud.
  * Consider cloud candidates only when L is non-empty and every local candidate is H or B, or when L is empty
    (`no_local_candidate`). Any Q or O means no cloud.
  * Record in the decision:
    * `escalated_to_cloud: true|false`
    * `escalation_reason`
    * the per-candidate classification (H/B/O/Q with the blocker or the budget numbers) that led to it
  * A tool follow-up turn that started locally never escalates. It fails as today, with
    `failover_allowed=false`.
* **Non-goals:**
  * spend enforcement (WO 4.4)
  * redaction (WO 4.5)
* **Acceptance criteria:** fixture tests, each asserting the fake cloud's received-request count and the
  per-candidate H/B/O/Q classification in the decision record, cover every row of the ADR-002 case table:
  1. **One Q only:** a single local candidate qualifies → served locally, `escalated_to_cloud=false`, cloud
     count 0.
  2. **One H plus another Q → no cloud:** local A lacks a required capability (and, as a separate case, fails
     the context check), and local B qualifies → served by B, `escalated_to_cloud=false`, cloud count 0.
  3. **One B plus another Q → no cloud:** local A's admission-queue wait reaches the remaining budget (or its
     measured estimate exceeds it), and local B can serve within the remaining budget → served by B after
     re-evaluation, `escalated_to_cloud=false`, cloud count 0.
  4. **All local candidates H → cloud may be considered:** every local candidate is excluded for a required
     capability (one case) or for context (another case) → served by the allow-listed fake cloud,
     `escalated_to_cloud=true`, cloud count 1.
  5. **All local candidates B → cloud may be considered:** every local candidate times out in the queue or has
     a measured estimate beyond the remaining budget → cloud count 1. The reason lists each candidate with its
     budget numbers.
  6. **Mixed H and B, no Q → cloud may be considered:** local A is H and local B is B → cloud count 1.
  7. **Health, memory or disable exclusions are not H or B:**
     * All local candidates O (unhealthy or circuit-open, memory admission refused, operator-disabled, each as a
       separate case) → no cloud, cloud count 0, the same error as today.
     * One H plus one O → no cloud, cloud count 0.
  8. **Unknown latency estimate is not B:** a local candidate with no or unmeasured latency evidence and no
     other blocker is classed Q, not B → no cloud, cloud count 0. Admission then proceeds as today.
  9. **L empty:** no local deployment exists → cloud may be considered with reason `no_local_candidate`, cloud
     count 1.
  10. **Dispatched then failed:** a local request that was already dispatched and then fails (500 or
      disconnect) → no cloud. Only existing local pre-commit failover applies; cloud count 0.
  11. **Tool and pinned follow-ups never escalate:** a tool follow-up turn, a reasoning continuation and a
      pinned session, each tested with every local candidate H or B → no escalation, `failover_allowed=false`,
      cloud count 0, the same error as today.
  12. **`local_only`:** the same 422 as today, with blockers and remedies; cloud count 0.
  13. **No qualifying cloud:** cloud is considered, but the cloud deployment's required capability is
      `unknown` (or it is off the allow-list) → 422 naming the local H/B blockers and the cloud blockers;
      cloud count 0.
* **Commands:**
  * `$V/bin/pytest -rs -k "burst or escalat"`
  * the standard gate
* **Evidence:**
  * test output
  * a decision-record excerpt for an escalated request, with no prompt text
* **Commit gate:** one commit. Subject: `Escalate to allow-listed cloud only after local options fail`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 4.4: Hard spend and request caps

* **Read first:**
  * `store.py` (schema, `save_decision`)
  * `clock.py`, `routing/admission.py`, `config.py` (`BudgetConfig`)
* **Objective:**
  * Add a persisted ledger table for burst spend and requests, keyed by UTC day and month.
  * Reserve the maximum estimated cost before dispatch and reconcile it with the reported usage afterwards. If
    usage is missing, the reservation stands.
  * When a cap would be exceeded, the cloud candidate is excluded with a cap blocker. If nothing else is
    eligible → 422 naming the cap, its reset time and the remedy.
* **Non-goals:**
  * billing integrations
  * currency conversion
* **Acceptance criteria:** tests with an injected clock cover:
  * the daily rollover
  * the monthly rollover
  * concurrent reservations not exceeding the cap
  * missing usage keeping the reservation
  * a restart preserving the counters
  * the 422 body contents
* **Commands:**
  * `$V/bin/pytest -rs -k "spend or cap"`
  * the standard gate
* **Evidence:**
  * test output
  * the 422 body excerpt
* **Commit gate:** one commit. Subject: `Enforce daily and monthly caps on cloud burst`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 4.5: Optional pre-dispatch PII redaction

* **Read first:**
  * `security.py` (`redact` for secrets)
  * `pipelines.py` (guardrail docstring)
  * `pyproject.toml` (extras)
  * `protocol/openai.py` (content parts)
* **Objective:**
  * Add a built-in, standard-library-only redactor for a small documented set: email addresses, phone numbers,
    payment-card numbers validated with Luhn, and IBAN. It applies only to text sent to cloud deployments.
  * Add a pluggable engine interface behind a new optional extra, `pii`, for heavier engines. Core must not
    import it.
  * Record only counts per entity type, never the matched text.
  * When `require_redaction` is set and the engine is missing → 422 with the remedy.
  * Images, tools and schemas are never dropped by redaction. If an image cannot be redacted and redaction is
    required → 422.
* **Non-goals:**
  * redacting local requests
  * claiming complete PII coverage
* **Acceptance criteria:**
  * Unit tests for each entity type, including false-positive cases.
  * A canary test: matched values appear in neither the decision record nor the logs.
  * `import modelsaar` does not import the `pii` engine (tested with `sys.modules`).
  * Core dependencies are unchanged (a test compares `[project].dependencies`).
* **Commands:**
  * `$V/bin/pytest -rs -k "pii or redact"`
  * the standard gate
* **Evidence:**
  * test output
  * the dependency diff showing only extras changed
* **Commit gate:** one commit. Subject: `Redact common PII before cloud dispatch when enabled`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 4.6: Cloud dispatch through the OpenAI-compatible adapter (fixture only)

* **Read first:**
  * `adapters/openai_compat.py`, `adapters/base.py`
  * `testing/fakebackend.py`
  * `config.py` (`allowed_backend_hosts` confinement)
* **Objective:**
  * Dispatch escalated requests to a cloud deployment through the existing adapter, with the credential read
    from its reference at dispatch.
  * Confine the URL to the allow-listed host.
  * Redact the credential in every log and error.
* **Non-goals:**
  * provider-specific SDKs
  * real provider calls (**NOT RUN**)
* **Acceptance criteria:** end-to-end fixture tests cover:
  * an escalated request answered by the fake cloud, with `escalated_to_cloud` in the decision and in an
    `X-ModelSaar-*` header
  * a credential string that never appears in logs or decision records
  * a redirect to a non-allow-listed host being refused
* **Commands:**
  * `$V/bin/pytest -rs -k "burst and dispatch"`
  * the standard gate
* **Evidence:** test output.
* **Commit gate:** one commit. Subject: `Dispatch escalated requests to allow-listed cloud backends`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 4.7: Visibility in the console and CLI

* **Read first:**
  * `admin_console.py` (`summarize`, `explain`, `traffic_summary`)
  * `cli.py` (`decisions`, `status`)
  * `static/console.js`
* **Objective:**
  * Show `escalated_to_cloud`, the escalation reason, redaction counts and cap use against the limit in the
    request list, the explanation, the dashboard and `modelsaar status`.
* **Non-goals:**
  * new controls to raise caps from the console
* **Acceptance criteria:**
  * Tests for each surface.
  * A canary test confirming no prompt text appears.
  * Browser tests NOT RUN locally.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_admin_console.py -k burst`
  * the standard gate
* **Evidence:** excerpts.
* **Commit gate:** one commit. Subject: `Show cloud escalation and cap use to operators`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 4.8: Phase 4 closeout

* **Read first:**
  * `docs/privacy.md`, `docs/routing.md`, ADR-002
  * `site/content/privacy.html`, `site/claims.json`
  * `docs/progress.md`, `PLAN.md`
* **Objective:**
  * Document the mode, with "local_only is the default" first.
  * Register claims: fixture evidence only; a real provider is **NOT RUN**.
  * Update `PLAN.md` §8 and `docs/progress.md`.
* **Non-goals:** marketing cloud support beyond the evidence.
* **Acceptance criteria:**
  * The full gate is green.
  * The registry validator passes.
  * The phase report is delivered.
* **Commands:**
  * the standard gate
  * the site check (if authorised)
* **Evidence:** the Phase 4 report.
* **Commit gate:** one commit. Subject: `Document local-first cloud burst and record Phase 4`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.
