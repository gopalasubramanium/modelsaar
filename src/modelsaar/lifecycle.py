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

What a lease is not: it cannot stop the runtime's own keep-alive expiry, another client talking to
the runtime directly, or the operating system. The backend stays authoritative for what is loaded;
residency is re-observed after every operation.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .adapters.base import AdapterError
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


class LifecycleManager:
    def __init__(self, router: Router) -> None:
        self.router = router
        self._locks: dict[str, asyncio.Lock] = {}
        self._leases: dict[str, Lease] = {}
        self.history: deque[dict[str, Any]] = deque(maxlen=50)
        self._evict_lock = asyncio.Lock()
        if any(a.cfg.lifecycle.auto_evict for a in router.adapters.values()):
            router.admission.eviction_plan = lambda dep: [d.id for d in self._eviction_plan(dep) or []] or None
            router.admission.make_room = self.make_room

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

    def _live_leases(self, dep_id: str | None = None) -> list[Lease]:
        now = time.time()
        for k in [k for k, v in self._leases.items() if v.expires_at <= now]:
            self._leases.pop(k, None)
        return [v for v in self._leases.values() if dep_id is None or v.deployment == dep_id]

    def _record(self, op: str, dep_id: str, outcome: str, detail: str = "") -> dict[str, Any]:
        rec = {"at": time.time(), "operation": op, "deployment": dep_id, "outcome": outcome, "detail": redact(detail)[:200]}
        self.history.append(rec)
        return rec

    # ------------------------------------------------------------------ #
    async def load(self, dep_id: str, hold_s: float | None = None, holder: str = "admin") -> dict[str, Any]:
        dep = self._dep(dep_id, "load")
        lc = self._cfg(dep)
        if not dep.healthy or not dep.enabled:
            raise LifecycleError(f"{dep_id} is not a healthy, enabled deployment", 422, "not_loadable")
        if hold_s is not None and not (0 < hold_s <= lc.max_lease_s):
            raise LifecycleError(f"hold_s must be within (0, {lc.max_lease_s:g}] for this backend (lifecycle.max_lease_s)", 400, "invalid_request_error")
        lock = self._locks.setdefault(dep_id, asyncio.Lock())
        async with lock:
            try:
                # Same atomic admission as an inference request: slots and the pool's memory budget.
                reservation = await self.router.admission.acquire(dep, timeout=None)
            except AdmissionRejected as e:
                self._record("load", dep_id, "refused", e.message)
                raise LifecycleError(f"load refused by admission: {e.message}", e.status, "admission_rejected") from e
            keep_alive = lc.keep_alive_s
            if hold_s is not None:
                keep_alive = max(int(hold_s), keep_alive or 0)
            adapter = self.router.adapters[dep.backend_id]
            t0 = time.monotonic()
            try:
                await adapter.load_model(dep, keep_alive, lc.load_timeout_s)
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
        lock = self._locks.setdefault(dep_id, asyncio.Lock())
        adm = self.router.admission
        async with lock:
            adm.draining.add(dep_id)  # no new dispatch can be admitted from here on
            try:
                busy = adm.holders(dep)
                if busy:
                    self._record("unload", dep_id, "refused", f"{busy} in-flight/uncertain reservation(s)")
                    raise LifecycleError(
                        f"{dep_id} has {busy} in-flight or uncertain reservation(s); an active model is never unloaded "
                        "(retry when it is idle; uncertain holds expire after admission.uncertain_hold_s)",
                        409,
                        "deployment_busy",
                    )
                leases = self._live_leases(dep_id)
                if leases:
                    self._record("unload", dep_id, "refused", f"{len(leases)} lease(s)")
                    raise LifecycleError(
                        f"{dep_id} is held by {len(leases)} lease(s) ({', '.join(x.id for x in leases)}); release them first",
                        409,
                        "deployment_leased",
                    )
                adapter = self.router.adapters[dep.backend_id]
                try:
                    await adapter.unload_model(dep, lc.load_timeout_s)
                except AdapterError as e:
                    self._record("unload", dep_id, "failed", e.message)
                    raise LifecycleError(f"unload failed: {redact(e.message)}", 502, "lifecycle_failed") from e
                adm.forget_resident(dep)
            finally:
                adm.draining.discard(dep_id)
            await self.router.refresh_residency()
            now = self.router.registry.get(dep_id)
            return {**self._record("unload", dep_id, "ok"), "loaded_observed": bool(now and now.loaded)}

    # ------------------------------------------------------------------ #
    # Opt-in automatic eviction
    # ------------------------------------------------------------------ #
    def _evictable(self, d: Deployment, now: float) -> bool:
        a = self.router.adapters.get(d.backend_id)
        if a is None or not a.cfg.lifecycle.managed or not a.cfg.lifecycle.auto_evict or "unload" not in a.lifecycle_operations():
            return False  # the victim's own backend must have opted in
        adm = self.router.admission
        if adm.holders(d) or d.id in adm.draining or self._live_leases(d.id):
            return False
        lock = self._locks.get(d.id)
        if lock is not None and lock.locked():
            return False  # a load or unload of it is in progress
        last = adm.last_used.get(d.id)
        return last is None or now - last >= a.cfg.lifecycle.evict_min_idle_s

    def _eviction_plan(self, dep: Deployment) -> list[Deployment] | None:
        """The idle models to unload so that ``dep`` fits its pool's memory budget: least recently used
        first, as few as needed, at most ``max_evictions_per_request``. ``[]`` when it already fits; None
        when eviction is not enabled for ``dep``'s backend or no admissible set frees enough (an unknown
        figure under ``unknown_memory_policy: reject`` is not something eviction can fix)."""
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
            if d is None or did == dep.id or not src.get("gb") or not self._evictable(d, now):
                continue
            if (d.endpoint or d.backend_id, d.model) == (dep.endpoint or dep.backend_id, dep.model):
                continue  # the same physical model as the candidate
            cands.append((adm.last_used.get(did, 0.0), did, d, float(src["gb"])))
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
        Returns the ids actually unloaded; stops at the first victim that cannot be unloaded or that the
        runtime still reports loaded. Never raises: admission re-checks the budget and refuses if it
        still does not fit."""
        evicted: list[str] = []
        async with self._evict_lock:  # one plan at a time: two requests never count on the same victim
            plan = self._eviction_plan(dep)
            for victim in plan or []:
                try:
                    res = await self.unload(victim.id)
                except LifecycleError as e:
                    self._record("evict", victim.id, "refused", f"for {dep.id}: {e.message}")
                    break
                if res.get("loaded_observed"):
                    self._record("evict", victim.id, "failed", f"for {dep.id}: the runtime still reports it loaded")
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
            backends[bid] = {
                "managed": lc.managed,
                "operations": sorted(a.lifecycle_operations()) if lc.managed else [],
                "keep_alive_s": lc.keep_alive_s,
                "max_lease_s": lc.max_lease_s,
                **({"auto_evict": {"max_evictions_per_request": lc.max_evictions_per_request, "evict_min_idle_s": lc.evict_min_idle_s}} if lc.auto_evict else {}),
                "loaded": sorted(d.id for d in self.router.registry.by_backend(bid) if d.loaded),
                "in_flight": {d.id: n for d in self.router.registry.by_backend(bid) if (n := self.router.admission.holders(d))},
            }
        return {
            "backends": backends,
            "leases": [x.as_dict() for x in self._live_leases()],
            "draining": sorted(self.router.admission.draining),
            "history": list(self.history),
        }
