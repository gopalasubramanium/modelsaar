"""WO 3.2: a tunable cold-load penalty, visible per candidate in the decision record.

``routing.cold_load_penalty`` (milliseconds, 0 to 600000, default 0) is added to a non-resident candidate's
estimated model load before its residency cost is computed. Resident candidates are unaffected; 0 reproduces
the earlier ranking exactly; hard filters, pinned sessions and tool round trips are never moved by it. The load
estimate's provenance (measured or estimate) and the penalty are shown per candidate. Fixture backends only.
"""

from __future__ import annotations

import json

import pytest
import yaml
from conftest import build_gateway
from pydantic import ValidationError

from modelsaar.admin_console import _cand_view
from modelsaar.config import COLD_LOAD_PENALTY_MAX_MS, Config, DeploymentOverride, ResourcePool, RoutingConfig
from modelsaar.registry import Deployment, Measurement
from modelsaar.routing.scoring import load_estimate_ms, rank
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

HOT, COLD = "ollama/hot:8b", "ollama/cold:8b"
CANARY = "WO32-CANARY-c0ld9e17a5"
TOOLS = [{"type": "function", "function": {"name": "bash", "parameters": {"type": "object"}}}]
COLD_KEYS = {"resident", "load_estimate_ms", "load_source", "load_provenance", "penalty_ms"}


# --------------------------------------------------------------------------- #
# Ranking on plain deployments (no gateway)
# --------------------------------------------------------------------------- #
def _dep(name: str, loaded: bool, q: float, mem: float | None, load_ms: float | None = None) -> Deployment:
    d = Deployment(id=f"ollama/{name}", backend_id="ollama", backend_type="ollama", model=name, parameter_size="8B",
                   loaded=loaded, memory_gb_estimate=mem, quality_prior={"general": q}, quality_prior_provenance="operator")  # fmt: skip
    if load_ms is not None:
        d.measurements["conversation"] = Measurement(task="conversation", load_ms=load_ms, source="probe")
    return d


def _pair() -> list[Deployment]:
    # hot: resident, quality 0.82, 20 GB; cold: not resident, quality 0.86, 2 GB.
    return [_dep("hot:8b", True, 0.82, 20.0), _dep("cold:8b", False, 0.86, 2.0)]


def _rank(deps: list[Deployment], cfg: RoutingConfig, profile: str = "quality"):
    return rank(deps, "conversation", getattr(cfg.profiles, profile), cfg)


def _strip(c: dict) -> dict:
    return {k: v for k, v in c.items() if k != "cold_load"}


def test_zero_cold_load_penalty_reproduces_the_earlier_ranking_exactly():
    deps = _pair() + [_dep("unknown:8b", False, 0.7, None), _dep("measured:8b", False, 0.75, 6.0, load_ms=4200.0)]
    assert RoutingConfig().cold_load_penalty == 0
    for profile in ("quality", "balanced", "fast"):
        default = _rank(deps, RoutingConfig(), profile)
        explicit = _rank(deps, RoutingConfig(cold_load_penalty=0), profile)
        assert [_strip(c.as_dict()) for c in default] == [_strip(c.as_dict()) for c in explicit]
        # The residency cost is the earlier formula: 0 when resident, else load / largest load estimate.
        max_load = max(load_estimate_ms(d)[0] for d in deps)
        for c in default:
            expected = 0.0 if c.deployment.loaded else load_estimate_ms(c.deployment)[0] / max_load
            assert c.residency_cost == expected, c.deployment.id
            assert c.cold_load["penalty_ms"] == 0
            assert not any(n.startswith("cold-load penalty") for n in c.notes)
    assert _rank(_pair(), RoutingConfig())[0].deployment.id == "ollama/cold:8b"


def test_a_higher_cold_load_penalty_switches_to_a_resident_candidate_of_slightly_lower_quality():
    order = {p: [c.deployment.id for c in _rank(_pair(), RoutingConfig(cold_load_penalty=p))] for p in (0, 5000, 20000)}
    assert order[0] == ["ollama/cold:8b", "ollama/hot:8b"]
    assert order[5000] == ["ollama/cold:8b", "ollama/hot:8b"], "a small penalty does not outweigh 0.04 of quality"
    assert order[20000] == ["ollama/hot:8b", "ollama/cold:8b"]
    hot, cold = _rank(_pair(), RoutingConfig(cold_load_penalty=20000))
    assert hot.quality < cold.quality and round(cold.quality - hot.quality, 3) == 0.04
    # Only the non-resident candidate's residency cost moved: (1600 + 20000) / 16000.
    assert hot.residency_cost == 0.0 and cold.residency_cost == pytest.approx(21600 / 16000)
    assert cold.cold_load == {"resident": False, "load_estimate_ms": 1600, "load_source": "memory-heuristic", "load_provenance": "estimate", "penalty_ms": 20000}
    assert hot.cold_load == {"resident": True, "load_estimate_ms": 16000, "load_source": "memory-heuristic", "load_provenance": "estimate", "penalty_ms": 0}
    assert "cold-load penalty: +20000 ms on the estimate load" in cold.notes


def test_a_cold_load_penalty_never_touches_resident_candidates():
    deps = [_dep("a:8b", True, 0.8, 4.0), _dep("b:8b", True, 0.7, 8.0)]
    base = [c.as_dict() for c in _rank(deps, RoutingConfig())]
    high = [c.as_dict() for c in _rank(deps, RoutingConfig(cold_load_penalty=COLD_LOAD_PENALTY_MAX_MS))]
    assert base == high


def test_load_provenance_is_measured_when_a_load_time_was_measured_and_an_estimate_otherwise():
    deps = [
        _dep("measured:8b", False, 0.8, 6.0, load_ms=4200.4),
        _dep("memory:8b", False, 0.8, 3.0),
        _dep("unknown:8b", False, 0.8, None),
    ]
    got = {c.deployment.id: c.cold_load for c in _rank(deps, RoutingConfig(cold_load_penalty=1500))}
    assert got["ollama/measured:8b"] == {"resident": False, "load_estimate_ms": 4201, "load_source": "measured", "load_provenance": "measured", "penalty_ms": 1500}
    assert got["ollama/memory:8b"] == {"resident": False, "load_estimate_ms": 2400, "load_source": "memory-heuristic", "load_provenance": "estimate", "penalty_ms": 1500}
    assert got["ollama/unknown:8b"] == {"resident": False, "load_estimate_ms": 8000, "load_source": "unknown-default", "load_provenance": "estimate", "penalty_ms": 1500}
    # A measured load is used in place of the memory heuristic (6 GB would be 4800 ms).
    assert load_estimate_ms(deps[0]) == (4200.4, "measured")


# --------------------------------------------------------------------------- #
# Config: bounds and serialisation
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("value", [0, 1, 1500, 2.5, COLD_LOAD_PENALTY_MAX_MS])
def test_cold_load_penalty_accepts_zero_to_ten_minutes_and_round_trips(value):
    cfg = RoutingConfig(cold_load_penalty=value)
    assert cfg.cold_load_penalty == value
    dumped = cfg.model_dump()
    assert dumped["cold_load_penalty"] == value
    assert RoutingConfig(**dumped).cold_load_penalty == value
    # Through YAML, as the config file carries it.
    assert Config(**yaml.safe_load(f"routing:\n  cold_load_penalty: {value}\n")).routing.cold_load_penalty == value


@pytest.mark.parametrize("value", [-1, -0.5, COLD_LOAD_PENALTY_MAX_MS + 1, True, "5000", None])
def test_cold_load_penalty_out_of_range_or_not_a_number_is_a_config_error(value):
    assert COLD_LOAD_PENALTY_MAX_MS == 600_000
    with pytest.raises(ValidationError, match="cold_load_penalty"):
        RoutingConfig(cold_load_penalty=value)


def test_cold_load_penalty_default_is_zero_and_shown_in_the_effective_config():
    assert Config().routing.cold_load_penalty == 0
    assert Config().model_dump()["routing"]["cold_load_penalty"] == 0


# --------------------------------------------------------------------------- #
# Through the gateway: decision records, hard filters, pinned follow-ups
# --------------------------------------------------------------------------- #
@pytest.fixture
def pair():
    f = FakeBackend([
        FakeModel("hot:8b", ["completion", "tools"], 8192, parameter_size="8B", loaded=True),
        FakeModel("cold:8b", ["completion", "tools", "vision"], 8192, parameter_size="8B", loaded=False),
    ])  # fmt: skip
    f.start()
    yield f
    f.stop()


def _gw(f, penalty=None):
    routing = RoutingConfig() if penalty is None else RoutingConfig(cold_load_penalty=penalty)
    return build_gateway(
        f"http://127.0.0.1:{f.port}",
        resource_pools=(ResourcePool(id="pool", max_concurrent=2, max_queue=2, queue_timeout_s=2.0),),
        deployments=(
            DeploymentOverride(backend="ollama", model="hot:8b", quality_prior={"general": 0.82}, memory_gb_estimate=20.0),
            DeploymentOverride(backend="ollama", model="cold:8b", quality_prior={"general": 0.86}, memory_gb_estimate=2.0),
        ),
        routing=routing,
    )


def _ask(g, content="hello there", **extra):
    r = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": content}], **extra})
    assert r.status_code == 200, r.text
    return r, g.decision(r.headers["x-modelsaar-request-id"])


def test_cold_load_penalty_in_the_gateway_switches_the_choice_and_zero_keeps_it(pair):
    choices = {}
    for penalty in (None, 0, 20000):
        g = _gw(pair, penalty)
        try:
            r, dec = _ask(g)
            choices[penalty] = (r.headers["x-modelsaar-deployment"], [c["deployment"] for c in dec["candidates"]], [c["score"] for c in dec["candidates"]])
        finally:
            g.gw.stop()
    assert choices[None] == choices[0], "an explicit 0 is the default"
    assert choices[0][0] == COLD and choices[0][1] == [COLD, HOT]
    assert choices[20000][0] == HOT and choices[20000][1] == [HOT, COLD]
    assert pair.models["cold:8b"].loaded is False, "routing never loaded anything to decide"


def test_decision_record_shows_the_penalty_per_candidate_and_no_request_text(pair):
    g = _gw(pair, 20000)
    try:
        _, dec = _ask(g, f"please remember {CANARY}")
        by = {c["deployment"]: c for c in dec["candidates"]}
        assert set(by) == {HOT, COLD}
        assert all(set(c["cold_load"]) == COLD_KEYS for c in by.values())
        assert by[COLD]["cold_load"] == {"resident": False, "load_estimate_ms": 1600, "load_source": "memory-heuristic", "load_provenance": "estimate", "penalty_ms": 20000}
        assert by[HOT]["cold_load"] == {"resident": True, "load_estimate_ms": 16000, "load_source": "memory-heuristic", "load_provenance": "estimate", "penalty_ms": 0}
        assert by[COLD]["residency_cost"] == 1.35 and by[HOT]["residency_cost"] == 0.0
        # Values in the added fields are numbers, booleans and fixed labels only.
        for c in by.values():
            assert all(isinstance(v, (bool, int, float)) or v in ("measured", "estimate", "memory-heuristic", "unknown-default") for v in c["cold_load"].values())
        assert CANARY not in json.dumps(dec)
        # The time-to-answer estimate stays an estimate of time: the penalty is not added to it.
        assert by[COLD]["timing"]["load_ms"] == 1600 and by[HOT]["timing"]["load_ms"] == 0
        # The administrator's explanation names it.
        view = _cand_view(by[COLD], 2)
        assert view["estimates"]["residency_cost"]["basis"].endswith("(estimated from its memory size), plus a configured cold-load penalty of 20000 ms")
        assert "cold-load penalty" not in _cand_view(by[HOT], 1)["estimates"]["residency_cost"]["basis"]
    finally:
        g.gw.stop()


def test_cold_load_penalty_never_overrides_a_hard_filter(pair):
    g = _gw(pair, COLD_LOAD_PENALTY_MAX_MS)
    try:
        image = [{"type": "text", "text": "what is this"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
        r, dec = _ask(g, image)
        assert r.headers["x-modelsaar-deployment"] == COLD, "only the non-resident model can read images"
        assert [c["deployment"] for c in dec["candidates"]] == [COLD]
        assert dec["candidates"][0]["cold_load"]["penalty_ms"] == COLD_LOAD_PENALTY_MAX_MS
    finally:
        g.gw.stop()


def test_a_pinned_tool_follow_up_stays_on_its_deployment_whatever_the_cold_load_penalty(pair):
    for penalty in (0, 20000, COLD_LOAD_PENALTY_MAX_MS):
        g = _gw(pair, penalty)
        try:
            # The first turn needs vision: only cold:8b qualifies, and it issues a tool call.
            content = [{"type": "text", "text": "look at this and list files"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
            r1, _ = _ask(g, content, tools=TOOLS)
            assert r1.headers["x-modelsaar-deployment"] == COLD
            calls = r1.json()["choices"][0]["message"]["tool_calls"]
            assert calls and calls[0]["id"]
            follow = [{"role": "user", "content": "list files"}, {"role": "assistant", "content": None, "tool_calls": calls},
                      {"role": "tool", "tool_call_id": calls[0]["id"], "content": "a.py"}]  # fmt: skip
            r2 = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": follow, "tools": TOOLS})
            assert r2.status_code == 200, r2.text
            dec = g.decision(r2.headers["x-modelsaar-request-id"])
            assert r2.headers["x-modelsaar-deployment"] == COLD, penalty
            assert dec["chosen"] == COLD and dec["affinity"]["tool_round_trip"] == COLD
            assert dec["failover_allowed"] is False and dec["pin_reason"] == "tool_round_trip"
            assert next(c for c in dec["candidates"] if c["deployment"] == COLD)["cold_load"]["penalty_ms"] == penalty
            # Control: the same text without the tool result is ranked freely, so the penalty decides it.
            r3, dec3 = _ask(g, "list files", tools=TOOLS)
            assert r3.headers["x-modelsaar-deployment"] == (COLD if penalty == 0 else HOT)
            assert dec3["failover_allowed"] is True
        finally:
            g.gw.stop()


def test_a_pinned_session_stays_on_its_deployment_whatever_the_cold_load_penalty(pair):
    g = _gw(pair, COLD_LOAD_PENALTY_MAX_MS)
    try:
        sess = {"X-ModelSaar-Session": "wo32"}
        image = [{"type": "text", "text": "what is this"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
        r1 = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": image}]}, headers=sess)
        assert r1.status_code == 200 and r1.headers["x-modelsaar-deployment"] == COLD
        r2 = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": "and now plain text"}]}, headers=sess)
        assert r2.status_code == 200 and r2.headers["x-modelsaar-deployment"] == COLD
        dec = g.decision(r2.headers["x-modelsaar-request-id"])
        assert dec["failover_allowed"] is False and dec["pin_reason"] == "session"
    finally:
        g.gw.stop()
