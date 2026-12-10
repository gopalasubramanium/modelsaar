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
* **Scope clarification (orchestrator, after the read-only audit; decisions 1–5 approved):**
  * Budget (1): `budget.max_tokens` is kept as written and means the task's declared output allowance. The
    schema accepts it as an exclusive alias of `max_output_tokens`: a budget holds exactly one of the two.
    `max_input_tokens` holds the task's class ceiling. Budgets are not applied to requests: the harness still
    sends `max_tokens: 400`, and the docs and a test say so.
  * Size classes (2): `input_size_class` is a bucket of the existing estimator's input estimate, with half-open
    ranges `8k` (4096, 8192], `16k` (8192, 16384], `32k` (16384, 32768] and `64k` (32768, 65536]. Documents are
    generated to about 85–95% of their class ceiling. The class is an input-estimate bucket only, not a fit
    guarantee (orchestrator steering correction during implementation attempt 1; an earlier sentence here said
    every task needs a context above its class ceiling, which is false for these targets). A deployment fits a
    task exactly when its served context is at least the required total: input estimate + output allowance (the
    request's `max_tokens`, 400 from the harness) + the 2048 reasoning allowance when the deployment supports
    thinking. Class membership is proven through the existing estimator; fitting and exclusion are proven
    through unchanged eligibility with test contexts just above and below each task's actual required total,
    with and without the reasoning allowance. The context-only 422 proof uses a controlled test gateway with
    local fake deployments only and no remote model, every context below each 64k task's exact required total:
    every 64k task gets HTTP 422 with exactly one context blocker per deployment, the context remedy, and no
    backend request. Separately, against the default fake inventory every 64k task also gets 422, with context
    blockers on the local deployments (at most 32768) and only the `local_only` locality blocker on the remote
    `cloud:latest` (128000); that test shows the remote exclusion and is kept. No serving assumption changes.
  * Dataset (3): 60 tasks in six 10-task families, three wholly calib and three wholly test; each family has 3,
    3, 2 and 2 tasks in the 8k, 16k, 32k and 64k classes (18/18/12/12 in all, at least 6 per class per split).
    Seeded synthetic retrieval documents from the generator's per-family seed pattern; the existing suite 2
    files stay byte-identical. The file is stored as a fixture: the estimated ~4.6 MB is below the 20 MiB
    threshold, so load-time generation does not apply.
  * Records (4): `long_context` scorer details are stored and logged value-free (invariant 1), with an exact
    update of the harness pin in `tests/test_judge.py`. `score()` and `SCORER_VERSION` are unchanged.
  * Report conditions (5): when `evaluate` receives `long_context` suite 2 tasks, the report's `conditions`
    gain a compact table of tasks per input-size class and declared budget, merged with the caller's
    conditions. No suite 2 CLI loading is added. A test covers this metadata; no live run.
  * Docs stay honest: simulated scores do not measure long-context accuracy, and every unrun check is labelled
    **NOT RUN**.
  * Allowed files: `scripts/gen_suite2.py`; the new fixture `suite2-long_context.jsonl`; a new
    `tests/test_suite2_long_context.py`; exact generation pins in `tests/test_suite2_generation.py` (including
    a WO 2.4 vision hash pin); additive validation in `tests/test_suite2_schema.py` (`input_size_class` and
    the exclusive `max_tokens` alias); `docs/evaluation-suite2.md`; this section; `docs/progress.md`;
    `PLAN.md`; the `site/facts.py` test count; `evaluation/harness.py` (value-free `long_context` details and
    the report-conditions table only); `tests/test_judge.py` (the exact-hash test's name, docstring and exact
    harness pin only). No change to the tokenizer, `config.py`, eligibility, routing, adapters,
    `fakebackend.py`, `scoring.py`, dependencies, `tasks.jsonl` or published reports.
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

### WO 2.5a: Value-free evaluator outcome details (invariant 1 remediation)

Inserted by the orchestrator after the WO 2.6 audit (finding D7), to run and commit **before** WO 2.6. It is
its own atomic order with its own three-attempt limit and commit; it is not folded into WO 2.6.

* **Read first:**
  * `evaluation/harness.py` (`run_one`, `_follow_up`, `_resumable`, `_finish`, `summarize`, the oracle in
    `evaluate`, `run_eval_cli`, `_tool_detail`, `_final_detail`, `_vision_detail`, `_ANSWER_ONLY_STRATA`)
  * `evaluation/scoring.py` (every scorer's detail string; read only, not changed)
  * `evaluation/judge.py` (records hold booleans only; no change expected)
  * `server.py` upstream-error relay and `adapters/base.py` `_post_json` (backend error text up to 500 chars)
  * `docs/evaluation.md` (checkpoint wording), `docs/evaluation-suite2.md` (records sections)
  * frozen `tests/independent_review_2026_10_11/test_evaluator_remaining_contracts.py` and
    `tests/independent_review_2026_10_12/test_checkpoint_closure.py` (pins `checkpoint_format == 2`)
* **Problem (audit, read-only, recorded before authoring):** `score()` returns a detail string that can quote
  the expected value and parts of the model's reply. The harness stores it verbatim as the record's `detail`
  except for suite 2 tool tasks and the `vision` and `long_context` strata. A record's `detail` reaches the
  checkpoint JSONL (`_finish`), `report["records"]` (written by `--out`), the oracle entry, and, for skipped
  tasks, `summarize`'s `skip_reasons` and the printed report.
  * Confirmed raw paths:
    * `general_chat` (60 tasks): `contains` / `contains_any` details name the expected value(s);
      `number` details give the reply's last number and the expected one.
    * `strict_json` (60): `json_schema` failures give `field k=<reply value> != <expected value>`.
    * `coding_with_tools` `code_exec` (20, no tools, so `_value_free` is false): failures quote up to 200
      characters of captured output, the expected output, up to 300 characters of stderr, and runner error
      text naming identifiers from the model's code.
    * the legacy `tasks.jsonl` path (all 47 tasks, every scorer), including `tool_call` success details that
      list argument names and expected argument substrings.
  * Possible path, not observed in a fixture: for a non-200 answer the harness stores
    `HTTP <status>: <code>: <message[:160]>`. For `upstream_*` codes the message is the backend's own error
    text, relayed after secret redaction only, so it could quote the request.
  * Already value-free (no change): suite 2 tool tasks (both turns), `vision`, `long_context`, the
    `nonempty` scorer, transport errors, the turn-2 `moved` detail (deployment ids), skipped `code_exec`
    reasons (sandbox availability), the judge's records (booleans), the stderr progress lines (ids only).
* **Objective:** store only value-free outcome details on every evaluator path, with scoring unchanged.
  * One mapping in the harness turns `(task, ok, raw detail)` into a value-free detail; `run_one`, both turns
    of `_follow_up`, and records reused by `--resume` go through it. The existing value-free strings stay
    byte-identical: `answer: correct|incorrect` (vision, long_context), `tool call <name>: <reason>` (suite 2
    tool tasks) and the two-turn final-turn detail `final answer: correct|incorrect` (WO 2.3).
  * Proposed vocabulary (exact, finalised in review): `contains`, `contains_any`, `number` →
    `answer: correct|incorrect`; `json_schema` → `json: correct`, `json: not JSON`, `json: schema mismatch`,
    `json: a checked field differs`; `tool_call` → the existing `_tool_detail` for every task; `code_exec` →
    `[<backend>] passed` or `[<backend>] failed: <fixed classes>` (exit code number, no result record, model code
    did not run, harness did not complete, output differs), never output, stderr or runner error text;
    `skipped: ...`, `nonempty`, `empty`, `malformed response` and `unknown scorer` stay as they are.
  * Non-200: gateway-generated codes keep their message (it names locations, blockers and remedies, not
    request values); `upstream_*` codes keep status and code and replace the message with a fixed
    "upstream message withheld".
  * Resume: `checkpoint_format` stays 2 (a frozen test pins it). A reused record's `detail` passes through the
    same mapping before it enters the run's records and report. Checkpoint lines already on disk are not
    rewritten.
* **Non-goals:**
  * changing `score()`, `SCORER_VERSION`, task fixtures, `tasks.jsonl` or the generator;
  * changing gateway logging, decision records or error bodies;
  * rewriting published artefacts under `docs/live-runs/` (the phase constraint keeps them unchanged; they
    contain raw details from before this order, which the docs will say).
* **Acceptance criteria:**
  * For every scorer and both turn kinds, a regression test sends replies carrying unique sentinel text and
    asserts that no sentinel, expected value, prompt text, tool result or captured output reaches the record,
    the checkpoint line, `report["records"]`, `skip_reasons`, the rendered report or stderr.
  * The tests cover the legacy `tasks.jsonl` path and every existing suite 2 stratum, `code_exec` with a stub
    runner, an `upstream_error` reply carrying a sentinel, and a resumed raw record.
  * `ok`, the success rates and every denominator are unchanged; `scoring.py` and `SCORER_VERSION` keep their
    pins.
  * Exact pin updates only: the harness hash in `tests/test_judge.py`, and any assertion on a now-withheld
    raw detail (exact value; never removed or loosened).
  * `docs/evaluation.md`, `docs/evaluation-suite2.md` and `docs/verification-report.md` (the sentence about
    record contents) say what records hold and that older checkpoints and published runs hold raw details.
* **Allowed files:** `src/modelsaar/evaluation/harness.py`; a new `tests/test_eval_record_privacy.py`;
  exact-value updates in `tests/test_judge.py`, `tests/test_evaluation.py` and the `tests/test_suite2_*.py`
  files where a record detail is asserted; `docs/evaluation.md`, `docs/evaluation-suite2.md`,
  `docs/verification-report.md` (that sentence only); this section; `docs/progress.md`; `PLAN.md`; the
  `site/facts.py` test count. Frozen `tests/independent_review_*` are not edited.
* **Commands:** `$V/bin/ruff check src tests`; `$V/bin/pytest -rs tests/test_eval_record_privacy.py`; the
  evaluation, judge and suite 2 tests; `$V/bin/python scripts/gen_suite2.py --check`; collection against the
  site count; `git diff --check`; the standard gate.
* **Evidence:** the path table above with before and after details; test output; the unchanged fixture,
  `scoring.py` and `SCORER_VERSION` pins.
* **Commit gate:** one commit after independent validation. Subject:
  `Keep evaluator outcome details free of task and answer text`.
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
* **Scope decisions (orchestrator, after the read-only audit; recorded before authoring):** WO 2.6 starts
  only after WO 2.5a is committed, and then uses its value-free detail mapping.
  * D1 Scorer: the existing `json_schema` scorer with exact `checks` on `answer` and `source_id`; no new
    scorer, no `SCORER_VERSION` change. The research row of the strata table in `docs/evaluation-suite2.md`
    gains `json_schema`.
  * D2 Request: the prompt asks for the JSON object; no `response_format`, so no `json_schema` capability is
    required to route the tasks.
  * D3 Category: `rag`, with wording that avoids research-intent phrases (proven with `research_intent`).
  * D4 Abstention: 60 tasks, 48 answerable and 12 unanswerable (two per family, six per split); the fixed gold
    pair `{"answer": "UNANSWERABLE", "source_id": "NONE"}`; a top-level boolean `answerable` on every research
    task, checked by the schema validator. Every research record carries a required boolean `abstained`
    (clarification 1, orchestrator review): computed in memory only, true exactly when the reply parses as a
    JSON object equal to the abstention pair (`answer` `UNANSWERABLE`, `source_id` `NONE`), false otherwise
    (including a reply that is not JSON or not a 200). No answer text is stored.
  * D5 Reporting: every task stays in the overall totals; a `research_outcomes` report block gives answerable
    and unanswerable results with separate denominators. Alongside accuracy it gives, with explicit
    denominators, the false-abstention count and rate over answerable tasks (abstained when an answer was
    there) and the correct-abstention count and rate over unanswerable tasks.
  * D6 Harness: value-free research details (through WO 2.5a's mapping) and the `research_outcomes` block,
    with tests and an exact harness pin update.
  * Passages are in the request. No-network acceptance (clarification 2, orchestrator review), deterministic
    and all-local: all 60 fixtures run through a test gateway and the fake backend while socket connections
    are guarded; the guard fails before any non-loopback connection is made; only the expected loopback
    gateway and fake-backend ports are contacted; the fake backend saw every request; no task has tools or a
    URL; hosted tools are off; and a reserved external address (TEST-NET, 192.0.2.1) as a negative control is
    refused by the guard before any traffic.
  * Record privacy (orchestrator, during attempt 1): `tests/test_eval_record_privacy.py` includes
    `suite2-research` in its sweeps and checks that the saved report and checkpoint gain only the boolean
    `abstained` and the aggregate `research_outcomes` counts, denominators and rates, with no passage, question,
    expected answer, source or model reply text. Its existing all-strata privacy assertion stays active.
  * Answerability marker (orchestrator, during attempt 1): the validator requires `answerable` as a real
    boolean on every research task and refuses a missing or non-boolean marker; `answerable=false` requires
    exactly the UNANSWERABLE/NONE gold pair, `answerable=true` a gold answer and source that are not that pair.
    Tests assert exactly 8 answerable and 2 unanswerable per family, 48/12 in total, and refuse a corrupted copy
    of the real file written to `tmp_path`, leaving the generated fixture unchanged.
  * Research scorer and schema (orchestrator, independent review of attempt 1): the validator requires every
    research task's `expected.type` to be `json_schema`, its schema to be exactly an object of two string
    properties `answer` and `source_id`, both required, with `additionalProperties` false (no other schema key),
    and its `checks` to compare exactly `answer` and `source_id`, each a string. The real fixture is unchanged.
* **Allowed files (WO 2.6):**
  * `scripts/gen_suite2.py`, new `src/modelsaar/evaluation/fixtures/suite2-research.jsonl`
  * `src/modelsaar/evaluation/harness.py` (`abstained`, `research_outcomes`; `scoring.py` unchanged)
  * new `tests/test_suite2_research.py`; `tests/test_suite2_schema.py`, `tests/test_suite2_generation.py`,
    `tests/test_eval_record_privacy.py`, `tests/test_judge.py` (exact harness pin only)
  * `docs/evaluation-suite2.md`, `docs/work-orders/phase-2-eval.md`, `docs/progress.md`, `PLAN.md`,
    `site/facts.py` (test count only)
* **Non-goals:**
  * live web search
  * R1 receipts
  * claim-level adjudication
* **Acceptance criteria:**
  * No network access: a test asserts the fixture transport is used (as expanded by clarification 2 above).
  * Abstention tasks are scored separately and reported with their own denominator.
  * The validator refuses a research task with a scorer other than `json_schema`, a missing source check, an
    extra check key, a property type other than string, a missing required key, `additionalProperties` other
    than false, or any other schema change; tests show each refusal, including in a corrupted copy of the real
    file in `tmp_path`, with the fixture unchanged.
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
