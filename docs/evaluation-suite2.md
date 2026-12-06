# Evaluation suite 2: strata, schema and splits

Suite 2 (`suite2`) is a planned, stratified synthetic task suite for `modelsaar eval`. This page defines its
schema. **No suite 2 task exists yet:** the tasks are written in Phase 2 work orders WO 2.2–2.6, and nothing
here has been run against a model.

The existing 47-task set (`src/modelsaar/evaluation/fixtures/tasks.jsonl`, described in
[Evaluation](evaluation.md)) and its published results are unchanged. Suite 2 is additive. The harness still
reads only `tasks.jsonl`, and no harness option loads suite 2 files yet.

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
| `coding_with_tools` | code to write and tools to call | `code_exec`, `tool_call` |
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
orders exercise them.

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

Optional request fields (`tools`, `response_format`) follow `tasks.jsonl`.

The budget is a per-task declaration. The harness does not read it yet: it still sends `max_tokens` 400 for
every task. Realistic per-stratum budgets are set in WO 2.5, and the harness change belongs to a later order.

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
files once all six stratum files exist. Until then the real-file count check is **NOT RUN**: no suite 2 task
file exists after WO 2.1.

## Not covered here

* Writing tasks (WO 2.2–2.6).
* Statistics (WO 2.7).
* The baseline comparison (WO 2.8).
* The report (WO 2.9).
* Live runs against a real backend: **NOT RUN**. They need the GX10 or another real backend and the user's
  decision.
