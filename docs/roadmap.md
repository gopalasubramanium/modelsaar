# Roadmap

## Current delivery, 2026-12-06

The [1.1.0 release](https://github.com/gopalasubramanium/modelsaar/releases/tag/v1.1.0) adds the [admin console](admin-console.md) and research routing on imported evidence to 1.0; it is distributed through PyPI and the container registry, and through the public installer once its pin names this release (the [get-started page](https://modelsaar.com/get-started/) shows the pinned commit). [Release notes](releases/v1.1.0.md) describe upgrade and rollback. The [acceptance matrix](roadmap-matrix.md) records implementation, live checks and remaining hardware coverage for each roadmap item.

In version 1.1 (PRs #64, #65): research requests recognised from the current user message and ranked on
operator-imported search-execution and citation-accuracy counts
([routing](routing.md#research-requests-routingresearch)), and the admin console at `/admin/ui`.

In version 1.0 (PR #58): latency- and load-aware selection with time budgets
([routing](routing.md#slow-and-saturated-deployments-routingload-time-budgets)), native Linux, macOS and
Windows checks ([platforms](platforms.md)), the [stable contract](stable-contract.md), and a comparison of
the original design with the code ([acceptance matrix § 4](roadmap-matrix.md)).

## October 2026 baseline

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

At the October baseline, the published benchmark used scorer `2026.10.11-2` at an earlier
revision; the optional live classifier was disabled; real-model embeddings, vLLM/llama.cpp backends and
the other client workflows were unverified, and the macOS code-evaluation profile awaited verification.
See the [current hardware results](live-runs/2026-12-05-gateway-capabilities/README.md) and the
[operator evaluation guide](evaluation.md) for subsequent checks.

## Measured Routing Quality, completed October 2026

Stages A–C ran on the GX10. The accepted four-model run routed 30 of 32 held-out tasks successfully. The later eight-model run chose the same model as the fixed-strong baseline on every task. See the [results and limitations](https://modelsaar.com/benchmarks/).

## Features delivered in 0.2.0

* Native decision-model adapters (Ollama `/v1/systemone`: clef, nimble, laya): **as routing
  classifiers — implemented, opt-in (`routing.classifier.mode: decision`; see `docs/routing.md` §C)**;
  **as `POST /v1/decisions` — implemented (contract in `docs/routing.md` "Decisions")**. Both are
  fixture-tested; one bounded live smoke test (three requests, 2026-10-28, `nimble-v3` on the GX10;
  `docs/live-runs/2026-10-28-decision-preview-smoke/`) exercised the wire contract and routing — not
  answer quality, not the classifier decision rule. Offered as the opt-in GitHub-only release candidates
  `v0.1.0-rc.1` (pre-release tag; code identical to `6075cdcf…`) and `v0.1.0-rc.2` (adds the
  `continuation` probe and the corrected `422` remedy; README "Release candidate: decision
  models"; modelsaar.com/preview/decision-models/); the stable installer now includes these features.
* **Shipped in 0.2.0** ([evidence by feature](roadmap-matrix.md)):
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
* **Blocked by the runtime (0.2.0; image and audio embeddings through Ollama ≥ 0.40.16 are implemented on
  `main`, see `roadmap-expanded.md` E1):** multimodal embeddings and video through Ollama (its embed API is text-only and
  its OpenAI layer documents no video parts).
* **Out of scope for 0.2.0, on the roadmap since 2026-12-05** ([roadmap-expanded.md](roadmap-expanded.md),
  issue #32): hosted tools, the Conversations API, a layout model inside the gateway, free-text ensembles,
  a cluster scheduler, opt-in model eviction and downloads, routes for video and multimodal embeddings where
  Ollama has no transport. Still excluded by design: background Responses, exploration (bandits) in
  learning, running commands, fetching remote media, silent backend substitution.
* [PyPI package](https://pypi.org/project/modelsaar/1.1.0/) and public Linux container images for amd64 and arm64.

The [paired output-budget study](live-runs/2026-12-05-reasoning-budget/README.md) covers all 19 cases flagged in Stage B Pass 1b.
