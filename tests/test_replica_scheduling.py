"""Scheduling across hosts: verified replicas (same model identity on two backends) share load."""

from __future__ import annotations

import threading
import time

import pytest

from modelsaar.config import BackendConfig, ResourcePool, RoutingConfig
from modelsaar.testing.fakebackend import FakeBackend, FakeModel
from tests.conftest import build_gateway, chat


@pytest.fixture
def hosts():
    a = FakeBackend([FakeModel("qwen:8b", ["completion", "tools"], 8192, parameter_size="8B"), FakeModel("other:8b", ["completion"], 8192, parameter_size="8B")])
    b = FakeBackend([FakeModel("qwen:8b", ["completion", "tools"], 8192, parameter_size="8B")])
    a.start()
    b.start()
    yield a, b
    a.stop()
    b.stop()


def _gw(a, b, mode="least_loaded", queue=2):
    return build_gateway(
        f"http://127.0.0.1:{a.port}",
        resource_pools=(ResourcePool(id="host-a", max_concurrent=1, max_queue=queue, queue_timeout_s=5.0), ResourcePool(id="host-b", max_concurrent=1, max_queue=queue, queue_timeout_s=5.0)),
        backends=(
            BackendConfig(id="a", type="ollama", base_url=f"http://127.0.0.1:{a.port}", resource_pool="host-a"),
            BackendConfig(id="b", type="ollama", base_url=f"http://127.0.0.1:{b.port}", resource_pool="host-b"),
        ),
        deployments=(),
        routing=RoutingConfig(replica_scheduling=mode),
    )


def _busy(g, dep, n=1):
    def run():
        with g.client.stream("POST", "/v1/chat/completions", json={"model": dep, "stream": True, "messages": [{"role": "user", "content": "a b c d e f g h i j k l"}]}) as r:
            b"".join(r.iter_bytes())

    ts = [threading.Thread(target=run) for _ in range(n)]
    for t in ts:
        t.start()
    time.sleep(0.4)
    return ts


def test_replicas_are_identified_by_identity_and_the_idle_host_is_chosen(hosts):
    a, b = hosts
    g = _gw(a, b)
    a.models["qwen:8b"].token_delay_s = b.models["qwen:8b"].token_delay_s = 0.15
    try:
        da, db = g.router.registry.get("a/qwen:8b"), g.router.registry.get("b/qwen:8b")
        assert da.identity and da.identity == db.identity and da.fingerprint != db.fingerprint
        first = chat(g, "auto", "hello there").headers["x-modelsaar-deployment"]
        assert first in ("a/qwen:8b", "b/qwen:8b")
        other = "b/qwen:8b" if first == "a/qwen:8b" else "a/qwen:8b"
        ts = _busy(g, first)
        r = chat(g, "auto", "hello there")
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert r.headers["x-modelsaar-deployment"] == other, "the request went to the idle host instead of queueing"
        assert dec["scheduling"]["policy"] == "least_loaded" and dec["scheduling"]["replicas"][0] == other and dec["scheduling"]["occupancy"][first] >= 1.0
        assert any("replica scheduling" in x for x in dec["reasons"])
        assert "a/other:8b" not in dec["scheduling"]["replicas"], "a different model is never a replica"
        for t in ts:
            t.join(20)
    finally:
        g.gw.stop()


def test_off_by_default_and_continuity_is_never_rescheduled(hosts):
    a, b = hosts
    a.models["qwen:8b"].token_delay_s = b.models["qwen:8b"].token_delay_s = 0.15
    g = _gw(a, b, mode="off")
    try:
        first = chat(g, "auto", "hello there").headers["x-modelsaar-deployment"]
        ts = _busy(g, first)
        r = chat(g, "auto", "hello there")
        assert r.headers["x-modelsaar-deployment"] == first and g.decision(r.headers["x-modelsaar-request-id"])["scheduling"] == {}
        for t in ts:
            t.join(20)
    finally:
        g.gw.stop()
    g = _gw(a, b)
    try:
        h = {"X-ModelSaar-Session": "s1"}
        p1 = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]}, headers=h)
        pinned = p1.headers["x-modelsaar-deployment"]
        ts = _busy(g, pinned)
        p2 = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": "again"}]}, headers=h)
        assert p2.headers["x-modelsaar-deployment"] == pinned, "a pinned session waits for its deployment"
        assert g.decision(p2.headers["x-modelsaar-request-id"])["scheduling"] == {}
        for t in ts:
            t.join(20)
    finally:
        g.gw.stop()


def test_spillover_when_admission_refuses_the_first_replica(hosts):
    a, b = hosts
    a.models["qwen:8b"].token_delay_s = b.models["qwen:8b"].token_delay_s = 0.2
    g = _gw(a, b, queue=0)
    try:
        # Occupy both hosts' view at decision time unevenly: fill A after routing has ranked it idle.
        first = chat(g, "auto", "hello there").headers["x-modelsaar-deployment"]
        other = "b/qwen:8b" if first == "a/qwen:8b" else "a/qwen:8b"
        ts = _busy(g, first)
        # An explicit request for the busy replica is refused (queue 0); via the alias it spills over.
        assert chat(g, first, "hi").status_code in (429, 503, 422)
        r = chat(g, "auto", "hello there")
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == other
        for t in ts:
            t.join(20)
        # Both busy: a clear refusal, not an endless hop.
        ts = _busy(g, first) + _busy(g, other)
        r = chat(g, "auto", "hello there")
        assert r.status_code in (422, 429, 503)
        for t in ts:
            t.join(20)
    finally:
        g.gw.stop()
