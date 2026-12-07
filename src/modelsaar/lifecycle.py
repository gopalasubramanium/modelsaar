"""Managed model lifecycle — opt-in, explicit, lease- and lock-guarded.

Default behaviour is unchanged: the gateway cooperates with user-managed inference servers and
never loads or unloads anything. Only a backend that declares ``lifecycle.managed: true`` can be
asked — by an administrator, through ``/admin/lifecycle/*`` or ``modelsaar lifecycle`` — to load or
unload one of its models. There is no model download. Automatic eviction exists only as a second
opt-in (``lifecycle.auto_evict``): to make room in a pool's memory budget for a request about to be
dispatched, idle models are unloaded through the same guarded ``unload`` an administrator would call.

Safety rules:

* **Locks.** One operation at a time per deployment (``asyncio.Lock``); a second load/unload for the
  same deployment waits for the first instead of racing it.
* **Leases.** A deployment with an in-flight or uncertain reservation (an implicit lease held by the
  admission layer) or with an unexpired explicit lease is never unloaded: the request is refused with
  ``409``. There is no force option.
* **No race with dispatch.** While an unload is deciding and executing, the deployment is *draining*:
  the admission layer admits no new request for it, so a dispatch cannot slip in between the busy
  check and the runtime call.
* **Budgets.** A load goes through the same atomic admission (slots and pool memory budget) as an
  inference request; a load that does not fit is refused — unless the backend opted into
  ``auto_evict``, in which case idle models may be unloaded first (below).
* **Eviction (opt-in).** Victims are chosen among models that are resident in the same pool, belong
  to a backend that itself opted in, have no in-flight or uncertain reservation, no explicit lease and
  no lifecycle operation in progress, and have been idle for ``evict_min_idle_s``; least recently
  used first; at most ``max_evictions_per_request``; only if the plan frees enough. Each eviction is
  the ordinary ``unload`` (same refusals), confirmed by the runtime's residency listing before the
  memory counts as free. Resident models the registry does not know are never touched.

**One physical model, several names.** Two ``backends[]`` entries can point at the same server, so the
same resident model can be known as ``a/m`` and ``b/m``. Everything above is decided per *physical*
model (endpoint + model name), never per name: a reservation, an uncertain hold, a queued request, a
lease or a running lifecycle operation on any alias protects the model; all aliases drain together;
and a model is evicted only if every alias's backend opted in.

**Unloaded means the runtime says so.** The answer to the unload call is not evidence. After it, the
runtime's residency listing is read again; only a listing taken after the call, from every backend
that knows the model, with the model absent, confirms the unload. A failed, missing or still-listing
observation leaves the model counted against its pool — unconfirmed memory is never credited as free.

What a lease is not: it cannot stop the runtime's own keep-alive expiry, another client talking to
the runtime directly, or the operating system. The backend stays authoritative for what is loaded;
residency is re-observed after every operation.
"""

from __future__ import annotations

import asyncio
import math
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .adapters.base import AdapterError
from .adapters.ollama import OllamaAdapter
from .pulls import PullManager
from .registry import Deployment
from .routing.admission import AdmissionRejected
from .security import redact

if TYPE_CHECKING:
    from .routing.router import Router


class LifecycleError(Exception):
    def __init__(self, message: str, status: int = 409, code: str = "lifecycle_refused") -> None:
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


@dataclass
class Lease:
    id: str
    deployment: str
    holder: str
    created_at: float
    expires_at: float

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "deployment": self.deployment, "holder": self.holder, "expires_in_s": round(max(0.0, self.expires_at - time.time()), 1)}


# How long the fresh residency listing before a keep_alive refresh may take (seconds); past it, the refresh is
# skipped. Bounded because it runs under the model's lifecycle lock.
KEEP_ALIVE_RESIDENCY_TIMEOUT_S = 10.0


class LifecycleManager:
    def __init__(self, router: Router) -> None:
        self.router = router
        self._locks: dict[str, asyncio.Lock] = {}
        self._leases: dict[str, Lease] = {}
        self.history: deque[dict[str, Any]] = deque(maxlen=50)
        self._evict_lock = asyncio.Lock()
        self._place_lock = asyncio.Lock()
        # Opt-in model downloads (lifecycle.allow_pull): their own module, the same history.
        self.pulls = PullManager(router, self._record)
        # WO 3.1 keep_alive refreshes: outcome codes and deployment ids only (no request or answer text).
        self.keep_alive_counts: dict[str, int] = {}
        self.keep_alive_history: deque[dict[str, Any]] = deque(maxlen=50)
        if any(a.cfg.lifecycle.auto_evict for a in router.adapters.values()):
            router.admission.eviction_plan = lambda dep: [d.id for d in self._eviction_plan(dep) or []] or None
            router.admission.make_room = self.make_room
        # Operator keep_alive after chat (WO 3.1): every refresh goes through the guard below.
        for a in router.adapters.values():
            if isinstance(a, OllamaAdapter):
                a.keep_alive_runner = self.keep_alive_after_chat

    # ------------------------------------------------------------------ #
    def _cfg(self, dep: Deployment):  # type: ignore[no-untyped-def]
        a = self.router.adapters.get(dep.backend_id)
        return a.cfg.lifecycle if a is not None else None

    def _dep(self, dep_id: str, op: str) -> Deployment:
        dep = self.router.registry.get(dep_id)
        if dep is None:
            raise LifecycleError(f"deployment {dep_id!r} not found", 404, "unknown_deployment")
        lc = self._cfg(dep)
        if lc is None or not lc.managed:
            raise LifecycleError(
                f"backend {dep.backend_id!r} is not managed: the gateway never loads or unloads models on a backend "
                "without `lifecycle.managed: true` (docs/lifecycle.md)",
                403,
                "backend_not_managed",
            )
        adapter = self.router.adapters[dep.backend_id]
        if op not in adapter.lifecycle_operations():
            raise LifecycleError(
                f"the {dep.backend_type} path of backend {dep.backend_id!r} cannot {op} a model "
                f"(supported here: {sorted(adapter.lifecycle_operations()) or 'nothing'})",
                501,
                "lifecycle_unsupported",
            )
        return dep

    @staticmethod
    def _physical(dep: Deployment) -> tuple[str, str]:
        """The runtime's own identity of a model: the server it lives on and its name there (the same key
        the pool memory accounting counts once)."""
        return (dep.endpoint or dep.backend_id, dep.model)

    def _aliases(self, dep: Deployment) -> list[Deployment]:
        """Every registry deployment that is the same physical model as ``dep`` (``dep`` included)."""
        key = self._physical(dep)
        out = [d for d in self.router.registry.all() if self._physical(d) == key]
        return out if any(d.id == dep.id for d in out) else [dep, *out]

    def _lock_for(self, dep: Deployment) -> asyncio.Lock:
        return self._locks.setdefault("|".join(self._physical(dep)), asyncio.Lock())

    def _protection(self, dep: Deployment) -> str | None:
        """Why the physical model behind ``dep`` must not be unloaded right now, looking at every alias;
        None when nothing protects it."""
        adm = self.router.admission
        for d in self._aliases(dep):
            busy = adm.holders(d)
            if busy:
                return f"{d.id} has {busy} in-flight or uncertain reservation(s)"
            if adm.waiting(d):
                return f"{adm.waiting(d)} request(s) are queued for {d.id}"
            leases = self._live_leases(d.id)
            if leases:
                return f"{d.id} is held by {len(leases)} lease(s) ({', '.join(x.id for x in leases)})"
        return None

    async def _confirm_absent(self, aliases: list[Deployment], since: float) -> tuple[bool, str]:
        """Re-read residency and decide whether the runtime itself shows the model gone. Confirmation needs,
        for every backend that knows the model: a runtime that reports residency, a *successful* listing
        taken after ``since``, and the model absent from it."""
        await self.router.refresh_residency()
        for d in aliases:
            a = self.router.adapters.get(d.backend_id)
            if a is None or not getattr(a, "reports_residency", False):
                return False, f"backend {d.backend_id} cannot report what is resident"
            if a.last_residency_observation_ok is not True or a.last_residency_observed_at is None or a.last_residency_observed_at < since:
                return False, f"no successful residency listing from backend {d.backend_id} after the unload"
            if d.model in (a.last_loaded or {}):
                return False, f"backend {d.backend_id} still lists {d.model} as resident"
        return True, ""

    def _live_leases(self, dep_id: str | None = None) -> list[Lease]:
        now = time.time()
        for k in [k for k, v in self._leases.items() if v.expires_at <= now]:
            self._leases.pop(k, None)
        return [v for v in self._leases.values() if dep_id is None or v.deployment == dep_id]

    async def keep_alive_after_chat(self, dep: Deployment, configured_s: int, send: Callable[[int], Awaitable[None]]) -> str:
        """Refresh the operator keep_alive after a chat answer (WO 3.1), only where that cannot load a model
        outside the gateway's control. Returns a fixed outcome code, also kept in ``keep_alive_refresh``.

        In order, each check skipping the refresh when it fails:

        * the backend is managed (``lifecycle.managed: true``; the config already refuses ``keep_alive_s``
          elsewhere, this is the runtime check);
        * no load or unload holds the physical model's lock, and no name of the model is draining;
        * under that lock (taken without waiting, right after the check, so an unload cannot start meanwhile):
          a fresh residency listing from the runtime, read now, shows the model resident;
        * a reservation is available at once (``Admission.try_acquire``): no queueing, no eviction, inside the
          pool's slots and memory budget.

        Only then is the call sent, under the lock and the reservation; the reservation is released afterwards
        without touching the least-recently-used time. The value sent is the larger of the configured seconds
        and the longest remaining lease on any alias, so a lease is never shortened."""
        outcome = await self._keep_alive_refresh(dep, configured_s, send)
        self.keep_alive_counts[outcome] = self.keep_alive_counts.get(outcome, 0) + 1
        self.keep_alive_history.append({"at": time.time(), "deployment": dep.id, "outcome": outcome})
        return outcome

    async def _keep_alive_refresh(self, dep: Deployment, configured_s: int, send: Callable[[int], Awaitable[None]]) -> str:
        adapter = self.router.adapters.get(dep.backend_id)
        lc = self._cfg(dep)
        if adapter is None or lc is None or not lc.managed:
            return "skipped_unmanaged"
        adm = self.router.admission
        lock = self._lock_for(dep)
        aliases = self._aliases(dep)
        if lock.locked():
            return "skipped_lifecycle_operation"
        if any(d.id in adm.draining for d in aliases):
            return "skipped_draining"
        async with lock:
            try:
                loaded = await asyncio.wait_for(adapter.loaded_models(), KEEP_ALIVE_RESIDENCY_TIMEOUT_S)
            except asyncio.TimeoutError:
                loaded = None
            if loaded is None:
                return "skipped_residency_unknown"
            if dep.model not in loaded:
                return "skipped_not_resident"
            if any(d.id in adm.draining for d in aliases):
                return "skipped_draining"
            reservation, why = adm.try_acquire(dep)
            if reservation is None:
                return f"skipped_{why}"
            try:
                now = time.time()
                remaining = [lease.expires_at - now for d in aliases for lease in self._live_leases(d.id)]
                seconds = max([int(configured_s), *(math.ceil(r) for r in remaining)])
                try:
                    await send(seconds)
                except AdapterError as e:
                    return f"failed_{e.kind}"
            finally:
                await reservation.release(record_use=False)
        return "sent" if seconds == configured_s else "sent_lease"

    def _record(self, op: str, dep_id: str, outcome: str, detail: str = "") -> dict[str, Any]:
        rec = {"at": time.time(), "operation": op, "deployment": dep_id, "outcome": outcome, "detail": redact(detail)[:200]}
        self.history.append(rec)
        return rec

    # ------------------------------------------------------------------ #
    async def place(self, dep_id: str, hold_s: float | None = None) -> dict[str, Any]:
        """Load a verified replica that fits a configured worker's current memory budget."""
        workers = self.router.cfg.routing.cluster_workers
        if not workers:
            raise LifecycleError("configure routing.cluster_workers for placement", 403, "cluster_disabled")
        source = self.router.registry.get(dep_id)
        if source is None or source.backend_id not in workers or not source.enabled or not source.identity:
            raise LifecycleError("choose an enabled deployment with a verified identity on a cluster worker", 422, "placement_source")
        if self._place_lock.locked():
            raise LifecycleError("another placement request is in progress", 503, "placement_busy")
        async with self._place_lock:
            await self.router.refresh_residency()
            adm = self.router.admission
            choices = []
            blocked = {}
            for dep in self.router.registry.all():
                if dep.backend_id not in workers or dep.identity != source.identity or dep.role != source.role:
                    continue
                adapter = self.router.adapters[dep.backend_id]
                memory = adm.memory_view(dep)
                if not dep.enabled or not dep.healthy:
                    why = "unhealthy or disabled"
                elif self.router.cfg.security.locality_mode == "local_only" and dep.locality != "local":
                    why = "outside the local-only policy"
                elif not adapter.cfg.lifecycle.managed or "load" not in adapter.lifecycle_operations():
                    why = "managed loading is unavailable"
                elif hold_s is not None and hold_s > adapter.cfg.lifecycle.max_lease_s:
                    why = "requested hold exceeds this backend's lease limit"
                elif getattr(adapter, "reports_residency", False) and adapter.last_residency_observation_ok is not True:
                    why = "current residency could not be read"
                elif not memory or memory["unknown"] or not memory["fits"]:
                    why = "insufficient or unknown pool memory"
                else:
                    why = adm.feasibility(dep)
                if why:
                    blocked[dep.id] = why
                    continue
                spare = memory["memory_gb"] - memory["estimated_gb"] - memory["margin_gb"]
                rank = (not dep.loaded, adm.occupancy(dep), -spare, dep.id)
                choices.append((rank, dep, memory))
            if not choices:
                detail = "; ".join(f"{key}: {value}" for key, value in sorted(blocked.items()))
                raise LifecycleError(f"no worker can accept this placement: {detail}", 422, "no_eligible_worker")
            _, chosen, memory = min(choices, key=lambda x: x[0])
            # Admission rechecks pool capacity under its locks. Once load is submitted, its loss
            # or timeout can mean that the runtime loaded it; do not send a second load elsewhere.
            fingerprint = chosen.fingerprint
            started = time.monotonic()
            result = await self.load(chosen.id, hold_s, "cluster placement", expected_fingerprint=fingerprint)
            current = self.router.registry.get(chosen.id)
            runtime = self.router.adapters[chosen.backend_id]
            confirmed = bool(current and current.fingerprint == fingerprint and current.healthy and current.loaded
                             and runtime.last_residency_observation_ok and (runtime.last_residency_observed_at or 0) >= started)
            return {**result, "loaded_observed": confirmed, "placement_state": "resident" if confirmed else "unconfirmed",
                    "requested_deployment": dep_id, "identity": source.identity, "worker": chosen.backend_id,
                    "pool": memory["pool"], "projected_gb": memory["estimated_gb"], "budget_gb": memory["memory_gb"],
                    "margin_gb": memory["margin_gb"], "excluded": blocked}

    async def load(self, dep_id: str, hold_s: float | None = None, holder: str = "admin", *, expected_fingerprint: str | None = None) -> dict[str, Any]:
        dep = self._dep(dep_id, "load")
        lc = self._cfg(dep)
        if not dep.healthy or not dep.enabled:
            raise LifecycleError(f"{dep_id} is not a healthy, enabled deployment", 422, "not_loadable")
        if hold_s is not None and not (0 < hold_s <= lc.max_lease_s):
            raise LifecycleError(f"hold_s must be within (0, {lc.max_lease_s:g}] for this backend (lifecycle.max_lease_s)", 400, "invalid_request_error")
        lock = self._lock_for(dep)
        async with lock:
            try:
                # Same atomic admission as an inference request: slots and the pool's memory budget.
                reservation = await self.router.admission.acquire(dep, timeout=None)
            except AdmissionRejected as e:
                self._record("load", dep_id, "refused", e.message)
                raise LifecycleError(f"load refused by admission: {e.message}", e.status, "admission_rejected") from e
            if expected_fingerprint is not None:
                current = self.router.registry.get(dep_id)
                if (current is None or current.fingerprint != expected_fingerprint or not current.healthy or not current.enabled
                        or (self.router.cfg.security.locality_mode == "local_only" and current.locality != "local")):
                    await reservation.release(submitted=False)
                    raise LifecycleError("worker identity, policy or availability changed before loading", 409, "placement_changed")
            keep_alive = lc.keep_alive_s
            if hold_s is not None:
                keep_alive = max(int(hold_s), keep_alive or 0)
            adapter = self.router.adapters[dep.backend_id]
            t0 = time.monotonic()
            try:
                await adapter.load_model(dep, keep_alive, lc.load_timeout_s)
            except asyncio.CancelledError:
                await reservation.mark_uncertain()
                raise
            except AdapterError as e:
                if e.kind == "timeout":
                    await reservation.mark_uncertain()  # the runtime may still be loading
                else:
                    await reservation.release(submitted=e.kind != "connect")
                self._record("load", dep_id, "failed", e.message)
                raise LifecycleError(f"load failed: {redact(e.message)}", 502, "lifecycle_failed") from e
            await reservation.release()
            lease = None
            if hold_s is not None:
                lease = Lease("lease_" + uuid.uuid4().hex[:12], dep_id, holder, time.time(), time.time() + hold_s)
                self._leases[lease.id] = lease
            await self.router.refresh_residency()
            rec = self._record("load", dep_id, "ok", f"{(time.monotonic() - t0) * 1000:.0f}ms keep_alive={keep_alive}")
            now = self.router.registry.get(dep_id)
            return {**rec, "loaded_observed": bool(now and now.loaded), "keep_alive_s": keep_alive, "lease": lease.as_dict() if lease else None}

    async def unload(self, dep_id: str) -> dict[str, Any]:
        dep = self._dep(dep_id, "unload")
        lc = self._cfg(dep)
        adm = self.router.admission
        aliases = self._aliases(dep)
        ids = [d.id for d in aliases]
        async with self._lock_for(dep):
            # Every name of this physical model drains in one step (no await in between): from here on no
            # dispatch can be admitted for it under any name.
            adm.draining.update(ids)
            try:
                why = self._protection(dep)
                if why:
                    self._record("unload", dep_id, "refused", why)
                    code = "deployment_leased" if "lease" in why else "deployment_busy"
                    raise LifecycleError(
                        f"{dep_id} is not unloaded: {why}. An active or leased model is never unloaded, under any of its names "
                        "(retry when it is idle; uncertain holds expire after admission.uncertain_hold_s; release leases first)",
                        409,
                        code,
                    )
                adapter = self.router.adapters[dep.backend_id]
                t_call = time.monotonic()
                try:
                    await adapter.unload_model(dep, lc.load_timeout_s)
                except AdapterError as e:
                    self._record("unload", dep_id, "failed", e.message)
                    raise LifecycleError(f"unload failed: {redact(e.message)}", 502, "lifecycle_failed") from e
                # The call's answer is not evidence. Only the runtime's own listing, taken afterwards, is.
                confirmed, doubt = await self._confirm_absent(aliases, t_call)
                for d in aliases:
                    if confirmed:
                        adm.forget_resident(d)
                    else:
                        adm.assume_resident(d)  # unconfirmed memory is never credited as free
            finally:
                adm.draining.difference_update(ids)
            now = self.router.registry.get(dep_id)
            rec = self._record("unload", dep_id, "ok" if confirmed else "unconfirmed", "" if confirmed else doubt)
            return {**rec, "loaded_observed": bool(now and now.loaded), "absence_confirmed": confirmed, "aliases": [x for x in ids if x != dep_id]}

    # ------------------------------------------------------------------ #
    # Opt-in automatic eviction
    # ------------------------------------------------------------------ #
    def _evictable(self, d: Deployment, now: float) -> bool:
        """Whether the *physical* model behind ``d`` may be evicted: every alias's backend opted in and can
        unload, and nothing protects the model under any of its names."""
        adm = self.router.admission
        for x in self._aliases(d):
            a = self.router.adapters.get(x.backend_id)
            if a is None or not a.cfg.lifecycle.managed or not a.cfg.lifecycle.auto_evict or "unload" not in a.lifecycle_operations():
                return False  # one name on a backend that did not opt in protects the model
            if x.id in adm.draining:
                return False
            last = adm.last_used.get(x.id)
            if last is not None and now - last < a.cfg.lifecycle.evict_min_idle_s:
                return False
        if self._protection(d) is not None:
            return False  # in flight, uncertain, queued for, or leased - under any alias
        return not self._lock_for(d).locked()  # no load or unload of it in progress

    def _eviction_plan(self, dep: Deployment) -> list[Deployment] | None:
        """The idle models to unload so that ``dep`` fits its pool's memory budget: least recently used
        first, as few as needed, at most ``max_evictions_per_request``. ``[]`` when it already fits; None
        when eviction is not enabled for ``dep``'s backend or no admissible set frees enough (an unknown
        figure under ``unknown_memory_policy: reject`` is not something eviction can fix). One entry per
        physical model: the alias that carries its figure in the pool's count."""
        a = self.router.adapters.get(dep.backend_id)
        if a is None or not a.cfg.lifecycle.managed or not a.cfg.lifecycle.auto_evict:
            return None
        adm = self.router.admission
        view = adm.memory_view(dep)
        if view is None or view["fits"]:
            return []
        if view["unknown"] and view["policy_unknown"] == "reject":
            return None
        need = view["estimated_gb"] + view["margin_gb"] - view["memory_gb"]
        now = time.monotonic()
        members = {d.id: d for d in adm.pool_members(dep.resource_pool or "")}
        cands = []
        for did, src in view["sources"].items():
            d = members.get(did)
            if d is None or not src.get("gb") or self._physical(d) == self._physical(dep) or not self._evictable(d, now):
                continue  # src["gb"] is set on exactly one alias per physical model (it is counted once)
            used = max((adm.last_used.get(x.id, 0.0) for x in self._aliases(d)), default=0.0)
            cands.append((used, did, d, float(src["gb"])))
        plan: list[Deployment] = []
        freed = 0.0
        for _, _, d, gb in sorted(cands, key=lambda c: (c[0], c[1])):
            if freed >= need - 1e-9 or len(plan) >= a.cfg.lifecycle.max_evictions_per_request:
                break
            plan.append(d)
            freed += gb
        return plan if freed >= need - 1e-9 else None

    async def make_room(self, dep: Deployment) -> list[str]:
        """Unload the planned victims for ``dep`` (called by admission while ``dep``'s slots are held).
        Returns the ids whose absence the runtime confirmed; stops at the first victim that cannot be
        unloaded or whose unload the runtime's listing does not confirm. Never raises: admission
        re-checks the budget and refuses if it still does not fit."""
        evicted: list[str] = []
        async with self._evict_lock:  # one plan at a time: two requests never count on the same victim
            plan = self._eviction_plan(dep)
            for victim in plan or []:
                try:
                    res = await self.unload(victim.id)
                except LifecycleError as e:
                    self._record("evict", victim.id, "refused", f"for {dep.id}: {e.message}")
                    break
                if not res.get("absence_confirmed"):
                    self._record("evict", victim.id, "unconfirmed", f"for {dep.id}: {res.get('detail') or 'the runtime did not confirm the unload'}; still counted")
                    break
                evicted.append(victim.id)
                self._record("evict", victim.id, "ok", f"to make room for {dep.id}")
        return evicted

    def release(self, lease_id: str) -> dict[str, Any]:
        lease = self._leases.pop(lease_id, None)
        if lease is None:
            raise LifecycleError(f"lease {lease_id!r} not found (expired or already released)", 404, "unknown_lease")
        return {"released": lease.id, "deployment": lease.deployment}

    def status(self) -> dict[str, Any]:
        backends = {}
        for bid, a in self.router.adapters.items():
            lc = a.cfg.lifecycle
            ops = a.lifecycle_operations() if lc.managed else frozenset()
            pull = self.pulls.status(bid)
            backends[bid] = {
                "managed": lc.managed,
                "operations": sorted(ops if lc.allow_pull else ops - {"pull"}),
                "keep_alive_s": lc.keep_alive_s,
                "max_lease_s": lc.max_lease_s,
                **({"auto_evict": {"max_evictions_per_request": lc.max_evictions_per_request, "evict_min_idle_s": lc.evict_min_idle_s}} if lc.auto_evict else {}),
                "loaded": sorted(d.id for d in self.router.registry.by_backend(bid) if d.loaded),
                "in_flight": {d.id: n for d in self.router.registry.by_backend(bid) if (n := self.router.admission.holders(d))},
                **({"pull": pull} if pull is not None else {}),
            }
        return {
            "backends": backends,
            "leases": [x.as_dict() for x in self._live_leases()],
            "draining": sorted(self.router.admission.draining),
            "history": list(self.history),
            "keep_alive_refresh": {"counts": dict(sorted(self.keep_alive_counts.items())), "recent": list(self.keep_alive_history)},
        }
