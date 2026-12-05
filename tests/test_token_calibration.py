"""Usage-calibrated token estimates (probe ``token_estimate``).

Ollama documents no tokenizer endpoint, so its input counts are estimates. The probe compares the
estimate with the runtime's own ``usage.prompt_tokens`` on fixed synthetic prompts and stores the largest
ratio per deployment fingerprint; the router raises that deployment's estimates by it — never lowers them.
"""

from __future__ import annotations

from conftest import build_gateway, chat

from modelsaar.config import TokenEstimateConfig
from modelsaar.probes import _calibration_prompts, run_probes
from modelsaar.registry import Measurement
from modelsaar.routing.tokens import calibration_factor, estimate_chat_tokens, estimate_key


def _m(ratio, key=None) -> dict:
    return {"token_estimate": Measurement(task="token_estimate", samples=5, source="probe", conditions={"max_ratio": ratio, "estimate_key": key or estimate_key(TokenEstimateConfig())})}


def test_factor_only_raises_is_bounded_and_is_tied_to_the_estimate_parameters():
    key = estimate_key(TokenEstimateConfig())
    assert calibration_factor({}, key) == 1.0
    assert calibration_factor(_m(0.62), key) == 1.0  # a conservative estimate is never tightened
    assert calibration_factor(_m(1.37), key) == 1.37
    assert calibration_factor(_m(50.0), key) == 4.0  # an absurd ratio is capped, not trusted
    for bad in (float("nan"), float("inf"), True, "1.5", None):
        assert calibration_factor(_m(bad), key) == 1.0, bad
    # Measured against other estimate parameters (the operator changed chars_per_token): not applied.
    assert calibration_factor(_m(1.37, estimate_key(TokenEstimateConfig(chars_per_token=4.0))), key) == 1.0


def test_calibration_prompts_are_fixed_small_and_synthetic():
    a, b = _calibration_prompts(), _calibration_prompts()
    assert a == b and set(a) == {"prose", "code", "digits", "wide_script", "tools"}
    for body in a.values():
        assert estimate_chat_tokens(body, TokenEstimateConfig(), False).input_estimate < 1500


def test_probe_measures_and_router_raises_only_the_dense_deployment(fake):
    """plain:3b's tokenizer is denser than chars/3 (2 characters per token); small:1b's is not."""
    fake.models["plain:3b"].prompt_chars_per_token = 2.0
    fake.models["small:1b"].prompt_chars_per_token = 4.0
    g = build_gateway(f"http://127.0.0.1:{fake.port}")
    try:
        text = "word " * 1500  # 7500 characters: ~2640 by estimate, fits plain:3b's 4096 with 600 out; really 3750 tokens
        assert chat(g, "ollama/plain:3b", text, max_tokens=600).status_code == 200
        reports = {}
        for did in ("ollama/plain:3b", "ollama/small:1b"):
            dep = g.router.registry.get(did)
            reports[did] = g.gw.run(run_probes(g.router.adapters["ollama"], dep, g.gw.store, ["token_estimate"], token_cfg=g.router.cfg.routing.token_estimate))
        dense, sparse = reports["ollama/plain:3b"], reports["ollama/small:1b"]
        assert [r.capability for r in dense.results] == ["token_estimate"] and dense.results[0].value == "measured"
        ratio = dense.measurements[0].conditions["max_ratio"]
        assert ratio > 1.2 and "raised by that factor" in dense.results[0].note
        assert sparse.measurements[0].conditions["max_ratio"] <= 1.0 and "conservative" in sparse.results[0].note
        # A measurement is not a capability: the tri-state table is untouched.
        assert "token_estimate" not in g.router.registry.get("ollama/plain:3b").capabilities
        # The same request no longer fits the dense deployment; the refusal says why.
        r = chat(g, "ollama/plain:3b", text, max_tokens=600)
        assert r.status_code == 422, r.text
        reasons = " ".join(r.json()["error"]["modelsaar"]["blockers"]["ollama/plain:3b"])
        assert "context" in reasons and "calibrated on this deployment's usage.prompt_tokens" in reasons, reasons
        # The other deployment is unaffected, and the calibration survives a refresh (stored per fingerprint).
        assert chat(g, "ollama/small:1b", text, max_tokens=600).status_code == 200
        g.refresh()
        assert g.router.registry.get("ollama/plain:3b").measurements["token_estimate"].conditions["max_ratio"] == ratio
        assert chat(g, "ollama/plain:3b", text, max_tokens=600).status_code == 422
    finally:
        g.gw.stop()


def test_probe_reports_unknown_without_usage_and_changes_nothing(fake):
    g = build_gateway(f"http://127.0.0.1:{fake.port}")
    try:
        dep = g.router.registry.get("ollama/small:1b")
        dep.context_length = 64  # nothing fits half of this context: nothing is sent
        n = len(fake.requests)
        rep = g.gw.run(run_probes(g.router.adapters["ollama"], dep, g.gw.store, ["token_estimate"]))
        assert rep.results[0].value == "unknown" and rep.measurements == [] and len(fake.requests) == n
        assert "token_estimate" not in dep.measurements
    finally:
        g.gw.stop()
