# Installation, upgrade, rollback, uninstall

## Install version 1.3.0

For a first installation or an upgrade of an installer-managed service, follow the [installation guide](https://modelsaar.com/get-started/). The installer installs the one commit it pins — the page shows which release that is — and preserves existing keys and configuration during upgrades.

To install the [Python distribution](https://pypi.org/project/modelsaar/1.3.0/) inside a virtual environment, run `python -m pip install modelsaar==1.3.0`. No container image is published for 1.3.0; the latest public container for Linux amd64 or arm64 is 1.2.0 (`docker pull ghcr.io/gopalasubramanium/modelsaar:v1.2.0`). [What 1.3 adds](releases/v1.3.0.md).

## Windows native installation

With Python 3.12 installed (any Python from 3.10 works; adjust the number), open PowerShell in a new directory and run:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install modelsaar==1.3.0
.\.venv\Scripts\modelsaar.exe init
.\.venv\Scripts\modelsaar.exe serve
```

Configure your inference endpoint during setup or pass its URL to the documented init command. The Python wheel runs in the foreground. Keep the configuration and generated keys under your own Windows user profile. Folder access controls determine who can read them. WSL2 supports the Linux installation path.

## Packaging templates (unpublished)

Homebrew and winget are not ways to install ModelSaar. The repository holds unpublished templates for
maintainers only; [the release process](release.md#packaging-templates-maintainer-steps-unpublished) says how
they are rendered. <!-- claim: T05 --> <!-- claim: T07 -->

* `packaging/homebrew/`: a Homebrew formula template and its renderer, `scripts/render_homebrew.py`. Tests
  render it with fixture values and check that malformed input is refused. <!-- claim: T05 -->
* ModelSaar is in no Homebrew tap, and no `brew` command has been run against the formula: NOT RUN.
  <!-- claim: T06 -->
* `packaging/winget/`: winget manifest templates (schema 1.6.0) and their renderer, `scripts/render_winget.py`.
  Tests render them with fixture values and parse them as YAML. <!-- claim: T07 -->
* ModelSaar produces no Windows installer (MSI, MSIX or portable EXE), so no manifest can be validated or
  installed. `winget validate` and `winget install`: NOT RUN. <!-- claim: T08 -->

## Install from source

Prerequisites: Python 3.10+ (`python3 --version`), `git`, and a running inference server with at
least one model (e.g. `ollama serve` + `ollama pull gemma4:e4b`). ModelSaar does not download models
for you: bring them with your runtime's own tools. (After 0.2.0 an administrator can opt in to asking a
managed runtime for an allow-listed model — [lifecycle.md](lifecycle.md); off by default.)

```bash
git clone --branch v1.3.0 https://github.com/gopalasubramanium/modelsaar.git && cd modelsaar
python3 -m venv .venv && . .venv/bin/activate
pip install -e .            # editable install from source; `pip install .` for a plain install
modelsaar init              # discovers Ollama on 127.0.0.1:11434 or pass --endpoint/--type
modelsaar doctor
modelsaar serve
```

With `uv`: `uv venv && . .venv/bin/activate && uv pip install -e .` (or `uv tool install .` to get a
global `modelsaar` command).

`modelsaar init` is for a first installation: it refuses to overwrite an existing `config.yaml`
(`--force` replaces it; keys and state are kept). If you installed with the website's one-line
installer, `init` has already run — continue with `modelsaar serve` and, in another terminal,
`modelsaar test`. `modelsaar test` first identifies the listener on the configured port
(unauthenticated `GET /healthz` must return the ModelSaar health contract) and sends the API key only
to a ModelSaar gateway; an unrelated service on that port is reported as a collision.

Files created by `init` (default `~/.modelsaar`, override with `MODELSAAR_HOME` or `--config`):

```
~/.modelsaar/config.yaml      versioned configuration (version: 1), mode 600
~/.modelsaar/keys/api_keys    generated inference key(s), one per line, mode 600
~/.modelsaar/keys/admin_key   generated admin key, mode 600
~/.modelsaar/state/modelsaar.db   probe evidence, measurements, decision log (metadata only)
```

From `v0.2.0` the release workflow also publishes `modelsaar` to PyPI (`pip install modelsaar==1.3.0`). Up to
1.2.0 it also published a multi-architecture image (`ghcr.io/gopalasubramanium/modelsaar:v1.2.0`, linux/amd64
and linux/arm64); from 1.3.0 the image jobs run only when the maintainer opts in, and no 1.3.0 image exists. Check
that the version exists there before relying on it; installing from the tag (`git checkout v1.3.0 && pip
install .`) always works and gives the same package.

Once the gateway runs, `http://127.0.0.1:8484/admin/ui` is the [admin console](admin-console.md): health,
recent requests with the reason each one went where it went, and the routing settings that can be changed
without a restart. Sign in with the admin key (the content of `~/.modelsaar/keys/admin_key`).

## Optional tray companion and audit export

* **Tray companion (optional, from 1.3.0).** `python -m pip install 'modelsaar[tray]==1.3.0'` (or
  `pip install -e '.[tray]'` from a source checkout) adds `pystray` and Pillow for `modelsaar-tray`, a
  separate process that shows gateway health, a "Why these models answered" feed and client app setup
  ([tray.md](tray.md)). The core never imports them; without the extra, `modelsaar-tray` prints the install command
  and exits non-zero. <!-- claim: UI01 -->
* **Tray on a real desktop: NOT RUN.** Installing the extra and running the companion on macOS, Windows or Linux
  have not been done; its evidence is headless model-layer tests. <!-- claim: UI05 -->
* **Audit export needs no extra (from 1.3.0).** `modelsaar audit export` and `modelsaar audit verify` are part of the core
  package ([audit-export.md](audit-export.md)). <!-- claim: AE01 -->

## Configuration essentials

```yaml
version: 1
server: { host: 127.0.0.1, port: 8484 }
security: { allow_lan: false, locality_mode: local_only, log_prompts: false }
resource_pools:
  - { id: local-machine, kind: unified, max_concurrent: 1 }    # one inference at a time on this box
backends:
  - { id: ollama, type: ollama, base_url: http://127.0.0.1:11434, resource_pool: local-machine }
  # - id: vllm
  #   type: openai_compatible
  #   base_url: http://127.0.0.1:8000/v1
  #   resource_pool: local-machine
  #   models:                                   # declare what discovery cannot tell
  #     - name: Qwen/Qwen3.8-27B
  #       context_length: 65536
  #       capabilities: { tools: supported, json_schema: supported }
  #       tags: [code]
deployments:                                     # operator overrides with visible provenance
  - { backend: ollama, model: "qwen3.8:27b", context_length: 32768, tags: [code] }
routing:
  default_profile: quality
  classifier: { enabled: false }                 # optional local classifier (see routing.md)
affinity: { mode: session, session_headers: [X-ModelSaar-Session, X-OpenWebUI-Chat-Id] }
embeddings:
  - { alias: docs-index, deployments: ["ollama/embeddinggemma-2:latest"], dimensions: 768 }
```

`modelsaar config validate|show|example`. Reload by restarting `serve` (in-flight requests keep
their snapshot).

### Trust loopback (opt-in, single-user desktop)

`security.trust_loopback` is off by default. Set it in `config.yaml`, or for one run with
`modelsaar serve --trust-loopback`, which leaves the file untouched (a settings change applied from the admin
console keeps it for that run and does not write it either). The configuration loader refuses it, naming the
blocker and the remedy, unless all of these hold: <!-- claim: T01 -->

* `server.host` is exactly `127.0.0.1`. `localhost`, `::1`, `0.0.0.0`, `::` and LAN addresses are refused. <!-- claim: T01 -->
* `security.allow_lan` is false. <!-- claim: T01 -->
* No container marker is present: `MODELSAAR_IN_CONTAINER=1` (set by the ModelSaar image), `/.dockerenv`
  (Docker), `/run/.containerenv` (Podman), `KUBERNETES_SERVICE_HOST` (every Kubernetes pod) or a non-empty
  `container` variable (systemd-nspawn, LXC, Podman). No single signal is reliable everywhere: a runtime that
  sets none of these is not detected, so do not turn the setting on inside a container. <!-- claim: T01 -->

With the setting on, an API request whose TCP peer is `127.0.0.1` and that carries no credential at all (no
`Authorization` and no `x-api-key` header) is accepted as the caller `loopback-trusted`; its decision record
says `"caller": "loopback-trusted"`. Everything else is unchanged: <!-- claim: T02 --> <!-- claim: T03 -->

* A wrong or malformed key is still refused (401), from 127.0.0.1 too. <!-- claim: T02 -->
* Any other peer, `::1` included, still needs a valid key. <!-- claim: T02 -->
* `X-Forwarded-For`, `X-Real-IP` and `Forwarded` are ignored: while the setting is on, `serve` turns off
  uvicorn's proxy-header rewriting, so the peer is the connection's own address. <!-- claim: T02 -->
* The admin API and the admin console always require the admin key. <!-- claim: T02 -->
* `serve` still requires both key files, and prints a one-line warning while the setting is on. <!-- claim: T01 -->
* Cluster jobs (`/v1/cluster/jobs`) still need a key. <!-- claim: T02 -->

Use it only on a single-user desktop with no local tunnel or reverse proxy (the tunnel and proxy case is
NOT RUN): <!-- claim: T03 --> <!-- claim: T04 -->

* Every keyless local client is the same caller. Any local process can read the stored responses and
  conversations that another keyless process created, and can delete those responses. <!-- claim: T03 -->
* A tunnel or reverse proxy on the same machine (an SSH remote forward, a tunnelling agent, nginx and the
  like) connects from 127.0.0.1, so the remote clients it forwards would be accepted without a key. No tunnel or proxy was tested: NOT RUN. <!-- claim: T04 -->

## Run the published container image

The image contains the gateway only; your models stay with the inference server on the host. It needs a
configuration that binds inside the container and points at the host's server —
[`examples/config.docker.yaml`](../examples/config.docker.yaml) is exactly that for Ollama.

```bash
curl -fsSLO https://raw.githubusercontent.com/gopalasubramanium/modelsaar/v1.2.0/examples/config.docker.yaml
docker run -d --name modelsaar \
  -p 127.0.0.1:8484:8484 \
  -v modelsaar-data:/data \
  -v "$(pwd)/config.docker.yaml:/data/config.yaml:ro" \
  --add-host host.docker.internal:host-gateway \
  ghcr.io/gopalasubramanium/modelsaar:v1.2.0
docker exec modelsaar modelsaar keys show --reveal     # the API key and the admin key, created on first start
curl -s http://127.0.0.1:8484/healthz
```

* The port is published to the host's loopback only. Widen `-p` deliberately if other machines should reach it.
* `--add-host` makes `host.docker.internal` resolve on Linux; Docker Desktop (macOS, Windows) already has it.
  On Linux, Ollama must listen beyond loopback (`OLLAMA_HOST=0.0.0.0`) for a container to reach it.
* In PowerShell, write the command on one line and use `${PWD}` instead of `$(pwd)`.
* Keys and state live in the `modelsaar-data` volume and survive an upgrade to a newer image tag.
* The configuration is mounted read-only here, so the [admin console](admin-console.md) shows everything
  but says its settings cannot be applied. Change routing settings in the file and restart the container.

The same flags, with a locally built image, are what `scripts/compose-smoke.sh` runs in CI on x86_64 and arm64.

## Docker Compose (optional)

`docker compose up --build` builds a local image from `Dockerfile` (no published image). The
container needs to reach your inference server **on the host**:

| host OS | backend URL inside the container | notes |
|---|---|---|
| macOS / Windows (Docker Desktop) | `http://host.docker.internal:11434` | works out of the box |
| Linux | `http://host.docker.internal:11434` | requires `extra_hosts: ["host.docker.internal:host-gateway"]` (already in `docker-compose.yml`) |
| WSL2 | `http://host.docker.internal:11434` if Ollama runs in Windows; `http://<wsl-ip>:11434` if Ollama runs inside WSL | Ollama must listen beyond loopback (`OLLAMA_HOST=0.0.0.0`) for a container to reach it |

Inside a container the gateway binds `0.0.0.0` (`security.allow_lan: true` in `examples/config.docker.yaml`)
so Docker can publish the port; publish it to `127.0.0.1:8484` only unless you intend LAN exposure.
The container provides the **gateway** only; model execution and hardware acceleration remain with
your runtime on the host.

## Upgrade

```bash
cd modelsaar && git pull && pip install -e .      # or uv pip install -e .
modelsaar config validate                          # fails loudly if the config version is unsupported
modelsaar config migrate                           # applies migrations when a newer config version exists
modelsaar doctor
```

Config files carry `version: 1`. A build that cannot read your version refuses to start with a
message instead of guessing. Keys and state are untouched by upgrades.

## Rollback

`git checkout <previous tag>` then `pip install -e .`. Configuration is forward-compatible within a
major version; if a migration changed your file, restore `config.yaml.bak-*` written by `migrate`.

Before and after: [what changes when upgrading and how to roll back](stable-contract.md#2-upgrading) — from 1.0
to 1.1 there are two things to undo before going back (imported research measurements and the
`routing.research` configuration section).

## Service management (optional)

Run `modelsaar serve` under your service manager. A minimal `launchd` plist (macOS) and `systemd`
unit (Linux) are in `examples/`. Remove the unit/plist to stop auto-starting. On Windows no unit is
shipped; see [Linux, macOS and Windows](platforms.md) for what differs there and what is checked.

## The one-line installer (`curl -fsSL https://modelsaar.com/install.sh | sh`)

The website's installer installs the pinned commit from its GitHub source archive (no `git` needed) into
an isolated environment and never into the operating system's Python — it does not use `sudo`,
`pip install --user`, `--break-system-packages` or the `EXTERNALLY-MANAGED` marker. In order: your `uv`
(`uv tool install`) or `pipx` if present; otherwise a user-owned virtual environment created by your
Python 3.10+ at `~/.local/share/modelsaar/envs/<commit>`; and if that Python cannot create one (missing
`python3-venv`/`ensurepip`, or an older Python) it downloads one pinned, checksum-verified official `uv`
release binary for your platform into `~/.local/share/modelsaar/uv` and lets it create the environment (uv
fetches a Python of its own, 3.10–3.13, into `~/.local/share/modelsaar/python` only when no Python 3.10+ exists).
`~/.local/share/modelsaar/envs/current` points at the active environment and `~/.local/bin/modelsaar` is
linked to it unless that name is already taken by something else, in which case the installer prints the
full path to use. The runtime directory (`MODELSAAR_RUNTIME_DIR`) is separate from the configuration
directory (`MODELSAAR_HOME`).

**Upgrades are the same command.** With an existing configuration the installer runs in *upgrade* mode:
`init` is never run again; configuration, keys, state, backend, listening address and port stay as they
are. The new revision is installed next to the old one, checked against the existing configuration
(`config validate`, `keys ensure`, `config show`) *before* it becomes `envs/current`; the previous
environment is kept as the rollback target. On Linux, a user unit named `modelsaar.service` is restarted
automatically **only** when it demonstrably belongs to this installation (its `ExecStart` resolves into
`~/.local/share/modelsaar` or to the installed executable) and uses this configuration (`MODELSAAR_HOME`
/ `--config`, or the default home): the installer waits for readiness (bounded), reads which environment
the restarted process executes from (`/proc/<pid>/maps`), and runs the ordinary routed check against the
**effective** address from the configuration (for a LAN-bound gateway that is e.g.
`http://<lan-address>:8484/v1`, not loopback). A service that already runs the installed revision is not
restarted; an intentionally stopped service is left stopped; a unit that starts something else is reported
and never touched; if the replacement does not come up, the previous environment is restored and the
service restarted on it. A model/backend outage after a successful restart is reported as a failed routing
check (exit 2) — healthy gateway code is never rolled back for it. Two concurrent installer runs are
refused (`~/.local/share/modelsaar.lock`). Exit codes: 0 installed/upgraded + configured + routed check
passed (or skipped), 1 package or configuration not set up (nothing activated), 2 gateway in place but the
routing check failed, 3 the managed service could not be upgraded (rolled back or not restarted).

## Uninstall

```bash
modelsaar uninstall        # removes ModelSaar's own files under ~/.modelsaar after confirmation
pip uninstall modelsaar    # or: uv tool uninstall modelsaar / pipx uninstall modelsaar
# installed by the website's one-line installer into its own environment:
rm -rf ~/.local/share/modelsaar      # the environment, and the uv/Python it downloaded, if any
rm ~/.local/bin/modelsaar            # only if it is the link the installer created
```

Uninstall removes only the files ModelSaar created (`config.yaml` and its backups, its key files, its
state database) and then the directories if they are empty; anything else under `~/.modelsaar` is
left in place and listed. It refuses to operate through symlinked `keys/` or `state/` directories. It
never touches models in your runtime or client configuration files. Client configs changed with
`client-config --apply` have `.bak-<timestamp>` copies next to them (same permission bits as the
original); restore those to undo the change.

## Evidence scheme and upgrades

The state database records an evidence scheme (currently 2). Probes and measurements written under
an older scheme (0.1.0: fingerprints without endpoint/identity, lenient evaluator) are kept for audit
but never used for routing; `modelsaar doctor` reports how many such rows exist and the remedy
(`modelsaar probe --all`, `modelsaar eval --mode live --save-measurements`). `scripts/install-check.sh`
reproduces a clean wheel install, the loopback default, private key files and this migration.

## Container first start

`docker compose up` with an empty volume works without a pre-created key: the image's command is
`modelsaar keys ensure && exec modelsaar serve`, which creates `/data/keys/*` once (never rotating
existing keys) and leaves the read-only `config.yaml` mount untouched. `scripts/compose-smoke.sh`
checks exactly this (empty volume, non-root user, read-only config, keys unchanged across a restart)
and runs in CI.
