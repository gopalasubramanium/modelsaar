# Managed model lifecycle (opt-in)

By default ModelSaar cooperates with inference servers that the user manages: it observes what is loaded
and never loads, unloads or downloads anything. This page describes the **optional** managed mode. It
exists for operators who want to preload a model before a session, or free memory explicitly, through the
gateway's own admission rules instead of talking to the runtime behind its back.

```yaml
backends:
  - id: ollama
    type: ollama
    base_url: http://127.0.0.1:11434
    resource_pool: gpu
    lifecycle:
      managed: true        # default false: without this the gateway refuses every lifecycle operation (403)
      keep_alive_s: 1800   # keep_alive sent with an explicit load (omit = the runtime's default)
      load_timeout_s: 300
      max_lease_s: 3600
```

```
modelsaar lifecycle status
modelsaar lifecycle load ollama/qwen3.8:latest --hold 900   # load, and hold a 15-minute lease
modelsaar lifecycle unload ollama/qwen3.8:latest
modelsaar lifecycle release lease_ab12cd34ef56
```

The CLI talks to the running gateway (`GET /admin/lifecycle`, `POST /admin/lifecycle/{load,unload,release}`,
admin key). There is no automatic eviction, no background unloading and no model download: every operation
is an explicit administrator action on an explicitly managed backend.

## Rules

| rule | behaviour |
|---|---|
| explicit scope | only backends with `lifecycle.managed: true`; anything else → `403 backend_not_managed`, nothing is sent to the runtime |
| locks | one lifecycle operation at a time per deployment; a concurrent load/unload waits for the running one |
| implicit leases | a deployment with an in-flight **or uncertain** reservation is never unloaded → `409 deployment_busy`. There is no force option |
| explicit leases | `load … --hold N` records a lease (bounded by `max_lease_s`) and sends `keep_alive ≥ N`; while it is live, unload → `409 deployment_leased`; `release` or expiry ends it |
| no race with dispatch | during an unload the deployment is *draining*: admission admits no new request for it (the request is refused with the reason, not queued behind the unload) |
| budgets | a load passes the same atomic admission as an inference request (slots, pool `memory_gb`); a load that does not fit → `503 admission_rejected`. It never evicts another model |
| observation | residency is re-read from the runtime after every operation; the answer reports `loaded_observed` |

What a lease does **not** do: it cannot stop the runtime's own keep-alive expiry, an `ollama stop` typed by
someone else, or another client that talks to the runtime directly. The runtime stays authoritative.

## Runtimes

| backend path | load | unload | how |
|---|---|---|---|
| Ollama | yes (generative models) | yes | the documented prompt-less `POST /api/generate` (`keep_alive: 0` unloads). No prompt text is sent |
| llama-swap (detected by `GET /running` on an `openai_compatible` backend) | no — llama-swap starts a model on its first request | yes, per model (`POST /api/models/unload/<model>`) | residency comes from `/running`, so routing sees which model is up and swap costs are visible in ranking and in the pool's memory accounting |
| vLLM, llama.cpp, other OpenAI-compatible servers | no | no | `501 lifecycle_unsupported` |

### Composing with llama-swap

Point an `openai_compatible` backend at llama-swap's `/v1` and declare its models (context lengths are not
discoverable through the proxy). Give the backend a `resource_pool` with `max_concurrent: 1` when llama-swap
runs one model at a time, so the gateway queues instead of forcing swaps mid-stream. With `/running`
observed, the router's residency preference keeps a conversation on the model that is already up; set
`lifecycle.managed: true` only if the gateway should also be allowed to unload a model on request.

## Evidence

`tests/test_lifecycle.py` (10 cases, real HTTP, fixture backends emulating Ollama's `/api/generate`
load/unload and llama-swap's `/running` and unload): unmanaged refusal, load/unload, lease block/expiry/
release, active-model protection, draining, memory-budget refusal, serialised concurrent operations, the
CLI, llama-swap residency and per-model unload. On the GX10, real Ollama protected a leased model
from unload, and llama-swap v279 started a real llama.cpp model on demand and confirmed its unload.
[Live evidence](live-runs/2026-12-05-gateway-capabilities/README.md).
