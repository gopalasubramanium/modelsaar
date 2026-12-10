"""Admission control: bounded queues, shared-resource concurrency, reservations,
uncertain-occupancy holds, and per-backend circuit breakers.

Feasibility checks are non-reserving. A reservation is acquired atomically
(backend slot + pool slot) immediately before dispatch and released when the
upstream call completes. If completion cannot be confirmed (client
disconnected mid-stream), the reservation is kept as *uncertain* for a bounded
hold period, because an HTTP disconnect does not prove the backend stopped.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from ..clock import time_left
from ..config import AdmissionConfig, BackendConfig, ResourcePool
from ..registry import Deployment, observation_gb


@dataclass
class _Slot:
    limit: int
    max_queue: int
    queue_timeout_s: float
    active: int = 0
    waiting: int = 0
    uncertain: int = 0
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    # Memory budget (pools only). holders counts active+uncertain reservations per deployment so
    # a deployment's weights are counted once however many requests it serves concurrently.
    memory_gb: float | None = None
    memory_margin_gb: float = 0.0
    unknown_memory_policy: str = "allow"
    holders: dict[str, int] = field(default_factory=dict)
    # Weights assumed resident after a dispatch completed: a request slot is released when the
    # response ends, but the model's weights stay loaded in the runtime. The assumption is kept
    # (conservatively counted against the budget) until a residency observation reconciles it or
    # the pool's assumed_residency_ttl_s expires. dep_id -> monotonic time of the last completion.
    assumed_resident: dict[str, float] = field(default_factory=dict)
    assumed_residency_ttl_s: float | None = None
    # Units and evidence of the budget (pools only): see ResourcePool.kind / memory_evidence.
    kind: str = "unified"
    memory_evidence: str = "observed"

    @property
    def used(self) -> int:
        return self.active + self.uncertain

    def hold(self, dep_id: str) -> None:
        self.holders[dep_id] = self.holders.get(dep_id, 0) + 1

    def unhold(self, dep_id: str, assume_resident: bool = True) -> None:
        n = self.holders.get(dep_id, 0) - 1
        if n <= 0:
            self.holders.pop(dep_id, None)
            if self.memory_gb is not None and assume_resident:
                # The slot is free; the weights are not. Keep them counted until reconciled.
                self.assumed_resident[dep_id] = time.monotonic()
        else:
            self.holders[dep_id] = n

    def assumed(self) -> set[str]:
        """Deployments whose weights are assumed resident (TTL applied)."""
        if self.assumed_residency_ttl_s is not None:
            cutoff = time.monotonic() - self.assumed_residency_ttl_s
            for k in [k for k, t in self.assumed_resident.items() if t < cutoff]:
                self.assumed_resident.pop(k, None)
        return set(self.assumed_resident)


@dataclass
class Circuit:
    threshold: int
    cooldown_s: float
    failures: int = 0
    opened_at: float | None = None

    def is_open(self) -> bool:
        if self.opened_at is None:
            return False
        if time.time() - self.opened_at >= self.cooldown_s:
            return False  # half-open: allow a probe request
        return True

    def record_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = time.time()

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None


class Reservation:
    def __init__(self, admission: Admission, slots: list[_Slot], dep_id: str) -> None:
        self._adm = admission
        self._slots = slots
        self.dep_id = dep_id
        self._released = False
        self.acquired_at = time.monotonic()
        # Deployments the lifecycle manager unloaded to make room for this reservation (opt-in auto_evict).
        self.evicted: list[str] = []

    async def release(self, *, submitted: bool = True, record_use: bool = True) -> None:
        """Free the slot. ``submitted=False`` means no work ever reached the runtime (the connection
        was refused before the request was sent), so nothing could have loaded: the weights are not
        assumed resident. Any outcome where loading or computation may have started keeps the
        conservative assumption. ``record_use=False`` (the WO 3.1 keep_alive refresh) leaves the
        least-recently-used time alone, so a refresh never changes which model eviction picks."""
        if self._released:
            return
        self._released = True
        if record_use:
            self._adm.last_used[self.dep_id] = time.monotonic()
        for s in self._slots:
            async with s.cond:
                s.active = max(0, s.active - 1)
                s.unhold(self.dep_id, assume_resident=submitted)
                s.cond.notify_all()

    async def mark_uncertain(self) -> None:
        """Convert this reservation into an uncertain-occupancy hold for a bounded time."""
        if self._released:
            return
        self._released = True
        hold = self._adm.cfg.uncertain_hold_s
        for s in self._slots:
            async with s.cond:
                s.active = max(0, s.active - 1)
                s.uncertain += 1
        self._adm.uncertain_events += 1

        async def _expire() -> None:
            await asyncio.sleep(hold)
            for s in self._slots:
                async with s.cond:
                    s.uncertain = max(0, s.uncertain - 1)
                    s.unhold(self.dep_id)  # the hold counted the weights until now
                    s.cond.notify_all()

        task = asyncio.create_task(_expire())
        self._adm._tasks.add(task)
        task.add_done_callback(self._adm._tasks.discard)


class Admission:
    def __init__(self, cfg: AdmissionConfig, pools: list[ResourcePool], backends: list[BackendConfig]) -> None:
        self.cfg = cfg
        self._pools: dict[str, _Slot] = {
            p.id: _Slot(
                p.max_concurrent,
                p.max_queue,
                p.queue_timeout_s,
                memory_gb=p.memory_gb,
                memory_margin_gb=p.memory_margin_gb,
                unknown_memory_policy=p.unknown_memory_policy,
                assumed_residency_ttl_s=p.assumed_residency_ttl_s,
                kind=p.kind,
                memory_evidence=p.memory_evidence,
            )
            for p in pools
        }
        # Set by the router: deployments sharing a pool (for resident-weight accounting).
        self.pool_members: Callable[[str], list[Deployment]] = lambda pool_id: []
        self._backends: dict[str, _Slot] = {
            b.id: _Slot(b.max_concurrent, cfg.max_queue, cfg.queue_timeout_s) for b in backends
        }
        self._circuits: dict[str, Circuit] = {
            b.id: Circuit(b.circuit_failure_threshold, b.circuit_cooldown_s) for b in backends
        }
        # Resident models a backend's runtime reported that match no registry deployment (pulled or started
        # outside the gateway since the last discovery, or not a deployment at all). They occupy the pool
        # all the same: backend id -> {"pool", "endpoint", "observed_at", "models": {name: observation}}.
        self._unattributed: dict[str, dict] = {}
        self._backend_pool: dict[str, str | None] = {b.id: b.resource_pool for b in backends}
        # Monotonic time of the last completed reservation per deployment (for least-recently-used eviction).
        self.last_used: dict[str, float] = {}
        # Requests currently inside acquire() for a deployment and not yet holding it: queued for a slot, or
        # between the slot and the hold. A model somebody is waiting for is not an eviction victim.
        self.pending: dict[str, int] = {}
        # Set by the lifecycle manager when a backend opted into automatic eviction:
        #   eviction_plan(dep) -> ids that would be unloaded to fit dep (None: no admissible plan);
        #   make_room(dep) -> ids actually unloaded (awaited while dep's slots are held).
        self.eviction_plan: Callable[[Deployment], list[str] | None] | None = None
        self.make_room: Callable[[Deployment], Awaitable[list[str]]] | None = None
        self._tasks: set[asyncio.Task] = set()
        # Deployments the lifecycle manager is unloading right now: nothing new is admitted for them.
        self.draining: set[str] = set()
        self.uncertain_events = 0
        self.rejected_queue_full = 0
        self.queue_timeouts = 0

    def _slots_for(self, dep: Deployment) -> list[_Slot]:
        slots: list[_Slot] = []
        b = self._backends.get(dep.backend_id)
        if b:
            slots.append(b)
        if dep.resource_pool and dep.resource_pool in self._pools:
            slots.append(self._pools[dep.resource_pool])
        return slots

    def circuit(self, backend_id: str) -> Circuit | None:
        return self._circuits.get(backend_id)

    def holders(self, dep: Deployment) -> int:
        """Active plus uncertain reservations currently held for ``dep`` (its implicit leases)."""
        return max((s.holders.get(dep.id, 0) for s in self._slots_for(dep)), default=0)

    def occupancy(self, dep: Deployment) -> float:
        """How busy the backend and pool behind ``dep`` are right now: the largest (in-flight + uncertain +
        queued) / limit over its slots. 0 = idle, >= 1 = a new request would queue."""
        return max(((s.used + s.waiting) / max(1, s.limit) for s in self._slots_for(dep)), default=0.0)

    def expected_wait_ms(self, dep: Deployment, hold_ms: float) -> tuple[float, str]:
        """How long a request for ``dep`` arriving now is expected to wait for admission, and why.

        For each slot (backend, pool) behind the deployment: with a free slot and nobody queued the wait
        is zero. Otherwise the request needs ``ahead`` earlier requests to finish — everyone already
        queued plus itself, minus the free slots — and a slot of ``limit`` servers finishes one every
        ``hold_ms / limit``. In-flight requests are counted as if they had just started and uncertain
        holds (a timed-out or abandoned request that may still be generating) as busy, and requests still
        queued at the backend's slot are counted in the pool's queue too (they take the pool's slot next),
        so the estimate errs on the long side. The tightest slot decides. Reads state only; reserves nothing."""
        worst, text = 0.0, "free slot"
        named = []
        b = self._backends.get(dep.backend_id)
        if b:
            named.append((f"backend {dep.backend_id}", b))
        if dep.resource_pool and dep.resource_pool in self._pools:
            named.append((f"pool {dep.resource_pool}", self._pools[dep.resource_pool]))
        upstream = 0  # requests still queued at an earlier slot join this one's queue next
        for name, s in named:
            queued = s.waiting + upstream
            upstream = queued
            ahead = queued + 1 - max(0, s.limit - s.used)
            if ahead <= 0:
                continue
            wait = ahead * max(0.0, hold_ms) / max(1, s.limit)
            if wait >= worst:
                worst = wait
                text = f"{name}: {s.active} active" + (f" + {s.uncertain} uncertain" if s.uncertain else "") + f" of {s.limit}, {queued} queued"
        return worst, text

    def forget_resident(self, dep: Deployment) -> None:
        """An unload was confirmed by the runtime's own residency listing: the weights are no longer assumed
        resident. Call it only on confirmed absence — never on the unload call's answer alone."""
        for s in self._slots_for(dep):
            s.assumed_resident.pop(dep.id, None)

    def assume_resident(self, dep: Deployment) -> None:
        """Keep counting ``dep`` against its pool until a residency observation says otherwise (used when an
        unload could not be confirmed: unconfirmed memory is never credited as free)."""
        for s in self._slots_for(dep):
            if s.memory_gb is not None:
                s.assumed_resident[dep.id] = time.monotonic()

    def waiting(self, dep: Deployment) -> int:
        """Requests currently in admission for ``dep`` that do not hold it yet (queued or about to hold)."""
        return self.pending.get(dep.id, 0)

    def feasibility(self, dep: Deployment) -> str | None:
        """Non-reserving check; returns a blocker string or None."""
        if dep.id in self.draining:
            return "deployment is being unloaded by the lifecycle manager"
        c = self._circuits.get(dep.backend_id)
        if c and c.is_open():
            return f"circuit open for backend {dep.backend_id} after {c.failures} consecutive failures"
        for s in self._slots_for(dep):
            if s.used >= s.limit and s.waiting >= s.max_queue:
                return "admission queue full for this deployment's resource pool/backend"
        why = self.memory_blocker(dep)
        if why and why.startswith("memory budget") and self.eviction_plan is not None and self.eviction_plan(dep):
            return None  # an opt-in eviction of idle models would make room; decided for real at acquire
        return why

    # ---------------------------------------------------------------- #
    # Memory budget
    # ---------------------------------------------------------------- #
    def observe_unattributed(self, backend_id: str, endpoint: str, models: dict[str, dict] | None) -> None:
        """Record what a backend's residency observation listed beyond the registry's deployments.
        ``None`` = the observation failed: the previous record is kept (a failed query is never read as
        "nothing else is resident"). An empty dict = observed, and nothing unattributed is resident."""
        if models is None:
            return
        self._unattributed[backend_id] = {
            "pool": self._backend_pool.get(backend_id),
            "endpoint": endpoint,
            "observed_at": time.time(),
            "models": dict(models),
        }

    def memory_view(self, dep: Deployment) -> dict | None:
        """What the pool budget would look like with ``dep`` dispatched. None when the pool has no
        memory budget.

        One figure per *physical* model (endpoint + model name), however many requests it serves and
        however many backend entries point at the same server. With ``memory_evidence: observed`` a
        resident model is counted at the runtime's own report in the pool's units, a non-resident one at
        the larger of its static estimate and its last observation, and resident models unknown to the
        registry are added (see ``Deployment.pool_memory``). With ``estimate`` only static estimates
        count. Whatever no figure covers (other processes, fragmentation) is ``memory_margin_gb``'s job."""
        pool_id = dep.resource_pool
        s = self._pools.get(pool_id) if pool_id else None
        if s is None or s.memory_gb is None:
            return None
        members = {d.id: d for d in self.pool_members(pool_id)}
        members.setdefault(dep.id, dep)
        assumed = s.assumed() & set(members)
        # Counted once each: active/uncertain holders, the candidate, members observed loaded, and
        # members assumed resident since their last completion (not yet reconciled by an observation).
        counted: set[str] = set(s.holders) | {dep.id} | {d.id for d in members.values() if d.loaded} | assumed
        total = 0.0
        unknown: list[str] = []
        sources: dict[str, dict] = {}
        physical: dict[tuple[str, str], str] = {}  # (endpoint, model) -> the deployment id that carries the figure
        for did in sorted(counted, key=lambda x: (x != dep.id, x)):  # the candidate first: it names shared models
            d = members.get(did)
            if d is None:
                unknown.append(did)
                continue
            key = (d.endpoint or d.backend_id, d.model)
            if key in physical:
                sources[did] = {"gb": 0.0, "source": f"same model on the same server as {physical[key]} (counted once)"}
                continue
            gb, src = d.pool_memory(s.kind, s.memory_evidence)
            if gb is None:
                unknown.append(did)
                sources[did] = {"gb": None, "source": "unknown"}
                continue
            physical[key] = did
            total += gb
            sources[did] = {"gb": gb, "source": src}
        unattributed: list[dict] = []
        if s.memory_evidence == "observed":
            seen: set[tuple[str, str]] = set()
            for bid, rec in sorted(self._unattributed.items()):
                if rec.get("pool") != pool_id:
                    continue
                for name, obs in sorted((rec.get("models") or {}).items()):
                    key = (rec.get("endpoint") or bid, name)
                    if key in physical or key in seen:
                        continue
                    seen.add(key)
                    gb = observation_gb(obs, s.kind)
                    if gb is None:
                        unknown.append(f"{bid}/{name} (resident, not in the registry)")
                    else:
                        total += gb
                    unattributed.append({"backend": bid, "model": name, "gb": gb, "observed_at": rec.get("observed_at")})
        observed_at = [m.memory_observation.get("observed_at") for m in members.values() if m.id in counted and m.loaded and m.memory_observation.get("observed_at")]
        return {
            "pool": pool_id,
            "kind": s.kind,
            "evidence": s.memory_evidence,
            "memory_gb": s.memory_gb,
            "margin_gb": s.memory_margin_gb,
            "counted": sorted(counted),
            "assumed_resident": sorted(assumed),
            "estimated_gb": round(total, 2),
            "sources": sources,
            "unattributed": unattributed,
            # Age of the oldest resident-memory observation in the count (None: nothing in it was observed).
            "observation_age_s": round(time.time() - min(observed_at), 1) if observed_at else None,
            "unknown": unknown,
            "policy_unknown": s.unknown_memory_policy,
            # With unknown_memory_policy=reject an unknown member anywhere in the count blocks admission:
            # a resident or reserved model of unknown size makes the whole budget unverifiable.
            "fits": total + s.memory_margin_gb <= s.memory_gb and not (unknown and s.unknown_memory_policy == "reject"),
        }

    def memory_holders(self, dep: Deployment) -> int:
        """Active or uncertain reservations of ``dep`` in its pool's memory count (0 without a pool)."""
        s = self._pools.get(dep.resource_pool) if dep.resource_pool else None
        return s.holders.get(dep.id, 0) if s is not None else 0

    def memory_blocker(self, dep: Deployment) -> str | None:
        v = self.memory_view(dep)
        if v is None:
            return None
        if dep.id in v["unknown"] and v["policy_unknown"] == "reject":
            return (
                f"memory estimate unknown for {dep.id} and pool {v['pool']} has unknown_memory_policy=reject "
                f"(declare memory_gb_estimate under backends[].models or deployments[] overrides)"
            )
        if v["unknown"] and v["policy_unknown"] == "reject":
            return (
                f"memory estimate unknown for {', '.join(v['unknown'])} already counted in pool {v['pool']} "
                f"(resident or reserved) and the pool has unknown_memory_policy=reject; the budget cannot be verified "
                "(declare memory_gb_estimate for every member or unload the unknown model)"
            )
        if not v["fits"]:
            own = v["sources"].get(dep.id) or {}
            extra = "".join(f"; resident outside the registry: {u['backend']}/{u['model']} {u['gb']} GB" for u in v["unattributed"] if u["gb"] is not None)
            return (
                f"memory budget: pool {v['pool']} memory_gb={v['memory_gb']} < resident+reserved estimate "
                f"{v['estimated_gb']} GB + margin {v['margin_gb']} GB (counted: {', '.join(v['counted'])}; "
                f"{dep.id} {own.get('gb')} GB from {own.get('source') or 'unknown'}{extra}"
                f"{'; unknown: ' + ', '.join(v['unknown']) if v['unknown'] else ''})"
            )
        return None

    def reconcile_residency(self, deployments: list[Deployment], observed_backends: set[str]) -> None:
        """Apply a residency observation. For every backend in ``observed_backends`` the registry's
        ``loaded`` flags are the truth, so assumptions about its deployments are dropped (a model the
        runtime reports loaded is counted through ``loaded``; one it reports unloaded is no longer
        counted). Deployments of backends that cannot report residency keep their assumption."""
        by_id = {d.id: d for d in deployments}
        for s in self._pools.values():
            for did in list(s.assumed_resident):
                d = by_id.get(did)
                if d is None or d.backend_id in observed_backends:
                    s.assumed_resident.pop(did, None)

    async def acquire(self, dep: Deployment, timeout: float | None = None, deadline: float | None = None) -> Reservation:
        """``deadline`` (``time.monotonic()`` value, optional) bounds the whole acquisition for callers with a
        wall-clock budget: queue waits never run past it, and an eviction that is still running when it
        passes is left to finish on its own (an unload is never cancelled half-way: its outcome must be
        confirmed before memory is credited) while this request is refused and its slots are freed."""
        slots = self._slots_for(dep)
        acquired: list[_Slot] = []
        self.pending[dep.id] = self.pending.get(dep.id, 0) + 1
        try:
            for s in slots:
                t = timeout if timeout is not None else s.queue_timeout_s
                by_deadline = False
                if deadline is not None:
                    left = time_left(deadline)
                    by_deadline, t = left <= t, min(t, left)
                await self._acquire_one(s, t, by_deadline)
                acquired.append(s)
            # Atomic with the slot: the memory check runs after the pool slot is held, so two
            # concurrent admissions cannot both pass against the same free budget.
            # Checked in the same step as the hold below (no await in between): an unload that has started
            # draining this deployment can never be overtaken by a dispatch.
            if dep.id in self.draining:
                raise AdmissionRejected("deployment is being unloaded by the lifecycle manager", status=503)
            why = self.memory_blocker(dep)
            evicted: list[str] = []
            if why and why.startswith("memory budget") and self.make_room is not None:
                # Opt-in eviction. The slots are already held, so the room that is made cannot be taken by a
                # request that arrives meanwhile on this pool's last slot; the budget is re-checked afterwards
                # in the same step as the hold.
                if deadline is None:
                    evicted = await self.make_room(dep)
                else:
                    left = time_left(deadline)
                    if left <= 0:
                        raise AdmissionRejected(why + " (no time left to make room before the caller's deadline)", status=503, deadline=True)
                    room = asyncio.ensure_future(self.make_room(dep))
                    try:
                        evicted = await asyncio.wait_for(asyncio.shield(room), left)
                    except asyncio.TimeoutError:
                        room.add_done_callback(lambda t: t.cancelled() or t.exception())  # runs on; its result is in the lifecycle log
                        raise AdmissionRejected(why + " (the caller's deadline passed while making room; the unload in progress finishes and is recorded)", status=503, deadline=True) from None
                if dep.id in self.draining:
                    raise AdmissionRejected("deployment is being unloaded by the lifecycle manager", status=503)
                why = self.memory_blocker(dep)
            if why:
                raise AdmissionRejected(why + (f" (evicted {', '.join(evicted)}; still not enough)" if evicted else ""), status=503)
            for s in acquired:
                s.hold(dep.id)
        except BaseException:
            for s in acquired:
                async with s.cond:
                    s.active = max(0, s.active - 1)
                    s.cond.notify_all()
            raise
        finally:
            n = self.pending.get(dep.id, 0) - 1
            if n > 0:
                self.pending[dep.id] = n
            else:
                self.pending.pop(dep.id, None)
        res = Reservation(self, acquired, dep.id)
        res.evicted = evicted
        return res

    def try_acquire(self, dep: Deployment) -> tuple[Reservation | None, str]:
        """A reservation now or not at all (WO 3.1 keep_alive refresh). Synchronous: no ``await``, so the
        checks and the hold are one atomic step. Never queues (a slot that is full, or that has requests
        waiting, refuses: a refresh never overtakes a queued request), never evicts (``make_room`` is not
        called) and never passes the pool memory budget. Returns ``(reservation, "")`` or ``(None, reason)``
        with a fixed, value-free reason code."""
        if dep.id in self.draining:
            return None, "draining"
        c = self._circuits.get(dep.backend_id)
        if c and c.is_open():
            return None, "circuit_open"
        slots = self._slots_for(dep)
        if any(s.used >= s.limit or s.waiting for s in slots):
            return None, "no_free_slot"
        if self.memory_blocker(dep):
            return None, "memory_budget"
        for s in slots:
            s.active += 1
            s.hold(dep.id)
        return Reservation(self, slots, dep.id), ""

    async def _acquire_one(self, s: _Slot, timeout: float, by_deadline: bool = False) -> None:
        """``by_deadline``: the bound in ``timeout`` is the caller's deadline, not the slot's queue timeout.
        The rejection says so itself, because re-reading the clock afterwards is not reliable: an event-loop
        timer may fire up to one clock tick (about 16 ms on Windows) before ``time.monotonic()`` reaches it."""
        async with s.cond:
            if s.used >= s.limit:
                if s.waiting >= s.max_queue:
                    self.rejected_queue_full += 1
                    raise AdmissionRejected("admission queue full", status=429)
                s.waiting += 1
                try:
                    deadline = time.monotonic() + timeout
                    while s.used >= s.limit:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            self.queue_timeouts += 1
                            raise AdmissionRejected("admission queue timeout", status=503, deadline=by_deadline)
                        try:
                            await asyncio.wait_for(s.cond.wait(), timeout=remaining)
                        except asyncio.TimeoutError:
                            self.queue_timeouts += 1
                            raise AdmissionRejected("admission queue timeout", status=503, deadline=by_deadline) from None
                finally:
                    s.waiting -= 1
            s.active += 1

    def stats(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for k, s in {**{f"backend:{k}": v for k, v in self._backends.items()}, **{f"pool:{k}": v for k, v in self._pools.items()}}.items():
            out[k] = {"limit": s.limit, "active": s.active, "waiting": s.waiting, "uncertain": s.uncertain}
            if k.startswith("pool:") and s.memory_gb is not None:
                members = {d.id: d for d in self.pool_members(k[5:])}
                reserved = sum((members[d].pool_memory(s.kind, s.memory_evidence)[0] or 0.0) for d in s.holders if d in members)
                resident = {
                    d.id: dict(zip(("gb", "source"), d.pool_memory(s.kind, s.memory_evidence), strict=True))
                    for d in members.values() if d.loaded
                }
                out[k].update(
                    {
                        "memory_gb": s.memory_gb,
                        "kind": s.kind,
                        "memory_evidence": s.memory_evidence,
                        "memory_resident": resident,
                        "memory_unattributed": [
                            {"backend": bid, "model": name}
                            for bid, rec in sorted(self._unattributed.items()) if rec.get("pool") == k[5:]
                            for name in sorted(rec.get("models") or {})
                        ] if s.memory_evidence == "observed" else [],
                        "memory_margin_gb": s.memory_margin_gb,
                        "memory_reserved_gb": round(reserved, 2),
                        "memory_holders": sorted(s.holders),
                        "memory_assumed_resident": sorted(s.assumed() & set(members)),
                        "unknown_memory_policy": s.unknown_memory_policy,
                    }
                )
        return out


class AdmissionRejected(Exception):
    """``deadline``: the wait ended because the caller's own deadline (``acquire(deadline=...)``) passed,
    not because of the slot's queue limits."""

    def __init__(self, message: str, status: int = 503, deadline: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.deadline = deadline
