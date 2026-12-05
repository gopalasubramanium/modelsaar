"""Resident-memory evidence for pool budgets (Ollama /api/ps `size` / `size_vram`).

What is pinned here: the units per pool kind, that an observation replaces a weights-only estimate only
while the model is resident, that a cold model and a failed residency query fall back conservatively,
that one physical model is counted once, that resident models outside the registry are counted, and
that nothing in admission ever loads a model to measure it.
"""

from __future__ import annotations

import time

import pytest
from conftest import build_gateway, chat

from modelsaar.adapters.ollama import memory_observation
from modelsaar.config import AdmissionConfig, BackendConfig, Config, ResourcePool
from modelsaar.registry import Deployment, observation_gb
from modelsaar.routing.admission import Admission
from modelsaar.routing.router import Router
from modelsaar.store import Store

GB = 1_000_000_000


# --------------------------------------------------------------------------- #
# Units and parsing
# --------------------------------------------------------------------------- #
def test_ps_entry_is_parsed_strictly():
    o = memory_observation({"size": 6591830464, "size_vram": 5333539264, "context_length": 4096})
    assert o["size"] == 6591830464 and o["size_vram"] == 5333539264 and o["context_length"] == 4096
    assert o["source"] == "ollama /api/ps" and o["observed_at"] > 0
    # The GPU share cannot exceed the whole; a nonsensical pair is clamped, not trusted.
    assert memory_observation({"size": 2 * GB, "size_vram": 5 * GB})["size_vram"] == 2 * GB
    # Not numbers, negative, boolean, or a running model of size 0: no observation at all.
    for bad in ({}, {"size": "6GB"}, {"size": -1}, {"size": True}, {"size": 0}, {"size": None, "size_vram": None}, {"size": float("inf")}, {"size": float("nan")}):
        assert memory_observation(bad) == {}, bad
    # Only the GPU share reported: kept (a gpu pool can use it), and no size is invented.
    assert "size" not in memory_observation({"size_vram": GB})


@pytest.mark.parametrize(
    "kind,expected",
    [("unified", 6.0), ("gpu", 4.5), ("cpu", 1.5), ("remote", None)],
)
def test_units_follow_the_pool_kind(kind, expected):
    """`size` is the whole loaded model, `size_vram` the part in GPU memory (docs.ollama.com/api/ps)."""
    assert observation_gb({"size": 6 * GB, "size_vram": int(4.5 * GB)}, kind) == expected


def test_units_when_the_runtime_reports_only_one_figure():
    assert observation_gb({"size": 6 * GB}, "gpu") == 6.0  # GPU share unknown: the whole can only overcount
    assert observation_gb({"size": 6 * GB}, "cpu") == 6.0
    assert observation_gb({"size_vram": 4 * GB}, "unified") is None
    assert _dep(est=7.0, loaded=True, obs={"size_vram": 4 * GB}).pool_memory("unified")[0] == 7.0
    assert observation_gb({"size_vram": 4 * GB}, "cpu") is None  # nothing to subtract from
    for bad in (float("nan"), float("inf"), -1, True, "6"):
        assert observation_gb({"size": bad}, "unified") is None, bad
    assert observation_gb({}, "unified") is None


def _dep(did="b/m", est=1.0, prov="weights file size x1.15", loaded=False, obs=None, endpoint="http://h:1", pool="p") -> Deployment:
    backend, model = did.split("/", 1)
    return Deployment(id=did, backend_id=backend, backend_type="ollama", model=model, endpoint=endpoint, resource_pool=pool,
                      memory_gb_estimate=est, memory_estimate_provenance=prov, loaded=loaded, memory_observation=obs or {})


def test_resident_model_is_counted_at_the_observation_in_both_directions():
    big = {"size": 9 * GB, "size_vram": 9 * GB, "source": "ollama /api/ps"}
    # Undercount fixed: a 1 GB weights estimate, 9 GB resident (a large context allocation).
    gb, src = _dep(est=1.0, loaded=True, obs=big).pool_memory("unified")
    assert gb == 9.0 and src.startswith("observed: ollama /api/ps")
    # No overcount either: the estimate (x1.15) was above what the runtime reports.
    gb, src = _dep(est=5.0, loaded=True, obs={"size": 4 * GB, "source": "ollama /api/ps"}).pool_memory("unified")
    assert gb == 4.0 and src.startswith("observed")
    # An operator override is a floor, never undercut by an observation ...
    gb, src = _dep(est=12.0, prov="operator override", loaded=True, obs=big).pool_memory("unified")
    assert gb == 12.0 and "operator override" in src and "9.0" in src
    # ... but an observation above it wins.
    assert _dep(est=2.0, prov="operator override", loaded=True, obs=big).pool_memory("unified")[0] == 9.0
    # The 0.2.0 behaviour is one switch away.
    assert _dep(est=1.0, loaded=True, obs=big).pool_memory("unified", "estimate") == (1.0, "weights file size x1.15")


def test_cold_model_falls_back_conservatively():
    last = {"size": 9 * GB, "source": "ollama /api/ps"}
    # Never below what it was last seen to occupy ...
    gb, src = _dep(est=1.0, loaded=False, obs=last).pool_memory("unified")
    assert gb == 9.0 and src.startswith("last observed") and "not resident now" in src
    # ... and never below the static estimate when the last observation was smaller.
    assert _dep(est=5.0, loaded=False, obs={"size": 4 * GB}).pool_memory("unified")[0] == 5.0
    # Never observed: the static estimate; nothing known: unknown.
    assert _dep(est=1.0).pool_memory("unified") == (1.0, "weights file size x1.15")
    assert _dep(est=None, prov="").pool_memory("unified") == (None, "unknown")
    # A gpu pool with a model that sits entirely on the CPU while resident counts 0 for it, truthfully.
    assert _dep(est=3.0, loaded=True, obs={"size": 3 * GB, "size_vram": 0}).pool_memory("gpu")[0] == 0.0


# --------------------------------------------------------------------------- #
# Admission accounting
# --------------------------------------------------------------------------- #
def _admission(members: list[Deployment], **pool) -> Admission:
    p = ResourcePool(id="p", max_concurrent=4, **pool)
    backends = [BackendConfig(id=b, type="ollama", base_url="http://127.0.0.1:1", resource_pool="p") for b in sorted({d.backend_id for d in members})]
    a = Admission(AdmissionConfig(), [p], backends)
    a.pool_members = lambda pool_id: [d for d in members if d.resource_pool == pool_id]
    return a


def test_one_physical_model_is_counted_once_across_backend_entries():
    """Two backend entries pointing at the same server list the same resident model twice."""
    obs = {"size": 6 * GB, "source": "ollama /api/ps"}
    a1 = _dep("a/m", est=5.0, loaded=True, obs=obs)
    b1 = _dep("b/m", est=5.0, loaded=True, obs=obs)  # same endpoint, same model
    other = _dep("b/n", est=1.0)
    adm = _admission([a1, b1, other], memory_gb=8.0)
    v = adm.memory_view(other)
    assert v["estimated_gb"] == 7.0 and v["fits"], v  # 6 (once) + 1, not 13
    assert "counted once" in v["sources"]["b/m"]["source"] or "counted once" in v["sources"]["a/m"]["source"]
    # A different server with a model of the same name is another physical model.
    c1 = _dep("c/m", est=5.0, loaded=True, obs=obs, endpoint="http://other:1")
    assert _admission([a1, c1, other], memory_gb=8.0).memory_view(other)["estimated_gb"] == 13.0


def test_resident_models_outside_the_registry_are_counted_and_a_failed_query_keeps_them():
    cand = _dep("a/small", est=1.0)
    adm = _admission([cand], memory_gb=4.0)
    assert adm.memory_blocker(cand) is None
    adm.observe_unattributed("a", "http://h:1", {"stranger:latest": {"size": int(3.5 * GB)}})
    why = adm.memory_blocker(cand)
    assert why and "resident outside the registry: a/stranger:latest 3.5 GB" in why, why
    # A failed residency query (None) is not "nothing else is resident".
    adm.observe_unattributed("a", "http://h:1", None)
    assert adm.memory_blocker(cand)
    # A successful, empty observation clears it.
    adm.observe_unattributed("a", "http://h:1", {})
    assert adm.memory_blocker(cand) is None
    # A model that *is* a deployment is not also counted as unattributed (no double count).
    res = _dep("a/big", est=2.0, loaded=True, obs={"size": 2 * GB})
    adm2 = _admission([cand, res], memory_gb=4.0)
    adm2.observe_unattributed("a", "http://h:1", {"big": {"size": 2 * GB}})
    assert adm2.memory_view(cand)["estimated_gb"] == 3.0


def test_unattributed_of_unknown_size_follows_the_pool_policy_and_estimate_mode_ignores_observations():
    cand = _dep("a/small", est=1.0)
    for policy, blocked in (("allow", False), ("reject", True)):
        adm = _admission([cand], memory_gb=4.0, unknown_memory_policy=policy)
        adm.observe_unattributed("a", "http://h:1", {"mystery": {}})
        assert bool(adm.memory_blocker(cand)) is blocked, policy
    legacy = _admission([cand, _dep("a/res", est=1.0, loaded=True, obs={"size": 9 * GB})], memory_gb=4.0, memory_evidence="estimate")
    legacy.observe_unattributed("a", "http://h:1", {"stranger": {"size": 9 * GB}})
    v = legacy.memory_view(cand)
    assert v["estimated_gb"] == 2.0 and v["unattributed"] == [] and v["fits"]


def test_pool_units_in_admission_gpu_pool_counts_only_the_gpu_share():
    split = _dep("a/split", est=6.0, loaded=True, obs={"size": 6 * GB, "size_vram": 2 * GB})
    cand = _dep("a/small", est=1.0)
    assert _admission([split, cand], memory_gb=4.0, kind="gpu").memory_view(cand)["estimated_gb"] == 3.0
    assert _admission([split, cand], memory_gb=4.0, kind="unified").memory_view(cand)["estimated_gb"] == 7.0
    assert _admission([split, cand], memory_gb=4.0, kind="cpu").memory_view(cand)["estimated_gb"] == 5.0


# --------------------------------------------------------------------------- #
# Through the gateway (fake Ollama over real HTTP)
# --------------------------------------------------------------------------- #
def _pool(**kw) -> tuple[ResourcePool, ...]:
    return (ResourcePool(id="pool", max_concurrent=4, **kw),)


def _blockers(r, dep: str) -> list[str]:
    assert r.status_code == 422, r.text
    return r.json()["error"]["modelsaar"]["blockers"][dep]


def test_observed_resident_size_closes_the_weights_only_undercount(fake):
    """plain:3b is resident and occupies 3.6 GB (context allocation) although its weights estimate is
    ~0.8 GB. With a 4 GB pool, small:1b (~0.8 GB) no longer fits; with estimates only it would."""
    fake.models["small:1b"].loaded = False
    fake.models["plain:3b"].loaded = True
    fake.models["plain:3b"].ps_size_bytes = int(3.6 * GB)
    g = build_gateway(f"http://127.0.0.1:{fake.port}", resource_pools=_pool(memory_gb=4.0))
    try:
        n = len(fake.requests)
        b = _blockers(chat(g, "ollama/small:1b", "hi"), "ollama/small:1b")
        assert any("memory budget" in x and "ollama/plain:3b" in x for x in b), b
        assert len(fake.requests) == n  # refused before dispatch
        st = g.admin.get("/admin/status").json()["admission"]["pool:pool"]
        assert st["memory_evidence"] == "observed" and st["kind"] == "unified"
        assert st["memory_resident"]["ollama/plain:3b"] == {"gb": 3.6, "source": "observed: ollama /api/ps"}
        # The resident model itself is served: its own footprint is already in the count (no double count).
        assert chat(g, "ollama/plain:3b", "hi").status_code == 200
    finally:
        g.gw.stop()
    legacy = build_gateway(f"http://127.0.0.1:{fake.port}", resource_pools=_pool(memory_gb=4.0, memory_evidence="estimate"))
    try:
        assert chat(legacy, "ollama/small:1b", "hi").status_code == 200
    finally:
        legacy.gw.stop()


def test_transient_ps_failure_keeps_the_observation_and_cold_fallback_never_loads(fake):
    m = fake.models["plain:3b"]
    m.loaded, m.ps_size_bytes = True, int(3.6 * GB)
    fake.models["small:1b"].loaded = False
    g = build_gateway(f"http://127.0.0.1:{fake.port}", resource_pools=_pool(memory_gb=4.0))
    try:
        assert chat(g, "ollama/small:1b", "hi").status_code == 422
        # 1) /api/ps starts failing: the last observation stays in force (never "nothing is resident",
        #    never back to the weights-only figure).
        fake.ps_fail = True
        g.refresh()
        time.sleep(0.8)  # at least one cheap residency refresh as well
        d = g.router.registry.get("ollama/plain:3b")
        assert d.loaded and d.memory_observation["size"] == int(3.6 * GB)
        assert chat(g, "ollama/small:1b", "hi").status_code == 422
        # 2) The runtime answers again and the model is gone: it is no longer counted as resident ...
        fake.ps_fail = False
        m.loaded = False
        g.refresh()
        assert not g.router.registry.get("ollama/plain:3b").loaded
        assert chat(g, "ollama/small:1b", "hi").status_code == 200
        # ... but as a cold candidate it is counted at what it was last seen to occupy (3.6 GB + the now
        #     assumed-resident small:1b does not fit 4 GB), not at its 0.8 GB weights estimate.
        loads_before = len(fake.lifecycle_requests)
        n = len(fake.requests)
        b = _blockers(chat(g, "ollama/plain:3b", "hi"), "ollama/plain:3b")
        assert any("last observed: ollama /api/ps" in x for x in b), b
        # Admission measured nothing by loading: no load call, no request reached the runtime.
        assert len(fake.lifecycle_requests) == loads_before == 0
        assert len(fake.requests) == n
    finally:
        g.gw.stop()


def test_resident_model_unknown_to_the_registry_blocks_and_releases(fake):
    g = build_gateway(f"http://127.0.0.1:{fake.port}", resource_pools=_pool(memory_gb=4.0))
    try:
        assert chat(g, "ollama/small:1b", "hi").status_code == 200
        fake.ps_extra = [{"name": "pulled-later:7b", "model": "pulled-later:7b", "size": int(3.5 * GB), "size_vram": int(3.5 * GB)}]
        g.refresh()
        b = _blockers(chat(g, "ollama/plain:3b", "hi"), "ollama/plain:3b")
        assert any("resident outside the registry: ollama/pulled-later:7b 3.5 GB" in x for x in b), b
        st = g.admin.get("/admin/status").json()["admission"]["pool:pool"]
        assert st["memory_unattributed"] == [{"backend": "ollama", "model": "pulled-later:7b"}]
        fake.ps_extra = []
        g.refresh()
        assert chat(g, "ollama/plain:3b", "hi").status_code == 200
    finally:
        g.gw.stop()


def test_last_observation_survives_a_restart_per_fingerprint(tmp_path):
    """The state DB keeps the last observation for the same checkpoint only (numbers, no content)."""
    cfg = Config(resource_pools=(ResourcePool(id="p", memory_gb=8.0),), backends=(BackendConfig(id="b", type="ollama", base_url="http://127.0.0.1:1", resource_pool="p"),))
    store = Store(tmp_path / "state.db")
    r1 = Router(cfg, store)
    d = _dep("b/m", est=1.0, loaded=True, obs=memory_observation({"size": 5 * GB, "size_vram": 5 * GB, "context_length": 32768}))
    d.compute_fingerprint()
    r1._memory_observation_memory(d)
    r2 = Router(cfg, store)  # "after a restart": a fresh registry, the same state DB
    cold = _dep("b/m", est=1.0)
    cold.compute_fingerprint()
    r2._memory_observation_memory(cold)
    assert cold.memory_observation["size"] == 5 * GB and cold.memory_observation["context_length"] == 32768
    assert cold.pool_memory("unified")[0] == 5.0
    other = _dep("b/m", est=1.0)
    other.digest = "another-checkpoint"
    other.compute_fingerprint()
    r2._memory_observation_memory(other)
    assert other.memory_observation == {}  # another checkpoint under the same name inherits nothing
    store.close()
