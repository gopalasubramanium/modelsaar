# Release process

Version 0.2.0 was released and deployed to the production GX10 on 2026-12-05. The [release notes](https://github.com/gopalasubramanium/modelsaar/releases/tag/v0.2.0), [install guide](installation.md) and [acceptance matrix](roadmap-matrix.md) record the published artifacts and live checks. The October readiness table below is historical.

1. `python -m pytest` green locally; CI (`ci.yml`) green on `main` (lint, tests on 3.10/3.12/3.13,
   pip-audit of runtime dependencies, gitleaks secret scan, local Docker image build + smoke).
2. Update `CHANGELOG.md`; bump `version` in `pyproject.toml` and `src/modelsaar/__init__.py`
   (the release workflow refuses a tag that does not match the package version).
3. Re-run `modelsaar eval --mode simulated` and, where hardware exists, `--mode live`; attach the JSON
   reports and update `docs/verification-report.md` (NOT RUN items stay labelled).
4. Re-check client documentation dates in `docs/clients/*.md`.
5. One-time setup for publishing (owner action):
   * PyPI: create the project name by configuring a **Trusted Publisher** on pypi.org for
     `gopalasubramanium/modelsaar`, workflow `release.yml`, environment `pypi`; create the `pypi`
     environment in the GitHub repository settings (optionally with required reviewers). Do a dry run
     against TestPyPI first if desired (same workflow with the TestPyPI repository URL).
   * GHCR: only when the repository variable `PUBLISH_CONTAINER_IMAGE` is `true` (unset since 1.3.0) does
     `release.yml` push `ghcr.io/gopalasubramanium/modelsaar:<tag>`, with the workflow's `GITHUB_TOKEN` (`packages: write`). Make the package public in the GitHub
     package settings after the first push.
6. `git tag vX.Y.Z && git push origin vX.Y.Z` → `release.yml` builds, tests, publishes to PyPI and drafts the
   GitHub release. Since 1.3.0 the container jobs (`image`, `image-manifest`) run only when the repository
   variable `PUBLISH_CONTAINER_IMAGE` is `true`; it is unset, so 1.3.0 published no image and `v1.2.0` is the
   latest one on GHCR.
7. Update `docs/installation.md` to mention `pip install modelsaar` and the image once they exist.

Publishing to PyPI/GHCR and creating the public repository are owner decisions; the repository was
made public on 2026-10-11 with the owner's authorization.

## Packaging templates (maintainer steps, unpublished)

Homebrew and winget are not supported ways to install ModelSaar. For a stable release, a maintainer can render
the unpublished templates; nothing in the release workflow does it. <!-- claim: T05 --> <!-- claim: T07 -->

* Homebrew: `scripts/render_homebrew.py --version X.Y.Z --sdist-sha256 <hex> --resources resources.json`
  renders `packaging/homebrew/modelsaar.rb.template` (`packaging/homebrew/README.md`). The renderer is tested
  with fixture values. <!-- claim: T05 -->
* `brew audit`, `brew install --build-from-source` and `brew test` against a rendered formula, and any tap:
  NOT RUN. <!-- claim: T06 -->
* winget: `scripts/render_winget.py` renders the three manifests in `packaging/winget/` (schema 1.6.0;
  `packaging/winget/README.md`). The renderer is tested with fixture values. <!-- claim: T07 -->
* `winget validate`, `winget install` and a `winget-pkgs` submission: NOT RUN. They need a Windows installer
  (MSI, MSIX or portable EXE), which ModelSaar does not produce. <!-- claim: T08 -->

## GitHub-only pre-releases (`vX.Y.Z-rc.N`)

A release candidate is a **GitHub prerelease** and nothing else: a tag of the form `vX.Y.Z-rc.N` on a
commit of `main` whose CI is green, plus a GitHub release marked *pre-release* whose notes say what is
being tested and what the evidence does and does not show. It is for testers who install from GitHub.

* **It does not publish anything.** `release.yml` runs only for tags that match `v[0-9]+.[0-9]+.[0-9]+`
  exactly, and every job in it is additionally guarded with `!contains(github.ref_name, '-')`; a tag
  with a `-rc.N` (or any other `-`) suffix therefore never builds, never reaches PyPI and never pushes
  an image. The package version in `pyproject.toml` / `src/modelsaar/__init__.py` is **not** bumped for
  a candidate (`modelsaar --version` keeps printing the base version, `0.1.0` for `v0.1.0-rc.1`); the
  tag is the only marker. Steps 2–7 above are for the stable tag that may follow.
* **The installer pin does not move for a candidate.** `site/static/install.sh` keeps pinning the commit of
  the latest stable tag (`v0.2.0` since 2026-12-05; before that, a reviewed commit of `main`); a release
  candidate is tried from a source install at the tag, in its own directory and with
  its own `MODELSAAR_HOME`, side by side with a stable installation (README, "Release candidate").
* **How it is created** (owner or owner-authorised): on the exact `main` commit, after its push CI is
  green — `git tag -a vX.Y.Z-rc.N <commit>`, push that one tag (never force), confirm that no
  `release` workflow run was triggered, `gh release create vX.Y.Z-rc.N --verify-tag --prerelease
  --notes-file …`. Tags are never moved or deleted; a superseded candidate is followed by `-rc.N+1`.
* **Candidates so far:** `v0.1.0-rc.1` (2026-10-28) — decision-model support (`POST /v1/decisions`,
  classifier `mode: decision`), opt-in and experimental; evidence: fixture tests in CI and one bounded
  live smoke test of three requests (`docs/live-runs/2026-10-28-decision-preview-smoke/`); no quality
  or routing-benefit claim. `v0.1.0-rc.2` (2026-10-29) — rc.1 plus the `continuation` capability probe
  (`modelsaar probe <id> --which continuation`; protocol acceptance, not semantic continuity) and the
  corrected `422` remedy; fixture-tested (294 tests); the probe was run live exactly once from this tag on
  2026-10-29 against `ollama/qwen3.8:latest` (Ollama 0.40.5) and reported `supported` — protocol acceptance of
  `reasoning_content` in the history, not semantic continuity (`docs/live-runs/2026-10-29-rc2-continuation-probe/`).
  rc.1 remains available unchanged.

## Stable release `v0.2.0` (procedure of 2026-12-05)

One writer per resource; each step names what it changes and how it is verified. Nothing is forced, no tag is
ever moved, and a failed publication is followed by a new patch version, not by re-tagging.

| # | step | resource | gate / verification |
|---|---|---|---|
| 1 | Merge the reviewed feature PR pinned to its head (`PUT …/merge` with `sha`) | `main` | all checks green on the exact head; tree of the merge commit identical to the reviewed head |
| 2 | Release-preparation PR: stable-stamped changelog and notes (`docs/releases/v0.2.0.md`), release workflow fixes, CI job `package` | `main` | CI green incl. `package` (fresh wheel + sdist installs) and `container` on amd64 and arm64 |
| 3 | **Stable tag candidate = the `main` commit after step 2.** Announce its SHA; confirm PyPI Trusted Publisher (`gopalasubramanium/modelsaar`, workflow `release.yml`, environment `pypi`) and the isolated on-host validation below | — | owner/operator confirmation; nothing is pushed in this step |
| 4 | `git tag -a v0.2.0 <candidate>`; push that one tag | tag `v0.2.0` | `release.yml` runs: `build` (version check, tests, artifacts, fresh installs) → `pypi`, `image` (amd64, arm64) → `image-manifest` |
| 5 | GitHub release for `v0.2.0` from `docs/releases/v0.2.0.md`, with the built `dist/` attached and the publication results stated as they actually are. For later stable tags, the `github-release` job in `release.yml` creates this release automatically after `build`, as a **draft**: the built `dist/` files plus `SHA256SUMS` (`sha256sum -c SHA256SUMS` checks them from a directory holding `dist/`), titled `ModelSaar X.Y.Z`, with the notes from `docs/releases/<tag>.md`. A person reviews the draft and publishes it; relative links in the notes do not resolve in a release body and need fixing during that review. A release that already exists for the tag, made by hand for instance, makes the job fail, and nothing is overwritten. The job has not been run (NOT RUN). <!-- claim: T09 --> <!-- claim: T10 --> | GitHub release | `pip download modelsaar==0.2.0` hash equals the workflow's `sha256sum`; `docker buildx imagetools inspect` lists both architectures |
| 6 | Site/installer PR: `site/facts.py` `INSTALL_SHA` = the tagged commit, stable wording; then `gh-pages` built by `site/publish_pages.py` from that merge commit and pushed fast-forward | `main`, then `gh-pages` | CI `installer` job installs the new pin on a real systemd user unit (x86_64, arm64) and upgrades from the previous pin; uncached fetch of `BUILD-INFO` and `install.sh` after publication |
| 7 | Production rollout (GX10) with the published installer; previous environment retained for rollback | the owner's service | below |

If PyPI's Trusted Publisher is not configured when the tag is pushed, the `pypi` job fails and the image jobs
still run (they depend on `build` only); re-running the failed job after configuring the publisher publishes the
same artifacts. The tag, the GitHub release and the image never depend on PyPI.

### Isolated validation on the target host before cutover

Never against the production home or port. A second installation next to production:

```bash
git clone https://github.com/gopalasubramanium/modelsaar.git ~/modelsaar-0.2-candidate && cd ~/modelsaar-0.2-candidate
git checkout --detach <candidate-sha> && python3 -m venv .venv && . .venv/bin/activate && pip install .
export MODELSAAR_HOME=~/.modelsaar-0.2-candidate
modelsaar init --endpoint http://127.0.0.1:11434 --type ollama --port 8487      # binds 127.0.0.1
modelsaar doctor && (setsid nohup modelsaar serve > "$MODELSAAR_HOME/serve.log" 2>&1 &)
modelsaar test                                           # one routed chat on a real model
modelsaar probe <deployment> --which continuation        # bounded: one inference
```

then one request per client-facing protocol against `http://127.0.0.1:8487` (Chat Completions, a follow-up turn
that replays `reasoning_content`, `/v1/responses`, `/v1/messages` — `scripts/live_candidate_check.py` does this
with bounded `max_tokens`), `modelsaar decisions --limit 10`, and confirmation that the production service, its
home and its port are unchanged. Stop the candidate with the recorded pid; remove its two directories.

### Cutover and rollback (existing installer)

The one-line installer upgrades an installation in place: it builds a new environment under
`~/.local/share/modelsaar/envs/<sha>`, switches `envs/current` atomically, restarts a matching active user
service, verifies the running revision and **rolls back by itself** if the replacement does not start; the
previous environment is retained. Manual rollback is the same command with the previous revision:
`MODELSAAR_REF=<previous-sha> sh install.sh`. Configuration, keys and state under `~/.modelsaar` are not
touched by either direction; `CONFIG_VERSION` is 1 in both 0.1 and 0.2, and the state database is only added
to (new tables are created on first use of an opt-in feature), so a rollback finds the files it wrote.

## Readiness for the first versioned alpha release (checked 2026-10-14; historical)

A list against the steps above as it stood on 2026-10-14, kept for the record. At that time tagging, PyPI
and GHCR publication were separate owner decisions and `release.yml` was not triggered by anything in this
list; the first version, `v0.2.0`, was tagged and published on 2026-12-05.

| step | state | what remains |
|---|---|---|
| 1. CI green on `main` | **ready** — every merged PR (#1–#6) ran lint, tests on 3.10/3.12/3.13, pip-audit, gitleaks, the container build and the installer job (real systemd user unit, x86_64 + arm64) green; the last merge is `56cea65` | re-check the run on the exact commit that will be tagged |
| 2. CHANGELOG and version | **partly** — `CHANGELOG.md` has five dated "Unreleased" entries since 0.1.0; `pyproject.toml` and `src/modelsaar/__init__.py` still say `0.1.0`, the version already used by the untagged 2026-10-11 revision | choose `0.1.1` (or `0.2.0`, the installer and the `session_id`/`cache_prompt` contract are user-visible changes), roll the "Unreleased" entries into that heading, bump both files in one commit |
| 3. Evaluation reports | **partly** — `--mode simulated` runs in CI; the only live report is the 2026-10-11 run at `0f8af84` with scorer `2026.10.11-2`; no live run at the current revision | either release with the report labelled "earlier revision, earlier scorer" (as the site does today) or run the Measured Routing Quality plan first; the release notes must say which |
| 4. Client documentation dates | **partly** — `docs/clients/*.md` are dated 2026-10-11/13; `docs/clients/odysseus.md` records the owner-reported status (2026-10-14) | re-read each client page's date line before tagging |
| 5. One-time publishing setup | **not done** — no Trusted Publisher is configured on pypi.org for `release.yml` / environment `pypi`, and the `pypi` GitHub environment does not exist; GHCR needs nothing before the first push | owner: configure the Trusted Publisher and the `pypi` environment (optionally with a required reviewer); a TestPyPI dry run is optional |
| 6. Tag | **not done** by design | `git tag vX.Y.Z && git push origin vX.Y.Z` after 1–5 |
| 7. Installation docs | **not applicable until published** — `docs/installation.md` and the website describe the pinned-commit installer; `pip install modelsaar` and the image are mentioned nowhere | add them only after the first successful publication |

Also before tagging: the public installer's pin (`site/static/install.sh`, `REF=`) stays on a commit
that exists on `origin`; a release tag does not move it — decide separately whether the installer should
pin the tagged commit. The GX10 and the owner's service are not part of the release process.
