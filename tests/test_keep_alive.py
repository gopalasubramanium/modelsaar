"""WO 3.1: the operator's keep_alive for chat on an Ollama runtime.

``backends[].keep_alive_s`` (overridden per deployment by ``deployments[].keep_alive_s``; managed Ollama backends
only) is applied after a chat answer by the documented prompt-less native ``POST /api/generate``
(docs/clients/ollama.md), in the background. That call loads a model that is not resident, so it is sent only
after a fresh residency listing shows the model resident, under the model's lifecycle lock, and inside a
reservation taken at once (no queueing, no eviction, within the pool's budget); otherwise the refresh is skipped
with a value-free record. A client's own ``keep_alive`` stays refused, nothing is sent when nothing is configured,
a drain or a running lifecycle operation is never undone, and a lease is never shortened. Fixture backends only:
a real Ollama run is NOT RUN here.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

import pytest
from conftest import build_gateway, chat, stream_events
from pydantic import ValidationError

from modelsaar.adapters.base import AdapterError
from modelsaar.adapters.ollama import OllamaAdapter
from modelsaar.config import (
    KEEP_ALIVE_MAX_S,
    BackendConfig,
    Capabilities,
    Config,
    DeploymentOverride,
    LifecycleConfig,
    ResourcePool,
)
from modelsaar.registry import Deployment

CANARY = "WO31-CANARY-4b8e2d1f9a7c"
MANAGED = LifecycleConfig(managed=True)


def _backend(fake, **kw) -> BackendConfig:
    kw.setdefault("lifecycle", MANAGED)
    return BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool", max_concurrent=4, **kw)


def _gw(fake, deployments=(), pool=None, **backend_kw):
    return build_gateway(
        f"http://127.0.0.1:{fake.port}",
        resource_pools=(pool or ResourcePool(id="pool", max_concurrent=2, max_queue=2, queue_timeout_s=2.0),),
        backends=(_backend(fake, **backend_kw),),
        deployments=deployments,
    )


def _settle(g) -> None:
    """Wait for the background keep_alive calls started so far."""
    g.gw.run(g.router.adapters["ollama"].settle_keep_alive())


def _keep_alive_calls(fake, model: str) -> list[dict]:
    return [r for r in fake.lifecycle_requests if r["model"] == model]


def _forwarded_fields(fake, model: str) -> list[list[str]]:
    return [r["fields"] for r in fake.requests if r["model"] == model]


async def _record_send(sent: list[int], n: int) -> None:
    sent.append(n)


def _refresh(g, dep_id: str, configured: int = 300) -> tuple[str, list[int]]:
    """Run the guarded refresh directly with a recording ``send`` (nothing reaches the runtime)."""
    sent: list[int] = []
    dep = g.router.registry.get(dep_id)
    outcome = g.gw.run(g.router.lifecycle.keep_alive_after_chat(dep, configured, lambda n: _record_send(sent, n)))
    return outcome, sent


# --------------------------------------------------------------------------- #
# The configured value reaches the backend
# --------------------------------------------------------------------------- #
def test_backend_keep_alive_s_reaches_the_fake_backend_after_a_chat_answer(fake):
    g = _gw(fake, keep_alive_s=300)
    try:
        r = chat(g, "ollama/small:1b", "hello")
        assert r.status_code == 200, r.text
        _settle(g)
        assert _keep_alive_calls(fake, "small:1b") == [{"model": "small:1b", "keep_alive": "300s", "has_prompt": False}]
        # The inference request itself still goes to the OpenAI-compatible endpoint without the field.
        fields = _forwarded_fields(fake, "small:1b")
        assert fields and all("keep_alive" not in f for f in fields)
        assert g.router.lifecycle.keep_alive_counts == {"sent": 1}
    finally:
        g.gw.stop()


def test_deployment_keep_alive_s_overrides_the_backend_keep_alive_s(fake):
    # The fake's Ollama flavour does not mark a model resident when it answers; a real runtime has the model
    # loaded after answering. Make big:27b resident, as the refresh only runs for a model the runtime lists.
    fake.models["big:27b"].loaded = True
    g = _gw(fake, deployments=(DeploymentOverride(backend="ollama", model="small:1b", keep_alive_s=45),), keep_alive_s=300)
    try:
        assert g.router.registry.get("ollama/small:1b").keep_alive_s == 45
        assert g.router.registry.get("ollama/big:27b").keep_alive_s == 300
        assert chat(g, "ollama/small:1b", "hello").status_code == 200
        assert chat(g, "ollama/big:27b", "hello").status_code == 200
        _settle(g)
        assert [c["keep_alive"] for c in _keep_alive_calls(fake, "small:1b")] == ["45s"]
        assert [c["keep_alive"] for c in _keep_alive_calls(fake, "big:27b")] == ["300s"]
    finally:
        g.gw.stop()


def test_deployment_keep_alive_s_alone_applies_only_to_that_deployment(fake):
    g = _gw(fake, deployments=(DeploymentOverride(backend="ollama", model="small:1b", keep_alive_s=7200),))
    try:
        assert chat(g, "ollama/small:1b", "hello").status_code == 200
        assert chat(g, "ollama/plain:3b", "hello").status_code == 200
        _settle(g)
        assert _keep_alive_calls(fake, "small:1b") == [{"model": "small:1b", "keep_alive": "7200s", "has_prompt": False}]
        assert _keep_alive_calls(fake, "plain:3b") == []
    finally:
        g.gw.stop()


def test_streamed_chat_sends_keep_alive_after_the_stream_closes(fake):
    g = _gw(fake, keep_alive_s=120)
    try:
        r = chat(g, "ollama/small:1b", "hello there", stream=True)
        assert r.status_code == 200
        assert stream_events(r)[-1] == "data: [DONE]"
        deadline = time.monotonic() + 5
        while not _keep_alive_calls(fake, "small:1b") and time.monotonic() < deadline:
            time.sleep(0.02)
        _settle(g)
        assert _keep_alive_calls(fake, "small:1b") == [{"model": "small:1b", "keep_alive": "120s", "has_prompt": False}]
        assert [f for f in _forwarded_fields(fake, "small:1b") if "keep_alive" in f] == []
    finally:
        g.gw.stop()


def test_failed_answer_sends_no_keep_alive(fake):
    fake.models["small:1b"].behaviour = "error_500"
    g = _gw(fake, keep_alive_s=300)
    try:
        r = chat(g, "ollama/small:1b", "hello")
        assert r.status_code >= 500
        _settle(g)
        assert _keep_alive_calls(fake, "small:1b") == []
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# No setting: no field, no call
# --------------------------------------------------------------------------- #
def test_no_keep_alive_setting_sends_no_keep_alive_call_and_no_field(gateway, fake):
    assert gateway.router.registry.get("ollama/small:1b").keep_alive_s is None
    assert chat(gateway, "ollama/small:1b", "hello").status_code == 200
    r = chat(gateway, "ollama/small:1b", "hello", stream=True)
    assert r.status_code == 200 and stream_events(r)[-1] == "data: [DONE]"
    time.sleep(0.2)
    _settle(gateway)
    assert fake.lifecycle_requests == []
    fields = _forwarded_fields(fake, "small:1b")
    assert len(fields) == 2 and all("keep_alive" not in f for f in fields)
    assert gateway.router.lifecycle.keep_alive_counts == {}


def test_keep_alive_is_never_sent_for_a_non_generative_deployment():
    a = OllamaAdapter(BackendConfig(id="ollama", type="ollama", base_url="http://127.0.0.1:1", keep_alive_s=60, lifecycle=MANAGED), {"127.0.0.1:1"})
    for role, expected in (("generative", 60), ("embedding", None), ("decision", None), ("ocr", None), ("rerank", None), ("guardrail", None)):
        dep = Deployment(id=f"ollama/m-{role}", backend_id="ollama", backend_type="ollama", model="m", role=role, keep_alive_s=60)
        assert a._keep_alive_for(dep) == expected, role
    assert a._keep_alive_for(Deployment(id="ollama/m", backend_id="ollama", backend_type="ollama", model="m", role="generative")) is None


def test_keep_alive_without_the_lifecycle_guard_sends_nothing(caplog):
    """An adapter whose guard is not installed never sends the call (it could load a model outside admission)."""
    caplog.set_level(logging.DEBUG, logger="modelsaar.adapters.ollama")
    a = OllamaAdapter(BackendConfig(id="ollama", type="ollama", base_url="http://127.0.0.1:1", keep_alive_s=60, lifecycle=MANAGED), {"127.0.0.1:1"})
    dep = Deployment(id="ollama/m", backend_id="ollama", backend_type="ollama", model="m", role="generative", keep_alive_s=60)
    calls: list[int] = []

    async def spy(d: Deployment, n: int) -> None:
        calls.append(n)

    a._send_keep_alive = spy  # type: ignore[method-assign]

    async def run() -> None:
        assert a.keep_alive_runner is None
        a._schedule_keep_alive(dep)
        await a.settle_keep_alive()
        await a.aclose()

    asyncio.run(run())
    assert calls == []
    assert [(rec.levelno, rec.getMessage()) for rec in caplog.records] == [(logging.DEBUG, "keep_alive for ollama/m: skipped_no_guard")]


# --------------------------------------------------------------------------- #
# A client's keep_alive stays refused exactly as before
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("configured", [None, 300])
@pytest.mark.parametrize("stream", [False, True])
def test_client_keep_alive_field_is_still_refused_and_nothing_is_forwarded(fake, configured, stream):
    g = _gw(fake, **({} if configured is None else {"keep_alive_s": configured}))
    try:
        r = chat(g, "ollama/small:1b", "hello", keep_alive="24h", stream=stream)
        assert r.status_code == 400, r.text
        err = r.json()["error"]
        assert "keep_alive" in err["message"] and "unsupported request field" in err["message"]
        _settle(g)
        assert fake.requests == [] or all(r["model"] != "small:1b" for r in fake.requests)
        assert _keep_alive_calls(fake, "small:1b") == []
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# Config semantics
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("value", [0, -1, KEEP_ALIVE_MAX_S + 1, 1.5, "5m", True])
def test_keep_alive_s_out_of_range_or_not_whole_seconds_is_a_config_error(value):
    with pytest.raises(ValidationError, match="keep_alive_s"):
        BackendConfig(id="o", type="ollama", base_url="http://127.0.0.1:1", keep_alive_s=value, lifecycle=MANAGED)
    with pytest.raises(ValidationError, match="keep_alive_s"):
        DeploymentOverride(backend="o", model="m", keep_alive_s=value)


def test_keep_alive_s_bounds_are_one_second_and_seven_days():
    assert KEEP_ALIVE_MAX_S == 604800
    for v in (1, 604800):
        assert BackendConfig(id="o", type="ollama", base_url="http://127.0.0.1:1", keep_alive_s=v, lifecycle=MANAGED).keep_alive_s == v
        assert DeploymentOverride(backend="o", model="m", keep_alive_s=v).keep_alive_s == v
    assert BackendConfig(id="o", type="ollama", base_url="http://127.0.0.1:1").keep_alive_s is None
    assert DeploymentOverride(backend="o", model="m").keep_alive_s is None


def test_keep_alive_s_on_an_openai_compatible_backend_is_a_config_error():
    with pytest.raises(ValidationError, match="keep_alive_s is supported only on type: ollama backends"):
        BackendConfig(id="v", type="openai_compatible", base_url="http://127.0.0.1:1", keep_alive_s=60, lifecycle=MANAGED)


def test_keep_alive_s_needs_a_managed_backend():
    with pytest.raises(ValidationError, match=r"backend o: keep_alive_s needs lifecycle.managed: true"):
        BackendConfig(id="o", type="ollama", base_url="http://127.0.0.1:1", keep_alive_s=60)
    with pytest.raises(ValidationError, match=r"backend o: keep_alive_s needs lifecycle.managed: true"):
        BackendConfig(id="o", type="ollama", base_url="http://127.0.0.1:1", keep_alive_s=60, lifecycle=LifecycleConfig(managed=False))
    assert BackendConfig(id="o", type="ollama", base_url="http://127.0.0.1:1", keep_alive_s=60, lifecycle=MANAGED).lifecycle.managed is True


def test_deployment_keep_alive_s_needs_a_configured_managed_ollama_backend():
    backends = (
        BackendConfig(id="o", type="ollama", base_url="http://127.0.0.1:1", lifecycle=MANAGED),
        BackendConfig(id="u", type="ollama", base_url="http://127.0.0.1:3"),
        BackendConfig(id="v", type="openai_compatible", base_url="http://127.0.0.1:2"),
    )
    Config(backends=backends, deployments=(DeploymentOverride(backend="o", model="m", keep_alive_s=60),))
    with pytest.raises(ValidationError, match=r"keep_alive_s needs a configured type: ollama backend \(backend 'v' is openai_compatible\)"):
        Config(backends=backends, deployments=(DeploymentOverride(backend="v", model="m", keep_alive_s=60),))
    with pytest.raises(ValidationError, match=r"backend 'nope' is not configured"):
        Config(backends=backends, deployments=(DeploymentOverride(backend="nope", model="m", keep_alive_s=60),))
    with pytest.raises(ValidationError, match=r"deployments\[u/m\]: keep_alive_s needs lifecycle.managed: true on backend 'u'"):
        Config(backends=backends, deployments=(DeploymentOverride(backend="u", model="m", keep_alive_s=60),))
    # An override without keep_alive_s keeps its old meaning on any backend.
    Config(backends=backends, deployments=(DeploymentOverride(backend="v", model="m", capabilities=Capabilities(tools="supported")),))
    Config(backends=backends, deployments=(DeploymentOverride(backend="u", model="m", capabilities=Capabilities(tools="supported")),))


def test_keep_alive_s_does_not_change_the_lifecycle_load_keep_alive_or_the_fingerprint(fake):
    g = _gw(fake, keep_alive_s=300)
    plain = build_gateway(f"http://127.0.0.1:{fake.port}", backends=(_backend(fake),), deployments=())
    try:
        st = g.admin.get("/admin/lifecycle").json()["backends"]["ollama"]
        assert st["keep_alive_s"] is None  # lifecycle.keep_alive_s (explicit loads) is a separate setting
        for dep_id in ("ollama/small:1b", "ollama/big:27b"):
            assert g.router.registry.get(dep_id).fingerprint == plain.router.registry.get(dep_id).fingerprint
    finally:
        g.gw.stop()
        plain.gw.stop()


# --------------------------------------------------------------------------- #
# Safety: residency, admission, drains, lifecycle operations and leases
# --------------------------------------------------------------------------- #
def test_keep_alive_is_skipped_while_the_model_drains_or_a_lifecycle_operation_runs(fake):
    g = _gw(fake, keep_alive_s=300)
    try:
        lm = g.router.lifecycle
        dep = g.router.registry.get("ollama/small:1b")
        sent: list[tuple[int, bool]] = []

        async def send(n: int) -> None:
            # The call runs under the model's lifecycle lock, so an unload that comes later waits for it.
            sent.append((n, lm._lock_for(dep).locked()))

        # Bounded: a refresh that waited for the lock instead of skipping would deadlock here, so fail instead.
        async def while_draining() -> str:
            g.router.admission.draining.add(dep.id)
            try:
                return await asyncio.wait_for(lm.keep_alive_after_chat(dep, 300, send), 5)
            finally:
                g.router.admission.draining.discard(dep.id)

        async def while_locked() -> str:
            async with lm._lock_for(dep):
                return await asyncio.wait_for(lm.keep_alive_after_chat(dep, 300, send), 5)

        assert g.gw.run(while_draining()) == "skipped_draining"
        assert g.gw.run(while_locked()) == "skipped_lifecycle_operation"
        assert sent == []
        assert g.gw.run(lm.keep_alive_after_chat(dep, 300, send)) == "sent"
        assert sent == [(300, True)]
        assert not lm._lock_for(dep).locked()
        # Through the adapter's path while draining: nothing reaches the runtime.
        adapter = g.router.adapters["ollama"]
        assert adapter.keep_alive_runner == lm.keep_alive_after_chat

        async def chat_path_while_draining() -> None:
            g.router.admission.draining.add(dep.id)
            try:
                adapter._schedule_keep_alive(dep)
                await adapter.settle_keep_alive()
            finally:
                g.router.admission.draining.discard(dep.id)

        g.gw.run(chat_path_while_draining())
        assert _keep_alive_calls(fake, "small:1b") == []
        assert lm.keep_alive_counts == {"sent": 1, "skipped_draining": 2, "skipped_lifecycle_operation": 1}
    finally:
        g.gw.stop()


def test_keep_alive_is_skipped_for_a_model_that_is_not_resident(fake):
    g = _gw(fake, keep_alive_s=300)
    try:
        assert fake.models["plain:3b"].loaded is False
        assert _refresh(g, "ollama/plain:3b") == ("skipped_not_resident", [])
        # The registry still says loaded, but the runtime's fresh listing says otherwise: the listing decides.
        dep = g.router.registry.get("ollama/small:1b")
        assert dep.loaded is True
        fake.models["small:1b"].loaded = False
        assert _refresh(g, "ollama/small:1b") == ("skipped_not_resident", [])
        assert fake.lifecycle_requests == []
        assert fake.models["small:1b"].loaded is False and fake.models["plain:3b"].loaded is False
    finally:
        g.gw.stop()


def test_keep_alive_is_skipped_when_residency_cannot_be_read(fake):
    g = _gw(fake, keep_alive_s=300)
    try:
        adapter = g.router.adapters["ollama"]

        async def unreadable():
            return None

        adapter.loaded_models = unreadable  # type: ignore[method-assign]
        assert _refresh(g, "ollama/small:1b") == ("skipped_residency_unknown", [])
        assert fake.lifecycle_requests == []
    finally:
        g.gw.stop()


def test_keep_alive_never_queues_for_a_slot(fake):
    g = _gw(fake, pool=ResourcePool(id="pool", max_concurrent=1, max_queue=4, queue_timeout_s=30.0), keep_alive_s=300)
    try:
        adm = g.router.admission
        dep = g.router.registry.get("ollama/small:1b")
        busy = g.gw.run(adm.acquire(dep))  # the pool's only slot is taken
        try:
            t0 = time.monotonic()
            assert _refresh(g, "ollama/small:1b") == ("skipped_no_free_slot", [])
            assert time.monotonic() - t0 < 5  # refused at once, not after the 30 s queue timeout
            assert adm.stats()["pool:pool"] == {"limit": 1, "active": 1, "waiting": 0, "uncertain": 0}
        finally:
            g.gw.run(busy.release())
        # A free slot with a request waiting for it is not taken either: a refresh never overtakes the queue.
        pool = adm._pools["pool"]
        pool.waiting += 1
        try:
            assert _refresh(g, "ollama/small:1b") == ("skipped_no_free_slot", [])
        finally:
            pool.waiting -= 1
        assert _refresh(g, "ollama/small:1b") == ("sent", [300])
        assert adm.stats()["pool:pool"]["active"] == 0 and adm.holders(dep) == 0
        assert fake.lifecycle_requests == []  # the recording send above never reached the runtime
    finally:
        g.gw.stop()


def test_keep_alive_never_evicts_and_stays_within_the_pool_budget(fake):
    # small:1b (0.7 GB) is resident in a pool whose budget is 0.5 GB, with automatic eviction switched on:
    # an ordinary request would try to make room; the refresh must not.
    g = _gw(
        fake,
        pool=ResourcePool(id="pool", max_concurrent=2, max_queue=2, queue_timeout_s=2.0, memory_gb=0.5),
        keep_alive_s=300,
        lifecycle=LifecycleConfig(managed=True, auto_evict=True),
    )
    try:
        adm = g.router.admission
        assert adm.make_room is not None
        made_room: list[str] = []

        async def spy(dep):
            made_room.append(dep.id)
            return []

        adm.make_room = spy
        assert adm.memory_blocker(g.router.registry.get("ollama/small:1b")).startswith("memory budget")
        assert _refresh(g, "ollama/small:1b") == ("skipped_memory_budget", [])
        assert made_room == []
        assert fake.lifecycle_requests == []  # no unload, no load
    finally:
        g.gw.stop()


def test_keep_alive_refresh_does_not_change_the_least_recently_used_time(fake):
    g = _gw(fake, keep_alive_s=300)
    try:
        adm = g.router.admission
        adm.last_used["ollama/small:1b"] = 12.5
        assert _refresh(g, "ollama/small:1b") == ("sent", [300])
        assert adm.last_used["ollama/small:1b"] == 12.5
    finally:
        g.gw.stop()


def test_keep_alive_is_skipped_on_an_unmanaged_backend_at_run_time(gateway):
    # The config refuses keep_alive_s there; the guard checks again rather than trusting the config alone.
    assert gateway.router.adapters["ollama"].cfg.lifecycle.managed is False
    assert _refresh(gateway, "ollama/small:1b") == ("skipped_unmanaged", [])


def test_a_later_unload_waits_for_the_keep_alive_call_and_wins(fake):
    fake.models["small:1b"].behaviour = "slow"  # the fake's /api/generate takes 0.6 s
    g = _gw(fake, keep_alive_s=300)
    try:
        lm = g.router.lifecycle
        adapter = g.router.adapters["ollama"]
        dep = g.router.registry.get("ollama/small:1b")

        async def keep_alive_then_unload() -> dict:
            adapter._schedule_keep_alive(dep)
            await asyncio.sleep(0.1)  # the keep_alive call holds the model's lock now
            return await lm.unload(dep.id)

        g.gw.run(keep_alive_then_unload())
        assert [c["keep_alive"] for c in _keep_alive_calls(fake, "small:1b")] == ["300s", 0]
    finally:
        g.gw.stop()


def test_keep_alive_never_shortens_an_explicit_lease(fake):
    g = _gw(fake, keep_alive_s=60, lifecycle=LifecycleConfig(managed=True, max_lease_s=3600))
    try:
        r = g.admin.post("/admin/lifecycle/load", json={"deployment": "ollama/big:27b", "hold_s": 900, "holder": "wo31"})
        assert r.status_code == 200, r.text
        assert chat(g, "ollama/big:27b", "hello").status_code == 200
        assert chat(g, "ollama/small:1b", "hello").status_code == 200
        _settle(g)
        calls = _keep_alive_calls(fake, "big:27b")
        assert calls[0]["keep_alive"] == "900s"  # the explicit load (max of hold_s and lifecycle.keep_alive_s)
        after_chat = calls[1]["keep_alive"]
        assert len(calls) == 2 and after_chat.endswith("s") and 880 <= int(after_chat[:-1]) <= 900
        # A model without a lease gets the configured value.
        assert [c["keep_alive"] for c in _keep_alive_calls(fake, "small:1b")] == ["60s"]
        assert g.router.lifecycle.keep_alive_counts == {"sent": 1, "sent_lease": 1}
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# Value-free logs and records
# --------------------------------------------------------------------------- #
def test_keep_alive_logs_name_the_deployment_and_never_the_prompt_or_answer(fake, caplog):
    caplog.set_level(logging.DEBUG, logger="modelsaar")
    g = _gw(fake, keep_alive_s=300)
    try:
        r = chat(g, "ollama/small:1b", f"remember {CANARY}")
        assert r.status_code == 200
        _settle(g)
        ours = [rec.getMessage() for rec in caplog.records if rec.name == "modelsaar.adapters.ollama"]
        assert ours == ["keep_alive for ollama/small:1b: sent"]
        assert all(CANARY not in rec.getMessage() for rec in caplog.records)
    finally:
        g.gw.stop()


def test_keep_alive_records_are_value_free_and_shown_in_lifecycle_status(fake):
    g = _gw(fake, keep_alive_s=300)
    try:
        assert chat(g, "ollama/small:1b", f"remember {CANARY}").status_code == 200
        _settle(g)
        assert _refresh(g, "ollama/plain:3b") == ("skipped_not_resident", [])
        st = g.admin.get("/admin/lifecycle").json()
        ka = st["keep_alive_refresh"]
        assert ka["counts"] == {"sent": 1, "skipped_not_resident": 1}
        assert [(x["deployment"], x["outcome"]) for x in ka["recent"]] == [("ollama/small:1b", "sent"), ("ollama/plain:3b", "skipped_not_resident")]
        assert all(set(x) == {"at", "deployment", "outcome"} for x in ka["recent"])
        assert CANARY not in json.dumps(st)
        assert st["history"] == []  # refreshes do not push loads and unloads out of the lifecycle history
    finally:
        g.gw.stop()


def test_keep_alive_failure_is_logged_with_the_error_kind_only(fake, caplog):
    caplog.set_level(logging.DEBUG, logger="modelsaar.adapters.ollama")
    g = _gw(fake, keep_alive_s=300)
    try:
        adapter = g.router.adapters["ollama"]

        async def refused(dep: Deployment, n: int) -> None:
            raise AdapterError(f"cannot connect to ollama: {CANARY}", kind="connect")

        adapter._send_keep_alive = refused  # type: ignore[method-assign]
        assert chat(g, "ollama/small:1b", "hello").status_code == 200
        _settle(g)
        assert [(rec.levelno, rec.getMessage()) for rec in caplog.records] == [(logging.WARNING, "keep_alive for ollama/small:1b: failed_connect")]
        assert g.router.lifecycle.keep_alive_counts == {"failed_connect": 1}
        assert CANARY not in json.dumps(g.admin.get("/admin/lifecycle").json())
        # The reservation taken for the refresh was released.
        assert g.router.admission.holders(g.router.registry.get("ollama/small:1b")) == 0
    finally:
        g.gw.stop()
