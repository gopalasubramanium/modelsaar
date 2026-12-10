# NousResearch Hermes Agent → ModelSaar

Verified against hermes-agent.nousresearch.com docs and `cli-config.yaml.example` on 2026-10-11
(sources in [research/clients-2026-10-11.md](../research/clients-2026-10-11.md), §4). Hermes Agent 0.22.0 on macOS completed a file-read tool round trip on a real GX10 Ollama model. A thinking model may require the `continuation` probe for the tool-result turn. Hermes can also make secondary requests requiring `json_schema`. Run `modelsaar probe <deployment-id> --which continuation json_schema` and read both outcomes. [Run record](../live-runs/2026-12-05-agent-clients/README.md)

Generate the snippet: `modelsaar client-config hermes` (`--apply` merges into `~/.hermes/config.yaml`
with a backup, preserving unrelated keys).

## Key facts

* `~/.hermes/config.yaml` is the single source of truth; secrets go in `~/.hermes/.env`.
* **Each provider has its own credential setting** (`key_env`, `api_key`, or `key_cmd`). There is no
  generic `HERMES_*` variable for custom endpoints; `OPENAI_BASE_URL` applies to the built-in
  `openai-api` provider only (the docs are inconsistent on this point — the `providers:` block
  avoids the ambiguity).
* `transport: chat_completions` (default) is the transport this guide configures. From 0.2 the gateway also
  answers a `/v1/responses` subset and `/v1/messages` (`docs/protocols.md`), but neither has been
  run with Hermes (NOT RUN) and both refuse what they cannot represent — keep `chat_completions` unless you have
  checked `codex_responses` / `anthropic_messages` against your own workflow. <!-- claim: I02 --> <!-- claim: A06 --> <!-- claim: A15 --> <!-- claim: E02 -->
* `session_affinity_header: <Header-Name>` makes Hermes send its conversation id in that header on
  every request ("off unless set"). ModelSaar reads `X-ModelSaar-Session` by default.
* Hermes passes `reasoning_effort` through; if a backend rejects it you get the HTTP 400 unchanged.

```yaml
# ~/.hermes/config.yaml
model:
  default: auto
  provider: custom
  base_url: http://127.0.0.1:8484/v1
  key_env: MODELSAAR_API_KEY
  context_length: 32768          # use the alias contract minimum printed by client-config
providers:
  modelsaar:
    api: http://127.0.0.1:8484/v1
    key_env: MODELSAAR_API_KEY
    transport: chat_completions
    default_model: auto
    context_length: 32768
    session_affinity_header: X-ModelSaar-Session
```

```env
# ~/.hermes/.env
MODELSAAR_API_KEY=<first line of ~/.modelsaar/keys/api_keys>
```

Interactive alternative: `hermes model` → *Custom endpoint* → URL `http://127.0.0.1:8484/v1`, key,
model `auto`, context length, API mode *chat completions* (from Hermes' documentation; NOT RUN here). <!-- claim: E03 -->

## Images on a self-hosted gateway

A working text chat does not establish that Telegram forwards photo pixels. If Hermes reports that
its auxiliary vision model is unconfigured, use the already configured main provider for vision and
select ModelSaar’s vision alias. Verify that `auto-vision` appears in this gateway’s model list first.

```yaml
auxiliary:
  vision:
    provider: main
    model: auto-vision
```

Merge those two fields into your existing configuration. Send a new photo with a question whose answer
is absent from the caption. A gateway decision with image input and a correct visible answer verifies the
path. Audio documents and video attachments have separate client handlers. A model can receive a filename
even when Telegram shows a playable attachment. [Hermes vision configuration](https://hermes-agent.nousresearch.com/docs/user-guide/features/vision)

## Tools

According to its documentation (NOT RUN here), Hermes uses native tools over Chat Completions and documents backend requirements (llama.cpp
`--jinja`, vLLM `--enable-auto-tool-choice --tool-call-parser hermes`). ModelSaar only routes tool
requests to deployments whose tool support is verified (`modelsaar probe`). Whether Hermes sends
`tool_choice` or parallel calls is not documented; a `required` tool choice would make Ollama-backed
deployments ineligible (422 with blocker). <!-- claim: E03 --> <!-- claim: A03 -->

## Research requests

Hermes sends its whole tool list (terminal, files, web search, …), its system prompt and the conversation
with every request. A request such as "do deep web research on Bitcoin" is recognised from the user's own
message and labelled `research`, whatever the tool list and earlier coding turns suggest; a message that
also asks for code work stays a coding request ([routing](../routing.md#research-requests-routingresearch)).

Which deployment then answers depends on evidence only you can supply: run your research prompts through
Hermes against each deployment (request the deployment id instead of `auto` while measuring), record per
trial whether a web search was actually executed and how many checked claims the cited sources supported,
and import the counts:

```bash
modelsaar research template <deployment> > counts.yaml    # fill in your trials
modelsaar research import counts.yaml
modelsaar research check
```

With `session_affinity_header` set (as above), a Hermes conversation is pinned to one deployment, and by
default it stays there: a research turn in a conversation that began as coding work is answered by the
pinned deployment (the decision record says so), while a new conversation is routed on the evidence. To
let a new research turn leave a pinned conversation when another deployment has a usable research
measurement, set `routing.research.override_session_pin: true`; the conversation then stays with the
deployment that answered, and tool round trips never move. No Hermes
research run is recorded in this repository; the gateway-side behaviour is covered by fixture tests with a
Hermes-shaped request.

## Model listing

`/model custom` queries `GET /v1/models`; ModelSaar's entries include a `modelsaar` object with
`context_length`/`tools`/`vision` metadata. Which field Hermes parses for context length is not
documented, so set `context_length` in `config.yaml` explicitly.
