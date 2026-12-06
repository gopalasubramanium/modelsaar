# Phase 2: rigorous evaluation

Branch: `feat/phase-2-eval`. It starts from the validated Phase 1 tip, or from `main` if the orchestrator
merges first. Plan: [`PLAN.md`](../../PLAN.md) §5.

The standard gate is unchanged from Phase 1: `V=/private/tmp/modelsaar-venv-b5fa190`; `$V/bin/ruff check src tests`;
`$V/bin/pytest -rs`; `git status --short --branch && git diff --stat`.

**Constraint for the whole phase:**
* The existing `src/modelsaar/evaluation/fixtures/tasks.jsonl` (47 tasks), `SCORER_VERSION` semantics for
  existing scorers, and all published reports under `docs/live-runs/` stay unchanged.
* The new suite is additive and named `suite2`.
* Live runs need the GX10 or another real backend, so they are **NOT RUN**. Stop for the user's decision.

Each order is limited to three attempts.

---

### WO 2.1: Suite schema, strata and split design (docs and schema test)

* **Read first:**
  * `src/modelsaar/evaluation/fixtures/README.md`, `tasks.jsonl`
  * `evaluation/harness.py` (`load_tasks`, `dataset_revision`, `task_identity`)
  * `evaluation/scoring.py`, `evaluation/coverage.py`
  * `docs/evaluation.md`, `docs/plans/measured-routing-quality.md`
  * `pyproject.toml` (`package-data` glob `evaluation/fixtures/*.jsonl`)
* **Objective:**
  * Write `docs/evaluation-suite2.md`, defining:
    * the six strata: `general_chat`, `coding_with_tools`, `vision`, `strict_json`, `long_context`, `research`
    * at least 50 tasks per stratum and at least 300 in total
    * calibration and test splits drawn from disjoint template families
    * required fields (`stratum`, `template_family`, `split`, `budget`, `expected`)
    * which existing scorers apply, and the provenance rule: original synthetic content, Apache-2.0
  * Files are flat (`fixtures/suite2-<stratum>.jsonl`) so the existing package-data glob ships them.
  * Add `tests/test_suite2_schema.py`, a validator that runs over whatever suite2 files exist.
* **Non-goals:** writing tasks (WO 2.2–2.6); statistics.
* **Acceptance criteria:**
  * The validator rejects these fixture cases:
    * a missing stratum
    * a template family that appears in both splits
    * an unknown scorer
    * a missing budget
  * It accepts a valid two-task fixture.
* **Commands:**
  * `$V/bin/pytest -rs tests/test_suite2_schema.py`
  * the standard gate
* **Evidence:** validator test output.
* **Commit gate:** one commit. Subject: `Define the stratified evaluation suite and its schema`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 2.2: `general_chat` and `strict_json` tasks

* **Read first:**
  * `docs/evaluation-suite2.md`
  * `evaluation/scoring.py` (`contains*`, `json_schema`, `_basic_schema_check`)
  * `routing/requirements.py` (`response_format` requirements)
* **Objective:**
  * Write a deterministic generator script, `scripts/gen_suite2.py`. It is seeded, writes stable output, and
    holds the templates in the script.
  * Produce at least 50 `general_chat` tasks with exact or semantic-reference scorers and no LLM judge.
  * Produce at least 50 `strict_json` tasks with `json_schema` scorers. Strict tasks require a deployment with
    verified `json_schema` support. Tasks whose schemas cannot be served must produce the 422 path, never a
    silently dropped schema.
* **Non-goals:**
  * changing existing scorers
  * adding an LLM judge
* **Acceptance criteria:**
  * Re-running the generator yields byte-identical files (sha256 shown).
  * The schema validator passes.
  * A test proves a strict_json task routed with no schema-capable deployment yields 422 with blockers, not a
    schema-free answer.
* **Commands:**
  * `$V/bin/python scripts/gen_suite2.py --check`
  * `$V/bin/pytest -rs tests/test_suite2_schema.py`
  * the standard gate
* **Evidence:**
  * per-stratum counts and split counts
  * sha256 values
  * the 422 test output
* **Commit gate:** one commit. Subject: `Add general chat and strict JSON evaluation tasks`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 2.3: `coding_with_tools` tasks

* **Read first:**
  * `evaluation/scoring.py` (`_score_tool_call`, `_score_code_exec`)
  * `evaluation/sandbox.py`
  * `routing/affinity.py`, `routing/router.py` (tool round trip, `failover_allowed`)
  * `tests/test_evaluation.py`
* **Objective:**
  * Produce at least 50 tasks mixing single tool calls, multi-turn tool follow-ups (with a recorded
    tool-result turn) and `code_exec` tasks.
  * `code_exec` stays sandbox-or-skip.
  * Multi-turn tasks record the deployment of turn 1 and fail scoring if turn 2 runs elsewhere.
* **Scope clarification (orchestrator, after the read-only audit):** a recorded tool-result turn is only pinned
  when the gateway saw the turn-1 tool call ids in a real response, so this order includes a real two-request
  evaluation path:
  * Dataset: 60 tasks in six 10-task families (20 single tool calls, 20 multi-turn follow-ups, 20 `code_exec`);
    three families wholly calib, three wholly test; categories `agent` (tool tasks) and `coding` (`code_exec`);
    `max_output_tokens: 512`; the generator's per-family seed pattern; the existing suite 2 files stay
    byte-identical.
  * Schema: a task's `messages`, `tools` and `expected` describe turn 1; an additive, strictly validated
    `follow_up` object holds a fixed `tool_result` string and the final-turn `expected`.
  * Harness (`evaluation/harness.py`): send turn 1 and record its deployment and request id; validate the turn-1
    tool call; append the actual assistant tool call and a `tool` message with the actual call id and the
    fixture's `tool_result`; send turn 2 and score it against `follow_up.expected`. Both deployments, request ids
    and fingerprints are recorded. Turn 2 on a different deployment, or an HTTP 422 (such as
    `affinity_broken`), fails the task even when the text scores. Continuity is checked in the harness;
    `score()` and `SCORER_VERSION` are unchanged. Task identity and checkpoint/resume cover both turns without
    breaking single-turn records. No affinity is fabricated from fixture ids.
  * Allowed files: `scripts/gen_suite2.py`, the new fixture, `evaluation/harness.py` (multi-turn orchestration
    and checkpoint identity only), `tests/test_suite2_schema.py`, `tests/test_suite2_generation.py`, a new
    `tests/test_suite2_coding_with_tools.py`, `testing/fakebackend.py` only if strictly required (simulation
    only), and the docs (`docs/evaluation-suite2.md`, this section, `docs/progress.md`, `PLAN.md`) plus
    `site/facts.py`. No change to `scoring.py`, routing, affinity, sandbox, dependencies, `tasks.jsonl` or
    published reports.
  * Added by the orchestrator after the full gate (Option A): `tests/test_judge.py`, only to update the exact
    full-file SHA-256 pin of `harness.py` to the reviewed WO 2.3 value and to rename and re-document that test.
    The `scoring.py` pin stays at its unchanged value; no assertion is removed or loosened.
* **Non-goals:** an unsandboxed execution path; changing sandbox backends; host execution of model or task code
  in tests (positive `code_exec` checks use an injected runner that returns a trusted result record).
* **Acceptance criteria:**
  * A simulated-mode test shows a tool follow-up task is pinned: the turn-2 decision record has
    `failover_allowed=false` and `pin_reason=tool_round_trip`, and both actual deployment ids match. A negative
    control shows the harness fails a task whose turn 2 lands elsewhere or gets a failed pin.
  * Skipped `code_exec` tasks are counted as skipped, never passed.
  * Local runs report the 7 isolation skips unchanged.
  * With no tool-capable deployment a tool task gets HTTP 422 with blockers and remedies; tools are never dropped.
  * No prompt, completion, tool-result text or argument values in decision, log or checkpoint records.
* **Commands:**
  * `$V/bin/python scripts/gen_suite2.py --check`
  * `$V/bin/pytest -rs -k "suite2 and (tool or code)"`
  * the standard gate
* **Evidence:**
  * counts
  * the pinning test output
  * the skip report
* **Commit gate:** one commit. Subject: `Add coding-with-tools evaluation tasks with pinned follow-ups`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 2.4: `vision` tasks

* **Read first:**
  * `protocol/openai.py` (typed content parts)
  * `routing/requirements.py` (vision requirement)
  * `tests/test_multimodal.py`
  * `evaluation/harness.py` (`_request_body`)
* **Objective:**
  * Produce at least 50 tasks whose images are generated synthetically by the generator: shapes, counts, colours
    and printed text, made with Pillow from the `dev` extra at generation time and stored inline as small
    base64 PNGs.
  * Scorers are exact: a count, a colour word or the printed token.
* **Scope clarification (orchestrator, after the read-only audit; G1(a), G2(a), G3 approved):**
  * Dataset: 60 tasks in six disjoint 10-task families, 30 calib and 30 test; category `document_vision`;
    `max_output_tokens: 64`; one synthetic inline PNG per task. Count tasks use `number` with `tol` 0; colour and
    token tasks use `contains`, with instructions to answer with the sole word or digits only and answer sets
    in which no answer is a substring of another. The existing suite 2 files stay byte-identical.
  * Scorers (G1(a)): `score()` and `SCORER_VERSION` semantics are unchanged. The docs state the limits under
    the dataset's controlled answers: `number` reads the last number in the answer, and `contains` is a
    case-insensitive substring test. No stricter scorer is claimed than exists.
  * Images: Pillow draws only deterministic axis-aligned shapes and a fixed 5x7 glyph table, with a fixed
    palette. Bytes come from a standard-library PNG encoder (filter-0 rows; fixed IHDR, PLTE, IDAT and IEND
    chunks; zlib level 0; CRC32; no metadata), never from Pillow's version-dependent PNG save. Nothing is
    generated from outside the repository. The vision file is at most 2 MiB.
  * Validator (G3): the suite 2 schema validator is extended additively so a vision task needs exactly one
    inline `data:image/png;base64` image part and remote or file URLs are refused. The new vision test decodes
    and verifies every PNG and its answer.
  * Records (G2(a)): suite 2 vision scorer details are stored and logged value-free (correct or incorrect) in
    the harness; `scoring.py` is unchanged. Tests show no prompt, base64 data or answer value in decision,
    checkpoint or log records.
  * Allowed files: `scripts/gen_suite2.py`; the new fixture `suite2-vision.jsonl`; a new
    `tests/test_suite2_vision.py`; exact `GENERATED` and hash updates in `tests/test_suite2_generation.py`;
    additive vision validation and the docstring count in `tests/test_suite2_schema.py`;
    `docs/evaluation-suite2.md`; this section; `docs/progress.md`; `PLAN.md`; the `site/facts.py` test count;
    `evaluation/harness.py` (value-free detail handling only); `tests/test_judge.py` (the exact-hash test's name
    and docstring and its exact harness SHA-256 pin only; the unchanged `scoring.py` pin and both exact-hash
    assertions stay). No change to `scoring.py`,
    protocol, routing, eligibility, `fakebackend.py`, `pyproject.toml` or dependencies, `tasks.jsonl` or
    published reports.
* **Non-goals:**
  * third-party images
  * remote image URLs (the gateway never fetches them by default)
* **Acceptance criteria:**
  * The total suite2 vision file stays at or under 2 MiB.
  * A test proves a vision task with no vision-capable deployment yields 422 naming the vision blocker. The
    image is never dropped and answered text-only.
* **Commands:**
  * `$V/bin/python scripts/gen_suite2.py --check`
  * `$V/bin/pytest -rs -k "suite2 and vision"`
  * the standard gate
* **Evidence:**
  * counts
  * file size
  * the 422 test output
* **Commit gate:** one commit. Subject: `Add synthetic vision evaluation tasks`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 2.5: `long_context` tasks with realistic token budgets

* **Read first:**
  * `routing/tokens.py`, `config.py` (`TokenEstimateConfig`)
  * `routing/eligibility.py` (context exclusion and remedies)
  * `tests/test_tokenization_context.py`, `tests/test_token_calibration.py`
* **Objective:**
  * Produce at least 50 retrieval-in-long-document tasks at 8K, 16K, 32K and 64K estimated tokens, generated
    from seeded synthetic text.
  * Each task declares `budget.max_tokens` and an input-size class.
  * Tasks exceeding every deployment's served context must yield 422 with context blockers.
* **Non-goals:** changing token estimation or served-context assumptions.
* **Acceptance criteria:**
  * Budgets are recorded in the report's conditions.
  * Fixture tests cover the 422 context path and a fitting path.
  * Generated file sizes are reported. If the total exceeds 20 MiB, generate the text at load time from the
    seed instead of storing it, and test that the generation is deterministic.
* **Commands:**
  * `$V/bin/python scripts/gen_suite2.py --check`
  * `$V/bin/pytest -rs -k "suite2 and long_context"`
  * the standard gate
* **Evidence:**
  * the size table
  * the budget table
  * test output
* **Commit gate:** one commit. Subject: `Add long-context evaluation tasks with explicit budgets`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 2.6: `research` tasks (offline source snapshots)

* **Read first:**
  * `routing/research.py`, `hosted_tools.py`
  * `tests/hosted_fixtures.py`, `tests/test_research_routing.py`
  * `docs/roadmap.md` (R1, to keep the scope distinct)
* **Objective:**
  * Produce at least 50 tasks that supply synthetic source passages in the request, or through a fixture tool
    returning canned passages.
  * Each task asks a question with a gold answer and a required source id.
  * The scorer checks both the answer and the cited source id.
  * Include unanswerable cases whose gold answer is an abstention.
* **Non-goals:**
  * live web search
  * R1 receipts
  * claim-level adjudication
* **Acceptance criteria:**
  * No network access: a test asserts the fixture transport is used.
  * Abstention tasks are scored separately and reported with their own denominator.
* **Commands:**
  * `$V/bin/python scripts/gen_suite2.py --check`
  * `$V/bin/pytest -rs -k "suite2 and research"`
  * the standard gate
* **Evidence:**
  * counts (answerable and abstain)
  * test output
* **Commit gate:** one commit. Subject: `Add offline research evaluation tasks with source checks`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 2.7: Statistics (bootstrap CIs, latency percentiles, violation rate)

* **Read first:**
  * `evaluation/harness.py` (`_wilson`, `summarize`, p95 computation near lines 378 and 568)
  * `tests/test_evaluation.py`
* **Objective:**
  * Add `evaluation/stats.py`, using the standard library only. It provides:
    * seeded percentile bootstrap 95% CI, 10,000 resamples by default
    * paired bootstrap for the difference against a baseline over the same tasks
    * median and p95 using a documented nearest-rank or linear method
    * capability-violation rate with its own CI
  * Stratified results are reported per stratum and pooled with stratum weights stated.
* **Non-goals:**
  * changing `_wilson` or the existing report numbers
  * adding numpy or scipy to core
* **Acceptance criteria:**
  * `tests/test_eval_stats.py` checks:
    * known distributions: an all-success CI collapses correctly, and a known mean lies within the CI at the
      stated seed
    * determinism under a seed
    * paired difference equals 0 for identical arms
    * percentile edge cases (n = 1, 2, 20)
* **Commands:**
  * `$V/bin/pytest -rs tests/test_eval_stats.py`
  * the standard gate
* **Evidence:** test output; stats function signatures.
* **Commit gate:** one commit. Subject: `Add seeded bootstrap intervals and latency percentiles`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 2.8: Strongest single-model baseline and paired comparison

* **Read first:**
  * `evaluation/harness.py` (`evaluate`, fixed-strong and fixed-fast selection, `rules_policy`, `run_simulated`,
    `restrict_auto_alias`)
* **Objective:**
  * Select the strongest single-model baseline on the calibration split only. It is the highest pooled success,
    with ties broken by lower p95.
  * Compare `auto` against it on the test split with paired bootstrap per stratum and pooled.
  * Fixed-fast stays as a second baseline.
  * Record that no routing weight was tuned on the test split, with config hashes.
* **Non-goals:** changing routing weights; claiming superiority without the CI excluding 0.
* **Acceptance criteria:** a simulated-mode test shows:
  * the baseline chosen from calibration
  * the paired comparison present per stratum
  * a "not established" label when the CI includes 0
* **Commands:**
  * `$V/bin/pytest -rs -k "suite2 and baseline"`
  * the standard gate
* **Evidence:** a simulated report excerpt.
* **Commit gate:** one commit. Subject: `Compare auto with the strongest single-model baseline`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 2.9: Reproducible Markdown and HTML report

* **Read first:**
  * `evaluation/harness.py` (`render_report`, `run_eval_cli`)
  * `cli.py` (`eval` parser)
  * `site/components.py` (`benchmark_table`)
* **Objective:**
  * Add `--suite suite2`, `--report-md PATH` and `--report-html PATH` to `modelsaar eval`.
  * Reports are deterministic: no wall-clock timestamps in the body, and conditions are listed with hashes.
  * The HTML is self-contained, with no external assets and no script.
  * Reports contain task ids and scores only, never prompt or completion text.
* **Non-goals:**
  * publishing reports to the site
  * changing the existing text report
* **Acceptance criteria:**
  * Two simulated runs with the same seed produce byte-identical Markdown and HTML (sha256 shown).
  * A canary string present in a task prompt is absent from both reports and from the JSON records.
* **Commands:**
  * `$V/bin/modelsaar eval --mode simulated --suite suite2 --seed 7 --report-md /private/tmp/r1.md --report-html /private/tmp/r1.html`
    run twice
  * `shasum -a 256` on both outputs
  * the standard gate
* **Evidence:**
  * hashes
  * a report excerpt
  * canary test output
* **Commit gate:** one commit. Subject: `Render reproducible Markdown and HTML evaluation reports`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.

### WO 2.10: Phase 2 closeout

* **Read first:**
  * `docs/evaluation.md`, `docs/evaluation-suite2.md`
  * `docs/site-claims.md`, `site/claims.json`
  * `docs/progress.md`, `PLAN.md`
* **Objective:**
  * Document the suite and its commands.
  * Register any docs claims: simulated evidence only. A live comparison is **NOT RUN**, pending the user's
    decision on a GX10 window.
  * Update `PLAN.md` §8 and `docs/progress.md`.
* **Non-goals:**
  * live runs
  * changing site benchmark numbers
* **Acceptance criteria:**
  * The full gate is green.
  * The registry validator passes.
  * The phase report is delivered.
* **Commands:**
  * the standard gate
  * `$V/bin/modelsaar eval --mode simulated --suite suite2 --limit 60`
* **Evidence:** the Phase 2 report.
* **Commit gate:** one commit. Subject: `Document the stratified evaluation suite and record Phase 2`.
* **Invariants:**
  1. Logs, decisions and exports contain no prompt or completion text by default.
  2. Capabilities are `supported`/`unsupported`/`unknown`; `unknown` never qualifies; unserviceable requests return HTTP 422 with blockers and remedies; images, tools and schemas are never silently dropped.
  3. Tool follow-up turns stay pinned to the originating deployment with `failover_allowed=false`.
  4. Core dependencies stay lean; heavy PII, cloud and tray dependencies are optional extras.
  5. Every site or docs claim is backed by passing fixture or live evidence, or labelled **NOT RUN**.
  6. Never delete, skip or weaken tests or assertions.
  7. One feature branch per phase; small imperative commits only after independent validation; no remote writes or pushes.
