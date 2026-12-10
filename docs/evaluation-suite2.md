# Evaluation suite 2: strata, schema and splits

Suite 2 (`suite2`) is a stratified synthetic task suite for `modelsaar eval`. This page defines its schema, lists
the generated files and gives the commands. All six strata exist (WO 2.2: `general_chat` and `strict_json`; WO 2.3:
`coding_with_tools`; WO 2.4: `vision`; WO 2.5: `long_context`; WO 2.6: `research`), 360 tasks in all. Suite 2 has
run only in simulated mode, against fake loopback backends; **a run against a real model is NOT RUN**.
<!-- claim: EV01 --> <!-- claim: EV12 -->

The existing 47-task set (`src/modelsaar/evaluation/fixtures/tasks.jsonl`, described in
[Evaluation](evaluation.md)) and its published results are unchanged. Suite 2 is additive: `modelsaar eval`
still reads `tasks.jsonl` by default, and `--suite suite2` (WO 2.9) runs the six suite 2 files instead. See
[Commands](#commands). <!-- claim: EV03 -->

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
| `research` | questions answered from supplied offline source snapshots | `contains`, `contains_any`, `number`, `json_schema` |

The scorers are the seven that exist in `src/modelsaar/evaluation/scoring.py`: `nonempty`, `contains`,
`contains_any`, `number`, `json_schema`, `tool_call` and `code_exec`. Their rules are in
`src/modelsaar/evaluation/fixtures/README.md`. A task naming any other scorer is refused. The column above
records which scorers each stratum is expected to use. The validator enforces only that a scorer is one of the
seven, not this column.

**Validation boundary:** the WO 2.1 validator checks only the scorer type, `expected.type`. The fields each
scorer needs (`value`, `tol`, `schema`, `checks`, `name`, `args_contains`, `harness`, `stdout`, `timeout_s`) follow
`src/modelsaar/evaluation/scoring.py`. The validator does not check them; the task fixtures written in later
orders exercise them. WO 2.3 added two checks, for tool tasks only: `tools` and `follow_up` (below). WO 2.6 adds
one for research tasks only: the `json_schema` scorer, its exact schema and its two checks (below).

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
| `budget` | an object: exactly one of `max_output_tokens` and its alias `max_tokens` (WO 2.5), the declared output allowance, plus `max_input_tokens` (optional), each a positive integer; no other keys |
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

A `long_context` task (WO 2.5) also carries `input_size_class`: `8k`, `16k`, `32k` or `64k`, a bucket of the
gateway's input estimate (see [long_context](#long_context-wo-25)). Its `budget.max_input_tokens` must be that
class's ceiling (8192, 16384, 32768 or 65536). Other strata may omit the field; when present it follows the same
rules.

A `research` task (WO 2.6) also carries `answerable`, a JSON boolean (`true` or `false`, not a string or number).
When it is `false`, `expected` must be a `json_schema` expectation whose `checks` are exactly the abstention pair
`{"answer": "UNANSWERABLE", "source_id": "NONE"}`. When it is `true`, the checks must name a gold answer and
source id other than that pair.

The budget is a per-task declaration that the harness does not read yet. It still sends `max_tokens` 400 on
every request, including both turns of a two-turn task. WO 2.3 changed the harness only to run two-turn tool
tasks, and WO 2.4 only to store value-free vision scorer details, not to apply budgets. WO 2.5 declares
`long_context` budgets and records them in the report's conditions, still without applying them; making the
harness use them is a later change.

**Records** (WO 2.5a): every suite 2 task, like every `tasks.jsonl` task, is recorded with a value-free
outcome detail only, never an expected value, an answer's text or number, a JSON field value or program
output; see [Evaluation](evaluation.md) for the vocabulary. The vision, long_context and two-turn tool details
below were value-free before WO 2.5a and keep their exact strings; WO 2.5a extends the rule to
`general_chat`, `strict_json` and the `code_exec` tasks of `coding_with_tools`, which until then stored the
scorer's own detail.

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
* a budget that is not an object, holds neither or both of `max_output_tokens` and `max_tokens`, holds a
  non-positive or non-integer value, or has another key;
* a `long_context` task without `input_size_class`, an `input_size_class` other than `8k`, `16k`, `32k` or `64k`,
  or a `max_input_tokens` other than that class's ceiling (WO 2.5);
* a template family in both splits;
* an id repeated across files;
* a `suite2-` file that names no stratum;
* an image part (`image_url`, `input_image` or `image`) whose URL is not inline `data:image/png;base64` data, such
  as a remote, protocol-relative or `file:` URL, or whose data is not base64-encoded PNG (WO 2.4);
* a task in `suite2-vision.jsonl` without exactly one image part (WO 2.4);
* a `research` task without `answerable`, with a non-boolean `answerable`, or whose `answerable` does not match
  its gold (the abstention pair exactly when `false`, never when `true`) (WO 2.6);
* a `research` task whose scorer is not `json_schema`, whose schema is not exactly an object of the two string
  properties `answer` and `source_id`, both required, with `additionalProperties` false, or whose `checks` do not
  compare exactly `answer` and `source_id`, each a string (WO 2.6).

Its fixtures check each refusal and accept a valid two-task suite. The same test validates every
`suite2-*.jsonl` file that exists.

The count rule (at least 50 per stratum and 300 in total) is unit-tested on fixtures. Since WO 2.6 all six
stratum files exist, and a test applies the rule to the real files: 60 tasks per stratum, 360 in total.

## Generated files

`scripts/gen_suite2.py` writes the suite 2 files from templates and word lists held in the script. It uses the
standard library, plus Pillow (the `dev` extra) to draw the vision images, and calls no model.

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
| `suite2-vision.jsonl` | 60 (30 calib, 30 test) | `vi-count-squares`, `vi-colour-block`, `vi-token-print` | `vi-count-mixed`, `vi-colour-position`, `vi-token-label` | `number` (`tol` 0) for counts and printed numbers, `contains` for colours and printed codes | `document_vision` | 64 |
| `suite2-long_context.jsonl` | 60 (30 calib, 30 test) | `lc-code-lookup`, `lc-number-lookup`, `lc-two-hop` | `lc-serial-lookup`, `lc-reading-lookup`, `lc-chain-lookup` | `contains` for codes, `number` (`tol` 0) for numbers | `rag` | 64 (as `max_tokens`) |
| `suite2-research.jsonl` | 60 (30 calib, 30 test) | `rs-permit-office`, `rs-lab-sample`, `rs-ship-berth` | `rs-shelf-mark`, `rs-sensor-unit`, `rs-orchard-plot` | `json_schema` with exact `checks` on `answer` and `source_id` | `rag` | 64 |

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

All of this runs against fake backends on loopback. Running suite 2 through `modelsaar eval --suite suite2` in
simulated mode is covered under [Commands](#commands); a live run is **NOT RUN**. <!-- claim: EV03 --> <!-- claim: EV12 -->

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

### vision (WO 2.4)

The 60 tasks ask about one synthetic image each: how many squares of a colour there are (`vi-count-squares`,
`vi-count-mixed`, which adds squares of a second colour), the colour of a block (`vi-colour-block`,
`vi-colour-position`, which asks for the left or right of two blocks), or the printed text (`vi-token-print`, a
4-character code; `vi-token-label`, a 3-digit number after a two-letter label). The file is 0.7 MB, under the
2 MiB limit a test enforces.

**Images** are made by the generator; there are no third-party images, fonts or remote URLs.

* Pillow draws axis-aligned rectangles only (squares, blocks, and the cells of a fixed 5x7 glyph table held in the
  script) on a 128x64 image with a fixed 8-colour palette.
* The PNG bytes come from a standard-library encoder in the script: filter 0 on every row; one IHDR, PLTE, IDAT
  and IEND chunk; zlib level 0 (stored blocks); CRC32; no metadata. Pillow's own PNG writer is not used, so the
  bytes do not depend on the Pillow or zlib build.
* Each image is embedded in its task as `data:image/png;base64,...` in an `image_url` part after the question.

**Answers and the limits of the scorers.** The scorers are the existing ones; none is stricter than stated here.

* Counts and printed numbers use `number` with `tol` 0: the **last** number in the answer must equal the expected
  value. "4, no: 5" scores as 5.
* Colours and printed codes use `contains`, a case-insensitive **substring** test. "It is not red" passes a red
  task. The prompts ask for the sole word, code or digits; the seven answer colours (red, green, blue, yellow,
  orange, purple, black) are listed in the prompt, and no colour word is a substring of another. Printed codes
  leave out easily confused characters (0/O, 1/I, 5/S, 2/Z, 8/B).
* A test shows both limits on fixture answers.

**Routing:** a vision task needs a deployment whose `vision` capability is `supported`. With vision `unsupported`
or `unknown` everywhere, the gateway answers HTTP 422 with a vision blocker per deployment and remedies, and no
backend receives the request, so a task is never answered text-only.

**Records:** for a suite 2 vision task the harness stores and logs `answer: correct` or `answer: incorrect` in
place of the scorer's detail, which names the expected colour or code, or the answer's number.
`scoring.py` is unchanged.

**Tests** (`tests/test_suite2_vision.py`, run on fake backends; no model or network):

* the counts, families, budget, category and expected types above; one inline PNG per task; no remote or file
  reference; every image distinct; the file at most 2 MiB;
* every PNG decoded with the standard library (exact chunk list, CRC32, palette, filter-0 rows, stored blocks)
  and with Pillow to the same pixels, and re-encoded by the generator's encoder to the same bytes;
* every image's pixels read back to its answer: counted squares, block colours, and the printed glyphs;
* every gold answer passes the real scorer, and a wrong count, colour or code fails it;
* every task gets 422 with vision blockers and remedies, and reaches no backend, with vision `unsupported` on
  every deployment and, separately, `unknown`;
* a positive control: the image part reaches the vision deployment byte for byte;
* no prompt, image data or answer value in decision records, checkpoint records or harness log lines (numeric
  answers are checked through the exact value-free detail, since ids and latencies also hold digits).

The fake vision model answers "red" to every image, so a simulated run's vision scores measure nothing beyond
routing. Real vision accuracy is **NOT RUN**. <!-- claim: EV13 -->

### long_context (WO 2.5)

The 60 tasks each hold one user message: an instruction, a long synthetic document and a question. The
document is filler sentences built from invented syllable names, with a record line every fourth line, and the
answer's needle line (two lines for the two-hop families) at a seeded depth between 10% and 90%. The families:

* `lc-code-lookup`, `lc-serial-lookup`: the code logged for a named depot or archive shelf;
* `lc-number-lookup`, `lc-reading-lookup`: the number recorded for a named station or meter;
* `lc-two-hop`, `lc-chain-lookup`: follow a named parcel or ticket to a courier or desk, then read that one's
  badge or passphrase. Distractor records use fresh names, so neither hop matches another line.

Each family has 3, 3, 2 and 2 tasks in the 8k, 16k, 32k and 64k classes. The file is 4,259,806 bytes (4.1 MiB),
stored as a fixture; a test caps it at 8 MiB.

**Size classes and budget.** `input_size_class` is a bucket of the gateway's own input estimate
(`estimate_chat_tokens`, default config) for the body the harness sends, in half-open ranges. Documents are
generated to about 85–95% of the class ceiling. The class is an input-estimate bucket only, **not a fit
guarantee**.

| class | estimate range | ceiling (`max_input_tokens`) | tasks (calib/test) | estimates in the file | share of ceiling | file bytes |
|---|---|---|---|---|---|---|
| `8k` | (4096, 8192] | 8192 | 18 (9/9) | 7058–7697 | 86.2–94.0% | 393,867 |
| `16k` | (8192, 16384] | 16384 | 18 (9/9) | 14135–15365 | 86.3–93.8% | 774,340 |
| `32k` | (16384, 32768] | 32768 | 12 (6/6) | 28382–30713 | 86.6–93.7% | 1,040,325 |
| `64k` | (32768, 65536] | 65536 | 12 (6/6) | 56715–60875 | 86.5–92.9% | 2,051,274 |

The estimates are for the request without the harness's simulated eval marker. With the marker each is 6 or 7
tokens higher (for example 7064–7703 for `8k`), in the same class and share range.

Every task declares `budget.max_tokens` 64. **The declared budget is not applied:** the harness still sends
`max_tokens` 400, so eligibility uses an output allowance of 400. A test checks the sent body.

**Fitting and exclusion** use unchanged eligibility. A deployment fits a task exactly when its served context is
at least the required total: input estimate + 400 output + 2048 reasoning when the deployment supports
thinking. Otherwise it is excluded with the blocker `effective context C < required T (input~I + output 400[ +
reasoning 2048]; estimate:chars/3+overheads)`. Because documents stop at 95% of the ceiling, a deployment whose
context equals a task's class ceiling often fits it:

| class | required total, plain (estimate + 400) | required total, thinking (+ 2048) | tasks that fit a plain deployment at the ceiling | tasks that fit a thinking deployment at the ceiling |
|---|---|---|---|---|
| `8k` | 7458–8097 | 9506–10145 | 18 of 18 | 0 of 18 |
| `16k` | 14535–15765 | 16583–17813 | 18 of 18 | 0 of 18 |
| `32k` | 28782–31113 | 30830–33161 | 12 of 12 | 8 of 12 |
| `64k` | 57115–61275 | 59163–63323 | 12 of 12 | 12 of 12 |

**HTTP 422:** with no deployment whose context reaches the required total, the gateway answers 422
`no_eligible_deployment` and no backend receives the request. Two tests show this for every 64k task:

* **Context alone** (controlled inventory): a test gateway with four local fake deployments and no remote
  model. Every context is below each 64k task's required total: the largest plain one is one token below the
  smallest plain total, and the thinking one is one token below the smallest thinking total. The 422 names
  exactly one context blocker per deployment, with the reasoning allowance on the thinking one, and the only
  remedy is "shorten the conversation, lower max_tokens, or serve the model with a larger context".
* **Default fake inventory, including the remote locality blocker:** the local deployments serve at most 32768
  tokens and each gets a context blocker; the two embedding deployments also get a wrong-role blocker. The remote
  `cloud:latest` reports 128000 tokens, enough for every 64k task, and is excluded only by the default
  `local_only` policy, so its blocker is a locality one and the remedies add the locality remedy.

**Answers and the limits of the scorers.** Codes use `contains`, a case-insensitive substring test, and numbers
use `number` with `tol` 0 (the last number in the answer must equal the expected value). Each answer appears
exactly once in its document, and each question's key resolves to exactly one record line.

**Report conditions:** when `evaluate` receives `long_context` tasks, the report's `conditions` gain
`long_context_budgets`: the request's `max_tokens` (400), `budgets_applied: false`, and per class the task count,
the ceilings and the declared `max_tokens`. The caller's own conditions are kept, and win on a name clash. Other
task sets get no such entry.

**Records:** as for vision, the harness stores and logs `answer: correct` or `answer: incorrect` in place of the
scorer's detail, which names the expected value. `scoring.py` is unchanged.

**Tests** (`tests/test_suite2_long_context.py`, run on fake backends; no model or network):

* the counts, families, splits, classes, budget, category and expected types above; the file at most 8 MiB;
* every estimate inside its class at 85–95% of the ceiling, with and without the eval marker;
* the sent body carries `max_tokens` 400, not the declared 64, and no budget or class field;
* every document answers its question exactly once, read with the document text alone; every gold answer passes
  the real scorer and wrong answers fail it;
* exact boundaries: for the smallest- and largest-estimate task of each class, a plain deployment at exactly
  estimate + 400 and a thinking one at exactly estimate + 400 + 2048 serve the task, and one token less gives 422
  with the exact blocker and no backend request;
* plain and thinking deployments at each class ceiling plus a 131072 one: every task is served, and each
  deployment's context exclusion matches the rule above exactly;
* every 64k task gets 422 for context alone on the controlled all-local inventory, with exact blockers, the
  context remedy alone and no backend request; and against all six default fake deployments, with the exact
  context, role and locality blockers;
* the conditions table, its merge with the caller's conditions, and the caller's value winning a name clash;
* no question, instruction, needle line, key or answer value in decision records, checkpoint records or harness
  log lines.

The fake backend decides an answer from the simulated eval marker and its own task list, not by reading the
document, so a simulated run's long_context scores measure nothing beyond routing. Real long-context accuracy is
**NOT RUN**. <!-- claim: EV13 -->

### research (WO 2.6)

The 60 tasks each hold one user message: an instruction, three to five short synthetic passages labelled `[S1]`,
`[S2]` and so on, and a question. The passages are the task's offline source snapshot: the whole source is in the
request, nothing is fetched, and no task carries a URL, `tools` or `response_format`. Messages are 987 to 1,547
characters; the file is 105,825 bytes. The families ask for a licence code issued by a permit office, a laboratory's
sample label, a vessel's berth, an archive ledger's shelf mark, a sensor unit's call sign and an orchard plot's
parcel number. Names are invented syllable combinations, and every passage states a fact about a different name.

* **Answerable tasks** (8 per family, 48 in all, 24 per split): exactly one passage names the asked key, and it
  states the answer, which occurs exactly once in the request. Gold is that answer and that passage's id.
* **Unanswerable tasks** (2 per family, 12 in all, 6 per split): no passage names the asked key. Gold is the
  abstention pair `{"answer": "UNANSWERABLE", "source_id": "NONE"}`, which the instruction spells out.

**Scoring** uses the existing `json_schema` scorer; `scoring.py` and `SCORER_VERSION` are unchanged. The schema is
an object with two required strings, `answer` and `source_id`, and no other key. The checks compare both exactly,
so:

* the right answer attributed to the wrong passage fails;
* a list of passage ids, an extra key, a code fence around the JSON, or a change of case fails;
* abstaining on an answerable task fails, and any answer on an unanswerable task fails.

The prompt asks for JSON in words only. The request sends no `response_format`, so routing does not need a
`json_schema`-capable deployment.

**Routing label:** `rag`. No task's text matches the gateway's research-intent phrases (`research_intent`), so the
tasks do not ask for hosted search; a test checks every prompt.

**Abstention.** Each research record carries a boolean `abstained`. It is true exactly when the reply's whole
content parses as a JSON object equal to the abstention pair, and false otherwise, including replies that are not
JSON and requests that got no HTTP 200 answer. It is computed in memory from the reply; no answer text is
stored. Records of other strata carry no `abstained`. A research record reused by `--resume` from a checkpoint
without a boolean `abstained` (one written before WO 2.6, or a corrupt value) gets `false` in memory: the earlier
reply cannot be recovered. No request is sent and the checkpoint file is not rewritten, so `research_outcomes`
counts every record.

**Outcomes.** Every research task stays in the overall totals. When `evaluate` receives research tasks, the
report also gains `research_outcomes`: for each policy, the answerable and the unanswerable test tasks with
separate denominators. Each group gives its task, scored, skipped and correct counts, the accuracy with its 95%
Wilson interval, the number of records that carry `abstained`, and how many abstained. The answerable group adds
`false_abstention_rate` (abstentions over its records that carry `abstained`) and the unanswerable group
`correct_abstention_rate` (the same over its own records). The oracle's entries carry no `abstained`, so
its abstention rates are `null`. These are counts and rates only.

**Records:** the value-free details of WO 2.5a: `json: correct`, `json: not JSON`, `json: schema mismatch` or
`json: a checked field differs`.

**Tests** (`tests/test_suite2_research.py`, plus the schema, generation and record-privacy tests):

* the counts, families, splits, category, budget and schema above; one user message; no tools, `response_format`
  or URL;
* reading the passages alone resolves every answer and source, and the asked key appears in no passage of an
  unanswerable task;
* no prompt matches a research-intent phrase;
* every gold reply passes the real scorer, and each failure above fails it;
* the `abstained` rule on the exact pair, reordered keys, list content, a fence, an extra key, a change of case,
  plain text and malformed responses;
* **no network:** all 60 tasks run through a test gateway and a loopback fake backend with
  `socket.socket.connect` and `connect_ex` guarded. A guarded connection to any non-loopback address raises
  before the real connect runs, and a negative control to 192.0.2.1 (a reserved documentation address) is refused
  before any traffic. Only the gateway's and the fake's loopback ports are contacted; the fake receives all 60
  requests; hosted tools are off;
* `research_outcomes` with exact counts and rates from scripted replies; `abstained` on 422 and transport
  failures; a resumed run over a checkpoint whose `abstained` is missing, a string, `null` or a number: no request
  is sent, every record gets `false`, the checkpoint bytes are unchanged and the outcomes count every record;
* the record-privacy test with research tasks in every sweep: research records and checkpoint lines gain only
  the boolean `abstained`, `research_outcomes` holds only numbers, and no passage, question, gold answer or reply
  text reaches a record, checkpoint, report, rendered report or log;
* the validator refuses a missing or non-boolean `answerable` and a marker that contradicts the gold, and any
  other scorer, a missing or extra check key, a non-string property, a missing required key and
  `additionalProperties` other than false, including in corrupted copies of the real file written to a
  temporary directory (the fixture itself is unchanged).

The fake backend does not read the passages, so a simulated run's research scores measure nothing beyond routing.
Real research accuracy and abstention are **NOT RUN**. <!-- claim: EV13 -->

## Commands

Run from a checkout with the development extra installed (`pip install -e '.[dev]'`); none of these needs a
model, a network or the GX10.

```bash
python scripts/gen_suite2.py --check        # the six files match the generator; writes nothing
pytest -rs tests/test_suite2_schema.py tests/test_suite2_generation.py tests/test_suite2_coding_with_tools.py \
  tests/test_suite2_vision.py tests/test_suite2_long_context.py tests/test_suite2_research.py \
  tests/test_suite2_baseline.py tests/test_eval_stats.py tests/test_eval_report.py tests/test_eval_record_privacy.py
modelsaar eval --mode simulated --suite suite2 --limit 60
modelsaar eval --mode simulated --suite suite2 --seed 7 --report-md /private/tmp/r1.md --report-html /private/tmp/r1.html
```

* `--suite suite2` loads the six files in this order: `general_chat`, `strict_json`, `coding_with_tools`,
  `vision`, `long_context`, `research`. `--limit N` keeps the first `N` tasks in that order, so `--limit 60` runs
  only the 60 `general_chat` tasks (30 calib, 30 test). `--suite` is refused together with `--tasks`. The report's
  conditions give each file's SHA-256, one SHA-256 over the six files and the SHA-256 of the tasks run.
  <!-- claim: EV03 -->
* Simulated mode uses fake loopback backends with scripted correctness: its scores check the harness and routing
  mechanics, not model quality. Real per-stratum model accuracy is **NOT RUN**. <!-- claim: EV13 -->
* `--mode live` against the GX10 or another real backend is **NOT RUN** for suite 2. It needs the user's decision
  on a GX10 window. <!-- claim: EV12 -->

## Phase 2 claims

Each statement below is registered in `site/claims.json` (origin "WO 2.10 supplemental") with the tests that back
it; fixture means those tests pass on fake loopback backends.

* The suite has six strata of 60 tasks each, 360 in all, 30 calib and 30 test per stratum, drawn from template
  families that never appear in both splits; every file passes the schema validator. <!-- claim: EV01 -->
* `scripts/gen_suite2.py` regenerates every file byte for byte; `--check` writes nothing and names a file that is
  missing or differs. <!-- claim: EV02 -->
* `modelsaar eval --suite suite2` runs the six files in a fixed order, `--limit` keeps the first tasks in that
  order, `--suite` with `--tasks` is refused, and the conditions carry the suite's file hashes.
  <!-- claim: EV03 -->
* The second turn of a tool follow-up task stays on the deployment that made the tool call (`failover_allowed`
  false); a broken pin gives HTTP 422 and fails the task, and so does an answer from another deployment.
  <!-- claim: EV04 -->
* A task that needs tools, an image, a strict JSON schema or more context than any deployment offers gets HTTP 422
  with blockers and is never sent; an `unknown` capability never qualifies. <!-- claim: EV05 -->
* Evaluation records, checkpoints, reports and log lines hold no task or answer text: outcome details come from a
  fixed value-free vocabulary, and a canary in a prompt appears in none of them. <!-- claim: EV06 -->
* Research has 48 answerable and 12 unanswerable tasks; a score needs both the answer and its source, abstention
  counts only where nothing answers, all 60 run on loopback only, and `research_outcomes` keeps separate
  denominators. <!-- claim: EV07 -->
* A `code_exec` task without an isolation backend is skipped, never run, and kept out of every denominator.
  <!-- claim: EV08 -->
* Statistics use a seeded percentile bootstrap (10,000 resamples, seed 7), a paired difference over the same tasks,
  strata pooled with stated weights, and a Wilson interval for the violation rate; existing numbers are unchanged.
  <!-- claim: EV09 -->
* The strongest single-model baseline is chosen on the calib split only; a difference from `auto` is called only
  when its 95% interval excludes 0; no routing weight is tuned on the test split; the simulated config SHA-256
  identifies the fixture config, not any live deployment. <!-- claim: EV10 -->
* `--report-md` and `--report-html` write a self-contained report of task ids and scores, name everything they
  leave out, and gave byte-identical files for two same-seed simulated suite 2 runs (an observation for those
  runs, not a guarantee for every run). <!-- claim: EV11 -->
* A live comparison of `auto` against the baselines on real models is **NOT RUN**, pending the user's decision on
  a GX10 window. <!-- claim: EV12 -->
* Real model accuracy per stratum is **NOT RUN**: simulated scores measure routing mechanics only.
  <!-- claim: EV13 -->

## Not covered here

* Statistics are in [Evaluation](evaluation.md#statistics-wo-27) (WO 2.7): suite 2 strata appear per stratum
  and pooled in the report's `statistics` block.
* The baseline comparison: [Evaluation](evaluation.md#strongest-single-model-baseline-wo-28) (WO 2.8).
* The Markdown and HTML report: [Evaluation](evaluation.md#reproducible-markdown-and-html-report-wo-29) (WO 2.9).
* Live runs against a real backend: **NOT RUN**. They need the GX10 or another real backend and the user's
  decision. <!-- claim: EV12 -->
