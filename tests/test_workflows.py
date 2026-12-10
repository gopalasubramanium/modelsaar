"""The site-release workflow (.github/workflows/site-release.yml): what it may do, and its tag guard.

Static checks pin the promises: it parses, it runs only for version tags, it can only read the repository,
every action is pinned by SHA like the other workflows, and it builds, checks and uploads but never publishes.
The tag guard is executed, not just read: its script is taken from the workflow and run the way the workflow
runs it (``python -`` on stdin, the tag in ``GITHUB_REF_NAME``) against this repository and against fixture
trees that carry a copy of the real ``site/facts.py``. The trigger glob is deliberately broad; the guard is
the exact check, and the tests show the difference. Nothing here contacts GitHub or runs the workflow.

The release workflow (.github/workflows/release.yml, WO 1.12): its `github-release` job only drafts a GitHub
Release for a stable tag, and the four existing jobs are byte-identical to commit b5fa190 (recorded digests,
so no git history is needed) except that the two container jobs carry an opt-in guard since 1.3.0. Running the workflow on GitHub is NOT RUN.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github/workflows"
SITE_RELEASE = WORKFLOWS / "site-release.yml"
TRIGGER = "v[0-9]*.[0-9]*.[0-9]*"
SHA_PIN = re.compile(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}")
PINNED_LINE = re.compile(r"^\s*(?:-\s+)?uses:\s+(\S+)(.*)$")
VERSION_COMMENT = re.compile(r"\s+# v\d+\.\d+\.\d+")


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _on(wf: dict) -> dict:
    return wf["on"] if "on" in wf else wf[True]  # YAML 1.1 (PyYAML) reads the key `on` as the boolean True


def _job(wf: dict) -> dict:
    assert list(wf["jobs"]) == ["site"], "one job"
    return wf["jobs"]["site"]


def _steps() -> list[dict]:
    return _job(_load(SITE_RELEASE))["steps"]


def _guard_step() -> tuple[int, dict]:
    found = [(i, s) for i, s in enumerate(_steps()) if str(s.get("name", "")).startswith("Verify the tag")]
    assert len(found) == 1, "exactly one tag guard step"
    return found[0]


def _guard_script() -> str:
    run = _guard_step()[1]["run"]
    m = re.fullmatch(r"python - <<'PY'\n(.*\n)PY\n?", run, re.S)
    assert m, "the guard is one quoted here-document fed to `python -`"
    return m.group(1)


def _uses(path: Path) -> list[tuple[str, str]]:
    """(action reference, rest of the line) for every `uses:` line of a workflow file."""
    return [
        (m.group(1), m.group(2))
        for line in path.read_text(encoding="utf-8").splitlines()
        if (m := PINNED_LINE.match(line))
    ]


# --------------------------------------------------------------------------- #
# Static properties
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("path", sorted(WORKFLOWS.glob("*.yml")), ids=lambda p: p.name)
def test_every_workflow_parses_and_pins_its_actions_by_sha(path):
    assert isinstance(_load(path), dict)
    uses = _uses(path)
    assert all(SHA_PIN.fullmatch(ref) for ref, _ in uses), [
        ref for ref, _ in uses if not SHA_PIN.fullmatch(ref)
    ]


def test_site_release_runs_only_for_version_tags_through_a_glob():
    on = _on(_load(SITE_RELEASE))
    assert on == {"push": {"tags": [TRIGGER]}}, (
        "tag pushes only: no branches, pull requests, dispatch or schedule"
    )
    # A GitHub filter pattern is a glob, not a regular expression: no anchors, escapes, groups or quantifiers.
    assert not set(TRIGGER) & set("^$\\+(){}|")


def test_the_trigger_glob_is_broader_than_the_guard_and_the_guard_is_exact(tmp_path):
    """Tags the glob lets through but the exact guard refuses. fnmatch stands in for GitHub's glob here; it
    differs only for "/", which no tag below contains."""
    tree = _tree(tmp_path, version="1.3.0", stable="v1.2.0")
    for tag in ("v1.3.0-rc.1", "v1.3.0.1", "v1x.3.0", "v1.3.0abc", "v1.3.0-hotfix"):
        assert fnmatch.fnmatchcase(tag, TRIGGER), tag
        r = _run_guard(tree, tag)
        assert r.returncode == 1 and "is not a stable release tag vMAJOR.MINOR.PATCH" in r.stdout, (
            tag,
            r.stdout,
        )
    for tag in ("1.3.0", "v1.3", "release-1.3.0"):
        assert not fnmatch.fnmatchcase(tag, TRIGGER), tag
    assert fnmatch.fnmatchcase("v1.3.0", TRIGGER) and _run_guard(tree, "v1.3.0").returncode == 0
    # A tag with a "-" suffix does not even start the job (as in release.yml); the guard refuses it as well.
    assert _job(_load(SITE_RELEASE))["if"] == "${{ !contains(github.ref_name, '-') }}"


def test_site_release_can_only_read_and_never_publishes():
    wf = _load(SITE_RELEASE)
    assert wf["permissions"] == {"contents": "read"}
    job = _job(wf)
    assert "permissions" not in job and "environment" not in job, (
        "no job widens the token or uses a deployment environment"
    )
    structure = json.dumps(wf)  # the parsed workflow, without its comments
    for forbidden in ("id-token", "pages", "contents: write", "write-all", "packages", "deployments", "secrets.", "GITHUB_TOKEN",
                      "gh-pages", "git push", "publish_pages", "deploy-pages", "upload-pages-artifact", "docker", "twine"):  # fmt: skip
        assert forbidden not in structure, forbidden
    for step in job["steps"]:
        assert "${{" not in step.get("run", ""), (
            "no expression is expanded inside a shell script; the tag is read from GITHUB_REF_NAME"
        )


def test_site_release_pins_actions_like_the_other_workflows():
    shas: dict[str, set[str]] = {}
    commented: dict[str, set[str]] = {}
    for path in WORKFLOWS.glob("*.yml"):
        if path != SITE_RELEASE:
            for ref, rest in _uses(path):
                shas.setdefault(ref.split("@")[0], set()).add(ref)
                if m := VERSION_COMMENT.match(rest):
                    commented.setdefault(ref.split("@")[0], set()).add(ref + m.group(0))
    uses = _uses(SITE_RELEASE)
    assert [ref.split("@")[0] for ref, _ in uses] == [
        "actions/checkout",
        "actions/setup-python",
        "actions/upload-artifact",
    ]
    for ref, rest in uses:
        assert SHA_PIN.fullmatch(ref) and VERSION_COMMENT.fullmatch(rest), (ref, rest)
        action = ref.split("@")[0]
        assert shas[action] == {ref} and commented[action] == {ref + rest}, (
            f"{ref}{rest} is the pin and version the existing workflows use"
        )


def test_site_release_checks_out_the_tag_guards_then_builds_checks_and_uploads():
    steps = _steps()
    order = [s.get("uses", "").split("@")[0] or s["run"].split("\n")[0] for s in steps]
    assert order == [
        "actions/checkout", "actions/setup-python", "python - <<'PY'", "python -m pip install -e '.[dev]' markdown",
        "python site/build.py", "python site/check_site.py", "actions/upload-artifact",
    ]  # fmt: skip
    assert steps[0]["with"] == {"fetch-depth": 0, "persist-credentials": False}, (
        "full history for page dates; no credentials kept"
    )
    assert "ref" not in steps[0]["with"], "a tag push checks out that tag"
    assert _guard_step()[0] < order.index("python -m pip install -e '.[dev]' markdown"), (
        "the guard runs before anything is installed"
    )
    assert steps[4]["run"] == "python site/build.py" and steps[5]["run"] == "python site/check_site.py", (
        "a production build and its checks, no flags"
    )
    assert steps[6]["with"] == {
        "name": "site-dist-${{ github.ref_name }}",
        "path": "site/dist",
        "if-no-files-found": "error",
    }


def test_no_step_rewrites_the_release_facts():
    for step in _steps():
        run = step.get("run", "")
        # an assignment (`=` not followed by `=`), not the guard's `==` comparisons
        assert not re.search(
            r"\bsed\b|>\s*site/|write_text|open\(|(STABLE_TAG|PYPI_VERSION)\s*=(?!=)", run
        ), run.split("\n")[0]
    assert re.search(r"(STABLE_TAG|PYPI_VERSION)\s*=(?!=)", "facts.STABLE_TAG = 'v9.9.9'"), (
        "the pattern does catch an assignment"
    )
    assert (
        "spec_from_file_location" in _guard_script() and "sys.dont_write_bytecode = True" in _guard_script()
    )


# --------------------------------------------------------------------------- #
# The tag guard, executed
# --------------------------------------------------------------------------- #
def _tree(
    tmp_path: Path, *, version: str, stable: str, pyproject: str | None = None, pypi: str | None = None
) -> Path:
    """A checkout-shaped fixture: pyproject.toml, src/modelsaar/__init__.py and a copy of the real
    site/facts.py whose recorded-release lines are replaced (the rest of the module is the real one)."""
    tree = tmp_path / f"tree-{version}-{stable}-{pyproject}-{pypi}"
    (tree / "site").mkdir(parents=True)
    (tree / "src/modelsaar").mkdir(parents=True)
    (tree / "src/modelsaar/__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
    (tree / "pyproject.toml").write_text(
        f'[project]\nname = "modelsaar"\nversion = "{pyproject or version}"\n', encoding="utf-8"
    )
    pypi = pypi or stable.removeprefix("v")
    facts = (ROOT / "site/facts.py").read_text(encoding="utf-8")
    for name, value in (
        ("STABLE_TAG", stable),
        ("PYPI_VERSION", pypi),
        ("VERSION_STRING", f"{pypi} (stable)"),
    ):
        facts, n = re.subn(rf'^{name} = "[^"]*"', f'{name} = "{value}"', facts, flags=re.M)
        assert n == 1, name
    (tree / "site/facts.py").write_text(facts, encoding="utf-8")
    return tree


def _snapshot(tree: Path) -> dict[str, str]:
    return {
        str(p.relative_to(tree)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(tree.rglob("*"))
        if p.is_file()
    }


def _run_guard(tree: Path, tag: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
    before = _snapshot(tree)
    r = subprocess.run(
        [sys.executable, "-"],
        input=_guard_script(),
        cwd=tree,
        env={**env, "GITHUB_REF_NAME": tag, "PYTHONIOENCODING": "utf-8"},  # a non-ASCII tag prints on Windows too
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert _snapshot(tree) == before, (
        "the guard changes nothing in the checkout: no facts overlay, no bytecode"
    )
    return r


@pytest.mark.parametrize(
    "tag, version, stable, pyproject, pypi, error",
    [
        # the normal state right after tagging: the published facts still name the previous release
        ("v1.3.0", "1.3.0", "v1.2.0", None, None, None),
        ("v1.3.0", "1.3.0", "v0.3.0", None, None, None),
        # the facts already name this tag
        ("v1.3.0", "1.3.0", "v1.3.0", None, None, None),
        # a recorded release later than the candidate is refused
        ("v1.3.0", "1.3.0", "v1.3.1", None, None, "is later than the tag v1.3.0"),
        ("v1.3.0", "1.3.0", "v1.4.0", None, None, "is later than the tag v1.3.0"),
        ("v1.3.0", "1.3.0", "v2.0.0", None, None, "is later than the tag v1.3.0"),
        # numbers, not strings: as text "v1.10.0" < "v1.9.0"
        ("v1.10.0", "1.10.0", "v1.9.0", None, None, None),
        ("v1.9.0", "1.9.0", "v1.10.0", None, None, "facts.STABLE_TAG v1.10.0 is later than the tag v1.9.0"),
        ("v10.0.0", "10.0.0", "v9.9.9", None, None, None),
        # the candidate must be exactly the source
        ("v1.3.0", "1.3.0", "v1.2.0", "1.3.1", None, "does not match the package version 1.3.1 (pyproject.toml)"),
        ("v1.3.0", "1.3.1", "v1.2.0", "1.3.0", None, "does not match facts.SOURCE_VERSION 1.3.1"),
        ("v1.3.1", "1.3.0", "v1.2.0", None, None, "does not match the package version 1.3.0"),
        # the recorded release must itself be a stable tag that agrees with its PyPI version
        ("v1.3.0", "1.3.0", "v1.3.0-rc.1", None, "1.3.0", "is not a stable release tag"),
        ("v1.3.0", "1.3.0", "v1.2.0", None, "1.2.1", "facts.STABLE_TAG v1.2.0 and facts.PYPI_VERSION 1.2.1 disagree"),
    ],
)  # fmt: skip
def test_the_tag_guard_compares_the_tag_with_the_source_and_the_recorded_release(
    tmp_path, tag, version, stable, pyproject, pypi, error
):
    r = _run_guard(_tree(tmp_path, version=version, stable=stable, pyproject=pyproject, pypi=pypi), tag)
    if error is None:
        assert r.returncode == 0 and r.stdout.startswith(
            f"ok: tag {tag} == package {version} == source {version}"
        ), r.stdout + r.stderr
    else:
        assert r.returncode == 1 and r.stdout.startswith("::error::") and error in r.stdout, (
            r.stdout + r.stderr
        )


def test_the_tag_guard_reads_the_version_from_the_project_table_only(tmp_path):
    tree = _tree(tmp_path, version="1.3.0", stable="v1.2.0")
    (tree / "pyproject.toml").write_text(
        '[tool.other]\nversion = "1.3.0"\n\n[project]\nname = "modelsaar"\n', encoding="utf-8"
    )
    r = _run_guard(tree, "v1.3.0")
    assert r.returncode == 1 and "pyproject.toml declares no [project] version" in r.stdout, (
        r.stdout + r.stderr
    )


def test_a_string_comparison_would_have_let_the_later_release_through():
    """Why the guard compares integer tuples: the refused case above sorts the other way as text."""
    assert "v1.10.0" < "v1.9.0" and (1, 10, 0) > (1, 9, 0)


@pytest.mark.parametrize(
    "tag",
    [
        "",
        "v1.3",
        "1.3.0",
        "v1.3.0-rc.1",
        "v1.3.0.1",
        "v1.3.0\n",
        " v1.3.0",
        "V1.3.0",
        "v1.3.x",
        "v１.3.0",
        "v1.3.0+build",
    ],
)
def test_the_tag_guard_accepts_only_v_major_minor_patch(tmp_path, tag):
    r = _run_guard(_tree(tmp_path, version="1.3.0", stable="v1.2.0"), tag)
    assert r.returncode == 1 and "is not a stable release tag vMAJOR.MINOR.PATCH" in r.stdout, (
        tag,
        r.stdout + r.stderr,
    )


def test_the_tag_guard_passes_for_this_repository_at_its_own_version_only():
    """Against the real tree: the tag of the source version passes whatever release the facts record (equal
    after the post-tag update, earlier while a release is in progress); the next patch tag does not."""
    version = re.search(
        r'^version\s*=\s*"([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M
    ).group(1)
    assert version == re.search(
        r'__version__\s*=\s*"([^"]+)"', (ROOT / "src/modelsaar/__init__.py").read_text(encoding="utf-8")
    ).group(1)
    major, minor, patch = (int(x) for x in version.split("."))
    ok = subprocess.run(
        [sys.executable, "-"],
        input=_guard_script(),
        cwd=ROOT,
        env={**os.environ, "GITHUB_REF_NAME": f"v{version}"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ok.returncode == 0 and ok.stdout.startswith(f"ok: tag v{version} =="), ok.stdout + ok.stderr
    nxt = subprocess.run(
        [sys.executable, "-"],
        input=_guard_script(),
        cwd=ROOT,
        env={**os.environ, "GITHUB_REF_NAME": f"v{major}.{minor}.{patch + 1}"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert nxt.returncode == 1 and "does not match the package version" in nxt.stdout, nxt.stdout


# --------------------------------------------------------------------------- #
# release.yml: the draft GitHub Release job (WO 1.12)
# --------------------------------------------------------------------------- #
RELEASE = WORKFLOWS / "release.yml"
STABLE_GUARD = "${{ !contains(github.ref_name, '-') }}"
# Since 1.3.0 the two container jobs run only when the repository variable PUBLISH_CONTAINER_IMAGE is 'true'
# (unset by default), so a stable tag publishes to PyPI and drafts the GitHub Release without pushing an image.
IMAGE_GUARD = "${{ !contains(github.ref_name, '-') && vars.PUBLISH_CONTAINER_IMAGE == 'true' }}"
IMAGE_JOBS = ("image", "image-manifest")
# SHA-256 and line count of each existing job's exact text block in release.yml at commit b5fa190: from the
# first line after the blank line that ends the previous block (a comment above the job belongs to it) to the
# line before the next blank line, with one final newline. Computed offline from
# `git show b5fa190:.github/workflows/release.yml`, so this test needs no git history and never skips.
BASELINE_JOBS = {
    "build": ("e4c4593190ffdd55a3cf3dc41ad9e6833800f297a76a801724855c0294df57b2", 30),
    "pypi": ("1ca0292b641552751e0ed91c1995f06865cf7b55cf116043cc0cbbd06521a2a4", 15),
    "image": ("df43fb878af785a95f051e134064818cd34bde1fb0bd722c952491610ba0c8d8", 30),
    "image-manifest": ("1b533056dd4a8b56c485f9823f5aae922c31b13253fad93b91c3e48c53b16e14", 18),
}
GH_RELEASE_RUN = (
    'NOTES="docs/releases/${GITHUB_REF_NAME}.md"\n'
    'test -f "$NOTES" || { echo "missing $NOTES"; exit 1; }\n'
    'gh release create "$GITHUB_REF_NAME" --draft --verify-tag \\\n'
    '  --title "ModelSaar ${GITHUB_REF_NAME#v}" --notes-file "$NOTES" dist/* SHA256SUMS\n'
)


def _release_blocks() -> list[tuple[str, str]]:
    """(job name, exact text block) for every job of release.yml, in file order."""
    body = RELEASE.read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    blocks = []
    for chunk in body.split("\n\n"):
        chunk = chunk.strip("\n") + "\n"
        names = re.findall(r"^  ([a-z][a-z-]*):$", chunk, re.M)
        assert len(names) == 1, f"one job per block: {chunk.splitlines()[0]}"
        blocks.append((names[0], chunk))
    return blocks


def _gh_release() -> dict:
    return _load(RELEASE)["jobs"]["github-release"]


def test_release_has_the_four_existing_jobs_then_github_release():
    order = ["build", "pypi", "image", "image-manifest", "github-release"]
    assert list(_load(RELEASE)["jobs"]) == order
    assert [name for name, _ in _release_blocks()] == order, "the new job is appended after the others"


def test_the_existing_release_jobs_are_byte_identical_to_b5fa190():
    blocks = dict(_release_blocks())
    for name, (digest, lines) in BASELINE_JOBS.items():
        block = blocks[name]
        if name in IMAGE_JOBS:
            # The only permitted change is the opt-in guard on the job's `if:` line; everything else is identical.
            assert block.count(f"    if: {IMAGE_GUARD}\n") == 1, f"{name} must carry the container opt-in guard"
            block = block.replace(f"    if: {IMAGE_GUARD}\n", f"    if: {STABLE_GUARD}\n")
        assert (hashlib.sha256(block.encode("utf-8")).hexdigest(), len(block.splitlines())) == (
            digest,
            lines,
        ), f"{name} changed since b5fa190"


def test_release_triggers_and_default_permissions_are_unchanged():
    wf = _load(RELEASE)
    assert _on(wf) == {"push": {"tags": ["v[0-9]+.[0-9]+.[0-9]+"]}}
    assert wf["permissions"] == {"contents": "read"}
    assert all(job["if"] == (IMAGE_GUARD if name in IMAGE_JOBS else STABLE_GUARD) for name, job in wf["jobs"].items()), (
        "every job keeps the stable-tag guard; the container jobs also need the explicit opt-in"
    )


def test_container_jobs_never_run_without_the_explicit_opt_in_variable():
    jobs = _load(RELEASE)["jobs"]
    for name in IMAGE_JOBS:
        guard = jobs[name]["if"]
        assert guard.startswith("${{ !contains(github.ref_name, '-') && ") and guard.endswith(" }}")
        assert "vars.PUBLISH_CONTAINER_IMAGE == 'true'" in guard and "||" not in guard
    # The jobs that publish to PyPI and draft the release do not depend on the container jobs.
    assert jobs["pypi"]["needs"] == "build" and jobs["github-release"]["needs"] == "build"
    assert "image" not in str(jobs["pypi"]) and "packages" not in jobs["pypi"].get("permissions", {})


def test_github_release_needs_only_build_and_may_only_write_contents():
    job = _gh_release()
    assert set(job) == {"needs", "if", "runs-on", "permissions", "steps"}, "no environment, matrix or outputs"
    assert job["needs"] == "build"
    assert job["if"] == STABLE_GUARD
    assert job["runs-on"] == "ubuntu-latest"
    assert job["permissions"] == {"contents": "write"}


def test_github_release_pins_its_actions_like_the_existing_jobs():
    blocks = dict(_release_blocks())
    lines = [m for line in blocks["github-release"].splitlines() if (m := PINNED_LINE.match(line))]
    assert [m.group(1).split("@")[0] for m in lines] == ["actions/checkout", "actions/download-artifact"]
    others = {
        m.group(1) + m.group(2)
        for name, block in blocks.items()
        if name != "github-release"
        for line in block.splitlines()
        if (m := PINNED_LINE.match(line))
    }
    for m in lines:
        assert SHA_PIN.fullmatch(m.group(1)) and VERSION_COMMENT.fullmatch(m.group(2)), m.group(0)
        assert m.group(1) + m.group(2) in others, f"{m.group(1)} is the pin and version the existing jobs use"


def test_github_release_checks_out_without_credentials_and_downloads_the_build_artifact():
    steps = _gh_release()["steps"]
    assert len(steps) == 4
    assert steps[0]["uses"].startswith("actions/checkout@")
    assert steps[0]["with"] == {"persist-credentials": False}, "no token is left in .git/config"
    assert steps[1]["uses"].startswith("actions/download-artifact@")
    assert steps[1]["with"] == {"name": "dist", "path": "dist/"}
    upload = [s for s in _load(RELEASE)["jobs"]["build"]["steps"] if "upload-artifact" in s.get("uses", "")]
    assert [s["with"] for s in upload] == [{"name": "dist", "path": "dist/"}], "the artifact build uploads"


def test_github_release_writes_sha256sums_at_the_root_over_dist():
    step = _gh_release()["steps"][2]
    assert set(step) == {"name", "run"}
    assert step["run"] == "sha256sum dist/* > SHA256SUMS\ncat SHA256SUMS\n", (
        "entries read dist/<file>, so `sha256sum -c SHA256SUMS` works from the root; the file is outside "
        "dist/, so it never hashes itself"
    )


def test_github_release_creates_only_a_draft_with_the_tag_notes():
    step = _gh_release()["steps"][3]
    assert set(step) == {"name", "env", "run"}
    assert step["env"] == {"GH_TOKEN": "${{ github.token }}"}, "the token reaches the gh step only"
    assert step["run"] == GH_RELEASE_RUN
    run = step["run"]
    assert run.index('test -f "$NOTES"') < run.index("gh release create"), "notes are checked before gh runs"
    for arg in (
        "--draft",
        "--verify-tag",
        '--notes-file "$NOTES"',
        '--title "ModelSaar ${GITHUB_REF_NAME#v}"',
    ):
        assert arg in run, arg
    assert all("env" not in s for s in _gh_release()["steps"][:3]), "no other step sees a token"


def test_github_release_runs_no_publishing_or_pushing_command():
    job = _gh_release()
    structure = json.dumps(job)  # the parsed job, without comments
    for forbidden in ("git push", "git tag", "gh release edit", "gh release upload", "gh release delete", "--latest",
                      "--draft=false", "--prerelease", "publish", "id-token", "packages", "secrets.", "GITHUB_TOKEN",
                      "write-all", "environment", "curl", "gh api"):  # fmt: skip
        assert forbidden not in structure, forbidden
    for step in job["steps"]:
        assert "${{" not in step.get("run", ""), "no expression is expanded inside a shell script"
    assert structure.count("${{") == 2, "only the job guard and the gh step's token are expressions"


def test_the_release_notes_for_the_package_version_exist():
    version = re.search(
        r'^version\s*=\s*"([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M
    ).group(1)
    assert (ROOT / "docs/releases" / f"v{version}.md").is_file(), "the current tag would find its notes"
    names = sorted(p.name for p in (ROOT / "docs/releases").glob("*.md"))
    assert names and all(re.fullmatch(r"v\d+\.\d+\.\d+\.md", n) for n in names), names
