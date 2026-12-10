# Tray companion (design and implementation)

Status: **features (a) gateway health (WO 5.6), (b) the decision feed (WO 5.7) and (c) client app setup
(WO 5.8) are implemented.** The tray code is in `src/modelsaar/tray/`:
* `health.py`: the health model layer;
* `feed.py`: the decision-feed model layer;
* `setup.py`: the client-setup model layer;
* `transport.py`: the loopback-only HTTP path;
* `gui.py`: the thin pystray adapter.

The gateway side of the feed is `src/modelsaar/decision_feed.py` and the route `GET /admin/decisions/feed`. The
model layers are tested headlessly in `tests/test_tray_health.py` and `tests/test_decision_feed.py` (fake
transports) and `tests/test_tray_setup.py` (every file under `tmp_path`). Order of work:

| Order | Adds |
|---|---|
| WO 5.5 | this design, the optional `tray` extra, the `modelsaar-tray` entry point and the core-isolation guard `tests/test_core_isolation.py` |
| WO 5.6 | gateway health, the loopback transport and the GUI adapter (done) |
| WO 5.7 | the decision feed (done) |
| WO 5.8 | app setup (done) |

**No GUI has been run on any desktop: every platform below is NOT RUN.** The GUI smoke test
(`test_tray_gui_smoke_builds_the_icon_without_running_it`) runs only where the extra is installed. It is not
installed in this repository's gate, so the test is skipped there.

## Using it (Phase 5 summary)

```bash
pip install -e '.[tray]'          # from a source checkout; no published release contains the tray yet
modelsaar-tray                    # or: modelsaar-tray --config PATH
```

* **Optional and separate.** The companion is the optional `tray` extra and the `modelsaar-tray` entry point.
  `import modelsaar`, `import modelsaar.server` and `modelsaar --help` attempt no tray, GUI, PII-engine or
  cloud-SDK import, the core keeps its five dependencies, and without the extra `modelsaar-tray` prints
  `pip install 'modelsaar[tray]'` and exits non-zero (section 9). <!-- claim: UI01 -->
* **Health.** It polls `GET /admin/status` on a numeric loopback address with the admin key and shows healthy,
  degraded, down or an auth failure with its remedy, backing off from 5 s to at most 60 s after failures; it
  refuses a non-loopback gateway before any connection, and never shows a key or an error's text (section 6).
  <!-- claim: UI02 -->
* **"Why these models answered".** The feed (`GET /admin/decisions/feed`, admin key only) carries exactly the
  fields of section 7.1: `projection.v1` fields, derived counts and the two `feed.v1` fields. Canary content in
  prompts, completions, tools, reasoning, images, a session id, an unknown record field or the free-text reasons
  reaches neither the feed nor the tray's rendered lines, and the audit export is unchanged by it (section 7).
  <!-- claim: UI03 -->
* **Set up a client app.** A pick shows a preview (the app, the resolved path and a masked diff); Cancel is the
  default and nothing is written without a confirm that carries the current preview's token; a stale preview
  aborts; apply keeps the file's mode and writes a unique backup; undo restores the exact earlier bytes and mode,
  or removes a file apply created, and stays available until another successful apply or an undo. Every test
  runs under `tmp_path` with a write guard and never touches a real app configuration (section 8).
  <!-- claim: UI04 -->
* **Real desktop: NOT RUN.** The icon, its menus, the setup dialog and its Copy control have not been run on
  macOS, Windows or Linux, and the GUI smoke test is skipped because the extra is not installed in the gate
  (section 4). <!-- claim: UI05 -->
* **Real client apps: NOT RUN.** No real client app's configuration has been set up from the tray, and no client
  app has then been used through the gateway; the setup evidence is synthetic files under `tmp_path`.
  <!-- claim: UI06 -->

## 1. What it is, and what it is not

The companion is a small, separate process that sits in the system tray or menu bar of the machine running
the gateway. It has three features and a short menu:

| | Feature | Order |
|---|---|---|
| (a) | **Gateway health**: healthy, degraded or down, from `GET /admin/status` on loopback | WO 5.6 |
| (b) | **"Why Model X answered"**: the most recent routing decisions, from sanitised metadata only | WO 5.7 |
| (c) | **One-click app setup**: configure a supported client app after a preview and an explicit confirm | WO 5.8 |
| | Menu: **Open admin console** (`/admin/ui`), **Open status page** (`/admin/ui/classic`), **Quit** | WO 5.6 |

Non-goals:
* starting, stopping or restarting the gateway;
* notifications;
* auto-start installers or app bundles;
* restarting client apps;
* any remote or network action other than the loopback calls below.

## 2. Architecture

```
modelsaar (core, five dependencies)          modelsaar.tray (extra "tray"; never imported by core)
┌──────────────────────────────┐   HTTP     ┌───────────────────────────────────────────────┐
│ gateway on 127.0.0.1         │◀──────────│ model layer: pure Python, no GUI import         │
│  GET /admin/status           │ loopback   │  health poller · feed list · setup controller │
│  GET /admin/decisions/feed   │ admin key  ├───────────────────────────────────────────────┤
└──────────────────────────────┘            │ GUI adapter: imported only by `modelsaar-tray` │
                                            │  pystray icon + menu; browser via webbrowser   │
                                            └───────────────────────────────────────────────┘
```

* **Two layers.**
  * The *model layer* holds every decision: poll states and backoff, mapping a response to a state and a
    tooltip, which menu items are enabled, the feed list and the setup state machine. It imports no GUI library
    and is tested headlessly with a fake HTTP transport (WO 5.6 to WO 5.8).
  * The *GUI adapter* only draws what the model layer decides. It is imported only when the `modelsaar-tray`
    entry point runs.
* **Separate process, HTTP only.** The companion talks to the gateway the way `modelsaar status` does: over
  HTTP, to the loopback address of the configured port (`localaddr.local_url`). It never imports `modelsaar.server`
  or opens the decision store. It refuses a non-loopback gateway address, so it never contacts a LAN host.
* **Core isolation.** Nothing in core imports `modelsaar.tray`, and the companion's dependencies are only in
  the `tray` extra. `tests/test_core_isolation.py` guards this (section 8).

## 3. Library decision: `pystray` (with Pillow for the icon)

The `tray` extra is `pystray>=0.19,<1` and `pillow>=10`.

| Option | Platforms | Why it was not chosen, or was |
|---|---|---|
| **pystray** | macOS, Windows, Linux (AppIndicator, GTK or Xorg backend) | **Chosen.** One small API for an icon and a menu on all three platforms, and pure Python. Pillow (already used by optional extras) draws the icon |
| rumps | macOS only | One platform |
| PySide6 / PyQt | all | A large Qt runtime for one icon and a menu; heavy for an optional companion |
| wxPython | all | Large native build; same objection |
| tkinter | all | Has no system-tray icon |

Notes, NOT RUN here (the extra is not installed in this repository's environment):
* pystray is distributed under the LGPL-3.0. It is an optional, separately installed dependency, and ModelSaar
  ships no copy of it. Re-check its licence and version when the extra is first installed.
* On Linux, the AppIndicator backend needs PyGObject and an AppIndicator library from the system's packages; pip
  does not install those. Without them pystray falls back to another backend, which may not support every menu
  feature.
* The setup preview (WO 5.8) needs a window, not just a menu. The adapter shows it in a dialog built with the
  standard library's `tkinter` (`gui.ask`), imported only when a preview is shown, so no dependency is added.
  Cancel has focus and is the default button: Return activates the focused button, and Escape or closing the
  window cancel. Only a click on Apply confirms. The dialog's text is read-only but can be selected and copied,
  and an instructions-only target's dialog has a "Copy" control that puts the instructions on the clipboard
  without closing the dialog; it is never the default. Whether `tkinter` is present (some Linux Python builds omit it)
  and whether its dialog coexists with pystray's event loop on each platform is **NOT RUN**.

## 4. Platform matrix

| Platform | Backend | Status |
|---|---|---|
| macOS (menu bar) | pystray `darwin` (uses PyObjC) | **NOT RUN** |
| Windows (notification area) | pystray `win32` | **NOT RUN** |
| Linux with AppIndicator (GNOME with the AppIndicator extension, KDE, and others) | pystray `appindicator` (PyGObject and AppIndicator from system packages) | **NOT RUN** |
| Linux without AppIndicator | pystray `gtk` or `xorg` fallback; a menu may be limited | **NOT RUN** |

A platform moves from NOT RUN only when a run on that platform is recorded, with its date, OS version and what
was exercised. Headless model-layer tests (WO 5.6 to WO 5.8) are not a platform run.

## 5. Keys

* **It reads the admin key file only to authenticate its loopback calls.** That is `server.admin_key_file`, as
  `modelsaar status` reads it (`cli._admin_client`). The key is held in memory and sent only in the
  `Authorization` header to the loopback gateway.
* **It never displays, logs or copies a key.** Not the admin key, and not an API key. No menu item, tooltip or
  dialog shows one, and nothing is put on the clipboard.
* **The browser gets a URL, never a key.** Open admin console and Open status page pass only the URL. The page
  asks for the admin key itself, as it does today (`docs/admin-console.md`).
* **Setup (feature (c)) shows any key masked.** Section 8.2 has the details.

## 6. Feature (a): gateway health (WO 5.6)

The companion polls `GET /admin/status` (admin key) on loopback. It maps the response to one state with the same
rule as the admin console's health (`admin_console.health`), using only fields `/admin/status` returns:

| State | When |
|---|---|
| **down** | no connection; any HTTP status other than 200, 401 or 403; a response that is not the expected JSON; `ready` is false; or no enabled generative deployment in `deployments[]` is healthy (`state.healthy`), or there is none |
| **auth failure** | 401 or 403, or the admin key file is missing or empty. With no key, nothing is requested. Shown with the remedy `modelsaar keys rotate --admin`; the key is never shown |
| **degraded** | not down, but `last_refresh_error` is set or some enabled generative deployments are unhealthy |
| **healthy** | otherwise |

* **Polling.** Every 5 s while healthy or degraded. After each failure (down or auth failure) the interval
  doubles: 10, 20, 40, then 60 s at most. It returns to 5 s on the next success. The model layer (`Poller`)
  never sleeps; the adapter's background thread waits for the interval.
* **Tooltip.** It shows:
  * the state;
  * the version, only when it is a plain version string;
  * `healthy/total` generative deployments;
  * the first reason;
  * the remedy, when there is one.

  There is a remedy for:
  * auth failure: ``run `modelsaar keys rotate --admin`, then restart the tray``;
  * a missing or empty key file: ``run `modelsaar keys rotate --admin` or `modelsaar init` ``;
  * an unreachable gateway: ``start it with `modelsaar serve` ``.

  The tooltip is at most 120 characters. The remedy is always shown whole;
  only the reason is shortened to fit.

  Free text (`last_refresh_error`, and the reason a connection failed) is shown only after:
  * `admin_console.scrub_text`, which removes credentials and query values from URLs;
  * `security.redact`, which removes key-like strings;
  * joining onto one line.
* **Transport.** `transport.LoopbackTransport` is the only network path. It makes one `GET /admin/status` to
  the address `localaddr.local_url` gives; a wildcard bind becomes loopback.
  * The host handed to the HTTP client is always a numeric loopback literal (`127.0.0.0/8` or `::1`), so no
    name is ever resolved. The exact name `localhost` is rewritten to `127.0.0.1` before the transport is built.
    Any other host that is not a loopback address is refused before any connection, and `modelsaar-tray` exits 2
    with the reason. That includes names such as `localhost.example.com` or `ip6-localhost`.
  * Proxy environment variables are ignored (`trust_env=False`), and redirects are not followed.
  * The timeout is 3 s.
  * The admin key travels only in the `Authorization` header, and the transport's `repr` hides it.
* **Entry point.** `modelsaar-tray [--config PATH]` goes through these steps in order, and exits 2 with a
  one-line message whenever one fails:
  1. It checks for the extra without importing it. If the extra is missing, it prints
     `pip install 'modelsaar[tray]'`.
  2. It loads the configuration.
  3. It refuses a non-loopback gateway.
  4. It reads the configured admin key file, and only that file. If reading it fails with an OS error, it shows
     only the error's type (for example `IsADirectoryError` or `PermissionError`), never its message, the path or
     the file's content.
  5. It imports the GUI adapter. If the extra is installed but cannot be loaded, it says so.
  6. It runs the icon.
* **Menu.** Open admin console and Open status page are enabled whenever the gateway address is loopback, even
  when it is down (the page explains). Quit is always enabled.

## 7. Feature (b): "Why Model X answered" (WO 5.7)

The companion shows the most recent decisions, newest first, as a bounded list (default 20, refreshed by poll),
from `GET /admin/decisions/feed?since=<cursor>&limit=<n>` (admin key; WO 5.7).

### 7.1 Feed fields

Every field but two comes from the WO 5.1 allow-list projection (`audit_export.project`, `projection.v1`,
[audit-export.md section 3](audit-export.md#3-the-allow-list-projection-projectionv1)). The projection code is
reused, never a second copy. A field marked *derived* is computed only from projected values. "Proj. #" is the
field's number in that table.

The two exceptions are `runner_up` and `top_factors`, marked *feed-only*. They come from a separate feed-only
allow-list, `feed.v1`, described after the table.

**Display rule.** Every string shown passes through `admin_console.scrub_text` before display. This includes:
* projected strings, recognised alias and deployment names included;
* derived and feed-only strings.

No field is ever displayed as arbitrary raw text from the record.

| Feed field | Proj. # | Source | Shown as |
|---|---|---|---|
| `request_id` | 1 | `request_id` | not shown; the feed cursor and the link to the console |
| `created_at` | 2 | `created_at` | relative time ("12 s ago") |
| `endpoint` | 4 | `endpoint` | label |
| `requested_model` | 7 | `requested_model`: verbatim only when it is a recognised alias or deployment name, otherwise `unrecognised:sha256:<64 hex>` (section 3.2) | through `scrub_text`, recognised names included; an unrecognised value stays in its `unrecognised:sha256:` hash form. Raw text is never displayed |
| `alias` | 8 | `alias` | through `scrub_text` |
| `explicit` | 9 | `explicit` | "named directly" when true |
| `task` | 10 | `primary_task` | label |
| `chosen` | 11 | `chosen` | "Why `<chosen>` answered" |
| `outcome` | 12 | `outcome` | label |
| `stream` | 13 | `stream` | marker |
| `failover_allowed` | 14 | `failover_allowed` | "pinned, no failover" when false |
| `failover_note` | 15 | `failover_note` (sanitised, section 3.3) | as projected |
| `pin_reason` | 16 | `pin_reason` | `tool_round_trip`, `continuation` or `session` |
| `failover_attempts` | 17 | `failover_attempts` (`{deployment, retryable}` only) | "tried after N other(s)" |
| `excluded_count` | 18, derived | number of keys of `blockers` | "N excluded" |
| `blocker_kinds` | 18, derived | each sanitised `blockers` string mapped to a kind by a fixed pattern table (`decision_feed.BLOCKER_KINDS`, first match wins): `capability_unsupported`, `capability_unknown`, `context`, `health`, `disabled`, `role`, `tags`, `field_support`, `locality`, `budget`, `redaction`, `other`; counted per kind | "2 capability_unknown, 1 health" |
| `escalated_to_cloud` | 21 | `escalated_to_cloud` | "cloud" marker when true |
| `escalation_reason` | 22 | `escalation_reason` (fixed code) | label |
| `routing_ms` | 28 | `routing_ms` | ms |
| `first_byte_ms` | 31 | `first_byte_ms` | ms |
| `service_ms` | 30 | `service_ms` | ms |
| `runner_up` | feed-only (`feed.v1`) | the `deployment` of the highest-ranked entry in `candidates` whose deployment differs from the actual `chosen`: a configured deployment id. `null` when `chosen` is null or no candidate differs | through `scrub_text`: "runner-up `<id>`" |
| `top_factors` | feed-only (`feed.v1`) | the recorded numeric factors of the `candidates` entry whose `deployment` equals the actual `chosen`, each as `{"factor": <fixed label>, "value": <number>}`. An empty list when no entry matches | "quality 0.82, latency_cost 0.1" |
| `why` | derived | one sentence built only from `chosen`, `alias`, `task`, `excluded_count`, `failover_allowed`, `pin_reason`, `escalated_to_cloud` and `outcome` | the line shown |

**Decision (approved by the orchestrator for WO 5.7): the runner-up and the top factors come from a separate
feed-only allow-list.** The work order asks for the runner-up and the top ranking reasons, and `projection.v1`
contains neither:
* the runner-up is in `candidates`, which the projection drops;
* the ranking `reasons` are free text, and some quote client-chosen values (for example
  `model '<requested_model>' is neither an alias nor a known deployment`).

Both fields are keyed to the record's actual `chosen`, never to a position in `candidates`. `candidates` keeps
the order the ranking produced. After a successful failover or a spill, `server.py` sets `chosen` to the
deployment that actually answered, so `candidates[0]` need not be the deployment that answered.

WO 5.7 therefore adds a separate feed-only allow-list and schema, `feed.v1`, with exactly two fields:
* **`runner_up`:** the `deployment` of the first entry in ranked order, that is the highest-ranked, whose
  `deployment` is a string different from `chosen`. It is a configured deployment id. It is `null` when `chosen`
  is null or no candidate has a different deployment.
* **`top_factors`:** taken from the `candidates` entry whose `deployment` equals `chosen`. The field is an empty
  list when `chosen` is null or no entry matches. The entries are up to three: the first three, in this fixed
  order, of `quality`, `latency_cost`, `residency_cost` and `affinity_adjust` whose recorded value is a finite
  number. Each entry is `{"factor": <one of those four labels>, "value": <the number>}`. A missing or non-numeric
  factor is skipped and never estimated. With none present the field is an empty list. The labels are fixed
  strings from this list, never text from the record.

Rules for `feed.v1`:
* **Free-text `reasons` are never included,** in any field, in any form.
* **The audit export is unchanged.** `projection.v1`, the export's fields, its canonical form and its hash chain
  stay byte-for-byte as they are. `feed.v1` fields never enter an export, and the export tests of WO 5.2 and
  WO 5.3 still pass unchanged.
* **The feed's key set is fixed.** It is the `projection.v1`-sourced and derived fields in the table above plus
  exactly these two. The WO 5.7 key-set test lists them all, and an unknown record key holding a canary must not
  leak.

### 7.1.1 The endpoint, paging and the tray view (as implemented, WO 5.7)

* **Response.** `{"format": "feed.v1", "entries": [...], "cursor": <string or null>, "more": <bool>, "limit": <n>}`.
  Entries are newest first, in `(recorded time, request_id)` order, so decisions recorded in the same instant
  keep a fixed order.
* **`limit`.** Default 20, at most 100; a larger value is lowered to 100 and a value below 1 is raised to 1. A
  `limit` that is not an integer returns 400.
* **Cursor.** `cursor` names the newest entry returned. Without `since`, a request returns the newest `limit`
  decisions. With `since=<cursor>`, it returns the next `limit` decisions recorded after that position (newest
  first within the page) and `more: true` when newer ones remain. Polling forward with each returned cursor
  therefore sees every new decision exactly once, and the same cursor returns the same page while those records
  are retained. When nothing is newer, `entries` is empty and `cursor` is the one sent. A `since` that is not a
  cursor from this endpoint returns 400.
* **Admin key.** Without the admin key, or with an inference key, the route returns 403 (`permission_error`) and
  no entries.
* **422 decisions.** A request no deployment could serve has `chosen: null`, its `outcome` (for example
  `no_eligible`) and its `blocker_kinds`. The blocker sentences and their remedies are not in the feed.
* **Tray view.** `tray/feed.py` `FeedView` keeps at most 20 entries, polls with its last cursor while the gateway
  is healthy or degraded, and keeps its entries when a poll fails. `render_entry` gives one line per entry of at
  most 280 characters, in this order: relative time, endpoint, the `why` sentence, the pin note when
  `failover_allowed` is false, the blocker kinds, then "named directly", "stream", the runner-up, the top factors,
  "tried after N other(s)", the cloud marker and the latency. `request_id` is not shown. Every line passes
  `health.safe_text` (`scrub_text`, then key redaction, then one line). The GUI shows the lines in a "Why these
  models answered" submenu; that GUI is **NOT RUN** (section 4).

### 7.2 Excluded from the feed

Excluded always, whatever `security.log_prompts` says (the feed ignores that setting):
* **Request and response content:** prompt, system and instruction text, messages, completion text, choices,
  reasoning text, tool arguments, tool results, tool definitions, images and other media, and their text parts.
* **Client-chosen identifiers:** session ids, the `user` field, the raw `requested_model` when it is not
  recognised, tool names and tool-call ids.
* **The caller:** `caller_hash`. The feed answers "why this model"; who asked is for the audit export.
* **Upstream error text**, the free-text ranking `reasons`, and every key not in the table above, including
  keys added by later record versions.

This is the allow-list of [audit-export.md section 7](audit-export.md#7-excluded-field-classes), narrowed further.
WO 5.7 proves it with canary tests: content canaries, a client-chosen session id and alias, and an unknown
record field holding a canary. It also checks that the feed's key set equals the table exactly.

## 8. Feature (c): one-click app setup (WO 5.8)

### 8.1 Targets

| Target (`clientconfig.CLIENTS`) | What setup does | Key in the written file |
|---|---|---|
| `openclaw`, `opencode`, `opencode-v2`, `hermes` | patches the file at `default_path(client)` | no: a reference to `MODELSAAR_API_KEY` |
| `claude-code` | patches `~/.claude/settings.json` | yes (`ANTHROPIC_AUTH_TOKEN`), so it is masked in the preview |
| `open-webui`, `cursor`, `cline` | shows copy-ready instructions (`clientconfig.render`) and writes nothing | none |

### 8.2 Flow

```
pick ──choose target──▶ preview ──Cancel (default)──▶ cancelled            (nothing written)
                          │  ▲
                          │  └── token stale, or file changed since preview: abort, new preview
                          │
                          └──confirm(token)──▶ applied ──undo──▶ undone
                                               apply_patch(dry_run=False):     backup restored byte for byte,
                                               mode kept, unique backup        or the file apply created removed
```

1. **Pick.** The user picks a target from section 8.1.
2. **Preview.** It shows:
   * the target app;
   * the exact resolved file path, and whether the file exists;
   * a unified diff of the proposed change.

   The diff is `apply_patch(..., dry_run=True)`'s `before` against its `after`. Every line passes through
   `clientconfig.redact`, which masks the ModelSaar key, and then `security.redact`, which masks other key-like
   strings already in the file. An instructions-only target shows its instructions instead, and nothing can be
   applied.

   The preview carries a token: a SHA-256 of the file's bytes, or "absent", plus a random nonce.
3. **Confirm or cancel.** Cancel is the default and has focus. Nothing is written without an explicit confirm
   action that carries the preview's token. A stale token, or a file whose bytes changed since the preview,
   aborts and returns to a new preview.
4. **Apply.** The change is written through the existing `clientconfig.apply_patch(client, target, path,
   dry_run=False)`. That function:
   * keeps the file's mode, and creates a new file at mode `0600`;
   * writes a unique backup (`.bak-<stamp>[-n]`) of an existing file with `_write_with_mode`, which uses
     `O_EXCL`;
   * replaces the file atomically.

   Apply returns the backup path, or none for a new file.
5. **Undo.** Undo restores the backup byte for byte, with the same mode, or removes the file that apply created.
   It refuses, and says so, if the file changed after apply.

Nothing is sent over the network, and client apps are not restarted.

As implemented (`tray/setup.py`, WO 5.8):
* `SetupController(target_for)` has `pick`, `preview`, `dialog`, `cancel`, `confirm(token)` and `undo`. `confirm`
  is the only method that writes, and a token works once: after a confirm, whether it succeeded or aborted, a
  new preview is needed. `target_for(client)` builds the `ClientTarget` (`tray.client_target`: only
  `claude-code` reads the API key file).
* The preview's `dialog()` lists `Cancel` and `Apply`, with `Cancel` as `default`. An instructions-only target,
  or a file that is already up to date, has only `Cancel`. An instructions-only target's dialog also carries
  `copy_text` (the masked instructions) for the GUI's Copy control; copying is not a dialog button.
* Undo stays available for the most recent successful apply while another target is picked, previewed or
  cancelled, or a confirm aborts (`can_undo`; the GUI's "Undo the last setup" item uses `undo_enabled`). Only
  another successful apply replaces it, and an undo consumes it. An undo leaves a preview in progress as it is;
  if that preview is of the same file, its token no longer matches the file and its confirm aborts.
* Undo writes back the bytes read at confirm, which equal the backup's bytes, with the file's earlier mode. The
  backup file is kept. For a file with CRLF line endings, `apply_patch`'s backup holds LF endings (it reads the
  file as text); undo still restores the original CRLF bytes, because it uses the bytes read at confirm.
* Messages and errors pass through `clientconfig.redact` and `security.redact`, and nothing is logged.

### 8.3 Tests never stat, read or write a real app configuration path

`default_path` resolves under `Path.home()`, so a careless test could touch the user's real configuration.
Every setup test therefore follows these rules (WO 5.8):

* `HOME`, `USERPROFILE`, `APPDATA`, `XDG_CONFIG_HOME` and `MODELSAAR_HOME` are set to directories under
  `tmp_path` before any `clientconfig` call. Explicit target paths are under `tmp_path`.
* Default-path resolution is checked by comparing strings only: the resolved path starts with `tmp_path`. There
  is no filesystem call on a path outside `tmp_path`.
* An autouse write guard fails the test on any write-mode `open`, or on `os.replace`, `os.rename`, `os.chmod`,
  `os.remove`, `os.unlink`, `shutil.copy*`, `Path.write_text` or `Path.write_bytes`, when the path does not
  resolve under `tmp_path`. One test proves the guard fires, with a synthetic path it never touches.
  `shutil.copyfileobj` takes file objects: its destination is checked by the object's `name` when that is a
  path (`str`, `bytes` or path-like). A destination whose `name` is a descriptor was opened through the guarded
  `os.open`, and one without a `name` (an in-memory buffer) is not a file; tests cover all three.
* No test compares a real path before and after, and no test names a real home directory.

The same rule covers this order's own test: `tests/test_core_isolation.py` runs its subprocesses with `HOME`
and the other variables pointed at `tmp_path`.

## 9. The core-isolation guard (WO 5.5)

`tests/test_core_isolation.py` checks the lean core (invariant 4):

* **Imports.** `import modelsaar`, `import modelsaar.server` and `modelsaar --help` (the console script's
  `modelsaar.cli:main`) run in a fresh interpreter. A recorder at the front of `sys.meta_path` sees every import
  the interpreter attempts. The test fails if any of these is attempted, even if it fails or is caught:
  * **tray:** `modelsaar.tray`, `pystray`, a GUI toolkit or PyObjC;
  * **PII engine:** `modelsaar.pii_engine`, Presidio or spaCy;
  * **cloud SDKs:** `openai`, `anthropic`, `boto3` and `botocore`, Google's and Azure's AI SDKs, `cohere`,
    `mistralai`, `litellm` and others.

  The builtin redactor `modelsaar.pii` is standard-library core by design (WO 4.5) and is not on the list. The
  heavier engine is.
* **Dependencies.** `[project].dependencies` equals the baseline five: `starlette`, `uvicorn`, `httpx`,
  `pydantic` and `pyyaml`, with their pins.
* **The extra and the entry point.** The `tray` extra is declared and none of its packages is a core
  dependency. `modelsaar-tray` points at `modelsaar.tray:main`. Importing `modelsaar.tray` imports no GUI
  library. Without the extra, the entry point exits non-zero and prints the install remedy.

## 10. Decisions

| # | Decision | Why |
|---|---|---|
| 1 | `pystray` and Pillow in the `tray` extra | The smallest cross-platform tray API (section 3) |
| 2 | Separate process; HTTP to loopback only; no import of server or store | Core stays lean and the companion cannot reach records directly; it sees what the admin API returns |
| 3 | Health uses `/admin/status` and the console's health rule | One definition of healthy, degraded and down |
| 4 | Feed fields from `projection.v1` plus derived counts; every displayed string through `scrub_text` | One sanitisation path for anything leaving the record (section 7.1) |
| 5 | `runner_up` (the highest-ranked candidate other than the actual `chosen`) and fixed-label numeric `top_factors` (from the candidate equal to the actual `chosen`) in a separate feed-only allow-list (`feed.v1`); free-text `reasons` never; `projection.v1` and its hash chain byte-for-byte unchanged. **Approved by the orchestrator for WO 5.7** | Neither is in `projection.v1`; free-text reasons can quote client input |
| 6 | Setup reuses `apply_patch`; preview token from file bytes; Cancel default | No second writer; no write without a current, confirmed preview |
| 7 | Every platform NOT RUN until a recorded run | Invariant 5 |
