"""HTTP gateway (Starlette). Implements the OpenAI-compatible surface, the
protected inspection API and the response-commitment rules:

* Bounded failover is allowed only *before* any response header/byte is
  committed, only on connection-level failures or upstream 5xx with no body
  streamed, and only to another deployment that passed the same hard filters.
* After commitment, failures terminate the stream with an SSE error frame;
  the gateway never switches deployments or splices a replacement answer.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hashlib
import io
import json
import logging
import math
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from . import __version__, admin_console, decision_feed, ensemble_text
from .adapters.base import AdapterError, UpstreamResponse, UpstreamStream
from .burst_dispatch import DispatchRefused, redirect_target_host, scoped, scrub, scrub_obj
from .burst_dispatch import prepare as prepare_cloud_dispatch
from .clock import expired, time_left
from .cluster_jobs import ClusterJobs, Job
from .config import Config
from .conversations import REPLAYABLE, ConversationError, ConversationStore
from .hosted_tools import HostedTools, Plan, ToolFailure
from .learning import LearningError, feedback_binding
from .lifecycle import LifecycleError
from .pii import RedactionRefused, redact_chat_body
from .pipelines import (
    crop_regions,
    guardrail_chat_body,
    ocr_chat_body,
    open_page,
    parse_ballot,
    parse_guardrail_answer,
    parse_guardrail_request,
    parse_layout_boxes,
    parse_ocr_answer,
    parse_ocr_request,
    parse_vote_request,
    vote_chat_body,
)
from .pipelines import decide as ensemble_decide
from .protocol.anthropic import (
    MessagesStreamTranslator,
    chat_to_message,
    error_to_anthropic,
    messages_to_chat,
)
from .protocol.decisions import decision_answers_problem, parse_decisions_request
from .protocol.openai import (
    ProtocolError,
    embedding_media_items,
    error_body,
    parse_chat_request,
    parse_embeddings_request,
    request_budget,
    sse_error_frame,
)
from .protocol.responses import (
    HOSTED_ITEM_PREFIX,
    HOSTED_ITEM_TYPES,
    ResponsesStreamTranslator,
    chat_to_response,
    error_to_responses,
    hosted_item_messages,
    hosted_item_text,
    input_as_items,
    response_skeleton,
    responses_to_chat,
)
from .protocol.sse import SSEParser, StreamObserver, rewrite_model_field
from .pulls import PullError
from .registry import Deployment
from .responses_store import ResponseStore, ResponseStoreError
from .routing.admission import AdmissionRejected
from .routing.cascade import acceptance_problem
from .routing.decision import Decision
from .routing.router import NoEligibleDeployment, Router
from .security import (
    LOOPBACK_CALLER,
    AuditCallerScope,
    Auth,
    bind_audit_caller,
    loopback_trusted,
    recorded_caller,
    redact,
)
from .store import Store
from .video_frames import sample_request

log = logging.getLogger("modelsaar.server")


class GatewayState:
    def __init__(self, cfg: Config, router: Router, auth: Auth, store: Store | None) -> None:
        self.cfg = cfg
        self.router = router
        self.auth = auth
        self.store = store
        self.started_at = time.time()
        self.ready = False
        self.requests_total = 0
        self.requests_failed = 0
        self.cluster_jobs = ClusterJobs(
            store, enabled=bool(cfg.routing.cluster_workers), lease_s=cfg.routing.cluster_job_lease_s,
            max_jobs=cfg.routing.cluster_max_job_records, per_owner=cfg.routing.cluster_max_jobs_per_key,
        )
        self.video_decoder = asyncio.Lock()
        self.layout_detector = asyncio.Lock()
        self._bg: list[asyncio.Task] = []
        self.response_store = ResponseStore(store, cfg.protocols.responses_store)
        self.conversations = ConversationStore(store, cfg.protocols.conversations, self.response_store.enabled)
        self.loop: asyncio.AbstractEventLoop | None = None

        async def embed(caller: str, alias: str, texts: list[str], deadline: float | None = None) -> tuple[list[list[float]], str, str]:
            """Embeddings for the hosted file_search tool, through the ordinary embeddings path."""
            body = {"model": alias, "input": texts}
            resp = await _embed_core(self, router, caller, body, None, deadline)
            try:
                payload = json.loads(bytes(resp.body))
            except Exception:  # noqa: BLE001
                payload = {}
            if resp.status_code != 200:
                err = payload.get("error") or {}
                if err.get("code") in ("deadline", "deadline_in_flight"):
                    raise ToolFailure("timeout", "the response's deadline passed while the query was being embedded")
                raise ToolFailure("embedding_failed", str(err.get("message") or f"HTTP {resp.status_code}")[:300])
            vectors = [d.get("embedding") for d in sorted(payload.get("data") or [], key=lambda d: d.get("index", 0))]
            if len(vectors) != len(texts) or not all(isinstance(v, list) and v for v in vectors):
                raise ToolFailure("embedding_failed", "the embeddings answer does not match the request")
            contract = next((c for c in cfg.embeddings if c.alias == alias), None)
            identity = (contract.identity if contract else None) or router._recorded_embedding_identity(alias)
            return vectors, resp.headers.get("x-modelsaar-deployment", ""), identity or ""

        self.hosted = HostedTools(cfg, store, embed)


def _json(status: int, body: dict[str, Any], headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers=headers)


def _no_eligible_response(dec: Decision) -> JSONResponse:
    budget_refusal = dec.outcome == "latency_budget_unmeetable"
    status = 404 if dec.outcome == "unknown_model" else 503 if dec.outcome == "admission_rejected" or budget_refusal else 422
    body = error_body(
        "; ".join(dec.reasons) or "no eligible deployment",
        code="no_eligible_deployment" if dec.outcome != "unknown_model" else "model_not_found",
        param="model",
        modelsaar={
            "request_id": dec.request_id,
            "blockers": dec.exclusions,
            "remedies": dec.remedies,
            "requirements": dec.requirements,
        },
    )
    headers = {"X-ModelSaar-Request-Id": dec.request_id}
    if budget_refusal:
        # Refused by the caller's own latency budget before any dispatch: the estimates are in the message
        # and per candidate; Retry-After is the soonest estimated wait among them.
        waits = [c.get("timing", {}).get("expected_wait_ms") or 0 for c in dec.candidates]
        headers["Retry-After"] = str(max(1, min(60, math.ceil(min(waits) / 1000.0)))) if waits and min(waits) else "2"
        body["error"]["code"] = "latency_budget_unmeetable"
        body["error"]["modelsaar"]["candidates"] = [{"deployment": c["deployment"], **c.get("timing", {})} for c in dec.candidates]
        body["error"]["modelsaar"]["budget"] = dec.budget
    elif status == 503:
        headers["Retry-After"] = "2"
        body["error"]["code"] = "admission_rejected"
    elif dec.outcome == "burst_cap_exhausted":
        # ADR-002 section 7: a cloud member qualified except for a hard cap. The cap, its use and its reset
        # time; the local and cloud blockers stay in ``blockers``. Nothing was dispatched.
        body["error"]["code"] = "burst_cap_exhausted"
        body["error"]["modelsaar"]["cap"] = dec.burst.get("cap_exhausted")
    return _json(status, body, headers)


def _redaction_refused_response(dec: Decision, dep_id: str, e: RedactionRefused) -> JSONResponse:
    """ADR-002 section 7: ``require_redaction`` is set and the body cannot be sent to the cloud deployment
    redacted. 422 with the mode and cause, the local blockers and the remedies; nothing was dispatched."""
    blockers = dict(dec.exclusions)
    for did, v in (dec.burst.get("local_classification") or {}).items():
        if did not in blockers:
            blockers[did] = list(v.get("blockers") or []) or [f"cannot answer within the remaining budget: {v.get('budget')}"]
    blockers[dep_id] = [f"redaction_unavailable: {e.cause}"]
    body = error_body(
        f"the request was escalated to {dep_id}, but require_redaction is set and it cannot be sent redacted: {e.cause}; nothing was dispatched",
        code="redaction_unavailable",
        param="model",
        modelsaar={
            "request_id": dec.request_id,
            "redaction": {"mode": e.mode, "cause": e.cause},
            "blockers": blockers,
            "remedies": e.remedies,
            "requirements": dec.requirements,
        },
    )
    return _json(422, body, {"X-ModelSaar-Request-Id": dec.request_id})


def _dispatch_refused_response(dec: Decision, dep_id: str, e: DispatchRefused) -> JSONResponse:
    """ADR-002 section 2 (WO 4.6): the request was escalated to ``dep_id`` but the dispatch cannot be made (a
    host off the burst allow-list, a missing or unusable credential, a backend type other than
    openai_compatible). 422 with the cause, the local blockers and the remedies; nothing was dispatched. The
    cause names the reference, never the credential value."""
    blockers = dict(dec.exclusions)
    for did, v in (dec.burst.get("local_classification") or {}).items():
        if did not in blockers:
            blockers[did] = list(v.get("blockers") or []) or [f"cannot answer within the remaining budget: {v.get('budget')}"]
    blockers[dep_id] = [f"{e.code}: {e.cause}"]
    body = error_body(
        f"the request was escalated to {dep_id}, but it cannot be dispatched: {e.cause}; nothing was dispatched",
        code=e.code,
        param="model",
        modelsaar={"request_id": dec.request_id, "blockers": blockers, "remedies": e.remedies, "requirements": dec.requirements},
    )
    return _json(422, body, {"X-ModelSaar-Request-Id": dec.request_id})


def _header(headers: dict[str, str], name: str) -> str | None:
    return next((v for k, v in headers.items() if k.lower() == name), None)


async def _read_json(request: Request, limit: int) -> dict[str, Any]:
    """Read a JSON object body of at most ``limit`` bytes (``server.max_request_bytes``). A declared
    ``Content-Length`` above the limit is refused before any byte is read; a streamed/chunked body is
    read incrementally and refused as soon as the limit is exceeded, so the gateway never buffers more
    than ``limit`` bytes of one request."""
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > limit:
        raise ProtocolError("request body too large", status=413)
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise ProtocolError("request body too large", status=413)
        chunks.append(chunk)
    raw = b"".join(chunks)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ProtocolError(f"invalid JSON body: {e.msg}") from e
    if not isinstance(data, dict):
        raise ProtocolError("request body must be a JSON object")
    return data


def _require_caller(state: GatewayState, request: Request) -> str:
    headers = dict(request.headers)
    digest = state.auth.caller(headers, full=True)
    bind_audit_caller(digest)  # the audit pseudonym of this request's decisions; cleared for every other caller
    if digest:
        return digest[:12]
    # security.trust_loopback: a keyless request from the TCP peer 127.0.0.1 (request.client is the connection's
    # own address; uvicorn's proxy-header rewriting is off while the setting is on). Admin routes never get here.
    if loopback_trusted(state.cfg, headers, request.client.host if request.client else None):
        return LOOPBACK_CALLER
    raise ProtocolError("missing or invalid API key", status=401, code="authentication_error")


def _require_admin(state: GatewayState, request: Request) -> None:
    if not state.auth.is_admin(dict(request.headers)):
        raise ProtocolError("admin key required", status=403, code="permission_error")


# --------------------------------------------------------------------------- #
# Chat completions
# --------------------------------------------------------------------------- #
async def chat_completions(request: Request) -> Response:
    state: GatewayState = request.app.state.gw
    router = state.router  # snapshot for this request
    state.requests_total += 1
    try:
        caller = _require_caller(state, request)
        body = await _read_json(request, state.cfg.server.max_request_bytes)
        req = parse_chat_request(body)
        frame_count = await sample_request(body, state.cfg.pipelines.video_frames, state.video_decoder, alias=state.cfg.aliases.get(req.model))
        if frame_count:
            req = parse_chat_request(body)
    except ProtocolError as e:
        state.requests_failed += 1
        return _json(e.status, e.body())

    return await _chat_core(state, router, caller, dict(request.headers), body, req, frame_count=frame_count)


async def cluster_job_endpoint(request: Request) -> Response:
    """Caller-owned, idempotent non-streaming inference with a durable dispatch boundary."""
    state: GatewayState = request.app.state.gw
    jobs = state.cluster_jobs
    if request.method == "POST":
        state.requests_total += 1
    job_headers: dict[str, str] = {}
    try:
        headers = dict(request.headers)
        owner = state.auth.caller(headers, full=True)
        bind_audit_caller(owner)
        if not owner:
            raise ProtocolError("missing or invalid API key", status=401, code="authentication_error")
        caller = owner[:12]  # existing router identity for affinity and the decision log
        if request.method == "GET":
            return _json(200, jobs.view(request.path_params["job_id"], owner))
        body = await _read_json(request, state.cfg.server.max_request_bytes)
        req = parse_chat_request(body)
        if req.stream:
            raise ProtocolError("cluster jobs return a complete response; use stream=false", param="stream")
        if request_budget(body) is not None:
            # Refused before the job is claimed: a job that accepted a budget and then waited past it would
            # be claiming something it does not do.
            raise ProtocolError(
                "cluster jobs do not take a time budget: a job is asynchronous and waits for one of its verified replicas "
                "(poll its Location). Remove modelsaar.budget, or use /v1/chat/completions for a bounded wait",
                code="budget_not_supported", param="modelsaar.budget",
            )
        jid, job = jobs.claim(owner, headers.get("idempotency-key", ""), body, headers)
        job_headers = {"X-ModelSaar-Job-Id": jid, "Location": f"/v1/cluster/jobs/{jid}"}
        if job is None:
            view = jobs.view(jid, owner)
            if view["state"] == "uncertain":
                return _json(
                    503,
                    error_body(
                        "previous job submission has an unknown outcome",
                        code="worker_outcome_unknown",
                        modelsaar={"job": view},
                    ),
                    job_headers,
                )
            return _json(202 if view["state"] in ("queued", "submitted") else 200, view, job_headers)
        renew = asyncio.create_task(job.renew())
        try:
            frames = await sample_request(body, state.cfg.pipelines.video_frames, state.video_decoder, alias=state.cfg.aliases.get(req.model))
            if frames:
                req = parse_chat_request(body)
            response = await _chat_core(
                state, state.router, caller, headers, body, req, frame_count=frames, cluster_job=job
            )
            rid = response.headers.get("x-modelsaar-request-id", "")
            dep = response.headers.get("x-modelsaar-deployment", "")
            succeeded = response.status_code < 400
            phase = "completed" if succeeded else "failed"
            outcome = "ok" if succeeded else "refused"
            if response.status_code >= 500 and job.submitted:
                phase, outcome = "uncertain", "worker_outcome_unknown"
            job.transition(
                "submitted" if job.submitted else "queued", phase, deployment=dep, rid=rid, outcome=outcome
            )
            response.headers.update(job_headers)
            return response
        except BaseException:
            # A loss after the durable dispatch marker can never reopen this job for submission.
            with contextlib.suppress(ProtocolError):
                view = jobs.view(jid, owner)
                if view["state"] in ("queued", "submitted"):
                    job.transition(
                        view["state"],
                        "uncertain" if job.submitted else "failed",
                        deployment=view["deployment"] or "",
                        rid=view["request_id"] or "",
                        outcome="worker_outcome_unknown"
                        if job.submitted
                        else "interrupted_before_submission",
                    )
            raise
        finally:
            renew.cancel()
            await asyncio.gather(renew, return_exceptions=True)
    except ProtocolError as exc:
        state.requests_failed += 1
        return _json(exc.status, exc.body(), job_headers)


async def _chat_core(state: GatewayState, router: Router, *args: Any, **kw: Any) -> Response:
    """``_chat_core_impl`` plus, in burst mode only, the ``X-ModelSaar-Escalated-To-Cloud`` response header
    (ADR-002 section 6, WO 4.6): ``true`` when the request's decision escalated it to a cloud deployment,
    ``false`` otherwise. Every chat outcome carries it in burst mode; no response carries it in any other mode."""
    seen: list[Decision] = []
    resp = await _chat_core_impl(state, router, *args, _seen=seen, **kw)
    if state.cfg.security.locality_mode == "local_first_burst":
        escalated = bool(seen) and bool((seen[-1].burst or {}).get("escalated_to_cloud"))
        resp.headers["X-ModelSaar-Escalated-To-Cloud"] = "true" if escalated else "false"
    return resp


async def _chat_core_impl(
    state: GatewayState,
    router: Router,
    caller: str,
    req_headers: dict[str, str],
    body: dict[str, Any],
    req: Any,
    protocol: str = "chat",
    protocol_notes: list[str] | None = None,
    frame_count: int = 0,
    cluster_job: Job | None = None,
    deadline: float | None = None,
    _seen: list[Decision] | None = None,
) -> Response:
    """Route and dispatch one validated chat-completions body. Shared by ``/v1/chat/completions`` and by
    the protocol translations (``/v1/responses``, ``/v1/messages``), which hand in an already translated
    body: every protocol goes through the same eligibility, admission, failover and commitment rules.

    ``deadline`` (``time.monotonic()``, non-streamed requests of the hosted-tool loop) is an absolute wall
    clock for this turn: routing, the admission wait and the dispatch each run against what is left of it.
    Past it nothing is dispatched (``504 deadline``); a dispatch still in flight is cut
    (``504 deadline_in_flight``) and its slot becomes an uncertain hold, because the backend may still be
    generating — it frees after ``admission.uncertain_hold_s``. A cut turn is never retried on another
    deployment and does not count against the backend's circuit breaker."""

    def _late(dec: Decision | None, code: str, why: str, headers: dict[str, str] | None = None) -> Response:
        if dec is None:
            dec = Decision(config_hash=state.cfg.config_hash, registry_version=router.registry.version, requested_model=str(body.get("model", "")), endpoint=protocol, caller=recorded_caller(caller))
        if code == "deadline":
            router.burst_release(dec, "the deadline passed before dispatch; nothing was sent")
        dec.outcome, dec.outcome_detail = "deadline", why
        router.record(dec)
        return _json(504, error_body(why, code=code, modelsaar={"request_id": dec.request_id}), {"X-ModelSaar-Request-Id": dec.request_id, **(headers or {})})

    def _mark(dec: Decision) -> None:
        if _seen is not None:
            _seen.append(dec)
        if frame_count:
            dec.compat["video_frames"] = str(frame_count)
        if protocol != "chat":
            dec.endpoint = protocol
            dec.compat["protocol"] = f"{protocol}: translated to the chat path (stateless, fail-closed)"
            if protocol_notes:
                dec.compat["protocol_notes"] = "; ".join(protocol_notes)

    try:
        if deadline is None:
            dec = await router.route_chat(body, req_headers, caller, job=cluster_job is not None)
        else:
            left = time_left(deadline)
            if left <= 0:
                return _late(None, "deadline", "the deadline passed before this model turn was routed; nothing was dispatched")
            dec = await asyncio.wait_for(router.route_chat(body, req_headers, caller, job=cluster_job is not None), left)
    except asyncio.TimeoutError:
        return _late(None, "deadline", "the deadline passed while this model turn was being routed; nothing was dispatched")
    except NoEligibleDeployment as e:
        state.requests_failed += 1
        _mark(e.decision)
        return _no_eligible_response(e.decision)
    _mark(dec)

    base_headers = {"X-ModelSaar-Request-Id": dec.request_id}
    if frame_count:
        base_headers["X-ModelSaar-Video-Frames"] = str(frame_count)
    attempts = 0
    max_attempts = 1 + (state.cfg.routing.max_failover_attempts if state.cfg.routing.pre_commit_failover else 0)
    tried: list[str] = []
    # Time budget (alias and/or request): max_wait_ms is one allowance for all admission waiting of this
    # request, whichever deployments it tries. When it is used up nothing waits any more.
    wait_ms = dec.budget.get("max_wait_ms") if not cluster_job else None
    wait_until = None if wait_ms is None else time.monotonic() + wait_ms / 1000.0
    waited = 0.0  # seconds spent in admission so far

    def _saturated(e: AdmissionRejected, dep_id: str, dep: Deployment, over_budget: bool) -> Response:
        """No slot within the rules: say so, with an honest hint for when to come back."""
        hold_ms, _ = router.latency.hold(dep, str(dec.requirements.get("primary_task") or "conversation"))
        est_ms, queue = router.admission.expected_wait_ms(dep, hold_ms)
        retry = str(max(1, min(60, math.ceil(est_ms / 1000.0)))) if est_ms else "2"
        state.requests_failed += 1
        router.burst_release(dec, "admission refused before dispatch; nothing was sent")
        dec.timing["admission_wait_ms"] = round(waited * 1000)
        if over_budget:
            dec.outcome = "wait_budget_exceeded"
            dec.budget["wait"] = "exceeded"
            dec.outcome_detail = f"waited {waited * 1000:.0f} ms of max_wait_ms={wait_ms} for {dep_id} ({queue}); nothing was dispatched"
            message = (
                f"the request's wait budget ({wait_ms} ms) ran out before a slot was free on {dep_id} ({queue})"
                + (f"; it stays on that deployment because {dec.load['fixed']}" if dec.load.get("fixed") else "")
                + "; nothing was dispatched"
            )
            code, status = "wait_budget_exceeded", 503
        else:
            dec.outcome, dec.outcome_detail = "admission_rejected", e.message
            message, code, status = e.message, "admission_rejected", e.status
        router.record(dec)
        return _json(
            status,
            error_body(message, code=code, modelsaar={"request_id": dec.request_id, "deployment": dep_id, "estimated_wait_ms": round(est_ms), "queue": queue, "tried": list(tried)}),
            {**base_headers, "Retry-After": retry},
        )

    def _redirect_refused(dep_id: str, status: int, location: str | None, headers: dict[str, str]) -> Response:
        """ADR-002 section 2 (WO 4.6): a cloud deployment answered with a redirect. It is never followed (the
        adapter does not follow redirects) and is refused as a 502 with no failover. Only the target's host is
        recorded, never its path or query. The request reached the provider, so the cap reservation stands."""
        state.requests_failed += 1
        target = redirect_target_host(location, router.adapters[router.registry.get(dep_id).backend_id].base_url)
        dec.burst["redirect_refused"] = {"status": status, "target_host": target}
        dec.outcome = "upstream_redirect_refused"
        dec.outcome_detail = f"upstream {status} redirect to host {target or 'not given'} refused"
        router.record(dec)
        return _json(
            502,
            error_body(
                f"{dep_id} answered with a redirect ({status}) to host {target or 'not given'}; a cloud dispatch never follows a "
                "redirect, and this request is not retried on another deployment",
                code="upstream_redirect_refused",
                modelsaar={"request_id": dec.request_id, "deployment": dep_id, "redirect": {"status": status, "target_host": target},
                           "failover_allowed": False},
            ),
            headers,
        )

    candidate_ids = [c["deployment"] for c in dec.candidates]
    if cluster_job:
        candidate_ids = cluster_job.candidates(router, dec)
        dec.chosen = candidate_ids[0]
        dec.endpoint = "cluster_jobs"
        dec.scheduling = {"policy": "leased", "replicas": candidate_ids, "job": cluster_job.id}
        max_attempts = len(candidate_ids)

    while True:
        dep_id = dec.chosen
        dep = router.registry.get(dep_id)
        if dep is None:
            state.requests_failed += 1
            dec.outcome = "internal_error"
            router.record(dec)
            return _json(500, error_body("selected deployment vanished", code="internal_error"), base_headers)
        if router.cfg.learning.enabled:
            dec.feedback_binding = feedback_binding(caller, dec.request_id)
            dec.served_fingerprint = dep.fingerprint
        adapter = router.adapters[dep.backend_id]
        attempts += 1
        tried.append(dep_id)
        # Client-compatibility hint `cache_prompt`: decided per backend path BEFORE anything is sent. `true` is
        # advisory (recorded, not forwarded); `false` is refused unless this path can guarantee a cache bypass.
        if req.cache_prompt is not None:
            accepted, note = adapter.cache_prompt_policy(req.cache_prompt)
            dec.compat["cache_prompt"] = f"{dep_id}: {note}"
            if not accepted:
                state.requests_failed += 1
                router.burst_release(dec, "refused before dispatch (cache_prompt); nothing was sent")
                dec.outcome = "unsupported_capability"
                dec.outcome_detail = note
                router.record(dec)
                return _json(
                    400,
                    error_body(note, code="unsupported_capability", param="cache_prompt", modelsaar={"request_id": dec.request_id, "deployment": dep_id}),
                    base_headers,
                )
        # local_first_burst (WO 4.5): text sent to a cloud deployment is redacted when burst.pii_redaction says
        # so. Local deployments always receive the body unchanged. This runs before this attempt's admission
        # acquire on purpose: a refusal returns while the request holds no admission slot (an earlier attempt's
        # slot was released before the loop moved on), so only the burst cap reservation has to be given back.
        send_body = body
        if dep.locality == "cloud" and state.cfg.burst is not None:
            try:
                send_body, dec.burst["redaction"] = redact_chat_body(body, state.cfg.burst.pii_redaction, state.cfg.burst.require_redaction)
            except RedactionRefused as e:
                state.requests_failed += 1
                router.burst_release(dec, "redaction refused before dispatch; nothing was sent")
                dec.burst["redaction"] = {"mode": e.mode, "require_redaction": True, "refused": e.cause}
                dec.outcome, dec.outcome_detail = "redaction_unavailable", e.cause
                router.record(dec)
                return _redaction_refused_response(dec, dep_id, e)
        # local_first_burst (WO 4.6): a cloud dispatch is confined to a host on its burst provider's allow-list and
        # carries the credential read from its reference now, for this request only. Like redaction, this runs
        # before the admission acquire, so a refusal holds no slot and only the cap reservation is given back.
        cloud: Any = None
        chat_kw: dict[str, Any] = {}
        if dep.locality == "cloud" and state.cfg.burst is not None:
            try:
                cloud = prepare_cloud_dispatch(state.cfg, adapter.base_url, adapter.cfg.type, dep.backend_id)
            except DispatchRefused as e:
                state.requests_failed += 1
                router.burst_release(dec, f"{e.code}: refused before dispatch; nothing was sent")
                dec.burst["dispatch"] = {"refused": e.code}
                dec.outcome, dec.outcome_detail = e.code, e.cause
                router.record(dec)
                return _dispatch_refused_response(dec, dep_id, e)
            dec.burst["dispatch"] = {"provider": cloud.provider, "credential_reference": cloud.reference, "host": adapter.host}
            chat_kw = {"headers": cloud.headers()}
        secret = cloud.secret if cloud is not None else None
        # Attribution follows the deployment actually dispatched to (per attempt, not once).
        response_model = dec.requested_model if state.cfg.server.response_model_field == "requested" else dep_id
        try:
            if cluster_job:
                reservation = await cluster_job.acquire(router, dep, dec.request_id)
            else:
                t_wait = time.monotonic()
                try:
                    limit = deadline if wait_until is None else wait_until if deadline is None else min(deadline, wait_until)
                    reservation = await router.admission.acquire(dep, timeout=None, deadline=limit)
                finally:
                    waited += time.monotonic() - t_wait
        except AdmissionRejected as e:
            # ``e.deadline``: the bound given to acquire() ended the wait. Which of the two bounds that was
            # is decided by comparing them, not by re-reading the clock (a timer may fire a tick early).
            if deadline is not None and (expired(deadline) or (e.deadline and (wait_until is None or deadline <= wait_until))):
                return _late(dec, "deadline", f"the deadline passed while waiting for admission to {dep_id} ({e.message}); nothing was dispatched", base_headers)
            over_budget = wait_until is not None and (e.deadline or expired(wait_until))
            # Scheduling across hosts: a verified replica of the same model on another backend may take the
            # request (nothing has been dispatched). Never for a pinned or continuity-bound request.
            spill = next((r for r in dec.scheduling.get("replicas", []) if r not in tried), None) if dec.failover_allowed else None
            if spill:
                dec.reasons.append(f"replica scheduling: admission refused {dep_id} ({e.message}); spilling over to replica {spill}")
                dec.chosen = spill
                continue
            # Load-aware selection (routing.load.mode: prefer): another candidate of comparable quality may
            # take the request — only one that has a free slot right now, so the move itself never queues.
            # Never for a cluster job: it may only run on its verified replicas (handled just above).
            if dec.failover_allowed and not cluster_job:
                for other in dec.load.get("spill", []):
                    odep = router.registry.get(other)
                    if other in tried or odep is None or router.admission.feasibility(odep) or router.admission.expected_wait_ms(odep, 1.0)[0] > 0:
                        continue
                    why = f"wait budget of {wait_ms} ms used up on {dep_id}" if over_budget else f"admission refused {dep_id} ({e.message})"
                    dec.reasons.append(f"load-aware selection: {why}; moving to {other}, which has a free slot and comparable quality")
                    dec.load.setdefault("spilled", []).append({"from": dep_id, "to": other, "after_ms": round(waited * 1000)})
                    dec.chosen = other
                    break
                else:
                    other = None
                if other:
                    continue
            # local_first_burst (ADR-002, WO 4.3): a wait that reached the remaining budget makes this candidate
            # B; the remaining local candidates are tried first, and cloud only when every one of them is H or B.
            if not cluster_job:
                kind, nxt = router.burst_after_wait(
                    dec, dep_id, e, bool(over_budget), "max_wait_ms" if wait_until is not None else "queue_timeout_s", waited * 1000, tried
                )
                if kind in ("local", "cloud"):
                    dec.chosen = nxt  # type: ignore[assignment]
                    continue
                if kind == "refuse":
                    state.requests_failed += 1
                    return _no_eligible_response(dec)
            return _saturated(e, dep_id, dep, over_budget)
        if reservation.evicted:
            dec.evictions.extend(reservation.evicted)
            dec.reasons.append(f"memory: unloaded idle {', '.join(reservation.evicted)} to make room for {dep_id} (lifecycle.auto_evict)")
        headers = {**base_headers, "X-ModelSaar-Deployment": dep_id, "X-ModelSaar-Profile": dec.profile}
        circuit = router.admission.circuit(dep.backend_id)
        try:
            # Record what the adapter path changes (typed, allow-listed translations only).
            translate = getattr(adapter, "translate_chat_body", None)
            if translate:
                _, notes = translate(body)
                if notes:
                    dec.translation_notes = [f"{dep_id}: {n}" for n in notes]
            if req.stream:
                t_dispatch = time.monotonic()
                dec.timing = {"deployment": dep_id, "admission_wait_ms": round(waited * 1000)}
                # The HTTP exchange (request sent, response headers received, stream opened) runs in the credential's
                # log scope, so the HTTP client's own DEBUG records are scrubbed (WO 4.6).
                upstream: UpstreamStream = await scoped(
                    functools.partial(adapter.chat, dep, send_body, stream=True, timeout=state.cfg.server.request_timeout_s, **chat_kw), secret
                )
                if cloud is not None and 300 <= upstream.status < 400:
                    await upstream.close()
                    await reservation.release()
                    return _redirect_refused(dep_id, upstream.status, _header(upstream.headers, "location"), headers)
                if upstream.status >= 500 or upstream.status in (502, 503, 504):
                    # Nothing has been committed to the client yet: safe, bounded failover.
                    text = (await upstream.aread())[:300]
                    await upstream.close()
                    raise AdapterError(f"upstream {upstream.status}: {redact(text.decode('utf-8', 'replace'))}", status=502, retryable=True)
                if upstream.status != 200:
                    text = await upstream.aread()
                    await upstream.close()
                    await reservation.release()
                    dec.outcome = "upstream_error"
                    dec.outcome_detail = f"upstream {upstream.status}"
                    router.record(dec)
                    try:
                        payload = json.loads(text)
                    except Exception:
                        payload = error_body(scrub(text.decode("utf-8", "replace")[:500], secret), code="upstream_error")
                    return _json(upstream.status, scrub_obj(payload, secret) if secret else payload, headers)
                ctype = (upstream.headers.get("content-type") or "").lower()
                if "text/event-stream" not in ctype:
                    # A 200 that is not an SSE stream (proxy HTML page, JSON error with 200) is not a
                    # completion. Nothing has been sent to the client: typed error, no pin, no success.
                    text = (await upstream.aread())[:300]
                    await upstream.close()
                    raise AdapterError(
                        f"upstream returned 200 with content-type {ctype or 'missing'!r} instead of text/event-stream",
                        status=502,
                        retryable=False,
                        kind="bad_envelope",
                    )
                # Circuit success and session pinning are recorded once the stream completes (see _relay).
                return StreamingResponse(
                    _relay(state, router, dec, dep_id, upstream, reservation, response_model, caller, req.n or 1, t_dispatch, secret),
                    status_code=200,
                    media_type="text/event-stream",
                    headers={**headers, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                )
            else:
                if cluster_job:
                    try:
                        cluster_job.transition("queued", "submitted", deployment=dep_id, rid=dec.request_id)
                    except ProtocolError:
                        await reservation.release(submitted=False)
                        raise
                t_dispatch = time.monotonic()
                try:
                    call = scoped(
                        functools.partial(adapter.chat, dep, send_body, stream=False, timeout=state.cfg.server.request_timeout_s, **chat_kw), secret
                    )
                    if deadline is None:
                        resp: UpstreamResponse = await call
                    else:
                        left = time_left(deadline)
                        if left <= 0:
                            call.close()
                            await reservation.release(submitted=False)
                            return _late(dec, "deadline", f"the deadline passed while waiting for admission to {dep_id}; nothing was dispatched", headers)
                        resp = await asyncio.wait_for(call, left)
                except asyncio.TimeoutError:
                    # Only wait_for raises this (adapters report their own timeouts as AdapterError): the
                    # turn was dispatched and cut at the deadline. Uncertain hold; no failover; no later work.
                    await reservation.mark_uncertain()
                    return _late(dec, "deadline_in_flight", f"the deadline passed while {dep_id} was answering; the turn was cut and its slot is held as uncertain", headers)
                except asyncio.CancelledError:
                    # Cut in flight (the caller of a streamed hosted-tool loop went away): the backend may
                    # still be generating, so the slot is an uncertain hold, not a leak and not a free slot.
                    await reservation.mark_uncertain()
                    raise
                if cluster_job and resp.status >= 500:
                    await reservation.mark_uncertain()
                else:
                    await reservation.release()
                if cloud is not None and 300 <= resp.status < 400:
                    return _redirect_refused(dep_id, resp.status, _header(resp.headers, "location"), headers)
                # local_first_burst (WO 4.4): replace the cloud reservation by the reported usage's cost. Any
                # other answer leaves it standing (settled when the decision is recorded).
                if resp.status == 200 and isinstance(resp.body, dict):
                    router.burst_settle(dec, resp.body.get("usage"))
                served_ms = (time.monotonic() - t_dispatch) * 1000
                if resp.status == 200:
                    # A complete answer: one latency observation (dispatch -> answer; the slot was held as long).
                    router.latency.record(dep, total_ms=served_ms, hold_ms=served_ms)
                dec.timing = {"deployment": dep_id, "admission_wait_ms": round(waited * 1000), "service_ms": round(served_ms)}
                if resp.status >= 500:
                    raise AdapterError(f"upstream {resp.status}", status=502, retryable=True)
                if resp.status != 200:
                    dec.outcome = "upstream_error"
                    dec.outcome_detail = f"upstream {resp.status}"
                    router.record(dec)
                    return _json(resp.status, scrub_obj(resp.body, secret) if secret else resp.body, headers)
                why = _envelope_problem(resp.body, req.n or 1)
                if why:
                    raise AdapterError(f"upstream returned 200 but {why}", status=502, retryable=False, kind="bad_envelope")
                if circuit:
                    circuit.record_success()
                stages = dec.cascade.get("stages")
                if stages and dep_id in stages:
                    # Cascade: a structurally unusable answer from an earlier stage is discarded (nothing was
                    # sent to the client yet) and the next stage answers. The last stage's answer is returned
                    # as it is, with the trace saying whether it passed.
                    why = acceptance_problem(body, resp.body, tuple(dec.cascade.get("escalate_on") or ()))
                    nxt = next((s_ for s_ in stages[stages.index(dep_id) + 1 :] if s_ not in tried), None)
                    dec.cascade["trace"].append({"deployment": dep_id, "accepted": why is None, "reason": why or "", "ms": round(resp.elapsed_ms)})
                    if why and nxt:
                        dec.reasons.append(f"cascade: {dep_id} answered but {why}; escalating to {nxt}")
                        dec.chosen = nxt
                        continue
                    headers["X-ModelSaar-Cascade"] = f"stages={len(dec.cascade['trace'])}; accepted={'true' if why is None else 'false'}"
                out = dict(resp.body)
                out["model"] = response_model
                router.pin_session(dec, caller, dep_id)
                _remember_tool_calls(router, caller, dep_id, out)
                dec.response = _response_meta(out)
                dec.outcome = "ok"
                dec.outcome_detail = f"{resp.elapsed_ms:.0f}ms"
                router.record(dec)
                return _json(200, out, headers)
        except asyncio.CancelledError:
            if cluster_job is None or cluster_job.submitted:
                await reservation.mark_uncertain()
            else:
                await reservation.release(submitted=False)
            raise
        except ProtocolError:
            await reservation.release()
            raise
        except Exception as e:  # noqa: BLE001 - every failure path must release the slot
            connection_failed = isinstance(e, AdapterError) and e.kind == "connect"
            ambiguous_job = cluster_job and cluster_job.submitted and not connection_failed
            if ambiguous_job or (isinstance(e, AdapterError) and e.kind == "timeout"):
                # The backend did not answer in time but may still be generating: hold the slot.
                await reservation.mark_uncertain()
            elif connection_failed:
                # Proven pre-dispatch failure: nothing reached the runtime, so no weights were loaded.
                await reservation.release(submitted=False)
                router.burst_release(dec, "the connection failed before anything was sent")
            else:
                await reservation.release()
            if cluster_job and cluster_job.submitted:
                if connection_failed:
                    cluster_job.transition("submitted", "queued", deployment=dep_id, rid=dec.request_id)
                else:
                    state.requests_failed += 1
                    dec.outcome = "worker_outcome_unknown"
                    dec.outcome_detail = "worker failed after submission; job will not be retried"
                    router.record(dec)
                    return _json(503, error_body(dec.outcome_detail, code=dec.outcome), headers)
            if not isinstance(e, AdapterError):
                state.requests_failed += 1
                dec.outcome = "internal_error"
                dec.outcome_detail = scrub(f"{e.__class__.__name__}: {e}", secret)[:200]
                router.record(dec)
                if secret:
                    # A cloud dispatch: the exception text is scrubbed and no traceback is logged.
                    log.error("unexpected error dispatching to %s: %s", dep_id, dec.outcome_detail)
                else:
                    log.exception("unexpected error dispatching to %s", dep_id)
                return _json(500, error_body("internal gateway error", code="internal_error", modelsaar={"request_id": dec.request_id}), headers)
            if circuit:
                circuit.record_failure()
            dec.failover.append({"deployment": dep_id, "error": scrub(e.message, secret)[:200], "retryable": e.retryable})
            if e.kind == "unsupported_semantics":
                dec.outcome = "unsupported_semantics"
                router.record(dec)
                return _json(400, error_body(scrub(e.message, secret) if secret else e.message, code="unsupported_semantics", modelsaar={"request_id": dec.request_id}), headers)
            next_id = next((c for c in candidate_ids if c not in tried), None)
            if e.retryable and attempts < max_attempts and next_id and dec.failover_allowed:
                dec.reasons.append(f"failover: {dep_id} failed before response commitment ({e.kind}); trying {next_id}")
                dec.chosen = next_id
                continue
            if e.retryable and next_id and not dec.failover_allowed:
                dec.reasons.append(f"failover refused: {dec.failover_note}")
            state.requests_failed += 1
            dec.outcome = "upstream_bad_response" if e.kind == "bad_envelope" else "upstream_error"
            dec.outcome_detail = scrub(e.message, secret)[:200]
            router.record(dec)
            return _json(
                e.status,
                error_body(
                    f"backend failed before a response was committed: {scrub(e.message, secret)}",
                    code="upstream_bad_response" if e.kind == "bad_envelope" else "upstream_error",
                    modelsaar={
                        "request_id": dec.request_id,
                        "deployment": dep_id,
                        "failover": dec.failover,
                        "failover_allowed": dec.failover_allowed,
                        "failover_note": dec.failover_note,
                    },
                ),
                headers,
            )


class _UpstreamStreamError(Exception):
    """The upstream stream ended abnormally after the response was committed."""


def _envelope_problem(body: Any, expected_choices: int = 1) -> str | None:
    """Return why ``body`` is not a chat completion envelope, or None if it is one."""
    if not isinstance(body, dict):
        return "body is not a JSON object"
    if "error" in body and "choices" not in body:
        return "body is an error object"
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        return "choices is missing or empty"
    if len(choices) != expected_choices:
        return f"expected {expected_choices} choices, received {len(choices)}"
    seen: set[int] = set()
    for position, choice in enumerate(choices):
        if not isinstance(choice, dict) or not isinstance(choice.get("message"), dict):
            return f"choices[{position}].message is missing"
        if expected_choices > 1:
            index = choice.get("index")
            if type(index) is not int or not 0 <= index < expected_choices or index in seen:
                return f"invalid or duplicate choice index at choices[{position}]"
            if not choice.get("finish_reason"):
                return f"choices[{position}] is unfinished"
            seen.add(index)
    return None


def _remember_tool_calls(router: Router, caller: str, dep_id: str, resp: dict[str, Any]) -> None:
    for choice in resp.get("choices") or []:
        calls = choice["message"].get("tool_calls") or []
        ids = [str(call["id"]) for call in calls if isinstance(call, dict) and call.get("id")]
        _pin_tool_ids(router, caller, dep_id, ids)


def _response_meta(resp: dict[str, Any]) -> dict[str, Any]:
    """Structural facts about a complete answer, for the decision record: how it ended and whether it
    contains structured tool calls (how many, and the names of the functions called — names come from the
    client's tool definitions). Never any content: no text, no arguments."""
    calls: list[str] = []
    finish = None
    for choice in resp.get("choices") or []:
        if not isinstance(choice, dict):
            continue
        finish = finish or choice.get("finish_reason")
        for call in (choice.get("message") or {}).get("tool_calls") or []:
            if isinstance(call, dict):
                calls.append(str((call.get("function") or {}).get("name") or "")[:64])
    names = sorted({n for n in calls if n})[:16]
    return {"form": "complete", "finish_reason": finish if isinstance(finish, str) else None, "tool_calls": len(calls), "tool_names": names}


def _pin_tool_ids(router: Router, caller: str, dep_id: str, ids: list[str]) -> None:
    if ids:
        router.affinity.remember_tool_calls(caller, ids, dep_id)
        for call_id in ids:
            router.affinity.remember_tool_calls(caller, [call_id], dep_id)


async def _relay(
    state: GatewayState,
    router: Router,
    dec: Decision,
    dep_id: str,
    upstream: UpstreamStream,
    reservation,
    response_model: str,
    caller: str,
    expected_choices: int,
    dispatched_at: float | None = None,
    secret: str | None = None,
) -> AsyncIterator[bytes]:
    """Relay upstream SSE to the client. After the first byte the response is committed.

    Occupancy: the reservation is released only on confirmed completion or a confirmed upstream
    failure (the backend ended the stream). A read timeout or client disconnect leaves the backend
    possibly still generating, so the slot and the pool memory are held as *uncertain* until the
    configured hold expires (admission.uncertain_hold_s) — the same rule as non-streaming timeouts."""
    parser = SSEParser()
    obs = StreamObserver(expected_choices=expected_choices)
    completed = False
    uncertain = False
    try:
        async for chunk in upstream.aiter_bytes():
            if obs.first_byte_at is None:
                obs.first_byte_at = time.monotonic()
                if dispatched_at is not None:
                    # Time to first byte: really observed even if the caller later goes away.
                    ttft = (obs.first_byte_at - dispatched_at) * 1000
                    dec.timing["ttft_ms"] = round(ttft)
                    router.latency.record(router.registry.get(dep_id), ttft_ms=ttft)
            for ev in parser.feed(chunk):
                obs.observe(ev)
                if ev.kind == "malformed":
                    # Not forwarded: it is not a completion structure. The stream is invalidated below.
                    continue
                if ev.kind == "done":
                    # The upstream terminal marker is held back: the downstream [DONE] is emitted
                    # exactly once, after validation, so any error frame precedes it.
                    continue
                yield rewrite_model_field(ev, response_model)
        for ev in parser.flush():
            obs.observe(ev)
            if ev.kind not in ("malformed", "done"):
                yield rewrite_model_field(ev, response_model)
        problem = obs.completion_problem()
        if problem:
            raise _UpstreamStreamError(problem)
        completed = True
        # Exactly one terminal marker, after every validated event.
        yield b"data: [DONE]\n\n"
    except (asyncio.CancelledError, GeneratorExit):
        # Client went away. The backend may still be generating: hold the slot as uncertain.
        dec.outcome = "client_disconnected"
        dec.outcome_detail = f"after {obs.events} events"
        await reservation.mark_uncertain()
        await upstream.close()
        router.record(dec)
        raise
    except Exception as e:  # upstream failure mid-stream: terminate, never switch.
        if isinstance(e, AdapterError) and e.kind == "timeout":
            # The gateway stopped waiting; the backend did not end the stream and may still compute.
            uncertain = True
            dec.outcome = "stream_timeout_after_commit"
        elif isinstance(e, _UpstreamStreamError):
            dec.outcome = "stream_invalid_after_commit" if obs.malformed or not obs.valid_chunks else "stream_truncated_after_commit"
        else:
            dec.outcome = "stream_failed_after_commit"
        dec.outcome_detail = scrub(str(e), secret)[:200]
        c = router.admission.circuit(router.registry.get(dep_id).backend_id) if router.registry.get(dep_id) else None
        if c:
            c.record_failure()
        yield sse_error_frame(
            "upstream stream failed after the response was committed; the gateway does not switch models "
            f"mid-response ({scrub(str(e), secret)[:160]})",
            code="upstream_stream_error",
            modelsaar={"request_id": dec.request_id, "deployment": dep_id, "events_delivered": obs.events, "outcome": dec.outcome},
        )
        yield b"data: [DONE]\n\n"
    finally:
        if completed:
            dec.outcome = "ok"
            dec.outcome_detail = (
                f"events={obs.events} chunks={obs.valid_chunks} finish={obs.finish_reason} tool_deltas={obs.tool_call_deltas} "
                f"usage={'yes' if obs.usage else 'no'}"
            )
            await reservation.release()
            await upstream.close()
            router.burst_settle(dec, obs.usage)  # usage missing: the cloud reservation stands (WO 4.4)
            # Only a validated, complete stream counts as a success for the circuit and for pinning.
            d = router.registry.get(dep_id)
            if dispatched_at is not None:
                held = (time.monotonic() - dispatched_at) * 1000
                dec.timing["service_ms"] = round(held)
                router.latency.record(d, hold_ms=held)  # a complete stream: how long one answer occupies a slot
            c = router.admission.circuit(d.backend_id) if d else None
            if c:
                c.record_success()
            router.pin_session(dec, caller, dep_id)
            for ids in obs.tool_ids_by_choice.values():
                _pin_tool_ids(router, caller, dep_id, ids)
            # Streams: the ids the gateway saw are counted; names are not parsed out of the event stream.
            dec.response = {"form": "stream", "tool_calls": sum(len(ids) for ids in obs.tool_ids_by_choice.values())}
            router.record(dec)
        elif uncertain:
            await reservation.mark_uncertain()
            await upstream.close()
            router.record(dec)
        elif dec.outcome in ("stream_failed_after_commit", "stream_truncated_after_commit", "stream_invalid_after_commit"):
            await reservation.release()
            await upstream.close()
            router.record(dec)


# --------------------------------------------------------------------------- #
# Embeddings
# --------------------------------------------------------------------------- #
async def embeddings(request: Request) -> Response:
    state: GatewayState = request.app.state.gw
    router = state.router
    state.requests_total += 1
    try:
        caller = _require_caller(state, request)
        body = await _read_json(request, state.cfg.server.max_request_bytes)
        parse_embeddings_request(body)
        media = embedding_media_items(body)
    except ProtocolError as e:
        state.requests_failed += 1
        return _json(e.status, e.body())
    return await _embed_core(state, router, caller, body, media)


async def _embed_core(
    state: GatewayState, router: Router, caller: str, body: dict[str, Any], media: list[dict[str, Any]] | None, deadline: float | None = None
) -> Response:
    """Route and dispatch one validated embeddings body: contract, identity, admission and output checks.
    Shared by ``POST /v1/embeddings`` and by the hosted ``file_search`` tool, which therefore embeds
    through exactly the same alias rules as a caller would.

    ``deadline`` (``time.monotonic()``, hosted file_search only): the admission wait ends at it and a
    dispatch in flight is cut at it (``504 deadline_in_flight``, uncertain slot hold)."""
    try:
        dec = await router.route_embeddings(body, caller)
    except NoEligibleDeployment as e:
        state.requests_failed += 1
        return _no_eligible_response(e.decision)
    dep = router.registry.get(dec.chosen)  # type: ignore[arg-type]
    adapter = router.adapters[dep.backend_id]
    headers = {"X-ModelSaar-Request-Id": dec.request_id, "X-ModelSaar-Deployment": dep.id}
    contract = next((c for c in state.cfg.embeddings if c.alias == dec.alias), None) if dec.alias else None
    problem = router.embedding_request_problem(body, contract, dep)
    if problem:
        state.requests_failed += 1
        dec.outcome = "unsupported_contract_option"
        dec.outcome_detail = problem
        router.record(dec)
        return _json(400, error_body(problem, code="unsupported_contract_option", modelsaar={"request_id": dec.request_id}), headers)
    if media is not None:
        # Multimodal items: the contract must list each modality and the deployment must be able to take it.
        used = sorted({it["modality"] for it in media})
        allowed = set(contract.modalities) if contract else {"text", "image", "audio", "video"}
        missing = [m for m in used if m not in allowed]
        cap_for = {"image": "vision", "audio": "audio_in", "video": "video_in"}
        lacking = [f"{m} ({cap_for[m]} is {dep.cap(cap_for[m])})" for m in used if m in cap_for and dep.cap(cap_for[m]) != "supported"]
        problem = (
            f"embeddings alias {contract.alias!r} is a {'/'.join(contract.modalities)} contract; it does not accept {', '.join(missing)} items "
            "(add the modality to embeddings[].modalities only if the index was built with this model's multimodal space)"
            if missing
            else f"{dep.id} cannot embed {', '.join(lacking)}; a text-only embedding model is never given media"
            if lacking
            else None
        )
        if problem:
            state.requests_failed += 1
            dec.outcome = "unsupported_contract_option"
            dec.outcome_detail = problem
            router.record(dec)
            return _json(400 if missing else 422, error_body(problem, code="unsupported_contract_option" if missing else "no_eligible_deployment", modelsaar={"request_id": dec.request_id, "deployment": dep.id}), headers)
    try:
        reservation = await router.admission.acquire(dep, deadline=deadline)
    except AdmissionRejected as e:
        late = deadline is not None and (e.deadline or expired(deadline))
        dec.outcome = "deadline" if late else "admission_rejected"
        router.record(dec)
        return _json(504 if late else e.status, error_body(e.message, code="deadline" if late else "admission_rejected"), headers)
    try:
        # Same deadline rule as chat: the server request timeout or the backend timeout, whichever is tighter.
        if media is None:
            call = adapter.embeddings(dep, body, timeout=state.cfg.server.request_timeout_s)
        else:
            call = _embed_items(adapter, dep, media, state.cfg.server.request_timeout_s)
        if deadline is None:
            resp = await call
        else:
            left = time_left(deadline)
            if left <= 0:
                call.close()
                await reservation.release(submitted=False)
                dec.outcome = "deadline"
                router.record(dec)
                return _json(504, error_body("the deadline passed before the embedding was dispatched", code="deadline"), headers)
            resp = await asyncio.wait_for(call, left)
    except asyncio.TimeoutError:
        await reservation.mark_uncertain()  # dispatched and cut at the deadline: the backend may still be computing
        dec.outcome, dec.outcome_detail = "deadline", "cut at the caller's deadline while embedding"
        router.record(dec)
        return _json(504, error_body("the deadline passed while the embedding model was answering", code="deadline_in_flight"), headers)
    except asyncio.CancelledError:
        await reservation.mark_uncertain()  # cut in flight (a caller's deadline): the backend may still be computing
        raise
    except AdapterError as e:
        if e.kind == "timeout":
            # The backend may still be computing: hold the slot/memory as uncertain, do not release.
            await reservation.mark_uncertain()
        else:
            await reservation.release(submitted=e.kind not in ("connect", "unsupported"))
        state.requests_failed += 1
        dec.outcome = "upstream_timeout" if e.kind == "timeout" else "unsupported_backend" if e.kind == "unsupported" else "upstream_error"
        dec.outcome_detail = redact(e.message)[:200]
        router.record(dec)
        return _json(e.status, error_body(redact(e.message), code=dec.outcome, modelsaar={"request_id": dec.request_id, "deployment": dep.id}), headers)
    except Exception as e:  # noqa: BLE001 - every failure path must account for the slot
        await reservation.release()
        state.requests_failed += 1
        dec.outcome = "internal_error"
        dec.outcome_detail = redact(f"{e.__class__.__name__}: {e}")[:200]
        router.record(dec)
        log.exception("unexpected error in embeddings dispatch to %s", dep.id)
        return _json(500, error_body("internal gateway error", code="internal_error", modelsaar={"request_id": dec.request_id}), headers)
    await reservation.release()
    if resp.status != 200:
        dec.outcome = "upstream_error"
        router.record(dec)
        return _json(resp.status, resp.body, headers)
    expected_dims = (contract.dimensions if contract else None) or dep.embedding_dimensions
    violation = _embedding_problem(resp.body, _embedding_input_count(body.get("input")), expected_dims, contract.normalized if contract else None)
    if violation:
        state.requests_failed += 1
        dec.outcome = "embedding_contract_violation"
        dec.outcome_detail = violation
        router.record(dec)
        return _json(
            502,
            error_body(
                f"backend output violates the embedding contract: {violation}",
                code="embedding_contract_violation",
                modelsaar={"request_id": dec.request_id, "deployment": dep.id},
            ),
            headers,
        )
    out = dict(resp.body)
    out["model"] = dec.requested_model if state.cfg.server.response_model_field == "requested" else dep.id
    if contract:
        router.record_embedding_identity(contract.alias, dep)
    dec.outcome = "ok"
    router.record(dec)
    return _json(200, out, headers)


# --------------------------------------------------------------------------- #
# Decisions (decision models: Ollama System One)
# --------------------------------------------------------------------------- #
async def decisions(request: Request) -> Response:
    """``POST /v1/decisions``: typed questions about a state, answered by a decision model with
    per-option probabilities (no generated text). Contract: ``protocol/decisions.py``."""
    state: GatewayState = request.app.state.gw
    router = state.router
    state.requests_total += 1
    try:
        caller = _require_caller(state, request)
        body = await _read_json(request, state.cfg.server.max_request_bytes)
        req = parse_decisions_request(body)
    except ProtocolError as e:
        state.requests_failed += 1
        return _json(e.status, e.body())
    try:
        dec = await router.route_decisions(body, caller, needs_vision=bool(req.images))
    except NoEligibleDeployment as e:
        state.requests_failed += 1
        return _no_eligible_response(e.decision)
    dep = router.registry.get(dec.chosen)  # type: ignore[arg-type]
    adapter = router.adapters[dep.backend_id]
    headers = {"X-ModelSaar-Request-Id": dec.request_id, "X-ModelSaar-Deployment": dep.id}
    try:
        reservation = await router.admission.acquire(dep)
    except AdmissionRejected as e:
        dec.outcome = "admission_rejected"
        router.record(dec)
        return _json(e.status, error_body(e.message, code="admission_rejected"), headers)
    try:
        # Same deadline rule as chat and embeddings: the server request timeout or the backend timeout, whichever is tighter.
        resp = await adapter.decide(dep, req.state, req.upstream_questions(), timeout=state.cfg.server.request_timeout_s, images=req.images)
    except AdapterError as e:
        if e.kind == "timeout":
            await reservation.mark_uncertain()  # the backend may still be scoring: hold the slot as uncertain
        else:
            await reservation.release(submitted=e.kind not in ("connect", "unsupported"))
        state.requests_failed += 1
        code = "upstream_timeout" if e.kind == "timeout" else "unsupported_backend" if e.kind == "unsupported" else "upstream_error"
        dec.outcome = code
        dec.outcome_detail = redact(e.message)[:200]
        router.record(dec)
        return _json(e.status, error_body(redact(e.message), code=code, modelsaar={"request_id": dec.request_id, "deployment": dep.id}), headers)
    except Exception as e:  # noqa: BLE001 - every failure path must account for the slot
        await reservation.release()
        state.requests_failed += 1
        dec.outcome = "internal_error"
        dec.outcome_detail = redact(f"{e.__class__.__name__}: {e}")[:200]
        router.record(dec)
        log.exception("unexpected error in decisions dispatch to %s", dep.id)
        return _json(500, error_body("internal gateway error", code="internal_error", modelsaar={"request_id": dec.request_id}), headers)
    await reservation.release()
    if resp.status != 200:
        state.requests_failed += 1
        err = resp.body.get("error") if isinstance(resp.body, dict) else None
        message = err if isinstance(err, str) else (err.get("message", "") if isinstance(err, dict) else "") or f"upstream HTTP {resp.status}"
        dec.outcome = "upstream_error"
        dec.outcome_detail = redact(str(message))[:200]
        router.record(dec)
        return _json(
            resp.status if 400 <= resp.status < 600 else 502,
            error_body(f"decision model backend: {redact(str(message))}", code="upstream_error", modelsaar={"request_id": dec.request_id, "deployment": dep.id}),
            headers,
        )
    violation = decision_answers_problem(req, resp.body)
    if violation:
        state.requests_failed += 1
        dec.outcome = "decision_contract_violation"
        dec.outcome_detail = violation
        router.record(dec)
        return _json(
            502,
            error_body(
                f"backend answer violates the decision contract: {violation}",
                code="decision_contract_violation",
                modelsaar={"request_id": dec.request_id, "deployment": dep.id},
            ),
            headers,
        )
    out = {
        "model": dec.requested_model if state.cfg.server.response_model_field == "requested" else dep.id,
        "answers": resp.body["answers"],
        "usage": resp.body.get("usage") or {},
    }
    dec.outcome = "ok"
    dec.outcome_detail = f"{int(resp.elapsed_ms)}ms"
    router.record(dec)
    return _json(200, out, headers)


# --------------------------------------------------------------------------- #
# Pipelines with separate results: guardrail verdicts, OCR recognition
# --------------------------------------------------------------------------- #
async def _role_call(
    state: GatewayState, router: Router, dec: Decision, chat_body: dict[str, Any], deadline: float | None = None
) -> tuple[dict[str, Any] | None, Response | None]:
    """One non-streaming inference on the role deployment chosen in ``dec`` under normal admission.
    Returns (chat completion, None) or (None, error response). The decision is NOT recorded here.

    ``deadline`` (``time.monotonic()`` value, optional) is a wall-clock bound on this call: nothing is
    dispatched once it has passed (error code ``deadline``: no slot was used, nothing reached a backend),
    the admission queue wait ends at it, and a call still in flight when it passes is cut (error code
    ``deadline_in_flight``). A cut call may still be generating upstream, so its slot becomes an uncertain
    hold for ``admission.uncertain_hold_s`` exactly as after an upstream timeout; the circuit breaker is not
    charged, because the backend did not fail — the caller's budget ran out."""
    dep = router.registry.get(dec.chosen)  # type: ignore[arg-type]
    adapter = router.adapters[dep.backend_id]
    headers = {"X-ModelSaar-Request-Id": dec.request_id, "X-ModelSaar-Deployment": dep.id}
    diag = {"request_id": dec.request_id, "deployment": dep.id}

    def late(code: str, why: str) -> tuple[None, Response]:
        dec.outcome, dec.outcome_detail = "deadline", why
        return None, _json(504, error_body(why, code=code, modelsaar=diag), headers)

    if expired(deadline):
        return late("deadline", "the deadline passed before this call was dispatched")
    try:
        reservation = await router.admission.acquire(dep, deadline=deadline)
    except AdmissionRejected as e:
        if deadline is not None and (e.deadline or expired(deadline)):
            return late("deadline", f"the deadline passed while waiting for admission ({e.message}); nothing was dispatched")
        dec.outcome, dec.outcome_detail = "admission_rejected", e.message
        return None, _json(e.status, error_body(e.message, code="admission_rejected", modelsaar=diag), {**headers, "Retry-After": "2"})
    circuit = router.admission.circuit(dep.backend_id)
    try:
        call = adapter.chat(dep, chat_body, stream=False, timeout=state.cfg.server.request_timeout_s)
        if deadline is None:
            resp = await call
        else:
            left = time_left(deadline)
            if left <= 0:
                call.close()
                await reservation.release(submitted=False)
                return late("deadline", "the deadline passed while waiting for admission; nothing was dispatched")
            resp = await asyncio.wait_for(call, left)
    except asyncio.TimeoutError:
        await reservation.mark_uncertain()  # dispatched and cut: the runtime may still be generating
        return late("deadline_in_flight", f"the deadline passed while {dep.id} was answering; the call was cut and its slot is held as uncertain")
    except asyncio.CancelledError:
        await reservation.mark_uncertain()
        raise
    except AdapterError as e:
        if e.kind == "timeout":
            await reservation.mark_uncertain()
        else:
            await reservation.release(submitted=e.kind != "connect")
        if circuit:
            circuit.record_failure()
        dec.outcome, dec.outcome_detail = "upstream_error", redact(e.message)[:200]
        return None, _json(e.status, error_body(redact(e.message), code="upstream_timeout" if e.kind == "timeout" else "upstream_error", modelsaar=diag), headers)
    except Exception as e:  # noqa: BLE001 - every failure path must account for the slot
        await reservation.release()
        dec.outcome, dec.outcome_detail = "internal_error", redact(f"{e.__class__.__name__}: {e}")[:200]
        log.exception("unexpected error in pipeline dispatch to %s", dep.id)
        return None, _json(500, error_body("internal gateway error", code="internal_error", modelsaar=diag), headers)
    await reservation.release()
    if resp.status != 200 or _envelope_problem(resp.body):
        if circuit and resp.status >= 500:
            circuit.record_failure()
        why = f"upstream HTTP {resp.status}" if resp.status != 200 else f"upstream returned 200 but {_envelope_problem(resp.body)}"
        dec.outcome, dec.outcome_detail = "upstream_error", why
        return None, _json(resp.status if 400 <= resp.status < 600 else 502, error_body(why, code="upstream_error", modelsaar=diag), headers)
    if circuit:
        circuit.record_success()
    return resp.body, None


def _sum_usage(total: dict[str, int], chat: dict[str, Any]) -> None:
    u = chat.get("usage") if isinstance(chat.get("usage"), dict) else {}
    total["input_tokens"] += int(u.get("prompt_tokens") or 0)
    total["output_tokens"] += int(u.get("completion_tokens") or 0)


async def guardrails_endpoint(request: Request) -> Response:
    """``POST /v1/guardrails``: yes/no verdicts from a guardrail-role judge model, one inference per
    criterion, returned as their own object. The gateway reports; it does not block anything."""
    state: GatewayState = request.app.state.gw
    router = state.router
    state.requests_total += 1
    gcfg = state.cfg.pipelines.guardrail
    try:
        caller = _require_caller(state, request)
        body = await _read_json(request, state.cfg.server.max_request_bytes)
        req = parse_guardrail_request(body, gcfg)
    except ProtocolError as e:
        state.requests_failed += 1
        return _json(e.status, e.body())
    bodies = [(name, guardrail_chat_body(req, text, gcfg)) for name, text in req["criteria"]]
    try:
        dec = router.route_role("guardrail", "guardrails", req["model"], max(bodies, key=lambda b: len(b[1]["messages"][-1]["content"]))[1], False, f"guardrails:{len(bodies)} criteria, target={req['target']}", caller_id=caller)
    except NoEligibleDeployment as e:
        state.requests_failed += 1
        return _no_eligible_response(e.decision)
    headers = {"X-ModelSaar-Request-Id": dec.request_id, "X-ModelSaar-Deployment": dec.chosen or ""}
    results: list[dict[str, Any]] = []
    usage = {"input_tokens": 0, "output_tokens": 0}
    ens = req["ensemble"]
    members = [dec.chosen]
    if ens:
        # Bounded ensemble over a closed (yes/no) verdict: several judge deployments, one policy.
        members = [c["deployment"] for c in dec.candidates][: ens["members"]]
        if dec.explicit or len(members) < ens["members"] or not 2 <= ens["members"] <= state.cfg.pipelines.ensemble.max_members or ens["policy"] == "plurality":
            state.requests_failed += 1
            why = (
                "an ensemble needs model 'auto'" if dec.explicit
                else f"members must be 2..{state.cfg.pipelines.ensemble.max_members} and policy one of any, all, majority, unanimous" if len(members) >= ens["members"] or ens["policy"] == "plurality"
                else f"only {len(members)} eligible guardrail deployment(s) for an ensemble of {ens['members']}; a judge is never asked twice to fake a quorum"
            )
            dec.outcome, dec.outcome_detail = "insufficient_members", why
            router.record(dec)
            return _json(422, error_body(why, code="insufficient_members", modelsaar={"request_id": dec.request_id, "eligible": members}), headers)
        headers["X-ModelSaar-Deployment"] = ",".join(members)
    for name, criterion in req["criteria"]:
        votes: dict[str, str] = {}
        for member in members:
            dec.chosen = member
            dep = router.registry.get(member)
            chat_body = guardrail_chat_body(req, criterion, gcfg, system_criterion=bool(dep.raw_metadata.get("guardian_system_criterion")))
            chat, err = await _role_call(state, router, dec, chat_body)
            if err is not None:
                state.requests_failed += 1
                router.record(dec)
                return err
            verdict, problem = parse_guardrail_answer(chat)
            if verdict is None:
                state.requests_failed += 1
                dec.outcome, dec.outcome_detail = "guardrail_contract_violation", f"{name}: {problem}"
                router.record(dec)
                return _json(
                    502,
                    error_body(f"judge answer for criterion {name!r} is not a verdict: {problem}", code="guardrail_contract_violation", modelsaar={"request_id": dec.request_id, "deployment": dec.chosen}),
                    headers,
                )
            _sum_usage(usage, chat)
            votes[member] = verdict
        if ens:
            winner, _ = ensemble_decide(list(votes.values()), ens["policy"], positive="yes")
            results.append({"criterion": name, "flagged": winner == "yes", "score": winner if winner in ("yes", "no") else "undecided", "votes": votes, "policy": ens["policy"]})
        else:
            results.append({"criterion": name, "flagged": verdict == "yes", "score": verdict})
    dec.chosen = members[0]
    dec.outcome = "ok"
    dec.outcome_detail = f"{len(results)} verdict(s), {sum(1 for r in results if r['flagged'])} flagged"
    router.record(dec)
    return _json(
        200,
        {
            "object": "guardrail.result",
            "model": dec.requested_model if state.cfg.server.response_model_field == "requested" else dec.chosen,
            "target": req["target"],
            "flagged": any(r["flagged"] for r in results),
            "results": results,
            "usage": usage,
        },
        headers,
    )


async def vote_endpoint(request: Request) -> Response:
    """``POST /v1/vote``: a bounded ensemble over a CLOSED set of choices. Up to ``voters`` distinct eligible
    deployments of a chat alias each cast one schema-constrained ballot; the tally and every ballot are
    returned. No free-text answer is aggregated, and a tie or unmet threshold is reported as undecided."""
    state: GatewayState = request.app.state.gw
    router = state.router
    state.requests_total += 1
    ecfg = state.cfg.pipelines.ensemble
    try:
        caller = _require_caller(state, request)
        body = await _read_json(request, state.cfg.server.max_request_bytes)
        req = parse_vote_request(body, ecfg)
        chat_body = vote_chat_body(req, ecfg)
        parse_chat_request(chat_body)
    except ProtocolError as e:
        state.requests_failed += 1
        return _json(e.status, e.body())
    try:
        dec = await router.route_chat(chat_body, {}, caller)
    except NoEligibleDeployment as e:
        state.requests_failed += 1
        e.decision.endpoint = "vote"
        return _no_eligible_response(e.decision)
    dec.endpoint = "vote"
    voters = [c["deployment"] for c in dec.candidates][: req["voters"]]
    headers = {"X-ModelSaar-Request-Id": dec.request_id, "X-ModelSaar-Deployment": ",".join(voters)}
    if dec.explicit or len(voters) < 2:
        state.requests_failed += 1
        why = "voting needs a chat alias with at least two eligible deployments that have a verified json_schema capability" + (" (an explicit deployment is one voter)" if dec.explicit else f" ({len(voters)} eligible)")
        dec.outcome, dec.outcome_detail = "insufficient_members", why
        router.record(dec)
        return _json(422, error_body(why, code="insufficient_members", modelsaar={"request_id": dec.request_id, "blockers": dec.exclusions}), headers)
    ballots: list[dict[str, Any]] = []
    usage = {"input_tokens": 0, "output_tokens": 0}
    for v in voters:
        dec.chosen = v
        chat, err = await _role_call(state, router, dec, {**chat_body, "model": v})
        if err is not None:
            state.requests_failed += 1
            router.record(dec)
            return err
        _sum_usage(usage, chat)
        choice = parse_ballot(chat, req["choices"])
        ballots.append({"deployment": v, "choice": choice, "valid": choice is not None})
    winner, tally = ensemble_decide([b["choice"] for b in ballots], req["policy"])
    dec.chosen = voters[0]
    dec.outcome = "ok"
    dec.outcome_detail = f"{len(ballots)} ballots, policy {req['policy']}, {'winner decided' if winner else 'undecided'}"
    dec.reasons.append(f"ensemble vote: {len(voters)} of {len(dec.candidates)} eligible deployments asked (bounded by voters={req['voters']})")
    router.record(dec)
    return _json(
        200,
        {"object": "vote.result", "model": dec.requested_model, "policy": req["policy"], "choices": req["choices"], "decided": winner is not None, "winner": winner, "tally": tally, "ballots": ballots, "usage": usage},
        headers,
    )


def _error_code(resp: Response | None) -> str:
    try:
        return str(json.loads(bytes(resp.body))["error"]["code"])  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001 - a diagnostic label only
        return "error"


class _EnsembleDeadline(Exception):
    pass


async def ensemble_endpoint(request: Request) -> Response:
    """``POST /v1/ensemble`` (opt-in): candidates from distinct deployments of a chat alias, then an explicit
    ``select`` (judges vote over the candidate labels; the winner is returned verbatim) or ``synthesize`` (one
    deployment writes a final answer). Everything that ran is in the response; nothing is hidden or averaged.

    Every stage is routed on the caller's alias with the caller's profile hint, so the alias's restrictions
    (and the gateway's locality policy) bind candidates, judges and the synthesiser alike — an explicit
    synthesiser included. ``deadline_s`` is a wall-clock bound on the whole request: routing, admission
    waits and every upstream call run against what is left of it."""
    state: GatewayState = request.app.state.gw
    router = state.router
    cfg = state.cfg.pipelines.free_text_ensemble
    if not cfg.enabled:
        return _json(501, error_body("free-text ensembles are disabled on this gateway (pipelines.free_text_ensemble.enabled; docs/pipelines.md)", code="ensemble_disabled"))
    state.requests_total += 1
    t_end = time.monotonic() + cfg.deadline_s
    hdrs = dict(request.headers)
    try:
        caller = _require_caller(state, request)
        body = await _read_json(request, state.cfg.server.max_request_bytes)
        # A session hint (header or body) asks for one pinned deployment; an ensemble cannot honour it.
        pinned = [src for src, _ in router.affinity.session_hints(hdrs, body if isinstance(body, dict) else {})]
        if pinned:
            raise ProtocolError(
                f"session affinity cannot be honoured by an ensemble (it calls several deployments by design); remove {', '.join(pinned)}",
                status=400, code="unsupported_routing_hint", param=pinned[0].split(":", 1)[1],
            )
        req = ensemble_text.parse_request(body, cfg)
        parse_chat_request(ensemble_text.candidate_body(req, req["model"]))
    except ProtocolError as e:
        state.requests_failed += 1
        return _json(e.status, e.body())

    async def route(chat_body: dict[str, Any]) -> Decision:
        """Rank ``chat_body`` on the caller's alias within what is left of the deadline."""
        left = time_left(t_end)
        if left <= 0:
            raise _EnsembleDeadline
        try:
            return await asyncio.wait_for(router.route_chat(ensemble_text.routed(req, chat_body), hdrs, caller), left)
        except asyncio.TimeoutError:
            raise _EnsembleDeadline from None

    late = f"the request used its whole deadline (pipelines.free_text_ensemble.deadline_s={cfg.deadline_s:g})"
    try:
        dec = await route(ensemble_text.candidate_body(req, req["model"]))
    except NoEligibleDeployment as e:
        state.requests_failed += 1
        e.decision.endpoint = "ensemble"
        return _no_eligible_response(e.decision)
    except _EnsembleDeadline:
        state.requests_failed += 1
        dec = Decision(config_hash=state.cfg.config_hash, registry_version=router.registry.version, requested_model=req["model"], endpoint="ensemble", outcome="ensemble_deadline", outcome_detail=late + " while routing; nothing was dispatched", caller=recorded_caller(caller))
        router.record(dec)
        return _json(424, error_body(dec.outcome_detail, code="ensemble_deadline", modelsaar={"request_id": dec.request_id}), {"X-ModelSaar-Request-Id": dec.request_id})
    dec.endpoint = "ensemble"
    members = [c["deployment"] for c in dec.candidates][: req["candidates"]]
    headers = {"X-ModelSaar-Request-Id": dec.request_id, "X-ModelSaar-Deployment": ",".join(members)}
    usage = {"input_tokens": 0, "output_tokens": 0}

    def fail(status: int, code: str, why: str, **extra: Any) -> Response:
        state.requests_failed += 1
        dec.outcome, dec.outcome_detail = code, why
        router.record(dec)
        return _json(status, error_body(why, code=code, modelsaar={"request_id": dec.request_id, **extra}), headers)

    if dec.explicit or len(members) < 2:
        return fail(422, "insufficient_members", "an ensemble needs a chat alias with at least two eligible deployments" + (" (an explicit deployment is one candidate)" if dec.explicit else f" ({len(members)} eligible)"), blockers=dec.exclusions)

    # 1. Candidates, one after another under normal admission. A failure or a missed deadline is recorded:
    #    "skipped" was never dispatched; "failed" with error deadline_in_flight was cut while answering.
    cands: list[dict[str, Any]] = []
    for i, dep_id in enumerate(members):
        entry: dict[str, Any] = {"index": i, "label": ensemble_text.LABELS[i], "deployment": dep_id, "status": "ok", "text": None, "finish_reason": None}
        cands.append(entry)
        dec.chosen = dep_id
        chat, err = await _role_call(state, router, dec, ensemble_text.candidate_body(req, dep_id), deadline=t_end)
        if err is not None:
            code = _error_code(err)
            entry.update(status="skipped" if code == "deadline" else "failed", error=code)
            continue
        _sum_usage(usage, chat)
        text, finish = ensemble_text.answer_text(chat)
        entry.update(text=text, finish_reason=finish)
        if text is None:
            entry.update(status="failed", error="empty_answer")
    ok = [c for c in cands if c["status"] == "ok"]
    base = {"object": "ensemble.result", "model": dec.requested_model, "method": req["method"], "candidates": cands, "usage": usage}
    partial = {**base, "decided": False, "output_text": None}
    if len(ok) < req["min_candidates"]:
        return fail(424, "ensemble_quorum_failed", f"{len(ok)} of {len(members)} candidates answered; min_candidates={req['min_candidates']}", partial=partial)
    labelled = [(c["label"], c["text"]) for c in ok]
    labels = [c["label"] for c in ok]

    if req["method"] == "select":
        # 2a. Judges: deployments of the same alias with a verified json_schema capability, by default not
        #     among the candidates. Each casts one closed-choice ballot over the labels, within the
        #     free-text output budget (the closed-choice budget of /v1/vote is only an upper bound here).
        def ballot_body(rotation: int) -> dict[str, Any]:
            jb = vote_chat_body({"model": req["model"], "choices": labels, "messages": ensemble_text.judge_messages(req, labelled, rotation)}, state.cfg.pipelines.ensemble)
            jb["max_tokens"] = min(jb["max_tokens"], req["max_output_tokens"])
            return jb

        try:
            jdec = await route(ballot_body(0))
            pool = [c["deployment"] for c in jdec.candidates]
        except NoEligibleDeployment:
            pool = []
        except _EnsembleDeadline:
            return fail(424, "ensemble_deadline", late + " before a judge could be chosen", partial=partial)
        used = {c["deployment"] for c in cands}
        judges = [d for d in pool if req["allow_candidate_judges"] or d not in used][: req["judges"]]
        if not judges:
            return fail(424, "no_eligible_judge", "no deployment of this alias can judge: a judge needs a verified json_schema capability and, unless allow_candidate_judges is true, must not be one of the candidates", partial=partial)
        ballots: list[dict[str, Any]] = []
        for k, j in enumerate(judges):
            dec.chosen = j
            chat, err = await _role_call(state, router, dec, {**ballot_body(k), "model": j}, deadline=t_end)
            if err is not None:
                ballots.append({"deployment": j, "choice": None, "valid": False, "error": _error_code(err)})
                continue
            _sum_usage(usage, chat)
            choice = parse_ballot(chat, labels)
            ballots.append({"deployment": j, "choice": choice, "valid": choice is not None})
        winner, tally = ensemble_decide([b["choice"] for b in ballots], req["policy"])
        chosen = next((c for c in ok if c["label"] == winner), None)
        dec.chosen = chosen["deployment"] if chosen else members[0]
        dec.outcome = "ok"
        dec.outcome_detail = f"select: {len(ok)} candidates, {len(ballots)} ballots, policy {req['policy']}, {'winner ' + winner if winner else 'undecided'}"
        dec.reasons.append(f"free-text ensemble (select): candidates {', '.join(c['deployment'] for c in cands)}; judges {', '.join(judges)}")
        router.record(dec)
        return _json(
            200,
            {**base, "decided": chosen is not None, "selected": chosen["index"] if chosen else None, "output_text": chosen["text"] if chosen else None,
             "policy": req["policy"], "tally": tally, "judges": ballots, "candidate_judges_allowed": req["allow_candidate_judges"]},
            headers,
        )

    # 2b. Synthesis by one deployment. The synthesis prompt is ranked on the caller's alias; the synthesiser
    #     is the best-ranked eligible deployment, or the caller's — which must be among the eligible ones.
    #     An explicit id is a choice within the alias, never a way around its restrictions.
    sbody = ensemble_text.synth_body(req, labelled, req["model"])
    try:
        sdec = await route(sbody)
    except NoEligibleDeployment as e:
        return fail(424, "no_eligible_synthesizer", "no eligible deployment can write the synthesis (see blockers)", blockers=e.decision.exclusions, partial=partial)
    except _EnsembleDeadline:
        return fail(424, "ensemble_deadline", late + " before the synthesis could start", partial=partial)
    synth = req["synthesizer"] or sdec.chosen
    if synth not in [c["deployment"] for c in sdec.candidates]:
        known = router.registry.get(synth) is not None
        why = sdec.exclusions.get(synth) or (["not one of the alias's eligible deployments for this request"] if known else ["not a known deployment (GET /v1/models lists them)"])
        return fail(
            422, "synthesizer_not_eligible",
            f"synthesizer {synth} is not eligible under alias {dec.alias!r} for this request: {'; '.join(why)}. Nothing was sent to it.",
            blockers={synth: why}, partial=partial,
        )
    dec.chosen = synth
    chat, err = await _role_call(state, router, dec, {**sbody, "model": synth}, deadline=t_end)
    if err is not None:
        code = _error_code(err)
        if code in ("deadline", "deadline_in_flight"):
            return fail(424, "ensemble_deadline", late + (f"; the synthesis by {synth} was cut while it was answering" if code == "deadline_in_flight" else " before the synthesis was dispatched"), partial={**partial, "synthesized_by": synth})
        return fail(424, "synthesis_failed", f"the synthesiser {synth} did not answer ({code})", partial={**partial, "synthesized_by": synth})
    _sum_usage(usage, chat)
    text, finish = ensemble_text.answer_text(chat)
    dec.outcome = "ok"
    dec.outcome_detail = f"synthesize: {len(ok)} candidates, synthesiser {synth}"
    dec.reasons.append(f"free-text ensemble (synthesize): candidates {', '.join(c['deployment'] for c in cands)}; synthesiser {synth}" + (" (named by the caller)" if req["synthesizer"] else ""))
    router.record(dec)
    return _json(200, {**base, "decided": text is not None, "output_text": text, "finish_reason": finish, "synthesized_by": synth, "synthesizer_was_candidate": synth in {c["deployment"] for c in cands}}, headers)


async def ocr_endpoint(request: Request) -> Response:
    """``POST /v1/ocr``: recognition by an OCR-role vision model (task-prefix prompt + one inline image per
    region). Optional page layout precedes recognition. Regions are processed one after another under admission."""
    state: GatewayState = request.app.state.gw
    router = state.router
    state.requests_total += 1
    ocfg = state.cfg.pipelines.ocr
    try:
        caller = _require_caller(state, request)
        body = await _read_json(request, state.cfg.server.max_request_bytes)
        req = parse_ocr_request(body, ocfg)
    except ProtocolError as e:
        state.requests_failed += 1
        return _json(e.status, e.body())
    layout_info: dict[str, Any] | None = None
    if req.get("layout_image"):
        # Layout stage: ask the operator-configured layout service for the regions, crop them here.
        lc = ocfg.layout
        builtin = lc.engine == "builtin"
        if lc.engine == "service" and not lc.url:
            state.requests_failed += 1
            return _json(
                501,
                error_body(
                    "layout=true needs a layout service (pipelines.ocr.layout.url), built-in segmentation "
                    "(engine: builtin), or a pinned local detector (engine: onnx)",
                    code="layout_unavailable",
                ),
            )
        if lc.engine == "service" and lc.locality != "local" and state.cfg.security.local_only_routing:
            state.requests_failed += 1
            return _json(422, error_body(f"the configured layout service is declared remote; refused under security.locality_mode={state.cfg.security.locality_mode}", code="locality"))
        try:
            page = open_page(req["layout_image"], ocfg)  # header only: an oversized page is refused before any decode or call
            if builtin:
                # Classical segmentation inside the gateway: no model, no network call. The page passed the
                # decoded-size limit above; the crop budgets below apply as for a service's boxes.
                from .layout_builtin import segment

                try:
                    # CPU work on a page of up to max_page_pixels: off the event loop.
                    boxes = await asyncio.to_thread(segment, page, lc.max_boxes, lc.builtin_paragraph_gap, lc.builtin_column_gap)
                except ValueError:
                    raise
                except Exception as e:  # noqa: BLE001 - a decoder error on a damaged image, not a gateway fault
                    raise ProtocolError(f"image cannot be decoded for layout analysis: {e.__class__.__name__}", status=400, code="invalid_request_error", param="image") from e
            elif lc.engine == "onnx":
                from .layout_onnx import detect

                boxes = await detect(req["layout_image"], lc, state.layout_detector)
            else:
                answer = bytearray()
                async with httpx.AsyncClient(timeout=lc.timeout_s, follow_redirects=False) as hc:
                    async with hc.stream("POST", lc.url, json={**lc.request_extra, lc.image_field: req["layout_image"].split(",", 1)[1]}) as lr:
                        if lr.status_code != 200:
                            raise ValueError(f"HTTP {lr.status_code}")
                        async for chunk in lr.aiter_bytes():
                            answer += chunk
                            if len(answer) > lc.max_response_bytes:
                                raise ValueError(f"answer exceeds pipelines.ocr.layout.max_response_bytes={lc.max_response_bytes}")
                boxes = parse_layout_boxes(json.loads(answer), lc.min_score, lc.max_boxes)
            cropped = crop_regions(page, boxes, ocfg)
        except ProtocolError as e:
            state.requests_failed += 1
            return _json(e.status, e.body())
        except (httpx.HTTPError, ValueError) as e:
            state.requests_failed += 1
            if builtin:
                return _json(422, error_body(f"the built-in segmentation could not lay out this page: {redact(str(e))[:200]}", code="layout_regions"))
            return _json(502, error_body(f"layout service answer is unusable: {redact(str(e))[:200]}", code="layout_contract_violation"))
        req["regions"] = [r for r in cropped if not r.get("skipped")]
        source = {"builtin": "the built-in segmentation found", "onnx": "the ONNX detector found", "service": "the layout service reported"}[lc.engine]
        layout_info = {
            "engine": "builtin-xycut" if builtin else lc.engine,
            "boxes": len(boxes),
            "recognised": len(req["regions"]),
            "skipped": [{"id": r["id"], "label": r["label"], "bbox": r["bbox"]} for r in cropped if r.get("skipped")],
        }
        if lc.engine == "onnx":
            layout_info["model_sha256"] = lc.onnx_sha256
        if builtin:
            layout_info["note"] = "classical segmentation: blocks and reading order only; regions are not classified (every block is recognised as text)"
        if not req["regions"] or len(req["regions"]) > ocfg.max_regions:
            state.requests_failed += 1
            why = f"{source} no recognisable region" if not req["regions"] else f"{source} {len(req['regions'])} regions; the limit is pipelines.ocr.max_regions={ocfg.max_regions}"
            return _json(422 if not req["regions"] else 413, error_body(why, code="layout_regions", modelsaar={"layout": layout_info}))
    try:
        dec = router.route_role("ocr", "ocr", req["model"], ocr_chat_body(req["model"], req["regions"][0], ocfg), True, f"ocr:{len(req['regions'])} region(s){' after layout' if layout_info else ''}", caller_id=caller)
    except NoEligibleDeployment as e:
        state.requests_failed += 1
        return _no_eligible_response(e.decision)
    headers = {"X-ModelSaar-Request-Id": dec.request_id, "X-ModelSaar-Deployment": dec.chosen or ""}
    out: list[dict[str, Any]] = []
    usage = {"input_tokens": 0, "output_tokens": 0}
    for region in req["regions"]:
        chat, err = await _role_call(state, router, dec, ocr_chat_body(req["model"], region, ocfg))
        if err is not None:
            state.requests_failed += 1
            dec.outcome_detail = f"region {region['id']}: {dec.outcome_detail}"
            router.record(dec)
            return err
        text, problem, truncated = parse_ocr_answer(chat)
        if text is None:
            state.requests_failed += 1
            dec.outcome, dec.outcome_detail = "ocr_contract_violation", f"region {region['id']}: {problem}"
            router.record(dec)
            return _json(502, error_body(f"OCR answer for region {region['id']!r} is unusable: {problem}", code="ocr_contract_violation", modelsaar={"request_id": dec.request_id, "deployment": dec.chosen}), headers)
        _sum_usage(usage, chat)
        out.append({"id": region["id"], "task": region["task"], "text": text, "truncated": truncated, **({"label": region["label"], "bbox": region["bbox"]} if layout_info else {})})
    dec.outcome = "ok"
    dec.outcome_detail = f"{len(out)} region(s)" + (", truncated output present" if any(r["truncated"] for r in out) else "")
    router.record(dec)
    result: dict[str, Any] = {
        "object": "ocr.result",
        "model": dec.requested_model if state.cfg.server.response_model_field == "requested" else dec.chosen,
        "layout_analysis": layout_info is not None,
        "usage": usage,
    }
    if layout_info:
        result["layout"] = layout_info
    if req["single"]:
        result.update({"task": out[0]["task"], "text": out[0]["text"], "truncated": out[0]["truncated"]})
    else:
        result["regions"] = out
    return _json(200, result, headers)


async def _embed_items(adapter: Any, dep: Any, items: list[dict[str, Any]], timeout: float) -> UpstreamResponse:
    """One vector per item, in order, on ONE deployment (one embedding space): text items through the
    normal embeddings call, media items through the backend's verified multimodal form. Any failing item
    fails the whole request; a partial list is never returned."""
    batched = await adapter.embed_items(dep, items, timeout=timeout)
    if batched is not None:
        return batched  # one request, one vector space, one row per item (validated by the caller)
    data: list[dict[str, Any]] = []
    usage = {"prompt_tokens": 0, "total_tokens": 0}
    t0 = time.monotonic()
    for i, it in enumerate(items):
        if it["modality"] == "text":
            r = await adapter.embeddings(dep, {"input": it["text"]}, timeout=timeout)
        else:
            r = await adapter.embed_media(dep, it["part"], timeout=timeout)
        rows = r.body.get("data") if isinstance(r.body, dict) else None
        if r.status != 200 or not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            if r.status == 200:
                return UpstreamResponse(status=502, headers={}, body=error_body(f"backend returned no single vector for input[{i}] ({it['modality']})", code="embedding_contract_violation"), elapsed_ms=(time.monotonic() - t0) * 1000)
            return r
        data.append({"object": "embedding", "index": i, "embedding": rows[0].get("embedding")})
        u = r.body.get("usage") if isinstance(r.body.get("usage"), dict) else {}
        usage["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
        usage["total_tokens"] += int(u.get("total_tokens") or 0)
    return UpstreamResponse(status=200, headers={}, body={"object": "list", "data": data, "model": dep.model, "usage": usage}, elapsed_ms=(time.monotonic() - t0) * 1000)


def _embedding_input_count(inp: Any) -> int:
    if isinstance(inp, str):
        return 1
    if isinstance(inp, list):
        if inp and all(isinstance(x, int) for x in inp):
            return 1  # one token array
        return len(inp)
    return 1


def _embedding_problem(body: Any, n_inputs: int, dims: int | None, normalized: bool | None) -> str | None:
    """Validate count, indices, dimensions, finiteness and (when the contract says so) unit norm."""
    import math

    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        return "response has no data list"
    data = body["data"]
    if len(data) != n_inputs:
        return f"{len(data)} vectors returned for {n_inputs} inputs"
    seen_dims: int | None = None
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            return f"data[{i}] is not an object"
        if item.get("index") != i:
            return f"data[{i}].index is {item.get('index')!r}"
        vec = item.get("embedding")
        if not isinstance(vec, list) or not vec:
            return f"data[{i}].embedding is not a non-empty list (base64 encodings are not supported)"
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in vec):
            return f"data[{i}].embedding contains non-finite or non-numeric values"
        if seen_dims is None:
            seen_dims = len(vec)
        elif len(vec) != seen_dims:
            return f"data[{i}].embedding has {len(vec)} dimensions, data[0] has {seen_dims}"
        if dims and len(vec) != dims:
            return f"data[{i}].embedding has {len(vec)} dimensions; contract requires {dims}"
        if normalized:
            norm = math.sqrt(sum(v * v for v in vec))
            if abs(norm - 1.0) > 1e-2:
                return f"data[{i}].embedding has L2 norm {norm:.3f}; contract declares normalized vectors (set normalized: false if the model does not normalize)"
    return None


# --------------------------------------------------------------------------- #
# Models, health, unsupported protocols
# --------------------------------------------------------------------------- #
async def list_models(request: Request) -> Response:
    state: GatewayState = request.app.state.gw
    try:
        _require_caller(state, request)
    except ProtocolError as e:
        return _json(e.status, e.body())
    return _json(200, {"object": "list", "data": state.router.models_listing()})


async def healthz(request: Request) -> Response:
    # Unauthenticated identification contract used by `modelsaar test` and the installer to tell a
    # ModelSaar gateway from another service on the same port before any key is sent. It is a
    # collision check, not authentication: anything can imitate it.
    return _json(200, {"status": "ok", "service": "modelsaar", "version": __version__, "api": "openai-compatible"})


async def readyz(request: Request) -> Response:
    state: GatewayState = request.app.state.gw
    healthy = [d for d in state.router.registry.all() if d.healthy and d.enabled]
    ok = state.ready and bool(healthy)
    return _json(
        200 if ok else 503,
        {
            "status": "ready" if ok else "not_ready",
            "registry_version": state.router.registry.version,
            "healthy_deployments": len(healthy),
            "last_refresh_error": state.router.last_refresh_error,
        },
    )


async def unsupported_protocol(request: Request) -> Response:
    return _json(
        501,
        error_body(
            f"{request.url.path} is not implemented by ModelSaar. Use /v1/chat/completions, the stateless "
            "/v1/responses subset or /v1/messages (docs/protocols.md). The gateway does not emulate stateful protocols.",
            code="unsupported_protocol",
        ),
    )


# --------------------------------------------------------------------------- #
# Protocol translations: Responses (stateless subset) and Anthropic Messages
# --------------------------------------------------------------------------- #
async def _translated_stream(inner: AsyncIterator[bytes], translator: Any, on_done: Any = None, on_close: Any = None, on_tick: Any = None) -> AsyncIterator[bytes]:
    """Re-encode the gateway's own validated chat SSE as another protocol's events. The inner iterator is
    ``_relay``: it owns commitment, occupancy and decision recording; a client disconnect or cancellation
    propagates into it unchanged."""
    parser = SSEParser()
    try:
        async for chunk in inner:
            if on_tick is not None:
                on_tick()  # a sign of life: a long stream keeps its conversation turn
            for ev in parser.feed(chunk):
                if ev.kind == "done":
                    frames = translator.finish()
                    if frames and on_done is not None and not getattr(translator, "failed", False):
                        try:
                            on_done(translator.resp)  # persist before the terminal event is sent
                        except (ResponseStoreError, ConversationError) as e:
                            # The answer exists but its state could not be committed: the stream must not end
                            # as "completed" — the terminal event says what happened instead.
                            log.warning("streamed response not stored: %s", e.message)
                            frames = [*frames[:-1], *translator.store_failed(e.code, e.message)]
                    for frame in frames:
                        yield frame
                    continue
                obj = ev.json()
                if not isinstance(obj, dict):
                    continue
                frames = translator.error(obj) if "error" in obj and "choices" not in obj else translator.feed(obj)
                for frame in frames:
                    yield frame
    finally:
        if on_close is not None:
            on_close()  # e.g. the conversation's turn lock: released however the stream ends
        aclose = getattr(inner, "aclose", None)
        if aclose:
            await aclose()


async def _translated_endpoint(request: Request, protocol: str) -> Response:
    state: GatewayState = request.app.state.gw
    router = state.router
    state.requests_total += 1
    if protocol == "responses":
        to_chat, from_chat, translator_cls = responses_to_chat, chat_to_response, ResponsesStreamTranslator

        def err(status: int, payload: Any) -> Any:
            return error_to_responses(payload)
    else:
        to_chat, from_chat, translator_cls = messages_to_chat, chat_to_message, MessagesStreamTranslator
        err = error_to_anthropic
    rstore = state.response_store if protocol == "responses" else None
    cstore = state.conversations if protocol == "responses" else None
    hosted = state.hosted if protocol == "responses" and state.hosted.enabled else None
    hkw: dict[str, Any] = {"hosted": True} if hosted is not None else {}  # hosted items may be replayed in `input`
    plan = None  # the hosted tools of this request, resolved against the catalogue and the key's allowlist
    t_end = 0.0  # the response's absolute deadline (hosted tools): set before the catalogue is consulted
    req_headers = dict(request.headers)
    save = None
    turn: tuple[str, str] | None = None  # (conversation id, turn token) while this request holds the turn

    def end_turn() -> None:
        nonlocal turn
        if turn is not None and cstore is not None:
            cstore.end_turn(*turn)
            turn = None

    try:
        caller = _require_caller(state, request)
        body = await _read_json(request, state.cfg.server.max_request_bytes)
        echo_tools, echo_choice = body.get("tools"), body.get("tool_choice")
        if hosted is not None:
            client_tools, declared = hosted.split_tools(body.get("tools"))
            if declared:
                # Refused here — unknown tool, a tool this key may not use, an unreachable MCP server —
                # before any model is asked. The model path then sees ordinary function tools only.
                # The clock of hosted_tools.deadline_s starts here, before an MCP server is asked anything.
                t_end = time.monotonic() + hosted.hc.deadline_s
                # Authorization uses the key's full SHA-256; `caller` (its 12-character prefix) is a display id.
                key_id = state.auth.caller(dict(request.headers), full=True) or ""
                plan = await hosted.plan(declared, key_id, {t["name"] for t in client_tools if isinstance(t, dict) and isinstance(t.get("name"), str)}, t_end)
                body = {k: v for k, v in body.items() if k != "tools"}
                if client_tools:
                    body["tools"] = client_tools
                if body.get("tool_choice") is not None:
                    body["tool_choice"] = hosted.choice_to_function(body["tool_choice"], plan)
        if rstore is not None and rstore.enabled:
            chat_body, ctx = to_chat(body, stateful=True, conversations=bool(cstore and cstore.enabled), **hkw)
            notes = ctx.setdefault("notes", [])
            root = None
            if ctx.get("conversation"):
                cid = ctx["conversation"]
                # What this turn will add: its input items now (validated before any work) and its output later.
                if any(isinstance(it, dict) and it.get("type") in HOSTED_ITEM_TYPES for it in input_as_items(body.get("input"))):
                    # A conversation already holds the hosted calls of its earlier turns; only the gateway adds them.
                    raise ProtocolError("hosted tool items cannot be sent as input to a conversation: its earlier turns are stored and replayed by the gateway", status=400, code="invalid_request_error", param="input")
                turn_items = cstore.normalise(input_as_items(body.get("input")), "input")
                cstore.room(cid, caller, len(turn_items) + 1)
                turn = (cid, cstore.begin_turn(cid, caller))
                stored = cstore.all_items(cid, caller)
                history = responses_to_chat({"model": body["model"], "input": stored}, hosted=True)[1]["input_messages"] if stored else []
                sysmsgs = [m for m in chat_body["messages"][:1] if m["role"] == "system" and body.get("instructions") is not None]
                chat_body["messages"] = [*sysmsgs, *history, *ctx["input_messages"]]
                notes.append(f"conversation {cid}: {len(stored)} stored item(s) replayed as history, unmodified")
                req_headers["x-modelsaar-session"] = f"conversation:{cid}"
                ctx.setdefault("response_id", "resp_" + uuid.uuid4().hex[:24])
            if ctx["previous_response_id"]:
                history, root = rstore.history(ctx["previous_response_id"], caller)
                sysmsgs = [m for m in chat_body["messages"][:1] if m["role"] == "system" and body.get("instructions") is not None]
                chat_body["messages"] = [*sysmsgs, *history, *ctx["input_messages"]]
                notes.append(f"continued from stored response {ctx['previous_response_id']} ({len(history)} replayed messages; stored reasoning items are not replayed)")
            if ctx["store"] or root:
                # One conversation chain = one affinity session (keyed by the chain's first response id), so
                # follow-up turns prefer the deployment that answered before. Hard filters still apply.
                ctx["response_id"] = "resp_" + uuid.uuid4().hex[:24]
                if not ctx.get("conversation"):  # a conversation is its own affinity session
                    req_headers["x-modelsaar-session"] = f"resp-chain:{root or ctx['response_id']}"
            if ctx["store"] or ctx.get("conversation"):
                store_response, conv_id = bool(ctx["store"]), ctx.get("conversation")

                def save(resp_obj: dict[str, Any], dep: str | None = None) -> None:
                    if conv_id:
                        # The turn joins the conversation only when it produced a response: its input items,
                        # then the output items the gateway can replay (reasoning items are not stored).
                        # They keep the ids the response carries, so a stored item is the object the caller was given.
                        out_items = cstore.normalise([it for it in resp_obj.get("output") or [] if isinstance(it, dict) and it.get("type") in REPLAYABLE], "output", keep_ids=True)
                        try:
                            # The same replay contract as for appended items: a turn whose output could not be
                            # replayed (a refusal part) would make every later turn of the conversation fail.
                            if out_items:
                                responses_to_chat({"model": "conversation", "input": [{k: v for k, v in it.items() if k != "id"} for it in out_items]}, hosted=True)
                        except ProtocolError as e:
                            refusal = next((p.get("refusal") for it in out_items for p in it.get("content") or [] if isinstance(p, dict) and p.get("type") == "refusal"), None)
                            raise ConversationError(
                                f"the answer cannot be replayed as conversation history ({e.message}); the turn was not stored and conversation {conv_id!r} is unchanged"
                                + (f". The model's refusal: {str(refusal)[:2000]}" if refusal else ""),
                                422, "conversation_output_not_replayable", "conversation",
                            ) from None
                        if turn is None:
                            raise ConversationError(f"this response no longer holds its turn on conversation {conv_id!r}; it was not stored", 409, "conversation_turn_lost", "conversation")
                        # One transaction, and only while this request still owns the turn.
                        cstore.commit_turn(conv_id, caller, turn[1], [*turn_items, *out_items])
                    if store_response:
                        rstore.save(caller, resp_obj, ctx["input_messages"], ctx["previous_response_id"], dep)

        else:
            chat_body, ctx = to_chat(body, **hkw)
        if plan is not None:
            chat_body["tools"] = [*chat_body.get("tools", []), *plan.chat_tools]
            ctx["tools"], ctx["tool_choice"] = echo_tools, echo_choice if echo_choice is not None else "auto"
            ctx.setdefault("response_id", "resp_" + uuid.uuid4().hex[:24])
        req = parse_chat_request(chat_body)
    except ProtocolError as e:
        end_turn()
        state.requests_failed += 1
        return _json(e.status, err(e.status, e.body()))
    except (ResponseStoreError, ConversationError) as e:
        end_turn()
        state.requests_failed += 1
        return _json(e.status, error_body(e.message, code=e.code, param=e.param))
    if plan is not None:
        # Hosted tools: the gateway runs the model/tool loop to a final answer (or an explicit incomplete one).
        def renew() -> None:
            if turn is not None and cstore is not None:
                cstore.renew_turn(*turn)  # a long loop keeps its conversation turn

        loop = _hosted_loop(state, router, caller, req_headers, chat_body, ctx, plan, t_end)
        if chat_body.get("stream"):
            # The first model turn decides the HTTP status, as for any request: a refusal (no eligible
            # deployment, admission, an upstream failure) is an error response, not a stream that fails.
            try:
                first = await loop.__anext__()
            except BaseException:
                end_turn()
                await loop.aclose()
                raise
            if first[0] == "error":
                end_turn()
                await loop.aclose()
                state.requests_failed += 1
                return _json(first[1], err(first[1], first[2]), first[3])
            return StreamingResponse(
                _hosted_stream(loop, ctx, save, end_turn, renew, first),
                status_code=200,
                media_type="text/event-stream",
                headers={"X-ModelSaar-Response-Id": ctx["response_id"], "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        try:
            async for ev in loop:
                renew()
                if ev[0] == "error":
                    state.requests_failed += 1
                    return _json(ev[1], err(ev[1], ev[2]), ev[3])
                if ev[0] == "final":
                    out, keep = ev[1], ev[2]
                    if save is not None:
                        try:
                            save(out, keep.get("x-modelsaar-deployment"))
                        except (ResponseStoreError, ConversationError) as e:
                            return _json(e.status, error_body(e.message, code=e.code), keep)
                    return _json(200, out, keep)
            return _json(500, err(500, error_body("the hosted tool loop ended without a response", code="internal_error")))
        finally:
            end_turn()
            await loop.aclose()
    try:
        resp = await _chat_core(state, router, caller, req_headers, chat_body, req, protocol=protocol, protocol_notes=ctx.get("notes"))
    except BaseException:
        end_turn()
        raise
    keep = {k: v for k, v in resp.headers.items() if k.lower().startswith("x-modelsaar-") or k.lower() == "retry-after"}
    if isinstance(resp, StreamingResponse):
        on_done = None
        if save is not None:

            def on_done(resp_obj: dict[str, Any]) -> None:
                save(resp_obj, keep.get("x-modelsaar-deployment"))  # a failure ends the stream as response.failed

        def tick() -> None:
            if turn is not None and cstore is not None:
                cstore.renew_turn(*turn)

        return StreamingResponse(
            _translated_stream(resp.body_iterator, translator_cls(ctx), on_done, end_turn, tick if turn is not None else None),
            status_code=200,
            media_type="text/event-stream",
            headers={**keep, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    try:
        payload = json.loads(bytes(resp.body))
    except Exception:  # noqa: BLE001 - never forward an unparsed body under another protocol's name
        end_turn()
        payload = error_body("gateway produced an unreadable response", code="internal_error")
        return _json(500, err(500, payload), keep)
    if resp.status_code != 200:
        end_turn()
        return _json(resp.status_code, err(resp.status_code, payload), keep)
    try:
        out = from_chat(payload, ctx)
        if save is not None:
            try:
                save(out, keep.get("x-modelsaar-deployment"))
            except (ResponseStoreError, ConversationError) as e:
                return _json(e.status, error_body(e.message, code=e.code), keep)
        return _json(200, out, keep)
    except ValueError as e:
        # The backend answered, but the answer cannot be represented faithfully in the requested protocol.
        state.requests_failed += 1
        bad = error_body(
            f"backend answer cannot be represented as a {protocol} response: {e}",
            code="upstream_bad_response",
            modelsaar={"request_id": keep.get("x-modelsaar-request-id")},
        )
        return _json(502, err(502, bad), keep)

    finally:
        end_turn()

def _add_usage(total: dict[str, Any] | None, more: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(more, dict):
        return total
    if total is None:
        return json.loads(json.dumps(more))
    for k, v in more.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            total[k] = (total.get(k) or 0) + v
        elif isinstance(v, dict):
            total[k] = _add_usage(total.get(k) if isinstance(total.get(k), dict) else None, v)
    return total


async def _hosted_loop(
    state: GatewayState, router: Router, caller: str, req_headers: dict[str, str], chat_body: dict[str, Any], ctx: dict[str, Any], plan: Plan, t_end: float
) -> AsyncIterator[tuple]:
    """The hosted-tool loop of one response: model turn, the hosted calls it asked for, next model turn —
    until the model answers, hands a call back to the caller (a caller-executed ``function`` tool), or a
    limit ends the response as ``incomplete``.

    Yields ``("added", stub)`` when a hosted call starts, ``("item", item)`` for every finished output
    item, then one of ``("final", response, headers)`` or ``("error", status, body, headers)``.

    Every model turn is an ordinary routed chat request (eligibility, admission, a decision record of its
    own); the steps of one response share an affinity session so they prefer one deployment. Tool results
    reach the model as tool messages and nothing else: the gateway does not read them.

    ``t_end`` is the one wall clock of the response (``hosted_tools.deadline_s``, started before the
    catalogue was consulted). Everything runs against what is left of it — routing, admission waits, model
    dispatch, embedding, MCP and HTTP calls — and once it has passed nothing further is dispatched: the
    response ends as ``incomplete`` (``tool_deadline``) at the deadline, with what had finished."""
    hosted = state.hosted
    hc = hosted.hc
    rid = ctx["response_id"]
    req_headers = {**req_headers}
    req_headers.setdefault("x-modelsaar-session", f"hosted:{rid}")
    max_calls = min(hc.max_calls, ctx.get("max_tool_calls") or hc.max_calls)
    body = {k: v for k, v in chat_body.items() if k not in ("stream", "stream_options")}
    messages = list(chat_body["messages"])
    items: list[dict[str, Any]] = []
    usage: dict[str, Any] | None = None
    calls = bytes_used = steps = 0
    reason: str | None = None
    last: dict[str, Any] | None = None  # the response object of the last model turn
    keep: dict[str, str] = {}
    trace: dict[str, Any] = {"steps": 0, "calls": 0, "request_ids": [], "deployments": []}

    def failure(status: int, payload: Any) -> tuple:
        # A model turn failed after tools may already have run: say exactly what did run.
        if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
            payload["error"].setdefault("modelsaar", {})
            if isinstance(payload["error"]["modelsaar"], dict):
                payload["error"]["modelsaar"]["hosted_tools"] = {**trace, "items": [{"id": i["id"], "type": i["type"], "status": i.get("status")} for i in items if i["type"] in HOSTED_ITEM_TYPES]}
        return ("error", status, payload, keep)

    while True:
        if expired(t_end):
            reason = "tool_deadline"  # nothing new starts after the deadline: no tool call and no model turn
            break
        steps += 1
        if steps > 1:
            body.pop("tool_choice", None)  # the caller's tool_choice is about the first turn; later turns are free to answer
        body["messages"] = messages
        try:
            req = parse_chat_request(body)
        except ProtocolError as e:
            yield failure(e.status, e.body())
            return
        resp = await _chat_core(
            state, router, caller, req_headers, body, req, protocol="responses", deadline=t_end,
            protocol_notes=[*(ctx.get("notes") or []), f"hosted tools: model turn {steps} of response {rid}"],
        )  # fmt: skip
        keep = {k: v for k, v in resp.headers.items() if k.lower().startswith("x-modelsaar-") or k.lower() == "retry-after"}
        try:
            payload = json.loads(bytes(resp.body))
        except Exception:  # noqa: BLE001
            yield failure(500, error_body("gateway produced an unreadable response", code="internal_error"))
            return
        late = (payload.get("error") or {}).get("code") if resp.status_code == 504 and isinstance(payload, dict) and isinstance(payload.get("error"), dict) else None
        if late in ("deadline", "deadline_in_flight"):
            # The deadline ended this model turn. Not an error of the request: an incomplete response, now.
            reason = "tool_deadline"
            trace["steps"] = steps
            trace["request_ids"].append(keep.get("x-modelsaar-request-id"))
            trace["deployments"].append(keep.get("x-modelsaar-deployment"))
            trace["deadline"] = {"model_turn": steps, "cut_in_flight": late == "deadline_in_flight"}
            break
        if resp.status_code != 200:
            yield failure(resp.status_code, payload)
            return
        trace["steps"] = steps
        trace["request_ids"].append(keep.get("x-modelsaar-request-id"))
        trace["deployments"].append(keep.get("x-modelsaar-deployment"))
        try:
            last = chat_to_response(payload, ctx)
        except ValueError as e:
            yield failure(502, error_body(f"backend answer cannot be represented as a responses response: {e}", code="upstream_bad_response", modelsaar={"request_id": keep.get("x-modelsaar-request-id")}))
            return
        usage = _add_usage(usage, last.get("usage"))
        wanted = [it for it in last["output"] if it["type"] == "function_call" and it["name"] in plan.bindings]
        handed_back = [it for it in last["output"] if it["type"] == "function_call" and it["name"] not in plan.bindings]
        if not wanted:
            for it in last["output"]:
                items.append(it)
                yield ("item", it)
            break  # the answer, or calls the caller executes itself
        if steps >= hc.max_steps:
            # No model turn is left to read a result, so nothing more is executed.
            reason = "max_tool_steps"
            for it in last["output"]:
                if it["type"] != "function_call":
                    items.append(it)
                    yield ("item", it)
            break
        done: list[dict[str, Any]] = []
        for it in last["output"]:
            if it["type"] != "function_call" or it["name"] not in plan.bindings:
                items.append(it)
                yield ("item", it)
                continue
            budget = min(hc.max_result_bytes, hc.max_total_result_bytes - bytes_used)
            reason = "max_tool_calls" if calls >= max_calls else "tool_deadline" if expired(t_end) else "tool_output_bytes" if budget < 256 else None
            if reason:
                break
            b = plan.bindings[it["name"]]
            kind = {"file_search": "file_search_call", "http": "modelsaar_http_call", "mcp": "mcp_call"}[b.kind]
            item_id = f"{HOSTED_ITEM_PREFIX[kind]}_{uuid.uuid4().hex[:24]}"
            yield ("added", {"id": item_id, "type": kind, "call_id": it["call_id"], "name": b.mcp_tool or b.name})
            t0 = time.monotonic()
            item = await hosted.execute(b, it["call_id"], it["arguments"], caller, t_end, budget, item_id, plan.key_sha256)
            calls += 1
            trace["calls"] = calls
            bytes_used += len(hosted_item_text(item).encode("utf-8"))
            hosted.audit(caller=caller, response_id=rid, request_id=keep.get("x-modelsaar-request-id"), step=steps, b=b, item=item, arguments=it["arguments"], duration_ms=(time.monotonic() - t0) * 1000)
            items.append(item)
            done.append(item)
            yield ("item", item)
        if reason or handed_back:
            break  # a limit, or a mixed turn: the caller's own calls go back with what the gateway already ran
        # The next model turn sees this turn's calls and their results, exactly as tool messages.
        msg = (payload.get("choices") or [{}])[0].get("message") or {}
        content = msg.get("content")
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
        pairs = [hosted_item_messages(i) for i in done]
        messages = [*messages, {"role": "assistant", "content": content if isinstance(content, str) and content else None, "tool_calls": [c for c, _ in pairs]}, *[m for _, m in pairs]]

    out = response_skeleton(ctx, rid, int(time.time()), "completed")
    out["output"] = items
    out["usage"] = usage
    if reason:
        out["status"], out["incomplete_details"] = "incomplete", {"reason": reason}
    elif last is not None:
        out["status"], out["incomplete_details"] = last["status"], last["incomplete_details"]
    out["modelsaar"] = {"hosted_tools": trace}
    yield ("final", out, {**keep, "X-ModelSaar-Hosted-Steps": str(steps), "X-ModelSaar-Hosted-Calls": str(calls)})


async def _replay_first(first: tuple, rest: AsyncIterator[tuple]) -> AsyncIterator[tuple]:
    yield first
    async for ev in rest:
        yield ev


async def _hosted_stream(loop: AsyncIterator[tuple], ctx: dict[str, Any], save: Any, on_close: Any, tick: Any, first: tuple) -> AsyncIterator[bytes]:
    """The hosted loop as Responses stream events. Events are emitted as each step finishes: a hosted
    call is announced when it starts and closed with its result; a model turn's text arrives as one
    delta when that turn is complete (the turns themselves are not token-streamed)."""
    tr = ResponsesStreamTranslator(ctx)
    try:
        for frame in tr._start():
            yield frame
        async for ev in _replay_first(first, loop):
            tick()
            if ev[0] == "added":
                stub = {"status": "in_progress", **ev[1]}
                yield tr._ev("response.output_item.added", output_index=len(tr.items), item=stub)
                yield tr._ev(f"response.{stub['type']}.in_progress", item_id=stub["id"], output_index=len(tr.items))
            elif ev[0] == "item":
                it, idx = ev[1], len(tr.items)
                tr.items.append(it)
                if it["type"] in HOSTED_ITEM_TYPES:
                    yield tr._ev(f"response.{it['type']}.{'completed' if it['status'] == 'completed' else 'failed'}", item_id=it["id"], output_index=idx)
                elif it["type"] == "message":
                    yield tr._ev("response.output_item.added", output_index=idx, item={**it, "status": "in_progress", "content": []})
                    for ci, part in enumerate(it["content"]):
                        field = "refusal" if part["type"] == "refusal" else "text"
                        where = {"item_id": it["id"], "output_index": idx, "content_index": ci}
                        yield tr._ev("response.content_part.added", **where, part={**part, field: ""})
                        yield tr._ev(f"response.{part['type']}.delta", **where, delta=part[field])
                        yield tr._ev(f"response.{part['type']}.done", **where, **{field: part[field]})
                        yield tr._ev("response.content_part.done", **where, part=part)
                elif it["type"] == "function_call":
                    yield tr._ev("response.output_item.added", output_index=idx, item={**it, "status": "in_progress", "arguments": ""})
                    yield tr._ev("response.function_call_arguments.delta", item_id=it["id"], output_index=idx, delta=it["arguments"])
                    yield tr._ev("response.function_call_arguments.done", item_id=it["id"], output_index=idx, arguments=it["arguments"])
                else:
                    yield tr._ev("response.output_item.added", output_index=idx, item={**it, "status": "in_progress"})
                yield tr._ev("response.output_item.done", output_index=idx, item=it)
            elif ev[0] == "final":
                tr.resp = ev[1]
                if save is not None:
                    try:
                        save(tr.resp, ev[2].get("x-modelsaar-deployment"))  # persist before the terminal event
                    except (ResponseStoreError, ConversationError) as e:
                        log.warning("streamed hosted-tool response not stored: %s", e.message)
                        for frame in tr.store_failed(e.code, e.message):
                            yield frame
                        return
                yield tr._ev("response.completed" if tr.resp["status"] == "completed" else "response.incomplete", response=tr.resp)
            else:  # ("error", status, body, headers): never "completed"
                e = ev[2].get("error") if isinstance(ev[2], dict) and isinstance(ev[2].get("error"), dict) else {}
                tr.resp["status"], tr.resp["output"] = "failed", tr.items
                tr.resp["error"] = {"code": e.get("code") or "upstream_error", "message": e.get("message") or "a model turn failed", **({"modelsaar": e["modelsaar"]} if isinstance(e.get("modelsaar"), dict) else {})}
                yield tr._ev("response.failed", response=tr.resp)
    finally:
        on_close()
        aclose = getattr(loop, "aclose", None)
        if aclose:
            await aclose()


async def admin_hosted_tools(request: Request) -> Response:
    """Admin only. ``GET /admin/hosted-tools`` — the catalogue, who may use what, and the call audit
    (``?calls=N``, ``?response_id=``). ``/admin/hosted-tools/documents`` — list (``?store=``), register
    (POST ``{store, filename, text}``) and remove (DELETE ``{store, file_id}``) file_search documents.
    A document arrives as text in the request: the gateway opens no path and fetches nothing."""
    state: GatewayState = request.app.state.gw
    hosted = state.hosted
    try:
        _require_admin(state, request)
        docs = request.url.path.endswith("/documents")
        if not docs:
            out = hosted.status(sorted({hashlib.sha256(k.encode()).hexdigest() for k in state.auth.api_keys}))
            n = request.query_params.get("calls")
            if n is not None or request.query_params.get("response_id"):
                out["calls"] = hosted.calls(int(n) if n and n.isdigit() else 50, request.query_params.get("response_id"))
            return _json(200, out)
        if not hosted.enabled:
            return _json(501, error_body("hosted tools are disabled on this gateway (hosted_tools.enabled; docs/hosted-tools.md)", code="hosted_tools_disabled"))
        if request.method == "GET":
            store = request.query_params.get("store", "")
            return _json(200, {"store": store, "documents": hosted.documents(store)})
        body = await _read_json(request, state.cfg.server.max_request_bytes)  # the server-wide request bound, nothing larger
        if request.method == "DELETE":
            if set(body) - {"store", "file_id"} or not isinstance(body.get("store"), str) or not isinstance(body.get("file_id"), str):
                return _json(400, error_body("remove takes exactly: store, file_id", code="invalid_request_error"))
            return _json(200, {"store": body["store"], "file_id": body["file_id"], "removed": hosted.remove_document(body["store"], body["file_id"])})
        if set(body) - {"store", "filename", "text"} or not isinstance(body.get("store"), str):
            return _json(400, error_body("register takes exactly: store, filename, text", code="invalid_request_error"))
        admin_caller = state.auth.caller(dict(request.headers)) or "admin"
        return _json(200, await hosted.add_document(body["store"], body.get("filename"), body.get("text"), admin_caller))
    except ProtocolError as e:
        return _json(e.status, e.body())
    except ToolFailure as e:
        return _json(503, error_body(e.message, code=e.code))


async def responses_endpoint(request: Request) -> Response:
    return await _translated_endpoint(request, "responses")


async def stored_response(request: Request) -> Response:
    """``GET`` / ``DELETE /v1/responses/{id}`` — only with the opt-in local response store; otherwise 501."""
    state: GatewayState = request.app.state.gw
    if not state.response_store.enabled:
        return await unsupported_protocol(request)
    try:
        caller = _require_caller(state, request)
    except ProtocolError as e:
        return _json(e.status, e.body())
    rid = request.path_params["response_id"]
    if request.method == "DELETE":
        if state.response_store.delete(rid, caller):
            return _json(200, {"id": rid, "object": "response", "deleted": True})
    else:
        obj = state.response_store.get(rid, caller)
        if obj is not None:
            return _json(200, obj)
    return _json(404, error_body(f"response {rid!r} was not found for this API key", code="response_not_found", param="response_id"))


async def conversations_endpoint(request: Request) -> Response:
    """The Conversations API (opt-in; conversations.py). Every operation is scoped to the calling API key:
    a conversation of another key is ``404``. Disabled → ``501`` as before."""
    state: GatewayState = request.app.state.gw
    cs = state.conversations
    if not cs.enabled:
        return await unsupported_protocol(request)
    p, method = request.path_params, request.method
    cid, item_id, items_route = p.get("conversation_id"), p.get("item_id"), request.url.path.rstrip("/").endswith("/items") or "item_id" in p
    try:
        caller = _require_caller(state, request)
        body = await _read_json(request, state.cfg.server.max_request_bytes) if method == "POST" else {}
        if not isinstance(body, dict):
            raise ConversationError("the request body must be a JSON object", 400, "invalid_request_error")

        def replayable(items: list[dict[str, Any]]) -> None:
            # The one definition of what a history may contain: the Responses input translation.
            if items:
                responses_to_chat({"model": "conversation", "input": [{k: v for k, v in it.items() if k != "id"} for it in items]})

        if cid is None:  # POST /v1/conversations
            if set(body) - {"items", "metadata"}:
                raise ConversationError(f"unsupported field(s): {sorted(set(body) - {'items', 'metadata'})}", 400, "invalid_request_error")
            items = cs.normalise(body.get("items") or [], "items")
            replayable(items)
            return _json(200, cs.create(caller, body.get("metadata"), items))
        if not items_route:
            if method == "GET":
                return _json(200, cs.get(cid, caller))
            if method == "DELETE":
                return _json(200, cs.delete(cid, caller))
            if set(body) - {"metadata"}:
                raise ConversationError("only metadata can be updated", 400, "invalid_request_error")
            return _json(200, cs.update(cid, caller, body.get("metadata")))
        if item_id is not None:
            return _json(200, cs.get_item(cid, caller, item_id) if method == "GET" else cs.delete_item(cid, caller, item_id))
        if method == "POST":
            if set(body) - {"items"} or not body.get("items"):
                raise ConversationError("items (a non-empty list) is required", 400, "invalid_request_error", "items")
            if len(body["items"]) > 20:
                raise ConversationError("at most 20 items per request", 400, "invalid_request_error", "items")
            items = cs.normalise(body["items"], "items")
            # The whole history must still be replayable in order. The check reads the stored items; the append
            # itself is atomic and is refused while a turn is running, so the history it was checked against
            # is the history it is added to (no suspension point between the two in this handler).
            replayable([*cs.all_items(cid, caller), *items])
            added = cs.append(cid, caller, items)
            return _json(200, {"object": "list", "data": added, "first_id": added[0]["id"], "last_id": added[-1]["id"], "has_more": False})
        q = request.query_params
        try:
            limit = int(q.get("limit", "20"))
        except ValueError:
            limit = 0
        order = q.get("order", "desc")
        if not 1 <= limit <= 100 or order not in ("asc", "desc"):
            raise ConversationError("limit must be 1..100 and order asc or desc", 400, "invalid_request_error")
        return _json(200, cs.list_items(cid, caller, limit, q.get("after"), order))
    except ProtocolError as e:
        return _json(e.status, e.body())
    except ConversationError as e:
        return _json(e.status, error_body(e.message, code=e.code, param=e.param))


async def messages_endpoint(request: Request) -> Response:
    return await _translated_endpoint(request, "messages")


# --------------------------------------------------------------------------- #
# Admin / inspection
# --------------------------------------------------------------------------- #
async def admin_status(request: Request) -> Response:
    state: GatewayState = request.app.state.gw
    try:
        _require_admin(state, request)
    except ProtocolError as e:
        return _json(e.status, e.body())
    r = state.router
    return _json(
        200,
        {
            "version": __version__,
            "uptime_s": round(time.time() - state.started_at, 1),
            "config_path": state.cfg.config_path,
            "config_hash": state.cfg.config_hash,
            "ready": state.ready,
            "requests_total": state.requests_total,
            "requests_failed": state.requests_failed,
            "registry_version": r.registry.version,
            "last_refresh_error": r.last_refresh_error,
            "aliases": {a: r.alias_contract(a) for a in state.cfg.aliases},
            "deployments": r.registry.snapshot(),
            "admission": r.admission.stats(),
            # Observed serving latency per deployment (routing.load; in memory, since this process started).
            "latency": {"mode": state.cfg.routing.load.mode, "observed": r.latency.snapshot()},
            "affinity": r.affinity.stats(),
            "classifier": r.classifier.stats(),
            "security": {
                "host": state.cfg.server.host,
                "allow_lan": state.cfg.security.allow_lan,
                "locality_mode": state.cfg.security.locality_mode,
                "log_prompts": state.cfg.security.log_prompts,
                "telemetry_opt_in": state.cfg.security.telemetry_opt_in,
            },
            # local_first_burst only (WO 4.7): current cap use against each limit, read without reserving.
            **({"burst": admin_console.burst_status(state.cfg, r)} if state.cfg.security.locality_mode == "local_first_burst" else {}),
        },
    )


async def admin_decisions(request: Request) -> Response:
    state: GatewayState = request.app.state.gw
    try:
        _require_admin(state, request)
    except ProtocolError as e:
        return _json(e.status, e.body())
    if not state.store:
        return _json(200, {"decisions": []})
    rid = request.path_params.get("request_id")
    if rid:
        d = state.store.get_decision(rid)
        return _json(200 if d else 404, d or error_body("decision not found", code="not_found"))
    try:
        limit = int(request.query_params.get("limit", "50"))
    except ValueError:
        return _json(400, error_body("limit must be an integer"))
    limit = max(1, min(limit, 500))
    return _json(200, {"decisions": state.store.recent_decisions(limit)})


async def admin_decisions_feed(request: Request) -> Response:
    """GET /admin/decisions/feed?since=<cursor>&limit=<n> (WO 5.7; docs/tray.md section 7). Admin key only.
    ``feed.v1`` entries, newest first, built from the audit projection plus the feed-only ``runner_up`` and
    ``top_factors``. No request or response content, whatever ``security.log_prompts`` says."""
    state: GatewayState = request.app.state.gw
    try:
        _require_admin(state, request)
    except ProtocolError as e:
        return _json(e.status, e.body())
    try:
        limit = decision_feed.parse_limit(request.query_params.get("limit"))
        body = decision_feed.page(state.store, request.query_params.get("since") or None, limit)
    except decision_feed.FeedError as e:
        return _json(400, error_body(str(e)))
    return _json(200, body)


async def admin_audit_export(request: Request) -> Response:
    """GET /admin/audit/export?from=..&to=..&format=json|csv (WO 5.2; docs/audit-export.md). Admin key only.
    Read-only: returns ``{"manifest": {...}, "data": "<the data file>"}``; the manifest's ``data_file.sha256`` is
    over the UTF-8 bytes of ``data``, and the CLI renames ``data_file.name`` to the file it writes."""
    from . import audit_export as ax

    state: GatewayState = request.app.state.gw
    try:
        _require_admin(state, request)
    except ProtocolError as e:
        return _json(e.status, e.body())
    q = request.query_params
    fmt = q.get("format", "json")
    try:
        if "from" not in q or "to" not in q:
            raise ax.AuditExportError("from and to are required (UTC; inclusive from, exclusive to)")
        if fmt not in ax.ENDPOINT_FILE_NAMES:
            raise ax.AuditExportError("format must be json or csv")
        start, end = ax.parse_range(q["from"], q["to"])
    except ax.AuditExportError as e:
        return _json(400, error_body(str(e), code="invalid_request"))
    db = state.store.path if state.store is not None else None
    buf = io.BytesIO()
    # One read snapshot on its own connection, paged by keyset (complete; the gateway's writes are not blocked).
    # This response carries the whole projected export in one JSON body; `modelsaar audit export --via store`
    # streams to disk instead.
    try:
        manifest = await asyncio.to_thread(
            ax.export_db, db, start, end, fmt, buf, source="admin_endpoint", retention_days=state.cfg.observability.retention_days,
            data_file_name=ax.ENDPOINT_FILE_NAMES[fmt], notes=ax.store_notes(state.cfg, db is not None and db.exists()),
        )
    except ax.AuditExportError as e:
        return _json(500, error_body(str(e), code="audit_export_failed"))
    return _json(200, {"manifest": manifest, "data": buf.getvalue().decode("utf-8")})


async def admin_explain(request: Request) -> Response:
    """Dry-run routing for a request body without dispatching it."""
    state: GatewayState = request.app.state.gw
    try:
        _require_admin(state, request)
        body = await _read_json(request, state.cfg.server.max_request_bytes)
        parse_chat_request(body)
    except ProtocolError as e:
        return _json(e.status, e.body())
    try:
        dec = await state.router.route_chat(body, dict(request.headers), "explain")
        dec.outcome = "explain_only"
        return _json(200, state.router.annotate(dec).as_dict())
    except NoEligibleDeployment as e:
        return _json(200, state.router.annotate(e.decision).as_dict())


async def admin_refresh(request: Request) -> Response:
    state: GatewayState = request.app.state.gw
    try:
        _require_admin(state, request)
    except ProtocolError as e:
        return _json(e.status, e.body())
    await state.router.refresh()
    return _json(200, {"registry_version": state.router.registry.version, "error": state.router.last_refresh_error})


async def admin_probe(request: Request) -> Response:
    """Run capability probes for one deployment under the gateway's own admission (slots, memory
    budget, queue). This is the coordinated path `modelsaar probe` uses while a gateway is running,
    so probe inference never overlaps with serving beyond the configured limits."""
    state: GatewayState = request.app.state.gw
    try:
        _require_admin(state, request)
        body = await _read_json(request, state.cfg.server.max_request_bytes)
    except ProtocolError as e:
        return _json(e.status, e.body())
    from .probes import PROBE_NAMES, run_probes

    router = state.router
    dep_id = str(body.get("deployment", ""))
    dep = router.registry.get(dep_id)
    if dep is None:
        return _json(404, error_body(f"deployment {dep_id!r} not found", code="unknown_deployment"))
    if dep.role != "generative" or not dep.healthy:
        return _json(422, error_body(f"{dep_id} is not a healthy generative deployment", code="not_probeable"))
    if state.cfg.security.local_only_routing and dep.locality != "local":
        return _json(422, error_body(f"{dep_id} is not local; probes send prompts and are refused under {state.cfg.security.locality_mode}", code="locality"))
    which = body.get("which") or None
    if which is not None and (not isinstance(which, list) or any(w not in PROBE_NAMES for w in which)):
        return _json(400, error_body(f"which must be a subset of {sorted(PROBE_NAMES)}", code="invalid_request_error"))
    timeout = float(body.get("timeout") or 120.0)
    try:
        reservation = await router.admission.acquire(dep, timeout=None)
    except AdmissionRejected as e:
        return _json(e.status, error_body(e.message, code="admission_rejected"), {"Retry-After": "2"})
    try:
        rep = await run_probes(router.adapters[dep.backend_id], dep, state.store, which, timeout=timeout, token_cfg=state.cfg.routing.token_estimate)
    except BaseException:
        await reservation.release()
        raise
    if rep.uncertain:
        # A probe inference timed out: the runner stopped and the backend may still be computing.
        # Hold the slot and the pool memory as uncertain (same rule as serving timeouts).
        await reservation.mark_uncertain()
    else:
        await reservation.release()
    await router.refresh()
    return _json(200, rep.as_dict())


async def admin_lifecycle(request: Request) -> Response:
    """Managed lifecycle (opt-in per backend; docs/lifecycle.md): status, explicit load/unload, lease release."""
    state: GatewayState = request.app.state.gw
    lm = state.router.lifecycle
    try:
        _require_admin(state, request)
        if request.method == "GET":
            return _json(200, lm.status())
        body = await _read_json(request, 65536)
    except ProtocolError as e:
        return _json(e.status, e.body())
    op = request.path_params.get("op")
    try:
        if op == "place":
            hold = body.get("hold_s")
            if set(body) - {"deployment", "hold_s"} or not isinstance(body.get("deployment"), str):
                return _json(400, error_body("place takes a deployment id and optional hold_s", code="invalid_request_error"))
            if hold is not None and (isinstance(hold, bool) or not isinstance(hold, (int, float)) or not 0 < hold < float("inf")):
                return _json(400, error_body("hold_s must be a finite positive duration", code="invalid_request_error"))
            result = await lm.place(body["deployment"], hold)
            return _json(200 if result["loaded_observed"] else 202, result)
        if op == "load":
            hold = body.get("hold_s")
            if hold is not None and (isinstance(hold, bool) or not isinstance(hold, (int, float))):
                return _json(400, error_body("hold_s must be a number of seconds", code="invalid_request_error"))
            return _json(200, await lm.load(str(body.get("deployment", "")), hold_s=hold, holder=str(body.get("holder") or "admin")[:64]))
        if op == "unload":
            return _json(200, await lm.unload(str(body.get("deployment", ""))))
        if op == "release":
            return _json(200, lm.release(str(body.get("lease", ""))))
        if op == "pull":
            # Opt-in model download: admin only, an allow-listed name on a backend that enabled it.
            if set(body) - {"backend", "model", "holder"} or not isinstance(body.get("backend"), str) or not isinstance(body.get("model"), str):
                return _json(400, error_body("pull takes exactly: backend (id), model (an exact name from that backend's pull_allowlist)", code="invalid_request_error"))
            status, job = await lm.pulls.start(body["backend"], body["model"], holder=str(body.get("holder") or "admin"))
            return _json(status, job)
        if op == "pull-cancel":
            if set(body) - {"backend"} or not isinstance(body.get("backend"), str):
                return _json(400, error_body("pull-cancel takes exactly: backend (id)", code="invalid_request_error"))
            return _json(200, await lm.pulls.cancel(body["backend"]))
    except (LifecycleError, PullError) as e:
        return _json(e.status, error_body(e.message, code=e.code))
    return _json(404, error_body(f"unknown lifecycle operation {op!r}", code="not_found"))


async def feedback_endpoint(request: Request) -> Response:
    """``POST /v1/feedback``: a client's explicit verdict for a request it made (opt-in learning only).
    Stores one boolean against the request id; never any content."""
    state: GatewayState = request.app.state.gw
    try:
        caller = _require_caller(state, request)
        body = await _read_json(request, 4096)
        if set(body) - {"request_id", "success"} or not isinstance(body.get("request_id"), str) or not isinstance(body.get("success"), bool):
            raise ProtocolError("feedback takes exactly {request_id: string, success: boolean}; free text is not accepted or stored")
        return _json(200, state.router.learning.feedback(state.router, body["request_id"], body["success"], caller))
    except ProtocolError as e:
        return _json(e.status, e.body())
    except LearningError as e:
        return _json(e.status, error_body(e.message, code=e.code))


async def admin_learning(request: Request) -> Response:
    """Adaptive learning administration: status, build a policy version, activate, rollback, purge."""
    state: GatewayState = request.app.state.gw
    ln = state.router.learning
    try:
        _require_admin(state, request)
        if request.method == "GET":
            return _json(200, ln.status())
        body = await _read_json(request, 4096)
    except ProtocolError as e:
        return _json(e.status, e.body())
    op = request.path_params.get("op")
    try:
        if op == "build":
            return _json(200, ln.build(state.router))
        if op in ("activate", "rollback", "purge"):
            if op == "activate" and (isinstance(body.get("version"), bool) or not isinstance(body.get("version"), int)):
                return _json(400, error_body("activate needs {version: integer}", code="invalid_request_error"))
            out = ln.activate(body["version"]) if op == "activate" else ln.rollback() if op == "rollback" else ln.purge()
            await state.router.refresh()  # estimates are (de)attached on the registry at once
            return _json(200, out)
    except LearningError as e:
        return _json(e.status, error_body(e.message, code=e.code))
    return _json(404, error_body(f"unknown learning operation {op!r}", code="not_found"))


# --------------------------------------------------------------------------- #
def build_app(cfg: Config, router: Router, auth: Auth, store: Store | None) -> Starlette:
    state = GatewayState(cfg, router, auth, store)

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette):
        state.loop = asyncio.get_running_loop()
        await router.refresh()
        state.ready = True
        state._bg.append(asyncio.create_task(_background(state)))
        try:
            yield
        finally:
            for t in state._bg:
                t.cancel()
            await state.hosted.aclose()
            await router.aclose()

    app = Starlette(
        routes=[
            Route("/v1/cluster/jobs", cluster_job_endpoint, methods=["POST"]),
            Route("/v1/cluster/jobs/{job_id}", cluster_job_endpoint, methods=["GET"]),
            Route("/v1/chat/completions", chat_completions, methods=["POST"]),
            Route("/v1/embeddings", embeddings, methods=["POST"]),
            Route("/v1/decisions", decisions, methods=["POST"]),
            Route("/v1/guardrails", guardrails_endpoint, methods=["POST"]),
            Route("/v1/ocr", ocr_endpoint, methods=["POST"]),
            Route("/v1/vote", vote_endpoint, methods=["POST"]),
            Route("/v1/ensemble", ensemble_endpoint, methods=["POST"]),
            Route("/v1/models", list_models, methods=["GET"]),
            Route("/v1/responses", responses_endpoint, methods=["POST"]),
            Route("/v1/responses/{response_id}", stored_response, methods=["GET", "DELETE"]),
            Route("/v1/responses/{rest:path}", unsupported_protocol, methods=["GET", "POST", "DELETE"]),
            Route("/v1/conversations", conversations_endpoint, methods=["POST"]),
            Route("/v1/conversations/{conversation_id}", conversations_endpoint, methods=["GET", "POST", "DELETE"]),
            Route("/v1/conversations/{conversation_id}/items", conversations_endpoint, methods=["GET", "POST"]),
            Route("/v1/conversations/{conversation_id}/items/{item_id}", conversations_endpoint, methods=["GET", "DELETE"]),
            Route("/v1/messages", messages_endpoint, methods=["POST"]),
            Route("/v1/messages/{rest:path}", unsupported_protocol, methods=["GET", "POST"]),
            Route("/v1/completions", unsupported_protocol, methods=["POST"]),
            Route("/healthz", healthz, methods=["GET"]),
            Route("/readyz", readyz, methods=["GET"]),
            Route("/admin/status", admin_status, methods=["GET"]),
            Route("/admin/decisions", admin_decisions, methods=["GET"]),
            Route("/admin/decisions/feed", admin_decisions_feed, methods=["GET"]),  # before {request_id}
            Route("/admin/decisions/{request_id}", admin_decisions, methods=["GET"]),
            Route("/admin/audit/export", admin_audit_export, methods=["GET"]),
            Route("/admin/explain", admin_explain, methods=["POST"]),
            Route("/admin/refresh", admin_refresh, methods=["POST"]),
            Route("/admin/probe", admin_probe, methods=["POST"]),
            Route("/v1/feedback", feedback_endpoint, methods=["POST"]),
            Route("/admin/learning", admin_learning, methods=["GET"]),
            Route("/admin/learning/{op}", admin_learning, methods=["POST"]),
            Route("/admin/lifecycle", admin_lifecycle, methods=["GET"]),
            Route("/admin/lifecycle/{op}", admin_lifecycle, methods=["POST"]),
            Route("/admin/hosted-tools", admin_hosted_tools, methods=["GET"]),
            Route("/admin/hosted-tools/documents", admin_hosted_tools, methods=["GET", "POST", "DELETE"]),
            Route("/admin/ui", admin_console.ui, methods=["GET"]),
            Route("/admin/ui/{asset}", admin_console.ui, methods=["GET"]),
            Route("/admin/console/dashboard", admin_console.dashboard, methods=["GET"]),
            Route("/admin/console/requests", admin_console.requests_endpoint, methods=["GET"]),
            Route("/admin/console/requests/{request_id}", admin_console.requests_endpoint, methods=["GET"]),
            Route("/admin/console/explain", admin_console.explain_endpoint, methods=["POST"]),
            Route("/admin/console/settings", admin_console.settings, methods=["GET"]),
            Route("/admin/console/settings/{op}", admin_console.settings, methods=["POST"]),
        ],
        middleware=[Middleware(AuditCallerScope)],
        lifespan=lifespan,
    )
    app.state.gw = state
    return app


async def _background(state: GatewayState) -> None:
    last_full = time.monotonic()
    while True:
        try:
            await asyncio.sleep(state.cfg.server.residency_refresh_s)
            if time.monotonic() - last_full >= state.cfg.server.discovery_refresh_s:
                await state.router.refresh()
                last_full = time.monotonic()
            else:
                await state.router.refresh_residency()
        except asyncio.CancelledError:
            return
        except Exception as e:  # pragma: no cover
            log.warning("background refresh failed: %s", redact(str(e)))
