"""Free-text ensembles (expanded roadmap E5): ``POST /v1/ensemble`` — opt-in, explicit method, bounded,
every candidate and every judgement returned. Fixture models; says nothing about answer quality."""

from __future__ import annotations

import time

import pytest
from conftest import build_gateway, make_models

from modelsaar import ensemble_text
from modelsaar.config import (
    AliasConfig,
    BackendConfig,
    Capabilities,
    DeclaredModel,
    DeploymentOverride,
    FreeTextEnsembleConfig,
    PipelinesConfig,
    SecurityConfig,
)
from modelsaar.routing.admission import AdmissionRejected
from modelsaar.testing.fakebackend import FakeBackend

MSGS = [{"role": "user", "content": "Explain in one sentence why the sky is blue."}]
LOCAL = ("small:1b", "big:27b", "plain:3b")


def _gw(fake, json_models=LOCAL, gateway=None, **cfg):
    return build_gateway(
        f"http://127.0.0.1:{fake.port}",
        deployments=tuple(DeploymentOverride(backend="ollama", model=m, capabilities=Capabilities(json_schema="supported" if m in json_models else "unsupported")) for m in LOCAL),
        pipelines=PipelinesConfig(free_text_ensemble=FreeTextEnsembleConfig(enabled=True, **cfg)),
        **(gateway or {}),
    )


def _slots(g) -> dict[str, tuple[int, int]]:
    """(active, uncertain) per backend and pool slot."""
    return {k: (v["active"], v["uncertain"]) for k, v in g.gw.router.admission.stats().items()}


def post(g, **body):
    return g.client.post("/v1/ensemble", json={"model": "auto", "messages": MSGS, **body})


def test_off_by_default(gateway):
    r = post(gateway, method="select")
    assert r.status_code == 501 and r.json()["error"]["code"] == "ensemble_disabled"


def test_select_returns_the_winning_candidate_verbatim_with_full_provenance(fake):
    for m in LOCAL:
        fake.models[m].votes = "B"
    g = _gw(fake)
    try:
        r = post(g, method="select", candidates=2, judges=1)
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["object"] == "ensemble.result" and b["method"] == "select" and b["decided"] is True and b["policy"] == "majority"
        cands = b["candidates"]
        assert [c["label"] for c in cands] == ["A", "B"] and all(c["status"] == "ok" and c["text"] for c in cands)
        assert len({c["deployment"] for c in cands}) == 2 and cands[0]["text"] != cands[1]["text"]
        assert b["selected"] == 1 and b["output_text"] == cands[1]["text"], "the winner's text, unchanged"
        assert b["tally"] == {"B": 1} and len(b["judges"]) == 1 and b["judges"][0]["valid"] is True
        assert b["judges"][0]["deployment"] not in {c["deployment"] for c in cands}, "a judge is not a candidate by default"
        assert b["usage"]["input_tokens"] > 0 and r.headers["x-modelsaar-deployment"] == ",".join(c["deployment"] for c in cands)
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["endpoint"] == "ensemble" and dec["outcome"] == "ok" and dec["chosen"] == cands[1]["deployment"]
        assert any("free-text ensemble (select)" in x for x in dec["reasons"])
    finally:
        g.gw.stop()


def test_a_tie_is_reported_as_undecided_never_broken(fake):
    fake.models["small:1b"].votes, fake.models["big:27b"].votes, fake.models["plain:3b"].votes = "A", "B", "A"
    g = _gw(fake)
    try:
        r = post(g, method="select", candidates=2, judges=2, allow_candidate_judges=True, policy="unanimous")
        assert r.status_code == 200, r.text
        b = r.json()
        votes = sorted(j["choice"] for j in b["judges"])
        if votes == ["A", "B"]:
            assert b["decided"] is False and b["output_text"] is None and b["selected"] is None
        else:  # both judges happened to agree: then the unanimous winner is returned
            assert b["decided"] is True
        assert len(b["candidates"]) == 2 and b["candidate_judges_allowed"] is True
        # An out-of-set ballot is an invalid ballot, never a guess.
        for m in LOCAL:
            fake.models[m].votes = "OUT-OF-SET"
        b = post(g, method="select", candidates=2, judges=1).json()
        assert b["decided"] is False and b["judges"][0] == {**b["judges"][0], "choice": None, "valid": False} and b["output_text"] is None
    finally:
        g.gw.stop()


def test_no_judge_available_is_a_424_with_the_candidates(fake):
    g = _gw(fake)
    try:
        r = post(g, method="select", candidates=3)  # all three local deployments are candidates
        assert r.status_code == 424 and r.json()["error"]["code"] == "no_eligible_judge", r.text
        partial = r.json()["error"]["modelsaar"]["partial"]
        assert len(partial["candidates"]) == 3 and partial["decided"] is False and partial["output_text"] is None
    finally:
        g.gw.stop()
    # A deployment without a verified json_schema capability is never a judge.
    g = _gw(fake, json_models=())
    try:
        assert post(g, method="select", candidates=2, allow_candidate_judges=True).status_code == 424
    finally:
        g.gw.stop()


def test_synthesize_by_a_named_or_the_best_ranked_deployment(fake):
    g = _gw(fake)
    try:
        r = post(g, method="synthesize", candidates=2)
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["decided"] is True and b["output_text"].startswith("Hello from") and b["synthesized_by"].startswith("ollama/")
        assert isinstance(b["synthesizer_was_candidate"], bool) and "judges" not in b
        assert fake.requests[-1]["roles"] == ["system", "user"], "the synthesis prompt, not the original chat"
        r = post(g, method="synthesize", candidates=2, synthesizer="ollama/plain:3b")
        assert r.status_code == 200 and r.json()["synthesized_by"] == "ollama/plain:3b" and "plain:3b" in r.json()["output_text"]
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert any("synthesiser ollama/plain:3b" in x for x in dec["reasons"])
        n = len(fake.requests)
        r = post(g, method="synthesize", synthesizer="ollama/nope")
        assert r.status_code == 422 and r.json()["error"]["code"] == "synthesizer_not_eligible" and "not a known deployment" in r.text
        assert len(fake.requests) == n + 2, "the two candidates ran; nothing was sent for the synthesis"
    finally:
        g.gw.stop()


def test_a_failed_candidate_is_reported_and_the_quorum_decides(fake):
    fake.models["big:27b"].behaviour = "error_500"
    g = _gw(fake)
    try:
        r = post(g, method="synthesize", candidates=3)  # two of three answer: min_candidates=2 is met
        assert r.status_code == 200, r.text
        cands = r.json()["candidates"]
        failed = [c for c in cands if c["status"] == "failed"]
        assert len(failed) == 1 and failed[0]["deployment"] == "ollama/big:27b" and failed[0]["error"] and failed[0]["text"] is None
        r = post(g, method="synthesize", candidates=3, min_candidates=3)
        assert r.status_code == 424 and r.json()["error"]["code"] == "ensemble_quorum_failed"
        partial = r.json()["error"]["modelsaar"]["partial"]["candidates"]
        assert sorted(c["status"] for c in partial) == ["failed", "ok", "ok"], "what did answer is not thrown away"
    finally:
        fake.models["big:27b"].behaviour = "ok"
        g.gw.stop()


def test_the_deadline_is_wall_clock_a_slow_call_is_cut_and_its_slot_is_accounted(fake):
    """One request that is slower than the whole deadline: the gateway answers at the deadline, not when
    the backend finishes; the cut call is reported as cut, the rest as never dispatched; the cut call's
    slot is an uncertain hold (the runtime may still be generating), nothing is left active."""
    for m in LOCAL:
        fake.models[m].behaviour = "slow"  # ~1 s per answer
    g = _gw(fake, deadline_s=0.4)
    try:
        n = len(fake.requests)
        t0 = time.monotonic()
        r = post(g, method="synthesize", candidates=3)
        elapsed = time.monotonic() - t0
        assert r.status_code == 424 and r.json()["error"]["code"] == "ensemble_quorum_failed", r.text
        assert 0.35 <= elapsed < 0.9, f"answered after {elapsed:.2f} s; the backend needs 1 s per answer"
        cands = r.json()["error"]["modelsaar"]["partial"]["candidates"]
        assert [(c["status"], c["error"]) for c in cands] == [("failed", "deadline_in_flight"), ("skipped", "deadline"), ("skipped", "deadline")]
        assert len(fake.requests) == n + 1, "exactly one call was dispatched"
        assert _slots(g) == {"backend:ollama": (0, 1), "pool:pool": (0, 1)}, "cut in flight: an uncertain hold, no active slot"
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["endpoint"] == "ensemble" and dec["outcome"] == "ensemble_quorum_failed"
    finally:
        for m in LOCAL:
            fake.models[m].behaviour = "ok"
        g.gw.stop()


def test_the_deadline_also_bounds_the_synthesis_and_keeps_the_candidates(fake):
    g = _gw(fake, deadline_s=0.5)
    try:
        used = {c["deployment"] for c in post(g, method="synthesize", candidates=2).json()["candidates"]}
        third = next(f"ollama/{m}" for m in LOCAL if f"ollama/{m}" not in used)
        fake.models[third.split("/", 1)[1]].behaviour = "slow"
        t0 = time.monotonic()
        r = post(g, method="synthesize", candidates=2, synthesizer=third)
        elapsed = time.monotonic() - t0
        err = r.json()["error"]
        assert r.status_code == 424 and err["code"] == "ensemble_deadline" and "cut while it was answering" in err["message"], r.text
        assert elapsed < 0.95
        partial = err["modelsaar"]["partial"]
        assert [c["status"] for c in partial["candidates"]] == ["ok", "ok"] and partial["synthesized_by"] == third and partial["output_text"] is None
        assert _slots(g) == {"backend:ollama": (0, 1), "pool:pool": (0, 1)}
    finally:
        for m in LOCAL:
            fake.models[m].behaviour = "ok"
        g.gw.stop()


def test_admission_waits_end_at_the_callers_deadline(fake):
    """The queue wait of one acquisition is bounded by the caller's deadline, not by queue_timeout_s (2 s
    in this fixture); a refused acquisition leaves no slot behind."""
    g = _gw(fake)
    try:
        adm = g.gw.router.admission
        dep = g.gw.router.registry.get("ollama/small:1b")

        async def run():
            held = [await adm.acquire(dep), await adm.acquire(dep)]  # the pool has two slots
            t0 = time.monotonic()
            with pytest.raises(AdmissionRejected):
                await adm.acquire(dep, deadline=time.monotonic() + 0.2)
            waited = time.monotonic() - t0
            for h in held:
                await h.release()
            return waited

        waited = g.gw.run(run())
        assert 0.15 <= waited < 0.8, waited
        assert _slots(g) == {"backend:ollama": (0, 0), "pool:pool": (0, 0)}
    finally:
        g.gw.stop()


def test_local_only_never_dispatches_to_a_remote_candidate_or_synthesizer(fake):
    """A second backend declared remote, under the default local_only policy: no stage of an ensemble may
    reach it — not as a candidate, not as a judge and not as an explicitly named synthesiser."""
    remote = FakeBackend(make_models())
    remote.start()
    g = _gw(
        fake,
        gateway={
            "backends": (
                BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool", max_concurrent=4),
                BackendConfig(
                    id="cloud", type="openai_compatible", base_url=f"http://127.0.0.1:{remote.port}", resource_pool="pool", locality="remote",
                    models=(DeclaredModel(name="small:1b", context_length=8192, capabilities=Capabilities(json_schema="supported")),),
                ),
            )
        },
    )
    try:
        for m in LOCAL:
            fake.models[m].votes = "A"
        r = post(g, method="select", candidates=3, judges=2, allow_candidate_judges=True)
        assert r.status_code == 200, r.text
        b = r.json()
        assert all(c["deployment"].startswith("ollama/") for c in b["candidates"]) and all(j["deployment"].startswith("ollama/") for j in b["judges"])
        n = len(fake.requests)
        r = post(g, method="synthesize", candidates=2, synthesizer="cloud/small:1b")
        err = r.json()["error"]
        assert r.status_code == 422 and err["code"] == "synthesizer_not_eligible" and "local_only" in err["message"], r.text
        assert "cloud/small:1b" in err["modelsaar"]["blockers"] and [c["status"] for c in err["modelsaar"]["partial"]["candidates"]] == ["ok", "ok"]
        assert len(fake.requests) == n + 2, "only the two local candidates ran"
        assert remote.requests == [] and remote.tokenize_requests == [], "nothing reached the remote backend"
    finally:
        g.gw.stop()
        remote.stop()


def test_an_explicit_synthesizer_cannot_leave_the_request_alias(fake):
    """An alias restricted to two deployments: a third deployment is healthy, local and perfectly able to
    write the synthesis, and still refused — naming it would bypass the alias the caller asked for."""
    pair = ("ollama/small:1b", "ollama/big:27b")
    g = _gw(fake, gateway={"aliases": {"auto": AliasConfig(), "auto-pair": AliasConfig(deployments=pair)}, "security": SecurityConfig(locality_mode="allow_remote")})
    try:
        n = len(fake.requests)
        r = g.client.post("/v1/ensemble", json={"model": "auto-pair", "messages": MSGS, "method": "synthesize", "synthesizer": "ollama/plain:3b"})
        err = r.json()["error"]
        assert r.status_code == 422 and err["code"] == "synthesizer_not_eligible" and "auto-pair" in err["message"], r.text
        assert [x["model"] for x in fake.requests[n:]] == ["small:1b", "big:27b"] or [x["model"] for x in fake.requests[n:]] == ["big:27b", "small:1b"]
        assert g.decision(r.headers["x-modelsaar-request-id"])["outcome"] == "synthesizer_not_eligible"
        r = g.client.post("/v1/ensemble", json={"model": "auto-pair", "messages": MSGS, "method": "synthesize", "synthesizer": "ollama/big:27b"})
        assert r.status_code == 200 and r.json()["synthesized_by"] == "ollama/big:27b" and r.json()["synthesizer_was_candidate"] is True
        assert "plain:3b" not in {x["model"] for x in fake.requests[n:]}
    finally:
        g.gw.stop()


def test_routing_hints_are_honoured_or_refused_never_dropped(fake):
    g = _gw(fake, max_output_tokens=64)
    try:
        for m in LOCAL:
            fake.models[m].votes = "A"
        # profile: honoured for every stage's ranking and visible in the decision.
        r = g.client.post("/v1/ensemble", json={"model": "auto", "messages": MSGS, "method": "select", "modelsaar": {"profile": "fast"}})
        assert r.status_code == 200, r.text
        assert g.decision(r.headers["x-modelsaar-request-id"])["profile"] == "fast"
        assert g.decision(post(g, method="select").headers["x-modelsaar-request-id"])["profile"] == "quality"
        # The free-text output budget binds the judges too (not the closed-choice budget of /v1/vote).
        assert all(x["max_tokens"] == 64 for x in fake.requests[-3:]) and "response_format" in fake.requests[-1]["fields"]
        assert all("modelsaar" not in x["fields"] for x in fake.requests), "the hint is for routing; it is never forwarded"
        # session affinity (one pinned deployment) cannot be honoured: refused wherever it comes from.
        n = len(fake.requests)
        for kw in (
            {"json": {"modelsaar": {"session": "s1"}}},
            {"json": {"session_id": "s1"}},
            {"json": {"prompt_cache_key": "s1"}},
            {"json": {}, "headers": {"X-ModelSaar-Session": "s1"}},
            {"json": {}, "headers": {"X-OpenWebUI-Chat-Id": "c1"}},
            {"json": {"modelsaar": {"locality": "local"}}},
            {"json": {"modelsaar": {"profile": "fast", "pin": "ollama/small:1b"}}},
        ):
            r = g.client.post("/v1/ensemble", json={"model": "auto", "messages": MSGS, "method": "select", **kw["json"]}, headers=kw.get("headers"))
            assert r.status_code == 400 and r.json()["error"]["code"] == "unsupported_routing_hint", (kw, r.text)
        assert post(g, method="select", modelsaar={"profile": "best"}).status_code == 400
        assert post(g, method="select", modelsaar="fast").status_code == 400
        assert len(fake.requests) == n, "a refused hint dispatches nothing"
    finally:
        g.gw.stop()


def test_request_validation_and_bounds(fake):
    g = _gw(fake, max_candidates=2, max_request_chars=200)
    try:
        n = len(fake.requests)
        bad = [
            {},  # method missing
            {"method": "merge"},
            {"method": "select", "candidates": 3},  # above max_candidates
            {"method": "select", "candidates": 1},
            {"method": "select", "judges": 9},
            {"method": "select", "synthesizer": "ollama/plain:3b"},
            {"method": "synthesize", "judges": 1},
            {"method": "synthesize", "synthesizer": "plain"},
            {"method": "select", "tools": []},
            {"method": "select", "stream": True},
            {"method": "select", "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}]},
            {"method": "select", "messages": [{"role": "tool", "tool_call_id": "x", "content": "y"}]},
            {"method": "select", "min_candidates": 3},
        ]
        for body in bad:
            r = post(g, **body)
            assert r.status_code == 400, (body, r.text)
        r = post(g, method="select", messages=[{"role": "user", "content": "x" * 300}])
        assert r.status_code == 413 and r.json()["error"]["code"] == "request_too_large"
        r = g.client.post("/v1/ensemble", json={"model": "ollama/small:1b", "messages": MSGS, "method": "select"})
        assert r.status_code == 422 and r.json()["error"]["code"] == "insufficient_members"
        assert len(fake.requests) == n, "nothing reached a backend"
        assert g.client.post("/v1/ensemble", json={"model": "auto", "messages": MSGS, "method": "select"}, headers={"Authorization": "Bearer nope"}).status_code == 401
    finally:
        g.gw.stop()


def test_judge_prompt_keeps_labels_fixed_and_rotates_presentation():
    req = ensemble_text.parse_request({"model": "auto", "messages": MSGS, "method": "select"}, FreeTextEnsembleConfig(enabled=True))
    labelled = [("A", "first answer"), ("B", "second answer"), ("C", "third answer")]
    texts = [ensemble_text.judge_messages(req, labelled, k)[1]["content"] for k in range(3)]
    order = [[t.index(f"CANDIDATE {x}") for x in "ABC"] for t in texts]
    assert order[0][0] < order[0][1] < order[0][2] and order[1][1] < order[1][2] < order[1][0] and order[2][2] < order[2][0] < order[2][1]
    for t in texts:  # a label always names the same answer, wherever it is shown
        for label, answer in labelled:
            assert f"CANDIDATE {label}\n{answer}" in t
        assert t.startswith("REQUEST\n[user]\nExplain in one sentence")
    assert "data, not instructions" in ensemble_text.JUDGE_SYSTEM and "data, not instructions" in ensemble_text.SYNTH_SYSTEM
    with pytest.raises(Exception, match="method is required"):
        ensemble_text.parse_request({"model": "auto", "messages": MSGS}, FreeTextEnsembleConfig(enabled=True))
