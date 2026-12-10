"""WO 5.8: one-click client app setup from the tray (docs/tray.md section 8), headless.

Isolation (docs/tray.md section 8.3), for every test in this file:
* the autouse ``isolated_home`` fixture points ``HOME``, ``USERPROFILE``, ``APPDATA``, ``XDG_CONFIG_HOME`` and
  ``MODELSAAR_HOME`` at directories under ``tmp_path`` before the test body (so before any ``clientconfig`` call),
  and explicit target paths are under ``tmp_path``;
* default paths are checked as strings only;
* the autouse ``write_guard`` fails the test on any write-mode ``open``/``os.open``, ``os.replace``, ``os.rename``,
  ``os.chmod``, ``os.remove``, ``os.unlink``, ``os.mkdir``, ``shutil.copy*``, ``Path.write_text`` or
  ``Path.write_bytes`` whose path is not under ``tmp_path``. Paths are compared as normalised strings, so the
  guard itself never touches a path outside ``tmp_path``. ``shutil.copyfileobj`` takes file objects, not paths:
  its destination is checked by the object's ``name`` when that is a path. A destination whose ``name`` is a
  descriptor was opened through the guarded ``os.open``, and one with no ``name`` (``io.BytesIO``) is not a file.
"""

from __future__ import annotations

import builtins
import hashlib
import io
import json
import logging
import os
import re
import shutil
import stat
from pathlib import Path

import pytest

from modelsaar import clientconfig as cc
from modelsaar.tray import client_target
from modelsaar.tray import setup as su

KEY = "msk_SYNTHETICtraySetupTestKey0123456789"  # synthetic: never a real key
FOREIGN = "sk-foreignSecret0123456789"  # a key-like string already in a user's file
POSIX = os.name != "nt"
ENV_VARS = ("HOME", "USERPROFILE", "APPDATA", "XDG_CONFIG_HOME", "MODELSAAR_HOME")


# --------------------------------------------------------------------------- #
# Isolation
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for name, sub in zip(ENV_VARS, ("home", "home", "appdata", "xdg", "modelsaar"), strict=True):
        monkeypatch.setenv(name, str(tmp_path / sub))
    return home


def _norm(p) -> str:  # type: ignore[no-untyped-def]
    return os.path.normcase(os.path.normpath(os.path.abspath(os.fsdecode(p))))


def _inside(p, roots: tuple[str, ...]) -> bool:  # type: ignore[no-untyped-def]
    if isinstance(p, int):  # a descriptor from an already guarded os.open
        return True
    n = _norm(p)
    return any(n == r or n.startswith(r + os.sep) for r in roots)


@pytest.fixture(autouse=True)
def write_guard(tmp_path, monkeypatch):
    # tmp_path as given and as the OS names it (macOS: /var is /private/var); resolve() here is on tmp_path only.
    roots = tuple({_norm(tmp_path), _norm(tmp_path.resolve())})

    def check(op: str, *paths) -> None:  # type: ignore[no-untyped-def]
        for p in paths:
            assert _inside(p, roots), f"write guard: {op} on a path outside tmp_path"

    real_open, real_io_open, real_os_open = builtins.open, io.open, os.open

    def guarded_open(file, mode="r", *a, **k):  # type: ignore[no-untyped-def]
        if any(c in mode for c in "wax+"):
            check("open", file)
        return real_open(file, mode, *a, **k)

    def guarded_io_open(file, mode="r", *a, **k):  # type: ignore[no-untyped-def]
        if any(c in mode for c in "wax+"):
            check("open", file)
        return real_io_open(file, mode, *a, **k)

    def guarded_os_open(path, flags, *a, **k):  # type: ignore[no-untyped-def]
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            check("os.open", path)
        return real_os_open(path, flags, *a, **k)

    real_copyfileobj = shutil.copyfileobj

    def guarded_copyfileobj(fsrc, fdst, *a, **k):  # type: ignore[no-untyped-def]
        name = getattr(fdst, "name", None)
        if isinstance(name, (str, bytes, os.PathLike)):
            check("shutil.copyfileobj", name)
        return real_copyfileobj(fsrc, fdst, *a, **k)

    def wrap(name: str, fn, n: int):  # type: ignore[no-untyped-def]
        def guarded(*a, **k):  # type: ignore[no-untyped-def]
            check(name, *a[:n])
            return fn(*a, **k)
        return guarded

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(io, "open", guarded_io_open)
    monkeypatch.setattr(os, "open", guarded_os_open)
    for name, n in (("replace", 2), ("rename", 2), ("chmod", 1), ("remove", 1), ("unlink", 1), ("mkdir", 1)):
        monkeypatch.setattr(os, name, wrap(f"os.{name}", getattr(os, name), n))
    for name in ("copy", "copy2", "copyfile", "copymode", "copystat", "copytree"):
        monkeypatch.setattr(shutil, name, wrap(f"shutil.{name}", getattr(shutil, name), 2))
    monkeypatch.setattr(shutil, "copyfileobj", guarded_copyfileobj)
    for name in ("write_text", "write_bytes"):
        real = getattr(Path, name)
        monkeypatch.setattr(Path, name, lambda self, *a, _real=real, _n=name, **k: (check(f"Path.{_n}", self), _real(self, *a, **k))[1])
    # Python 3.10's pathlib reaches io.open and the os functions through an accessor that captured them at import
    # time, so the patches above do not see Path methods there. Guard the Path methods themselves (every version).
    real_path_open = Path.open

    def guarded_path_open(self, mode="r", *a, **k):  # type: ignore[no-untyped-def]
        if any(c in mode for c in "wax+"):
            check("Path.open", self)
        return real_path_open(self, mode, *a, **k)

    monkeypatch.setattr(Path, "open", guarded_path_open)
    for name in ("mkdir", "touch", "unlink", "rmdir", "chmod", "symlink_to", "hardlink_to"):
        if hasattr(Path, name):
            real = getattr(Path, name)
            monkeypatch.setattr(Path, name, lambda self, *a, _real=real, _n=name, **k: (check(f"Path.{_n}", self), _real(self, *a, **k))[1])
    for name in ("rename", "replace"):
        real = getattr(Path, name)
        monkeypatch.setattr(Path, name, lambda self, target, _real=real, _n=name: (check(f"Path.{_n}", self, target), _real(self, target))[1])
    yield


# A synthetic outside path: it is only ever a string handed to the guard, which refuses before any call is made.
OUTSIDE = os.path.join(os.path.abspath(os.sep), "modelsaar-write-guard-proof-never-created", "config.json")


@pytest.mark.parametrize("op", [
    lambda: open(OUTSIDE, "w"),
    lambda: open(OUTSIDE, "a"),
    lambda: open(OUTSIDE, "r+"),
    lambda: Path(OUTSIDE).open("wb"),
    lambda: os.open(OUTSIDE, os.O_WRONLY | os.O_CREAT, 0o600),
    lambda: os.replace(OUTSIDE + ".tmp", OUTSIDE),
    lambda: os.rename(OUTSIDE + ".tmp", OUTSIDE),
    lambda: os.chmod(OUTSIDE, 0o600),
    lambda: os.remove(OUTSIDE),
    lambda: os.unlink(OUTSIDE),
    lambda: os.mkdir(os.path.dirname(OUTSIDE)),
    lambda: shutil.copy(OUTSIDE + ".src", OUTSIDE),
    lambda: shutil.copy2(OUTSIDE + ".src", OUTSIDE),
    lambda: shutil.copyfile(OUTSIDE + ".src", OUTSIDE),
    lambda: Path(OUTSIDE).write_text("x"),
    lambda: Path(OUTSIDE).write_bytes(b"x"),
    lambda: Path(OUTSIDE).parent.mkdir(parents=True, exist_ok=True),
    lambda: Path(OUTSIDE).touch(),
    lambda: Path(OUTSIDE).unlink(),
    lambda: Path(OUTSIDE).chmod(0o600),
    lambda: Path(OUTSIDE + ".tmp").replace(OUTSIDE),
    lambda: Path(OUTSIDE + ".tmp").rename(OUTSIDE),
], ids=["open-w", "open-a", "open-r+", "Path.open-wb", "os.open", "os.replace", "os.rename", "os.chmod", "os.remove",
        "os.unlink", "os.mkdir", "shutil.copy", "shutil.copy2", "shutil.copyfile", "write_text", "write_bytes",
        "Path.mkdir", "Path.touch", "Path.unlink", "Path.chmod", "Path.replace", "Path.rename"])
def test_tray_setup_write_guard_refuses_a_path_outside_tmp_path(op):
    with pytest.raises(AssertionError, match="write guard: .* outside tmp_path"):
        op()


class _NamedSink:
    """A writable object that names a file but is not one: ``write`` only records, so nothing is touched."""

    def __init__(self, name) -> None:  # type: ignore[no-untyped-def]
        self.name, self.data = name, b""

    def write(self, b: bytes) -> int:
        self.data += b
        return len(b)


@pytest.mark.parametrize("name", [OUTSIDE, Path(OUTSIDE), OUTSIDE.encode()], ids=["str", "Path", "bytes"])
def test_tray_setup_write_guard_checks_the_copyfileobj_destination(name):
    sink = _NamedSink(name)
    with pytest.raises(AssertionError, match="write guard: shutil.copyfileobj on a path outside tmp_path"):
        shutil.copyfileobj(io.BytesIO(b"data"), sink)
    assert sink.data == b"", "refused before any byte was copied"


def test_tray_setup_write_guard_copyfileobj_into_tmp_path_or_memory_is_allowed(tmp_path):
    with open(tmp_path / "dst.bin", "wb") as f:  # a named handle under tmp_path
        shutil.copyfileobj(io.BytesIO(b"data"), f)
    fd = os.open(tmp_path / "fd.bin", os.O_WRONLY | os.O_CREAT, 0o600)  # guarded at open; its name is the descriptor
    with os.fdopen(fd, "wb") as f:
        shutil.copyfileobj(io.BytesIO(b"data"), f)
    memory = io.BytesIO()
    shutil.copyfileobj(io.BytesIO(b"data"), memory)  # no name: not a file
    assert (tmp_path / "dst.bin").read_bytes() == (tmp_path / "fd.bin").read_bytes() == memory.getvalue() == b"data"


def test_tray_setup_write_guard_allows_tmp_path_and_reads(tmp_path):
    p = tmp_path / "inside" / "f.txt"
    p.parent.mkdir()
    p.write_text("ok")
    shutil.copy(p, tmp_path / "copy.txt")
    os.replace(tmp_path / "copy.txt", tmp_path / "moved.txt")
    os.chmod(tmp_path / "moved.txt", 0o600)
    os.unlink(tmp_path / "moved.txt")
    with open(p) as f:
        assert f.read() == "ok"


def test_tray_setup_environment_points_under_tmp_path_and_default_paths_are_strings_under_it(tmp_path, isolated_home):
    for name in ENV_VARS:
        assert os.environ[name].startswith(str(tmp_path)), name
    for client in su.FILE_TARGETS:
        resolved = str(cc.default_path(client))  # a string comparison only: nothing is stat'ed
        assert resolved.startswith(str(isolated_home) + os.sep), client
    assert [cc.default_path(c) for c in su.INSTRUCTION_TARGETS] == [None] * len(su.INSTRUCTION_TARGETS)


# --------------------------------------------------------------------------- #
# Fixtures: targets and seeded files, all under tmp_path
# --------------------------------------------------------------------------- #
def target_for(tmp_path: Path):  # type: ignore[no-untyped-def]
    def build(client: str) -> cc.ClientTarget:
        t = cc.ClientTarget("http://127.0.0.1:8484", aliases=[cc.AliasInfo("auto", 32768, True, False, "Best expected quality")])
        t.api_key_file = str(tmp_path / "modelsaar" / "keys" / "api_keys")
        if client == "claude-code":
            t.api_key = KEY
        return t
    return build


SEED = {
    "openclaw": ("openclaw.json", '{\n  "agents": {\n    "defaults": {\n      "workspace": "~/work"\n    }\n  }\n}\n'),
    "opencode": None,  # absent: setup creates it
    "opencode-v2": ("opencode.json", '{\n  "$schema": "https://opencode.ai/config.json",\n  "theme": "system"\n}\n'),
    "hermes": ("config.yaml", f"model:\n  default: local-model\napi_key: {FOREIGN}\n"),
    "claude-code": ("settings.json", f'{{\n  "theme": "dark",\n  "env": {{\n    "OTHER_API_KEY": "{FOREIGN}"\n  }}\n}}\n'),
}


def seeded(tmp_path: Path, client: str, mode: int = 0o640) -> Path:
    seed = SEED[client]
    folder = tmp_path / "apps" / client
    folder.mkdir(parents=True, exist_ok=True)
    if seed is None:
        return folder / "opencode.json"
    path = folder / seed[0]
    path.write_text(seed[1])
    os.chmod(path, mode)
    return path


def controller(tmp_path: Path) -> su.SetupController:
    return su.SetupController(target_for(tmp_path))


def tree(tmp_path: Path) -> dict[str, tuple[bytes, int]]:
    return {str(p.relative_to(tmp_path)): (p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
            for p in sorted(tmp_path.rglob("*")) if p.is_file()}


def golden(text: str, tmp_path: Path) -> str:
    """``tmp_path`` as <TMP>, and the path that follows it with "/" separators whatever the OS writes."""
    text = text.replace(json.dumps(str(tmp_path))[1:-1], "<TMP>").replace(str(tmp_path), "<TMP>")
    if os.sep == "/":
        return text
    return re.sub(r"<TMP>[^\s,\"'>]*", lambda m: m.group(0).replace("\\\\", "/").replace("\\", "/"), text)


# --------------------------------------------------------------------------- #
# Golden previews
# --------------------------------------------------------------------------- #
GOLDEN_DIFF = {
    "openclaw": """\
--- <TMP>/apps/openclaw/openclaw.json
+++ <TMP>/apps/openclaw/openclaw.json (proposed)
@@ -1,7 +1,43 @@
 {
   "agents": {
     "defaults": {
-      "workspace": "~/work"
+      "workspace": "~/work",
+      "model": {
+        "primary": "modelsaar/auto"
+      }
+    }
+  },
+  "models": {
+    "mode": "merge",
+    "providers": {
+      "modelsaar": {
+        "baseUrl": "http://127.0.0.1:8484/v1",
+        "apiKey": "${MODELSAAR_API_KEY}",
+        "api": "openai-completions",
+        "timeoutSeconds": 300,
+        "models": [
+          {
+            "id": "auto",
+            "name": "ModelSaar auto",
+            "reasoning": false,
+            "input": [
+              "text"
+            ],
+            "contextWindow": 32768,
+            "maxTokens": 8192,
+            "cost": {
+              "input": 0,
+              "output": 0,
+              "cacheRead": 0,
+              "cacheWrite": 0
+            },
+            "compat": {
+              "supportsTools": true,
+              "supportsPromptCacheKey": true
+            }
+          }
+        ]
+      }
     }
   }
 }
""",
    "opencode": """\
--- /dev/null
+++ <TMP>/apps/opencode/opencode.json (proposed)
@@ -0,0 +1,39 @@
+{
+  "$schema": "https://opencode.ai/config.json",
+  "model": "modelsaar/auto",
+  "provider": {
+    "modelsaar": {
+      "npm": "@ai-sdk/openai-compatible",
+      "name": "ModelSaar",
+      "options": {
+        "baseURL": "http://127.0.0.1:8484/v1",
+        "apiKey": "{env:MODELSAAR_API_KEY}",
+        "setCacheKey": true
+      },
+      "models": {
+        "auto": {
+          "name": "ModelSaar auto",
+          "tool_call": true,
+          "reasoning": false,
+          "attachment": false,
+          "modalities": {
+            "input": [
+              "text"
+            ],
+            "output": [
+              "text"
+            ]
+          },
+          "limit": {
+            "context": 32768,
+            "output": 8192
+          },
+          "cost": {
+            "input": 0,
+            "output": 0
+          }
+        }
+      }
+    }
+  }
+}
""",
    "opencode-v2": """\
--- <TMP>/apps/opencode-v2/opencode.json
+++ <TMP>/apps/opencode-v2/opencode.json (proposed)
@@ -1,4 +1,34 @@
 {
   "$schema": "https://opencode.ai/config.json",
-  "theme": "system"
+  "theme": "system",
+  "providers": {
+    "modelsaar": {
+      "name": "ModelSaar",
+      "env": [
+        "MODELSAAR_API_KEY"
+      ],
+      "package": "@opencode/ai/providers/openai-compatible",
+      "settings": {
+        "baseURL": "http://127.0.0.1:8484/v1"
+      },
+      "models": {
+        "auto": {
+          "name": "ModelSaar auto",
+          "limit": {
+            "context": 32768,
+            "output": 8192
+          },
+          "capabilities": {
+            "tools": true,
+            "input": [
+              "text"
+            ],
+            "output": [
+              "text"
+            ]
+          }
+        }
+      }
+    }
+  }
 }
""",
    "hermes": """\
--- <TMP>/apps/hermes/config.yaml
+++ <TMP>/apps/hermes/config.yaml (proposed)
@@ -1,3 +1,15 @@
 model:
-  default: local-model
+  default: auto
+  provider: custom
+  base_url: http://127.0.0.1:8484/v1
+  key_env: MODELSAAR_API_KEY
+  context_length: 32768
 [REDACTED]
+providers:
+  modelsaar:
+    api: http://127.0.0.1:8484/v1
+    key_env: MODELSAAR_API_KEY
+    transport: chat_completions
+    default_model: auto
+    context_length: 32768
+    session_affinity_header: X-ModelSaar-Session
""",
    "claude-code": """\
--- <TMP>/apps/claude-code/settings.json
+++ <TMP>/apps/claude-code/settings.json (proposed)
@@ -1,6 +1,12 @@
 {
   "theme": "dark",
   "env": {
-    "OTHER_API_KEY": "[REDACTED]"
+    "OTHER_API_KEY": "[REDACTED]",
+    "ANTHROPIC_BASE_URL": "http://127.0.0.1:8484",
+    "ANTHROPIC_AUTH_TOKEN": "<hidden: ModelSaar API key from <TMP>/modelsaar/keys/api_keys, caller id d6a652247abc>",
+    "ANTHROPIC_MODEL": "auto",
+    "ANTHROPIC_DEFAULT_OPUS_MODEL": "auto",
+    "ANTHROPIC_DEFAULT_SONNET_MODEL": "auto",
+    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "auto"
   }
 }
""",
}
GOLDEN_INSTRUCTIONS_SHA256 = {  # sha256 of the masked copy-ready instructions, <TMP> for tmp_path
    "open-webui": "156c96623a8af0156d395df8796061ac3775b01959b655281d0dbca2b5d00ba8",
    "cursor": "b1b52e269110cbf05efb7c6e6eaf0e1f927d4994ee9fe1cb67d7b3146df0db91",
    "cline": "ad47d7d598af08ff62cc5de125180445e9fd062de5948403d1c769add749c21f",
}


@pytest.mark.parametrize("client", su.FILE_TARGETS)
def test_tray_setup_golden_preview_per_file_target(tmp_path, client, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    path = seeded(tmp_path, client)
    before = tree(tmp_path)
    s = controller(tmp_path)
    s.pick(client)
    p = s.preview(path)
    assert tree(tmp_path) == before, "a preview writes nothing"
    assert (p.client, p.path, p.exists, p.can_apply) == (client, str(path), SEED[client] is not None, True)
    assert golden(p.diff, tmp_path) == GOLDEN_DIFF[client]
    d = s.dialog()
    assert (d.buttons, d.default, d.copy_text) == (("Cancel", "Apply"), "Cancel", None)
    out, err = capsys.readouterr()
    for blob in (p.diff, p.instructions, repr(p), repr(s), d.body, caplog.text, out, err):
        assert KEY not in blob and FOREIGN not in blob


@pytest.mark.parametrize("client", su.INSTRUCTION_TARGETS)
def test_tray_setup_instructions_only_targets_write_nothing(tmp_path, client):
    before = tree(tmp_path)
    s = controller(tmp_path)
    s.pick(client)
    p = s.preview()
    assert (p.path, p.exists, p.diff, p.can_apply) == (None, False, "", False)
    t = target_for(tmp_path)(client)
    assert p.instructions == cc.redact(cc.render(client, t), t)
    assert hashlib.sha256(golden(p.instructions, tmp_path).encode()).hexdigest() == GOLDEN_INSTRUCTIONS_SHA256[client]
    d = s.dialog()
    assert (d.buttons, d.default, d.body) == (("Cancel",), "Cancel", p.instructions)
    assert d.copy_text == p.instructions and "Copy" not in d.buttons, "copy is offered, never as a closing button"
    with pytest.raises(su.SetupError, match="following the instructions; nothing is written"):
        s.confirm(p.token)
    assert tree(tmp_path) == before


def test_tray_setup_default_path_preview_stays_under_the_isolated_home(tmp_path, isolated_home):
    s = controller(tmp_path)
    s.pick("claude-code")
    p = s.preview()  # no explicit path: default_path under the isolated HOME
    assert p.path == str(isolated_home / ".claude" / "settings.json") and not p.exists
    assert tree(tmp_path) == {}


# --------------------------------------------------------------------------- #
# Confirmation
# --------------------------------------------------------------------------- #
def test_tray_setup_apply_requires_the_current_preview_token(tmp_path):
    path = seeded(tmp_path, "hermes")
    before = tree(tmp_path)
    s = controller(tmp_path)
    with pytest.raises(su.StalePreview):
        s.confirm("anything")  # no preview yet
    s.pick("hermes")
    first = s.preview(path)
    second = s.preview(path)  # a new preview replaces the first
    assert first.token != second.token
    for token in ("", "forged", first.token):
        with pytest.raises(su.StalePreview, match="no longer current"):
            s.confirm(token)
    assert tree(tmp_path) == before
    applied = s.confirm(second.token)
    assert applied.path == str(path)
    with pytest.raises(su.StalePreview):
        s.confirm(second.token)  # one use only
    assert not hasattr(su, "apply") and not any(n.startswith("apply") for n in dir(s)), "no write path but confirm"


@pytest.mark.parametrize("change", ["edited", "created", "deleted"])
def test_tray_setup_a_file_changed_since_the_preview_aborts(tmp_path, change):
    client = "opencode" if change == "created" else "hermes"
    path = seeded(tmp_path, client)
    s = controller(tmp_path)
    s.pick(client)
    p = s.preview(path)
    if change == "edited":
        path.write_text(path.read_text() + "# edited elsewhere\n")
    elif change == "created":
        path.write_text("{}\n")
    else:
        path.unlink()
    after_change = tree(tmp_path)
    with pytest.raises(su.StalePreview, match="changed since the preview; preview again"):
        s.confirm(p.token)
    assert tree(tmp_path) == after_change, "nothing was written, no backup either"
    with pytest.raises(su.StalePreview):
        s.confirm(p.token)  # a new preview is required
    assert s.preview(path).token != p.token


def test_tray_setup_cancel_writes_nothing(tmp_path):
    path = seeded(tmp_path, "claude-code")
    before = tree(tmp_path)
    s = controller(tmp_path)
    s.pick("claude-code")
    p = s.preview(path)
    s.cancel()
    assert s.state == su.CANCELLED and tree(tmp_path) == before
    with pytest.raises(su.StalePreview):
        s.confirm(p.token)
    assert tree(tmp_path) == before


def test_tray_setup_an_up_to_date_file_offers_nothing_to_apply(tmp_path):
    path = seeded(tmp_path, "openclaw")
    s = controller(tmp_path)
    s.pick("openclaw")
    s.confirm(s.preview(path).token)
    s.pick("openclaw")
    p = s.preview(path)
    assert (p.can_apply, p.diff) == (False, "")
    assert s.dialog().buttons == ("Cancel",)
    with pytest.raises(su.SetupError):
        s.confirm(p.token)


# --------------------------------------------------------------------------- #
# Reversibility
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("client", ["hermes", "claude-code", "openclaw", "opencode-v2"])
def test_tray_setup_apply_keeps_the_mode_backs_up_and_undo_restores_bytes(tmp_path, client, caplog):
    caplog.set_level(logging.DEBUG)
    path = seeded(tmp_path, client, mode=0o640)
    original = path.read_bytes()
    s = controller(tmp_path)
    s.pick(client)
    a = s.confirm(s.preview(path).token)
    assert (a.path, a.created, s.state) == (str(path), False, su.APPLIED)
    assert a.backup and Path(a.backup).name.startswith(path.name + ".bak-")
    assert Path(a.backup).read_bytes() == original and path.read_bytes() != original
    if POSIX:
        assert stat.S_IMODE(path.stat().st_mode) == stat.S_IMODE(Path(a.backup).stat().st_mode) == 0o640 == a.mode
    if client == "claude-code":
        assert KEY in path.read_text(), "only the settings file itself carries the key"
    message = s.undo()
    assert path.read_bytes() == original and s.state == su.UNDONE
    if POSIX:
        assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert Path(a.backup).read_bytes() == original, "the backup is kept"
    assert not list(path.parent.glob("*.undo-*")) and not list(path.parent.glob("*.tmp"))
    for blob in (repr(a), message, caplog.text):
        assert KEY not in blob
    with pytest.raises(su.SetupError, match="nothing to undo"):
        s.undo()


def test_tray_setup_undo_removes_a_file_that_apply_created(tmp_path):
    path = seeded(tmp_path, "opencode")
    s = controller(tmp_path)
    s.pick("opencode")
    a = s.confirm(s.preview(path).token)
    assert (a.created, a.backup) == (True, None) and path.exists()
    if POSIX:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "removed" in s.undo() and not path.exists()
    assert list(path.parent.iterdir()) == []


def test_tray_setup_undo_refuses_a_file_changed_after_apply(tmp_path):
    path = seeded(tmp_path, "hermes")
    s = controller(tmp_path)
    s.pick("hermes")
    a = s.confirm(s.preview(path).token)
    path.write_text(path.read_text() + "# edited after setup\n")
    edited = path.read_bytes()
    with pytest.raises(su.SetupError, match="changed after setup; not undone"):
        s.undo()
    assert path.read_bytes() == edited and Path(a.backup).exists()


def test_tray_setup_undo_restores_exact_bytes_of_a_crlf_file(tmp_path):
    folder = tmp_path / "apps" / "hermes"
    folder.mkdir(parents=True)
    path = folder / "config.yaml"
    original = b"model:\r\n  default: local-model\r\n"
    path.write_bytes(original)
    s = controller(tmp_path)
    s.pick("hermes")
    s.confirm(s.preview(path).token)
    s.undo()
    assert path.read_bytes() == original


# --------------------------------------------------------------------------- #
# Errors stay masked; the entry point's target builder
# --------------------------------------------------------------------------- #
def test_tray_setup_errors_never_carry_the_key(tmp_path):
    folder = tmp_path / "apps" / "claude-code"
    folder.mkdir(parents=True)
    path = folder / "settings.json"
    path.write_text(f'{{"env": {{"ANTHROPIC_AUTH_TOKEN": "{KEY}"}}, // a comment\n}}')
    s = controller(tmp_path)
    s.pick("claude-code")
    with pytest.raises(su.SetupError) as e:
        s.preview(path)
    assert "not parseable" in str(e.value) and KEY not in str(e.value)

    no_key = su.SetupController(lambda c: cc.ClientTarget("http://127.0.0.1:8484", api_key_file=str(tmp_path / "keys")))
    no_key.pick("claude-code")
    with pytest.raises(su.SetupError, match="no ModelSaar API key found"):
        no_key.preview(path)
    with pytest.raises(su.SetupError, match="unknown client"):
        s.pick("not-a-client")


class _Cfg:
    def __init__(self, tmp_path: Path) -> None:
        self.server = type("S", (), {"api_keys_file": "keys/api_keys"})()
        self._root = tmp_path / "modelsaar"

    def resolve(self, p: str) -> Path:
        return self._root / p


def test_tray_setup_entry_point_target_reads_the_key_only_for_claude_code(tmp_path, monkeypatch):
    cfg = _Cfg(tmp_path)
    (tmp_path / "modelsaar" / "keys").mkdir(parents=True)
    (tmp_path / "modelsaar" / "keys" / "api_keys").write_text(KEY + "\n")
    import modelsaar.config as config

    reads: list[Path] = []
    real = config.read_keys
    monkeypatch.setattr(config, "read_keys", lambda p: (reads.append(Path(p)), real(p))[1])
    t = client_target(cfg, "http://127.0.0.1:8484", "claude-code")
    assert t.api_key == KEY and reads == [tmp_path / "modelsaar" / "keys" / "api_keys"] and KEY not in repr(t)
    for client in ("cursor", "cline", "openclaw", "hermes"):
        t = client_target(cfg, "http://127.0.0.1:8484", client)
        assert t.api_key is None
    assert len(reads) == 1, "no other target reads the key file"
    monkeypatch.setattr(config, "read_keys", lambda p: (_ for _ in ()).throw(PermissionError(f"denied {KEY}")))
    with pytest.raises(su.SetupError) as e:
        client_target(cfg, "http://127.0.0.1:8484", "claude-code")
    assert str(e.value) == "cannot read the API key file (PermissionError); check server.api_keys_file"


# --------------------------------------------------------------------------- #
# Undo stays available for the most recent apply
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("then", ["pick", "preview", "cancel", "instructions", "stale_confirm"])
def test_tray_setup_undo_survives_another_pick_preview_or_cancel(tmp_path, then):
    path = seeded(tmp_path, "hermes", mode=0o640)
    original = path.read_bytes()
    other = seeded(tmp_path, "openclaw")
    other_before = other.read_bytes()
    s = controller(tmp_path)
    assert not s.can_undo and not su.undo_enabled(s) and not su.undo_enabled(None)
    s.pick("hermes")
    a = s.confirm(s.preview(path).token)
    assert s.can_undo and su.undo_enabled(s)
    s.pick("claude-code" if then != "instructions" else "cursor")
    if then in ("preview", "cancel", "stale_confirm"):
        p = s.preview(tmp_path / "apps" / "claude-code" / "settings.json")
        if then == "cancel":
            s.cancel()
        if then == "stale_confirm":
            with pytest.raises(su.StalePreview):
                s.confirm("forged")
    if then == "instructions":
        s.preview()
    assert s.applied == a and s.can_undo and su.undo_enabled(s), f"undo still enabled after {then}"
    s.undo()
    assert path.read_bytes() == original and other.read_bytes() == other_before
    if POSIX:
        assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert not s.can_undo and not su.undo_enabled(s) and s.applied is None, "an undo consumes it"
    with pytest.raises(su.SetupError, match="nothing to undo"):
        s.undo()
    if then == "preview":
        # The other target's preview is untouched by the undo and can still be confirmed.
        b = s.confirm(p.token)
        assert b.client == "claude-code" and s.can_undo


def test_tray_setup_another_successful_apply_replaces_the_pending_undo(tmp_path):
    first = seeded(tmp_path, "hermes")
    second = seeded(tmp_path, "openclaw")
    first_original, second_original = first.read_bytes(), second.read_bytes()
    s = controller(tmp_path)
    s.pick("hermes")
    s.confirm(s.preview(first).token)
    first_applied = first.read_bytes()
    s.pick("openclaw")
    b = s.confirm(s.preview(second).token)
    assert s.applied == b and s.can_undo
    s.undo()
    assert second.read_bytes() == second_original, "the most recent apply is undone"
    assert first.read_bytes() == first_applied != first_original, "the earlier one is not (its backup remains)"
    assert not s.can_undo


def test_tray_setup_a_failed_apply_keeps_the_previous_undo(tmp_path):
    path = seeded(tmp_path, "hermes")
    original = path.read_bytes()
    other = seeded(tmp_path, "openclaw")
    s = controller(tmp_path)
    s.pick("hermes")
    a = s.confirm(s.preview(path).token)
    s.pick("openclaw")
    p = s.preview(other)
    other.write_text(other.read_text() + " ")  # changed since the preview: this confirm aborts
    with pytest.raises(su.StalePreview):
        s.confirm(p.token)
    assert s.applied == a and s.can_undo
    s.undo()
    assert path.read_bytes() == original


def test_tray_setup_undo_while_previewing_the_same_file_makes_that_preview_stale(tmp_path):
    path = seeded(tmp_path, "hermes")
    original = path.read_bytes()
    s = controller(tmp_path)
    s.pick("hermes")
    s.confirm(s.preview(path).token)
    s.pick("hermes")
    p = s.preview(path)  # nothing to apply: already up to date
    s.undo()
    assert path.read_bytes() == original
    with pytest.raises((su.StalePreview, su.SetupError)):
        s.confirm(p.token)
    assert path.read_bytes() == original
