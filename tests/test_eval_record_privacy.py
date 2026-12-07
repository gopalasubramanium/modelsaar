"""Evaluator records keep value-free outcome details only (WO 2.5a; invariant 1).

``score()`` returns details that quote expected values, the answer's number, JSON field values, captured program
output, stderr and runner errors; a backend's relayed error text can quote the request. These tests run the real
evaluator (``evaluate``: calibration sweep, test sweep, auto, summaries, oracle) over the legacy ``tasks.jsonl``
and tasks from every suite 2 stratum, with replies that carry unique sentinel words, and check that none of that
reaches a record, the checkpoint file, the report, ``skip_reasons``, the rendered report or stderr. They also show
that only the detail changed: ``ok`` and every summary number are identical to a run that keeps raw details.

Research tasks (WO 2.6) add exactly two things: a boolean ``abstained`` on each research record and the aggregate
``research_outcomes`` (counts, denominators, rates and intervals). Neither carries a passage, question, expected
answer, source id or reply text.

The gateway is replaced by ``httpx.MockTransport`` on both harness clients and the sandbox by a stub, so nothing
listens, connects or runs model code.
"""

from __future__ import annotations

import itertools
import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from modelsaar.evaluation import harness, sandbox
from modelsaar.evaluation.harness import EvalRun, evaluate, load_tasks, render_report, task_identity
from modelsaar.evaluation.scoring import SCORER_VERSION

FIXTURES = Path(harness.__file__).parent / "fixtures"
SUITE2 = ("general_chat", "strict_json", "coding_with_tools", "vision", "long_context", "research")
DEP = "local/a"
# Sentinel words: letters only, so the number scorer never reads them and no id or latency can contain them.
WRONG, RIGHT, NEAR, UPSTREAM, OUTPUT, STDERR, RUNNER = (
    "QUOKKAWRONGTEXT", "QUOKKARIGHTTEXT", "QUOKKANEARTEXT", "QUOKKAUPSTREAMTEXT",
    "QUOKKAPROGRAMOUTPUT", "QUOKKASTDERRTEXT", "QUOKKARUNNERERROR",
)  # fmt: skip
SENTINELS = (WRONG, RIGHT, NEAR, UPSTREAM, OUTPUT, STDERR, RUNNER)
VALUE_FREE = re.compile(
    r"answer: (correct|incorrect)|nonempty|empty|malformed response"
    r"|json: (correct|not JSON|schema mismatch|a checked field differs)"
    r"|tool call [\w.-]+: [a-z' ]+"
    r"|\[stub\] (passed|failed: (exit code -?\d+|no result record|output differs|runner reported a failure)(; (no result record|output differs))*)"
    r"|skipped: no isolation backend \(test\)"
    r"|HTTP \d{3}: upstream_[a-z_]+: upstream message withheld"
    r"|turn 1: tool call [\w.-]+: [a-z' ]+(; turn 2: (final answer: (correct|incorrect)|HTTP \d{3}: upstream_[a-z_]+: upstream message withheld))?"
)


def _tasks() -> list[dict[str, Any]]:
    """All 47 legacy tasks, plus per suite 2 stratum and scorer (and follow-up kind, and research answerability)
    two calib and two test tasks, so every scorer, both turn kinds and both research groups run in each sweep."""
    picked = list(load_tasks())
    for stratum in SUITE2:
        rows = load_tasks(FIXTURES / f"suite2-{stratum}.jsonl")
        groups: dict[tuple[str, bool, str, Any], list[dict[str, Any]]] = {}
        for t in rows:
            groups.setdefault((t["expected"]["type"], "follow_up" in t, t["split"], t.get("answerable")), []).append(t)
        for group in groups.values():
            picked += group[:2]
    return picked


TASKS = _tasks()
BY_MESSAGES = {json.dumps(t["messages"], sort_keys=True): t for t in TASKS}


def _task_of(body: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """The task a request belongs to, and whether it is turn 2 of a two-turn task."""
    msgs = body["messages"]
    for n in range(len(msgs), 0, -1):
        t = BY_MESSAGES.get(json.dumps(msgs[:n], sort_keys=True))
        if t is not None:
            return t, n < len(msgs)
    raise AssertionError("request for an unknown task")


def _gold_text(exp: dict[str, Any], extra: str) -> str:
    kind = exp["type"]
    if kind == "contains":
        return f"{exp['value']} {extra}"
    if kind == "contains_any":
        return f"{extra} {exp['value'][0]}"
    if kind == "number":
        return f"{extra} {exp['value']}"
    return extra  # nonempty


def _json_reply(exp: dict[str, Any], broken: bool) -> str:
    props = exp["schema"].get("properties", {})
    defaults = {"string": RIGHT, "integer": 1, "number": 1.5, "boolean": True, "array": [], "object": {}}
    obj = {k: exp.get("checks", {}).get(k, defaults.get(v.get("type"), RIGHT)) for k, v in props.items()}
    if broken:  # one checked field replaced by a sentinel: "field k=<sentinel> != <expected>"
        key = next(k for k, v in exp.get("checks", {}).items() if isinstance(v, str))
        obj[key] = NEAR
    return json.dumps(obj)


def _tool_reply(task: dict[str, Any], valid: bool) -> dict[str, Any]:
    exp = task["expected"]
    fn = next(t["function"] for t in task["tools"] if t["function"]["name"] == exp["name"])
    required = fn.get("parameters", {}).get("required", [])
    contains = exp.get("args_contains") or {}
    args = {k: (f"{contains.get(k, '')} {RIGHT}" if valid else WRONG) for k in required}
    return {"tool_calls": [{"id": "call_quokka_1", "type": "function", "function": {"name": exp["name"], "arguments": json.dumps(args)}}]}


def _reply(task: dict[str, Any], turn2: bool, mode: str) -> httpx.Response:
    headers = {"x-modelsaar-deployment": DEP, "x-modelsaar-request-id": f"req-{next(COUNTER)}"}
    if mode == "upstream":
        text = str(task["messages"][-1].get("content"))[:60]
        err = {"error": {"code": "upstream_error", "message": f"backend refused: {text} {UPSTREAM}"}}
        return httpx.Response(502, json=err, headers=headers)
    exp = task["follow_up"]["expected"] if turn2 else task["expected"]
    msg: dict[str, Any] = {"role": "assistant", "content": None}
    kind = exp["type"]
    if kind == "tool_call":
        # A two-turn task's first turn is always valid so that turn 2 runs; its final turn carries the mode.
        msg.update(_tool_reply(task, valid=mode == "right" or ("follow_up" in task and mode == "wrong")))
    elif kind == "json_schema":
        msg["content"] = _json_reply(exp, broken=True) if mode == "near" else _json_reply(exp, False) if mode == "right" else f"{WRONG} not json"
    elif kind == "code_exec":
        msg["content"] = f"```python\nprint('{RIGHT if mode == 'right' else WRONG}')\n```"
    elif mode == "right":
        msg["content"] = _gold_text(exp, RIGHT)
    else:
        msg["content"] = f"{WRONG if mode == 'wrong' else NEAR} 98765"
    return httpx.Response(200, json={"choices": [{"message": msg}]}, headers=headers)


COUNTER = itertools.count(1)


def _admin(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/admin/status":
        dep = {"id": DEP, "role": "generative", "state": {"healthy": True}, "enabled": True, "locality": "local", "family": "f",
               "parameter_size": "1B", "quantization": "Q4", "backend_type": "ollama", "context_length": 131072, "fingerprint": "fp-a",
               "capabilities": {"vision": {"value": "supported"}}, "tags": []}  # fmt: skip
        return httpx.Response(200, json={"deployments": [dep], "config_hash": "cfg"})
    if request.url.path.startswith("/admin/decisions/"):
        return httpx.Response(200, json={"requirements": {"primary_task": "conversation"}, "evidence": "prior"})
    return httpx.Response(200, json={})


def _stub_sandbox(monkeypatch, mode: str, available: bool = True) -> None:
    monkeypatch.setattr(sandbox, "available", lambda: ("stub", "test stub") if available else (None, "no isolation backend (test)"))

    def run(code: str, harness_code: str, timeout_s: float = 10.0) -> tuple[str, str, int, str]:
        return (OUTPUT, f"Traceback {STDERR}", 0 if mode == "right" else 1, "stub")

    def parse(stdout: str, nonce: str) -> dict[str, Any] | None:
        if mode == "near":
            return None  # "no result record from the runner"
        want = PARSE_WANT.get("stdout", "")
        if mode == "right":
            return {"model_ran": True, "harness_completed": True, "harness_stdout": want}
        return {"model_ran": False, "harness_completed": False, "error": f"harness raised NameError: {RUNNER}", "harness_stdout": OUTPUT}

    monkeypatch.setattr(sandbox, "run", run)
    monkeypatch.setattr(sandbox, "parse_result", parse)


PARSE_WANT: dict[str, str] = {}


def _evaluate(tmp_path: Path, mode: str, monkeypatch, raw: bool = False) -> tuple[dict[str, Any], str]:
    def respond(request: httpx.Request) -> httpx.Response:
        task, turn2 = _task_of(json.loads(request.content))
        if task["expected"]["type"] == "code_exec":
            PARSE_WANT["stdout"] = str(task["expected"]["stdout"])
        return _reply(task, turn2, mode)

    if raw:  # the comparison run: what the harness would have stored before WO 2.5a
        monkeypatch.setattr(harness, "_record_detail", lambda t, ok, d: d)
    checkpoint = tmp_path / f"{mode}-{raw}.jsonl"
    run = EvalRun("http://127.0.0.1:9", "test-key", "test-admin", simulated=False, checkpoint=checkpoint)
    run.c = httpx.Client(base_url="http://127.0.0.1:9", transport=httpx.MockTransport(respond))
    run.admin = httpx.Client(base_url="http://127.0.0.1:9", transport=httpx.MockTransport(_admin))
    try:
        rep = evaluate(run, TASKS)
    finally:
        run.c.close()
        run.admin.close()
    return rep, checkpoint.read_text(encoding="utf-8")


def _forbidden(mode: str) -> list[str]:
    """Sentinels, prompt openings, follow-up tool results and expected text values."""
    out = list(SENTINELS)
    for t in TASKS:
        first = t["messages"][-1].get("content")
        if isinstance(first, str) and len(first) >= 30:
            out.append(first[:30])
        if "follow_up" in t:
            out.append(t["follow_up"]["tool_result"][:30])
        for value in [t["expected"].get("value")] + list(t["expected"].get("value") or [] if t["expected"]["type"] == "contains_any" else []):
            if isinstance(value, str) and len(value) >= 6:
                out.append(value)
        if t["expected"]["type"] == "code_exec":
            out.append(str(t["expected"]["stdout"]).strip()[:30])
        if t.get("stratum") == "research":  # every passage line, the question and a gold answer
            content = t["messages"][0]["content"]
            out += re.findall(r"^\[S\d+\] (.{30})", content, re.MULTILINE) + [content.rsplit("Question: ", 1)[1][:30]]
            if t["answerable"]:
                out.append(t["expected"]["checks"]["answer"])
    return [x for x in out if x.strip()]


RESEARCH_GROUP_KEYS = {"tasks", "scored", "skipped", "correct", "accuracy", "ci95", "abstention_records", "abstained"}


def _assert_research_adds_only_flags_and_counts(rep: dict[str, Any], checkpoint: str, mode: str) -> None:
    research = {t["id"]: t for t in TASKS if t.get("stratum") == "research"}
    assert {t["answerable"] for t in research.values()} == {True, False}
    records = rep["records"]
    other_keys = set().union(*(set(r) for r in records if r["task"] not in research))
    assert "abstained" not in other_keys, "only research records carry abstained"
    for rec in records:
        if rec["task"] in research:
            assert set(rec) - other_keys == {"abstained"} and isinstance(rec["abstained"], bool), rec
            want = mode == "right" and not research[rec["task"]]["answerable"]
            assert rec["abstained"] is want, (mode, rec["task"])
    lines = [json.loads(x) for x in checkpoint.splitlines() if x.strip()]
    assert all(isinstance(x["abstained"], bool) for x in lines if x["task"] in research)
    assert all("abstained" not in x for x in lines if x["task"] not in research)
    outcomes = rep["research_outcomes"]
    assert set(outcomes) == set(rep["results"])
    for groups in outcomes.values():
        assert set(groups) == {"answerable", "unanswerable"}
        assert set(groups["answerable"]) == RESEARCH_GROUP_KEYS | {"false_abstention_rate"}
        assert set(groups["unanswerable"]) == RESEARCH_GROUP_KEYS | {"correct_abstention_rate"}
        for group in groups.values():
            for k, v in group.items():
                if k == "ci95":
                    assert v is None or (isinstance(v, list) and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v)), (k, v)
                else:
                    assert v is None or (isinstance(v, (int, float)) and not isinstance(v, bool)), (k, v)
    assert outcomes["auto (live routing)"]["answerable"]["tasks"] == sum(1 for t in research.values() if t["split"] == "test" and t["answerable"])


@pytest.mark.parametrize("mode", ["right", "wrong", "near", "upstream"])
def test_no_task_or_answer_text_reaches_records_checkpoints_reports_or_logs(tmp_path, monkeypatch, capsys, mode) -> None:
    _stub_sandbox(monkeypatch, mode)
    rep, checkpoint = _evaluate(tmp_path, mode, monkeypatch)
    logged = capsys.readouterr()
    records = rep["records"]
    test_split = [t for t in TASKS if t["split"] == "test"]
    assert len(records) == len(TASKS) + len(test_split), "calib sweep, plus the test sweep and auto over the test split"
    for rec in records:
        assert VALUE_FREE.fullmatch(rec["detail"]), (mode, rec["task"], rec["detail"])
    blobs = {"checkpoint": checkpoint, "report": json.dumps(rep, ensure_ascii=False), "rendered": render_report(rep), "stderr": logged.err, "stdout": logged.out}
    for where, blob in blobs.items():
        for text in _forbidden(mode):
            assert text not in blob, (mode, where, text)
    _assert_research_adds_only_flags_and_counts(rep, checkpoint, mode)
    kinds = {(t["expected"]["type"], "follow_up" in t) for t in TASKS}
    assert {("contains", False), ("contains_any", False), ("number", False), ("nonempty", False), ("json_schema", False),
            ("tool_call", False), ("tool_call", True), ("code_exec", False)} <= kinds  # fmt: skip
    if mode == "upstream":
        assert {r["detail"] for r in records} == {"HTTP 502: upstream_error: upstream message withheld"}
    if mode == "near":
        assert any(r["detail"] == "json: a checked field differs" for r in records)
        assert any(r["detail"] == "[stub] failed: exit code 1; no result record" for r in records)
    if mode == "wrong":
        assert any(r["detail"].endswith("; turn 2: final answer: incorrect") for r in records)
        assert any(r["detail"] == "json: not JSON" for r in records)
        assert any(r["detail"] == "[stub] failed: exit code 1; output differs" for r in records)
    if mode == "right":
        assert any(r["detail"] == "[stub] passed" for r in records) and any(r["detail"] == "json: correct" for r in records)
        assert any(r["detail"] == "tool call bash: valid" for r in records)


@pytest.mark.parametrize("mode", ["right", "wrong", "near"])
def test_only_the_detail_changes_scores_and_denominators_are_identical(tmp_path, monkeypatch, capsys, mode) -> None:
    _stub_sandbox(monkeypatch, mode)
    clean, _ = _evaluate(tmp_path, mode, monkeypatch)
    raw, raw_checkpoint = _evaluate(tmp_path, mode, monkeypatch, raw=True)
    capsys.readouterr()
    assert any(s in raw_checkpoint for s in SENTINELS) or mode == "right", "the comparison run does keep raw details"
    volatile = ("detail", "latency_ms", "request_id")

    def strip(recs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for r in recs:
            r = {k: v for k, v in r.items() if k not in volatile}
            if isinstance(r.get("turn2"), dict):
                r["turn2"] = {k: v for k, v in r["turn2"].items() if k not in volatile}
            out.append(r)
        return out

    assert strip(clean["records"]) == strip(raw["records"])
    for name in clean["results"]:
        a, b = dict(clean["results"][name]), dict(raw["results"][name])
        for s in (a, b):
            for k in ("p50_ms", "p95_ms", "mean_ms", "skip_reasons"):
                s.pop(k, None)
        assert a == b, name
    assert clean["conditions"]["scorer_version"] == SCORER_VERSION


def test_skipped_code_tasks_keep_the_sandbox_reason_and_nothing_else(tmp_path, monkeypatch, capsys) -> None:
    _stub_sandbox(monkeypatch, "wrong", available=False)
    rep, checkpoint = _evaluate(tmp_path, "wrong", monkeypatch)
    capsys.readouterr()
    skipped = [r for r in rep["records"] if r.get("skipped")]
    assert skipped and {r["detail"] for r in skipped} == {"skipped: no isolation backend (test)"}
    for s in rep["results"].values():
        assert set(s["skip_reasons"]) <= {"skipped: no isolation backend (test)"}
    for text in _forbidden("wrong"):
        assert text not in checkpoint and text not in render_report(rep), text


def test_a_resumed_raw_record_is_reported_value_free(tmp_path, monkeypatch, capsys) -> None:
    """A checkpoint written before WO 2.5a holds raw details. Its records are reused as before (no new request),
    with the same mapping applied before they enter the run's records; the file on disk is not rewritten."""
    legacy = load_tasks()
    number = next(t for t in legacy if t["expected"]["type"] == "number")
    contains = next(t for t in legacy if t["expected"]["type"] == "contains")
    upstream = next(t for t in legacy if t["expected"]["type"] == "contains_any")
    checkpoint = tmp_path / "old.jsonl"
    probe = EvalRun("http://127.0.0.1:9", "k", "a", simulated=False)
    probe.fingerprints, probe.routing_config_hash = {DEP: "fp-a"}, "cfg"
    raw = {
        number["id"]: (False, f"last number 98765 != {number['expected']['value']} (tol 1e-06, 1 numeric token(s))"),
        contains["id"]: (True, f"contains {contains['expected']['value']!r}"),
        upstream["id"]: (False, f"HTTP 502: upstream_error: backend refused: {UPSTREAM}"),
    }
    lines = []
    for t in (number, contains, upstream):
        ok, detail = raw[t["id"]]
        lines.append(json.dumps({"task": t["id"], "category": t["category"], "split": t["split"], "policy": "auto", "model": "auto", "status": 200,
                                 "deployment": DEP, "fingerprint": "fp-a", "ok": ok, "detail": detail, "latency_ms": 1.0,
                                 "checkpoint_format": 2, "task_sha256": task_identity(t), "conditions_key": probe._conditions_key("auto"),
                                 "scorer_version": SCORER_VERSION}))  # fmt: skip
    probe.c.close()
    probe.admin.close()
    checkpoint.write_text("\n".join(lines) + "\n", encoding="utf-8")
    run = EvalRun("http://127.0.0.1:9", "k", "a", simulated=False, checkpoint=checkpoint, resume=True)
    run.fingerprints, run.routing_config_hash = {DEP: "fp-a"}, "cfg"
    sent: list[Any] = []
    run.c = httpx.Client(base_url="http://127.0.0.1:9", transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(500)))
    try:
        got = {t["id"]: run.run_one(t, "auto", "auto") for t in (number, contains, upstream)}
    finally:
        run.c.close()
        run.admin.close()
    assert sent == [] and all(r.get("resumed") for r in got.values())
    assert got[number["id"]]["detail"] == "answer: incorrect" and got[number["id"]]["ok"] is False
    assert got[contains["id"]]["detail"] == "answer: correct" and got[contains["id"]]["ok"] is True
    assert got[upstream["id"]]["detail"] == "HTTP 502: upstream_error: upstream message withheld"
    blob = json.dumps(run.records)
    for text in (UPSTREAM, "98765", repr(contains["expected"]["value"])):
        assert text not in blob, text
    assert checkpoint.read_text(encoding="utf-8").count(UPSTREAM) == 1, "the old checkpoint file is not rewritten"
    capsys.readouterr()


def test_the_mapping_is_idempotent_and_keeps_existing_value_free_strings() -> None:
    legacy = load_tasks()
    for t in legacy:
        for ok in (True, False):
            for d in ("nonempty", "content is not JSON", "JSON does not conform to schema", "field x='Q' != 'R'",
                      "[stub] exit code 2; harness output 'Q' != expected 'R' err='S'", "[stub] harness completed with expected output, exit 0",
                      "tool call bash rejected: argument(s) ['command'] do not contain expected substring(s) ['ls']", "missing 'Q'"):  # fmt: skip
                once = harness.value_free_detail(t, ok, d)
                assert harness.value_free_detail(t, ok, once) == once, (t["id"], d, once)
    assert harness._http_detail(422, {"code": "no_eligible_deployment", "message": "no deployment satisfies all hard requirements"}) == (
        "HTTP 422: no_eligible_deployment: no deployment satisfies all hard requirements"
    )
    assert harness._http_detail(504, {"code": "upstream_timeout", "message": UPSTREAM}) == "HTTP 504: upstream_timeout: upstream message withheld"
