"""WO 4.3: the local-first burst escalation predicate (ADR-002 section 3), one test per row of its case table.

Every backend here is a fixture on loopback. The "cloud" is a ``FakeBackend`` declared ``locality: cloud``: its
credential is a synthetic value set by ``monkeypatch.setenv`` (WO 4.6 reads it at dispatch and fails closed
without one), no real key is read, no provider is contacted, and every test counts what the fake cloud received (all paths,
not only chat), so "cloud count 0" also proves it was never contacted for discovery, health or tokenizing.

NOT production-usable: spend caps are enforced from WO 4.4 and redaction from WO 4.5; nothing here claims them.
"""

from __future__ import annotations

import threading
import time

import pytest
from conftest import build_gateway

from modelsaar.config import (
    AliasConfig,
    BackendConfig,
    BudgetConfig,
    BurstConfig,
    BurstCredential,
    BurstPrice,
    BurstProvider,
    Capabilities,
    DeclaredModel,
    DeploymentOverride,
    LoadConfig,
    ResourcePool,
    RoutingConfig,
    SecurityConfig,
)
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

TOOLS = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object", "properties": {}}}}]
MSG = [{"role": "user", "content": "Reply with one word: ready"}]
CLOUD = "cloud/cloud-large"
A, B = "a/alpha:8b", "b/beta:8b"


class Counted:
    """A loopback fixture backend that counts every HTTP request it receives (any path)."""

    def __init__(self, fake: FakeBackend) -> None:
        self.fake = fake
        self.hits: list[str] = []
        inner = fake.app

        async def app(scope, receive, send):  # type: ignore[no-untyped-def]
            if scope["type"] == "http":
                self.hits.append(scope["path"])
            await inner(scope, receive, send)

        fake.app = app  # type: ignore[assignment]

    @property
    def chat_count(self) -> int:
        return sum(1 for p in self.hits if p.endswith("/chat/completions"))


@pytest.fixture(autouse=True)
def _synthetic_cloud_credential(monkeypatch):
    """WO 4.6: a cloud dispatch reads its credential at dispatch and fails closed without one. The fixture
    provider's reference names this variable (its name predates WO 4.6); a synthetic value lets the fake cloud be
    dispatched to. No real key is read."""
    monkeypatch.setenv("MODELSAAR_TEST_FIXTURE_CLOUD_KEY_UNSET", "fixture-synthetic-not-a-real-key")


@pytest.fixture
def cloud():
    c = Counted(FakeBackend([FakeModel("cloud-large", ["completion", "tools", "vision"], 128_000, loaded=True)], flavor="vllm"))
    c.fake.start()
    yield c
    c.fake.stop()


@pytest.fixture
def hosts():
    a = FakeBackend([FakeModel("alpha:8b", ["completion"], 2048, parameter_size="8B", loaded=True)])
    b = FakeBackend([FakeModel("beta:8b", ["completion"], 2048, parameter_size="8B", loaded=True)])
    a.start()
    b.start()
    yield a, b
    a.stop()
    b.stop()


def _cloud_backend(cloud: Counted, caps: Capabilities | None = None) -> BackendConfig:
    return BackendConfig(
        id="cloud", type="openai_compatible", base_url=f"http://127.0.0.1:{cloud.fake.port}/v1", locality="cloud", discover=False,
        models=(DeclaredModel(name="cloud-large", context_length=128_000,
                              capabilities=caps or Capabilities(tools="supported", streaming="supported", vision="supported")),),
    )


def _burst(cloud: Counted, prices: bool = True) -> BurstConfig:
    return BurstConfig(
        providers=(BurstProvider(name="fixture-cloud", hosts=(f"127.0.0.1:{cloud.fake.port}",),
                                 credential=BurstCredential(env="MODELSAAR_TEST_FIXTURE_CLOUD_KEY_UNSET")),),
        prices=(BurstPrice(backend="cloud", model="cloud-large", input_per_million=1, output_per_million=2),) if prices else (),
        daily_spend_cap=1.0, monthly_spend_cap=10.0, daily_request_cap=10,
    )


def _gw(hosts, cloud: Counted, *, caps=None, prices=True, a_over=None, b_over=None, budget=None, aliases=None, mode="local_first_burst",
        pools=None, load=None, with_cloud=True, extra_backends=()):
    a, b = hosts
    pools = pools or (
        ResourcePool(id="host-a", max_concurrent=1, max_queue=4, queue_timeout_s=5.0),
        ResourcePool(id="host-b", max_concurrent=1, max_queue=4, queue_timeout_s=5.0),
    )
    backends = (
        BackendConfig(id="a", type="ollama", base_url=f"http://127.0.0.1:{a.port}", resource_pool="host-a"),
        BackendConfig(id="b", type="ollama", base_url=f"http://127.0.0.1:{b.port}", resource_pool="host-b"),
        *extra_backends,
    ) + ((_cloud_backend(cloud, caps),) if with_cloud else ())
    return build_gateway(
        f"http://127.0.0.1:{a.port}",
        security=SecurityConfig(locality_mode=mode),
        resource_pools=pools,
        backends=backends,
        deployments=(
            DeploymentOverride(backend="a", model="alpha:8b", quality_prior={"general": 0.80}, **(a_over or {})),
            DeploymentOverride(backend="b", model="beta:8b", quality_prior={"general": 0.70}, **(b_over or {})),
        ),
        routing=RoutingConfig(load=load or LoadConfig(mode="off")),
        aliases=aliases or {"auto": AliasConfig(budget=budget)},
        **({"burst": _burst(cloud, prices)} if with_cloud else {}),
    )


def ask(g, model="auto", messages=None, **extra):
    return g.client.post("/v1/chat/completions", json={"model": model, "messages": messages or MSG, **extra})


def decision(g, r) -> dict:
    return g.decision(r.headers["x-modelsaar-request-id"])


def classes(dec: dict) -> dict[str, str]:
    return {k: v["class"] for k, v in dec["local_classification"].items()}


def long_message() -> list[dict]:
    return [{"role": "user", "content": "word " * 3000}]  # beyond the 2048-token local contexts, within the cloud's


def wait_until(cond, what, timeout=15.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, f"precondition never held: {what}"
        time.sleep(0.005)


def warm(g, dep: str, n: int = 2) -> None:
    """Give ``dep`` measured latency (observed answers), so its estimate is fully measured (ADR-002 rule 3)."""
    for _ in range(n):
        r = ask(g, dep)
        assert r.status_code == 200, r.text


def occupy(g, fake: FakeBackend, dep: str) -> threading.Event:
    """Hold ``dep``'s only slot with one in-flight local request until the returned event is set."""
    model = fake.models[dep.split("/", 1)[1]]
    gate = model.hold = threading.Event()
    before = fake.active
    threading.Thread(target=lambda: ask(g, dep), daemon=True).start()
    wait_until(lambda: fake.active > before, f"the backend holds a request for {dep}")
    model.hold = None
    return gate


# --------------------------------------------------------------------------- #
# 1. One Q only
# --------------------------------------------------------------------------- #
def test_burst_escalation_case1_one_q_serves_locally(hosts, cloud):
    g = _gw(hosts, cloud, b_over={"enabled": False})
    try:
        r = ask(g)
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == A
        dec = decision(g, r)
        assert dec["escalated_to_cloud"] is False and dec["escalation_reason"] == "local_qualified"
        assert classes(dec) == {A: "Q", B: "O"}
        assert cloud.hits == []
    finally:
        g.gw.stop()


def test_burst_escalation_case1_single_local_candidate_q(hosts, cloud):
    g = _gw(hosts, cloud, aliases={"auto": AliasConfig(deployments=(A,))})
    try:
        r = ask(g)
        dec = decision(g, r)
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == A
        assert dec["escalated_to_cloud"] is False and dec["escalation_reason"] == "local_qualified" and classes(dec) == {A: "Q"}
        assert cloud.hits == []
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# 2. One H plus another Q -> no cloud (capability; context)
# --------------------------------------------------------------------------- #
def test_burst_escalation_case2_h_by_capability_plus_q(hosts, cloud):
    g = _gw(hosts, cloud, b_over={"capabilities": Capabilities(tools="supported")})
    try:
        r = ask(g, tools=TOOLS)
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == B
        dec = decision(g, r)
        assert classes(dec) == {A: "H", B: "Q"} and dec["escalated_to_cloud"] is False and dec["escalation_reason"] == "local_qualified"
        assert cloud.hits == []
    finally:
        g.gw.stop()


def test_burst_escalation_case2_h_by_context_plus_q(hosts, cloud):
    hosts[1].models["beta:8b"].context_length = 100_000  # beta serves a larger context; alpha keeps 2048
    g = _gw(hosts, cloud)
    try:
        r = ask(g, messages=long_message())
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == B
        dec = decision(g, r)
        assert classes(dec) == {A: "H", B: "Q"} and dec["escalated_to_cloud"] is False
        assert any("effective context" in x for x in dec["local_classification"][A]["blockers"])
        assert cloud.hits == []
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# 3. One B plus another Q -> no cloud, after re-evaluation (measured estimate; admission wait)
# --------------------------------------------------------------------------- #
def test_burst_escalation_case3_b_by_measured_estimate_plus_q(hosts, cloud):
    a, _ = hosts
    a.models["alpha:8b"].latency_s = 0.4
    g = _gw(hosts, cloud, budget=BudgetConfig(max_latency_ms=250, on_miss="reject"), load=LoadConfig(mode="observe", min_samples=1))
    try:
        warm(g, A)
        warm(g, B)
        r = ask(g)
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == B, r.text
        dec = decision(g, r)
        assert classes(dec) == {A: "B", B: "Q"} and dec["escalated_to_cloud"] is False and dec["escalation_reason"] == "local_qualified"
        bud = dec["local_classification"][A]["budget"]
        assert bud["kind"] == "measured_estimate" and bud["estimate_ms"] > bud["remaining_ms"] and bud["limit_ms"] == 250
        assert cloud.hits == []
    finally:
        g.gw.stop()


def test_burst_escalation_case3_b_by_admission_wait_plus_q(hosts, cloud):
    a, _ = hosts
    g = _gw(hosts, cloud)
    try:
        gate = occupy(g, a, A)
        try:
            r = ask(g, modelsaar={"budget": {"max_wait_ms": 300}})
        finally:
            gate.set()
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == B, r.text
        dec = decision(g, r)
        assert dec["local_classification"][A]["class"] == "B" and dec["local_classification"][A]["budget"]["kind"] == "admission_wait"
        assert dec["escalated_to_cloud"] is False
        assert cloud.hits == []
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# 4. All local candidates H -> cloud (capability; context)
# --------------------------------------------------------------------------- #
def test_burst_escalation_case4_all_h_by_capability_escalates(hosts, cloud):
    g = _gw(hosts, cloud)
    try:
        r = ask(g, tools=TOOLS)
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == CLOUD, r.text
        dec = decision(g, r)
        assert dec["escalated_to_cloud"] is True and dec["escalation_reason"] == "all_local_hard_ineligible"
        assert classes(dec) == {A: "H", B: "H"}
        assert dec["cloud"][CLOUD]["provider"] == "fixture-cloud" and dec["cloud"][CLOUD]["blockers"] == []
        assert dec["failover_allowed"] is False
        assert cloud.chat_count == 1 and len(cloud.hits) == 1
        # Evidence excerpt (no prompt text): printed with -s.
        print({k: dec[k] for k in ("escalated_to_cloud", "escalation_reason", "local_classification", "cloud", "chosen")})
        assert "Reply with one word" not in str(dec)
    finally:
        g.gw.stop()


def test_burst_escalation_case4_all_h_by_context_escalates(hosts, cloud):
    g = _gw(hosts, cloud)
    try:
        r = ask(g, messages=long_message())
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == CLOUD, r.text
        dec = decision(g, r)
        assert dec["escalated_to_cloud"] is True and classes(dec) == {A: "H", B: "H"}
        assert cloud.chat_count == 1
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# 5. All local candidates B -> cloud (measured estimate; admission wait), with budget numbers
# --------------------------------------------------------------------------- #
def test_burst_escalation_case5_all_b_by_measured_estimate(hosts, cloud):
    a, b = hosts
    a.models["alpha:8b"].latency_s = 0.4
    b.models["beta:8b"].latency_s = 0.4
    g = _gw(hosts, cloud, budget=BudgetConfig(max_latency_ms=250, on_miss="reject"), load=LoadConfig(mode="observe", min_samples=1))
    try:
        warm(g, A)
        warm(g, B)
        r = ask(g)
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == CLOUD, r.text
        dec = decision(g, r)
        assert dec["escalated_to_cloud"] is True and dec["escalation_reason"] == "all_local_over_budget"
        for dep in (A, B):
            v = dec["local_classification"][dep]
            assert v["class"] == "B" and v["budget"]["estimate_ms"] > v["budget"]["remaining_ms"]
        assert cloud.chat_count == 1
    finally:
        g.gw.stop()


def test_burst_escalation_case5_all_b_by_admission_wait(hosts, cloud):
    a, b = hosts
    g = _gw(hosts, cloud)
    try:
        ga, gb = occupy(g, a, A), occupy(g, b, B)
        try:
            r = ask(g, modelsaar={"budget": {"max_wait_ms": 300}})
        finally:
            ga.set()
            gb.set()
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == CLOUD, r.text
        dec = decision(g, r)
        assert dec["escalated_to_cloud"] is True and dec["escalation_reason"] == "all_local_over_budget"
        assert {dep: dec["local_classification"][dep]["budget"]["kind"] for dep in (A, B)} == {A: "admission_wait", B: "admission_wait"}
        assert cloud.chat_count == 1
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# 6. Mixed H and B, no Q -> cloud
# --------------------------------------------------------------------------- #
def test_burst_escalation_case6_mixed_h_and_b(hosts, cloud):
    _, b = hosts
    b.models["beta:8b"].latency_s = 0.4
    g = _gw(hosts, cloud, b_over={"capabilities": Capabilities(tools="supported")},
            budget=BudgetConfig(max_latency_ms=250, on_miss="reject"), load=LoadConfig(mode="observe", min_samples=1))
    try:
        warm(g, B)
        r = ask(g, tools=TOOLS)
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == CLOUD, r.text
        dec = decision(g, r)
        assert classes(dec) == {A: "H", B: "B"} and dec["escalation_reason"] == "local_hard_and_over_budget"
        assert cloud.chat_count == 1
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# 7. Health, memory or disable exclusions are O: no cloud, the same error as today
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("kind", ["disabled", "unhealthy", "circuit_open", "memory"])
def test_burst_escalation_case7_all_o_never_escalates(hosts, cloud, kind):
    a, b = hosts
    over = {}
    pools = None
    if kind == "disabled":
        over = {"enabled": False}
    elif kind == "memory":
        pools = tuple(ResourcePool(id=p, max_concurrent=1, memory_gb=0.01, unknown_memory_policy="reject") for p in ("host-a", "host-b"))
    elif kind == "circuit_open":
        a.models["alpha:8b"].behaviour = b.models["beta:8b"].behaviour = "error_500"
    g = _gw(hosts, cloud, a_over=over, b_over=over, pools=pools)
    try:
        if kind == "unhealthy":
            a.stop()  # registered first, then the health check fails: each candidate is O with its health blocker
            b.stop()
            wait_until(lambda: not {A, B} & {m["id"] for m in g.client.get("/v1/models").json()["data"]}, "both local deployments unhealthy")
        elif kind == "circuit_open":
            for _ in range(3):  # backends[].circuit_failure_threshold (3) failed dispatches open each circuit
                assert ask(g).status_code == 502
            assert cloud.hits == []
        r = ask(g)
        assert r.status_code in (422, 503), r.text
        dec = decision(g, r)
        assert dec["escalated_to_cloud"] is False and dec["escalation_reason"] == "local_otherwise_excluded"
        assert classes(dec) == {A: "O", B: "O"}
        expect = {"disabled": "disabled", "unhealthy": "unhealthy", "circuit_open": "circuit open", "memory": "memory"}[kind]
        for dep in (A, B):
            assert any(expect in x for x in dec["local_classification"][dep]["blockers"]), dec["local_classification"][dep]
        blockers = r.json()["error"]["modelsaar"]["blockers"]
        assert set(blockers) == {A, B} and CLOUD not in blockers  # the same error as today: local blockers only
        assert cloud.hits == []
    finally:
        g.gw.stop()


def test_burst_escalation_case7_discovery_failed_members_are_o(hosts, cloud):
    a, b = hosts
    a.stop()  # down before the gateway starts: nothing is registered, each backend counts in L as O
    b.stop()
    g = _gw(hosts, cloud)
    try:
        r = ask(g)
        assert r.status_code == 422 and r.json()["error"]["code"] == "no_eligible_deployment"
        dec = decision(g, r)
        assert classes(dec) == {"backend:a": "O", "backend:b": "O"} and dec["escalated_to_cloud"] is False
        assert all("discovery or health failed" in v["blockers"][0] for v in dec["local_classification"].values())
        assert cloud.hits == []
    finally:
        g.gw.stop()


def test_burst_escalation_case7_one_h_plus_one_o(hosts, cloud):
    g = _gw(hosts, cloud, b_over={"enabled": False})
    try:
        r = ask(g, tools=TOOLS)
        assert r.status_code == 422, r.text
        dec = decision(g, r)
        assert classes(dec) == {A: "H", B: "O"} and dec["escalated_to_cloud"] is False and dec["escalation_reason"] == "local_otherwise_excluded"
        assert r.json()["error"]["code"] == "no_eligible_deployment"
        assert cloud.hits == []
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# 8. An unknown or unmeasured latency estimate is not B
# --------------------------------------------------------------------------- #
def test_burst_escalation_case8_unmeasured_estimate_is_q(hosts, cloud):
    g = _gw(hosts, cloud, b_over={"enabled": False}, budget=BudgetConfig(max_latency_ms=1, on_miss="reject"),
            load=LoadConfig(mode="off", min_samples=50))
    try:
        r = ask(g)
        dec = decision(g, r)
        assert dec["local_classification"][A]["class"] == "Q" and "not fully measured" in dec["local_classification"][A]["note"]
        assert dec["escalated_to_cloud"] is False
        # Admission proceeds as today: the existing latency-budget refusal, nothing sent to the cloud.
        assert r.status_code == 503 and r.json()["error"]["code"] == "latency_budget_unmeetable"
        assert cloud.hits == []
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# 9. L empty: an alias whose members are all cloud (ADR-002 refinement 7 fixture shape)
# --------------------------------------------------------------------------- #
def test_burst_escalation_case9_l_empty_and_direct_cloud_refused(hosts, cloud):
    g = _gw(hosts, cloud, aliases={"auto": AliasConfig(), "auto-cloud-ok": AliasConfig(deployments=(CLOUD,)),
                                   "auto-mixed": AliasConfig(deployments=(CLOUD, "a/not-registered:1b"))})
    try:
        r = ask(g, "auto-cloud-ok")
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == CLOUD, r.text
        dec = decision(g, r)
        assert dec["escalated_to_cloud"] is True and dec["escalation_reason"] == "no_local_candidate" and dec["local_classification"] == {}
        assert cloud.chat_count == 1
        # Companion: a cloud deployment id cannot be requested directly.
        r = ask(g, CLOUD)
        assert r.status_code == 422 and r.json()["error"]["code"] == "no_eligible_deployment"
        assert "request an alias" in " ".join(r.json()["error"]["modelsaar"]["remedies"])
        # Companion: an unregistered local member counts in L as O, so there is no cloud.
        r = ask(g, "auto-mixed")
        assert r.status_code == 422
        dec = decision(g, r)
        assert classes(dec) == {"a/not-registered:1b": "O"} and dec["escalated_to_cloud"] is False
        assert cloud.chat_count == 1  # unchanged
        # The cloud deployment is not listed for direct use.
        assert CLOUD not in {m["id"] for m in g.client.get("/v1/models").json()["data"]}
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# 10. Dispatched locally, then failed -> never cloud
# --------------------------------------------------------------------------- #
def test_burst_escalation_case10_dispatched_then_failed(hosts, cloud):
    a, b = hosts
    a.models["alpha:8b"].behaviour = "error_500"
    b.models["beta:8b"].behaviour = "error_500"
    g = _gw(hosts, cloud)
    try:
        r = ask(g)
        assert r.status_code == 502, r.text
        dec = decision(g, r)
        assert dec["escalated_to_cloud"] is False and CLOUD not in str(dec["failover"])
        assert dec["chosen"] in (A, B) and classes(dec) == {A: "Q", B: "Q"}
        assert cloud.hits == []
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# 11. Tool follow-ups, continuations and pinned sessions never escalate
# --------------------------------------------------------------------------- #
FOLLOW_UP = [
    {"role": "user", "content": "look it up"},
    {"role": "assistant", "content": None, "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "lookup", "arguments": "{}"}}]},
    {"role": "tool", "tool_call_id": "call_1", "content": "42"},
]
CONTINUATION = [
    {"role": "user", "content": "think"},
    {"role": "assistant", "content": "ok", "reasoning_content": "earlier reasoning"},
    {"role": "user", "content": "continue"},
]


@pytest.mark.parametrize("kind", ["tool_round_trip", "continuation", "session"])
def test_burst_escalation_case11_pinned_turns_never_escalate(hosts, cloud, kind):
    g = _gw(hosts, cloud)
    try:
        headers = {}
        if kind == "session":
            headers = {"X-ModelSaar-Session": "s-1"}
            first = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": MSG}, headers=headers)
            assert first.status_code == 200
        messages = FOLLOW_UP if kind == "tool_round_trip" else CONTINUATION if kind == "continuation" else MSG
        r = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": messages, "tools": TOOLS}, headers=headers)
        assert r.status_code == 422 and r.json()["error"]["code"] == "no_eligible_deployment", r.text  # today's error
        dec = decision(g, r)
        assert dec["escalated_to_cloud"] is False and dec["escalation_reason"] == "pinned_continuity" and dec["pin_reason"] == kind
        assert classes(dec) == {A: "H", B: "H"}  # every local candidate H: the case that would otherwise escalate
        assert cloud.hits == []
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# 12. local_only: the same 422 as today
# --------------------------------------------------------------------------- #
def test_burst_escalation_case12_local_only_unchanged(hosts, cloud):
    g = _gw(hosts, cloud, mode="local_only", with_cloud=False)
    try:
        r = ask(g, tools=TOOLS)
        assert r.status_code == 422 and r.json()["error"]["code"] == "no_eligible_deployment"
        body = r.json()["error"]["modelsaar"]
        assert set(body["blockers"]) == {A, B} and body["remedies"]
        dec = decision(g, r)
        assert "escalated_to_cloud" not in dec and "local_classification" not in dec and dec["locality_mode"] == "local_only"
        assert cloud.hits == []
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# 13. Cloud considered but none qualifies -> 422 naming local and cloud blockers
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("why", ["unknown_capability", "missing_price"])
def test_burst_escalation_case13_no_qualifying_cloud(hosts, cloud, why):
    caps = Capabilities(streaming="supported") if why == "unknown_capability" else None
    g = _gw(hosts, cloud, caps=caps, prices=why != "missing_price")
    try:
        r = ask(g, tools=TOOLS)
        assert r.status_code == 422 and r.json()["error"]["code"] == "no_eligible_deployment", r.text
        blockers = r.json()["error"]["modelsaar"]["blockers"]
        assert {A, B, CLOUD} <= set(blockers)
        text = " ".join(blockers[CLOUD])
        assert ("tools is unknown" in text) if why == "unknown_capability" else ("burst_price_missing" in text)
        dec = decision(g, r)
        assert dec["escalated_to_cloud"] is False and dec["escalation_reason"] == "no_qualifying_cloud" and classes(dec) == {A: "H", B: "H"}
        assert cloud.hits == []
    finally:
        g.gw.stop()
