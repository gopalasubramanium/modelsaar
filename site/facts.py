"""Facts the website states about ModelSaar — kept in one place and, where possible, read from the
repository so the site cannot drift from the product.

Edit here, not in the page fragments. ``python site/build.py`` embeds these values.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REPO_URL = "https://github.com/gopalasubramanium/modelsaar"
CREATOR_NAME = "Gopala Subramanium"
CREATOR_URL = "https://me.sgopala.com"
PAYPAL_EMAIL = "gopalasubramanium@gmail.com"
LICENSE = "Apache-2.0"
STATUS = "stable"
VERSION_STRING = "1.1.0 (stable)"
STABLE_TAG = "v1.1.0"
STABLE_COMMIT = "a1a541ba6eeda39b5c82f81afa1b4786ce2767bc"
STABLE_RELEASE_URL = f"{REPO_URL}/releases/tag/{STABLE_TAG}"
PYPI_VERSION = "1.1.0"
PYPI_URL = f"https://pypi.org/project/modelsaar/{PYPI_VERSION}/"
INSTALL_SHA = "a1a541ba6eeda39b5c82f81afa1b4786ce2767bc"
INSTALL_BRANCH = "main"

# ---- the source tree versus the recorded release ------------------------------------------------
# The seven values above describe what is PUBLISHED (tag, PyPI, installer pin) and change only in the
# post-tag update, after the artifacts exist and were checked. The package version below is read from
# the source tree the site is built from. Between a release-preparation merge and that post-tag update
# the two differ; pages that describe what SOURCE_VERSION adds then say plainly that the installer and
# the package index still provide PYPI_VERSION (components.release_gap / release_gap_inline), and
# site/check_site.py requires that note for exactly as long as the versions differ.
SOURCE_VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "src/modelsaar/__init__.py").read_text(encoding="utf-8")).group(1)  # type: ignore[union-attr]
SOURCE_IS_RELEASED = SOURCE_VERSION == PYPI_VERSION
SOURCE_MINOR = ".".join(SOURCE_VERSION.split(".")[:2])
SOURCE_NOTES_PATH = f"/docs/releases/v{SOURCE_VERSION}/"
# What SOURCE_VERSION adds over the previous release, as the pages name it (one phrase; edit per release).
SOURCE_ADDS = "the admin console and research routing"
ADMIN_CONSOLE_URL = "http://127.0.0.1:8484/admin/ui"
ADMIN_KEY_COMMAND = "cat ~/.modelsaar/keys/admin_key"

# ---- one real request, shown on the home page (components.real_decision) --------------------------
# Supplied by the maintainer from the production gateway after the research-routing fix was deployed.
# Only what is listed here is published: no host name or address, no request id, no key, no text of the
# conversation. `chosen` names the model that answered (None would show the two as tied without marking either).
PRODUCTION_EXAMPLE = {
    "when": "December 2026",
    "client": "Hermes Agent",
    "asked": "the official titles of RFC 9110 and RFC 9111, with sources",
    "task": "research",
    "candidates": [
        {"label": "Qwen3.8", "trials": 5, "joint": "1.0"},
        {"label": "Qwen4", "trials": 5, "joint": "1.0"},
    ],
    "chosen": "Qwen3.8",
    "decided_by": "estimated latency and memory footprint",
    "tool": "web_search",
    "links": [("RFC 9110", "https://www.rfc-editor.org/rfc/rfc9110"), ("RFC 9111", "https://www.rfc-editor.org/rfc/rfc9111")],
}

HOSTING_NOTE = ("The site is published as static files from the project repository through GitHub Pages (GitHub, Inc.), whose "
    "servers keep the access logs described above. The domain's DNS is managed at Cloudflare; no Cloudflare proxy "
    "or analytics feature is enabled for this site.")

TAGLINE = "One address for your local AI."
TAGLINE_LONG = (
    "ModelSaar is an open-source gateway that connects the AI apps you already use to the models you "
    "already run. Each request goes to a suitable available model, chosen from the task, verified "
    "model capabilities and the limits you set — with a decision you can inspect."
)

# ---- commands shown on the site (tested by site/check_site.py against the real CLI) --------------
INSTALL_ONE_LINER = "curl -fsSL https://modelsaar.com/install.sh | sh"
INSTALL_INSPECT = "curl -fsSL https://modelsaar.com/install.sh -o install.sh && less install.sh && sh install.sh"
INSTALL_UV = f"uv tool install git+{REPO_URL}@{{sha}}"
INSTALL_PIPX = f"pipx install git+{REPO_URL}@{{sha}}"
INSTALL_PIP = f"python3 -m venv ~/modelsaar-env && ~/modelsaar-env/bin/pip install git+{REPO_URL}@{{sha}}"
INSTALL_SOURCE = f"git clone {REPO_URL} && cd modelsaar && git checkout {{sha}} && python3 -m venv .venv && . .venv/bin/activate && pip install -e ."
# After the one-line installer `init` has already run (it wrote config + keys and discovered models), so
# the next command is `serve`; `init` belongs to the manual-install path only (it refuses to overwrite
# an existing config).
# Native Windows: the Python wheel in a virtual environment (the shell installer is for macOS, Linux and WSL2).
INSTALL_WINDOWS = (
    "py -3.12 -m venv .venv\n"
    ".\\.venv\\Scripts\\python.exe -m pip install modelsaar=={v}\n"
    ".\\.venv\\Scripts\\modelsaar.exe init\n"
    ".\\.venv\\Scripts\\modelsaar.exe serve"
)
# The published container image with the repository's example configuration for Ollama on the host
# (the flags scripts/compose-smoke.sh runs in CI with a locally built image).
DOCKER_RUN = (
    "curl -fsSLO https://raw.githubusercontent.com/gopalasubramanium/modelsaar/{tag}/examples/config.docker.yaml\n"
    "docker run -d --name modelsaar -p 127.0.0.1:8484:8484 \\\n"
    "  -v modelsaar-data:/data -v \"$(pwd)/config.docker.yaml:/data/config.yaml:ro\" \\\n"
    "  --add-host host.docker.internal:host-gateway \\\n"
    "  ghcr.io/gopalasubramanium/modelsaar:{tag}\n"
    "docker exec modelsaar modelsaar keys show --reveal"
)
# No models and no GPU: the package's simulated backend. Uses the recorded release so the command works today.
DEMO_TRY = "python3 -m venv .venv && . .venv/bin/activate\npip install modelsaar=={v}\nmodelsaar demo"
FIRST_USE = "modelsaar serve"
FIRST_USE_MANUAL = "modelsaar init\nmodelsaar serve"
FIRST_USE_CHECK = "modelsaar test"
GATEWAY_URL = "http://127.0.0.1:8484/v1"
# Terminal command that PRINTS the key; the printed line (starts with msk_) is what goes into a GUI field.
KEY_COMMAND = "head -1 ~/.modelsaar/keys/api_keys"
KEY_PLACEHOLDER = "msk_…  (the line printed by the command above)"
CLIENT_CONFIG_COMMANDS = {
    "Open WebUI": "modelsaar client-config open-webui",
    "OpenCode": "modelsaar client-config opencode",
    "OpenCode (V2 config)": "modelsaar client-config opencode-v2",
    "OpenClaw": "modelsaar client-config openclaw",
    "Hermes Agent": "modelsaar client-config hermes",
}


def client_config_list_html() -> str:
    """One command per client (separate commands, never a shell pipeline)."""
    return "<ul>" + "".join(f"<li>{name}: <code>{cmd}</code></li>" for name, cmd in CLIENT_CONFIG_COMMANDS.items()) + "</ul>"


def install_cmds() -> dict[str, str]:
    return {
        "windows": INSTALL_WINDOWS.format(v=PYPI_VERSION),
        "docker": DOCKER_RUN.format(tag=STABLE_TAG),
        "uv": INSTALL_UV.format(sha=INSTALL_SHA),
        "pipx": INSTALL_PIPX.format(sha=INSTALL_SHA),
        "pip": INSTALL_PIP.format(sha=INSTALL_SHA),
        "source": INSTALL_SOURCE.format(sha=INSTALL_SHA),
    }


# ---- test counts quoted on the site (filled from the executed runs recorded in docs/verification-report.md;
#      check_site.py verifies they match the number of test functions collected at the pinned revision) ----
class _Counts(dict):
    __getattr__ = dict.__getitem__


TEST_COUNTS = _Counts(total=810, reviewer=29, sandbox=7)  # Non-live tests collected at the built revision.


# ---- support matrix: one row per claim, with the kind of evidence behind it ------------------------
# evidence: "fixture" = automated tests against the controlled fake backend (the repository's test suite,
#                       run locally by the author and by CI on every push —
#                       a CI *definition* is not a CI *run*);
#           "live"    = exercised against a real backend (see docs/verification-report.md);
#           "docs"    = configuration documented from the client's primary documentation, not run;
#           "not-run" = nothing executed.
SUPPORT = [
    {"kind": "Interface", "item": "OpenAI-compatible Chat Completions (`/v1/chat/completions`, streaming SSE), `/v1/models`, `/healthz`, `/readyz`", "evidence": "fixture, live", "note": "Legacy `/v1/completions` returns an explicit 501."},
    {"kind": "Interface", "item": "OpenAI Responses (`/v1/responses`, stateless subset) and Anthropic Messages (`/v1/messages`) as fail-closed translations (0.2)", "evidence": "fixture, live", "note": "Live: 2026-12-05 on the GX10 at the commit tagged v0.2.0 — plain requests by direct HTTP and through the official OpenAI and Anthropic Python SDKs (operator-reported; `docs/live-runs/2026-12-05-gx10-0.2.0-canary/`); protocol behaviour only. On the development gateway, both protocols streamed a structured function call and answered with a fresh value from the client tool result. Image input over these two translations remains fixture-tested."},
    {"kind": "Interface", "item": "Stored Responses (`store`, `previous_response_id`, retrieval, deletion) through the opt-in local response store (0.2)", "evidence": "fixture, live", "note": "On a private GX10 gateway, stored creation, retrieval, a follow-up that recalled the first turn and deletion all passed."},
    {"kind": "Interface", "item": "`/v1/guardrails`, `/v1/ocr` (optional layout stage), `/v1/vote`, `/v1/feedback`; audio and inline video input; image/audio/video embedding items (0.2)", "evidence": "fixture, live", "note": "GLM-OCR read a synthetic label, gemma4:e2b identified a spoken number, two real models voted, and the gateway recorded feedback. The development gateway also served native Ollama image and audio embeddings. See the roadmap matrix for evidence by pipeline."},
    {"kind": "Interface", "item": "`/v1/decisions` and the decision-model classifier (opt-in)", "evidence": "fixture, live", "note": "Live: one three-request smoke test on 2026-10-28; nothing about answer quality or routing benefit."},
    {"kind": "Interface", "item": "`/v1/embeddings` with identity-anchored alias contracts", "evidence": "fixture, live", "note": "GX10 testing exposed a mismatch between internal and output width. The development fix returned valid 768-dimensional vectors for embeddinggemma-2."},
    {"kind": "Backend", "item": "Ollama (discovery via `/api/tags`, `/api/show`, `/api/ps`; inference via its OpenAI-compatible layer)", "evidence": "fixture, live", "note": "GX10 tests cover discovery, serving, managed load, lease protection and unload. A private two-slot runtime confirmed per-slot context."},
    {"kind": "Backend", "item": "Generic OpenAI-compatible server (vLLM, llama.cpp server, LM Studio, …) with declared models; runtime tokenizers and served-context detection for vLLM and llama.cpp, llama-swap composition (0.2)", "evidence": "fixture, live", "note": "vLLM and llama.cpp both served chat and matched token counts against actual prompt usage. llama-swap started a model on demand and confirmed unload."},
    {"kind": "Client", "item": "Open WebUI", "evidence": "docs, live", "note": "An operator-run native knowledge search executed in Open WebUI and returned a tool result to the same model during RC testing."},
    {"kind": "Client", "item": "OpenClaw", "evidence": "docs, live", "note": "Read a synthetic file using OpenClaw’s own tool and returned its value."},
    {"kind": "Client", "item": "OpenCode (V1 and V2 config schemas)", "evidence": "docs, live", "note": "OpenCode V2 completed a real file-tool turn using the generated context and output limits. V1 configuration is documented."},
    {"kind": "Client", "item": "Hermes Agent", "evidence": "docs, live", "note": "Hermes read a synthetic file after a successful continuation probe on the Ollama deployment."},
    {"kind": "Client", "item": "Odysseus (plain OpenAI endpoint; its `session_id` / `cache_prompt` hints are consumed by the gateway)", "evidence": "fixture, live", "note": "The operator exercised a web-search turn and its reasoning-history follow-up in Odysseus using a scoped continuation declaration on rc.1."},
    {"kind": "Behaviour", "item": "Tool calls and tool-result continuation on the same deployment; session pinning via `X-ModelSaar-Session` / `X-OpenWebUI-Chat-Id`", "evidence": "fixture, live", "note": "Live: direct HTTP checks (`scripts/live_client_checks.py`), not a client's own workflow."},
    {"kind": "Behaviour", "item": "Strict JSON schema, image input and context-size routing; unsupported media rejected before dispatch", "evidence": "fixture, live", "note": ""},
    {"kind": "Behaviour", "item": "Pool memory budgets (incl. assumed residency between polls), uncertain-occupancy holds on stream/probe/embedding timeouts, probes under gateway admission", "evidence": "fixture, live", "note": "A private runtime test observed memory at two contexts. Timeout and uncertain-hold behavior is covered by controlled tests."},
    {"kind": "Behaviour", "item": "Opt-in in 0.2: cascades, bounded voting over closed choices, replica scheduling across backends, learning from feedback with a holdout gate, the LLM-judge pass", "evidence": "fixture, live", "note": "Two-host routing, cascade escalation, a closed-choice vote, a judge and feedback-policy activation and rollback all ran with real models on synthetic inputs. Routing benefit on typical user traffic remains unmeasured."},
    {"kind": "Platform", "item": "macOS (arm64) and Linux (x86_64): source install, gateway, probes, evaluation; Linux (arm64): installer install, upgrade and rollback, gateway", "evidence": "live", "note": "The one-line installer covers Windows through WSL2 only; for native Windows see the next row."},
    {"kind": "Platform", "item": "Native Linux, macOS and Windows: the installed wheel (init, discover, serve, authenticated chat and streaming, clean stop, upgrade in place from 0.3.0) and the full non-live test suite", "evidence": "fixture, live", "note": "A clean installed wheel and an upgrade from 0.3.0 passed on all three operating systems. A separate native llama.cpp workflow generated and streamed text on Windows x64, macOS arm64 and Linux x64. Windows ACLs and Windows service installation remain operator responsibilities."},
    {"kind": "Behaviour", "item": "Slow and saturated deployments: observed serving latency and expected wait per candidate (`routing.load`, default `observe`), opt-in load-aware selection (`prefer`) and time budgets (`max_wait_ms`, `max_latency_ms`)", "evidence": "fixture, live", "note": "On one controlled two-host run, 0.3.0 returned 503 while the opt-in policy served the request on a Mac CPU model during GX10 contention. This establishes behavior on that workload. Operators can inspect estimates on their own traffic in the default observation mode."},
    {"kind": "Behaviour", "item": "Research requests (1.1): explicit research or sourcing intent in the current user message decides the task, whatever the client's tool list suggests; ranking on trial counts the operator imports (`modelsaar research`, `routing.research`)", "evidence": "fixture, live", "note": "Live: one real Hermes Agent request on the maintainer's gateway, shown on the home page. It establishes that the mechanism ran there; it is not a measurement of answer quality. No trial data of any model ships with ModelSaar, and intent is recognised from English phrases only."},
    {"kind": "Interface", "item": "Admin console at `/admin/ui` (1.1): dashboard, a plain-language explanation of every routing decision, and an allowlist of routing settings with preview, apply and undo", "evidence": "fixture", "note": "Server tests, Chromium browser tests with accessibility rule checks in light and dark from 320 px up, and the installed wheel's console on Linux, macOS and Windows runners. Other browsers and screen readers have not been tested. Not part of the stable contract."},
    {"kind": "Platform", "item": "Docker Compose (gateway only; models stay with your runtime)", "evidence": "fixture", "note": "Fresh-volume start is checked by `scripts/compose-smoke.sh`, which CI runs on x86_64 and arm64 for every commit against the controlled fake backend."},
]


# ---- benchmark numbers: read from the committed live-run reports -----------------------------------
# Every number the site quotes about routing quality comes from these report files at build time. The
# runs are listed newest-last; "pass1b" is the owner-accepted Stage B Pass 1 result. Comparisons between
# runs that used different Ollama versions are cross-runtime and the site says so; no run isolates the
# effect of a single added model.
LIVE_RUNS = {
    "pass1b": {
        "dir": "docs/live-runs/2026-10-15-gx10-stage-b-pass1", "report": "stage-b-pass1b.json", "records": "stage-b-pass1b.records.jsonl",
        "label": "Stage B Pass 1 (accepted result, run “Pass 1b”)", "date": "2026-10-15", "ollama": "0.40.3", "models": "four models",
    },
    "pass2": {
        "dir": "docs/live-runs/2026-10-16-gx10-stage-b-pass2", "report": "stage-b-pass2.json", "records": "stage-b-pass2.records.jsonl",
        "label": "Stage B Pass 2 (qwen3-coder-next added; cross-runtime)", "date": "2026-10-16", "ollama": "0.40.5", "models": "five models",
    },
    "stagec": {
        "dir": "docs/live-runs/2026-10-24-gx10-stage-c", "report": "stage-c.json", "records": "stage-c.records.jsonl",
        "label": "Stage C (all eight roadmap models)", "date": "2026-10-24", "ollama": "0.40.5", "models": "eight models",
    },
}
HISTORICAL_RUN_DIR = "docs/live-runs/2026-10-11-gx10-hardening"  # three models, scorer 2026.10.11-2, Ollama 0.32.13; superseded, kept as history
LIVE_RUN_DIR = ROOT / LIVE_RUNS["pass1b"]["dir"]


def live_eval(run: str = "pass1b") -> dict:
    meta = LIVE_RUNS[run]
    rdir = ROOT / meta["dir"]
    rep = json.loads((rdir / meta["report"]).read_text(encoding="utf-8"))
    rows = []
    for name, v in rep["results"].items():
        rows.append(
            {
                "policy": name,
                "success": v["success"],
                "ci": v["ci95"],
                "completion": v["completion_rate"],
                "violations": v["capability_violations"],
                "p50": v["p50_ms"],
                "p95": v["p95_ms"],
                "n": v["n_scored"],
            }
        )
    # auto's selection distribution and the paired auto-vs-fixed-strong outcome, from the per-request records
    strong = rep["calibration"]["fixed_strong"]
    auto: dict[str, dict] = {}
    fixed: dict[str, dict] = {}
    for line in (rdir / meta["records"]).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("policy") == "auto":
            auto[r["task"]] = r
        elif r.get("policy") == f"test:{strong}":
            fixed[r["task"]] = r
    selection: dict[str, int] = {}
    for r in auto.values():
        key = (r.get("deployment") or r["model"]).split("/", 1)[1]
        selection[key] = selection.get(key, 0) + 1
    tasks = sorted(auto)
    auto_only = [t for t in tasks if auto[t].get("ok") and not fixed.get(t, {}).get("ok")]
    strong_only = [t for t in tasks if fixed.get(t, {}).get("ok") and not auto[t].get("ok")]
    return {
        "run": run,
        "label": meta["label"],
        "date": meta["date"],
        "ollama": meta["ollama"],
        "models": meta["models"],
        "dir": meta["dir"],
        "generated_at": rep["generated_at"],
        "deployments": rep["deployments"],
        "n_calib": rep["n_calib"],
        "n_test": rep["n_test"],
        "conditions": rep["conditions"],
        "sandbox": rep["sandbox"],
        "rows": rows,
        "routing": rep["routing"],
        "per_deployment": rep["per_deployment_test"],
        "calibration": rep["calibration"],
        "fixed_strong": strong.split("/", 1)[1],
        "fixed_fast": rep["calibration"]["fixed_fast"].split("/", 1)[1],
        "auto_successes": sum(1 for r in auto.values() if r.get("ok")),
        "strong_successes": sum(1 for r in fixed.values() if r.get("ok")),
        "auto_only": auto_only,
        "strong_only": strong_only,
        "selection": dict(sorted(selection.items(), key=lambda kv: -kv[1])),
        "auto_row": next(r for r in rows if r["policy"].startswith("auto")),
        "strong_row": next(r for r in rows if r["policy"].startswith("fixed-strong")),
        "fast_row": next(r for r in rows if r["policy"].startswith("fixed-fast")),
    }


CLASSIFIER_RUN_DIR = "docs/live-runs/2026-10-25-gx10-classifier-comparison"  # classifier OFF/ON comparison, 2026-10-25, Ollama 0.40.5


def classifier_comparison() -> dict:
    """Numbers of the classifier OFF/ON comparison, read from its derived files (comparison.json, acceptance.json)."""
    rdir = ROOT / CLASSIFIER_RUN_DIR
    cmp = json.loads((rdir / "comparison.json").read_text(encoding="utf-8"))
    acc = json.loads((rdir / "acceptance.json").read_text(encoding="utf-8"))
    on = cmp["on"]
    counters = on["gateway_classifier_counters"]["last"]
    twin = cmp["off_twin_compromised"]["record_status_counts"]
    return {
        "dir": CLASSIFIER_RUN_DIR,
        "date": on["generated_at"][:10],
        "model": cmp["classifier_config"]["model"],
        "timeout_ms": int(cmp["classifier_config"]["timeout_s"] * 1000),
        "calls": counters["calls"],
        "timeouts": counters["timeouts"],
        "auto_consulted": len(cmp["classifier_consulted_tasks_auto"]),
        "auto_timeouts": on["report_classifier"]["timeouts"],
        "overhead_p95_ms": on["report_overhead"]["p95"],
        "overhead_median_ms": on["overhead_ms"]["median"],
        "auto_successes": on["auto_successes"],
        "reference_successes": cmp["off_reference_pass1b"]["auto_successes"],
        "gain": cmp["decision_rule"]["success_gain_on_minus_off"],
        "twin_422": twin.get("422", 0),
        "twin_200": twin.get("200", 0),
        "failed_targets": [c["target"] for c in acc["checks"] if c["result"].startswith("FAIL")],
    }


# ---- decision-model release candidate (GitHub-only pre-release; opt-in, experimental; not a stable release) ----
PREVIEW_COMMIT = "6075cdcf3b0952d4213a7899438f5fe546e95d19"  # main with POST /v1/decisions (#18) and classifier mode: decision (#17)
RC1_TAG = "v0.1.0-rc.1"  # first GitHub pre-release tag (2026-10-28); its src/ + pyproject.toml are byte-identical to PREVIEW_COMMIT; kept available unchanged
RC1_COMMIT = "5b947f2859a7cce6af69ecc28436222233cbeebd"
RC_TAG = "v0.1.0-rc.2"  # current GitHub pre-release tag (2026-10-29): rc.1 + the continuation probe and the corrected 422 remedy (PR #22)
RC_COMMIT = "7e7579825a2d37c238b04fbbb2d3a225119600f0"  # the main commit the tag points to (squash-merge of PR #22); site/check_site.py does not verify tags — the tag gate did
RC_RELEASE_URL = f"{REPO_URL}/releases/tag/{RC_TAG}"
RC1_RELEASE_URL = f"{REPO_URL}/releases/tag/{RC1_TAG}"
PREVIEW_SMOKE_DIR = "docs/live-runs/2026-10-28-decision-preview-smoke"
CONTINUATION_PROBE_DIR = "docs/live-runs/2026-10-29-rc2-continuation-probe"  # the one live run of the rc.2 continuation probe (qwen3.8 on the GX10)
PREVIEW_INSTALL = (
    "git clone https://github.com/gopalasubramanium/modelsaar.git modelsaar-preview && cd modelsaar-preview\n"
    f"git checkout {RC_TAG}                                               # the pre-release tag = commit {RC_COMMIT[:12]}\n"
    "python3 -m venv .venv && . .venv/bin/activate && pip install -e .     # or: uv venv && . .venv/bin/activate && uv pip install -e .\n"
    "export MODELSAAR_HOME=~/.modelsaar-preview                           # separate config, keys and state: your normal install is untouched\n"
    "modelsaar init --port 8485                                            # or: --endpoint http://host:11434 --type ollama\n"
    "modelsaar discover                                                    # a decision model shows role \"decision\"\n"
    "modelsaar serve"
)
PREVIEW_CONTINUATION_PROBE = (
    "# in a second shell, same MODELSAAR_HOME, while `modelsaar serve` is running (the probe goes through the gateway admission control)\n"
    "export MODELSAAR_HOME=~/.modelsaar-preview\n"
    "modelsaar probe ollama/<model> --which continuation          # one bounded two-turn request; uses local compute\n"
    "# the report prints continuation: supported | unsupported | unknown with the reason; re-run on unknown"
)
PREVIEW_CONTINUATION_OVERRIDE = (
    "deployments:\n"
    "  - backend: ollama\n"
    "    model: <model>           # e.g. qwen3.8:latest\n"
    "    capabilities: { continuation: supported }   # operator provenance; no probe needed"
)
PREVIEW_DECISIONS_REQUEST = (
    "curl -s http://127.0.0.1:8485/v1/decisions \\\n"
    "  -H \"Authorization: Bearer $(head -1 ~/.modelsaar-preview/keys/api_keys)\" -H 'Content-Type: application/json' \\\n"
    "  -d '{\"model\": \"auto\", \"state\": \"Our checkout has returned 500 errors since 9am.\",\n"
    "       \"questions\": {\"label\": {\"type\": \"choice\", \"instructions\": \"Which label fits this ticket?\",\n"
    "                                \"criteria\": {\"bug\": \"Software errors\", \"billing\": \"Payments and refunds\", \"account\": \"Login and account access\"}},\n"
    "                      \"urgent\": {\"type\": \"noul\", \"instructions\": \"Is the ticket urgent?\"}}}'"
)
PREVIEW_CLASSIFIER_YAML = (
    "routing:\n"
    "  classifier:\n"
    "    enabled: true\n"
    "    mode: decision\n"
    "    backend: ollama\n"
    "    model: nimble            # a deployment with role decision (modelsaar discover)\n"
    "    only_when_ambiguous: true\n"
    "    timeout_s: 2.0"
)


def decision_preview() -> dict:
    """The preview's live smoke-test record, read from docs/live-runs at build time (never hand-copied)."""
    d = json.loads((ROOT / PREVIEW_SMOKE_DIR / "SMOKE.json").read_text(encoding="utf-8"))
    d["dir"] = PREVIEW_SMOKE_DIR
    return d


def continuation_probe() -> dict:
    """The one live run of the rc.2 continuation probe, read from docs/live-runs at build time (never hand-copied)."""
    d = json.loads((ROOT / CONTINUATION_PROBE_DIR / "PROBE.json").read_text(encoding="utf-8"))
    d["dir"] = CONTINUATION_PROBE_DIR
    return d


def decision_preview_rows_html() -> str:
    """Table rows for the preview page's smoke-test table, built from SMOKE.json (content fragments have no loops)."""
    from html import escape as e

    rows = []
    for r in decision_preview()["requests"]:
        req = f"<code>{e(r['endpoint'])}</code>, <code>model: {e(r['model'])}</code>" + (f" — {e(r['note'])}" if r.get("note") else "")
        if "answers" in r:
            lab = r["answers"]["label"]
            probs = ", ".join(f"{e(k)} {v}" for k, v in lab["probabilities"].items())
            res = f"<code>label</code> → <strong>{e(lab['choice'])}</strong> ({probs}), confidence {lab['confidence']}; <code>urgent</code> noul {r['answers']['urgent']['noul']}"
        else:
            c = r["classifier"]
            res = f"classifier used, status <code>{e(str(c['status']))}</code>: task <code>{e(str(c['task']))}</code>, probability {c['confidence']}, {c['latency_ms']} ms; then routed to the chat model shown"
        rows.append(f"<tr><td>{r['n']}</td><td>{req}</td><td>{r['http']}</td><td>{r['seconds']} s</td><td><code>{e(r['deployment'])}</code></td><td>{res}</td></tr>")
    return "".join(rows)


def decision_preview_observations_html() -> str:
    from html import escape as e

    return "".join(f"<li>{e(o)}</li>" for o in decision_preview()["observations"])


def seconds(ms: float) -> str:
    return f"{ms / 1000:.2f} s"


# ---- structured data -------------------------------------------------------------------------------
def jsonld_home(site_url: str, commit: str) -> list[dict]:
    return [
        {
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": "ModelSaar",
            "url": site_url,
            "description": TAGLINE_LONG,
        },
        {
            "@context": "https://schema.org",
            "@type": "SoftwareSourceCode",
            "name": "ModelSaar",
            "description": TAGLINE_LONG,
            "codeRepository": REPO_URL,
            "author": {"@type": "Person", "name": CREATOR_NAME, "url": CREATOR_URL},
            "programmingLanguage": "Python",
            "runtimePlatform": "Python 3.10+",
            "license": "https://www.apache.org/licenses/LICENSE-2.0",
            "url": site_url,
            "version": VERSION_STRING,
        },
    ]


def jsonld_page(site_url: str, path: str, title: str, desc: str) -> list[dict]:
    crumbs = [{"@type": "ListItem", "position": 1, "name": "Home", "item": site_url + "/"}]
    parts = [p for p in path.strip("/").split("/") if p]
    acc = ""
    for i, p in enumerate(parts, start=2):
        acc += "/" + p
        crumbs.append({"@type": "ListItem", "position": i, "name": title if i == len(parts) + 1 else p.replace("-", " "), "item": site_url + acc + "/"})
    return [
        {"@context": "https://schema.org", "@type": "WebPage", "name": title, "description": desc, "url": site_url + path, "isPartOf": {"@type": "WebSite", "name": "ModelSaar", "url": site_url}},
        {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": crumbs},
    ]


def llms_txt(site_url: str, pages: list[tuple[str, str, str]]) -> str:
    lines = [
        "# ModelSaar",
        "",
        f"> {TAGLINE_LONG}",
        "",
        f"ModelSaar is {LICENSE}-licensed open source ({REPO_URL}). Status: {STATUS}; current release {STABLE_TAG} ({STABLE_RELEASE_URL}), available through the pinned installer, PyPI and the public container registry "
        f"(`pip install modelsaar=={PYPI_VERSION}` in a virtual environment; tagged commit {STABLE_COMMIT}). "
        "It is an OpenAI-compatible HTTP gateway (Chat Completions incl. streaming, /v1/models, /v1/embeddings; from 0.2 also a stateless "
        "/v1/responses subset and Anthropic-style /v1/messages) that routes each request to one of the "
        "model deployments you run (Ollama first; any OpenAI-compatible server with declared models) using the request's requirements, verified "
        "capability evidence, locality/privacy policy, health and capacity, and records a decision you can inspect. By default it never downloads models, and it "
        "never executes a client's tools.",
        "",
        f"The source tree this site is built from is version {SOURCE_VERSION}"
        + (f", the current release. Version {SOURCE_MINOR} adds {SOURCE_ADDS}" if SOURCE_IS_RELEASED else f", which adds {SOURCE_ADDS} and is being released; until the release facts above name it, the installer and the package index provide {PYPI_VERSION} without them")
        + ": an admin console at /admin/ui (health, recent requests with a plain-language explanation of each routing decision, an allowlist of routing settings with preview, apply and undo) and research requests "
        "recognised from the current user message and ranked on trial counts the operator imports. ModelSaar does not judge the quality of individual answers and does not check citations.",
        "",
        "## Pages",
        "",
    ]
    for path, title, desc in pages:
        lines.append(f"- [{title}]({site_url}{path}): {desc}")
    lines += [
        "",
        "## Source documentation (authoritative)",
        "",
        f"- [README]({REPO_URL}#readme)",
        f"- [docs/]({REPO_URL}/tree/main/docs)",
        f"- [Verification report]({REPO_URL}/blob/main/docs/verification-report.md)",
        "",
    ]
    return "\n".join(lines)
