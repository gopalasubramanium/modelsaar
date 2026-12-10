"""WO 1.10: the unpublished Homebrew formula template and its renderer (scripts/render_homebrew.py).
WO 1.11: the unpublished winget manifest templates and their renderer (scripts/render_winget.py).

Fixture values only: no network, no `brew`, no `winget`, no build. `brew audit`, `brew install`, `brew test`
and `winget validate` are NOT RUN (packaging/homebrew/README.md, packaging/winget/README.md)."""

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
import yaml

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


# --------------------------------------------------------------------------- #
# WO 1.11: winget manifests (scripts/render_winget.py)
# --------------------------------------------------------------------------- #
WINGET_SCRIPT = ROOT / "scripts" / "render_winget.py"
WINGET_DIR = ROOT / "packaging" / "winget"
IDENTIFIER = "GopalaSubramanium.ModelSaar"
WINGET_FILES = {
    "version": f"{IDENTIFIER}.yaml",
    "installer": f"{IDENTIFIER}.installer.yaml",
    "defaultLocale": f"{IDENTIFIER}.locale.en-US.yaml",
}
INSTALLER_SHA = hashlib.sha256(b"fixture installer").hexdigest()
INSTALLER_URL = f"https://example.invalid/modelsaar-{VERSION}-x64.msi"  # reserved domain: nothing is there


def _load_winget():
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # leave scripts/ as it is
    try:
        spec = importlib.util.spec_from_file_location("modelsaar_render_winget", WINGET_SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


rw = _load_winget()


def winget(tmp_path: Path, **options) -> tuple[int, dict[str, str]]:
    """main() with fixture options (an option set to None is left out); returns the exit code and the
    files now in the output directory, by name."""
    out = tmp_path / "manifests"
    out.mkdir(exist_ok=True)
    values = {
        "version": VERSION,
        "installer_type": "msi",
        "installer_url": INSTALLER_URL,
        "installer_sha256": INSTALLER_SHA,
        "out_dir": str(out),
    }
    values.update(options)
    argv = []
    for key, value in values.items():
        if value is not None:
            argv += [f"--{key.replace('_', '-')}", value]
    code = rw.main(argv)
    files = {f.name: f.read_text(encoding="utf-8") for f in out.iterdir()} if out.is_dir() else {}
    return code, files


def winget_templates() -> dict[str, str]:
    return {kind: (WINGET_DIR / name).read_text(encoding="utf-8") for kind, (name, _) in rw.MANIFESTS.items()}


def winget_render(templates=None, **overrides) -> dict[str, str]:
    kw = dict(
        version=VERSION,
        package_version=VERSION,
        installer_type="msi",
        installer_url=INSTALLER_URL,
        installer_sha256=INSTALLER_SHA,
    )
    kw.update(overrides)
    return rw.render(templates if templates is not None else winget_templates(), **kw)


def test_the_three_winget_manifests_render_and_parse_as_yaml(tmp_path, capsys):
    code, files = winget(tmp_path)
    assert code == 0 and capsys.readouterr().err == ""
    assert sorted(files) == sorted(WINGET_FILES.values()), (
        "exactly the three manifests, by their winget names"
    )
    for kind, name in WINGET_FILES.items():
        text = files[name]
        assert not rh.LEFTOVER.search(text) and not any(p in text for p in rw.PLACEHOLDERS), name
        assert "TEMPLATE, UNPUBLISHED" in text.splitlines()[0]
        assert f"$schema=https://aka.ms/winget-manifest.{kind}.1.6.0.schema.json" in text, "schema recorded"
        manifest = yaml.safe_load(text)
        assert isinstance(manifest, dict), name
        for key in ("PackageIdentifier", "PackageVersion", "ManifestType", "ManifestVersion"):
            assert isinstance(manifest.get(key), str), (name, key)
        assert manifest["PackageIdentifier"] == IDENTIFIER
        assert manifest["PackageVersion"] == VERSION == modelsaar.__version__
        assert manifest["ManifestType"] == kind
        assert manifest["ManifestVersion"] == "1.6.0" == rw.MANIFEST_VERSION


def test_the_winget_manifests_carry_their_required_keys(tmp_path):
    _, files = winget(tmp_path)
    version, installer, locale = (yaml.safe_load(files[WINGET_FILES[k]]) for k in WINGET_FILES)
    assert version["DefaultLocale"] == "en-US" == locale["PackageLocale"]
    assert installer["Commands"] == ["modelsaar"]
    assert isinstance(installer["Installers"], list) and len(installer["Installers"]) == 1
    (entry,) = installer["Installers"]
    assert entry == {
        "Architecture": "x64",
        "InstallerType": "msi",
        "InstallerUrl": INSTALLER_URL,
        "InstallerSha256": INSTALLER_SHA.upper(),
    }, "x64 only, the given URL, the checksum in upper case"
    assert locale["Publisher"] == "Gopala Subramanium" and locale["PackageName"] == "ModelSaar"
    assert locale["License"] == "Apache-2.0"
    assert isinstance(locale["ShortDescription"], str) and 0 < len(locale["ShortDescription"]) <= 256
    assert all(isinstance(v, str) for v in locale.values())
    assert not any("Support" in k or "Email" in k for k in locale), "no support contact or email"
    assert not any("@" in v for v in locale.values()), "no email address"


@pytest.mark.parametrize(
    "installer_type, file_name",
    [("msi", "modelsaar-{v}-x64.msi"), ("msix", "modelsaar-{v}-x64.msix"),
     ("msix", "modelsaar-{v}-x64.msixbundle"), ("portable", "modelsaar-{v}-x64.exe")],
    ids=["msi", "msix", "msixbundle", "portable_exe"],
)  # fmt: skip
def test_each_installer_type_takes_its_own_file_extension(tmp_path, installer_type, file_name):
    url = "https://example.invalid/" + file_name.replace("{v}", VERSION)
    code, files = winget(tmp_path, installer_type=installer_type, installer_url=url)
    assert code == 0
    (entry,) = yaml.safe_load(files[WINGET_FILES["installer"]])["Installers"]
    assert entry["InstallerType"] == installer_type and entry["InstallerUrl"] == url


def test_the_winget_renderer_prints_the_files_it_wrote(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    args = [sys.executable, "-B", str(WINGET_SCRIPT), "--version", VERSION, "--installer-type", "msi",
            "--installer-url", INSTALLER_URL, "--installer-sha256", INSTALLER_SHA, "--out-dir", str(out)]  # fmt: skip
    r = subprocess.run(args, capture_output=True, text=True, check=False)
    assert r.returncode == 0 and r.stderr == "", r.stderr
    assert r.stdout.splitlines() == [str(out / name) for name in WINGET_FILES.values()]


@pytest.mark.parametrize(
    "options, message",
    [
        ({"installer_sha256": INSTALLER_SHA.upper()}, "--installer-sha256 must be 64 lowercase hexadecimal characters"),
        ({"installer_sha256": INSTALLER_SHA[:63]}, "--installer-sha256 must be 64 lowercase hexadecimal characters"),
        ({"installer_sha256": "g" * 64}, "--installer-sha256 must be 64 lowercase hexadecimal characters"),
        ({"version": "9.9.9"}, "does not match the package version"),
        ({"version": "1.2.0rc1"}, "is not a stable release version"),
        ({"installer_type": "exe"}, "--installer-type must be one of msi, msix, portable"),
        ({"installer_type": "zip"}, "--installer-type must be one of msi, msix, portable"),
        ({"installer_url": INSTALLER_URL.replace("https", "http")}, "--installer-url must be an https URL"),
        ({"installer_url": INSTALLER_URL + '"'}, "--installer-url must be an https URL"),
        ({"installer_url": INSTALLER_URL.replace(".msi", ".exe")}, "must name a .msi file for --installer-type msi"),
        ({"installer_type": "portable"}, "must name a .exe file for --installer-type portable"),
        ({"installer_type": "msix"}, "must name a .msix or .msixbundle file for --installer-type msix"),
        ({"installer_url": "https://example.invalid/modelsaar-{v}-py3-none-any.whl"}, "must name a .msi file"),
        ({"installer_url": "https://example.invalid/modelsaar-{v}.tar.gz"}, "must name a .msi file"),
        ({"installer_url": "https://example.invalid/modelsaar-{v}-x64.zip"}, "must name a .msi file"),
    ],
    ids=[
        "sha_uppercase", "sha_short", "sha_not_hex", "version_mismatch", "version_prerelease", "type_exe",
        "type_zip", "url_http", "url_quote", "msi_with_exe", "portable_with_msi", "msix_with_msi", "wheel",
        "sdist", "zip",
    ],
)  # fmt: skip
def test_malformed_winget_inputs_are_refused(tmp_path, capsys, options, message):
    options = {k: v.replace("{v}", VERSION) for k, v in options.items()}
    code, files = winget(tmp_path, **options)
    err = capsys.readouterr().err
    assert code == 1 and files == {}, "nothing is written"
    assert err.startswith("render_winget: ") and message in err, err


def test_a_winget_installer_url_with_user_info_is_refused_without_echoing_it(tmp_path, capsys):
    code, files = winget(
        tmp_path, installer_url=f"https://user:{SECRET}@example.invalid/modelsaar-{VERSION}-x64.msi"
    )
    err = capsys.readouterr().err
    assert code == 1 and files == {}
    assert err.startswith("render_winget: --installer-url must not contain '@'"), err
    assert "percent-encode a literal '@' as %40" in err and SECRET not in err


def test_existing_manifests_are_never_overwritten(tmp_path, capsys):
    code, first = winget(tmp_path)
    assert code == 0
    code, again = winget(tmp_path, installer_url=INSTALLER_URL.replace("x64", "other"))
    err = capsys.readouterr().err
    assert code == 1 and again == first, "a second render changes nothing"
    assert "refusing to overwrite" in err and all(name in err for name in WINGET_FILES.values()), err

    other = tmp_path / "other"
    out = other / "manifests"
    out.mkdir(parents=True)
    keep = out / WINGET_FILES["defaultLocale"]
    keep.write_text("keep\n", encoding="utf-8")
    code, files = winget(other)
    assert code == 1 and files == {keep.name: "keep\n"}, "one existing manifest stops the whole render"
    assert f"refusing to overwrite {keep}" in capsys.readouterr().err


def test_a_missing_output_directory_is_refused(tmp_path, capsys):
    absent = tmp_path / "absent"
    assert rw.main(["--version", VERSION, "--installer-type", "msi", "--installer-url", INSTALLER_URL,
                    "--installer-sha256", INSTALLER_SHA, "--out-dir", str(absent)]) == 1  # fmt: skip
    assert "is not an existing directory" in capsys.readouterr().err and not absent.exists()
    a_file = tmp_path / "file"
    a_file.write_text("x", encoding="utf-8")
    assert rw.main(["--version", VERSION, "--installer-type", "msi", "--installer-url", INSTALLER_URL,
                    "--installer-sha256", INSTALLER_SHA, "--out-dir", str(a_file)]) == 1  # fmt: skip
    assert "is not an existing directory" in capsys.readouterr().err


@pytest.mark.parametrize(
    "option", ["version", "installer_type", "installer_url", "installer_sha256", "out_dir"]
)
def test_every_winget_option_is_required(tmp_path, capsys, option):
    with pytest.raises(SystemExit) as e:
        winget(tmp_path, **{option: None})
    assert e.value.code == 2
    flag = "--" + option.replace("_", "-")
    assert f"the following arguments are required: {flag}" in capsys.readouterr().err


def test_winget_templates_that_drift_from_the_renderer_are_refused():
    templates = winget_templates()
    found = {p for text in templates.values() for p in rw.LEFTOVER.findall(text)}
    assert sorted(found) == sorted(rw.PLACEHOLDERS), "every placeholder is documented"
    assert all("@VERSION@" in text for text in templates.values())
    drop = {**templates, "installer": templates["installer"].replace("@INSTALLER_SHA256@", "")}
    with pytest.raises(rw.RenderError, match="the templates lack @INSTALLER_SHA256@"):
        winget_render(drop)
    extra = {**templates, "version": templates["version"] + "# @MONIKER@\n"}
    with pytest.raises(rw.RenderError, match="leftover placeholder"):
        winget_render(extra)
    old = {
        **templates,
        "version": templates["version"].replace("ManifestVersion: 1.6.0", "ManifestVersion: 1.5.0"),
    }
    with pytest.raises(rw.RenderError, match="does not declare ManifestVersion: 1.6.0"):
        winget_render(old)
    swapped = {
        **templates,
        "installer": templates["installer"].replace("ManifestType: installer", "ManifestType: x"),
    }
    with pytest.raises(rw.RenderError, match="does not declare ManifestType: installer"):
        winget_render(swapped)


def test_the_winget_readme_states_the_open_question():
    text = " ".join((WINGET_DIR / "README.md").read_text(encoding="utf-8").replace("**", "").split())
    assert "ModelSaar does not produce an MSI, an MSIX or a portable EXE today." in text
    assert text.startswith("# winget manifest templates (unpublished)")
    assert "nothing here has been submitted there" in text
    assert "winget validate --manifest <dir> # NOT RUN" in text
    assert "Submitting to `winget-pkgs`" in text and "NOT RUN, and out of scope" in text
    assert "Windows on ARM: NOT RUN" in text
    assert "schema version 1.6.0" in text


def test_the_winget_renderer_shares_the_homebrew_helpers():
    for name in ("LEFTOVER", "SHA256", "STABLE_VERSION", "SAFE_URL"):
        ours, theirs = getattr(rw, name), getattr(rh, name)
        assert (ours.pattern, ours.flags) == (theirs.pattern, theirs.flags), name
    assert rw.USER_INFO_REFUSAL == rh.USER_INFO_REFUSAL
    assert rw.project_version() == rh.project_version() == VERSION
    samples = [
        "https://example.invalid/a%40b/x.msi", f"https://u:{SECRET}@example.invalid/x.msi",
        "http://example.invalid/x.msi", "https://example.invalid/#{x}.msi", "https://example.invalid/a b.msi",
    ]  # fmt: skip
    assert [bool(rw.SAFE_URL.fullmatch(u)) for u in samples] == [
        bool(rh.SAFE_URL.fullmatch(u)) for u in samples
    ]
    assert [bool(rw.SAFE_URL.fullmatch(u)) for u in samples] == [True, False, False, False, False]


def test_the_winget_project_version_reads_the_project_table(tmp_path):
    other = tmp_path / "pyproject.toml"
    other.write_text('[tool.x]\nversion = "0.0.1"\n\n[project]\nversion = "3.4.5"\n', encoding="utf-8")
    assert rw.project_version(other) == rh.project_version(other) == "3.4.5"
    other.write_text('[tool.x]\nversion = "0.0.1"\n', encoding="utf-8")
    with pytest.raises(rw.RenderError, match="declares no \\[project\\] version"):
        rw.project_version(other)


def test_the_winget_renderer_uses_only_the_standard_library_and_no_network():
    tree = ast.parse(WINGET_SCRIPT.read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}, imported
    assert not imported & {"urllib", "http", "socket", "ssl", "ftplib", "subprocess", "tomllib", "yaml"}, (
        imported
    )
