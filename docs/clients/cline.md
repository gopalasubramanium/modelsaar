# Cline -> ModelSaar (WO 3.7)

`modelsaar client-config cline` prints the settings for Cline's **OpenAI Compatible** provider: the base URL, where
the key is, the model id and each alias's model configuration. It also explains why that provider type was chosen.
Test status: fixture tests (`tests/test_client_config_cline.py` and `tests/test_protocol_cline.py`, `-k cline`).
A real Cline run through ModelSaar is **NOT RUN**: no Cline release was configured or run against ModelSaar.
<!-- claim: E03 -->

## Sources (all read 2026-12-08)

### Official documentation (docs.cline.bot, no "last updated" date shown)

* <https://docs.cline.bot/provider-config/openai-compatible>. The provider's settings are API Provider
  ("OpenAI Compatible"), Base URL, API Key, Model, and Model Configuration. Model Configuration covers max output
  tokens, context window size, image support, computer use, and input and output prices. The page's example base URL
  includes `/v1`. It does not state the request path.
* <https://docs.cline.bot/provider-config/anthropic>. "Use custom base URL", Anthropic API Key, Model, and
  "Enable Extended Thinking".
* <https://docs.cline.bot/running-models-locally/overview>. Local inference on your machine, with local servers on
  `localhost` URLs (Ollama, LM Studio).
* <https://docs.cline.bot/getting-started/config>. API keys and provider configuration are kept in
  `~/.cline/data/settings/providers.json`.

**The docs do not state how tools are sent**: native API tools or tool descriptions in the prompt. They also do not
state whether requests are streamed. The docs' tool reference lists built-in tools, such as `read_files` and
`editor`, without the wire format.

### Cline source (github.com/cline/cline, branch `main`, no commit pinned)

Because the docs do not settle the wire format, the source was read. The repository now keeps its provider code in
the SDK, which its README says runs the CLI, desktop app and VS Code extension.

* <https://github.com/cline/cline/blob/main/sdk/packages/llms/src/providers/vendors/openai-compatible.ts>. The
  OpenAI-compatible provider is `@ai-sdk/openai-compatible`'s `createOpenAICompatible`, called with the configured
  `baseURL` and `includeUsage: true`. `max_tokens` is renamed to `max_completion_tokens` only for OpenAI
  reasoning-model ids. A comment there notes that tool messages travel as `role: "tool"`.
* <https://github.com/cline/cline/blob/main/sdk/packages/llms/src/providers/ai-sdk.ts>. Requests go through
  `streamText`, so they are streamed. Tools are built as native AI SDK tools from their JSON schemas. Tool results
  are returned as `tool-result` parts. No XML tool-tag path was found in the files read; the agent loop package was
  not read.
* <https://github.com/cline/cline/blob/main/sdk/packages/llms/src/providers/vendors/anthropic.ts>. The Anthropic
  provider is `@ai-sdk/anthropic` with a configurable `baseURL`. The shared code applies prompt caching, and carries
  reasoning signatures in the Anthropic history.

The request path `<Base URL>/chat/completions` and the `stream_options.include_usage` field are what
`@ai-sdk/openai-compatible` sends. That package was not read here. Which optional fields a given Cline release
sends is unverified, and that a real Cline works through ModelSaar is NOT RUN. <!-- claim: E03 -->

## Why the OpenAI Compatible provider

* **Native tools on Chat Completions.** Cline sends native `tools` and returns results as `role: "tool"` messages.
  ModelSaar's `/v1/chat/completions` routes a request with tools only to tool-capable deployments. The tool-result
  turn stays on the deployment that issued the call, with `failover_allowed=false`. <!-- claim: A03a -->
* **Streaming with usage.** Cline streams. ModelSaar relays the stream to `data: [DONE]` and passes the usage chunk
  that `stream_options.include_usage` asks for. <!-- claim: A02 -->
* **Images are not dropped.** An inline `data:` image goes only to a vision deployment. <!-- claim: A04 -->
* **The Anthropic provider is not used.** On that path Cline's code applies prompt caching and carries reasoning
  signatures, and its docs offer extended thinking. ModelSaar's Messages translation records `cache_control` as
  advisory and refuses `thinking` budgets with a typed error. The Chat Completions path needs neither. That Cline's
  Anthropic provider works or fails against ModelSaar is NOT RUN. <!-- claim: E03 -->

## What it prints

```text
$ modelsaar client-config cline
# Cline -> ModelSaar  (sources checked 2026-12-08; a real Cline run is NOT RUN)
...
## Settings (Cline panel > settings > API Provider: "OpenAI Compatible")
Base URL:  http://127.0.0.1:8484/v1
API Key:   <your ModelSaar API key>   (file: /home/me/.modelsaar/keys/api_keys; this command never reads or prints it)
Model ID:  auto
Model Configuration, per alias (enter the values for the alias you choose):
  auto             context window   32768   image support no    Computer Use (tool/function calling) yes
  auto-fast        context window    8192   image support no    Computer Use (tool/function calling) yes
...
```

(The path and the numbers are illustrative.) The command also prints the sources, the reason for the provider type,
and the notes below.

* **Base URL:** the gateway with `/v1`. Cline's docs do not say whether `/v1` belongs there; their OpenAI-compatible
  example includes it.
* **Key:** a placeholder and the key file's path. The command does not read the key file and prints no key. Enter
  the key in Cline's panel. Cline stores it in `~/.cline/data/settings/providers.json`, so keep it out of any
  project folder.
* **Model ID and Model Configuration:** an alias that currently has a usable deployment, or `auto` when none does.
  The context window, image support and "Computer Use" (the label Cline's docs give tool/function calling) come
  from that alias's current deployments. A capability shows "yes" only when it is verified as supported;
  unsupported and unknown both show "no", because unknown never qualifies. Turn on "Image Support" only for an
  alias that has it. ModelSaar refuses an image for an alias without a vision deployment instead of dropping it.
* **Nothing is applied.** Cline is configured in its own panel, so `--apply` and `--dry-run` stop with "cline is
  configured through its UI/env; nothing to apply" and write nothing.
* **Reachability:** Cline's docs show local servers on `localhost`, so its requests leave from your machine, and a
  ModelSaar on `127.0.0.1` should be reachable. This is inferred, not tested: NOT RUN. For a container or a remote
  workspace use `--docker` or a reachable host. <!-- claim: E03 -->

## Cline-shaped traffic (fixture tests)

`tests/test_protocol_cline.py` replays the requests described above against the fixture backend:

* **First turn:** a system message, user text parts, three tools named after Cline's built-in tools, `stream: true`,
  `stream_options.include_usage`, `max_tokens` and `temperature`.
* **Follow-up turn:** the assistant's `tool_calls`, then one `role: "tool"` message per call.

What the tests show:

* **Accepted as sent:** every field is a forwardable Chat Completions field. The backend receives the tools, the
  stream options, the token limit and the temperature. <!-- claim: A03 -->
* **Streamed tool calls:** two tool calls arrive as deltas that reassemble to the names and JSON arguments,
  `finish_reason` is `tool_calls`, a usage chunk arrives, and the stream ends with `data: [DONE]`. <!-- claim: A02 -->
* **Pinned follow-up:** the follow-up turn goes to the deployment that issued the calls, with `failover_allowed:
  false` and `pin_reason: tool_round_trip`. When that deployment fails with HTTP 500, the answer is `502` and no
  other model is asked, while an ordinary turn at the same moment fails over. Once the deployment answers again,
  the follow-up is served there, streamed, with the `tool_call_id` intact. <!-- claim: A03a -->
* **Images:** an image part routes to the vision deployment, and the image is not copied into the decision record.
  <!-- claim: A04 -->
* **Nothing logged:** a canary in every request reaches no log line and no decision record.

These are fixture results. A real Cline session is NOT RUN. <!-- claim: E03 --> <!-- claim: VC08 -->
<!-- claim: VC10 -->

WO 3.7 adds no Cline plugin and changes no protocol translation.
