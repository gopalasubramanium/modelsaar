"""WO 3.6: ``modelsaar client-config cursor``.

Sources read 2026-12-08 (docs/clients/cursor.md). Official docs: cursor.com/docs now redirects to docs.grok.com
("Grok Build"); the bring-your-own-key page says every request is routed through the vendor's servers for final
prompt building, and no page read documents a custom base URL, /v1 handling or custom model names. Cursor support
statements: staff answers on the official forum (2026-01-08 to 2026-05-25) name "Override OpenAI Base URL", say
requests to it still go through Cursor's backend, that localhost and LAN endpoints are not supported, and that a
public HTTPS tunnel is the workaround. The target is text only: it prints the values ModelSaar serves (base URL with
/v1, a key placeholder and the key file's path, the alias names), both kinds of source, why 127.0.0.1 is unreachable,
and the tunnel workaround with its cost (not local-only). Nothing is applied, the key is never read or printed, and
no tunnel is provided.

Fixtures only: no Cursor run (NOT RUN), and no real user settings file is read or written.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from modelsaar.clientconfig import (
    CLIENTS,
    CURSOR_CHECKED,
    CURSOR_DOCS,
    CURSOR_SUPPORT,
    KEY_PLACEHOLDER,
    AliasInfo,
    ClientTarget,
    apply_patch,
    default_path,
    proposed_patch,
    render,
)

KEY = "msk_WO36-cursor-SECRET-0123456789abcdef"


def _target(**kw) -> ClientTarget:
    aliases = [AliasInfo("auto", 32768, True, False), AliasInfo("auto-fast", 8192, True, False), AliasInfo("vision", 16384, False, True)]
    return ClientTarget("http://127.0.0.1:8484/", aliases=aliases, api_key_file="/keys/api_keys", **kw)


def test_client_config_cursor_is_a_text_only_target_with_dated_sources():
    assert "cursor" in CLIENTS
    assert CURSOR_CHECKED == "2026-12-08"
    assert CURSOR_DOCS == (
        "https://cursor.com/docs/settings/api-keys (redirects to the next URL)",
        "https://docs.grok.com/build/agents-window/help/models-and-usage/api-keys",
        "https://docs.grok.com/build/agents-window/models-and-pricing",
        "https://docs.grok.com/build/agents-window/help/troubleshooting/network",
        "https://cursor.com/security (last updated 2026-08-25)",
    )
    assert CURSOR_SUPPORT == (
        "https://forum.cursor.com/t/add-an-option-to-add-local-model-in-the-same-machine-or-lan-with-just-the-ip-and-http/148311 (staff answer 2026-01-08)",
        "https://forum.cursor.com/t/how-can-i-use-a-local-llm-on-my-desktop-ai-computer/152419 (staff answers 2026-02-22, 2026-05-22, 2026-05-25)",
    )
    # Configured in Cursor's UI: no settings file, no patch.
    assert default_path("cursor") is None
    assert proposed_patch("cursor", _target()) is None


def test_client_config_cursor_renders_base_url_key_placeholder_and_model_names():
    out = render("cursor", _target())
    assert out.splitlines()[0] == "# Cursor -> ModelSaar  (sources checked 2026-12-08; real Cursor use is NOT RUN)"
    # Official docs and support statements are listed apart, each with its date.
    docs = out.split('Official docs (cursor.com/docs now redirects to docs.grok.com, "Grok Build"):\n', 1)[1]
    docs, support = docs.split("Cursor support statements (staff answers on the official forum, accessed 2026-12-08):\n", 1)
    assert docs.splitlines() == [f"  {u}" for u in CURSOR_DOCS]
    assert support.split("\n\n", 1)[0].splitlines() == [f"  {u}" for u in CURSOR_SUPPORT]
    assert "Base URL:  http://127.0.0.1:8484/v1\n" in out
    assert f"API key:   {KEY_PLACEHOLDER}   (file: /keys/api_keys; this command never reads or prints it)" in out
    models = out.split("Models (ModelSaar aliases):\n", 1)[1].split("\nWhere they would go", 1)[0]
    assert models.splitlines() == ["  auto", "  auto-fast", "  vision"]
    flat = " ".join(out.split())
    assert 'Where they would go: Settings > Models > "Override OpenAI Base URL", per the staff answers;' in flat
    assert "The current docs do not show the base URL field." in flat
    assert "Whether the URL needs /v1 and how custom model names are added are documented nowhere we read: unverified." in flat
    # Without a key file path the default location is named; with no aliases the `auto` placeholder is listed.
    bare = render("cursor", ClientTarget("http://127.0.0.1:8484"))
    assert "(file: ~/.modelsaar/keys/api_keys;" in bare and "aliases):\n  auto\nWhere" in bare


def test_client_config_cursor_renders_server_routing_reachability_remedy_and_trade_off():
    out = render("cursor", _target())
    reach = out.split("## These values do not work as printed: 127.0.0.1 is not reachable from Cursor\n", 1)[1]
    reach, work = reach.split("## The workaround and its cost (not provided by ModelSaar; not tested: NOT RUN)\n", 1)
    r = " ".join(reach.split())
    # What the docs say, and what the staff answers say, each attributed.
    assert "- Docs: all requests are routed through the vendor's servers for final prompt building, even with your own API key" in r
    assert "- Staff: a custom base URL request still goes through Cursor's backend; direct connections to localhost or a LAN IP are not supported;" in r
    assert "Tab and Agent run on Cursor's side" in r
    assert "A gateway on loopback (the default) cannot be reached." in r
    # The workaround is named by staff and labelled NOT RUN (heading above); it is not local-only.
    w = " ".join(work.split())
    assert w.startswith("Staff name a public HTTPS endpoint, for example an ngrok or Cloudflare tunnel, entered as the base URL (with /v1 for ModelSaar). This is no longer local-only use:")
    assert "The tunnel exposes the gateway beyond this machine, to the internet." in w
    assert "Ordinary API-key authentication protects it only if security.trust_loopback stays disabled (the default)." in w
    assert "Every prompt is forwarded through Cursor's servers, and through the tunnel provider's network, before it reaches ModelSaar" in w
    assert "zero data retention policy does not apply with your own API key" in w
    assert "The models still run on your hardware, but the traffic does not stay on it." in w
    assert "stays disabled (the default). That is why: never combine a tunnel or proxy with security.trust_loopback." in w
    assert "a request from 127.0.0.1 that carries no credential is accepted, so anyone with the URL would be accepted with no key." in w
    assert "forward only /v1 paths" in w and "dedicated API key you can revoke" in w
    assert "To keep everything on this machine, do not use Cursor with ModelSaar" in w


def test_client_config_cursor_never_prints_a_key_even_when_one_is_set():
    out = render("cursor", _target(api_key=KEY))
    assert KEY not in out and KEY_PLACEHOLDER in out


def test_client_config_cursor_docker_flag_changes_only_the_host():
    out = render("cursor", _target(in_docker=True))
    assert "Base URL:  http://host.docker.internal:8484/v1\n" in out


def test_client_config_cursor_apply_is_refused_and_writes_nothing(tmp_path: Path):
    target = tmp_path / "cursor.json"
    for dry in (True, False):
        with pytest.raises(ValueError, match="cursor is configured through its UI/env; nothing to apply"):
            apply_patch("cursor", _target(), target, dry_run=dry)
    assert list(tmp_path.iterdir()) == []


def _cli(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    src = str(Path(__file__).resolve().parents[1] / "src")
    return subprocess.run([sys.executable, "-m", "modelsaar.cli", *args], capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONPATH": src, **env})  # fmt: skip


def test_client_config_cursor_cli_prints_the_values_and_no_key(fake, tmp_path: Path):
    home = tmp_path / "home"
    env = {"MODELSAAR_HOME": str(home / ".modelsaar"), "HOME": str(home)}  # no real user file is touched
    assert _cli(["init", "--endpoint", f"http://127.0.0.1:{fake.port}", "--type", "ollama"], env).returncode == 0
    key_file = home / ".modelsaar" / "keys" / "api_keys"
    key = next(ln.strip() for ln in key_file.read_text().splitlines() if ln.strip() and not ln.startswith("#"))
    before = sorted(p.relative_to(home) for p in home.rglob("*"))

    r = _cli(["client-config", "cursor"], env)
    assert r.returncode == 0, r.stderr
    assert key not in r.stdout and key not in r.stderr
    assert "# Cursor -> ModelSaar  (sources checked 2026-12-08; real Cursor use is NOT RUN)" in r.stdout
    assert "Base URL:  http://127.0.0.1:" in r.stdout and "/v1\n" in r.stdout
    assert f"API key:   {KEY_PLACEHOLDER}   (file: {key_file};" in r.stdout
    assert "aliases):\n  auto\n" in r.stdout and "Override OpenAI Base URL" in r.stdout

    app = _cli(["client-config", "cursor", "--apply", "--path", str(tmp_path / "x.json")], env)
    assert app.returncode != 0 and "cursor is configured through its UI/env; nothing to apply" in app.stderr
    assert key not in app.stdout and key not in app.stderr
    assert not (tmp_path / "x.json").exists()
    assert sorted(p.relative_to(home) for p in home.rglob("*")) == before, "client-config cursor writes nothing"
