"""Durable, caller-scoped ownership of a cluster inference job. Only metadata reaches SQLite."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING

from .protocol.openai import ProtocolError

if TYPE_CHECKING:
    from .store import Store


class ClusterJobs:
    def __init__(
        self, store: Store | None, *, enabled: bool, lease_s: float, max_jobs: int, per_owner: int = 10000
    ):
        self.store = store
        self.enabled = enabled
        self.lease_s = lease_s
        self.max_jobs = max_jobs
        self.per_owner = per_owner
        if enabled and store is not None:
            with self.transaction() as db:
                db.execute("""CREATE TABLE IF NOT EXISTS cluster_jobs(
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, payload_hash TEXT NOT NULL,
                    phase TEXT NOT NULL, token TEXT NOT NULL, expires REAL NOT NULL,
                    deployment TEXT NOT NULL DEFAULT '', request_id TEXT NOT NULL DEFAULT '',
                    outcome TEXT NOT NULL DEFAULT '')""")
                db.execute("CREATE INDEX IF NOT EXISTS cluster_jobs_owner ON cluster_jobs(owner)")

    @contextmanager
    def transaction(self):
        if not self.enabled or self.store is None:
            raise ProtocolError(
                "cluster jobs require configured cluster workers and a persistent state database",
                status=503,
                code="cluster_unavailable",
            )
        with self.store._lock, self.store._conn as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def claim(self, caller: str, key: str, body: dict, headers: dict):
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key):
            raise ProtocolError("supply a 1–128 character ASCII Idempotency-Key", param="Idempotency-Key")
        owner = hashlib.sha256(caller.encode()).hexdigest()
        jid = "job_" + hashlib.sha256((owner + ":" + key).encode()).hexdigest()
        routing_headers = {k: v for k, v in headers.items() if k.startswith("x-modelsaar-")}
        digest = hashlib.sha256(
            json.dumps([body, routing_headers], sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        now, token = time.time(), secrets.token_hex(16)
        with self.transaction() as db:
            row = db.execute(
                "SELECT phase, payload_hash, expires FROM cluster_jobs WHERE id=?", (jid,)
            ).fetchone()
            if row:
                phase, old_digest, expires = row
                if old_digest != digest:
                    raise ProtocolError(
                        "job key was used for a different request", status=409, code="job_key_conflict"
                    )
                if phase != "queued" or expires > now:
                    return jid, None
                db.execute(
                    "UPDATE cluster_jobs SET token=?,expires=?,deployment='',request_id='',outcome='' WHERE id=?",
                    (token, now + self.lease_s, jid),
                )
            else:
                if db.execute("SELECT count(*) FROM cluster_jobs").fetchone()[0] >= self.max_jobs:
                    raise ProtocolError(
                        "cluster job ledger is full; an operator must review its capacity",
                        status=503,
                        code="job_capacity",
                    )
                if (
                    db.execute("SELECT count(*) FROM cluster_jobs WHERE owner=?", (owner,)).fetchone()[0]
                    >= self.per_owner
                ):
                    raise ProtocolError(
                        "cluster job ledger has reached its per-key capacity", status=429, code="job_capacity"
                    )
                db.execute(
                    "INSERT INTO cluster_jobs(id,owner,payload_hash,phase,token,expires) VALUES(?,?,?,'queued',?,?)",
                    (jid, owner, digest, token, now + self.lease_s),
                )
        return jid, Job(self, jid, token)

    def view(self, jid: str, caller: str) -> dict:
        with self.transaction() as db:
            row = db.execute(
                "SELECT phase,expires,deployment,request_id,outcome FROM cluster_jobs WHERE id=? AND owner=?",
                (jid, hashlib.sha256(caller.encode()).hexdigest()),
            ).fetchone()
            if not row:
                raise ProtocolError("unknown job", status=404, code="job_not_found")
            phase, expires, deployment, rid, outcome = row
            if phase == "submitted" and expires <= time.time():
                phase, outcome = "uncertain", "worker_outcome_unknown"
                db.execute("UPDATE cluster_jobs SET phase=?,outcome=? WHERE id=?", (phase, outcome, jid))
        return {
            "id": jid,
            "state": phase,
            "deployment": deployment or None,
            "request_id": rid or None,
            "outcome": outcome or None,
            "lease_expires_at": expires if phase in ("queued", "submitted") else None,
        }


class Job:
    def __init__(self, jobs: ClusterJobs, jid: str, token: str):
        self.jobs, self.id, self.token = jobs, jid, token
        self.submitted = False

    def transition(self, old: str, new: str, *, deployment: str, rid: str, outcome: str = "") -> None:
        now = time.time()
        with self.jobs.transaction() as db:
            result = db.execute(
                "UPDATE cluster_jobs SET phase=?,deployment=?,request_id=?,outcome=?,expires=? "
                "WHERE id=? AND phase=? AND token=? AND expires>?",
                (new, deployment, rid, outcome, now + self.jobs.lease_s, self.id, old, self.token, now),
            )
            if result.rowcount != 1:
                raise ProtocolError("job ownership expired or changed", status=409, code="job_lease_lost")
        self.submitted = new == "submitted"

    async def renew(self):
        while True:
            await asyncio.sleep(self.jobs.lease_s / 3)
            now = time.time()
            with self.jobs.transaction() as db:
                updated = db.execute(
                    "UPDATE cluster_jobs SET expires=? WHERE id=? AND token=? AND phase IN ('queued','submitted') AND expires>?",
                    (now + self.jobs.lease_s, self.id, self.token, now),
                )
            if updated.rowcount != 1:
                return

    def candidates(self, router, decision) -> list[str]:
        ids = [c["deployment"] for c in decision.candidates]
        chosen = router.registry.get(decision.chosen)
        if decision.cascade.get("stages"):
            raise ProtocolError(
                "cluster jobs require a single-stage route", status=422, code="job_requires_single_stage"
            )
        if not decision.failover_allowed:
            ids = [decision.chosen]
        workers = router.cfg.routing.cluster_workers
        candidates = [
            d
            for did in ids
            if (d := router.registry.get(did))
            and d.backend_id in workers
            and d.enabled
            and d.healthy
            and d.identity
        ]
        if not candidates:
            raise ProtocolError(
                "no eligible configured worker has verified weights", status=422, code="no_eligible_worker"
            )
        anchor = chosen if chosen in candidates else candidates[0]
        replicas = [d for d in candidates if d.identity == anchor.identity and d.role == anchor.role]
        replicas.sort(key=lambda d: (router.admission.occupancy(d), not d.loaded, d.id))
        self.fingerprints = {d.id: d.fingerprint for d in replicas}
        return [d.id for d in replicas]

    async def acquire(self, router, dep, rid: str):
        """Move only work still owned by the gateway; never cancel another job's reservation."""
        from .routing.admission import AdmissionRejected

        self.transition("queued", "queued", deployment=dep.id, rid=rid)
        task = asyncio.create_task(router.admission.acquire(dep))
        accepted = False
        try:
            while not task.done():
                done, _ = await asyncio.wait((task,), timeout=min(1.0, self.jobs.lease_s / 3))
                if done:
                    break
                if not await self.available(router, dep):
                    raise AdmissionRejected("worker lost while job was queued")
            reservation = await task
            if not await self.available(router, dep):
                raise AdmissionRejected("worker unavailable before job submission")
            accepted = True
            return reservation
        finally:
            if not accepted:
                if not task.done():
                    task.cancel()
                (result,) = await asyncio.gather(task, return_exceptions=True)
                if not isinstance(result, BaseException):
                    await result.release(submitted=False)

    async def available(self, router, dep):
        ok, _ = await router.adapters[dep.backend_id].health()
        current = router.registry.get(dep.id)
        return bool(
            ok
            and current
            and current.enabled
            and current.fingerprint == self.fingerprints[dep.id]
            and (router.cfg.security.locality_mode != "local_only" or current.locality == "local")
        )
