# winget manifest templates (unpublished)

The three templates here are a maintainer's starting point for a winget package. They are **unpublished**:

* ModelSaar is not in `winget-pkgs`, and nothing here has been submitted there.
* No `winget` command has been run against these templates or manifests rendered from them.
* winget is not a supported way to install ModelSaar. The supported methods are in `docs/installation.md`.

## Open question: there is no installer to point at

winget installs an installer artifact. **ModelSaar does not produce an MSI, an MSIX or a portable EXE
today.** Its release builds a Python sdist and wheel and Linux container images; on Windows it is installed
with `pip` into a virtual environment (`docs/installation.md`). Until a release builds and checksums a
Windows installer, a rendered manifest names an artifact that does not exist, and it cannot be validated,
installed or submitted. Which installer to build (MSI, MSIX or a portable EXE), how to sign it and which job
builds it are open decisions, outside this scaffolding.

## The manifests

Multi-file manifests, schema version **1.6.0** (`ManifestVersion: 1.6.0` in all three):

| Template | Rendered as | `ManifestType` |
|---|---|---|
| `modelsaar.yaml.template` | `GopalaSubramanium.ModelSaar.yaml` | `version` |
| `modelsaar.installer.yaml.template` | `GopalaSubramanium.ModelSaar.installer.yaml` | `installer` |
| `modelsaar.locale.en-US.yaml.template` | `GopalaSubramanium.ModelSaar.locale.en-US.yaml` | `defaultLocale` |

Fixed in the templates:

* `PackageIdentifier: GopalaSubramanium.ModelSaar`; `Publisher: Gopala Subramanium`; no support contact or
  email.
* `DefaultLocale` and `PackageLocale`: `en-US`.
* One installer, `Architecture: x64`, with the command `modelsaar`. Windows on ARM: **NOT RUN**; no manifest
  entry describes it.
* `License: Apache-2.0`, the package URL and a short description.

Placeholders:

| Placeholder | Filled with |
|---|---|
| `@VERSION@` | `--version`, which must equal the `[project]` version in `pyproject.toml` |
| `@INSTALLER_TYPE@` | `--installer-type`: `msi`, `msix` or `portable` |
| `@INSTALLER_URL@` | `--installer-url`: an https URL ending in `.msi` (msi), `.msix` or `.msixbundle` (msix), or `.exe` (portable) |
| `@INSTALLER_SHA256@` | `--installer-sha256`: 64 lowercase hex characters, written in upper case |

## Rendering

The renderer, `scripts/render_winget.py`, uses the Python standard library only and never uses the network.

```bash
python scripts/render_winget.py --version <version> --installer-type msi \
  --installer-url https://<host>/modelsaar-<version>-x64.msi --installer-sha256 <64 hex> --out-dir <dir>
```

All five options are required. `<dir>` must already exist and must not contain any of the three manifests:
the renderer never overwrites a file.

The renderer refuses, with a message naming the input, when:

* `--version` differs from `pyproject.toml`, or the version is not `MAJOR.MINOR.PATCH`;
* `--installer-type` is not `msi`, `msix` or `portable`;
* the installer URL is not https, contains `@` (user-info such as `user:password@`), or does not end in an
  extension of its installer type (so a wheel, sdist or zip is refused);
* the checksum is not 64 lowercase hex characters;
* the output directory does not exist, or already holds one of the manifests;
* any placeholder is left in the output, or a template lacks its identifier, version, type or schema version.

`tests/test_packaging_templates.py` renders the templates with fixture values (an installer URL on the
reserved `example.invalid` domain), parses each manifest as YAML and checks all of this.

## Checking rendered manifests (maintainer steps, NOT RUN)

None of these has been run. They need Windows, winget and a real installer:

```powershell
winget validate --manifest <dir>             # NOT RUN (macOS host, no installer artifact)
winget install --manifest <dir>              # NOT RUN
```

Submitting to `winget-pkgs` (a pull request, for example with `wingetcreate`): **NOT RUN**, and out of scope.
