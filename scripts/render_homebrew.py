"""Render the unpublished Homebrew formula template (packaging/homebrew/modelsaar.rb.template).

    python scripts/render_homebrew.py --version X.Y.Z --sdist-sha256 HEX --resources resources.json \
        [--out modelsaar.rb]

--version and --sdist-sha256 are both required. --version must equal the ``[project]`` version in
pyproject.toml (read without tomllib, so Python 3.10 works).
The sdist URL is the versioned PyPI source URL unless --sdist-url names another https URL for the same
file. Every input is checked, and a template placeholder left in the output refuses the render. Standard
library only; nothing is fetched, published or installed (packaging/homebrew/README.md).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "packaging" / "homebrew" / "modelsaar.rb.template"
PYPROJECT = ROOT / "pyproject.toml"

PLACEHOLDERS = ("@VERSION@", "@SDIST_URL@", "@SDIST_SHA256@", "@PYTHON_FORMULA@", "@RESOURCES@")
LEFTOVER = re.compile(r"@[A-Z][A-Z0-9_]*@")
SHA256 = re.compile(r"[0-9a-f]{64}")
STABLE_VERSION = re.compile(r"\d+\.\d+\.\d+", re.ASCII)
# An https URL that is safe inside a Ruby double-quoted string: no quote, backslash, `#` (interpolation)
# or whitespace. No `@` either, so no user-info (user:password@host) can put credentials in the formula;
# percent-encoded characters such as %40 stay allowed.
SAFE_URL = re.compile(r"https://[A-Za-z0-9._~:/?\[\]!$&'()*+,;=%-]+", re.ASCII)
USER_INFO_REFUSAL = (
    "must not contain '@': a user name or password in the URL would be written into the formula "
    "(use a URL without credentials; percent-encode a literal '@' as %40)"
)
RESOURCE_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?", re.ASCII)
RESOURCE_KEYS = {"name", "url", "sha256"}
# pyproject.toml declares Python 3.10 to 3.13; site/static/install.sh uses 3.12.
PYTHON_FORMULAE = ("python@3.10", "python@3.11", "python@3.12", "python@3.13")
DEFAULT_PYTHON = "python@3.12"
PYPI_SOURCE_URL = "https://files.pythonhosted.org/packages/source/m/modelsaar/modelsaar-{version}.tar.gz"


class RenderError(ValueError):
    """An input or the template is not acceptable; nothing is written."""


def project_version(pyproject: Path = PYPROJECT) -> str:
    """The ``version`` of the ``[project]`` table, read with a regular expression (no tomllib on 3.10)."""
    text = pyproject.read_text(encoding="utf-8")
    section = re.search(r"^\[project\]\s*$(.*?)(?=^\[|\Z)", text, re.M | re.S)
    declared = re.search(r'^version\s*=\s*"([^"]+)"\s*$', section.group(1), re.M) if section else None
    if not declared:
        raise RenderError(f"{pyproject} declares no [project] version")
    return declared.group(1)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalised(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def check_resources(entries: Any) -> list[dict[str, str]]:
    """The resource entries, checked and sorted by normalised name. Each is exactly
    ``{"name", "url", "sha256"}``: a distribution name, an https URL and a lowercase 64-hex SHA-256."""
    if not isinstance(entries, list) or not entries:
        raise RenderError("resources must be a non-empty JSON list of {name, url, sha256} objects")
    seen: dict[str, str] = {}
    out = []
    for i, entry in enumerate(entries):
        where = f"resources[{i}]"
        if (
            not isinstance(entry, dict)
            or set(entry) != RESOURCE_KEYS
            or not all(isinstance(v, str) for v in entry.values())
        ):
            raise RenderError(
                f"{where} must be an object with exactly the string fields name, url and sha256"
            )
        name, url, sha = entry["name"], entry["url"], entry["sha256"]
        if not RESOURCE_NAME.fullmatch(name):
            raise RenderError(f"{where}.name {name!r} is not a distribution name")
        key = _normalised(name)
        if key == "modelsaar":
            raise RenderError(f"{where}: modelsaar is the formula itself, not a resource")
        if key in seen:
            raise RenderError(f"{where}: resource {name!r} is listed twice (also as {seen[key]!r})")
        seen[key] = name
        if "@" in url:
            raise RenderError(f"{where}.url {USER_INFO_REFUSAL}")
        if not SAFE_URL.fullmatch(url):
            raise RenderError(f"{where}.url must be an https URL without quotes, backslashes, '#' or spaces")
        if not SHA256.fullmatch(sha):
            raise RenderError(f"{where}.sha256 must be 64 lowercase hexadecimal characters")
        out.append({"name": name, "url": url, "sha256": sha})
    return sorted(out, key=lambda r: _normalised(r["name"]))


def resource_block(resources: list[dict[str, str]]) -> str:
    return "\n\n".join(
        f'  resource "{r["name"]}" do\n    url "{r["url"]}"\n    sha256 "{r["sha256"]}"\n  end'
        for r in resources
    )


def render(
    template: str,
    *,
    version: str,
    package_version: str,
    sdist_sha256: str,
    resources: Any,
    sdist_url: str | None = None,
    python: str = DEFAULT_PYTHON,
) -> str:
    """The formula text, or RenderError naming the first input that is not acceptable."""
    if not STABLE_VERSION.fullmatch(version):
        raise RenderError(f"version {version!r} is not a stable release version MAJOR.MINOR.PATCH")
    if version != package_version:
        raise RenderError(
            f"version {version} does not match the package version {package_version} (pyproject.toml)"
        )
    if not SHA256.fullmatch(sdist_sha256):
        raise RenderError("--sdist-sha256 must be 64 lowercase hexadecimal characters")
    url = sdist_url if sdist_url is not None else PYPI_SOURCE_URL.format(version=version)
    if "@" in url:
        raise RenderError(f"--sdist-url {USER_INFO_REFUSAL}")
    if not SAFE_URL.fullmatch(url):
        raise RenderError("--sdist-url must be an https URL without quotes, backslashes, '#' or spaces")
    if not url.endswith(f"/modelsaar-{version}.tar.gz"):
        raise RenderError(
            f"--sdist-url must name the file modelsaar-{version}.tar.gz (Homebrew takes the version from it)"
        )
    if python not in PYTHON_FORMULAE:
        raise RenderError(
            f"--python must be one of {', '.join(PYTHON_FORMULAE)} (the versions pyproject.toml declares)"
        )
    checked = check_resources(resources)
    missing = [p for p in PLACEHOLDERS if p not in template]
    if missing:
        raise RenderError(f"the template lacks {', '.join(missing)}")
    text = template
    for placeholder, value in (
        ("@VERSION@", version),
        ("@SDIST_URL@", url),
        ("@SDIST_SHA256@", sdist_sha256),
        ("@PYTHON_FORMULA@", python),
        ("@RESOURCES@", resource_block(checked)),
    ):
        text = text.replace(placeholder, value)
    left = sorted(set(LEFTOVER.findall(text)))
    if left:
        raise RenderError(f"leftover placeholder(s) after rendering: {', '.join(left)}")
    return text


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Render the unpublished Homebrew formula template (no network).")
    p.add_argument(
        "--sdist-sha256", required=True, help="SHA-256 of modelsaar-<version>.tar.gz (64 lowercase hex)"
    )
    p.add_argument(
        "--resources", required=True, type=Path, help="JSON list of {name, url, sha256} resource entries"
    )
    p.add_argument(
        "--version",
        required=True,
        help="the release version; must equal the [project] version in pyproject.toml",
    )
    p.add_argument("--sdist", type=Path, help="a local sdist file: its SHA-256 must equal --sdist-sha256")
    p.add_argument("--sdist-url", help="default: the versioned PyPI source URL")
    p.add_argument(
        "--python", default=DEFAULT_PYTHON, help=f"Homebrew Python formula (default {DEFAULT_PYTHON})"
    )
    p.add_argument("--template", type=Path, default=TEMPLATE, help=argparse.SUPPRESS)
    p.add_argument("--out", type=Path, help="write the formula here instead of standard output")
    args = p.parse_args(argv)
    try:
        package_version = project_version()
        if args.sdist is not None:
            got = sha256_of(args.sdist)
            if got != args.sdist_sha256:
                raise RenderError(f"{args.sdist} has SHA-256 {got}, not the --sdist-sha256 given")
        try:
            resources = json.loads(args.resources.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise RenderError(f"cannot read --resources {args.resources}: {e}") from None
        text = render(
            args.template.read_text(encoding="utf-8"),
            version=args.version,
            package_version=package_version,
            sdist_sha256=args.sdist_sha256,
            resources=resources,
            sdist_url=args.sdist_url,
            python=args.python,
        )
    except (RenderError, OSError) as e:
        print(f"render_homebrew: {e}", file=sys.stderr)
        return 1
    if args.out is not None:
        args.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
