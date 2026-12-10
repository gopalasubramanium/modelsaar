"""Suite 2 research tasks (WO 2.6; docs/evaluation-suite2.md).

* The data: 60 questions over short synthetic passages supplied in the request, in six 10-task families (three
  calib, three test). Each family has 8 answerable tasks, where exactly one passage states the answer, and 2
  unanswerable ones, where no passage does and the gold is the abstention pair UNANSWERABLE/NONE.
* Scoring: the existing ``json_schema`` scorer with exact checks on ``answer`` and ``source_id``; the right answer
  from the wrong passage fails, and so does a list of passages, a code fence or an extra key.
* No research-intent phrase: the tasks are routed as questions over supplied text (``rag``).
* ``abstained`` is a boolean computed in memory from the reply; ``research_outcomes`` reports answerable and
  unanswerable tasks with their own denominators.
* No network: all 60 tasks run through a test gateway and the fake backend while every socket connection is
  guarded; only the two loopback ports are contacted, and a reserved external address is refused before any
  traffic.
"""

from __future__ import annotations

import asyncio
import asyncio.proactor_events
import asyncio.selector_events
import collections
import json
import re
import socket
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import build_gateway

from modelsaar.evaluation import harness
from modelsaar.evaluation.harness import EvalRun, abstained, evaluate, load_tasks, research_outcomes
from modelsaar.evaluation.scoring import score
from modelsaar.routing.requirements import research_intent
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

FILE = Path(harness.__file__).parent / "fixtures" / "suite2-research.jsonl"
TASKS = load_tasks(FILE)
ABSTAIN = {"answer": "UNANSWERABLE", "source_id": "NONE"}
FAMILIES = {"rs-permit-office": "calib", "rs-lab-sample": "calib", "rs-ship-berth": "calib",
            "rs-shelf-mark": "test", "rs-sensor-unit": "test", "rs-orchard-plot": "test"}  # fmt: skip
QUESTION_KEY = re.compile(r"(?:office in|laboratory|vessel|of the|sensor unit|orchard plot) (\w+)")


def _content(t: dict[str, Any]) -> str:
    return t["messages"][0]["content"]


def _passages(t: dict[str, Any]) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in re.finditer(r"^\[(S\d+)\] (.*)$", _content(t), re.MULTILINE)}


def _question(t: dict[str, Any]) -> str:
    return _content(t).rsplit("Question: ", 1)[1]


def _reply(content: str) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


# ---------------------------------------------------------------------------------------------- the data


def test_research_has_sixty_tasks_in_six_families_with_eight_answerable_and_two_unanswerable_each() -> None:
    assert len(TASKS) == 60 and len({t["id"] for t in TASKS}) == 60
    assert collections.Counter(t["template_family"] for t in TASKS) == {f: 10 for f in FAMILIES}
    for t in TASKS:
        assert t["split"] == FAMILIES[t["template_family"]] and t["stratum"] == "research" and t["category"] == "rag"
        assert t["budget"] == {"max_output_tokens": 64} and isinstance(t["answerable"], bool)
        assert len(t["messages"]) == 1 and t["messages"][0]["role"] == "user"
        assert "tools" not in t and "response_format" not in t and "follow_up" not in t
        assert not re.search(r"https?:|://|www\.", _content(t)), "no URL in any task"
        exp = t["expected"]
        assert exp["type"] == "json_schema" and set(exp["checks"]) == {"answer", "source_id"}
        assert exp["schema"] == {"type": "object", "properties": {"answer": {"type": "string"}, "source_id": {"type": "string"}},
                                 "required": ["answer", "source_id"], "additionalProperties": False}  # fmt: skip
    marks = collections.Counter((t["template_family"], t["answerable"]) for t in TASKS)
    assert marks == {**{(f, True): 8 for f in FAMILIES}, **{(f, False): 2 for f in FAMILIES}}
    assert collections.Counter((t["split"], t["answerable"]) for t in TASKS) == {("calib", True): 24, ("calib", False): 6, ("test", True): 24, ("test", False): 6}


def test_every_answer_and_source_resolve_from_the_passages_alone() -> None:
    """Answerable: the asked key is in exactly one passage, that passage is the gold source and holds the gold
    answer, which occurs exactly once in the request. Unanswerable: the asked key is in no passage."""
    for t in TASKS:
        passages = _passages(t)
        assert list(passages) == [f"S{i}" for i in range(1, len(passages) + 1)] and 3 <= len(passages) <= 5, t["id"]
        key = QUESTION_KEY.search(_question(t)).group(1)  # type: ignore[union-attr]
        holders = [sid for sid, text in passages.items() if re.search(rf"\b{key}\b", text)]
        checks = t["expected"]["checks"]
        if t["answerable"]:
            assert holders == [checks["source_id"]], t["id"]
            assert checks["answer"] in passages[checks["source_id"]] and _content(t).count(checks["answer"]) == 1, t["id"]
            assert checks != ABSTAIN
        else:
            assert holders == [] and checks == ABSTAIN, t["id"]


def test_no_task_states_a_research_intent() -> None:
    for t in TASKS:
        assert research_intent(_content(t)) == {}, t["id"]


# ---------------------------------------------------------------------------------------------- scoring


def test_the_scorer_needs_both_the_answer_and_the_passage_and_abstention_only_where_nothing_answers() -> None:
    for t in TASKS:
        checks = t["expected"]["checks"]
        assert score(t, _reply(json.dumps(checks)))[0] is True, t["id"]
        wrong = [
            json.dumps({**checks, "note": "x"}),  # an extra key
            f"```json\n{json.dumps(checks)}\n```",  # a code fence
            json.dumps({"answer": checks["answer"], "source_id": [checks["source_id"], "S1"]}),  # a list of passages
        ]
        if t["answerable"]:
            other = next(s for s in _passages(t) if s != checks["source_id"])
            wrong += [
                json.dumps({"answer": checks["answer"], "source_id": other}),  # right answer, wrong passage
                json.dumps({"answer": checks["answer"].lower(), "source_id": checks["source_id"]}),  # not exact
                json.dumps(ABSTAIN),  # abstaining when an answer is there
            ]
        else:
            wrong += [json.dumps({"answer": "ZZ-9999", "source_id": "S1"}), json.dumps({"answer": "UNANSWERABLE", "source_id": "S1"})]
        for w in wrong:
            assert score(t, _reply(w))[0] is False, (t["id"], w)


def test_abstained_is_true_exactly_for_the_abstention_pair() -> None:
    assert abstained(_reply(json.dumps(ABSTAIN))) is True
    assert abstained(_reply('  {"source_id": "NONE", "answer": "UNANSWERABLE"}\n')) is True
    assert abstained({"choices": [{"message": {"content": [{"type": "text", "text": json.dumps(ABSTAIN)}]}}]}) is True
    for content in (f"```json\n{json.dumps(ABSTAIN)}\n```", json.dumps({**ABSTAIN, "note": "x"}), '{"answer": "unanswerable", "source_id": "NONE"}',
                    "UNANSWERABLE", json.dumps([ABSTAIN]), "", None):  # fmt: skip
        assert abstained(_reply(content)) is False, content  # type: ignore[arg-type]
    for response in ({}, {"choices": []}, {"choices": [{}]}, None, "text"):
        assert abstained(response) is False


# ---------------------------------------------------------------------------------------------- no network


class _Guard:
    """Wraps socket.socket.connect / connect_ex and the asyncio event loops' sock_connect: every destination is
    recorded, and a non-loopback one is refused by raising before the real connect runs, so no packet is sent.

    The event-loop wrap matters on Windows, where asyncio's proactor connects through ConnectEx and never calls
    socket.socket.connect. Connections made inside socket.socketpair (Windows builds the pair with a loopback
    connect; asyncio makes one per event loop as its self-pipe) are still checked but recorded apart, as
    ``internal``, because they are not traffic between the client, the gateway and the backend."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.contacted: list[tuple[str, int]] = []
        self.internal: list[tuple[str, int]] = []
        self.refused: list[tuple[str, int]] = []
        self.real_calls = 0
        real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex
        in_pair = threading.local()

        def check(address: Any) -> None:
            host, port = (address[0], address[1]) if isinstance(address, tuple) else (str(address), 0)
            if host not in ("127.0.0.1", "::1", "localhost"):
                self.refused.append((host, port))
                raise ConnectionRefusedError(f"test guard: non-loopback connection to {host}:{port} refused")
            if getattr(in_pair, "on", False):
                self.internal.append((host, port))
            else:
                self.contacted.append((host, port))
                self.real_calls += 1  # connects between client, gateway and backend; socketpair-internal ones apart

        real_socketpair = socket.socketpair

        def socketpair(*a: Any, **k: Any) -> Any:
            in_pair.on = True
            try:
                return real_socketpair(*a, **k)
            finally:
                in_pair.on = False

        monkeypatch.setattr(socket, "socketpair", socketpair)
        for loop_cls in (asyncio.selector_events.BaseSelectorEventLoop, asyncio.proactor_events.BaseProactorEventLoop):
            real_sock_connect = vars(loop_cls)["sock_connect"]

            async def sock_connect(loop: Any, sock: socket.socket, address: Any, _real: Any = real_sock_connect) -> Any:
                check(address)
                return await _real(loop, sock, address)

            monkeypatch.setattr(loop_cls, "sock_connect", sock_connect)

        def connect(sock: socket.socket, address: Any) -> None:
            check(address)
            return real_connect(sock, address)

        def connect_ex(sock: socket.socket, address: Any) -> int:
            check(address)
            return real_connect_ex(sock, address)

        monkeypatch.setattr(socket.socket, "connect", connect)
        monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)


def test_all_sixty_tasks_run_on_loopback_only_with_the_fixture_passages(monkeypatch) -> None:
    guard = _Guard(monkeypatch)
    # Negative control first: a reserved documentation address (TEST-NET-1) is refused before the real connect.
    calls = guard.real_calls
    with pytest.raises(ConnectionRefusedError, match="test guard"):
        socket.create_connection(("192.0.2.1", 80), timeout=1)
    assert guard.refused == [("192.0.2.1", 80)] and guard.real_calls == calls
    # The same through an asyncio event loop (the path the gateway uses; on Windows it never calls socket.connect).
    with pytest.raises(OSError, match="test guard"):
        asyncio.run(asyncio.wait_for(asyncio.open_connection("192.0.2.1", 81), timeout=5))
    assert guard.refused == [("192.0.2.1", 80), ("192.0.2.1", 81)] and guard.real_calls == calls
    f = FakeBackend([FakeModel("reader:8b", ["completion"], 32768, parameter_size="8B", loaded=True, good_at=["rag"])])
    f.start()
    g = build_gateway(f"http://127.0.0.1:{f.port}", deployments=())
    try:
        assert g.gw.cfg.hosted_tools.enabled is False
        run = EvalRun(g.url, g.api_key, g.admin_key, simulated=False)
        run.fingerprints = {d["id"]: d["fingerprint"] for d in run.deployments()}
        before = len(f.requests)
        records = [run.run_one(t, "auto", "auto") for t in TASKS]
        sent = f.requests[before:]
        assert [r["status"] for r in records] == [200] * 60
        assert len(sent) == 60 and all(x["model"] == "reader:8b" and x["roles"] == ["user"] and not x["has_tools"] for x in sent)
        assert all("tools" not in x["fields"] and "response_format" not in x["fields"] for x in sent)
        assert all(isinstance(r["abstained"], bool) for r in records)
        gateway_port, fake_port = int(g.url.rsplit(":", 1)[1].strip("/")), f.port
        ports = {port for _, port in guard.contacted}
        assert ports == {gateway_port, fake_port}, (ports, gateway_port, fake_port, guard.internal)
        assert {host for host, _ in guard.internal} <= {"127.0.0.1", "::1", "localhost"}
        assert {host for host, _ in guard.contacted} <= {"127.0.0.1", "::1", "localhost"}
        assert guard.refused == [("192.0.2.1", 80), ("192.0.2.1", 81)], "nothing but the negative controls left loopback"
        run.c.close()
        run.admin.close()
    finally:
        g.gw.stop()
        f.stop()


# ---------------------------------------------------------------------------------------------- outcomes

DEP = "local/a"


def _scripted(t: dict[str, Any], index: int) -> str:
    """Answerable, by position: gold, abstain, right answer from another passage, gold. Unanswerable: abstain,
    then an invented answer."""
    checks = t["expected"]["checks"]
    if t["answerable"]:
        other = next(s for s in _passages(t) if s != checks["source_id"])
        return [json.dumps(checks), json.dumps(ABSTAIN), json.dumps({**checks, "source_id": other}), json.dumps(checks)][index % 4]
    return json.dumps(ABSTAIN) if index % 2 == 0 else json.dumps({"answer": "ZZ-9999", "source_id": "S1"})


def _positions() -> dict[str, int]:
    pos: dict[str, int] = {}
    for split in ("calib", "test"):
        for answerable in (True, False):
            for i, t in enumerate(x for x in TASKS if x["split"] == split and x["answerable"] is answerable):
                pos[t["id"]] = i
    return pos


def test_research_outcomes_report_each_group_with_its_own_denominators() -> None:
    by_messages = {json.dumps(t["messages"]): t for t in TASKS}
    pos = _positions()
    n = iter(range(10_000))

    def respond(request: httpx.Request) -> httpx.Response:
        t = by_messages[json.dumps(json.loads(request.content)["messages"])]
        body = {"choices": [{"message": {"role": "assistant", "content": _scripted(t, pos[t["id"]])}}]}
        return httpx.Response(200, json=body, headers={"x-modelsaar-deployment": DEP, "x-modelsaar-request-id": f"r{next(n)}"})

    def admin(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/status":
            d = {"id": DEP, "role": "generative", "state": {"healthy": True}, "enabled": True, "locality": "local", "family": "f",
                 "parameter_size": "8B", "quantization": "Q4", "backend_type": "ollama", "context_length": 32768, "fingerprint": "fp",
                 "capabilities": {"vision": {"value": "unsupported"}}, "tags": []}  # fmt: skip
            return httpx.Response(200, json={"deployments": [d], "config_hash": "cfg"})
        return httpx.Response(200, json={"requirements": {"primary_task": "rag"}})

    run = EvalRun("http://127.0.0.1:9", "k", "a", simulated=False)
    run.c = httpx.Client(base_url="http://127.0.0.1:9", transport=httpx.MockTransport(respond))
    run.admin = httpx.Client(base_url="http://127.0.0.1:9", transport=httpx.MockTransport(admin))
    try:
        rep = evaluate(run, TASKS)
    finally:
        run.c.close()
        run.admin.close()
    # Test split: 24 answerable (6 of each scripted reply) and 6 unanswerable (3 abstain, 3 answer).
    want = {
        "answerable": {"tasks": 24, "scored": 24, "skipped": 0, "correct": 12, "accuracy": 0.5, "ci95": [0.314, 0.686],
                       "abstention_records": 24, "abstained": 6, "false_abstention_rate": 0.25},
        "unanswerable": {"tasks": 6, "scored": 6, "skipped": 0, "correct": 3, "accuracy": 0.5, "ci95": [0.188, 0.812],
                         "abstention_records": 6, "abstained": 3, "correct_abstention_rate": 0.5},
    }  # fmt: skip
    outcomes = rep["research_outcomes"]
    assert outcomes["auto (live routing)"] == want and outcomes["fixed-strong (calibrated)"] == want
    oracle = outcomes["oracle (offline upper bound, not available at runtime)"]
    assert oracle["answerable"]["abstention_records"] == 0 and oracle["answerable"]["false_abstention_rate"] is None
    assert rep["results"]["auto (live routing)"]["n_scored"] == 30, "research tasks stay in the overall totals"
    for rec in rep["records"]:
        assert isinstance(rec["abstained"], bool) and rec["detail"] in ("json: correct", "json: a checked field differs")


def test_a_research_record_is_marked_not_abstained_on_422_or_a_transport_failure() -> None:
    t = next(x for x in TASKS if not x["answerable"])
    for transport in (
        httpx.MockTransport(lambda r: httpx.Response(422, json={"error": {"code": "no_eligible_deployment", "message": "none"}})),
        httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("refused"))),
    ):
        run = EvalRun("http://127.0.0.1:9", "k", "a", simulated=False)
        run.c = httpx.Client(base_url="http://127.0.0.1:9", transport=transport)
        try:
            rec = run.run_one(t, "auto", "auto")
        finally:
            run.c.close()
            run.admin.close()
        assert rec["abstained"] is False and rec["ok"] is False


def test_outcomes_ignore_other_strata_and_count_only() -> None:
    other = load_tasks(FILE.parent / "suite2-general_chat.jsonl")[:3]
    recs = {t["id"]: {"ok": True, "abstained": False, "status": 200} for t in other}
    out = research_outcomes(recs, other)
    assert out["answerable"]["tasks"] == out["unanswerable"]["tasks"] == 0 and out["answerable"]["accuracy"] is None

    def leaves(x: Any) -> list[Any]:
        return [y for v in x.values() for y in leaves(v)] if isinstance(x, dict) else [y for v in x for y in leaves(v)] if isinstance(x, list) else [x]

    full = research_outcomes({t["id"]: {"ok": False, "abstained": True} for t in TASKS}, TASKS)
    assert all(v is None or (isinstance(v, (int, float)) and not isinstance(v, bool)) for v in leaves(full))


def _resume_admin(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/admin/status":
        d = {"id": DEP, "role": "generative", "state": {"healthy": True}, "enabled": True, "locality": "local", "family": "f",
             "parameter_size": "8B", "quantization": "Q4", "backend_type": "ollama", "context_length": 32768, "fingerprint": "fp",
             "capabilities": {"vision": {"value": "unsupported"}}, "tags": []}  # fmt: skip
        return httpx.Response(200, json={"deployments": [d], "config_hash": "cfg"})
    return httpx.Response(200, json={"requirements": {"primary_task": "rag"}})


def _resume_run(checkpoint: Path, chat: httpx.MockTransport, resume: bool) -> dict[str, Any]:
    run = EvalRun("http://127.0.0.1:9", "k", "a", simulated=False, checkpoint=checkpoint, resume=resume)
    run.c = httpx.Client(base_url="http://127.0.0.1:9", transport=chat)
    run.admin = httpx.Client(base_url="http://127.0.0.1:9", transport=httpx.MockTransport(_resume_admin))
    try:
        return evaluate(run, TASKS)
    finally:
        run.c.close()
        run.admin.close()


@pytest.mark.parametrize("old_value", ["missing", "UNANSWERABLE", None, 1])
def test_a_resumed_research_record_without_a_boolean_abstained_gets_false_in_memory_only(tmp_path, old_value) -> None:
    """A checkpoint written before WO 2.6 has no ``abstained``; a corrupt one may hold a non-boolean. The earlier
    reply cannot be recovered, so the resumed record is marked not abstained in memory, no request is sent, the
    checkpoint file is not rewritten, and ``research_outcomes`` counts every record."""
    pos = _positions()
    by_messages = {json.dumps(t["messages"]): t for t in TASKS}
    n = iter(range(10_000))

    def respond(request: httpx.Request) -> httpx.Response:
        t = by_messages[json.dumps(json.loads(request.content)["messages"])]
        body = {"choices": [{"message": {"role": "assistant", "content": _scripted(t, pos[t["id"]])}}]}
        return httpx.Response(200, json=body, headers={"x-modelsaar-deployment": DEP, "x-modelsaar-request-id": f"r{next(n)}"})

    checkpoint = tmp_path / "research.jsonl"
    first = _resume_run(checkpoint, httpx.MockTransport(respond), resume=False)
    assert any(r["abstained"] for r in first["records"]), "the first run did record abstentions"
    lines = [json.loads(x) for x in checkpoint.read_text(encoding="utf-8").splitlines()]
    for line in lines:  # as an older (or corrupt) checkpoint would hold them
        if old_value == "missing":
            line.pop("abstained")
        else:
            line["abstained"] = old_value
    checkpoint.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    before = checkpoint.read_bytes()
    sent: list[httpx.Request] = []
    rep = _resume_run(checkpoint, httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(500)), resume=True)
    assert sent == [], "every record was reused; nothing reached the gateway"
    assert rep["resumed_records"] == len(rep["records"]) == len(first["records"])
    assert all(r.get("resumed") is True and r["abstained"] is False for r in rep["records"])
    assert checkpoint.read_bytes() == before, "the checkpoint file is not rewritten"
    assert "UNANSWERABLE" not in json.dumps(rep["records"])
    for name in ("auto (live routing)", "fixed-strong (calibrated)"):
        for group, total in (("answerable", 24), ("unanswerable", 6)):
            got = rep["research_outcomes"][name][group]
            assert got["tasks"] == got["abstention_records"] == total and got["abstained"] == 0, (name, group, got)
    assert rep["research_outcomes"]["auto (live routing)"]["answerable"]["false_abstention_rate"] == 0.0
    assert rep["research_outcomes"]["auto (live routing)"]["unanswerable"]["correct_abstention_rate"] == 0.0
    # scores are reused unchanged: only the flag was defaulted
    assert [r["ok"] for r in rep["records"]] == [r["ok"] for r in first["records"]]
