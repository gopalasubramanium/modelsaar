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
