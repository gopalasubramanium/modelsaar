"""WO 3.4: ``modelsaar client-config claude-code``.

Claude Code reads ANTHROPIC_BASE_URL (the gateway root; it appends /v1/messages) and ANTHROPIC_AUTH_TOKEN (sent as
``Authorization: Bearer``) from the environment or from the ``env`` object of ~/.claude/settings.json (strict JSON),
per code.claude.com docs read 2026-12-08 (docs/clients/claude-code.md). The key is read from the ModelSaar key file
at render time. Choice recorded here: it is masked in everything printed, including with ``--apply`` and
``--dry-run``; only the settings file written by ``--apply`` holds it. ``--apply`` keeps the existing rules: merge
with unrelated settings kept, a backup, an existing file's mode preserved, a new file created 0600.

Fixtures only, in temporary directories with HOME pointed at them: no real user settings file is read or written.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from modelsaar.clientconfig import (
    CLAUDE_CODE_CHECKED,
    CLAUDE_CODE_DOCS,
    CLIENTS,
    AliasInfo,
    ClientTarget,
    apply_patch,
    caller_id,
    default_path,
    proposed_patch,
    redact,
    render,
)

KEY = "msk_WO34-claude-code-SECRET-0123456789abcdef"
ENV_KEYS = ["ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL"]


def _target(key: str | None = KEY, aliases: list[AliasInfo] | None = None) -> ClientTarget:
    aliases = aliases if aliases is not None else [AliasInfo("auto", 32768, True, False), AliasInfo("auto-fast", 8192, True, False)]
    return ClientTarget("http://127.0.0.1:8484/", aliases=aliases, api_key=key, api_key_file="/keys/api_keys")


def _mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


POSIX = os.name != "nt"


def _set_mode(p: Path, mode: int) -> int:
    """chmod ``p`` and return the mode the OS then reports. On POSIX that is ``mode``; Windows has no permission
    bits (access follows the folder's ACL, docs/platforms.md) and reports 0o666, or 0o444 when read-only, so the
    tests compare against what was really set: the preservation check stays exact on every OS."""
    os.chmod(p, mode)
    actual = _mode(p)
    assert actual == mode if POSIX else actual in (0o666, 0o444)
    return actual


def test_client_config_claude_code_is_a_target_with_the_documented_settings_file():
    assert "claude-code" in CLIENTS
    assert default_path("claude-code") == Path.home() / ".claude" / "settings.json"
    assert CLAUDE_CODE_CHECKED == "2026-12-08"
    assert CLAUDE_CODE_DOCS == (
        "https://code.claude.com/docs/en/llm-gateway-connect",
        "https://code.claude.com/docs/en/llm-gateway-protocol",
        "https://code.claude.com/docs/en/settings",
        "https://code.claude.com/docs/en/env-vars",
    )
    assert KEY not in repr(_target()) and KEY not in str(_target()), "the key is not in the target's repr"


def test_client_config_claude_code_renders_base_url_token_models_and_sources_with_the_key_masked():
    out = render("claude-code", _target())
    assert KEY not in out, "the rendered text never carries the key"
    masked = f"<hidden: ModelSaar API key from /keys/api_keys, caller id {caller_id(KEY)}>"
    assert masked in out and len(caller_id(KEY)) == 12
    assert f"checked against code.claude.com docs {CLAUDE_CODE_CHECKED}" in out
    for url in CLAUDE_CODE_DOCS:
        assert url in out
    # The settings-file block: strict JSON with an "env" object, the base URL without /v1 or a trailing slash.
    block = json.loads(out[out.index('{\n  "env"'):])
    assert list(block) == ["env"] and list(block["env"]) == ENV_KEYS
    env = block["env"]
    assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:8484"
    assert env["ANTHROPIC_AUTH_TOKEN"] == masked
    assert env["ANTHROPIC_MODEL"] == env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "auto"
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "auto-fast"
    # The environment-variable form reads the key from the key file in the shell; nothing prints it.
    assert "export ANTHROPIC_BASE_URL=http://127.0.0.1:8484\n" in out
    assert "export ANTHROPIC_AUTH_TOKEN=\"$(awk 'NF && !/^#/ {print $1; exit}' /keys/api_keys)\"" in out
    assert "Authorization: Bearer" in out and "NOT RUN" in out and "404 model_not_found" in out
    # Without an auto-fast alias the haiku setting falls back to the first alias; without a key, a placeholder.
    env2 = json.loads((o := render("claude-code", _target(key=None, aliases=[AliasInfo("auto-code", 8192, True, False)])))[o.index('{\n  "env"'):])["env"]
    assert env2["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == env2["ANTHROPIC_MODEL"] == "auto-code" and env2["ANTHROPIC_AUTH_TOKEN"] == "<your ModelSaar API key>"
    docker = json.loads((o := render("claude-code", ClientTarget("http://127.0.0.1:8484", in_docker=True, api_key=KEY)))[o.index('{\n  "env"'):])["env"]
    assert docker["ANTHROPIC_BASE_URL"] == "http://host.docker.internal:8484"


def test_client_config_claude_code_dry_run_patch_merges_without_writing(tmp_path: Path):
    settings = tmp_path / "settings.json"
    before = json.dumps({"theme": "dark", "env": {"OTHER_VAR": "1", "ANTHROPIC_MODEL": "old"}, "permissions": {"allow": ["Bash(ls)"]}}, indent=2)
    settings.write_text(before)
    set_mode = _set_mode(settings, 0o640)
    res = apply_patch("claude-code", _target(), settings, dry_run=True)
    assert res["changed"] is True and res["applied"] is False and res["backup"] is None and res["mode"] == set_mode
    assert settings.read_text() == before and _mode(settings) == set_mode and sorted(p.name for p in tmp_path.iterdir()) == ["settings.json"]
    merged = json.loads(res["after"])
    assert merged["theme"] == "dark" and merged["permissions"] == {"allow": ["Bash(ls)"]}, "unrelated settings kept"
    assert merged["env"]["OTHER_VAR"] == "1", "unrelated environment variables kept"
    assert merged["env"]["ANTHROPIC_MODEL"] == "auto" and merged["env"]["ANTHROPIC_AUTH_TOKEN"] == KEY
    assert merged["env"]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:8484"
    shown = redact(res["after"], _target())
    assert KEY not in shown and f"caller id {caller_id(KEY)}" in shown
    # The patch itself carries the real key (it is what --apply writes); with no key there is nothing to apply.
    assert proposed_patch("claude-code", _target())["env"]["ANTHROPIC_AUTH_TOKEN"] == KEY
    with pytest.raises(ValueError, match="no ModelSaar API key found in /keys/api_keys"):
        apply_patch("claude-code", _target(key=None), settings, dry_run=True)
    # Strict JSON only: a file with comments is refused, not rewritten.
    commented = tmp_path / "commented.json"
    commented.write_text('{\n  // comment\n  "env": {}\n}\n')
    with pytest.raises(ValueError, match="not parseable as strict JSON"):
        apply_patch("claude-code", _target(), commented, dry_run=False)
    assert commented.read_text() == '{\n  // comment\n  "env": {}\n}\n'


@pytest.mark.parametrize("mode", [0o600, 0o640, 0o644])
def test_client_config_claude_code_apply_preserves_the_file_mode_and_backs_up(tmp_path: Path, mode: int):
    settings = tmp_path / "settings.json"
    original = json.dumps({"model": "x", "env": {"KEEP": "yes"}})
    settings.write_text(original)
    set_mode = _set_mode(settings, mode)
    res = apply_patch("claude-code", _target(), settings, dry_run=False)
    assert res["applied"] and res["backup"] and res["mode"] == set_mode
    assert _mode(settings) == set_mode, "an existing file keeps its mode"
    backup = Path(res["backup"])
    assert backup.read_text() == original and _mode(backup) == set_mode
    data = json.loads(settings.read_text())
    assert data["model"] == "x" and data["env"]["KEEP"] == "yes" and data["env"]["ANTHROPIC_AUTH_TOKEN"] == KEY
    assert not settings.with_name("settings.json.tmp").exists()
    again = apply_patch("claude-code", _target(), settings, dry_run=False)
    assert again["changed"] is False and again["applied"] is False and again["backup"] is None, "idempotent"


def test_client_config_claude_code_apply_creates_a_new_settings_file_private(tmp_path: Path):
    settings = tmp_path / "nested" / ".claude" / "settings.json"
    res = apply_patch("claude-code", _target(), settings, dry_run=False)
    assert res["applied"] and res["backup"] is None and res["existed"] is False
    # A new file is made owner-only on POSIX; on Windows it is a normal writable file under the folder's ACL.
    assert _mode(settings) == (0o600 if POSIX else 0o666)
    assert json.loads(settings.read_text())["env"]["ANTHROPIC_AUTH_TOKEN"] == KEY


def test_client_config_claude_code_never_logs_the_key(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.DEBUG)
    t = _target()
    render("claude-code", t)
    apply_patch("claude-code", t, tmp_path / "settings.json", dry_run=True)
    apply_patch("claude-code", t, tmp_path / "settings.json", dry_run=False)
    assert KEY not in caplog.text and all(KEY not in str(r.args) for r in caplog.records)


def _cli(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    src = str(Path(__file__).resolve().parents[1] / "src")
    return subprocess.run([sys.executable, "-m", "modelsaar.cli", *args], capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONPATH": src, **env})  # fmt: skip


def test_client_config_claude_code_cli_apply_masks_the_key_in_stdout(fake, tmp_path: Path):
    home = tmp_path / "home"
    env = {"MODELSAAR_HOME": str(home / ".modelsaar"), "HOME": str(home)}  # no real user file is touched
    r = _cli(["init", "--endpoint", f"http://127.0.0.1:{fake.port}", "--type", "ollama"], env)
    assert r.returncode == 0, r.stderr
    key_file = home / ".modelsaar" / "keys" / "api_keys"
    key = next(ln.strip() for ln in key_file.read_text().splitlines() if ln.strip() and not ln.startswith("#"))
    settings = tmp_path / "proj" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"theme": "light"}))
    set_mode = _set_mode(settings, 0o644)

    dry = _cli(["client-config", "claude-code", "--path", str(settings), "--dry-run"], env)
    assert dry.returncode == 0, dry.stderr
    assert key not in dry.stdout and key not in dry.stderr
    assert "not written; add --apply" in dry.stdout and f"caller id {caller_id(key)}" in dry.stdout
    assert "would hold the ModelSaar API key" in dry.stdout and "chmod 600" in dry.stdout
    assert json.loads(settings.read_text()) == {"theme": "light"}

    app = _cli(["client-config", "claude-code", "--path", str(settings), "--apply"], env)
    assert app.returncode == 0, app.stderr
    assert key not in app.stdout and key not in app.stderr, "--apply masks the key in stdout"
    assert f"applied to {settings} (backup: " in app.stdout and "now holds the ModelSaar API key" in app.stdout
    data = json.loads(settings.read_text())
    assert data["theme"] == "light" and data["env"]["ANTHROPIC_AUTH_TOKEN"] == key and _mode(settings) == set_mode
    assert data["env"]["ANTHROPIC_BASE_URL"].startswith("http://127.0.0.1:") and not data["env"]["ANTHROPIC_BASE_URL"].endswith("/v1")
    assert not (home / ".claude").exists(), "the user's default settings file was not created"

    os.chmod(settings, 0o600)
    again = _cli(["client-config", "claude-code", "--path", str(settings), "--apply"], env)
    assert again.returncode == 0 and "already up to date (idempotent)" in again.stdout and key not in again.stdout and "warning" not in again.stdout
    # The decision log and gateway logs are not involved: client-config writes nothing but the settings file and
    # its backup.
    assert sorted(p.name for p in settings.parent.iterdir())[0] == "settings.json" and len(list(settings.parent.iterdir())) == 2


def test_client_config_claude_code_cli_without_a_key_shows_a_placeholder_and_refuses_to_apply(fake, tmp_path: Path):
    home = tmp_path / "home"
    env = {"MODELSAAR_HOME": str(home / ".modelsaar"), "HOME": str(home)}
    assert _cli(["init", "--endpoint", f"http://127.0.0.1:{fake.port}", "--type", "ollama"], env).returncode == 0
    (home / ".modelsaar" / "keys" / "api_keys").write_text("# no keys\n")
    settings = tmp_path / "settings.json"
    r = _cli(["client-config", "claude-code", "--path", str(settings), "--apply"], env)
    assert r.returncode != 0 and "no ModelSaar API key found in" in r.stderr
    assert '"ANTHROPIC_AUTH_TOKEN": "<your ModelSaar API key>"' in r.stdout and not settings.exists()


@pytest.mark.parametrize("changed,applied,holds", [(False, False, "holds"), (True, True, "now holds"), (True, False, "would hold")])
def test_client_config_claude_code_exposure_note_is_exact_on_posix_and_honest_on_windows(changed, applied, holds):
    from modelsaar.cli import key_file_exposure_note

    res = {"path": "/p/settings.json", "changed": changed, "applied": applied, "mode": 0o644}
    posix = key_file_exposure_note(res, windows=False)
    assert posix == (f"warning: /p/settings.json is readable by other users (mode 0644) and {holds} the ModelSaar API key; "
                     "its mode was kept as it was. Consider: chmod 600 /p/settings.json")
    assert key_file_exposure_note({**res, "mode": 0o600}, windows=False) is None, "owner-only: nothing to warn about"
    for mode in (0o666, 0o600):  # Windows reports 0666 for any writable file: the bits say nothing about access
        win = key_file_exposure_note({**res, "mode": mode}, windows=True)
        assert win is not None and win.startswith(f"note: /p/settings.json {holds} the ModelSaar API key; on Windows its folder's ACL")
        assert "readable by other users" not in win and "warning" not in win and "icacls" in win and "chmod 600" in win
