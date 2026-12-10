# ADR-002: Local-first routing with an opt-in cloud burst

Status: **accepted** (WO 4.1 passed independent review in attempt 1 of 3; approved by the orchestrator). Date:
2026-12-08. Branch: `feat/phase-4-cloud-burst`. Plan: [`PLAN.md`](../../PLAN.md) §5 Phase 4; work orders:
[`docs/work-orders/phase-4-cloud-burst.md`](../work-orders/phase-4-cloud-burst.md).

This record is a design. **Nothing in it is implemented.** No code, configuration key, decision field, error code
or test named below exists yet; each is to be built by the work order named next to it (WO 4.2–4.7) and is NOT RUN
until then. A real cloud provider is **NOT RUN** throughout Phase 4: every cloud path is exercised only against the
fixture backend (`modelsaar.testing.fakebackend`) on loopback, declared `locality: cloud` for the test. No
credential is used and no provider is contacted.

## Context

[ADR-001](ADR-001-build-vs-adapt.md) makes ModelSaar local-first: it routes by verified capability, context fit,
residency and measured performance, with no paid API and no mandatory cloud service. Today:

* `security.locality_mode` is `local_only` (the default) or `allow_remote`
  (`src/modelsaar/config.py`, `SecurityConfig`). Under `local_only` a deployment whose locality is not `local` is a
  hard exclusion in `filter_deployments` (`routing/eligibility.py`), and a `locality: remote` backend is not
  contacted at all ([privacy.md](../privacy.md), "Defaults" and "Outbound paths under `local_only`").
  `allowed_backend_hosts` confines backend contact to configured hosts.
* Every candidate passes the same hard filters (enabled, healthy, role, locality, alias tags and vision, each
  required capability, effective context, output limit, backend field support), then `admission.feasibility`
  (draining, circuit open, admission queue full, memory budget). A failed filter cannot be overridden by a score
  ([routing.md](../routing.md), section B).
* Time budgets exist: `aliases.<name>.budget` or a request's `modelsaar.budget` (`BudgetConfig`: `max_wait_ms`
  enforced exactly, `max_latency_ms` on the *estimated* time to answer with `on_miss: best_effort | reject`), and
  each pool or backend has a `queue_timeout_s` (`ResourcePool`, `AdmissionConfig`). Latency estimates carry their
  provenance (`routing/latency.py`, `Estimate.service_source`: `observed:<n>`, `observed-total:<n>`,
  `observed-hold:<n>`, `measured`, `measured-other-task`, `size-heuristic`, `unknown-default`).
* Continuity: a tool-result turn, a reasoning continuation and a pinned session get `failover_allowed=false`
  with `pin_reason` `tool_round_trip`, `continuation` or `session` (`routing/router.py`, the continuity block of
  `route_chat`); failover happens only before any response byte is committed (`server.py`, bounded by
  `routing.max_failover_attempts`).
* An unserviceable request gets `422 no_eligible_deployment` with `error.modelsaar.blockers` (per deployment),
  `remedies` and `requirements` (`server.py`, `_no_eligible_response`).

Operators with a small local machine asked for a way to use a cloud model **only** when no local model can serve
a request at all, without weakening any of the above. Roadmap item R4 ("give an agent session a budget",
[roadmap.md](../roadmap.md)) is a different, later feature: budgets reserved across the stages of an agent
session. This ADR's spend and request caps are gateway-wide hard limits on cloud use only; they do not
implement R4 and do not reserve anything across stages.

## Decision

### 1. A new, opt-in mode: `local_first_burst`

* `security.locality_mode` gains a third value, `local_first_burst` (WO 4.2). **`local_only` stays the default**;
  `allow_remote` keeps its meaning. Nothing changes for a configuration that does not set the new value
  (WO 4.2: a golden test compares `Config()` defaults with the Phase 3 tip; `config_hash` stays stable).
* A new backend locality value, `cloud`, marks a backend operated by a third-party provider. It is distinct from
  `remote` (a non-cloud machine such as a LAN GPU host, whose meaning does not change).
* Under `local_only` and `allow_remote`, a `cloud` backend is refused at load time (WO 4.2: "a cloud backend is
  configured under `local_only`"), so no cloud backend can exist outside burst mode.
* Under `local_first_burst`:
  * local deployments route exactly as today;
  * `remote` (non-cloud) deployments stay excluded by locality policy, as under `local_only`; they are class O
    below, so their presence in an alias prevents escalation;
  * `cloud` deployments are never ranked with local ones and are never chosen by ordinary routing. They are
    considered only through the escalation predicate in section 3.

### 2. Cloud deployments: explicit allow-list of providers and hosts

* A `burst:` section (WO 4.2) lists the allowed providers and, for each, the allowed hosts (exact host or
  `host:port`). A `cloud` backend whose host is not on the list is refused at load time with a blocker and a
  remedy. At dispatch the URL is confined to the allow-listed host, and a redirect to any other host is refused
  (WO 4.6).
* Only the existing OpenAI-compatible adapter is used (WO 4.6); no provider SDK is added.
* The credential is a **reference**: an environment-variable name or a file path, read at dispatch. An inline
  secret in the burst configuration or on a `cloud` backend is refused at load time (WO 4.2). The credential is
  redacted in every log line, error and decision record (WO 4.6).
* Burst mode without the caps of section 4 is refused at load time (WO 4.2).

### 3. The escalation predicate

The predicate below is the one stated in the work order, reproduced verbatim. Section 3.1 makes it stricter where
the code needs a precise rule; nothing in 3.1 loosens it.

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

#### 3.1 Refinements (each is stricter than, or a precise reading of, the predicate above)

1. **One class per candidate, by precedence.** A candidate can carry several exclusion reasons. It is classified
   by the most restrictive class among them: **O before H before B**. A candidate with any O reason is O, even if
   it also has an H reason. So "every candidate in L is H or B" requires that no candidate has any O reason.
2. **Classes come from structured codes, never from parsing messages.** WO 4.3 tags each exclusion at its source
   with a class. The current reasons map as follows; any reason not listed here, and any reason added later
   without an explicit class, is **O**.

   | exclusion today (`routing/eligibility.py`, `routing/admission.py`) | class |
   |---|---|
   | a required capability (`tools`, `tool_choice_required`, `parallel_tools`, `json_schema`, `json_object`, `streaming`, `vision`, `audio_in`, `video_in`, `continuation`) is `unsupported` or `unknown` | H |
   | alias `require_vision` and vision is not `supported` | H |
   | effective context below input plus reserved output (plus reasoning allowance where it applies) | H |
   | effective context length unknown | O (the context check cannot be performed) |
   | requested output above the deployment's `max_output_tokens` | O |
   | backend path cannot honour a request field | O |
   | `n` above `backends[].max_chat_choices` | O |
   | role mismatch | O |
   | alias `require_tags` not met | O |
   | remote image URL with remote media fetching off | O |
   | deployment disabled by configuration | O |
   | backend unhealthy | O |
   | circuit open | O |
   | deployment draining (being unloaded) | O |
   | admission queue full (`429`, refused without waiting) | O |
   | memory budget (memory admission) | O |
   | locality policy (a `remote`, non-cloud deployment) | O |
   | admission wait that reached the request's remaining budget | B |
   | measured estimate beyond the remaining budget (rule 3) | B |

3. **"Measured estimate" means every part of the estimate is measured.** A candidate is B by estimate only when
   its whole estimated time to answer (`expected_wait_ms` + `load_ms` + `service_ms`) rests on measurements:
   `service_source` is `observed:<n>`, `observed-total:<n>`, `observed-hold:<n>` or `measured`; the wait is derived
   from an observed hold time; and the model is resident or its load time was measured. An estimate with any part
   from `measured-other-task`, `size-heuristic`, `unknown-default` or a memory heuristic is unmeasured, so the
   candidate is **not** B (it is Q unless it has another blocker).
4. **Which budget applies.** The remaining budget is the applicable limit minus the time already spent since the
   request arrived (monotonic clock):
   * `max_wait_ms`, which is enforced exactly today, bounds the admission wait;
   * `max_latency_ms` counts only with `on_miss: reject`. With `on_miss: best_effort` today's behaviour serves the
     soonest local candidate, so a latency miss under `best_effort` never makes a candidate B;
   * `queue_timeout_s` of the candidate's pool or backend bounds the admission wait when no tighter limit
     applies;
   * a request with none of these has no budget to miss, so no candidate can be B.
5. **An admission wait counts as B only when it actually ran out at the remaining budget.** A queue timeout that
   ends earlier than the remaining budget, and an immediate `429` (queue full), are not B (the latter is O).
6. **Re-evaluation stays local and in order.** After a candidate becomes B, the remaining local candidates are
   re-evaluated against the (smaller) remaining budget, in the original ranking order, with the existing
   load-aware and budget rules. Cloud is considered only if that pass also leaves no Q, and only before any local
   dispatch.
7. **Request targets, L and `no_local_candidate`.** The predicate's definition of L is unchanged; this rule fixes
   which requests reach it and which deployments it reads.
   * **Direct target.** "The explicitly requested deployment" in the definition of L is a local deployment. A
     request whose `model` names a `cloud` deployment id directly is refused with `422 no_eligible_deployment`
     (blocker: cloud deployments are reachable only through escalation; remedy: request an alias), before the
     predicate runs; the fake cloud receives nothing. This is the only target-based refusal: a client can never
     pick a cloud deployment itself.
   * **Aliases.** A request for an alias always goes through the predicate, whatever its members' localities. The
     cloud candidates considered are only the `cloud` members of the requested alias; a cloud deployment that is
     not a member of the alias is never considered for it.
   * **Stricter reading of L.** Besides the local members that are registered now, L counts every non-cloud member
     that the alias configuration names but that is not currently available: a deployment id in
     `aliases.<name>.deployments` that is not registered, or a deployment the alias would draw from a configured
     local or `remote` backend whose discovery or health check failed. Each such member is class O
     (unavailable). So an L made only of unavailable or `remote` members is not empty, and gives no cloud.
   * **`no_local_candidate`.** L is empty, and the reason `no_local_candidate` applies, only when the requested
     alias names no local or `remote` deployment at all, registered or not: every member the alias configuration
     names is `cloud`. That alias is the only request shape with no local candidate, and it is allowed (case 9).
     Its cloud members still need every check of 3.2 step 4.
   * **Case 9 fixture shape (WO 4.3).** `security.locality_mode: local_first_burst`; one healthy local fake backend
     (for example `ollama/small:1b`) that is not a member of the alias; one fake cloud backend on loopback,
     declared `locality: cloud`, on the burst allow-list, with a price entry and caps of section 4 that leave
     headroom, whose model has every required capability `supported`; and an alias (for example `cloud-ok`)
     whose `deployments` list names only that cloud deployment. A request for `model: "cloud-ok"` escalates
     with reason `no_local_candidate`, an empty local classification, and fake-cloud count 1. Companion
     assertions in the same test: a request naming the cloud deployment id directly gets
     `422 no_eligible_deployment` with fake-cloud count 0, and the same alias with an unregistered local
     deployment id added to its `deployments` list classes that member O and gives no cloud, fake-cloud count 0.
8. **Before dispatch only.** Escalation is decided before any local request is sent. Once a local dispatch has
   started, only the existing pre-commit local failover applies; a request is never executed twice across local
   and cloud.
9. **Other paths do not escalate.** Escalation applies to generative chat routing (`route_chat`, and the Responses
   and Messages translations that use it). Embeddings, decisions, guardrails, OCR, voting, the classifier,
   tokenizer counts, probes, judges and the evaluation harness never use a `cloud` deployment.

#### 3.2 Flow

1. Rank local candidates exactly as today.
2. If the request is a tool follow-up, a reasoning continuation or a pinned session: no escalation, whatever the
   local state (`failover_allowed=false`; it fails as today).
3. Classify every candidate in L as H, B, O or Q (3.1). If any is Q, serve locally as today. If any is O, no
   cloud: the same result as today.
4. If L is non-empty and every candidate is H or B, or L is empty (`no_local_candidate`, refinement 7), consider
   the `cloud` members of the requested alias. A cloud candidate qualifies only with every required capability
   `supported` (`unknown` never qualifies), its provider and host on the allow-list, a price entry, cap headroom
   for its reserved cost (section 4), and redaction available when it is required (section 5).
5. The best qualifying cloud candidate, by the same ranking rules, is dispatched once (no cloud-to-cloud failover
   in Phase 4). If none qualifies: `422 no_eligible_deployment` naming every local blocker (H or B, with its
   numbers) and every cloud blocker, with remedies.

#### 3.3 Acceptance cases for WO 4.3

Each case below, reproduced verbatim from the work order, is a WO 4.3 fixture test that asserts the fake cloud's
received-request count and the per-candidate H/B/O/Q classification in the decision record, and together the
cases cover every row of the case table in section 3:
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

### 4. Spend and request caps (WO 4.4)

* **Price table.** The operator declares, per cloud deployment, a price per million input tokens and per million
  output tokens in one operator-chosen currency unit (no conversion). A cloud deployment without a price entry
  does not qualify (blocker `burst_price_missing`).
* **Caps.** `daily_spend_cap`, `monthly_spend_cap` and `daily_request_cap`, all required in burst mode (load-time
  refusal otherwise). They are hard limits over all callers, per UTC calendar day and UTC calendar month.
* **Reserve, then reconcile.** Before dispatch the gateway reserves the maximum estimated cost: the input
  estimate plus the request's maximum output tokens (the deployment's limit when the request sets none), at the
  declared prices, and one request. Reservation is atomic, so concurrent reservations cannot exceed a cap. After
  the answer, the reservation is replaced by the cost of the reported `usage`; when usage is missing, the
  reservation stands.
* **Ledger.** The ledger is a table in the existing SQLite store, keyed by UTC day and month, so a restart keeps
  the counters.
* **Exhaustion.** A cloud candidate whose reservation would exceed a cap is excluded with a cap blocker. If
  nothing else qualifies, the answer is a 422 (section 7).

### 5. PII redaction before cloud dispatch (WO 4.5)

* `pii_redaction: off | builtin | engine`, default `off`; `require_redaction: true | false`, default `false`.
* It applies **only** to text sent to a cloud deployment, after escalation is decided and before dispatch. Local
  requests are never redacted.
* `builtin` is standard-library only and covers a small, documented set: email addresses, phone numbers,
  payment-card numbers validated with Luhn, and IBANs. It makes no claim of complete coverage.
* `engine` is a pluggable interface behind a new optional extra, `pii`. Core never imports it.
* Only counts per entity type are recorded, never matched text.
* Images, tools and schemas are never dropped by redaction. Tool definitions and JSON schemas pass unchanged. A
  part that cannot be redacted (an image, audio) with `require_redaction: true` makes the cloud candidate fail,
  ending in a 422 (section 7). With `require_redaction: false`, such a part is sent as it is, and the decision
  record says so.
* **Fail-closed option.** With `require_redaction: true`, a missing engine (`engine` without the extra) or a
  redaction error is a 422; the request is never sent unredacted.

### 6. Provenance (WO 4.3, 4.4, 4.5, 4.7)

Every decision record in burst mode carries, with no prompt or completion text:

* `escalated_to_cloud`: `true` or `false` (also as response header `X-ModelSaar-Escalated-To-Cloud`, WO 4.6);
* `escalation_reason`: when escalated, `all_local_hard_ineligible`, `all_local_over_budget`,
  `local_hard_and_over_budget` or `no_local_candidate`; when not, why cloud was not considered (`local_qualified`,
  `local_otherwise_excluded`, `pinned_continuity`, `dispatched_locally`, `mode_local_only`);
* `local_classification`: for each candidate in L, its class and either its blockers (H, O) or its budget
  numbers (B: the applicable limit, the time spent, the remaining budget, the measured estimate or the wait that
  reached it);
* `cloud`: for each cloud candidate, its provider, host, price entry and blockers; for the chosen one, the
  reserved cost, the reconciled cost when usage arrived, and cap use against each limit;
* `redaction`: the mode and the counts per entity type.

"Escalation" here is unrelated to the existing alias cascades (`aliases.<name>.cascade.escalate_on`), which stay
local and unchanged.

### 7. Error shapes

All use the existing `error_body` envelope and `X-ModelSaar-Request-Id`. Nothing is dispatched before them.

* **No qualifying candidate, local or cloud:** `422`, `error.code: "no_eligible_deployment"`;
  `error.modelsaar.blockers` lists every local candidate with its class (H with its blockers, B with its budget
  numbers) and every cloud candidate with its blockers; `remedies` and `requirements` as today.
* **Cap exhausted:** `422`, `error.code: "burst_cap_exhausted"`; `error.modelsaar.cap` gives the cap name
  (`daily_spend_cap`, `monthly_spend_cap` or `daily_request_cap`), the limit, the amount used and reserved, and
  `resets_at` (the next UTC day or month boundary, ISO 8601); plus the local blockers; remedy: wait for the reset
  or raise the cap in the configuration.
* **Redaction required but unavailable:** `422`, `error.code: "redaction_unavailable"`; `error.modelsaar.redaction`
  gives the mode and the cause (engine not installed, engine error, or a part type that cannot be redacted), plus
  the local blockers; remedy: install the `pii` extra, use `builtin`, remove the part, or set
  `require_redaction: false`.

A request that today ends with `503` (admission rejected, wait or latency budget) still ends that way when cloud
is not considered.

### 8. How each invariant is preserved

1. **No prompt or completion text in logs, decisions and exports.** The new decision fields are classes, codes,
   ids, hosts, numbers and counts. Redaction records counts per entity type only. The credential is a reference
   and is redacted everywhere. WO 4.3, 4.5, 4.6 and 4.7 each add a canary test.
2. **Tri-state capabilities; `unknown` never qualifies; 422 with blockers and remedies; nothing silently
   dropped.** H includes `unknown`. Cloud candidates need `supported` for every required capability. Every
   refusal is a 422 naming local and cloud blockers with remedies. Redaction never drops images, tools or schemas:
   when it cannot redact a part and redaction is required, the request is refused.
3. **Tool follow-ups pinned with `failover_allowed=false`.** Tool follow-ups, continuations and pinned sessions
   never escalate, whatever the local state, and fail as today. A dispatched local request never escalates.
4. **Lean core.** No dependency is added to core. The cloud path uses the existing adapter and `httpx`; caps use
   the existing SQLite store; `builtin` redaction is standard library; heavier engines are the optional `pii`
   extra, never imported by core (WO 4.5 tests `sys.modules` and `[project].dependencies`).
5. **Evidence or NOT RUN.** Every cloud claim rests on fixture tests against the loopback fake backend; a real
   provider is NOT RUN, and the docs and site say so (WO 4.8).
6. **Never weaken tests.** Phase 4 adds tests. Existing locality tests (`tests/test_locality_paths.py`,
   `test_local_only_blocks_cloud_even_when_explicit` and others) keep passing unchanged, because `local_only`
   stays the default and keeps its meaning.
7. **One branch, local commits after validation.** All Phase 4 work is on `feat/phase-4-cloud-burst`, one commit
   per work order after independent validation, no remote writes.

## Consequences

* An operator who never sets `local_first_burst` sees no change in behaviour, configuration or decision records.
* In burst mode a request reaches a cloud provider only when every local option is ruled out by a capability or
  context limit, or by a measured budget miss, or when the requested alias names no local or `remote` member.
  Health, memory, disable, queue-full and non-cloud locality exclusions never send a request to the cloud.
* Cloud spend is bounded by hard daily and monthly caps, with a restart-safe ledger.
* Prompts that do reach a cloud provider leave the machine. Redaction reduces, but does not remove, what is sent;
  the docs must say this plainly (WO 4.8).

## Rejected alternatives

* **Treat health, memory or disable exclusions (O) as escalation triggers.** Rejected: an outage or an operator
  action would silently move private traffic to a provider. Changing this needs a later, orchestrator-approved
  ADR change.
* **Count an unknown or unmeasured latency estimate as a budget miss.** Rejected: guesses would send traffic to
  the cloud.
* **Fail over to cloud after a local dispatch fails.** Rejected: the request could run twice, and tool or
  continuation state would be handed to another model.
* **Let clients request cloud deployments directly.** Rejected for Phase 4: a request naming a `cloud` deployment
  id is refused (refinement 7). An alias whose members are all `cloud` stays allowed, through the predicate, as
  the `no_local_candidate` case.
* **A provider SDK or a proxy such as LiteLLM.** Rejected: it adds dependencies to core and a second routing layer
  (ADR-001).

## Approval record

* Refinements 1, 2 (the classification of "context length unknown", output-limit, field-support, `n`, role, tags,
  remote-image, draining and queue-full exclusions as O), 3, 4 (`best_effort` latency misses are never B), 7 (the
  direct cloud-target refusal, and unavailable non-cloud alias members counted in L as O) and 9 are stricter than
  the work order's text; each can only reduce escalation. The orchestrator approved all of them, as written, when
  accepting this record in WO 4.1 (attempt 1 of 3). Relaxing any of them needs a later, orchestrator-approved ADR
  change.
* The error codes `burst_cap_exhausted`, `redaction_unavailable` and `burst_price_missing`, the header name and
  the `escalation_reason` values remain proposed implementation details for WO 4.3–4.6, settled by those work
  orders.
