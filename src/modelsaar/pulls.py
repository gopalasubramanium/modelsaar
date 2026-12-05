"""Opt-in model downloads (``backends[].lifecycle.allow_pull``; docs/lifecycle.md).

Off by default and a separate switch from automatic eviction. What it is:

* An administrator asks one backend's runtime to download one model that the operator named on that
  backend's ``pull_allowlist``. Nothing else can start a download — in particular no inference request,
  no alias, no probe and no evaluation.
* The runtime downloads from its own registry. The gateway sends the model's name to the runtime and reads
  status objects back; it never fetches model data, never contacts a registry and never sets ``insecure``.
* Bounds: an exact-name allowlist; an optional store budget checked against the sizes the runtime lists
  *before* any transfer; the declared size enforced while the transfer runs; an overall and a stall
  timeout; one pull per backend at a time; cancellable.
* A pinned digest is enforced where it matters: at discovery (``withheld``). A listed model whose digest
  differs from its pin is never registered for routing — whoever put it there and whenever it appears.
  If this gateway's own pull created it, the gateway also removes it from the runtime's store.

What the gateway cannot do, and says so: it cannot see or remove partially downloaded layers (the runtime
has no documented interface for that; Ollama documents that a later pull resumes from them), and it does
not know the free space on the runtime's disk — the budget is arithmetic on listed and declared sizes.

A pull that was running when the gateway stopped is reported as ``interrupted`` after the restart; asking
for the pull again resumes it, cancelling it clears the record.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from .adapters.base import AdapterError
from .config import PullAllow, normalise_digest
from .security import redact

if TYPE_CHECKING:
    from .routing.router import Router

GB = 1e9
OVERSIZE_TOLERANCE = 1.05  # a transfer may exceed its declared size by 5 % (rounding of the declaration)
RUNNING = ("running", "verifying")


class PullError(Exception):
    def __init__(self, message: str, status: int = 409, code: str = "pull_refused") -> None:
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


class _Oversize(Exception):
    pass


@dataclass
class PullJob:
    id: str
    backend: str
    model: str
    holder: str
    state: str  # running | verifying | ok | failed | cancelled | digest_mismatch | over_size | interrupted
    started_at: float
    updated_at: float
    finished_at: float | None = None
    pinned_digest: str | None = None
    declared_gb: float | None = None
    status: str = ""  # the runtime's last status message
    layers: dict[str, list[int]] = field(default_factory=dict)  # layer digest -> [total, completed] bytes
    observed_digest: str | None = None
    model_present: bool | None = None  # what the runtime's listing said when the job ended (None = unknown)
    removed: bool | None = None  # whether the gateway removed what this pull created
    detail: str = ""
    cancel_requested: bool = False

    def as_dict(self) -> dict[str, Any]:
        total = sum(v[0] for v in self.layers.values())
        done = sum(min(v[1], v[0]) for v in self.layers.values())
        d = asdict(self)
        d.pop("layers")
        d.pop("cancel_requested")
        d.update(bytes_total_reported=total, bytes_completed=done, layers=len(self.layers), pinned=self.pinned_digest is not None)
        return d


class PullManager:
    def __init__(self, router: Router, record: Callable[[str, str, str, str], dict[str, Any]]) -> None:
        self.router = router
        self._record = record
        self.jobs: dict[str, PullJob] = {}  # the latest job per backend
        self._tasks: dict[str, asyncio.Task] = {}
        self.withheld: dict[str, dict[str, str]] = {}  # deployment id -> {listed, pinned}; rebuilt at each discovery
        self._restore()

    # ------------------------------------------------------------------ #
    def _persist(self, job: PullJob) -> None:
        job.updated_at = time.time()
        store = self.router.store
        if store is not None:
            store.set_meta(f"pull:{job.backend}", json.dumps({**asdict(job), "layers": {}}))

    def _restore(self) -> None:
        store = self.router.store
        if store is None:
            return
        for bid in self.router.adapters:
            raw = store.get_meta(f"pull:{bid}")
            if not raw:
                continue
            try:
                job = PullJob(**json.loads(raw))
            except (ValueError, TypeError):
                continue
            if job.state in RUNNING:
                # The gateway stopped while this pull ran. Whether the runtime went on is not known here.
                job.state, job.model_present = "interrupted", None
                job.detail = "the gateway restarted during this pull; ask for the pull again to resume it, or cancel it"
                job.finished_at = time.time()
                self._persist(job)
            self.jobs[bid] = job

    # ------------------------------------------------------------------ #
    def pin_violation(self, backend_id: str, model: str, listed_digest: str) -> str | None:
        """The pinned digest when ``model`` is pinned on this backend and listed at another one, else None.
        Called by discovery for every listed model: a pinned name is routable only at its pinned digest."""
        a = self.router.adapters.get(backend_id)
        entry = a.cfg.lifecycle.pull_entry(model) if a is not None else None
        if entry is None or entry.digest is None:
            return None
        pin = normalise_digest(entry.digest)
        return pin if normalise_digest(listed_digest or "") != pin else None

    def _guard(self, backend_id: str):  # type: ignore[no-untyped-def]
        adapter = self.router.adapters.get(backend_id)
        if adapter is None:
            raise PullError(f"backend {backend_id!r} not found", 404, "unknown_backend")
        lc = adapter.cfg.lifecycle
        if not lc.managed:
            raise PullError(f"backend {backend_id!r} is not managed (`lifecycle.managed: true`; docs/lifecycle.md)", 403, "backend_not_managed")
        if not lc.allow_pull:
            raise PullError(f"model downloads are not enabled on backend {backend_id!r} (`lifecycle.allow_pull: true` and a `pull_allowlist`; docs/lifecycle.md)", 403, "pull_not_enabled")
        if "pull" not in adapter.lifecycle_operations():
            raise PullError(f"the {adapter.cfg.type} path of backend {backend_id!r} cannot download models", 501, "lifecycle_unsupported")
        return adapter, lc

    async def _listing(self, adapter: Any) -> dict[str, dict[str, Any]]:
        try:
            return await adapter.list_store()
        except AdapterError as e:
            raise PullError(f"cannot read the runtime's model list: {redact(e.message)}", 502, "lifecycle_failed") from e

    async def start(self, backend_id: str, model: str, holder: str = "admin") -> tuple[int, dict[str, Any]]:
        """Validate and start a pull. Returns (HTTP status, job): 202 for a started transfer, 200 when the
        model is already there. Every refusal happens before anything is sent to the runtime's pull API."""
        adapter, lc = self._guard(backend_id)
        entry: PullAllow | None = lc.pull_entry(model)
        if entry is None:
            raise PullError(f"{model!r} is not on backends[{backend_id}].lifecycle.pull_allowlist (exact names with their tag)", 403, "pull_not_allowed")
        current = self.jobs.get(backend_id)
        if current is not None and current.state in RUNNING:
            raise PullError(f"backend {backend_id!r} is already pulling {current.model!r} (one pull per backend; cancel it or wait)", 409, "pull_in_progress")
        listing = await self._listing(adapter)
        pin = normalise_digest(entry.digest) if entry.digest else None
        now = time.time()
        job = PullJob("pull_" + uuid.uuid4().hex[:12], backend_id, model, holder[:64], "running", now, now, pinned_digest=pin, declared_gb=entry.size_gb)
        if model in listing:
            listed = normalise_digest(listing[model]["digest"])
            if pin is not None and listed != pin:
                # Present at another digest. Not created by this request, so nothing is removed; discovery
                # already withholds it from routing. Replacing an existing model is the operator's action.
                raise PullError(
                    f"{model!r} is already in the runtime's store at digest {listed[:12]}…, not the pinned {pin[:12]}…; it is withheld from routing. "
                    "Remove it on the runtime's host (the gateway does not replace an existing model), then pull again.",
                    409, "digest_mismatch",
                )  # fmt: skip
            job.state, job.observed_digest, job.model_present, job.finished_at = "ok", listed, True, now
            job.detail = "already in the runtime's store" + (" at the pinned digest" if pin else " (no digest pinned)") + "; nothing was transferred"
            self.jobs[backend_id] = job
            self._persist(job)
            self._record("pull", f"{backend_id}/{model}", "ok", job.detail)
            await self.router.refresh()
            return 200, job.as_dict()
        if lc.pull_store_budget_gb is not None:
            used = sum((m["size"] or 0) for m in listing.values()) / GB
            need = entry.size_gb or 0.0
            if used + need > lc.pull_store_budget_gb:
                why = (
                    f"the runtime lists {used:.2f} GB of models and {model!r} is declared at {need:.2f} GB; together they exceed "
                    f"lifecycle.pull_store_budget_gb={lc.pull_store_budget_gb:g}. Nothing was transferred."
                )
                self._record("pull", f"{backend_id}/{model}", "refused", why)
                raise PullError(why, 507, "pull_over_budget")
        self.jobs[backend_id] = job
        self._persist(job)
        self._tasks[backend_id] = asyncio.create_task(self._run(job, adapter, lc))
        return 202, job.as_dict()

    async def _transfer(self, job: PullJob, adapter: Any, stall: float) -> None:
        limit = None if job.declared_gb is None else job.declared_gb * GB * OVERSIZE_TOLERANCE
        last_saved = 0.0
        success = False
        # aclosing: leaving this block for any reason (cancel, oversize, timeout) closes the connection to
        # the runtime right away, which is what cancels the pull there — not whenever the generator is collected.
        async with contextlib.aclosing(adapter.pull_model(job.model, stall)) as events:
            async for ev in events:
                if ev.get("error"):
                    raise AdapterError(f"the runtime refused or failed the pull: {str(ev['error'])[:200]}")
                job.status = str(ev.get("status") or "")[:120]
                digest, total, completed = ev.get("digest"), ev.get("total"), ev.get("completed")
                if isinstance(digest, str) and isinstance(total, int) and not isinstance(total, bool) and total >= 0:
                    job.layers[digest[:80]] = [total, completed if isinstance(completed, int) and not isinstance(completed, bool) else 0]
                    if len(job.layers) > 4096:
                        raise AdapterError("the runtime reported an implausible number of layers")
                    if limit is not None and sum(v[0] for v in job.layers.values()) > limit:
                        raise _Oversize
                if job.status == "success":
                    success = True
                if time.monotonic() - last_saved > 5:
                    last_saved = time.monotonic()
                    self._persist(job)
        if not success:
            raise AdapterError("the runtime ended the pull without reporting success")

    async def _run(self, job: PullJob, adapter: Any, lc: Any) -> None:
        outcome, detail = "failed", ""
        try:
            await asyncio.wait_for(self._transfer(job, adapter, lc.pull_stall_timeout_s), lc.pull_timeout_s)
            outcome = "transferred"
        except asyncio.CancelledError:
            if not job.cancel_requested:
                raise  # the gateway is stopping: the persisted record stays "running" and reads "interrupted" after a restart
            task = asyncio.current_task()
            if task is not None and hasattr(task, "uncancel"):
                task.uncancel()
            outcome, detail = "cancelled", "cancelled by the operator"
        except asyncio.TimeoutError:
            detail = f"not finished within lifecycle.pull_timeout_s={lc.pull_timeout_s:g}; the transfer was cancelled"
        except _Oversize:
            outcome = "over_size"
            detail = f"the runtime reported more than the declared size_gb={job.declared_gb:g} (+5 %); the transfer was cancelled"
        except AdapterError as e:
            detail = redact(e.message)[:200]
        except Exception as e:  # noqa: BLE001 - a job must always reach a terminal state
            detail = f"internal error: {e.__class__.__name__}"
        await self._finish(job, adapter, outcome, detail)

    async def _finish(self, job: PullJob, adapter: Any, outcome: str, detail: str) -> None:
        """Decide the job's terminal state from the runtime's own listing — never from the transfer alone."""
        job.state = "verifying"
        self._persist(job)
        try:
            listing: dict[str, dict[str, Any]] | None = await adapter.list_store()
        except AdapterError as e:
            listing = None
            detail = (detail + "; " if detail else "") + f"the runtime's model list could not be read afterwards ({redact(e.message)[:120]})"
        entry = listing.get(job.model) if listing is not None else None
        job.model_present = None if listing is None else entry is not None
        job.observed_digest = normalise_digest(entry["digest"]) if entry else None
        state = outcome
        if outcome == "transferred":
            if listing is None:
                state = "failed"
            elif entry is None:
                state, detail = "failed", "the runtime reported success but does not list the model"
            elif job.pinned_digest is not None and job.observed_digest != job.pinned_digest:
                state = "digest_mismatch"
                detail = f"listed digest {job.observed_digest[:12]}… is not the pinned {job.pinned_digest[:12]}…; never registered for routing"
            else:
                state = "ok"
                detail = "listed at the pinned digest" if job.pinned_digest else "listed; no digest was pinned for this name"
        if state != "ok" and entry is not None:
            # The model is in the store although this pull did not end well (a mismatch, an oversize or a
            # cancel that came after the last layer). It was absent when the pull started, so it is this
            # pull's own result: remove it and confirm with the listing.
            try:
                await adapter.delete_model(job.model)
                after = await adapter.list_store()
                job.removed = job.model not in after
                job.model_present = not job.removed
            except AdapterError as e:
                job.removed = False
                detail += f"; it could not be removed ({redact(e.message)[:120]})"
            detail += "; removed from the runtime's store" if job.removed else "; still in the runtime's store"
        elif state != "ok" and listing is not None:
            detail += "; the runtime does not list the model (partially downloaded layers, if any, are the runtime's to resume or discard)"
        job.state, job.detail, job.finished_at = state, detail.strip("; "), time.time()
        self._persist(job)
        self._tasks.pop(job.backend, None)
        self._record("pull", f"{job.backend}/{job.model}", "ok" if state == "ok" else state, job.detail)
        try:
            await self.router.refresh()  # the new model appears (or a removed one disappears) in discovery
        except Exception:  # noqa: BLE001 - discovery has its own error reporting
            pass

    async def cancel(self, backend_id: str) -> dict[str, Any]:
        self._guard(backend_id)
        job = self.jobs.get(backend_id)
        if job is None:
            raise PullError(f"backend {backend_id!r} has no pull to cancel", 404, "no_pull")
        task = self._tasks.get(backend_id)
        if job.state in RUNNING and task is not None:
            job.cancel_requested = True
            task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), 90)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):  # noqa: BLE001 - report what the job says
                pass
            return job.as_dict()
        if job.state == "interrupted":
            adapter = self.router.adapters[backend_id]
            await self._finish(job, adapter, "cancelled", "cancelled by the operator after a gateway restart")
            return job.as_dict()
        raise PullError(f"the last pull on backend {backend_id!r} already ended ({job.state})", 409, "pull_not_running")

    def status(self, backend_id: str) -> dict[str, Any] | None:
        a = self.router.adapters[backend_id]
        lc = a.cfg.lifecycle
        if not lc.allow_pull:
            return None
        job = self.jobs.get(backend_id)
        return {
            "allowlist": [{"model": e.model, "pinned": e.digest is not None, "size_gb": e.size_gb} for e in lc.pull_allowlist],
            "store_budget_gb": lc.pull_store_budget_gb,
            "job": job.as_dict() if job else None,
            "withheld": {k: v for k, v in self.withheld.items() if k.startswith(backend_id + "/")},
        }
