# Evaluation suite 2: strata, schema and splits

Suite 2 (`suite2`) is a planned, stratified synthetic task suite for `modelsaar eval`. This page defines its
schema and lists the generated files. Three of the six strata exist (WO 2.2: `general_chat` and
`strict_json`; WO 2.3: `coding_with_tools`); the other three are written in WO 2.4–2.6. **No suite 2 task has
been run against a model.**

The existing 47-task set (`src/modelsaar/evaluation/fixtures/tasks.jsonl`, described in
[Evaluation](evaluation.md)) and its published results are unchanged. Suite 2 is additive. `modelsaar eval`
still reads only `tasks.jsonl`, and no command-line option loads suite 2 files yet. The harness can run a suite 2
task handed to it, including the two-turn tool tasks below (tests do this on fake backends).

## Files

One flat JSON Lines file per stratum, beside `tasks.jsonl`:

```text
src/modelsaar/evaluation/fixtures/suite2-<stratum>.jsonl
```

The package's existing package-data glob (`evaluation/fixtures/*.jsonl`) ships these files without a
`pyproject.toml` change. A file whose name starts with `suite2-` but does not name one of the six strata is
refused.

## Strata

There are six strata, spelled exactly as below. Each stratum needs **at least 50 tasks**, and the suite needs
**at least 300**.

| stratum | what it covers | scorers that apply |
|---|---|---|
| `general_chat` | everyday questions, advice and short rewrites | `nonempty`, `contains`, `contains_any`, `number` |
| `coding_with_tools` | code to write and tools to call | `code_exec`, `tool_call`; a two-turn task's final turn: `contains`, `contains_any`, `number` |
| `vision` | questions about an image in the request | `contains`, `contains_any`, `number` |
| `strict_json` | answers that must be JSON matching a schema | `json_schema` |
| `long_context` | questions over a long supplied text | `contains`, `contains_any`, `number`, `json_schema` |
| `research` | questions answered from supplied offline source snapshots | `contains`, `contains_any`, `number` |

The scorers are the seven that exist in `src/modelsaar/evaluation/scoring.py`: `nonempty`, `contains`,
`contains_any`, `number`, `json_schema`, `tool_call` and `code_exec`. Their rules are in
`src/modelsaar/evaluation/fixtures/README.md`. A task naming any other scorer is refused. The column above
records which scorers each stratum is expected to use. The validator enforces only that a scorer is one of the
seven, not this column.

**Validation boundary:** the WO 2.1 validator checks only the scorer type, `expected.type`. The fields each
scorer needs (`value`, `tol`, `schema`, `checks`, `name`, `args_contains`, `harness`, `stdout`, `timeout_s`) follow
`src/modelsaar/evaluation/scoring.py`. The validator does not check them; the task fixtures written in later
orders exercise them. WO 2.3 added two checks, for tool tasks only: `tools` and `follow_up` (below).

## Record schema

Each line of a suite 2 file is one JSON object with these required fields:

| field | rule |
|---|---|
| `id` | a non-empty string, unique across all suite 2 files |
| `stratum` | one of the six strata, and the stratum named by the file |
| `template_family` | a non-empty string naming the template the task was written from |
| `split` | `calib` or `test`, the same values as `tasks.jsonl` |
| `category` | an existing routing task label (`TASKS` in `src/modelsaar/routing/requirements.py`), so the harness and routing-label accuracy can use the task |
| `messages` | a non-empty list: the OpenAI-style request messages |
| `budget` | an object: `max_output_tokens` (required) and `max_input_tokens` (optional), each a positive integer; no other keys |
| `expected` | an object whose `type` is one of the seven scorers; the scorer's own fields follow `scoring.py` |

Optional request fields (`tools`, `response_format`) follow `tasks.jsonl`. When `tools` is present (WO 2.3):

* it is a non-empty list of function tools, each with a non-empty name;
* each tool's `parameters` is an object schema using only `type`, `properties`, `required`,
  `additionalProperties` and `items` (what the scorer's schema check enforces), with `required` naming declared
  properties;
* a `tool_call` expectation names one of the task's tools, and its `args_contains` keys are required parameters
  of that tool.

**Two-turn tool tasks** (WO 2.3) add an optional `follow_up` object with exactly two keys:

| field | rule |
|---|---|
| `tool_result` | a non-empty string: the tool output the harness sends back after turn 1 |
| `expected` | the final turn's scorer: `contains`, `contains_any` or `number` |

A task with `follow_up` must be a `tool_call` task with `tools`. Its `messages`, `tools` and `expected` describe
turn 1. The fixture holds no tool call and no tool call id: the harness takes both from the deployment's actual
turn-1 answer.

The budget is a per-task declaration that the harness does not read yet. It still sends `max_tokens` 400 on
every request, including both turns of a two-turn task. WO 2.3 changed the harness only to run two-turn tool
tasks, not to apply budgets. Realistic per-stratum budgets are set in WO 2.5; making the harness use them is
still a later change.

## Splits

* Calibration (`calib`) and test (`test`) tasks come from **disjoint template families**.
* A `template_family` value appears in only one split across the whole suite, not just within one stratum.
* Calibration therefore never sees the phrasing of a test task.

## Provenance

* Suite 2 content is **original synthetic content** written for ModelSaar, under Apache-2.0 like the gateway.
* It contains no third-party dataset content.
* Images, source snapshots and long texts used by tasks must be original or generated for ModelSaar under the
  same rule.
* This rule is documented here and checked in review; no record field carries it.

## Validation

`tests/test_suite2_schema.py` holds the validator. It uses the Python standard library and the routing labels
only.

It refuses:

* a line that is not a JSON object;
* a missing required field;
* an unknown or mismatched stratum, an unknown split, a category that is not a string or not a routing label,
  or an unknown scorer;
* an empty id, template family or message list;
* a budget that is not an object, lacks `max_output_tokens`, holds a non-positive or non-integer value, or
  has another key;
* a template family in both splits;
* an id repeated across files;
* a `suite2-` file that names no stratum.

Its fixtures check each refusal and accept a valid two-task suite. The same test validates every
`suite2-*.jsonl` file that exists.

The count rule (at least 50 per stratum and 300 in total) is unit-tested on fixtures. It applies to the real
files once all six stratum files exist. Until then the real-file count check is **NOT RUN**: after WO 2.3 three
of the six stratum files exist.

## Generated files

`scripts/gen_suite2.py` writes the suite 2 files from templates and word lists held in the script. It uses the
standard library only and calls no model.

```bash
python scripts/gen_suite2.py            # write the files and print their SHA-256
python scripts/gen_suite2.py --check    # regenerate in memory and compare; writes nothing
```

* The output is byte-stable UTF-8 JSON Lines. Each line is one task with sorted keys, in a fixed id order.
* Each template family draws from its own `random.Random`, seeded with `"<seed>:<family>"` (default seed
  20261207).
* `--check` exits 1 and names each file that is missing or differs.

| file | tasks | calib families (10 tasks each) | test families (10 tasks each) | scorers | category | `max_output_tokens` |
|---|---|---|---|---|---|---|
| `suite2-general_chat.jsonl` | 60 (30 calib, 30 test) | `gc-echo-word`, `gc-capital`, `gc-list-count` | `gc-plural`, `gc-opposite`, `gc-word-count` | `contains`, `contains_any`, `number` (no `nonempty`, no LLM judge) | `conversation` | 128 |
| `suite2-strict_json.jsonl` | 60 (30 calib, 30 test) | `sj-contact`, `sj-order`, `sj-parity` | `sj-event`, `sj-reading`, `sj-colours` | `json_schema` | `extraction` | 256 |
| `suite2-coding_with_tools.jsonl` | 60 (30 calib, 30 test) | `ct-shell-call`, `ct-read-followup`, `ct-code-func` | `ct-search-call`, `ct-grep-followup`, `ct-code-transform` | `tool_call` (+ `number` for the final turn of the follow-up families), `code_exec` | `agent` (tool tasks), `coding` (`code_exec`) | 512 |

**Strict JSON tasks:**

* Each `strict_json` task sends `response_format` `{"type": "json_schema", "json_schema": {"strict": true, ...}}`.
  Its schema is identical to `expected.schema`.
* Every schema is a top-level object with `additionalProperties: false` and every property required. It uses
  only `type`, `properties`, `required`, `additionalProperties` and `items`, the keywords the scorer's schema
  check enforces.
* `checks` cover every property: each extracted value (name, email, age, item, quantity, price, number, parity,
  title, date, city, value, unit, the colour list and its count) is compared exactly. The scorer verifies the
  schema shape plus `checks` only, so an unchecked property could pass with a wrong value. List and string
  checks are exact: order and case must match.
* Routing such a task needs a deployment whose `json_schema` capability is `supported`. When none is, the
  gateway answers HTTP 422 with a `json_schema` blocker per deployment and remedies; it does not drop the schema.

**Content:** names are invented combinations. Email addresses use the reserved `example.org` and
`example.com` domains.

**Tests** (`tests/test_suite2_generation.py`):

* the generator is deterministic and matches the files, and `--check` is read-only and detects drift;
* the counts and families above;
* every task's gold answer passes the real scorer, and a wrong answer fails it; for strict tasks, a wrong
  value in each checked property, one at a time, fails;
* strict answers that break the schema or come in a code fence fail;
* every strict task gets 422 when no deployment is schema-capable, with no backend call and no prompt text in
  the decision record or error body;
* a strict task routes to the verified schema-capable deployment.

All of this runs against fake backends on loopback. `modelsaar eval` still reads only `tasks.jsonl`, so running
suite 2 through it is **NOT RUN**.

### coding_with_tools (WO 2.3)

The 60 tasks: 20 single tool calls (`ct-shell-call`, `ct-search-call`), 20 two-turn follow-ups
(`ct-read-followup`, `ct-grep-followup`) and 20 `code_exec` tasks (`ct-code-func`, `ct-code-transform`). A
`code_exec` task's expected stdout is computed by the generator from reference functions in the script; no model
code runs.

**The two-turn path** (`src/modelsaar/evaluation/harness.py`):

1. The harness sends turn 1 and records its deployment, request id and fingerprint.
2. Turn 1 must be a valid call of the expected tool (the `tool_call` scorer). Otherwise the task fails and turn 2
   is not sent (`continuity: not_reached`).
3. The harness appends the actual assistant tool call, with the id the deployment issued, and a `tool` message
   carrying that id and the fixture's `tool_result`. It then sends turn 2 with the same tools. The gateway pins
   the round trip because it saw that id in turn 1.
4. Turn 2's deployment, request id and fingerprint are recorded under `turn2`.
5. The task passes only when turn 2 is answered (HTTP 200) by the same deployment as turn 1
   (`continuity: same`) and the answer scores against `follow_up.expected`.
   * A different deployment fails the task even when the text scores (`continuity: moved`).
   * A refused turn 2, such as HTTP 422 for a broken pin, also fails it (`continuity: not_answered`).
6. `score()` and `SCORER_VERSION` are unchanged.
7. Checkpoint resume checks both turns' deployments. Single-turn records are checked as before.

**`code_exec`** stays sandbox-or-skip. With no isolation backend a task is skipped, never run, and counted as
skipped rather than scored.

**Tests** (`tests/test_suite2_coding_with_tools.py`, run on fake backends; no model, sandbox or network):

* the counts, families and mix above, and that the fixture holds no tool call ids;
* tool schemas and `args_contains`;
* every gold tool call passes the real scorer, and calls without an id, with the wrong name, missing or wrong
  arguments, or plain text fail;
* `code_exec` scoring through an injected runner that returns a trusted result record and executes nothing;
  skipping without a backend;
* every follow-up task through the harness and a fake gateway:
  * turn 2's decision record has `failover_allowed: false` and `pin_reason: tool_round_trip`;
  * both turns' deployments match, and the pinned id is the one issued in turn 1;
* negative controls:
  * a transcript with an invented id is not pinned;
  * a pin broken by disabling the turn-1 deployment gives 422 `affinity_broken` and fails the task;
  * scripted runs fail on another deployment, a refused turn 2, or an invalid turn 1;
* checkpoint resume for both turns;
* a `run_simulated` run;
* every tool task gets 422 with blockers and remedies, and reaches no backend, when no deployment is
  tool-capable;
* no prompt, tool-result text, argument values or completion text in decision records, checkpoint records or
  harness log lines.

## Not covered here

* Writing the remaining tasks: `vision`, `long_context` and `research` (WO 2.4–2.6).
* Statistics (WO 2.7).
* The baseline comparison (WO 2.8).
* The report (WO 2.9).
* Live runs against a real backend: **NOT RUN**. They need the GX10 or another real backend and the user's
  decision.
