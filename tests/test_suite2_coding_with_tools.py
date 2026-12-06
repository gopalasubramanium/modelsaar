"""Suite 2 coding_with_tools tasks and the two-turn evaluation path (WO 2.3; docs/evaluation-suite2.md).

* Tool tasks: every gold call passes the real ``score()`` and malformed calls fail.
* Two-turn tasks: the harness sends turn 1, appends the *actual* tool call (with the id the deployment issued)
  and a ``tool`` message with the fixture's ``tool_result``, and sends turn 2. The gateway pins the round trip
  (``failover_allowed`` false, ``pin_reason`` tool_round_trip) and the harness fails a task whose turn 2 lands
  elsewhere or is refused.
* ``code_exec``: sandbox-or-skip only. Positive checks inject a runner that returns a trusted result record and
  never executes anything; with no backend every task is skipped and counted as skipped, never passed.
* Tools are never dropped: with no tool-capable deployment a tool task gets HTTP 422 with blockers and remedies.
* No prompt, completion, tool-result text or argument value reaches decision, log or checkpoint records.

Fake backends on loopback only; no model, sandbox or network is used.
"""

from __future__ import annotations

import collections
import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import build_gateway

from modelsaar.config import Capabilities, DeploymentOverride
from modelsaar.evaluation import harness, sandbox
from modelsaar.evaluation.harness import EvalRun, load_tasks, run_simulated, summarize
from modelsaar.evaluation.scoring import SCORER_VERSION, score
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "src" / "modelsaar" / "evaluation" / "fixtures" / "suite2-coding_with_tools.jsonl"
TASKS = load_tasks(FILE)
FOLLOW = [t for t in TASKS if "follow_up" in t]
SINGLE = [t for t in TASKS if t["expected"]["type"] == "tool_call" and "follow_up" not in t]
CODE = [t for t in TASKS if t["expected"]["type"] == "code_exec"]
TOOL_TASKS = FOLLOW + SINGLE


def _resp(content: str | None = None, tool_calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        msg["tool_calls"] = tool_calls
    return {"choices": [{"message": msg}]}


def _gold_args(task: dict[str, Any]) -> dict[str, Any]:
    tool = next(t["function"] for t in task["tools"] if t["function"]["name"] == task["expected"]["name"])
    contains = task["expected"].get("args_contains") or {}
    return {key: contains.get(key, "value") for key in tool["parameters"]["required"]}


def _call(task: dict[str, Any], args: dict[str, Any] | None = None, cid: str | None = "call_gold_1", name: str | None = None) -> dict[str, Any]:
    call: dict[str, Any] = {"type": "function", "function": {"name": name or task["expected"]["name"], "arguments": json.dumps(_gold_args(task) if args is None else args)}}
    if cid is not None:
        call["id"] = cid
    return call


# ---------------------------------------------------------------------------------------------- the data


def test_coding_with_tools_has_sixty_tasks_in_six_families_with_the_approved_mix() -> None:
    assert len(TASKS) == 60
    assert collections.Counter(t["split"] for t in TASKS) == {"calib": 30, "test": 30}
    families = collections.Counter((t["template_family"], t["split"]) for t in TASKS)
    assert families == {
        ("ct-shell-call", "calib"): 10, ("ct-read-followup", "calib"): 10, ("ct-code-func", "calib"): 10,
        ("ct-search-call", "test"): 10, ("ct-grep-followup", "test"): 10, ("ct-code-transform", "test"): 10,
    }  # fmt: skip
    assert (len(SINGLE), len(FOLLOW), len(CODE)) == (20, 20, 20)
    assert {t["category"] for t in TOOL_TASKS} == {"agent"} and {t["category"] for t in CODE} == {"coding"}
    assert {json.dumps(t["budget"]) for t in TASKS} == {'{"max_output_tokens": 512}'}
    assert {t["stratum"] for t in TASKS} == {"coding_with_tools"}


def test_tool_follow_ups_carry_their_tool_result_and_no_fixture_tool_call_ids() -> None:
    for t in FOLLOW:
        assert set(t["follow_up"]) == {"tool_result", "expected"}
        lines = t["follow_up"]["tool_result"].splitlines()
        assert t["follow_up"]["expected"] == {"type": "number", "value": len(lines)} and lines
        assert [m["role"] for m in t["messages"]] == ["user"], "turn 1 only: the harness appends the actual call"
    text = FILE.read_text(encoding="utf-8")
    assert "tool_call_id" not in text and '"call_' not in text, "affinity is never fabricated from fixture ids"


def test_tool_schemas_use_only_what_the_scorer_checks_and_args_contains_names_required_parameters() -> None:
    for t in TOOL_TASKS:
        names = [tool["function"]["name"] for tool in t["tools"]]
        assert t["expected"]["name"] in names
        params = next(tool["function"]["parameters"] for tool in t["tools"] if tool["function"]["name"] == t["expected"]["name"])
        assert params["type"] == "object" and params["additionalProperties"] is False
        assert set(params) <= {"type", "properties", "required", "additionalProperties"}
        assert set(t["expected"]["args_contains"]) <= set(params["required"])


# ---------------------------------------------------------------------------------------------- tool_call scoring


def test_every_tool_task_gold_call_passes_and_malformed_tool_calls_fail_the_real_scorer() -> None:
    for t in TOOL_TASKS:
        assert score(t, _resp(tool_calls=[_call(t)]))[0] is True, t["id"]
        bad_args = {k: "zzz" for k in _gold_args(t)}
        for bad in (
            _resp(tool_calls=[_call(t, cid=None)]),  # no id
            _resp(tool_calls=[_call(t, name="other_tool")]),  # wrong tool
            _resp(tool_calls=[_call(t, args={})]),  # missing required arguments
            _resp(tool_calls=[_call(t, args=bad_args)]),  # arguments without the expected substring
            _resp(tool_calls=[_call(t, args={k: ["list"] for k in _gold_args(t)})]),  # schema violation
            _resp(content="I would run the tool now."),  # text instead of a call
        ):
            assert score(t, bad)[0] is False, (t["id"], bad)


def test_every_follow_up_final_turn_gold_passes_and_a_wrong_count_fails() -> None:
    for t in FOLLOW:
        final = {**t, "expected": t["follow_up"]["expected"]}
        n = t["follow_up"]["expected"]["value"]
        assert score(final, _resp(f"The file lists {n} lines."))[0] is True, t["id"]
        assert score(final, _resp(f"The file lists {n + 1} lines."))[0] is False, t["id"]


# ---------------------------------------------------------------------------------------------- code_exec


def _code_reply(t: dict[str, Any]) -> str:
    return f"```python\ndef {t['messages'][0]['content'].split('`')[1]}(*a):\n    pass\n```"


def _trusted_runner(harness_stdout: str, rc: int = 0, record: bool = True, completed: bool = True):
    """Returns a result record as the trusted sandbox runner frames it; executes nothing."""
    seen: list[tuple[str, str, float]] = []

    def runner(code: str, harness_src: str, timeout_s: float) -> tuple[str, str, int, str]:
        seen.append((code, harness_src, timeout_s))
        rec = {"nonce": "", "model_ran": True, "harness_completed": completed, "harness_stdout": harness_stdout, "error": None}
        framed = f"\n{sandbox.RESULT_BEGIN}\n{json.dumps(rec)}\n{sandbox.RESULT_END}\n" if record else ""
        return framed, "", rc, "injected"

    runner.seen = seen  # type: ignore[attr-defined]
    return runner


def test_code_exec_tasks_score_from_the_trusted_result_record_only_with_an_injected_runner() -> None:
    for t in CODE:
        reply = _resp(_code_reply(t))
        ok_runner = _trusted_runner(t["expected"]["stdout"])
        assert score(t, reply, runner=ok_runner)[0] is True, t["id"]
        code, harness_src, timeout = ok_runner.seen[0]
        assert code.startswith("def ") and harness_src == t["expected"]["harness"] and timeout == 10.0
        assert score(t, reply, runner=_trusted_runner(t["expected"]["stdout"] + "\nextra"))[0] is False
        assert score(t, reply, runner=_trusted_runner(t["expected"]["stdout"], rc=1))[0] is False
        assert score(t, reply, runner=_trusted_runner(t["expected"]["stdout"], record=False))[0] is False
        assert score(t, reply, runner=_trusted_runner(t["expected"]["stdout"], completed=False))[0] is False


def test_code_exec_without_an_isolation_backend_is_skipped_never_run_and_counted_as_skipped(monkeypatch) -> None:
    monkeypatch.setattr(sandbox, "available", lambda: (None, sandbox.NO_BACKEND_REASON))

    def never(*a: Any, **k: Any) -> Any:
        raise AssertionError("code must not run without an isolation backend")

    monkeypatch.setattr(sandbox, "run", never)
    records: dict[str, dict[str, Any]] = {}
    for t in CODE:
        ok, detail = score(t, _resp(_code_reply(t)))
        assert ok is None and detail.startswith("skipped: no isolation backend"), t["id"]
        records[t["id"]] = {"ok": ok, "skipped": True, "detail": detail, "status": 200, "latency_ms": 1.0}
    single = SINGLE[0]
    records[single["id"]] = {"ok": True, "status": 200, "latency_ms": 1.0}
    s = summarize(records, [*CODE, single])
    assert s["n"] == 21 and s["skipped"] == 20 and s["n_scored"] == 1 and s["success"] == 1.0
    assert s["per_category"]["coding"] == {"success": None, "n": 0, "skipped": 20, "ci95": [0.0, 0.0]}


# ---------------------------------------------------------------------------------------------- two-turn harness


def _agent_backend(*extra: FakeModel) -> FakeBackend:
    f = FakeBackend([FakeModel("agent:7b", ["completion", "tools"], 16384, parameter_size="7B", good_at=["agent"]),
                     FakeModel("chat:1b", ["completion"], 8192, parameter_size="1B", loaded=True), *extra])  # fmt: skip
    f.start()
    return f


def _eval_run(g, **kw: Any) -> EvalRun:
    run = EvalRun(g.url, g.api_key, g.admin_key, simulated=True, **kw)
    run.fingerprints = {d["id"]: d["fingerprint"] for d in run.deployments()}
    return run


def _sensitive(t: dict[str, Any]) -> list[str]:
    """Text that must never be recorded: the prompt, every tool-result line, and the fake's argument values and
    answer text."""
    return [t["messages"][0]["content"], *t["follow_up"]["tool_result"].splitlines(), "README.md", "git status", "Tool result received", "Final answer"]


def test_every_tool_follow_up_is_pinned_to_its_turn_1_deployment_through_the_harness(tmp_path, capsys) -> None:
    f = _agent_backend()
    g = build_gateway(f"http://127.0.0.1:{f.port}", deployments=())
    try:
        checkpoint = tmp_path / "records.jsonl"
        run = _eval_run(g, checkpoint=checkpoint)
        for t in FOLLOW:
            before = len(f.requests)
            rec = run.run_one(t, "auto", "auto")
            assert rec["ok"] is True and rec["continuity"] == "same", (t["id"], rec["detail"])
            assert rec["status"] == 200 and rec["turn2"]["status"] == 200
            assert rec["deployment"] == rec["turn2"]["deployment"] == "ollama/agent:7b"
            assert rec["fingerprint"] == rec["turn2"]["fingerprint"] == run.fingerprints["ollama/agent:7b"]
            assert rec["request_id"] != rec["turn2"]["request_id"]
            sent = f.requests[before:]
            assert [s["roles"] for s in sent] == [["user"], ["user", "assistant", "tool"]], "turn 2 ends on the tool result"
            d1, d2 = g.decision(rec["request_id"]), g.decision(rec["turn2"]["request_id"])
            assert d2["failover_allowed"] is False and d2["pin_reason"] == "tool_round_trip"
            assert d2["affinity"]["tool_round_trip"] == d1["chosen"] == d2["chosen"] == rec["deployment"]
            # The pin comes from the id the deployment actually issued in turn 1, never from the fixture.
            assert d2["requirements"]["outstanding_tool_call_ids"] == ["call_agent_7b_0"]
            for secret in _sensitive(t):
                assert secret not in json.dumps(d1, ensure_ascii=False) and secret not in json.dumps(d2, ensure_ascii=False), (t["id"], secret)
        text = checkpoint.read_text(encoding="utf-8")
        assert len(text.splitlines()) == 20
        logged = capsys.readouterr().err
        for t in FOLLOW:
            for secret in _sensitive(t):
                assert secret not in text and secret not in logged, (t["id"], secret)
    finally:
        g.gw.stop()
        f.stop()


VALUE_FREE_DETAIL = re.compile(
    r"tool call (bash|read_file|search_code): (valid|[a-z ,'-]+)"
    r"(; turn 2 ran on [\w/:.-]+, not on the turn-1 deployment [\w/:.-]+|; final answer: (correct|incorrect))?"
)
FAKE_ANSWER_TEXT = ("Tool result received", "Final answer", "I would list the files", "README.md", "git status", "pytest -q")


def _forbidden(t: dict[str, Any]) -> list[str]:
    """Every piece of task or answer text that must never be recorded for a tool task."""
    texts = [t["messages"][0]["content"], *FAKE_ANSWER_TEXT]
    if "follow_up" in t:
        texts += t["follow_up"]["tool_result"].splitlines()
    return texts


def _absent(blob: str, t: dict[str, Any]) -> None:
    for text in _forbidden(t):
        assert text not in blob, (t["id"], text)
    # Expected argument substrings are short words ("ls", "du", "git log"), so match them as whole words, after
    # removing task ids (s2-ct-grep-followup-01 names its family; it is an identifier, not an argument value).
    without_ids = re.sub(r"s2-ct-[a-z-]+-\d{2}", "", blob)
    for value in t["expected"]["args_contains"].values():
        assert not re.search(rf"(?<![A-Za-z0-9_]){re.escape(value)}(?![A-Za-z0-9_])", without_ids), (t["id"], value)


def test_no_tool_task_records_prompt_tool_result_argument_values_or_answer_text(tmp_path, capsys) -> None:
    f = _agent_backend()
    g = build_gateway(f"http://127.0.0.1:{f.port}", deployments=())
    try:
        checkpoint = tmp_path / "records.jsonl"
        run = _eval_run(g, checkpoint=checkpoint)
        recs = {t["id"]: run.run_one(t, "auto", "auto") for t in TOOL_TASKS}
        logged = capsys.readouterr().err
        lines = checkpoint.read_text(encoding="utf-8").splitlines()
        assert len(lines) == len(TOOL_TASKS) == 40
        by_id = {json.loads(line)["task"]: line for line in lines}
        for t in TOOL_TASKS:
            rec = recs[t["id"]]
            assert VALUE_FREE_DETAIL.fullmatch(rec["detail"].removeprefix("turn 1: ").replace("; turn 2: final answer", "; final answer")), rec["detail"]
            decisions = [g.decision(rec["request_id"])]
            if "turn2" in rec:
                decisions.append(g.decision(rec["turn2"]["request_id"]))
            for blob in (by_id[t["id"]], logged, *(json.dumps(d, ensure_ascii=False) for d in decisions)):
                _absent(blob, t)
        assert sum("turn2" in r for r in recs.values()) == 20 and all(recs[t["id"]]["ok"] for t in FOLLOW)
    finally:
        g.gw.stop()
        f.stop()


def test_value_free_details_still_say_why_a_tool_call_failed() -> None:
    t = SINGLE[0]
    bad = {k: "zzz" for k in _gold_args(t)}
    cases = {
        "tool call bash: the expected tool was not called": _resp("text only"),
        "tool call bash: tool call has no id": _resp(tool_calls=[_call(t, cid=None)]),
        "tool call bash: a required argument is missing": _resp(tool_calls=[_call(t, args={})]),
        "tool call bash: arguments lack the expected content": _resp(tool_calls=[_call(t, args=bad)]),
        "tool call bash: arguments do not conform to the tool's parameter schema": _resp(tool_calls=[_call(t, args={k: ["l"] for k in bad})]),
        "tool call bash: valid": _resp(tool_calls=[_call(t)]),
    }
    assert t["expected"]["name"] == "bash"
    for want, reply in cases.items():
        def handler(request: httpx.Request, reply: dict[str, Any] = reply) -> httpx.Response:
            return httpx.Response(200, json=reply, headers={"x-modelsaar-deployment": "local/a", "x-modelsaar-request-id": "req_1"})

        rec = _mock_run(handler).run_one(t, "auto", "auto")
        assert rec["detail"] == want
        assert t["expected"]["args_contains"]["command"] not in rec["detail"].replace("bash", "")


def test_a_fixture_only_transcript_with_an_invented_tool_call_id_is_not_pinned() -> None:
    f = _agent_backend()
    g = build_gateway(f"http://127.0.0.1:{f.port}", deployments=())
    try:
        t = FOLLOW[0]
        invented = {**_call(t, cid="call_invented_1")}
        msgs = [*t["messages"], {"role": "assistant", "content": None, "tool_calls": [invented]},
                {"role": "tool", "tool_call_id": "call_invented_1", "content": t["follow_up"]["tool_result"]}]  # fmt: skip
        r = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": msgs, "tools": t["tools"]})
        assert r.status_code == 200
        d = g.decision(r.headers["x-modelsaar-request-id"])
        assert "tool_round_trip" not in d["affinity"] and d.get("pin_reason") != "tool_round_trip"
    finally:
        g.gw.stop()
        f.stop()


def test_the_harness_fails_a_follow_up_whose_pin_breaks_with_422(tmp_path) -> None:
    # A second tool-capable deployment stays eligible, so the only thing refusing turn 2 is the pin itself.
    f = _agent_backend(FakeModel("agent-alt:3b", ["completion", "tools"], 8192, parameter_size="3B", good_at=["agent"]))
    g = build_gateway(f"http://127.0.0.1:{f.port}", deployments=())
    try:
        run = _eval_run(g)
        post = run.c.post
        calls = {"n": 0}

        def post_then_disable(*a: Any, **k: Any) -> httpx.Response:
            r = post(*a, **k)
            calls["n"] += 1
            if calls["n"] == 1:  # turn 1 answered: the deployment that issued the call goes away
                g.router.registry.get(r.headers["x-modelsaar-deployment"]).enabled = False
            return r

        run.c.post = post_then_disable  # type: ignore[method-assign]
        rec = run.run_one(FOLLOW[0], "auto", "auto")
        assert rec["ok"] is False and rec["continuity"] == "not_answered"
        assert rec["turn2"]["status"] == 422 and rec["turn2"]["deployment"] is None
        assert "turn 2: HTTP 422" in rec["detail"] and "cross-model handover" in rec["detail"]
        d2 = g.decision(rec["turn2"]["request_id"])
        assert d2["outcome"] == "affinity_broken" and d2["failover_allowed"] is False and d2["pin_reason"] == "tool_round_trip"
    finally:
        g.gw.stop()
        f.stop()


def _mock_run(handler) -> EvalRun:
    run = EvalRun("http://gateway.invalid", "k", "a", simulated=False)
    run.c = httpx.Client(base_url="http://gateway.invalid", transport=httpx.MockTransport(handler))
    run.fingerprints = {"local/a": "fp-a", "local/b": "fp-b"}
    return run


def _scripted(t: dict[str, Any], turn2_status: int = 200, turn2_dep: str = "local/a", turn1_reply: dict[str, Any] | None = None):
    sent: list[dict[str, Any]] = []
    n = t["follow_up"]["expected"]["value"]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent.append(body)
        if len(sent) == 1:
            return httpx.Response(200, json=turn1_reply or _resp(tool_calls=[_call(t, cid="call_actual_9")]),
                                  headers={"x-modelsaar-deployment": "local/a", "x-modelsaar-request-id": "req_1"})  # fmt: skip
        if turn2_status != 200:
            err = {"error": {"code": "no_eligible_deployment", "message": "tool round trip in progress; cross-model handover refused (affinity_broken)"}}
            return httpx.Response(turn2_status, json=err, headers={"x-modelsaar-request-id": "req_2"})
        return httpx.Response(200, json=_resp(f"There are {n} lines."), headers={"x-modelsaar-deployment": turn2_dep, "x-modelsaar-request-id": "req_2"})

    return handler, sent


def test_the_harness_appends_the_actual_call_id_and_the_fixture_tool_result_for_turn_2() -> None:
    t = FOLLOW[0]
    handler, sent = _scripted(t)
    rec = _mock_run(handler).run_one(t, "auto", "auto")
    assert rec["ok"] is True and rec["continuity"] == "same"
    assert rec["turn2"] == {"status": 200, "deployment": "local/a", "request_id": "req_2", "latency_ms": rec["turn2"]["latency_ms"], "fingerprint": "fp-a"}
    turn2 = sent[1]["messages"]
    assert turn2[: len(t["messages"])] == t["messages"]
    assert turn2[-2]["role"] == "assistant" and turn2[-2]["tool_calls"][0]["id"] == "call_actual_9"
    assert turn2[-1] == {"role": "tool", "tool_call_id": "call_actual_9", "content": t["follow_up"]["tool_result"]}
    assert sent[1]["tools"] == t["tools"], "tools are sent again, never dropped"


def test_the_harness_fails_a_follow_up_answered_by_another_deployment_even_when_the_text_scores() -> None:
    t = FOLLOW[0]
    handler, _ = _scripted(t, turn2_dep="local/b")
    rec = _mock_run(handler).run_one(t, "auto", "auto")
    assert rec["ok"] is False and rec["continuity"] == "moved"
    assert rec["turn2"]["deployment"] == "local/b" and rec["turn2"]["fingerprint"] == "fp-b"
    assert "turn 2 ran on local/b, not on the turn-1 deployment local/a" in rec["detail"]


def test_the_harness_fails_a_follow_up_whose_turn_2_is_refused() -> None:
    t = FOLLOW[0]
    handler, _ = _scripted(t, turn2_status=422)
    rec = _mock_run(handler).run_one(t, "auto", "auto")
    assert rec["ok"] is False and rec["continuity"] == "not_answered" and rec["turn2"]["status"] == 422
    assert rec.get("violation") is None, "a broken pin is a failed task, not a capability violation of turn 1"


def test_the_harness_does_not_send_turn_2_when_turn_1_is_not_a_valid_call() -> None:
    t = FOLLOW[0]
    for reply in (_resp("I cannot use tools."), _resp(tool_calls=[_call(t, cid=None)]), _resp(tool_calls=[_call(t, args={})])):
        handler, sent = _scripted(t, turn1_reply=reply)
        rec = _mock_run(handler).run_one(t, "auto", "auto")
        assert rec["ok"] is False and rec["continuity"] == "not_reached" and "turn2" not in rec
        assert len(sent) == 1


def test_single_turn_records_are_unchanged_by_the_two_turn_path() -> None:
    t = SINGLE[0]
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=_resp(tool_calls=[_call(t)]), headers={"x-modelsaar-deployment": "local/a", "x-modelsaar-request-id": "req_1"})

    rec = _mock_run(handler).run_one(t, "auto", "auto")
    assert rec["ok"] is True and len(sent) == 1
    assert "turn2" not in rec and "continuity" not in rec


# ---------------------------------------------------------------------------------------------- checkpoint identity


def _resume_run(tmp_path: Path, records: list[dict[str, Any]], fingerprints: dict[str, str]) -> EvalRun:
    cp = tmp_path / "cp.jsonl"
    cp.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    run = EvalRun("http://gateway.invalid", "k", "a", simulated=False, checkpoint=cp, resume=True)
    run.fingerprints = fingerprints
    return run


def _bound(t: dict[str, Any], fingerprints: dict[str, str], **fields: Any) -> dict[str, Any]:
    run = EvalRun("http://gateway.invalid", "k", "a", simulated=False)
    run.fingerprints = fingerprints
    return run._bind({"task": t["id"], "policy": "auto", "ok": True, **fields}, t, "auto")


def test_resume_checks_both_turn_deployments_and_leaves_single_turn_records_as_before(tmp_path) -> None:
    fps = {"local/a": "fp-a", "local/b": "fp-b"}
    t, single = FOLLOW[0], SINGLE[0]
    two = _bound(t, fps, deployment="local/a", fingerprint="fp-a", turn2={"deployment": "local/a", "fingerprint": "fp-a"})
    one = _bound(single, fps, deployment="local/a", fingerprint="fp-a")
    run = _resume_run(tmp_path, [two, one], fps)
    assert run._resumable(t, "auto") == two and run._resumable(single, "auto") == one

    changed = {**two, "turn2": {"deployment": "local/a", "fingerprint": "fp-old"}}
    run = _resume_run(tmp_path, [changed], fps)
    assert run._resumable(t, "auto") is None and run.resume_rejected == {"deployment_changed": 1}

    gone = {**two, "turn2": {"deployment": "local/gone", "fingerprint": "fp-x"}}
    run = _resume_run(tmp_path, [gone], fps)
    assert run._resumable(t, "auto") is None and run.resume_rejected == {"deployment_not_eligible": 1}

    edited = json.loads(json.dumps(t))
    edited["follow_up"]["tool_result"] += "\nextra line"
    run = _resume_run(tmp_path, [two], fps)
    assert run._resumable(edited, "auto") is None and run.resume_rejected == {"task_changed": 1}
    assert harness.task_identity(edited) != harness.task_identity(t)


# ---------------------------------------------------------------------------------------------- run_simulated


def test_run_simulated_runs_two_turn_tool_tasks_pinned_and_skips_code_without_a_backend() -> None:
    tasks = [*FOLLOW[:2], *FOLLOW[-2:], SINGLE[0], CODE[0], CODE[-1]]
    rep = run_simulated(tasks, seed=3)
    follow_ids = {t["id"] for t in tasks if "follow_up" in t}
    follow_recs = [r for r in rep["records"] if r["task"] in follow_ids]
    assert follow_recs
    assert all(r["continuity"] in {"same", "not_reached"} for r in follow_recs)
    reached = [r for r in follow_recs if r["continuity"] == "same"]
    assert reached and all(r["turn2"]["deployment"] == r["deployment"] for r in reached)
    assert any(r["ok"] is True and r["policy"] == "auto" for r in reached)
    code_recs = [r for r in rep["records"] if r["task"] in {CODE[0]["id"], CODE[-1]["id"]}]
    if rep["sandbox"]["backend"] is None:
        assert code_recs and all(r.get("skipped") and r["ok"] is None for r in code_recs if r.get("status") == 200)
        res = rep["results"]["auto (live routing)"]
        assert res["skipped"] >= 1 and res["n_scored"] == res["n"] - res["skipped"]
    assert {r["scorer_version"] for r in rep["records"]} == {SCORER_VERSION}


# ---------------------------------------------------------------------------------------------- tools are never dropped


def test_a_tool_task_without_a_tool_capable_deployment_gets_422_with_blockers_and_is_never_sent() -> None:
    f = FakeBackend([FakeModel("agent:7b", ["completion", "tools"], 16384, parameter_size="7B", good_at=["agent"]),
                     FakeModel("chat:1b", ["completion"], 8192, parameter_size="1B", loaded=True)])  # fmt: skip
    f.start()
    g = build_gateway(
        f"http://127.0.0.1:{f.port}",
        deployments=(DeploymentOverride(backend="ollama", model="agent:7b", capabilities=Capabilities(tools="unsupported")),),
    )
    try:
        before = len(f.requests)
        for t in TOOL_TASKS:
            r = g.client.post("/v1/chat/completions", json={"model": "auto", "messages": t["messages"], "tools": t["tools"]})
            assert r.status_code == 422, t["id"]
            err = r.json()["error"]
            blockers = err["modelsaar"]["blockers"]
            assert any("capability tools is unsupported (operator)" in b for b in blockers["ollama/agent:7b"])
            assert any("capability tools is unsupported" in b for b in blockers["ollama/chat:1b"])
            assert err["modelsaar"]["remedies"]
            d = g.decision(r.headers["x-modelsaar-request-id"])
            assert d["requirements"]["needs_tools"] is True
            prompt = t["messages"][0]["content"]
            assert prompt not in r.text and prompt not in json.dumps(d, ensure_ascii=False)
        assert len(f.requests) == before, "no tool task reached a backend without its tools"
    finally:
        g.gw.stop()
        f.stop()


@pytest.mark.parametrize("kind", ["tool", "code"])
def test_suite2_tool_and_code_tasks_validate_with_the_suite2_schema(kind: str) -> None:
    from test_suite2_schema import validate_files

    assert validate_files({FILE.name: FILE.read_text(encoding="utf-8")}) == []
    subset = TOOL_TASKS if kind == "tool" else CODE
    assert len(subset) == (40 if kind == "tool" else 20)
