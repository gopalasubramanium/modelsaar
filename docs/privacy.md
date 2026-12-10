# Privacy and security

ModelSaar implements security as product behaviour. Defaults, what they guarantee, and what they
cannot.

## Defaults

| control | default | where |
|---|---|---|
| Bind address | `127.0.0.1` (loopback). Non-loopback requires `security.allow_lan: true` explicitly; config load fails otherwise | `server.host`, `security.allow_lan` |
| Authentication | Generated inference key(s) and a separate admin key (mode 600). No default/universal key exists | `keys/api_keys`, `keys/admin_key` |
| Admin vs inference authority | `/admin/*` requires the admin key; an inference key is rejected (403). The admin key is also accepted on inference routes (one-way separation): keep it on the host only | `security.py` |
| Execution locality | `local_only`: only deployments with locality `local` are eligible or advertised. A backend declared `locality: remote` is not contacted at all. Ollama cloud-forwarded models (`remote_model`/`remote_host`, `:cloud` names) are classified `remote` with the evidence recorded; generic endpoints carry the operator's declaration as a stated trust assumption | `security.locality_mode` |
| Cloud burst (opt-in) | Off: `local_only` is the default, and outside burst mode a backend declared `locality: cloud` is refused when the configuration loads. With `security.locality_mode: local_first_burst` and a `burst:` section, a request may go to an allow-listed cloud provider only when every local candidate is hard-ineligible or over its time budget, or the alias names no local or remote member; any other local candidate keeps it local ([below](#local-first-cloud-burst-opt-in)); hard caps, optional redaction and per-dispatch credential handling apply. The evidence is loopback fixtures only; use with a real cloud provider is NOT RUN <!-- claim: CB01 --> <!-- claim: CB02 --> <!-- claim: CB07 --> | `security.locality_mode`, `burst` |
| Admin console | `/admin/ui` is a static page; its data endpoints need the admin key in a header (no cookie, key kept in the browser tab only). Shows routing metadata only; secrets and URL credentials/query values in the configuration are not sent to the browser; a short allowlist of routing settings can be changed, nothing else ([admin console](admin-console.md)) | `admin_console.py` |
| Backend destinations | Adapters only build paths relative to the configured `base_url`; absolute or protocol-relative paths raise; redirects are not followed; hosts are allow-listed | `adapters/base.py` |
| Remote media | Never fetched. Requests with `http(s)` image URLs are rejected with a remedy (send `data:` URLs) | `security.fetch_remote_media: false` |
| Prompt logging | Off. Decision records hold metadata only (task labels, token counts, capability flags) plus at most a short redacted upstream error excerpt (≤200 chars) when a backend fails. Error messages are redacted for key-like strings | `security.log_prompts`, `security.redact` |
| Caller pseudonym in decision records (since WO 5.2) | Each decision record of a request made with a key holds `caller_hash`: a domain-separated SHA-256 of the key's SHA-256 digest, with no per-installation secret. It is stable per key and links that key's requests until the key is rotated. The key, its digest and the 12-character caller id are not stored. Loopback-trusted requests and records written before WO 5.2 have none ([below](#audit-export-and-the-caller-pseudonym)) | `security.audit_caller_hash`, `observability.retention_days` |
| Caches | No response cache, no prompt-derived cache. Affinity is scoped per caller and holds only a deployment id | `routing/affinity.py` |
| Stored responses (0.2, opt-in) | Off. With `protocols.responses_store.enabled: true`, a Responses request sent with `store: true` is kept in the state database — the finished response and that turn's input, scoped to the calling key, until `ttl_s` expires or `DELETE /v1/responses/{id}`. Conversations can also retain content when separately enabled (`docs/protocols.md`) | `protocols.responses_store` |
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

## Outbound paths under `local_only`

Every path on which the gateway sends something to another host, and what keeps it on local deployments
under `security.locality_mode: local_only` (the default). All evidence is fixture evidence: fake
backends on loopback, either *declared* `locality: remote` or listing models that Ollama forwards to the
cloud (`remote_model`). Every outbound HTTP request of the gateway process is observed in the control-plane
tests, and non-loopback destinations are refused by the fixture. No real remote host was contacted.
Tests marked new were added in WO 1.5; each fails when its guard is removed (mutation check recorded
in `docs/progress.md`).

| path | enforcing code | test node id |
|---|---|---|
| Inference: chat completions, aliases, explicit ids, load-aware moves, free-text ensembles | `routing/eligibility.py` `filter_deployments` (locality is a hard exclusion); `routing/router.py` `usable_generative`, `models_listing` | `tests/test_acceptance.py::test_local_only_blocks_cloud_even_when_explicit`, `tests/test_acceptance.py::test_models_lists_only_advertisable_aliases_and_local_deployments`, `tests/test_load_aware_routing.py::test_capability_privacy_and_residency_are_not_overridden`, `tests/test_free_text_ensemble.py::test_local_only_never_dispatches_to_a_remote_candidate_or_synthesizer` |
| Inference: Responses, Messages, embeddings, decisions, guardrails, vote | the same `filter_deployments`, reached through `route_chat`, `route_embeddings`, `route_decisions` and `route_role` | new: `tests/test_locality_paths.py::test_local_only_refuses_a_remote_deployment_on_every_routed_endpoint[responses]`, `[messages]`, `[embeddings]`, `[decisions]`, `[guardrails]`, `[vote]` |
| Tokenizer counts (`/tokenize`) | `routing/router.py`: counts are asked only of deployments that passed every other filter | `tests/test_hardening_2026_10_11.py::test_local_only_sends_no_message_text_to_remote_tokenizer` |
| Classifier | `routing/router.py` `_classifier_deployment` (local unless `routing.classifier.allow_remote` and `allow_remote` are both set) | `tests/test_hardening_2026_10_11.py::test_classifier_requires_local_deployment_under_local_only` |
| Probes: `/admin/probe` and `modelsaar probe --offline` | `server.py` `admin_probe`; `cli.py` `_probe_offline` | new: `tests/test_locality_paths.py::test_local_only_admin_probe_refuses_a_remote_deployment`, `tests/test_locality_paths.py::test_local_only_offline_cli_probe_skips_a_remote_deployment` |
| Probes: `modelsaar probe` through a running gateway; the evaluation harness's probe pass | `cli.py` `_probe_via_gateway` filter, then `server.py` `admin_probe`; `evaluation/harness.py` `probe_all` filter | new: `tests/test_locality_paths.py::test_local_only_cli_probe_through_the_gateway_never_asks_for_a_remote_deployment`, `tests/test_locality_paths.py::test_local_only_evaluation_probe_pass_skips_remote_deployments` |
| Judges: free-text ensemble judges; `modelsaar judge`; evaluation targets | `filter_deployments` (judges are routed requests; `modelsaar judge` calls the gateway with an explicit id); `evaluation/harness.py` `EvalRun.deployments` | `tests/test_free_text_ensemble.py::test_local_only_never_dispatches_to_a_remote_candidate_or_synthesizer`; new: `tests/test_locality_paths.py::test_local_only_judge_run_cannot_use_a_remote_judge`, `tests/test_locality_paths.py::test_local_only_evaluation_lists_only_local_deployments` |
| Layout service (OCR `layout: true`) | `server.py` `ocr_endpoint`: a service declared remote is refused; the `builtin` and `onnx` engines make no network call | `tests/test_ocr_layout.py::test_a_remote_layout_service_is_refused_under_local_only` |
| OCR recognition | `routing/router.py` `route_role` → `filter_deployments` | new: `tests/test_locality_paths.py::test_local_only_refuses_a_remote_deployment_on_every_routed_endpoint[ocr]` |
| Hosted tools: model turns of the tool loop | `server.py` `_hosted_loop` → `_chat_core` → `route_chat` → `filter_deployments` | new: `tests/test_locality_paths.py::test_local_only_hosted_tool_loop_never_runs_on_a_remote_deployment` |
| Hosted tools: tool endpoints | `config.py` `McpTool` (loopback only); `Config` validation: under `local_only` every `http` tool URL must be a loopback address, or the configuration is refused (WO 1.5 fix); `HostedToolsConfig` (every URL on `hosted_tools.allowed_hosts`); `hosted_tools.py` (no redirects, proxy variables ignored) | new: `tests/test_locality_paths.py::test_local_only_hosted_http_tool_targets_stay_on_loopback` (every outbound request observed; a non-loopback `http` tool is refused under `local_only` and accepted under `allow_remote`); `tests/test_hosted_tools.py::test_configuration_rejects_everything_off_the_allowlist`, `tests/test_hosted_tools.py::test_redirects_are_never_followed_and_tool_failures_go_to_the_model_as_data` |
| Remote media | `routing/eligibility.py` (remote image URL is a hard exclusion while `fetch_remote_media` is false); the gateway has no media-fetch code; other URL part types are refused | `tests/test_acceptance.py::test_remote_image_url_rejected_not_fetched`, `tests/test_hardening_2026_10_11.py::test_unsupported_content_part_types_rejected_before_any_dispatch`; new: `tests/test_locality_paths.py::test_local_only_remote_image_url_is_neither_fetched_nor_forwarded` |
| Model pulls | `pulls.py` `_guard`: a backend declared remote is refused under `local_only` (`422 locality`, WO 1.5 fix), before anything is sent; otherwise admin only, `lifecycle.managed`, `allow_pull` and an exact-name allowlist, sent to the backend's own runtime | new: `tests/test_locality_paths.py::test_local_only_refuses_a_model_pull_on_a_remote_backend` (every outbound request observed); `tests/test_model_pull.py::test_off_by_default_admin_only_and_never_from_inference` |
| Discovery, health and residency | `routing/router.py` `not_contacted`: under `local_only` a backend declared remote is never contacted (no discovery, health or residency request; WO 1.5 fix). Its configured deployments are listed unhealthy and remote, so a request naming one is refused with its locality reason. For every other backend, `adapters/base.py`: hosts on `security.allowed_backend_hosts`, relative paths only, redirects not followed | new: `tests/test_locality_paths.py::test_local_only_never_contacts_a_backend_declared_remote` (every outbound request observed); `tests/test_acceptance.py::test_backend_host_allowlist_enforced` |

## Local-first cloud burst (opt-in)

`local_only` is the default, and nothing is sent to a cloud provider unless the operator sets
`security.locality_mode: local_first_burst` and adds a `burst:` section. Under `local_only` and `allow_remote` a
backend declared `locality: cloud` is refused when the configuration loads, and a configuration that does not set
burst mode loads exactly as before. <!-- claim: CB01 -->

* **Configuration.** The `burst:` section lists the allowed providers with their hosts, a credential *reference*
  per provider (an environment-variable name or a file path; an inline secret is refused), a price per million
  input and output tokens for each cloud model, and three required hard caps: `daily_spend_cap`,
  `monthly_spend_cap` and `daily_request_cap`. A cloud host off the allow-list, a missing cap or a `burst:`
  section outside burst mode is refused when the configuration loads. <!-- claim: CB01 -->
* **When a request may go to the cloud.** Only after the local check recorded in the decision: every local
  candidate of the requested alias is hard-ineligible (a required capability `unsupported` or `unknown`, or too
  little context) or cannot answer within the request's remaining time budget by a measured estimate or an
  admission wait that reached it, or the alias names no local or remote member. Any local candidate that qualifies, or that is excluded for
  another reason (health, memory admission, a disabled deployment), keeps the request local; an unmeasured
  estimate does not count. Only that alias's own cloud members are considered, each needing every required
  capability `supported`. A request naming a cloud deployment id directly is refused with a 422. Tool follow-ups,
  continuations and pinned sessions never go to the cloud, and a request already dispatched locally never
  escalates after it fails. A cloud backend is not contacted for discovery, health
  checks or `modelsaar doctor`. See [routing](routing.md#cloud-escalation-local_first_burst-opt-in).
  <!-- claim: CB02 -->
* **Hard caps.** Before a cloud dispatch the gateway reserves the request's maximum cost and one request in the
  state database, atomically, so concurrent requests cannot exceed a cap; the reported usage then replaces the
  reservation, and missing usage leaves it standing. When a cap would be exceeded and nothing else qualifies, the
  answer is `422 burst_cap_exhausted`, naming the cap, its use and its reset time (UTC). <!-- claim: CB03 -->
* **Optional redaction** (`burst.pii_redaction`, default `off`). `builtin` replaces email addresses, phone numbers,
  payment-card numbers (Luhn-checked) and IBANs (mod-97-checked) in the text sent to a cloud deployment;
  `engine` uses a pluggable engine from the optional `pii` extra, which the core package never imports. Local
  requests are never redacted. Decision records keep only the mode and the counts per entity type, never the
  matched text. Tool definitions and schemas pass unchanged, and images are never dropped. With
  `require_redaction: true`, a missing engine, an engine error or a part that cannot be redacted (an image,
  audio, video) is refused with `422 redaction_unavailable`, and nothing is sent. <!-- claim: CB04 -->
* **Limits of redaction.** `builtin` looks only for those four kinds of value; names, postal addresses and other
  personal data are sent as written. Detection beyond the four tested kinds, and the Presidio-based engine
  itself (tested only through a fake engine module), are NOT RUN. <!-- claim: CB08 -->
* **Dispatch.** Only through the OpenAI-compatible adapter, and only to a host on that provider's allow-list. The
  credential is read from its reference for each dispatch, sent only as that request's `Authorization` header and
  stored nowhere; a missing or unusable credential is refused with a 422 before anything is sent. The exact
  value is removed from upstream error bodies, the gateway's own log lines and the `httpx`/`httpcore` log
  records. A redirect is not followed: the answer is `502 upstream_redirect_refused`, and only the target host is
  recorded. <!-- claim: CB05 -->
* **What is recorded and shown.** In burst mode every decision record keeps `escalated_to_cloud`, the escalation
  reason, the local classification, the redaction counts and the cap use, never prompt or completion text, and
  every chat answer carries `X-ModelSaar-Escalated-To-Cloud: true` or `false`. The admin console,
  `modelsaar status` and `modelsaar decisions` show the escalation, its reason, the redaction counts and cap use
  against each limit; caps change only in the configuration file. <!-- claim: CB06 -->
* **Evidence.** Every statement above rests on fixture tests: a fake backend declared `locality: cloud` on
  loopback, with a synthetic credential. Use with a real cloud provider (real credentials, TLS to a real host, a
  provider's own answers, usage reports and billing) is NOT RUN. Known limits: a successful cloud answer is
  relayed as the provider sent it, and `httpcore`'s DEBUG trace can print a redirect's path and query (not the
  credential). <!-- claim: CB07 -->

## Audit export and the caller pseudonym

`modelsaar audit export` (or `GET /admin/audit/export`, admin key only) writes the retained decision records as a
hash-chained JSON Lines or CSV file plus a manifest ([specification](audit-export.md)). Each record is reduced to an
allow-list of 32 metadata fields. Prompt, completion, tool and reasoning content, media, session ids, the `user`
field, upstream error text and unknown record keys are never exported. A requested model name that is not a
configured name is exported only as its SHA-256. Canary strings sent in each of those places are absent from every
byte of the data file and the manifest in `tests/test_audit_export.py` (fixture requests only).

* **What is captured.** From WO 5.2, the decision record of a request made with a key holds `caller_hash`. The value is
  `sha256("modelsaar.audit.caller.v1" || 0x00 || sha256-hex(key))`. It is computed when the key is checked and kept
  only for that request; overlapping requests from different keys cannot exchange it (tested). The raw key, the
  key's full digest and the 12-character caller id that scopes affinity are not stored in the record.
* **Linkability.** `caller_hash` is a pseudonym, not an anonymous value. It is the same for every request made
  with one key, in every export, until that key is rotated. Anyone who holds a key can compute its `caller_hash`
  and find that key's requests in a record or an export. No per-installation secret is mixed in, so a short
  operator-chosen key could be found by hashing guesses. Generated keys are 32 random bytes, so guessing cannot
  recover them.
* **Who can see it.** It is visible only to whoever holds the admin key. It appears wherever the stored record is
  shown: `GET /admin/decisions` and `/admin/decisions/{id}`, `modelsaar decisions <id>`, the admin console's
  request detail (its `record`), and audit exports. Inference keys cannot read decision records. The decision feed
  (`GET /admin/decisions/feed`, [tray design](tray.md#7-feature-b-why-model-x-answered-wo-57)) does not carry it.
* **Retention.** It is kept with the record for `observability.retention_days` (default 7) and deleted with it. An
  export file is outside that retention: it keeps the pseudonyms it holds for as long as the file is kept.
* **Where it is absent.** Records of loopback-trusted requests (no key) have no caller pseudonym and export
  `loopback_trusted`. Keyed records written before WO 5.2 export `not_recorded`; nothing is back-filled.

## Request content in records, logs and exports

From WO 5.4, `tests/test_no_content_leak.py` sends unique canary strings through the request and response content of
every request path against fixture backends. The paths are Chat Completions, Responses and Messages, each also
streamed; a tool call with its arguments, the follow-up turn with its result and reasoning text; an image with a text
part; and the local-first burst path to a fixture cloud with PII redaction. It then checks four sinks, and the
canaries are absent from all of them:

* every byte of the files in the gateway's data directory, including the SQLite database and its WAL;
* log records captured at DEBUG, including those from the gateway's server thread, and the process's stdout and stderr;
* the responses of every `GET /admin/*` route (the console's static assets excepted) and of the two admin explain
  endpoints;
* JSON Lines and CSV audit exports and their manifests.

From WO 5.7, `tests/test_decision_feed.py` sends the same kinds of canaries, plus client-chosen session ids and the
`user` field, with `security.log_prompts` off and on, and checks that they are absent from the decision feed's JSON
and from the tray's rendered feed text. It also plants canaries in an unknown record field, the free-text ranking
reasons, blocker sentences, remedies and candidate text of a stored record, and checks that none reach the feed.

A deliberate temporary leak, into the decision record or into a DEBUG log line, makes the test fail; it was run and
then removed, and is not part of the code. The test covers fixture requests only. No live model or cloud provider was
contacted.

Identifiers are structure, not content, and this test does not cover them. A decision record holds the tool names a
request offered or a model called (`response.tool_names`) and the ids of tool calls still awaiting a result
(`requirements.outstanding_tool_call_ids`). These are chosen by the client. They are visible to the admin key in the
record views, and audit exports omit them.

**`security.log_prompts`** (default `false`) has one effect: hosted-tool call audits then also store the call's
arguments and result ([hosted tools](hosted-tools.md)). It does not put prompt or completion text into decision
records, logs or audit exports. The same test runs with it on and finds none. Leave it off unless you are debugging a
hosted tool.

## Reporting

See [SECURITY.md](../SECURITY.md).
