# Changelog

## 1.3.0

Additions only; a 1.2 configuration runs unchanged and every new behaviour is off or opt-in unless stated.
[Release notes](docs/releases/v1.3.0.md). Fixture tests cover every item (1,890 passed, 33 skipped, 0 failed on
the release-preparation commit `f24a004`; 1,902 passed, 33 skipped, 0 failed on the final pull-request head after
portability and reproducibility fixes).

Live check of the release candidate (owner-reported): Before release, the Phase 1–5 candidate at commit `1121d39` (its version string still read 1.2.0) ran side by side with production on a GX10 with Ollama. Owner-reported results, with no raw record in this repository: text chat, streaming, the Responses and Anthropic Messages APIs, a tool round trip and embeddings worked, and arithmetic questions through Open WebUI and Odysseus were answered correctly. Not passed or not shown: Hermes did not complete provider selection; a web-research request from Odysseus timed out; video frame sampling returned no answer; the audio input was a generated tone, which does not test transcription; low output-token budgets left Responses answers incomplete or empty; a strict JSON-schema request was refused as unsupported. This was not a run of the exact `v1.3.0` tag or of the release-preparation commit `f24a004`, and live results for the other 1.3.0 features (audit export of real history, the tray, cloud burst, `keep_alive_s`, the cold-load penalty and the new client setups) are not recorded: NOT RUN.

* **Audit export.** `modelsaar audit export --from DATE --to DATE` writes a date range of decision records as
  JSON or CSV through a fixed allow-list projection (never prompt, completion, tool or reasoning content), with
  a SHA-256 hash chain and a manifest; `modelsaar audit verify` detects edited, deleted, inserted, reordered or
  truncated records. Also `GET /admin/audit/export` (admin key). [docs](docs/audit-export.md)
* **Optional tray companion** (`pip install 'modelsaar[tray]'`, command `modelsaar-tray`): gateway health from
  `/admin/status` on loopback, a "why this model answered" feed built from sanitised decision metadata
  (`GET /admin/decisions/feed`), and client app setup with a masked preview, explicit confirmation, a backup
  and undo. The core never imports the tray dependencies. Running it on a real desktop: NOT RUN. [docs](docs/tray.md)
* **Opt-in local-first cloud burst** (`security.locality_mode: local_first_burst`). `local_only` stays the
  default. An allow-listed cloud deployment is considered only when every local candidate is ineligible or
  cannot meet the request's remaining budget; tool follow-ups, continuations and pinned sessions never
  escalate. Hard daily and monthly spend caps and a daily request cap (exhaustion returns `422
  burst_cap_exhausted` with blockers and remedies), optional pre-dispatch PII redaction (`builtin`, or the
  `pii` extra), and `escalated_to_cloud` in decision records. Fixture-only: a real cloud provider and the
  Presidio engine are NOT RUN. [ADR-002](docs/decisions/ADR-002-local-first-burst.md) · [privacy](docs/privacy.md)
* **Model residency.** Per-backend Ollama `keep_alive_s` on managed backends (sent through the native API after
  an answer; a client's own `keep_alive` is still refused), a tunable `routing.cold_load_penalty` recorded per
  candidate, and residency and memory in explanations. Real Ollama runs: NOT RUN. [routing](docs/routing.md) ·
  [Ollama](docs/clients/ollama.md)
* **Client setup.** `modelsaar client-config` gains `claude-code` (Anthropic Messages), `cursor` and `cline`,
  and an updated OpenCode target; each has protocol tests. Real client sessions: NOT RUN.
* **`modelsaar serve --trust-loopback`**: keyless requests from exactly `127.0.0.1` for one run, refused unless
  the gateway binds `127.0.0.1`, `allow_lan` is false and no container is detected; admin endpoints still need
  the admin key. [installation](docs/installation.md)
* **Evaluation suite 2**: 360 synthetic tasks in six strata with calibration and test splits, seeded bootstrap
  intervals, latency percentiles, a paired comparison against the strongest single model, and reproducible
  Markdown and HTML reports (`modelsaar eval --suite suite2`). Simulated runs save fixture latencies as
  routing evidence, so the same seed gives the same routes on any machine. Simulated runs only; live runs NOT RUN.
  [docs](docs/evaluation-suite2.md)
* Every outbound path honours `local_only`; explanations name blockers, remedies, pin reasons and locality
  exclusions; the site's claims are checked against an evidence registry at build time.
* Rolling back to 1.2.0: remove the new configuration keys first (`burst`, `backends[].keep_alive_s`, `deployments[].keep_alive_s`, `routing.cold_load_penalty`, `security.trust_loopback`), because 1.2.0 refuses unknown keys. The state
  database gains a `burst_ledger` table when 1.3.0 opens it. A rollback has not been tested (NOT RUN).

## 1.2.0

* Clients that can upload an MP4 can select a configured `auto-video-as-stills` alias to sample it
  with a vision model. A new `video_in` probe checks whether a deployment can identify three
  successive colours in a native video request. [Video setup and usage](docs/pipelines.md#video-input-for-chat).

## 1.1.0

Two additions, both backward compatible; a 1.0 configuration runs unchanged. An admin console shows
what the gateway is doing and why each request went where it went, and research requests are recognised
and ranked on evidence you import. [Release notes](docs/releases/v1.1.0.md) ·
[upgrading from 1.0 and rolling back](docs/stable-contract.md#2-upgrading).

* **Admin console at `/admin/ui`** with three views ([docs](docs/admin-console.md)). *Dashboard*: health
  with its reasons, the running version and — only when the installation proves it — the commit, request,
  error and latency summaries with their window and coverage, and each deployment's context, residency
  and queue. *Requests & Logs*: recent requests with filters and lookup by request id, and for each one an
  explanation in sentences of why that deployment answered, what the alternatives were and why others
  were not eligible, with every figure labelled as measured, learned, borrowed, a prior, a heuristic or
  an operational estimate; research trial counts and structured tool calls are stated only where they
  exist. A dry run explains a request without sending anything anywhere. *Settings*: the effective
  configuration without secrets, and an allowlist of ten routing settings plus alias profiles that can be
  previewed (optionally against a sample request, routed under the running and the proposed settings),
  applied on explicit confirmation and undone. A change applies to new requests at once; it is written to
  `config.yaml` atomically with a backup beside it (**comments in the file are not preserved**; they stay
  in the backup), and refused if the configuration changed since the preview or the file was edited by
  hand. Authentication is the admin key in a header, kept in the browser tab only; there is no cookie.
  The previous status page is at `/admin/ui/classic`. The console and `/admin/console/*` are not part of
  the stable contract.
* Decision records gain `response` for dispatched requests: how the answer ended, how many structured
  tool calls it carried and their function names (never arguments or content).

* **Fixed: an explicit research request from an agent client was routed as coding work.** Reported from
  production: "do deep web research on Bitcoin", sent by Hermes with its tool list, system prompt and
  earlier coding turns, was classified `coding` and answered by the deployment that ranks first for code.
  **Behaviour change:** explicit research or sourcing intent in the *current user message* ("do deep web
  research on …", "search the web for …", "… with sources", "please research …") now gives the request the
  new task label `research`, which outranks what the tool list, the system prompt and earlier turns
  suggest, and whose quality is judged on research evidence alone (no agent or coding prior is blended
  in). A message that is also a coding request stays one (research is listed as a part); a research
  sentence that is only quoted — in quotation marks, code or a block quote — is not an intent; every other
  request is classified exactly as before. `routing.research.detect: false` restores the 1.0.0
  classification. ([routing](docs/routing.md#research-requests-routingresearch))
* **Research requests are ranked on measured search execution and citation accuracy — yours.** New
  `modelsaar research template | import | check | remove`: import counts from your own web-research trials
  of a deployment (trials, trials in which a fresh search was executed, claims checked against their cited
  source, claims supported; preferably one record per trial). The counts are bound to the deployment's
  fingerprint and stored in the existing measurements table. The joint score used for ranking is the mean
  per-trial `supported/checked` of trials that searched (0 for the others), or the operator's pass count,
  or — from totals only — the product of the two rates, labelled as such. A measurement is used only while
  it is for the current fingerprint, from at least `min_trials` (5) trials, with both components, and
  younger than `max_age_days` (30); otherwise the deployment is ranked on its labelled prior and the
  decision record says which of `missing`, `other_fingerprint`, `stale`, `thin`, `incomplete`, `invalid`
  applies. No numbers ship for any model, no model name is special-cased, and research counts are never
  used as evidence for another task (nor another task's measurement for research).
* Decision records gain `requirements.research`, `research` and per-candidate `research` (components with
  counts, 95 % intervals, age, status). `modelsaar measurements` shows the `research` column.
* Opt-in `routing.research.override_session_pin` (default off): a new research turn in a session pinned to
  another deployment may follow a usable research measurement. Tool round trips, continuations and — by
  default — pinned sessions stay where they are.

## 1.0.0

See the [stable release and compatibility contract](docs/releases/v1.0.0.md) for native platform coverage, agent-client verification, routing changes and rollback.

Routing for slow and saturated deployments, native Linux, macOS and Windows checks, and the documents an
operator needs to depend on a release. Upgrading needs no configuration change:
[what changes and how to roll back](docs/stable-contract.md#2-upgrading-from-03x).

* **Observed latency and expected wait (`routing.load`, default `observe`).** The gateway measures what
  each deployment actually takes on the requests it dispatches — time to the complete answer, time to the
  first byte of a stream, how long a request holds its slot — and estimates the admission wait from its own
  slot accounting. Every decision record shows the estimate per candidate and where each number comes
  from. `observe` changes no routing. Each kind of measurement has its own sample count and age; a
  different model behind the same id starts again; nothing is persisted. Backend-neutral: no
  runtime-specific interface is used. ([routing](docs/routing.md#slow-and-saturated-deployments-routingload-time-budgets))
* **Load-aware selection (`routing.load.mode: prefer`, opt-in).** Among candidates within
  `max_quality_drop` of the ranking's first choice, a request goes to the one estimated to answer soonest
  when that is at least `min_gain_ms` sooner, and may spill over to one with a free slot when admission
  refuses it. Hard filters are untouched, and a request bound to a deployment — tool round trip,
  continuation, pinned session, explicit deployment, cascade, cluster job — is never moved.
* **Time budgets (`aliases.<name>.budget`, request `"modelsaar": {"budget": …}`).** `max_wait_ms` is an
  exact bound on admission waiting: when it runs out the request spills (`prefer`) or gets
  `503 wait_budget_exceeded`, with nothing dispatched. `max_latency_ms` is a target on the estimate, with
  `on_miss: best_effort` or `reject` (`503 latency_budget_unmeetable` before dispatch). A request can
  tighten its alias's budget, never loosen it. Cluster jobs take no budget: a request budget on
  `POST /v1/cluster/jobs` is `400 budget_not_supported`; an alias budget is recorded as not applied.
* **Behaviour change (small):** `429` / `503 admission_rejected` on the chat path keep their status and
  code; `Retry-After` is now the estimated wait (1–60 s, was a fixed 2) and the body adds
  `estimated_wait_ms`, `queue` and `tried`.
* **Native Windows, macOS and Linux in CI.** `os-wheel` installs the built wheel and drives it end to end
  on each system and on Python 3.10 and 3.13 — init, discover, serve, refused and authenticated requests,
  a stream, clean stop, and an upgrade in place from 0.3.0 that must keep the configuration and keys
  (`scripts/wheel_e2e.py`). `os-unit` runs the full non-live suite on macOS and Windows.
  ([platforms](docs/platforms.md))
* **Fixed, found by those jobs:**
  * On Windows, whose clock ticks every 16 ms, a timer for a deadline can fire one tick before the clock
    reads that deadline. A deadline or wait budget that ended during the admission wait was then reported
    as an ordinary queue timeout, and after an ensemble candidate was cut at the deadline the next one was
    still dispatched and cut at once, leaving a second uncertain slot hold. Admission now says itself
    which bound ended the wait, and the last tick before a deadline counts as the deadline
    (`modelsaar/clock.py`). The tests reproduce the Windows clock on every system.
  * Offline `modelsaar probe` and live `modelsaar eval` refused to run on Windows because a closed port
    only times out there within two seconds. **Behaviour change:** the configured port now counts as free
    only when the system lets ModelSaar bind it exclusively. While another socket holds it, a connection
    that times out *or is refused* is not proof (Windows and macOS refuse connections to a listener whose
    accept queue is full, which 0.3.x read as "no gateway"): the command stops and says so;
    `--allow-concurrent` overrides.
  * With `server.host: 0.0.0.0` the CLI used the bind address as a destination, which Windows refuses. It
    now talks to its gateway over loopback on every system.
  * Printing text the console code page cannot show ended a command with `UnicodeEncodeError`.
  * A CRLF checkout changed the two checksum-pinned evaluator files (`.gitattributes`).
  * `doctor` on Windows advised `chmod 600` for key files; it now reports where they are and warns when
    they are outside the user profile.
* **Documents:** [stable contract, upgrading and evidence](docs/stable-contract.md);
  [Linux, macOS and Windows](docs/platforms.md); a comparison of the original design with the code in the
  [acceptance matrix](docs/roadmap-matrix.md) (§ 4).

## 0.3.0 — 2026-12-05

This release delivers the expanded roadmap in [issue #32](https://github.com/gopalasubramanium/modelsaar/issues/32). The [release notes](docs/releases/v0.3.0.md) explain the upgrade and the [acceptance matrix](docs/roadmap-matrix.md) identifies the hardware and scope of each verification.

* The authenticated cluster jobs API accepts a caller-scoped idempotency key, records job ownership in SQLite and moves work between verified replicas only while submission can be ruled out.
* `modelsaar lifecycle place` loads verified model weights on a configured worker with available capacity and can hold them under a residency lease.
* OCR accepts `pipelines.ocr.layout.engine: onnx` with an operator-supplied DocStructBench model,
  an absolute file path and a SHA-256 pin. Install `modelsaar[layout-onnx]` to enable the CPU detector.
* **Pool memory budgets use resident evidence** (`resource_pools[].memory_evidence`, default `observed`;
  `estimate` restores 0.2.0). A resident model is counted at what Ollama `/api/ps` reports — `size` for
  `unified` pools, `size_vram` for `gpu` pools, `size − size_vram` for `cpu` pools — which includes the
  context allocation the weights-file estimate missed. A model that is not resident is counted at the larger
  of its estimate and its last observation (kept per fingerprint in the state DB) and is never loaded to be
  measured; a failed `/api/ps` keeps the previous figures; one physical model is counted once across
  backend entries; resident models outside the registry are counted. **Behaviour change:** a pool that
  admitted a dispatch on weights-only estimates may now refuse it when the runtime reports a larger
  footprint; `pool kind` now has meaning for the budget. `doctor`, `/admin/status` and decision notes show
  the source of every figure. `scripts/ps_memory_check.py` is a read-only live check.
* **Ollama request fields follow positive evidence** (`OLLAMA_FIELD_POLICY`): `logprobs` / `top_logprobs`
  are forwarded to Ollama ≥ 0.40.16, where the owner measured them, and refused on older, pre-release or
  unreadable versions; `max_completion_tokens` is sent as the documented `max_tokens`; undocumented
  non-semantic fields (`prediction`, `parallel_tool_calls`) are not forwarded and noted; `modalities`
  beyond text, output `audio` and `web_search_options` are refused instead of passed through; neutral
  values (`n: 1`, `logprobs: false`, …) are no longer a reason to refuse.
* **Served context:** a value the runtime serves below a configured one (Modelfile, declared default,
  override) caps routing while the model is resident and, for the same checkpoint, afterwards. **Behaviour
  change:** such a deployment used to be routed by the configured value (and `doctor` failed); it is now
  routed by the served value (and `doctor` still fails until the declaration is fixed).
* **Token estimates:** probe `token_estimate` (in the default probe set) compares the estimate with the
  runtime's `usage.prompt_tokens` on five synthetic prompts and raises that deployment's estimates when
  the runtime counted more; never lowers them.
* **Operator workflows:** `modelsaar sandbox check` (is model-written code really isolated here? benign
  allow/deny checks; no backend → skip with the operator's own command; nothing is installed or pulled) and
  `modelsaar measurements` (which quality evidence routing has per deployment and task, with sample counts).
* **Image and audio embeddings through Ollama** (expanded roadmap E1; `docs/pipelines.md`): a multimodal
  `/v1/embeddings` request to an Ollama deployment is sent as one native `POST /api/embed` with input maps
  (`{"image": …}`, `{"audio": …}`) — at Ollama ≥ 0.40.16 only, the version whose request type lists them and
  on which the owner measured it; older, pre-release or unreadable versions are refused before anything is
  sent (`501`). The alias contract's modalities, the deployment's capability, identity, vector width and
  norm are enforced as for text. Video through Ollama stays refused. Not yet run live through the gateway.
* **Opt-in automatic eviction** (expanded roadmap E2; `docs/lifecycle.md`): `backends[].lifecycle.auto_evict`
  (default off, requires `managed`). A request or admin load that does not fit the pool's memory budget may
  unload idle models — least recently used first, at most `max_evictions_per_request`, never a busy, leased
  or foreign model, never a model of a backend that did not opt in, and nothing at all if that cannot free
  enough — through the ordinary guarded unload. Rules apply to the physical model (endpoint + name) across
  every backend entry that names it: one alias in use, queued for, leased, mid-operation or not opted in
  protects it, and all aliases drain together. Memory counts as free only on confirmed absence — a
  successful residency listing taken after the unload call; a failed, missing, stale or still-listing
  observation keeps the model counted (`unconfirmed`). The same confirmation now applies to an explicit
  `unload`, which reports `absence_confirmed`. The decision record lists `evictions`.
* **Conversations API** (expanded roadmap E4; `docs/protocols.md`): `protocols.conversations.enabled`
  (default off; needs the response store). `POST /v1/conversations`, retrieve / update / delete, items with
  cursor pagination, and `conversation` on `POST /v1/responses`. Caller-scoped (`404` for another key),
  bounded (items, UTF-8 bytes of the stored item, conversations per key, TTL), one writer at a time
  (`409 conversation_locked` for a second response, an append or a delete during a turn), history replayed in
  order and unmodified. A turn is committed in one transaction and only by the request that still owns it;
  a turn overtaken after `turn_timeout_s` without a sign of life is not stored and says so
  (`409 conversation_turn_lost`, or a terminal `response.failed` on a stream). Content at rest. Output items keep the
  ids the response carried; an answer that cannot be replayed (a refusal part) is not stored
  (`422 conversation_output_not_replayable`) instead of breaking every later turn.
* **Free-text ensembles** (expanded roadmap E5; `docs/pipelines.md`): `POST /v1/ensemble`, off by default
  (`pipelines.free_text_ensemble.enabled`). Candidates from distinct deployments of a chat alias, then an
  explicit `select` (schema-constrained ballots by judges that are not candidates unless allowed; the
  winner's text verbatim; a tie is undecided) or `synthesize` (one named or best-ranked deployment). Bounded
  candidates, judges, tokens, request size and a deadline; every candidate, ballot and failure is returned;
  a missed quorum is `424` with the partial record. Text is never averaged. Every stage is ranked on the
  caller's alias, so the alias's restrictions and the locality policy bind candidates, judges and an
  explicit synthesiser alike (`422 synthesizer_not_eligible` otherwise); the `profile` hint is honoured,
  session hints are refused (`400 unsupported_routing_hint`). The deadline is wall clock: routing,
  admission waits and each upstream call run against what is left; a call cut in flight keeps an
  uncertain slot hold, and an eviction already started is never cancelled half-way.
* **Hosted tools on the Responses API** (expanded roadmap E6; `docs/hosted-tools.md`): `hosted_tools`, off
  by default. The gateway runs a catalogue the operator declares and loops to a final answer: `file_search`
  over text the administrator registered (embedded through an `embeddings[]` alias), `modelsaar_http` —
  a fixed method and URL template on an allow-listed host with validated scalar arguments, never following
  a redirect — and `mcp` tools of servers on loopback addresses (Streamable HTTP, MCP 2025-06-18) from an
  explicit allowlist. Per-key allowlists by the key's full SHA-256 (an unknown tool and a tool the key may
  not use are refused identically); MCP sessions kept per key and server; limits on model turns, calls
  and result bytes, and one absolute wall clock per response that also cuts a model turn in flight
  (uncertain slot hold), all ending in an explicit `incomplete`; a failed tool is reported to the model and in its item; every call audited (metadata;
  content only with `security.log_prompts`); credentials from the environment only. Caller-executed
  `function` tools work in the same request; hosted items replay in `input`, stored responses and
  conversations. `modelsaar tools` (status, callers, documents, calls). Not offered: code interpreter,
  shell, computer use, image generation, open web search.
* **Opt-in model downloads** (expanded roadmap E3; `docs/lifecycle.md`): `lifecycle.allow_pull` with a
  `pull_allowlist`, off by default. `modelsaar lifecycle pull <backend> <model:tag>` (admin) asks the
  backend's runtime to download an exact allow-listed name; the gateway never fetches model data and never
  sends `insecure`; an inference request never starts a download. A pinned digest is enforced at
  discovery — a pinned name is routable only at its pin, otherwise withheld. A failed transfer stays out of routing pending administrator verification. Store budget checked before any transfer; oversize, stall and
  overall timeouts; one pull per backend; cancellable; job record survives a restart.
* **Built-in page segmentation for the OCR layout stage** (expanded roadmap E7, step 1;
  `docs/pipelines.md`): `pipelines.ocr.layout.engine: builtin` finds text blocks and their reading order
  on clean, upright pages with a classical recursive X-Y cut — no layout service, no model, no network
  call. Every block is labelled `text` (regions are not classified) and the result says
  `engine: builtin-xycut`. The decoded-page, box, region and crop bounds of the service path apply.
  The default stays `service`; one engine is never substituted for the other.
* **Docs:** README "Limitations" rewritten by kind (code, runtime, evidence, by design);
  `docs/roadmap-expanded.md` puts the formerly out-of-scope features on the roadmap with testable outcomes
  and a dependency order; `docs/roadmap-matrix.md` records the owner's live checks of 2026-12-05 per feature.

## 0.2.0 — 2026-12-05

First stable version tag (`v0.2.0`), following the GitHub-only candidates `v0.1.0-rc.1` and `v0.1.0-rc.2`; the
package stays classified alpha. Everything new is additive or opt-in; existing defaults and the configuration
version (1) are unchanged, so a 0.1 configuration loads as it is. Release mechanics added for this version:
the release workflow now tests with the same isolation backend as CI, installs both built artifacts fresh
(`scripts/artifact-check.sh`, also CI job `package`) and publishes a multi-architecture image (linux/amd64 +
linux/arm64, built natively). Evidence for every item is fixture-level (scripted fixture backends over
real HTTP) unless stated; nothing in this entry has been run on real models. Per-item evidence and the
reconciliation with the original first-release acceptance: `docs/roadmap-matrix.md`.

* **Protocols** (`docs/protocols.md`): `POST /v1/responses` (stateless subset) and `POST /v1/messages`
  (Anthropic Messages) as fail-closed translations onto the chat path — same routing, admission, failover
  and commitment rules; streaming re-encoded as `response.*` / `message_*` events; post-commit failures end
  as `response.failed` / an `error` event. Stateful and hosted features are refused with typed `400`s before
  dispatch. Also checked with the official `openai` and `anthropic` Python SDKs against the installed
  `modelsaar serve` (simulated models; `scripts/protocol_sdk_check.py`, CI job `sdk`).
  `/v1/responses/*`, `/v1/messages/count_tokens|batches` and `/v1/completions` stay an explicit `501`.
* **Token counts and served context** (`docs/routing.md`): chat-template-exact input counts for vLLM
  (`/tokenize` with messages) and llama.cpp (`/apply-template` + `/tokenize`), addressed at the server root;
  served context from vLLM `max_model_len`, llama.cpp `/props`, Ollama `/api/ps` on the residency refresh;
  `backends[].default_context_length`; opt-in `backends[].remember_served_context`; `doctor` fails when the
  runtime serves less context than configured; `context_source` in the registry summary.
* **Managed lifecycle, opt-in** (`docs/lifecycle.md`): `backends[].lifecycle.managed`; explicit
  load/unload through `/admin/lifecycle` and `modelsaar lifecycle` under per-deployment locks, implicit and
  explicit leases, draining, and the pool memory budget; llama-swap residency (`/running`) and per-model
  unload. No automatic eviction.
* **Pipelines** (`docs/pipelines.md`): `POST /v1/guardrails` (judge verdicts as a separate object),
  `POST /v1/ocr` (recognition stage; inline images; regions), probe `audio_in`, typed image/audio embedding
  items bound to `embeddings[].modalities` and forwarded through vLLM's chat-style embeddings request.
  Multimodal embeddings through Ollama are refused (its embed API is text-only). Video stays rejected.
* **Cascades and learning, opt-in** (`docs/cascades-and-learning.md`): `aliases.<name>.cascade`
  (structural escalation, non-streaming only); `learning.enabled` with metadata-only outcomes,
  `POST /v1/feedback`, versioned policies, holdout-gated activation, rollback, purge (`modelsaar learn`).
* **LLM judge** (`docs/evaluation.md`): `modelsaar judge`, a separate report with the judge's identity,
  bias disclosures, cost and agreement with the exact scorers; the harness and scorer are unchanged.
* **Second pass, same candidate** (review request: close the open matrix items where a documented runtime
  or a principled subset exists; reconcile claims with the brief):
  * *Stateful Responses* — the brief lists it as later work and forbids emulating it by renaming fields, so it
    is real, opt-in state: `protocols.responses_store` (`store: true`, `previous_response_id`,
    `GET`/`DELETE /v1/responses/{id}`; caller-scoped, TTL, deletable; a chain is one affinity session). The
    earlier wording "refused by design, not planned" was wrong and is corrected; the Conversations API,
    background runs, hosted tools, `/cancel` and `/input_items` stay refused.
  * *Bounded ensembles over closed choices* — `POST /v1/vote` (schema-constrained ballots from distinct
    eligible deployments; plurality/majority/unanimous; ties and invalid ballots reported, never repaired)
    and `ensemble` on `/v1/guardrails`. Free text is never aggregated.
  * *Scheduling across hosts* — `routing.replica_scheduling: least_loaded`: verified replicas (same model
    identity on different backends) share load by occupancy, with spill-over when admission refuses.
  * *Video* — inline `video_url` chat parts and video embedding items on the forms vLLM documents;
    capability `video_in` (declared; the Ollama path is `unsupported`); `token_estimate.video_tokens`.
  * *OCR layout stage* — `"layout": true` calls an operator-run layout service, crops with Pillow
    (`modelsaar[ocr-layout]`) and recognises regions in reading order. Answer shapes: PaddleX's documented
    `POST /object-detection` serving answer (`result.detectedObjects[]`) and its Python/CLI result format
    (`boxes[]`, for an operator's own wrapper).
  * *Layout-stage resource bounds (review correction)* — the decoded page is limited by its header
    dimensions before any decode or outbound call (`max_page_pixels`, `413 image_too_large`); the region
    count and the summed crop area are checked before the page is decoded, the summed encoded crop size
    while cropping (`413 layout_regions` / `layout_budget_exceeded`); the layout answer is bounded in bytes
    and boxes; non-finite or non-numeric coordinates and scores are rejected (`502
    layout_contract_violation`). Previously the page was fully decoded before any dimension check and crops
    accumulated without an aggregate budget.
* Package version `0.2.0`. Tests 294 → 381 → 401 → 405.
  Includes the PR #24 evidence branch (entry below) as a merge.

## Unreleased — evidence: the rc.2 continuation probe run live once, 2026-10-29

* `docs/live-runs/2026-10-29-rc2-continuation-probe/`: one bounded run of `modelsaar probe ollama/qwen3.8:latest
  --which continuation` from an isolated checkout at `v0.1.0-rc.2` (commit `7e757982`) on the GX10 (Ollama 0.40.5),
  no operator override: `continuation: supported`, probe provenance, HTTP 200, 9.7 s including the model load.
  Protocol acceptance only — not semantic use of the replayed reasoning, not other models, not a real-client turn.
  `/preview/decision-models/` ("Run once live"), README and `docs/release.md` now describe that single result instead
  of "not yet run live". No code, installer-pin, tag or evaluator change.

## Unreleased — website and docs for the GitHub pre-release v0.1.0-rc.2, 2026-10-29

* `/preview/decision-models/` installs from `v0.1.0-rc.2`, gains the section "Agentic clients that replay
  reasoning" (probe command, what it establishes — protocol acceptance — and the operator override), and keeps
  rc.1 linked and unchanged; roadmap, README, `docs/roadmap.md`, `docs/release.md` ("Candidates so far") updated.
  Installer pin unchanged.

## Unreleased — continuation probe; corrected `422` remedy, 2026-10-29

* **New probe `continuation`** (`probes.py`, in `modelsaar probe --all` and `--which continuation`, also via
  `POST /admin/probe`): sends a follow-up turn whose assistant history carries `reasoning_content` — the exact
  shape agentic clients such as Odysseus replay — through the adapter unchanged, and records `supported` only
  when that request is answered with a well-formed assistant message; `unsupported` on an explicit 4xx rejection
  or an answer without content/tool_calls; `unknown` (capability left untouched) on 5xx, transport errors, a
  timeout (uncertain hold, remaining probes skipped) or an exhausted output budget. Documented as **protocol
  acceptance**, not semantic continuity. Background: the real-client Odysseus test against `v0.1.0-rc.1` returned
  `422` in production (`req_496b78a6d49a4377`) because no runtime reports `continuation` and the only way to
  make a deployment eligible was an operator override; the RC test passed only with that override.
* **Corrected `422` remedy** (`routing/eligibility.py`): the "capability … is unknown" remedy now names a probe
  that exists (`modelsaar probe <id> --which <capability>`) or, for capabilities no probe covers, only the
  `deployments[]` override; for `continuation` it adds that a context-length exclusion on the same deployment
  is separate and that raising `context_length`/`num_ctx` does not establish continuation. Previously it pointed
  at a bare `modelsaar probe <id>` as if it verified continuation, which no probe did.
* Default behaviour for unprobed deployments is unchanged (`unknown` still excludes). Docs: `docs/routing.md`
  ("Continuation"), `docs/troubleshooting.md`, README. Tests: `tests/test_continuation_probe.py` (9: probe
  request shape, supported/stored, explicit rejection → unsupported, 500 → unknown, timeout → uncertain,
  Odysseus-shaped history 422 → probe → 200 with failover refused, override path, CLI choice, probe-name
  consistency); fake backend gains `reject_reasoning_history`. Site test count 285 → 294.
* Open WebUI (documented context only): its real-client test against the RC passed — the built-in
  `search_knowledge_files` tool was returned as a structured `tool_calls` delta, executed by Open WebUI and
  answered; the earlier production markup-as-text case was a backend parse miss on one generation. No code
  change is justified by current evidence.

## Unreleased — website: release-candidate page and status wording, 2026-10-28

* `/preview/decision-models/` is now the tester guide for the GitHub pre-release `v0.1.0-rc.1`: links the release,
  installs from the pinned tag (commit shown; package version stays 0.1.0), keeps every caveat and the smoke-test
  table; home, Get started, Roadmap, the footer and `llms.txt` say "no *stable* release" and name the candidate.
  Installer pin and test count unchanged.

## v0.1.0-rc.1 — GitHub-only release candidate (pre-release; not a stable release), 2026-10-28

* **Tag `v0.1.0-rc.1`**, a GitHub *pre-release* on the `main` commit that contains every "Unreleased" entry
  below — in particular `POST /v1/decisions` and the routing classifier's `mode: decision` (both **opt-in and
  experimental**; nothing changes unless configured). Created for testers who install from GitHub at a
  pinned tag; **no PyPI package, no container image, no stable tag**, and the one-line installer's pin is
  unchanged (it still predates the decision-model features).
* `release.yml` now runs only for stable tags (`v[0-9]+.[0-9]+.[0-9]+`, with a job-level guard against any
  `-` suffix), so a candidate tag never triggers publication; `docs/release.md` gains the "GitHub-only
  pre-releases" convention. The package version stays `0.1.0` (candidates are not version bumps).
* Evidence behind the candidate: the fixture tests in CI (285 non-live tests at this commit) and the one
  bounded live smoke test of 2026-10-28 (three requests). It establishes the wire contract and routing on
  one machine, not answer quality, latency distributions or any routing benefit of the classifier.

## Unreleased — decision-model preview: smoke-test record, GitHub preview path, website page, 2026-10-28

* **Live smoke test (one, bounded):** three requests against the merged decision-model features from an isolated
  preview checkout at `6075cdcf…` and an isolated home on the owner's Mac, backend the GX10's Ollama 0.40.5:
  `POST /v1/decisions` with `ollama/nimble-v3:latest` (200, schema-valid), with `auto` (200; selected
  `ollama/d1:latest` by the documented tie-break), and one ambiguous chat request with
  `routing.classifier.mode: decision` (classifier used, status ok, 255 ms). Record under
  `docs/live-runs/2026-10-28-decision-preview-smoke/` (`SMOKE-RESULT.md`, `SMOKE.json`, `raw/`). It
  establishes the wire contract and routing on one machine — not answer quality, latency distributions or
  the classifier decision rule.
* **Preview path (README, site):** the ordinary source install pinned to that exact commit with its own
  `MODELSAAR_HOME`, side by side with a stable installation. The one-line installer's pin is unchanged and
  must not be pointed at the preview commit (it would replace a stable installation).
* **Website:** new page `/preview/decision-models/` (what the features do, prerequisites and limits, the
  pinned install/test instructions, the smoke-test table read from `SMOKE.json` at build time, what the
  preview is not); links from Roadmap and Get started. No change to the benchmark pages or their claims.

## Unreleased — `POST /v1/decisions`: decision-model endpoint (Ollama `/v1/systemone`), 2026-10-27

* **New endpoint `POST /v1/decisions`** (`protocol/decisions.py`, `Router.route_decisions`, `server.decisions`):
  typed questions (`choice` 2–255 options, `noul`, `score` 2–10 levels; 1–64 per request; optional base64
  `images`) about a `state` (string, object or array), answered by a decision-role deployment through
  `OllamaAdapter.decide` → `POST /v1/systemone`. `model` is a decision deployment id or `auto` (every
  decision-role deployment passing the hard filters — enabled, healthy, locality, memory feasibility,
  vision when images are sent — resident first, then by id; no quality scoring, choice explained in the
  record). Strict request validation names the offending field (`param`); `keep_alive`, `stream` and any
  other field are refused; state + questions are capped at the documented 64 KiB. Answers are validated
  against the questions (type, options/levels, finite probabilities and confidence in [0, 1], arg-max
  choice) → `502 decision_contract_violation` on violation. Errors follow the gateway's conventions
  (`401`, `404 model_not_found`, `422 no_eligible_deployment` with blockers, `503 admission_rejected`,
  `501 unsupported_backend`, upstream status + `upstream_error`, `504 upstream_timeout` with the slot
  held as uncertain). Decision records carry `endpoint: "decisions"`. Chat routing and defaults unchanged.
* `BaseAdapter.decide`/`OllamaAdapter.decide` accept object/array `state` and `images` (base64) per the
  documented contract; the fake backend refuses images on a non-vision decision model (400).
* Tests: `tests/test_decisions_endpoint.py` (33: success for all question types, `auto` residency
  preference, image routing, authentication, 16 invalid-request shapes, size/JSON limits, helper
  validation, role mismatch, unknown model/alias, images on a text-only model, no decision model
  discovered, unsupported backend, upstream 500/timeout, two malformed-answer shapes, chat unchanged).
  Site test count 248 → 281 (`site/check_site.py` consistency; site not published).
* **Request-size limits:** `_read_json` (all JSON routes) now reads the body incrementally and refuses it
  with `413` as soon as `server.max_request_bytes` is exceeded — a declared `Content-Length` above the
  limit is refused before reading, a chunked body is cut off at the limit — instead of buffering the whole
  body first; `/v1/decisions` additionally checks the re-serialised upstream request (JSON incl. base64
  images) against Ollama's documented 32 MiB whole-request limit before dispatch (`413`). Tests cover the
  declared, chunked, within-limit and upstream-limit cases on this route.
* Not done: any live call against a real decision model (fixture-tested only).

## Unreleased — routing: decision-model classifier (Ollama `/v1/systemone`), 2026-10-25

* **`routing.classifier.mode: decision`** (opt-in; default `chat`, unchanged): the optional classifier can
  now be a decision model — a deployment with `role: decision` such as Ollama's `nimble`, `clef` or `laya` —
  asked through its native endpoint (`OllamaAdapter.decide` → `POST /v1/systemone`, Ollama ≥ 0.35.0) one
  `choice` question whose criteria are the closed task-label set. The answer's arg-max label and that
  label's probability become the task refinement; the answer is validated strictly (type `choice`, labels
  from the closed set only, finite probabilities in [0, 1] with the choice as arg-max, confidence in
  [0, 1]) and any timeout, error or out-of-contract answer falls back to the deterministic label exactly
  as in chat mode. Nothing but `model`, `state` and `questions` is sent; no free text is generated.
* **Discovery:** an Ollama model whose `/api/show` capabilities list `decision` without `completion` is
  registered with `role: decision` (previously `generative` unless the catalogue matched it), so it is
  never offered or chosen for chat and an explicit request for it is refused.
* **Guards:** the router and `modelsaar doctor` refuse a role/mode mismatch (a generative model in
  `decision` mode or a decision model in `chat` mode) before any call; backends without a decision
  endpoint (`openai_compatible`) report `unavailable`. `/admin/status` → `classifier` now carries `mode`.
* Tests: `tests/test_decision_classifier.py` (answer validation, discovery, end-to-end refinement,
  ambiguity gating, acceptance bar, failure fallbacks, role guards, unsupported backend, defaults) against
  the fake backend's documented `/v1/systemone`; site test count updated to the collected total.
* Not done: a `/v1/decisions`-style endpoint; any live measurement (the classifier comparison of
  2026-10-25 used `mode: chat`).

## Unreleased — website: layout repair, rendered-layout checks, roadmap refresh, 2026-10-14

* **Command blocks:** the Copy button was positioned over the scrolling code and covered the end of the
  installation command, the API-key command and the connection example (3 of 5 home and 5 of 12 Get-started
  blocks at 1280 px; more at phone widths; in every label state). Each block is now a toolbar row (label +
  Copy) above a dedicated code area; shell commands wrap visually, structured text keeps its columns in a
  keyboard-focusable scroller; the clipboard value is the code's exact text (the install one-liner is
  checked byte for byte against `site/facts.py`).
* **"Where it fits" diagram:** the SVG's subtitle and step 4 ran past the gateway box (x 704). The page now
  uses semantic HTML cards with decorative connectors (theme-aware, stacked on narrow screens, accessible
  description); the downloadable SVG is repaired at source (wider box, two-line subtitle, fallback-font
  margins). Wording: "route the request; preserve continuity" replaces "forward unchanged" (the gateway
  consumes `session_id`/`cache_prompt`), also in How-it-works step 4 and the README.
* **Also found and fixed:** at 200 % text the home decision-record tables were clipped by the card's
  rounded-corner overflow (now a scroll wrapper) and the request-id header overflowed; the apps/backends/
  models definition list could not shrink on narrow screens; body text size is now in `rem` so browser
  text-size preferences apply.
* **Checks:** `site/browser_checks.py` is tiered — every sitemap route at 320/390/768/1024/1280/1440 px in
  both themes (console, document and element overflow, clipped text, Copy-button/code geometry in every
  label state, diagram labels inside their containers, the SVG's text boxes), breakpoint boundaries, 200 %
  text, 320 px reflow at device scale 4, fallback fonts, JavaScript disabled, expanded `<details>`, exact
  clipboard values, keyboard focus; Firefox and WebKit on representative pages; unavailable engines are
  reported NOT RUN. The `site` workflow gains a `browsers` job that requires all three engines and uploads
  screenshots. Regressions fail on the previous site (112 failures) and pass after the repair.
* **Roadmap and status:** completed work (hardening merged 2026-10-13, publication, installer, Odysseus
  contract, one-command upgrades) is no longer presented as future; independent reviews are attributed to
  the revisions they covered; owner-reported Odysseus chat on the GX10 (2026-10-14) is recorded as such;
  the Measured Routing Quality plan (`docs/plans/measured-routing-quality.md`) and a release-readiness list
  (`docs/release.md`) are added. Gateway package and public installer bytes are unchanged.

## Unreleased — installer: one-command upgrades with managed-service handling, 2026-10-14

* **Upgrade mode:** an existing configuration means upgrade — `init` never runs again; config, keys, state,
  backend, listening address and port are preserved (verified byte-identical and reported). The new revision is
  validated against the existing configuration *before* it becomes `envs/current`; the previous environment
  stays as the rollback target; concurrent runs are refused by a lock.
* **Linux user service:** `modelsaar.service` is restarted only when it belongs to this installation (ExecStart
  into the runtime directory or the installed executable) and uses this configuration; bounded readiness wait
  ("Waiting for service…"), the running revision is read from the process's mapped files, the routed check uses
  the restarted service, no temporary gateway is started. Already-current services are not restarted, stopped
  services stay stopped, foreign units are reported and left alone; a replacement that does not start is rolled
  back (previous environment + service), exit 3. A backend outage after a good restart is exit 2, never a rollback.
* **Effective address:** the health check and the summary use `server.host`/`server.port` from the configuration
  (e.g. `http://<lan-address>:8484/v1`), not a hard-coded loopback; "loopback only" is said only when it is true;
  `modelsaar serve` is suggested only when no managed service runs.
* **Summary:** installed and running revision, service state, endpoint, configuration/keys preservation, routing
  check, and what (if anything) is still required. Tests: harness cases for upgrade of an active matching service,
  same-revision repeat, inactive service preserved, failed replacement rolled back, unrelated unit refused — run
  against a real systemd user unit in CI (x86_64 and arm64), plus the existing fresh/repeat/failed-install cases.

## Unreleased — installer: atomic `envs/current` switch, previous environment retained, 2026-10-14

* **Installer defect (upgrade between commits):** `activate_env` replaced the `envs/current` symlink with
  `mv -f tmp current`; on GNU/Linux and macOS, when `current` points at an existing directory, that moves the
  temporary link *inside* the old environment and leaves `current` unchanged (exit 0), and the following
  cleanup removed the older environment the running service still used. Fixed: the symlink itself is
  replaced atomically with `os.replace` run by the newly installed environment's Python (the environment
  directory is never renamed — entry points carry absolute paths); the previous complete environment is kept
  for the running service and as rollback target; only environments older than that are removed; config,
  keys and state are untouched. New harness case 5d (install A, install B: `current` → B, B runs, A still
  runs, older environments removed) runs in CI on x86_64 and arm64; it fails against the previous script.

## Unreleased — client compatibility: `session_id` / `cache_prompt` (Odysseus), 2026-10-13

* **Gateway:** Odysseus adds llama.cpp-style `session_id` and `cache_prompt: true` to requests it sends to a
  self-hosted endpoint; the gateway rejected them as unknown fields. Both now have a defined, gateway-owned
  meaning and are never forwarded: `session_id` (validated: non-empty printable string ≤ 256 chars) is
  caller-scoped conversation affinity with a fixed precedence among session hints
  (`modelsaar.session` → `session_id` → configured headers → configured body fields; conflicting ids are
  reported as `affinity.ignored_hints`); `cache_prompt: true` is an advisory hint whose disposition is
  recorded in the decision (`compat.cache_prompt`); `cache_prompt: false` is refused with
  `400 unsupported_capability` before dispatch because no shipped backend path can guarantee a per-request
  cache bypass. Non-boolean `cache_prompt` and invalid `session_id` values are `400` naming the field; every
  other unknown field is still rejected. Decisions carry a `compat` map. Docs: `docs/clients/odysseus.md`.

## Unreleased — one-line installer: isolated installation on externally managed Python, 2026-10-13

* **Installer (`site/static/install.sh`):** the `python3 -m pip install --user` fallback is gone — on
  Debian/Ubuntu (PEP 668) it failed with `error: externally-managed-environment`. The installer now uses
  your `uv` or `pipx` if present, otherwise a user-owned virtual environment under
  `~/.local/share/modelsaar/envs/<commit>` created by your Python 3.10+, and when that Python cannot
  create one (no `python3-venv`, older Python) it downloads one pinned, checksum-verified official `uv`
  release binary (0.12.24; Linux x86_64/aarch64 gnu+musl, macOS) into `~/.local/share/modelsaar/uv` and
  lets it build the environment (uv fetches a Python of its own, 3.10–3.13, only when none exists). The package is installed from the pinned commit's GitHub source archive
  (no `git` needed). The exact installed executable is used for `init` and the routed check; a
  `~/.local/bin/modelsaar` link is created only when that name is free; repeat runs reuse a complete
  environment and a working installation is replaced only after the new one installed; exit codes 0/1/2
  distinguish installed+configured+routed, not installed, and routing check failed. Gateway package pin
  unchanged (`d6e09e7`).
* **Tests:** `scripts/installer_fallback_tests.py` runs the real installer with real package
  installations on externally managed Ubuntu 24.04 (reproduction of the old failure with the kept
  fixture, venv path, no-ensurepip bootstrap with checksum tamper check, uv/pipx paths, repeat and
  failed-attempt preservation, exit codes) against the controlled fake backend; CI job `installer` runs
  it on `ubuntu-24.04` and `ubuntu-24.04-arm`; `installer-public` (manual) runs the literal
  `curl -fsSL https://modelsaar.com/install.sh | sh` on both.

## Unreleased — alpha closure pass, 2026-10-12 (correction review R1-C, R2-A/B, R4-C, R7-C)

* **Residency (R2-A/B):** a failed `/api/ps` query is no longer an empty observation — known and
  assumed occupancy is kept until the query succeeds (`loaded_models()` returns `None` on failure);
  a connection refused before the request was sent releases the reservation without assuming
  residency, so failover is not blocked by phantom weights.
* **Streams (R4-C):** the upstream `[DONE]` is held back; the gateway emits exactly one terminal
  marker after validation, so a client reading to the first `[DONE]` sees any error frame.
* **Evaluator (R1-C, R7-C):** `--probe` goes through gateway admission, holds after an uncertain
  timeout and reports deferred deployments; routed-policy checkpoints are bound to the eligible
  deployment set (`eligible_set_key`) so changed alternatives re-run.
* **macOS code execution:** `sandbox-exec` is disabled in this alpha pending verification
  (`MODELSAAR_MACOS_SANDBOX=verify` enables it for the owner's verification run); `code_exec` tasks
  are skipped on macOS otherwise.

## Unreleased — correction pass for the second independent review (R1–R8), 2026-10-12

The reviewer's desired-contract tests are included verbatim (`tests/independent_review_2026_10_11/`).

* **Inference occupancy (R1):** a read timeout *while streaming*, an embedding timeout and a probe
  timeout hold the slot and pool memory as uncertain (`admission.uncertain_hold_s`) like non-stream
  timeouts; a probe run stops after the first uncertain timeout and reports `skipped`. New decision
  outcomes `stream_timeout_after_commit`, `stream_invalid_after_commit`, `upstream_timeout`.
* **Memory accounting (R2):** completed dispatches leave their weights counted as assumed resident
  until a residency observation reconciles them; `ResourcePool.assumed_residency_ttl_s` for runtimes
  that cannot report residency; `unknown_memory_policy: reject` applies to every counted member;
  `/admin/status` shows `memory_assumed_resident`.
* **Embedding identity (R3):** the alias identity is anchored before dispatch (declared > recorded >
  first member in contract order with a verified identity) and recorded synchronously.
* **Deadlines and stream validation (R4):** every upstream call uses the tighter of the server and
  backend deadlines (an explicit `None` never disables the timeout); SSE data frames that are not a
  completion structure invalidate the stream and are not relayed; comments, keepalives and usage-only
  frames are fine.
* **First use (R5):** `GET /healthz` returns `service: modelsaar`; `modelsaar test` identifies the
  listener before sending the API key and requires ModelSaar routing attribution; an unrelated
  listener is reported as a port collision.
* **Evaluator (R7):** `code_exec` completion evidence is a nonce-keyed record written by the trusted
  runner (model stdout captured separately); tool arguments must conform to the declared schema;
  checkpoint records are bound to task content, scorer version, budgets, routing configuration and
  deployment fingerprint (format 2; legacy records are re-run and counted in `resume_rejected`);
  bubblewrap binds only the Python runtime and system libraries; the macOS profile is
  deny-by-default. `SCORER_VERSION` is `2026.10.12-3`; saved results keep their own scorer label.

## Unreleased — hardening pass (branch `hardening/review-2026-10-11`, 2026-10-11)

Fixes for the eight findings of the independent review of commit `1122e1f`; each has a regression
test in `tests/test_hardening_2026_10_11.py` (see docs/progress.md for the finding → fix → test table).

* **Privacy:** policy filters run before any payload-bearing operation; `/tokenize` counts only for
  policy-allowed deployments under one deadline, labelled `tokenize:<backend>+template-estimate`;
  classifier must be local unless `routing.classifier.allow_remote` + `locality_mode: allow_remote`;
  unknown content part types → `400 unsupported_content_type`.
* **Dispatch contract:** no failover inside tool round trips, reasoning continuation or pinned sessions
  (`failover_allowed`/`failover_note` in decisions); timeouts hold capacity as uncertain; circuit success
  and session pinning only after validated completion; attribution per attempt; non-completion 200s →
  `502 upstream_bad_response`.
* **Resources:** `resource_pools[].memory_gb` enforced (`memory_margin_gb`, `unknown_memory_policy`);
  `POST /admin/probe`; `modelsaar probe` coordinates through a running gateway (`--offline`,
  `--allow-concurrent`); live eval refuses to run next to a listening gateway without `--allow-concurrent`.
* **Embeddings:** deployment identity (digest / `backends[].models[].identity`); aliases bound to one
  verified identity (`embeddings[].identity`); request `dimensions`/`encoding_format` guarded; output
  validated (`502 embedding_contract_violation`); non-empty prefixes rejected.
* **Evidence:** fingerprints include endpoint and identity; evidence scheme 2 (old rows kept, unused,
  reported by `doctor`); measurements carry conditions.
* **Evaluator:** sandbox-or-skip code execution, strict scorers, schema-validated classifier output,
  `--checkpoint`/`--resume`, dataset/scorer revision recorded.
* **Files/first run:** mode-preserving `client-config --apply` with private temp files and unique backups;
  uninstall removes only owned files and refuses symlinks; `modelsaar keys ensure` + container CMD;
  `init --profile` sets the `auto` alias profile; `scripts/compose-smoke.sh`, `scripts/install-check.sh`,
  `scripts/live_verify.sh` (resumable live verification), `scripts/live_client_checks.py`.
* `.gitignore` no longer hides `docs/live-runs/**/eval-*.json`; the GX10 artefacts are tracked.

## 0.1.0 (unreleased, 2026-10-11)

First release: OpenAI-compatible gateway (`/v1/models`, `/v1/chat/completions` incl. SSE,
`/v1/embeddings`, health/readiness), Ollama + generic OpenAI-compatible adapters, deployment
registry with three-state capabilities and fingerprints, deterministic requirements/eligibility/
ranking pipeline with optional local classifier, affinity (sessions + tool round trips), admission
control, pre-commit-only failover, decision records and inspection API/status page, probes,
verified starter catalogue, CLI (`init discover probe serve status doctor explain decisions test
client-config keys config eval demo uninstall`), client configuration generators for Open WebUI,
OpenClaw, OpenCode V1/V2 and Hermes Agent, evaluation harness with baselines, fault-injection test
suite, CI, Dockerfile/compose. Verified live against Ollama 0.32.13 on an ASUS GX10 (8 models);
fixes from that run: thinking-aware probes, discover/doctor read stored evidence, fingerprint excludes
served context, `eval --deployments` subset filter.
