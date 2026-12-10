"""WO 5.5: the core stays lean while the optional tray companion is added (invariant 4; docs/tray.md section 9).

``import modelsaar``, ``import modelsaar.server`` and ``modelsaar --help`` (the console script ``modelsaar.cli:main``)
each run in a fresh interpreter. A recorder at the front of ``sys.meta_path`` sees every import the interpreter
attempts, including one that fails and is caught, so this does not depend on which optional packages happen to be
installed. None may attempt a tray module, the heavier PII engine or a cloud SDK. The builtin redactor
``modelsaar.pii`` is standard-library core by design (WO 4.5); the engine (``modelsaar.pii_engine``, Presidio,
spaCy) is what the ``pii`` extra adds, and that is what is forbidden here.

Every subprocess runs with ``HOME``, ``USERPROFILE``, ``APPDATA``, ``LOCALAPPDATA``, ``XDG_CONFIG_HOME`` and
``MODELSAAR_HOME`` under ``tmp_path``: nothing here stats, reads or writes a real configuration path.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

BASELINE_DEPENDENCIES = [
    "starlette>=0.40,<2",
    "uvicorn>=0.30,<1",
    "httpx>=0.27,<1",
    "pydantic>=2.6,<3",
    "pyyaml>=6,<7",
]
TRAY_EXTRA = ["pystray>=0.19,<1", "pillow>=10"]

FORBIDDEN = {
    "tray": (
        "modelsaar.tray", "pystray", "rumps", "gi", "AppKit", "Foundation", "Quartz", "objc", "PyObjCTools",
        "PySide6", "PySide2", "PyQt5", "PyQt6", "wx", "tkinter", "_tkinter", "Xlib",
    ),
    "pii engine": ("modelsaar.pii_engine", "presidio_analyzer", "presidio_anonymizer", "spacy", "thinc"),
    "cloud SDK": (
        "openai", "anthropic", "boto3", "botocore", "aiobotocore", "google.genai", "google.generativeai",
        "google.cloud", "google.auth", "vertexai", "azure", "cohere", "mistralai", "litellm", "groq", "together",
        "fireworks", "replicate",
    ),
}

# Runs first in the child: records every module name the import system is asked to find, then defers to the
# real finders (returning None changes nothing).
RECORDER = """
import json, sys
_attempted = []
class _Recorder:
    def find_spec(self, name, path=None, target=None):
        _attempted.append(name)
        return None
sys.meta_path.insert(0, _Recorder())
"""
REPORT = """
print("\\n@@REPORT@@" + json.dumps({"attempted": sorted(set(_attempted)), "modules": sorted(sys.modules)}))
"""


# Windows cannot start asyncio (WinError 10106 from _overlapped) in a child without these; they name the OS
# directory only, not the user or a home.
WINDOWS_BASE_ENV = {k: os.environ[k] for k in ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR") if os.name == "nt" and k in os.environ}


def _env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return {
        **WINDOWS_BASE_ENV,
        "PATH": "/usr/bin:/bin",
        "PYTHONPATH": str(SRC),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "HOME": str(home),
        "USERPROFILE": str(home),
        "APPDATA": str(home / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "MODELSAAR_HOME": str(home / ".modelsaar"),
    }


def run_child(tmp_path: Path, action: str, extra_path: Path | None = None) -> tuple[subprocess.CompletedProcess, dict]:
    env = _env(tmp_path)
    if extra_path is not None:
        env["PYTHONPATH"] = f"{extra_path}{':' if sys.platform != 'win32' else ';'}{SRC}"
    code = RECORDER + action + REPORT
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tmp_path, env=env, timeout=120)
    assert "@@REPORT@@" in r.stdout, f"child did not finish: rc={r.returncode}\n{r.stdout}\n{r.stderr}"
    report = json.loads(r.stdout.rsplit("@@REPORT@@", 1)[1])
    return r, report


def forbidden_in(names: list[str]) -> dict[str, list[str]]:
    hits: dict[str, list[str]] = {}
    for group, prefixes in FORBIDDEN.items():
        found = sorted(n for n in names if any(n == p or n.startswith(p + ".") for p in prefixes))
        if found:
            hits[group] = found
    return hits


CORE_ACTIONS = {
    "import modelsaar": "import modelsaar\n",
    "import modelsaar.server": "import modelsaar.server\n",
    "modelsaar --help": (
        "from modelsaar.cli import main\n"
        "try:\n    main(['--help'])\nexcept SystemExit as e:\n    assert e.code in (0, None), e.code\n"
    ),
}


@pytest.mark.parametrize("what", list(CORE_ACTIONS), ids=["import", "import_server", "cli_help"])
def test_core_attempts_no_tray_pii_engine_or_cloud_sdk_import(tmp_path: Path, what: str):
    r, report = run_child(tmp_path, CORE_ACTIONS[what])
    assert r.returncode == 0, r.stderr
    assert "modelsaar" in report["modules"]
    assert forbidden_in(report["attempted"]) == {}, f"{what} attempted: {forbidden_in(report['attempted'])}"
    assert forbidden_in(report["modules"]) == {}, f"{what} imported: {forbidden_in(report['modules'])}"
    if what == "modelsaar --help":
        assert "usage:" in r.stdout
    # Nothing was written under the substitute home (and so nothing under a real one either).
    assert [p for p in (tmp_path / "home").rglob("*")] == []


def test_the_recorder_sees_an_import_that_fails_and_is_caught(tmp_path: Path):
    """The guard's own sensitivity: a forbidden import that is attempted, fails and is swallowed is still seen."""
    action = (
        "import modelsaar\n"
        "for name in ('openai', 'presidio_analyzer', 'pystray'):\n"
        "    try:\n        __import__(name)\n    except ImportError:\n        pass\n"
    )
    stub = tmp_path / "stub"
    (stub / "pystray").mkdir(parents=True)
    (stub / "pystray" / "__init__.py").write_text("")  # one that succeeds, to show sys.modules is checked too
    r, report = run_child(tmp_path, action, extra_path=stub)
    assert r.returncode == 0, r.stderr
    attempted = forbidden_in(report["attempted"])
    assert attempted == {"tray": ["pystray"], "pii engine": ["presidio_analyzer"], "cloud SDK": ["openai"]}, attempted
    assert forbidden_in(report["modules"]) == {"tray": ["pystray"]}


# --------------------------------------------------------------------------- #
# pyproject.toml: the baseline five, the tray extra, the entry points
# --------------------------------------------------------------------------- #
def _pyproject() -> str:
    return (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def _section(text: str, header: str) -> str:
    return text.split(f"\n[{header}]\n", 1)[1].split("\n[", 1)[0]


def _list(section: str, key: str) -> list[str]:
    m = re.search(rf"^{re.escape(key)} = \[(.*?)\]", section, re.M | re.S)
    assert m is not None, key
    return re.findall(r'"([^"]+)"', m.group(1))


def _name(requirement: str) -> str:
    return re.split(r"[<>=!~;\[ ]", requirement, maxsplit=1)[0].lower().replace("_", "-")


def test_core_dependencies_are_the_baseline_five():
    deps = _list(_section(_pyproject(), "project"), "dependencies")
    assert deps == BASELINE_DEPENDENCIES
    assert [_name(d) for d in deps] == ["starlette", "uvicorn", "httpx", "pydantic", "pyyaml"]


def test_the_tray_extra_is_optional_and_the_entry_points_are_declared():
    text = _pyproject()
    extras = _section(text, "project.optional-dependencies")
    assert _list(extras, "tray") == TRAY_EXTRA
    core = {_name(d) for d in _list(_section(text, "project"), "dependencies")}
    assert not core & {_name(d) for d in TRAY_EXTRA}
    scripts = dict(re.findall(r'^([\w-]+) = "([^"]+)"$', _section(text, "project.scripts"), re.M))
    assert scripts == {"modelsaar": "modelsaar.cli:main", "modelsaar-tray": "modelsaar.tray:main"}


# --------------------------------------------------------------------------- #
# modelsaar-tray (WO 5.5 entry point; WO 5.6 gateway health; the feed and setup are WO 5.7 and WO 5.8)
# --------------------------------------------------------------------------- #
TRAY_RUN = (
    "from modelsaar.tray import main\n"
    "try:\n    main()\nexcept SystemExit as e:\n    print('@@EXIT@@', e.code)\n"
)


def test_importing_the_tray_package_imports_no_gui_library(tmp_path: Path):
    r, report = run_child(tmp_path, "import modelsaar.tray\n")
    assert r.returncode == 0, r.stderr
    hits = forbidden_in(report["attempted"])
    assert hits == {"tray": ["modelsaar.tray"]}, hits  # the package itself, and no GUI library
    assert "PIL" not in report["modules"] and "pystray" not in report["modules"]


def test_tray_entry_point_without_the_extra_prints_the_remedy_and_exits_nonzero(tmp_path: Path):
    # sys.modules[name] = None makes importlib.util.find_spec report the package as absent, whatever is installed.
    r, report = run_child(tmp_path, "import sys\nsys.modules['pystray'] = None\n" + TRAY_RUN)
    assert "@@EXIT@@ 2" in r.stdout
    assert "pip install 'modelsaar[tray]'" in r.stderr and "missing: pystray" in r.stderr
    assert "PIL" not in report["modules"]


def test_tray_entry_point_with_the_extra_reaches_the_gui_adapter_only_after_the_check(tmp_path: Path):
    """WO 5.6 revision of the WO 5.5 test (agreed with the orchestrator): with the extra present the entry point
    now hands over to the GUI adapter. The extra check itself still imports nothing (the stubs would raise), and
    a GUI library that cannot be loaded ends in exit 2 with a clear message, never a traceback or a network call."""
    stub = tmp_path / "stub"
    for name in ("pystray", "PIL"):
        (stub / name).mkdir(parents=True)
        (stub / name / "__init__.py").write_text("raise AssertionError('the entry point imported the GUI library')\n")
    config = _env(tmp_path)["MODELSAAR_HOME"]
    Path(config).mkdir(parents=True)
    (Path(config) / "config.yaml").write_text("server: {host: 127.0.0.1, port: 8484}\n")
    r, report = run_child(tmp_path, TRAY_RUN, extra_path=stub)
    assert "@@EXIT@@ 2" in r.stdout
    assert "GUI library could not be loaded (AssertionError)" in r.stderr, r.stderr
    assert "missing:" not in r.stderr and "Traceback" not in r.stderr
    assert "modelsaar.tray.gui" in report["attempted"] and "pystray" in report["attempted"]
    assert "pystray" not in report["modules"] and "PIL" not in report["modules"]
