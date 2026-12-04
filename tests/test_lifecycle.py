"""Managed lifecycle: opt-in per backend, explicit operations only, leases and locks.
Fixture backends emulate Ollama's prompt-less /api/generate and llama-swap's /running + unload."""

from __future__ import annotations

import threading
import time

import pytest

from modelsaar.config import BackendConfig, DeclaredModel, LifecycleConfig, ResourcePool
from modelsaar.testing.fakebackend import FakeBackend, FakeModel
from tests.conftest import build_gateway, chat


def _gw(fake, managed=True, pool=None, **lc):
    return build_gateway(
        f"http://127.0.0.1:{fake.port}",
        resource_pools=(pool or ResourcePool(id="pool", max_concurrent=2, max_queue=2, queue_timeout_s=2.0),),
        backends=(BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool", max_concurrent=4, lifecycle=LifecycleConfig(managed=managed, **lc)),),
        deployments=(),
    )


def post(g, op, **body):
    return g.admin.post(f"/admin/lifecycle/{op}", json=body)


def test_unmanaged_backend_is_never_touched(gateway, fake):
    for op in ("load", "unload"):
        r = post(gateway, op, deployment="ollama/small:1b")
        assert r.status_code == 403 and r.json()["error"]["code"] == "backend_not_managed"
    assert fake.lifecycle_requests == []
    st = gateway.admin.get("/admin/lifecycle").json()
    assert st["backends"]["ollama"] == {"managed": False, "operations": [], "keep_alive_s": None, "max_lease_s": 3600.0, "loaded": ["ollama/small:1b"], "in_flight": {}}
    # Inference keys cannot reach lifecycle routes at all.
    assert gateway.client.get("/admin/lifecycle").status_code == 403
    assert gateway.client.post("/admin/lifecycle/unload", json={"deployment": "ollama/small:1b"}).status_code == 403


def test_load_and_unload_on_a_managed_backend(fake):
    g = _gw(fake, keep_alive_s=600)
    try:
        assert fake.models["big:27b"].loaded is False
        r = post(g, "load", deployment="ollama/big:27b")
        assert r.status_code == 200, r.text
        assert r.json()["outcome"] == "ok" and r.json()["loaded_observed"] is True and r.json()["keep_alive_s"] == 600
        assert fake.lifecycle_requests[-1] == {"model": "big:27b", "keep_alive": "600s", "has_prompt": False}
        assert g.router.registry.get("ollama/big:27b").loaded is True
        r = post(g, "unload", deployment="ollama/big:27b")
        assert r.status_code == 200 and r.json()["loaded_observed"] is False
        assert fake.lifecycle_requests[-1]["keep_alive"] == 0 and fake.models["big:27b"].loaded is False
        hist = g.admin.get("/admin/lifecycle").json()["history"]
        assert [(h["operation"], h["outcome"]) for h in hist] == [("load", "ok"), ("unload", "ok")]
        assert post(g, "load", deployment="ollama/nope").status_code == 404
        assert post(g, "load", deployment="ollama/embed:0.6b").status_code == 502  # not a generative model
    finally:
        g.gw.stop()


def test_lease_blocks_unload_until_released_or_expired(fake):
    g = _gw(fake, max_lease_s=30)
    try:
        r = post(g, "load", deployment="ollama/big:27b", hold_s=20, holder="eval-run")
        lease = r.json()["lease"]
        assert lease["holder"] == "eval-run" and 0 < lease["expires_in_s"] <= 20
        assert fake.lifecycle_requests[-1]["keep_alive"] == "20s"
        r = post(g, "unload", deployment="ollama/big:27b")
        assert r.status_code == 409 and r.json()["error"]["code"] == "deployment_leased"
        assert fake.models["big:27b"].loaded is True
        assert post(g, "load", deployment="ollama/big:27b", hold_s=31).status_code == 400  # above max_lease_s
        assert post(g, "release", lease=lease["id"]).status_code == 200
        assert post(g, "release", lease=lease["id"]).status_code == 404
        assert post(g, "unload", deployment="ollama/big:27b").status_code == 200
        # An expired lease no longer blocks.
        post(g, "load", deployment="ollama/big:27b", hold_s=0.3)
        time.sleep(0.5)
        assert post(g, "unload", deployment="ollama/big:27b").status_code == 200
    finally:
        g.gw.stop()


def test_an_active_model_is_never_unloaded(fake):
    """An in-flight request is an implicit lease: unload is refused, the stream completes untouched."""
    g = _gw(fake)
    fake.models["small:1b"].token_delay_s = 0.15
    try:
        out: dict = {}

        def run():
            with g.client.stream("POST", "/v1/chat/completions", json={"model": "ollama/small:1b", "stream": True, "messages": [{"role": "user", "content": "a b c d e f g h"}]}) as r:
                out["body"] = b"".join(r.iter_bytes()).decode()

        t = threading.Thread(target=run)
        t.start()
        time.sleep(0.4)
        r = post(g, "unload", deployment="ollama/small:1b")
        assert r.status_code == 409 and r.json()["error"]["code"] == "deployment_busy"
        assert [x for x in fake.lifecycle_requests if x["keep_alive"] == 0] == []
        t.join(20)
        assert "[DONE]" in out["body"] and '"finish_reason": "stop"' in out["body"].replace('":"', '": "')
        assert post(g, "unload", deployment="ollama/small:1b").status_code == 200
    finally:
        fake.models["small:1b"].token_delay_s = 0.0
        g.gw.stop()


def test_no_dispatch_is_admitted_while_a_deployment_drains(fake):
    """The unload holds the deployment in `draining` while the runtime call runs: a request arriving in
    that window is refused by admission instead of racing the unload."""
    g = _gw(fake)
    fake.models["small:1b"].behaviour = "slow"  # the fake's unload takes 0.6 s
    try:
        res: dict = {}
        t = threading.Thread(target=lambda: res.update(unload=post(g, "unload", deployment="ollama/small:1b")))
        t.start()
        time.sleep(0.2)
        assert g.admin.get("/admin/lifecycle").json()["draining"] == ["ollama/small:1b"]
        r = chat(g, "ollama/small:1b", "hi")
        assert r.status_code in (422, 503), r.text
        assert "unloaded by the lifecycle manager" in r.text
        t.join(10)
        assert res["unload"].status_code == 200
        assert g.admin.get("/admin/lifecycle").json()["draining"] == []
        fake.models["small:1b"].behaviour = "ok"
        assert chat(g, "ollama/small:1b", "hi").status_code == 200  # usable again (the runtime reloads on demand)
    finally:
        fake.models["small:1b"].behaviour = "ok"
        g.gw.stop()


def test_load_respects_the_pool_memory_budget_and_never_evicts(fake):
    # big:27b is ~20.7 GB by the weights estimate; the pool has 4 GB. small:1b (loaded) stays loaded.
    g = _gw(fake, pool=ResourcePool(id="pool", max_concurrent=2, memory_gb=4.0))
    try:
        n = len(fake.lifecycle_requests)
        r = post(g, "load", deployment="ollama/big:27b")
        assert r.status_code == 503 and r.json()["error"]["code"] == "admission_rejected", r.text
        assert len(fake.lifecycle_requests) == n and fake.models["small:1b"].loaded is True
    finally:
        g.gw.stop()


def test_concurrent_load_and_unload_are_serialised(fake):
    g = _gw(fake)
    fake.models["plain:3b"].behaviour = "slow"
    try:
        res: dict = {}
        t1 = threading.Thread(target=lambda: res.update(load=post(g, "load", deployment="ollama/plain:3b")))
        t1.start()
        time.sleep(0.15)
        res["unload"] = post(g, "unload", deployment="ollama/plain:3b")  # waits for the load's lock
        t1.join(10)
        assert res["load"].status_code == 200 and res["unload"].status_code == 200
        ops = [x["keep_alive"] for x in fake.lifecycle_requests if x["model"] == "plain:3b"]
        assert ops == [None, 0], "the unload ran strictly after the load finished"
        assert fake.models["plain:3b"].loaded is False
    finally:
        fake.models["plain:3b"].behaviour = "ok"
        g.gw.stop()


def test_cli_lifecycle_status_and_refusal(fake, capsys):
    from modelsaar import cli
    from modelsaar.config import write_config_atomic

    g = _gw(fake)
    try:
        write_config_atomic(g.gw.cfg, g.tmp / "config.yaml")
        cli.main(["--config", str(g.tmp / "config.yaml"), "lifecycle", "load", "ollama/big:27b", "--hold", "30"])
        assert '"outcome": "ok"' in capsys.readouterr().out
        cli.main(["--config", str(g.tmp / "config.yaml"), "lifecycle", "status"])
        out = capsys.readouterr().out
        assert "managed=True" in out and "lease lease_" in out
        with pytest.raises(SystemExit) as e:
            cli.main(["--config", str(g.tmp / "config.yaml"), "lifecycle", "unload", "ollama/big:27b"])
        assert "deployment_leased" in str(e.value)
    finally:
        g.gw.stop()


# ------------------------------------------------------------------ llama-swap composition
@pytest.fixture
def swap():
    f = FakeBackend([FakeModel("qwen-coder", ["completion", "tools"], 32768, size_bytes=9_000_000_000), FakeModel("gemma", ["completion"], 8192, size_bytes=5_000_000_000)], flavor="llamaswap")
    f.start()
    yield f
    f.stop()


def _swap_gw(swap, managed):
    models = (DeclaredModel(name="qwen-coder", context_length=32768, memory_gb_estimate=9.0), DeclaredModel(name="gemma", context_length=8192, memory_gb_estimate=5.0))
    return build_gateway(
        f"http://127.0.0.1:{swap.port}",
        resource_pools=(ResourcePool(id="pool", max_concurrent=1, max_queue=2, queue_timeout_s=2.0),),
        backends=(BackendConfig(id="swap", type="openai_compatible", base_url=f"http://127.0.0.1:{swap.port}/v1", resource_pool="pool", models=models, lifecycle=LifecycleConfig(managed=managed)),),
        deployments=(),
    )


def test_llama_swap_residency_is_observed_and_unload_is_per_model(swap):
    g = _swap_gw(swap, managed=True)
    try:
        dep = g.router.registry.get("swap/qwen-coder")
        assert dep.raw_metadata["server_flavor"] == "llama-swap" and dep.loaded is False
        assert chat(g, "swap/qwen-coder", "hi").status_code == 200  # llama-swap starts it on the first request
        g.gw.run(g.router.refresh_residency())
        assert g.router.registry.get("swap/qwen-coder").loaded is True and g.router.registry.get("swap/gemma").loaded is False
        st = g.admin.get("/admin/lifecycle").json()["backends"]["swap"]
        assert st["operations"] == ["unload"] and st["loaded"] == ["swap/qwen-coder"]
        r = post(g, "load", deployment="swap/gemma")
        assert r.status_code == 501 and r.json()["error"]["code"] == "lifecycle_unsupported"
        r = post(g, "unload", deployment="swap/qwen-coder")
        assert r.status_code == 200 and r.json()["loaded_observed"] is False
        assert swap.lifecycle_requests == [{"model": "qwen-coder", "keep_alive": 0, "via": "llama-swap"}]
    finally:
        g.gw.stop()


def test_llama_swap_unmanaged_still_reports_residency_but_refuses_unload(swap):
    g = _swap_gw(swap, managed=False)
    try:
        chat(g, "swap/gemma", "hi")
        g.gw.run(g.router.refresh_residency())
        assert g.router.registry.get("swap/gemma").loaded is True
        assert post(g, "unload", deployment="swap/gemma").status_code == 403 and swap.lifecycle_requests == []
    finally:
        g.gw.stop()
