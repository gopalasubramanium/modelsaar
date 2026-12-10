# Evaluation: does intelligent routing help?

`modelsaar eval` is an executable harness that compares `auto` against strong fixed policies on a
compact, inspectable task set with executable or exact scoring. It reports per-category results with
95 % Wilson intervals, completion rate, capability violations, latency and routing overhead. Since WO 2.7 the
report also carries seeded bootstrap intervals per stratum and pooled, latency percentiles by a stated method and
the capability-violation rate with its own interval ([Statistics](#statistics-wo-27)). <!-- claim: EV09 -->

## Task set

`src/modelsaar/evaluation/fixtures/tasks.jsonl`: 47 original synthetic tasks (Apache-2.0, no
third-party data) across conversation, coding, agent/tools, math, extraction (strict schema),
summarization, translation, RAG-style, decision, vision, a tool round trip, mixed-language and
deliberately ambiguous prompts, plus a long-but-easy transformation. Splits: `calib` (15) and `test`
(32) use different templates. Scorers: `nonempty`, `contains`, `contains_any`, `json_schema` (+field
checks), `tool_call` (strict: non-empty id, expected name, JSON-object arguments that conform to the
tool's declared parameter schema, contain every required parameter and the expected substrings),
`code_exec` (a trusted runner executes the model code with its stdout captured, then the task
harness with *its* stdout captured, and writes a result record keyed with a per-run nonce; the task
passes only when that record says the harness completed and the harness output equals the
expectation — text the model prints, including any "completion marker", is never evidence). `code_exec`
runs **only** under bubblewrap (Linux; only the Python runtime and system libraries are visible),
the opt-in macOS `sandbox-exec` profile (deny by default with runtime read roots; check it on the
evaluation host with `MODELSAAR_MACOS_SANDBOX=verify modelsaar sandbox check` and use the same
environment when running the evaluation) or Docker (`--network none --read-only`) with
CPU/memory/output/time limits; without one of those the task is skipped and the report says so —
there is no host-execution fallback. The sandbox is tested for writes, network,
timeouts and reading a synthetic host file outside the work directory; it does not defend the
evaluator against model code that targets the evaluator process itself. Scorer rules are versioned
(`SCORER_VERSION`) and recorded in the report's `conditions`; checkpoint records (`--checkpoint`,
`--resume`) are bound to the task content, the scorer version and request budgets, the routing
configuration and the eligible deployment set (for routed policies: a new, removed or re-identified
alternative re-runs the task) and the deployment fingerprint, and anything that no longer matches is
re-run and counted under `resume_rejected` instead of being attributed to the new run. `--probe`
runs the capability probes through the gateway's admission, one reservation per deployment; after an
uncertain timeout the reservation is held and the remaining deployments are reported `deferred`
rather than probed on top of work that may still be running.
No LLM judge is used. See `src/modelsaar/evaluation/fixtures/README.md` for the exact rules.

## Procedure

1. Probe every local generative deployment (`streaming`, `tools`, `json_object`, `json_schema`,
   `vision`) so capability evidence is real, not declared.
2. Sweep the calib split over every deployment → per-deployment quality/latency. This calibrates
   the **fixed-strong** (best calib success) and **fixed-fast** (lowest calib p50) baselines and the
   **strongest single model** (WO 2.8; [below](#strongest-single-model-baseline-wo-28)) and, with
   `--save-measurements`, becomes routing evidence keyed by fingerprint.
   A simulated run (`--simulated`) saves fixture latencies as that evidence instead of the measured p50/p95:
   its fake backends answer in a few milliseconds, so the measured figure is scheduler noise, and on a
   busy machine it changed close routes between two runs with the same seed. The fixture is derived from
   each fake model's scripted per-token delay (`simulated_evidence_latency_ms`) and is recorded in the
   report's `conditions`. The report's calibration latencies and the fixed-fast pick stay measured; a
   live run is unchanged.
3. Sweep the test split over every deployment → per-deployment results and the **oracle** (a task
   counts as solvable if any deployment solved it; an offline upper bound, unavailable at runtime).
4. Run **auto** live through the gateway on the test split (routing overhead measured per request
   from the decision record).
5. Derive **rules** (deterministic specialist mapping that is *given the gold category label*, an
   advantage auto lacks) and **random** (seeded) from the test sweep.

All policies send identical requests through the same HTTP gateway with the same eligibility checks
and budgets (`temperature 0`, `max_tokens 400`).

## Before a live run: two operator checks

**1. Is model-written code really isolated on this host?**

```bash
modelsaar sandbox check          # exit 0: a backend exists and every check passed; 1: a check failed; 2: no backend
```

It reports which isolation backend the scorer would use and why the others are not usable, then runs a
fixed, harmless probe program through the same path the scorer uses and judges the result from the host
side: the trusted runner returns its nonce-keyed record; a canary file the check created outside the work
directory cannot be read; nothing can be written outside the work directory; no connection reaches a
listener the check opened on the host; an endless loop is stopped at the wall-clock limit. These are
allow/deny checks of the configuration, not an adversarial test of the sandbox.

When no backend is usable, `code_exec` tasks are **skipped** and reported with their own denominator —
they are never run on the host, and there is no flag for that. The check prints the operator's own next
step; it installs and pulls nothing. On Linux that is `sudo apt-get install bubblewrap`, or starting Docker
and running `docker pull python:3.12-slim` yourself (the evaluator uses that image only if it is already
present). On the GX10 (2026-12-05, recorded by the owner in `docs/live-runs/2026-12-05-gateway-capabilities/`)
the first run skipped two code tasks because bubblewrap could not run and the image was absent; after the
operator pulled the image the evaluator selected Docker and the code tasks were scored.

**2. What does routing already know, and how thin is it?**

```bash
modelsaar measurements           # no inference; --json for the full record
```

One row per generative deployment, one column per task label: `M0.80/12` is a harness measurement
(success rate / scored samples), a trailing `!` marks fewer than five samples, `L` a value learned from
recorded outcomes (opt-in), `o` that only another task was measured (what routing falls back to), `p` the
catalogue prior — a hypothesis — and `-` the size heuristic. The header counts the cells of each kind.
A workflow smoke test (one sample per label) shows up as `M1.00/1!`: it proves the pipeline writes
measurements, and says nothing about which model is better. To turn priors into measurements for the
labels you actually route, run the live evaluation below with a task file of your own
(`--tasks`, at least a few dozen tasks per label, separate calibration and test splits), then look at
this table again. Measurements are stored per deployment fingerprint with the conditions they were
taken under (runtime, served context, dataset revision, split); a changed model, template or runtime
invalidates them.

## Running

```bash
modelsaar eval --mode simulated                 # no models needed; validates mechanics only
modelsaar eval --mode live --probe --save-measurements --out eval-$(date +%F).json
```

Live mode starts an in-process gateway from your config on a free port. Because that gateway's
admission cannot coordinate with another instance using the same backends, the run refuses to start
while a gateway listens on the configured port unless you pass `--allow-concurrent`. Long runs are
resumable: `--checkpoint PATH` (default `<out>.records.jsonl` with `--out`) appends one sanitised
record per request (ids, status, latency, and a value-free outcome detail — never prompts), and `--resume`
skips recorded tasks whose deployment fingerprint is unchanged.

**Record details are value-free** (WO 2.5a). The scorers' own details can quote the expected value, the
answer's number, JSON field values, captured program output, stderr and runner errors, so the harness records
only an outcome from a fixed vocabulary, on every path (single requests, both turns of a two-turn task,
records reused by `--resume`, the report's records and oracle, `skip_reasons`, the printed report): <!-- claim: EV06 -->

| scorer | recorded detail |
|---|---|
| `contains`, `contains_any`, `number` | `answer: correct` or `answer: incorrect` |
| `json_schema` | `json: correct`, `json: not JSON`, `json: schema mismatch` or `json: a checked field differs` |
| `tool_call` | `tool call <name>: valid`, or a fixed reason such as `arguments lack the expected content` |
| `code_exec` | `[<sandbox>] passed`, or `[<sandbox>] failed:` with `exit code N`, `no result record`, `output differs` or `runner reported a failure`; a skipped task keeps its sandbox reason |
| `nonempty` | `nonempty` or `empty` |
| two-turn tool task (suite 2, WO 2.3) | `turn 1: tool call <name>: <reason>`, then, when turn 2 was answered by the same deployment, `; turn 2: final answer: correct` or `; turn 2: final answer: incorrect` (the final turn's `contains`, `contains_any` or `number` detail is never kept) |

A non-200 answer is recorded as `HTTP <status>: <code>: <message>` with the gateway's own message; for
`upstream_*` codes, whose message is the backend's relayed error text, the message is replaced by
`upstream message withheld`. Scores, success rates, denominators and `SCORER_VERSION` are unchanged. A
checkpoint file written before WO 2.5a is not rewritten: its lines keep their raw details, and only the
records a resumed run reuses are mapped. The published runs under `docs/live-runs/` predate WO 2.5a and stay
unchanged (Phase 2 keeps published reports as they are): their record details include expected values,
answer numbers, tool arguments and program error text, but no prompts. The report records exact deployments
(model, parameter size, quantization, runtime, context, fingerprint, endpoint), the conditions
(`max_tokens`, temperature, seed, scorer version, git commit, sandbox backend, dataset revision),
date, sample counts and every request's outcome. `scripts/live_verify.sh` wraps probes, wire-level
client checks and this evaluation into one resumable command.

## Acceptance targets for a reference configuration

Define before measuring; the harness reports against them.

| metric | target |
|---|---|
| capability violations (422 for requests a deployment could serve) under `auto` | 0 |
| completion rate under `auto` | ≥ fixed-strong |
| overall success under `auto` | ≥ fixed-strong − 0.05 (never materially worse than the best single model) |
| routing overhead (deterministic path) | p95 < 5 ms; with classifier < `classifier.timeout_s` |
| classifier timeouts | < 5 % of consulted requests |

## Results — read the label before the table

Every table below is tied to a scorer version and a source revision. The current scorer is
`2026.10.12-3` (record-based `code_exec` completion evidence, tool-argument schema validation; see
"Scorers" above). **One live evaluation has been run under the current scorer — Stage B Pass 1, 2026-10-15 (`live-runs/2026-10-15-gx10-stage-b-pass1/`), accepted by the owner on 2026-10-16; a second run, Stage B Pass 2 (`live-runs/2026-10-16-gx10-stage-b-pass2/`, Ollama 0.40.5, five deployments), followed the same day and is labelled cross-runtime relative to Pass 1; Stage C (`live-runs/2026-10-24-gx10-stage-c/`, Ollama 0.40.5, all eight deployments) completed the roadmap's deployment stages on 2026-10-24; the optional classifier OFF/ON comparison (`live-runs/2026-10-25-gx10-classifier-comparison/`, Ollama 0.40.5, Stage B Pass 1 pool) ran on 2026-10-25 and kept the classifier off (no label produced — 38/38 timeouts at 2 s; outcomes identical to Pass 1b; targets 4 and 5 of the table above FAIL for that configuration). The owner-approved website update (2026-10-24) quotes the accepted Pass 1b result, the cross-runtime Pass 2 result and Stage C with their caveats; it is a separate site change.** Before it, only the simulated smoke had run under this scorer (it validates mechanics, not model quality). The numbers below were
produced by the scorer named next to them and are kept as recorded; they are not relabelled, and a
rerun — when it happens — will be reported as a separate run with its own scorer version.

**Current reference result:** the GX10 run of 2026-10-11 at source `0f8af84` (scorer `2026.10.11-2`,
3 deployments, 32 test tasks): `auto` and the strongest fixed model each 30/32; `auto` completed
32/32 vs 31/32 and recorded 0 vs 1 capability violations; reported end-to-end p95 7.958 s vs 4.760 s;
routing overhead p95 0.98 ms (a separate quantity). The `long-01` difference occurred on the same
model and its cause has not been isolated; the live classifier was disabled. Full manifest, exact
comparison and the 173 sanitised records (written before WO 2.5a; see above for what their details hold):
`live-runs/2026-10-11-gx10-hardening/MANIFEST.md` (the
aggregates reproduce from the records with `scripts/eval_aggregate.py`; the run has
`resumed_records = 0`). This is the result the website quotes.

### Historical: simulated configuration (2026-10-11, source `c26ee44` — before scorer versioning)

Three scripted fake deployments (`sim-small:1b`, `sim-code:7b` tagged `code`, `sim-large:27b` with
vision/thinking), 15 calib / 32 test tasks, seed 7:

| policy | success | 95 % CI | completion | violations |
|---|---|---|---|---|
| auto (live routing) | 0.938 | [0.80, 0.98] | 1.00 | 0 |
| fixed-strong (calibrated: sim-large) | 0.719 | [0.55, 0.84] | 1.00 | 0 |
| fixed-fast (calibrated: sim-small) | 0.438 | [0.28, 0.61] | 0.97 | 1 |
| rules (gold label + specialist tags) | 0.969 | [0.84, 0.99] | 1.00 | 0 |
| random | 0.469 | [0.31, 0.64] | 0.97 | 1 |
| oracle (upper bound) | 0.969 | [0.84, 0.99] | 1.00 | 0 |

Routing overhead mean 0.43 ms, p95 0.52 ms; deterministic task-label accuracy 0.84; one routing
mistake (`math-06`, "Is 97 a prime number? Answer yes or no." — classified as ambiguous between
math and decision; with only two calibration samples per category the blended quality difference did
not outweigh the resident small model's latency/residency advantage). The rules baseline
matches the oracle here only because it is handed the gold category label, which `auto` must infer.
**This validates the harness and the policy mechanics only.** The fake backends answer correctly by
script when the task is in their `good_at` list, so the numbers say nothing about real model quality.
(CI re-runs a simulated smoke on every push; its numbers change with the scorer and are not quoted.)

### Historical: first real-hardware run (GX10 / Ollama 0.32.13, 2026-10-11, source `1122e1f`, scorer before versioning)

Superseded by the current reference result above; kept because the bugs it exposed are the subject
of the 2026-10-11 review (F01–F18). 3-deployment subset:

| policy | success | 95 % CI | completion | violations | p50 ms | p95 ms |
|---|---|---|---|---|---|---|
| auto (live routing) | 0.875 | [0.72, 0.95] | 1.000 | 0 | 693 | 27 136 |
| fixed-strong (qwen3-coder) | 0.906 | [0.76, 0.97] | 0.969 | 1 | 646 | 4 849 |
| fixed-fast (qwen3-coder) | 0.906 | [0.76, 0.97] | 0.969 | 1 | 646 | 4 849 |
| rules (gold label) | 0.812 | [0.65, 0.91] | 1.000 | 0 | 959 | 4 868 |
| random | 0.688 | [0.51, 0.82] | 0.938 | 2 | 4 189 | 9 826 |
| oracle | 0.969 | [0.84, 0.99] | 1.000 | 0 | 552 | 4 585 |

In that run `auto` did not match the best fixed model (it mostly chose that model); its measurable
gains were coverage (no capability violations, 100 % completion) at the price of p95 latency when a
thinking model was selected. Context and the defects it exposed: [verification-report.md](verification-report.md).

## Statistics (WO 2.7)

`src/modelsaar/evaluation/stats.py` uses the Python standard library only. Its functions:

| function | what it returns |
|---|---|
| `bootstrap_ci(values, *, resamples=10000, seed=7, confidence=0.95)` | the mean and a percentile bootstrap interval |
| `paired_bootstrap_diff(arm, baseline, *, resamples=10000, seed=7, confidence=0.95)` | the mean of `arm[t] - baseline[t]` over the same task ids, with a paired bootstrap interval; different task sets are refused |
| `stratified_bootstrap(strata, *, weights=None, resamples=10000, seed=7, confidence=0.95)` | the weighted pooled mean, the stated weights and a stratified bootstrap interval |
| `percentile(values, q, method="linear")`, `latency_percentiles(latencies_ms, method="linear")` | percentiles by a named method |
| `wilson_interval(k, n, z=1.96)`, `violation_rate(violations, n)` | the violation rate with a Wilson score interval |

**Methods:**

* **Percentile bootstrap:** each of the 10,000 resamples draws `n` values with replacement from
  `random.Random(seed)` and takes the mean. The interval is the 2.5th and 97.5th percentiles (`linear`) of those
  means. The same values, seed and resample count give the same interval. An all-success or all-failure sample
  gives a zero-width interval at the point. <!-- claim: EV09 -->
* **Paired difference:** each resample draws task ids, and both arms' outcomes for each drawn task. Identical arms
  give a difference of 0 with the interval `[0, 0]`. <!-- claim: EV09 -->
* **Stratified pooling:** each resample redraws every stratum from its own outcomes, keeping its size. By default
  a stratum's weight is its share of the scored tasks, so the pooled success equals the overall success. <!-- claim: EV09 -->
* **Percentiles:** `linear` is Hyndman and Fan type 7 (the R and NumPy default); its median equals
  `statistics.median`. `nearest_rank` returns the `ceil(q/100 * n)`-th smallest value.
* **Violation rate:** a Wilson score interval (`z` 1.96) over all recorded requests. With no violation observed,
  a percentile bootstrap would give `[0, 0]`; the Wilson interval keeps an upper bound above 0. <!-- claim: EV09 -->
* An empty input gives no estimate (`null`).

**In the report:** `evaluate` adds `statistics`:

* `method`: the resample count, the run's seed, the confidence, and each method above.
* `policies`: per policy,
  * `per_stratum`: for each stratum of the test split, the scored count, the skipped count, the success and its
    bootstrap interval. `tasks.jsonl` tasks have no stratum and appear as `legacy`.
  * `pooled`: the weighting rule, the weight of each stratum, any stratum with no scored task, the scored count,
    the pooled success and its stratified bootstrap interval.
  * `latency_ms`: `n`, `p50` and `p95` (`linear`) over HTTP 200 latencies.
  * `capability_violations`: the count, `n`, the rate and its Wilson interval.

The rendered report adds one table with these figures and the stratum weights. The block holds numbers and
stratum names only.

**Unchanged:** `_wilson`, `summarize`, and every existing number in `results`, `per_deployment_test`, `calibration`,
`routing` and `research_outcomes`, including the Wilson `ci95`, `p50_ms` and `p95_ms`. The existing `p95_ms`
takes the value at index `max(0, int(0.95 * n) - 1)` of the sorted latencies, which matches neither method above
(for `n` = 2 it is the smaller value). The new `latency_ms.p95` is the stated `linear` value, so the two can
differ. The two `p50` figures agree. <!-- claim: EV09 -->

**Paired comparison:** `paired_bootstrap_diff` is used by the baseline comparison (WO 2.8, below).

**Run-to-run variation (existing behaviour):** the fixed-fast baseline is the deployment with the lowest measured
calibration p50, and fixed-strong breaks success ties on it. Two runs can therefore pick different deployments,
and with them different fixed-fast and rules results. A test compares two simulated runs on every
statistic except measured latency: oracle, auto and random always; fixed-strong, fixed-fast and rules when both
runs made the same picks.

**Tests** (`tests/test_eval_stats.py`):

* standard-library imports only;
* all-success and all-failure intervals collapse; a Bernoulli(0.7) sample of 400 and the uniform 1..100 contain
  their true means at seed 7; determinism under a seed;
* the paired difference is 0 for identical arms, keeps task pairs, and refuses different task sets;
* percentile edge cases for n = 1, 2 and 20 under both methods;
* stratified weights and pooling; the Wilson interval for violations, equal to the harness's `_wilson`;
* the report block next to the unchanged numbers; recomputation from the records; no prompt text or task id.

Real-model statistics are **NOT RUN**. <!-- claim: EV13 -->

## Strongest single-model baseline (WO 2.8)

**Selection, on the calib split only.** `strongest_single` ranks every selected deployment by its pooled
calibration success: strata are weighted by their share of scored tasks, which equals scored successes over
scored tasks. Successes are compared as exact fractions. Ties are broken by lower calibration p95 latency (the
`linear` method), then by deployment id. A deployment with no scored calibration task ranks last. The test split
is never read. The report gives each candidate's scored count, successes, pooled success and p95 under
`calibration.strongest_single`, and adds the policy **strongest single model (calibrated)** to `results` and
`statistics`. It reuses the test-sweep records of the chosen deployment, so no extra request is sent. <!-- claim: EV10 -->

The existing **fixed-strong** rule is unchanged: best calibration success with ties broken by lower p50. It and the
strongest single model usually pick the same deployment. **Fixed-fast** stays as the second baseline.

**Comparison, on the test split.** `baseline_comparison.comparisons` holds `auto vs strongest single model` and
`auto vs fixed-fast`. Each covers the tasks scored in both arms (1/0 outcomes); tasks skipped or missing in either
arm are counted as `excluded`.

* **Per stratum:** the paired bootstrap difference (`auto` minus baseline) with its 95% interval.
* **Pooled:** a stratified bootstrap of the per-task differences, strata weighted by their share of paired tasks,
  with the weights stated.

Each figure carries a label, decided on the shown interval (rounded to 3 places):

| label | when |
|---|---|
| `auto higher (CI excludes 0)` | the lower bound is above 0 |
| `baseline higher (CI excludes 0)` | the upper bound is below 0 |
| `not established (CI includes 0)` | the interval includes 0 |
| `not established (no paired scored tasks)` | nothing to compare |

No other wording claims a difference. <!-- claim: EV10 -->

**No tuning on the test split.** `baseline_comparison.tuning` records:

* `routing_weights_tuned_on_test: false`. The evaluator changes no routing weight, the baselines are chosen on the
  calib split, and the test split is only scored. Measurement evidence, when saved (`calibration_evidence_saved`),
  comes from the calib split before the test split runs. <!-- claim: EV10 -->
* The routing config hash at the start, just before the test sweep and just after the last test request, and
  whether it stayed the same during the test split.
* `config_identity` and `config_hash_method`, which say what the hash identifies:
  * **Simulated runs** (`run_simulated`): the gateway config is built in memory. Its `config_hash`, and so
    `/admin/status`, decision records and `conditions.routing_config_hash`, is `simulated_config_sha256`: the full
    SHA-256 of canonical JSON holding the effective config (without `config_path` and `config_hash`, with the free
    server port and the fake backend's loopback URL replaced by fixed placeholders) and every fake model's
    specification. The same inputs give the same hash in every run, and a change to the config or a fake model
    changes it. **A simulation hash identifies the fixture and effective simulated config only, not any live
    deployment or GX10 state.** Before WO 2.8 the simulated config carried the fixed label `eval-sim`, which was not
    a hash. A simulated checkpoint written with that label is therefore re-run rather than resumed. <!-- claim: EV10 -->
  * **Live runs:** the existing identity of the gateway config file: the first 16 hex characters of the SHA-256 of
    its text (`load_config`). Live runs are **NOT RUN** in this work order. <!-- claim: EV12 -->

**Simulated evidence** (`run_simulated`, legacy tasks without `coding` plus 3 calib and 4 test tasks each of
`general_chat`, `strict_json` and `research`, seed 5; one run). Simulated scores measure routing mechanics, not
model quality.

```text
strongest single model (chosen on calib): sim/sim-large:27b; second baseline fixed-fast: sim/sim-large:27b
  sim/sim-small:1b: success 0.227 over 22, p95 2.3 ms, sim/sim-code:7b: success 0.227 over 22, p95 2.3 ms, sim/sim-large:27b: success 0.455 over 22, p95 2.4 ms
auto vs strongest single model: pooled difference 0.128 [-0.026, 0.282] over 39 paired task(s): not established (CI includes 0)
  general_chat: 0.0 [0.0, 0.0] over 4: not established (CI includes 0)
  legacy: 0.185 [-0.037, 0.407] over 27: not established (CI includes 0)
  research: 0.0 [0.0, 0.0] over 4: not established (CI includes 0)
  strict_json: 0.0 [0.0, 0.0] over 4: not established (CI includes 0)
auto vs fixed-fast: pooled difference 0.128 [-0.026, 0.282] over 39 paired task(s): not established (CI includes 0)
  general_chat: 0.0 [0.0, 0.0] over 4: not established (CI includes 0)
  legacy: 0.185 [-0.037, 0.407] over 27: not established (CI includes 0)
  research: 0.0 [0.0, 0.0] over 4: not established (CI includes 0)
  strict_json: 0.0 [0.0, 0.0] over 4: not established (CI includes 0)
routing weights tuned on test: no; routing config hash before/after test: 6a2f15d4203a1e5827613df9d8a1064b79478a11082b4657ba164e7b4c7e2e9a / 6a2f15d4203a1e5827613df9d8a1064b79478a11082b4657ba164e7b4c7e2e9a

simulated_config_sha256: 6a2f15d4203a1e5827613df9d8a1064b79478a11082b4657ba164e7b4c7e2e9a
```

**Tests** (`tests/test_suite2_baseline.py`; `pytest -rs -k "suite2 and baseline"`):

* the selection rule: highest success, the p95 tie-break (including 2/3 against 4/6), the id tie-break, skipped
  tasks, and a deployment with nothing scored;
* the labels at and around 0;
* the per-stratum and pooled paired comparison with excluded tasks;
* `evaluate` on a mocked gateway:
  * calibration favours one deployment and the test split the other, and the calibration choice stays the
    baseline;
  * `auto` higher with the interval excluding 0, or equal and "not established";
  * a config change during the test split is caught;
* simulated mode: the selection equals a recomputation from the calibration records; the comparisons are present
  per stratum, each label matches its interval, and at least one is "not established"; the deterministic config
  SHA-256 is the routing hash before and after the test split and is the same across runs; the hash covers the
  config and fake models but not ports or paths.

## Reproducible Markdown and HTML report (WO 2.9)

```
modelsaar eval --mode simulated --suite suite2 --seed 7 --report-md /private/tmp/r1.md --report-html /private/tmp/r1.html
```

* `--suite suite2` runs all six suite 2 files in this order: general_chat, strict_json, coding_with_tools, vision,
  long_context, research (360 tasks). It cannot be combined with `--tasks`. The conditions record `tasks_suite`,
  each file's SHA-256 (`tasks_files_sha256`), one SHA-256 over the six files' bytes in that order
  (`tasks_file_sha256`, with its method) and the SHA-256 of the tasks actually run (`tasks_run_sha256`). <!-- claim: EV03 -->
* `--report-md PATH` and `--report-html PATH` write the report in addition to the unchanged text report (and the
  JSON report with `--out`). Nothing is published; the files are written only where you point them. <!-- claim: EV11 -->

**What is deterministic, and what is only observed.** The renderers are deterministic: they are pure functions of a
fixed projection of the JSON report (no clock, no randomness), so the same projection gives the same bytes. Whether
two runs give the same projection is not enforced. The projection leaves out every value known to vary between runs
or machines, and the report's last section, "Excluded from this report", names each one and why: <!-- claim: EV11 -->

* **fixed-fast** is the deployment with the lowest measured calibration p50, so it can differ between runs
  (observed: `sim/sim-small:1b` in one same-seed suite 2 run, `sim/sim-code:7b` in others). **rules** sends some
  categories to fixed-fast. Both are left out of every table, with the `auto vs fixed-fast` comparison.
* **fixed-strong** (p50 tie-break) and **the strongest single model** (p95 tie-break) are shown only when the top
  calibration success is held by one deployment; on a tie a measured latency decides them and they are left out.
* **Wall-clock values:** `generated_at`, p50/p95 latency and routing overhead.
* **Machine-specific values:** the checkpoint and task-file paths (the files are identified by their SHA-256), and
  the deployment fingerprints, which hash the serving endpoint. In simulated mode that endpoint is a loopback port
  chosen per run; `simulated_config_sha256` identifies the config with that port normalised.

All of these stay in the JSON report (`--out`); the excluded policies and the latency figures also stay in the text
report. The evaluator's semantics are unchanged: fixed-fast is still chosen by measured latency, and no timing is
fixed or faked.

**auto** is included, with a caveat. Its ranking includes a latency cost from the measured calibration p50 (a
quality-weighted score), so run timing could still change auto's choices. Nothing forces them. In a sample of seven
same-seed (seed 7) simulated suite 2 runs measured for this work order, auto's per-task deployments, outcomes and
statuses were identical, as were the test and calib sweeps, the task-label accuracy and the routing mistakes. That
is a sample, not a guarantee: there is no universal fixed-seed byte-identity guarantee. The report states the caveat
in its Routing section. The exact CLI pair below was byte-identical, and the strict two-run equality test passed on
the final tree; either would fail if a run's timing changed auto. <!-- claim: EV11 -->

**Content: task ids and scores only.** Per-task scores are `1`, `0` or `skipped`, by task id and stratum, for auto,
the strongest single model and fixed-strong (when shown). The renderers read only outcome fields from the records:
no prompt, completion, expected value, scorer detail or error text. The HTML is one document with an inline style
sheet; it has no script, external asset or link. <!-- claim: EV11 -->

**Evidence (simulated, seed 7, source `feat/phase-2-eval` with this change, uncommitted at the time).** The exact
command above, run twice into `/private/tmp/r1.*` and `/private/tmp/r2.*` (`shasum -a 256`):

```
75990f0abd15ea3ae73669653a3816e9bc7ffbbadcaa455a8e7c51ec7c29635c  /private/tmp/r1.md
75990f0abd15ea3ae73669653a3816e9bc7ffbbadcaa455a8e7c51ec7c29635c  /private/tmp/r2.md
dc59d826d4d80df5c07d47079518b59a7adb66d359374baf7641528863dfcedd  /private/tmp/r1.html
dc59d826d4d80df5c07d47079518b59a7adb66d359374baf7641528863dfcedd  /private/tmp/r2.html
```

These hashes hold for this tree only: the report states `git_commit`, so the same command on another commit gives
other bytes. The first version of the report listed deployment fingerprints and the two runs differed in exactly
those three lines; that is why they are excluded. Excerpt (Results, test split):

```
| policy | success | 95% CI | scored | skipped | completion | violations |
|---|---|---|---|---|---|---|
| auto (live routing) | 0.059 | [0.032, 0.105] | 170 | 10 | 0.956 | 8 |
| strongest single model (calibrated) | 0.059 | [0.032, 0.105] | 170 | 10 | 0.767 | 42 |
| fixed-strong (calibrated) | 0.059 | [0.032, 0.105] | 170 | 10 | 0.767 | 42 |
| random (diagnostic) | 0.018 | [0.006, 0.051] | 170 | 10 | 0.811 | 34 |
| oracle (offline upper bound, not available at runtime) | 0.059 | [0.032, 0.105] | 170 | 10 | 1.000 | 0 |
```

Simulated: fake backends with scripted correctness. These numbers check the harness and routing mechanics, not
model quality. The 10 skipped tasks are suite 2 `code_exec` tasks, skipped because no sandbox backend exists on this
host. A live suite 2 run (GX10) is NOT RUN. <!-- claim: EV12 --> <!-- claim: EV08 -->

**Tests** (`tests/test_eval_report.py`, 8 tests; the eighth, on `--limit`, was added in WO 2.10):

* two real same-seed suite 2 runs through `run_eval_cli` give equal Markdown and HTML SHA-256s; the body holds every
  suite file hash, the combined and run hashes, the simulated config hash and a score row for every test task, and
  no timestamp;
* the exclusions are named in the body and absent from every table above them;
* the HTML has no script, `http:`/`https:`, `src=`, `href=`, `url(`, `@import`, `<link`, `<iframe`, `<img` or
  inline event handler;
* a unique canary planted in a calib and a test task prompt is absent from the Markdown, the HTML, the JSON report,
  the checkpoint records and the printed output;
* the exclusion rule on a calibration tie; the renderers ignore record and condition text; `--suite` with `--tasks`
  is refused;
* `--limit N` with `--suite suite2` keeps the first `N` tasks in suite file order (WO 2.10).

Generated files go to a fresh directory under `/private/tmp` (the platform temp directory where that does not
exist) and are removed afterwards.

## Reporting rules

* Report per-category results with uncertainty; never a single universal "% better".
* If `auto` cannot beat a good fixed policy on your hardware, say so; the benefits may then be
  capability coverage (tools/vision/context across models), flexibility, or installation — and the
  simple mode (request a concrete deployment id) remains.
* Adaptive learning, bandits and online exploration are not part of 0.1 (roadmap).

## Optional LLM judge (separate report)

The harness above uses executable, exact and schema scoring only, and that does not change: `harness.py`
and `scoring.py` are byte-identical to the reviewed evaluator (a test pins their checksums). For tasks
those scorers can only grade as "non-empty" (conversation, free-form writing) there is an **optional,
separate** pass:

```
modelsaar judge --judge ollama/gemma4:31b --candidates ollama/qwen3.8:latest ollama/qwen3.6:latest --out judge.json
```

It runs against a serving gateway, addresses the judge and every candidate by explicit deployment id
(never through `auto`), and writes its own report (`"kind": "llm_judge_report"`). The report always carries:

| section | content |
|---|---|
| `judge` | deployment id, fingerprint, model, quantization, runtime, identity, rubric text and `rubric_revision` |
| `bias` | `judge_is_candidate` (self-preference risk) and the standing caveats: not ground truth, style/verbosity preference, rubric sensitivity |
| `cost` | judge calls, judge tokens, judge wall time, candidate calls, unparseable verdicts |
| `judge_reliability` | the judge's **agreement with the deterministic scorers** on tasks that do have exact scoring; below 0.8 the report reads "do not use these verdicts" |
| `candidates` | judge pass rate with a 95 % interval on the rubric tasks, flagged when self-judged |

A verdict must be exactly one line `VERDICT: PASS` or `VERDICT: FAIL`; anything else counts as unparseable,
not as a pass. Judge verdicts are never merged into `modelsaar eval` reports, never stored as
measurements and never used for routing. Evidence: `tests/test_judge.py` (scripted judge). **Not run** with
a real judge model.
