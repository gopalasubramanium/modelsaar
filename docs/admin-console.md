# Admin console

`http://<gateway>/admin/ui` is a console for the operator of one gateway. It has three views:

| View | What it answers |
|---|---|
| **Dashboard** | Is the gateway healthy, which build is running, what happened to recent requests, what is each deployment doing |
| **Requests & Logs** | What happened to a request, why `auto` chose the model it chose, what the alternatives were |
| **Settings** | What configuration is this process running, and a short list of routing settings that can be changed safely from here |

The page is static files shipped in the package (one HTML file, one stylesheet, one script; no external
resources, no build step, no dependency). The earlier single status page is still served at
`/admin/ui/classic`.

`/admin/ui` and the `/admin/console/*` endpoints behind it are **not** part of the
[stable contract](stable-contract.md): the page and its JSON may change in any release. Scripts should use
`modelsaar decisions`, `GET /admin/decisions` and `GET /admin/status`.

## Signing in

Enter the admin key (the content of `server.admin_key_file`; `modelsaar serve` prints its path).

* The key is kept in the browser tab only (`sessionStorage`). It is not written to a cookie, to
  `localStorage` or into the address. Closing the tab, or **Forget key**, removes it. Another tab starts
  signed out.
* Every data call sends the key in an `Authorization` header. The server sets no cookie and keeps no
  session, so a page on another origin has no credential that the browser would attach for it.
* An API key is refused (403). A key that stops working returns the page to the sign-in form.

Use the console over loopback or an encrypted, private path (an SSH tunnel or your VPN), like the rest of
the admin API. It does not make exposing the gateway to the public internet any safer.

## Dashboard

* **Health** — `ok`, `degraded` or `down`, with the reasons. It is derived from discovery and admission
  state (reachable backends, healthy deployments, open circuits, the last discovery error). No inference
  is run to produce it.
* **Running build** — the version of the loaded package, always. A **commit** is shown only when the
  installation proves one, and the page says which proof it is:
  * the loaded code runs from a git checkout: that checkout's `HEAD` (uncommitted changes are not visible);
  * pip recorded a VCS commit for the loaded installation (`direct_url.json`, `vcs_info`);
  * pip recorded that the loaded installation came from
    `https://github.com/gopalasubramanium/modelsaar/archive/<40 hex>.tar.gz` — exactly that form, which is
    how the installer pins a build. A branch or tag archive, another repository, a short SHA or any other
    URL names no immutable commit and none is shown.

  Installation metadata is used only if it belongs to the code that is actually loaded (with two
  installations on the path, the first metadata Python finds may describe the other one). A wheel or sdist
  from an index records no commit: the page says so.
* **Requests** in the last hour, 24 hours or 7 days: totals by outcome class, by task and by deployment,
  the failure rate, and latency percentiles. Each figure states its **coverage**: how many records the
  window holds, how many of them carry a timing, and whether the scan was cut off (at most 5,000 records
  are read per view). Figures come from the decision log, which is kept for
  `observability.retention_days` (7 by default); with `observability.decision_log: false` there is nothing
  to count and the page says that instead of showing zeros.
* **Deployments** — state, context length, whether the model is resident, slots in use and queue, observed
  serving latency (in memory, reset on restart), and what its quality figure rests on.

## Requests & Logs

The list shows recent requests, newest first: time, request id, what was asked for, the deployment, the
task, the outcome and timings. Filter by outcome class, exact outcome, task, deployment, requested model,
endpoint or a piece of the request id; filters run on the server. **Find a request** opens one by the id
from the `X-ModelSaar-Request-Id` response header.

### The explanation

Opening a request shows, in sentences:

* **What was asked** — structure only: alias or deployment, endpoint, profile, the task label and the
  signals behind it, hard requirements (tools, images, JSON schema, context size).
* **Why this deployment** — the rule that decided: an explicit deployment, a tool round trip, a pinned
  session, a load-aware move or spill, or the highest score. When another candidate has the *same*
  quality figure, one sentence says that quality did not decide and which operational estimates did
  (latency cost, loading cost, memory footprint, session affinity).
* **Alternatives** and **Not eligible** — every candidate with its score and figures; every excluded
  deployment with its blockers and its remedies, verbatim as the eligibility filter (or the route that
  built the blocker: embedding contract members, dimensions and identity; images on the guardrail, OCR
  and decision routes) gave them, its locality, and the evidence behind each capability the request
  required. "No deployment-specific remedy" for a deployment means its exclusion has no deployment-specific remedy;
  for example, unknown vision on an OCR or decision model has none, because `modelsaar probe` probes
  only generative deployments. The de-duplicated list of all
  remedies below the table is the one a refused request's 422 body carries (`error.modelsaar.remedies`,
  next to `blockers`); that body is unchanged.
* **Memory and residency at decision time** — for the chosen deployment (and each alternative): the
  resident set, the pool's memory budget and how much was counted in use with and without this choice, the
  estimated load cost, and whether the choice would evict (and which models). A figure the runtime does not
  report reads "unknown", never 0. Records from before this was recorded say "not recorded". See
  [routing](routing.md#residency-and-the-memory-budget-in-each-explanation-wo-33).
* **Pins, moves and failures** — whether failover to another model was allowed, the note that says why
  not, and what pinned the request: a **tool round trip** (the turn carries results of tool calls that
  deployment issued), a **continuation** (reasoning state only that deployment can use) or a **session**
  pin. A tool follow-up is always pinned with failover not allowed, including when the deployment that
  started the round trip no longer qualifies and the request is refused (outcome `affinity_broken`).
  The locality mode in force (`security.locality_mode`) is shown here too.
* **What happened** — the outcome, measured timings, failover, and what is known about the answer's form.

Every number carries the kind of fact it is:

| Label | Meaning |
|---|---|
| measured | measured on this installation: an eval run, or counts the operator imported |
| learned | learned from recorded outcomes (opt-in) |
| borrowed | a measurement of a different task, used as weak evidence |
| prior (assumption) | from the catalogue or the operator; not a measurement |
| heuristic | nothing known: a default adjusted by model size |
| estimate | an operational estimate (latency, load, memory) made before dispatch |

Each capability value of a candidate or excluded deployment carries the kind of evidence behind it
(recorded with the decision, from the capability's provenance in the registry):

| Evidence | Meaning | Registry provenance |
|---|---|---|
| probe | tested on this installation by a stored probe for the deployment's current fingerprint | `probe` |
| operator | declared in config (`backends[].models` or `deployments[]`) | `operator` |
| catalogue | the catalogue's model card; a claim, not a test | `source_claim` with a catalogue note |
| unknown | nothing known; an unknown capability never qualifies a deployment | `none`, or no value |
| runtime claim | the runtime's own metadata, such as the capabilities Ollama's `/api/show` lists | `source_claim` from the runtime |
| adapter | what the gateway's adapter for that runtime can carry, whatever the model can do | `adapter` |

The last two are named rather than folded into "catalogue" or "operator", so that a runtime's report or
an adapter limit is not presented as a model card or an operator's declaration.

Things the console states only when they are true:

* **Research trial counts** (searches executed, claims supported, joint score, age) appear only for a
  deployment with an [imported research measurement](routing.md#research-requests-routingresearch). They
  describe earlier trials the operator ran. ModelSaar does not check the citations of an answer, and the
  page says so next to the counts.
* **Structured tool calls** — for answers since this console was added, the decision record holds how the
  answer ended and how many tool calls it carried, with their function names (`response`; never arguments
  or content). The page reports exactly that; that a tool was called says nothing about what it returned
  or whether the answer used it correctly. For older records it says the fact was not recorded.
* Records written by older versions lack newer fields and are shown with what they have. An outcome the
  console has no description for is shown as recorded, under "Other". Per-deployment remedies, locality,
  capability evidence, the pin reason and the locality mode are recorded since WO 1.6; for older records
  each is shown as "not recorded", never inferred.

### Dry run

**Explain a request without sending it** routes a body (or a plain message, sent as a user message to
`auto`) and shows the explanation. A dry run sends nothing anywhere and keeps nothing:

* no model is called;
* no tokenizer endpoint is asked. A live request near a context limit asks the runtime to count the
  prompt; the dry run checks context on the gateway's own estimate and may therefore judge such a request
  differently;
* the optional classifier is not asked, so an ambiguous request keeps its deterministic task label;
* no session is identified, no pin is read or created;
* nothing is written to the decision log.

Whichever of these would have applied to a live request is listed under the result. (`modelsaar explain`
and `POST /admin/explain` are unchanged: they do ask the tokenizer and the classifier.)

### Privacy

The decision log holds routing metadata. Prompts, answers, tool arguments and tool results are not in it
and therefore not in the console. The pinning, locality and capability-evidence fields are policy
metadata about deployments, read from the registry and config, never from the request. Strings chosen by clients (model names, tool names) are shown as text.

## Settings

### Effective configuration

The configuration this process is running, defaults included, read-only. Values under `api_key`,
`password`, `secret`, `token` and `authorization` are replaced by "set — not shown". Every URL is shown
without credentials in its authority and without the values of its query string (parameter names stay,
and `{placeholder}` values of tool templates stay, since they are references). Names of environment
variables and paths of key files are not secrets and are shown.

### What can be changed

Only these, because the running gateway reads each of them on every request — so a change applies to new
requests at once, and no restart is ever needed for anything on this page:

| Setting | Values |
|---|---|
| `routing.default_profile` | `quality`, `balanced`, `fast` |
| `routing.replica_scheduling` | `off`, `least_loaded` |
| `routing.load.mode` | `off`, `observe`, `prefer` |
| `routing.load.max_quality_drop` | 0 to 1 |
| `routing.load.min_gain_ms` | 0 to 600,000 |
| `routing.load.allow_cold` | on, off |
| `routing.research.detect` | on, off |
| `routing.research.min_trials` | 1 to 100,000 |
| `routing.research.max_age_days` | 0.01 to 3,650 |
| `routing.research.override_session_pin` | on, off |
| `aliases.<existing alias>.profile` | `quality`, `balanced`, `fast` |

Nothing about access, keys, hosts, backends, locality, tools or lifecycle is editable here, and there is
no free-form YAML, file path or command. Everything else is changed in `config.yaml`, followed by a
restart. Requests already in flight finish under the old values.

### Preview, apply, undo

1. **Preview** validates the change against the allowlist and against the whole configuration model and
   shows now/after for each setting and what will behave differently. It writes nothing.
   Optionally give a **sample request**: it is routed twice, under the running and under the proposed
   settings, and both decisions are shown side by side. Both are dry runs (see above) on a separate copy
   of the configuration; the running configuration is not touched, and the sample is not stored.
2. **Apply** is a separate, explicit step. It is refused unless
   * the running configuration is still the one that was previewed (another admin's change in between
     gives a conflict, and the page reloads the current settings), and
   * `config.yaml` on disk is still the file the gateway started from (if it was edited by hand since,
     restart or restore it first).

   Applies are serialized: of two submitted at the same moment, one wins and the other gets the conflict.
3. Applying saves the previous file beside it as `config.yaml.bak-<time>` (readable by its owner only),
   writes the new `config.yaml` atomically with the permissions the file already had, and then switches
   the running configuration. If anything fails before the write, nothing is changed.
4. **Undo** sets the most recent change back, through the same checks. It is available while those
   settings still hold the values that change gave them.

Things to know:

* **Comments are not preserved.** The file is rewritten from its parsed content; the comments remain in
  the backup.
* A change that the file cannot express without altering something else is refused. Example: a
  `config.yaml` that does not state `aliases` runs on the built-in aliases; writing one alias's profile
  would state `aliases` and drop the others. Make that change by hand.
* Settings are read-only when the gateway was not started from a file, or the file or its folder is not
  writable by the gateway (a read-only mount). The page says which.
* The last 20 changes are kept in the state database with the time, the values and a short hash of the
  admin key that made them (not the key).

## Security model

* **Authentication**: the admin key in a header, for every data endpoint. The static page carries no data.
* **Cross-site requests**: there is no cookie to ride on. In addition, state-changing calls must be
  `application/json` (a cross-origin form cannot send that without a preflight, which is not answered),
  and a request the browser labels as cross-site (`Sec-Fetch-Site`) or with a foreign `Origin` is refused.
* **Content security policy**: `default-src 'none'`, scripts and styles from the same origin only, no
  inline script, no `eval`, no framing, no form submission to anywhere. The script builds the page with
  text nodes, never by parsing strings as HTML.
* **Bounded input**: request bodies are read incrementally and refused at their limit (64 KiB for apply
  and undo; `server.max_request_bytes` for a dry run or a preview that carries a sample).
* **No secrets out**: see *Effective configuration*. Validation messages name the location and the rule,
  not the offending value.

## What is checked

`tests/test_admin_console.py` (server) and `tests/test_admin_console_browser.py` (Chromium through
Playwright, with axe-core) cover the statements above; the browser tests run in the `console` CI job, and
the installed wheel's console is exercised on Linux, macOS and Windows runners by `scripts/wheel_e2e.py`
(page and assets, a settings preview, apply and undo). Not checked: browsers other than Chromium, screen
readers (axe finds rule violations, it does not replace one), and behaviour behind a reverse proxy that
rewrites `Origin` or `Host`.
