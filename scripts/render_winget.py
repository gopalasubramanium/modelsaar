"""Render the unpublished winget manifest templates (packaging/winget/*.yaml.template).

    python scripts/render_winget.py --version X.Y.Z --installer-type msi \\
        --installer-url https://.../modelsaar-X.Y.Z-x64.msi --installer-sha256 HEX --out-dir DIR

All five options are required. --version must equal the ``[project]`` version in pyproject.toml (read
without tomllib, so Python 3.10 works). The three manifests (version, installer, defaultLocale; schema
1.6.0) are written to DIR, which must exist and hold none of them. ModelSaar produces no Windows installer
today, so the installer URL and checksum name an artifact that does not exist yet
(packaging/winget/README.md). Standard library only; nothing is fetched, validated by winget, published or
installed.

The version, URL and checksum helpers are copies of those in scripts/render_homebrew.py, which stays
unchanged; tests/test_packaging_templates.py checks that the two agree.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = ROOT / "packaging" / "winget"
PYPROJECT = ROOT / "pyproject.toml"

PACKAGE_IDENTIFIER = "GopalaSubramanium.ModelSaar"
MANIFEST_VERSION = "1.6.0"
# ManifestType -> (template file, rendered file name)
MANIFESTS = {
    "version": ("modelsaar.yaml.template", f"{PACKAGE_IDENTIFIER}.yaml"),
    "installer": ("modelsaar.installer.yaml.template", f"{PACKAGE_IDENTIFIER}.installer.yaml"),
    "defaultLocale": ("modelsaar.locale.en-US.yaml.template", f"{PACKAGE_IDENTIFIER}.locale.en-US.yaml"),
}
PLACEHOLDERS = ("@VERSION@", "@INSTALLER_TYPE@", "@INSTALLER_URL@", "@INSTALLER_SHA256@")
# Which file extensions each accepted installer type may name. Only x64 is described (Windows on ARM: NOT RUN).
INSTALLER_EXTENSIONS = {
    "msi": (".msi",),
    "msix": (".msix", ".msixbundle"),
    "portable": (".exe",),
}

# Copies of scripts/render_homebrew.py (kept identical; a test compares them).
LEFTOVER = re.compile(r"@[A-Z][A-Z0-9_]*@")
SHA256 = re.compile(r"[0-9a-f]{64}")
STABLE_VERSION = re.compile(r"\d+\.\d+\.\d+", re.ASCII)
SAFE_URL = re.compile(r"https://[A-Za-z0-9._~:/?\[\]!$&'()*+,;=%-]+", re.ASCII)
USER_INFO_REFUSAL = (
    "must not contain '@': a user name or password in the URL would be written into the formula "
    "(use a URL without credentials; percent-encode a literal '@' as %40)"
)


class RenderError(ValueError):
    """An input or a template is not acceptable; nothing is written."""


def project_version(pyproject: Path = PYPROJECT) -> str:
    """The ``version`` of the ``[project]`` table, read with a regular expression (no tomllib on 3.10)."""
    text = pyproject.read_text(encoding="utf-8")
    section = re.search(r"^\[project\]\s*$(.*?)(?=^\[|\Z)", text, re.M | re.S)
    declared = re.search(r'^version\s*=\s*"([^"]+)"\s*$', section.group(1), re.M) if section else None
    if not declared:
        raise RenderError(f"{pyproject} declares no [project] version")
    return declared.group(1)


def check_installer(installer_type: str, url: str, sha256: str) -> None:
    if installer_type not in INSTALLER_EXTENSIONS:
        raise RenderError(f"--installer-type must be one of {', '.join(INSTALLER_EXTENSIONS)}")
    if "@" in url:
        raise RenderError(f"--installer-url {USER_INFO_REFUSAL.replace('formula', 'manifest')}")
    if not SAFE_URL.fullmatch(url):
        raise RenderError("--installer-url must be an https URL without quotes, backslashes, '#' or spaces")
    extensions = INSTALLER_EXTENSIONS[installer_type]
    if not url.endswith(extensions):
        raise RenderError(
            f"--installer-url must name a {' or '.join(extensions)} file for --installer-type {installer_type}"
        )
    if not SHA256.fullmatch(sha256):
        raise RenderError("--installer-sha256 must be 64 lowercase hexadecimal characters")


def render(
    templates: dict[str, str],
    *,
    version: str,
    package_version: str,
    installer_type: str,
    installer_url: str,
    installer_sha256: str,
) -> dict[str, str]:
    """The rendered manifests by ManifestType, or RenderError naming the first input that is not acceptable."""
    if not STABLE_VERSION.fullmatch(version):
        raise RenderError(f"version {version!r} is not a stable release version MAJOR.MINOR.PATCH")
    if version != package_version:
        raise RenderError(
            f"version {version} does not match the package version {package_version} (pyproject.toml)"
        )
    check_installer(installer_type, installer_url, installer_sha256)
    if set(templates) != set(MANIFESTS):
        raise RenderError(f"expected the templates {', '.join(MANIFESTS)}")
    used = {p for text in templates.values() for p in PLACEHOLDERS if p in text}
    missing = [p for p in PLACEHOLDERS if p not in used]
    if missing:
        raise RenderError(f"the templates lack {', '.join(missing)}")
    values = {
        "@VERSION@": version,
        "@INSTALLER_TYPE@": installer_type,
        "@INSTALLER_URL@": installer_url,
        "@INSTALLER_SHA256@": installer_sha256.upper(),  # winget-pkgs writes checksums in upper case
    }
    rendered = {}
    for kind, template in templates.items():
        text = template
        for placeholder, value in values.items():
            text = text.replace(placeholder, value)
        left = sorted(set(LEFTOVER.findall(text)))
        if left:
            raise RenderError(f"leftover placeholder(s) in the {kind} manifest: {', '.join(left)}")
        for line in (
            f"PackageIdentifier: {PACKAGE_IDENTIFIER}",
            f'PackageVersion: "{version}"',
            f"ManifestType: {kind}",
            f"ManifestVersion: {MANIFEST_VERSION}",
        ):
            if not re.search(rf"^{re.escape(line)}$", text, re.M):
                raise RenderError(f"the {kind} template does not declare {line}")
        rendered[kind] = text
    return rendered


def write_manifests(rendered: dict[str, str], out_dir: Path) -> list[Path]:
    """Write every manifest into out_dir, which must exist and hold none of them; nothing is overwritten."""
    if not out_dir.is_dir():
        raise RenderError(f"--out-dir {out_dir} is not an existing directory")
    targets = {kind: out_dir / MANIFESTS[kind][1] for kind in rendered}
    existing = sorted(str(path) for path in targets.values() if path.exists() or path.is_symlink())
    if existing:
        raise RenderError(f"refusing to overwrite {', '.join(existing)}")
    written = []
    for kind, path in targets.items():
        with path.open("x", encoding="utf-8") as f:
            f.write(rendered[kind])
        written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Render the unpublished winget manifest templates (no network).")
    p.add_argument(
        "--version",
        required=True,
        help="the release version; must equal the [project] version in pyproject.toml",
    )
    p.add_argument("--installer-type", required=True, help=f"one of {', '.join(INSTALLER_EXTENSIONS)}")
    p.add_argument("--installer-url", required=True, help="https URL of the x64 installer")
    p.add_argument("--installer-sha256", required=True, help="SHA-256 of the installer (64 lowercase hex)")
    p.add_argument("--out-dir", required=True, type=Path, help="an existing directory without the manifests")
    p.add_argument("--template-dir", type=Path, default=TEMPLATE_DIR, help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    try:
        templates = {
            kind: (args.template_dir / name).read_text(encoding="utf-8")
            for kind, (name, _) in MANIFESTS.items()
        }
        rendered = render(
            templates,
            version=args.version,
            package_version=project_version(),
            installer_type=args.installer_type,
            installer_url=args.installer_url,
            installer_sha256=args.installer_sha256,
        )
        written = write_manifests(rendered, args.out_dir)
    except (RenderError, OSError) as e:
        print(f"render_winget: {e}", file=sys.stderr)
        return 1
    for path in written:
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
