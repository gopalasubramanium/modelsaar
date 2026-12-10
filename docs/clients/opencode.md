# OpenCode → ModelSaar (V1 and V2 configuration)

Sources re-checked on 2026-12-08 (WO 3.8; see [Sources and schema changes](#sources-and-schema-changes-2026-12-08)).
First verified against opencode.ai/docs (updated Oct 8 2026), opencode.ai/v2/docs, the live config schema
and the `dev` source on 2026-10-11 (sources in [research/clients-2026-10-11.md](../research/clients-2026-10-11.md), §3).
OpenCode 2.3.0 on macOS completed a file-read tool round trip through ModelSaar and a real GX10 Ollama deployment on 2026-12-05. The V1 guide remains documentation-level. [Run record](../live-runs/2026-12-05-agent-clients/README.md)

**Use V2 for new configs.** OpenCode's docs now describe the V2 format. The V1 top-level `provider` key is
**deprecated but still supported**: the config schema marks it deprecated, and the migration guide says "The V1
config format remains supported". Real OpenCode use with the V1 config is NOT RUN. <!-- claim: E03 -->

**Never mix the two schemas.** `modelsaar client-config opencode` emits V1; `opencode-v2` emits V2;
`--apply` refuses to write a V1 block into a V2 file and vice versa.

## V1 (deprecated but still supported)

File: `~/.config/opencode/opencode.json` (global) or `./opencode.json` (project); JSON or JSONC.
Top-level **`provider`** (singular). Use `npm: "@ai-sdk/openai-compatible"` → Chat Completions
(`@ai-sdk/openai` defaults to the Responses API; from 0.2 ModelSaar implements a subset of it —
`docs/protocols.md` — which has not been run with OpenCode (NOT RUN), so this guide stays on Chat Completions). Include `/v1`.
Models are declared manually. <!-- claim: E03 --> <!-- claim: I02 --> <!-- claim: A06 --> <!-- claim: E02 -->

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "model": "modelsaar/auto",
  "provider": {
    "modelsaar": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "ModelSaar",
      "options": { "baseURL": "http://127.0.0.1:8484/v1", "apiKey": "{env:MODELSAAR_API_KEY}", "setCacheKey": true },
      "models": {
        "auto":      { "name": "ModelSaar auto", "tool_call": true, "reasoning": false, "attachment": false,
                       "modalities": { "input": ["text"], "output": ["text"] },
                       "limit": { "context": 32768, "output": 8192 }, "cost": { "input": 0, "output": 0 } },
        "auto-code": { "name": "ModelSaar auto-code", "tool_call": true,
                       "limit": { "context": 32768, "output": 8192 }, "cost": { "input": 0, "output": 0 } }
      }
    }
  }
}
```

## V2 (`opencode.ai/docs`; recommended for new configs)

Top-level **`providers`** (plural); `package`, `settings`, `env`, model `capabilities`. V1 fields
`attachment`, `reasoning`, `temperature`, `interleaved`, `release_date` are ignored in V2.

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "providers": {
    "modelsaar": {
      "name": "ModelSaar",
      "env": ["MODELSAAR_API_KEY"],
      "package": "@opencode/ai/providers/openai-compatible",
      "settings": { "baseURL": "http://127.0.0.1:8484/v1" },
      "models": {
        "auto": { "name": "ModelSaar auto", "limit": { "context": 32768, "output": 8192 }, "capabilities": { "tools": true, "input": ["text"], "output": ["text"] } }
      }
    }
  }
}
```

Use the limits from `modelsaar client-config opencode-v2` for each alias. OpenCode can reserve 32,000 output tokens when the limit is omitted. That can exceed a local deployment’s served context before it reads the prompt. [OpenCode configuration schema](https://opencode.ai/config.json)

## Sources and schema changes (2026-12-08)

All read on 2026-12-08; no page shows a "last updated" date.

* <https://opencode.ai/docs/providers/> and <https://opencode.ai/docs/config/>. `opencode.ai/v2/docs/providers/`
  and `opencode.ai/v2/docs/migrate-v1/` now redirect (HTTP 301) to the same paths under `opencode.ai/docs/`. These
  pages describe the V2 shape: `providers`, `package`, `settings`, model `capabilities`. For APIs that implement
  the OpenAI request format they list `@opencode/ai/providers/openai-compatible`. Their examples include `/v1` in
  `settings.baseURL`. The config page names `~/.config/opencode/opencode.json(c)` and, per project,
  `opencode.json(c)` or `.opencode/opencode.json(c)`.
* <https://opencode.ai/docs/migrate-v1/>. V1 keys appear only here, as "V1" examples. It says "The V1 config
  format remains supported" and that V2 is optional.
* <https://opencode.ai/config.json>, the config schema (75,825 bytes). It accepts both shapes. Top-level
  `provider` is marked `"deprecated": true`; `providers` is not.

What changed since 2026-10-11, and what it means for the generated configs:

* **Deprecated:** V1's top-level `provider`. Still accepted by the schema, and still supported per the migration
  guide.
* **Unchanged for what ModelSaar emits:** every key in both generated configs is still in the schema. In V1 these
  are `npm`, `name`, `options.baseURL`, `options.apiKey`, `options.setCacheKey`, and model `name`, `tool_call`,
  `reasoning`, `attachment`, `modalities`, `limit` (`context` and `output` required) and `cost` (`input` and `output`
  required). In V2 they are `name`, `env`, `package`, `settings` and model `name`, `limit` and `capabilities`
  (`tools`, `input`, `output`). The two generated JSON configs are therefore unchanged.
  `tests/test_client_config_opencode.py` checks them against a pinned subset of the schema
  (`tests/fixtures/opencode_schema_subset_2026-12-08.json`).
* **New in the V2 schema, not emitted:** provider and model `compatibility` fields. The migration guide maps V1
  `setCacheKey` to `compatibility.supportsPromptCacheKey`. ModelSaar does not emit it, and its effect with OpenCode
  is not verified.

The V2 configuration completed a real tool round trip on 2026-12-05 (OpenCode 2.3.0, above). Other OpenCode
releases and the V1 configuration are NOT RUN. <!-- claim: E03 -->

## OpenCode-shaped traffic (fixture tests)

`tests/test_protocol_opencode.py` replays requests shaped like OpenCode's openai-compatible transport against
the fixture backend. Only fields the 2026-10-11 source notes support are sent: native `tools`, `stream: true`,
and no `tool_choice` (OpenCode sets it only when a caller asks). No other optional field is assumed.

* **Streamed native tool calls:** the tool calls arrive as deltas that reassemble to names and JSON arguments,
  `finish_reason` is `tool_calls`, and the stream ends with `data: [DONE]`. <!-- claim: A02 --> <!-- claim: A03 -->
* **Pinned follow-up:** the turn carrying `role: "tool"` results goes to the deployment that issued the calls,
  with `failover_allowed: false`. When that deployment fails with HTTP 500 the answer is `502` and no other model
  is asked, while an ordinary turn at the same moment fails over. After recovery the follow-up is served there.
  <!-- claim: A03a -->
* **Nothing logged:** a canary in every request reaches no log line and no decision record.

These are fixture results; real OpenCode use beyond the 2026-12-05 run is NOT RUN. <!-- claim: E03 -->
<!-- claim: VC09 --> <!-- claim: VC10 -->

## Session continuity

OpenCode sets `toolChoice` only when a caller asks (none by default) and streams tool deltas.
`options.setCacheKey: true` (V1) attaches the session id as a prompt cache key *inside the AI SDK*;
whether `@ai-sdk/openai-compatible` emits `prompt_cache_key` on the wire is **not documented**, so do
not rely on it. ModelSaar still keeps every tool round trip on the deployment that issued the tool
calls (tool-call-id continuity), which is what matters for agent loops. For whole-session pinning,
request a concrete deployment id (e.g. `modelsaar/ollama/qwen3.8:27b` declared as a model) instead of
`auto`.

## Pitfalls

* Missing `/v1` → 404s from the gateway.
* `tool_call: true` is required for agent use; use the alias contract's `tools` value from
  `modelsaar client-config` (only `supported` aliases should be marked).
* Ollama users: tool calls fail on small contexts — set `num_ctx` ≥ 16–32k in the Modelfile; the
  gateway's 422 "effective context" blocker tells you when the served context is too small.
