# Acceptance and roadmap matrix

One tracked table for (1) the original first-release acceptance (build prompt §15/§17, milestones A–D)
and (2) the later roadmap. Scope is kept separate on purpose: the first release is the alpha that
`v0.1.0-rc.*` candidates were cut from; roadmap rows are later work and say exactly what kind of evidence
they have. Evidence levels: **F** fixture-tested in CI (controlled fake backend, real HTTP), **S** real
client library or installed entry point against simulated models, **L** live on real models/hardware,
**NOT RUN** runnable procedure exists but was not executed. Rows changed on branch `roadmap/v0.2` are
marked ◆ with the commit that introduced them (see `CHANGELOG.md`).

## 1. First release — milestones A–D (build prompt §17)

| milestone | state | evidence |
|---|---|---|
| A — grounded design (ADR, references, API contract) | done | `docs/decisions/ADR-001-build-vs-adapt.md`, `docs/research/*` (2026-10-11) |
| B — working gateway (config, discovery, registry, filters, deterministic routing, chat, streaming, embeddings, source install) | done | F: `tests/test_acceptance.py`; L: GX10 runs 2026-10-11 … 2026-10-24 (`docs/live-runs/`) |
| C — classifier (optional, chat and decision-model modes), ranking, inspection, affinity, admission, timeouts/cancellation/failover, privacy defaults | done; classifier stays **off** by default (the 2026-10-25 comparison failed its timeout criteria) | F; L: `docs/live-runs/2026-10-25-gx10-classifier-comparison/` |
| D — init/doctor, client config, docs, CI, evaluation, adversarial tests, real-environment checks | done with labelled gaps (below) | CI green on `main` `6e3c2ea1`; three independent reviews |

### §15 acceptance cases

All nineteen cases map to named tests in `docs/verification-report.md` ("Acceptance cases → tests") and
pass in CI (F). Live evidence beyond fixtures, and the remaining gaps:

| case | beyond fixtures | open gap |
|---|---|---|
| one healthy model; no eligible model; tool task; strict schema; large context; classifier failure; no session id; failover before commit; stream failure after commit; shared-pool admission; evidence invalidation; malicious destination; two callers | L for routing, tools, schema, streaming, session pinning (GX10, Ollama 0.32.13 → 0.40.5) | fault-injection cases are fixture-only by nature |
| image input | L (vision routed to vision-capable deployments, 2026-10-11) | — |
| outstanding tool results / continuation | L: Open WebUI tool round trip and Odysseus `reasoning_content` follow-up against `v0.1.0-rc.1` (2026-10-29, override); rc.2 `continuation` probe live once (`docs/live-runs/2026-10-29-rc2-continuation-probe/`, PR #24) | an Odysseus follow-up turn on a probed (no-override) deployment: NOT RUN |
| embedding fallback | F only | real-model embeddings: NOT RUN |
| offline / local-only | F (fixture-scoped claim) | network-blocked run on real hardware: NOT RUN |
| fresh install / uninstall | S: installer job on a real systemd user unit (x86_64, arm64); L: owner's Mac and GX10 | — |
| named clients (§7) | L: Open WebUI and Odysseus chat/tool turns | OpenClaw, OpenCode, Hermes Agent real-client workflows: NOT RUN (guides are documented + fixture-level wire checks) |
| backends (§7) | L: Ollama | vLLM / llama.cpp real server: NOT RUN (generic adapter is F) |

Explicit first-release non-goals (unchanged): no agent framework, RAG platform, training system or
Kubernetes distribution; the gateway executes no tools, fetches no media, downloads no models, and never
falls back to a cloud service.

## 2. Roadmap (after the first release)

Released as `v0.2.0` (commit `31b8dc68de6a5a14b93a959391702920ac423f5d`). **L** evidence on that exact commit —
operator-reported, `docs/live-runs/2026-12-05-gx10-0.2.0-canary/`: installer upgrade and rollback, chat,
streaming, continuation probe and replay, one plain `/v1/responses` and `/v1/messages` request each (HTTP and
official SDKs) on one model. The rows below distinguish hardware checks from fixture coverage and record publication and production verification separately.

| # | item | state | evidence | not established / next gate |
|---|---|---|---|---|
| R1 | Decision-model adapters: classifier `mode: decision`, `POST /v1/decisions` | done, opt-in (`v0.1.0-rc.1`) | F; L: 3-request smoke (2026-10-28) | answer quality; classifier benefit |
| R2 | `continuation` probe + corrected 422 remedy | done (`v0.1.0-rc.2`) | F; L once (PR #24, merged into this branch as `d14e111`) | semantic use of replayed reasoning |
| R3 | Measured Routing Quality | done (Stage A–C, 2026-10-14 … 10-24) | L: `docs/live-runs/2026-10-1{4,5,6}-*`, `2026-10-24-gx10-stage-c/` | reasoning-budget sensitivity run: NOT RUN |
| R4 ◆ | Responses API | **implemented**: stateless subset by default; **stateful subset opt-in** through a real local response store (`store`, `previous_response_id`, `GET`/`DELETE /v1/responses/{id}`; caller-scoped, TTL) — the brief lists stateful Responses as later work and forbids emulating it by renaming fields | F: `tests/test_protocol_translations.py`, `tests/test_responses_store.py`; S: official `openai` SDK | **L (stored subset):** create, GET, `previous_response_id` recalled a synthetic word, DELETE → 404 — `docs/live-runs/2026-12-05-gateway-capabilities/` (owner's checks through Codex, GX10 + Ollama 0.40.16 unless stated, synthetic inputs). L: plain request passed on GX10 Ollama using the OpenAI SDK. Codex-style agent client: NOT RUN. Still refused: Conversations API, background, `prompt`, `item_reference`, hosted tools, encrypted reasoning, `/cancel`, `/input_items` |
| R5 ◆ | Anthropic Messages (fail-closed translation) | **implemented** | F; S: official `anthropic` SDK (same script) | L: plain request passed on GX10 Ollama using the Anthropic SDK. Claude-Code-style client: NOT RUN |
| R6 ◆ | Exact tokenization for more runtimes; served-context detection | **implemented**: vLLM and llama.cpp chat-template-exact counts at the server root; served context from vLLM `max_model_len`, llama.cpp `/props`, Ollama `/api/ps` on the residency refresh, `default_context_length`, opt-in `remember_served_context`; `doctor` fails on a served-context shortfall | F: `tests/test_tokenization_context.py` (fixture servers emulating the documented endpoints) | **L (llama.cpp):** `/props` context 2,048 discovered; chat-template counts 34 / 684 / 722 equal to `prompt_tokens` for English and Chinese prompts (build b13002, CPU) — same record. Live vLLM check pending; Ollama has no tokenizer endpoint (estimate stays) |
| R7 ◆ | Managed model lifecycle under leases and locks; llama-swap composition | **implemented, opt-in** (`backends[].lifecycle.managed`): explicit load/unload via `/admin/lifecycle` and `modelsaar lifecycle`; per-deployment locks, implicit + explicit leases, draining, load under the memory budget; llama-swap residency from `/running` and per-model unload (`docs/lifecycle.md`) | F: `tests/test_lifecycle.py` | **L (Ollama):** on a temporary real Ollama, load → unload refused with `409` while a lease was held → release → unload, `/api/ps` empty (owner's check through Codex, [issue #32](https://github.com/gopalasubramanium/modelsaar/issues/32#issuecomment-7429547876), 2026-12-05). Live llama-swap check pending. Automatic eviction is tracked under E2. |
| R8 ◆ | Guardrail and OCR pipelines as separate results | **implemented**: `POST /v1/guardrails`; `POST /v1/ocr` recognition (inline images, regions) **plus an optional layout stage** that calls an operator-run layout service (PaddleX-documented box shape), crops and recognises in reading order (`docs/pipelines.md`) | F: `tests/test_pipelines.py`, `tests/test_ocr_layout.py` | **L (recognition only):** a real GLM-OCR model read `ORANGE 4271` exactly (owner's check through Codex, [issue #32](https://github.com/gopalasubramanium/modelsaar/issues/32#issuecomment-7429547876), 2026-12-05). Live guardrail and layout checks require separate evidence. The gateway runs no layout model itself; the layout stage has explicit decoded-page, crop and answer bounds |
| R9 ◆ | Audio/video inputs; multimodal embeddings | **implemented where a runtime documents the wire form**: inline audio (`audio_in` + probe); inline `video_url` chat parts (vLLM-documented; `video_in` declared, no probe); image/audio/video embedding items bound to `embeddings[].modalities` via vLLM chat-style embeddings. 0.2.0 refuses media embeddings on the Ollama path. E1 adds native image and audio embeddings to development builds. Native video needs a supported transport. | F: `tests/test_multimodal.py` | real audio/video model, real vLLM multimodal embedding server: NOT RUN |
| R10 ◆ | Cascades/ensembles; distributed scheduling | **implemented, each opt-in or explicit**: cascades (structural escalation); **bounded ensembles over closed choices** (`POST /v1/vote`, guardrail ensembles; never free text); **replica scheduling across hosts** (`routing.replica_scheduling: least_loaded`, spill-over on admission refusal) | F: `tests/test_cascade.py`, `tests/test_ensembles.py`, `tests/test_replica_scheduling.py` |  **L:** closed-choice vote 2–0 with two schema-probed models; cascade escalated on a 1-token limit and not at 200 tokens; **least-loaded routing across two physical hosts** (Mac + GX10, identical checksummed model, occupancy 1.0 vs 0.0, both 200) — same record. Guardrail ensembles and benefit on real traffic: unmeasured. Free-text ensembles and cluster scheduling are tracked under E5 and E8. |
| R11 ◆ | Opt-in adaptive learning (versioning, holdout, privacy, rollback) | **implemented, opt-in** (`learning.enabled`): metadata-only outcomes (`POST /v1/feedback`, structural failures), versioned policies, holdout-gated activation, rollback, purge; evidence label `learned:v<N>` (`docs/cascades-and-learning.md`) | F: `tests/test_learning.py` | **L (intake only):** `POST /v1/feedback` accepted for a real answer — same record. Policy activation and any gain: NOT RUN. real traffic: NOT RUN; no exploration by design |
| R12 ◆ | Optional LLM-judge scorers | **implemented as a separate pass** (`modelsaar judge`): identity, bias, cost and the judge's agreement with exact scorers disclosed; never merged into eval scores or routing; the reviewed harness/scorer are byte-identical (`docs/evaluation.md`) | F: `tests/test_judge.py` (scripted judge) | **L (workflow only):** a distinct judge graded two answers, both verdicts parsed, one calibration pair — same record; judge reliability requires a larger calibration set |
| R13 | PyPI package and container image | **Published 0.2.0** | Both [PyPI distributions](https://pypi.org/project/modelsaar/0.2.0/) verified by checksum. Fresh virtual-environment install passed. Anonymous container pull and CLI startup passed on the ARM64 GX10. The public image index also includes Linux amd64. | [Release workflow](https://github.com/gopalasubramanium/modelsaar/actions/runs/47398483224) |
| R14 | Stable release, installer and production rollout | **Deployed 0.2.0 on 2026-12-05** | The public installer pinned `31b8dc68`. The systemd service ran that revision with its existing configuration and keys. Authenticated chat, a follow-up with reasoning history after probing continuation, OpenAI Responses and Anthropic Messages all returned answers. A direct native tool request produced a structured call, and the gateway returned the correct opening time after receiving a synthetic tool result. Both client-shaped replays used the API directly. | Rollback rehearsed with the previous revision. [Tagged source and release notes](https://github.com/gopalasubramanium/modelsaar/releases/tag/v0.2.0) |

## 3. Limitations work and the expanded roadmap (after 0.2.0; unreleased)

Tracking issue [#32](https://github.com/gopalasubramanium/modelsaar/issues/32); design, order and testable
outcomes in [roadmap-expanded.md](roadmap-expanded.md). "Merged, unreleased" means on `main` and in no
published version.

| # | item | state | evidence | not established / next gate |
|---|---|---|---|---|
| L1 | Served-context provenance | **merged, unreleased**: a served context below a configured one caps routing (resident, and remembered for the checkpoint); the assumed default is documented as the smallest of Ollama's memory-dependent defaults | F: `tests/test_tokenization_context.py` | whether `/api/ps` `context_length` is per request under `OLLAMA_NUM_PARALLEL > 1`: live check |
| L2 | Token counts where the runtime has no tokenizer | **merged, unreleased**: probe `token_estimate` compares the estimate with the runtime's `usage.prompt_tokens` and raises it per deployment | F: `tests/test_token_calibration.py` | L on Ollama: NOT RUN (the probe is five synthetic prompts, not a tokenizer) |
| L3 | Pool memory from resident evidence | **merged, unreleased**: `memory_evidence: observed` — Ollama `/api/ps` `size` / `size_vram` by pool kind, cold and failed-query fallback, one physical model once, residents outside the registry | F: `tests/test_memory_evidence.py` | L: `scripts/ps_memory_check.py` against the machine's own memory figures at two context settings: NOT RUN |
| L4 | Ollama request fields on positive evidence | **merged, unreleased**: complete field table; `logprobs`/`top_logprobs` on Ollama ≥ 0.40.16; `max_completion_tokens` → `max_tokens`; neutral values not refused | F: `tests/test_ollama_fields.py`; L (direct Ollama, not through the gateway): logprobs with 2 alternatives, streamed and non-streamed, qwen3-coder — owner's check, issue #32 | L through the gateway on this change: NOT RUN |
| L4b | Fields Ollama cannot serve, on a runtime that can | **shipped (0.2.0 routing)**: a deployment on llama.cpp serves `tool_choice` required/named and `logit_bias` | L: genuine llama.cpp returned required/named tool calls and respected a token bias through the released gateway (owner's check through Codex, [issue #32](https://github.com/gopalasubramanium/modelsaar/issues/32#issuecomment-7429547876), 2026-12-05) | `n` > 1 is refused by the gateway before routing in 0.2.0; a multi-choice implementation is being done separately by the owner's side |
| L5 | Per-feature evidence instead of "fixture-tested only" | this table and section 2 | — | — |
| L6 | Verifiable isolated code scoring | **merged, unreleased**: `modelsaar sandbox check` (benign allow/deny checks; skip with the operator's own command when no backend) | F: `tests/test_operator_workflows.py` (incl. a negative control); L (0.2.0 evaluator): Docker selected after the operator pulled the image, two code tasks scored — owner's check | the new command on the GX10: NOT RUN |
| L7 | Local quality measurements with coverage | **merged, unreleased**: `modelsaar measurements` (measured / thin / prior / none per deployment and task) | F: same file; L (0.2.0): a six-task run stored one sample each for conversation, math and coding — owner's check; a workflow test, not a quality result | a calibration set large enough to rank models: NOT RUN |
| E1 | Image and audio embeddings through Ollama's native `/api/embed` | **implemented, unreleased**: one native request per mixed batch; gated on Ollama ≥ 0.40.16, the alias's modalities, the deployment's capability, identity, width and norm; video refused | F: `tests/test_ollama_native_embed.py`; L: native Ollama 0.40.16 and gateway candidate on Ollama 0.40.21. Image, audio and mixed input batches on embeddinggemma-2 returned indexed, unit-norm 768-D vectors ([record](live-runs/2026-12-05-gateway-capabilities/README.md)) | Other models and retrieval-quality evaluations |
| E2 | Opt-in automatic eviction (`lifecycle.auto_evict`) | **implemented, unreleased**: least-recently-used idle models unloaded through the guarded unload to fit a request or an admin load; never busy, leased, foreign or non-opted-in models; no partial eviction | F: `tests/test_auto_evict.py` | L on a real Ollama with a budget for one of two models: NOT RUN |
| E4 | Conversations API (`protocols.conversations`) | **implemented, unreleased**: create / retrieve / update / delete, items with cursor pagination, `conversation` on `/v1/responses`; caller-scoped (`404` for another key), bounded, TTL, one turn at a time (`409`), history replayed unmodified; atomic owner-only commit, byte-exact item limit | F: `tests/test_conversations.py`; L: a stored fact recalled in a later turn, ownership, stable pagination, delete → 404 on the GX10 (owner's check, 2026-12-05, PR #40) | a client application that uses the Conversations API; two gateway processes on one state DB (not supported) |
| E5 | Free-text ensembles (`POST /v1/ensemble`) | **implemented, unreleased**, opt-in: candidates from distinct deployments, then an explicit `select` (closed-choice ballots by judges; the winner verbatim; ties undecided) or `synthesize` (one named deployment); every candidate, ballot, failure and the deadline reported | F: `tests/test_free_text_ensemble.py` | real models; any measured benefit |
| E3, E6–E9 | Downloads, hosted tools, gateway-side layout, cluster scheduler, video alternatives | **planned**, in the dependency order of `roadmap-expanded.md`; each row moves here with its tests when its pull request merges | — | everything |

Backlog rows that are not features (`docs/backlog-post-alpha.md`): macOS sandbox default, recorded
real-client workflows, real-model embeddings, vLLM/llama.cpp live run, website copy.
