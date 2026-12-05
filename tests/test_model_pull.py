"""Opt-in model downloads (expanded roadmap E3): ``backends[].lifecycle.allow_pull`` + ``pull_allowlist``.

Admin only, never started by an inference request; exact-name allowlist; pinned digest enforced at
discovery; store budget checked before any transfer; one pull per backend; cancellable. Fixture Ollama
with a scripted registry — no real download happens in these tests.
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from conftest import build_gateway, chat, make_models
from pydantic import ValidationError

from modelsaar.config import BackendConfig, LifecycleConfig, PullAllow, ResourcePool
from modelsaar.pulls import PullError, PullManager
from modelsaar.testing.fakebackend import FakeBackend

GOOD = "a" * 64
OTHER = "b" * 64
MB = 1_000_000


@pytest.fixture
def pfake():
    f = FakeBackend(make_models())
    f.pullable["new:1b"] = {"digest": "sha256:" + GOOD, "layers": [600 * MB, 100 * MB]}
    f.start()
    yield f
    f.stop()


def _gw(fake, allowlist=(PullAllow(model="new:1b", digest=GOOD),), **lc):
    lc.setdefault("managed", True)
    lc.setdefault("allow_pull", True)
    return build_gateway(
        f"http://127.0.0.1:{fake.port}",
        resource_pools=(ResourcePool(id="pool", max_concurrent=4, max_queue=2, queue_timeout_s=2.0),),
        backends=(BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool", max_concurrent=4, lifecycle=LifecycleConfig(pull_allowlist=allowlist, **lc)),),
        deployments=(),
    )


def pull(g, model="new:1b", backend="ollama"):
    return g.admin.post("/admin/lifecycle/pull", json={"backend": backend, "model": model})


def job(g) -> dict:
    return g.admin.get("/admin/lifecycle").json()["backends"]["ollama"]["pull"]["job"]


def wait(g, timeout=10.0) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        j = job(g)
        if j and j["state"] not in ("running", "verifying"):
            return j
        time.sleep(0.03)
    raise AssertionError(f"the pull did not end: {job(g)}")


def routable(g) -> set[str]:
    return {d.id for d in g.gw.router.registry.all()}


def test_configuration_is_explicit_and_validated():
    for bad, why in (
        ({"allow_pull": True, "pull_allowlist": ["new:1b"]}, "requires lifecycle.managed"),
        ({"managed": True, "allow_pull": True}, "non-empty lifecycle.pull_allowlist"),
        ({"managed": True, "pull_allowlist": ["new"]}, "explicit tag"),
        ({"managed": True, "pull_allowlist": ["http://evil.example/x:1"]}, "explicit tag"),
        ({"managed": True, "pull_allowlist": [{"model": "new:1b", "digest": "abc"}]}, "SHA-256"),
        ({"managed": True, "pull_allowlist": ["new:1b", "new:1b"]}, "more than once"),
        ({"managed": True, "pull_allowlist": ["new:1b"], "pull_store_budget_gb": 10}, "size_gb on every"),
    ):
        with pytest.raises(ValidationError, match=why):
            LifecycleConfig(**bad)
    lc = LifecycleConfig(managed=True, allow_pull=True, pull_allowlist=["new:1b", {"model": "hf.co/org/repo:Q4_K_M", "digest": "sha256:" + GOOD.upper(), "size_gb": 4}])
    assert [e.model for e in lc.pull_allowlist] == ["new:1b", "hf.co/org/repo:Q4_K_M"] and lc.pull_entry("new:1b").digest is None
    assert LifecycleConfig().allow_pull is False and LifecycleConfig(managed=True).allow_pull is False


def test_off_by_default_admin_only_and_never_from_inference(pfake):
    g = _gw(pfake, allow_pull=False)  # managed, an allowlist prepared, the switch off
    try:
        r = pull(g)
        assert r.status_code == 403 and r.json()["error"]["code"] == "pull_not_enabled"
        b = g.admin.get("/admin/lifecycle").json()["backends"]["ollama"]
        assert "pull" not in b and b["operations"] == ["load", "unload"]
        assert g.client.post("/admin/lifecycle/pull", json={"backend": "ollama", "model": "new:1b"}).status_code in (401, 403), "an API key is not the admin key"
    finally:
        g.gw.stop()
    g = _gw(pfake, managed=False, allow_pull=False, allowlist=())
    try:
        assert pull(g).json()["error"]["code"] == "backend_not_managed"
    finally:
        g.gw.stop()
    g = _gw(pfake)
    try:
        # A request for a model that is allow-listed but absent is an ordinary unknown model. No download.
        r = chat(g, "ollama/new:1b", "hi")
        assert r.status_code == 404 and r.json()["error"]["code"] == "model_not_found"
        assert chat(g, "auto", "hi").status_code == 200
        assert pull(g, model="other:1b").json()["error"]["code"] == "pull_not_allowed"
        assert pull(g, model="new").json()["error"]["code"] == "pull_not_allowed", "no tag guessing"
        assert pull(g, backend="nope").status_code == 404
        assert g.admin.post("/admin/lifecycle/pull", json={"backend": "ollama", "model": "new:1b", "insecure": True}).status_code == 400
    finally:
        g.gw.stop()
    assert pfake.pull_requests == [], "none of this reached the runtime's pull API"


def test_an_allow_listed_pull_appears_in_discovery_at_the_pinned_digest(pfake):
    g = _gw(pfake)
    try:
        assert "ollama/new:1b" not in routable(g)
        r = pull(g)
        assert r.status_code == 202 and r.json()["state"] == "running" and r.json()["pinned"] is True, r.text
        j = wait(g)
        assert j["state"] == "ok" and j["observed_digest"] == GOOD and j["model_present"] is True and j["removed"] is None, j
        assert j["bytes_total_reported"] == 700 * MB and j["bytes_completed"] == 700 * MB and j["layers"] == 2
        assert pfake.pull_requests == [{"model": "new:1b", "fields": ["model", "stream"], "insecure": None}], "the name and nothing else; never insecure"
        dep = g.gw.router.registry.get("ollama/new:1b")
        assert dep is not None and dep.digest == "sha256:" + GOOD
        assert chat(g, "ollama/new:1b", "hi").status_code == 200
        hist = [(h["operation"], h["deployment"], h["outcome"]) for h in g.admin.get("/admin/lifecycle").json()["history"]]
        assert ("pull", "ollama/new:1b", "ok") in hist
        # Asking again transfers nothing.
        r = pull(g)
        assert r.status_code == 200 and r.json()["state"] == "ok" and "nothing was transferred" in r.json()["detail"]
        assert len(pfake.pull_requests) == 1 and pfake.delete_requests == []
        b = g.admin.get("/admin/lifecycle").json()["backends"]["ollama"]
        assert b["operations"] == ["load", "pull", "unload"] and b["pull"]["allowlist"] == [{"model": "new:1b", "pinned": True, "size_gb": None}]
    finally:
        g.gw.stop()


def test_an_over_budget_pull_is_refused_before_any_transfer(pfake):
    listed = sum(m.size_bytes for m in pfake.models.values()) / 1e9
    g = _gw(pfake, allowlist=(PullAllow(model="new:1b", digest=GOOD, size_gb=0.7),), pull_store_budget_gb=round(listed + 0.5, 2))
    try:
        r = pull(g)
        assert r.status_code == 507 and r.json()["error"]["code"] == "pull_over_budget" and "Nothing was transferred" in r.text
        assert pfake.pull_requests == [] and job(g) is None
    finally:
        g.gw.stop()
    g = _gw(pfake, allowlist=(PullAllow(model="new:1b", digest=GOOD, size_gb=0.7),), pull_store_budget_gb=round(listed + 1.0, 2))
    try:
        assert pull(g).status_code == 202 and wait(g)["state"] == "ok"
    finally:
        g.gw.stop()


def test_a_transfer_larger_than_declared_is_cancelled(pfake):
    pfake.pullable["new:1b"]["delay_s"] = 0.02
    g = _gw(pfake, allowlist=(PullAllow(model="new:1b", digest=GOOD, size_gb=0.3),))  # the registry serves 0.7 GB
    try:
        assert pull(g).status_code == 202
        j = wait(g)
        assert j["state"] == "over_size" and j["model_present"] is False and "declared size_gb=0.3" in j["detail"], j
        assert pfake.pulls_cut == ["new:1b"] and "new:1b" not in pfake.models and "ollama/new:1b" not in routable(g)
    finally:
        g.gw.stop()


def test_a_digest_mismatch_is_quarantined_without_deleting_a_mutable_name(pfake):
    g = _gw(pfake, allowlist=(PullAllow(model="new:1b", digest=OTHER),))
    try:
        assert pull(g).status_code == 202
        j = wait(g)
        assert j["state"] == "digest_mismatch" and j["observed_digest"] == GOOD
        assert j["removed"] is False and j["model_present"] is True
        assert "ollama/new:1b" not in routable(g)
        assert chat(g, "ollama/new:1b", "hi").status_code == 404
        assert pull(g).json()["error"]["code"] == "digest_mismatch"
        assert len(pfake.pull_requests) == 1 and pfake.delete_requests == []
    finally:
        g.gw.stop()


def test_a_pinned_name_is_routable_only_at_its_pin_whoever_installed_it(pfake):
    """The operator (or anything else) put a model with a pinned name into the store at another digest."""
    pfake.models["small:1b"].store_digest = "sha256:" + OTHER
    g = _gw(pfake, allowlist=(PullAllow(model="small:1b", digest=GOOD), PullAllow(model="plain:3b")))
    try:
        assert "ollama/small:1b" not in routable(g) and "ollama/plain:3b" in routable(g) and "ollama/big:27b" in routable(g)
        assert "ollama/small:1b" in g.admin.get("/admin/lifecycle").json()["backends"]["ollama"]["pull"]["withheld"]
        # At the pinned digest it is registered at the next discovery.
        pfake.models["small:1b"].store_digest = "sha256:" + GOOD
        g.gw.run(g.gw.router.refresh())
        assert "ollama/small:1b" in routable(g) and g.admin.get("/admin/lifecycle").json()["backends"]["ollama"]["pull"]["withheld"] == {}
        assert pfake.pull_requests == [] and pfake.delete_requests == []
    finally:
        pfake.models["small:1b"].store_digest = None
        g.gw.stop()


def test_one_pull_per_backend_and_cancel_leaves_no_entry(pfake):
    pfake.pullable["new:1b"]["delay_s"] = 0.25
    pfake.pullable["second:1b"] = {"digest": "sha256:" + OTHER, "layers": [10 * MB]}
    g = _gw(pfake, allowlist=(PullAllow(model="new:1b", digest=GOOD), PullAllow(model="second:1b")))
    try:
        assert pull(g).status_code == 202
        time.sleep(0.3)
        assert job(g)["state"] == "running" and job(g)["status"].startswith("pulling")
        r = pull(g, model="second:1b")
        assert r.status_code == 409 and r.json()["error"]["code"] == "pull_in_progress"
        r = g.admin.post("/admin/lifecycle/pull-cancel", json={"backend": "ollama"})
        assert r.status_code == 200 and r.json()["state"] == "cancelled" and r.json()["model_present"] is False, r.text
        assert "partially downloaded layers" in r.json()["detail"]
        deadline = time.time() + 3
        while time.time() < deadline and not pfake.pulls_cut:
            time.sleep(0.02)
        assert pfake.pulls_cut == ["new:1b"] and "new:1b" not in pfake.models and "ollama/new:1b" not in routable(g)
        assert g.admin.post("/admin/lifecycle/pull-cancel", json={"backend": "ollama"}).json()["error"]["code"] == "pull_not_running"
        # The backend is free again; an unpinned entry is registered and says that it was not pinned.
        assert pull(g, model="second:1b").status_code == 202
        j = wait(g)
        assert j["state"] == "ok" and j["pinned"] is False and "no digest was pinned" in j["detail"] and "ollama/second:1b" in routable(g)
    finally:
        g.gw.stop()


def test_runtime_errors_and_a_stalled_pull_end_as_failed(pfake):
    pfake.pullable["broken:1b"] = {"digest": "sha256:" + GOOD, "layers": [10 * MB], "error": "unexpected EOF"}
    pfake.pullable["stuck:1b"] = {"digest": "sha256:" + GOOD, "layers": [10 * MB], "delay_s": 1.5}
    g = _gw(pfake, allowlist=tuple(PullAllow(model=m) for m in ("broken:1b", "missing:1b", "stuck:1b")), pull_stall_timeout_s=0.3)
    try:
        for model, text in (("broken:1b", "unexpected EOF"), ("missing:1b", "manifest"), ("stuck:1b", "reported nothing about the pull for 0.3s")):
            assert pull(g, model=model).status_code == 202
            j = wait(g)
            assert j["state"] == "failed" and text in j["detail"] and j["model_present"] is False, j
            assert f"ollama/{model}" not in routable(g)
        assert pfake.delete_requests == []
    finally:
        g.gw.stop()


def test_a_pull_interrupted_by_a_restart_is_reported_and_can_be_resumed_or_cancelled(pfake):
    g = _gw(pfake)
    try:
        router = g.gw.router
        if router.store is None:
            pytest.skip("this fixture gateway has no state database")
        # What a gateway that stopped mid-pull leaves behind.
        router.store.set_meta("pull:ollama", json.dumps({"id": "pull_old", "backend": "ollama", "model": "new:1b", "holder": "admin", "state": "running", "started_at": time.time() - 60, "updated_at": time.time() - 30, "pinned_digest": GOOD}))
        router.lifecycle.pulls = PullManager(router, router.lifecycle._record)  # what a restart constructs
        j = job(g)
        assert j["state"] == "interrupted" and j["id"] == "pull_old" and "restarted during this pull" in j["detail"] and j["model_present"] is None
        r = g.admin.post("/admin/lifecycle/pull-cancel", json={"backend": "ollama"})
        assert r.status_code == 200 and r.json()["state"] == "cancelled" and r.json()["model_present"] is False
        # Or resume: the same request again (the runtime resumes its partial layers).
        router.store.set_meta("pull:ollama", json.dumps({"id": "pull_old", "backend": "ollama", "model": "new:1b", "holder": "admin", "state": "verifying", "started_at": time.time() - 60, "updated_at": time.time() - 30, "pinned_digest": GOOD}))
        router.lifecycle.pulls = PullManager(router, router.lifecycle._record)
        assert job(g)["state"] == "interrupted"
        assert pull(g).status_code == 202 and wait(g)["state"] == "ok" and "ollama/new:1b" in routable(g)
    finally:
        g.gw.stop()


def test_overlapping_store_preflight_and_verification_are_owned(pfake, monkeypatch):
    g = _gw(pfake)
    try:
        manager = g.gw.router.lifecycle.pulls
        adapter = g.gw.router.adapters["ollama"]
        real_list = adapter.list_store

        async def scenario():
            listing_started = asyncio.Event()
            resume_listing = asyncio.Event()
            verifying = asyncio.Event()
            finish_verification = asyncio.Event()
            calls = 0

            async def coordinated_list():
                nonlocal calls
                calls += 1
                if calls == 1:
                    listing_started.set()
                    await asyncio.wait_for(resume_listing.wait(), 5)
                elif calls == 2:
                    verifying.set()
                    await asyncio.wait_for(finish_verification.wait(), 5)
                return await real_list()

            monkeypatch.setattr(adapter, "list_store", coordinated_list)
            first = asyncio.create_task(manager.start("ollama", "new:1b"))
            await asyncio.wait_for(listing_started.wait(), 5)
            with pytest.raises(PullError, match="already handling"):
                await manager.start("ollama", "new:1b")
            resume_listing.set()
            assert (await first)[0] == 202
            await asyncio.wait_for(verifying.wait(), 5)
            cancel = asyncio.create_task(manager.cancel("ollama"))
            await asyncio.sleep(0)
            finish_verification.set()
            assert (await cancel)["state"] == "ok"  # transfer had already finished
            assert (await manager.start("ollama", "new:1b"))[0] == 200

        g.gw.run(scenario())
        assert len(pfake.pull_requests) == 1 and pfake.delete_requests == []
    finally:
        g.gw.stop()


def test_store_budget_requires_known_sizes(pfake, monkeypatch):
    g = _gw(pfake, allowlist=(PullAllow(model="new:1b", size_gb=0.1),), pull_store_budget_gb=1)
    try:
        async def unknown_size():
            return {"existing:1b": {"size": None, "digest": GOOD}}

        monkeypatch.setattr(g.gw.router.adapters["ollama"], "list_store", unknown_size)
        assert pull(g).status_code == 507
        assert pfake.pull_requests == []
    finally:
        g.gw.stop()

def test_cancel_before_the_transfer_task_starts_and_retry(pfake):
    g = _gw(pfake)
    try:
        manager = g.gw.router.lifecycle.pulls

        async def scenario():
            status, _ = await manager.start("ollama", "new:1b")
            assert status == 202
            assert (await manager.cancel("ollama"))["state"] == "cancelled"

        g.gw.run(scenario())
        assert pfake.pull_requests == []
        assert pull(g).status_code == 202 and wait(g)["state"] == "ok"
    finally:
        g.gw.stop()


def test_two_backend_names_for_one_store_share_download_ownership_and_pins(pfake):
    url = f"http://127.0.0.1:{pfake.port}"
    pfake.pullable["new:1b"]["delay_s"] = 0.15
    managed = LifecycleConfig(managed=True, allow_pull=True, pull_allowlist=(PullAllow(model="new:1b", digest=OTHER),))
    alias = managed.model_copy(update={"pull_allowlist": (PullAllow(model="new:1b"),)})
    g = build_gateway(url, backends=tuple(BackendConfig(id=bid, type="ollama", base_url=url, resource_pool="pool", lifecycle=lc)
                                          for bid, lc in [("ollama", managed), ("alias", alias)]), deployments=())
    try:
        assert pull(g).status_code == 202
        assert pull(g, backend="alias").json()["error"]["code"] == "pull_in_progress"
        assert wait(g)["state"] == "digest_mismatch"
        assert "ollama/new:1b" not in routable(g) and "alias/new:1b" not in routable(g)
        assert pull(g, backend="alias").status_code == 409
        restored = PullManager(g.gw.router, lambda *args: {})
        assert restored.quarantined("alias", "new:1b")
        assert len(pfake.pull_requests) == 1 and pfake.delete_requests == []
    finally:
        g.gw.stop()
