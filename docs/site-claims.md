# Site and README claims: evidence map

This file maps each factual claim on the website and in the README to its evidence. It was written for
work order WO 1.1 on branch `feat/phase-1-triage` at plan commit `a1cf9f6`. The source tree is identical to
`b5fa190` and, for `src/` and `tests/`, to the `v1.2.0` tag (`2dc41e7`).

## Rules used in this file

* **Status** takes exactly one of three values:
  * `fixture`: the evidence column names test node ids that passed in the validated local gate.
    * The gate ran at `b5fa190`: 790 passed, 32 skipped, 0 failed (`PLAN.md` §1).
    * It ran again for this order at `a1cf9f6` on macOS arm64 with CPython 3.12: ruff clean; 790 passed,
      32 skipped, 0 failed.
    * No cited node is among the 32 skipped tests: 19 Playwright, 7 isolation backend, 6 onnx.
  * `live`: the evidence column names a recorded run under `docs/live-runs/` that shows the claimed outcome.
    Live evidence supports only the version or commit it ran at.
    * A claim that names its date, version or commit is `live` when the run matches it.
    * A present-tense claim about the current release that names no version is NOT RUN when the only live
      evidence comes from an older version. The note names the older evidence.
  * `NOT RUN`: no passing fixture and no matching live record. This includes claims backed only by a CI job
    and claims with no evidence at all.
* **Notes** are secondary and never change the status. They use these forms:
  * `CI-only: <workflow>/<job>`
  * `no evidence`
  * `live at <version or commit>: <path>` (older or other-scope evidence)
* **One status per row.** A support-matrix row badged "fixture, live" has two rows here:
  * an `F…` row for the item, normally `fixture`;
  * an `FL…` row for the "live" badge, scoped as described above.
* **Page and anchor** give the rendered page with the source file and its anchor id, or the file and line.

### What is not inventoried as a claim

These sentences have no row of their own:

* Navigation and link text, such as docs-index entries, 404 links and "see X".
* The roadmap's proposed milestones and targets, which are plans rather than statements of fact.
* Calls to action, creator and licence boilerplate.
* Sentences that only describe where a file lives, such as "`examples/` has a systemd unit".
* Statements that already label themselves as untested or unmeasured, such as "WSL2 … has not been
  executed" or "other browsers and screen readers have not been tested". They already meet invariant 5.

Disclaimers that the product does not do something, such as "does not check citations", are inventoried.
They are NOT RUN where no test asserts them.

## Claim inventory

### Home (`/`, `site/content/home.html`, `site/components.py`)

| id | page and anchor | claim (paraphrased) | status | evidence | note |
|---|---|---|---|---|---|
| H01 | `/` #hero-title; `facts.STATUS`, `STABLE_TAG` | Stable release v1.2.0, published on PyPI, GHCR and the installer | NOT RUN | | no evidence of publication in the repo; tag `v1.2.0` exists locally at `2dc41e7`; checking PyPI or GHCR needs network (user decision); WO 1.4: the hero no longer states publication; it cites H01s |
| H02 | `/` #hero-title lede | One local address; each request goes to a model that can do the job | fixture | `tests/test_acceptance.py::test_tool_task_only_routes_to_tool_capable`, `tests/test_acceptance.py::test_image_preserved_and_routed_to_vision` | |
| H03 | `/` #hero-title lede | You can read the reason for each routing decision | fixture | `tests/test_admin_console.py::test_an_explanation_says_what_each_number_rests_on` | |
| H04 | `/` #demo | `modelsaar demo` runs simulated models and prints an address, keys and a console page | NOT RUN | | no evidence: no test node exercises `demo` |
| H05 | `/` #demo cmd-note | 1.2 sends short clips to a vision model and checks native video support | fixture | `tests/test_video_frames.py::test_named_alias_samples_only_video_and_reports_frames`, `tests/test_native_video_probe.py::test_probe_checks_native_video_order` | |
| H06 | `/` real-decision card (`components.real_decision`, `facts.PRODUCTION_EXAMPLE`) | A real Hermes research request: tied 1.0 scores, estimates decided, Qwen3.8 answered | NOT RUN | | no evidence: maintainer-supplied in `facts.py`, no run under `docs/live-runs/`; the mechanism is fixture-tested (H07) |
| H07 | `/` real-decision card | The research label comes from the user's words; on a quality tie, the estimates decide | fixture | `tests/test_research_routing.py::test_the_reported_prompt_in_a_hermes_shaped_request_is_a_research_request`, `tests/test_admin_console.py::test_equal_measured_quality_says_which_estimates_decided` | |
| H08 | `/` real-decision card | Tool results went back to the same model; the operator checked the RFC links | NOT RUN | | no evidence: no recorded run (see H06) |
| H09 | `/` #problem-title | Agent apps sent research to the coding model on the maintainer's gateway | NOT RUN | | no evidence: anecdote with no recorded run |
| H10 | `/` #problem-title | ModelSaar does not replace backends, ship models or need a GPU | NOT RUN | | no evidence: disclaimer; also README L39–40, L413–414 |
| H11 | `/` #auto-title step 1 | Reads tools, image, schema, context size and the task from the request | fixture | `tests/test_units.py::test_requirements_structural_signals`, `tests/test_acceptance.py::test_ambiguous_and_multilingual_classification` | |
| H12 | `/` #auto-title step 2 | Unknown never qualifies; nothing dropped; refusals name blockers and remedies | fixture | `tests/test_acceptance.py::test_strict_schema_routes_only_to_verified`, `tests/test_acceptance.py::test_no_eligible_model_structured_error`, `tests/test_acceptance.py::test_large_context_counts_everything_no_truncation`, `tests/test_review_regressions.py::test_unknown_context_length_is_a_hard_exclusion` | |
| H13 | `/` #auto-title step 3 | Ranking prefers local measurements; priors and estimates are labelled | fixture | `tests/test_admin_console.py::test_a_prior_is_never_labelled_as_a_measurement`, `tests/test_load_aware_routing.py::test_observe_mode_explains_and_never_changes_the_choice` | |
| H14 | `/` #auto-title step 4 | Request forwarded as sent; tool results and pinned conversations stay on their model | fixture | `tests/test_acceptance.py::test_tool_round_trip_affinity_without_session_id`, `tests/test_acceptance.py::test_session_affinity_header_and_stateless_default`, `tests/test_acceptance.py::test_image_preserved_and_routed_to_vision` | |
| H15 | `/` #auto-title step 5; FAQ "see why" | Request id on every response; the routing record holds no prompt or answer | fixture | `tests/test_acceptance.py::test_single_eligible_model_minimal_overhead`, `tests/test_acceptance.py::test_decision_log_has_no_prompt_content` | |
| H16 | `/` #auto-title step 5; FAQ | The Responses store is a separate feature, off by default | fixture | `tests/test_responses_store.py::test_disabled_by_default_everything_stateful_stays_refused` | |
| H17 | `/` #console-title | Dashboard shows health, the running build, recent traffic and deployments | fixture | `tests/test_admin_console.py::test_the_dashboard_reports_health_traffic_and_deployments_with_their_coverage`, `tests/test_admin_console.py::test_health_degrades_and_says_why`, `tests/test_admin_console.py::test_the_running_revision_is_only_claimed_when_it_can_be_proven` | |
| H18 | `/` #console-title | Requests & Logs explains each request and labels every number | fixture | `tests/test_admin_console.py::test_recent_requests_can_be_listed_filtered_paged_and_looked_up`, `tests/test_admin_console.py::test_an_explanation_says_what_each_number_rests_on` | |
| H19 | `/` #console-title | Settings show config without secrets; preview, sample, apply and undo | fixture | `tests/test_admin_console.py::test_settings_show_the_effective_configuration_without_secrets`, `tests/test_admin_console.py::test_a_preview_can_route_a_sample_under_both_configurations_without_touching_the_running_one`, `tests/test_admin_console.py::test_apply_persists_with_a_backup_takes_effect_at_once_and_can_be_undone` | |
| H20 | `/` #console-title | The console is metadata-only, needs the admin key and loads nothing external | fixture | `tests/test_admin_console.py::test_the_page_is_static_locked_down_and_carries_no_data`, `tests/test_admin_console.py::test_every_console_endpoint_needs_the_admin_key`, `tests/test_admin_console.py::test_nothing_the_user_typed_reaches_the_console` | |
| H21 | `/` #console-title | The key is kept in the browser tab and no cookie is set | NOT RUN | | browser test `test_admin_console_browser.py::test_the_key_lives_in_the_tab_and_travels_in_a_header_only` was skipped locally (Playwright); CI-only: ci.yml/console |
| H22 | `/` #walk-title | The walkthroughs are scripted from the three models of a recorded run | live | `docs/live-runs/2026-10-11-gx10-hardening` | the page labels them as not live inference |
| H23 | `/` #setup-title step 1; get-started #install-title | Installer: uv, pipx or own env; pinned uv fallback; no sudo; pins the release | NOT RUN | | CI-only: ci.yml/installer; live at `91f9e6c` for pipx/uv/pip --user: `docs/live-runs/2026-10-11-installer` (no uv-download fallback then) |
| H24 | `/` #setup-title step 1 | Windows installs with four PowerShell commands | NOT RUN | | CI-only: ci.yml/os-wheel; see platform matrix P07–P10 |
| H25 | `/` #setup-title step 2 | The installer has already run init, which found Ollama, wrote config and keys, listed models | NOT RUN | | CI-only: ci.yml/installer; live (stubbed package step, revision not recorded): `docs/live-runs/2026-10-12-installer-scenarios` |
| H26 | `/` #setup-title step 2; get-started #first-title | `init` discovers Ollama on loopback and writes a private config and keys | fixture | `tests/test_units.py::test_cli_init_discover_explain_doctor`, `tests/test_review_regressions.py::test_key_files_created_private` | |
| H27 | `/` #setup-title step 2; get-started #first-title | `init` refuses to overwrite an existing config | NOT RUN | | no test node; live 2026-10-12 with revision not recorded: `docs/live-runs/2026-10-12-installer-scenarios` |
| H28 | `/` #setup-title step 3; get-started #first-title | `modelsaar test` sends one `auto` request, prints model and request id, and checks identity first | fixture | `tests/test_correction_2026_10_12.py::test_r5_health_contract_identifies_a_real_gateway_and_test_reports_attribution`, `tests/test_correction_2026_10_12.py::test_r5_test_refuses_an_unrelated_listener_without_sending_the_key` | |
| H29 | `/` #setup-title; get-started #client-title | One `client-config` command per app prints its settings | fixture | `tests/test_units.py::test_client_config_generation_and_idempotent_apply` | |
| H30 | `/` #expert-title "Pin a build" | Pin with `pip install modelsaar==1.2.0`, the container image, or the tagged source | NOT RUN | | publication not verified (see H01) |
| H31 | `/` #expert-title "Any backend" | Ollama is discovered; other OpenAI-compatible servers need declared models | fixture | `tests/test_units.py::test_cli_init_discover_explain_doctor`, `tests/test_review_regressions.py::test_declared_models_keep_adapter_capabilities_and_exact_tokenize` | |
| H32 | `/` #expert-title "Verify models" | `probe --all` checks tools, JSON output and image input with short requests | fixture | `tests/test_units.py::test_probes_against_fake_backend` | |
| H32b | `/` #expert-title "Verify models" | `doctor` reports what is assumed or unknown about each model | NOT RUN | | no evidence: no cited node asserts doctor's assumed-context or unknown-capability output (see G14b) |
| H33 | `/` #expert-title "Your evidence" | Local measurements and imported research trials replace assumptions | fixture | `tests/test_operator_workflows.py::test_coverage_separates_measured_thin_prior_and_nothing`, `tests/test_research_routing.py::test_operator_imports_counts_and_checks_what_routing_uses` | |
| H34 | `/` #expert-title "Busy models" | Load-aware moves and time budgets are opt-in; the default only observes | fixture | `tests/test_load_aware_routing.py::test_default_configuration_observes_only`, `tests/test_load_aware_routing.py::test_prefer_moves_from_a_measurably_slow_deployment_within_the_quality_band`, `tests/test_load_aware_routing.py::test_alias_budget_and_request_hints` | |
| H35 | `/` #expert-title "Scripts" | Request id header, `decisions`, `explain` and the admin decision API | fixture | `tests/test_acceptance.py::test_single_eligible_model_minimal_overhead`, `tests/test_units.py::test_cli_init_discover_explain_doctor`, `tests/test_review_regressions.py::test_admin_decisions_limit_validation` | |
| H36 | `/` #expert-title "Privacy"; README L151–152 | Loopback only, generated keys, no prompt logging, no cloud models unless opted in | fixture | `tests/test_units.py::test_config_lan_guard_and_version`, `tests/test_review_regressions.py::test_key_files_created_private`, `tests/test_acceptance.py::test_decision_log_has_no_prompt_content`, `tests/test_acceptance.py::test_local_only_blocks_cloud_even_when_explicit` | |
| H37 | `/` #expert-title, FAQ; `/privacy/` #gw-title; README L151 | The gateway sends no telemetry | NOT RUN | | no evidence: no test asserts the absence of outbound calls |
| H38 | `/` #compat-title legend | Fixture suite runs locally for every site number and in CI on every push | NOT RUN | | CI-only: ci.yml/test; "every number on this site" is not shown by any record |
| H39 | `/` #evidence-title | Pass 1b: auto vs strongest model, the CI includes zero, latencies, zero violations | live | `docs/live-runs/2026-10-15-gx10-stage-b-pass1` | numbers read from `stage-b-pass1b.json` at build time |
| H40 | `/` #evidence-title | Two later runs matched the strongest model; routing overhead under 1 ms p95 | live | `docs/live-runs/2026-10-16-gx10-stage-b-pass2`, `docs/live-runs/2026-10-24-gx10-stage-c` | |
| H41 | `/` FAQ hardware | Ran on a MacBook Air against a GX10; a Linux container against a test backend | live | `docs/live-runs/2026-10-11-installer` | live at `91f9e6c` |
| H42 | `/` FAQ models; README L78–80 | No downloads when serving; allowlisted downloads are admin-only and off by default | fixture | `tests/test_model_pull.py::test_off_by_default_admin_only_and_never_from_inference` | |
| H43 | `/` FAQ internet; `/privacy/` | Remote media is never fetched | fixture | `tests/test_acceptance.py::test_remote_image_url_rejected_not_fetched`, `tests/test_review_regressions.py::test_any_non_data_image_url_is_external` | |
| H44 | `/` FAQ internet | Hosted tools contact only destinations the administrator approved | fixture | `tests/test_hosted_tools.py::test_argument_values_cannot_change_the_destination`, `tests/test_hosted_tools.py::test_a_request_cannot_supply_addresses_headers_or_unoffered_tool_kinds` | |
| H45 | `/` FAQ cloud | `local_only` excludes cloud-forwarded models even by name; `allow_remote` is an explicit opt-in | fixture | `tests/test_acceptance.py::test_local_only_blocks_cloud_even_when_explicit`, `tests/test_acceptance.py::test_allow_remote_is_explicit_opt_in` | |
| H46 | `/` FAQ one model | With one model, `auto` uses it whenever it qualifies | fixture | `tests/test_acceptance.py::test_single_eligible_model_minimal_overhead` | |
| H47 | `/` FAQ which models | Capabilities are probed; unknown never qualifies; priors are labelled | fixture | `tests/test_units.py::test_probes_against_fake_backend`, `tests/test_admin_console.py::test_a_prior_is_never_labelled_as_a_measurement` | |
| H48 | `/` FAQ quality | Records which model answered and whether there was a tool call | fixture | `tests/test_admin_console.py::test_research_counts_and_tool_calls_are_stated_only_when_they_exist` | |
| H49 | `/` FAQ quality; README L166–167; llms.txt L7 | Does not grade answers or check citations | NOT RUN | | no evidence: limitation disclaimer |
| H50 | `/` FAQ nothing qualifies | HTTP 422 per-deployment blockers; never truncated, dropped or weakened | fixture | `tests/test_acceptance.py::test_no_eligible_model_structured_error`, `tests/test_acceptance.py::test_large_context_counts_everything_no_truncation`, `tests/test_acceptance.py::test_unknown_request_fields_rejected_not_dropped` | |
| H51 | `/` FAQ update | Re-running the installer keeps config, keys and state | NOT RUN | | CI-only: ci.yml/installer; live at `31b8dc68` (0.2.0): `docs/live-runs/2026-12-05-gx10-0.2.0-canary` |
| H52 | `/` FAQ update; get-started #ops-title | `uninstall` removes only ModelSaar's own files | fixture | `tests/test_units.py::test_cli_uninstall_removes_only_own_files`, `tests/test_review_regressions.py::test_uninstall_preserves_foreign_files`, `tests/test_hardening_2026_10_11.py::test_uninstall_removes_only_owned_files_and_refuses_symlinks` | |
| H53 | `/` FAQ see why | Responses carry `X-ModelSaar-Request-Id` and `X-ModelSaar-Deployment` | fixture | `tests/test_acceptance.py::test_single_eligible_model_minimal_overhead` | |

### Get started (`/get-started/`, `site/content/get-started.html`)

| id | page and anchor | claim (paraphrased) | status | evidence | note |
|---|---|---|---|---|---|
| G01 | `/get-started/` #gs-title callout | The installer pins `2dc41e7`, the commit tagged v1.2.0 | NOT RUN | | no evidence: a static pin checked by `site/check_site.py`, which is not a test node and was not run in this order |
| G02 | `/get-started/` #gs-title callout | CI runs installer fresh, upgrade and rollback on two architectures, every commit | NOT RUN | | CI-only: ci.yml/installer |
| G03 | `/get-started/` #gs-title callout | PyPI `modelsaar==1.2.0` and the GHCR image are available | NOT RUN | | publication not verified (see H01) |
| G04 | `/get-started/` #gs-title callout | `MODELSAAR_REF=<previous commit>` takes you back | NOT RUN | | CI-only: ci.yml/installer |
| G05 | `/get-started/` #prereq-title | Any OpenAI-compatible server works with declared models (vLLM, llama.cpp, LM Studio) | fixture | `tests/test_review_regressions.py::test_declared_models_keep_adapter_capabilities_and_exact_tokenize`, `tests/test_tokenization_context.py::test_generic_server_without_metadata_still_needs_a_declared_context` | LM Studio is not exercised by name |
| G06 | `/get-started/` #prereq-title | Installer fallbacks: own venv, then a pinned checksum-verified uv; never sudo | NOT RUN | | CI-only: ci.yml/installer (`scripts/installer_fallback_tests.py`) |
| G07 | `/get-started/` #prereq-title | Runs on macOS, Linux and Windows; the shell installer covers macOS, Linux and WSL2 | NOT RUN | | see platform matrix P01–P12 |
| G08 | `/get-started/` #install-title | Installer steps: pinned archive, isolated env, link, init, temporary check, no overwrite | NOT RUN | | CI-only: ci.yml/installer; live with revision not recorded: `docs/live-runs/2026-10-12-installer-scenarios` |
| G09 | `/get-started/` #install-title | Installer options are environment variables (`MODELSAAR_ENDPOINT`, `_PORT`, `_NO_CHECK`, `_REF`) | NOT RUN | | CI-only: ci.yml/installer |
| G10 | `/get-started/` #windows | Four PowerShell commands install from PyPI, initialise and serve | NOT RUN | | CI-only: ci.yml/os-wheel; platform P07–P10 |
| G11 | `/get-started/` #manual | uv, pipx, pip and source installs each give the `modelsaar` command; nothing autostarts | NOT RUN | | no evidence at 1.2.0; live at `91f9e6c` for uv/pipx: `docs/live-runs/2026-10-11-installer` |
| G12 | `/get-started/` #container | Linux amd64/arm64 image; gateway only; loopback publish; keys printed | NOT RUN | | CI-only: ci.yml/container, ci.yml/container-arm64 |
| G13 | `/get-started/` #container | With a read-only config the console shows settings but cannot change them | fixture | `tests/test_admin_console.py::test_settings_are_read_only_when_they_could_not_be_saved_or_the_file_was_edited` | |
| G14 | `/get-started/` #first-title | `doctor` reports backend reachability and cloud-forwarded aliases | fixture | `tests/test_units.py::test_cli_init_discover_explain_doctor` | |
| G14b | `/get-started/` #first-title | `doctor` reports assumed context lengths and unknown capabilities, with a remedy each | NOT RUN | | no evidence: `test_discover_and_doctor_see_stored_probes` only asserts a probed capability is no longer reported unknown |
| G15 | `/get-started/` #first-title | Gateway stays on loopback unless LAN binding is explicitly allowed | fixture | `tests/test_units.py::test_config_lan_guard_and_version` | |
| G15b | `/get-started/` #first-title | `serve` listens on 127.0.0.1:8484 by default | NOT RUN | | no evidence: no cited node asserts the default host and port |
| G16 | `/get-started/` #first-title | `probe --all` checks stream, tools, schema and image through the running gateway | fixture | `tests/test_units.py::test_probes_against_fake_backend`, `tests/test_hardening_2026_10_11.py::test_cli_probe_coordinates_through_running_gateway`, `tests/test_hardening_2026_10_11.py::test_admin_probe_runs_under_gateway_admission` | |
| G17 | `/get-started/` #see-why | The admin key is required for the console | fixture | `tests/test_admin_console.py::test_every_console_endpoint_needs_the_admin_key`, `tests/test_acceptance.py::test_auth_required_and_admin_separated` | |
| G18 | `/get-started/` #see-why; README L105 | `modelsaar keys show --reveal` prints both keys | NOT RUN | | no evidence: no test node |
| G19 | `/get-started/` #first-title | A 422, a missing gateway and a port collision each give a clear message | fixture | `tests/test_acceptance.py::test_no_eligible_model_structured_error`, `tests/test_hardening_2026_10_11.py::test_cli_test_explains_missing_gateway`, `tests/test_correction_2026_10_12.py::test_r5_test_refuses_an_unrelated_listener_without_sending_the_key` | |
| G20 | `/get-started/` #client-title | Aliases `auto-fast`, `auto-code`, `auto-vision` or a concrete deployment id | fixture | `tests/test_acceptance.py::test_models_lists_only_advertisable_aliases_and_local_deployments`, `tests/test_acceptance.py::test_auto_code_alias_requires_code_tag` | |
| G21 | `/get-started/` #client-title | `--apply` merges with a backup and keeps file permissions | fixture | `tests/test_hardening_2026_10_11.py::test_apply_patch_preserves_mode_private_tmp_unique_backups`, `tests/test_units.py::test_client_config_generation_and_idempotent_apply` | |
| G22 | `/get-started/` #client-title callout | LAN binding needs `0.0.0.0` together with `allow_lan: true` | fixture | `tests/test_units.py::test_config_lan_guard_and_version` | |
| G23 | `/get-started/` #client-title callout | `client-config … --docker` prints the container address form | NOT RUN | | no evidence: no cited node asserts `--docker` |
| G24 | `/get-started/` #ops-title | Config changes need a restart; in-flight requests finish on the old config | NOT RUN | | no evidence |
| G25 | `/get-started/` #ops-title "Update" | The installer upgrades in place, validates first, keeps a rollback env and restarts the unit | NOT RUN | | CI-only: ci.yml/installer |
| G26 | `/get-started/` #ops-title "Update" | Evidence from an older evidence scheme is kept but not used | fixture | `tests/test_hardening_2026_10_11.py::test_evidence_scheme_versioning_invalidates_old_rows` | |
| G27 | `/get-started/` #ops-title "Troubleshoot" | `decisions --limit` and `explain` with requirement flags | fixture | `tests/test_units.py::test_cli_init_discover_explain_doctor` | |
| G28 | `/get-started/` #tested-title | Linux installer test: Ubuntu 24.04, PEP 668, unprivileged, fallbacks, outage exit 2 | NOT RUN | | CI-only: ci.yml/installer |
| G29 | `/get-started/` #tested-title | Installer and CLI were exercised with the package step stubbed | live | `docs/live-runs/2026-10-12-installer-scenarios` | dated history (2026-10-12) |
| G30 | `/get-started/` #tested-title | At `80276bb`: uv, pipx, pip --user on Linux x86_64; uv on macOS arm64 | live | `docs/live-runs/2026-10-11-installer` | the run README says its source is identical to `91f9e6c` |
| G31 | `/get-started/` #tested-title | The Windows wheel is checked on a native Windows runner | NOT RUN | | CI-only: ci.yml/os-wheel |

### How it works (`/how-it-works/`, `site/content/how-it-works.html`)

| id | page and anchor | claim (paraphrased) | status | evidence | note |
|---|---|---|---|---|---|
| W01 | #hiw-title lede | One process, a deterministic pipeline, and every outcome recorded | fixture | `tests/test_acceptance.py::test_single_eligible_model_minimal_overhead`, `tests/test_admin_console.py::test_pins_explicit_choices_and_refusals_are_explained_as_what_they_are` | the refused case is recorded and explained |
| W02 | #hiw-title figure | Downloads no model unless an administrator switched that on | fixture | `tests/test_model_pull.py::test_off_by_default_admin_only_and_never_from_inference` | |
| W03 | #plain-title 2; #filter-title | Health, locality, tools, images, context, alias and capacity filters; unknown is excluded | fixture | `tests/test_acceptance.py::test_strict_schema_routes_only_to_verified`, `tests/test_review_regressions.py::test_unknown_context_length_is_a_hard_exclusion`, `tests/test_acceptance.py::test_local_only_blocks_cloud_even_when_explicit`, `tests/test_acceptance.py::test_prompt_injection_cannot_change_routing` | |
| W04 | #plain-title 3; #rank-title | Measured success, else labelled priors; latency, load and switching costs | fixture | `tests/test_admin_console.py::test_a_prior_is_never_labelled_as_a_measurement`, `tests/test_admin_console.py::test_an_explanation_says_what_each_number_rests_on` | |
| W05 | #rank-title | Effectively tied candidates resolve to the lower-overhead one | NOT RUN | | no evidence: no cited node asserts the tie-break |
| W06 | #plain-title 4 | Body passes through except documented compatibility fields, which are recorded | fixture | `tests/test_client_compat_odysseus.py::test_odysseus_request_completes_and_backend_receives_only_supported_fields`, `tests/test_review_regressions.py::test_translation_notes_recorded` | |
| W07 | #req-title | Unknown part types and non-inline video get `400 unsupported_content_type` before dispatch | fixture | `tests/test_hardening_2026_10_11.py::test_unsupported_content_part_types_rejected_before_any_dispatch`, `tests/test_multimodal.py::test_inline_video_needs_a_declared_video_capability_on_a_path_that_documents_it` | |
| W08 | #req-title | Conservative token estimate (chars/3, 1 per CJK character, overheads) | fixture | `tests/test_review_regressions.py::test_cjk_token_estimate_is_conservative` | |
| W09 | #req-title | Optional classifier: bounded, falls back, local unless double opt-in, label only | fixture | `tests/test_acceptance.py::test_classifier_failures_fall_back_deterministically`, `tests/test_hardening_2026_10_11.py::test_classifier_requires_local_deployment_under_local_only` | |
| W10 | #filter-title | Evidence fingerprint: endpoint change invalidates it; load and unload do not | fixture | `tests/test_hardening_2026_10_11.py::test_endpoint_change_invalidates_stored_probe`, `tests/test_hardening_2026_10_11.py::test_load_unload_keeps_evidence`, `tests/test_acceptance.py::test_fingerprint_change_invalidates_probe_evidence` | |
| W11 | #filter-title | Only eligible deployments get tokenizer requests; exact counts on vLLM and llama.cpp | fixture | `tests/test_hardening_2026_10_11.py::test_local_only_sends_no_message_text_to_remote_tokenizer`, `tests/test_hardening_2026_10_11.py::test_exact_counts_only_for_policy_allowed_and_labelled_as_estimate`, `tests/test_tokenization_context.py::test_vllm_chat_template_count_is_exact_and_root_level`, `tests/test_tokenization_context.py::test_llamacpp_props_context_and_apply_template_count` | |
| W12 | #rank-title | Research requests can rank on imported search and citation trials | fixture | `tests/test_research_routing.py::test_a_research_request_goes_to_the_deployment_measured_to_search_and_cite` | |
| W13 | #rank-title | Aliases are advertised only when backed; a concrete id passes the same checks | fixture | `tests/test_acceptance.py::test_models_lists_only_advertisable_aliases_and_local_deployments`, `tests/test_acceptance.py::test_auto_code_alias_requires_code_tag` | |
| W14 | #cont-title Sessions | Session keys pin conversations per API key | fixture | `tests/test_acceptance.py::test_session_affinity_header_and_stateless_default`, `tests/test_acceptance.py::test_two_callers_same_session_key_do_not_mix`, `tests/test_units.py::test_affinity_scoped_per_caller_and_sources` | |
| W15 | #cont-title Tool round trips | The issuing deployment gets the tool result, otherwise `affinity_broken` | fixture | `tests/test_acceptance.py::test_tool_round_trip_refuses_cross_model_handover_when_pinned_unhealthy`, `tests/test_review_regressions.py::test_tool_round_trip_pins_to_latest_issuer` | |
| W16 | #cont-title Failover | Failover once, before first byte; never tool, pinned or reasoning turns; error frame after commit | fixture | `tests/test_acceptance.py::test_failover_before_commit_same_constraints`, `tests/test_acceptance.py::test_streaming_failover_before_first_byte`, `tests/test_acceptance.py::test_stream_failure_after_commit_terminates_without_switch`, `tests/test_hardening_2026_10_11.py::test_no_failover_for_tool_result_turn`, `tests/test_hardening_2026_10_11.py::test_no_failover_for_pinned_session` | |
| W17 | #cont-title Admission | Slots, bounded queues, uncertain holds, memory budget, validated-success circuits | fixture | `tests/test_acceptance.py::test_admission_limits_and_queue_rejection`, `tests/test_acceptance.py::test_client_disconnect_marks_uncertain_occupancy`, `tests/test_hardening_2026_10_11.py::test_pool_memory_budget_is_enforced_before_dispatch`, `tests/test_hardening_2026_10_11.py::test_circuit_opens_on_truncated_streams` | |
| W18 | #cont-title Completion contract | A non-completion 200 is `502 upstream_bad_response`; a stream must end properly | fixture | `tests/test_hardening_2026_10_11.py::test_html_200_is_a_typed_502_and_never_pins`, `tests/test_review_regressions.py::test_truncated_stream_is_reported_not_completed` | |
| W19 | #cont-title Probes | Probes run under admission; direct probing needs explicit acceptance | fixture | `tests/test_hardening_2026_10_11.py::test_admin_probe_runs_under_gateway_admission`, `tests/test_portability.py::test_an_unverifiable_port_blocks_offline_probing_unless_the_operator_accepts_it` | |
| W20 | #emb-title | Embedding identity contract; vector-space changes refused; violation is 502 | fixture | `tests/test_acceptance.py::test_embeddings_contract_no_incompatible_fallback`, `tests/test_hardening_2026_10_11.py::test_request_level_contract_changes_rejected`, `tests/test_hardening_2026_10_11.py::test_wrong_output_shape_is_a_contract_error`, `tests/test_hardening_2026_10_11.py::test_alias_never_interchanges_distinct_models_with_equal_dimensions` | |
| W21 | #rec-title | Every routed or refused request has a record with no prompt text; translation notes | fixture | `tests/test_acceptance.py::test_decision_log_has_no_prompt_content`, `tests/test_review_regressions.py::test_translation_notes_recorded` | |
| W22 | #rec-title | `X-ModelSaar-Profile` header; records kept in SQLite for a configurable number of days | NOT RUN | | no evidence: no cited node asserts the header or the retention |
| W23 | #api-title `GET /v1/models` | Aliases advertised only when backed, plus concrete deployment ids | fixture | `tests/test_acceptance.py::test_models_lists_only_advertisable_aliases_and_local_deployments` | |
| W24 | #api-title `/healthz`, `/readyz` | `/healthz` and `/readyz` answer 200 without a key | fixture | `tests/test_acceptance.py::test_auth_required_and_admin_separated` | |
| W24b | #api-title `/readyz` | Ready means at least one healthy deployment | NOT RUN | | no evidence: no test asserts a not-ready answer |
| W25 | #api-title admin routes | Admin routes need the admin key only | fixture | `tests/test_acceptance.py::test_auth_required_and_admin_separated` | |
| W26 | #api-title Responses/Messages | Supported from 0.2 as fail-closed translations | fixture | `tests/test_protocol_translations.py::test_responses_string_input_returns_a_stateless_response_object`, `tests/test_protocol_translations.py::test_messages_basic_with_x_api_key`, `tests/test_protocol_translations.py::test_messages_fail_closed_before_dispatch` | API inventory A06–A08p, A15–A16f |
| W27 | #api-title Responses/Messages | Exercised live on 2026-12-05 with plain SDK requests | live | `docs/live-runs/2026-12-05-gx10-0.2.0-canary` | live at 0.2.0 (`31b8dc68`), operator-reported |
| W28 | #api-title Responses/Messages | On the development gateway both protocols streamed a function call and used the result | live | `docs/live-runs/2026-12-05-gateway-capabilities` | live at development commit `b105a1ac` (before 0.3.0), llama.cpp |
| W29 | #api-title stored Responses | Off by default (400/501); real caller-scoped state with the opt-in store | fixture | `tests/test_responses_store.py::test_disabled_by_default_everything_stateful_stays_refused`, `tests/test_responses_store.py::test_store_is_caller_scoped_ttl_bound_and_streams_are_stored_complete` | API rows A09s–A13d |
| W30 | #api-title stored Responses | Live checks created, read, continued and deleted a stored response | NOT RUN | | no version stated; live at 0.2.0: `docs/live-runs/2026-12-05-gateway-capabilities`; WO 1.4: no longer on the page, replaced by W30v |
| W31 | #api-title decisions, guardrails, OCR, vote, feedback | Supported from 0.2 for deployments with the matching role or capability | fixture | `tests/test_decisions_endpoint.py::test_choice_question_answered_by_explicit_decision_model`, `tests/test_pipelines.py::test_guardrail_verdicts_are_a_separate_object`, `tests/test_pipelines.py::test_ocr_single_image_tasks`, `tests/test_ensembles.py::test_vote_majority_with_every_ballot_visible`, `tests/test_learning.py::test_only_metadata_is_stored_and_http_success_is_not_task_success` | |
| W32 | #api-title decisions, guardrails, OCR, vote, feedback | Real models exercised OCR, voting and feedback; decisions smoke on 2026-10-28 | live | `docs/live-runs/2026-12-05-gateway-capabilities`, `docs/live-runs/2026-10-28-decision-preview-smoke` | OCR, vote and feedback carry no version on the page; the decisions smoke is dated |
| W33 | #api-title audio, video, embeddings | Native Ollama image/audio embeddings on qualifying versions; video needs e.g. vLLM | fixture | `tests/test_ollama_native_embed.py::test_measured_version_is_the_gate`, `tests/test_ollama_native_embed.py::test_contract_capability_and_video_gates_hold`, `tests/test_multimodal.py::test_video_embedding_item_through_the_vllm_form` | |
| W34 | #api-title lifecycle, learning | Admin only; act only when configured | fixture | `tests/test_lifecycle.py::test_unmanaged_backend_is_never_touched`, `tests/test_learning.py::test_disabled_by_default_records_nothing` | |
| W35 | #api-title lifecycle, learning | Live checks exercised lease protection, unload, learning activation and rollback | NOT RUN | | no version stated; live at development commits: `docs/live-runs/2026-12-05-gateway-capabilities` |
| W36 | #api-title conversations, hosted tools | Available with explicit configuration; caller-scoped; per-key tool permissions | fixture | `tests/test_conversations.py::test_off_by_default_and_needs_the_response_store`, `tests/test_conversations.py::test_another_key_sees_nothing`, `tests/test_hosted_tools.py::test_off_by_default`, `tests/test_hosted_tools.py::test_a_key_only_gets_the_tools_it_is_allowed_and_cannot_tell_which_exist` | |
| W37 | #api-title legacy | Legacy `/v1/completions` and background Responses are unsupported | fixture | `tests/test_acceptance.py::test_unsupported_protocols_are_explicit`, `tests/test_protocol_translations.py::test_responses_stateful_and_hosted_features_refused_before_dispatch` | API rows A11b, A20 |
| W38 | #api-title Ollama fields; integrations #backends-title; README L324–328 | `logprobs` from Ollama 0.40.16; required/named tools, remote images, bias, n>1 refused | fixture | `tests/test_ollama_fields.py::test_logprobs_follow_the_measured_version_and_fall_back_conservatively`, `tests/test_ollama_fields.py::test_translation_sends_only_documented_fields`, `tests/test_ollama_fields.py::test_neutral_values_ask_for_nothing`, `tests/test_acceptance.py::test_tool_choice_required_rejected_on_ollama_path` | |

### Integrations (`/integrations/`, `site/content/integrations.html`)

| id | page and anchor | claim (paraphrased) | status | evidence | note |
|---|---|---|---|---|---|
| I01 | #int-title legend | Fixture tests are automated tests in CI against a fake backend | NOT RUN | | CI-only: ci.yml/test (the same suite also passed locally; see the rules) |
| I02 | #clients-title | Generated, documented configuration for Open WebUI, OpenCode V1/V2, OpenClaw, Hermes | fixture | `tests/test_units.py::test_client_config_generation_and_idempotent_apply` | |
| I03 | #clients-title OpenCode | `--apply` refuses to mix the V1 and V2 schemas | NOT RUN | | no evidence: no cited node asserts this |
| I04 | #clients-title Hermes | YAML merged with a backup; file permissions preserved | fixture | `tests/test_hardening_2026_10_11.py::test_apply_patch_preserves_mode_private_tmp_unique_backups` | |
| I05 | #backends-title Ollama | Native discovery; cloud `remote_model` excluded; conservative unloaded context | fixture | `tests/test_units.py::test_cli_init_discover_explain_doctor`, `tests/test_acceptance.py::test_local_only_blocks_cloud_even_when_explicit`, `tests/test_tokenization_context.py::test_ollama_default_stays_the_conservative_assumption` | |
| I06 | #backends-title Ollama | Run live with Ollama 0.32.13, 0.40.3, 0.40.5 and 0.40.16 on the stated dates | live | `docs/live-runs/2026-10-11-gx10`, `docs/live-runs/2026-10-15-gx10-stage-b-pass1`, `docs/live-runs/2026-10-16-gx10-stage-b-pass2`, `docs/live-runs/2026-12-05-gateway-capabilities` | dated |
| I07 | #backends-title Ollama | From 0.2, managed load/unload and `/api/ps` served context, exercised on real Ollama | live | `docs/live-runs/2026-12-05-gateway-capabilities` | live at 0.2.0 and development commits |
| I08 | #backends-title generic | Generic adapter: tokenizers, served context, llama-swap composition | fixture | `tests/test_tokenization_context.py::test_vllm_served_context_is_detected_without_a_declaration`, `tests/test_tokenization_context.py::test_llamacpp_props_context_and_apply_template_count`, `tests/test_lifecycle.py::test_llama_swap_residency_is_observed_and_unload_is_per_model` | |
| I09 | #backends-title generic | Live checks cover vLLM, llama.cpp and llama-swap | NOT RUN | | no version stated; live at development commits: `docs/live-runs/2026-12-05-gateway-capabilities` |
| I10 | #backends-title hosts | By default no load, unload or move; replica scheduling and lifecycle are opt-in | fixture | `tests/test_replica_scheduling.py::test_off_by_default_and_continuity_is_never_rescheduled`, `tests/test_lifecycle.py::test_unmanaged_backend_is_never_touched`, `tests/test_replica_scheduling.py::test_replicas_are_identified_by_identity_and_the_idle_host_is_chosen` | |
| I11 | #backends-title hosts | Mac and GX10 two-host replica test; managed load and leased unload on private Ollama | NOT RUN | | no version stated; live at development commits: `docs/live-runs/2026-12-05-gateway-capabilities` |
| I12 | #new02-title | Live on 2026-12-05 on the GX10: Responses and Messages via SDKs; continuation replay | live | `docs/live-runs/2026-12-05-gx10-0.2.0-canary` | live at 0.2.0, operator-reported |
| I13 | #new02-title | Hardware checks cover OCR, audio, embeddings, guardrail, voting and lifecycle | NOT RUN | | no version stated; live at 0.2.0 and development commits: `docs/live-runs/2026-12-05-gateway-capabilities` |
| I14 | #notyet-title | Legacy completions and background Responses give an explicit 501 / 400 | fixture | `tests/test_acceptance.py::test_unsupported_protocols_are_explicit`, `tests/test_protocol_translations.py::test_responses_stateful_and_hosted_features_refused_before_dispatch` | matches A20 and A11b |
| I15 | #notyet-title | Ollama video input and remote media fetching are unsupported | fixture | `tests/test_ollama_native_embed.py::test_contract_capability_and_video_gates_hold`, `tests/test_acceptance.py::test_remote_image_url_rejected_not_fetched` | |
| I16 | #notyet-title | Recent Ollama supports local image and audio embeddings through the native API | fixture | `tests/test_ollama_native_embed.py::test_mixed_text_image_audio_batch_is_one_native_request_in_one_space` | |

### Benchmarks (`/benchmarks/`, `site/content/benchmarks.html`)

| id | page and anchor | claim (paraphrased) | status | evidence | note |
|---|---|---|---|---|---|
| B01 | #bm-title | Three October runs: no established quality edge, lower latency, no violations | live | `docs/live-runs/2026-10-15-gx10-stage-b-pass1`, `docs/live-runs/2026-10-16-gx10-stage-b-pass2`, `docs/live-runs/2026-10-24-gx10-stage-c` | |
| B02 | #method-title | Policies: auto, fixed-strong/fast, rules, random, oracle | live | `docs/live-runs/2026-10-15-gx10-stage-b-pass1` | the report lists every policy; `tests/test_units.py::test_eval_simulated_small` asserts only auto and oracle |
| B03 | #method-title | 47 tasks split 15/32; executable scoring; code isolated or skipped; no LLM judge | live | `docs/live-runs/2026-10-15-gx10-stage-b-pass1` | the run report records `n_calib` and `n_test` |
| B04 | #method-title | Frozen contract: commit, scorer, temperature 0, budget, seed, classifier off | live | `docs/live-runs/2026-10-15-gx10-stage-b-pass1` | values read from the report |
| B05 | #pass1b-title | Accepted Pass 1b: deployments, calibration choices, a sleep-compromised attempt kept | live | `docs/live-runs/2026-10-15-gx10-stage-b-pass1` | |
| B06 | #pass2-title | Pass 2 cross-runtime; the added model was never selected | live | `docs/live-runs/2026-10-16-gx10-stage-b-pass2` | |
| B07 | #stagec-title | Stage C: auto picked fixed-strong on every task; muse-glimmer failed its vision probe | live | `docs/live-runs/2026-10-24-gx10-stage-c` | |
| B08 | #limits-title | Overhead p95 per run; deterministic label accuracy | live | `docs/live-runs/2026-10-15-gx10-stage-b-pass1`, `docs/live-runs/2026-10-16-gx10-stage-b-pass2`, `docs/live-runs/2026-10-24-gx10-stage-c` | |
| B09 | #limits-title | The classifier configuration failed its timeout criteria and is kept off | live | `docs/live-runs/2026-10-25-gx10-classifier-comparison` | |
| B10 | #limits-title | A paired output-budget study revisited the Pass 1b cases | live | `docs/live-runs/2026-12-05-reasoning-budget` | |
| B11 | #raw-title | Run folders hold reports, sanitised records and a MANIFEST; the aggregate matched all three | live | `docs/live-runs/2026-10-15-gx10-stage-b-pass1`, `docs/live-runs/2026-10-16-gx10-stage-b-pass2`, `docs/live-runs/2026-10-24-gx10-stage-c` | |
| B12 | #raw-title | `eval --save-measurements` with checkpoint and resume | fixture | `tests/test_correction_2026_10_12.py::test_r7_resume_requires_same_task_conditions_and_eligible_deployment`, `tests/test_operator_workflows.py::test_coverage_separates_measured_thin_prior_and_nothing` | |
| B13 | #raw-title | Earlier three-model run kept as history | live | `docs/live-runs/2026-10-11-gx10-hardening` | |

### Privacy (`/privacy/`, `site/content/privacy.html`)

| id | page and anchor | claim (paraphrased) | status | evidence | note |
|---|---|---|---|---|---|
| V01 | #gw-title | Loopback by default; records hold metadata only by default; prompt logging needs config | fixture | `tests/test_units.py::test_config_lan_guard_and_version`, `tests/test_acceptance.py::test_decision_log_has_no_prompt_content` | "no telemetry" is H37 |
| V02 | #gw-title | Stored Responses and Conversations keep content per key until expiry or deletion | fixture | `tests/test_responses_store.py::test_store_is_caller_scoped_ttl_bound_and_streams_are_stored_complete`, `tests/test_conversations.py::test_ttl_expiry_and_turn_lock_expiry` | |
| V03 | #gw-title | The learning system records task and outcome metadata | fixture | `tests/test_learning.py::test_only_metadata_is_stored_and_http_success_is_not_task_success` | |
| V04 | #gw-title | Hosted tools: approved endpoints; tool audits are metadata unless prompt logging is on | fixture | `tests/test_hosted_tools.py::test_audit_is_private_metadata_and_content_only_with_prompt_logging`, `tests/test_hosted_tools.py::test_argument_values_cannot_change_the_destination` | |
| V05 | #gw-title | `local_only`; tokenizer only after filters; classifier local unless double opt-in | fixture | `tests/test_acceptance.py::test_local_only_blocks_cloud_even_when_explicit`, `tests/test_hardening_2026_10_11.py::test_local_only_sends_no_message_text_to_remote_tokenizer`, `tests/test_hardening_2026_10_11.py::test_classifier_requires_local_deployment_under_local_only` | |
| V06 | #gw-title | Media must be inline `data:`; unknown types are rejected before dispatch | fixture | `tests/test_acceptance.py::test_remote_image_url_rejected_not_fetched`, `tests/test_hardening_2026_10_11.py::test_unsupported_content_part_types_rejected_before_any_dispatch` | |
| V07 | #gw-title | The gateway runs no model code; the evaluator uses a sandbox or skips | fixture | `tests/test_evaluation.py::test_sandbox_run_refuses_without_backend`, `tests/test_evaluation.py::test_sandbox_has_no_unsafe_opt_in`, `tests/test_operator_workflows.py::test_no_backend_means_skip_with_the_operators_own_command` | |
| V08 | #gw-title | Binding to a LAN address requires `allow_lan: true` | fixture | `tests/test_units.py::test_config_lan_guard_and_version` | |
| V09 | #gw-title | Records locality evidence (`locality_evidence`) and nothing more | NOT RUN | | no evidence: no cited node asserts the `locality_evidence` output |
| V10 | #site-title | Static site: no analytics, cookies, forms, third-party embeds; fonts self-served | NOT RUN | | no evidence: site checks are not test nodes; the live site is unverified |
| V11 | #site-title, #hosting | GitHub Pages hosting with access logs; Cloudflare DNS without proxy or analytics | NOT RUN | | no evidence |
| V12 | #site-title | `install.sh` downloads ModelSaar source from GitHub at a pinned commit | NOT RUN | | CI-only: ci.yml/installer |

### Roadmap, decision-model preview, docs index

| id | page and anchor | claim (paraphrased) | status | evidence | note |
|---|---|---|---|---|---|
| R01 | `/roadmap/` #rm-title | Available today in v1.2.0: routing, research trials and console explanations | fixture | `tests/test_research_routing.py::test_a_research_request_goes_to_the_deployment_measured_to_search_and_cite`, `tests/test_admin_console.py::test_an_explanation_says_what_each_number_rests_on` | |
| D01 | `/preview/decision-models/` #pv-title | Decisions endpoint and decision classifier are included in v1.2.0 | fixture | `tests/test_decisions_endpoint.py::test_choice_question_answered_by_explicit_decision_model`, `tests/test_decision_classifier.py::test_decision_mode_refines_the_task_label_from_probabilities` | |
| D02 | `/preview/decision-models/` #pv-title callout | Fixture-tested in CI; one three-request live smoke test succeeded on 2026-10-28 | live | `docs/live-runs/2026-10-28-decision-preview-smoke` | the fixture part is D01 |
| D03 | #what-title | `auto` picks resident decision models first; question limits; `502 decision_contract_violation` | fixture | `tests/test_decisions_endpoint.py::test_auto_selects_a_resident_decision_model_and_records_why`, `tests/test_decisions_endpoint.py::test_all_question_types_and_object_state`, `tests/test_decisions_endpoint.py::test_malformed_answers_are_a_contract_violation` | |
| D04 | #what-title | Classifier decision mode: only when ambiguous, falls back; the default is chat mode, off | fixture | `tests/test_decision_classifier.py::test_decision_mode_is_only_consulted_when_ambiguous`, `tests/test_decision_classifier.py::test_decision_mode_failures_fall_back_deterministically`, `tests/test_decision_classifier.py::test_default_mode_is_chat_and_unchanged` | |
| D05 | #prereq-title | Decision-role models never serve chat; a generic backend answers `501 unsupported_backend` | fixture | `tests/test_decision_classifier.py::test_decision_model_discovered_with_role_decision_and_excluded_from_chat`, `tests/test_decisions_endpoint.py::test_backend_without_a_decision_endpoint_is_refused_cleanly` | |
| D06 | #prereq-title | Request limits: 413 before reading or dispatch, 64 KiB text, unknown fields 400 | fixture | `tests/test_decisions_endpoint.py::test_declared_content_length_over_the_limit_is_refused_before_reading`, `tests/test_decisions_endpoint.py::test_chunked_body_over_the_limit_is_cut_off_at_the_limit`, `tests/test_decisions_endpoint.py::test_text_size_limit_and_non_json`, `tests/test_decisions_endpoint.py::test_upstream_whole_request_limit_is_checked_before_dispatch`, `tests/test_decisions_endpoint.py::test_invalid_requests_are_refused_with_the_field_named` | |
| D07 | #prereq-title | A role/mode mismatch is refused before any call | fixture | `tests/test_decision_classifier.py::test_role_mismatch_is_refused_before_any_call` | |
| D08 | #install-title | At the rc tag, `modelsaar --version` prints 0.1.0 | NOT RUN | | no evidence |
| D09 | #continuation-title | Replaying clients get 422 until continuation is probed or declared | fixture | `tests/test_continuation_probe.py::test_odysseus_history_routes_only_after_probe_or_override` | |
| D10 | #continuation-title | The same 422 is what the real-client Odysseus test produced | NOT RUN | | no evidence: owner-reported (`site/VALIDATION.md`), no record under `docs/live-runs/` |
| D11 | #continuation-live | One live run of the rc.2 continuation probe | live | `docs/live-runs/2026-10-29-rc2-continuation-probe` | dated history |
| D12 | #smoke-title | Smoke table and what it establishes | live | `docs/live-runs/2026-10-28-decision-preview-smoke` | |
| D13 | #not-title | The stable release is also on PyPI and the public container registry | NOT RUN | | publication not verified (see H01) |
| X01 | `/docs/` docs-index | "ModelSaar 1.2: route short videos through vision models and test native video" | fixture | `tests/test_video_frames.py::test_gateway_uses_vision_and_records_sample_count`, `tests/test_native_video_probe.py::test_probe_checks_native_video_order` | |

### Support matrix (`site/facts.py` `SUPPORT`, rendered on `/` #compat-title and `/integrations/`)

| id | page and anchor | claim (paraphrased) | status | evidence | note |
|---|---|---|---|---|---|
| F01 | facts.py:154 Interface | Chat Completions with SSE, `/v1/models`, `/healthz`, `/readyz` | fixture | `tests/test_acceptance.py::test_streaming_relay_contract`, `tests/test_acceptance.py::test_models_lists_only_advertisable_aliases_and_local_deployments`, `tests/test_acceptance.py::test_auth_required_and_admin_separated` | |
| FL01 | facts.py:154 "live" badge | Chat Completions verified live | NOT RUN | | no version on the row; live at 0.2.0: `docs/live-runs/2026-12-05-gx10-0.2.0-canary`; WO 1.4: the badge now cites FL01v |
| F01n | facts.py:154 note | Legacy `/v1/completions` returns an explicit 501 | fixture | `tests/test_acceptance.py::test_unsupported_protocols_are_explicit` | A20 |
| F02 | facts.py:155 Interface | Responses (stateless) and Messages as fail-closed translations | fixture | `tests/test_protocol_translations.py::test_responses_string_input_returns_a_stateless_response_object`, `tests/test_protocol_translations.py::test_messages_basic_with_x_api_key`, `tests/test_protocol_translations.py::test_messages_fail_closed_before_dispatch` | |
| FL02 | facts.py:155 note | Live on 2026-12-05 at v0.2.0: plain requests by HTTP and SDKs | live | `docs/live-runs/2026-12-05-gx10-0.2.0-canary` | live at 0.2.0, operator-reported |
| FL02b | facts.py:155 note | Development gateway streamed a function call and answered from the tool result | live | `docs/live-runs/2026-12-05-gateway-capabilities` | live at `b105a1ac`; the row says "development gateway" without the commit |
| F03 | facts.py:156 Interface | Stored Responses through the opt-in store | fixture | `tests/test_responses_store.py::test_store_retrieve_continue_and_delete` | |
| FL03 | facts.py:156 "live" badge | Stored create, retrieve, follow-up and delete passed on a GX10 | NOT RUN | | no version on the row; live at 0.2.0: `docs/live-runs/2026-12-05-gateway-capabilities` (the 0.2.0 canary README lists the store as fixture-only for that run); WO 1.4: the badge now cites FL03v |
| F04 | facts.py:157 Interface | Guardrails, OCR, vote, feedback, audio, inline video, media embeddings | fixture | `tests/test_pipelines.py::test_guardrail_verdicts_are_a_separate_object`, `tests/test_pipelines.py::test_ocr_single_image_tasks`, `tests/test_ensembles.py::test_vote_majority_with_every_ballot_visible`, `tests/test_multimodal.py::test_audio_request_routes_only_to_an_audio_capable_deployment`, `tests/test_multimodal.py::test_image_and_text_items_share_one_deployment_and_one_space` | |
| FL04 | facts.py:157 "live" badge | GLM-OCR, spoken number, two-model vote, feedback, native embeddings live | NOT RUN | | no version on the row; live at 0.2.0 and development commits: `docs/live-runs/2026-12-05-gateway-capabilities` |
| F05 | facts.py:158 Interface | `/v1/decisions` and the decision-model classifier (opt-in) | fixture | `tests/test_decisions_endpoint.py::test_choice_question_answered_by_explicit_decision_model`, `tests/test_decision_classifier.py::test_default_mode_is_chat_and_unchanged` | |
| FL05 | facts.py:158 note | Live: one three-request smoke test on 2026-10-28 | live | `docs/live-runs/2026-10-28-decision-preview-smoke` | |
| F06 | facts.py:159 Interface | `/v1/embeddings` with identity-anchored alias contracts | fixture | `tests/test_acceptance.py::test_embeddings_contract_no_incompatible_fallback`, `tests/test_hardening_2026_10_11.py::test_known_identical_replicas_share_an_alias` | |
| FL06 | facts.py:159 note | GX10 exposed a width mismatch; the development fix returned 768-D vectors | NOT RUN | | candidate commit not named on the row; the run README says the fix ran "on its candidate commit": `docs/live-runs/2026-12-05-gateway-capabilities` |
| F07 | facts.py:160 Backend | Ollama discovery and OpenAI-compatible inference | fixture | `tests/test_units.py::test_cli_init_discover_explain_doctor`, `tests/test_ollama_fields.py::test_translation_sends_only_documented_fields` | |
| FL07 | facts.py:160 "live" badge | GX10 discovery, serving, managed load, lease, unload; per-slot context | NOT RUN | | no version on the row; live at 0.1 era and development commits: `docs/live-runs/2026-10-11-gx10`, `docs/live-runs/2026-12-05-gateway-capabilities` |
| F08 | facts.py:161 Backend | Generic OpenAI-compatible server, tokenizers, served context, llama-swap | fixture | `tests/test_tokenization_context.py::test_vllm_chat_template_count_is_exact_and_root_level`, `tests/test_lifecycle.py::test_llama_swap_residency_is_observed_and_unload_is_per_model` | |
| FL08 | facts.py:161 "live" badge | vLLM and llama.cpp counts matched; llama-swap on-demand start and unload | NOT RUN | | no version on the row; live at development commits: `docs/live-runs/2026-12-05-gateway-capabilities` |
| F09 | facts.py:162–165 Client "docs" badge | Configuration documented and generated for Open WebUI, OpenClaw, OpenCode, Hermes | fixture | `tests/test_units.py::test_client_config_generation_and_idempotent_apply` | |
| FL09 | facts.py:162 Open WebUI "live" | Native knowledge-search tool turn during RC testing | NOT RUN | | no evidence: no record under `docs/live-runs/`; `docs/roadmap-matrix.md` L29 cites it without a run folder |
| FL10 | facts.py:163–165 OpenClaw, OpenCode V2, Hermes "live" | Real client file-tool turns returned the synthetic value | NOT RUN | | no version on the rows; live at a gateway based on `813abb1`: `docs/live-runs/2026-12-05-agent-clients` |
| F11 | facts.py:166 Client Odysseus | `session_id` and `cache_prompt` hints consumed by the gateway | fixture | `tests/test_client_compat_odysseus.py::test_odysseus_request_completes_and_backend_receives_only_supported_fields`, `tests/test_client_compat_odysseus.py::test_session_id_pins_follow_up_turns_per_caller` | |
| FL11 | facts.py:166 note | The operator ran a web-search turn and a reasoning follow-up on rc.1 | NOT RUN | | no evidence: no record under `docs/live-runs/` |
| F12 | facts.py:167 Behaviour | Tool continuation on the same deployment; session pinning headers | fixture | `tests/test_acceptance.py::test_tool_round_trip_affinity_without_session_id`, `tests/test_acceptance.py::test_session_affinity_header_and_stateless_default` | |
| FL12 | facts.py:167 note | Live: direct HTTP checks with `scripts/live_client_checks.py` | NOT RUN | | no version or run folder on the row |
| F13 | facts.py:168 Behaviour | Strict schema, image and context routing; unsupported media rejected before dispatch | fixture | `tests/test_acceptance.py::test_strict_schema_routes_only_to_verified`, `tests/test_acceptance.py::test_image_preserved_and_routed_to_vision`, `tests/test_acceptance.py::test_large_context_counts_everything_no_truncation`, `tests/test_hardening_2026_10_11.py::test_unsupported_content_part_types_rejected_before_any_dispatch` | |
| FL13 | facts.py:168 "live" badge | The same behaviour verified live | NOT RUN | | empty note, no version; live at 0.1 era: `docs/live-runs/2026-10-11-gx10` |
| F14 | facts.py:169 Behaviour | Pool memory budgets, uncertain holds, probes under admission | fixture | `tests/test_hardening_2026_10_11.py::test_pool_memory_budget_is_enforced_before_dispatch`, `tests/test_correction_2026_10_12.py::test_r2_assumed_residency_is_counted_then_reconciled_by_observation`, `tests/test_hardening_2026_10_11.py::test_timeout_holds_slot_uncertain_then_recovers`, `tests/test_hardening_2026_10_11.py::test_admin_probe_runs_under_gateway_admission` | |
| FL14 | facts.py:169 note | A private runtime test observed memory at two contexts | NOT RUN | | no version on the row; nearest record "Parallel Ollama context": `docs/live-runs/2026-12-05-gateway-capabilities` |
| F15 | facts.py:170 Behaviour | Opt-in cascades, voting, replica scheduling, learning with holdout, judge | fixture | `tests/test_cascade.py::test_truncated_first_answer_escalates_and_only_the_second_is_returned`, `tests/test_ensembles.py::test_vote_is_bounded_closed_and_needs_real_voters`, `tests/test_replica_scheduling.py::test_off_by_default_and_continuity_is_never_rescheduled`, `tests/test_learning.py::test_build_holdout_gate_activate_changes_ranking_and_rollback_restores_it`, `tests/test_judge.py::test_verdict_parsing_is_strict` | |
| FL15 | facts.py:170 note | Two-host routing, cascade, vote, judge, feedback activation and rollback ran live | NOT RUN | | no version on the row; live at 0.2.0 and development commits: `docs/live-runs/2026-12-05-gateway-capabilities` |
| F16 | facts.py:171 Platform | macOS arm64 and Linux x86_64 source install; Linux arm64 installer, upgrade, rollback | NOT RUN | | platform matrix P01–P06: live only at `91f9e6c` and `31b8dc68` (0.2.0); badged "live" without a version; WO 1.4: row replaced by the P01 and P07 rows, badged NOT RUN |
| F17 | facts.py:172 Platform | Native Linux, macOS, Windows: installed wheel, upgrade, full suite; native llama.cpp | NOT RUN | | CI-only: ci.yml/os-wheel, ci.yml/os-unit, native-inference.yml/local-chat; badged "fixture, live" (gap P07–P10); WO 1.4: row replaced by the P07 and P13 rows, badged NOT RUN |
| F18 | facts.py:173 Behaviour | Observed latency and wait per candidate; opt-in `prefer`; time budgets | fixture | `tests/test_load_aware_routing.py::test_observe_mode_explains_and_never_changes_the_choice`, `tests/test_load_aware_routing.py::test_wait_budget_bounds_the_queue_wait_exactly`, `tests/test_load_aware_routing.py::test_latency_budget_picks_the_best_ranked_candidate_estimated_to_meet_it` | |
| FL18 | facts.py:173 note | 0.3.0 returned 503 while the opt-in policy served on the Mac during contention | live | `docs/live-runs/2026-12-05-load-routing` | live at 0.3.0 versus candidate `52e8001` |
| F19 | facts.py:174 Behaviour | Research intent from the current user message; ranking on imported trials; English only | fixture | `tests/test_research_routing.py::test_explicit_research_or_sourcing_intent_is_recognised`, `tests/test_research_routing.py::test_only_the_current_user_message_counts`, `tests/test_research_routing.py::test_operator_imports_counts_and_checks_what_routing_uses` | |
| FL19 | facts.py:174 note | Live: one real Hermes Agent request on the maintainer's gateway | NOT RUN | | no evidence: no record under `docs/live-runs/` (see H06) |
| F20 | facts.py:175 Interface | Admin console: dashboard, explanations, allowlisted settings with preview, apply and undo | fixture | `tests/test_admin_console.py::test_the_dashboard_reports_health_traffic_and_deployments_with_their_coverage`, `tests/test_admin_console.py::test_only_allowlisted_settings_with_valid_values_are_accepted`, `tests/test_admin_console.py::test_apply_persists_with_a_backup_takes_effect_at_once_and_can_be_undone` | |
| F20n | facts.py:175 note | Chromium tests with accessibility checks; installed wheel console on three OS runners | NOT RUN | | browser tests skipped locally (Playwright); CI-only: ci.yml/console, ci.yml/os-wheel |
| F21 | facts.py:176 Platform | Docker Compose fresh-volume start, badged "fixture" | NOT RUN | | CI-only: ci.yml/container (`scripts/compose-smoke.sh`); not a test node |

### README (`README.md`)

| id | page and anchor | claim (paraphrased) | status | evidence | note |
|---|---|---|---|---|---|
| M01 | README L3–6 | One local address; a capable model; a readable reason | fixture | same as H02, H03: `tests/test_acceptance.py::test_tool_task_only_routes_to_tool_capable`, `tests/test_admin_console.py::test_an_explanation_says_what_each_number_rests_on` | |
| M02 | README L11–12, L84–98, L125 | `pip install modelsaar==1.2.0`; the `demo` command | NOT RUN | | publication not verified (H01); demo untested (H04) |
| M03 | README L20 | 1.2.0 on Linux, macOS and Windows | NOT RUN | | platform matrix P01–P12 |
| M04 | README L35–37 | The maintainer's misroute; 1.1 reads what the user asked for | fixture | `tests/test_research_routing.py::test_the_reported_prompt_in_a_hermes_shaped_request_is_a_research_request` | the anecdote itself is H09 (NOT RUN) |
| M05 | README L44–55 | The five `auto` steps (same as home) | fixture | `tests/test_units.py::test_requirements_structural_signals`, `tests/test_acceptance.py::test_no_eligible_model_structured_error`, `tests/test_acceptance.py::test_tool_round_trip_affinity_without_session_id`, `tests/test_acceptance.py::test_decision_log_has_no_prompt_content` | see H11–H16 |
| M06 | README L59–74 | One real request (Hermes, RFC titles, tie, `web_search`) | NOT RUN | | same as H06/H08 |
| M07 | README L104 | `modelsaar test` prints the model and request id | fixture | `tests/test_correction_2026_10_12.py::test_r5_health_contract_identifies_a_real_gateway_and_test_reports_attribution` | |
| M08 | README L108–115 | Console Requests & Logs; `client-config` commands | fixture | `tests/test_admin_console.py::test_recent_requests_can_be_listed_filtered_paged_and_looked_up`, `tests/test_units.py::test_client_config_generation_and_idempotent_apply` | |
| M09 | README L117–119 | The guided installer upgrades an existing environment | NOT RUN | | CI-only: ci.yml/installer |
| M10 | README L128–132 | Probes incl. continuation; measurements and research import; `prefer`; settings without restart | fixture | `tests/test_units.py::test_probes_against_fake_backend`, `tests/test_continuation_probe.py::test_odysseus_history_routes_only_after_probe_or_override`, `tests/test_research_routing.py::test_operator_imports_counts_and_checks_what_routing_uses`, `tests/test_admin_console.py::test_apply_persists_with_a_backup_takes_effect_at_once_and_can_be_undone` | |
| M11 | README L136–149 | Container images for linux/amd64 and linux/arm64 | NOT RUN | | CI-only: ci.yml/container, ci.yml/container-arm64 |
| M12 | README L151–152 | Reaches only the backend addresses you configure | fixture | `tests/test_acceptance.py::test_backend_host_allowlist_enforced` | the other defaults are H36; telemetry is H37 |
| M13 | README L153–154 | Five runtime dependencies; no Docker, Redis, database or classifier required | NOT RUN | | no evidence: no test asserts the dependency set |
| M14 | README L158–159 | Every claim names its evidence | NOT RUN | | contradicted by the gaps below |
| M15 | README L160–161 | Every push, three OS: installed wheel end to end, upgrade, browser console | NOT RUN | | CI-only: ci.yml/os-wheel, ci.yml/console |
| M16 | README L162 | Runs on real hardware are dated in the verification report and live runs | live | `docs/live-runs` | index of dated runs |
| M17 | README L163–165 | Three small runs: routing matched the strongest model within uncertainty | live | `docs/live-runs/2026-10-15-gx10-stage-b-pass1`, `docs/live-runs/2026-10-16-gx10-stage-b-pass2`, `docs/live-runs/2026-10-24-gx10-stage-c` | |
| M18 | README L184–194 | Alias table; advertised only when backed; a concrete id passes the same checks | fixture | `tests/test_acceptance.py::test_models_lists_only_advertisable_aliases_and_local_deployments`, `tests/test_acceptance.py::test_auto_code_alias_requires_code_tag` | |
| M19 | README L198–211 | Requirements, hard filters, classifier incl. decision mode, ranking, record | fixture | `tests/test_units.py::test_requirements_structural_signals`, `tests/test_decision_classifier.py::test_decision_mode_refines_the_task_label_from_probabilities`, `tests/test_acceptance.py::test_decision_log_has_no_prompt_content` | |
| M20 | README L233–235 | Legend: L means the owner's GX10 on 2026-10-11 | NOT RUN | | contradicted: L rows cite runs from 2026-10-28 to 2026-12-06 |
| M21 | README L239 | F: models, chat (incl. SSE), embeddings, health | fixture | `tests/test_acceptance.py::test_streaming_relay_contract`, `tests/test_acceptance.py::test_embeddings_contract_no_incompatible_fallback`, `tests/test_acceptance.py::test_auth_required_and_admin_separated` | |
| M22 | README L240 | Decisions: F | fixture | `tests/test_decisions_endpoint.py::test_choice_question_answered_by_explicit_decision_model` | |
| M22L | README L240 | Decisions: L, two real decision models answered the smoke test | live | `docs/live-runs/2026-10-28-decision-preview-smoke` | |
| M23 | README L241 | Ollama adapter: F | fixture | `tests/test_units.py::test_cli_init_discover_explain_doctor`, `tests/test_acceptance.py::test_local_only_blocks_cloud_even_when_explicit` | |
| M23L | README L241 | Ollama adapter: L, Ollama 0.32.13 on a GX10, eight models, 2026-10-11 | live | `docs/live-runs/2026-10-11-gx10` | dated |
| M24 | README L242 | Generic adapter: F | fixture | `tests/test_tokenization_context.py::test_vllm_chat_template_count_is_exact_and_root_level` | |
| M24L | README L242 | Generic adapter: L for llama.cpp and vLLM discovery, tokenization and chat | NOT RUN | | no date on the row and the legend dates L to 2026-10-11; live at development commits: `docs/live-runs/2026-12-05-gateway-capabilities` |
| M25 | README L243–247 | Tool round trips, failover, admission, probes, contracts, privacy, continuity: F | fixture | `tests/test_acceptance.py::test_streaming_interleaved_tool_deltas`, `tests/test_acceptance.py::test_failover_before_commit_same_constraints`, `tests/test_acceptance.py::test_admission_limits_and_queue_rejection`, `tests/test_hardening_2026_10_11.py::test_local_only_sends_no_message_text_to_remote_tokenizer`, `tests/test_hardening_2026_10_11.py::test_no_failover_for_pinned_session` | |
| M26 | README L248 | Clients: L for recorded tool turns in Open WebUI, OpenCode V2, OpenClaw, Hermes | NOT RUN | | no date or version; OpenCode/OpenClaw/Hermes live at a gateway based on `813abb1`: `docs/live-runs/2026-12-05-agent-clients`; no Open WebUI record |
| M27 | README L249 | Several real deployments routed by `auto` | live | `docs/live-runs/2026-10-11-gx10` | links the verification report; dated 2026-10-11 by the legend |
| M28 | README L250 | Historical 2026-10-11 evaluation: auto 0.875 vs 0.906 | live | `docs/live-runs/2026-10-11-gx10` | |
| M28b | README L250 | A rerun "is recorded … when complete" | NOT RUN | | stale: the reruns are complete (B01) |
| M29 | README L251 | Responses and Messages: F | fixture | `tests/test_protocol_translations.py::test_responses_tool_round_trip_keeps_ids_and_affinity`, `tests/test_protocol_translations.py::test_messages_tool_use_round_trip` | |
| M29S | README L251 | S: official SDKs against simulated models | live | `docs/live-runs/2026-12-04-roadmap/protocol-sdk-check.txt` | live at 0.2.0 (simulated models) |
| M29L | README L251 | L: SDKs and real-model requests during the 0.2.0 release checks | live | `docs/live-runs/2026-12-05-gx10-0.2.0-canary` | live at 0.2.0 |
| M30 | README L252 | MP4 frame sampling: frame count in the response and decision | fixture | `tests/test_video_frames.py::test_gateway_uses_vision_and_records_sample_count` | |
| M30L | README L252 | Reversed clips returned the matching colours on a GX10 vision model | NOT RUN | | no version on the row; live at development commits: `docs/live-runs/2026-12-05-gateway-capabilities` ("Explicit video frame sampling") |
| M31 | README L253 | Store, vote, ensembles, OCR layout, inline video, replica scheduling: F | fixture | `tests/test_responses_store.py::test_store_retrieve_continue_and_delete`, `tests/test_ensembles.py::test_guardrail_ensemble_policies_and_quorum`, `tests/test_ocr_layout.py::test_layout_regions_are_cropped_recognised_in_order_and_labelled`, `tests/test_replica_scheduling.py::test_replicas_are_identified_by_identity_and_the_idle_host_is_chosen` | |
| M31L | README L253 | L for store, vote, replicas, vLLM video, layout trials | NOT RUN | | no version on the row; live at 0.2.0 and development commits: `docs/live-runs/2026-12-05-gateway-capabilities` |
| M32 | README L254 | Guardrails, OCR, audio, media embeddings: F | fixture | `tests/test_pipelines.py::test_guardrail_never_guesses_and_never_substitutes`, `tests/test_pipelines.py::test_ocr_regions_are_recognised_in_order`, `tests/test_multimodal.py::test_audio_probe_is_protocol_acceptance_and_joins_the_default_set_selectively` | |
| M32L | README L254 | L: GLM-OCR, WAV, distinct vectors, vLLM video vector, 0.3.0 embeddings, Granite controls | NOT RUN | | version scoping mixed on the row; records at 0.2.0, 0.3.0 and development commits: `docs/live-runs/2026-12-05-gateway-capabilities` |
| M33 | README L255 | Exact token counts and served context: F | fixture | `tests/test_tokenization_context.py::test_llamacpp_props_context_and_apply_template_count`, `tests/test_tokenization_context.py::test_vllm_served_context_is_detected_without_a_declaration` | |
| M33L | README L255 | L: llama.cpp per-slot context and counts; vLLM 2,048 tokens and matched usage | NOT RUN | | no version on the row; live at development commits: `docs/live-runs/2026-12-05-gateway-capabilities` |
| M34 | README L256 | Managed lifecycle and llama-swap: F | fixture | `tests/test_lifecycle.py::test_lease_blocks_unload_until_released_or_expired`, `tests/test_lifecycle.py::test_llama_swap_residency_is_observed_and_unload_is_per_model` | |
| M34L | README L256 | L: Ollama load, protected unload; llama-swap v279 | NOT RUN | | no version on the row; live at development commits: `docs/live-runs/2026-12-05-gateway-capabilities` |
| M35 | README L257 | Cascades, learning, judge: F | fixture | `tests/test_cascade.py::test_invalid_json_escalates_within_the_same_hard_filters`, `tests/test_learning.py::test_policy_that_does_not_beat_the_baseline_cannot_be_activated`, `tests/test_judge.py::test_judge_report_discloses_identity_bias_cost_and_its_own_reliability` | |
| M35L | README L257 | Cascades and learning have a two-host hardware run | NOT RUN | | the cited `docs/live-runs/2026-12-05-load-routing` covers load-aware routing, not cascades or learning (mismatch) |
| M36 | README L258 | Latency and wait estimates, `prefer`, budgets: F and a two-host run | fixture | `tests/test_load_aware_routing.py::test_prefer_avoids_queueing_behind_a_busy_deployment` | live at 0.3.0 vs `52e8001`: `docs/live-runs/2026-12-05-load-routing` |
| M37 | README L259 | Installed wheel, full suite and real llama.cpp inference on three native OS | NOT RUN | | CI-only: ci.yml/os-wheel, ci.yml/os-unit, native-inference.yml/local-chat |
| M38 | README L260 | Research: F | fixture | `tests/test_research_routing.py::test_a_research_request_goes_to_the_deployment_measured_to_search_and_cite` | |
| M38L | README L260 | Research: L for one real Hermes request | NOT RUN | | no evidence (see H06) |
| M39 | README L261 | Console: F | fixture | `tests/test_admin_console.py::test_every_console_endpoint_needs_the_admin_key` | |
| M39S | README L261 | Chromium accessibility tests; installed wheel console on three OS (S) | NOT RUN | | Playwright skipped locally; CI-only: ci.yml/console, ci.yml/os-wheel |
| M40 | README L267 | Latency estimates learn from completed requests; a wait budget bounds waiting | fixture | `tests/test_load_aware_routing.py::test_serving_latency_is_measured_from_real_dispatches`, `tests/test_load_aware_routing.py::test_wait_budget_bounds_the_queue_wait_exactly` | |
| M41 | README L269–275 | 4096 fallback; declared and observed sources; a lower served value wins | fixture | `tests/test_tokenization_context.py::test_ollama_default_stays_the_conservative_assumption`, `tests/test_tokenization_context.py::test_ollama_declared_backend_default_context`, `tests/test_tokenization_context.py::test_operator_declaration_wins_and_mismatch_is_visible` | |
| M42 | README L277–283 | Exact counts on vLLM and llama.cpp; Ollama estimate; `token_estimate` probe only raises | fixture | `tests/test_tokenization_context.py::test_vllm_chat_template_count_is_exact_and_root_level`, `tests/test_token_calibration.py::test_factor_only_raises_is_bounded_and_is_tied_to_the_estimate_parameters`, `tests/test_token_calibration.py::test_probe_measures_and_router_raises_only_the_dense_deployment` | |
| M42L | README L278–279 | Real llama.cpp counts matched `prompt_tokens` (hardware checks, 2026-12-05) | live | `docs/live-runs/2026-12-05-gateway-capabilities` | dated |
| M43 | README L285–291 | Memory budgets from runtime reports; non-resident counted at max(estimate, observation) | fixture | `tests/test_memory_evidence.py::test_resident_model_is_counted_at_the_observation_in_both_directions`, `tests/test_memory_evidence.py::test_units_follow_the_pool_kind` | |
| M44 | README L293–301 | Observe by default; `prefer`; budgets; filters never traded; bound requests stay | fixture | `tests/test_load_aware_routing.py::test_default_configuration_observes_only`, `tests/test_load_aware_routing.py::test_capability_privacy_and_residency_are_not_overridden`, `tests/test_load_aware_routing.py::test_pinned_sessions_tool_round_trips_and_explicit_deployments_stay_put` | |
| M45 | README L303–311 | Research recognition, mixed requests, fingerprint-bound fresh trials, priors | fixture | `tests/test_research_routing.py::test_a_mixed_request_stays_a_coding_request_and_lists_research_as_one_part`, `tests/test_research_routing.py::test_stale_thin_incomplete_and_replaced_model_measurements_are_not_ranked_on` | |
| M46 | README L313–315 | Console: metadata only, allowlist, rewrites config with a backup, read cap with notice | fixture | `tests/test_admin_console.py::test_only_allowlisted_settings_with_valid_values_are_accepted`, `tests/test_admin_console.py::test_apply_persists_with_a_backup_takes_effect_at_once_and_can_be_undone`, `tests/test_admin_console.py::test_nothing_the_user_typed_reaches_the_console` | the 5,000-record figure is not asserted by a cited node |
| M47 | README L316 | The console page is tested in Chromium | NOT RUN | | Playwright skipped locally; CI-only: ci.yml/console |
| M48 | README L319–322 | Three OS checked on every push, incl. upgrade from the previous release | NOT RUN | | CI-only: ci.yml/os-wheel |
| M49 | README L330 | On llama.cpp, required/named tools and a single-token bias verified on real requests | NOT RUN | | no version on the row; live at development commits: `docs/live-runs/2026-12-05-gateway-capabilities` |
| M50 | README L330 | "Development builds" support multiple choices; two alternatives completed | fixture | `tests/test_chat_choices.py::test_multiple_choices_need_an_enabled_path_and_the_requested_number_of_replies`, `tests/test_chat_choices.py::test_batch_envelope_checks_each_choice_and_accepts_out_of_order_indices` | live at development (PR #34): `docs/live-runs/2026-12-05-gateway-capabilities`; "development builds" may be stale wording |
| M51 | README L333–342 | Dated 2026-12-05 real-model checks of the 0.2 features | live | `docs/live-runs/2026-12-05-gateway-capabilities`, `docs/live-runs/2026-12-05-gx10-0.2.0-canary` | dated; the video, layout and Granite items are at development commits |
| M52 | README L346–349 | Code tasks only in bwrap, Docker or opt-in sandbox-exec, else skipped; `sandbox check` | fixture | `tests/test_evaluation.py::test_sandbox_run_refuses_without_backend`, `tests/test_operator_workflows.py::test_no_backend_means_skip_with_the_operators_own_command` | |
| M53 | README L351–354 | Measurements replace priors per fingerprint; `measurements` command | fixture | `tests/test_operator_workflows.py::test_measurements_command_runs_without_inference`, `tests/test_operator_workflows.py::test_coverage_separates_measured_thin_prior_and_nothing` | |
| M54 | README L356–361 | 0.3.0 features fixture-tested (except ONNX) | fixture | `tests/test_ollama_native_embed.py::test_mixed_text_image_audio_batch_is_one_native_request_in_one_space`, `tests/test_auto_evict.py::test_the_least_recently_used_idle_model_is_unloaded_and_the_request_is_served`, `tests/test_conversations.py::test_create_append_respond_list_delete`, `tests/test_layout_builtin.py::test_title_then_columns_in_reading_order`, `tests/test_model_pull.py::test_an_allow_listed_pull_appears_in_discovery_at_the_pinned_digest`, `tests/test_cluster_placement.py::test_placement_prefers_feasible_resident_replica_and_validates_schema` | free-text ensemble: `tests/test_free_text_ensemble.py::test_no_judge_available_is_a_424_with_the_candidates` |
| M54b | README L359 | The pinned ONNX detector is fixture-tested | NOT RUN | | the 6 `tests/test_layout_onnx.py` tests were skipped locally (no `onnx` module) |
| M55 | README L363–365 | Hosted tools: off by default, catalogue, per-key allowlists, limits, audit | fixture | `tests/test_hosted_tools.py::test_off_by_default`, `tests/test_hosted_tools.py::test_a_key_only_gets_the_tools_it_is_allowed_and_cannot_tell_which_exist`, `tests/test_hosted_tools.py::test_step_and_call_limits_end_as_incomplete`, `tests/test_hosted_tools.py::test_audit_is_private_metadata_and_content_only_with_prompt_logging` | |
| M55L | README L366 | Live: a real model used all three tool types; SDK streamed a file search | NOT RUN | | no version on the row; live: `docs/live-runs/2026-12-05-gateway-capabilities` ("Hosted tools through the Responses API") |
| M56 | README L368–370 | Not built: code interpreter, shell, computer use, image generation, web search | fixture | `tests/test_protocol_translations.py::test_responses_stateful_and_hosted_features_refused_before_dispatch`, `tests/test_protocol_translations.py::test_messages_fail_closed_before_dispatch` | refusal of those tool types |
| M57 | README L372–375 | By design: no remote media, silent substitution, unrequested load/evict/download; declared tool endpoints only | fixture | `tests/test_acceptance.py::test_remote_image_url_rejected_not_fetched`, `tests/test_pipelines.py::test_ocr_refuses_fetching_bad_media_and_substitution`, `tests/test_auto_evict.py::test_eviction_is_a_second_opt_in`, `tests/test_model_pull.py::test_off_by_default_admin_only_and_never_from_inference`, `tests/test_hosted_tools.py::test_argument_values_cannot_change_the_destination` | |
| M57b | README L373–374 | Never runs model code on the host; never executes arbitrary commands | NOT RUN | | no evidence beyond the evaluator sandbox (V07) |
| M58 | README L388–389 | All 0.2 additions are additive or opt-in; a 0.1 configuration runs unchanged | NOT RUN | | no evidence: no test loads a 0.1 configuration |
| M59 | README L393 | The stable installer includes the decisions API and opt-in classifier | fixture | `tests/test_decisions_endpoint.py::test_choice_question_answered_by_explicit_decision_model`, `tests/test_decision_classifier.py::test_default_mode_is_chat_and_unchanged` | the installer pin itself is G01 |

### llms.txt, site validation record, release notes, platforms, roadmap

| id | page and anchor | claim (paraphrased) | status | evidence | note |
|---|---|---|---|---|---|
| L01 | `site/static/llms.txt` L5 | Stable v1.2.0 via installer, PyPI and the container registry; tagged commit | NOT RUN | | see H01 |
| L02 | llms.txt L5 | Endpoints listed; routes on requirements, evidence, locality, health, capacity; no downloads | fixture | `tests/test_acceptance.py::test_streaming_relay_contract`, `tests/test_protocol_translations.py::test_responses_string_input_returns_a_stateless_response_object`, `tests/test_protocol_translations.py::test_messages_basic_with_x_api_key`, `tests/test_model_pull.py::test_off_by_default_admin_only_and_never_from_inference` | |
| L03 | llms.txt L5 | Never executes a client's tools | fixture | `tests/test_hosted_tools.py::test_caller_executed_tools_are_preserved_and_hosted_items_replay_statelessly` | |
| L04 | llms.txt L7 | 1.2 adds video aliases and a probe; console; research ranking | fixture | `tests/test_video_frames.py::test_named_alias_samples_only_video_and_reports_frames`, `tests/test_native_video_probe.py::test_probe_checks_native_video_order`, `tests/test_research_routing.py::test_operator_imports_counts_and_checks_what_routing_uses` | |
| L05 | llms.txt L17 | Roadmap page: "Priorities after 1.1" | NOT RUN | | stale: the current release is 1.2.0 |
| L06 | llms.txt L24 | Platforms page: what is checked on each OS on every push | NOT RUN | | CI-only: ci.yml/os-wheel, ci.yml/os-unit |
| S01 | `site/VALIDATION.md` L8 | The build produces 26 pages | NOT RUN | | stale: the 2026-12-06 record says 47 pages (`docs/live-runs/2026-12-06-zimaos-clients`); not a test node |
| S02 | VALIDATION.md L9–15 | check_site, browser, Lighthouse and no-JS checks pass | NOT RUN | | dated site checks, not test nodes; not run in this order |
| S03 | VALIDATION.md L16 | Installer transcripts at the previous pin `80276bb` | live | `docs/live-runs/2026-10-11-installer` | dated |
| S04 | VALIDATION.md L17 | Installer-to-first-use scenarios 10/10 | live | `docs/live-runs/2026-10-12-installer-scenarios` | dated |
| S05 | VALIDATION.md L20 | Live since 2026-10-13; latest publication `7b5a5a2`, installer pin `cf56cdd` | NOT RUN | | stale: the pin is now `2dc41e7`; the live site is unverified (WO 1.4) |
| S06 | VALIDATION.md L28 | Every number on the site is read from `eval-live.json` at build time | NOT RUN | | stale: numbers come from the `LIVE_RUNS` reports in `facts.py` |
| N01 | `docs/releases/v1.2.0.md` L3, L16 | Inline MP4 sampled to ordered frames for vision; 8 MiB, 15 s limits; audio dropped | fixture | `tests/test_video_frames.py::test_decoder_returns_ordered_first_and_last_stills`, `tests/test_video_frames.py::test_disabled_duration_bytes_and_malformed_video_refused`, `tests/test_video_frames.py::test_named_alias_samples_only_video_and_reports_frames` | |
| N02 | v1.2.0.md L16 | Header `X-ModelSaar-Video-Frames` reports the sample count | NOT RUN | | no evidence: no cited node asserts the header by name |
| N03 | v1.2.0.md L7 | `pip install 'modelsaar[video-frames]==1.2.0'` | NOT RUN | | publication not verified (H01) |
| N04 | v1.2.0.md L20, L24 | The `video_in` probe records support; inconclusive keeps evidence; covered by automated tests | fixture | `tests/test_native_video_probe.py::test_probe_checks_native_video_order`, `tests/test_native_video_probe.py::test_inconclusive_video_probe_preserves_existing_evidence`, `tests/test_native_video_probe.py::test_native_video_probe_skips_ollama_inference` | |
| N05 | v1.2.0.md L24 | On a GX10 the named alias routed an MP4 to Qwen3.8; three scenes in order | NOT RUN | | the alias ran on an unrecorded candidate commit; production was 1.1.0: `docs/live-runs/2026-12-06-zimaos-clients` |
| N06 | v1.2.0.md L24 | Inline speech routed to Gemma; Odysseus and Hermes attachment results | NOT RUN | | live at 1.1.0 only: `docs/live-runs/2026-12-06-zimaos-clients`; the 1.2.0 notes present it as 1.2.0 verification |
| N07 | v1.2.0.md L28 | 1.1 configurations work with 1.2; rollback by removing `sample_video_frames` | NOT RUN | | no evidence |
| Q01 | `docs/platforms.md` L3–5 | Runs on Linux, macOS and Windows with Python 3.10–3.13 | NOT RUN | | platform matrix; CI-only for Windows and for 3.10/3.13 |
| Q02 | platforms.md L7–35 | CI jobs and what `os-wheel` drives on each OS | NOT RUN | | CI-only: ci.yml/test, os-unit, os-wheel, installer, container |
| Q03 | platforms.md L42 | Key files 0600 and folder 0700; `doctor` warns on wider | fixture | `tests/test_review_regressions.py::test_key_files_created_private` | the Windows ACL half is self-labelled as not verified |
| Q04 | platforms.md L43–44, L45–46, L52 | Port-free check, wildcard bind, narrow console code pages, clock tick | fixture | `tests/test_portability.py::test_a_free_port_is_recognised_without_waiting_for_a_refusal`, `tests/test_portability.py::test_neither_a_timeout_nor_a_refusal_proves_the_port_free`, `tests/test_portability.py::test_a_wildcard_bind_address_is_never_used_as_a_destination`, `tests/test_portability.py::test_printing_never_ends_a_command_on_a_narrow_console_code_page`, `tests/test_portability.py::test_the_last_tick_before_a_deadline_counts_as_the_deadline` | fixture on macOS; Windows behaviour is simulated |
| Q05 | platforms.md L59 | Native inference workflow on Windows x64, macOS arm64, Linux x64 | NOT RUN | | CI-only: native-inference.yml/local-chat |
| Y01 | `docs/roadmap.md` L3 | "Current release: 1.1.0" | NOT RUN | | wrong: the current release is 1.2.0 (`site/facts.py`, tag `v1.2.0`) |


### Supplemental rows (added in WO 1.4; not part of the WO 1.1 inventory)

WO 1.4 added these rows for statements it wrote or found with no WO 1.1 row. Each states its own evidence, which was
checked in WO 1.4 against the cited test node or live record. A row with none is NOT RUN. `site/claims.json`
marks them `"origin": "WO 1.4 supplemental"`; the WO 1.13 rows below are `"origin": "WO 1.13 supplemental"`;
every other row is `"origin": "WO 1.1"`.

| id | where | claim | status | evidence | note |
|---|---|---|---|---|---|
| H01s | `/` #hero-title status line; `/get-started/` status callout; `facts.STABLE_TAG` | Current release 1.2.0, stated the same way in the package, the site facts, the roadmap and the release notes | fixture | `tests/test_release_facts.py::test_pyproject_version_matches_package_version`, `tests/test_release_facts.py::test_site_pypi_version_matches_the_roadmap_current_release`, `tests/test_release_facts.py::test_release_notes_exist_for_the_site_pypi_version`, `tests/test_release_facts.py::test_site_stable_tag_is_the_pypi_version` | the release's identity only, not its publication (H01) |
| W30v | #api-title stored Responses | Creating, reading, continuing and deleting a stored response ran live on the 0.2.0 application source | live | `docs/live-runs/2026-12-05-gateway-capabilities` | the versioned wording that replaces W30 on the page |
| FL01v | facts.py:154 "live" badge | Plain and streamed chat ran live at v0.2.0 | live | `docs/live-runs/2026-12-05-gx10-0.2.0-canary` | the row's note now names the version |
| FL03v | facts.py:156 "live" badge | Stored create, retrieve, follow-up and delete ran live on the 0.2.0 application source | live | `docs/live-runs/2026-12-05-gateway-capabilities` | the row's note now names the version |
| Q06 | platforms.md table: home directory | Home is `~/.modelsaar`, on Windows `%USERPROFILE%\.modelsaar`, or `MODELSAAR_HOME` | NOT RUN | | no test asserts the default location |
| Q07 | platforms.md table: stopping `serve`; `os-wheel` step 4 | Ctrl+C or `SIGTERM`; Ctrl+C, Ctrl+Break or `CTRL_BREAK_EVENT` on Windows | NOT RUN | | CI-only (ci.yml/os-wheel) |
| Q08 | platforms.md table: running as a service | systemd and launchd examples ship; no Windows unit | NOT RUN | | no test exercises a unit file |
| Q09 | platforms.md table: container image | On Windows the image runs through Docker Desktop (Linux containers) | NOT RUN | | no run; the images themselves are M11 |
| Q10 | platforms.md table: isolated code execution | The macOS opt-in native backend and Docker-only isolation on Windows | NOT RUN | | the skip-without-backend rule is fixture (M52); isolation tests were skipped on the macOS run (P03) and Windows has no run |
| Q11 | platforms.md: line endings | LF checkout via `.gitattributes`; evaluator files pinned by checksum; scripts under bash on Windows | NOT RUN | | no test node |
| Q12 | platforms.md "What has not been checked" | Other runtime and OS combinations, Windows ACLs and service operation, other platforms, Python 3.11 | NOT RUN | | stated gaps |
| Q13 | platforms.md table: the Windows column | Windows behaviour of key-file access, port refusal timing, console code pages and the clock | NOT RUN | | no Windows run is recorded (P13–P16); the tests simulate these conditions (Q04) |
| R02p | `/roadmap/` portable checks | Planned, not built: a portable check of chat, streaming and tool workflows after a model, engine or context change, and real inference coverage per OS published separately from installation checks | NOT RUN | | a plan; nothing built |
| E01 | docs/protocols.md "What the translations do not establish" | Beyond protocol acceptance (model behaviour, per-client compatibility) nothing is established | NOT RUN | | a stated limit |
| E02 | docs/clients/hermes.md, openclaw.md, opencode.md | Responses or Messages through each agent client | NOT RUN | | no run with any agent client |
| E03 | docs/clients/ guides | Client-side settings taken from each client's own documentation (transports, menus, config keys, URL handling) | NOT RUN | | the "docs" evidence kind: documented, not run |
| E04 | docs/clients/odysseus.md | Model discovery worked unchanged in Odysseus | NOT RUN | | owner-reported; no record under `docs/live-runs/` |

### Supplemental rows (added in WO 1.13; Phase 1 onboarding docs)

WO 1.13 registered the Phase 1 statements in `docs/installation.md` and `docs/release.md`: trust loopback
(WO 1.8, WO 1.9), the unpublished packaging templates (WO 1.10, WO 1.11) and the draft release job (WO 1.12).
Each sentence carries its id as a `<!-- claim: ID -->` comment. A row with no test node is NOT RUN, and the
sentence says so.

| id | where | claim | status | evidence | note |
|---|---|---|---|---|---|
| T01 | installation.md "Trust loopback": setting and refusals | `security.trust_loopback` is off by default and is refused unless the host is exactly 127.0.0.1, `allow_lan` is off and no container marker is present; `serve --trust-loopback` applies it for one run only; `serve` still requires both key files and warns while it is on | fixture | `tests/test_trust_loopback.py::test_trust_loopback_defaults_to_false_everywhere`, `tests/test_trust_loopback.py::test_trust_loopback_refuses_every_host_but_127_0_0_1`, `tests/test_trust_loopback.py::test_trust_loopback_refuses_allow_lan`, `tests/test_trust_loopback.py::test_trust_loopback_refuses_each_container_marker`, `tests/test_trust_loopback.py::test_trust_loopback_override_is_for_this_run_only`, `tests/test_trust_loopback.py::test_trust_loopback_serve_still_requires_the_key_files`, `tests/test_trust_loopback.py::test_trust_loopback_serve_warns_once_and_binds_127_0_0_1` |  |
| T02 | installation.md "Trust loopback": who is accepted | With the setting on, a request from the TCP peer 127.0.0.1 with no credential header is accepted; a wrong key stays 401, other peers need a key, forwarding headers gain no trust, and the admin API and cluster jobs still need their keys | fixture | `tests/test_trust_loopback_authentication.py::test_trust_loopback_authentication_rule_needs_the_setting_the_peer_and_no_credential`, `tests/test_trust_loopback_authentication.py::test_trust_loopback_authentication_keyless_chat_from_127_0_0_1_is_served_and_recorded`, `tests/test_trust_loopback_authentication.py::test_trust_loopback_authentication_same_keyless_request_with_the_setting_off_is_401`, `tests/test_trust_loopback_authentication.py::test_trust_loopback_authentication_a_wrong_credential_from_loopback_stays_401`, `tests/test_trust_loopback_authentication.py::test_trust_loopback_authentication_forged_forwarding_headers_gain_no_trust`, `tests/test_trust_loopback_authentication.py::test_trust_loopback_authentication_real_loopback_peer_stays_the_tcp_peer`, `tests/test_trust_loopback_authentication.py::test_trust_loopback_authentication_admin_routes_still_need_the_admin_key`, `tests/test_trust_loopback_authentication.py::test_trust_loopback_authentication_cluster_jobs_still_need_a_key` |  |
| T03 | installation.md "Trust loopback": records and shared identity | Decisions for such requests record the caller `loopback-trusted`, without prompt text; every keyless local client is the same caller: it can read the stored responses and conversations another keyless client created and delete those responses, and a keyed caller cannot see them | fixture | `tests/test_trust_loopback_authentication.py::test_trust_loopback_authentication_every_routed_endpoint_records_the_caller`, `tests/test_trust_loopback_authentication.py::test_trust_loopback_authentication_refused_routing_records_the_caller`, `tests/test_trust_loopback_authentication.py::test_trust_loopback_authentication_server_fallback_records_carry_the_caller`, `tests/test_trust_loopback_authentication.py::test_trust_loopback_authentication_keyless_callers_share_one_identity` |  |
| T04 | installation.md "Trust loopback": tunnel and proxy caveat | A local tunnel or reverse proxy connects from 127.0.0.1, so the remote clients it forwards would be accepted without a key | NOT RUN |  | no run with a tunnel or proxy; the peer rule itself is T02 |
| T05 | installation.md and release.md "Packaging templates": Homebrew | An unpublished Homebrew formula template renders with fixture values, and its renderer refuses malformed or credential-bearing input | fixture | `tests/test_packaging_templates.py::test_the_rendered_formula_is_complete_and_names_the_package_version`, `tests/test_packaging_templates.py::test_the_test_block_runs_modelsaar_version`, `tests/test_packaging_templates.py::test_malformed_inputs_are_refused`, `tests/test_packaging_templates.py::test_urls_with_user_info_are_refused_without_echoing_it` |  |
| T06 | installation.md and release.md "Packaging templates": Homebrew checks | A rendered formula passes `brew audit`, installs and passes `brew test`; ModelSaar is in a tap | NOT RUN |  | no tap; no brew command was run |
| T07 | installation.md and release.md "Packaging templates": winget | Unpublished winget manifest templates (schema 1.6.0) render and parse as YAML, and their renderer refuses malformed input and never overwrites a file | fixture | `tests/test_packaging_templates.py::test_the_three_winget_manifests_render_and_parse_as_yaml`, `tests/test_packaging_templates.py::test_the_winget_manifests_carry_their_required_keys`, `tests/test_packaging_templates.py::test_malformed_winget_inputs_are_refused`, `tests/test_packaging_templates.py::test_existing_manifests_are_never_overwritten` |  |
| T08 | installation.md and release.md "Packaging templates": winget checks | A rendered manifest passes `winget validate` and installs; a Windows installer (MSI, MSIX or portable EXE) exists | NOT RUN |  | no Windows host, no winget, and ModelSaar produces no Windows installer |
| T09 | release.md stable-release step 5: the `github-release` job | `release.yml` defines a `github-release` job that, after `build` on a stable tag only, writes `SHA256SUMS` and creates a draft release from `docs/releases/<tag>.md`, with `contents: write` only; the other jobs are unchanged | fixture | `tests/test_workflows.py::test_github_release_needs_only_build_and_may_only_write_contents`, `tests/test_workflows.py::test_github_release_writes_sha256sums_at_the_root_over_dist`, `tests/test_workflows.py::test_github_release_creates_only_a_draft_with_the_tag_notes`, `tests/test_workflows.py::test_github_release_runs_no_publishing_or_pushing_command`, `tests/test_workflows.py::test_the_existing_release_jobs_are_byte_identical_to_b5fa190` |  |
| T10 | release.md stable-release step 5: the job's run | The job has run and created a draft release; a release that already exists for the tag makes it fail without overwriting anything | NOT RUN |  | the workflow has not run on GitHub |

### Supplemental rows (added in WO 2.10; Phase 2 evaluation docs)

WO 2.10 registered the Phase 2 statements in `docs/evaluation-suite2.md` and `docs/evaluation.md` (WO 2.5a, 2.7, 2.8
and 2.9 sections). Each
sentence carries its id as a `<!-- claim: ID -->` comment. Every fixture row is simulated evidence only (fake
loopback backends); no row rests on a live run. The two NOT RUN rows say so in their sentences.

| id | where | claim | status | evidence | note |
|---|---|---|---|---|---|
| EV01 | evaluation-suite2.md intro; "Phase 2 claims" | Suite 2 has six strata of 60 tasks, 360 in all, 30 calib and 30 test each, from template families disjoint between splits, and every file passes the schema validator | fixture | `tests/test_suite2_schema.py::test_all_six_stratum_files_exist_and_meet_the_count_rule`, `tests/test_suite2_schema.py::test_every_real_suite2_file_is_valid`, `tests/test_suite2_generation.py::test_each_stratum_has_sixty_tasks_thirty_per_split_in_six_families_of_ten`, `tests/test_suite2_generation.py::test_template_families_are_disjoint_between_splits_and_ids_are_unique` |  |
| EV02 | evaluation-suite2.md "Phase 2 claims" | `scripts/gen_suite2.py` regenerates every suite 2 file byte for byte; `--check` writes nothing and names a missing or differing file | fixture | `tests/test_suite2_generation.py::test_the_generator_is_deterministic_and_matches_the_files_on_disk`, `tests/test_suite2_generation.py::test_check_passes_on_the_committed_files_and_prints_their_sha256`, `tests/test_suite2_generation.py::test_check_fails_naming_a_drifted_or_missing_file_and_writes_nothing` |  |
| EV03 | evaluation-suite2.md intro, "Generated files", "Commands", "Phase 2 claims"; evaluation.md WO 2.9 `--suite` bullet | `modelsaar eval --suite suite2` runs the six files in a fixed order, `--limit` keeps the first tasks in that order, `--suite` with `--tasks` is refused, and the conditions carry the suite's file hashes | fixture | `tests/test_eval_report.py::test_suite_limit_keeps_the_first_tasks_in_suite_file_order`, `tests/test_eval_report.py::test_suite_and_tasks_together_are_refused`, `tests/test_eval_report.py::test_suite2_markdown_and_html_are_byte_identical_across_two_same_seed_runs` |  |
| EV04 | evaluation-suite2.md "Phase 2 claims" | A tool follow-up's second turn stays on the deployment that made the call (`failover_allowed` false); a broken pin gives HTTP 422 and fails the task, as does an answer from another deployment | fixture | `tests/test_suite2_coding_with_tools.py::test_every_tool_follow_up_is_pinned_to_its_turn_1_deployment_through_the_harness`, `tests/test_suite2_coding_with_tools.py::test_the_harness_fails_a_follow_up_whose_pin_breaks_with_422`, `tests/test_suite2_coding_with_tools.py::test_the_harness_fails_a_follow_up_answered_by_another_deployment_even_when_the_text_scores` |  |
| EV05 | evaluation-suite2.md "Phase 2 claims" | A suite 2 task needing tools, an image, a strict schema or more context than any deployment offers gets HTTP 422 with blockers and is never sent; unknown never qualifies | fixture | `tests/test_suite2_coding_with_tools.py::test_a_tool_task_without_a_tool_capable_deployment_gets_422_with_blockers_and_is_never_sent`, `tests/test_suite2_vision.py::test_every_vision_task_without_a_vision_capable_deployment_gets_422_and_is_never_sent`, `tests/test_suite2_vision.py::test_every_vision_task_with_vision_unknown_gets_422_because_unknown_never_qualifies`, `tests/test_suite2_generation.py::test_every_strict_task_without_a_schema_capable_deployment_gets_422_and_never_a_schema_free_answer`, `tests/test_suite2_long_context.py::test_every_64k_task_without_a_large_enough_deployment_gets_422_with_context_blockers_and_is_never_sent` |  |
| EV06 | evaluation-suite2.md "Phase 2 claims"; evaluation.md "Record details are value-free" (WO 2.5a) | Evaluation records, checkpoints, reports and log lines hold no task or answer text; details are value-free and a prompt canary appears in none of them | fixture | `tests/test_eval_record_privacy.py::test_no_task_or_answer_text_reaches_records_checkpoints_reports_or_logs`, `tests/test_suite2_coding_with_tools.py::test_no_tool_task_records_prompt_tool_result_argument_values_or_answer_text`, `tests/test_suite2_vision.py::test_no_vision_task_records_prompt_image_data_or_answer_values`, `tests/test_suite2_long_context.py::test_no_long_context_task_records_document_question_or_answer_values`, `tests/test_eval_report.py::test_canary_in_a_task_prompt_is_absent_from_reports_json_and_records` |  |
| EV07 | evaluation-suite2.md "Phase 2 claims" | Research has 48 answerable and 12 unanswerable tasks; a score needs the answer and its source, abstention counts only where nothing answers, all 60 run on loopback only, and outcomes keep separate denominators | fixture | `tests/test_suite2_research.py::test_research_has_sixty_tasks_in_six_families_with_eight_answerable_and_two_unanswerable_each`, `tests/test_suite2_research.py::test_the_scorer_needs_both_the_answer_and_the_passage_and_abstention_only_where_nothing_answers`, `tests/test_suite2_research.py::test_all_sixty_tasks_run_on_loopback_only_with_the_fixture_passages`, `tests/test_suite2_research.py::test_research_outcomes_report_each_group_with_its_own_denominators` |  |
| EV08 | evaluation-suite2.md "Phase 2 claims"; evaluation.md WO 2.9 evidence (skipped `code_exec` tasks) | A `code_exec` task without an isolation backend is skipped, never run, and kept out of every denominator | fixture | `tests/test_suite2_coding_with_tools.py::test_code_exec_without_an_isolation_backend_is_skipped_never_run_and_counted_as_skipped`, `tests/test_eval_record_privacy.py::test_skipped_code_tasks_keep_the_sandbox_reason_and_nothing_else` |  |
| EV09 | evaluation-suite2.md "Phase 2 claims"; evaluation.md intro and "Statistics (WO 2.7)": methods and "Unchanged" | Statistics: seeded percentile bootstrap (10,000 resamples, seed 7), paired differences, strata pooled with stated weights, a Wilson violation interval; existing numbers unchanged | fixture | `tests/test_eval_stats.py::test_the_default_is_ten_thousand_resamples_at_95_percent`, `tests/test_eval_stats.py::test_the_interval_is_deterministic_under_a_seed`, `tests/test_eval_stats.py::test_the_paired_difference_keeps_task_pairs`, `tests/test_eval_stats.py::test_pooled_strata_state_their_weights_and_default_to_the_overall_mean`, `tests/test_eval_stats.py::test_the_violation_rate_has_its_own_wilson_interval`, `tests/test_eval_stats.py::test_the_report_adds_per_stratum_and_pooled_statistics_and_keeps_existing_numbers` |  |
| EV10 | evaluation-suite2.md "Phase 2 claims"; evaluation.md "Strongest single-model baseline (WO 2.8)": selection, labels, no test tuning, simulated config hash | The strongest single-model baseline is chosen on calib only; a difference from auto is called only when its 95% interval excludes 0; no weight is tuned on test; the simulated config SHA-256 identifies the fixture config | fixture | `tests/test_suite2_baseline.py::test_the_baseline_comes_from_calibration_even_when_the_test_split_favours_another_model`, `tests/test_suite2_baseline.py::test_a_difference_is_called_only_when_the_ci_excludes_zero`, `tests/test_suite2_baseline.py::test_the_tuning_record_states_no_test_tuning_and_catches_a_config_change_during_the_test_split`, `tests/test_suite2_baseline.py::test_simulated_mode_records_a_deterministic_config_sha256_for_the_fixture_inputs` |  |
| EV11 | evaluation-suite2.md "Phase 2 claims"; evaluation.md "Reproducible Markdown and HTML report (WO 2.9)": report flags, determinism, auto caveat, content | The Markdown and HTML reports are self-contained, hold task ids and scores only, name what they leave out, and were byte-identical for two same-seed simulated suite 2 runs | fixture | `tests/test_eval_report.py::test_suite2_markdown_and_html_are_byte_identical_across_two_same_seed_runs`, `tests/test_eval_report.py::test_html_is_self_contained`, `tests/test_eval_report.py::test_excluded_policies_and_values_are_stated_and_absent_from_the_tables`, `tests/test_eval_report.py::test_renderers_read_no_record_text` | an observation for those runs, not a guarantee for every same-seed run (auto keeps a latency term) |
| EV12 | evaluation-suite2.md intro, "Generated files", "Commands", "Phase 2 claims", "Not covered here"; evaluation.md WO 2.9 evidence | A live suite 2 comparison of auto against the baselines on real models (GX10) | NOT RUN |  | pending the user's decision on a GX10 window |
| EV13 | evaluation-suite2.md vision, long_context and research sections, "Commands", "Phase 2 claims"; evaluation.md "Statistics (WO 2.7)": real-model statistics | Real model accuracy per suite 2 stratum; simulated scores measure routing mechanics only | NOT RUN |  | fake backends with scripted correctness |

### Supplemental rows (added in WO 3.9; Phase 3 VRAM controls and client targets)

WO 3.9 registered the Phase 3 statements in `docs/lifecycle.md`, `docs/routing.md`, the Claude Code, Cursor, Cline
and OpenCode client guides and `/integrations/`. Each Markdown sentence carries its id as a `<!-- claim: ID -->`
comment; the integrations page carries it as `data-claim`. Every fixture row rests on fixture tests against the fake
backend; no row rests on a live run. Client support is stated as "config generated and protocol-tested with
fixtures"; the three NOT RUN rows say so in their sentences.

| id | where | claim | status | evidence | note |
|---|---|---|---|---|---|
| VC01 | lifecycle.md "Operator `keep_alive` after chat (Ollama, WO 3.1)" | An operator `keep_alive_s` on a managed Ollama backend is sent after a chat answer as a prompt-less native call, only when the model is resident and a reservation is free at once (no queueing, no eviction); a client's own `keep_alive` is still refused and no prompt text is logged | fixture | `tests/test_keep_alive.py::test_backend_keep_alive_s_reaches_the_fake_backend_after_a_chat_answer`, `tests/test_keep_alive.py::test_keep_alive_is_skipped_for_a_model_that_is_not_resident`, `tests/test_keep_alive.py::test_keep_alive_never_evicts_and_stays_within_the_pool_budget`, `tests/test_keep_alive.py::test_client_keep_alive_field_is_still_refused_and_nothing_is_forwarded`, `tests/test_keep_alive.py::test_keep_alive_logs_name_the_deployment_and_never_the_prompt_or_answer` |  |
| VC02 | routing.md cold-load penalty section (WO 3.2) | `routing.cold_load_penalty` (0 to 600000 ms, default 0) is added to a non-resident candidate's load estimate and shown per candidate with measured or estimate provenance; 0 keeps the earlier ranking, and hard filters, pinned sessions and tool follow-ups are unaffected | fixture | `tests/test_cold_load_penalty.py::test_zero_cold_load_penalty_reproduces_the_earlier_ranking_exactly`, `tests/test_cold_load_penalty.py::test_a_higher_cold_load_penalty_switches_to_a_resident_candidate_of_slightly_lower_quality`, `tests/test_cold_load_penalty.py::test_decision_record_shows_the_penalty_per_candidate_and_no_request_text`, `tests/test_cold_load_penalty.py::test_cold_load_penalty_never_overrides_a_hard_filter`, `tests/test_cold_load_penalty.py::test_a_pinned_tool_follow_up_stays_on_its_deployment_whatever_the_cold_load_penalty` |  |
| VC03 | routing.md "Residency and the memory budget in each explanation (WO 3.3)" | Each decision records, and `modelsaar explain` and the console show, the resident set, the pool memory budget and use with and without the choice, the estimated load cost and whether the choice would evict; values the runtime does not report are shown as unknown, never 0 | fixture | `tests/test_admin_console.py::test_a_resident_choice_explains_its_resident_set_budget_use_and_no_eviction`, `tests/test_admin_console.py::test_a_cold_choice_explains_the_memory_it_adds_and_its_estimated_load_cost`, `tests/test_admin_console.py::test_a_cold_choice_that_needs_room_names_the_resident_model_it_would_evict_without_evicting`, `tests/test_admin_console.py::test_unknown_residency_and_memory_are_shown_as_unknown_never_zero`, `tests/test_admin_console.py::test_modelsaar_explain_prints_the_resident_set_and_memory_budget_without_the_prompt` |  |
| VC04 | lifecycle.md "Operator `keep_alive` after chat (Ollama, WO 3.1)" | Operator `keep_alive` after chat on a real Ollama runtime | NOT RUN |  | fixture backend only; no GX10 contact in Phase 3 |
| VC05 | claude-code.md settings sections; integrations "Claude Code" | `modelsaar client-config claude-code` generates Claude Code's settings (`ANTHROPIC_BASE_URL` at the gateway root, `ANTHROPIC_AUTH_TOKEN`, alias-valued model settings) as environment variables or merged into `~/.claude/settings.json` with a backup, the key masked in all printed output | fixture | `tests/test_client_config_claude_code.py::test_client_config_claude_code_renders_base_url_token_models_and_sources_with_the_key_masked`, `tests/test_client_config_claude_code.py::test_client_config_claude_code_dry_run_patch_merges_without_writing`, `tests/test_client_config_claude_code.py::test_client_config_claude_code_apply_preserves_the_file_mode_and_backs_up`, `tests/test_client_config_claude_code.py::test_client_config_claude_code_cli_apply_masks_the_key_in_stdout` |  |
| VC06 | claude-code.md protocol tests; integrations "Claude Code" | Claude Code-shaped Anthropic Messages traffic (block system prompts, several tools, streamed `tool_use` with a pinned `tool_result` follow-up, images) is protocol-tested with fixtures; `thinking` budgets and adaptive thinking are refused with a typed 400 and a remedy | fixture | `tests/test_protocol_translations.py::test_messages_claude_code_system_blocks_and_several_tools_are_translated_not_dropped`, `tests/test_protocol_translations.py::test_messages_claude_code_streamed_tool_use_then_tool_result_stays_pinned_with_no_failover`, `tests/test_protocol_translations.py::test_messages_claude_code_thinking_requests_are_refused_with_a_remedy`, `tests/test_protocol_translations.py::test_messages_claude_code_traffic_logs_no_prompt_text` |  |
| VC07 | cursor.md "What it prints"; integrations "Cursor" | `modelsaar client-config cursor` prints, as text only, the base URL with `/v1`, a key placeholder with the key file's path and the alias names, explains that Cursor's servers cannot reach `127.0.0.1`, and writes nothing | fixture | `tests/test_client_config_cursor.py::test_client_config_cursor_renders_base_url_key_placeholder_and_model_names`, `tests/test_client_config_cursor.py::test_client_config_cursor_renders_server_routing_reachability_remedy_and_trade_off`, `tests/test_client_config_cursor.py::test_client_config_cursor_never_prints_a_key_even_when_one_is_set`, `tests/test_client_config_cursor.py::test_client_config_cursor_apply_is_refused_and_writes_nothing` |  |
| VC08 | cline.md "What it prints", "Cline-shaped traffic"; integrations "Cline" | `modelsaar client-config cline` prints the settings for Cline's "OpenAI Compatible" provider, and Cline-shaped Chat Completions traffic (streamed native tool calls, a pinned follow-up with no failover, image parts) is protocol-tested with fixtures | fixture | `tests/test_client_config_cline.py::test_client_config_cline_renders_base_url_key_placeholder_model_and_per_alias_configuration`, `tests/test_protocol_cline.py::test_cline_streamed_turn_returns_native_tool_calls_and_usage`, `tests/test_protocol_cline.py::test_cline_follow_up_turn_stays_pinned_with_no_failover`, `tests/test_protocol_cline.py::test_cline_image_parts_go_to_a_vision_deployment_not_dropped` |  |
| VC09 | opencode.md "Sources and schema changes", "OpenCode-shaped traffic"; integrations "OpenCode" | Both OpenCode configs emit only keys in a pinned subset of OpenCode's 2026-12-08 config schema (V1 `provider` deprecated but still supported; V2 recommended), and OpenCode-shaped Chat Completions traffic (streamed native tool calls, a pinned follow-up with no failover) is protocol-tested with fixtures | fixture | `tests/test_client_config_opencode.py::test_client_config_opencode_v1_emits_only_schema_keys`, `tests/test_client_config_opencode.py::test_client_config_opencode_v2_emits_only_schema_keys_and_no_v1_keys`, `tests/test_protocol_opencode.py::test_opencode_streamed_turn_returns_native_tool_calls`, `tests/test_protocol_opencode.py::test_opencode_follow_up_turn_stays_pinned_with_no_failover` |  |
| VC10 | the four client guides; integrations Phase 3 clients | Real use of Claude Code, Cursor and Cline through ModelSaar, and of OpenCode beyond the recorded 2026-12-05 V2 run (including whether Claude Code works given that it may send adaptive thinking, which ModelSaar refuses) | NOT RUN |  | no real client run in Phase 3 |
| VC11 | cursor.md; integrations "Cursor" | A Cursor-shaped protocol test | NOT RUN |  | Cursor's request shape is undocumented and its requests come from Cursor's servers; none was invented |

### Supplemental rows (added in WO 4.8; Phase 4 local-first cloud burst)

WO 4.8 registered the Phase 4 statements in `docs/privacy.md`, `docs/routing.md` and `/privacy/`. Each Markdown
sentence carries its id as a `<!-- claim: ID -->` comment; the privacy page carries it as `data-claim`. Every fixture
row rests on fixture tests against a fake backend declared `locality: cloud` on loopback, with a synthetic credential;
no row rests on a live run. Use with a real cloud provider (CB07) and redaction beyond the four built-in kinds,
including the Presidio engine (CB08), are NOT RUN, and their sentences say so.

| id | where | claim | status | evidence | note |
|---|---|---|---|---|---|
| CB01 | privacy.md "Cloud burst (opt-in)" row and "Local-first cloud burst (opt-in)" intro and "Configuration"; routing.md "Cloud escalation" intro; `/privacy/` #gw-title | `local_only` is the default; burst mode is opt-in (`security.locality_mode: local_first_burst` plus a `burst:` section with allow-listed provider hosts, a credential reference, prices and three required hard caps); a `cloud` backend, a `burst:` section outside burst mode, an off-list host, a missing cap or an inline secret is refused at load; configurations without burst mode load as before | fixture | `tests/test_burst_config.py::test_burst_config_golden_defaults_match_phase3_tip`, `tests/test_burst_config.py::test_burst_config_refuses_cloud_backend_under_local_only`, `tests/test_burst_config.py::test_burst_config_refuses_cloud_backend_under_allow_remote`, `tests/test_burst_config.py::test_burst_config_refuses_burst_section_outside_burst_mode`, `tests/test_burst_config.py::test_burst_config_refuses_cloud_host_not_on_allow_list`, `tests/test_burst_config.py::test_burst_config_refuses_each_missing_cap`, `tests/test_burst_config.py::test_burst_config_refuses_inline_secret_in_burst_section`, `tests/test_burst_escalation.py::test_burst_escalation_case12_local_only_unchanged` |  |
| CB02 | privacy.md "When a request may go to the cloud"; routing.md "Cloud escalation" class list and predicate; `/privacy/` #gw-title | A request goes to an allow-listed cloud member of its alias only when every local candidate is hard-ineligible or over its remaining time budget (measured), or the alias has no local or remote member; any qualifying or otherwise-excluded local candidate keeps it local; a cloud id requested directly is refused with 422; tool follow-ups, continuations and pinned sessions never escalate; a locally dispatched failure never escalates; an escalated request is dispatched once; a cloud backend is not contacted for discovery, health or `modelsaar doctor` | fixture | `tests/test_burst_escalation.py::test_burst_escalation_case1_one_q_serves_locally`, `tests/test_burst_escalation.py::test_burst_escalation_case2_h_by_capability_plus_q`, `tests/test_burst_escalation.py::test_burst_escalation_case3_b_by_measured_estimate_plus_q`, `tests/test_burst_escalation.py::test_burst_escalation_case4_all_h_by_capability_escalates`, `tests/test_burst_escalation.py::test_burst_escalation_case5_all_b_by_measured_estimate`, `tests/test_burst_escalation.py::test_burst_escalation_case5_all_b_by_admission_wait`, `tests/test_burst_escalation.py::test_burst_escalation_case6_mixed_h_and_b`, `tests/test_burst_escalation.py::test_burst_escalation_case7_all_o_never_escalates`, `tests/test_burst_escalation.py::test_burst_escalation_case8_unmeasured_estimate_is_q`, `tests/test_burst_escalation.py::test_burst_escalation_case9_l_empty_and_direct_cloud_refused`, `tests/test_burst_escalation.py::test_burst_escalation_case10_dispatched_then_failed`, `tests/test_burst_escalation.py::test_burst_escalation_case11_pinned_turns_never_escalate`, `tests/test_burst_escalation.py::test_burst_escalation_case13_no_qualifying_cloud`, `tests/test_burst_dispatch.py::test_burst_dispatch_redirect_refused_and_not_followed`, `tests/test_burst_diagnostics.py::test_burst_diagnostics_doctor_never_contacts_cloud_and_names_the_mode` |  |
| CB03 | privacy.md "Hard caps"; routing.md "Cloud escalation" caps paragraph; `/privacy/` #gw-title | Daily and monthly spend caps and a daily request cap: the maximum cost and one request are reserved atomically before a cloud dispatch, reported usage replaces the reservation and missing usage leaves it standing; concurrent requests never exceed a cap; with nothing else eligible the answer is `422 burst_cap_exhausted` naming the cap, its use and its UTC reset time | fixture | `tests/test_burst_caps.py::test_burst_spend_cap_daily_rollover`, `tests/test_burst_caps.py::test_burst_spend_cap_monthly_rollover`, `tests/test_burst_caps.py::test_burst_request_cap_daily_and_release`, `tests/test_burst_caps.py::test_burst_spend_cap_concurrent_reservations_never_exceed`, `tests/test_burst_caps.py::test_burst_spend_cap_missing_usage_keeps_reservation`, `tests/test_burst_caps.py::test_burst_spend_cap_gateway_reserves_then_reconciles`, `tests/test_burst_caps.py::test_burst_spend_cap_gateway_request_cap_422_body`, `tests/test_burst_caps.py::test_burst_spend_cap_gateway_spend_cap_422_body`, `tests/test_burst_caps.py::test_burst_spend_cap_gateway_concurrent_requests_never_exceed` |  |
| CB04 | privacy.md "Optional redaction"; `/privacy/` #gw-title | Optional redaction (default `off`) of email addresses, phone numbers, Luhn-checked card numbers and mod-97-checked IBANs (`builtin`) or through a pluggable engine from the optional `pii` extra, applied only to text sent to a cloud deployment; local requests never redacted; records keep counts only; tools and schemas unchanged, images not dropped; with `require_redaction: true` a missing engine, an engine error or an unredactable part is `422 redaction_unavailable` and nothing is sent; core imports no engine | fixture | `tests/test_burst_pii.py::test_pii_redact_email_and_false_positives`, `tests/test_burst_pii.py::test_pii_redact_phone_and_false_positives`, `tests/test_burst_pii.py::test_pii_redact_payment_card_luhn_and_false_positives`, `tests/test_burst_pii.py::test_pii_redact_iban_and_false_positives`, `tests/test_burst_pii.py::test_pii_redact_all_types_counts_only`, `tests/test_burst_pii.py::test_pii_redact_chat_body_fields_tools_schemas_and_images_kept`, `tests/test_burst_pii.py::test_pii_redact_require_redaction_refusals`, `tests/test_burst_pii.py::test_pii_redact_engine_is_pluggable`, `tests/test_burst_pii.py::test_pii_import_modelsaar_does_not_import_the_engine`, `tests/test_burst_pii.py::test_pii_core_dependencies_unchanged_and_extra_declared`, `tests/test_burst_pii.py::test_burst_pii_redact_cloud_body_canary_absent_from_record_and_logs`, `tests/test_burst_pii.py::test_burst_pii_redact_never_applies_to_local_requests`, `tests/test_burst_pii.py::test_burst_pii_redact_required_image_part_is_422`, `tests/test_burst_pii.py::test_burst_pii_redact_required_engine_missing_is_422` |  |
| CB05 | privacy.md "Dispatch"; `/privacy/` #gw-title | Cloud dispatch goes only through the OpenAI-compatible adapter to a host on the provider's allow-list; the credential is read from its reference per dispatch, sent only as that request's `Authorization` header and stored nowhere; a missing or unusable credential is a 422 before anything is sent; the exact value is scrubbed from error bodies, the gateway's logs and `httpx`/`httpcore` log records; a redirect is `502 upstream_redirect_refused`, recording the target host only | fixture | `tests/test_burst_dispatch.py::test_burst_dispatch_escalated_answered_with_credential_and_header`, `tests/test_burst_dispatch.py::test_burst_dispatch_streamed_escalation_carries_credential_and_header`, `tests/test_burst_dispatch.py::test_burst_dispatch_credential_read_from_file`, `tests/test_burst_dispatch.py::test_burst_dispatch_credential_unavailable_is_422_and_sends_nothing`, `tests/test_burst_dispatch.py::test_burst_dispatch_redirect_refused_and_not_followed`, `tests/test_burst_dispatch.py::test_burst_dispatch_redirect_target_host_records_host_only`, `tests/test_burst_dispatch.py::test_burst_dispatch_echoed_credential_scrubbed_from_errors`, `tests/test_burst_dispatch.py::test_burst_dispatch_confined_to_burst_allow_list_not_backend_host`, `tests/test_burst_dispatch.py::test_burst_dispatch_only_through_openai_compatible_adapter`, `tests/test_burst_dispatch.py::test_burst_dispatch_log_scope_scrubs_inside_and_is_empty_after`, `tests/test_burst_dispatch.py::test_burst_dispatch_log_scope_isolated_between_concurrent_dispatches` |  |
| CB06 | privacy.md "What is recorded and shown"; routing.md "Cloud escalation" decision-record paragraph | Burst-mode decision records keep `escalated_to_cloud`, the reason, the local classification, cloud candidates, redaction counts and cap use, with no prompt or completion text; every chat answer in burst mode carries `X-ModelSaar-Escalated-To-Cloud` (true or false) and none outside it; the admin console, `modelsaar status` and `modelsaar decisions` show escalation, reason, redaction counts and cap use against each limit (a row's cap use is the recorded snapshot); no console control changes a cap | fixture | `tests/test_burst_dispatch.py::test_burst_dispatch_escalated_answered_with_credential_and_header`, `tests/test_burst_dispatch.py::test_burst_dispatch_header_false_when_served_locally`, `tests/test_burst_dispatch.py::test_burst_dispatch_header_absent_outside_burst_mode`, `tests/test_admin_console.py::test_burst_request_list_shows_escalation_reason_and_redaction_counts`, `tests/test_admin_console.py::test_burst_request_list_shows_cap_use_against_the_limit_for_an_escalated_row`, `tests/test_admin_console.py::test_burst_request_list_shows_cap_use_against_the_limit_for_a_cap_refused_row`, `tests/test_admin_console.py::test_burst_explanation_states_reason_redaction_and_cap_use_against_the_limit`, `tests/test_admin_console.py::test_burst_dashboard_shows_cap_use_against_the_limit_and_window_counts`, `tests/test_admin_console.py::test_burst_modelsaar_status_and_decisions_show_cap_use_and_escalation`, `tests/test_admin_console.py::test_burst_canary_prompt_text_reaches_no_console_or_cli_surface`, `tests/test_admin_console.py::test_burst_surfaces_are_absent_outside_burst_mode`, `tests/test_admin_console.py::test_burst_caps_have_no_console_control` |  |
| CB07 | privacy.md "Cloud burst (opt-in)" row and "Evidence"; routing.md "Cloud escalation" last paragraph; `/privacy/` #gw-title | Use with a real cloud provider: real credentials, TLS to a real host, a provider's own answers, usage reports and billing | NOT RUN |  | fixture backend declared `locality: cloud` on loopback only; no provider contacted in Phase 4 |
| CB08 | privacy.md "Limits of redaction" | Detection of personal data beyond the four built-in kinds, and the Presidio-based redaction engine itself | NOT RUN |  | the `pii` extra is not installed; the engine path is tested through a fake engine module |

## Native platform support matrix

This confirms and corrects the provisional matrix in `PLAN.md` §5 Phase 1. Scopes:

* **install**: install the package or run the installer.
* **gateway**: `serve` plus authenticated requests.
* **test suite**: the full non-live suite.
* **real inference**: a real model through the gateway.

Live evidence supports only the version or commit it was recorded at.

| id | OS × arch | scope | version or commit of the evidence | status | evidence | note |
|---|---|---|---|---|---|---|
| P01 | macOS arm64 | install | `91f9e6c` (installer, uv path); 1.2.0: none | NOT RUN | | `live` at `91f9e6c`: `docs/live-runs/2026-10-11-installer`; 1.2.0 install not recorded |
| P02 | macOS arm64 | gateway | `a1cf9f6` = `b5fa190` source = `v1.2.0` src/tests | fixture | `tests/test_acceptance.py::test_streaming_relay_contract`, `tests/test_correction_2026_10_12.py::test_r5_health_contract_identifies_a_real_gateway_and_test_reports_attribution` | in-process gateway against the fake backend, this host |
| P03 | macOS arm64 | test suite | `a1cf9f6` (src/tests identical to `v1.2.0`) | fixture | `tests/test_acceptance.py::test_unsupported_protocols_are_explicit` | whole suite: 790 passed, 32 skipped (19 Playwright, 7 isolation, 6 onnx), this order and `PLAN.md` §1 |
| P04 | macOS arm64 | real inference | `91f9e6c` (uv install → GX10 Ollama 0.32.13); 1.2.0: none | NOT RUN | | `live` at `91f9e6c`: `docs/live-runs/2026-10-11-installer`; also dated runs at development commits (`docs/live-runs/2026-12-05-load-routing`, llama.cpp on the Mac CPU) |
| P05 | Linux x86_64 | install | `91f9e6c` (pipx, uv, pip --user; fake backend); 1.2.0: none | NOT RUN | | `live` at `91f9e6c`: `docs/live-runs/2026-10-11-installer`; CI-only: ci.yml/installer |
| P06 | Linux x86_64 | gateway | `91f9e6c`; 1.2.0: none | NOT RUN | | `live` at `91f9e6c` (temporary gateway, `modelsaar test` 200): `docs/live-runs/2026-10-11-installer` |
| P07 | Linux x86_64 | test suite | 1.2.0: none | NOT RUN | | CI-only: ci.yml/test; historical runs in `docs/verification-report.md` (e.g. `80276bb`), not under `docs/live-runs/` |
| P08 | Linux x86_64 | real inference | 1.2.0: none | NOT RUN | | CI-only: native-inference.yml/local-chat |
| P09 | Linux arm64 (GX10) | install | `31b8dc68` (0.2.0 installer upgrade and rollback); 1.2.0: none | NOT RUN | | `live` at 0.2.0: `docs/live-runs/2026-12-05-gx10-0.2.0-canary`; CI-only: ci.yml/installer (arm64) |
| P10 | Linux arm64 (GX10) | gateway | 1.1.0 (production, 2026-12-06); 1.2.0: none | NOT RUN | | `live` at 1.1.0: `docs/live-runs/2026-12-06-zimaos-clients` |
| P11 | Linux arm64 (GX10) | test suite | 1.2.0: none | NOT RUN | | `docs/verification-report.md` records an aarch64 VM run at an early commit (61 passed), not under `docs/live-runs/` |
| P12 | Linux arm64 (GX10) | real inference | 1.1.0 (production); 1.2.0: none | NOT RUN | | `live` at 1.1.0: `docs/live-runs/2026-12-06-zimaos-clients`; at 0.2.0: `docs/live-runs/2026-12-05-gx10-0.2.0-canary` |
| P13 | Windows x64 | install | none | NOT RUN | | **explicit gap.** CI-only: ci.yml/os-wheel. No local fixture run on Windows and no recorded live run |
| P14 | Windows x64 | gateway | none | NOT RUN | | **explicit gap.** CI-only: ci.yml/os-wheel |
| P15 | Windows x64 | test suite | none | NOT RUN | | **explicit gap.** CI-only: ci.yml/os-unit |
| P16 | Windows x64 | real inference | none | NOT RUN | | **explicit gap.** CI-only: native-inference.yml/local-chat |
| P17 | WSL2 | install | none | NOT RUN | | `docs/live-runs/2026-10-11-installer` says WSL2 was not executed |

Conflicting current labels, recorded as gaps:

* **K1.** The second `Platform` row in `site/facts.py` (line 172) is badged `"fixture, live"` for native Windows. The only
  evidence is CI (`os-wheel`, `os-unit`, `native-inference`), so the correct status is NOT RUN (P13–P16).
* **K2.** `docs/platforms.md` L3–4 says "It runs on Linux, macOS and Windows" in the present tense. Windows is NOT RUN (P13–P16).
* **K3.** The first `Platform` row in `site/facts.py` (line 171) is badged `"live"` with no version. The evidence is at `91f9e6c` and
  0.2.0 only (P01, P04–P06, P09).
* **K4.** `docs/releases/v1.2.0.md` L24 cites a GX10 check as 1.2.0 verification, but the run README
  (`docs/live-runs/2026-12-06-zimaos-clients`) says production ran ModelSaar **1.1.0**. The alias check ran on
  an unrecorded candidate commit (N05, N06).
* **K5.** Elsewhere: `README.md` L20 and L319–322, `site/static/llms.txt` L24, and `/get-started/` #prereq-title
  and #tested-title all state Windows support or checks from CI alone (M03, M48, L06, G07, G31).

Every platform claim maps to a matrix row:

| claim | rows |
|---|---|
| facts.py:171 | P01, P04–P06, P09 |
| facts.py:172 | P02–P03 (macOS), P05–P08, P13–P16 |
| facts.py:176 (Docker) | F21 |
| home #setup-title | P01, P05, P09, P13, P17 |
| get-started #prereq-title, #windows, #tested-title | P01–P17 |
| platforms.md L3–5, L7–35, L59 | P01–P16 |
| README L20, L259, L319–322, L379–380 | P01–P16 |
| llms.txt L12, L24 | P01–P16 |

## API endpoint support inventory (Chat Completions, Responses, Messages)

Behaviour is read from the handlers in `src/modelsaar/server.py` at `b5fa190`.

* The route table is at L2595–2612.
* `unsupported_protocol` (L1736) always answers 501, code `unsupported_protocol`.
* `stored_response` (L2268) answers 501 unless `protocols.responses_store.enabled` is true.
* `responses_endpoint` (L2264) and `messages_endpoint` (L2351) call the shared `_translated_endpoint`.
* Translation errors are typed 400s raised in `src/modelsaar/protocol/responses.py` (`_bad`, L47;
  `responses_to_chat`, L195–240) and `protocol/anthropic.py`.

| id | route and method | feature | current behaviour at `b5fa190` (handler) | fixture evidence | live evidence (path, version) | status | note |
|---|---|---|---|---|---|---|---|
| A01 | `POST /v1/chat/completions` | plain | 200 completion with `X-ModelSaar-*` headers (`chat_completions`) | `tests/test_acceptance.py::test_single_eligible_model_minimal_overhead` | `docs/live-runs/2026-12-05-gx10-0.2.0-canary` (0.2.0, plain chat) | fixture | |
| A02 | `POST /v1/chat/completions` | streamed | SSE relay ending `data: [DONE]` (`chat_completions`/`_relay`) | `tests/test_acceptance.py::test_streaming_relay_contract` | `docs/live-runs/2026-12-05-gx10-0.2.0-canary` (0.2.0, streamed chat) | fixture | |
| A02f | `POST /v1/chat/completions` | streamed, upstream failure after commit | one error frame `upstream_stream_error`, then `[DONE]`; no switch | `tests/test_acceptance.py::test_stream_failure_after_commit_terminates_without_switch` | — | fixture | |
| A03 | `POST /v1/chat/completions` | tools: deployment eligibility | routed only to tool-capable deployments; others excluded | `tests/test_acceptance.py::test_tool_task_only_routes_to_tool_capable` | — | fixture | |
| A03a | `POST /v1/chat/completions` | tools: tool-result round trip | the tool-result turn stays on the issuing deployment without a session id | `tests/test_acceptance.py::test_tool_round_trip_affinity_without_session_id` | `docs/live-runs/2026-12-05-gx10-0.2.0-canary` (0.2.0, native tool round trip) | fixture | the live record shows the round trip completing; it does not record deployment affinity |
| A03r | `POST /v1/chat/completions` | tools: `tool_choice: "required"` on the Ollama path | 422 with a `tool_choice` blocker | `tests/test_acceptance.py::test_tool_choice_required_rejected_on_ollama_path` | — | fixture | corrected from "400": the test asserts 422 |
| A04 | `POST /v1/chat/completions` | image: inline `data:` URL | preserved and routed to a vision deployment | `tests/test_acceptance.py::test_image_preserved_and_routed_to_vision` | `docs/live-runs/2026-12-06-zimaos-clients` (1.1.0, client image attachments) | fixture | |
| A04r | `POST /v1/chat/completions` | image: remote URL | 422 with a remote-image-URL blocker; the URL is not fetched | `tests/test_acceptance.py::test_remote_image_url_rejected_not_fetched` | — | fixture | |
| A05 | `POST /v1/chat/completions` | `json_schema`, a verified deployment exists | routed only to the verified `json_schema` deployment; others excluded | `tests/test_acceptance.py::test_strict_schema_routes_only_to_verified` | — | fixture | |
| A05n | `POST /v1/chat/completions` | `json_schema`, no verified deployment | 422 expected: no eligible deployment | — | — | NOT RUN | no test asserts the refusal when no deployment is verified |
| A06 | `POST /v1/responses` | stateless subset | 200 `response` object with `store: false` (`responses_endpoint` → `_translated_endpoint`) | `tests/test_protocol_translations.py::test_responses_string_input_returns_a_stateless_response_object`, `tests/test_protocol_translations.py::test_responses_translators_unit` | `docs/live-runs/2026-12-05-gx10-0.2.0-canary` (0.2.0); `docs/live-runs/2026-12-04-roadmap/protocol-sdk-check.txt` (0.2.0, simulated models) | fixture | |
| A07 | `POST /v1/responses` | streamed text | typed, sequence-numbered events ending `response.completed` | `tests/test_protocol_translations.py::test_responses_streaming_event_sequence_and_unicode` | — | fixture | the `b105a1ac` live run streamed function calls (A08s), not a text answer |
| A07f | `POST /v1/responses` | streamed, upstream failure after commit | final `response.failed` with `upstream_stream_error`; no `response.completed` | `tests/test_protocol_translations.py::test_responses_stream_failure_after_commit_is_response_failed` | — | fixture | |
| A08 | `POST /v1/responses` | function tools, non-streamed round trip | `function_call` translated; call id kept; result turn stays on the issuing deployment | `tests/test_protocol_translations.py::test_responses_tool_round_trip_keeps_ids_and_affinity` | — | fixture | |
| A08s | `POST /v1/responses` | function tools, streamed | per-item argument deltas; two calls in one turn kept apart | `tests/test_protocol_translations.py::test_responses_streaming_interleaved_tool_calls` | `docs/live-runs/2026-12-05-gateway-capabilities` (`b105a1ac`, one streamed function call and its `function_call_output` follow-up) | fixture | |
| A08n | `POST /v1/responses` | `input_image` to a non-vision model | 422 with per-deployment blockers | `tests/test_protocol_translations.py::test_responses_errors_keep_the_gateway_diagnostics` | — | fixture | |
| A08p | `POST /v1/responses` | `input_image` translated and routed to a vision deployment | 200 expected from the translation (`protocol/responses.py`) | — | — | NOT RUN | no test asserts a successful image request over Responses (Messages does, A16i) |
| A09s | `POST /v1/responses` | `store: true`, store off (default) | 400 `unsupported_stateful_feature` (`responses_to_chat` L225–230) | `tests/test_protocol_translations.py::test_responses_stateful_and_hosted_features_refused_before_dispatch[extra2-unsupported_stateful_feature]`, `tests/test_responses_store.py::test_disabled_by_default_everything_stateful_stays_refused` | — | fixture | the 0.2.0 canary records "a stateful request" refused with 400 without naming the field, so it is not attributed to A09s or A09p |
| A09p | `POST /v1/responses` | `previous_response_id`, store off (default) | 400 `unsupported_stateful_feature` (`_STATEFUL`, L206–212) | `tests/test_protocol_translations.py::test_responses_stateful_and_hosted_features_refused_before_dispatch[extra0-unsupported_stateful_feature]`, `tests/test_responses_store.py::test_disabled_by_default_everything_stateful_stays_refused` | — | fixture | see A09s on the canary |
| A10s | `POST /v1/responses` | `store: true`, opt-in store, non-streamed | 200 with `store: true`; the object is retrievable (A13g); not stored unless asked | `tests/test_responses_store.py::test_store_retrieve_continue_and_delete` | `docs/live-runs/2026-12-05-gateway-capabilities` (0.2.0, create then GET) | fixture | |
| A10t | `POST /v1/responses` | `store: true`, opt-in store, streamed | the completed stream is stored; a failed stream is not | `tests/test_responses_store.py::test_store_is_caller_scoped_ttl_bound_and_streams_are_stored_complete` | — | fixture | |
| A10p | `POST /v1/responses` | `previous_response_id`, opt-in store | continues the stored turn on the same deployment; 404 `previous_response_not_found` after delete or for another key | `tests/test_responses_store.py::test_store_retrieve_continue_and_delete`, `tests/test_responses_store.py::test_a_stored_chain_is_one_affinity_session`, `tests/test_responses_store.py::test_store_is_caller_scoped_ttl_bound_and_streams_are_stored_complete` | `docs/live-runs/2026-12-05-gateway-capabilities` (0.2.0, follow-up recalled the first turn) | fixture | the other-key 404 is asserted by status only |
| A10c | `POST /v1/responses` | `previous_response_id` past the chain limit | 400 `response_chain_too_long` | `tests/test_responses_store.py::test_what_is_still_not_state` | — | fixture | |
| A11b | `POST /v1/responses` | `background` | always 400 `unsupported_stateful_feature` (L232–233) | `tests/test_protocol_translations.py::test_responses_stateful_and_hosted_features_refused_before_dispatch[extra3-unsupported_stateful_feature]`, `tests/test_responses_store.py::test_what_is_still_not_state` | — | fixture | the store-on case is asserted by status only |
| A11p | `POST /v1/responses` | `prompt` (stored prompt template) | always 400 `unsupported_stateful_feature` (`_STATEFUL`) | `tests/test_responses_store.py::test_what_is_still_not_state` | — | fixture | asserted with the store on, by status 400 only; the code is read from the handler |
| A11i | `POST /v1/responses` | `item_reference` input item | always 400 `unsupported_stateful_feature` | `tests/test_protocol_translations.py::test_responses_stateful_and_hosted_features_refused_before_dispatch[extra8-unsupported_stateful_feature]`, `tests/test_responses_store.py::test_what_is_still_not_state` | — | fixture | the store-on case is asserted by status only |
| A11e | `POST /v1/responses` | `reasoning` input item with `encrypted_content` | always 400 `unsupported_stateful_feature` | `tests/test_protocol_translations.py::test_responses_stateful_and_hosted_features_refused_before_dispatch[extra9-unsupported_stateful_feature]` | — | fixture | |
| A11n | `POST /v1/responses` | `include: ["reasoning.encrypted_content"]` | always 400 `unsupported_responses_feature` | `tests/test_protocol_translations.py::test_responses_stateful_and_hosted_features_refused_before_dispatch[extra5-unsupported_responses_feature]` | — | fixture | split from the old A11, which gave this the wrong code |
| A12g | `GET /v1/responses/{id}` | store off (default) | 501 `unsupported_protocol` (`stored_response` → `unsupported_protocol`) | `tests/test_acceptance.py::test_unsupported_protocols_are_explicit`, `tests/test_responses_store.py::test_disabled_by_default_everything_stateful_stays_refused` | — | fixture | status and code asserted |
| A12d | `DELETE /v1/responses/{id}` | store off (default) | 501 `unsupported_protocol` (same branch) | — | — | NOT RUN | no test sends DELETE with the store off |
| A13g | `GET /v1/responses/{id}` | opt-in store | 200 stored object; 404 for another key or after expiry | `tests/test_responses_store.py::test_what_is_still_not_state`, `tests/test_responses_store.py::test_store_is_caller_scoped_ttl_bound_and_streams_are_stored_complete` | `docs/live-runs/2026-12-05-gateway-capabilities` (0.2.0, GET succeeded; 404 after DELETE) | fixture | |
| A13d | `DELETE /v1/responses/{id}` | opt-in store | 200 `{deleted: true}`; 404 for another key | `tests/test_responses_store.py::test_store_retrieve_continue_and_delete`, `tests/test_responses_store.py::test_store_is_caller_scoped_ttl_bound_and_streams_are_stored_complete` | `docs/live-runs/2026-12-05-gateway-capabilities` (0.2.0, GET returned 404 after DELETE) | fixture | |
| A14c | `POST /v1/responses/{id}/cancel` | always | 501 (route `/v1/responses/{rest:path}` → `unsupported_protocol`) | `tests/test_responses_store.py::test_what_is_still_not_state` | — | fixture | status 501 asserted; the `code` is read from the handler, not asserted |
| A14i | `GET /v1/responses/{id}/input_items` | always | 501 (same handler) | `tests/test_responses_store.py::test_what_is_still_not_state` | — | fixture | status 501 asserted; the `code` is read from the handler, not asserted |
| A15 | `POST /v1/messages` | plain, `x-api-key` auth | 200 Anthropic `message` (`messages_endpoint`) | `tests/test_protocol_translations.py::test_messages_basic_with_x_api_key`, `tests/test_protocol_translations.py::test_messages_translators_unit` | `docs/live-runs/2026-12-05-gx10-0.2.0-canary` (0.2.0, one plain request plus one through the `anthropic` SDK) | fixture | the canary does not record which auth header the plain request used |
| A15b | `POST /v1/messages` | plain, `Authorization: Bearer` auth | 200 | `tests/test_protocol_translations.py::test_messages_basic_with_x_api_key` | — | fixture | the test's last assertion sends the key in `Authorization` |
| A16s | `POST /v1/messages` | streamed text | `message_start`, one text block, `message_delta` (`end_turn`), `message_stop` | `tests/test_protocol_translations.py::test_messages_streaming_text_blocks` | — | fixture | the `b105a1ac` live run streamed `tool_use` (A16u), not a text answer |
| A16u | `POST /v1/messages` | streamed `tool_use` | each block's start, delta and stop before the next; stop reason `tool_use` | `tests/test_protocol_translations.py::test_messages_streaming_two_tool_calls_are_sequential_blocks` | `docs/live-runs/2026-12-05-gateway-capabilities` (`b105a1ac`, one streamed `tool_use` and its `tool_result` follow-up) | fixture | the live run had one tool block; the fixture asserts two |
| A16t | `POST /v1/messages` | `tool_use` round trip, non-streamed | `tool_use` block, then the `tool_result` turn stays on the issuing deployment | `tests/test_protocol_translations.py::test_messages_tool_use_round_trip` | — | fixture | the live round trip began with a streamed turn and is cited under A16u |
| A16i | `POST /v1/messages` | base64 image | 200 from a vision deployment | `tests/test_protocol_translations.py::test_messages_image_goes_to_a_vision_deployment` | — | fixture | image inputs were outside the `b105a1ac` live trial |
| A16f | `POST /v1/messages` | fail-closed inputs | 400 `invalid_request_error` before dispatch: thinking, redacted thinking, `top_k`, server tools, MCP, documents, file images, unknown fields | `tests/test_protocol_translations.py::test_messages_fail_closed_before_dispatch` | — | fixture | all nine parametrized cases |
| A17 | `POST /v1/messages/count_tokens` | always | 501 `unsupported_protocol` (route `/v1/messages/{rest:path}`) | `tests/test_acceptance.py::test_unsupported_protocols_are_explicit` | — | fixture | |
| A18 | `POST /v1/messages/batches` | always | 501 `unsupported_protocol` | `tests/test_acceptance.py::test_unsupported_protocols_are_explicit` | — | fixture | status and code asserted |
| A18g | `GET /v1/messages/batches` | always | 501 `unsupported_protocol` (route `/v1/messages/{rest:path}`) | — | — | NOT RUN | no test sends GET to batches |
| A19 | `GET /v1/messages/{rest}` other paths, incl. `count_tokens` | always | 501 `unsupported_protocol` | — | — | NOT RUN | GET on the catch-all is registered but not asserted |
| A20 | `POST /v1/completions` (legacy) | always | 501 `unsupported_protocol` | `tests/test_acceptance.py::test_unsupported_protocols_are_explicit` | — | fixture | |
| A21 | `DELETE /v1/responses/{id}/{sub}` (catch-all) | always | 501 `unsupported_protocol` | — | — | NOT RUN | GET and POST on the catch-all are A14i and A14c; DELETE is registered but not asserted |

The handler's own 501 message, "The gateway does not emulate stateful protocols" (`server.py` L1740–1741),
predates the opt-in response store. It is an API-facing sentence, listed in the gaps.

### Supplemental API rows (added in WO 1.4; not part of the WO 1.1 inventory): Conversations

WO 1.1 left the Conversations API out of scope. WO 1.4 added these rows because `docs/protocols.md` states these
routes. Every fixture row cites the test node that asserts it; the parts no test asserts are separate NOT RUN rows.

| id | route | feature or condition | expected behaviour | fixture evidence | live evidence | status | note |
|---|---|---|---|---|---|---|---|
| C00 | `/v1/conversations` | Conversations off (default) | 501 for `POST /v1/conversations` and `GET /v1/conversations/{id}`; `conversation` on `POST /v1/responses` is 400 | `tests/test_conversations.py::test_off_by_default_and_needs_the_response_store` | — | fixture | the test sends POST and GET only |
| C01 | `POST /v1/conversations` | opt-in | creates it; `{id: conv_…, object: conversation, metadata}` | `tests/test_conversations.py::test_create_append_respond_list_delete` | — | fixture | |
| C02 | `GET /v1/conversations/{id}` | opt-in | retrieves it; 404 after deletion | `tests/test_conversations.py::test_create_append_respond_list_delete` | — | fixture | |
| C02u | `POST /v1/conversations/{id}` | opt-in, update `metadata` | updates metadata | — | — | NOT RUN | no test sends it |
| C02d | `DELETE /v1/conversations/{id}` | opt-in | deletes it with all items | `tests/test_conversations.py::test_create_append_respond_list_delete` | — | fixture | |
| C03 | `POST /v1/conversations/{id}/items` | opt-in | appends; items get gateway ids | `tests/test_conversations.py::test_create_append_respond_list_delete` | — | fixture | |
| C03b | `POST /v1/conversations/{id}/items` | more than 20 items in one call | refused | — | — | NOT RUN | no test sends 21 items |
| C04 | `GET /v1/conversations/{id}/items` | opt-in, pagination | stable cursor pagination in both orders; `limit` outside 1–100 or a bad `order`/`after` is 400 | `tests/test_conversations.py::test_pagination_is_stable_in_both_orders` | — | fixture | |
| C04d | `GET /v1/conversations/{id}/items` | no `limit` or `order` | defaults `limit` 20, `order` `desc` | — | — | NOT RUN | the default call is asserted only to return all 7 items |
| C05 | `GET`/`DELETE /v1/conversations/{id}/items/{item_id}` | opt-in | one item; 404 after deletion | `tests/test_conversations.py::test_create_append_respond_list_delete` | — | fixture | |
| C06 | `POST /v1/responses` | `conversation` with the opt-in Conversations API | stored items replayed before `input`; the turn's input and output appended; `conversation: {id}` in the response | `tests/test_conversations.py::test_create_append_respond_list_delete` | — | fixture | |
| C07 | `POST /v1/conversations/{id}/items` | items that cannot be replayed | 400 for `reasoning`, `item_reference`, hosted-tool items and `input_file` | `tests/test_conversations.py::test_bounds_and_storable_item_types` | — | fixture | status asserted; the code `unsupported_conversation_item` is not |
| C08 | `POST /v1/responses` in a conversation | an answer with a `refusal` part | 422 `conversation_output_not_replayable`; nothing stored | `tests/test_conversations.py::test_an_answer_that_cannot_be_replayed_is_not_stored` | — | fixture | |

### Every API-support sentence, mapped to a row

The required grep and its hits:

`grep -rniE "\b501\b|not implemented|does not implement|no response store|unsupported_protocol" site/content site/facts.py site/components.py site/static README.md docs/protocols.md docs/clients`

| source | sentence (paraphrased) | row | matches current behaviour? |
|---|---|---|---|
| `site/content/integrations.html:51` | Legacy completions and background Responses: explicit 501 / 400 | A20, A11b | yes |
| `site/facts.py:154` | Legacy `/v1/completions` returns an explicit 501 | A20 | yes |
| `site/content/how-it-works.html:108` | Stored Responses off by default (400/501); real state with the opt-in store | A09s, A09p, A10s, A10p, A12g, A12d, A13g, A13d | yes (DELETE at 501 not asserted: A12d) |
| `site/content/preview-decision-models.html:23` | A generic backend answers `501 unsupported_backend` for decisions | D05 (not a protocol route) | yes |
| `docs/clients/sdk-protocols.md:23` | `previous_response_id`/`store=True` refused — "there is no response store" | A09s, A09p, A10s, A10p | **no**: the opt-in store exists (A10s, A10p, A13g, A13d). Gap G-API-1 |
| `docs/clients/sdk-protocols.md:44` | `count_tokens` and batches are 501 | A17, A18, A18g, A19 | yes (GET forms not asserted: A18g, A19) |
| `docs/protocols.md:36` | `GET`/`DELETE /v1/responses/{id}`: 501 by default; served by the opt-in store | A12g, A12d, A13g, A13d | yes (DELETE at 501 not asserted: A12d) |
| `docs/protocols.md:37` | `cancel` and `input_items`: 501 `unsupported_protocol` (always) | A14c, A14i | yes (status asserted; `code` read from the handler) |
| `docs/protocols.md:84` | Conversations off → every `/v1/conversations` route is 501 | out of scope (Conversations) | yes: `tests/test_conversations.py::test_off_by_default_and_needs_the_response_store` |
| `docs/protocols.md:174` | `count_tokens` and batches: 501 `unsupported_protocol` | A17, A18, A18g, A19 | yes (GET forms not asserted: A18g, A19) |

Other API-support sentences in the listed sources, found without the grep:

| source | sentence (paraphrased) | row | matches? |
|---|---|---|---|
| `site/content/how-it-works.html:102` | Chat Completions, non-streaming and SSE, supported | A01, A02 | yes |
| `site/content/how-it-works.html:107` | Responses (stateless) and Messages supported from 0.2, fail-closed; live 2026-12-05 | A06–A08p, A15–A16f; W27, W28 | yes (live at 0.2.0 and `b105a1ac`) |
| `site/content/how-it-works.html:113` | Legacy completions and background Responses unsupported | A20, A11b | yes |
| `site/content/integrations.html:42` | Responses and Messages exercised live 2026-12-05 through the SDKs | A06, A15; I12 | yes, at 0.2.0 |
| `site/facts.py:155` | Responses and Messages as fail-closed translations (0.2); live notes | F02, FL02, FL02b | yes |
| `site/facts.py:156` | Stored Responses through the opt-in store | F03, A10s, A10p, A13g, A13d | yes (live badge is FL03) |
| `site/static/llms.txt:5` | stateless `/v1/responses` subset and `/v1/messages` from 0.2 | A06, A15 | partly: it omits the opt-in store, but makes no false claim |
| `README.md:55` | Storing responses is a separate feature, off unless turned on | A09s, A09p, A10s, A10p | yes |
| `README.md:133` | Use the Responses or Messages API: see protocols | A06, A15 | yes |
| `README.md:251–253` | Responses/Messages F, S, L; stateful Responses via the opt-in store | M29, M29S, M29L, M31, A10s, A10p | yes |
| `README.md:383` | New in 0.2: `/v1/responses`, `/v1/messages` and the opt-in store | A06, A10s, A10p, A15 | yes |
| `docs/protocols.md:3–7` | Two protocols as stateless fail-closed translations onto the chat path | A06, A15 | yes |
| `docs/protocols.md:17–18` | "Not run: a real model behind either protocol" | A06, A15 | **no**: stale; live at 0.2.0 (canary). Gap G-API-2 |
| `docs/protocols.md:29–35` | Responses field dispositions (400 codes) | A09s, A09p, A11b–A11n | yes |
| `docs/protocols.md:167–173` | Messages field dispositions | A16f | yes |
| `docs/clients/sdk-protocols.md:3–8` | SDK check with simulated models; one real `responses.create` and `messages.create` at v0.2.0 | A06, A15 | yes |
| `docs/clients/sdk-protocols.md:7–8` | Streaming, tools and images through the SDKs not run with a real model | A07, A08s, A16s, A16u, A16i | partly stale: streamed tools ran live at `b105a1ac` over HTTP, not through the SDKs. Gap G-API-3 (wording) |
| `docs/clients/sdk-protocols.md:26–27` | A client that relies on stored state cannot work with "a stateless gateway" | A10s, A10p | **no** when the opt-in store is enabled. Gap G-API-1 |
| `src/modelsaar/server.py:1740–1741` | "The gateway does not emulate stateful protocols" (501 body) | A12g–A14i, A17–A21 | **no**: stale beside the opt-in store. Gap G-API-4 (a code string; out of scope for docs) |

Confirmation of the known state from the WO 0.7 survey:

* **(a) Confirmed.** No rendered site source or README claims "Responses/Messages return 501". Commit `cc6bae1`
  removed that wording, and `site/check_site.py` `STALE_CLAIMS` (L239–240) bans it.
* **(b) Confirmed.** Every remaining `501` mention concerns:
  * `count_tokens`, batches, `cancel` and `input_items`;
  * stored-response retrieval while the store is off;
  * the legacy `/v1/completions`;
  * the decision backend.
* **(c) Confirmed.** `docs/clients/sdk-protocols.md:23` "there is no response store" is stale. So is L26–27.
* **(d) Confirmed.** The live API evidence is at 0.2.0, plus development commit `b105a1ac` for streamed tools.
  None of it establishes 1.2.0.
* **(e)** Whether the public site still shows older 501 messaging: **NOT RUN / unverified** (WO 1.4).

## Counts

| status | claim rows | platform rows | API rows | total |
|---|---|---|---|---|
| `fixture` | 198 | 2 | 51 | 251 |
| `live` | 46 | 0 | 0 | 46 |
| NOT RUN | 139 | 15 | 9 | 163 |
| total | 383 | 17 | 60 | 460 |

Of the 460 rows, 388 are the WO 1.1 inventory, unchanged in size. Eight are the WO 4.8 supplemental rows CB01–CB08
(six fixture: CB01–CB06; two NOT RUN: CB07, use with a real cloud provider, and CB08, redaction beyond the four
built-in kinds and the Presidio engine). Eleven are the WO 3.9 supplemental rows
VC01–VC11 (eight fixture: VC01–VC03, VC05–VC09; three NOT RUN: VC04, a real Ollama `keep_alive` run, VC10, real
use of the Phase 3 clients, and VC11, a Cursor-shaped protocol test). Thirteen are the WO 2.10 supplemental rows
EV01–EV13 (eleven fixture, simulated evidence only: EV01–EV11; two NOT RUN: EV12, the live suite 2 comparison,
and EV13, real per-stratum model accuracy). Ten are the WO 1.13 supplemental rows T01–T10
(six fixture: T01–T03, T05, T07, T09; four NOT RUN: T04, T06, T08, T10, each labelled NOT RUN in its sentence;
they are not added to the WO 1.1 gap list below, which is kept as written). The other 30 are supplemental rows added in
WO 1.4, kept in the two "Supplemental" subsections and marked `"origin": "WO 1.4 supplemental"` in
`site/claims.json` (`tests/test_site_claims.py` checks both):
* four for the versioned wording WO 1.4 put on the site (H01s fixture; W30v, FL01v and FL03v live); the WO 1.1
  rows they replace (H01, W30, FL01, FL03) stay, NOT RUN, with a note;
* thirteen API rows for the Conversations routes (C00–C08: ten fixture, three NOT RUN), which WO 1.1 left out
  of scope;
* thirteen NOT RUN rows for statements that had no row: Q06–Q13 (`docs/platforms.md`), R02p (a roadmap plan),
  E01–E04 (protocol and client docs).

NOT RUN by note: 40 rows CI-only; 96 no evidence, older-version or unversioned live evidence, or stale.

## Gaps (every NOT RUN row; for WO 1.4 to label visibly as NOT RUN or remove)

| gap | rows | source / page | why | suggested handling in WO 1.4 |
|---|---|---|---|---|
| Publication of 1.2.0 (PyPI, GHCR, tag, installer pin) | H01, H30, G01, G03, D13, M02, N03, L01 | `/` #hero-title, `/get-started/` callout, preview #not-title, README L11–12/L84–98/L125, llms.txt L5, v1.2.0.md L7 | no recorded check; needs network | user decision on a read-only check; otherwise label |
| Demo command | H04, M02 | `/` #demo, README L12 | no test node | add a fixture or label |
| Real-request anecdotes (Hermes RFC request, maintainer misroute) | H06, H08, H09, M06, FL19, M38L | `/` real-decision card and #problem-title, README L35–37 and L59–74, facts.py:174, README L260 | no record under `docs/live-runs/` | record the run or label it as operator-reported |
| Product disclaimers | H10, H49, M57b | `/` #problem-title and FAQ, README L39–40/L166–167/L373–374/L413–414, llms.txt L7 | no test asserts them | label, or back by tests |
| No telemetry | H37 | `/` #expert-title and FAQ, `/privacy/` #gw-title, README L151 | no test | add a no-egress fixture or label |
| Console browser behaviour | H21, F20n, M39S, M47 | `/` #console-title, facts.py:175, README L261/L316 | Playwright skipped locally; CI-only: ci.yml/console | label CI-only as NOT RUN |
| Installer behaviour (CI-only) | H23, H25, H27, H51, G02, G04, G06, G08, G09, G25, G28, M09, V12 | `/` #setup-title and FAQ, `/get-started/` #gs-title/#prereq-title/#install-title/#ops-title/#tested-title, README L117–119, `/privacy/` #site-title | CI-only: ci.yml/installer; older live only | label NOT RUN at 1.2.0 |
| Manual and container installs | G11, G12, M11 | `/get-started/` #manual and #container, README L136–149 | CI-only: ci.yml/container(-arm64); live at `91f9e6c` | label |
| Windows and native-OS claims | H24, G07, G10, G31, F17, M03, M15, M37, M48, L06, Q01, Q02, Q05, P13–P16 | `/` #setup-title, `/get-started/` #prereq-title/#windows/#tested-title, facts.py:172, README L20/L160–161/L259/L319–322, llms.txt L24, platforms.md L3–5/L7–35/L59 | CI-only: os-wheel, os-unit, native-inference | **explicit gap**: label native Windows NOT RUN |
| Unversioned platform "live" | F16, P01, P04–P12, P17 | facts.py:171 and platform copy | live only at `91f9e6c` and 0.2.0/1.1.0 | add the version or label |
| Docker Compose badged "fixture" | F21 | facts.py:176 | CI-only: ci.yml/container | relabel |
| CLI details without tests | G18, G23, I03, W05, W22, V09, N02, D08, H32b, G14b, G15b, W24b | `/get-started/` #see-why, #client-title and #first-title, README L105, `/` #expert-title, `/integrations/` #clients-title, `/how-it-works/` #rank-title, #rec-title and #api-title, `/privacy/` #gw-title, v1.2.0.md L16, preview #install-title | no test node asserts them | add fixtures or label |
| Restart semantics | G24 | `/get-started/` #ops-title | no evidence | label |
| Fixture-suite meta-claims | H38, I01, M14 | `/` #compat-title, `/integrations/` #int-title, README L158–159 | CI-only, and contradicted by the gaps | reword |
| Live badges without a version or date | FL01, FL03, FL04, FL06, FL07, FL08, FL10, FL12, FL13, FL14, FL15, W30, W35, I09, I11, I13, M24L, M26, M30L, M31L, M32L, M33L, M34L, M49, M55L | facts.py:154–170, `/how-it-works/` #api-title, `/integrations/` #backends-title and #new02-title, README L242–256/L330/L366 | live evidence exists only at 0.2.0, 0.3.0 or development commits | add the version or commit to each live label |
| Live claims with no record | FL09, FL11, D10 | facts.py:162 and 166, preview #continuation-title | no folder under `docs/live-runs/` | record or label |
| README legend and stale lines | M20, M28b, M35L | README L233–235, L250, L257 | wrong legend date; stale "when complete"; wrong link | correct |
| Dependency and compatibility claims | M13, M58, N07 | README L153–154/L388–389, v1.2.0.md L28 | no test | add tests (Phase 1 lean-core test) or label |
| ONNX fixture claim | M54b | README L359 | 6 onnx tests skipped locally | label or install the optional extra for the gate |
| 1.2.0 release verification versions | N05, N06 (K4) | `docs/releases/v1.2.0.md` L24 | the run README says 1.1.0; the alias ran on an unrecorded candidate | state the versions |
| Stale versions and labels | Y01, L05, S01, S05, S06 | `docs/roadmap.md` L3 (1.1.0), llms.txt L17 ("after 1.1"), `site/VALIDATION.md` L8/L20/L28 | stale | correct |
| Site checks and hosting | S02, V10, V11 | `site/VALIDATION.md` L9–15, `/privacy/` #site-title and #hosting | not test nodes; the live site is unverified | label |
| Platform matrix conflicts | K1–K5 | see the matrix section | CI-only or older-version evidence | WO 1.4 |
| API: "no response store" / "stateless gateway" | G-API-1 | `docs/clients/sdk-protocols.md:23`, L26–27 | contradicts the opt-in store (A10s, A10p, A13g, A13d) | add the phrase to `STALE_CLAIMS` and correct the copy |
| API: "Not run: a real model behind either protocol" | G-API-2 | `docs/protocols.md:17–18` | stale; live at 0.2.0 | correct with version scoping |
| API: SDK streaming/tools not run | G-API-3 | `docs/clients/sdk-protocols.md:7–8` | partly stale (live over HTTP at `b105a1ac`) | clarify "through the SDKs" |
| API: handler message "does not emulate stateful protocols" | G-API-4 | `src/modelsaar/server.py` L1740–1741 | stale beside the opt-in store; a code string | out of docs scope; record for a code order |
| API: route × method rows without an assertion | A19, A18g, A12d, A21 | `docs/protocols.md:36–37, 174`, `docs/clients/sdk-protocols.md:44`, `/how-it-works/` #api-title | no test sends these methods | add a fixture assertion or leave unstated |
| API: `json_schema` refusal when no deployment is verified | A05n | no site sentence states this 422; it was part of the old inventory row A05 (handler behaviour only) | the cited test asserts routing to the verified deployment, not the refusal | add a fixture before any copy states the refusal |
| API: successful `input_image` over Responses | A08p | `/how-it-works/` #api-title and `site/facts.py:155` ("image input over these translations remains fixture-tested") | only the non-vision 422 is asserted (A08n) | add a positive fixture or narrow the wording to Messages |

### WO 1.4: completed and open

The table above is the WO 1.1 gap list, kept as written. This section says which of those gaps WO 1.4 closed
and which it leaves open.

**Completed in WO 1.4** (each enforced by a test in `tests/test_site_stale_phrases.py`,
`tests/test_site_claims.py` or `tests/test_claim_coverage.py`):

* **Status banner.** No site source contains it; the launch drafts mention the old status only on lines dated
  "At the time of writing (October 2026)".
* **Release status.** The hero and the get-started callout cite H01s (the release's identity, fixture).
  Publication is labelled NOT RUN (H01, G01, G03; llms.txt L01).
* **Platform statements.** Every platform statement in `site/content/*.html` sits in an element with a claim.
  So does every `site/facts.py` platform row (P03 fixture; P01, P07, P13, F21 NOT RUN). Every OS mention and
  both tables in `docs/platforms.md` carry a claim comment, with no badge or status above its row. Windows is
  NOT RUN everywhere, with the CI note.
* **API statements.** Every Chat Completions, Responses, Messages and Conversations mention carries a claim
  reference: the site pages, the README, `docs/protocols.md`, `docs/clients/`, llms.txt (static and
  generated, as `[claims: …]`) and the API rows of `site/facts.py`. A Markdown or llms.txt statement that
  cites a NOT RUN row says "NOT RUN" in its own text.
* **API gaps.** G-API-1, G-API-2 and G-API-3 are corrected with version scoping. A 501 is stated only for named
  sub-routes, each a passing fixture row (A12g, A14c, A14i, A17, A18, A20, C00; D05 for the decision backend).
  DELETE with the store off (A12d) and the GET forms (A18g, A19) are stated as NOT RUN.
* **Live badges on the API rows.** FL01 and FL03 are versioned (FL01v, FL03v).
* **Supplemental rows kept apart.** The 30 rows WO 1.4 added sit in the two "Supplemental" subsections, not in
  the WO 1.1 tables, and `site/claims.json` records their origin. Each cites the test node or live record it
  rests on, or is NOT RUN. None is presented as a WO 1.1 row.

**Open after WO 1.4** (not done; listed so they are not read as handled):

* **G-API-4.** The `server.py` 501 message "does not emulate stateful protocols" is a code string and needs
  a code order.
* **Live badges without a version on other rows.** FL04, FL06–FL08, FL10, FL12–FL15, I09, I11, I13, M24L, M26,
  M30L, M32L–M34L, M49 and M55L stay NOT RUN in the registry. Only FL01 and FL03 were versioned.
* **Every other NOT RUN row in the gap table** keeps its status: publication, the demo, anecdotes,
  disclaimers, telemetry, CI-only installer and console claims, dependency claims and site hosting. WO 1.4
  labels them where they appear on the four pages it edited and in the platform and API statements. It
  produced no new evidence for them.
* **Sentences WO 1.4 did not change.** Every factual sentence WO 1.4 changed in the site, docs and launch
  sources names a registry row. A sentence it did not change is tagged only where it shares a line with an edit
  and an exact row exists. `tests/test_claim_coverage.py` enforces API and platform mentions, `SUPPORT` notes and
  current-release lines in the launch drafts. It cannot enforce the changed-sentence rule itself: "changed" is
  relative to a commit, so that rule is not a stable test.
* **Dated history in the launch drafts.** Lines dated "At the time of writing (October 2026)" describe the past
  and cite no row. Where such a line also states the current release, it cites H01s.
* **Built output.** `site/build.py` and `site/check_site.py` are NOT RUN: the `markdown` package is not
  installed.

## Limitations of this inventory

* **Scope.** The site also renders other `docs/*.md` pages (installation, routing, privacy, stable contract
  and more). This order covers only the sources WO 1.1 lists. Those other pages are not inventoried
  sentence by sentence, except the Phase 1 statements WO 1.13 registered in `docs/installation.md` and
  `docs/release.md` (T01–T10) and the Phase 4 statements WO 4.8 registered in `docs/privacy.md` and
  `docs/routing.md` (CB01–CB08).
* **Evidence-only sources.** `docs/roadmap-matrix.md` and `docs/verification-report.md` are used as evidence
  indexes. The verification report is dated history. Neither is inventoried row by row.
* **Live runs not re-verified.** Some live-run records are operator-reported. An example is the 0.2.0 canary,
  whose raw console log is not in the repository. Each is cited as recorded and was not re-verified.
* **Fixture means tests pass.** "fixture" means the cited tests pass. It does not mean they assert every word
  of the paraphrased claim. Where a part of a claim has no assertion, that part is a separate NOT RUN row.
