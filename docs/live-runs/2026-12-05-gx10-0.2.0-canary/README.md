# 2026-12-05 — isolated 0.2.0 canary on the GX10 (operator-reported)

**Provenance.** This run was executed by the release operator over the operator's own SSH session to the
GX10 and reported into the release conversation; the raw console log is **not** part of this commit. What
follows is the report as given, not a transcript the repository can re-verify. The procedure it followed is
in `docs/release.md` ("Isolated validation on the target host before cutover"); the request script is
`scripts/live_candidate_check.py` at the tested commit.

| item | reported |
|---|---|
| host | ASUS GX10, arm64; Ollama 0.40.16; model `qwen3.8` |
| commit under test | `31b8dc68de6a5a14b93a959391702920ac423f5d` (the commit tagged `v0.2.0`); the same checks had passed before on PR #26 heads `731233f` and `c61ae14` |
| isolation | separate home and environment, loopback port; production service (0.1.0) not touched: PID and target unchanged, keys and configuration intact |
| installer | public installer: previous pin `cf56cdd` → `31b8dc68` (0.2.0) → rollback to `cf56cdd`; configuration and keys byte-identical across both steps; the restored 0.1.0 answered a routed `auto` chat |
| live requests on 0.2.0 | seven, all passed: chat, streamed chat, `continuation` probe then a turn replaying reasoning (answer "8"), `POST /v1/responses`, `POST /v1/messages`, and the same two through the official `openai` 3.63.0 and `anthropic` 2.17.0 SDKs; a stateful request with the response store off returned the expected `400` |

**What this shows:** on one host, one model and one commit, the installer's upgrade and rollback keep an
installation's files, and the Chat Completions, Responses and Messages surfaces answer real requests.
**What it does not show:** quality, latency or routing benefit; any other 0.2 feature (guardrails, OCR,
vote, lifecycle, cascades, learning, video, multimodal embeddings, response store, replica scheduling —
all fixture-tested only); other models, runtimes or clients; the production cutover itself.

## Production verification after the canary

On 2026-12-05 the managed GX10 service was upgraded using the ordinary public installer. The downloaded file's SHA-256 was `4fa5ba72f37726783662e513f4fd33aa66256bf12577dcb5a56c5930af05a2af`. The running process mapped the environment at the tagged commit, its health endpoint returned 0.2.0, and the existing configuration and key files matched the protected pre-upgrade backup byte for byte.

| Production request | Observed result |
|---|---|
| Authenticated Chat Completions with `auto` | Routed to `qwen3.8` and returned an answer. |
| OpenAI Responses and Anthropic Messages via their official SDKs | Both answered the arithmetic check with 4 and completed normally. |
| Continuation on `qwen3.8` | The probe returned supported. A follow-up carrying `reasoning_content` routed through `auto` and answered Paris. |
| Native tool round trip on `qwen3-coder` | The first response contained a structured function call with valid JSON arguments. Given a synthetic lookup result, the next response answered with the expected opening time. |

These checks used the production HTTP API. The Odysseus and Open WebUI interfaces themselves were last exercised on the earlier release candidate. The service retains its LAN binding and authentication.
