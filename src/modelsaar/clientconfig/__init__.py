"""Client configuration generators (Open WebUI, OpenClaw, OpenCode V1/V2, Hermes Agent, Claude Code, Cursor, Cline).

Every key emitted here was checked against the client's current primary
documentation on 2026-10-11 (Claude Code, Cursor, Cline and OpenCode: 2026-12-08; see docs/clients/*.md for sources). Generators
only *propose* changes; ``--apply`` writes a backup and merges into the file,
preserving unrelated settings.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class AliasInfo:
    name: str
    context_length: int
    tools: bool
    vision: bool
    description: str = ""


@dataclass
class ClientTarget:
    gateway_url: str  # e.g. http://127.0.0.1:8484  (no /v1)
    api_key_env: str = "MODELSAAR_API_KEY"
    aliases: list[AliasInfo] | None = None
    in_docker: bool = False
    # Claude Code (WO 3.4): the ModelSaar API key read from the key file at render time, and that file's path.
    # Only the settings file written by ``apply_patch`` carries the key itself; nothing printed does (``redact``).
    api_key: str | None = field(default=None, repr=False)
    api_key_file: str = ""

    @property
    def base_v1(self) -> str:
        url = self.gateway_url.rstrip("/")
        if self.in_docker:
            url = url.replace("127.0.0.1", "host.docker.internal").replace("localhost", "host.docker.internal")
        return url + "/v1"

    def alias_list(self) -> list[AliasInfo]:
        return self.aliases or [AliasInfo("auto", 8192, False, False, "Best expected quality within limits")]


CLIENTS = ("open-webui", "openclaw", "opencode", "opencode-v2", "hermes", "claude-code", "cursor", "cline")


# --------------------------------------------------------------------------- #
def open_webui(t: ClientTarget) -> str:
    aliases = t.alias_list()
    names = ", ".join(a.name for a in aliases)
    return f"""# Open WebUI -> ModelSaar  (checked against docs 2026-10-11)

Open WebUI concatenates paths onto the connection URL (`{{url}}/chat/completions`, `{{url}}/models`),
so the URL MUST include `/v1` and must not end with a slash.

## UI steps
1. Admin Panel -> Settings -> Connections -> "Manage OpenAI API Connections" -> Add Connection
2. URL:      {t.base_v1}
3. API Key:  <your ModelSaar API key>   (file: ~/.modelsaar/keys/api_keys)
4. Save, then "Verify Connection" (this calls GET {t.base_v1}/models with a Bearer token).
   Models are auto-listed from /models: {names} plus concrete deployments.

## Environment-variable equivalent (Docker / compose)
ENABLE_OPENAI_API=true
OPENAI_API_BASE_URLS={t.base_v1}
OPENAI_API_KEYS=<your ModelSaar API key>
# Route Open WebUI's background tasks (titles, tags, follow-ups) to the fast alias instead of the chat model:
TASK_MODEL_EXTERNAL=auto-fast
# Optional: forward the chat id so ModelSaar keeps a conversation on one deployment (session affinity):
ENABLE_FORWARD_USER_INFO_HEADERS=true     # sends X-OpenWebUI-Chat-Id (and user headers) to the gateway

## Docker networking
Open WebUI in a container cannot reach 127.0.0.1 of the host. Use host.docker.internal (macOS/Windows);
on Linux add `--add-host=host.docker.internal:host-gateway` and bind ModelSaar to a non-loopback address
(server.host: 0.0.0.0, security.allow_lan: true) - only on a trusted network. Podman: host.containers.internal.

## Notes
- Tool calling: Native (default) mode sends `tools`; Open WebUI does not send tool_choice.
- Per-model capability toggles (vision, etc.) live in Admin -> Models; ModelSaar also enforces them server-side.
"""


def openclaw(t: ClientTarget) -> dict[str, Any]:
    models = []
    for a in t.alias_list():
        models.append(
            {
                "id": a.name,
                "name": f"ModelSaar {a.name}",
                "reasoning": False,
                "input": ["text", "image"] if a.vision else ["text"],
                "contextWindow": a.context_length,
                "maxTokens": min(32000, max(1024, a.context_length // 4)),
                "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
                "compat": {"supportsTools": a.tools, "supportsPromptCacheKey": True},
            }
        )
    primary = t.alias_list()[0].name
    return {
        "agents": {"defaults": {"model": {"primary": f"modelsaar/{primary}"}}},
        "models": {
            "mode": "merge",
            "providers": {
                "modelsaar": {
                    "baseUrl": t.base_v1,
                    "apiKey": f"${{{t.api_key_env}}}",
                    "api": "openai-completions",
                    "timeoutSeconds": 300,
                    "models": models,
                }
            },
        },
    }


def openclaw_text(t: ClientTarget) -> str:
    cfg = openclaw(t)
    return f"""# OpenClaw -> ModelSaar  (checked against docs.openclaw.ai 2026-10-11, release v2026.9.9)

File: ~/.openclaw/openclaw.json (JSON5; comments allowed). Custom providers are NOT auto-discovered from
/v1/models, so each alias you want must be declared under models.providers.modelsaar.models[].
`api: "openai-completions"` is the Chat Completions adapter (default when omitted; do not use openai-responses).
`compat.supportsPromptCacheKey: true` makes OpenClaw send `prompt_cache_key` (session id) so ModelSaar can keep
a session on one deployment. Set the key in your environment: export {t.api_key_env}=<your key>.

Merge this into your config (`modelsaar client-config openclaw --apply` does it with a backup when the file is plain JSON):

{json.dumps(cfg, indent=2)}
"""


# WO 3.8: OpenCode sources re-checked 2026-12-08. opencode.ai/v2/docs/* now redirects to opencode.ai/docs/*, which
# documents the V2 shape; the V1 shape appears there only in the migration guide. The config schema still accepts
# both and marks the V1 top-level `provider` key deprecated; the migration guide says "The V1 config format remains
# supported". Every key the two generators emit is present in today's schema (tests/fixtures/opencode_schema_subset
# _2026-12-08.json), so the emitted JSON is unchanged; only the explanatory text was updated.
OPENCODE_CHECKED = "2026-12-08"
OPENCODE_SCHEMA = "https://opencode.ai/config.json"
OPENCODE_DOCS = (
    "https://opencode.ai/docs/providers/",
    "https://opencode.ai/docs/config/",
    "https://opencode.ai/docs/migrate-v1/",
)
OPENCODE_RUN = "docs/live-runs/2026-12-05-agent-clients/README.md"


def opencode_v1(t: ClientTarget) -> dict[str, Any]:
    models: dict[str, Any] = {}
    for a in t.alias_list():
        models[a.name] = {
            "name": f"ModelSaar {a.name}",
            "tool_call": a.tools,
            "reasoning": False,
            "attachment": a.vision,
            "modalities": {"input": ["text", "image"] if a.vision else ["text"], "output": ["text"]},
            "limit": {"context": a.context_length, "output": min(32000, max(1024, a.context_length // 4))},
            "cost": {"input": 0, "output": 0},
        }
    return {
        "$schema": "https://opencode.ai/config.json",
        "model": f"modelsaar/{t.alias_list()[0].name}",
        "provider": {
            "modelsaar": {
                "npm": "@ai-sdk/openai-compatible",
                "name": "ModelSaar",
                "options": {"baseURL": t.base_v1, "apiKey": f"{{env:{t.api_key_env}}}", "setCacheKey": True},
                "models": models,
            }
        },
    }


def opencode_v2(t: ClientTarget) -> dict[str, Any]:
    models: dict[str, Any] = {}
    for a in t.alias_list():
        models[a.name] = {
            "name": f"ModelSaar {a.name}",
            "limit": {"context": a.context_length, "output": max(1, min(32000, a.context_length // 4))},
            "capabilities": {"tools": a.tools, "input": ["text", "image"] if a.vision else ["text"], "output": ["text"]},
        }
    return {
        "$schema": "https://opencode.ai/config.json",
        "providers": {
            "modelsaar": {
                "name": "ModelSaar",
                "env": [t.api_key_env],
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": t.base_v1},
                "models": models,
            }
        },
    }


def opencode_text(t: ClientTarget, v2: bool = False) -> str:
    if v2:
        return f"""# OpenCode V2 -> ModelSaar  (sources checked {OPENCODE_CHECKED})

Sources: {OPENCODE_DOCS[0]} and {OPENCODE_DOCS[1]}
(opencode.ai/v2/docs now redirects there), {OPENCODE_DOCS[2]},
and the config schema {OPENCODE_SCHEMA}.
V2 is the format OpenCode's docs now describe; use it for new configs. OpenCode 2.3.0 completed a tool
round trip through ModelSaar with a config generated by this command on 2026-12-05
({OPENCODE_RUN}); other OpenCode releases are NOT RUN.

File: ~/.config/opencode/opencode.json(c), or <project>/opencode.json(c) or <project>/.opencode/opencode.json(c).
V2 uses top-level `providers` / `package` / `settings` / `capabilities`. NEVER mix with V1 keys
(`provider` / `npm` / `options` / `tool_call`) in one entry. Credential comes from the env var listed in `env`.
`@opencode/ai/providers/openai-compatible` speaks Chat Completions; include /v1 in baseURL.

{json.dumps(opencode_v2(t), indent=2)}
"""
    return f"""# OpenCode V1 -> ModelSaar  (sources checked {OPENCODE_CHECKED}; V1 keys first checked 2026-10-11)

DEPRECATED BUT STILL SUPPORTED: OpenCode's config schema ({OPENCODE_SCHEMA}) marks V1's
top-level `provider` key deprecated, and its migration guide ({OPENCODE_DOCS[2]})
says "The V1 config format remains supported".
For a new config use `modelsaar client-config opencode-v2`. Real OpenCode use with this V1 config is NOT RUN.

File: ~/.config/opencode/opencode.json (global) or ./opencode.json (project). JSON or JSONC.
V1 uses top-level `provider` (singular) with `npm: "@ai-sdk/openai-compatible"` (Chat Completions). Do NOT use
`@ai-sdk/openai`: it defaults to the Responses API, and ModelSaar's Responses subset (docs/protocols.md) has not
been run with OpenCode (NOT RUN). Include /v1 in baseURL.
Models are declared manually; `tool_call: true` is required for agent use. `setCacheKey: true` asks OpenCode to
attach its session id as a prompt cache key (whether the compatible transport emits it on the wire is not
documented - affinity falls back to tool-round-trip continuity, which always works).
Set the key: export {t.api_key_env}=<your key>

{json.dumps(opencode_v1(t), indent=2)}
"""


def hermes(t: ClientTarget) -> dict[str, Any]:
    primary = t.alias_list()[0]
    return {
        "model": {
            "default": primary.name,
            "provider": "custom",
            "base_url": t.base_v1,
            "key_env": t.api_key_env,
            "context_length": primary.context_length,
        },
        "providers": {
            "modelsaar": {
                "api": t.base_v1,
                "key_env": t.api_key_env,
                "transport": "chat_completions",
                "default_model": primary.name,
                "context_length": primary.context_length,
                "session_affinity_header": "X-ModelSaar-Session",
            }
        },
    }


def hermes_text(t: ClientTarget) -> str:
    vision_note = ""
    if any(a.name == "auto-vision" and a.vision for a in t.alias_list()):
        vision_note = (
            "\nOptional Telegram photo support: in auxiliary.vision select provider: main and model: auto-vision. "
            "The gateway currently reports this alias supports images. See docs/clients/hermes.md.\n"
        )
    return f"""# NousResearch Hermes Agent -> ModelSaar  (checked against hermes-agent.nousresearch.com docs 2026-10-11)

File: ~/.hermes/config.yaml (single source of truth); secrets in ~/.hermes/.env.
Each provider has ITS OWN credential setting (`key_env` / `api_key` / `key_cmd`). There is no generic
HERMES_* variable for custom endpoints, and OPENAI_BASE_URL applies only to the built-in openai-api provider.
`transport: chat_completions` (default) is what ModelSaar implements. `session_affinity_header` makes Hermes
send its conversation id in that header; ModelSaar reads X-ModelSaar-Session by default.
Interactive alternative: `hermes model` -> "Custom endpoint" -> URL {t.base_v1}.

~/.hermes/.env:
{t.api_key_env}=<your ModelSaar API key>

~/.hermes/config.yaml (merge; `modelsaar client-config hermes --apply` merges with a backup):
{yaml.safe_dump(hermes(t), sort_keys=False)}{vision_note}
"""


# --------------------------------------------------------------------------- #
# Claude Code (WO 3.4). Sources, read on CLAUDE_CODE_CHECKED (see docs/clients/claude-code.md):
#   ANTHROPIC_BASE_URL (no /v1; Claude Code appends /v1/messages), ANTHROPIC_AUTH_TOKEN (sent as
#   "Authorization: Bearer"), the user settings file ~/.claude/settings.json (strict JSON) with an "env"
#   object, and the ANTHROPIC_MODEL / ANTHROPIC_DEFAULT_{OPUS,SONNET,HAIKU}_MODEL model settings.
CLAUDE_CODE_CHECKED = "2026-12-08"
CLAUDE_CODE_DOCS = (
    "https://code.claude.com/docs/en/llm-gateway-connect",
    "https://code.claude.com/docs/en/llm-gateway-protocol",
    "https://code.claude.com/docs/en/settings",
    "https://code.claude.com/docs/en/env-vars",
)
KEY_PLACEHOLDER = "<your ModelSaar API key>"


def caller_id(key: str) -> str:
    """The key's 12-character display id (the prefix of its SHA-256, as the gateway's audit shows it). It
    authorizes nothing, so it can be printed to tell keys apart."""
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def masked_key(t: ClientTarget) -> str:
    if not t.api_key:
        return KEY_PLACEHOLDER
    return f"<hidden: ModelSaar API key from {t.api_key_file or 'the key file'}, caller id {caller_id(t.api_key)}>"


def redact(text: str, t: ClientTarget) -> str:
    """``text`` with the API key replaced by its masked form: everything printed goes through this."""
    return text.replace(t.api_key, masked_key(t)) if t.api_key else text


def _anthropic_base(t: ClientTarget) -> str:
    # Claude Code appends /v1/messages itself, so the base URL is the gateway root (no /v1).
    url = t.gateway_url.rstrip("/")
    if t.in_docker:
        url = url.replace("127.0.0.1", "host.docker.internal").replace("localhost", "host.docker.internal")
    return url


def claude_code(t: ClientTarget, reveal: bool = False) -> dict[str, Any]:
    """The ``env`` block for Claude Code's settings file. ``reveal`` puts the real key in (only for writing
    the file); otherwise the masked form stands in its place."""
    aliases = [a.name for a in t.alias_list()]
    primary = aliases[0]
    fast = "auto-fast" if "auto-fast" in aliases else primary
    token = t.api_key if (reveal and t.api_key) else masked_key(t)
    return {
        "env": {
            "ANTHROPIC_BASE_URL": _anthropic_base(t),
            "ANTHROPIC_AUTH_TOKEN": token,
            "ANTHROPIC_MODEL": primary,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": primary,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": primary,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": fast,
        }
    }


def claude_code_text(t: ClientTarget) -> str:
    env = claude_code(t)["env"]
    src = shlex.quote(t.api_key_file) if t.api_key_file else "<path to your ModelSaar api_keys file>"
    exports = "\n".join(
        f"export {k}={shlex.quote(v)}" if k != "ANTHROPIC_AUTH_TOKEN" else f"export {k}=\"$(awk 'NF && !/^#/ {{print $1; exit}}' {src})\""
        for k, v in env.items()
    )
    docs = "\n".join(f"  {u}" for u in CLAUDE_CODE_DOCS)
    return f"""# Claude Code -> ModelSaar  (checked against code.claude.com docs {CLAUDE_CODE_CHECKED})
{docs}

Claude Code speaks Anthropic Messages to the URL in ANTHROPIC_BASE_URL and appends /v1/messages itself, so the
base URL is the gateway root, without /v1. ANTHROPIC_AUTH_TOKEN is sent as "Authorization: Bearer <token>";
ModelSaar accepts that header (and x-api-key). The model settings name ModelSaar aliases: Anthropic model names
are not aliases here and would be refused (404 model_not_found). The haiku setting is also used for background
work. Whether Claude Code works end to end through ModelSaar is NOT RUN; see docs/clients/claude-code.md.

Key: read from {t.api_key_file or 'the API key file'} at render time; shown masked: {masked_key(t)}.

## Option 1: environment variables (the key is read from the key file by the shell, never printed)
{exports}

## Option 2: user settings file ~/.claude/settings.json (strict JSON; "env" object; merged, other settings kept)
`modelsaar client-config claude-code --apply` merges this with a backup and writes the real key into the file
(new file: mode 0600; an existing file keeps its mode). Do not put the key in a committed .claude/settings.json.

{json.dumps({"env": env}, indent=2)}
"""


# --------------------------------------------------------------------------- #
# Cursor (WO 3.6). Sources, read on CURSOR_CHECKED (see docs/clients/cursor.md). cursor.com/docs now redirects to
# docs.grok.com ("Grok Build"); its bring-your-own-key page says every request is routed through the vendor's servers
# for final prompt building, and no page read documents a custom base URL, /v1 handling or custom model names.
# Cursor staff answers on the official forum (CURSOR_SUPPORT, 2026-01-08 to 2026-05-25) name the setting
# "Override OpenAI Base URL", say requests to it still go through Cursor's backend, that localhost and LAN endpoints
# are not supported, and that a public HTTPS tunnel is the workaround. Text only: nothing is applied, the key is
# never read or printed, and no tunnel is provided.
CURSOR_CHECKED = "2026-12-08"
CURSOR_DOCS = (
    "https://cursor.com/docs/settings/api-keys (redirects to the next URL)",
    "https://docs.grok.com/build/agents-window/help/models-and-usage/api-keys",
    "https://docs.grok.com/build/agents-window/models-and-pricing",
    "https://docs.grok.com/build/agents-window/help/troubleshooting/network",
    "https://cursor.com/security (last updated 2026-08-25)",
)
CURSOR_SUPPORT = (
    "https://forum.cursor.com/t/add-an-option-to-add-local-model-in-the-same-machine-or-lan-with-just-the-ip-and-http/148311 (staff answer 2026-01-08)",
    "https://forum.cursor.com/t/how-can-i-use-a-local-llm-on-my-desktop-ai-computer/152419 (staff answers 2026-02-22, 2026-05-22, 2026-05-25)",
)


def cursor_text(t: ClientTarget) -> str:
    names = "\n".join(f"  {a.name}" for a in t.alias_list())
    docs = "\n".join(f"  {u}" for u in CURSOR_DOCS)
    support = "\n".join(f"  {u}" for u in CURSOR_SUPPORT)
    key_src = t.api_key_file or "~/.modelsaar/keys/api_keys"
    return f"""# Cursor -> ModelSaar  (sources checked {CURSOR_CHECKED}; real Cursor use is NOT RUN)
Official docs (cursor.com/docs now redirects to docs.grok.com, "Grok Build"):
{docs}
Cursor support statements (staff answers on the official forum, accessed {CURSOR_CHECKED}):
{support}

## Values ModelSaar serves
Base URL:  {t.base_v1}
API key:   {KEY_PLACEHOLDER}   (file: {key_src}; this command never reads or prints it)
Models (ModelSaar aliases):
{names}
Where they would go: Settings > Models > "Override OpenAI Base URL", per the staff answers; the key in the
OpenAI API key field, per the docs. The current docs do not show the base URL field. Whether the URL needs
/v1 and how custom model names are added are documented nowhere we read: unverified.

## These values do not work as printed: 127.0.0.1 is not reachable from Cursor
- Docs: all requests are routed through the vendor's servers for final prompt building, even with your
  own API key, and the key is sent with each request.
- Staff: a custom base URL request still goes through Cursor's backend; direct connections to localhost or
  a LAN IP are not supported; prompt building, context retrieval, Tab and Agent run on Cursor's side.
So the connection to the base URL comes from Cursor's servers, for which 127.0.0.1 is themselves, not your
machine. A gateway on loopback (the default) cannot be reached.

## The workaround and its cost (not provided by ModelSaar; not tested: NOT RUN)
Staff name a public HTTPS endpoint, for example an ngrok or Cloudflare tunnel, entered as the base URL
(with /v1 for ModelSaar). This is no longer local-only use:
- The tunnel exposes the gateway beyond this machine, to the internet. Anyone who finds the URL can
  reach the gateway's API. Ordinary API-key authentication protects it only if security.trust_loopback
  stays disabled (the default). That is why: never combine a tunnel or proxy with security.trust_loopback.
  The tunnel's forwarded requests arrive from 127.0.0.1, and with that setting on, a request from 127.0.0.1
  that carries no credential is accepted, so anyone with the URL would be accepted with no key.
- Every prompt is forwarded through Cursor's servers, and through the tunnel provider's network, before it
  reaches ModelSaar; the key goes with it. The docs say their zero data retention policy does not apply
  with your own API key. The models still run on your hardware, but the traffic does not stay on it.
- The admin API and console share the gateway's port: forward only /v1 paths if your proxy can.
- Use a dedicated API key you can revoke, and close the tunnel when you are done.
To keep everything on this machine, do not use Cursor with ModelSaar; use a client that connects to
127.0.0.1 itself.
"""


# --------------------------------------------------------------------------- #
# Cline (WO 3.7). Sources, read on CLINE_CHECKED (see docs/clients/cline.md). Provider type chosen: "OpenAI
# Compatible". Cline's docs do not state its wire format, so its source was read: the OpenAI-compatible provider is
# @ai-sdk/openai-compatible (createOpenAICompatible with baseURL, includeUsage: true), requests go through
# streamText (streamed), tools are native API tools built from the tool definitions (no XML tool-tag path found in
# the files read), and tool results go back as role "tool" messages. That is the gateway's Chat Completions path,
# the one with native tool calls and pinned tool round trips. The Anthropic provider was not chosen: the files read
# show prompt caching and reasoning signatures on that path, which the Messages translation records as advisory or
# refuses. Text only: Cline is configured in its UI; nothing is applied and the key is never read or printed.
CLINE_CHECKED = "2026-12-08"
CLINE_DOCS = (
    "https://docs.cline.bot/provider-config/openai-compatible",
    "https://docs.cline.bot/provider-config/anthropic",
    "https://docs.cline.bot/running-models-locally/overview",
    "https://docs.cline.bot/getting-started/config",
)
CLINE_SOURCE = (
    "https://github.com/cline/cline/blob/main/sdk/packages/llms/src/providers/vendors/openai-compatible.ts",
    "https://github.com/cline/cline/blob/main/sdk/packages/llms/src/providers/ai-sdk.ts",
    "https://github.com/cline/cline/blob/main/sdk/packages/llms/src/providers/vendors/anthropic.ts",
)


def cline_text(t: ClientTarget) -> str:
    aliases = t.alias_list()
    docs = "\n".join(f"  {u}" for u in CLINE_DOCS)
    source = "\n".join(f"  {u}" for u in CLINE_SOURCE)
    key_src = t.api_key_file or "~/.modelsaar/keys/api_keys"
    rows = "\n".join(
        f"  {a.name:<16} context window {a.context_length:>7}   image support {'yes' if a.vision else 'no':<3}   "
        f"Computer Use (tool/function calling) {'yes' if a.tools else 'no'}"
        for a in aliases
    )
    return f"""# Cline -> ModelSaar  (sources checked {CLINE_CHECKED}; a real Cline run is NOT RUN)
Official docs:
{docs}
Cline source (github.com/cline/cline, branch main, read {CLINE_CHECKED}; no commit pinned):
{source}

## Provider type: OpenAI Compatible (why)
Cline's docs do not say how tools are sent, so its source was read. Its OpenAI-compatible provider uses
@ai-sdk/openai-compatible, which posts to <Base URL>/chat/completions; requests are streamed with usage,
tools are native API tools, and tool results go back as role "tool" messages. ModelSaar serves exactly that
on /v1/chat/completions, and keeps a tool follow-up on the deployment that issued the call
(failover_allowed=false). The Anthropic provider is not used here: on that path the source shows prompt
caching and reasoning signatures, and the docs show extended thinking; the Messages translation records
caching as advisory and refuses thinking.

## Settings (Cline panel > settings > API Provider: "OpenAI Compatible")
Base URL:  {t.base_v1}
API Key:   {KEY_PLACEHOLDER}   (file: {key_src}; this command never reads or prints it)
Model ID:  {aliases[0].name}
Model Configuration, per alias (enter the values for the alias you choose):
{rows}
"yes" only where the capability is verified as supported; unsupported and unknown both show "no" (unknown
never qualifies). Set "Image Support" only for an alias that has it: ModelSaar refuses an image for an
alias without a vision deployment rather than dropping it. Max Output Tokens: leave unset or within the
deployment's limit.

## Notes
- Cline's docs show local servers on localhost URLs, so its requests leave from your machine and a gateway
  on 127.0.0.1 should be reachable (inferred, not tested: NOT RUN). A container or a remote workspace needs a
  reachable host (see --docker).
- Settings live in Cline's panel (stored under ~/.cline/data/settings/providers.json); keep the key out of
  any project folder.
- Whether the base URL needs /v1 is not stated by Cline's docs; their OpenAI-compatible example includes it.
  Whether a real Cline release works end to end through ModelSaar is NOT RUN; see docs/clients/cline.md.
"""


# --------------------------------------------------------------------------- #
def render(client: str, t: ClientTarget) -> str:
    if client == "open-webui":
        return open_webui(t)
    if client == "openclaw":
        return openclaw_text(t)
    if client == "opencode":
        return opencode_text(t, v2=False)
    if client == "opencode-v2":
        return opencode_text(t, v2=True)
    if client == "hermes":
        return hermes_text(t)
    if client == "claude-code":
        return claude_code_text(t)
    if client == "cursor":
        return cursor_text(t)
    if client == "cline":
        return cline_text(t)
    raise ValueError(f"unknown client {client}; choose one of {CLIENTS}")


def _deep_merge(base: Any, patch: Any) -> Any:
    if isinstance(base, dict) and isinstance(patch, dict):
        out = dict(base)
        for k, v in patch.items():
            out[k] = _deep_merge(out.get(k), v) if k in out else v
        return out
    return patch


def default_path(client: str) -> Path | None:
    home = Path.home()
    return {
        "openclaw": home / ".openclaw" / "openclaw.json",
        "opencode": home / ".config" / "opencode" / "opencode.json",
        "opencode-v2": home / ".config" / "opencode" / "opencode.json",
        "hermes": home / ".hermes" / "config.yaml",
        "claude-code": home / ".claude" / "settings.json",
    }.get(client)


def proposed_patch(client: str, t: ClientTarget) -> dict[str, Any] | None:
    if client == "openclaw":
        return openclaw(t)
    if client == "opencode":
        return opencode_v1(t)
    if client == "opencode-v2":
        return opencode_v2(t)
    if client == "hermes":
        return hermes(t)
    if client == "claude-code":
        if not t.api_key:
            raise ValueError(f"no ModelSaar API key found in {t.api_key_file or 'the API key file'}; create one (`modelsaar init`) before --apply/--dry-run")
        return claude_code(t, reveal=True)
    return None


def apply_patch(client: str, t: ClientTarget, path: Path | None = None, dry_run: bool = True) -> dict[str, Any]:
    """Merge the proposed snippet into the client's config file.

    Returns {path, existed, backup, before, after, applied}. Idempotent: re-applying yields no change.
    """
    patch = proposed_patch(client, t)
    if patch is None:
        raise ValueError(f"{client} is configured through its UI/env; nothing to apply")
    path = path or default_path(client)
    assert path is not None
    existed = path.exists()
    text = path.read_text(encoding="utf-8") if existed else ""
    is_yaml = path.suffix in (".yaml", ".yml")
    if existed and text.strip():
        try:
            current = yaml.safe_load(text) if is_yaml else json.loads(text)
        except Exception as e:
            raise ValueError(
                f"{path} is not parseable as {'YAML' if is_yaml else 'strict JSON'} ({e}); "
                "it may use JSON5/JSONC comments. Merge the printed snippet manually."
            ) from e
    else:
        current = {}
    if client in ("opencode", "opencode-v2") and isinstance(current, dict):
        if client == "opencode" and "providers" in current:
            raise ValueError("this file uses the OpenCode V2 schema (`providers`); use `client-config opencode-v2`")
        if client == "opencode-v2" and "provider" in current:
            raise ValueError("this file uses the OpenCode V1 schema (`provider`); use `client-config opencode`")
    merged = _deep_merge(current or {}, patch)
    after = yaml.safe_dump(merged, sort_keys=False) if is_yaml else json.dumps(merged, indent=2) + "\n"
    changed = after != text
    result = {"path": str(path), "existed": existed, "backup": None, "changed": changed, "applied": False, "after": after,
              "mode": stat.S_IMODE(path.stat().st_mode) if existed else 0o600}  # fmt: skip
    if dry_run or not changed:
        return result
    path.parent.mkdir(parents=True, exist_ok=True)
    # Preserve the existing mode (never weaken it); new files are private because the snippet
    # carries the gateway API key.
    mode = stat.S_IMODE(path.stat().st_mode) if existed else 0o600
    if existed:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = path.with_name(path.name + f".bak-{stamp}")
        n = 1
        while backup.exists():
            n += 1
            backup = path.with_name(path.name + f".bak-{stamp}-{n}")
        _write_with_mode(backup, text, mode)
        result["backup"] = str(backup)
    tmp = path.with_name(path.name + ".tmp")
    _write_with_mode(tmp, after, mode)
    tmp.replace(path)
    result["applied"] = True
    return result


def _write_with_mode(target: Path, content: str, mode: int) -> None:
    """Create ``target`` with ``mode`` from the first byte (O_EXCL: never follow a planted symlink)."""
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(target, mode)  # the open() mode is subject to umask; enforce the intended bits
    except Exception:
        try:
            target.unlink()
        except OSError:
            pass
        raise
