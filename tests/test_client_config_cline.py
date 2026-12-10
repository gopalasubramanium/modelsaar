"""WO 3.7: ``modelsaar client-config cline``.

Sources read 2026-12-08 (docs/clients/cline.md): Cline's provider docs (docs.cline.bot) and, because the docs do not
state the wire format, Cline's source on github.com/cline/cline (branch main). The OpenAI-compatible provider uses
@ai-sdk/openai-compatible with the configured base URL, streams with usage, sends native API tools and returns tool
results as role "tool" messages, so the target chooses Cline's "OpenAI Compatible" provider and ModelSaar's Chat
Completions path. The target is text only: it prints the provider type and why, the base URL with /v1, a key
placeholder and the key file's path, the model id and per-alias model configuration. Nothing is applied and the key
is never read or printed.

Fixtures only: no Cline run (NOT RUN), and no real user settings file is read or written. The Cline-shaped protocol
tests are in tests/test_protocol_cline.py.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from modelsaar.clientconfig import (
    CLIENTS,
    CLINE_CHECKED,
    CLINE_DOCS,
    CLINE_SOURCE,
    KEY_PLACEHOLDER,
    AliasInfo,
    ClientTarget,
    apply_patch,
    default_path,
    proposed_patch,
    render,
)

KEY = "msk_WO37-cline-SECRET-0123456789abcdef"


def _target(**kw) -> ClientTarget:
    aliases = [AliasInfo("auto", 32768, True, False), AliasInfo("auto-fast", 8192, True, False), AliasInfo("vision", 16384, False, True)]
    return ClientTarget("http://127.0.0.1:8484/", aliases=aliases, api_key_file="/keys/api_keys", **kw)


def test_client_config_cline_is_a_text_only_target_with_dated_sources():
    assert "cline" in CLIENTS
    assert CLINE_CHECKED == "2026-12-08"
    assert CLINE_DOCS == (
        "https://docs.cline.bot/provider-config/openai-compatible",
        "https://docs.cline.bot/provider-config/anthropic",
        "https://docs.cline.bot/running-models-locally/overview",
        "https://docs.cline.bot/getting-started/config",
    )
    assert CLINE_SOURCE == (
        "https://github.com/cline/cline/blob/main/sdk/packages/llms/src/providers/vendors/openai-compatible.ts",
        "https://github.com/cline/cline/blob/main/sdk/packages/llms/src/providers/ai-sdk.ts",
        "https://github.com/cline/cline/blob/main/sdk/packages/llms/src/providers/vendors/anthropic.ts",
    )
    # Configured in Cline's panel: no settings file is written, no patch.
    assert default_path("cline") is None
    assert proposed_patch("cline", _target()) is None


def test_client_config_cline_renders_the_provider_type_and_why():
    out = render("cline", _target())
    assert out.splitlines()[0] == "# Cline -> ModelSaar  (sources checked 2026-12-08; a real Cline run is NOT RUN)"
    docs = out.split("Official docs:\n", 1)[1].split("Cline source (github.com/cline/cline, branch main, read 2026-12-08; no commit pinned):\n", 1)
    assert docs[0].splitlines() == [f"  {u}" for u in CLINE_DOCS]
    assert docs[1].split("\n\n", 1)[0].splitlines() == [f"  {u}" for u in CLINE_SOURCE]
    why = " ".join(out.split("## Provider type: OpenAI Compatible (why)\n", 1)[1].split("\n## ", 1)[0].split())
    assert why.startswith("Cline's docs do not say how tools are sent, so its source was read.")
    assert "uses @ai-sdk/openai-compatible, which posts to <Base URL>/chat/completions; requests are streamed with usage, tools are native API tools, and tool results go back as role \"tool\" messages." in why
    assert "keeps a tool follow-up on the deployment that issued the call (failover_allowed=false)" in why
    assert "the Messages translation records caching as advisory and refuses thinking." in why


def test_client_config_cline_renders_base_url_key_placeholder_model_and_per_alias_configuration():
    out = render("cline", _target())
    assert '## Settings (Cline panel > settings > API Provider: "OpenAI Compatible")\n' in out
    assert "Base URL:  http://127.0.0.1:8484/v1\n" in out
    assert f"API Key:   {KEY_PLACEHOLDER}   (file: /keys/api_keys; this command never reads or prints it)" in out
    assert "Model ID:  auto\n" in out
    rows = out.split("(enter the values for the alias you choose):\n", 1)[1].split('\n"yes" only where', 1)[0].splitlines()
    assert [r.split()[0] for r in rows] == ["auto", "auto-fast", "vision"]
    assert " ".join(rows[0].split()) == "auto context window 32768 image support no Computer Use (tool/function calling) yes"
    assert " ".join(rows[2].split()) == "vision context window 16384 image support yes Computer Use (tool/function calling) no"
    flat = " ".join(out.split())
    assert '"yes" only where the capability is verified as supported; unsupported and unknown both show "no" (unknown never qualifies).' in flat
    assert "ModelSaar refuses an image for an alias without a vision deployment rather than dropping it." in flat
    assert "a gateway on 127.0.0.1 should be reachable (inferred, not tested: NOT RUN)" in flat
    assert "Whether the base URL needs /v1 is not stated by Cline's docs; their OpenAI-compatible example includes it." in flat
    assert "Whether a real Cline release works end to end through ModelSaar is NOT RUN" in flat
    # Without aliases the `auto` placeholder is the model id; without a key file path the default location is named.
    bare = render("cline", ClientTarget("http://127.0.0.1:8484"))
    assert "Model ID:  auto\n" in bare and "(file: ~/.modelsaar/keys/api_keys;" in bare


def test_client_config_cline_never_prints_a_key_even_when_one_is_set():
    out = render("cline", _target(api_key=KEY))
    assert KEY not in out and KEY_PLACEHOLDER in out


def test_client_config_cline_docker_flag_changes_only_the_host():
    assert "Base URL:  http://host.docker.internal:8484/v1\n" in render("cline", _target(in_docker=True))


def test_client_config_cline_apply_is_refused_and_writes_nothing(tmp_path: Path):
    for dry in (True, False):
        with pytest.raises(ValueError, match="cline is configured through its UI/env; nothing to apply"):
            apply_patch("cline", _target(), tmp_path / "providers.json", dry_run=dry)
    assert list(tmp_path.iterdir()) == []


def _cli(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    src = str(Path(__file__).resolve().parents[1] / "src")
    return subprocess.run([sys.executable, "-m", "modelsaar.cli", *args], capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONPATH": src, **env})  # fmt: skip


def test_client_config_cline_cli_prints_the_settings_and_no_key(fake, tmp_path: Path):
    home = tmp_path / "home"
    env = {"MODELSAAR_HOME": str(home / ".modelsaar"), "HOME": str(home)}  # no real user file is touched
    assert _cli(["init", "--endpoint", f"http://127.0.0.1:{fake.port}", "--type", "ollama"], env).returncode == 0
    key_file = home / ".modelsaar" / "keys" / "api_keys"
    key = next(ln.strip() for ln in key_file.read_text().splitlines() if ln.strip() and not ln.startswith("#"))
    before = sorted(p.relative_to(home) for p in home.rglob("*"))

    r = _cli(["client-config", "cline"], env)
    assert r.returncode == 0, r.stderr
    assert key not in r.stdout and key not in r.stderr
    assert "# Cline -> ModelSaar  (sources checked 2026-12-08; a real Cline run is NOT RUN)" in r.stdout
    assert "Base URL:  http://127.0.0.1:" in r.stdout and "/v1\n" in r.stdout
    assert f"API Key:   {KEY_PLACEHOLDER}   (file: {key_file};" in r.stdout
    assert "Model ID:  " in r.stdout and "context window" in r.stdout

    app = _cli(["client-config", "cline", "--apply", "--path", str(tmp_path / "x.json")], env)
    assert app.returncode != 0 and "cline is configured through its UI/env; nothing to apply" in app.stderr
    assert key not in app.stdout and key not in app.stderr
    assert not (tmp_path / "x.json").exists()
    assert sorted(p.relative_to(home) for p in home.rglob("*")) == before, "client-config cline writes nothing"
