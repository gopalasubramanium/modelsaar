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
  A failed pull is withheld until an administrator verifies it. Runtime model tags are mutable.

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
    budget_bytes: int | None = None  # available bytes at preflight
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
        self._starting: set[str] = set()
        self._transfers: dict[str, asyncio.Task] = {}
        raw = router.store.get_meta("pull_quarantine") if router.store else None
        self._quarantine = set(json.loads(raw)) if raw else set()
        self._restore()

    # ------------------------------------------------------------------ #
    async def aclose(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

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
        listed = normalise_digest(listed_digest or "")
        return next((pin for pin in self._pins(backend_id, model) if pin != listed), None)

    def _pins(self, backend_id: str, model: str) -> list[str]:
        pins = set()
        for bid, adapter in self.router.adapters.items():
            if self._store_key(bid) == self._store_key(backend_id):
                entry = adapter.cfg.lifecycle.pull_entry(model)
                if entry and entry.digest:
                    pins.add(normalise_digest(entry.digest))
        return sorted(pins)

    def _store_key(self, backend_id: str) -> str:
        return self.router.adapters[backend_id].base_url.rstrip("/")

    def _model_key(self, backend_id: str, model: str) -> str:
        return f"{self._store_key(backend_id)}\n{model}"

    def quarantined(self, backend_id: str, model: str) -> bool:
        return self._model_key(backend_id, model) in self._quarantine

    def _quarantine_model(self, backend_id: str, model: str, hold: bool) -> None:
        key = self._model_key(backend_id, model)
        if hold:
            self._quarantine.add(key)
        else:
            self._quarantine.discard(key)
        if self.router.store:
            self.router.store.set_meta("pull_quarantine", json.dumps(sorted(self._quarantine)))

    def _guard(self, backend_id: str):  # type: ignore[no-untyped-def]
        adapter = self.router.adapters.get(backend_id)
        if adapter is None:
            raise PullError(f"backend {backend_id!r} not found", 404, "unknown_backend")
        if adapter.cfg.locality != "local" and self.router.cfg.security.local_only_routing:
            raise PullError(f"backend {backend_id!r} is declared {adapter.cfg.locality}; model downloads are refused under security.locality_mode={self.router.cfg.security.locality_mode}", 422, "locality")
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
        store_key = self._store_key(backend_id)
        if store_key in self._starting or any(self._store_key(bid) == store_key for bid in self._tasks):
            raise PullError(f"the runtime for backend {backend_id!r} is already handling a pull", 409, "pull_in_progress")
        self._starting.add(store_key)
        try:
            return await self._start(adapter, lc, entry, backend_id, model, holder)
        finally:
            self._starting.discard(store_key)

    async def _start(self, adapter: Any, lc: Any, entry: PullAllow, backend_id: str, model: str, holder: str) -> tuple[int, dict[str, Any]]:
        listing = await self._listing(adapter)
        pins = self._pins(backend_id, model)
        if len(pins) > 1:
            raise PullError("backend aliases for this runtime require different digests for the same tag", 409, "digest_mismatch")
        pin = pins[0] if pins else None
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
            if self.quarantined(backend_id, model):
                size = listing[model]["size"]
                if entry.size_gb is not None and (size is None or size > entry.size_gb * GB * OVERSIZE_TOLERANCE):
                    raise PullError("the existing model cannot be verified within its declared size", 507, "pull_over_budget")
                self._check_budget(lc, listing, 0)
                self._quarantine_model(backend_id, model, False)
            job.state, job.observed_digest, job.model_present, job.finished_at = "ok", listed, True, now
            job.detail = "already in the runtime's store" + (" at the pinned digest" if pin else " (no digest pinned)") + "; nothing was transferred"
            self.jobs[backend_id] = job
            self._persist(job)
            self._record("pull", f"{backend_id}/{model}", "ok", job.detail)
            await self.router.refresh()
            return 200, job.as_dict()
        job.budget_bytes = self._check_budget(lc, listing, entry.size_gb or 0)
        self._quarantine_model(backend_id, model, True)
        self.jobs[backend_id] = job
        self._persist(job)
        self._tasks[backend_id] = asyncio.create_task(self._run(job, adapter, lc))
        return 202, job.as_dict()

    @staticmethod
    def _check_budget(lc: Any, listing: dict[str, dict[str, Any]], need_gb: float) -> int | None:
        if lc.pull_store_budget_gb is None:
            return None
        if any(m["size"] is None for m in listing.values()):
            raise PullError("the runtime did not report every stored model's size; nothing was transferred", 507, "pull_over_budget")
        used_bytes = sum(m["size"] for m in listing.values())
        used_gb = used_bytes / GB
        if used_gb + need_gb > lc.pull_store_budget_gb:
            raise PullError(f"listed {used_gb:.3f} GB plus {need_gb:.3f} GB exceeds the store budget. Nothing was transferred.", 507, "pull_over_budget")
        return round(lc.pull_store_budget_gb * GB) - used_bytes

    async def _transfer(self, job: PullJob, adapter: Any, stall: float) -> None:
        limit = None if job.declared_gb is None else job.declared_gb * GB * OVERSIZE_TOLERANCE
        if job.budget_bytes is not None:
            limit = min(limit, job.budget_bytes) if limit is not None else job.budget_bytes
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
            if job.cancel_requested:
                raise asyncio.CancelledError
            transfer = asyncio.create_task(self._transfer(job, adapter, lc.pull_stall_timeout_s))
            self._transfers[job.backend] = transfer
            await asyncio.wait_for(transfer, lc.pull_timeout_s)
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
            detail = f"the runtime exceeded declared size_gb={job.declared_gb:g} (+5 %) or the remaining store budget; the transfer was cancelled"
        except AdapterError as e:
            detail = redact(e.message)[:200]
        except Exception as e:  # noqa: BLE001 - a job must always reach a terminal state
            detail = f"internal error: {e.__class__.__name__}"
        finally:
            self._transfers.pop(job.backend, None)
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
            elif job.declared_gb is not None and (entry["size"] is None or entry["size"] > job.declared_gb * GB * OVERSIZE_TOLERANCE):
                state, detail = "over_size", "the installed model size could not be verified within the declaration"
            elif job.budget_bytes is not None and entry["size"] > job.budget_bytes:
                state, detail = "over_size", "the installed model exceeds the store budget"
            elif job.pinned_digest is not None and job.observed_digest != job.pinned_digest:
                state = "digest_mismatch"
                detail = f"listed digest {job.observed_digest[:12]}… is not the pinned {job.pinned_digest[:12]}…; never registered for routing"
            else:
                state = "ok"
                detail = "listed at the pinned digest" if job.pinned_digest else "listed; no digest was pinned for this name"
        if state == "ok":
            self._quarantine_model(job.backend, job.model, False)
        elif entry is not None:
            # Ollama deletes by mutable name, without a conditional digest. Another writer could
            # have installed it between observations, so failed transfers stay out of discovery.
            job.removed = False
            detail += "; withheld from routing; inspect the model on the runtime before accepting it"
        elif state != "ok" and listing is not None:
            detail += "; the runtime does not list the model (partially downloaded layers, if any, are the runtime's to resume or discard)"
        try:
            await self.router.refresh()
        except Exception:  # noqa: BLE001 - preserve the verified store outcome when discovery is unavailable
            detail += "; discovery could not refresh"
        job.state, job.detail, job.finished_at = state, detail.strip("; "), time.time()
        self._persist(job)
        self._tasks.pop(job.backend, None)
        self._record("pull", f"{job.backend}/{job.model}", state, job.detail)

    async def cancel(self, backend_id: str) -> dict[str, Any]:
        self._guard(backend_id)
        job = self.jobs.get(backend_id)
        if job is None:
            raise PullError(f"backend {backend_id!r} has no pull to cancel", 404, "no_pull")
        task = self._tasks.get(backend_id)
        if job.state in RUNNING and task is not None:
            job.cancel_requested = True
            transfer = self._transfers.get(backend_id)
            if transfer is not None:
                transfer.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), 90)
            except asyncio.TimeoutError:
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
