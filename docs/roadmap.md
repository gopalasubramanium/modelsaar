# Roadmap

## Status, 2026-12-05: version `v0.2.0`

`v0.2.0` is the first stable version tag (annotated tag on `main` commit
`31b8dc68de6a5a14b93a959391702920ac423f5d`; the project stays alpha — the tag fixes a version, it does not
change the evidence level of any feature).

* **Distribution:** PyPI `modelsaar==0.2.0` (published by `release.yml` through Trusted Publishing; checked
  on 2026-12-05 — the wheel `11da689e…4e541c53` and sdist `49c462cc…aabb1944` have the SHA-256 digests the
  workflow's build job printed, and a fresh `pip install modelsaar==0.2.0` reports `modelsaar 0.2.0`); the
  one-line installer, which pins the tagged commit; the tag itself. The workflow also pushed a
  linux/amd64 + linux/arm64 image (`ghcr.io/gopalasubramanium/modelsaar:v0.2.0`, manifest
  `sha256:fb8633d09c6a666fd024719f0d22557d639e20ee139a0fa3a0377a4bfee01055` in the workflow log); that it
  resolves without a GitHub login is recorded in the GitHub release text by the release operator.
* **Run live on the tagged commit** (operator-reported canary on the GX10, isolated from the production
  service; `docs/live-runs/2026-12-05-gx10-0.2.0-canary/`): installer install → upgrade → rollback with
  configuration and keys intact, and seven small protocol requests (chat, streamed chat, continuation probe
  and replay, `/v1/responses`, `/v1/messages`, both official SDKs). No quality or performance claim.
* **Fixture-tested only:** everything else introduced in 0.2 (list under "Later milestones" below; evidence
  level per item in `docs/roadmap-matrix.md`).
* **Known cosmetic defect of the 0.2.0 files:** the README packaged into the release (and so the PyPI
  project description) still opens with the status line written before the release (it says that nothing is tagged or packaged).
  Published files are immutable; the repository README is corrected and the next release will carry it.

The sections below are kept as dated history.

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

## Later milestones (each item states whether it is implemented)

Each with its own tests before being described as supported:

* Native decision-model adapters (Ollama `/v1/systemone`: clef, nimble, laya): **as routing
  classifiers — implemented, opt-in (`routing.classifier.mode: decision`; see `docs/routing.md` §C)**;
  **as `POST /v1/decisions` — implemented (contract in `docs/routing.md` "Decisions")**. Both are
  fixture-tested; one bounded live smoke test (three requests, 2026-10-28, `nimble-v3` on the GX10;
  `docs/live-runs/2026-10-28-decision-preview-smoke/`) exercised the wire contract and routing — not
  answer quality, not the classifier decision rule. Offered as the opt-in GitHub-only release candidates
  `v0.1.0-rc.1` (pre-release tag; code identical to `6075cdcf…`) and `v0.1.0-rc.2` (adds the
  `continuation` probe and the corrected `422` remedy; README "Release candidate: decision
  models"; modelsaar.com/preview/decision-models/, now an archived guide). At the time
  the installer pin was left unchanged; since `v0.2.0` the installer pins the tagged commit, which includes
  these features.
* **Released in `v0.2.0` (2026-12-05). Fixture-tested; of this list only the stateless Responses and
  Messages translations have also been exercised on real models (seven requests on the tagged commit, see
  the status section at the top). Evidence per item in `docs/roadmap-matrix.md`:**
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
