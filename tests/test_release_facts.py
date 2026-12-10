"""The release version is stated in several places; they must agree.

The package version (``pyproject.toml`` and ``modelsaar.__version__``), the website facts
(``site/facts.py``), the roadmap's "Current release" line and the release notes are separate files.
A release that updates some of them and not the others leaves the site or the roadmap naming the wrong
release, so this test reads each one from the repository and compares them.
"""

from __future__ import annotations

import ast
import importlib.util
import re
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent


def _pyproject_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    project = re.search(r"^\[project\]\s*$(.*?)(?=^\[|\Z)", text, re.M | re.S)
    assert project, "pyproject.toml has no [project] table"
    version = re.search(r'^version\s*=\s*"([^"]+)"\s*$', project.group(1), re.M)
    assert version, "pyproject.toml [project] has no static version"
    return version.group(1)


def _package_version() -> str:
    tree = ast.parse((ROOT / "src/modelsaar/__init__.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets):
            assert isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
            return node.value.value
    raise AssertionError("src/modelsaar/__init__.py defines no __version__")


def _site_facts() -> ModuleType:
    # Loaded by path under its own name: a plain ``import site`` would be the standard library module.
    spec = importlib.util.spec_from_file_location("modelsaar_site_facts", ROOT / "site/facts.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _roadmap_current_release() -> str:
    text = (ROOT / "docs/roadmap.md").read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if "Current release:" in line]
    assert len(lines) == 1, f"docs/roadmap.md must have exactly one 'Current release:' line, found {len(lines)}"
    match = re.search(r"Current release:\s*\[([0-9][^\]]*)\]\(releases/v([^)]+)\.md\)", lines[0])
    assert match, f"the roadmap's current-release line does not link its release notes: {lines[0]!r}"
    named, linked = match.groups()
    assert named == linked, f"the roadmap names {named} but links releases/v{linked}.md"
    return named


def test_pyproject_version_matches_package_version():
    assert _pyproject_version() == _package_version()


def test_site_pypi_version_matches_the_roadmap_current_release():
    assert _site_facts().PYPI_VERSION == _roadmap_current_release()


def test_release_notes_exist_for_the_site_pypi_version():
    version = _site_facts().PYPI_VERSION
    assert (ROOT / f"docs/releases/v{version}.md").is_file(), f"docs/releases/v{version}.md is missing"


def test_site_stable_tag_is_the_pypi_version():
    facts = _site_facts()
    assert facts.STABLE_TAG == "v" + facts.PYPI_VERSION
