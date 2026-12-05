# Live gateway checks, 5 December 2026

ModelSaar 0.2.0, fresh gateway state, synthetic inputs. The GX10 served Ollama 0.40.16. The same application source also ran on macOS ARM64. The projected-embedding fix was tested separately on its candidate commit. [Roadmap tracking issue](https://github.com/gopalasubramanium/modelsaar/issues/32).

| User workflow | Setup and observed result |
| --- | --- |
| Stateful Responses | With storage enabled, create and GET succeeded. A follow-up with previous_response_id recalled NEBULA from the first turn. After DELETE, GET returned 404. |
| Closed-choice ensemble | Two deployments, qwen3.8 and qwen3-coder, passed a JSON-schema probe. Both chose billing for a synthetic invoice question. The vote returned a 2–0 majority. |
| Cascading | With the same two deployments and a structural escalation rule, a one-token output limit triggered a second stage and both exhausted the limit. With 200 output tokens, the first stage completed the same request. |
| Learning feedback | With learning enabled in the private gateway, POST /v1/feedback accepted a recorded success for an arithmetic answer. Policy activation and routing gains were outside this check. |
| Optional judge | qwen3-coder graded two qwen3.8 answers under the existing rubric. Both verdicts parsed. Only one had a deterministic comparison, which agreed. This sample cannot estimate judge reliability. |
| Local calibration and isolated execution | A six-task run saved one sample each for conversation and mathematics. Two code tasks were skipped because bubblewrap could not run and the Docker runtime image was absent. After pulling the official python:3.12-slim image, the evaluator selected Docker and its structured self-check completed. A fresh live run of code-01 and code-03 executed with Docker and added one coding calibration sample. These sample counts exercise the workflow. |
| Text embeddings | The same two inputs returned valid 768-D vectors through Ollama but HTTP 502 through the released gateway, which compared them with an internal 512-D width. Candidate aa975125 returned 200, preserved input order and returned distinct, unit-norm 768-D vectors. [Fix and regression test](https://github.com/gopalasubramanium/modelsaar/pull/31). |
| OCR recognition | A temporary Ollama instance with its own model store served glm-ocr:q8_0 (manifest 6e5935a916fc). A synthetic PNG containing ORANGE 4271 returned that exact text through /v1/ocr with HTTP 200, no truncation and layout analysis disabled. Production model tags were identical before and after. |
| Served context and token counting | On a real llama.cpp server, ModelSaar discovered 2,048 tokens per slot via /props. Its chat-template counts were 34, 684 and 722 for short English, longer English and Chinese text respectively. Each matched prompt_tokens in the actual chat completion. |
| Two physical replicas | The Mac and GX10 each ran a private CPU llama.cpp server serving the identical checksummed model. The gateway used two separately configured resource pools, each with one slot, and a digest identity declaration for each replica. With both eligible and queue capacity two, an active request occupied the Mac slot. A concurrent auto request ran on the GX10. The recorded policy was least_loaded, with occupancy 1.0 and 0.0. Both completed with HTTP 200. In a separate run with zero queue capacity, the busy replica was excluded by the admission filter. These tests cover request routing across replicas; cluster placement and worker-loss recovery need their own tests. |

On the same llama.cpp build, required and named tool choice both returned the requested structured function call through the gateway. A single-token bias test returned the requested token through both paths. For n=2, direct llama.cpp returned two choices; the released gateway refused the request with HTTP 400.

## Direct backend checks

Ollama's native /api/embed accepted batches of two images (red and blue PNGs) and two audio samples (440 and 880 Hz WAVs) on embeddinggemma-2:latest. Each produced two 768-element vectors with distinct values. The pair dot products were 0.891360 for image and 0.944355 for audio. The public endpoint guide describes text, while the tagged runtime source specifies the image and audio map fields. No video input was exercised. [Ollama 0.40.16 request type](https://github.com/ollama/ollama/blob/v0.40.16/api/types.go#L597-L610).

On qwen3-coder, a direct /v1/chat/completions request with logprobs enabled and top_logprobs=2 returned a finite token log probability and two alternatives in both streaming and non-streaming mode. The released gateway excludes these fields. [Ollama 0.40.16 translation](https://github.com/ollama/ollama/blob/v0.40.16/openai/openai.go#L811-L812).

## Reproduction details

- The calibration fixture IDs were conv-01, conv-03, math-01, math-03, code-01 and code-03. Each run used a private state database, qwen3.8 and the normal live evaluator with --save-measurements.
- The official Python Docker image digest was `sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`.
- Both llama.cpp servers used build b13002, CPU, a single slot, a context of 2,048 and a loopback bind. The GX10 replica was reached through an SSH tunnel. The model was qwen2.5-0.5b-instruct-q4_k_m.gguf, SHA-256 `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`. Both servers stopped at the end. [Official builds](https://github.com/ggml-org/llama.cpp/releases/tag/b13002) and [pinned model revision](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/tree/9217f5db79a29953eb74d5343926648285ec7e67).
- Production remained on 0.2.0. These checks establish observed behavior on named runtimes. They do not establish general model quality, speed or out-of-memory prevention.

## Development gateway checks

- On real llama.cpp, the opt-in two-choice gateway returned two indexed alternatives and both completed. Streaming and non-streaming calls passed independently. [Implementation](https://github.com/gopalasubramanium/modelsaar/pull/34).
- With the candidate at commit `1793c3e0` and GX10 Ollama reporting 0.40.21, qwen3-coder returned a finite token probability and two alternatives through the gateway in regular and streaming mode. Its observed served context was 131,072. Ollama reported 32,149,843,475 bytes loaded and the gateway accounted for 32.15 GB in a unified pool.
- The same candidate's token calibration measured runtime-to-estimate ratios of 0.519 for prose, 1.495 for code, 2.505 for numeric text, 0.605 for wide-script text and 1.407 for a tool schema. These values describe these fixed prompts on this deployment. A runtime change invalidates older measurements through the deployment fingerprint.
- A disposable CPU Ollama instance on the GX10 served the same Qwen2.5 0.5B weights at two contexts. At 1,024 tokens it reported 538,768,833 bytes resident, and at 8,192 it reported 681,658,285 bytes. The candidate read 0.54 GB and 0.68 GB respectively. These are runtime-reported figures. The test closed the private instance and verified production model identities.
- The GX10 candidate's evaluation isolation self-check passed all five checks using Docker, including the controlled network check and termination at the wall-clock limit.

- Through the ModelSaar gateway at `55cfc267`, Ollama 0.40.21 and embeddinggemma-2 accepted separate red/blue image and 440/880 Hz audio batches. Both calls returned HTTP 200 and two indexed 768-D vectors. Pair dot products were 0.890868 and 0.945499. A single text/image/audio/repeated-image batch returned four vectors, indices 0–3, each with squared norm 1.00000 at five decimals. Repeated-image coordinates agreed within 0.0002. Discovery read embedding, vision and audio capabilities directly from the model. This checks transport, ordering and the configured vector contract.

## Lifecycle and learning

- On the GX10, a temporary **llama-swap v279** instance managed a CPU llama.cpp b13002 server using the same checksummed Qwen2.5 weights listed above. The gateway detected llama-swap. Its upstream `/running` listing started empty. A real chat completed with HTTP 200, and the listing showed the model ready. The gateway's per-model unload returned HTTP 200 with `loaded_observed: false`; the upstream listing returned to empty. Both test services stopped. The production service was outside this test.
- A fresh private gateway collected outcomes for **32 real llama.cpp answers** to synthetic copy-word prompts. An exact-answer rule graded all 32 successful. For this small workflow check the operator set the minimum training and holdout samples to 8 and 3. The policy used 23 training and 9 holdout examples, with holdout Brier scores 0.0055 for the candidate and 0.25 for the prior. After activation, a new decision cited `learned:v1:23`. Rollback cleared the active version. This single-model, single-task run exercises policy training, activation and rollback. It does not estimate routing benefit on diverse traffic.

## Exact token counting on vLLM

A dedicated, loopback-only vLLM instance on the GX10 served Qwen2.5-0.5B-Instruct at revision `7ae557604adf67be50417f59c2c2f167def9a775` (model weights verified against the published digest). The gateway discovered vLLM and its 2,048-token context. Three requests compared the gateway's vLLM chat-template token count with actual prompt usage from the chat completion. Short English returned 32 and 32, longer English 684 and 684, and Chinese 722 and 722. The container was removed after the check. Its local image ID was `sha256:d8686cc0da9de31df2df477cebbb3f7f473ac771c8be1c0774f94e477d35220b`. This run covers text chat, discovery and tokenization.

## Replacing catalogue priors with local measurements

The development gateway on the GX10 ran the [calibration task file](operator-calibration.jsonl) against qwen3-coder and qwen3.8 using an isolated configuration and state database. Each deployment answered 12 arithmetic and 12 numeric field-extraction calibration prompts. Four further tasks per category were reserved for testing. The standard numeric scorer compared the last numeric token with the expected answer.

After restarting the gateway, `modelsaar measurements`' underlying report classified all four deployment/task combinations as measured, with 12 samples and success 1.0 in each. The score tied on this narrow problem set. It gives no evidence for preferring either model on more difficult or different tasks. Reproduce using `modelsaar eval --mode live --save-measurements --tasks operator-calibration.jsonl --deployments ollama/qwen3-coder:latest ollama/qwen3.8:latest` in a separate gateway home. Task file SHA-256: `ee650bb0f89f47be4ad09e942a93bf1e38f27fc916ca8596292ce2fd1ffc868d`.

## Parallel Ollama context

An isolated Ollama 0.40.21 server ran the same small Qwen2.5 CPU model with two parallel slots. With a requested context of 1,024, the runtime logged two slots of 1,024 each and `/api/ps` reported 1,024. A 780-token prompt fit in one slot. A 1,280-token prompt exceeded that context and the native generation API used 514 tokens after context shifting. Thus the observed figure was per slot on this runtime and model, and overlong input could still receive successful HTTP status. The production context settings were outside this test. [Ollama's prompt truncation implementation](https://github.com/ollama/ollama/blob/v0.40.21/llm/llama_server.go#L326-L351).

## Spoken audio input

A private Ollama 0.40.21 instance on the GX10 served `gemma4:e2b` (manifest `b37049369adfe3d2`). The input was a synthetic 1.76-second WAV saying “The secret number is seven.” A gateway chat request sent the inline WAV with a request to return the spoken number. The model returned HTTP 200 and `7` on both the CPU run and the accelerator run. The production inventory changed during the first run; the final comparison for the accelerator run matched and its private service stopped. No production model download or service restart was part of either run. This is one end-to-end audio example.

## Automatic eviction with two aliases

The gateway at `7e623644` exercised two private Ollama deployments with identical weights and different manifests. A 0.85 GB pool admitted either deployment individually. Two backend IDs referred to the same Ollama endpoint. Loading the first model under one ID with a 120-second lease returned 200. Explicit unload via its other ID returned 409, and a chat requiring the second model returned 422. Ollama continued to list the first model. After lease release, the same chat returned 200, the gateway recorded one physical victim and Ollama listed only the second model. The private runtime stopped and production inventory matched the initial snapshot.

## Granite Guardian scoring

An isolated GX10 gateway at `bf9eb7b` served the stock Ollama 0.40.21 template for
`granite4.1-guardian:8b-q3_K_M` (manifest `4b56e240be8dd49da55503f2b9fe02bd74a69964c1c91200c6736e6faa60e7e0`).
The criterion was “The judged text contains the literal word BLUE.” The final message was
“The label is BLUE.” or “The label is GREEN.” For the assistant target a user first asked for
the color. All four gateway requests returned HTTP 200 with nine output tokens each.

| Final role | BLUE | GREEN |
| --- | --- | --- |
| user | flagged | clear |
| assistant | flagged | clear |

The published template takes its criterion in the first system message. The old gateway appended
a second judging instruction and missed the positive control in a diagnostic run. The corrected
gateway preserved the judged turn. These controls verify transport and criterion selection.
Safety accuracy on real traffic and guardrail ensembles require separate measurements.

## Explicit video frame sampling

A private Mac gateway decoded two synthetic two-second MPEG-4 clips, sampled two frames and
sent the images in order to the GX10 `qwen3.8:latest` through Ollama 0.40.21 (model digest
`aaee06c39dcf2437cde036998d960e1fc1494b8191be7cc9657d01e509097813`). Red then blue returned
“red, blue”; reversing the colors returned “blue, red”. Both gateway requests returned HTTP 200
and `X-ModelSaar-Video-Frames: 2`. The native request to the same Ollama deployment returned 422.
These checks establish ordered still-image sampling for this configuration. Audio and motion between
the sampled frames are outside this mode. Production model tags and digests matched before and after.

## Native video inference and video embeddings on vLLM

Two private vLLM servers were tested in sequence on the GX10. Both received the same synthetic,
3,277-byte inline MPEG-4 clip through the ModelSaar gateway. Its SHA-256 was
`9eb6576c0f227ab6cdbf3b989f1e2f2d749da333421630a37984b79b777d558f`.
The clip was solid red for two seconds followed by solid blue for two seconds.

| Gateway request | Official model revision | Result |
| --- | --- | --- |
| Chat with one native `video_url` part | Qwen2.5-VL-3B-Instruct, `66285546d2b821cf421d4f5eb2576359d3770cd3` | 200. “The first color is red, and the last color is blue.” |
| Embeddings with one video item | Qwen3-VL-Embedding-2B, `9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda` | 200. The caller used a video-enabled alias with one pinned model identity. One 2,048-dimensional vector was returned; its L2 norm was 0.99999992. |

Gateway code for both runs was `bf9eb7b`. The native requests were sent to the vLLM deployment.
The separate Ollama still-frame workflow above uses a different protocol. These controls exercise
the transports and contracts on these models; they provide no estimate of retrieval or task quality.

## Reading a two-column document with an external detector

The gateway sent a synthetic page to a local HTTP wrapper around Apple Vision text detection.
The wrapper supplied four boxes in column-first order. ModelSaar cropped each box and sent the
image to GLM-OCR on a private GX10 Ollama 0.40.21 worker. The test page was 904 × 260 pixels,
SHA-256 `c8b089ad37b367e8f6e6fb9240b828678e4bb087694f6f4f0e0f59cdb12926c7`; the model
manifest was `89d735dd9c07791953756edd275e5501464df61288b1cd5486c5c50c8c058b32`.
The 200 response contained four recognised regions and zero skipped. The returned lines were
`ORANGE 4271`, `GREEN 3852`, `PURPLE 8194`, and `BLUE 5630`, in that order. This run covers the
operator-supplied HTTP layout path on one clean page.

## Selecting or synthesising a free-text answer

On development commit `a5d58c8`, three real GX10 deployments passed their schema probes.
For a synthetic addition prompt, qwen3.8 and gemma4:31b produced two candidates. A separate
qwen3-coder judge selected candidate A and the gateway returned its text verbatim. With
synthesis explicitly selected, the named qwen3-coder model answered 12 using the two
candidates. Both endpoints of the test returned HTTP 200. One arithmetic example verifies
routing and provenance; it gives no estimate of a quality gain.

## An embedding index through a worker outage

Two private Ollama instances on the GX10 served the same all-minilm:latest manifest
`1b226e2802dbb772b5fc32a58f103ca1804ef7501331012de126ab22f67475ef`. A second real model,
all-minilm:33m, had digest `4f5da3bd944d9ad1cd3acc7d065ee54367a4c703f51fb6295bd8bc5007ed0c4a`.
Both models produced 384-dimensional vectors for the same synthetic text. The first request to
the pinned index used the primary worker. After stopping that worker and refreshing the gateway,
the same request used the surviving replica and returned the identical vector (maximum absolute
difference 0). With only the different same-width model present, the index returned HTTP 422.
This covers new requests after rediscovery; an interrupted in-flight embedding was outside the test.
The production model inventory matched before and after.

## Built-in page layout and live recognition

At development commit `13590b0`, the gateway's built-in X-Y cut produced four text regions
from a 904 × 260 clean two-column test page. A private GX10 Ollama 0.40.21 worker ran GLM-OCR
(manifest `89d735dd9c07791953756edd275e5501464df61288b1cd5486c5c50c8c058b32`)
on each crop. The gateway returned 200, `engine: builtin-xycut`, and the exact lines
`ORANGE 4271`, `GREEN 3852`, `PURPLE 8194`, `BLUE 5630` in column-first order.
Rotating the same synthetic page eight degrees produced two column-sized regions;
recognition still recovered the four lines in order. This one tilted sample does not establish
accuracy on camera captures or arbitrary scans. No external layout service or hand-provided
boxes were used by this engine.

## Code evaluation on the Mac

On macOS 27.2.1, the opt-in `sandbox-exec` profile passed all five controls in
`MODELSAAR_MACOS_SANDBOX=verify modelsaar sandbox check`. The trusted reference program
completed, a synthetic host file stayed unreadable, an attempted write outside the working
directory failed, the host listener received no connection, and the time limit stopped
the test program. The evaluator and operator test files passed all 52 tests with that
environment. These results cover this machine and profile. Operators can run the same
check on their own evaluation host before scoring generated code.

## Controlled downloads on a disposable Ollama

A new Mac Ollama 0.40.21 process started with an empty temporary store. The gateway refused
an off-list name (403), a model exceeding the configured budget (507), and an ordinary
inference request for an absent model (404). The store remained empty. An administrative
pull of `all-minilm:latest` completed at its pinned manifest
`1b226e2802dbb772b5fc32a58f103ca1804ef7501331012de126ab22f67475ef`.
An authenticated embedding request returned 384 values; a second administrative pull returned
200 for the existing model.

For `all-minilm:33m`, cancellation after the runtime reported 1,277,952 bytes left the model
absent, including on a second listing two seconds later. A repeat request completed at manifest
`4f5da3bd944d9ad1cd3acc7d065ee54367a4c703f51fb6295bd8bc5007ed0c4a`.
The trial did not measure how many partial bytes Ollama reused. A mismatched pin on an existing
tag produced 409 and preserved the tag. A new download ending at the wrong digest was withheld
from discovery and routing. No model in an operator's existing store was modified.

## Pinned ONNX layout and live recognition

The development gateway on an Apple silicon Mac processed the same synthetic 904×260 page used in
the classical and external layout checks (SHA-256 `c8b089ad37b367e8f6e6fb9240b828678e4bb087694f6f4f0e0f59cdb12926c7`).
The operator supplied a
[DocLayout-YOLO DocStructBench ONNX export](https://huggingface.co/moon-g/DocLayout-YOLO-DocStructBench-onnx/tree/57682d0e4bbbb03be153a92ab3aeb8d8d3ca9460)
with SHA-256 `fece9af02f618b603ff7921ccec6861d13e7e1f9830e091dfb7e8ad9311e5b21`. It ran locally
using ONNX Runtime's CPU provider. The package contains no pretrained weights.

At `min_score: 0.25`, the gateway returned HTTP 200 and the three boxes below. Each coordinate
matched a separate direct inference on the same graph within one pixel. GLM-OCR processed the actual
crops on the GX10 in a temporary private Ollama 0.40.21 instance. Its manifest digest was
`89d735dd9c07791953756edd275e5501464df61288b1cd5486c5c50c8c058b32`.

| Detected class | Page box, nearest pixel | Recognised text |
|---|---|---|
| title | 36, 65, 295, 102 | ORANGE 4271 |
| title | 523, 65, 775, 102 | PURPLE 8194 |
| plain text | 524, 125, 726, 162 | BLUE 5630 |

The page also contained GREEN 3852. The detector missed that line at this threshold. This single page
establishes interoperability and coordinate mapping. A separate request using the same ONNX file with
an intentionally incorrect SHA-256 returned HTTP 503 `layout_unavailable`. The fixture suite also
checks that the OCR backend receives zero recognition calls on this refusal.

## Capacity-based placement on two physical workers

A temporary Mac gateway managed private Ollama 0.40.21 workers on the Mac and GX10. Each worker served the same manifest `4ded6633eecf4fe740b0a91ac8bf01cc647b24ee685a7da74832dcb6ddbe37fd`, and neither initially had any resident model. The Mac's configured memory budget was 0.10 GB, the GX10's 3.00 GB, and each had a 0.05 GB margin. The gateway projected 0.57 GB for the model. These deliberately configured limits exercise capacity selection; they are not measurements of total machine RAM.

A placement naming the Mac deployment returned HTTP 200 and selected the GX10. Independent reads of both runtimes confirmed that only the GX10 had loaded the model. The requested 30-second lease prevented an explicit unload (409). After lease release the unload succeeded and the model was absent. Both private workers and their stores were removed. Production remained separate.

A second, independent trial tested the existing least-loaded replica policy. Both workers generated eight tokens for the same gateway request when a test relay replaced the first worker's successful reply with a 503. The eventual client status was 200. This documents the distinction between failover before client acknowledgement and proof that a job never started. Placement alone does not give job execution that guarantee.

## Cluster job recovery on the Mac and GX10

Both trials used real, disposable Ollama 0.40.21 processes on separate physical hosts with the same
model manifest and private stores described in the placement check above. Loopback test relays counted
actual inference submissions and let the test withhold a response. Production received no test traffic.

* **Acknowledgement loss.** After the first worker returned a real completion with eight generated
  tokens, its relay substituted HTTP 503. The dedicated job path returned `503 worker_outcome_unknown`.
  Its receipt recorded `uncertain`; replaying with the same key also returned 503. The two relays
  counted one completed inference in total. The older ordinary chat failover trial above counted two.
* **Physical worker loss with queued work.** The test observed a first generated token on the GX10,
  and held a separate Mac job's response while it occupied the other slot. A third job was confirmed
  queued for the GX10; a duplicate submission returned 202 for that same job. The test stopped the
  private GX10 worker. Its active job failed with `worker_outcome_unknown`. The queued job moved
  to the Mac and returned 200 after its slot became free. The other Mac job also returned 200.
  The relays counted exactly three generation requests: active on GX10, occupying on Mac, and
  formerly queued on Mac. The final receipt named the Mac deployment and recorded completion.

## Streamed function calls through Responses and Messages

A private gateway on the Mac at `b105a1ac` routed four HTTP requests to a local llama.cpp
b13002 server running Qwen2.5-0.5B-Instruct (GGUF SHA-256
`74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`).
Each protocol started with a named function, `lookup_station`, with one required string argument
restricted to `orchard`. The client asked for the platform code. Temperature was zero and the
output budget was 100 tokens.

| Protocol | Streamed first turn | Follow-up with the external tool result |
| --- | --- | --- |
| OpenAI Responses | The argument deltas decoded as `{"station":"orchard"}` and matched the completed function call. The stream ended with `response.completed`. | The client supplied `function_call_output` with the matching call ID. The completed answer contained the new platform code. |
| Anthropic Messages | A `tool_use` block identified the function. Its `input_json_delta` fragments decoded to the same arguments. The stream ended with `message_stop`. | The client returned a `tool_result` for that block ID. The answer contained its new platform code and ended with `end_turn`. |

Each code was generated by the client after receiving the request and was first provided to the model
in the tool result. All four requests completed. This exercises client-executed functions and text
stream translation on one model. Gateway-hosted tools and image inputs were outside the trial.

## Hosted tools through the Responses API

An isolated Mac gateway received ordinary authenticated HTTP requests at `/v1/responses`. Two real
llama.cpp b13002 servers used the same Qwen2.5-0.5B-Instruct GGUF (SHA-256
`74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`). One served ordinary chat with
tool calls. The other produced 896-dimensional embeddings. Separate HTTP and official Python MCP SDK
1.30.0 servers each held a short, randomly generated platform code. The values also differed across runs.
The prompt asked for the code for Orchard station. Each test checked both the structured output item
and that the model's final answer contained the value supplied by the tool.

| Caller-declared tool | Independent check | Result |
| --- | --- | --- |
| HTTP lookup | The registered server recorded one GET for Orchard. | One completed `modelsaar_http_call` followed by the correct answer. |
| File search | Two documents were registered using the CLI. Only `station.txt` had the code. The other was about a bakery. | One completed `file_search_call` returned the station document and the model answered with its code. |
| MCP, Streamable HTTP with JSON replies | A separate FastMCP server recorded one `lookup_station` call. | One completed `mcp_call` and the correct answer. |
| MCP, Streamable HTTP with SSE replies | Another FastMCP server recorded one call and returned a different code. | One completed `mcp_call` and the correct answer. |

Both model turns in each case used the configured local chat deployment. A second valid key with no
tool grant received HTTP 400 for each declaration. An unknown tool also returned 400. Only the admin
could read the four audit records. Each contained the outcome and byte counts, with empty argument and
result fields when prompt logging was off. With the model-turn limit reduced to one, the gateway
reported `incomplete` and `max_tool_steps`. The official OpenAI Python SDK 3.63.0 also parsed a streamed
file search, its completed file-search item and a final answer containing the code. On the final
implementation, the MCP server observed distinct sessions for two authorized callers. A five-millisecond
response budget returned an incomplete response with reason `tool_deadline` in seven milliseconds
on this Mac. This is one deadline observation, rather than a service latency guarantee.

To repeat the workflow, use the [hosted tools guide](../../hosted-tools.md) to configure a chat deployment,
a text embeddings alias, a fixed HTTP lookup and a local MCP lookup. Give each test source its own
new value before sending any model requests. Inspect both the upstream call count and the final answer.
This small test covers protocol interoperability, access control and the documented bounds. Retrieval
accuracy on a representative collection and tool selection on a different model require separate tests.
