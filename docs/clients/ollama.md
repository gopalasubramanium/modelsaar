# Ollama runtime: operator `keep_alive` (WO 3.1)

Ollama is a backend runtime here, not a client. This page records the Ollama facts that the operator setting
`keep_alive_s` rests on, the path ModelSaar uses, and why. Test status: fixture tests against
`modelsaar.testing.fakebackend` (`tests/test_keep_alive.py`). A real Ollama run, and a real client run through
ModelSaar with this setting, are **NOT RUN**.

## Sources (checked 2026-12-07)

* <https://github.com/ollama/ollama/blob/main/docs/api/openai-compatibility.mdx>: the OpenAI compatibility page.
  Its list of supported request fields for `/v1/chat/completions` does not include `keep_alive`. The page was
  read; a real Ollama run is NOT RUN. <!-- claim: E03 -->
* <https://github.com/ollama/ollama/blob/main/docs/faq.mdx>: the FAQ documents `keep_alive` on the native
  `/api/generate` and `/api/chat` requests (a duration such as `"10m"`, a number of seconds, a negative value to
  keep the model loaded, `0` to unload) and preloading or unloading with a prompt-less `/api/generate`.
* <https://github.com/ollama/ollama/blob/main/api/types.go>: `ChatRequest` has a `KeepAlive` field
  (`json:"keep_alive"`); this is the native request type.

## Which path ModelSaar uses, and why

* Inference goes to Ollama's OpenAI-compatible `/v1/chat/completions`, unchanged. <!-- claim: F07 -->
* The OpenAI compatibility page does not list `keep_alive` for `/v1/chat/completions`. That this endpoint ignores
  the field is an **inference** from the published supported-field list, not something observed here; a real
  Ollama run is NOT RUN. So ModelSaar never puts `keep_alive` into the chat request. <!-- claim: E03 -->
* Instead, as the work order's fallback requires, the configured value is applied with the documented native
  lifecycle call **after** the answer: a prompt-less `POST /api/generate` with `{"model": …, "stream": false,
  "keep_alive": "<N>s"}`. It is the same request an explicit `modelsaar lifecycle load` sends, and it carries no
  prompt or answer text.
* That request **loads** a model that is not resident: the FAQ documents it as the way to preload, and Ollama
  documents no "refresh only if loaded" request. So the refresh is a managed lifecycle operation, guarded below.

## Configuration

```yaml
backends:
  - id: ollama
    type: ollama
    base_url: http://127.0.0.1:11434
    lifecycle:
      managed: true           # required for keep_alive_s
    keep_alive_s: 1800        # keep each generative model loaded 30 minutes after a chat answer
deployments:
  - backend: ollama
    model: qwen3:8b
    keep_alive_s: 300         # this deployment only: 5 minutes
```

* Whole seconds from 1 to 604800 (7 days). `0`, negative numbers, fractions, booleans and strings such as `"5m"`
  are configuration errors. Use the explicit `modelsaar lifecycle unload` (managed backends) to unload.
* Precedence: `deployments[].keep_alive_s`, else `backends[].keep_alive_s`, else nothing. With neither set, no
  native call is made and the runtime's own default applies (Ollama documents 5 minutes, `OLLAMA_KEEP_ALIVE`).
* Managed Ollama backends only. The setting is a configuration error on a `type: openai_compatible` backend and
  on an Ollama backend without `lifecycle.managed: true`, and so is a `deployments[]` entry with `keep_alive_s` that
  names such a backend or an unconfigured one. Reason: the gateway loads models only on managed backends
  ([lifecycle](../lifecycle.md)), and this call can load one.
* It is separate from `lifecycle.keep_alive_s`, which only applies to explicit loads. It does not change the
  deployment fingerprint.

## When the call is made

* After a chat answer with HTTP status 200 (non-streamed), or when a streamed answer with status 200 is closed.
  A failed answer sends nothing.
* Only for generative deployments. Embeddings and other roles never trigger it.
* Every chat through the Ollama adapter counts: client chat in any of the gateway's protocols, pipelines, probes
  and the classifier. `/v1/decisions` is unchanged: it refuses `keep_alive` and sends nothing to a model.
* In the background. The client's answer never waits for the call, and a skip or a failure never changes the
  answer.

## Safety

* **Client values are refused.** A client's `keep_alive` in a chat request is still refused with HTTP 400
  ("unsupported request field(s)"), whether or not the operator set a value. Nothing is forwarded.
* **Guarded, in this order; any failed check skips the refresh** (outcome code in brackets):
  1. the backend is managed, checked again at run time (`skipped_unmanaged`);
  2. no load or unload holds the physical model's lifecycle lock (`skipped_lifecycle_operation`) and no name of
     the model is draining for an unload (`skipped_draining`);
  3. under that lock (taken without waiting, right after the check, so no unload can start meanwhile), a
     residency listing read from the runtime now (`/api/ps`, bounded to 10 s) shows the model resident
     (`skipped_not_resident`, or `skipped_residency_unknown` when the listing fails);
  4. a reservation is available at once (`Admission.try_acquire`): a free backend and pool slot with nobody queued
     for it (`skipped_no_free_slot`), the pool's memory budget (`skipped_memory_budget`), no open circuit
     (`skipped_circuit_open`), no drain (`skipped_draining`). It never queues and never evicts another model.
* Only then is the call sent, under the lock and the reservation (`sent`, `sent_lease`, or `failed_<kind>`). The
  reservation is released afterwards without changing the least-recently-used time, so a refresh never changes
  which model automatic eviction picks. A later unload waits for the lock, and its `keep_alive: 0` is the last
  request.
* **Remaining window, stated plainly.** Between the residency listing and the call (one local round trip), the
  runtime's own expiry, an `ollama stop` or another client could unload the model; the call would then load it
  again. Even then it is inside a held reservation, so the pool's slots and memory budget count it; it is not a
  load outside pool accounting. The runtime documents no request that closes this window.
* **Leases are never shortened.** The value sent is the larger of the configured seconds and the longest
  remaining explicit lease on any name of the model.
* **No change to eviction.** Automatic eviction and its idle rules are unchanged.
* **Value-free records.** Each outcome is logged with the deployment id and the outcome code only, for example
  `keep_alive for ollama/qwen3:8b: sent` (debug) or `keep_alive for ollama/qwen3:8b: failed_connect` (warning),
  and counted in `GET /admin/lifecycle` under `keep_alive_refresh` (`counts` per code, and the last 50 as
  `{at, deployment, outcome}`). No prompt, answer or upstream error text. It is not added to decision records,
  exports or the lifecycle `history`.
* **Without the guard, nothing is sent.** An Ollama adapter whose lifecycle guard is not installed skips the
  refresh (`skipped_no_guard`).
* One limitation: a model loaded explicitly with a longer `lifecycle.keep_alive_s` and no lease gets the configured
  `keep_alive_s` after its next chat, which can be shorter. Use a lease (`load --hold N`) to keep it longer.

## Design correction (WO 3.1, attempt 1)

The first implementation in this attempt allowed `keep_alive_s` on any Ollama backend and sent the call after
the answer with only the drain and lock checks. Independent review found that the call can load a model that is
no longer resident, outside admission (no slot, not counted against the pool's memory budget), on backends where
the gateway promises never to load anything. The orchestrator chose to require `lifecycle.managed: true` and to
send only after a fresh residency check and a non-blocking, non-evicting reservation, skipping otherwise. That
decision supersedes the earlier "no managed needed" choice.

## Evidence

* `$V/bin/pytest -rs -k keep_alive`: fixture tests only (see `docs/progress.md` for the exact output).
* A real Ollama run and a real client run are NOT RUN.
