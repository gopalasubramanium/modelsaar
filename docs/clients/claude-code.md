# Claude Code -> ModelSaar (WO 3.4)

`modelsaar client-config claude-code` prints the settings Claude Code reads to use a custom Anthropic-compatible
endpoint, and `--apply` merges them into its settings file. Test status: fixture tests
(`tests/test_client_config_claude_code.py`, `-k "client_config and claude"`). A real Claude Code session through
ModelSaar is **NOT RUN**. <!-- claim: E03 --> <!-- claim: VC05 --> <!-- claim: VC10 -->

## Sources (read 2026-12-08)

* <https://code.claude.com/docs/en/llm-gateway-connect>: `ANTHROPIC_BASE_URL` is the gateway's address without
  `/v1` (the page's own test request posts to `$ANTHROPIC_BASE_URL/v1/messages`); `ANTHROPIC_AUTH_TOKEN` is sent in
  `Authorization: Bearer`, `ANTHROPIC_API_KEY` in `x-api-key`, and an `apiKeyHelper` value in both; do not put the
  gateway credential in a committed `.claude/settings.json`. The page was read; a real Claude Code run is NOT RUN.
  <!-- claim: E03 -->
* <https://code.claude.com/docs/en/llm-gateway-protocol>: the gateway must serve the Anthropic Messages format at
  `/v1/messages`; `/v1/messages/count_tokens` is optional; `anthropic-version` and `anthropic-beta` are forwarded.
  The page was read; a real Claude Code run is NOT RUN. <!-- claim: E03 -->
* <https://code.claude.com/docs/en/settings>: the user settings file is `~/.claude/settings.json` (project:
  `.claude/settings.json`, `.claude/settings.local.json`); settings files are strict JSON; environment variables go
  in an `env` object.
* <https://code.claude.com/docs/en/env-vars>: `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN` ("prefixed with
  `Bearer `"), `ANTHROPIC_MODEL`, and `ANTHROPIC_DEFAULT_OPUS_MODEL` / `ANTHROPIC_DEFAULT_SONNET_MODEL` /
  `ANTHROPIC_DEFAULT_HAIKU_MODEL` (the model each alias resolves to; the haiku one is also used for background
  work).

None of these pages shows a "last updated" date; the date above is when they were read. That these settings work
with a real Claude Code release against ModelSaar is NOT RUN. <!-- claim: E03 -->

## What it prints

```text
$ modelsaar client-config claude-code
# Claude Code -> ModelSaar  (checked against code.claude.com docs 2026-12-08)
...
Key: read from /home/me/.modelsaar/keys/api_keys at render time; shown masked: <hidden: ModelSaar API key from /home/me/.modelsaar/keys/api_keys, caller id 3f1c0a9b2d4e>.

## Option 1: environment variables (the key is read from the key file by the shell, never printed)
export ANTHROPIC_BASE_URL=http://127.0.0.1:8484
export ANTHROPIC_AUTH_TOKEN="$(awk 'NF && !/^#/ {print $1; exit}' /home/me/.modelsaar/keys/api_keys)"
export ANTHROPIC_MODEL=auto
export ANTHROPIC_DEFAULT_OPUS_MODEL=auto
export ANTHROPIC_DEFAULT_SONNET_MODEL=auto
export ANTHROPIC_DEFAULT_HAIKU_MODEL=auto-fast

## Option 2: user settings file ~/.claude/settings.json (strict JSON; "env" object; merged, other settings kept)
{
  "env": {
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:8484",
    "ANTHROPIC_AUTH_TOKEN": "<hidden: ModelSaar API key from /home/me/.modelsaar/keys/api_keys, caller id 3f1c0a9b2d4e>",
    "ANTHROPIC_MODEL": "auto",
    ...
  }
}
```

(Paths and the caller id are illustrative.) The caller id is the first 12 hex characters of the key's SHA-256, the
same display id the gateway's audit uses; it authorizes nothing.

* **Base URL:** the gateway root, without `/v1`.
* **Token:** `ANTHROPIC_AUTH_TOKEN`, which Claude Code sends as `Authorization: Bearer`. ModelSaar accepts that
  header and `x-api-key`. <!-- claim: A15 -->
* **Models:** ModelSaar aliases. `ANTHROPIC_MODEL` and the opus and sonnet settings name the first alias with a usable
  deployment (`auto` by default). The haiku setting, also used for background work, names `auto-fast` when that alias
  exists, otherwise the same first alias. An Anthropic model name is not a ModelSaar alias and gets `404
  model_not_found`. To accept a name the client insists on, add an alias of that name.

## The key

* It is read from the ModelSaar API key file (`server.api_keys_file`, first key) when the command runs.
* **Masked in everything printed**: the rendered text, `--dry-run`'s proposed file, `--apply`'s messages and the
  error when no key exists. This is the order's stated choice for `--apply`. Only the settings file that `--apply`
  writes holds the real key.
* Never logged: the command logs nothing about it (test: a `DEBUG` log capture holds no key).
* The environment-variable form reads the key in your shell from the key file, so it is not copied into your
  shell profile by the command.
* With no key in the file, the printed settings show `<your ModelSaar API key>`, and `--apply`/`--dry-run` stop
  with "no ModelSaar API key found in …"; nothing is written.

## `--apply` and `--dry-run`

The same rules as the other targets:

* The default file is `~/.claude/settings.json`; `--path` chooses another, for example a project's
  `.claude/settings.local.json`. Do not use a committed `.claude/settings.json`: the key would be committed.
* Strict JSON only. A file with comments is refused ("not parseable as strict JSON"), and nothing is written.
* The file is merged: other settings and other `env` variables are kept, and the six keys above are set.
* An existing file gets a `.bak-<timestamp>` backup with the same mode. It keeps its mode, which is never weakened
  and not changed. A new file is created with mode 0600. The write is atomic: a `.tmp` sibling created with
  `O_EXCL`, then renamed.
* If the file is readable by other users (any group or other bit set), the command warns that it holds, or would
  hold, the key, and suggests `chmod 600`. It does not change the mode itself.
* On Windows there are no permission bits (every writable file reports mode 0666) and the folder's ACL decides
  who can read the file, which ModelSaar does not inspect. The command says so in a note, as `modelsaar doctor`
  does, and suggests `icacls`; it does not claim the file is readable by other users.
* Re-applying is idempotent: "already up to date (idempotent)", with no backup.
* `--dry-run` prints the proposed file (key masked) and writes nothing.

## Claude Code-shaped traffic (WO 3.5, fixture tests)

`tests/test_protocol_translations.py` (`-k claude_code`) sends requests shaped like what Claude Code's gateway page
<https://code.claude.com/docs/en/llm-gateway-protocol> (read 2026-12-08) says it sends, to the fixture backend. A
real Claude Code session is NOT RUN. <!-- claim: E03 --> <!-- claim: VC06 --> What the fixture tests show:

* **Served:** block-form `system` with `cache_control` (recorded as advisory), several custom tools,
  `tool_choice` `auto` and `none`, `metadata.user_id`, streamed turns with the full event sequence through
  `message_stop`, base64 image blocks (only a vision deployment qualifies), `thinking: {"type": "disabled"}`.
* **Pinned tool follow-up:** a streamed turn returns two `tool_use` blocks. The turn that carries their
  `tool_result` blocks stays on the deployment that issued them, with `failover_allowed=false` and
  `pin_reason` `tool_round_trip`. When that deployment fails with HTTP 500, the answer is `502` and no other model
  is asked; an ordinary turn at the same moment fails over. Once the deployment answers again, the follow-up is
  served there.
* **Refused before any model is asked, each with a typed error and a remedy in `error.modelsaar.remedies`:**
  - `thinking: {"type": "adaptive"}` and `{"type": "enabled", "budget_tokens": N}`;
  - `output_config`, `context_management`, tool `strict` and `defer_loading`, server tools, `top_k`;
  - `role: "system"` entries in `messages`, documents, images inside a tool result, file-id images, citations,
    unknown fields.

  `tool_choice` `any` or a named tool is refused on the Ollama path rather than weakened.
* **422, not dropped:** replayed assistant `thinking` blocks need reasoning continuation. Where no deployment has
  it verified, the turn is refused with blockers and remedies.
* **Token counting:** `POST /v1/messages/count_tokens` keeps its typed `501 unsupported_protocol` and reaches no
  model. Claude Code's page calls this endpoint optional and says Claude Code then estimates from characters; how a
  real Claude Code reacts to a `501` is NOT RUN. <!-- claim: A17 --> <!-- claim: E03 -->
* **Nothing logged:** a canary in every request reaches no decision record and no log line.

**Finding (documentation evidence, not a run).** Claude Code's gateway page says it sends
`thinking: {"type": "adaptive"}` for model ids it does not recognise. ModelSaar alias names are such ids, and
ModelSaar refuses that field. The page also says that after a `400` naming the thinking type, Claude Code retries
once with the other type, which is refused too. So a real Claude Code turn through ModelSaar may be refused unless
thinking is off on the client side. The page names a switch (`CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING=1`) only for
specific Anthropic models. Whether any Claude Code setting avoids it for an alias, and whether Claude Code then
works, is NOT RUN. <!-- claim: E03 --> <!-- claim: VC10 -->

No Claude Code plugin is provided, and the Anthropic translation is unchanged by WO 3.4. WO 3.5 adds only the
remedies on refusals.
