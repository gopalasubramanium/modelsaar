# ModelSaar

**Stop switching models. See why each one answers.**

ModelSaar gives every AI app one local address. Each request goes to one of *your own* models that can
actually do the job — and you can read the reason.

**Try it now, without models or a GPU:**

```bash
pip install modelsaar==1.1.0      # inside a virtual environment
modelsaar demo                    # simulated models, clearly labelled; prints an address, keys and the console URL
```

[Run it on your own models in five minutes](#try-it-on-your-own-models) ·
[one real routing decision](#one-real-request) · [what's new in 1.1](docs/releases/v1.1.0.md) ·
[website](https://modelsaar.com) · [documentation](#documentation)

[![ci](https://github.com/gopalasubramanium/modelsaar/actions/workflows/ci.yml/badge.svg)](https://github.com/gopalasubramanium/modelsaar/actions/workflows/ci.yml)
[ModelSaar 1.1.0](https://github.com/gopalasubramanium/modelsaar/releases/tag/v1.1.0) · Apache-2.0 · Linux, macOS, Windows

```
your apps ──/v1/chat/completions (model: auto)──▶ ModelSaar ──▶ ollama/qwen3.8:27b
(Open WebUI, OpenCode,                              │            ollama/gemma4:e4b
 Hermes, scripts)                                   │            vllm/…
                                                    └─ why: /admin/ui, X-ModelSaar-Deployment
```

## The problem

Once you run more than one local model, something has to choose between them: one writes code, one
reads images, one is small enough to answer at once. Every app has a single model setting, so you choose
by hand — in each app, and again whenever you change a model.

Agent clients make that harder to automate. They send the same tool list whether you ask for a bug fix or
for web research, so a router that looks only at the shape of a request sends both to the coding model.
That happened on the maintainer's gateway; 1.1 reads what the user actually asked for.

ModelSaar is a small gateway between your apps and the inference servers you already run (Ollama, vLLM,
llama.cpp, other OpenAI-compatible servers). It does not replace them, ship models or need a GPU.

## What happens when an app asks for `auto`

1. **Read the request.** Does it carry tools, an image, a strict JSON schema? How much context does it
   need? What kind of work do the user's words describe?
2. **Remove every model that cannot do it.** Capabilities are *supported*, *unsupported* or *unknown*, and
   unknown never qualifies. Nothing is truncated, dropped or weakened to make a model fit; if nothing
   qualifies you get an error that names each blocker and its remedy.
3. **Rank the rest on evidence.** Measurements from your own machine come first; otherwise labelled
   assumptions. Estimated wait and memory use count too, and are labelled as estimates.
4. **Send it, and keep it there.** The request is forwarded as it came. A tool call's results go back to
   the model that asked for them; a pinned conversation stays on its model.
5. **Record why.** Every response carries a request id, and the admin console and the CLI explain the
   decision in sentences. The routing record is metadata only: no prompt, no answer. (Storing responses for
   the Responses API is a separate feature, off unless you turn it on.)

## One real request

From the maintainer's own gateway, running the research routing this release ships (host names, request
ids and the conversation are withheld):

> Hermes Agent asked for the official titles of RFC 9110 and RFC 9111, with sources.
>
> * The request was labelled **research**, from the user's words — not from the tool list Hermes sends
>   with every request.
> * Two models, Qwen3.8 and Qwen4, were tied on quality: each had a measured research score of
>   **1.0 from five imported trials**.
> * **Estimated latency and memory footprint decided, and Qwen3.8 answered.** For a tie like this the
>   admin console says so in one sentence.
> * Qwen3.8 called `web_search`. The results went back to the **same model**, and its answer carried both
>   RFC Editor links, which the operator checked.

One request on one machine: an example of the mechanism, not a measurement of answer quality. ModelSaar
does not check the citations of an answer; the trial counts are ones the operator ran and imported.

## Try it on your own models

You need Python 3.10+ and an inference server with at least one model — for example `ollama serve` after
`ollama pull <a model>`. ModelSaar does not download models when it serves requests (an administrator can
switch on downloads of allow-listed models; that is off by default).

**macOS, Linux, WSL2**

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install modelsaar==1.1.0
modelsaar init        # finds Ollama on 127.0.0.1:11434, writes a private config and keys
modelsaar serve       # http://127.0.0.1:8484/v1 — leave it running
```

**Windows (PowerShell)**

```powershell
py -3.12 -m venv .venv          # any installed Python from 3.10: adjust the number
.\.venv\Scripts\python.exe -m pip install modelsaar==1.1.0
.\.venv\Scripts\modelsaar.exe init
.\.venv\Scripts\modelsaar.exe serve
```

In a second terminal, from the same folder (`.\.venv\Scripts\modelsaar.exe` on Windows, or activate the
environment first):

```bash
modelsaar test                  # one request through `auto`; prints which model answered and the request id
modelsaar keys show --reveal    # prints your API key (msk_…) and your admin key (msa_…)
```

Then look at the reason. Open **http://127.0.0.1:8484/admin/ui** and sign in with the admin key.
*Requests & Logs* lists the request you just sent; open it to read why that model was chosen and what the
alternatives were.

Connect an app with three values: base URL `http://127.0.0.1:8484/v1`, model `auto`, and the API key.
One command per client
prints its exact settings: `modelsaar client-config open-webui`, `modelsaar client-config opencode` (or
`opencode-v2`), `modelsaar client-config openclaw`, `modelsaar client-config hermes`.

* **Prefer a guided install?** The [installer on modelsaar.com](https://modelsaar.com/get-started/) sets
  up an isolated environment and upgrades an existing one. It installs the commit it pins; the page shows
  which release that is.

## Options for experts

| You want to | Use |
|---|---|
| Pin an exact build | `pip install modelsaar==1.1.0` · `git checkout v1.1.0 && pip install .` · the container below — [installation](docs/installation.md) |
| Run it as a service | `examples/` has a systemd unit and a launchd plist — [installation](docs/installation.md#service-management-optional) |
| Use a server other than Ollama | declare its models in `config.yaml` — [extending](docs/extending.md) |
| Verify what each model can really do | `modelsaar doctor`, `modelsaar probe --all` (tools, JSON schema, vision, continuation, latency) |
| Route on measurements instead of assumptions | `modelsaar eval --mode live --save-measurements`; for research requests `modelsaar research import` — [evaluation](docs/evaluation.md), [routing](docs/routing.md#research-requests-routingresearch) |
| Avoid slow or saturated deployments | `routing.load.mode: prefer`, per-alias and per-request time budgets — [routing](docs/routing.md#slow-and-saturated-deployments-routingload-time-budgets) |
| Change routing settings without a restart | the console's Settings view: preview, apply, undo — [admin console](docs/admin-console.md) |
| Inspect a decision from a script | `X-ModelSaar-Request-Id`, `modelsaar decisions`, `modelsaar explain -m "…"`, `GET /admin/decisions/<id>` |
| Use the Responses or Anthropic Messages API | [protocols](docs/protocols.md) |
| Know what will keep working | [stable contract](docs/stable-contract.md) · [platforms](docs/platforms.md) · [privacy and security](docs/privacy.md) |

Container (gateway only; your models stay with the inference server on the host):

```bash
curl -fsSLO https://raw.githubusercontent.com/gopalasubramanium/modelsaar/v1.1.0/examples/config.docker.yaml
docker run -d --name modelsaar -p 127.0.0.1:8484:8484 \
  -v modelsaar-data:/data -v "$(pwd)/config.docker.yaml:/data/config.yaml:ro" \
  --add-host host.docker.internal:host-gateway \
  ghcr.io/gopalasubramanium/modelsaar:v1.1.0
docker exec modelsaar modelsaar keys show --reveal
```

The example configuration points at Ollama on the host; on Linux, Ollama must listen beyond loopback for a
container to reach it. Images are built for linux/amd64 and linux/arm64. Details, PowerShell and Compose:
[installation](docs/installation.md#run-the-published-container-image).

Defaults that protect you: the gateway binds to loopback, requires a generated key, logs no prompts,
excludes cloud-forwarded models unless you opt in, and reaches only the backend addresses you configure.
Five runtime dependencies (Starlette, uvicorn, httpx, pydantic, PyYAML); no Docker, Redis, database server
or classifier model required.

## Proof, and its limits

* **Every claim names its evidence** — run on real models, tested against the controlled fixture backend,
  or only documented: [support matrix](#tested-support-matrix), [acceptance matrix](docs/roadmap-matrix.md).
* **Tested on every push** on Linux, macOS and Windows: the installed package end to end, an upgrade from
  the previous release, and the admin console in a real browser — [platforms](docs/platforms.md).
* **Run on real hardware**, dated: [verification report](docs/verification-report.md), [live runs](docs/live-runs/).
* **Measured, not promised.** In three small evaluation runs on one machine, automatic routing scored
  the same as the strongest single model within the uncertainty of the data — it has not been shown to
  beat it. Method, numbers and raw records: [benchmarks](https://modelsaar.com/benchmarks/).
* **What it does not do:** judge the quality of each answer, check citations, or make a model better
  than it is. It chooses among the models you run, on the evidence it has, and says which evidence that was.

## Share it, or tell us where it is wrong

If ModelSaar is useful to you, **[star the repository](https://github.com/gopalasubramanium/modelsaar)** —
that is how other people who run local models find it — and send someone the link:
<https://modelsaar.com>. To hear about releases, use *Watch → Custom → Releases* on GitHub.

A routing decision you disagree with is the most useful report there is. The
[issue templates](https://github.com/gopalasubramanium/modelsaar/issues/new/choose) ask for the decision
record and `modelsaar doctor` output — metadata only, no prompts. Code and documentation changes:
[CONTRIBUTING.md](CONTRIBUTING.md).

## Virtual models (aliases)

| alias | profile | notes |
|---|---|---|
| `auto` | quality | default: best expected quality within limits; effectively tied candidates resolve to the lower-overhead one |
| `auto-quality` | quality | same as `auto` |
| `auto-balanced` | balanced | more weight on latency and residency |
| `auto-fast` | fast | prefer resident, low-latency deployments |
| `auto-code` | quality | only deployments tagged `code` |
| `auto-vision` | quality | only deployments with verified image input |

Aliases are advertised in `GET /v1/models` **only** when at least one usable deployment backs them,
with a truthful contract (`context_length_min`, tools/vision/json_schema = supported/partial/unsupported).
Any concrete deployment id (e.g. `ollama/qwen3.8:27b`) can be requested directly; it still passes
the same hard checks.

## How a route is chosen

1. **Requirements** – structural analysis of the whole request: roles, images/audio, tools and
   `tool_choice`, `response_format`, outstanding tool-call ids, `reasoning_content`, conservative
   token accounting (input + output allowance + reasoning budget for thinking models).
2. **Hard filters** – role, health, locality policy, capability tri-state, effective context,
   backend field support, admission feasibility. A score can never override a failed filter.
3. **Classification** – deterministic multi-label task signals; an *optional* local classifier is
   consulted only for ambiguous cases, under a strict contract with timeout and fallback — either a
   small chat model answering JSON or, with `routing.classifier.mode: decision`, a decision model
   (Ollama `/v1/systemone`: nimble, clef, laya) answering one choice question with probabilities.
4. **Ranking** – transparent score per profile: evidence-based quality (measured > prior >
   uncalibrated, with uncertainty) minus latency, residency/load and overhead costs, plus a
   switching penalty for session affinity.
5. **Decision record** – request id, config hash, inferred task, requirements, exclusions with
   reasons, candidate breakdown, chosen deployment, evidence level, overhead. No prompt content.

Inspect: `modelsaar explain -m "..." [--tools --image --json-schema]`, `modelsaar decisions`,
`GET /admin/decisions/<id>`, or the admin console at `/admin/ui` (Dashboard, Requests & Logs with a
plain-language explanation of each decision, Settings; [docs/admin-console.md](docs/admin-console.md)).
Details: [docs/routing.md](docs/routing.md).

A request by hand — the response headers name the deployment that answered:

```bash
curl -s http://127.0.0.1:8484/v1/chat/completions \
  -H "Authorization: Bearer $(head -1 ~/.modelsaar/keys/api_keys)" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"Write a Python function that parses ISO dates"}]}' \
  -D - | grep -i x-modelsaar
```

(`$(...)` is shell syntax. For an app's API-key field, paste the line that
`head -1 ~/.modelsaar/keys/api_keys` prints.)

## Tested support matrix

Legend: **F** fixture-tested over real HTTP with a controlled fake backend (CI); **L** executed live
against real models (owner's GX10 via Tailscale, 2026-10-11); **D** documented from primary sources
(config keys verified 2026-10-11); **NOT RUN** needs your hardware/client.

| area | status |
|---|---|
| `GET /v1/models`, `POST /v1/chat/completions` (non-stream + SSE), `POST /v1/embeddings`, `/healthz`, `/readyz` | F |
| `POST /v1/decisions` — typed questions answered by a decision model (Ollama `/v1/systemone`); contract in `docs/routing.md` | F and L: two real decision models answered the [decision preview smoke test](docs/live-runs/2026-10-28-decision-preview-smoke/) |
| Ollama adapter: `/api/tags`, `/api/show`, `/api/ps`, `/api/version`, OpenAI-compat forwarding, cloud-alias detection | F + **L** (Ollama 0.32.13 on an ASUS GX10, 8 models, 2026-10-11) |
| Generic OpenAI-compatible adapter (`/models`, `/chat/completions`, `/embeddings`, vLLM `/tokenize`) | F; L for llama.cpp and vLLM discovery, tokenization and chat |
| Tool round trips, streaming tool deltas, strict schema routing, image routing | F |
| Failover before commitment / termination after commitment | F |
| Admission limits, queue rejection, uncertain occupancy on disconnect | F |
| Probes, fingerprint invalidation (endpoint + identity), embedding contracts (verified identity, output validation), local-only policy | F |
| Privacy before payload operations (no `/tokenize`/classifier traffic to policy-excluded deployments), continuity (no failover inside tool round trips / pinned sessions), timeout holds, pool memory budgets, probes under gateway admission | F (`tests/test_hardening_2026_10_11.py`) |
| Open WebUI / OpenClaw / OpenCode V1+V2 / Hermes configuration | L for a recorded tool turn in Open WebUI, OpenCode V2, OpenClaw and Hermes. OpenCode V1 is documented. |
| Several real deployments routed by `auto` (chat → qwen3.6, code/tools → qwen3-coder, vision → qwen3.6, agent → gemma4) | **L** — see [docs/verification-report.md](docs/verification-report.md) |
| Live evaluation vs fixed/rules/random/oracle baselines (3-deployment subset) | **L** (2026-10-11, pre-hardening evaluator: auto 0.875 vs fixed-strong 0.906, overlapping CIs, 0 capability violations — historical; a rerun with the repaired evaluator is recorded in docs/verification-report.md when complete) |
| `POST /v1/responses` (stateless subset) and `POST /v1/messages` (Anthropic Messages), fail-closed translations onto the chat path — `docs/protocols.md` | F; **S**: official `openai` and `anthropic` Python SDKs against the installed `modelsaar serve` with simulated models (`scripts/protocol_sdk_check.py`); L: official SDKs and local real-model requests during the 0.2.0 release checks |
| Opt-in MP4 frame sampling for vision models, with the actual frame count in the response and decision ([guide](docs/pipelines.md#sample-a-short-video-as-still-images)) | Two real MP4 clips with reversed frame order returned the corresponding colors on a GX10 vision model. |
| Stateful Responses via the opt-in local response store; `POST /v1/vote` and guardrail ensembles (closed choices); optional OCR layout stage; inline video input; replica scheduling across hosts — `docs/protocols.md`, `docs/pipelines.md`, `docs/cascades-and-learning.md` | F; L for the Responses store, a closed-choice vote and two physical replicas. Native vLLM video returned the first and last colors of a short clip. The page segmentation and pinned ONNX layout trials are recorded in the hardware checks. |
| `POST /v1/guardrails`, `POST /v1/ocr`, audio input (`audio_in` probe), multimodal embedding items — `docs/pipelines.md` | F; L for GLM-OCR recognition and a gemma4:e2b chat identifying a number from a spoken WAV. Two image inputs and two audio inputs also produced distinct vectors on the native Ollama API. The 0.2.0 gateway restricts that path to text. A separate vLLM video embedding check returned a unit-norm 2,048-D vector. The 0.3.0 gateway also passed real image, audio and mixed-batch embedding tests and four Granite Guardian criterion controls across user and assistant turns. |
| Exact chat-template token counts and served context for vLLM / llama.cpp; Ollama served-context options — `docs/routing.md` | F; L for llama.cpp per-slot context and exact token counts. L for vLLM: discovered 2,048 tokens and matched completion usage on three English and Chinese prompts. |
| Managed lifecycle (opt-in), llama-swap composition — `docs/lifecycle.md` | F; L for managed Ollama load, protected unload and release. L for llama-swap v279 startup on the first chat and confirmed per-model unload. |
| Cascades, adaptive learning (both opt-in) — `docs/cascades-and-learning.md`; LLM judge (separate report) — `docs/evaluation.md` | F and a [two-host hardware run](docs/live-runs/2026-12-05-load-routing/README.md); typical traffic varies |
| Observed latency and expected wait per candidate; opt-in load-aware selection and time budgets (1.0) — `docs/routing.md` | F and a [two-host hardware run](docs/live-runs/2026-12-05-load-routing/README.md); typical traffic varies |
| Installed wheel and full test suite on native Linux, macOS and Windows (1.0) — `docs/platforms.md` | Installed wheel lifecycle and a separate real llama.cpp inference job on all three operating systems |
| Research requests recognised from the current user message and ranked on imported trial counts (1.1) — `docs/routing.md` | F; L for one real Hermes request: labelled `research`, two models tied on five imported trials each, estimates decided, `web_search` executed and its results returned to the same model. Answer quality in general is not established |
| Admin console at `/admin/ui`: dashboard, request explanations, settings with preview, apply and undo (1.1) — `docs/admin-console.md` | F; Chromium browser tests with accessibility rule checks; **S**: the installed wheel's console on Linux, macOS and Windows. Other browsers and screen readers: NOT RUN |

## Limitations

These operating limits apply to 1.1. The [1.0 support contract](docs/releases/v1.0.0.md) lists the tested platforms and backends; the [1.1 notes](docs/releases/v1.1.0.md) say what was added and how to roll back.

**Latency estimates.** The gateway learns from completed requests on each deployment. Cold models and sparse or old observations increase uncertainty. An admission wait budget bounds time spent waiting for a slot. Generation and network time add to the end-to-end latency.

**Context length.** Ollama does not expose its default context for a model that is not loaded, and that
default depends on the machine (4k, 32k or 256k by available VRAM). The gateway assumes the smallest
(4096) until it has something better: a Modelfile `num_ctx`, an operator override,
`backends[].default_context_length`, the value `/api/ps` reports while the model is loaded, or — opt-in —
the last such observation (`remember_served_context`). A served value *below* a configured
one always wins, so a wrong declaration cannot cause silent truncation. vLLM and llama.cpp report their
served context directly. `doctor` names the source for every deployment.

**Token counts.** Exact, with the runtime's own chat template, on vLLM (`/tokenize`) and llama.cpp
(`/apply-template` + `/tokenize`) — on a real llama.cpp server the counts matched `prompt_tokens` for
English and Chinese prompts ([hardware checks, 2026-12-05](docs/live-runs/2026-12-05-gateway-capabilities/README.md)). Media is never counted by a tokenizer: images and
video use a fixed allowance. Ollama documents no tokenizer endpoint, so its counts are a conservative
estimate (chars/3, one token per wide character, overheads, +5 %). `modelsaar probe --which
token_estimate` compares that estimate with the runtime's own `usage.prompt_tokens` on fixed synthetic
prompts and raises it per deployment when the runtime counted more; it never lowers it.

**Memory budgets.** A resident model is counted at what the runtime itself reports
(Ollama `/api/ps`: `size` for unified-memory pools, `size_vram` for GPU pools), which includes the context
allocation that the 0.2.0 weights-file estimate missed. A model that is not resident is counted at the
larger of its estimate and its last observation and is never loaded to be measured; resident models the
gateway does not know are counted too. Still a budget, not an out-of-memory guarantee: a never-observed
model has only its estimate, an observation is up to one refresh interval old, and nothing reads physical
memory ([docs/routing.md](docs/routing.md#memory-budgets)).

**Slow and saturated deployments (1.0).** The gateway measures how long each
deployment actually takes on the requests it dispatches and estimates the wait for a slot, and shows both
per candidate in every decision record. By default (`routing.load.mode: observe`) that changes no routing.
With `prefer`, a request moves to a deployment of comparable estimated quality that is estimated to answer
sooner, and an alias or a request can carry a time budget: `max_wait_ms` bounds the wait for a slot
exactly, `max_latency_ms` is a target on the estimate. Capability, privacy, memory and health filters are
never traded for speed, and a request bound to a deployment (tool round trip, pinned session, explicit
deployment) is never moved. Estimates come from recent traffic through this gateway; they are not
guarantees or benchmarks ([docs/routing.md](docs/routing.md#slow-and-saturated-deployments-routingload-time-budgets)).

**Research requests (1.1).** A request the user states as research — "do deep web
research on …", "… with sources" — is recognised from the current user message and labelled `research`,
whatever the client's tool list and earlier turns suggest; a message that also asks for code work stays a
coding request. Research requests are ranked on evidence you supply: counts from your own trials of each
deployment (was a fresh web search executed, were the checked claims supported by their cited sources),
imported with `modelsaar research import`, bound to the deployment's fingerprint and used only while fresh
and from enough trials. No numbers ship for any model; an unmeasured deployment is ranked on its labelled
prior. Intent is recognised from English phrases only, and ModelSaar does not check the citations of an
answer ([docs/routing.md](docs/routing.md#research-requests-routingresearch)).

**Admin console (1.1).** It shows routing metadata, not prompts or answers. Its summaries read at most
5,000 decision records per view and say when they were cut off. Only an allowlist of routing settings can be
changed there; applying one rewrites `config.yaml` without its comments (a backup is kept beside it). The
page is tested in Chromium; other browsers and screen readers have not been tested, and it is not part of
the stable contract ([docs/admin-console.md](docs/admin-console.md)).

**Operating systems.** Linux, macOS and native Windows are checked on every push by installing the built
wheel and driving it end to end against the fixture backend, including an upgrade from the previous release
([docs/platforms.md](docs/platforms.md)). What stays compatible within a major version, and what each
kind of evidence establishes: [docs/stable-contract.md](docs/stable-contract.md).

**Ollama request fields.** Only what Ollama documents, or what was measured on a named version, is
forwarded. Refused with a reason rather than altered: `tool_choice` required/named, `logit_bias`, `n` > 1,
output audio, remote image URLs. `logprobs`/`top_logprobs` are forwarded to Ollama ≥ 0.40.16,
where they were measured to work, and refused on older or unknown versions; `max_completion_tokens` is sent
under the documented name `max_tokens`; neutral values such as `n: 1` no longer cause a refusal. For a
field Ollama cannot serve, configure a deployment on a runtime that documents it — the gateway does not
substitute one silently ([table](docs/routing.md#request-fields-on-the-ollama-path)). On llama.cpp, required and named tools and a single-token bias were verified on real requests. Development builds also support multiple choices via `backends[].max_chat_choices`; two alternatives completed in streaming and non-streaming mode.

**Evidence for the 0.2 features.** Per feature, not blanket ([docs/roadmap-matrix.md](docs/roadmap-matrix.md)).
Run on real models on the owner's hardware (2026-12-05, small synthetic inputs, protocol behaviour only):
Responses and Messages, stored Responses, a closed-choice vote, a cascade escalation, a feedback policy build, activation and rollback, a
judge pass, a small calibration run with isolated code tasks, OCR recognition with a real GLM-OCR model,
managed load / leased unload on a real Ollama, llama-swap per-model unload, exact llama.cpp token counts, `tool_choice` required/named
and `logit_bias` on a real llama.cpp deployment, and least-loaded routing across two physical hosts.
On the GX10, a real vLLM deployment identified the first and last colours of a synthetic video. A second
deployment returned a 2,048-dimensional embedding for that clip. An external layout detector and GLM-OCR
read all four lines of a synthetic two-column page. Granite Guardian passed four user and assistant
scoring controls. These checks cover the specified models and inputs. Representative-document accuracy,
retrieval quality and performance on user traffic remain unmeasured.
[Video and embeddings](docs/live-runs/2026-12-05-gateway-capabilities/README.md#native-video-inference-and-video-embeddings-on-vllm)
· [Layout and recognition](docs/live-runs/2026-12-05-gateway-capabilities/README.md#reading-a-two-column-document-with-an-external-detector).

**Code evaluation.** The harness executes model-written code inside bubblewrap, Docker or the opt-in
macOS `sandbox-exec` backend. It reports code tasks as skipped when no verified isolation backend is
available. In 0.3.0, `modelsaar sandbox check` checks the current host and prints the
activation command when available. [Mac isolation test](docs/live-runs/2026-12-05-gateway-capabilities/README.md#code-evaluation-on-the-mac).

**Quality numbers.** Catalogue priors are hypotheses. `modelsaar eval --mode live --save-measurements`
replaces them with measurements on your hardware, per deployment fingerprint.
`modelsaar measurements` shows, per deployment and task, whether routing is using a measurement (and on
how many samples), a prior, or nothing.

**Features added in 0.3.0.** Image and
audio embeddings through Ollama's native API, automatic eviction of idle models, a Conversations API,
free-text ensembles (`POST /v1/ensemble`), a built-in page segmentation for the OCR layout stage (blocks
and reading order on clean pages), an optional pinned ONNX detector for labelled OCR regions, explicit frame sampling for inline video,
admin-only model downloads from a per-backend allowlist, and [cluster placement and recoverable jobs](docs/lifecycle.md#cluster-inference-jobs). Fixture-tested; the roadmap matrix says
which of them the owner has also run on real models.

Also available in 0.3.0, off by default: [hosted tools](docs/hosted-tools.md) on the Responses API — a
catalogue the operator declares (document search over registered text, fixed HTTP calls on allow-listed
hosts, tools of MCP servers on loopback addresses) with per-key allowlists, hard limits and an audit.
[Live checks](docs/live-runs/2026-12-05-gateway-capabilities/README.md#hosted-tools-through-the-responses-api) cover a real model using all three tool types and a streamed file search through the OpenAI SDK.

**Not built, and not planned as such:** a code interpreter, a shell, computer use, image generation and
open web search. [docs/roadmap-expanded.md](docs/roadmap-expanded.md) records what each expanded-roadmap
item delivered and what it left out.

**Fixed by design** (the trust model, not a to-do): the gateway never fetches remote media, never runs
model-written code on the host, never executes arbitrary commands, never substitutes a backend silently,
never loads, evicts or downloads a model unless the operator has switched that on, and never connects
anywhere on a model's request except to a tool endpoint the operator declared for that key.

## Earlier releases and candidates

[1.0.0](docs/releases/v1.0.0.md): routing under load, time budgets, native Windows, macOS and Linux
checks, the stable contract. [0.3.0](docs/releases/v0.3.0.md) and [0.2.0](docs/releases/v0.2.0.md) are
described in their own notes; the [changelog](CHANGELOG.md) has everything.

New in 0.2: `POST /v1/responses`, `POST /v1/messages` and the opt-in response store
([protocols](docs/protocols.md)); `POST /v1/guardrails`, `POST /v1/ocr`, `POST /v1/vote`, audio/video input,
multimodal embedding items ([pipelines](docs/pipelines.md)); exact token counts and served-context detection
per runtime ([routing](docs/routing.md)); `modelsaar lifecycle` ([lifecycle](docs/lifecycle.md)); cascades,
replica scheduling and `modelsaar learn` ([cascades and learning](docs/cascades-and-learning.md));
`modelsaar judge` ([evaluation](docs/evaluation.md)). All of it is additive or opt-in: a 0.1 configuration
runs unchanged. One table gives the evidence level of every item: [docs/roadmap-matrix.md](docs/roadmap-matrix.md).

### Release candidate: decision models (`v0.1.0-rc.2`; opt-in, experimental — not a stable release)

`POST /v1/decisions` (typed questions answered by a decision model such as Ollama's `nimble`, `clef` or
`laya` through its native `/v1/systemone` API) and the routing classifier's `mode: decision` were merged on
`main` at commit `6075cdcf3b0952d4213a7899438f5fe546e95d19` and are available as the GitHub pre-releases
**`v0.1.0-rc.2`** (https://github.com/gopalasubramanium/modelsaar/releases/tag/v0.1.0-rc.2 — rc.1 plus the
`continuation` capability probe, `modelsaar probe <id> --which continuation`, and a corrected `422` remedy)
and `v0.1.0-rc.1` (unchanged). They are fixture-tested in CI and were exercised once live with three
requests (`docs/live-runs/2026-10-28-decision-preview-smoke/`); nothing about answer quality or routing
benefit is claimed. The continuation probe establishes protocol acceptance of `reasoning_content` in the
assistant history, not semantic continuity; it was run live once from `v0.1.0-rc.2` against `ollama/qwen3.8:latest`
(Ollama 0.40.5) and reported `supported` (`docs/live-runs/2026-10-29-rc2-continuation-probe/`; one deployment,
no override, nothing about other models or a real client's follow-up turn). A candidate is GitHub-only: no PyPI package, no container image, and the package
version stays `0.1.0` (`docs/release.md`, "GitHub-only pre-releases"). Stable releases since 0.2.0 include these features. To try the candidate side by side with a stable install, use the ordinary source install
at the tag with its own home:

```bash
git clone https://github.com/gopalasubramanium/modelsaar.git modelsaar-preview && cd modelsaar-preview
git checkout v0.1.0-rc.2
python3 -m venv .venv && . .venv/bin/activate && pip install -e .
export MODELSAAR_HOME=~/.modelsaar-preview        # separate config, keys and state
modelsaar init --port 8485                         # or --endpoint http://host:11434 --type ollama
modelsaar discover                                 # a decision model shows role "decision"
modelsaar serve
```

Contract and limits: `docs/routing.md` ("Decisions"); classifier configuration: `docs/extending.md`;
the web page with the tester instructions and the smoke-test record: https://modelsaar.com/preview/decision-models/.

## Documentation

* [Installation](docs/installation.md) · [Admin console](docs/admin-console.md) · [Troubleshooting](docs/troubleshooting.md) · [Privacy & security](docs/privacy.md) · [Hosted tools](docs/hosted-tools.md)
* [Release notes 1.1](docs/releases/v1.1.0.md) · [Stable contract and upgrading](docs/stable-contract.md) · [Linux, macOS and Windows](docs/platforms.md) · [Changelog](CHANGELOG.md)
* [Architecture](docs/architecture.md) · [Routing](docs/routing.md) · [ADR-001 build vs adapt](docs/decisions/ADR-001-build-vs-adapt.md)
* [Model catalogue evidence](docs/catalogue.md) · [Adding a deployment or adapter](docs/extending.md)
* Client guides: [Open WebUI](docs/clients/open-webui.md) · [OpenClaw](docs/clients/openclaw.md) · [OpenCode](docs/clients/opencode.md) · [Hermes Agent](docs/clients/hermes.md) · [SDKs and Responses/Messages clients](docs/clients/sdk-protocols.md)
* [Protocols](docs/protocols.md) · [Pipelines](docs/pipelines.md) · [Lifecycle](docs/lifecycle.md) · [Cascades and learning](docs/cascades-and-learning.md) · [Acceptance and roadmap matrix](docs/roadmap-matrix.md)
* [Evaluation](docs/evaluation.md) · [Verification report](docs/verification-report.md) · [Release process](docs/release.md) · [Roadmap](docs/roadmap.md)
* [Progress & decision log](docs/progress.md)

## Creator

Created by [Gopala Subramanium](https://me.sgopala.com). An independent open-source project.
[Say thanks](https://modelsaar.com/thanks/) if ModelSaar has been useful to you.

## Licence

Apache-2.0 for the gateway code (see `LICENSE`, `NOTICE`). Model weights are licensed by their
publishers; ModelSaar neither bundles weights nor accepts any model terms on your behalf.
