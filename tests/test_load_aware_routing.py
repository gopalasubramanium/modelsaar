"""Slow and saturated deployments: observed latency, load-aware selection, time budgets (routing.load).

Two fixture backends on separate pools, one slot each, each serving one model of comparable quality.
Latency and occupancy are produced by the fixtures (a configurable delay before the answer / first byte);
what is asserted is the gateway's behaviour — what it measures, where it sends requests, how long a
request may wait — never model quality.
"""

from __future__ import annotations

import threading
import time

import pytest
from conftest import build_gateway, chat
from pydantic import ValidationError

from modelsaar.config import (
    AliasConfig,
    BackendConfig,
    BudgetConfig,
    Capabilities,
    DeploymentOverride,
    LoadConfig,
    ResourcePool,
    RoutingConfig,
)
from modelsaar.routing.latency import LatencyTracker
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

A, B = "a/alpha:8b", "b/beta:8b"
MSG = [{"role": "user", "content": "Reply with one word: ready"}]


@pytest.fixture
def hosts():
    a = FakeBackend([FakeModel("alpha:8b", ["completion", "tools"], 8192, parameter_size="8B", loaded=True)])
    b = FakeBackend([FakeModel("beta:8b", ["completion", "tools"], 8192, parameter_size="8B", loaded=True)])
    a.start()
    b.start()
    yield a, b
    a.stop()
    b.stop()


def _gw(a, b, mode="prefer", qa=0.80, qb=0.78, queue=8, queue_timeout_s=6.0, budget=None, b_locality="local", b_caps=None, workers=(), **load):
    load.setdefault("min_samples", 2)
    return build_gateway(
        f"http://127.0.0.1:{a.port}",
        resource_pools=(
            ResourcePool(id="host-a", max_concurrent=1, max_queue=queue, queue_timeout_s=queue_timeout_s),
            ResourcePool(id="host-b", max_concurrent=1, max_queue=queue, queue_timeout_s=queue_timeout_s),
        ),
        backends=(
            BackendConfig(id="a", type="ollama", base_url=f"http://127.0.0.1:{a.port}", resource_pool="host-a"),
            BackendConfig(id="b", type="ollama", base_url=f"http://127.0.0.1:{b.port}", resource_pool="host-b", locality=b_locality),
        ),
        deployments=(
            DeploymentOverride(backend="a", model="alpha:8b", quality_prior={"general": qa}),
            DeploymentOverride(backend="b", model="beta:8b", quality_prior={"general": qb}, capabilities=b_caps),
        ),
        routing=RoutingConfig(load=LoadConfig(mode=mode, **load), cluster_workers=workers),
        aliases={"auto": AliasConfig(budget=budget)},
    )


def ask(g, model="auto", **extra):
    return g.client.post("/v1/chat/completions", json={"model": model, "messages": MSG, **extra})


def served_by(r) -> str:
    return r.headers.get("x-modelsaar-deployment", "")


def decision(g, r) -> dict:
    return g.decision(r.headers["x-modelsaar-request-id"])


def wait_until(cond, what, timeout=15.0):
    """Wait for a precondition instead of sleeping and hoping. Fails with ``what`` when it never holds."""
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, f"precondition never held: {what}"
        time.sleep(0.005)


class Held(threading.Thread):
    """The request that occupies a slot. ``release()`` lets the backend answer; ``join()`` releases first."""

    gate: threading.Event

    def release(self) -> None:
        self.gate.set()

    def join(self, timeout: float | None = 30.0) -> None:
        self.release()
        super().join(timeout)


def occupy(g, dep, fake) -> Held:
    """Occupy ``dep``'s only slot with one in-flight request and return once the backend is really holding
    it. It stays held until ``release()`` or ``join()`` — for as long as the test needs, however fast or slow
    this machine is.

    The fixture holds the request on an event that it reads at the moment it counts the request as active;
    this function returns only after that count has risen, so nothing here depends on thread scheduling."""
    model = fake.models[dep.split("/", 1)[1]]
    before = fake.active
    t = Held(target=lambda: ask(g, dep), daemon=True)
    t.gate = model.hold = threading.Event()
    t.start()
    wait_until(lambda: fake.active > before, f"the backend holds a request for {dep}")
    model.hold = None  # later requests are not held; the one in flight read its gate when it was counted
    return t


def behind(g, held: Held, send, host="a", must_wait=True):
    """Send a request while ``held`` occupies the slot; once the request is seen queued, release the slot
    and return the response. With ``must_wait`` a request that did not queue (it was answered or refused
    while the slot was still held) fails here — "it waited for its deployment" is asserted, not timed."""
    out: list = []
    before = queued(g, host)
    th = threading.Thread(target=lambda: out.append(send()), daemon=True)
    th.start()
    wait_until(lambda: queued(g, host) > before or not th.is_alive(), "the request is queued behind the held slot, or was answered")
    if must_wait:
        assert th.is_alive() and queued(g, host) == before + 1, f"the request did not wait for the held slot: {out and (out[0].status_code, out[0].text[:300])}"
    held.join()
    th.join(30)
    return out[0]


def queued(g, host) -> int:
    """Requests waiting for a slot on ``host`` (at its backend's slot or its pool's)."""
    st = g.gw.router.admission.stats()
    return st[f"backend:{host}"]["waiting"] + st[f"pool:host-{host}"]["waiting"]


def warm(g, n=3):
    for dep in (A, B):
        for _ in range(n):
            assert ask(g, dep).status_code == 200


def given(g, dep, ms, n=3):
    """State what the gateway has observed for ``dep`` — ``n`` answers of exactly ``ms`` — instead of
    producing it with real requests on this machine. For tests about what is *done* with observations;
    how they are made is tested with real dispatches in the first tests below."""
    for _ in range(n):
        g.gw.router.latency.record(g.gw.router.registry.get(dep), total_ms=ms, ttft_ms=ms, hold_ms=ms)


STEADY = {"ewma_alpha": 0.001}  # given observations stay (almost exactly) what the test stated


def observed(g) -> dict:
    return g.admin.get("/admin/status").json()["latency"]["observed"]


# --------------------------------------------------------------------------- #
# Measuring
# --------------------------------------------------------------------------- #
def test_serving_latency_is_measured_from_real_dispatches(hosts):
    a, b = hosts
    delay_s = 0.25
    a.models["alpha:8b"].latency_s = delay_s
    # The event loop can wake a timer one monotonic tick early. Reading the
    # elapsed interval can lose another tick on coarse clocks (Windows 3.12).
    clock_tick_s = time.get_clock_info("monotonic").resolution
    lower_bound_ms = 1000 * (delay_s - max(0.010, 2 * clock_tick_s))
    g = _gw(a, b, mode="observe")
    try:
        assert observed(g) == {}
        for _ in range(3):
            assert ask(g, A).status_code == 200
        with g.client.stream("POST", "/v1/chat/completions", json={"model": A, "messages": MSG, "stream": True}) as s:
            b"".join(s.iter_bytes())
        o = observed(g)[A]
        assert o["total_samples"] == 3 and o["total_ms"] >= lower_bound_ms, o
        assert o["ttft_samples"] == 1 and o["ttft_ms"] >= lower_bound_ms and o["hold_samples"] == 4 and o["hold_ms"] >= lower_bound_ms, o
        assert all(o[f"{k}_age_s"] is not None for k in ("total", "ttft", "hold")), o
        assert B not in observed(g), "nothing was dispatched there, so nothing is claimed"
        # A failed dispatch is not a latency observation.
        a.models["alpha:8b"].behaviour = "error_500"
        assert ask(g, A).status_code >= 500
        a.models["alpha:8b"].behaviour = "ok"
        assert observed(g)[A]["total_samples"] == 3 and observed(g)[A]["hold_samples"] == 4
        # The decision of an answered request says what it actually cost.
        start = time.monotonic()
        r = ask(g, A)
        round_trip_ms = 1000 * (time.monotonic() - start)
        assert r.status_code == 200
        t = decision(g, r)["timing"]
        assert t["deployment"] == A and t["admission_wait_ms"] >= 0
        assert lower_bound_ms <= t["service_ms"] <= round_trip_ms + 1
        assert g.admin.get("/admin/status").json()["latency"]["mode"] == "observe"
    finally:
        g.gw.stop()


def test_estimates_use_observations_only_when_there_are_enough_fresh_ones():
    dep = type("D", (), {"id": "x/m", "fingerprint": "f1", "measurements": {}, "parameter_size": "8B", "loaded": True, "memory_gb_estimate": 5.0})()
    tr = LatencyTracker(LoadConfig(mode="observe", min_samples=3, ewma_alpha=0.5, stale_after_s=0.2))
    assert tr.service(dep, "conversation", False) == (500.0 + 150.0 * 8, "size-heuristic"), "no observation: what ranking has always used, labelled"
    tr.record(dep, total_ms=1000, hold_ms=1000)
    tr.record(dep, total_ms=2000, hold_ms=2000)
    assert tr.service(dep, "conversation", False)[1] == "size-heuristic", "two samples are not enough"
    tr.record(dep, total_ms=2000, hold_ms=2000)
    ms, src = tr.service(dep, "conversation", False)
    assert src == "observed:3" and ms == pytest.approx(1750.0), "exponentially weighted: 1000 -> 1500 -> 1750"
    assert tr.service(dep, "conversation", True)[1] == "observed-total:3", "no stream seen yet: the whole answer bounds the first byte"
    tr.record(dep, ttft_ms=120)
    tr.record(dep, ttft_ms=120)
    tr.record(dep, ttft_ms=120)
    assert tr.service(dep, "conversation", True) == (pytest.approx(120.0), "observed:3")
    tr.record(dep, total_ms=-5, hold_ms=10**12)  # nonsense is ignored
    assert tr.snapshot()["x/m"]["total_samples"] == 3 and tr.snapshot()["x/m"]["hold_samples"] == 3
    dep.fingerprint = "f2"  # another model behind the same id: its predecessor's numbers do not apply
    assert tr.service(dep, "conversation", False)[1] == "size-heuristic"
    tr.record(dep, total_ms=10, hold_ms=10)
    assert tr.snapshot()["x/m"]["total_samples"] == 1, "a changed model starts again"
    for _ in range(3):
        tr.record(dep, total_ms=10, hold_ms=10)
    assert tr.service(dep, "conversation", False)[1].startswith("observed")
    time.sleep(0.3)
    assert tr.service(dep, "conversation", False)[1] == "size-heuristic", "stale observations are not used"
    off = LatencyTracker(LoadConfig(mode="off"))
    off.record(dep, total_ms=10)
    assert off.snapshot() == {}


def test_each_kind_of_measurement_goes_stale_on_its_own(hosts):
    """Streamed traffic must not keep an old full-answer mean alive (and the reverse): the estimate for a
    non-streamed request uses full-answer samples only while *they* are recent."""
    a, b = hosts
    g = _gw(a, b, mode="observe")
    try:
        dep = g.gw.router.registry.get(A)
        tr = LatencyTracker(LoadConfig(mode="observe", min_samples=2, stale_after_s=0.25))
        for _ in range(3):
            tr.record(dep, total_ms=4000, hold_ms=4000)  # non-streamed answers, a while ago
        assert tr.service(dep, "conversation", False) == (pytest.approx(4000.0), "observed:3")
        time.sleep(0.3)
        for _ in range(3):
            tr.record(dep, ttft_ms=90)  # only first bytes since then (streams still running or abandoned)
        snap = tr.snapshot()[A]
        assert snap["ttft_age_s"] < 0.25 <= snap["total_age_s"] and snap["hold_age_s"] >= 0.25, snap
        assert tr.service(dep, "conversation", True) == (pytest.approx(90.0), "observed:3")
        ms, src = tr.service(dep, "conversation", False)
        assert not src.startswith("observed"), "the full-answer and slot-hold means are stale; fresh first bytes do not revive them"
        assert not tr.hold(dep, "conversation")[1].startswith("observed")
        # The reverse: fresh full answers do not vouch for an old first-byte mean.
        time.sleep(0.3)
        for _ in range(2):
            tr.record(dep, total_ms=500, hold_ms=500)
        assert tr.service(dep, "conversation", True)[1] == "observed-total:2", "first bytes are stale; the fresh full answer bounds them"
        # A kind that went stale starts again instead of blending into the old mean.
        snap = tr.snapshot()[A]
        assert snap["total_samples"] == 2 and snap["total_ms"] == 500 and snap["ttft_samples"] == 3, snap
    finally:
        g.gw.stop()


def test_expected_wait_is_simple_arithmetic_on_the_admission_state(hosts):
    a, b = hosts
    g = _gw(a, b, mode="observe")
    try:
        adm = g.gw.router.admission
        dep = g.gw.router.registry.get(A)
        assert adm.expected_wait_ms(dep, 1000.0) == (0.0, "free slot")
        t = occupy(g, A, a)
        ms, why = adm.expected_wait_ms(dep, 1000.0)
        assert ms == 1000.0 and "1 active of 1, 0 queued" in why, (ms, why)
        t.join()
        assert adm.expected_wait_ms(dep, 1000.0)[0] == 0.0
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# observe: explain, change nothing
# --------------------------------------------------------------------------- #
def test_observe_mode_explains_and_never_changes_the_choice(hosts):
    a, b = hosts
    g = _gw(a, b, mode="observe")
    try:
        t = occupy(g, A, a)
        r = behind(g, t, lambda: ask(g))  # it queued behind the busy deployment, as before this feature
        assert r.status_code == 200 and served_by(r) == A
        dec = decision(g, r)
        assert dec["load"]["mode"] == "observe" and dec["load"]["moved"] is False and dec["load"]["ranked_first"] == A
        assert dec["load"]["would_move"]["to"] == B and "observe mode and changed nothing" in " ".join(dec["reasons"])
        by = {c["deployment"]: c["timing"] for c in dec["candidates"]}
        assert by[A]["expected_wait_ms"] > 0 and by[B]["expected_wait_ms"] == 0 and by[A]["eta_ms"] > by[B]["eta_ms"]
        assert "1 active of 1" in by[A]["queue"] and by[B]["queue"] == "free slot" and by[A]["service_source"] == "size-heuristic"
        assert b.requests == [], "nothing went to the other deployment"
    finally:
        g.gw.stop()


def test_mode_off_measures_and_estimates_nothing(hosts):
    a, b = hosts
    g = _gw(a, b, mode="off")
    try:
        r = ask(g)
        dec = decision(g, r)
        assert dec["load"] == {} and dec["budget"] == {} and all("timing" not in c for c in dec["candidates"])
        assert observed(g) == {} and served_by(r) == A
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# prefer: slow deployments
# --------------------------------------------------------------------------- #
def test_prefer_moves_from_a_measurably_slow_deployment_within_the_quality_band(hosts):
    """End to end with real measurements: the first-ranked deployment's backend takes 0.6 s per answer, the
    other answers as fast as this machine allows (it only has to stay under 0.35 s for the move to be due)."""
    a, b = hosts
    a.models["alpha:8b"].latency_s = 0.6
    g = _gw(a, b)
    try:
        assert served_by(ask(g)) == A, "before anything is observed the ranking decides (both use the same labelled heuristic)"
        warm(g)
        r = ask(g)
        assert r.status_code == 200 and served_by(r) == B
        dec = decision(g, r)
        ld = dec["load"]
        assert ld["moved"] is True and ld["ranked_first"] == A and ld["chosen"] == B and ld["comparable"] == [A, B] and ld["quality_given_up"] == 0.02
        assert "observed:" in ld["why"] and "within max_quality_drop 0.05" in ld["why"] and any(x.startswith("load-aware selection:") for x in dec["reasons"])
        assert dec["chosen"] == B and dec["candidates"][0]["deployment"] == B
        assert any("ranked first on profile" in x and A in x for x in dec["reasons"]), "the ranking's own first choice is still stated"
    finally:
        g.gw.stop()


def test_prefer_never_gives_up_more_quality_than_configured(hosts):
    a, b = hosts
    g = _gw(a, b, qb=0.60, **STEADY)  # 0.20 below: outside the 0.05 band
    try:
        given(g, A, 400)
        given(g, B, 5)
        r = ask(g)
        dec = decision(g, r)
        assert served_by(r) == A and dec["load"]["moved"] is False and dec["load"]["comparable"] == [A]
    finally:
        g.gw.stop()
    g = _gw(a, b, qb=0.60, max_quality_drop=0.25, **STEADY)
    try:
        given(g, A, 400)
        given(g, B, 5)
        assert served_by(ask(g)) == B, "the operator widened the band"
    finally:
        g.gw.stop()


def test_a_small_gain_is_not_worth_a_move(hosts):
    a, b = hosts
    g = _gw(a, b, min_gain_ms=400, **STEADY)
    try:
        given(g, A, 380)
        given(g, B, 5)  # 375 ms sooner: under the 400 ms the operator asked for
        r = ask(g)
        assert served_by(r) == A and decision(g, r)["load"]["moved"] is False
        given(g, A, 100_000, n=1)  # one very slow answer more (weight 0.001): the mean rises to about 480 ms
        assert served_by(ask(g)) == B, "and with a gain above the threshold it moves"
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# prefer: saturated deployments
# --------------------------------------------------------------------------- #
def test_prefer_avoids_queueing_behind_a_busy_deployment(hosts):
    a, b = hosts
    g = _gw(a, b)
    try:
        t = occupy(g, A, a)
        r = ask(g)
        assert r.status_code == 200 and served_by(r) == B
        assert t.is_alive() and a.active == 1, "answered while the first choice was still busy: it did not wait for it"
        dec = decision(g, r)
        assert dec["load"]["moved"] is True and "queue ~" in dec["load"]["why"] and "1 active of 1" in dec["load"]["why"]
        t.join()
        assert served_by(ask(g)) == A, "once it is free again the ranking's first choice is used"
    finally:
        g.gw.stop()


@pytest.mark.parametrize("mode", ["off", "prefer"])
def test_saturation_is_spread_and_the_queue_stays_short(hosts, mode):
    """Six requests arrive while nothing finishes; each deployment has one slot and recently took 0.2 s
    per answer. Ranking alone queues all of them on its first choice. Load-aware selection sends every
    other one to the second deployment, so no queue is longer than two.

    Nothing here depends on timing: both backends hold their answers on an event, each request is sent only
    after the previous one is known to be in admission, and the queues are read while everything is held."""
    a, b = hosts
    g = _gw(a, b, mode=mode, queue=8, min_gain_ms=100, queue_timeout_s=30.0)
    try:
        # What the gateway has observed is given, not produced by this machine's speed: both deployments
        # took exactly 200 ms per answer (how observations are made is tested above).
        for dep in (A, B):
            for _ in range(3):
                g.gw.router.latency.record(g.gw.router.registry.get(dep), total_ms=200, hold_ms=200)
        gate = threading.Event()
        a.models["alpha:8b"].hold = b.models["beta:8b"].hold = gate
        results: list = [None] * 6  # by arrival order

        def send(i):
            results[i] = ask(g)

        threads = [threading.Thread(target=send, args=(i,), daemon=True) for i in range(6)]
        in_system = lambda: a.active + b.active + queued(g, "a") + queued(g, "b")  # noqa: E731
        for n, t in enumerate(threads, 1):
            t.start()
            wait_until(lambda n=n: in_system() == n, f"request {n} is being served or queued")
        # Everything is held: this is the saturated state itself, not a sample of it.
        if mode == "off":
            assert (a.active, queued(g, "a"), b.active, queued(g, "b")) == (1, 5, 0, 0)
        else:
            assert (a.active, queued(g, "a"), b.active, queued(g, "b")) == (1, 2, 1, 2)
        gate.set()
        for t in threads:
            t.join(30)
        assert [r.status_code for r in results] == [200] * 6
        decs = [decision(g, r) for r in results]
        went = [served_by(r) for r in results]
        if mode == "off":
            assert went == [A] * 6 and all(d["load"] == {} for d in decs)
        else:
            # Per request, in arrival order: the first takes the free first choice; each later one goes where
            # it is estimated to be answered sooner, and stays with the first choice on a tie.
            assert went == [A, B, A, B, A, B]
            assert [d["load"]["moved"] for d in decs] == [False, True, False, True, False, True]
            assert all("queue ~" in d["load"]["why"] and d["load"]["quality_given_up"] == pytest.approx(0.02) for d in decs if d["load"]["moved"])
        # One slot each: answers were produced one at a time per backend, and nothing is left behind.
        assert a.max_active <= 1 and b.max_active <= 1 and a.max_active + b.max_active == (1 if mode == "off" else 2)
        assert all(v["active"] == 0 and v["waiting"] == 0 and v["uncertain"] == 0 for v in g.gw.router.admission.stats().values())
        assert a.active == 0 and b.active == 0
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# Hard constraints are never traded for speed
# --------------------------------------------------------------------------- #
def test_capability_privacy_and_residency_are_not_overridden(hosts):
    a, b = hosts
    tools = [{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}}]
    # Capability: the other deployment cannot call tools.
    g = _gw(a, b, b_caps=Capabilities(tools="unsupported"))
    try:
        r = behind(g, occupy(g, A, a), lambda: ask(g, tools=tools))
        dec = decision(g, r)
        assert served_by(r) == A and B in dec["exclusions"] and dec["load"]["comparable"] == [A]
    finally:
        g.gw.stop()
    # Privacy: the other deployment is remote and the gateway is local_only (the default).
    g = _gw(a, b, b_locality="remote")
    try:
        n = len(b.requests)
        r = behind(g, occupy(g, A, a), lambda: ask(g))
        assert served_by(r) == A and B in decision(g, r)["exclusions"] and len(b.requests) == n, "a busy local model is no reason to leave the machine"
    finally:
        g.gw.stop()
    # Residency: the other deployment is not loaded; a move must not cost a model load (or an eviction).
    b.models["beta:8b"].loaded = False
    g = _gw(a, b)
    try:
        r = behind(g, occupy(g, A, a), lambda: ask(g))
        dec = decision(g, r)
        assert served_by(r) == A and dec["load"]["comparable"] == [A] and dec["load"]["moved"] is False
        assert next(c for c in dec["candidates"] if c["deployment"] == B)["timing"]["load_ms"] > 0
    finally:
        g.gw.stop()
    g = _gw(a, b, allow_cold=True)
    try:
        dec = decision(g, behind(g, occupy(g, A, a), lambda: ask(g), must_wait=False))
        assert dec["load"]["comparable"] == [A, B], "only with allow_cold is a non-resident deployment a possible target (its load time counts)"
    finally:
        b.models["beta:8b"].loaded = True
        g.gw.stop()


def test_pinned_sessions_tool_round_trips_and_explicit_deployments_stay_put(hosts):
    a, b = hosts
    g = _gw(a, b)
    try:
        sess = {"X-ModelSaar-Session": "s-1"}
        assert served_by(g.client.post("/v1/chat/completions", json={"model": "auto", "messages": MSG}, headers=sess)) == A
        r = behind(g, occupy(g, A, a), lambda: g.client.post("/v1/chat/completions", json={"model": "auto", "messages": MSG}, headers=sess))
        dec = decision(g, r)
        assert served_by(r) == A and "pinned" in dec["load"]["fixed"] and dec["load"]["moved"] is False and "spill" not in dec["load"]
        r = behind(g, occupy(g, A, a), lambda: ask(g, A))  # an explicit deployment, while it is busy
        assert served_by(r) == A and "explicit deployment" in decision(g, r)["load"]["fixed"]
        # A tool round trip started on A is answered on A, however busy A is.
        tools = [{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}}]
        first = ask(g, tools=tools, messages=[{"role": "user", "content": "weather in Paris?"}])
        assert served_by(first) == A
        call = first.json()["choices"][0]["message"]["tool_calls"][0]
        r = behind(g, occupy(g, A, a), lambda: ask(g, tools=tools, messages=[{"role": "user", "content": "weather in Paris?"}, {"role": "assistant", "content": None, "tool_calls": [call]}, {"role": "tool", "tool_call_id": call["id"], "content": "sunny"}]))
        assert served_by(r) == A and "tool round trip" in decision(g, r)["load"]["fixed"]
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# Time budgets
# --------------------------------------------------------------------------- #
def test_wait_budget_bounds_the_queue_wait_exactly(hosts):
    a, b = hosts
    g = _gw(a, b, qb=0.5)  # the other deployment is not of comparable quality: no move is possible
    try:
        t = occupy(g, A, a)
        n = len(a.requests)
        r = ask(g, modelsaar={"budget": {"max_wait_ms": 300}})
        err = r.json()["error"]
        assert r.status_code == 503 and err["code"] == "wait_budget_exceeded", r.text
        assert t.is_alive() and a.active == 1, "refused while the slot was still held: the budget ended the wait, not the slot becoming free"
        assert "nothing was dispatched" in err["message"] and err["modelsaar"]["deployment"] == A and err["modelsaar"]["estimated_wait_ms"] > 0
        assert 1 <= int(r.headers["retry-after"]) <= 60
        assert len(a.requests) == n and len(b.requests) == 0
        dec = decision(g, r)
        assert dec["outcome"] == "wait_budget_exceeded" and dec["budget"] == {"max_wait_ms": 300, "on_miss": "best_effort", "wait": "exceeded"}
        assert dec["timing"]["admission_wait_ms"] >= 280, "it waited its whole budget first (to the clock's resolution)"
        # The same for a stream: an ordinary error response before anything is committed.
        r = ask(g, stream=True, modelsaar={"budget": {"max_wait_ms": 200}})
        assert r.status_code == 503 and r.headers["content-type"].startswith("application/json") and r.json()["error"]["code"] == "wait_budget_exceeded"
        # A budget that is long enough changes nothing.
        r = behind(g, t, lambda: ask(g, modelsaar={"budget": {"max_wait_ms": 5000}}))
        assert r.status_code == 200 and served_by(r) == A and decision(g, r)["budget"]["max_wait_ms"] == 5000
        assert all(v["waiting"] == 0 and v["active"] == 0 for v in g.gw.router.admission.stats().values()), "a refused request leaves nothing in the queue"
    finally:
        g.gw.stop()


def test_wait_budget_moves_to_a_free_comparable_deployment_when_it_runs_out(hosts):
    a, b = hosts
    g = _gw(a, b, min_gain_ms=600_000)  # routing itself never moves here; only the budget does
    try:
        t = occupy(g, A, a)
        r = ask(g, modelsaar={"budget": {"max_wait_ms": 300}})
        assert r.status_code == 200 and served_by(r) == B, r.text
        assert t.is_alive() and a.active == 1, "answered by the other deployment while the first was still held"
        dec = decision(g, r)
        assert dec["load"]["spilled"] == [{"from": A, "to": B, "after_ms": dec["load"]["spilled"][0]["after_ms"]}] and dec["load"]["spilled"][0]["after_ms"] >= 280
        assert dec["outcome"] == "ok" and any("wait budget of 300 ms used up" in x for x in dec["reasons"])
        # A pinned session is not moved by its budget: it is refused, and says why.
        sess = {"X-ModelSaar-Session": "s-2"}
        t.join()
        assert served_by(g.client.post("/v1/chat/completions", json={"model": "auto", "messages": MSG}, headers=sess)) == A
        t = occupy(g, A, a)
        r = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": MSG, "modelsaar": {"budget": {"max_wait_ms": 200}}}, headers=sess)
        t.join()
        assert r.status_code == 503 and r.json()["error"]["code"] == "wait_budget_exceeded" and "session is pinned" in r.json()["error"]["message"]
    finally:
        g.gw.stop()


def test_alias_budget_and_request_hints(hosts):
    a, b = hosts
    g = _gw(a, b, qb=0.5, budget=BudgetConfig(max_wait_ms=300))
    try:
        assert decision(g, ask(g))["budget"] == {"max_wait_ms": 300, "on_miss": "best_effort"}
        assert decision(g, ask(g, modelsaar={"budget": {"max_wait_ms": 5000}}))["budget"]["max_wait_ms"] == 300, "a request cannot loosen its alias's budget"
        assert decision(g, ask(g, modelsaar={"budget": {"max_wait_ms": 100, "on_miss": "reject"}}))["budget"] == {"max_wait_ms": 100, "on_miss": "reject"}
        t = occupy(g, A, a)
        r = ask(g)  # no hint: the alias's budget applies
        dec = decision(g, r)
        assert r.status_code == 503 and r.json()["error"]["code"] == "wait_budget_exceeded", r.text
        assert t.is_alive() and a.active == 1 and dec["timing"]["admission_wait_ms"] >= 280, dec["timing"]
        t.join()
        n = len(a.requests)
        for bad in ({"max_wait_ms": -1}, {"max_wait_ms": "300"}, {"max_latency_ms": 0}, {"on_miss": "maybe"}, {"deadline": 5}, 5, [300]):
            r = ask(g, modelsaar={"budget": bad})
            assert r.status_code == 400 and "modelsaar.budget" in r.json()["error"]["message"], (bad, r.text)
        assert len(a.requests) == n, "a malformed budget is refused, not ignored"
        # The Responses translation carries the same hint.
        r = g.client.post("/v1/responses", json={"model": "auto", "input": "hi", "modelsaar": {"budget": {"max_wait_ms": 50}}})
        assert r.status_code == 200 and g.decision(r.headers["x-modelsaar-request-id"])["budget"]["max_wait_ms"] == 50
        r = g.client.post("/v1/messages", json={"model": "auto", "max_tokens": 64, "messages": [{"role": "user", "content": "hi"}], "modelsaar": {"budget": {"max_wait_ms": 70}}})
        assert r.status_code == 200 and g.decision(r.headers["x-modelsaar-request-id"])["budget"]["max_wait_ms"] == 70
        assert g.client.post("/v1/messages", json={"model": "auto", "max_tokens": 64, "messages": [{"role": "user", "content": "hi"}], "modelsaar": {"budget": {"max_wait_ms": "x"}}}).status_code == 400
    finally:
        g.gw.stop()
    with pytest.raises(ValidationError):
        BudgetConfig(max_wait_ms=-5)
    assert BudgetConfig(max_wait_ms=500, on_miss="reject").tightened_by(BudgetConfig(max_wait_ms=900, max_latency_ms=2000)).model_dump() == {"max_wait_ms": 500, "max_latency_ms": 2000, "on_miss": "reject"}


def test_latency_budget_picks_the_best_ranked_candidate_estimated_to_meet_it(hosts):
    a, b = hosts
    g = _gw(a, b, **STEADY)
    try:
        given(g, A, 500)
        given(g, B, 20)  # stated, not measured: the fast deployment takes 20 ms, never "about 1 ms"
        # Generous: the ranking's first choice meets it, so it is used although another would be sooner.
        r = ask(g, modelsaar={"budget": {"max_latency_ms": 5000}})
        dec = decision(g, r)
        assert served_by(r) == A and dec["budget"]["latency"] == "estimated_within_budget" and dec["load"]["moved"] is False
        # Tight: only the faster deployment is estimated to meet it.
        r = ask(g, modelsaar={"budget": {"max_latency_ms": 250}})
        dec = decision(g, r)
        assert served_by(r) == B and dec["budget"]["latency"] == "estimated_within_budget" and "latency budget 250 ms" in dec["load"]["why"]
        # Impossible, best effort: the soonest of comparable quality, labelled as over budget.
        r = ask(g, modelsaar={"budget": {"max_latency_ms": 1}})
        dec = decision(g, r)
        assert r.status_code == 200 and served_by(r) == B and dec["budget"]["latency"] == "estimated_over_budget_best_effort"
        # Impossible, reject: refused before any dispatch, with the estimates.
        na, nb = len(a.requests), len(b.requests)
        r = ask(g, modelsaar={"budget": {"max_latency_ms": 1, "on_miss": "reject"}})
        err = r.json()["error"]
        assert r.status_code == 503 and err["code"] == "latency_budget_unmeetable" and "retry-after" in r.headers
        timing = {c["deployment"]: c for c in err["modelsaar"]["candidates"]}
        assert set(timing) == {A, B} and all(c["service_source"].startswith("observed") for c in timing.values()), timing
        assert 480 <= timing[A]["eta_ms"] <= 505 and 19 <= timing[B]["eta_ms"] <= 25, timing
        assert (len(a.requests), len(b.requests)) == (na, nb) and g.decision(r.headers["x-modelsaar-request-id"])["outcome"] == "latency_budget_unmeetable"
        # An explicit deployment is never swapped for a faster one: it is used, or refused.
        r = ask(g, A, modelsaar={"budget": {"max_latency_ms": 250}})
        assert r.status_code == 200 and served_by(r) == A and decision(g, r)["budget"]["latency"] == "estimated_over_budget_best_effort"
        r = ask(g, A, modelsaar={"budget": {"max_latency_ms": 250, "on_miss": "reject"}})
        assert r.status_code == 503 and "an explicit deployment was requested" in r.json()["error"]["message"]
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# Streams and cancellations
# --------------------------------------------------------------------------- #
def test_streams_are_estimated_by_time_to_first_byte_and_moved_before_commitment(hosts):
    a, b = hosts
    a.models["alpha:8b"].latency_s = 0.4
    g = _gw(a, b)
    try:
        for _ in range(2):  # measured for real: this backend sends its first byte after 0.4 s, never sooner
            with g.client.stream("POST", "/v1/chat/completions", json={"model": A, "messages": MSG, "stream": True}) as s:
                b"".join(s.iter_bytes())
        given(g, B, 5, n=2)  # stated: the other deployment's first byte takes 5 ms
        assert observed(g)[A]["ttft_samples"] == 2 and observed(g)[A]["ttft_ms"] >= 390
        with g.client.stream("POST", "/v1/chat/completions", json={"model": "auto", "messages": MSG, "stream": True}) as s:
            body = b"".join(s.iter_bytes())
            assert s.status_code == 200 and s.headers["x-modelsaar-deployment"] == B and body.rstrip().endswith(b"data: [DONE]")
            rid = s.headers["x-modelsaar-request-id"]
        dec = g.decision(rid)
        assert dec["load"]["moved"] is True and dec["stream"] is True and dec["timing"]["ttft_ms"] >= 0 and "service_ms" in dec["timing"]
        by = {c["deployment"]: c["timing"] for c in dec["candidates"]}
        assert by[A]["service_source"] == "observed:2" and by[A]["service_ms"] >= 390
    finally:
        g.gw.stop()


def test_a_cancelled_stream_keeps_its_slot_busy_and_is_not_a_latency_sample(hosts):
    a, b = hosts
    a.models["alpha:8b"].token_delay_s = 0.3
    g = _gw(a, b)
    try:
        with g.client.stream("POST", "/v1/chat/completions", json={"model": A, "messages": [{"role": "user", "content": "one two three four five six seven eight"}], "stream": True}) as s:
            for _ in s.iter_bytes():
                break  # first bytes arrived; the caller goes away
        deadline = time.time() + 5
        while time.time() < deadline and not g.gw.router.admission.stats()["pool:host-a"]["uncertain"]:
            time.sleep(0.02)
        st = g.gw.router.admission.stats()["pool:host-a"]
        assert st["uncertain"] == 1 and st["active"] == 0, "the backend may still be generating: an uncertain hold"
        o = observed(g)[A]
        assert o["ttft_samples"] == 1 and o["hold_samples"] == 0 and o["total_samples"] == 0, "the first byte was really observed; an abandoned answer is not a service time"
        a.models["alpha:8b"].token_delay_s = 0.0
        r = ask(g)
        dec = decision(g, r)
        assert served_by(r) == B and dec["load"]["moved"] is True, "the held slot counts as busy, so the request goes where a slot is free"
        assert "uncertain" in next(c for c in dec["candidates"] if c["deployment"] == A)["timing"]["queue"]
    finally:
        g.gw.stop()


def test_default_configuration_observes_only():
    assert LoadConfig().mode == "observe" and RoutingConfig().load.mode == "observe" and AliasConfig().budget is None
    assert chat is not None


# --------------------------------------------------------------------------- #
# Cluster jobs: verified replicas only, and no budget that would be ignored
# --------------------------------------------------------------------------- #
def _job(g, key, model="auto", **extra):
    return g.client.post("/v1/cluster/jobs", headers={"Idempotency-Key": key}, json={"model": model, "messages": MSG, **extra})


def test_a_cluster_job_never_spills_outside_its_verified_replicas(hosts):
    """Only backend ``a`` is a cluster worker. Its deployment looks fast (recent answers took milliseconds),
    so nothing is moved at routing time; then its one slot stays busy past the queue timeout. An ordinary
    request spills over to the comparable deployment on ``b``. A job must not: ``b`` is not one of the
    job's verified replicas, and the generic spill list is not a replica list."""
    a, b = hosts
    g = _gw(a, b, workers=("a",), queue_timeout_s=0.3, **STEADY)
    try:
        given(g, A, 5)
        given(g, B, 5)
        t = occupy(g, A, a)
        n_b = len(b.requests)
        r = ask(g)
        dec = decision(g, r)
        assert r.status_code == 200 and served_by(r) == B, r.text
        assert dec["load"]["moved"] is False and dec["load"]["spill"] == [B] and dec["load"]["spilled"][0]["to"] == B, dec["load"]
        assert len(b.requests) == n_b + 1
        r = _job(g, "stay-on-replicas")
        assert r.status_code == 503 and r.json()["error"]["code"] == "admission_rejected", r.text
        assert len(b.requests) == n_b + 1, "nothing was sent to the deployment outside the replica list"
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["scheduling"]["replicas"] == [A] and dec["chosen"] == A
        assert "cluster job" in dec["load"]["fixed"] and dec["load"]["moved"] is False
        assert "spill" not in dec["load"] and "spilled" not in dec["load"]
        assert dec["candidates"][0]["timing"]["expected_wait_ms"] > 0, "the estimate is still recorded"
        t.join()
        r = _job(g, "runs-when-free")
        assert r.status_code == 200 and served_by(r) == A
    finally:
        g.gw.stop()


def test_a_cluster_job_refuses_a_request_budget_instead_of_ignoring_it(hosts):
    a, b = hosts
    g = _gw(a, b, workers=("a", "b"))
    try:
        n = len(a.requests) + len(b.requests)
        for budget in ({"max_wait_ms": 100}, {"max_latency_ms": 500, "on_miss": "reject"}):
            r = _job(g, f"budget-{len(budget)}", modelsaar={"budget": budget})
            assert r.status_code == 400 and r.json()["error"]["code"] == "budget_not_supported", r.text
            assert r.json()["error"]["param"] == "modelsaar.budget"
            assert "x-modelsaar-job-id" not in r.headers, "refused before a job exists"
        assert len(a.requests) + len(b.requests) == n
        assert _job(g, "bad", modelsaar={"budget": {"max_wait_ms": "soon"}}).status_code == 400  # still validated first
        assert _job(g, "plain").status_code == 200
    finally:
        g.gw.stop()


def test_an_alias_budget_is_recorded_as_not_applied_to_a_cluster_job(hosts):
    """The operator's alias budget bounds callers waiting on a connection. A job on that alias waits for its
    replica as jobs do; the decision record says the budget was not applied instead of implying it was."""
    a, b = hosts
    g = _gw(a, b, workers=("a",), budget=BudgetConfig(max_wait_ms=100, max_latency_ms=50, on_miss="reject"))
    try:
        holder = occupy(g, A, a)
        out: list = []
        job = threading.Thread(target=lambda: out.append(_job(g, "waits-as-jobs-do")))
        job.start()
        wait_until(lambda: queued(g, "a") == 1, "the job is queued behind the held request")
        time.sleep(0.3)  # three times the alias's max_wait_ms
        assert job.is_alive() and queued(g, "a") == 1 and not out, "the job is still waiting: the wait budget did not end it"
        holder.release()
        holder.join(10)
        job.join(10)
        r = out[0]
        assert r.status_code == 200 and served_by(r) == A, r.text
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["budget"]["applied"] is False and dec["budget"]["configured"] == {"max_wait_ms": 100, "max_latency_ms": 50, "on_miss": "reject"}
        assert "cluster jobs" in dec["budget"]["reason"]
        # The same alias through the chat endpoint, in the same situation: the budget applies.
        holder = occupy(g, A, a)
        r = ask(g)
        holder.release()
        holder.join(10)
        assert r.status_code == 503 and r.json()["error"]["code"] in ("latency_budget_unmeetable", "wait_budget_exceeded"), r.text
    finally:
        g.gw.stop()


def test_reported_estimates_are_rounded_up_never_down():
    """1.4 ms against a 1 ms budget does not fit, and must not be reported as a 1 that looks as if it did."""
    from modelsaar.routing.latency import Estimate, ms_up

    assert [ms_up(x) for x in (0, 0.2, 1.0, 1.4, 249.999, 250)] == [0, 1, 1, 2, 250, 250]
    e = Estimate(service_ms=1.4, service_source="observed:3", hold_ms=1.4, wait_ms=0.0, load_ms=0.0, queue="free slot")
    assert e.as_dict()["eta_ms"] == 2 and e.as_dict()["service_ms"] == 2 and e.as_dict()["expected_wait_ms"] == 0
