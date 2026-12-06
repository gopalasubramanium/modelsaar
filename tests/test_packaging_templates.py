"""WO 1.10: the unpublished Homebrew formula template and its renderer (scripts/render_homebrew.py).

Fixture values only: no network, no `brew`, no build. `brew audit`, `brew install` and `brew test` are NOT RUN
(packaging/homebrew/README.md)."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

import modelsaar

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "render_homebrew.py"
TEMPLATE = ROOT / "packaging" / "homebrew" / "modelsaar.rb.template"
CORE_DEPENDENCIES = [
    "starlette>=0.40,<2",
    "uvicorn>=0.30,<1",
    "httpx>=0.27,<1",
    "pydantic>=2.6,<3",
    "pyyaml>=6,<7",
]
SDIST_SHA = hashlib.sha256(b"fixture sdist").hexdigest()
RESOURCES = [  # deliberately out of order: the renderer sorts them
    {
        "name": "PyYAML",
        "url": "https://files.pythonhosted.org/packages/source/p/pyyaml/pyyaml-6.0.2.tar.gz",
        "sha256": hashlib.sha256(b"fixture pyyaml").hexdigest(),
    },
    {
        "name": "anyio",
        "url": "https://files.pythonhosted.org/packages/source/a/anyio/anyio-4.4.0.tar.gz",
        "sha256": hashlib.sha256(b"fixture anyio").hexdigest(),
    },
]


def _load():
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # leave scripts/ as it is
    try:
        spec = importlib.util.spec_from_file_location("modelsaar_render_homebrew", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


rh = _load()
VERSION = rh.project_version()


def resources_file(tmp_path: Path, entries=RESOURCES) -> Path:
    path = tmp_path / "resources.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def run(tmp_path: Path, *extra: str, entries=RESOURCES) -> tuple[int, str]:
    """main() with an --out file; returns the exit code and the rendered text (empty on refusal).
    The required --version is VERSION; an --version in ``extra`` comes later, so argparse uses it."""
    out = tmp_path / "modelsaar.rb"
    if out.exists():
        out.unlink()
    args = [
        "--version",
        VERSION,
        "--sdist-sha256",
        SDIST_SHA,
        "--resources",
        str(resources_file(tmp_path, entries)),
        "--out",
        str(out),
    ]
    code = rh.main([*args, *extra])
    return code, out.read_text(encoding="utf-8") if out.exists() else ""


def render(**overrides) -> str:
    kw = dict(version=VERSION, package_version=VERSION, sdist_sha256=SDIST_SHA, resources=RESOURCES)
    kw.update(overrides)
    template = kw.pop("template", TEMPLATE.read_text(encoding="utf-8"))
    return rh.render(template, **kw)


# --------------------------------------------------------------------------- #
# The rendered formula
# --------------------------------------------------------------------------- #
def test_the_rendered_formula_is_complete_and_names_the_package_version(tmp_path):
    assert VERSION == modelsaar.__version__, "pyproject.toml and the package agree"
    code, text = run(tmp_path)
    assert code == 0
    assert not rh.LEFTOVER.findall(text), "no placeholder is left"
    assert all(p not in text for p in rh.PLACEHOLDERS)
    url = f"https://files.pythonhosted.org/packages/source/m/modelsaar/modelsaar-{VERSION}.tar.gz"
    assert f'  url "{url}"\n  sha256 "{SDIST_SHA}"\n' in text
    assert f"# Rendered by scripts/render_homebrew.py for ModelSaar {VERSION}." in text
    assert f"modelsaar-{VERSION}.tar.gz" in text
    assert "class Modelsaar < Formula\n  include Language::Python::Virtualenv\n" in text
    assert '  depends_on "python@3.12"\n' in text and '  license "Apache-2.0"\n' in text
    assert "  def install\n    virtualenv_install_with_resources\n  end\n" in text
    assert "UNPUBLISHED" in text.splitlines()[0]
    assert not re.search(r"^\s*version\s", text, re.M), "Homebrew takes the version from the sdist URL"


def test_the_test_block_runs_modelsaar_version(tmp_path):
    _, text = run(tmp_path)
    block = re.search(r"^  test do\n(.*?)^  end\n", text, re.M | re.S)
    assert block is not None
    assert (
        block.group(1).strip()
        == 'assert_equal "modelsaar #{version}", shell_output("#{bin}/modelsaar --version").strip'
    )


def test_resources_are_rendered_sorted_with_their_checksums(tmp_path):
    _, text = run(tmp_path)
    blocks = re.findall(
        r'^  resource "([^"]+)" do\n    url "([^"]+)"\n    sha256 "([0-9a-f]{64})"\n  end\n', text, re.M
    )
    assert blocks == [(r["name"], r["url"], r["sha256"]) for r in (RESOURCES[1], RESOURCES[0])]
    for r in RESOURCES:
        assert text.count(r["sha256"]) == 1 and text.count(r["url"]) == 1
    assert text.index("resource ") > text.index('depends_on "python@3.12"') and text.index(
        "resource "
    ) < text.index("def install")


def test_stdout_and_out_give_the_same_formula(tmp_path):
    _, written = run(tmp_path)
    args = [
        sys.executable,
        "-B",
        str(SCRIPT),
        "--version",
        VERSION,
        "--sdist-sha256",
        SDIST_SHA,
        "--resources",
        str(resources_file(tmp_path)),
    ]
    r = subprocess.run(args, capture_output=True, text=True, check=False)
    assert r.returncode == 0 and r.stderr == "", r.stderr
    assert r.stdout == written


def test_options_that_match_the_package_are_accepted(tmp_path):
    sdist = tmp_path / f"modelsaar-{VERSION}.tar.gz"
    sdist.write_bytes(b"fixture sdist")
    other = f"https://github.com/gopalasubramanium/modelsaar/releases/download/v{VERSION}/modelsaar-{VERSION}.tar.gz"
    code, text = run(
        tmp_path, "--version", VERSION, "--sdist", str(sdist), "--sdist-url", other, "--python", "python@3.13"
    )
    assert code == 0, "explicit values equal to the defaults' sources are accepted"
    assert f'  url "{other}"\n' in text and '  depends_on "python@3.13"\n' in text


# --------------------------------------------------------------------------- #
# Refusals
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "extra, message",
    [
        (("--sdist-sha256", SDIST_SHA.upper()), "--sdist-sha256 must be 64 lowercase hexadecimal characters"),
        (("--sdist-sha256", SDIST_SHA[:63]), "--sdist-sha256 must be 64 lowercase hexadecimal characters"),
        (("--sdist-sha256", "g" * 64), "--sdist-sha256 must be 64 lowercase hexadecimal characters"),
        (("--version", "9.9.9"), "does not match the package version"),
        (("--version", "1.2"), "is not a stable release version"),
        (("--version", "1.2.0rc1"), "is not a stable release version"),
        (("--sdist-url", "http://files.pythonhosted.org/packages/source/m/modelsaar/modelsaar-{v}.tar.gz"), "must be an https URL"),
        (("--sdist-url", "https://example.org/modelsaar-0.0.1.tar.gz"), "must name the file modelsaar-{v}.tar.gz"),
        (("--sdist-url", 'https://example.org/"#{x}"/modelsaar-{v}.tar.gz'), "must be an https URL"),
        (("--python", "python@3.9"), "--python must be one of"),
        (("--python", "python@3.14"), "--python must be one of"),
        (("--python", "python3"), "--python must be one of"),
    ],
    ids=[
        "sha_uppercase", "sha_short", "sha_not_hex", "version_mismatch", "version_short", "version_prerelease",
        "url_http", "url_wrong_file", "url_ruby_interpolation", "python_too_old", "python_too_new", "python_unversioned",
    ],
)  # fmt: skip
def test_malformed_inputs_are_refused(tmp_path, capsys, extra, message):
    extra = tuple(x.replace("{v}", VERSION) for x in extra)
    code, text = run(tmp_path, *extra)
    err = capsys.readouterr().err
    assert code == 1 and text == "", "nothing is written"
    assert err.startswith("render_homebrew: ") and message.replace("{v}", VERSION) in err, err


@pytest.mark.parametrize(
    "entries, message",
    [
        ({"name": "anyio"}, "must be a non-empty JSON list"),
        ([], "must be a non-empty JSON list"),
        ([{"name": "anyio", "url": RESOURCES[1]["url"]}], "exactly the string fields name, url and sha256"),
        ([{**RESOURCES[1], "extra": "x"}], "exactly the string fields name, url and sha256"),
        ([{**RESOURCES[1], "sha256": 1}], "exactly the string fields name, url and sha256"),
        ([{**RESOURCES[1], "name": "any io"}], "is not a distribution name"),
        ([{**RESOURCES[1], "name": "ModelSaar"}], "modelsaar is the formula itself"),
        ([RESOURCES[0], {**RESOURCES[1], "name": "pyyaml"}], "is listed twice"),
        ([{**RESOURCES[1], "url": RESOURCES[1]["url"].replace("https", "http")}], ".url must be an https URL"),
        ([{**RESOURCES[1], "url": RESOURCES[1]["url"] + '"'}], ".url must be an https URL"),
        ([{**RESOURCES[1], "sha256": RESOURCES[1]["sha256"].upper()}], ".sha256 must be 64 lowercase hexadecimal"),
    ],
    ids=[
        "not_a_list", "empty", "missing_field", "extra_field", "non_string", "bad_name", "itself", "duplicate",
        "http_url", "quote_in_url", "uppercase_sha",
    ],
)  # fmt: skip
def test_malformed_resources_are_refused(tmp_path, capsys, entries, message):
    code, text = run(tmp_path, entries=entries)
    err = capsys.readouterr().err
    assert code == 1 and text == "" and message in err, err


SECRET = "s3cret-pw"


@pytest.mark.parametrize(
    "option, entries, where",
    [
        (("--sdist-url", f"https://user:{SECRET}@example.org/modelsaar-{VERSION}.tar.gz"), None, "--sdist-url"),
        ((), [RESOURCES[0], {**RESOURCES[1], "url": f"https://user:{SECRET}@example.org/anyio-4.4.0.tar.gz"}],
         "resources[1].url"),
        ((), [{**RESOURCES[1], "url": f"https://{SECRET}@files.pythonhosted.org/anyio-4.4.0.tar.gz"}],
         "resources[0].url"),
    ],
    ids=["sdist_user_password", "resource_user_password", "resource_token_only"],
)  # fmt: skip
def test_urls_with_user_info_are_refused_without_echoing_it(tmp_path, capsys, option, entries, where):
    code, text = run(tmp_path, *option, entries=entries if entries is not None else RESOURCES)
    err = capsys.readouterr().err
    assert code == 1 and text == "", "nothing is written"
    assert err.startswith(f"render_homebrew: {where} must not contain '@'"), err
    assert "percent-encode a literal '@' as %40" in err, "the message says what to do instead"
    assert SECRET not in err, "the credential is not echoed"


def test_percent_encoded_characters_in_urls_are_still_accepted(tmp_path):
    sdist_url = f"https://example.org/a%40b/modelsaar-{VERSION}.tar.gz"
    resource = {**RESOURCES[1], "url": "https://example.org/a%40b/anyio-4.4.0.tar.gz"}
    code, text = run(tmp_path, "--sdist-url", sdist_url, entries=[resource])
    assert code == 0
    assert f'  url "{sdist_url}"\n' in text and f'    url "{resource["url"]}"\n' in text


def test_unreadable_resources_and_a_mismatched_sdist_are_refused(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("[{", encoding="utf-8")
    assert rh.main(["--version", VERSION, "--sdist-sha256", SDIST_SHA, "--resources", str(bad)]) == 1
    assert "cannot read --resources" in capsys.readouterr().err
    absent = str(tmp_path / "absent.json")
    assert rh.main(["--version", VERSION, "--sdist-sha256", SDIST_SHA, "--resources", absent]) == 1
    assert "cannot read --resources" in capsys.readouterr().err
    sdist = tmp_path / "modelsaar.tar.gz"
    sdist.write_bytes(b"not the fixture sdist")
    code, text = run(tmp_path, "--sdist", str(sdist))
    assert code == 1 and text == "" and "not the --sdist-sha256 given" in capsys.readouterr().err
    with pytest.raises(SystemExit) as e:
        rh.main(["--version", VERSION, "--resources", str(resources_file(tmp_path))])
    assert e.value.code == 2, "--sdist-sha256 is required"
    with pytest.raises(SystemExit) as e:
        rh.main(["--version", VERSION, "--sdist-sha256", SDIST_SHA])
    assert e.value.code == 2, "--resources is required"
    with pytest.raises(SystemExit) as e:
        rh.main(["--sdist-sha256", SDIST_SHA, "--resources", str(resources_file(tmp_path))])
    assert e.value.code == 2, "--version is required, even though pyproject.toml declares one"
    assert "the following arguments are required: --version" in capsys.readouterr().err


def test_a_template_that_drifts_from_the_renderer_is_refused():
    template = TEMPLATE.read_text(encoding="utf-8")
    with pytest.raises(rh.RenderError, match="the template lacks @RESOURCES@"):
        render(template=template.replace("@RESOURCES@", ""))
    with pytest.raises(rh.RenderError, match="leftover placeholder"):
        render(template=template + "# @TAP_NAME@\n")
    assert sorted(set(rh.LEFTOVER.findall(template))) == sorted(rh.PLACEHOLDERS), (
        "every placeholder is documented"
    )


# --------------------------------------------------------------------------- #
# The renderer and the package
# --------------------------------------------------------------------------- #
def test_the_version_comes_from_pyproject_without_tomllib(tmp_path):
    assert rh.project_version() == modelsaar.__version__
    other = tmp_path / "pyproject.toml"
    other.write_text(
        '[tool.x]\nversion = "0.0.1"\n\n[project]\nname = "modelsaar"\nversion = "3.4.5"\n', encoding="utf-8"
    )
    assert rh.project_version(other) == "3.4.5", "the [project] table, not another table's version"
    other.write_text('[tool.x]\nversion = "0.0.1"\n', encoding="utf-8")
    with pytest.raises(rh.RenderError, match="declares no \\[project\\] version"):
        rh.project_version(other)


def test_the_renderer_uses_only_the_standard_library_and_no_network():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}, imported
    assert not imported & {"urllib", "http", "socket", "ssl", "ftplib", "subprocess", "tomllib"}, imported


def test_the_core_dependencies_are_unchanged():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    block = re.search(r"^dependencies = \[\n(.*?)^\]", text, re.M | re.S)
    assert block is not None
    assert re.findall(r'"([^"]+)"', block.group(1)) == CORE_DEPENDENCIES
