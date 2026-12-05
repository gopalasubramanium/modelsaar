"""Opt-in automatic eviction (expanded roadmap E2): ``backends[].lifecycle.auto_evict``.

Off by default. When on, a request (or an admin load) that does not fit its pool's memory budget may
unload idle models of opted-in backends, least recently used first, through the ordinary guarded unload.
Fixture Ollama: resident models report their footprint through /api/ps.
"""

from __future__ import annotations

import threading
import time

import pytest
from conftest import build_gateway, chat, make_models
from pydantic import ValidationError

from modelsaar.config import BackendConfig, LifecycleConfig, ResourcePool
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

GB = 1_000_000_000


def _models():
    ms = {m.name: m for m in make_models()}
    ms["small:1b"].loaded, ms["small:1b"].ps_size_bytes = True, 2 * GB
    ms["plain:3b"].loaded, ms["plain:3b"].ps_size_bytes = True, int(1.5 * GB)
    return [*ms.values(), FakeModel("mid:2b", ["completion"], 8192, parameter_size="2B", size_bytes=2 * GB)]  # ~2.3 GB estimate


@pytest.fixture
def efake():
    f = FakeBackend(_models())
    f.start()
    yield f
    f.stop()


def _gw(fake, memory_gb=5.0, extra_backends=(), **lc):
    lc.setdefault("managed", True)
    return build_gateway(
        f"http://127.0.0.1:{fake.port}",
        resource_pools=(ResourcePool(id="pool", max_concurrent=4, max_queue=2, queue_timeout_s=2.0, memory_gb=memory_gb),),
        backends=(BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool", max_concurrent=4, lifecycle=LifecycleConfig(**lc)), *extra_backends),
        deployments=(),
    )


def _unloads(fake) -> list[str]:
    return [r["model"] for r in fake.lifecycle_requests if r["keep_alive"] == 0]


def test_eviction_is_a_second_opt_in():
    with pytest.raises(ValidationError, match="auto_evict requires lifecycle.managed"):
        LifecycleConfig(auto_evict=True)
    assert LifecycleConfig().auto_evict is False and LifecycleConfig(managed=True).auto_evict is False


def test_without_the_opt_in_a_request_that_does_not_fit_is_refused(efake):
    g = _gw(efake)  # managed, but auto_evict is off
    try:
        r = chat(g, "ollama/mid:2b", "hi")  # 2.0 + 1.5 resident + 2.3 > 5
        assert r.status_code == 422 and "memory budget" in r.text
        assert efake.lifecycle_requests == [] and efake.models["plain:3b"].loaded and efake.models["small:1b"].loaded
    finally:
        g.gw.stop()


def test_the_least_recently_used_idle_model_is_unloaded_and_the_request_is_served(efake):
    g = _gw(efake, auto_evict=True)
    try:
        assert chat(g, "ollama/small:1b", "hi").status_code == 200  # small:1b was just used; plain:3b never
        n = len(efake.requests)
        r = chat(g, "ollama/mid:2b", "hi")
        assert r.status_code == 200, r.text
        assert _unloads(efake) == ["plain:3b"], "exactly one model, the least recently used"
        assert efake.models["plain:3b"].loaded is False and efake.models["small:1b"].loaded is True
        assert len(efake.requests) == n + 1
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["evictions"] == ["ollama/plain:3b"] and any("unloaded idle ollama/plain:3b" in x for x in dec["reasons"])
        hist = [(h["operation"], h["deployment"], h["outcome"]) for h in g.admin.get("/admin/lifecycle").json()["history"]]
        assert hist == [("unload", "ollama/plain:3b", "ok"), ("evict", "ollama/plain:3b", "ok")]
        assert g.admin.get("/admin/lifecycle").json()["backends"]["ollama"]["auto_evict"] == {"max_evictions_per_request": 1, "evict_min_idle_s": 0.0}
        # A request that fits evicts nothing.
        assert chat(g, "ollama/small:1b", "hi").status_code == 200 and _unloads(efake) == ["plain:3b"]
    finally:
        g.gw.stop()


def test_a_busy_or_leased_model_is_never_evicted(efake):
    efake.models["plain:3b"].behaviour = "slow"  # an in-flight request for ~1 s
    g = _gw(efake, auto_evict=True)
    try:
        t = threading.Thread(target=lambda: chat(g, "ollama/plain:3b", "hi"))
        t.start()
        time.sleep(0.3)
        # plain:3b is the least recently used but busy: the idle small:1b goes instead.
        r = chat(g, "ollama/mid:2b", "hi")
        assert r.status_code == 200, r.text
        assert _unloads(efake) == ["small:1b"] and efake.models["plain:3b"].loaded is True
        t.join()
    finally:
        efake.models["plain:3b"].behaviour = "ok"
        g.gw.stop()
    # Every possible victim is protected (one leased, one in flight): refused, nothing unloaded.
    for m in ("small:1b", "plain:3b"):
        efake.models[m].loaded = True
    efake.lifecycle_requests.clear()
    efake.models["plain:3b"].behaviour = "slow"
    g = _gw(efake, auto_evict=True)
    try:
        r = g.admin.post("/admin/lifecycle/load", json={"deployment": "ollama/small:1b", "hold_s": 60})
        assert r.status_code == 200 and r.json()["lease"], r.text
        t = threading.Thread(target=lambda: chat(g, "ollama/plain:3b", "hi"))
        t.start()
        time.sleep(0.3)
        r = chat(g, "ollama/mid:2b", "hi")
        assert r.status_code in (422, 503) and "memory budget" in r.text
        assert _unloads(efake) == [] and efake.models["small:1b"].loaded and efake.models["plain:3b"].loaded
        t.join()
    finally:
        efake.models["plain:3b"].behaviour = "ok"
        g.gw.stop()


def test_no_partial_eviction_beyond_the_per_request_limit(efake):
    """Both residents would have to go (pool 3 GB). With the default limit of one eviction nothing is
    unloaded at all; with a limit of two both are, least recently used first."""
    g = _gw(efake, memory_gb=3.0, auto_evict=True)
    try:
        r = chat(g, "ollama/mid:2b", "hi")
        assert r.status_code in (422, 503) and _unloads(efake) == []
    finally:
        g.gw.stop()
    g = _gw(efake, memory_gb=3.0, auto_evict=True, max_evictions_per_request=2)
    try:
        r = chat(g, "ollama/mid:2b", "hi")
        assert r.status_code == 200 and sorted(_unloads(efake)) == ["plain:3b", "small:1b"]
        assert sorted(g.decision(r.headers["x-modelsaar-request-id"])["evictions"]) == ["ollama/plain:3b", "ollama/small:1b"]
    finally:
        g.gw.stop()


def test_a_failed_unload_changes_nothing_and_the_request_is_refused(efake):
    efake.models["plain:3b"].behaviour = "error_500"  # the runtime refuses the unload
    efake.models["small:1b"].loaded = False  # plain:3b is the only possible victim
    g = _gw(efake, memory_gb=3.0, auto_evict=True)
    try:
        r = chat(g, "ollama/mid:2b", "hi")  # 1.5 + 2.3 > 3
        assert r.status_code in (422, 503), r.text
        assert efake.models["plain:3b"].loaded is True
        st = g.admin.get("/admin/status").json()["admission"]["pool:pool"]
        assert "ollama/plain:3b" in st["memory_resident"], "still counted: the memory was not freed"
        ops = [(h["operation"], h["outcome"]) for h in g.admin.get("/admin/lifecycle").json()["history"]]
        assert ("unload", "failed") in ops and ("evict", "refused") in ops
    finally:
        efake.models["plain:3b"].behaviour = "ok"
        g.gw.stop()


def test_models_outside_the_registry_and_backends_that_did_not_opt_in_are_never_touched(efake):
    # 1. A resident model the registry does not know fills the pool: it is counted, never unloaded.
    efake.models["small:1b"].loaded = efake.models["plain:3b"].loaded = False
    efake.ps_extra = [{"name": "stranger:9b", "model": "stranger:9b", "size": 4 * GB, "size_vram": 4 * GB}]
    g = _gw(efake, auto_evict=True)
    try:
        r = chat(g, "ollama/mid:2b", "hi")
        assert r.status_code in (422, 503) and "stranger:9b" in r.text and efake.lifecycle_requests == []
    finally:
        efake.ps_extra = []
        g.gw.stop()
    # 2. The resident model belongs to another backend in the same pool that did not opt in.
    other = FakeBackend([FakeModel("held:4b", ["completion"], 8192, loaded=True, ps_size_bytes=4 * GB)])
    other.start()
    try:
        g = _gw(
            efake, auto_evict=True,
            extra_backends=(BackendConfig(id="other", type="ollama", base_url=f"http://127.0.0.1:{other.port}", resource_pool="pool", lifecycle=LifecycleConfig(managed=True)),),
        )
        try:
            r = chat(g, "ollama/mid:2b", "hi")
            assert r.status_code in (422, 503) and "other/held:4b" in r.text
            assert other.lifecycle_requests == [] and efake.lifecycle_requests == [] and other.models["held:4b"].loaded
        finally:
            g.gw.stop()
    finally:
        other.stop()


def test_minimum_idle_time_and_admin_load_use_the_same_rules(efake):
    efake.models["small:1b"].loaded = False
    g = _gw(efake, memory_gb=3.0, auto_evict=True, evict_min_idle_s=600)
    try:
        assert chat(g, "ollama/plain:3b", "hi").status_code == 200  # used just now
        r = chat(g, "ollama/mid:2b", "hi")
        assert r.status_code in (422, 503) and _unloads(efake) == [], "used 0 s ago, minimum idle 600 s"
    finally:
        g.gw.stop()
    g = _gw(efake, memory_gb=3.0, auto_evict=True)
    try:
        r = g.admin.post("/admin/lifecycle/load", json={"deployment": "ollama/mid:2b"})
        assert r.status_code == 200, r.text
        assert _unloads(efake) == ["plain:3b"] and efake.models["mid:2b"].loaded is True
    finally:
        g.gw.stop()
