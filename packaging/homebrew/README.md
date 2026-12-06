# Homebrew formula template (unpublished)

`modelsaar.rb.template` is a maintainer's starting point for a Homebrew formula. It is **unpublished**:

* ModelSaar is not in Homebrew core or in any tap.
* No `brew` command has been run against this template or a formula rendered from it.
* It is not a supported way to install ModelSaar. The supported methods are in `docs/installation.md`.

## What the template is

A Python virtualenv formula in Homebrew's usual pattern:

* `include Language::Python::Virtualenv`;
* one `resource` block per dependency;
* `virtualenv_install_with_resources`;
* a `test do` block that checks `modelsaar --version` prints `modelsaar <version>`.

Its placeholders:

| Placeholder | Filled with |
|---|---|
| `@VERSION@` | `--version` (required), which must equal the `[project]` version in `pyproject.toml`. It appears only in comments: Homebrew takes the formula version from the sdist file name, so the template has no separate `version` line |
| `@SDIST_URL@` | the versioned PyPI source URL, `https://files.pythonhosted.org/packages/source/m/modelsaar/modelsaar-<version>.tar.gz`, unless `--sdist-url` names another https URL for the same file |
| `@SDIST_SHA256@` | `--sdist-sha256` (64 lowercase hex characters) |
| `@PYTHON_FORMULA@` | `--python`, default `python@3.12` (the version `site/static/install.sh` uses); `python@3.10` to `python@3.13` are accepted |
| `@RESOURCES@` | one `resource` block per entry of the `--resources` file, sorted by name |

## Rendering

The renderer, `scripts/render_homebrew.py`, uses the Python standard library only and never uses the
network.

1. Build the release sdist, or take the file PyPI serves for the release. Note its SHA-256:

   ```bash
   python -m build --sdist
   shasum -a 256 dist/modelsaar-<version>.tar.gz
   ```

2. Write the resources file: a JSON list with one object per runtime dependency, transitive ones
   included. Each object has exactly `name`, `url` (https) and `sha256` (64 lowercase hex characters):

   ```json
   [
     {"name": "pyyaml", "url": "https://files.pythonhosted.org/packages/source/p/pyyaml/pyyaml-<v>.tar.gz", "sha256": "<64 hex>"}
   ]
   ```

   The list must cover what `pip install modelsaar==<version>` installs from the five core dependencies
   in `pyproject.toml`. Regenerate it for every release. On a machine with Homebrew,
   `brew update-python-resources` can produce the resource blocks: **NOT RUN** here.

3. Render:

   ```bash
   python scripts/render_homebrew.py --version <version> --sdist-sha256 <64 hex> \
     --resources resources.json --sdist dist/modelsaar-<version>.tar.gz --out modelsaar.rb
   ```

   `--version`, `--sdist-sha256` and `--resources` are required. `--sdist` is optional: when given, the file's SHA-256 must equal `--sdist-sha256`. Without `--out` the
   formula goes to standard output.

The renderer refuses, with a message naming the input, when:

* the checksum is not 64 lowercase hex characters;
* `--version` differs from `pyproject.toml`, or the version is not `MAJOR.MINOR.PATCH`;
* the sdist URL is not https, contains `@` (user-info such as `user:password@`), or does not name
  `modelsaar-<version>.tar.gz`;
* `--python` is outside 3.10–3.13;
* a resource entry is malformed (its URL included: https, no `@`), duplicated, or is `modelsaar` itself;
* any placeholder is left in the output.

`tests/test_packaging_templates.py` renders the template with fixture values and checks all of this.

## Checking a rendered formula (maintainer steps, NOT RUN)

None of these has been run for this template. They need Homebrew and a tap, and they fetch the sdist and the
resources:

```bash
brew audit --new --formula ./modelsaar.rb               # NOT RUN
brew install --build-from-source ./modelsaar.rb         # NOT RUN
brew test modelsaar                                     # NOT RUN
```

The template's build dependencies have not been checked against current Homebrew conventions: `rust` for
pydantic-core, `libyaml` for PyYAML, and the Python formula. Expect `brew audit` to ask for changes before a
formula is submitted anywhere.
