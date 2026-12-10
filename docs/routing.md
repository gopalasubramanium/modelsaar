# Routing: how a deployment is chosen and how to inspect it

## A. Requirements

`routing/requirements.py` reads the whole request structurally (never the model's output, never
instructions inside prompts):

* role needed (`generative` for chat, `embedding` for `/v1/embeddings`, `decision` for `/v1/decisions`)
* `tools` present and `tool_choice` mode (`auto` / `none` / `required` / `named`), `parallel_tool_calls`
* `response_format` → strict `json_schema` or `json_object`
* `stream`
* image parts (`image_url` / `input_image`) → vision; remote `http(s)` image URLs flagged
* `input_audio` → audio (no 0.1 deployment supports it; clear rejection)
* `reasoning_content` in assistant history → continuation state must be preserved
* outstanding tool-call ids: assistant `tool_calls` answered by `tool` messages in this turn
* task labels (multi-label, 0..1): conversation, coding, agent, math, extraction, document_vision,
  translation, summarization, rag, decision, research; `ambiguous` when the top label is weak or contested.
  `research` comes only from explicit intent in the current user message and then outranks what the tool
  list and history suggest ([Research requests](#research-requests-routingresearch))
* languages (script detection + light lexical hints) and a `multilingual` flag
* token budget: `input_estimate` (chars/3 for Latin text, 1 token per CJK/other wide character, + per-message, per-tool and per-image overheads, +5 %; refined with the runtime's `/tokenize` for deployments that passed every policy/capability filter and whose estimate lands within ±50 % of their context, under one deadline `token_estimate.exact_count_deadline_s`; the result is labelled `tokenize:<backend>+template-estimate` because template/image overheads stay estimated),
  `output_allowance` (`max_tokens`/`max_completion_tokens` or default 1024), `reasoning_allowance`
  (applied only to deployments whose `thinking` capability is supported)

Length is never used to infer difficulty; a short "Is 97 prime?" is `math`, a 300-sentence
"summarize" is `summarization`.

## B. Hard filters (`routing/eligibility.py`)

Per deployment, each failed check adds a reason and a remedy. Checks: enabled, healthy, role,
locality policy (`security.locality_mode`), alias constraints (`require_tags`, `require_vision`,
explicit `deployments`), capabilities (`tools`, `tool_choice_required`, `parallel_tools`,
`json_schema`, `json_object`, `streaming`, `vision`, `audio_in`, `continuation`), remote image URLs,
effective context (`input + output [+ reasoning] <= context_length`), `max_output_tokens`, request
fields the backend path cannot honour, and admission feasibility (non-reserving).

Capability values: `supported` passes; `unsupported` fails; **`unknown` fails** (conservative). The
remedy names the probe that can establish the capability — `modelsaar probe <id> --which <capability>`
for `streaming`, `tools`, `parallel_tools`, `json_object`, `json_schema`, `vision`, `audio_in`, `video_in` and `continuation` —
or, for capabilities no probe covers (`tool_choice_required`, `thinking`), only the operator
override `deployments[] … capabilities: {<capability>: supported}`. The remedy never points at a probe
that does not exist.

**Continuation.** A follow-up turn whose assistant history carries `reasoning_content` (agentic clients
such as Odysseus replay the previous assistant message with its reasoning) sets `needs_continuation`;
every deployment whose `continuation` capability is `unknown` is then excluded, so an unprobed
installation answers such requests with `422 no_eligible_deployment`. Discovery never claims this
capability (no runtime reports it). `modelsaar probe <id> --which continuation` sends exactly that
shape — user, assistant (`content` + `reasoning_content`), user — through the adapter unchanged and
records `supported` only when **that** request is answered with a well-formed assistant message
(`unsupported` on an explicit 4xx rejection or an answer without content/tool_calls; `unknown` on
5xx, transport errors, a timeout — held as uncertain — or an exhausted output budget). This is
**protocol acceptance**: it proves the backend accepts and answers a history carrying
`reasoning_content`, not that the model semantically uses the replayed reasoning (the
OpenAI-compatible API offers no way to verify that). Once a request needs continuation the gateway
also refuses cross-model failover for it (`failover_note`). A context-length exclusion on the same
deployment is independent: raising `context_length`/`num_ctx` does not establish continuation, and
probing continuation does not change the context limit.

Explicit deployment selection goes through the same checks.

### Cloud escalation (`local_first_burst`, opt-in)

`local_only` is the default, and under it (and under `allow_remote`) nothing in this section applies: a backend
declared `locality: cloud` is refused when the configuration loads. Burst mode is opt-in:
`security.locality_mode: local_first_burst` plus a `burst:` section with allow-listed provider hosts, a
credential reference, prices and three required hard caps ([privacy](privacy.md#local-first-cloud-burst-opt-in)).
<!-- claim: CB01 -->

In burst mode local deployments are filtered and ranked exactly as above, and cloud deployments are never ranked
with them. A request is considered for the cloud only through the escalation check of
[ADR-002](decisions/ADR-002-local-first-burst.md) section 3. Each local candidate of the requested alias (or the
explicitly requested local deployment) is classed as one of:

* **H**, hard-ineligible: a required capability is `unsupported` or `unknown`, or the context is too small;
* **B**, over budget: a measured estimate, or an admission wait that actually reached it, exceeds the request's
  remaining time budget (an unknown or unmeasured estimate is not B);
* **O**, otherwise excluded: for example unhealthy, circuit open, memory admission, disabled, or a non-cloud
  `remote` deployment;
* **Q**, qualifies.

Cloud is considered only when every local candidate is H or B, or when the alias names no local or `remote`
member (`no_local_candidate`). Any Q or O keeps the request local. Only the alias's own `cloud` members are
considered, each needing every required capability `supported`, an allow-listed host and a price entry; a
cloud deployment id requested directly is refused with `422 no_eligible_deployment`. Tool follow-ups,
continuations and pinned sessions never escalate, and a request already dispatched locally never escalates
after it fails. An escalated request is dispatched once: a refused redirect is not retried elsewhere.
A cloud backend is never contacted for discovery or health checks. <!-- claim: CB02 -->

A cloud dispatch first reserves its maximum cost and one request against the hard caps; when a cap would be
exceeded and nothing else qualifies, the answer is `422 burst_cap_exhausted` with the cap, its use and its reset
time. <!-- claim: CB03 -->

In burst mode the decision record adds `escalated_to_cloud`, `escalation_reason`, `local_classification` (each
local candidate's class with its blockers or budget numbers), `cloud` (each cloud candidate's provider, host,
price, blockers and cap use) and `redaction` (mode and counts only), with no prompt or completion text; every chat
answer carries `X-ModelSaar-Escalated-To-Cloud: true` or `false`. `modelsaar decisions`, `modelsaar status` and
the admin console show the escalation, its reason, the redaction counts and cap use against each limit; a request
row shows the cap use recorded when its cap was reserved or checked, not current use. <!-- claim: CB06 -->

All of this is fixture-tested against a fake backend declared `locality: cloud` on loopback; use with a real
cloud provider is NOT RUN. <!-- claim: CB07 -->

## C. Classification

Deterministic signals handle clear cases at ~0.3–0.6 ms overhead. The optional local classifier
(`routing.classifier`) runs only when `enabled` and (by default) only when the deterministic result
is ambiguous. Contract:

* input: structural facts + a truncated excerpt of the last user text (`max_input_chars`)
* output, `mode: chat` (default): `{"task": <one of the closed label set>, "confidence": 0..1}` via
  `response_format` (`json_schema` if the deployment supports it, else `json_object`), `temperature 0`,
  `max_tokens 64`
* output, `mode: decision`: the deployment must be a decision model (`role=decision`, e.g. Ollama's
  `nimble`, `clef`, `laya`, discovered from the `decision` capability); the gateway asks its native
  decision endpoint (Ollama `POST /v1/systemone`) one `choice` question whose criteria are the closed
  label set and takes the answer's arg-max label with that label's probability as the confidence —
  no free text is generated or parsed
* `timeout_s`; any timeout, error, or out-of-contract answer → deterministic result stands
* it calls its configured deployment directly (never `auto`), cannot invent endpoints, change
  requirements/capabilities or policy, and its memory/latency is visible in `/admin/status`

A text-only classifier never claims to inspect image contents; it only sees `has_images`.

## D. Ranking (`routing/scoring.py`)

For each eligible deployment:

| component | source | label |
|---|---|---|
| `quality` | measured success for the task (eval/probe, keyed by fingerprint) → else catalogue/operator prior → else uncalibrated prior (0.5 + small size heuristic, capped 0.75) | `measured:<n>`, `prior:<provenance>`, `uncalibrated[:size-heuristic]` |
| `uncertainty` | `1/sqrt(n)` for measured; 0.25 prior; 0.35 uncalibrated | |
| `latency_cost` | measured p50 for the task → else parameter-size heuristic, normalised among candidates | `latency:measured` / `size-heuristic` |
| `residency_cost` | 0 if loaded, else (load-time estimate + `routing.cold_load_penalty`) / the largest load-time estimate among candidates; the estimate is measured `load_ms` when one exists, else the memory heuristic, else a default | `load:measured` / `memory-heuristic` / `unknown-default`; `cold_load` per candidate |
| `overhead_cost` | normalised memory estimate | |
| `affinity_adjust` | ± `routing.switching_penalty` for the session's current deployment (hysteresis) | |

`score = w_q·quality − w_lat·latency_cost − w_res·residency_cost − w_over·overhead_cost + affinity`

Profiles (`routing.profiles`): quality (1.0, 0.15, 0.10, 0.05), balanced (1.0, 0.45, 0.30, 0.10),
fast (0.6, 1.0, 0.6, 0.2). When the quality of two candidates is within the evidence tolerance
(`uncertainty/2` for measured, 0.03 for priors) the lower-overhead one wins — which means that with no
measurements, `auto` prefers the cheaper of effectively-tied models. Run `modelsaar eval --mode live
--save-measurements` to replace priors with measurements on your hardware.

For ambiguous requests quality is blended across the candidate task labels weighted by confidence.

### Cold-load penalty (`routing.cold_load_penalty`)

```yaml
routing:
  cold_load_penalty: 20000   # ms added to a non-resident candidate's load estimate; default 0
```

* **What it does.** For a candidate whose model is not resident, the penalty is added to its estimated load
  time before `residency_cost` is computed: `(load estimate + penalty) / largest load estimate`. The divisor is
  the largest *unpenalised* estimate, so the penalty always counts, even when only one candidate is cold.
  Resident candidates keep `residency_cost` 0. A higher penalty makes `auto` prefer a model that is already
  loaded, even at slightly lower estimated quality; how much quality it outweighs depends on the profile's
  `residency` weight. <!-- claim: VC02 -->
* **Units and range.** Milliseconds, a number from 0 to 600000 (10 minutes, the same ceiling as
  `routing.load.min_gain_ms`). It is in milliseconds, not a multiplier, so that it adds to the load
  estimate in that estimate's own units, and it still has an effect when the load estimate is a default.
  Negative values would reward cold models and are refused, as are booleans and strings. The 600000 ms
  ceiling matches `routing.load.min_gain_ms`, and bounds what an operator can configure.
* **Default 0.** With 0 the formula is exactly the earlier one, and every existing choice is unchanged.
* **What it never changes.** Hard filters run before ranking, so an ineligible resident model is never
  chosen over the only eligible cold one. A pinned session, a tool round trip (`failover_allowed=false`) and
  a reasoning continuation stay on their deployment whatever the penalty. The time-to-answer estimates
  (`timing.load_ms`, `eta_ms`; [below](#slow-and-saturated-deployments-routingload-time-budgets)) are
  estimates of time and do not include it.
* **Where it shows.** Every candidate in a decision record carries `cold_load`: whether the model was
  resident, the load estimate in whole milliseconds, its source (`measured`, `memory-heuristic`,
  `unknown-default`), its provenance (`measured` or `estimate`), and `penalty_ms` (0 for a resident
  candidate). A penalised candidate also gets the note `cold-load penalty: +N ms on the measured|estimate
  load`, and the admin console's explanation of `residency_cost` names the penalty. These are numbers and
  fixed labels only. Fixture evidence: `tests/test_cold_load_penalty.py`; a live run with a penalty is NOT RUN.

```json
{"deployment": "ollama/cold:8b", "residency_cost": 1.35, "notes": ["latency:size-heuristic", "load:memory-heuristic",
 "cold-load penalty: +20000 ms on the estimate load"], "cold_load": {"resident": false, "load_estimate_ms": 1600,
 "load_source": "memory-heuristic", "load_provenance": "estimate", "penalty_ms": 20000}}
```

Ranking's `latency_cost` is a property of the deployment (a probe measurement or a size heuristic). How
long a deployment has actually been taking on your traffic, and whether its slot is busy right now, are
handled by a separate step after ranking: see [Slow and saturated deployments](#slow-and-saturated-deployments-routingload-time-budgets).

## E. Affinity and continuity

* Session keys come only from explicit sources, in a fixed order of precedence: `modelsaar.session`
  in the body, the client-compatibility body field `session_id` (llama.cpp-style clients such as
  Odysseus; validated as a non-empty printable string ≤ 256 characters), configured headers
  (`X-ModelSaar-Session`, `X-OpenWebUI-Chat-Id`, …), configured body fields (`prompt_cache_key`).
  When sources carry different ids the first wins and the rest appear in the decision as
  `affinity.ignored_hints`. Keys are scoped to the authenticated caller. API keys and system prompts
  are never session ids. Entries expire after `affinity.ttl_s`.
* `cache_prompt` (same clients) is consumed, never forwarded: `true` is an advisory hint recorded in
  the decision (`compat.cache_prompt`; the backend manages its own prompt cache, no hit is promised);
  `false` is refused with `400 unsupported_capability` because no shipped backend path can guarantee
  a per-request cache bypass. See [Odysseus](clients/odysseus.md).
* Tool round trips keep their deployment even without a session id: the gateway remembers the
  tool-call ids it returned and pins the follow-up carrying their results. If the pinned deployment
  is no longer eligible, the request fails (`affinity_broken`) rather than handing a tool workflow
  to another model.
* Pinned requests are still revalidated against health and hard policy every time.
* One opt-in exception to "a pinned session stays" (`routing.research.override_session_pin`, off by
  default): a new user turn that is a research request, when another eligible deployment has a usable
  research measurement ([Research requests](#research-requests-routingresearch)). Tool round trips and
  continuations are never part of it.
* Without any identifier, general chat is request-routed (documented stateless policy). For
  clients that cannot send an identifier, request a concrete deployment id instead of `auto`.
* Affinity does not require residency: a model may unload between turns and remain selected.

## F. Decision record

```json
{
  "request_id": "req_…", "config_hash": "…", "registry_version": 3,
  "requested_model": "auto", "alias": "auto", "profile": "quality",
  "requirements": {"primary_task": "coding", "tasks": {"coding": 0.7}, "needs_tools": true, "tokens": {...}},
  "exclusions": {"ollama/plain:3b": ["tool calling required; capability tools is unsupported (source_claim)"]},
  "candidates": [{"deployment": "ollama/big:27b", "quality": 0.72, "evidence": "prior:catalogue …", "score": 0.61, "notes": [...]}],
  "chosen": "ollama/big:27b", "evidence": "prior:catalogue",
  "reasons": ["task=coding (clear); required: tool support; context need ~1600 tokens",
              "1 deployment(s) excluded by hard filters; 2 eligible",
              "ollama/big:27b ranked first on profile quality: quality 0.72 (prior:catalogue), latency cost 1.00, not resident"],
  "overhead_ms": 0.41, "outcome": "ok", "failover": []
}
```

Two fields are present only when they apply: `response` — structural facts about the answer that was
returned (`finish_reason`, the number of structured tool calls and their function names for a complete
answer; `{"form": "stream", "tool_calls": n}` for a stream; never arguments or content) — and `dry_run`,
set by the admin console's dry run, which lists the steps of a live request it skipped.

Inspect with `modelsaar explain` (offline dry run), `modelsaar explain --live` (running gateway),
`modelsaar decisions [request_id]`, `GET /admin/decisions`, or the [admin console](admin-console.md) at
`/admin/ui`, which explains a record in sentences. Responses carry
`X-ModelSaar-Request-Id`, `X-ModelSaar-Deployment`, `X-ModelSaar-Profile`; the `model` field keeps
the requested alias by default (`server.response_model_field: deployment` to change). Routing
commentary is never injected into assistant content.

## Decisions (`POST /v1/decisions`)

Typed questions about a *state*, answered by a **decision model** (`role: decision` — an Ollama model
whose capabilities list `decision`: nimble, clef, laya, …) through its native endpoint (Ollama
`POST /v1/systemone`, Ollama ≥ 0.35.0). The gateway adds authentication, model resolution, admission,
the locality policy and a decision record; the body and the answer are Ollama's documented System One
contract:

```json
{"model": "auto",
 "state": "Our checkout has returned 500 errors since 9am.",
 "questions": {
   "label":   {"type": "choice", "instructions": "Which label fits this ticket?",
               "criteria": {"bug": "Software errors", "billing": "Payments and refunds", "account": null}},
   "angry":   {"type": "noul",  "instructions": "Is the customer angry?"},
   "urgency": {"type": "score", "instructions": "How urgent is it?", "criteria": ["not urgent", "soon", "today", "now"]}}}
```

* `model`: a discovered decision deployment id (`ollama/nimble-v3:latest`, or a bare model name when
  unambiguous) or `auto` — every decision-role deployment that passes the hard filters (enabled,
  healthy, `security.locality_mode`, memory feasibility, vision when `images` are sent), resident ones
  first, then by id. Chat aliases are not accepted. No quality scoring applies: decision models are not
  measured by the evaluation harness, so the choice is deterministic and fully explained in the record.
* `state`: a non-empty string, or an object/array (serialised as JSON for the model); never chat messages.
* `questions`: 1–64 named questions (`[A-Za-z0-9_.-]{1,100}`): `choice` with 2–255 option keys (descriptions
  or `null`), `noul` (yes/no; optional `criteria: {"true": …, "false": …}`), `score` with 2–10 ordered
  level descriptions. `instructions` is required and takes the same string/object/array forms as `state`.
* `images` (optional): base64 strings shared by all questions — raw base64 only, no URLs or data URLs;
  routes only to decision models with verified `vision`.
* Refused with `400 invalid_request_error` (the `param` names the field): any other field (including
  `keep_alive` and `stream` — lifecycle is the gateway's, and the endpoint never streams), empty or
  whitespace state, more than 64 KiB of state + questions, malformed questions or images.
* Size limits, in order: the gateway reads at most `server.max_request_bytes` (default 32 MiB) of the
  client's body — a declared `Content-Length` above it is refused with `413` before any byte is read,
  and a streamed/chunked body is cut off with `413` as soon as it passes the limit, so no request is
  ever buffered beyond that bound; then state + questions must fit 64 KiB (`400`); then the request as
  the backend will receive it (JSON including base64 images) must fit the documented 32 MiB
  whole-request limit of Ollama's local System One endpoint (`413`, `param` `images`), checked before
  dispatch so an oversized image set never reaches the backend.
* Only `model`, `state`, `questions` and `images` reach the backend.

Response (`200`): `{"model": <requested or deployment, per server.response_model_field>, "answers":
{<name>: <answer>}, "usage": {"input_tokens", "output_tokens"}}` with the documented answer shapes —
`choice` → `{type, choice, probabilities, confidence}`, `noul` → `{type, noul}`, `score` → `{type, score,
legend, probabilities, confidence}`. Every answer is validated against its question before it is returned
(matching type, exactly the question's options/levels, finite probabilities and confidence in [0, 1], the
choice as arg-max); a backend answer that violates this is `502 decision_contract_violation`, never passed
on. Other outcomes follow the gateway's conventions: `401` missing key; `404 model_not_found`; `422
no_eligible_deployment` with per-deployment blockers (role mismatch for a chat model, locality, vision,
no decision model discovered); `503 admission_rejected`; `501 unsupported_backend` for a backend without a
decision endpoint (`openai_compatible`); upstream errors keep the backend's status with
`upstream_error` and its message; `504 upstream_timeout` (the slot is held as uncertain, as for chat).
Headers: `X-ModelSaar-Request-Id`, `X-ModelSaar-Deployment`; the record is under `/admin/decisions`
with `endpoint: "decisions"`. The endpoint changes nothing for chat routing: decision-role deployments
are never chat candidates, and `/v1/decisions` never consults the router's scoring or the classifier.

## Embeddings

`/v1/embeddings` routes an alias defined under `embeddings:` to the contract's deployments only.
Members must be **one verified identity**: the Ollama digest, or `backends[].models[].identity` for
generic endpoints. The alias's identity is established **before any request is dispatched**:
`embeddings[].identity` when declared, else the identity recorded for the alias, else the verified
identity of the first member *in contract order* whose identity is known — recorded synchronously
at that moment, so two concurrent first requests see the same anchor and cannot bind two embedding
spaces (nothing learned from a response ever becomes the anchor). A member with an unknown identity
is never used as a replica (a model-name match is not an identity); a member whose identity differs
is excluded with a re-indexing remedy, whatever its dimensions — never a silent switch to a different
space. When members declare several identities the decision says which one was anchored and asks
for an explicit `embeddings[].identity`.
After you change the model deliberately, re-index and set `embeddings[].identity` to the new value.
Request-level `dimensions` that differ from the alias and `encoding_format` other than `float` are
rejected (`400 unsupported_contract_option`). Every response is validated (vector count, indices,
dimensions, finite values, unit norm when `normalized: true`); a violation is `502
embedding_contract_violation`, never a 200. `query_prefix`/`document_prefix` are not applied by the
gateway (inputs are forwarded verbatim) and are rejected when non-empty. A concrete embedding
deployment id can also be requested directly.

## Request fields on the Ollama path

*On `main` after 0.2.0 — not in a released version yet. 0.2.0 behaves as described in its tagged copy of this file.*

Ollama's OpenAI layer receives only what positive evidence covers. The documentation
(docs.ollama.com/api/openai-compatibility, checked 2026-12-05) decides, except where a behaviour was
measured on a named Ollama version; a runtime that reports an older, pre-release or unreadable version is
treated as the documentation describes. `OLLAMA_FIELD_POLICY` in `adapters/ollama.py` is the table, and a
test fails when the gateway accepts a field the table does not classify.

| field(s) | on the Ollama path | evidence |
|---|---|---|
| `messages` (text, base64 images), `tools`, `response_format`, `stream`, `stream_options.include_usage`, `temperature`, `top_p`, `max_tokens`, `stop`, `seed`, `presence_penalty`, `frequency_penalty`, `reasoning_effort` | forwarded unchanged | documented as supported |
| `max_completion_tokens` | sent as `max_tokens` (same bound; it wins over a `max_tokens` sent alongside) | Ollama documents `max_tokens` only |
| `logprobs`, `top_logprobs` | forwarded when the runtime reports **Ollama ≥ 0.40.16**; refused (422) on anything older or unreadable | documentation lists "Logprobs" as unsupported; measured on 0.40.16 by the owner on the GX10, streamed and non-streamed, 2026-12-05 (`openai/openai.go` of that tag; issue #32) |
| `tool_choice` | `auto` omitted (Ollama's default); `none` expressed by omitting the tools; `required`/named refused | documented as unsupported |
| `logit_bias`, `n` > 1, `modalities` beyond text, `audio` (output), `web_search_options` | refused (422) when actively used | documented as unsupported, or not listed and not expressible |
| `user`, `metadata`, `store`, `prompt_cache_key`, `service_tier`, `prediction`, `parallel_tool_calls` | not forwarded; the decision record notes it | not listed; the answer does not depend on them (`parallel_tool_calls: true` is routed only to a deployment whose parallel tool calls were probed; `false` cannot be enforced by this runtime and the note says so) |
| image URLs that are not inline `data:` | refused before dispatch | documented as unsupported; the gateway never fetches remote media |

A field carrying its neutral value asks for nothing and is never a reason to refuse: `n: 1`,
`logprobs: false`, `modalities: ["text"]`, an empty `logit_bias`, or `null`. When a request needs
something Ollama cannot serve, the truthful alternative is an explicitly configured deployment on a
runtime that documents it (for example vLLM for `tool_choice: required`), addressed by an alias that
lists it — the gateway does not substitute a backend on its own and does not approximate the field.

## Memory budgets

A `resource_pools[].memory_gb` is a hard admission constraint: resident weights (deployments the
runtime reports loaded), every distinct deployment currently reserved (incl. an uncertain hold after
a timeout/disconnect and the classifier), every deployment **assumed resident** since its last
completed dispatch, and the candidate, plus `memory_margin_gb`, must fit. A request slot and weight
residency are different events: when a response ends the slot is released but the weights stay
loaded, so the pool keeps counting them until the runtime's residency observation (Ollama `/api/ps`
on the periodic refresh or `/admin/refresh`) reconciles the registry. Runtimes that cannot report
residency keep the assumption indefinitely unless `assumed_residency_ttl_s` is set — the gateway
cannot see when such a runtime evicts a model, so the conservative choice is the default. A *failed*
residency query (`/api/ps` errors while the runtime is otherwise healthy) is not an observation: known
and assumed occupancy is kept until the query succeeds again. A reservation released because the
connection was refused before the request was sent (`connect` failure) does not assume residency —
nothing reached the runtime — so failover to another deployment is not blocked by phantom weights;
any outcome where loading or computation may have started keeps the conservative assumption.

### Which figure is counted for a model (`memory_evidence`)

*On `main` after 0.2.0 — not in a released version yet. 0.2.0 behaves as described in its tagged copy of this file.*

With the default `memory_evidence: observed`, the figure comes from the best evidence available for the
model's present state:

| state of the model | figure counted | source shown in the decision |
|---|---|---|
| resident, and the runtime reports its footprint (Ollama `/api/ps`) | the runtime's own number, in the pool's units (below) | `observed: ollama /api/ps` |
| resident, with an operator `memory_gb_estimate` above the observation | the operator's value (an override is a floor, never undercut) | `operator override (floor; …)` |
| not resident (cold candidate), or dispatched but not yet observed | the larger of the static estimate and the **last observation** of the same checkpoint | `last observed: ollama /api/ps (not resident now …)` or the estimate's provenance |
| never observed | the static estimate (Ollama: weights file size × 1.15; other runtimes: declared) | the estimate's provenance |
| nothing known | unknown → `unknown_memory_policy` | `unknown` |

Units follow `resource_pools[].kind`, using the two fields Ollama documents for a running model
(`size` "Size of the model in bytes", `size_vram` "VRAM usage in bytes"; `ollama ps` derives its
CPU/GPU split from them):

| pool `kind` | counted for a resident model | why |
|---|---|---|
| `unified` (default; Apple silicon, NVIDIA unified-memory boards such as the GX10) | `size` | GPU and CPU allocations come out of the same memory |
| `gpu` | `size_vram` (falls back to `size` when the runtime gives no GPU share — that can only overcount) | the budget is the GPU's memory; a CPU-offloaded part does not use it |
| `cpu` | `size − size_vram` | what sits in system memory |
| `remote` | static figures only | nothing local is observed |

What this closes, and what it does not:

* **The undercount of the weights-only estimate.** A loaded model's `size` includes the allocation for its
  context, which a file-size estimate cannot know (a large `OLLAMA_CONTEXT_LENGTH` can multiply it). While
  the model is resident the observation replaces the estimate in both directions — no undercount, and no
  overcount where × 1.15 was too much.
* **Cold models.** A model that is not resident is never loaded to be measured. It is counted at the larger
  of its estimate and what the same checkpoint (same fingerprint) occupied the last time it was seen
  loaded; that last observation is kept in the state DB (bytes, context length and a timestamp — no
  content) so it survives a restart. A model that was never observed has only its estimate: its first
  load can still exceed it, which is what `memory_margin_gb` is for.
* **Transient errors.** A failed `/api/ps` keeps the previous flags *and* the previous figures.
* **Double counting.** One physical model (same endpoint, same model name) is counted once, however many
  requests it serves and however many `backends[]` entries point at that server.
* **Models the gateway did not load.** Resident models that match no registry deployment (pulled or
  started outside the gateway) are counted against the pool of the backend that reported them; `doctor`
  and `/admin/status` (`memory_unattributed`) name them.
* **Staleness.** An observation is as old as the last residency refresh (`server.residency_refresh_s`,
  15 s by default). A model loaded outside the gateway inside that window is not yet counted, and one
  the runtime evicted is still counted until the next refresh. The decision shows `observation_age_s`.
* **Not measured:** other processes, fragmentation, and the growth of a runtime's workspace during a
  request. This remains a budget with a margin, not an out-of-memory guarantee, and nothing here reads
  physical memory. Whether `/api/ps` `size` tracks real usage on a given machine is a live check
  (`scripts/ps_memory_check.py` prints the figures next to the weights-file sizes without loading
  anything).

`memory_evidence: estimate` restores the 0.2.0 behaviour (static estimates only, nothing unattributed).
Unified memory is counted once per pool. Unknown figures follow `unknown_memory_policy`: `allow` counts them as 0 and labels the decision; `reject`
refuses admission whenever *any* counted member — the candidate, a resident or a reservation — has an
unknown estimate, because one unknown model makes the budget unverifiable. The check runs atomically
with the pool slot; `/admin/status` shows `memory_reserved_gb`, the holders and
`memory_assumed_resident`.

### Residency and the memory budget in each explanation (WO 3.3)

Every eligible candidate in a decision record carries `memory`: what the gateway knew about residency and
the pool's memory budget when it ranked that candidate. `modelsaar explain` prints it for the chosen
deployment as one `memory:` line, and the admin console's explanation shows it under "Memory and residency at
decision time" (and for each alternative). It is read-only: it applies no admission rule and changes nothing.
<!-- claim: VC03 -->

* **Resident set.** The deployments resident in the candidate's pool (or its backend when it has no pool) as
  the runtime last listed them. `resident` is `true`/`false` from a successful listing, the last good listing
  when the latest one failed (`carried_forward`), or `"unknown"` when the runtime does not report residency
  (`not_reported`, for example a vLLM server) or has not been listed yet. A runtime that does not report
  residency is never read as "not resident"; such deployments are listed in `residency_not_reported`, and when
  no member reports, the resident set is `"unknown"`.
* **Budget and use.** `budget` is `null` without a `memory_gb` for the pool ("not configured" in the
  explanation). Otherwise it has the pool's `memory_gb` and `margin_gb`, `in_use_gb` (what was counted
  without this choice), `with_choice_gb` (with it; equal to `in_use_gb` when the model is already counted),
  `this_model_gb` and its source, and `fits`. The figures are the [counted figures above](#which-figure-is-counted-for-a-model-memory_evidence).
  **Unknown memory is `"unknown"`, never 0.** Admission under `unknown_memory_policy: allow` still counts an
  unknown figure as 0; the explanation does not show that 0. Any unknown member makes `with_choice_gb`
  unknown, and `in_use_gb` is unknown when an unknown figure is already in use: another member's, or the
  candidate's own once it is counted (for example assumed resident after it answered on a runtime that reports
  no memory).
* **Estimated load cost.** 0 ms for a resident model; otherwise the candidate's `cold_load` estimate and its
  provenance ([cold-load penalty](#cold-load-penalty-routingcold_load_penalty)). When residency is unknown,
  the estimate applies only if the model is not resident.
* **Would it evict.** `would_evict` is `false` when there is no budget or the choice fits; `true`, with the
  ids in `evict`, when it does not fit and opt-in `lifecycle.auto_evict` has a plan that frees enough
  ([lifecycle](lifecycle.md)); `"unknown"` when a counted figure is unknown. The plan is asked, never
  carried out at decision time: what was really unloaded is the record's `evictions`.
* **No prompt text.** Ids, numbers and fixed labels only.

Explanation excerpt (fixture: `hot:8b` resident at 6 GB by `/api/ps`, `cold:14b` declared 9 GB, pool budget
24 GB with a 1 GB margin, then 12 GB with `auto_evict`; `tests/test_admin_console.py -k "memory or resident"`):

```text
memory: ollama/cold:14b: resident no (the runtime's own list of resident models); resident in pool pool: ollama/hot:8b; memory budget 24.0 GB (margin 1.0 GB): in use 6.0 GB, 15.0 GB with this model (9.0 GB, operator override); estimated load 7200 ms (estimate, from memory-heuristic); would evict: no.
memory: ollama/cold:14b: resident no (the runtime's own list of resident models); resident in pool pool: ollama/hot:8b; memory budget 12.0 GB (margin 1.0 GB): in use 6.0 GB, 15.0 GB with this model (9.0 GB, operator override); estimated load 7200 ms (estimate, from memory-heuristic); would evict: yes (ollama/hot:8b).
```

Fixture evidence only; a live run on real hardware is NOT RUN.

## Slow and saturated deployments (`routing.load`, time budgets)

Ranking (section D) decides which deployment is expected to answer *best*. Two things it does not see are
how long a deployment has actually been taking on your traffic, and whether its slot is busy right now.
Without them a request queues on the first-ranked deployment for up to the pool's `queue_timeout_s` while
an idle deployment of nearly the same quality sits next to it. `routing.load` adds both signals; time
budgets bound how long a request may wait. Everything here works with any backend: the numbers come from
the gateway's own clock and its own admission state, never from a runtime-specific interface.

```yaml
routing:
  load:
    mode: observe          # off | observe (default) | prefer
    max_quality_drop: 0.05 # the most estimated quality a move may give up (0..1, the scale of `quality`)
    min_gain_ms: 250       # a move must be estimated to answer at least this much sooner
    allow_cold: false      # never move to a deployment that is not resident (it would cost a model load)
    min_samples: 3         # observations of one kind needed before they replace the heuristic
    stale_after_s: 900     # ...and how old the newest of that kind may be
    ewma_alpha: 0.2        # weight of the newest observation in the running mean
aliases:
  auto:
    budget:                # optional; applies to every request for this alias
      max_wait_ms: 2000    # longest a request may wait for a slot before it is dispatched
      max_latency_ms: 8000 # target for the estimated time to answer
      on_miss: best_effort # best_effort (default) | reject — what to do when no estimate meets max_latency_ms
```

| mode | what is measured and recorded | what changes in routing |
|---|---|---|
| `off` | nothing | nothing (0.3.0 behaviour; a latency budget still computes estimates for the requests that carry one) |
| `observe` (default) | serving latency per deployment; every decision records each candidate's estimate and, under `load.would_move`, the move `prefer` would have made | nothing |
| `prefer` | the same | a request moves to a comparable deployment that is estimated to answer sooner, and may spill over to one when admission refuses it or its wait budget runs out |

Start with `observe`, read a day of `modelsaar decisions` (look for `would_move`), then set `prefer`.
`modelsaar init` writes no `routing.load` block: new and upgraded installations both start in `observe`.

### What is measured

On every request it dispatches, the gateway records three kinds of measurement per deployment, each as an
exponentially weighted mean with its own sample count and age:

| kind | measured from → to | recorded on |
|---|---|---|
| `total` | dispatch → complete answer | successful non-streamed requests |
| `ttft` | dispatch → first byte | streams, including ones the caller later abandons |
| `hold` | dispatch → slot released | completed requests of either form |

Failures, timeouts and abandoned answers are not service-time samples. The statistics belong to the
deployment's fingerprint (a different model behind the same id starts again), live in memory only (a
restart starts empty) and follow the mix of requests the deployment recently served — a routing signal,
not a benchmark. A kind is used once it has `min_samples` samples and while its newest sample is younger
than `stale_after_s`; streamed traffic does not keep an old full-answer mean alive, and the reverse. A
kind that went stale starts again with its next sample. `modelsaar status` and `GET /admin/status`
(`latency.observed`) show the current values.

### The estimate

For every ranked candidate: `eta_ms = expected_wait_ms + load_ms + service_ms`.

* `service_ms` — what the caller waits for once dispatched: the first byte of a stream, the whole answer
  otherwise. `service_source` says where it comes from: `observed:<n>`; `observed-total:<n>` /
  `observed-hold:<n>` (the other kind of observation, used as a bound when the wanted kind has too few
  fresh samples); otherwise what ranking uses — a probe measurement (`measured`) or the labelled
  `size-heuristic`.
* `expected_wait_ms` — from the admission state at that instant. For the backend's slot and the pool's
  slot: requests already queued plus this one, minus free slots, times the observed slot-hold time,
  divided by the slot's limit; the tighter slot decides. In-flight requests count as if they had just
  started and uncertain holds count as busy, so it errs on the long side. `queue` shows the state it was
  computed from (`pool host-a: 1 active of 1, 0 queued`).
* `load_ms` — the model-load estimate when the deployment is not resident, else 0.

Reported values are whole milliseconds, rounded up. They are estimates: a queue moves, answers differ in
length. Nothing is reserved by computing them.

### `prefer`: which requests move, and where

Candidates are *comparable* when their estimated quality is within `max_quality_drop` of the ranking's
first choice and (unless `allow_cold`) they are resident. Among comparable candidates the request goes to
the one with the smallest `eta_ms`, if that is at least `min_gain_ms` sooner than the first choice.

A move never crosses a hard requirement: candidates were already filtered for capability, context,
privacy/locality, health and memory (section B), so every comparable candidate satisfies them. And a
request that is tied to one deployment is never moved, whatever the estimates or its budget say:

| request | recorded as `load.fixed` |
|---|---|
| tool-result turn whose tool calls that deployment issued | a tool round trip is in progress on this deployment |
| conversation carrying reasoning continuation state | reasoning continuation state ties the request to this deployment |
| session pinned by affinity (and the pin is the first choice) | the session is pinned to … |
| explicit deployment (`"model": "backend/model"`) | an explicit deployment was requested |
| alias with a cascade | the alias uses a cascade |
| cluster job (`POST /v1/cluster/jobs`) | a cluster job is placed among its verified replicas by the job scheduler |

Besides the move at routing time, `prefer` allows a *spill*: when admission refuses the chosen deployment
(queue full, queue timeout) or the wait budget runs out, the request goes to another comparable candidate
— only one that has a free slot at that moment, so the spill itself never queues. Replica scheduling
(the same weights on another host) is tried first. A spill is recorded under `load.spilled`.

### Time budgets

A budget comes from the alias (`aliases.<name>.budget`) and/or the request:

```json
{"model": "auto", "messages": [...], "modelsaar": {"budget": {"max_wait_ms": 500, "max_latency_ms": 3000, "on_miss": "reject"}}}
```

The same `modelsaar.budget` object is accepted on `/v1/chat/completions`, `/v1/responses` and
`/v1/messages`. A request can tighten its alias's budget and never loosen it: each limit is the smaller of
the two, and `reject` wins over `best_effort`. Unknown keys and wrong types are `400`, not ignored.

* **`max_wait_ms` is a bound.** It is one allowance for all the time the request spends waiting for
  admission, whichever deployments it tries. When it is used up the request spills (see above) or is
  refused with `503 wait_budget_exceeded` — nothing was dispatched, so retrying is safe. It applies in
  every mode; the spill needs `prefer`. `0` means "never queue".
* **`max_latency_ms` is a target on the estimate.** The best-ranked comparable candidate whose `eta_ms`
  is within the target is used (in `observe` and `off`, and for requests that may not move, only the first
  choice is considered). If none is: `best_effort` uses the soonest and records
  `budget.latency: estimated_over_budget_best_effort`; `reject` answers `503 latency_budget_unmeetable`
  before anything is dispatched. An answer that then takes longer than the target is not cut: this is not
  a request timeout (`server.request_timeout_s` and the backend's `timeout_s` are).
* **Cluster jobs take no budget.** A job is asynchronous and waits for one of its verified replicas.
  `modelsaar.budget` on `POST /v1/cluster/jobs` is `400 budget_not_supported` (before a job is created);
  an alias budget is recorded as `budget.applied: false` with the reason, and not applied.

| status / code | meaning | `Retry-After` |
|---|---|---|
| `503 wait_budget_exceeded` | no slot within `max_wait_ms`; nothing dispatched | estimated wait, 1–60 s |
| `503 latency_budget_unmeetable` | no allowed candidate is estimated to meet `max_latency_ms` and `on_miss: reject`; nothing dispatched | estimate-based |
| `429` / `503 admission_rejected` | queue full / queue timeout without a budget (status and code unchanged; the body now adds `estimated_wait_ms`, `queue`, `tried`) | estimated wait, 1–60 s |
| `400` (`param: modelsaar.budget…`) | malformed budget | — |
| `400 budget_not_supported` | budget on a cluster job | — |

Both `503` bodies carry `modelsaar.request_id`; `wait_budget_exceeded` adds `deployment`,
`estimated_wait_ms`, `queue` and `tried`, `latency_budget_unmeetable` adds every candidate with its
`timing` and the `budget`.

### In the decision record

Recorded with the fixture backends (two deployments, one slot each; the first-ranked one busy):

```json
{
  "chosen": "b/beta:8b",
  "load": {
    "mode": "prefer", "ranked_first": "a/alpha:8b", "moved": true,
    "comparable": ["a/alpha:8b", "b/beta:8b"], "max_quality_drop": 0.05,
    "chosen": "b/beta:8b", "quality_given_up": 0.02, "spill": ["a/alpha:8b"],
    "why": "a/alpha:8b ~816 ms: queue ~408 ms (pool host-a: 1 active of 1, 0 queued), service ~408 ms (observed:3); b/beta:8b ~54 ms: service ~54 ms (observed:3) — estimated 762 ms sooner, quality 0.78 vs 0.80 (within max_quality_drop 0.05)"
  },
  "budget": {},
  "timing": {"deployment": "b/beta:8b", "admission_wait_ms": 0, "service_ms": 53},
  "candidates": [
    {"deployment": "b/beta:8b", "timing": {"service_ms": 54, "service_source": "observed:3", "expected_wait_ms": 0, "load_ms": 0, "eta_ms": 54, "queue": "free slot"}},
    {"deployment": "a/alpha:8b", "timing": {"service_ms": 408, "service_source": "observed:3", "expected_wait_ms": 408, "load_ms": 0, "eta_ms": 816, "queue": "pool host-a: 1 active of 1, 0 queued"}}
  ]
}
```

`load` — `mode`, `ranked_first`, `moved`, `comparable`, and when applicable `chosen`, `why`,
`quality_given_up`, `fixed`, `would_move` (`observe`), `spill` (where the request may go), `spilled`
(where it went). `budget` — the effective limits, plus `latency` (`estimated_within_budget`,
`estimated_over_budget_best_effort`, `unmeetable`) and `wait: exceeded`. `timing` — what happened:
`admission_wait_ms`, then `service_ms` (non-streamed) or `ttft_ms` (streamed). Candidate `timing` is the
estimate made before dispatch. The same reasoning appears in `reasons` ("load-aware selection: …").

### What this is evidence of

The behaviour above is covered by regression tests against the fixture backends
(`tests/test_load_aware_routing.py`): what is measured, where requests go, that waiting is bounded, that
constraints hold, for streams and cancelled streams. Those tests assert the gateway's behaviour, not
any model's speed or quality. How much `prefer` helps on a given machine depends on its models and
traffic; `observe` shows that before anything changes. Hardware runs are listed in the
[acceptance matrix](roadmap-matrix.md).

## Research requests (`routing.research`)

An agent client sends its whole tool list, a long system prompt and the conversation so far with every
request. Those describe the client, not what the user is asking for now. Before this section existed, "do
deep web research on Bitcoin" sent from a coding agent was classified `coding` — from the tool list
("agent tools imply code work") and code in earlier turns — and went to whichever deployment ranks first
for code. Two things changed: such a request is recognised from the user's own words, and it is ranked on
evidence about researching, which only an operator's own trials can supply.

```yaml
routing:
  research:
    detect: true                 # recognise explicit research / sourcing intent in the current user message
    min_trials: 5                # a measurement is used from this many trials on ...
    max_age_days: 30             # ... while the trials are younger than this (the file's measured_at)
    override_session_pin: false  # true: a new research turn may leave a pinned session for measured evidence
```

### Which requests get the `research` label

Only the **newest user message** is read, and only outside quoted material (fenced and inline code,
block-quote lines, text in quotation marks). English phrases, a short list of unambiguous ones:

| kind (`requirements.research.phrase`) | examples |
|---|---|
| web research phrase | "do deep **web research** on …", "research … online" |
| web search request | "**search the web** for …", "look this up online", "google it" |
| sourcing request | "… **with sources**", "cite your sources", "find me papers on …", "fact-check …" |
| research as the request | "**do some research** on …", "please research …", "deep research on …" |

| the current user message is | classification |
|---|---|
| a research request | `research` 0.9 is the task. The tool list, the system prompt and code in earlier turns add **no** label (they are recorded as `agent:not counted`, `coding:not counted`). Quality is judged on research evidence alone: other labels the message itself may pick up (math, extraction, …) are recorded but not blended into it. Hard requirements are untouched — a request with tools still needs verified tool support |
| a research request **and** a coding request (it contains code, names a source file, or asks to fix / refactor / implement / test something) | unchanged — it stays the coding or agent request it was. `research` 0.4 is listed as one part (`research.primary: false`) |
| anything else | unchanged, label for label and signal for signal |

Not an intent: the phrase inside quotes or code ("translate "do deep web research on Bitcoin""), in the
system prompt, in a tool description, in a tool result, or in an earlier user turn; "research" as a noun
about existing material ("summarise this research on …", "some research shows …"); searching a repository.
On a tool-result turn the request is still the user's last message, so the label follows a research
request through its tool loop. The record shows the kind of phrase found, never the prompt's text.
`detect: false` restores the 1.0.0 classification. The optional classifier (section C) may also answer
`research`; it only ever refines the label.

Known limits: English only; a follow-up without a research phrase ("go deeper on mining costs") is
classified on its own words, and stays with the research deployment only through session affinity.

### The evidence: counts from your own trials

For the `research` label routing uses one kind of evidence: how a deployment behaved in web-research
trials that **you** ran with your client and your search tool. ModelSaar does not run these trials, ships
no numbers for any model, and never derives the label's quality from a model's name, size or measured
quality at another task.

```bash
modelsaar research template ollama/qwen3:30b > qwen3.yaml   # prints the deployment's current fingerprint
# ... run your trials, fill the file in ...
modelsaar research import qwen3.yaml --dry-run              # validate and show the scores; writes nothing
modelsaar research import qwen3.yaml                        # store it for this deployment and fingerprint
modelsaar research check                                    # what routing uses, per deployment, and why not
modelsaar explain -m "do deep web research on Bitcoin" --tools     # what a request would do
modelsaar explain --file captured-request.json                     # ... or a full request body from your client
modelsaar research remove ollama/qwen3:30b                  # delete this deployment's imported research counts
```

The file (YAML or JSON; unknown keys, wrong types and impossible counts are refused with the field named):

```yaml
research_measurement: 1                    # file format version
deployment: ollama/qwen3:30b               # id as shown by `modelsaar discover`
fingerprint: 5f0c7a1e9b2d4c38              # from the template; import refuses if the deployment changed since
measured_at: 2026-12-05T10:30:00+08:00     # when the trials ran (ISO 8601 with a UTC offset); not in the future
protocol:                                  # optional labels kept with the numbers, never interpreted
  harness: "Hermes Agent 0.22, web toolset"
  search_tool: "web_search"
  dataset: "20 current-events prompts"
  checker: "each cited claim opened and compared by hand"
trials:                                    # one record per trial (preferred) ...
  - {id: btc-01, searched: true,  claims_checked: 6, claims_supported: 5}
  - {id: btc-02, searched: false, claims_checked: 0, claims_supported: 0}
# counts:                                  # ... or totals only (exactly one of `trials` / `counts`)
#   trials: 20
#   search_executed: 18
#   claims_checked: 120
#   claims_supported: 102
#   joint_successes: 15                    # optional: trials that searched AND passed your citation bar
```

| field | meaning — you decide each one by looking at the trial |
|---|---|
| `searched` / `search_executed` | the model executed a fresh web search in the trial and the tool returned results. An answer from memory, or a search that was announced but not executed, is `false` |
| `claims_checked` | claims in the answer that you compared with the source the answer cited for them |
| `claims_supported` | of those, the ones the cited source supports |
| `id` | optional label per trial; a repeated id is refused, so a trial cannot be counted twice by accident |
| `joint_successes` | totals only, optional: how many trials searched and met your own citation bar |

### Scoring

All scores are in 0..1 and are plain arithmetic on the counts of one import.

| score | formula |
|---|---|
| search execution | `search_executed / trials` |
| citation accuracy | `claims_supported / claims_checked`, pooled over all trials |
| **joint** — the number ranking uses | by the best data given, and labelled with the method: |
| … `per_trial` (from `trials`) | mean over trials of `claims_supported / claims_checked` for a trial that searched and has at least one checked claim; **0** for a trial that did not search, or searched with nothing checked |
| … `pass_count` (from `counts.joint_successes`) | `joint_successes / trials` |
| … `product_of_rates` (from `counts` alone) | `search execution × citation accuracy`; treats the two as independent across trials |

For a request that is research by the user's explicit words, a candidate's `quality` **is** this joint
score — no agent, coding or general prior is mixed in, whatever tools the client declared. Two deployments
with equal measurements have equal quality; latency, residency and memory overhead (section D) then decide.
For a mixed request, research is one label in the usual blend.

Both components are required, and each one moves the result: a deployment that rarely searches cannot
make up for it with well-cited answers from memory (under `per_trial` those trials score 0), and one that
always searches but misreports its sources is held to its citation accuracy. The ranking's uncertainty for
the label is `1/√trials` (capped at 0.5), the same convention as every measured task; candidates closer
than half of that are treated as tied and the cheaper one is preferred (section D).

Reported with each measurement: 95 % Wilson intervals for the two components; for the joint score a
Wilson interval at the mean for `per_trial` (conservative for scores bounded in 0..1 — five perfect trials
read 0.57..1.00, not 1.00..1.00) and for `pass_count`; none for `product_of_rates` (read the component
intervals). Claims within one answer are not independent, so the citation interval is optimistic.

### When a measurement is used

| status | meaning | ranked on |
|---|---|---|
| `usable` | imported counts for the current fingerprint, at least `min_trials` trials, both components measured, younger than `max_age_days` | the joint score (`measured:<trials>`) |
| `missing` | nothing imported for this deployment's current fingerprint | its labelled prior |
| `other_fingerprint` | counts exist, but for a model or serving configuration that has since changed; they are not loaded or shown | its labelled prior |
| `stale` | older than `max_age_days` | its labelled prior |
| `thin` | fewer than `min_trials` trials | its labelled prior |
| `incomplete` | no checked claims: search execution alone is not enough | its labelled prior |
| `invalid` | the stored row fails validation (edited by hand, undated) | its labelled prior |

"Labelled prior" is what any unmeasured task falls back to — `deployments[].quality_prior.research` if you
set one, else the general prior, else the size heuristic — with one difference: a measurement of some
*other* task is never borrowed for this label. An unmeasured deployment can therefore still outrank a
measured one whose measured score is poor; measure every deployment you want compared. Imported research
counts are likewise never used as evidence for any other label, so importing them changes nothing for
coding, chat or any other request.

A running gateway picks an import up at its next discovery refresh (`server.discovery_refresh_s`, 120 s by
default), or after a restart. Staleness needs no action: the age is evaluated on every request.

### Continuity

| situation | behaviour |
|---|---|
| tool-result turn (tool round trip) | stays on the deployment that issued the tool calls, whatever the evidence says (section E) |
| session pinned, and reasoning continuation state in the history | stays |
| session pinned to a deployment (default, `override_session_pin: false`) | stays, whatever the turn asks: a research turn in a conversation pinned to another deployment is answered there, and `research.session_pin` in the record says so. A **new** conversation is routed on the evidence and pinned to the deployment that answered |
| `override_session_pin: true`, session pinned, **new** user turn that is a research request, and another eligible deployment has a usable research measurement | the pin is a preference for this turn (the usual switching bonus), not a rule: the ranking decides, `affinity.status` is `pin_not_forced_for_research`, and the session is then pinned to the deployment that answered |
| `override_session_pin: true`, any other turn (coding, chat, a mixed request, no usable evidence elsewhere) | stays |

Hard filters (capability, context, privacy and locality, health, memory, admission) run before any of
this and are not affected by the label or the evidence.

### In the decision record

`requirements.research` — `{intent: web | plain, phrase, coding_request, primary}`.
`research` — `{intent, policy: {min_trials, max_age_days}, measured_candidates, unmeasured_candidates:
{id: status}, ranked_on, quality_from, session_pin?}`. Each candidate carries its own evidence:

```json
{"deployment": "ollama/scout:14b", "quality": 0.874, "evidence": "measured:20",
 "research": {"status": "usable", "used_for_ranking": true, "why": "20 trials, measured 1.0 days ago, bound to the current fingerprint",
  "trials": 20, "age_days": 1.0,
  "search_execution": {"rate": 0.95, "executed": 19, "trials": 20, "interval95": [0.764, 0.991]},
  "citation_accuracy": {"rate": 0.92, "supported": 92, "checked": 100, "interval95": [0.85, 0.959]},
  "joint": {"score": 0.874, "method": "product_of_rates"}}}
```

and `reasons` states it in a sentence ("research request (explicit in the current user message); … search
executed in 19/20 trials, 92/100 checked claims supported, joint 0.874 (product_of_rates), measured 1.0
days ago"). The example is from the fixture tests, with counts the test states; it says nothing about any
model.

### What this is evidence of

`tests/test_research_routing.py` asserts the gateway's behaviour: the reported prompt in a Hermes-shaped
request, the negative cases, that each component alone changes the route, freshness, fingerprint binding,
invalid files, continuity. It measures no model. Whether a given deployment searches and cites well is
established only by the trials you import, under the conditions you ran them.

## Continuity and failover

Pre-commit failover (one attempt, same candidate list) is refused when the request is bound to the
deployment that started the exchange: a tool-result turn whose tool-call ids were issued by that
deployment, a conversation carrying `reasoning_content`, or a session pinned by affinity. The
decision records `failover_allowed` and `failover_note`; the client gets the backend's error and
decides. A timeout — before the first byte, **while streaming**, on an embedding request or inside a
capability probe — converts the reservation into an uncertain hold (`admission.uncertain_hold_s`)
because the backend may still be generating; a probe run stops at the first uncertain timeout and
reports the probes it skipped. Every upstream call has a deadline: the tighter of
`server.request_timeout_s` and the backend's `timeout_s` (never "no timeout"). Circuit-breaker
success and session pinning are recorded only after a validated completion: a parsed
`choices[0].message`, or a stream that contained at least one completion chunk, no malformed data
frame, and a finish reason or `[DONE]`. SSE comments and keepalives are ignored, usage-only frames
are accepted; a data frame that is not a completion structure is not relayed, invalidates the
stream (`stream_invalid_after_commit`, circuit failure, no pin) and is reported in the `error`
frame. The upstream terminal marker is held back: the client receives exactly one `data: [DONE]`,
emitted by the gateway after validation, so an error frame always precedes it. An HTTP 200 that is
not a completion is `502 upstream_bad_response`.

## Token counts and served context per runtime

The context filter needs two numbers per deployment: how many tokens the request is, and how many the
runtime actually serves. Both carry their provenance in the decision (`requirements_note`) and in the
registry (`context_source`, shown by `modelsaar discover`, `doctor` and `/admin/status`).

| runtime | input-token count | served context |
|---|---|---|
| vLLM (detected: `/v1/models` reports `max_model_len`) | **exact**: `POST /tokenize` at the server root with the request's messages and tools — the runtime's own chat template (`tokenize:<backend> vllm chat template (exact)`) | `max_model_len` from `/v1/models` |
| llama.cpp `llama-server` (detected: `GET /props`) | **exact**: `POST /apply-template`, then `POST /tokenize` of the rendered prompt (`… llama.cpp apply-template (exact)`) | `/props` `default_generation_settings.n_ctx` when the server lists exactly one model; router-mode servers need `backends[].models[].context_length` |
| other OpenAI-compatible servers | text count from `/tokenize` if it exists, plus the template/overhead estimate (`tokenize:<backend>+template-estimate`); otherwise the conservative estimate | must be declared (`backends[].models[].context_length`); unknown stays a hard exclusion |
| Ollama | conservative estimate (Ollama documents no tokenizer endpoint), **raised per deployment** when the operator's `token_estimate` probe found the runtime counting more (below) | Modelfile `num_ctx` → operator override → `/api/ps` while the model is loaded (also picked up on the residency refresh) → `backends[].default_context_length` → assumed 4096. Whatever the configured source, a *smaller* value served by the runtime wins (below) |

Exact counts replace the text and template estimate entirely; only the per-image allowance
(`token_estimate.image_tokens`) is added, because none of these endpoints counts media. Counting stays
subject to the existing privacy rule: the request text goes only to deployments that already passed every
policy and capability filter, under one deadline.

*The next two paragraphs describe `main` after 0.2.0 (unreleased).*

**Calibrating the estimate on a runtime without a tokenizer.** `modelsaar probe <deployment> --which
token_estimate` (also part of the default probe set) sends five fixed synthetic prompts — prose, source
code, digits and punctuation, a non-Latin script, tool definitions — with one output token each and
compares the gateway's estimate with the `usage.prompt_tokens` the runtime reports. The largest ratio is
stored per deployment fingerprint. At or below 1 the estimate was conservative on every prompt and
nothing changes; above 1 the router multiplies that deployment's input estimates by the ratio (shown in
the decision as `… x1.43 (calibrated on this deployment's usage.prompt_tokens)`). The factor only raises,
is capped at 4, and applies only to estimates made with the parameters it was measured against
(`routing.token_estimate.*`). It is a check on five prompts, not a tokenizer: text unlike all five can
still be denser, which the 5 % margin and `chars_per_token: 3` are there to absorb.

**A configured context is a claim; the served context is evidence.** When `/api/ps` reports a context
*below* the configured one (Modelfile `num_ctx`, `default_context_length` or an override), routing uses
the smaller value — while the model is resident, and for the same checkpoint afterwards until it is
seen loaded again — because a request sized to the claim would be truncated by the runtime without an
error. The cap never raises anything; `doctor` reports the mismatch as a failure so the declaration gets
fixed. Whether `context_length` in `/api/ps` is per request or multiplied by `OLLAMA_NUM_PARALLEL` is not
stated in Ollama's documentation; on a server with `OLLAMA_NUM_PARALLEL > 1` compare it with your
configured value before relying on the observed figure.

Ollama does not report the server-wide default context (`OLLAMA_CONTEXT_LENGTH`, or its VRAM-dependent
default) for a model that is not loaded. Two operator options replace the 4096 assumption:

* `backends[].default_context_length: 32768` — a declaration of the runtime's own default (capped at each
  model's trained context). Use the value the runtime is actually configured with.
* `backends[].remember_served_context: true` (opt-in) — keep using the context last observed through
  `/api/ps` for the same deployment fingerprint after the model unloads. If the runtime's setting is lowered
  later, the remembered value overstates the context until the model is next seen loaded; `doctor` lists
  remembered values, and reports a **failure** whenever `/api/ps` shows a smaller context than the gateway
  is configured to assume (requests in between would be truncated by the runtime).

Evidence: `tests/test_tokenization_context.py` against fixture servers that emulate the documented endpoint
shapes (vLLM `/tokenize`, llama.cpp `/props`, `/apply-template`, `/tokenize`, Ollama `/api/ps`). A real vLLM
or llama.cpp server has **not** been run.

## Multiple chat choices

For an OpenAI-compatible backend that can generate several alternatives in one request, set
`backends[].max_chat_choices` to the largest batch you have verified (1–16, default 1). For example,
a two-slot llama.cpp server with this setting at 2 can serve `"n": 2` through
`POST /v1/chat/completions`. Each alternative has its own choice index. Streaming may interleave
indices. The response finishes after every alternative has a finish reason. A missing alternative
produces a gateway error. A backend whose configured limit is too low is excluded before dispatch.

The backend generates the alternatives in one native request. Configure its parallel capacity and
memory accordingly. Per-request ModelSaar admission still counts one HTTP request. Cascades are
skipped for these batches; session and tool-result affinity continue to use the selected deployment.
Ollama's adapter continues to exclude the multi-choice field.
