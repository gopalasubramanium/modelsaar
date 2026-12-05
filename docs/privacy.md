# Privacy and security

ModelSaar implements security as product behaviour. Defaults, what they guarantee, and what they
cannot.

## Defaults

| control | default | where |
|---|---|---|
| Bind address | `127.0.0.1` (loopback). Non-loopback requires `security.allow_lan: true` explicitly; config load fails otherwise | `server.host`, `security.allow_lan` |
| Authentication | Generated inference key(s) and a separate admin key (mode 600). No default/universal key exists | `keys/api_keys`, `keys/admin_key` |
| Admin vs inference authority | `/admin/*` requires the admin key; an inference key is rejected (403). The admin key is also accepted on inference routes (one-way separation): keep it on the host only | `security.py` |
| Execution locality | `local_only`: only deployments with locality `local` are eligible or advertised. Ollama cloud-forwarded models (`remote_model`/`remote_host`, `:cloud` names) are classified `remote` with the evidence recorded; generic endpoints carry the operator's declaration as a stated trust assumption | `security.locality_mode` |
| Admin console | `/admin/ui` is a static page; its data endpoints need the admin key in a header (no cookie, key kept in the browser tab only). Shows routing metadata only; secrets and URL credentials/query values in the configuration are not sent to the browser; a short allowlist of routing settings can be changed, nothing else ([admin console](admin-console.md)) | `admin_console.py` |
| Backend destinations | Adapters only build paths relative to the configured `base_url`; absolute or protocol-relative paths raise; redirects are not followed; hosts are allow-listed | `adapters/base.py` |
| Remote media | Never fetched. Requests with `http(s)` image URLs are rejected with a remedy (send `data:` URLs) | `security.fetch_remote_media: false` |
| Prompt logging | Off. Decision records hold metadata only (task labels, token counts, capability flags) plus at most a short redacted upstream error excerpt (≤200 chars) when a backend fails. Error messages are redacted for key-like strings | `security.log_prompts`, `security.redact` |
| Caches | No response cache, no prompt-derived cache. Affinity is scoped per caller and holds only a deployment id | `routing/affinity.py` |
| Stored responses (0.2, opt-in) | Off. With `protocols.responses_store.enabled: true`, a Responses request sent with `store: true` is kept in the state database — the finished response and that turn's input, scoped to the calling key, until `ttl_s` expires or `DELETE /v1/responses/{id}`. This is the one place where the gateway keeps prompts and answers at rest (`docs/protocols.md`) | `protocols.responses_store` |
| Conversations (after 0.2.0, opt-in) | Off. With `protocols.conversations.enabled: true` (which needs the response store), the items of a conversation — prompts, answers, tool arguments and results — are kept in the state database, scoped to the calling key, until `ttl_s` after the last write or until deleted (`DELETE /v1/conversations/{id}`). Another key gets `404` (`docs/protocols.md`) | `protocols.conversations` |
| Hosted tools (after 0.2.0, opt-in) | Off. With `hosted_tools.enabled: true` the gateway may, on a model's request, connect to the tool endpoints the operator declared — fixed HTTP calls on `hosted_tools.allowed_hosts` and MCP servers on loopback addresses — for keys that are allowed that tool, and nowhere else; redirects are not followed and a request cannot supply an address. At rest: documents the administrator registered for `file_search` and their vectors (until removed); tool results inside stored responses and conversations (their TTLs); an admin-only audit of every call — metadata always, arguments and results only with `security.log_prompts`. Tool credentials are read from the environment and stored nowhere. Tool output is data: it is passed to the model and never acted on by the gateway (`docs/hosted-tools.md`) | `hosted_tools` |
| Runtime observations (after 0.2.0) | The state DB keeps, per deployment fingerprint, the last memory figures and served context the runtime reported (bytes, a context length, a timestamp) and the token-estimate calibration ratio from the operator's probe. Numbers about models; no request content | `routing/router.py` |
| Telemetry | None. `security.telemetry_opt_in` exists for future opt-in features; nothing is sent anywhere | |
| Learning from outcomes (0.2, opt-in) | Off: nothing is recorded. With `learning.enabled: true` the state database records request id, deployment id and fingerprint, task label, one boolean, a source tag and a timestamp — no prompt, answer, tool argument or caller identity; `retention_days` bounds it and `modelsaar learn purge` deletes it. Nothing is sent anywhere (`docs/cascades-and-learning.md`) | `learning` |
| Request size | 32 MiB limit; unknown fields rejected rather than forwarded | `server.max_request_bytes` |
| Untrusted content | Prompts, tool outputs, model cards and classifier output are data. Classifier output is schema-validated against a closed label set and can only refine a task label | `routing/classifier.py` |
| Payload-bearing operations | Nothing derived from a request leaves the gateway before policy filtering. Tokenizer counts (`/tokenize`) are requested only from deployments that already passed locality, enablement, health and capability filters; the optional classifier must be a local deployment unless `routing.classifier.allow_remote` **and** `security.locality_mode: allow_remote` are both set. Unknown content part types (`audio_url`, `video_url`, `file`, …) are rejected with `400 unsupported_content_type` before any dispatch | `routing/router.py`, `protocol/openai.py` |
| Code execution | The gateway never executes model-generated commands. The evaluation harness runs *model-written Python* only inside bubblewrap (Linux; input allowlist: the Python runtime and system libraries, nothing else from the host), `sandbox-exec` (macOS; deny-by-default profile with runtime read roots) or a `--network none --read-only` Docker container with CPU/memory/output/time limits; a synthetic host file outside the work directory is tested to be unreadable. When none is available the task is **skipped**. There is no unsandboxed fallback and no flag to enable one. Limit: the sandbox does not protect the evaluator process from model code that targets it directly | `evaluation/sandbox.py` |
| Dependencies | Five pinned-range runtime deps; CI runs `pip-audit` and secret scanning; workflow permissions are read-only | `.github/workflows/ci.yml` |

## LAN exposure

Set `server.host: 0.0.0.0` **and** `security.allow_lan: true`. Keys then travel over plain HTTP:
terminate TLS in front (Caddy/nginx) or use a trusted private tunnel (Tailscale/WireGuard). Rotate
keys with `modelsaar keys rotate`. The admin key should never leave the host. `modelsaar keys ensure`
creates missing key files (idempotent, never rotates) and is what the container runs before `serve`.

## File handling

`client-config --apply` keeps the target file's permission bits (a `0600` file stays `0600`; new files
are created `0600` because the snippet carries the gateway key), writes temp files and backups private
from creation and never reuses a backup name. `modelsaar uninstall` removes only the files ModelSaar
created (config and its backups, its key files, its state database), refuses symlinked `keys/`/`state/`
boundaries and leaves anything else in place.

## Offline operation — scope of the claim

What was tested: with the fake backend on loopback and `locality_mode: local_only`, no request,
classification or telemetry leaves the host; cloud aliases are excluded even when requested
explicitly (`tests/test_acceptance.py::test_local_only_blocks_cloud_even_when_explicit`,
`test_prompt_injection_cannot_change_routing`); a remote-labelled backend with a `/tokenize` endpoint
receives zero bytes of message text (`tests/test_hardening_2026_10_11.py::test_local_only_sends_no_message_text_to_remote_tokenizer`).

What the gateway cannot prove: that an opaque backend is truly local. A localhost address can be a
proxy; Ollama can forward `:cloud` models. ModelSaar records the evidence it has (`locality_evidence`
in `/admin/status`) and treats operator declarations as trust assumptions.

What is outside the gateway: client tools (web search, browsers, code execution), auxiliary models
(Open WebUI task model, OpenClaw utility model, Hermes compression model) and unrelated applications
have their own network behaviour. Changing the main model endpoint does not make a whole application
offline. To check: run `modelsaar serve` and the client with outbound network blocked (macOS: a
firewall rule or Little Snitch; Linux: `unshare -n` / nftables) and confirm the client still
completes a chat through the gateway.

## Reporting

See [SECURITY.md](../SECURITY.md).
