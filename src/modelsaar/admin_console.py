"""The admin console behind ``/admin/ui``: Dashboard, Requests & Logs, Settings.

What this module is careful about:

* **Authentication is the admin key in an ``Authorization`` header, and nothing else.** The page itself is
  static and carries no data. There is no cookie and no session on the server, so a page on another origin
  has no credential to ride on; state-changing calls additionally refuse any request a browser marks as
  cross-site, and anything that is not JSON. The key lives in the browser tab only (``sessionStorage``).
* **Metadata only.** Everything shown comes from the decision log (routing metadata, never prompts or
  answers), the registry, admission and the configuration. Inline secrets in the configuration are never
  sent to the browser.
* **Explanations say what kind of fact each number is**: measured here, imported by the operator, a labelled
  prior (an assumption), a size heuristic, or an operational estimate — and say "not recorded" where a
  record has nothing, instead of filling the gap. Records written by older versions lack newer fields and
  are shown with what they have.
* **Settings are a short allowlist** of routing settings that the running gateway reads on every request,
  so a change applies to new requests at once and no restart question arises. A change is validated
  against the full configuration model, previewed, applied only on explicit confirmation and only if the
  configuration has not changed since the preview, written to ``config.yaml`` atomically with a backup, and
  can be undone. No free-form YAML, no file paths, no commands.
* **A dry run sends nothing anywhere.** The console's "explain without sending" and the sample request of
  a settings preview use ``Router.route_chat(dry=True)``: no model, tokenizer endpoint or classifier is
  asked and no record is written. A preview routes its sample on a router view with the proposed
  configuration (``Router.with_config``); the running configuration object is never swapped for it.
* **Bounded, scrubbed.** Request bodies are read incrementally under a limit. URLs are shown without
  credentials or query values, and validation messages do not echo configuration values.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from urllib.request import url2pathname

import yaml
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from . import __version__
from .config import Config, RoutingConfig, with_trust_loopback
from .protocol.openai import ProtocolError, error_body
from .routing.scoring import research_evidence

log = logging.getLogger("modelsaar.console")

STATIC = Path(__file__).parent / "static"
ASSETS = {"console.css": "text/css; charset=utf-8", "console.js": "text/javascript; charset=utf-8"}
# The page may load its own script and style, talk to its own origin, and nothing else.
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}
WINDOWS = {"1h": 3600.0, "24h": 86400.0, "7d": 7 * 86400.0}
SCAN_LIMIT = 5000  # decision records read for one list page or one dashboard summary
PAGE_MAX = 200
HISTORY_KEY = "console_settings_history"
HISTORY_MAX = 20


def _json(status: int, body: dict[str, Any]) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


def _admin(request: Request):  # type: ignore[no-untyped-def]
    state = request.app.state.gw
    if not state.auth.is_admin(dict(request.headers)):
        raise ProtocolError("admin key required", status=403, code="permission_error")
    return state


def _guard_mutation(request: Request) -> None:
    """Defence in depth for state-changing calls. The admin key travels in a header the browser never adds
    by itself, so a cross-site page cannot make an authenticated call; on top of that, a request the browser
    labels as coming from another site, or that is not JSON, is refused outright."""
    if (request.headers.get("content-type") or "").split(";")[0].strip().lower() != "application/json":
        raise ProtocolError("settings calls must be application/json", status=415, code="unsupported_media_type")
    site = (request.headers.get("sec-fetch-site") or "").lower()
    if site and site not in ("same-origin", "none"):
        raise ProtocolError("cross-site request refused", status=403, code="cross_site_request")
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/").lower() != f"{request.url.scheme}://{request.headers.get('host', '')}".lower():
        raise ProtocolError("cross-origin request refused", status=403, code="cross_site_request")


async def _read_body(request: Request, limit: int) -> dict[str, Any]:
    """A JSON object body of at most ``limit`` bytes. A declared length above the limit is refused before a
    byte is read; the body is then read chunk by chunk and refused the moment it passes the limit, so the
    gateway never holds more than ``limit`` bytes of one console call (chunked uploads included)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise ProtocolError("request too large", status=413, code="request_too_large")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise ProtocolError("request too large", status=413, code="request_too_large")
        chunks.append(chunk)
    try:
        body = json.loads(b"".join(chunks) or b"{}")
    except ValueError:
        raise ProtocolError("body must be JSON", status=400, code="invalid_request_error") from None
    if not isinstance(body, dict):
        raise ProtocolError("body must be a JSON object", status=400, code="invalid_request_error")
    return body


_URL_RX = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://[^\s'\"<>\\]+")
_PLACEHOLDER_RX = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*\}")
HIDDEN = "[not shown]"


def safe_url(url: str) -> str:
    """A URL as it may be shown: without credentials in the authority and without the values of its query
    (a key in a query string is as secret as one in a header). Parameter names stay, and so does a value
    that is only a ``{placeholder}`` of a tool template, which is a reference and not a secret. A fragment
    is dropped. A URL that cannot be parsed is not shown at all."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return "[a URL that could not be parsed — not shown]"
    if "@" not in parts.netloc and not parts.query and not parts.fragment:
        return url
    netloc = (f"[{host}]" if ":" in host else host) + (f":{port}" if port else "")
    if "@" in parts.netloc:
        netloc = "[credentials not shown]@" + netloc
    pairs = []
    for pair in parts.query.split("&") if parts.query else []:
        name, eq, value = pair.partition("=")
        pairs.append(name + eq + (value if not value or _PLACEHOLDER_RX.fullmatch(value) else HIDDEN) if eq else HIDDEN)
    return urlunsplit((parts.scheme, netloc, parts.path, "", "")) + ("?" + "&".join(pairs) if pairs else "")


def scrub_text(text: Any, limit: int = 500) -> str:
    """Free text that may quote a URL (an error from a backend call, a validation message): every URL in
    it is passed through ``safe_url``."""
    return _URL_RX.sub(lambda m: safe_url(m.group(0)), str(text))[:limit]


def _validation_text(e: Exception) -> str:
    """Why a configuration was not valid, without echoing configuration values: pydantic's own text
    quotes the offending input (which may be any part of the file), so only locations and messages are
    used, and URLs in them are scrubbed. Anything else is reported by its kind alone."""
    errors = getattr(e, "errors", None)
    if callable(errors):
        try:
            return scrub_text("; ".join(".".join(str(x) for x in err.get("loc", ())) + ": " + str(err.get("msg", "")) for err in errors(include_input=False, include_url=False)[:8]))
        except Exception:  # noqa: BLE001
            pass
    if isinstance(e, _SettingsProblem):
        return str(e)
    return f"the configuration could not be processed ({type(e).__name__})"


class _SettingsProblem(ValueError):
    """A refusal written by this module (safe to show as it is)."""


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #
async def ui(request: Request) -> Response:
    asset = request.path_params.get("asset")
    if asset is None:
        return Response((STATIC / "console.html").read_bytes(), media_type="text/html; charset=utf-8", headers=SECURITY_HEADERS)
    if asset == "classic":  # the pre-console status page, unchanged
        return Response((STATIC / "status.html").read_bytes(), media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"})
    if asset not in ASSETS:
        return _json(404, error_body("not found", code="not_found"))
    return Response((STATIC / asset).read_bytes(), media_type=ASSETS[asset], headers=SECURITY_HEADERS)


# --------------------------------------------------------------------------- #
# Reading decision records (old and new)
# --------------------------------------------------------------------------- #
OUTCOME_CLASSES: dict[str, tuple[str, str]] = {
    # outcome: (class, what it means)
    "ok": ("answered", "the deployment answered and the answer was returned"),
    "routed": ("in_progress", "a deployment was chosen; the result of the dispatch was not recorded"),
    "pending": ("in_progress", "the request was being routed when this was recorded"),
    "explain_only": ("dry_run", "a dry run (explain): nothing was sent to a model"),
    "no_eligible": ("refused", "no deployment satisfied the request's hard requirements; nothing was dispatched"),
    "unknown_model": ("refused", "the requested model is neither an alias nor a known deployment"),
    "admission_rejected": ("refused", "every eligible deployment was at capacity; nothing was dispatched"),
    "wait_budget_exceeded": ("refused", "no slot became free within the request's wait budget; nothing was dispatched"),
    "latency_budget_unmeetable": ("refused", "no candidate was estimated to meet the latency budget; nothing was dispatched"),
    "affinity_broken": ("refused", "the deployment that started this tool round trip is no longer eligible; handing it to another model was refused"),
    "unsupported_capability": ("refused", "the request needs something no eligible path can honour exactly"),
    "unsupported_semantics": ("refused", "the request asks for semantics this endpoint cannot honour exactly"),
    "unsupported_contract_option": ("refused", "a request option would break the alias's contract"),
    "embedding_contract_violation": ("refused", "the embedding contract would be violated"),
    "decision_contract_violation": ("refused", "the decision contract would be violated"),
    "deadline": ("refused", "the request's deadline passed before anything was dispatched"),
    "upstream_error": ("backend_failed", "the backend returned an error"),
    "upstream_timeout": ("backend_failed", "the backend did not answer in time"),
    "upstream_bad_response": ("backend_failed", "the backend answered with something that is not a valid completion"),
    "stream_failed_after_commit": ("backend_failed", "the stream broke after the first bytes had been sent; it was ended, never switched to another model"),
    "stream_invalid_after_commit": ("backend_failed", "the stream became invalid after the first bytes had been sent"),
    "stream_timeout_after_commit": ("backend_failed", "the stream stalled after the first bytes had been sent"),
    "client_disconnected": ("client_left", "the caller went away before the answer was complete"),
    "uncertain": ("uncertain", "the call was cut while the backend may still have been generating"),
    "worker_outcome_unknown": ("uncertain", "the outcome of a cluster job's worker is not known"),
    "deadline_in_flight": ("uncertain", "the deadline passed while the backend was generating"),
    "internal_error": ("gateway_error", "the gateway failed while handling the request"),
}
CLASS_LABELS = {
    "answered": "Answered", "refused": "Refused before dispatch", "backend_failed": "Backend failed", "client_left": "Caller left",
    "uncertain": "Outcome uncertain", "gateway_error": "Gateway error", "in_progress": "In progress / not recorded", "dry_run": "Dry run", "other": "Other",
}  # fmt: skip
FAILURE_CLASSES = ("backend_failed", "gateway_error", "uncertain")


def outcome_class(outcome: Any) -> str:
    return OUTCOME_CLASSES.get(str(outcome), ("other", ""))[0]


def evidence_kind(evidence: Any) -> tuple[str, str]:
    """(kind, plain words) for a candidate's ``evidence`` string. The kind is what the console labels a
    quality number with, so that a prior is never read as a measurement."""
    ev = str(evidence or "").split(" (blend")[0]
    if ev.startswith("measured-other-task"):
        return "borrowed", "borrowed from a measurement of a different task on this deployment (weak evidence)"
    if ev.startswith("measured:"):
        return "measured", f"measured on this installation ({ev.split(':', 1)[1]} samples)"
    if ev.startswith("learned"):
        return "learned", "learned from recorded outcomes on this installation (opt-in)"
    if ev.startswith("prior"):
        src = ev.split(":", 1)[1] if ":" in ev else "unknown source"
        return "prior", f"a prior — an assumption from {src}, not a measurement" + (" (the general prior, not one for this task)" if ev.startswith("prior-general") else "")
    if ev.startswith("uncalibrated"):
        return "heuristic", "no evidence: a default" + (" adjusted by a parameter-count heuristic" if "size" in ev else "")
    return "unknown", "not recorded"


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# --------------------------------------------------------------------------- #
# local_first_burst (ADR-002 section 6, WO 4.7): what the record says about cloud escalation. Metadata only:
# classes, codes, ids, hosts, numbers and counts; never prompt or completion text.
# --------------------------------------------------------------------------- #
ESCALATION_REASONS = {
    "all_local_hard_ineligible": "every local candidate was ruled out by a hard requirement",
    "all_local_over_budget": "every local candidate would have missed the latency budget (a measured estimate, or an admission wait that used it up)",
    "local_hard_and_over_budget": "each local candidate was either ruled out by a hard requirement or would have missed the latency budget",
    "no_local_candidate": "the alias names no local deployment",
    "local_qualified": "a local deployment qualified, so cloud was not considered",
    "local_otherwise_excluded": "a local candidate was unavailable for another reason (class O), so cloud was not considered",
    "pinned_continuity": "the request is tied to one deployment (tool follow-up, continuation or session), so it never escalates",
    "no_qualifying_cloud": "cloud was considered, but no cloud member of the alias qualified",
    "burst_cap_exhausted": "cloud was considered, but a hard cap left no room",
}
CAP_NAMES = ("monthly_spend_cap", "daily_spend_cap", "daily_request_cap")


def _counts(v: Any) -> dict[str, int]:
    return {str(k): int(n) for k, n in v.items() if isinstance(n, int) and not isinstance(n, bool)} if isinstance(v, dict) else {}


def burst_summary(rec: dict[str, Any]) -> dict[str, Any] | None:
    """The burst columns of a requests-list row; None for a record written outside burst mode (or before it)."""
    if "escalated_to_cloud" not in rec:
        return None
    red = rec.get("redaction") if isinstance(rec.get("redaction"), dict) else None
    cap = rec.get("cap_exhausted") if isinstance(rec.get("cap_exhausted"), dict) else None
    return {
        "escalated_to_cloud": rec.get("escalated_to_cloud") is True,
        "escalation_reason": str(rec.get("escalation_reason") or "") or None,
        "redaction": None if red is None else {"mode": red.get("mode"), "counts": _counts(red.get("counts")), "refused": bool(red.get("refused"))},
        "cap_exhausted": str(cap.get("name")) if cap and cap.get("name") else None,
        "cap_use": recorded_cap_use(rec),
    }


# The recorded cap use is the ledger as it stood when this request's cost was reserved (an escalation) or
# checked (a cap refusal): a snapshot of that moment, never the current use. Current use is on the dashboard
# and in `modelsaar status`.
CAP_SNAPSHOT_BASIS = {
    "reserved": "cap use recorded when this request's cost was reserved (a snapshot of that moment, not current use)",
    "refused": "cap use recorded when this request's cap was checked and refused it (a snapshot of that moment, not current use)",
}


def _cap_target(rec: dict[str, Any]) -> tuple[str | None, str | None]:
    """The cloud deployment whose recorded cap use belongs to this request, and how it was read: the chosen
    deployment of an escalation ("reserved"), or the deployment a cap refused ("refused"); else (None, None)."""
    cloud = rec.get("cloud") if isinstance(rec.get("cloud"), dict) else {}
    if rec.get("escalated_to_cloud") is True and rec.get("chosen") in cloud:
        return str(rec["chosen"]), "reserved"
    cap = rec.get("cap_exhausted") if isinstance(rec.get("cap_exhausted"), dict) else None
    if cap and cap.get("deployment") in cloud:
        return str(cap["deployment"]), "refused"
    return None, None


def recorded_cap_use(rec: dict[str, Any]) -> dict[str, Any] | None:
    """Cap use against each limit for the relevant cloud deployment, as recorded with this request; None when the
    record names no such deployment or carries no cap use."""
    target, how = _cap_target(rec)
    if target is None or how is None:
        return None
    entry = rec["cloud"].get(target)
    caps = _cap_lines(entry.get("cap_use")) if isinstance(entry, dict) else []
    if not caps:
        return None
    return {"deployment": target, "when": how, "basis": CAP_SNAPSHOT_BASIS[how], "caps": caps}


def _cap_lines(use: Any) -> list[dict[str, Any]]:
    """Cap use against each limit, in the cap order, from a recorded or a current ``cap_use``."""
    if not isinstance(use, dict):
        return []
    out = []
    for name in CAP_NAMES:
        u = use.get(name)
        if isinstance(u, dict):
            out.append({"cap": name, **{k: u.get(k) for k in ("limit", "used", "reserved", "requested", "resets_at") if k in u}})
    return out


def burst_explanation(rec: dict[str, Any]) -> dict[str, Any] | str | None:
    """The cloud-escalation part of an explanation, from the record only. None for a record from another mode
    (there is no burst section to show); "not recorded" for a burst-mode record written before these fields."""
    if "escalated_to_cloud" not in rec:
        return NOT_RECORDED if rec.get("locality_mode") == "local_first_burst" else None
    escalated = rec.get("escalated_to_cloud") is True
    reason = str(rec.get("escalation_reason") or "")
    cloud = rec.get("cloud") if isinstance(rec.get("cloud"), dict) else {}
    chosen = rec.get("chosen")
    target = _cap_target(rec)[0] or (next(iter(cloud), None) if cloud else None)
    entry = cloud.get(target) if isinstance(cloud.get(target), dict) else {}
    local = rec.get("local_classification") if isinstance(rec.get("local_classification"), dict) else {}
    red = rec.get("redaction") if isinstance(rec.get("redaction"), dict) else None
    dispatch = rec.get("dispatch") if isinstance(rec.get("dispatch"), dict) else None
    sentences = [
        (f"Escalated to the cloud deployment {chosen}: " if escalated else "Not escalated to cloud: ")
        + ESCALATION_REASONS.get(reason, f"recorded reason {reason or NOT_RECORDED}") + "."
    ]
    if red is not None:
        if red.get("refused"):
            sentences.append(f"Redaction ({red.get('mode')}) was required but could not be applied: {red.get('refused')}. Nothing was sent.")
        else:
            counts = _counts(red.get("counts"))
            what = ", ".join(f"{n} {k}" for k, n in sorted(counts.items())) or "nothing matched"
            sentences.append(f"Text sent to the cloud was redacted in {red.get('mode')} mode: {what} (counts only; the matched text is not recorded).")
    res = entry.get("reservation") if isinstance(entry.get("reservation"), dict) else None
    if res is not None and res.get("state"):
        sentences.append(f"The spend reservation for this request was {res.get('state')}" + (f" ({res['note']})" if res.get("note") else "") + ".")
    cap = rec.get("cap_exhausted") if isinstance(rec.get("cap_exhausted"), dict) else None
    if cap:
        sentences.append(f"Refused by the hard cap {cap.get('name')} (limit {cap.get('limit')}); it resets at {cap.get('resets_at')}.")
    return {
        "escalated_to_cloud": escalated,
        "escalation_reason": reason or NOT_RECORDED,
        "reason_words": ESCALATION_REASONS.get(reason, NOT_RECORDED),
        "sentences": sentences,
        "local_classification": {str(k): {"class": v.get("class"), "blockers": [str(x) for x in v.get("blockers") or []], "budget": v.get("budget")}
                                 for k, v in local.items() if isinstance(v, dict)},
        "cloud_deployment": target,
        "redaction": NOT_RECORDED if red is None else {"mode": red.get("mode"), "counts": _counts(red.get("counts")),
                                                      "applied": red.get("applied"), "refused": red.get("refused")},
        "cap_use": _cap_lines(entry.get("cap_use")) or NOT_RECORDED,
        "cap_use_basis": CAP_SNAPSHOT_BASIS.get(_cap_target(rec)[1] or "", "cap use recorded when this request's cost was checked (a snapshot of that moment, not current use)"),
        "reservation": res if res is not None else NOT_RECORDED,
        "dispatch": dispatch if dispatch is not None else NOT_RECORDED,
        "redirect_refused": rec.get("redirect_refused") if isinstance(rec.get("redirect_refused"), dict) else None,
        "cap_exhausted": cap,
    }  # fmt: skip


def burst_status(cfg: Config, router) -> dict[str, Any] | None:  # type: ignore[no-untyped-def]
    """Current cap use against each limit, read from the ledger without reserving anything; None outside burst
    mode. Shown on the dashboard and in ``modelsaar status``. There is no control here to change a cap."""
    if cfg.security.locality_mode != "local_first_burst" or cfg.burst is None:
        return None
    b = cfg.burst
    out: dict[str, Any] = {
        "mode": "local_first_burst", "pii_redaction": b.pii_redaction, "require_redaction": b.require_redaction,
        "providers": [{"name": p.name, "hosts": list(p.hosts)} for p in b.providers],
        "basis": "the persisted burst ledger (UTC day and month); settled use plus outstanding reservations, against the configured hard caps",
    }  # fmt: skip
    ledger = getattr(router, "burst_ledger", None)
    if ledger is None:
        out["caps"] = [{"cap": n, "limit": getattr(b, n)} for n in CAP_NAMES]
        out["note"] = "no state store: cap use cannot be read or enforced, so no cloud deployment qualifies"
        return out
    _, use = ledger.check(b, 0)
    out["caps"] = [{k: v for k, v in line.items() if k != "requested"} for line in _cap_lines(use)]
    return out


def summarize(rec: dict[str, Any]) -> dict[str, Any]:
    """One row for the requests list. Tolerates records from every version: a missing field is None."""
    req = rec.get("requirements") if isinstance(rec.get("requirements"), dict) else {}
    timing = rec.get("timing") if isinstance(rec.get("timing"), dict) else {}
    aff = rec.get("affinity") if isinstance(rec.get("affinity"), dict) else {}
    load = rec.get("load") if isinstance(rec.get("load"), dict) else {}
    flags = []
    if rec.get("explicit"):
        flags.append("explicit")
    if aff.get("tool_round_trip"):
        flags.append("tool round trip")
    elif aff.get("status") in ("found", "pin_not_forced_for_research"):
        flags.append("pinned session")
    if load.get("moved") or load.get("spilled"):
        flags.append("moved for load")
    if rec.get("failover"):
        flags.append("failover")
    if isinstance(rec.get("research"), dict) and rec["research"]:
        flags.append("research")
    if (rec.get("cascade") or {}).get("trace"):
        flags.append("cascade")
    burst = burst_summary(rec)
    if burst and burst["escalated_to_cloud"]:
        flags.append("escalated to cloud")
    return {
        "request_id": rec.get("request_id"),
        "created_at": _num(rec.get("created_at")),
        "endpoint": rec.get("endpoint") or "chat",
        "requested_model": rec.get("requested_model"),
        "chosen": rec.get("chosen"),
        "task": req.get("primary_task"),
        "outcome": rec.get("outcome"),
        "outcome_class": outcome_class(rec.get("outcome")),
        "stream": bool(rec.get("stream")),
        "evidence_kind": evidence_kind(rec.get("evidence"))[0] if rec.get("chosen") else None,
        "admission_wait_ms": _num(timing.get("admission_wait_ms")),
        "answer_ms": _num(timing.get("service_ms")),
        "first_byte_ms": _num(timing.get("ttft_ms")),
        "routing_ms": _num(rec.get("overhead_ms")),
        "flags": flags,
        "burst": burst,
    }


def _parse(raw: str) -> dict[str, Any] | None:
    try:
        rec = json.loads(raw)
    except ValueError:
        return None
    return rec if isinstance(rec, dict) else None


def _matches(row: dict[str, Any], f: dict[str, str]) -> bool:
    if f.get("class") and row["outcome_class"] != f["class"]:
        return False
    if f.get("outcome") and str(row["outcome"]) != f["outcome"]:
        return False
    if f.get("task") and str(row["task"]) != f["task"]:
        return False
    if f.get("deployment") and str(row["chosen"]) != f["deployment"]:
        return False
    if f.get("model") and str(row["requested_model"]) != f["model"]:
        return False
    if f.get("endpoint") and str(row["endpoint"]) != f["endpoint"]:
        return False
    if f.get("q") and f["q"].lower() not in str(row["request_id"]).lower():
        return False
    return True


def list_requests(store, cfg: Config, params: dict[str, str]) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    """A page of request summaries, newest first, filtered on the server. At most ``SCAN_LIMIT`` records
    are read per call; ``more`` and ``next_before`` say whether, and from where, to continue."""
    try:
        limit = max(1, min(int(params.get("limit") or 50), PAGE_MAX))
        before = float(params["before"]) if params.get("before") else None
    except ValueError:
        raise ProtocolError("limit and before must be numbers", status=400, code="invalid_request_error") from None
    window = params.get("window") or "all"
    if window != "all" and window not in WINDOWS:
        raise ProtocolError(f"window must be one of {', '.join(WINDOWS)} or all", status=400, code="invalid_request_error")
    filters = {k: params[k].strip() for k in ("class", "outcome", "task", "deployment", "model", "endpoint", "q") if params.get(k, "").strip()}
    if filters.get("class") and filters["class"] not in CLASS_LABELS:
        raise ProtocolError(f"class must be one of {', '.join(CLASS_LABELS)}", status=400, code="invalid_request_error")
    obs = cfg.observability
    out: dict[str, Any] = {
        "requests": [], "filters": filters, "window": window, "scanned": 0, "scan_limit": SCAN_LIMIT, "more": False, "next_before": None,
        "decision_log": {"enabled": bool(obs.decision_log and store is not None), "retention_days": obs.retention_days},
        "classes": CLASS_LABELS,
    }  # fmt: skip
    if store is None:
        return out
    after = time.time() - WINDOWS[window] if window in WINDOWS else None
    rows = store.scan_decisions(before=before, after=after, limit=SCAN_LIMIT)
    last = None
    for _rid, created, raw in rows:
        out["scanned"] += 1
        last = created
        rec = _parse(raw)
        if rec is None:
            continue
        row = summarize(rec)
        if row["created_at"] is None:
            row["created_at"] = created
        if _matches(row, filters):
            out["requests"].append(row)
            if len(out["requests"]) >= limit:
                break
    # More may exist when the page filled up, or when the scan stopped at its limit before the range ended.
    out["more"] = len(out["requests"]) >= limit or len(rows) >= SCAN_LIMIT
    out["next_before"] = last if out["more"] else None
    return out


# --------------------------------------------------------------------------- #
# Explaining one decision
# --------------------------------------------------------------------------- #
NOT_RECORDED = "not recorded"

# The evidence kinds a recorded capability value can rest on (``registry.capability_evidence``). The first
# four are the kinds most values have; "runtime claim" and "adapter" are kept apart from "catalogue" and
# "operator" so that the runtime's own metadata, or a limit of the gateway's path to it, is not presented
# as a model card or an operator's declaration.
CAPABILITY_EVIDENCE = {
    "probe": "tested on this installation by a stored probe for the deployment's current fingerprint",
    "operator": "declared by the operator in config (backends[].models or deployments[])",
    "catalogue": "from the catalogue's model card; a claim, not a test",
    "unknown": "nothing known; an unknown capability never qualifies a deployment",
    "runtime claim": "reported by the runtime's own metadata (for example Ollama /api/show); a claim, not a test",
    "adapter": "what the gateway's adapter for this runtime can carry, whatever the model can do",
}


def _facts(rec: dict[str, Any], dep_id: Any) -> dict[str, Any]:
    """Locality and required-capability evidence for one deployment, as the record holds them (recorded
    since WO 1.6); "not recorded" for older records or a deployment the record has no entry for."""
    facts = rec.get("deployment_facts")
    f = facts.get(dep_id) if isinstance(facts, dict) and isinstance(dep_id, str) else None
    if not isinstance(f, dict):
        return {"locality": NOT_RECORDED, "capabilities": NOT_RECORDED}
    caps = f.get("capabilities")
    return {"locality": str(f.get("locality") or NOT_RECORDED), "capabilities": caps if isinstance(caps, dict) else NOT_RECORDED}


def _cold_penalty_words(c: dict[str, Any]) -> str:
    """WO 3.2: name the configured cold-load penalty when it was added to this candidate's load estimate."""
    cl = c.get("cold_load")
    pen = cl.get("penalty_ms") if isinstance(cl, dict) else None
    return f", plus a configured cold-load penalty of {pen} ms" if isinstance(pen, (int, float)) and not isinstance(pen, bool) and pen > 0 else ""


_RESIDENCY_BASIS = {
    "observed": "the runtime's own list of resident models",
    "not_yet_observed": "the runtime reports residency, but no listing has been read from it yet",
    "carried_forward": "the last successful residency listing (the latest listing failed, so it was kept)",
    "not_reported": "not reported by this runtime",
}
_EVICT_BASIS = {
    "no_budget": "the pool has no memory budget, and the gateway unloads models only to fit one",
    "fits": "it fits the pool's memory budget as counted",
    "auto_evict_plan": "it does not fit as counted; opt-in lifecycle.auto_evict would unload these idle models first",
    "does_not_fit": "it does not fit as counted and no eviction plan frees enough; admission decides at dispatch",
    "memory_unknown": "a figure in the pool's count is unknown, so whether loading it needs room cannot be told",
}


def _gb(v: Any) -> Any:
    """A recorded GB figure as shown: a number, or "unknown". Never 0 for a figure that is not known."""
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else "unknown"


def _yes_no(v: Any) -> str:
    return "yes" if v is True else "no" if v is False else "unknown"


def memory_explanation(c: dict[str, Any]) -> dict[str, Any] | str:
    """WO 3.3: residency and the pool memory budget for one recorded candidate, in plain terms. Built only
    from ``candidates[].memory`` (recorded since WO 3.3; older records say "not recorded") and ``cold_load``.
    Unknown memory is "unknown", never 0. Ids, numbers and labels only."""
    m = c.get("memory")
    if not isinstance(m, dict) or not m:
        return NOT_RECORDED
    resident = _yes_no(m.get("resident"))
    rs = m.get("resident_set")
    resident_set = [str(x) for x in rs] if isinstance(rs, list) else "unknown"
    cl = c.get("cold_load") if isinstance(c.get("cold_load"), dict) else {}
    est, src, prov = cl.get("load_estimate_ms"), cl.get("load_source"), cl.get("load_provenance")
    if resident == "yes":
        load: dict[str, Any] = {"ms": 0, "basis": "resident: nothing to load"}
    elif isinstance(est, (int, float)) and not isinstance(est, bool):
        load = {"ms": est, "basis": f"{prov or 'estimate'}, from {src or 'a source not recorded'}" + (", only if it is not resident (the runtime does not report residency)" if resident == "unknown" else "")}
    else:
        load = {"ms": "unknown", "basis": NOT_RECORDED}
    b = m.get("budget") if isinstance(m.get("budget"), dict) else None
    budget: dict[str, Any] | str
    if b is None:
        budget = "not configured"
    else:
        budget = {
            "pool": b.get("pool"), "kind": b.get("kind"), "evidence": b.get("evidence"),
            "memory_gb": _gb(b.get("memory_gb")), "margin_gb": _gb(b.get("margin_gb")),
            "in_use_gb": _gb(b.get("in_use_gb")), "with_choice_gb": _gb(b.get("with_choice_gb")),
            "this_model_gb": _gb(b.get("this_model_gb")), "this_model_source": str(b.get("this_model_source") or "unknown"),
            "already_counted": bool(b.get("already_counted")), "fits": _yes_no(b.get("fits")),
            "unknown": [str(x) for x in b.get("unknown") or []], "unattributed": [str(x) for x in b.get("unattributed") or []],
            "observation_age_s": _num(b.get("observation_age_s")),
        }  # fmt: skip
    ev = m.get("evict") if isinstance(m.get("evict"), list) else []
    out: dict[str, Any] = {
        "resident": resident,
        "residency_basis": _RESIDENCY_BASIS.get(str(m.get("residency_basis")), NOT_RECORDED),
        "residency_observed_age_s": _num(m.get("residency_observed_age_s")),
        "scope": str(m.get("scope") or ""),
        "resident_set": resident_set,
        "residency_not_reported": [str(x) for x in m.get("residency_not_reported") or []],
        "budget": budget,
        "load_estimate": load,
        "would_evict": _yes_no(m.get("would_evict")),
        "evict": [str(x) for x in ev],
        "evict_basis": _EVICT_BASIS.get(str(m.get("evict_basis")), NOT_RECORDED),
    }
    out["summary"] = _memory_sentence(c.get("deployment"), out)
    return out


def _memory_sentence(dep: Any, m: dict[str, Any]) -> str:
    rs = m["resident_set"]
    parts = [
        f"{dep}: resident {m['resident']} ({m['residency_basis']})",
        f"resident in {m['scope']}: " + (("none" if not rs else ", ".join(rs)) if isinstance(rs, list) else "unknown"),
    ]
    b = m["budget"]
    if isinstance(b, dict):
        parts.append(f"memory budget {b['memory_gb']} GB (margin {b['margin_gb']} GB): in use {b['in_use_gb']} GB, {b['with_choice_gb']} GB with this model ({b['this_model_gb']} GB, {b['this_model_source']})")
    else:
        parts.append("memory budget not configured")
    ld = m["load_estimate"]
    parts.append(f"estimated load {ld['ms']} ms ({ld['basis']})")
    parts.append(f"would evict: {m['would_evict']}" + (f" ({', '.join(m['evict'])})" if m["evict"] else ""))
    return "; ".join(parts) + "."


def _cand_view(c: dict[str, Any], rank: int, rec: dict[str, Any] | None = None) -> dict[str, Any]:
    kind, words = evidence_kind(c.get("evidence"))
    notes = [str(n) for n in c.get("notes") or []]
    src = lambda prefix: next((n.split(":", 1)[1] for n in notes if n.startswith(prefix + ":")), None)  # noqa: E731
    lat_src, load_src = src("latency"), src("load")
    estimates = {
        "latency_cost": {"value": _num(c.get("latency_cost")), "basis": {"measured": "measured by a probe", "measured-other-task": "a probe of another task", "size-heuristic": "a parameter-count heuristic", "unknown-default": "a default (nothing known)"}.get(lat_src or "", "not recorded")},
        "residency_cost": {"value": _num(c.get("residency_cost")), "basis": "0 when the model is resident; otherwise the cost of loading it (" + ({"measured": "measured", "memory-heuristic": "estimated from its memory size", "unknown-default": "a default"}.get(load_src or "", "basis not recorded")) + ")" + _cold_penalty_words(c)},
        "overhead_cost": {"value": _num(c.get("overhead_cost")), "basis": "memory footprint relative to the largest candidate"},
        "affinity_adjust": {"value": _num(c.get("affinity_adjust")), "basis": "switching bonus for the session's current deployment, penalty for the others"},
    }  # fmt: skip
    view: dict[str, Any] = {
        "deployment": c.get("deployment"), "rank": rank, "score": _num(c.get("score")),
        "quality": {"value": _num(c.get("quality")), "uncertainty": _num(c.get("uncertainty")), "kind": kind, "basis": words, "evidence": c.get("evidence")},
        "estimates": estimates,
        "notes": [n for n in notes if not n.startswith(("latency:", "load:"))],
        **(_facts(rec, c.get("deployment")) if rec is not None else {}),
        "memory": memory_explanation(c),
    }  # fmt: skip
    t = c.get("timing")
    if isinstance(t, dict) and t:
        s = str(t.get("service_source") or "")
        view["time_estimate"] = {
            **{k: _num(t.get(k)) for k in ("eta_ms", "expected_wait_ms", "load_ms", "service_ms")}, "queue": t.get("queue"),
            "basis": ("service time observed on recent requests through this gateway" if s.startswith("observed") else "service time from a probe" if s == "measured" else "service time from a size heuristic (nothing observed yet)")
            + "; the wait is computed from the slots in use at that instant. An estimate made before dispatch, not what happened",
        }  # fmt: skip
    r = c.get("research")
    if isinstance(r, dict) and r:
        view["research"] = r
    return view


def _research_sentences(rec: dict[str, Any], chosen: dict[str, Any] | None) -> list[str]:
    r = rec.get("research")
    if not isinstance(r, dict) or not r:
        return []
    intent = r.get("intent") or {}
    out = [
        ("The current user message states research or sourcing intent" + (f" ({intent.get('phrase')})" if intent.get("phrase") else "") + ", so the request was treated as research.")
        if intent.get("primary") else "The current user message mentions research, but it is also a coding request, so research is only one part of it."
    ]
    if r.get("quality_from"):
        out.append("Quality was judged on: " + str(r["quality_from"]) + ".")
    ev = (chosen or {}).get("research") or {}
    if ev.get("used_for_ranking"):
        se, ca, j = ev.get("search_execution") or {}, ev.get("citation_accuracy") or {}, ev.get("joint") or {}
        out.append(
            f"For {chosen.get('deployment')}: in the operator's imported trials a fresh web search was executed in {se.get('executed')} of {se.get('trials')}, "  # type: ignore[union-attr]
            f"and {ca.get('supported')} of {ca.get('checked')} checked claims were supported by their cited source. Joint score {j.get('score')} ({j.get('method')}), "
            f"measured {ev.get('age_days')} days before this request."
        )
    elif chosen is not None:
        out.append(f"{chosen.get('deployment')} has no usable research measurement ({ev.get('status', 'missing')}): {ev.get('why') or 'it was ranked on its labelled prior'}.")
    if any(isinstance(c, dict) and (c.get("research") or {}).get("trials") for c in rec.get("candidates") or []):
        out.append("These counts describe earlier trials that the operator ran and imported. ModelSaar did not check the citations of this answer, and never does.")
    else:
        out.append("No research trial counts are recorded for any candidate. ModelSaar does not check the citations of an answer.")
    if r.get("session_pin"):
        out.append("Session pin: " + str(r["session_pin"]) + ".")
    return out


def _response_sentences(rec: dict[str, Any]) -> list[str]:
    resp = rec.get("response")
    if not isinstance(resp, dict) or not resp:
        if outcome_class(rec.get("outcome")) == "answered":
            return ["Whether this answer contained structured tool calls was not recorded for this request (recorded for answers since the admin console was added)."]
        return []
    n = resp.get("tool_calls")
    if resp.get("form") == "stream":
        return [f"The streamed answer carried {n} structured tool call id(s)." if n else "No structured tool call was seen in the streamed answer: the model answered in text."]
    names = ", ".join(resp.get("tool_names") or [])
    return [
        (f"The answer contains {n} structured tool call(s)" + (f" ({names})" if names else "") + ". That a tool was called is a fact about this answer; what the tool returned and whether the final answer cites it correctly is not checked by ModelSaar.")
        if n else "The answer contains no structured tool call: the model answered in text" + (f" (finish reason {resp.get('finish_reason')})." if resp.get("finish_reason") else ".")
    ]


_COSTS = (
    ("latency_cost", "latency cost"), ("residency_cost", "loading cost"), ("overhead_cost", "memory-footprint cost"),
)  # fmt: skip


def _tie_sentence(chosen: dict[str, Any], other: dict[str, Any]) -> str | None:
    """One sentence for two candidates with the same quality figure: which operational estimates put the
    chosen one first. ``None`` when their quality differs (then quality is part of the answer already)."""
    qa, qb = chosen["quality"]["value"], other["quality"]["value"]
    if qa is None or qb is None or abs(qa - qb) > 0.0005:
        return None
    a, b = chosen["deployment"], other["deployment"]
    favour, against = [], []
    for key, label in _COSTS:
        x, y = chosen["estimates"][key]["value"], other["estimates"][key]["value"]
        if x is None or y is None or x == y:
            continue
        (favour if x < y else against).append(f"a lower {label} ({min(x, y):g} against {max(x, y):g}; {chosen['estimates'][key]['basis'] if key != 'residency_cost' else 'whether the model is already loaded'})")
    x, y = chosen["estimates"]["affinity_adjust"]["value"], other["estimates"]["affinity_adjust"]["value"]
    if x is not None and y is not None and x != y:
        (favour if x > y else against).append(f"the session's affinity ({max(x, y):+g} against {min(x, y):+g})")
    head = f"{b} has the same quality figure ({qb:g}), so quality did not decide between them"
    if not favour and not against:
        return head + ": every recorded operational estimate is equal as well, and equal scores keep the order of the registry, which is not a judgement of either."
    if not favour:
        return head + f"; on operational estimates {b} has " + " and ".join(against) + f", yet {a} is first (see the recorded reasons)."
    return (
        head + f": {a} came first on operational estimates made before dispatch — it has " + " and ".join(favour)
        + (f"; {b} has " + " and ".join(against) + ", which weighed less under this profile" if against else "") + "."
    )


def explain(rec: dict[str, Any]) -> dict[str, Any]:
    """A structured, plain-language account of one decision record: what was asked (structurally), what
    was allowed to answer, why the chosen deployment came first and what each number rests on, what tied
    the request to a deployment, what happened. Built only from the record; where the record is silent the
    explanation says so."""
    req = rec.get("requirements") if isinstance(rec.get("requirements"), dict) else {}
    cands = [c for c in rec.get("candidates") or [] if isinstance(c, dict)]
    views = [_cand_view(c, i + 1, rec) for i, c in enumerate(cands)]
    chosen_id = rec.get("chosen")
    chosen = next((v for v in views if v["deployment"] == chosen_id), None)
    aff = rec.get("affinity") if isinstance(rec.get("affinity"), dict) else {}
    load = rec.get("load") if isinstance(rec.get("load"), dict) else {}
    oc, meaning = OUTCOME_CLASSES.get(str(rec.get("outcome")), ("other", "an outcome this console has no description for; shown as recorded"))

    # --- what was asked (structure only) ---
    needs = [label for key, label in (
        ("needs_tools", "tool support"), ("needs_vision", "image input"), ("needs_audio", "audio input"), ("needs_video", "video input"),
        ("needs_json_schema", "JSON-schema output"), ("needs_json_object", "JSON output"), ("needs_continuation", "reasoning continuation"),
    ) if req.get(key)]  # fmt: skip
    tokens = (req.get("tokens") or {}).get("total") if isinstance(req.get("tokens"), dict) else None
    asked = {
        "requested_model": rec.get("requested_model"), "alias": rec.get("alias"), "explicit": bool(rec.get("explicit")), "endpoint": rec.get("endpoint") or "chat",
        "profile": rec.get("profile"), "stream": bool(rec.get("stream")), "task": req.get("primary_task"), "ambiguous": req.get("ambiguous"),
        "task_labels": req.get("tasks") or {}, "signals": req.get("signals") or [], "needs": needs, "context_tokens": tokens,
        "classifier": rec.get("classifier") or {},
    }  # fmt: skip

    # --- why this deployment ---
    why: list[str] = []
    if chosen_id is None:
        why.append("No deployment was chosen.")
    elif rec.get("explicit"):
        why.append(f"The request named {chosen_id} itself, so there was no choice to make among deployments (it still had to pass every hard requirement).")
    elif aff.get("tool_round_trip"):
        why.append(f"This turn carries the results of tool calls that {aff['tool_round_trip']} issued. A tool round trip always stays on the deployment that started it.")
    elif aff.get("status") == "found" and aff.get("pinned") == chosen_id:
        why.append(f"The session was already pinned to {chosen_id} (session id from {aff.get('session_source')}). A pinned deployment that still qualifies is kept: continuity outranks score.")
    elif load.get("spilled"):
        sp = load["spilled"][-1] if isinstance(load["spilled"], list) and load["spilled"] else {}
        why.append(f"Admission refused {sp.get('from')} (or the wait budget ran out), and the request went to {sp.get('to')}, a candidate of comparable quality with a free slot.")
    elif load.get("moved"):
        why.append(f"The ranking's first choice was {load.get('ranked_first')}; load-aware selection moved the request to {chosen_id}: {load.get('why')}.")
    elif chosen is not None and chosen["rank"] == 1:
        why.append(f"{chosen_id} had the highest score among the {len(views)} eligible candidate(s) under the {rec.get('profile')} profile.")
    else:
        why.append(f"{chosen_id} was chosen; the record does not single out one rule for it. See the recorded reasons below.")
    if aff.get("status") == "pin_not_forced_for_research":
        why.append(f"The session was pinned to {aff.get('pinned')}; for this research turn the pin was a preference, not a rule, because a usable research measurement existed elsewhere.")
    if aff.get("status") == "pinned_ineligible_rerouted":
        why.append("The session's pinned deployment no longer qualified, so the request was ranked afresh.")
    if rec.get("escalated_to_cloud") is True:
        why.append(f"Cloud escalation: {ESCALATION_REASONS.get(str(rec.get('escalation_reason')), 'reason not recorded')}; the alias's cloud member was used.")
    if (rec.get("scheduling") or {}).get("replicas"):
        why.append("Replica scheduling: among verified replicas of the same model, the least occupied one is used.")
    if chosen is not None:
        q = chosen["quality"]
        why.append(f"Its quality figure, {q['value']}, is {q['basis']}.")
    why += _research_sentences(rec, chosen)
    decided_by_rank = chosen is not None and chosen["rank"] == 1 and not (rec.get("explicit") or aff.get("tool_round_trip") or load.get("moved") or load.get("spilled") or (aff.get("status") == "found" and aff.get("pinned") == chosen_id))
    ties = {v["deployment"]: _tie_sentence(chosen, v) for v in views if decided_by_rank and v is not chosen} if chosen is not None else {}
    why += [t for t in ties.values() if t][:3]

    # --- alternatives ---
    alternatives = []
    for v in views:
        if v["deployment"] == chosen_id:
            continue
        line = f"Ranked {v['rank']} of {len(views)}"
        if chosen is not None and v["score"] is not None and chosen["score"] is not None:
            line += f", score {v['score']:+.3f} against {chosen['score']:+.3f}"
        line += f". Quality {v['quality']['value']}: {v['quality']['basis']}."
        alternatives.append({**v, "summary": line, **({"tie": ties[v["deployment"]]} if ties.get(v["deployment"]) else {})})

    # --- continuity, failures ---
    continuity: list[str] = []
    if rec.get("failover_note"):
        continuity.append("Failover to another model was not allowed: " + str(rec["failover_note"]) + ".")
    for f in rec.get("failover") or []:
        if isinstance(f, dict):
            continuity.append("Failover before anything was sent to the caller: " + ", ".join(f"{k} {v}" for k, v in f.items()) + ".")
    if load.get("fixed"):
        continuity.append("Not movable for load: " + str(load["fixed"]) + ".")
    if load.get("would_move"):
        continuity.append("Observe mode: load-aware selection would have moved this request (" + str((load["would_move"] or {}).get("why") if isinstance(load["would_move"], dict) else load["would_move"]) + "); nothing was changed.")
    if rec.get("evictions"):
        continuity.append("Unloaded to make room (opt-in eviction): " + ", ".join(map(str, rec["evictions"])) + ".")
    for tr in (rec.get("cascade") or {}).get("trace") or []:
        if isinstance(tr, dict):
            continuity.append(f"Cascade stage {tr.get('deployment')}: {'accepted' if tr.get('accepted') else 'not accepted (' + str(tr.get('reason')) + ')'}.")

    timing = rec.get("timing") if isinstance(rec.get("timing"), dict) else {}
    happened = {
        "outcome": rec.get("outcome"), "class": oc, "class_label": CLASS_LABELS[oc], "meaning": meaning, "detail": rec.get("outcome_detail") or "",
        "served_by": timing.get("deployment") or (chosen_id if oc == "answered" else None),
        "measured": {k: _num(timing.get(k)) for k in ("admission_wait_ms", "service_ms", "ttft_ms") if timing.get(k) is not None},
        "routing_ms": _num(rec.get("overhead_ms")),
        "timing_note": "Measured for this request by the gateway's own clock." if timing else "No timing was recorded for this request (recorded since 1.0, for dispatched requests).",
        "response": _response_sentences(rec),
        "budget": rec.get("budget") or {},
    }  # fmt: skip
    per_remedies = rec.get("exclusion_remedies") if isinstance(rec.get("exclusion_remedies"), dict) else None
    excluded = [
        {
            "deployment": d, "reasons": [str(x) for x in (rs if isinstance(rs, list) else [rs])],
            # verbatim, as the eligibility filter gave them; the flat "remedies" below is the 422 body's list
            "remedies": [str(x) for x in per_remedies.get(d) or []] if per_remedies is not None else NOT_RECORDED,
            **_facts(rec, d),
        }
        for d, rs in sorted((rec.get("exclusions") or {}).items())
    ]  # fmt: skip
    # --- pinning and locality (recorded since WO 1.6; older records say so rather than guess) ---
    fa = rec.get("failover_allowed")
    pinning = {
        "failover_allowed": fa if isinstance(fa, bool) else NOT_RECORDED,
        "failover_note": str(rec.get("failover_note") or "") if "failover_note" in rec else NOT_RECORDED,
        "pin_reason": (str(rec.get("pin_reason")) or "none") if "pin_reason" in rec else NOT_RECORDED,
        "pinned_deployment": aff.get("tool_round_trip") or (aff.get("pinned") if aff.get("status") == "found" else None),
        "reasons": {
            "tool_round_trip": "a tool round trip: the turn carries results of tool calls this deployment issued",
            "continuation": "reasoning continuation state that only the deployment that produced it can use",
            "session": "the session is pinned to this deployment and it still qualifies",
            "none": "nothing tied this request to one deployment",
        },
    }  # fmt: skip
    locality = {"mode": str(rec.get("locality_mode") or NOT_RECORDED)}
    return {
        "request_id": rec.get("request_id"), "created_at": _num(rec.get("created_at")),
        "headline": f"{rec.get('requested_model') or '?'} → {chosen_id or 'no deployment'} · {CLASS_LABELS[oc].lower()}",
        "asked": asked, "chosen": chosen, "why": why, "alternatives": alternatives,
        "excluded": excluded, "remedies": [str(x) for x in rec.get("remedies") or []],
        "pinning": pinning, "locality": locality,
        # WO 3.3: residency and the memory budget for the chosen deployment at decision time
        "memory": chosen["memory"] if chosen is not None else NOT_RECORDED,
        # WO 4.7: cloud escalation, redaction counts and cap use (burst mode only)
        "burst": burst_explanation(rec),
        "continuity": continuity, "happened": happened,
        "recorded_reasons": [str(x) for x in rec.get("reasons") or []],
        "config_hash": rec.get("config_hash"), "registry_version": rec.get("registry_version"),
        "legend": {
            "measured": "measured on this installation (an eval run, or counts the operator imported)",
            "learned": "learned from recorded outcomes (opt-in)",
            "borrowed": "a measurement of a different task, used as weak evidence",
            "prior": "an assumption from the catalogue or the operator; not a measurement",
            "heuristic": "nothing known: a default, adjusted by model size",
            "estimate": "an operational estimate (latency, load, memory) made before dispatch",
        },
        "capability_evidence": CAPABILITY_EVIDENCE,
        "privacy": "Routing metadata only. Prompts, answers, tool arguments and tool results are not in this record.",
        **({"dry_run": {"note": DRY_RUN_NOTE, "differences": [str(x) for x in (rec["dry_run"].get("skipped") or [])]}} if isinstance(rec.get("dry_run"), dict) and rec.get("dry_run") else {}),
        "record": rec,
    }  # fmt: skip


async def requests_endpoint(request: Request) -> Response:
    try:
        state = _admin(request)
        rid = request.path_params.get("request_id")
        if rid:
            rec = state.store.get_decision(rid) if state.store else None
            if rec is None:
                keep = state.cfg.observability.retention_days
                return _json(404, error_body(f"no decision record with id {rid!r}. Records are kept for {keep} days; a dry run from the CLI is not stored.", code="not_found"))
            return _json(200, explain(rec))
        return _json(200, await asyncio.to_thread(list_requests, state.store, state.cfg, dict(request.query_params)))
    except ProtocolError as e:
        return _json(e.status, e.body())


DRY_RUN_NOTE = (
    "Nothing was sent anywhere: no model, no tokenizer endpoint and no classifier was asked, no session pin was read or created, "
    "and nothing was written to the decision log. The body was used for this call only."
)


async def _dry_route(router, body: dict[str, Any]):  # type: ignore[no-untyped-def]
    """Route ``body`` without dispatching or recording anything (``Router.route_chat(dry=True)``). No
    header is passed, so no session is identified; the caller id is one no real caller has."""
    from .routing.router import NoEligibleDeployment

    try:
        dec = await router.route_chat(copy.deepcopy(body), {}, "console-dry-run", dry=True)
        dec.outcome = "explain_only"
    except NoEligibleDeployment as e:
        dec = e.decision
    return router.annotate(dec)


async def explain_endpoint(request: Request) -> Response:
    """Dry run: route a request body and explain the decision. Nothing leaves the gateway and nothing is
    kept — see ``Router.route_chat(dry=True)``; the explanation lists what a live request would also do."""
    from .protocol.openai import parse_chat_request

    try:
        state = _admin(request)
        _guard_mutation(request)
        body = await _read_body(request, state.cfg.server.max_request_bytes)
        parse_chat_request(body)
    except ProtocolError as e:
        return _json(e.status, e.body())
    dec = await _dry_route(state.router, body)
    return _json(200, explain(dec.as_dict()))


# --------------------------------------------------------------------------- #
# Dashboard
# --------------------------------------------------------------------------- #
def _pct(values: list[float]) -> dict[str, Any] | None:
    if not values:
        return None
    v = sorted(values)
    at = lambda p: v[min(len(v) - 1, int(round(p * (len(v) - 1))))]  # noqa: E731
    return {"n": len(v), "p50": round(at(0.5), 1), "p95": round(at(0.95), 1), "max": round(v[-1], 1)}


def traffic_summary(store, cfg: Config, window: str) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    """Requests, outcomes and latency over a window, from the decision log — with its coverage stated: the
    log may be off, shorter than the window, or longer than one scan reads."""
    seconds = WINDOWS[window]
    now = time.time()
    obs = cfg.observability
    out: dict[str, Any] = {
        "window": window, "from": now - seconds, "to": now, "source": "decision log (routing metadata)",
        "decision_log_enabled": bool(obs.decision_log and store is not None), "retention_days": obs.retention_days,
        "records": 0, "scanned": 0, "truncated": False, "oldest_record": None,
        "by_class": {}, "by_outcome": {}, "by_task": {}, "by_deployment": {}, "failures": 0, "counted": 0, "failure_rate": None, "latency": {},
        "notes": [],
    }  # fmt: skip
    burst_mode = cfg.security.locality_mode == "local_first_burst"
    if burst_mode:
        out["burst"] = {"records": 0, "escalated": 0, "not_escalated": 0, "by_reason": {}, "redaction_counts": {}, "redaction_refused": 0, "cap_refused": 0}
    if store is None:
        out["notes"].append("No state database: nothing is recorded.")
        return out
    if not obs.decision_log:
        out["notes"].append("observability.decision_log is off: requests are not recorded, so this summary is empty.")
    if seconds > obs.retention_days * 86400:
        out["notes"].append(f"Records are kept for {obs.retention_days} days, less than this window.")
    total = store.count_decisions(after=now - seconds)
    rows = store.scan_decisions(after=now - seconds, limit=SCAN_LIMIT)
    out["records"], out["scanned"], out["truncated"] = total, len(rows), total > len(rows)
    if out["truncated"]:
        out["notes"].append(f"{total} records in the window; the newest {len(rows)} were read for the breakdowns below.")
    lat: dict[str, list[float]] = {"admission_wait_ms": [], "answer_ms": [], "first_byte_ms": [], "routing_ms": []}
    answered = timed = 0
    for _rid, created, raw in rows:
        rec = _parse(raw)
        if rec is None:
            continue
        out["oldest_record"] = created
        row = summarize(rec)
        cls = row["outcome_class"]
        if burst_mode and row["burst"] is not None:
            bs, b = out["burst"], row["burst"]
            bs["records"] += 1
            bs["escalated" if b["escalated_to_cloud"] else "not_escalated"] += 1
            if b["escalation_reason"]:
                bs["by_reason"][b["escalation_reason"]] = bs["by_reason"].get(b["escalation_reason"], 0) + 1
            for k, n in ((b["redaction"] or {}).get("counts") or {}).items():
                bs["redaction_counts"][k] = bs["redaction_counts"].get(k, 0) + n
            bs["redaction_refused"] += bool((b["redaction"] or {}).get("refused"))
            bs["cap_refused"] += b["cap_exhausted"] is not None
        out["by_class"][cls] = out["by_class"].get(cls, 0) + 1
        out["by_outcome"][str(row["outcome"])] = out["by_outcome"].get(str(row["outcome"]), 0) + 1
        if cls in ("dry_run", "in_progress"):
            continue
        out["counted"] += 1
        if row["task"]:
            out["by_task"][row["task"]] = out["by_task"].get(row["task"], 0) + 1
        if cls in FAILURE_CLASSES:
            out["failures"] += 1
        if row["chosen"]:
            d = out["by_deployment"].setdefault(row["chosen"], {"requests": 0, "answered": 0, "failed": 0})
            d["requests"] += 1
            d["answered"] += cls == "answered"
            d["failed"] += cls in FAILURE_CLASSES
        if cls == "answered":
            answered += 1
            timed += row["answer_ms"] is not None or row["first_byte_ms"] is not None
        for k in lat:
            if row[k] is not None and (k == "routing_ms" or cls == "answered"):
                lat[k].append(row[k])
    out["failure_rate"] = round(out["failures"] / out["counted"], 4) if out["counted"] else None
    out["latency"] = {k: _pct(v) for k, v in lat.items()}
    out["latency_coverage"] = {"answered": answered, "with_timing": timed, "note": "Answer and first-byte times are recorded per request since 1.0; older records have none."}
    out["definitions"] = {
        "counted": "requests that reached a final outcome (dry runs and unfinished records are left out)",
        "failures": "backend failed, gateway error or outcome uncertain; a request refused before dispatch (no eligible deployment, at capacity) is not a failure of a model",
        "answer_ms": "dispatch to the complete answer (for a stream: to its last event)", "first_byte_ms": "streams only: dispatch to the first byte",
        "admission_wait_ms": "time waiting for a slot before dispatch", "routing_ms": "the gateway's own decision time",
    }  # fmt: skip
    return out


CANONICAL_ARCHIVE = re.compile(r"https://github\.com/gopalasubramanium/modelsaar/archive/([0-9a-f]{40})\.tar\.gz")
_NO_COMMIT = "the version is the installed package's; no commit is recorded in this installation (installed from a wheel or an sdist)"


def _git_head(root: Path) -> str | None:
    """The commit ``root/.git`` points at, read from the files (no command is run); None unless it is a
    full SHA."""
    try:
        head = (root / ".git" / "HEAD").read_text(encoding="utf-8").strip()
        sha = head
        if head.startswith("ref:"):
            ref = head.split(None, 1)[1]
            ref_file = root / ".git" / ref
            if ref_file.exists():
                sha = ref_file.read_text(encoding="utf-8").strip()
            else:
                packed = (root / ".git" / "packed-refs").read_text(encoding="utf-8").splitlines()
                sha = next((ln.split()[0] for ln in packed if ln.endswith(" " + ref)), "")
    except (OSError, IndexError):
        return None
    return sha if len(sha) == 40 and all(ch in "0123456789abcdef" for ch in sha) else None


def revision_info(package_dir: Path | None = None, dist: Any = None) -> dict[str, Any]:
    """The running build, as far as the installation itself proves it. The version is the loaded
    package's, always. A commit is shown only when one of these holds, and nothing is guessed:

    * the code that is loaded runs from a git checkout: that checkout's HEAD (read from files);
    * pip recorded where the loaded installation came from (``direct_url.json``) and that is either a VCS
      commit, or the canonical repository's archive of one immutable full SHA —
      ``https://github.com/gopalasubramanium/modelsaar/archive/<40 hex>.tar.gz`` exactly, which is how the
      installer pins a release. Any other URL (a branch or tag archive, another repository, a mirror) names
      no provable commit.

    Installation metadata is trusted only if it belongs to the code that is loaded: with two installations
    on the path, the metadata Python finds first may describe the other one."""
    loaded = (package_dir or Path(__file__).parent).resolve()
    info: dict[str, Any] = {"version": __version__, "commit": None, "basis": _NO_COMMIT}
    checkout = next((r for r in (loaded.parent, loaded.parent.parent) if (r / ".git").exists()), None)
    if checkout is not None:
        sha = _git_head(checkout)
        if sha:
            info.update({"commit": sha, "basis": "HEAD of the git checkout the loaded code runs from; uncommitted changes, if any, are not visible here"})
        else:
            info["basis"] = "the loaded code runs from a git checkout whose HEAD could not be read as a commit"
        return info
    try:
        if dist is None:
            from importlib import metadata

            dist = metadata.distribution("modelsaar")
        direct = json.loads(dist.read_text("direct_url.json") or "{}")
        owns = Path(str(dist.locate_file("modelsaar"))).resolve() == loaded
    except Exception:  # noqa: BLE001 - no metadata, or unreadable: nothing is proven
        return info
    if not isinstance(direct, dict) or not direct:
        return info
    url = str(direct.get("url") or "")
    if isinstance(direct.get("dir_info"), dict) and url.startswith("file://"):
        root = Path(url2pathname(urlsplit(url).path)).resolve()
        if root == loaded.parent or root in loaded.parents:
            info["basis"] = "installed from a local directory that is not a git checkout, so no commit is recorded"
            return info
    if not owns:
        info["basis"] = "the installation metadata found on the path describes a different installation than the code that is loaded, so it proves nothing about this process"
        return info
    vcs = direct.get("vcs_info")
    if isinstance(vcs, dict) and re.fullmatch(r"[0-9a-f]{40}", str(vcs.get("commit_id") or "")):
        info.update({"commit": str(vcs["commit_id"]), "basis": "commit recorded by pip at install time (installed from a VCS URL)"})
    elif isinstance(direct.get("archive_info"), dict):
        m = CANONICAL_ARCHIVE.fullmatch(url)
        if m:
            info.update({"commit": m.group(1), "basis": "installed by pip from the canonical repository's archive of this commit (the URL pip recorded names the full SHA)"})
        else:
            info["basis"] = "installed from an archive that does not name an immutable commit of the canonical repository, so no commit is shown"
    return info


def health(state) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    r = state.router
    deps = r.registry.all()
    gen = [d for d in deps if d.role == "generative" and d.enabled]
    healthy = [d for d in gen if d.healthy]
    reasons = []
    if not state.ready:
        reasons.append("the gateway has not finished its first discovery")
    if r.last_refresh_error:
        reasons.append(f"last discovery refresh reported: {scrub_text(r.last_refresh_error)}")
    if gen and not healthy:
        reasons.append("no generative deployment is healthy")
    elif len(healthy) < len(gen):
        reasons.append(f"{len(gen) - len(healthy)} of {len(gen)} generative deployments are unhealthy")
    if not gen:
        reasons.append("no generative deployment is configured or discovered")
    status = "down" if (not state.ready or not healthy) else "degraded" if reasons else "ok"
    backends = []
    for bid in sorted(r.adapters):
        mine = [d for d in deps if d.backend_id == bid]
        circuit = r.admission.circuit(bid)
        backends.append({
            "id": bid, "type": r.adapters[bid].cfg.type, "deployments": len(mine), "healthy": sum(d.healthy for d in mine),
            "last_error": scrub_text(next((d.last_error for d in mine if d.last_error), "")),
            "circuit": None if circuit is None else ("open: requests to this backend are refused until the cool-down ends" if circuit.is_open() else "closed"),
        })  # fmt: skip
    return {
        "status": status, "reasons": reasons, "ready": bool(state.ready),
        "basis": "discovery and residency queries to each backend (every few seconds), and the gateway's own circuit breakers; no inference is run to check health",
        "generative": {"total": len(gen), "healthy": len(healthy)}, "backends": backends,
    }  # fmt: skip


def deployments_view(state) -> list[dict[str, Any]]:  # type: ignore[no-untyped-def]
    r = state.router
    stats = r.admission.stats()
    observed = r.latency.snapshot()
    now = time.time()
    out = []
    for d in sorted(r.registry.all(), key=lambda x: (x.role != "generative", x.id)):
        b, p = stats.get(f"backend:{d.backend_id}") or {}, stats.get(f"pool:{d.resource_pool}") or {}
        measured = sorted(k for k, m in d.measurements.items() if m.quality is not None and m.samples > 0)
        row: dict[str, Any] = {
            "id": d.id, "role": d.role, "backend": d.backend_id, "pool": d.resource_pool, "enabled": d.enabled, "healthy": d.healthy, "last_error": scrub_text(d.last_error or ""),
            "locality": d.locality, "parameter_size": d.parameter_size, "quantization": d.quantization, "fingerprint": d.fingerprint,
            "context": {"tokens": d.context_length, "source": d.raw_metadata.get("num_ctx_source") or d.raw_metadata.get("context_source") or "reported by the runtime"},
            "residency": {
                "loaded": bool(d.loaded), "observed_age_s": round(now - d.loaded_observed_at, 1) if d.loaded_observed_at else None,
                "basis": "the runtime's own list of resident models" if d.loaded_observed_at else "not reported by this runtime",
            },
            "queue": {"backend": {k: b.get(k) for k in ("active", "waiting", "uncertain", "limit")} if b else None, "pool": {k: p.get(k) for k in ("active", "waiting", "uncertain", "limit")} if p else None},
            "memory_gb": d.memory_gb_estimate, "memory_basis": d.memory_estimate_provenance,
            "capabilities": {k: d.cap(k) for k in ("tools", "vision", "json_schema", "thinking")},
            "observed_latency": observed.get(d.id),
            "quality_evidence": {"measured_tasks": measured, "prior": bool(d.quality_prior), "prior_source": d.quality_prior_provenance if d.quality_prior else None},
        }  # fmt: skip
        if d.role == "generative":
            ev = research_evidence(d, state.cfg.routing)
            row["research"] = {k: v for k, v in ev.as_dict().items() if k in ("status", "used_for_ranking", "why", "trials", "search_execution", "citation_accuracy", "joint", "age_days")}
        out.append(row)
    return out


async def dashboard(request: Request) -> Response:
    try:
        state = _admin(request)
        window = request.query_params.get("window") or "24h"
        if window not in WINDOWS:
            raise ProtocolError(f"window must be one of {', '.join(WINDOWS)}", status=400, code="invalid_request_error")
    except ProtocolError as e:
        return _json(e.status, e.body())
    cfg, r = state.cfg, state.router
    traffic = await asyncio.to_thread(traffic_summary, state.store, cfg, window)
    return _json(200, {
        "generated_at": time.time(),
        "gateway": {
            "revision": revision_info(), "started_at": state.started_at, "uptime_s": round(time.time() - state.started_at, 1),
            "config_path": cfg.config_path, "config_hash": cfg.config_hash, "registry_version": r.registry.version,
            "bind": f"{cfg.server.host}:{cfg.server.port}", "locality_mode": cfg.security.locality_mode, "log_prompts": cfg.security.log_prompts,
            "since_start": {"requests_total": state.requests_total, "requests_failed": state.requests_failed, "note": "counters of this process since it started; reset by a restart"},
        },
        "health": health(state),
        "traffic": traffic,
        "deployments": deployments_view(state),
        "aliases": {a: r.alias_contract(a) for a in cfg.aliases},
        "latency_mode": cfg.routing.load.mode,
        "classes": CLASS_LABELS,
        # WO 4.7: burst mode only; current cap use against each limit (read-only, nothing reserved)
        **({"burst": await asyncio.to_thread(burst_status, cfg, r)} if cfg.security.locality_mode == "local_first_burst" else {}),
    })  # fmt: skip


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
_PROFILES = ["quality", "balanced", "fast"]
# The allowlist. Every key here is read from the running configuration on each request (router.cfg /
# state.cfg), which is what makes "applies to new requests immediately" true. Nothing else is editable.
EDITABLE: list[dict[str, Any]] = [
    {"key": "routing.default_profile", "group": "Ranking", "label": "Default profile", "type": "enum", "choices": _PROFILES,
     "help": "How ranking weighs expected quality against latency, loading and memory when an alias does not set its own profile."},
    {"key": "routing.replica_scheduling", "group": "Ranking", "label": "Replica scheduling", "type": "enum", "choices": ["off", "least_loaded"],
     "help": "When the chosen model is served by several hosts with a verified identical identity, send the request to the least occupied one. Different models are never treated as replicas."},
    {"key": "routing.load.mode", "group": "Slow and saturated deployments", "label": "Load-aware selection", "type": "enum", "choices": ["off", "observe", "prefer"],
     "help": "observe: measure and record estimates, change nothing. prefer: a request may move to a deployment of comparable quality that is estimated to answer sooner. off: neither."},
    {"key": "routing.load.max_quality_drop", "group": "Slow and saturated deployments", "label": "Largest quality given up for a move", "type": "float", "min": 0.0, "max": 1.0, "step": 0.01,
     "help": "prefer mode: a move never gives up more estimated quality than this (0 to 1, the scale of the quality figures)."},
    {"key": "routing.load.min_gain_ms", "group": "Slow and saturated deployments", "label": "Smallest gain worth a move", "type": "float", "min": 0.0, "max": 600000.0, "step": 50.0, "unit": "ms",
     "help": "prefer mode: a move must be estimated to answer at least this much sooner."},
    {"key": "routing.load.allow_cold", "group": "Slow and saturated deployments", "label": "Allow moves to a model that is not loaded", "type": "bool",
     "help": "Off: a request never moves to a deployment that would first have to load its model."},
    {"key": "routing.research.detect", "group": "Research requests", "label": "Recognise research requests", "type": "bool",
     "help": "Explicit research or sourcing intent in the current user message decides the task. Off: such requests are classified by tool list and history, as in 1.0.0."},
    {"key": "routing.research.min_trials", "group": "Research requests", "label": "Fewest trials for a measurement to count", "type": "int", "min": 1, "max": 100000, "step": 1,
     "help": "An imported research measurement is ranked on from this many trials."},
    {"key": "routing.research.max_age_days", "group": "Research requests", "label": "Oldest measurement that counts", "type": "float", "min": 0.01, "max": 3650.0, "step": 1.0, "unit": "days",
     "help": "Older imported measurements are stale and not ranked on."},
    {"key": "routing.research.override_session_pin", "group": "Research requests", "label": "Let a research turn leave a pinned session", "type": "bool",
     "help": "On: a new research turn in a session pinned elsewhere may follow a usable research measurement. Tool round trips never move."},
]  # fmt: skip
_ALIAS_PROFILE = {"group": "Aliases", "type": "enum", "choices": _PROFILES, "help": "The ranking profile for requests that ask for this alias."}


def editable_settings(cfg: Config) -> list[dict[str, Any]]:
    """The allowlist for this configuration, with current and default values. Alias profiles exist for
    the aliases the configuration already defines; an alias cannot be created or removed here.

    ``key`` identifies a setting to the browser and in the history; ``path`` is where it lives in the
    configuration. They are kept apart because an alias name may itself contain dots: the key
    ``aliases.team.fast.profile`` is the profile of the alias ``team.fast``, never a nested ``team`` →
    ``fast``. A key is only ever looked up in this list, never split."""
    defaults = {"routing": RoutingConfig().model_dump(mode="json")}
    items = [{**e, "path": e["key"].split(".")} for e in EDITABLE]
    for name in cfg.aliases:
        items.append({"key": f"aliases.{name}.profile", "path": ["aliases", name, "profile"], "label": f"Profile of alias {name}", **_ALIAS_PROFILE})
    data = cfg.model_dump(mode="json")
    for it in items:
        it["value"] = _get(data, it["path"])
        if it["path"][0] != "aliases":
            it["default"] = _get(defaults, it["path"])
        it["applies"] = "to new requests, immediately; no restart"
    return items


def current_values(cfg: Config) -> dict[str, Any]:
    return {it["key"]: it["value"] for it in editable_settings(cfg)}


def _get(data: dict[str, Any], path: list[str]) -> Any:
    cur: Any = data
    for part in path:
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _set(data: dict[str, Any], path: list[str], value: Any) -> None:
    cur = data
    for part in path[:-1]:
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            nxt = cur[part] = {}
        cur = nxt
    cur[path[-1]] = value


def _coerce(item: dict[str, Any], value: Any) -> Any:
    """Check one proposed value against its allowlist entry. Strict: no strings for numbers, no numbers for
    booleans. The full configuration model validates the result again afterwards."""
    t = item["type"]
    if t == "bool":
        if not isinstance(value, bool):
            raise ValueError("must be true or false")
        return value
    if t == "enum":
        if not isinstance(value, str) or value not in item["choices"]:
            raise ValueError("must be one of " + ", ".join(item["choices"]))
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value in (float("inf"), float("-inf")):
        raise ValueError("must be a number")
    if t == "int":
        if isinstance(value, float) and not value.is_integer():
            raise ValueError("must be a whole number")
        value = int(value)
    else:
        value = float(value)
    if not item["min"] <= value <= item["max"]:
        raise ValueError(f"must be between {item['min']:g} and {item['max']:g}")
    return value


_SECRET_KEYS = {"api_key", "password", "secret", "token", "authorization"}


def redacted(obj: Any) -> Any:
    """The configuration as it may be shown. A value under a secret-bearing key is replaced whatever it
    is; names of environment variables and paths of key files are not secrets and stay. Every URL — a
    backend's ``base_url``, a tool's ``url``, a pipeline endpoint — is shown without credentials and
    without query values (``safe_url``)."""
    if isinstance(obj, dict):
        return {k: ("[set — not shown]" if (str(k).lower() in _SECRET_KEYS and v not in (None, "")) else redacted(v)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redacted(v) for v in obj]
    if isinstance(obj, str) and "://" in obj:
        return scrub_text(obj, limit=4096)
    return obj


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _disk(cfg: Config) -> tuple[Path | None, str | None, str]:
    """(path, text, problem) of the configuration file the gateway was started from."""
    if not cfg.config_path:
        return None, None, "the gateway was not started from a configuration file"
    path = Path(cfg.config_path)
    try:
        return path, path.read_text(encoding="utf-8"), ""
    except OSError as e:
        return path, None, f"the configuration file cannot be read ({type(e).__name__})"


def _history(store) -> list[dict[str, Any]]:  # type: ignore[no-untyped-def]
    if store is None:
        return []
    try:
        h = json.loads(store.get_meta(HISTORY_KEY) or "[]")
    except ValueError:
        return []
    return h if isinstance(h, list) else []


def settings_view(state) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    cfg = state.cfg
    path, text, problem = _disk(cfg)
    in_sync = text is not None and _digest(text) == cfg.config_hash
    writable = bool(path and text is not None and os.access(path, os.W_OK) and os.access(path.parent, os.W_OK))
    blockers = []
    if problem:
        blockers.append(problem)
    elif not in_sync:
        blockers.append("config.yaml on disk differs from the configuration this gateway is running (it was edited after the gateway started). Restart the gateway, or restore the file, before changing settings here.")
    if path is not None and text is not None and not writable:
        blockers.append("the configuration file or its folder is not writable by the gateway (a read-only mount, for instance)")
    history = _history(state.store)
    now = current_values(cfg)
    return {
        "config_path": cfg.config_path, "config_hash": cfg.config_hash, "in_sync": in_sync, "writable": writable,
        "can_apply": not blockers, "blockers": blockers,
        "editable": editable_settings(cfg),
        "effective": redacted(cfg.model_dump(mode="json", exclude={"config_path", "config_hash"})),
        "effective_note": "The configuration this process is running, defaults included. Inline secrets are not sent to the browser; key files are shown as paths only.",
        "history": history[-10:][::-1],
        "can_undo": bool(history) and all(c["key"] in now and now[c["key"]] == c["to"] for c in history[-1]["changes"]),
        "semantics": [
            "Only the settings listed as editable can be changed here. Each is read by the running gateway on every request, so a change applies to new requests at once and no restart is needed; requests already in flight finish under the old values.",
            "Applying writes config.yaml (atomically, with the permissions the file already has) after saving the previous file beside it as config.yaml.bak-<time>. Comments in config.yaml are not preserved; they remain in the backup.",
            "A preview can route a sample request under the running and under the proposed settings, side by side. That is a dry run on a separate copy of the configuration: nothing is sent to a model, a tokenizer or a classifier, nothing is recorded, and the running configuration is not touched.",
            "Everything else in the configuration is changed by editing config.yaml and restarting the gateway.",
        ],
    }  # fmt: skip


def plan_changes(cfg: Config, changes: Any) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Validate a proposed change set against the allowlist: (accepted changes, errors by key)."""
    if not isinstance(changes, dict) or not changes:
        raise ProtocolError("changes must be a non-empty object of setting key to new value", status=400, code="invalid_request_error")
    if len(changes) > 64:
        raise ProtocolError("too many changes in one request", status=400, code="invalid_request_error")
    allowed = {it["key"]: it for it in editable_settings(cfg)}
    plan, errors = [], {}
    for key, value in changes.items():
        it = allowed.get(key) if isinstance(key, str) else None
        if it is None:
            errors[str(key)[:120]] = "is not an editable setting"
            continue
        try:
            new = _coerce(it, value)
        except ValueError as e:
            errors[key] = str(e)
            continue
        if new != it["value"]:
            plan.append({"key": key, "path": it["path"], "label": it["label"], "from": it["value"], "to": new, "unit": it.get("unit")})
    return plan, errors


def _effects(plan: list[dict[str, Any]], cfg: Config) -> list[str]:
    out = []
    after = {c["key"]: c["to"] for c in plan}
    mode = after.get("routing.load.mode", cfg.routing.load.mode)
    if "routing.load.mode" in after:
        out.append({
            "off": "Serving latency is no longer measured and no estimates are recorded; routing is ranking alone.",
            "observe": "Serving latency is measured and estimates are recorded in every decision; no request is routed differently.",
            "prefer": "A request may now go to a deployment of comparable quality that is estimated to answer sooner, and may spill over when its first choice is saturated. Requests tied to a deployment (tool round trip, pinned session, explicit deployment) still never move.",
        }[mode])  # fmt: skip
    if mode != "prefer" and any(k in after for k in ("routing.load.max_quality_drop", "routing.load.min_gain_ms", "routing.load.allow_cold")):
        out.append(f"The move thresholds only take effect in prefer mode; the mode is {mode}.")
    if after.get("routing.research.detect") is False:
        out.append("Research requests will be classified by tool list and history again (the 1.0.0 behaviour); imported research measurements will not be used.")
    if after.get("routing.research.override_session_pin") is True:
        out.append("A new research turn in a session pinned to another deployment may now move to a deployment with a usable research measurement.")
    if "routing.research.min_trials" in after or "routing.research.max_age_days" in after:
        out.append("Which imported research measurements count changes at once; `modelsaar research check` and the dashboard show the result.")
    if any(k == "routing.default_profile" or k.startswith("aliases.") for k in after):
        out.append("Ranking weights change for the affected requests; hard requirements (capability, context, privacy, health, memory) are not affected by a profile.")
    return out


_UNSAVED = {"config_path", "config_hash"}


def proposed_config(cfg: Config, plan: list[dict[str, Any]]) -> Config:
    """The running configuration with the planned values and nothing else changed — a separate object,
    validated as a whole. Used to preview a change; the running configuration is not touched."""
    data = cfg.model_dump(mode="json", exclude=_UNSAVED)
    for c in plan:
        _set(data, c["path"], c["to"])
    return Config.model_validate(data).model_copy(update={"config_path": cfg.config_path, "config_hash": cfg.config_hash + "+preview"})


def _patched(text: str, plan: list[dict[str, Any]], cfg: Config) -> tuple[str, Config]:
    """The configuration file with the planned keys set, validated as a whole — and checked to mean
    exactly the running configuration plus the plan, so writing it can change nothing else (a default
    that the file left unstated, for instance, is not silently replaced by setting a key beneath it)."""
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise _SettingsProblem("the configuration file is not a mapping")
    for c in plan:
        _set(data, c["path"], c["to"])
    new_cfg = Config.model_validate(data)  # the whole configuration, not just the changed keys
    if cfg.security.trust_loopback and not new_cfg.security.trust_loopback:
        # Set for this run by `serve --trust-loopback`: kept for the running gateway, never written to the file
        # (and not an editable setting). Validated again, so its refusals still apply.
        new_cfg = with_trust_loopback(new_cfg)
    if new_cfg.model_dump(mode="json", exclude=_UNSAVED) != proposed_config(cfg, plan).model_dump(mode="json", exclude=_UNSAVED):
        raise _SettingsProblem("writing this change to config.yaml would alter other settings as well (the file leaves a default unstated above the changed key); make this change in config.yaml by hand")
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True), new_cfg


def _write_atomic(path: Path, text: str, mode: int) -> None:
    """Write beside ``path`` and rename over it. The temporary file is created exclusively, with ``mode``
    from its first byte (the mode of the file being replaced, so the file is never more readable than it
    was). The folder's own permissions are not touched."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{time.monotonic_ns():x}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _apply_live(state, new_cfg: Config) -> None:  # type: ignore[no-untyped-def]
    """Swap the running configuration. Only allowlisted keys differ, and each of them is read through
    ``state.cfg`` / ``router.cfg`` (or the latency tracker's own reference) per request."""
    state.cfg = new_cfg
    state.router.cfg = new_cfg
    state.router.latency.cfg = new_cfg.routing.load


def _settings_lock(state) -> asyncio.Lock:  # type: ignore[no-untyped-def]
    lock = getattr(state, "_settings_lock", None)
    if lock is None:
        lock = state._settings_lock = asyncio.Lock()
    return lock


def _commit(state, plan: list[dict[str, Any]], base_hash: Any, actor: str, kind: str) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    """Persist and activate a validated plan, or change nothing. Runs under the settings lock."""
    cfg = state.cfg
    if not isinstance(base_hash, str) or base_hash != cfg.config_hash:
        raise ProtocolError(
            "the configuration changed since this preview was made (another change was applied); reload the settings and preview again",
            status=409, code="settings_conflict",
        )  # fmt: skip
    path, text, problem = _disk(cfg)
    if problem or path is None or text is None:
        raise ProtocolError(f"settings cannot be saved: {problem}; nothing was changed", status=409, code="settings_not_persistable")
    if _digest(text) != cfg.config_hash:
        raise ProtocolError(
            "config.yaml on disk differs from the running configuration (edited after the gateway started). Restart the gateway or restore the file; nothing was changed",
            status=409, code="settings_out_of_sync",
        )  # fmt: skip
    try:
        new_text, new_cfg = _patched(text, plan, cfg)
    except Exception as e:  # noqa: BLE001 - pydantic/yaml errors: report (without values), change nothing
        raise ProtocolError(f"the resulting configuration is not valid: {_validation_text(e)}; nothing was changed", status=400, code="settings_invalid") from None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    n = 1
    while backup.exists():
        n += 1
        backup = path.with_name(f"{path.name}.bak-{stamp}-{n}")
    try:
        mode = (path.stat().st_mode & 0o777) or 0o600
        _write_atomic(backup, text, mode & 0o600)  # the backup is for the owner alone
        _write_atomic(path, new_text, mode)
    except OSError as e:
        raise ProtocolError(f"the configuration file could not be written ({type(e).__name__}); nothing was changed", status=409, code="settings_not_persistable") from None
    new_hash = _digest(new_text)
    _apply_live(state, new_cfg.model_copy(update={"config_path": str(path), "config_hash": new_hash}))
    entry = {
        "id": f"set_{int(time.time() * 1000):x}", "at": time.time(), "kind": kind, "by": actor,
        "changes": [{k: c[k] for k in ("key", "label", "from", "to")} for c in plan],
        "hash_before": cfg.config_hash, "hash_after": new_hash, "backup": backup.name,
    }  # fmt: skip
    if state.store is not None:
        try:
            state.store.set_meta(HISTORY_KEY, json.dumps((_history(state.store) + [entry])[-HISTORY_MAX:]))
        except Exception as e:  # noqa: BLE001 - the change itself is applied and on disk
            log.warning("settings history could not be written: %s", e)
    log.info("settings %s by admin key %s: %s (config %s -> %s)", kind, actor, ", ".join(f"{c['key']}: {c['from']!r} -> {c['to']!r}" for c in plan), cfg.config_hash, new_hash)
    return {
        "applied": entry["changes"], "config_hash": new_hash, "backup": backup.name, "history_id": entry["id"],
        "restart_required": False, "applies": "to new requests from now on; requests in flight finish under the old values",
    }  # fmt: skip


SETTINGS_BODY_MAX = 64 * 1024


def _route_brief(dec) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    ex = explain(dec.as_dict())
    return {
        "chosen": dec.chosen, "class": ex["happened"]["class"], "outcome": dec.outcome, "headline": ex["headline"], "task": ex["asked"]["task"], "profile": dec.profile,
        "why": ex["why"], "reasons": ex["recorded_reasons"],
        "candidates": [{"deployment": v["deployment"], "rank": v["rank"], "score": v["score"], "quality": v["quality"]["value"], "kind": v["quality"]["kind"]} for v in ([ex["chosen"]] if ex["chosen"] else []) + ex["alternatives"]],
        "excluded": len(ex["excluded"]), "load": {k: dec.load[k] for k in ("mode", "moved", "would_move", "why") if k in dec.load},
        "differences": ex.get("dry_run", {}).get("differences", []),
    }  # fmt: skip


async def sample_comparison(state, cfg: Config, proposed: Config | None, sample: Any) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    """Route one sample request twice — under the running configuration and under the proposed one — and
    put the two decisions side by side. Both are dry runs (nothing dispatched, counted, classified or
    recorded) on router views of their own, so the running router and its configuration are not touched;
    both see the same registry, occupancy and evidence, at this instant."""
    from .protocol.openai import parse_chat_request

    if not isinstance(sample, dict):
        raise ProtocolError("sample must be a chat request body (a JSON object)", status=400, code="invalid_request_error")
    parse_chat_request(sample)
    if proposed is None:
        return {"available": False, "why": "the proposed configuration is not valid, so there is nothing to route the sample under"}
    current = _route_brief(await _dry_route(state.router.with_config(cfg), sample))
    after = _route_brief(await _dry_route(state.router.with_config(proposed), sample))
    a, b = current["chosen"] or "no deployment", after["chosen"] or "no deployment"
    if current["chosen"] is None and after["chosen"] is None:
        summary = "This sample would be refused either way; the change does not make it routable."
    elif current["chosen"] != after["chosen"]:
        summary = f"This sample would go to {a} now and to {b} with the change."
    elif any(current[k] != after[k] for k in ("task", "profile", "candidates", "load", "why", "excluded")):
        summary = f"This sample would go to {a} either way, but not for the same reasons: its classification, scores or estimates differ between the two sides."
    else:
        summary = f"This sample would go to {a} either way, for the same reasons: the change does not affect this request."
    return {"available": True, "changed": current["chosen"] != after["chosen"], "summary": summary, "current": current, "proposed": after, "note": DRY_RUN_NOTE + " Occupancy and observed latency are those of this instant, so a later request may differ."}


async def settings(request: Request) -> Response:
    op = request.path_params.get("op")
    try:
        state = _admin(request)
        if request.method == "GET":
            if op is not None:
                return _json(404, error_body("not found", code="not_found"))
            return _json(200, settings_view(state))
        _guard_mutation(request)
        if op not in ("preview", "apply", "undo"):
            return _json(404, error_body("not found", code="not_found"))
        # A preview may carry a sample request, which is bounded like any request; the rest is small.
        body = await _read_body(request, SETTINGS_BODY_MAX + (state.cfg.server.max_request_bytes if op == "preview" else 0))
        if set(body) - {"changes", "base_hash", "confirm", "history_id", "sample"} or ("sample" in body and op != "preview"):
            raise ProtocolError("unknown field in request", status=400, code="invalid_request_error")
        actor = hashlib.sha256((state.auth._bearer(dict(request.headers)) or "").encode()).hexdigest()[:12]
        if op == "preview":
            plan, errors = plan_changes(state.cfg, body.get("changes"))
            if errors:
                return _json(400, {**error_body("some values are not valid; nothing was changed", code="settings_invalid"), "fields": errors})
            cfg = state.cfg  # one configuration for the whole preview, whatever is applied meanwhile
            valid, problem, proposed = True, "", None
            _path, text, _disk_problem = _disk(cfg)
            try:
                proposed = proposed_config(cfg, plan)
                if text is not None and plan and _digest(text) == cfg.config_hash:
                    _patched(text, plan, cfg)
            except Exception as e:  # noqa: BLE001
                valid, problem = False, _validation_text(e)
            view = settings_view(state)
            out = {
                "valid": valid, "problem": problem, "changes": [{k: v for k, v in c.items() if k != "path"} for c in plan], "nothing_to_change": not plan, "effects": _effects(plan, cfg),
                "base_hash": cfg.config_hash, "can_apply": bool(plan) and valid and view["can_apply"], "blockers": view["blockers"],
                "applies": "to new requests, immediately; no restart", "writes": "nothing — this is a preview",
            }  # fmt: skip
            if body.get("sample") is not None:
                out["sample"] = await sample_comparison(state, cfg, proposed if valid else None, body["sample"])
            return _json(200, out)
        if op == "apply":
            if body.get("confirm") is not True:
                raise ProtocolError("apply needs \"confirm\": true (preview first)", status=400, code="confirmation_required")
            async with _settings_lock(state):
                plan, errors = plan_changes(state.cfg, body.get("changes"))
                if errors:
                    return _json(400, {**error_body("some values are not valid; nothing was changed", code="settings_invalid"), "fields": errors})
                if not plan:
                    return _json(200, {"applied": [], "config_hash": state.cfg.config_hash, "restart_required": False, "nothing_to_change": True})
                return _json(200, _commit(state, plan, body.get("base_hash"), actor, "apply"))
        if op == "undo":
            if body.get("confirm") is not True:
                raise ProtocolError("undo needs \"confirm\": true", status=400, code="confirmation_required")
            async with _settings_lock(state):
                history = _history(state.store)
                if not history:
                    raise ProtocolError("there is no change to undo", status=409, code="nothing_to_undo")
                last = history[-1]
                if body.get("history_id") not in (None, last["id"]):
                    raise ProtocolError("only the most recent change can be undone", status=409, code="settings_conflict")
                current = current_values(state.cfg)
                if any(c["key"] not in current or current[c["key"]] != c["to"] for c in last["changes"]):
                    raise ProtocolError("these settings were changed again since; undo would overwrite a later change", status=409, code="settings_conflict")
                plan, errors = plan_changes(state.cfg, {c["key"]: c["from"] for c in last["changes"]})
                if errors or not plan:
                    raise ProtocolError("the previous values are no longer valid for this configuration; nothing was changed", status=409, code="settings_conflict")
                return _json(200, _commit(state, plan, body.get("base_hash"), actor, "undo"))
    except ProtocolError as e:
        return _json(e.status, e.body())
