"""Job leases, durable submit boundary, key ownership and normal inference through the public job API."""

from __future__ import annotations

import pytest
from conftest import build_gateway

from modelsaar.cluster_jobs import ClusterJobs
from modelsaar.config import RoutingConfig
from modelsaar.protocol.openai import ProtocolError
from modelsaar.store import Store

body = {"model": "auto", "messages": [{"role": "user", "content": "private input"}], "max_tokens": 8}


@pytest.fixture
def ledger(tmp_path):
    store = Store(tmp_path / "state.db")
    yield ClusterJobs(store, enabled=True, lease_s=2, max_jobs=2, per_owner=1)
    store.close()


def test_receipts_outlive_process_without_saving_payload(ledger):
    jid, job = ledger.claim("caller", "key", body, {})
    job.transition("queued", "submitted", deployment="a/model", rid="req_1")
    job.transition("submitted", "completed", deployment="a/model", rid="req_1", outcome="ok")
    store = Store(ledger.store.path)
    try:
        second = ClusterJobs(store, enabled=True, lease_s=2, max_jobs=2)
        assert second.claim("caller", "key", body, {}) == (jid, None)
        assert second.view(jid, "caller")["state"] == "completed"
        with pytest.raises(ProtocolError) as miss:
            second.view(jid, "another")
        assert miss.value.status == 404
        assert second.claim("another", "key", body, {})[0] != jid
        assert "private input" not in str(store._conn.execute("SELECT * FROM cluster_jobs").fetchall())
    finally:
        store.close()


def test_queued_job_can_be_reclaimed_only_after_lease_and_old_owner_is_fenced(ledger):
    jid, old = ledger.claim("caller", "key", body, {})
    assert ledger.claim("caller", "key", body, {}) == (jid, None)
    with ledger.transaction() as db:
        db.execute("UPDATE cluster_jobs SET expires=0 WHERE id=?", (jid,))
    _, new = ledger.claim("caller", "key", body, {})
    with pytest.raises(ProtocolError) as lost:
        old.transition("queued", "submitted", deployment="a", rid="old")
    assert lost.value.code == "job_lease_lost"
    new.transition("queued", "submitted", deployment="b", rid="new")
    assert ledger.view(jid, "caller")["deployment"] == "b"


def test_lost_submitted_job_can_never_be_reclaimed(ledger):
    jid, job = ledger.claim("caller", "key", body, {})
    job.transition("queued", "submitted", deployment="gx", rid="x")
    with ledger.transaction() as db:
        db.execute("UPDATE cluster_jobs SET expires=0 WHERE id=?", (jid,))
    assert ledger.claim("caller", "key", body, {}) == (jid, None)
    assert ledger.view(jid, "caller")["state"] == "uncertain"
    assert ledger.claim("caller", "key", body, {}) == (jid, None)


def test_conflict_and_bounded_per_key_and_total_capacity(ledger):
    ledger.claim("first", "key", body, {})
    with pytest.raises(ProtocolError) as conflict:
        ledger.claim("first", "key", body, {"x-modelsaar-session": "other"})
    assert conflict.value.status == 409
    with pytest.raises(ProtocolError) as quota:
        ledger.claim("first", "another", body, {})
    assert quota.value.status == 429
    ledger.claim("second", "key", body, {})
    with pytest.raises(ProtocolError) as full:
        ledger.claim("third", "key", body, {})
    assert full.value.status == 503
    assert ledger.claim("first", "key", body, {})[1] is None


def test_live_lease_is_renewed_until_received_response(fake):
    import asyncio

    async def exercise(g):
        jid, job = g.gw.app.state.gw.cluster_jobs.claim("tester", "renew", body, {})
        task = asyncio.create_task(job.renew())
        try:
            exp = g.gw.app.state.gw.cluster_jobs.view(jid, "tester")["lease_expires_at"]
            for _ in range(50):
                await asyncio.sleep(0.05)
                if g.gw.app.state.gw.cluster_jobs.view(jid, "tester")["lease_expires_at"] > exp + 0.1:
                    break
            assert g.gw.app.state.gw.cluster_jobs.view(jid, "tester")["lease_expires_at"] > exp + 0.1
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    g = build_gateway(
        f"http://127.0.0.1:{fake.port}",
        routing=RoutingConfig(cluster_workers=("ollama",), cluster_job_lease_s=1),
    )
    try:
        asyncio.run(exercise(g))
    finally:
        g.gw.stop()


def test_job_endpoint_is_idempotent_and_scoped(fake):
    g = build_gateway(f"http://127.0.0.1:{fake.port}", routing=RoutingConfig(cluster_workers=("ollama",)))
    try:
        route = "/v1/cluster/jobs"
        assert g.client.post(route, json=body).status_code == 400
        assert (
            g.client.post(route, json={**body, "stream": True}, headers={"Idempotency-Key": "a"}).status_code
            == 400
        )
        head = {"Idempotency-Key": "trial"}
        r = g.client.post(route, json=body, headers=head)
        assert r.status_code == 200 and r.json()["choices"], r.text
        count = len(fake.requests)
        receipt = g.client.get(r.headers["Location"])
        assert receipt.json()["state"] == "completed"
        assert g.admin.get(r.headers["Location"]).status_code == 404
        assert receipt.json() == g.client.post(route, json=body, headers=head).json()
        assert g.client.post(route, json={**body, "max_tokens": 12}, headers=head).status_code == 409
        assert len(fake.requests) == count
    finally:
        g.gw.stop()


def test_upstream_failure_after_submission_is_never_replayed_on_a_replica():
    from contextlib import ExitStack

    from modelsaar.config import BackendConfig, ResourcePool
    from modelsaar.testing.fakebackend import FakeBackend, FakeModel

    with ExitStack() as scope:
        workers = []
        for label in ("a", "b"):
            backend = FakeBackend(
                [FakeModel("copy", ["completion"], 8192, behaviour="error_500" if label == "a" else "ok")]
            )
            backend.start()
            scope.callback(backend.stop)
            workers.append((label, backend))
        bs = tuple(
            BackendConfig(id=n, type="ollama", base_url=f"http://127.0.0.1:{f.port}", resource_pool=n)
            for n, f in workers
        )
        g = build_gateway(
            bs[0].base_url,
            backends=bs,
            resource_pools=tuple(ResourcePool(id=n) for n, f in workers),
            deployments=(),
            routing=RoutingConfig(cluster_workers=("a", "b")),
        )
        scope.callback(g.gw.stop)
        h = {"Idempotency-Key": "single-inference"}
        r = g.client.post("/v1/cluster/jobs", json=body, headers=h)
        assert r.status_code == 503 and r.json()["error"]["code"] == "worker_outcome_unknown", r.text
        counts = [len(f.requests) for n, f in workers]
        assert counts == [1, 0]
        assert g.client.get(r.headers["Location"]).json()["state"] == "uncertain"
        assert g.client.post("/v1/cluster/jobs", json=body, headers=h).status_code == 503
        assert counts == [len(f.requests) for n, f in workers]


def test_concurrent_claims_have_exactly_one_owner(ledger):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    store = Store(ledger.store.path)
    try:
        other = ClusterJobs(store, enabled=True, lease_s=3, max_jobs=2)
        barrier = threading.Barrier(2)

        def claim(db):
            barrier.wait(timeout=3)
            return db.claim("same-owner", "same-key", body, {})

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = list(pool.map(claim, (ledger, other)))
        assert attempts[0][0] == attempts[1][0]
        assert sum(j is not None for _, j in attempts) == 1
    finally:
        store.close()


def test_jobs_off_by_default(gateway):
    r = gateway.client.post("/v1/cluster/jobs", json=body, headers={"Idempotency-Key": "example"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "cluster_unavailable"


def test_worker_loss_moves_only_the_queued_job():
    import asyncio
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import ExitStack

    from modelsaar.adapters.base import AdapterError
    from modelsaar.config import BackendConfig, ResourcePool
    from modelsaar.testing.fakebackend import FakeBackend, FakeModel

    with ExitStack() as scope:
        backends = []
        for name in ("a", "b"):
            f = FakeBackend([FakeModel("replica", ["completion"], 8192)])
            f.start()
            scope.callback(f.stop)
            backends.append(
                BackendConfig(
                    id=name,
                    type="ollama",
                    base_url=f"http://127.0.0.1:{f.port}",
                    resource_pool=name,
                    max_concurrent=1,
                )
            )
        g = build_gateway(
            backends[0].base_url,
            backends=tuple(backends),
            resource_pools=tuple(
                ResourcePool(id=n, max_concurrent=1, max_queue=4, queue_timeout_s=10) for n in ("a", "b")
            ),
            deployments=(),
            routing=RoutingConfig(cluster_workers=("a", "b")),
        )
        scope.callback(g.gw.stop)
        seen = []
        entered = {n: threading.Event() for n in ("a", "b")}
        release = {n: threading.Event() for n in entered}
        offline = threading.Event()

        def instrument(name):
            a = g.router.adapters[name]
            run, health = a.chat, a.health

            async def chat(dep, body, **kw):
                msg = body["messages"][-1]["content"]
                seen.append((name, msg))
                result = await run(dep, body, **kw)
                if msg != "queued":
                    entered[name].set()
                    await asyncio.to_thread(release[name].wait, 10)
                    if name == "a":
                        raise AdapterError("worker lost after generation", kind="transport")
                return result

            async def alive():
                return (False, "worker unavailable") if name == "a" and offline.is_set() else await health()

            a.chat, a.health = chat, alive

        for n in ("a", "b"):
            instrument(n)

        def submit(key, model):
            return g.client.post(
                "/v1/cluster/jobs",
                headers={"Idempotency-Key": key},
                json={"model": model, "messages": [{"role": "user", "content": key}]},
            )

        def queued_on(name):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if g.router.admission.waiting(g.router.registry.get(name + "/replica")):
                    return True
                time.sleep(0.02)
            return False

        with ThreadPoolExecutor(max_workers=3) as pool:
            try:
                a = pool.submit(submit, "active", "a/replica")
                b = pool.submit(submit, "busy", "b/replica")
                assert entered["a"].wait(5) and entered["b"].wait(5)
                g.refresh()
                q = pool.submit(submit, "queued", "auto")
                assert queued_on("a")
                assert submit("queued", "auto").status_code == 202
                offline.set()
                release["a"].set()
                assert a.result(timeout=5).json()["error"]["code"] == "worker_outcome_unknown"
                assert queued_on("b")
                release["b"].set()
                assert b.result(timeout=5).status_code == q.result(timeout=5).status_code == 200
                assert sorted(seen) == [("a", "active"), ("b", "busy"), ("b", "queued")]
            finally:
                for e in release.values():
                    e.set()
