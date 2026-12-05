# One busy pool and one free pool

A private ModelSaar gateway on macOS used two real endpoints. One was Qwen3.6-fast on a Linux GX10 running Ollama. The other was SmolLM2-135M-Instruct Q8_0 served by llama.cpp on the Mac CPU. Each had one inference slot. Both answered a direct request before the concurrency check. An explicit generation occupied the GX10 while an automatic request asked for a color. The recorded operator quality priors were 0.90 and 0.86, respectively. These are test inputs.

| Request | 0.3.0 routing | Candidate at `52e8001` |
| --- | --- | --- |
| Idle, automatic | GX10 answered | GX10 answered |
| GX10 busy, automatic | HTTP 503 after 1,004 ms | Mac answered in 17 ms |
| GX10 busy, explicitly requested, 60 ms queue allowance | — | HTTP 503 after 64 ms, `wait_budget_exceeded` |
| Automatic, estimated latency target 1 ms, reject on miss | — | HTTP 503, `latency_budget_unmeetable` |

The baseline used the released selection policy and a one-second pool queue timeout. The candidate used `routing.load.mode: prefer`, a 120 ms request wait limit for automatic routing and `allow_cold: true` for this known-running external llama.cpp process. The request and model settings were otherwise matched. Client elapsed time includes response overhead. The background request occupied the slot successfully and reached its output-token limit. These are individual observations under synthetic contention. The test measures availability on this pair of hosts. It does not measure comparative model quality or population latency.

The [recorded responses](requests.json) include only synthetic output and decision IDs.
