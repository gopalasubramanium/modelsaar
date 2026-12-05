"""Admin placement selects an eligible replica and runs the normal managed load path on one backend."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager

import pytest
from conftest import build_gateway

from modelsaar.config import BackendConfig, LifecycleConfig, ResourcePool, RoutingConfig
from modelsaar.testing.fakebackend import FakeBackend, FakeModel


@contextmanager
def cluster(*, budget=(0.4, 3), managed=(True, True), workers=("mac", "gx"), loaded=(False, False)):
    with ExitStack() as stack:
        fakes, backends, pools = {}, [], []
        for n, name in enumerate(("mac", "gx")):
            fake = FakeBackend(
                [
                    FakeModel(
                        "page:1b",
                        ["completion"],
                        4096,
                        parameter_size="1B",
                        size_bytes=1_000_000_000,
                        loaded=loaded[n],
                    )
                ]
            )
            fake.start()
            stack.callback(fake.stop)
            fakes[name] = fake
            backends.append(
                BackendConfig(
                    id=name,
                    type="ollama",
                    base_url=f"http://127.0.0.1:{fake.port}",
                    lifecycle=LifecycleConfig(managed=managed[n]),
                    resource_pool=name,
                )
            )
            pools.append(
                ResourcePool(
                    id=name, kind="unified", max_concurrent=1, memory_gb=budget[n], memory_margin_gb=0.1
                )
            )
        g = build_gateway(
            backends[0].base_url,
            backends=tuple(backends),
            resource_pools=tuple(pools),
            deployments=(),
            routing=RoutingConfig(cluster_workers=workers),
        )
        stack.callback(g.gw.stop)
        yield g, fakes


def test_placement_targets_known_capacity_and_holds_real_lease():
    with cluster() as (g, f):
        r = g.admin.post("/admin/lifecycle/place", json={"deployment": "mac/page:1b", "hold_s": 30})
        assert r.status_code == 200, r.text
        view = r.json()
        assert (
            view["worker"] == "gx"
            and view["pool"] == "gx"
            and view["budget_gb"] == 3
            and view["loaded_observed"]
        )
        assert "mac/page:1b" in view["excluded"] and view["lease"]["deployment"] == "gx/page:1b"
        assert not f["mac"].lifecycle_requests and len(f["gx"].lifecycle_requests) == 1
        assert g.admin.post("/admin/lifecycle/unload", json={"deployment": "gx/page:1b"}).status_code == 409
        assert (
            g.admin.post("/admin/lifecycle/release", json={"lease": view["lease"]["id"]}).status_code == 200
        )


@pytest.mark.parametrize(
    "kwargs,status",
    [
        ({"workers": ()}, 403),
        ({"budget": (0.4, 0.5)}, 422),
        ({"managed": (True, False)}, 422),
        ({"workers": ("mac",)}, 422),
    ],
)
def test_refused_placement_never_loads(kwargs, status):
    with cluster(**kwargs) as (g, f):
        assert g.client.post("/admin/lifecycle/place", json={"deployment": "mac/page:1b"}).status_code == 403
        r = g.admin.post("/admin/lifecycle/place", json={"deployment": "mac/page:1b"})
        assert r.status_code == status, r.text
        assert all(not v.lifecycle_requests for v in f.values())


def test_placement_prefers_feasible_resident_replica_and_validates_schema():
    with cluster(budget=(8, 3), loaded=(False, True)) as (g, f):
        for body in (
            {"deployment": "mac/page:1b", "hold_s": True},
            {"deployment": "mac/page:1b", "worker": "other"},
        ):
            assert g.admin.post("/admin/lifecycle/place", json=body).status_code == 400
        r = g.admin.post("/admin/lifecycle/place", json={"deployment": "mac/page:1b"})
        assert r.status_code == 200 and r.json()["worker"] == "gx", r.text
        assert not f["mac"].lifecycle_requests

def test_same_name_with_other_weights_does_not_qualify():
    with cluster() as (g, fakes):
        g.router.registry.get("gx/page:1b").identity = "different verified digest"
        response = g.admin.post("/admin/lifecycle/place", json={"deployment": "mac/page:1b"})
        assert response.status_code == 422 and response.json()["error"]["code"] == "no_eligible_worker"
        assert all(not fake.lifecycle_requests for fake in fakes.values())


def test_registry_change_during_admission_never_loads_substituted_model():
    with cluster() as (g, fakes):
        acquire = g.router.admission.acquire

        async def change_identity(dep, **kwargs):
            reservation = await acquire(dep, **kwargs)
            dep.identity = "changed while queued"
            dep.compute_fingerprint()
            return reservation

        g.router.admission.acquire = change_identity
        response = g.admin.post("/admin/lifecycle/place", json={"deployment": "mac/page:1b"})
        assert response.status_code == 409 and response.json()["error"]["code"] == "placement_changed"
        assert g.router.admission.holders(g.router.registry.get("gx/page:1b")) == 0
        assert all(not fake.lifecycle_requests for fake in fakes.values())

def test_unobserved_load_returns_receipt_and_does_not_load_another_replica():
    with cluster(budget=(6, 3)) as (g, fakes):
        refresh = g.router.refresh_residency
        calls = 0

        async def partial_observation():
            nonlocal calls
            calls += 1
            await refresh()
            if calls >= 2:
                for adapter in g.router.adapters.values():
                    adapter.last_residency_observation_ok = False

        g.router.refresh_residency = partial_observation
        r = g.admin.post("/admin/lifecycle/place", json={"deployment": "mac/page:1b", "hold_s": 30})
        assert r.status_code == 202, r.text
        assert r.json()["placement_state"] == "unconfirmed" and not r.json()["loaded_observed"] and r.json()["lease"]["id"]
        assert sum(len(fake.lifecycle_requests) for fake in fakes.values()) == 1
