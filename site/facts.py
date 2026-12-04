"""Facts the website states about ModelSaar — kept in one place and, where possible, read from the
repository so the site cannot drift from the product.

Edit here, not in the page fragments. ``python site/build.py`` embeds these values.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REPO_URL = "https://github.com/gopalasubramanium/modelsaar"
CREATOR_NAME = "Gopala Subramanium"
CREATOR_URL = "https://me.sgopala.com"
PAYPAL_EMAIL = "gopalasubramanium@gmail.com"
LICENSE = "Apache-2.0"
STATUS = "public alpha"  # still alpha-classified; the first stable VERSION TAG is STABLE_TAG (the earlier tags RC1_TAG / RC_TAG are GitHub-only pre-releases)
VERSION_STRING = "0.2.0 (public alpha; version tag v0.2.0)"
STABLE_TAG = "v0.2.0"  # tag on STABLE_COMMIT; release.yml publishes PyPI + GHCR for it (their state is on the release page, not asserted here)
STABLE_COMMIT = "31b8dc68de6a5a14b93a959391702920ac423f5d"  # main: merge of PR #26; all checks green; isolated install/upgrade/rollback + live protocol checks on the GX10 ran on this commit (2026-12-05)
STABLE_RELEASE_URL = "https://github.com/gopalasubramanium/modelsaar/releases/tag/v0.2.0"
# Distribution of STABLE_TAG, as checked on 2026-12-05 (release workflow run 47398483224, all five jobs green).
# PyPI: pypi.org's JSON API lists both files with the sha256 digests the workflow's build job printed, and
#   `pip install modelsaar==0.2.0` in a fresh virtual environment gave `modelsaar 0.2.0`.
# Container: the workflow's image-manifest job log shows IMAGE_DIGEST pushed for IMAGE_REF with linux/amd64 and
#   linux/arm64. That it resolves WITHOUT a GitHub login is recorded in the GitHub release text by the release
#   operator ("operator" below); the site build cannot reach the registry and does not re-check it.
RELEASE_RUN_URL = "https://github.com/gopalasubramanium/modelsaar/actions/runs/47398483224"
PYPI_VERSION = "0.2.0"
PYPI_URL = "https://pypi.org/project/modelsaar/0.2.0/"
PYPI_WHEEL_SHA256 = "11da689e497a75724f2594c9f43241ef6abfafcaa59b6980deb87cbe4e541c53"  # modelsaar-0.2.0-py3-none-any.whl
PYPI_SDIST_SHA256 = "49c462ccd744853dcb26d998168c9210937c6086f7d496196c4902c0aabb1944"  # modelsaar-0.2.0.tar.gz
PYPI_VERIFIED = "2026-12-05"
IMAGE_REF = "ghcr.io/gopalasubramanium/modelsaar:v0.2.0"
IMAGE_DIGEST = "sha256:fb8633d09c6a666fd024719f0d22557d639e20ee139a0fa3a0377a4bfee01055"  # multi-platform manifest (amd64 b747dd14…, arm64 b6104825…)
IMAGE_ANON_PULL = "operator"  # "operator" = stated in the release text by the release operator; "unverified" = nobody recorded it

# The revision the public installer pins. Must be a commit that is PUBLIC on GitHub and whose CI checks
# passed. Update this together with install.sh after each verified hardening-branch update.
INSTALL_SHA = "31b8dc68de6a5a14b93a959391702920ac423f5d"  # = STABLE_COMMIT, the commit tagged v0.2.0 (previous pin: cf56cdd3416d8c853b64111b9b40211e5b126031, 0.1.0); build.py embeds it in install.sh
INSTALL_BRANCH = "main"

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
INSTALL_PYPI = f"python3 -m venv ~/modelsaar-env && ~/modelsaar-env/bin/pip install modelsaar=={PYPI_VERSION}"  # the same package as the tagged commit, from PyPI
INSTALL_SOURCE = f"git clone {REPO_URL} && cd modelsaar && git checkout {{sha}} && python3 -m venv .venv && . .venv/bin/activate && pip install -e ."
# After the one-line installer `init` has already run (it wrote config + keys and discovered models), so
# the next command is `serve`; `init` belongs to the manual-install path only (it refuses to overwrite
# an existing config).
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
        "uv": INSTALL_UV.format(sha=INSTALL_SHA),
        "pipx": INSTALL_PIPX.format(sha=INSTALL_SHA),
        "pip": INSTALL_PIP.format(sha=INSTALL_SHA),
        "source": INSTALL_SOURCE.format(sha=INSTALL_SHA),
        "pypi": INSTALL_PYPI,
    }


# ---- test counts quoted on the site (filled from the executed runs recorded in docs/verification-report.md;
#      check_site.py verifies they match the number of test functions collected at the pinned revision) ----
class _Counts(dict):
    __getattr__ = dict.__getitem__


TEST_COUNTS = _Counts(total=405, reviewer=29, sandbox=6)  # pytest --collect-only -m 'not live' at the built revision (roadmap/v0.2: protocols, tokenization, lifecycle, pipelines, cascades, learning, judge, response store, ensembles, replica scheduling, video, OCR layout; 2026-12-05)


# ---- support matrix: one row per claim, with the kind of evidence behind it ------------------------
# evidence: "fixture" = automated tests against the controlled fake backend (the repository's test suite,
#                       run locally by the author and by CI on every push —
#                       a CI *definition* is not a CI *run*);
#           "live"    = exercised against a real backend (see docs/verification-report.md);
#           "docs"    = configuration documented from the client's primary documentation, not run;
#           "not-run" = nothing executed.
SUPPORT = [
    {"kind": "Interface", "item": "OpenAI-compatible Chat Completions (`/v1/chat/completions`, streaming SSE), `/v1/models`, `/healthz`, `/readyz`", "evidence": "fixture, live", "note": "Legacy `/v1/completions` returns an explicit 501."},
    {"kind": "Interface", "item": "OpenAI Responses (`/v1/responses`, stateless subset) and Anthropic Messages (`/v1/messages`) as fail-closed translations (0.2)", "evidence": "fixture, live", "note": "Live: 2026-12-05 on the commit tagged v0.2.0 — one small request each by direct HTTP and through the official OpenAI and Anthropic Python SDKs, against one model (operator-reported); protocol behaviour only. Streaming, tools and images over these two protocols are fixture-tested only."},
    {"kind": "Interface", "item": "Stored Responses (`store`, `previous_response_id`, retrieval, deletion) through the opt-in local response store (0.2)", "evidence": "fixture", "note": "Off by default; live, only the default refusal (HTTP 400) was observed. Not run with a client that relies on stored state."},
    {"kind": "Interface", "item": "`/v1/guardrails`, `/v1/ocr` (optional layout stage), `/v1/vote`, `/v1/feedback`; audio and inline video input; image/audio/video embedding items (0.2)", "evidence": "fixture", "note": "No real guardrail, OCR, layout, audio or video model has been run through them. Multimodal embeddings and video are not available through Ollama."},
    {"kind": "Interface", "item": "`/v1/decisions` and the decision-model classifier (opt-in)", "evidence": "fixture, live", "note": "Live: one three-request smoke test on 2026-10-28; nothing about answer quality or routing benefit."},
    {"kind": "Interface", "item": "`/v1/embeddings` with identity-anchored alias contracts", "evidence": "fixture", "note": "Real-model embeddings NOT RUN; contract, identity anchoring, deadlines and output validation are fixture-tested only."},
    {"kind": "Backend", "item": "Ollama (discovery via `/api/tags`, `/api/show`, `/api/ps`; inference via its OpenAI-compatible layer)", "evidence": "fixture, live", "note": "Ollama 0.40.3 and 0.40.5 with 8–11 models on an ASUS GX10, 2026-10-14 to 2026-10-24 (earlier: 0.32.13, 2026-10-11); 0.40.16 with one model for the v0.2.0 checks on 2026-12-05. Managed load/unload and served-context detection (0.2, opt-in) are fixture-tested only."},
    {"kind": "Backend", "item": "Generic OpenAI-compatible server (vLLM, llama.cpp server, LM Studio, …) with declared models; runtime tokenizers and served-context detection for vLLM and llama.cpp, llama-swap composition (0.2)", "evidence": "fixture", "note": "Not run against a real vLLM, llama.cpp or llama-swap server yet."},
    {"kind": "Client", "item": "Open WebUI", "evidence": "docs", "note": "Configuration generated by `modelsaar client-config open-webui`; real client workflow not run."},
    {"kind": "Client", "item": "OpenClaw", "evidence": "docs", "note": "`modelsaar client-config openclaw`; real client workflow not run."},
    {"kind": "Client", "item": "OpenCode (V1 and V2 config schemas)", "evidence": "docs", "note": "`modelsaar client-config opencode` (V1) or `modelsaar client-config opencode-v2` (V2); real client workflow not run."},
    {"kind": "Client", "item": "Hermes Agent", "evidence": "docs", "note": "`modelsaar client-config hermes`; real client workflow not run."},
    {"kind": "Client", "item": "Odysseus (plain OpenAI endpoint; its `session_id` / `cache_prompt` hints are consumed by the gateway)", "evidence": "fixture, owner", "note": "Request shape from Odysseus's `_apply_local_cache_affinity` is fixture-tested (`tests/test_client_compat_odysseus.py`). Odysseus chat through ModelSaar on the GX10 is working, reported by the owner on 2026-10-14 (gateway `cf56cdd`); not executed or recorded by the project, and tool, vision, streaming and agent workflows through Odysseus were not reported."},
    {"kind": "Behaviour", "item": "Tool calls and tool-result continuation on the same deployment; session pinning via `X-ModelSaar-Session` / `X-OpenWebUI-Chat-Id`", "evidence": "fixture, live", "note": "Live: direct HTTP checks (`scripts/live_client_checks.py`), not a client's own workflow."},
    {"kind": "Behaviour", "item": "Strict JSON schema, image input and context-size routing; unsupported media rejected before dispatch", "evidence": "fixture, live", "note": ""},
    {"kind": "Behaviour", "item": "Pool memory budgets (incl. assumed residency between polls), uncertain-occupancy holds on stream/probe/embedding timeouts, probes under gateway admission", "evidence": "fixture", "note": "Not exercised on real hardware; the live run predates the 2026-10-12 corrections."},
    {"kind": "Behaviour", "item": "Opt-in in 0.2: cascades, bounded voting over closed choices, replica scheduling across backends, learning from feedback with a holdout gate, the LLM-judge pass", "evidence": "fixture", "note": "No benefit has been measured on real traffic, and nothing here has run across two real hosts."},
    {"kind": "Platform", "item": "macOS (arm64) and Linux (x86_64): source install, gateway, probes, evaluation; Linux (arm64): installer install, upgrade and rollback, gateway", "evidence": "live", "note": "Windows: use WSL2; native Windows is untested."},
    {"kind": "Platform", "item": "PyPI package `modelsaar==0.2.0`; container image for linux/amd64 and linux/arm64", "evidence": "fixture", "note": "Built by the release workflow from the tagged commit; CI and the release run install the wheel and the sdist into fresh environments and run the entry-point check (init, serve, endpoints, simulated evaluation) against the fake backend; the published PyPI files were checked against the workflow's digests on 2026-12-05. The image is built and started the same way in CI on x86_64 and arm64; the pushed image itself has not been run by the project."},
    {"kind": "Platform", "item": "Docker Compose (gateway only; models stay with your runtime)", "evidence": "fixture", "note": "Fresh-volume start is checked by `scripts/compose-smoke.sh`, which CI runs on x86_64 and arm64 for every commit; not run against a real model."},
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


def image_status_text() -> str:
    """One sentence on the container image that says who checked what."""
    base = (f"A multi-architecture container image (linux/amd64, linux/arm64) was pushed by the release workflow as {IMAGE_REF} "
            f"(manifest {IMAGE_DIGEST[:19]}…, from the workflow log).")
    if IMAGE_ANON_PULL == "operator":
        return base + " The release page records that it resolved without a GitHub login at publication; that check was made by the release operator, not by this site's build."
    return base + " Whether it can be pulled without a GitHub login had not been recorded when this site was built — see the release page."


def llms_txt(site_url: str, pages: list[tuple[str, str, str]]) -> str:
    lines = [
        "# ModelSaar",
        "",
        f"> {TAGLINE_LONG}",
        "",
        f"ModelSaar is {LICENSE}-licensed open source ({REPO_URL}). Status: {STATUS}. The current version is {STABLE_TAG} "
        f"(the first stable version tag, on commit {STABLE_COMMIT}; release notes: {STABLE_RELEASE_URL}). It is published on PyPI as "
        f"modelsaar=={PYPI_VERSION} ({PYPI_URL}; install with `pip install modelsaar=={PYPI_VERSION}` in a virtual environment), and the "
        f"one-line installer at https://modelsaar.com/install.sh installs the tagged commit. {image_status_text()} "
        f"Earlier GitHub-only pre-release tags ({RC1_TAG}, {RC_TAG}) are historical; their opt-in decision-model features are part of {STABLE_TAG}. "
        "It is an OpenAI-compatible HTTP gateway (Chat Completions incl. streaming, /v1/models, /v1/embeddings; from 0.2 also stateless "
        "/v1/responses and Anthropic-style /v1/messages translations) that routes each request to one of the "
        "model deployments you run (Ollama first; any OpenAI-compatible server with declared models) using the request's requirements, verified "
        "capability evidence, locality/privacy policy, health and capacity, and records a decision you can inspect. It never downloads models and "
        "never executes a client's tools.",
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
