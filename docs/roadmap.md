# Roadmap

## Status, 2026-10-14

Done (evidence in `CHANGELOG.md`, `docs/verification-report.md` and the repository's CI runs):

* Hardening accepted and merged on 2026-10-13 (PR #1); the three independent reviews covered
  `1122e1f` (F01–F18), `80276bb` (R1–R8) and `5cb7443` (alpha closure). Everything merged after that —
  website (PR #2), isolated installer (PR #3), Odysseus `session_id`/`cache_prompt` compatibility (PR #4),
  atomic environment switch (PR #5), one-command upgrades (PR #6) — was verified by the project's test
  suite and CI (installer cases against a real systemd user unit on x86_64 and arm64) and by live checks
  on the owner's hardware, not by an independent reviewer.
* Website published from the `gh-pages` output branch with a recorded build identity; the public
  installer pins gateway `cf56cdd3416d8c853b64111b9b40211e5b126031`, which the owner's GX10 runs.
* Owner-reported: Odysseus chat through ModelSaar on the GX10 is working, reported by the owner in
  conversation on 2026-10-14. Owner-reported use, not a project-recorded workflow; no client version or
  transcript is recorded and tool, vision, streaming and agent workflows through Odysseus were not reported.

Still open (unchanged limitations): the published benchmark used scorer `2026.10.11-2` at an earlier
revision; the optional live classifier was disabled; real-model embeddings, vLLM/llama.cpp backends and
the other client workflows are unverified; the macOS code-evaluation sandbox stays disabled pending
verification. See `docs/backlog-post-alpha.md`.

## Next milestone: Measured Routing Quality

Evaluate the current revision with the existing harness on a representative subset of the GX10's installed
models, with separate calibration and held-out splits, fixed-model and deterministic-rule baselines and an
optional classifier off/on comparison. Plan and commands: `docs/plans/measured-routing-quality.md`. The
run starts only with the owner's approval of a GX10 window; the simpler router stays if extra
classification does not demonstrate value.

## Later milestones (not implemented)

Each with its own tests before being described as supported:

* Native decision-model adapters (Ollama `/v1/systemone`: clef, nimble, laya): **as routing
  classifiers — implemented, opt-in (`routing.classifier.mode: decision`; see `docs/routing.md` §C)**;
  **as `POST /v1/decisions` — implemented (contract in `docs/routing.md` "Decisions")**. Both are
  fixture-tested; one bounded live smoke test (three requests, 2026-10-28, `nimble-v3` on the GX10;
  `docs/live-runs/2026-10-28-decision-preview-smoke/`) exercised the wire contract and routing — not
  answer quality, not the classifier decision rule. Offered as the opt-in GitHub-only release candidates
  `v0.1.0-rc.1` (pre-release tag; code identical to `6075cdcf…`) and `v0.1.0-rc.2` (adds the
  `continuation` probe and the corrected `422` remedy; README "Release candidate: decision
  models"; modelsaar.com/preview/decision-models/); the default
  installer pin is unchanged.
* **Implemented on branch `roadmap/v0.2` (staged candidate `v0.2.0-rc.1`, 2026-12-05; fixture-tested, nothing
  run on real models; evidence per item in `docs/roadmap-matrix.md`):**
  * Responses API (stateless subset) and Anthropic Messages as fail-closed translations (`docs/protocols.md`).
  * Exact chat-template tokenization for vLLM and llama.cpp; served-context detection (vLLM, llama.cpp, Ollama
    `/api/ps` on the residency refresh, `default_context_length`, opt-in `remember_served_context`).
  * Managed model lifecycle under leases and locks (opt-in per backend); llama-swap composition (`docs/lifecycle.md`).
  * Guardrail and OCR pipelines as separate results; audio input with an `audio_in` probe; image/audio
    embedding items through vLLM's chat-style embeddings request (`docs/pipelines.md`).
  * Cascades (opt-in per alias) and opt-in adaptive learning with versioning, holdout gate, privacy controls
    and rollback (`docs/cascades-and-learning.md`).
  * Optional LLM-judge pass as a separate report (`docs/evaluation.md`).
  * Stateful Responses through an opt-in local response store (`store`, `previous_response_id`, retrieval,
    deletion); inline video input and video embedding items on the vLLM-documented forms; an optional OCR
    layout stage through an operator-run layout service; bounded ensembles over closed choices
    (`POST /v1/vote`, guardrail ensembles); replica scheduling across hosts.
* **Blocked by the runtime:** multimodal embeddings and video through Ollama (its embed API is text-only and
  its OpenAI layer documents no video parts).
* **Explicit non-goals:** hosted tools, the Conversations API and background Responses; running a layout
  model inside the gateway; free-text ensembles; a cluster scheduler; automatic model eviction or
  downloads; exploration (bandits) in learning.
* PyPI package and container image publication (requires separate authorization).
