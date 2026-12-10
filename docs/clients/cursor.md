# Cursor -> ModelSaar (WO 3.6)

`modelsaar client-config cursor` prints the values ModelSaar serves for Cursor: the base URL, where the key is, and
the model names. It also explains why those values do not work against a gateway on `127.0.0.1`. Test status:
fixture tests (`tests/test_client_config_cursor.py`, `-k "client_config and cursor"`). Real Cursor use through
ModelSaar is **NOT RUN**: no Cursor release was configured or run against ModelSaar. <!-- claim: E03 -->
<!-- claim: VC07 --> <!-- claim: VC10 -->

There is no Cursor-shaped protocol test: NOT RUN. Cursor's request shape is not documented, and its requests
come from Cursor's servers rather than from your machine, so none was invented. <!-- claim: VC11 -->

## Sources (all read 2026-12-08)

There are two kinds of source, and they are kept apart below.

### Official documentation

`https://cursor.com/docs/settings/api-keys`, `https://cursor.com/docs/models`, `https://cursor.com/docs` and the
old `docs.cursor.com/settings/*` pages now redirect to `docs.grok.com`. The `cursor.com/security` banner says Cursor
is now Grok Build. The pages read:

* <https://docs.grok.com/build/agents-window/help/models-and-usage/api-keys> (no date shown). This is the
  bring-your-own-key page. It says:
  * Keys are entered per provider (OpenAI, Anthropic, Google, Azure OpenAI, AWS Bedrock) under the settings'
    Models section.
  * All requests are routed through the vendor's servers for final prompt building.
  * Your key is sent to their backend with every request, but it is not stored.
  * Your own keys work only with chat models, and Tab completion keeps the built-in models.
  * The zero data retention policy does not apply when you use your own keys.
* <https://docs.grok.com/build/agents-window/models-and-pricing> (no date shown): which plans allow your own API
  keys.
* <https://docs.grok.com/build/agents-window/help/troubleshooting/network> (no date shown): AI requests go from
  your machine to the vendor's servers.
* <https://cursor.com/security> (last updated August 25, 2026): the app makes requests to Cursor backend domains.
* <https://docs.grok.com/llms.txt> and the index <https://docs.grok.com/build>, searched for a base-URL setting.

The current documentation does not mention any of these:

* a custom base URL or "Override OpenAI Base URL" field;
* whether a base URL takes `/v1`;
* how to add custom model names;
* `localhost`, `127.0.0.1` or tunnels.

### Cursor support statements (official forum, staff answers)

These are answers by a Cursor team member on the official forum, not documentation. The poster carries the
forum's team flair; the forum's own "staff" flag is not set on these posts. Each answer is dated below.

* <https://forum.cursor.com/t/add-an-option-to-add-local-model-in-the-same-machine-or-lan-with-just-the-ip-and-http/148311>,
  answered 2026-01-08:
  * Cursor supports an "Override OpenAI Base URL" option in the model settings.
  * All requests go through Cursor's servers to build prompts.
  * Direct connections to localhost or a LAN IP are not supported yet.
  * The only option is ngrok or a similar tunnel, which needs a publicly accessible HTTPS endpoint.
* <https://forum.cursor.com/t/how-can-i-use-a-local-llm-on-my-desktop-ai-computer/152419>:
  * 2026-02-22: names Settings > Models > Override OpenAI Base URL, and says to expose the local server as a
    public HTTPS endpoint.
  * 2026-05-22: says three things:
    * Even with a custom endpoint the request goes through Cursor's backend, and a full bypass is an
      architectural limitation.
    * Prompt building, context retrieval, Tab and Agent run on Cursor's side.
    * The workaround is ngrok or Cloudflare Tunnel.
  * 2026-05-25: which endpoint is used is decided by the API key, not the model name.

None of these answers says whether the base URL needs `/v1` or how custom model names are added. One answer
mentions a known payload-format issue with custom endpoints. The exact current UI, the base-URL suffix and how
custom models behave remain **unverified**. That any of this works with ModelSaar is NOT RUN. <!-- claim: E03 -->

## What it prints

```text
$ modelsaar client-config cursor
# Cursor -> ModelSaar  (sources checked 2026-12-08; real Cursor use is NOT RUN)
Official docs (cursor.com/docs now redirects to docs.grok.com, "Grok Build"):
  ...
Cursor support statements (staff answers on the official forum, accessed 2026-12-08):
  ...

## Values ModelSaar serves
Base URL:  http://127.0.0.1:8484/v1
API key:   <your ModelSaar API key>   (file: /home/me/.modelsaar/keys/api_keys; this command never reads or prints it)
Models (ModelSaar aliases):
  auto
  auto-fast
Where they would go: Settings > Models > "Override OpenAI Base URL", per the staff answers; the key in the
OpenAI API key field, per the docs. ...
```

(The path is illustrative.) The rest of the output repeats the two sections below in short form.

* **Base URL:** the gateway with `/v1`, which is the form ModelSaar serves to OpenAI-style clients. Whether
  Cursor wants `/v1` is unverified.
* **Key:** a placeholder and the key file's path. The command does not read the key file and prints no key.
* **Models:** the alias names that currently have a usable deployment, or `auto` when none does. A name that is
  not a ModelSaar alias gets `404 model_not_found`.
* **Nothing is applied.** Cursor is configured in its own UI, so `--apply` and `--dry-run` stop with "cursor is
  configured through its UI/env; nothing to apply" and write nothing.

## Why `127.0.0.1` does not work

Both kinds of source agree. The docs say every request is routed through the vendor's servers. The staff answers
say a custom base URL request still goes through Cursor's backend, and that direct localhost or LAN connections
are not supported. So the connection to your base URL comes from Cursor's servers. For them, `127.0.0.1` is
themselves, not your machine. ModelSaar binds to `127.0.0.1` by default, so the printed values cannot work as they
are. This was not tested: NOT RUN. <!-- claim: E03 -->

## The tunnel workaround, and what it costs

The staff answers name the workaround: a public HTTPS endpoint, for example an ngrok or Cloudflare tunnel. You
would enter that URL, plus `/v1` for ModelSaar, as the base URL. ModelSaar ships no tunnel, and no tunnel was
tested with Cursor: NOT RUN. <!-- claim: E03 -->

**A tunnel does not keep this local.** The models still run on your hardware, but:

* **The gateway is exposed beyond this machine**, to the internet. Anyone who finds the URL can call it.
  Ordinary API-key authentication protects it only if `security.trust_loopback` stays disabled, which is the
  default.
* **That is why: never combine a tunnel or proxy with `security.trust_loopback`.** The tunnel's forwarded
  requests arrive from `127.0.0.1`. With that setting on, a request from `127.0.0.1` that carries no credential
  is accepted, so anyone with the URL would be accepted without a key
  ([installation.md, "Trust loopback"](../installation.md)).
* **Every prompt goes through Cursor's servers** and through the tunnel provider's network before it reaches
  ModelSaar. Your ModelSaar key travels with it. The docs say their zero data retention policy does not apply when
  you use your own key.
* **The admin API and console listen on the same port.** Forward only `/v1` paths if your proxy can.
* **Use a dedicated API key that you can revoke**, and close the tunnel when you are done.

To keep every prompt on your machine, do not use Cursor with ModelSaar. Use a client that connects to
`127.0.0.1` itself, such as [OpenCode](opencode.md) or [Claude Code](claude-code.md).

WO 3.6 adds no tunnel, no auth change and no Cursor plugin.
