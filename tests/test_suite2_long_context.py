"""Suite 2 long_context tasks (WO 2.5; docs/evaluation-suite2.md).

* The data: 60 retrieval tasks in six 10-task families, 18/18/12/12 across the 8k, 16k, 32k and 64k input-size
  classes; each declares ``budget.max_tokens`` (its output allowance) and ``max_input_tokens`` (its class ceiling).
* Classes are proven with the gateway's own estimator (``estimate_chat_tokens``, default config) on the exact
  body the harness sends, which still carries ``max_tokens`` 400: budgets are declared, not applied.
* The class is an input-estimate bucket, not a fit guarantee. Fitting and exclusion are proven through unchanged
  eligibility: a deployment fits exactly when its context reaches input + output (+ the 2048 reasoning allowance
  on a thinking deployment), shown with contexts one token below and exactly at each boundary; every task fits a
  large context; every 64k task gets HTTP 422 for context alone on a controlled all-local inventory whose
  contexts are all below its required total, and reaches no backend; and against the default fake inventory it
  gets 422 with context blockers on the local deployments and the locality blocker on the remote 128000 one.
* The report's conditions carry a per-class budget table when long_context tasks run, merged with the caller's
  conditions.
* No prompt, document text or answer value reaches decision, checkpoint or log records.

Fake backends on loopback only; no model is called and nothing is fetched.
"""

from __future__ import annotations

import collections
import json
import re
from pathlib import Path
from typing import Any

from conftest import build_gateway, chat, make_models

from modelsaar.config import TokenEstimateConfig
from modelsaar.evaluation import harness
from modelsaar.evaluation.harness import (
    EvalRun,
    _request_body,
    load_tasks,
    long_context_conditions,
    run_simulated,
)
from modelsaar.evaluation.scoring import score
from modelsaar.routing.tokens import estimate_chat_tokens
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "src" / "modelsaar" / "evaluation" / "fixtures"
FILE = FIXTURES / "suite2-long_context.jsonl"
TASKS = load_tasks(FILE)
CLASSES = {"8k": (4096, 8192), "16k": (8192, 16384), "32k": (16384, 32768), "64k": (32768, 65536)}
SIZE_CAP = 8 * 1024 * 1024  # far below the WO's 20 MiB load-time-generation threshold
METHOD = "estimate:chars/3+overheads"
CONTEXT_REMEDY = "shorten the conversation, lower max_tokens, or serve the model with a larger context"
LOCALITY_REMEDY = "set security.locality_mode: allow_remote only if remote inference is acceptable"
CFG = TokenEstimateConfig()


def _content(t: dict[str, Any]) -> str:
    return t["messages"][0]["content"]


def _question(t: dict[str, Any]) -> str:
    return _content(t).rsplit("Question: ", 1)[1]


def _input_estimate(t: dict[str, Any], simulated: bool = True) -> int:
    """The gateway's input estimate for the body the harness sends (simulated mode adds its eval marker)."""
    return estimate_chat_tokens(_request_body(t, "auto", simulated), CFG, False).input_estimate


def _reply(content: str) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


# ---------------------------------------------------------------------------------------------- the data


def test_long_context_has_sixty_tasks_in_six_families_and_the_approved_class_mix() -> None:
    assert len(TASKS) == 60 and len({t["id"] for t in TASKS}) == 60
    assert collections.Counter((t["template_family"], t["split"]) for t in TASKS) == {
        ("lc-code-lookup", "calib"): 10, ("lc-number-lookup", "calib"): 10, ("lc-two-hop", "calib"): 10,
        ("lc-serial-lookup", "test"): 10, ("lc-reading-lookup", "test"): 10, ("lc-chain-lookup", "test"): 10,
    }  # fmt: skip
    assert collections.Counter(t["input_size_class"] for t in TASKS) == {"8k": 18, "16k": 18, "32k": 12, "64k": 12}
    per_split = collections.Counter((t["split"], t["input_size_class"]) for t in TASKS)
    assert per_split == {(s, c): n for s in ("calib", "test") for c, n in (("8k", 9), ("16k", 9), ("32k", 6), ("64k", 6))}
    for family in {t["template_family"] for t in TASKS}:
        classes = [t["input_size_class"] for t in TASKS if t["template_family"] == family]
        assert collections.Counter(classes) == {"8k": 3, "16k": 3, "32k": 2, "64k": 2}, family
    assert {t["stratum"] for t in TASKS} == {"long_context"} and {t["category"] for t in TASKS} == {"rag"}
    for t in TASKS:
        assert t["budget"] == {"max_tokens": 64, "max_input_tokens": CLASSES[t["input_size_class"]][1]}, t["id"]
        assert len(t["messages"]) == 1 and t["messages"][0]["role"] == "user" and isinstance(_content(t), str)
        if t["template_family"] in ("lc-number-lookup", "lc-reading-lookup"):
            assert t["expected"]["type"] == "number" and t["expected"]["tol"] == 0
        else:
            assert set(t["expected"]) == {"type", "value"} and t["expected"]["type"] == "contains"


def test_the_stored_file_is_far_below_the_load_time_generation_threshold() -> None:
    assert FILE.stat().st_size <= SIZE_CAP < 20 * 1024 * 1024


def test_every_task_estimate_lies_in_its_class_at_85_to_95_percent_of_the_ceiling() -> None:
    for t in TASKS:
        floor, ceiling = CLASSES[t["input_size_class"]]
        for simulated in (False, True):
            estimate = _input_estimate(t, simulated)
            assert floor < estimate <= ceiling, (t["id"], estimate)
            assert 0.85 * ceiling <= estimate <= 0.95 * ceiling, (t["id"], estimate)


def test_the_harness_request_still_carries_max_tokens_400_not_the_declared_budget() -> None:
    assert harness.MAX_TOKENS == 400
    for t in TASKS:
        body = _request_body(t, "auto", False)
        assert body["max_tokens"] == 400 != t["budget"]["max_tokens"]
        assert "budget" not in body and "input_size_class" not in body
        assert estimate_chat_tokens(body, CFG, False).output_allowance == 400


# ---------------------------------------------------------------------------------------------- answers

LOOKUP = {
    "lc-code-lookup": (r"depot (\w+) log\?", "Depot {key} logs courier code (\\S+)\\."),
    "lc-number-lookup": (r"station (\w+) record\?", "Station {key} recorded (\\d+) millimetres of rain\\."),
    "lc-serial-lookup": (r"archive shelf (\w+)\?", "Archive shelf {key} holds the ledger with serial (\\S+)\\."),
    "lc-reading-lookup": (r"meter (\w+) show\?", "Meter {key} showed a closing reading of (\\d+) units\\."),
}
CHAIN = {
    "lc-two-hop": (r"parcel (\w+) carry\?", "Parcel {key} was handed to courier (\\w+)\\.", "Courier {mid} carries badge (\\S+)\\."),
    "lc-chain-lookup": (r"ticket (\w+) answer with\?", "Ticket {key} was assigned to desk (\\w+)\\.", "Desk {mid} answers with passphrase (\\S+)\\."),
}


def _resolve(t: dict[str, Any]) -> str:
    """Answer the question from the document text alone, requiring each step to match exactly once."""
    family, text = t["template_family"], _content(t)

    def only(pattern: str) -> str:
        found = re.findall(pattern, text)
        assert len(found) == 1, (t["id"], pattern, len(found))
        return found[0]

    if family in LOOKUP:
        ask, line = LOOKUP[family]
        key = re.search(ask, _question(t)).group(1)  # type: ignore[union-attr]
        return only(line.format(key=re.escape(key)))
    ask, first, second = CHAIN[family]
    key = re.search(ask, _question(t)).group(1)  # type: ignore[union-attr]
    mid = only(first.format(key=re.escape(key)))
    return only(second.format(mid=re.escape(mid)))


def test_every_document_answers_its_question_exactly_once() -> None:
    for t in TASKS:
        answer = str(t["expected"]["value"])
        assert _resolve(t) == answer, t["id"]
        assert _content(t).count(answer) == 1, t["id"]


def test_every_gold_answer_passes_and_wrong_answers_fail_the_real_scorer() -> None:
    for t in TASKS:
        value = t["expected"]["value"]
        assert score(t, _reply(str(value)))[0] is True, t["id"]
        if t["expected"]["type"] == "number":
            wrong = [str(value + 1), str(value - 1)]
        else:
            wrong = [("B" if value[0] != "B" else "C") + value[1:], value[:-1] + ("0" if value[-1] != "0" else "1")]
        for w in wrong:
            assert score(t, _reply(w))[0] is False, (t["id"], w)


# ---------------------------------------------------------------------------------------------- routing: fit, exclusion, 422


def _start(models: list[FakeModel]):
    f = FakeBackend(models)
    f.start()
    g = build_gateway(f"http://127.0.0.1:{f.port}", deployments=())
    run = EvalRun(g.url, g.api_key, g.admin_key, simulated=True)
    run.fingerprints = {d["id"]: d["fingerprint"] for d in run.deployments()}
    return f, g, run


CONTEXTS = (8192, 16384, 32768, 65536)


def test_each_deployment_is_excluded_exactly_when_input_output_and_reasoning_exceed_its_context() -> None:
    """Plain and thinking deployments at each class ceiling plus a 131072 one: every task is served (HTTP 200
    with max_tokens 400 on the wire), and the decision excludes a deployment for context exactly when the
    estimate + 400 output (+ the 2048 reasoning allowance on a thinking deployment) exceeds its context, with
    the exact blocker text. The estimate in the decision is the test's own estimate of the sent body."""
    models = [FakeModel(f"plain{c // 1024}k:1b", ["completion"], c, parameter_size="1B") for c in CONTEXTS]
    models += [FakeModel(f"think{c // 1024}k:1b", ["completion", "thinking"], c, parameter_size="1B") for c in CONTEXTS]
    models.append(FakeModel("long:8b", ["completion"], 131072, parameter_size="8B", loaded=True))
    f, g, run = _start(models)
    try:
        seen_reasoning_split = False
        for t in TASKS:
            before = len(f.requests)
            rec = run.run_one(t, "auto", "auto")
            assert rec["status"] == 200, (t["id"], rec["detail"])
            assert [r["max_tokens"] for r in f.requests[before:]] == [400]
            decision = g.decision(rec["request_id"])
            tokens = decision["requirements"]["tokens"]
            estimate = _input_estimate(t)
            assert (tokens["input_estimate"], tokens["output_allowance"], tokens["reasoning_allowance"]) == (estimate, 400, 2048)
            for c in CONTEXTS:
                for kind, reasoning in (("plain", 0), ("think", 2048)):
                    dep = f"ollama/{kind}{c // 1024}k:1b"
                    required = estimate + 400 + reasoning
                    reasons = [r for r in decision["exclusions"].get(dep, []) if r.startswith("effective context")]
                    if required > c:
                        extra = " + reasoning 2048" if reasoning else ""
                        assert reasons == [f"effective context {c} < required {required} (input~{estimate} + output 400{extra}; {METHOD})"], (t["id"], dep)
                    else:
                        assert reasons == [], (t["id"], dep)
                seen_reasoning_split |= estimate + 400 <= c < estimate + 2448
            assert not [r for r in decision["exclusions"].get("ollama/long:8b", []) if r.startswith("effective context")]
        assert seen_reasoning_split, "some task fits a plain deployment but not a thinking one of the same context"
    finally:
        g.gw.stop()
        f.stop()


def _boundary_tasks() -> list[dict[str, Any]]:
    """Per class, the tasks with the smallest and the largest estimate of the request body ``chat`` sends."""
    picked = []
    for cls in CLASSES:
        members = sorted((t for t in TASKS if t["input_size_class"] == cls), key=lambda t: (_input_estimate(t, simulated=False), t["id"]))
        picked += [members[0], members[-1]]
    return picked


def test_a_deployment_fits_exactly_when_its_context_reaches_the_required_total_with_and_without_reasoning() -> None:
    """The class is an input-estimate bucket, not a fit guarantee. For the smallest- and largest-estimate task of
    each class, four deployments sit on that task's own required total: a plain one at exactly input + 400 and
    one token below it, and a thinking one at exactly input + 400 + 2048 and one token below that. Pinned to each:
    the exact-fit deployments serve it (HTTP 200, max_tokens 400 on the wire) and the one-below deployments give
    HTTP 422 with the exact context blocker and remedy, reaching no backend. An auto request's decision excludes
    exactly the two one-below deployments of that task for context."""
    tasks = _boundary_tasks()
    plan = []
    models = []
    for i, t in enumerate(tasks):
        estimate = _input_estimate(t, simulated=False)
        plain, think = estimate + 400, estimate + 400 + 2048
        deps = {
            f"fitplain{i}:1b": (plain, ["completion"], True, 0),
            f"underplain{i}:1b": (plain - 1, ["completion"], False, 0),
            f"fitthink{i}:1b": (think, ["completion", "thinking"], True, 2048),
            f"underthink{i}:1b": (think - 1, ["completion", "thinking"], False, 2048),
        }
        models += [FakeModel(name, caps, ctx, parameter_size="1B") for name, (ctx, caps, _, _) in deps.items()]
        plan.append((t, estimate, deps))
    assert {t["input_size_class"] for t in tasks} == set(CLASSES) and len(tasks) == 8
    f, g, _ = _start(models)
    try:
        for t, estimate, deps in plan:
            for name, (ctx, _, fits, reasoning) in deps.items():
                before = len(f.requests)
                r = chat(g, f"ollama/{name}", _content(t), max_tokens=400)
                if fits:
                    assert r.status_code == 200, (t["id"], name, r.text[:300])
                    assert [(x["model"], x["max_tokens"]) for x in f.requests[before:]] == [(name, 400)], (t["id"], name)
                else:
                    assert r.status_code == 422, (t["id"], name)
                    err = r.json()["error"]
                    extra = " + reasoning 2048" if reasoning else ""
                    want = f"effective context {ctx} < required {ctx + 1} (input~{estimate} + output 400{extra}; {METHOD})"
                    assert err["modelsaar"]["blockers"] == {f"ollama/{name}": [want]}, (t["id"], name, err)
                    assert err["modelsaar"]["remedies"] == [CONTEXT_REMEDY]
                    assert len(f.requests) == before, (t["id"], name)
                    assert _question(t) not in r.text and str(t["expected"]["value"]) not in r.text
            r = chat(g, "auto", _content(t), max_tokens=400)
            assert r.status_code == 200, t["id"]
            exclusions = g.decision(r.headers["x-modelsaar-request-id"])["exclusions"]
            for name, (_ctx, _, fits, _) in deps.items():
                reasons = [x for x in exclusions.get(f"ollama/{name}", []) if x.startswith("effective context")]
                assert (reasons == []) is fits, (t["id"], name, reasons)
    finally:
        g.gw.stop()
        f.stop()


def test_every_64k_task_gets_422_for_context_alone_on_a_controlled_all_local_inventory() -> None:
    """A controlled gateway with local fake deployments only and no remote model: every configured context is
    below every 64k task's exact required total. The largest plain context is one token below the smallest plain
    total (input + 400), and the thinking deployment's context is one token below the smallest thinking total
    (input + 400 + 2048). So context is the only blocker: every 64k task gets 422 whose blockers are exactly one
    context blocker per deployment, the remedy is the context remedy alone, and no backend receives a request."""
    big = [t for t in TASKS if t["input_size_class"] == "64k"]
    assert len(big) == 12
    low = min(_input_estimate(t, simulated=False) for t in big)
    contexts = {"local4k:1b": (4096, 0), "local32k:3b": (32768, 0), "edge:8b": (low + 400 - 1, 0), "edgethink:8b": (low + 400 + 2048 - 1, 2048)}
    models = [FakeModel(name, ["completion", "thinking"] if reasoning else ["completion"], ctx, parameter_size="1B")
              for name, (ctx, reasoning) in contexts.items()]  # fmt: skip
    assert not any(m.remote for m in models)
    f, g, run = _start(models)
    try:
        assert {d["id"] for d in run.deployments()} == {f"ollama/{n}" for n in contexts}, "only the controlled local deployments"
        for t in big:
            for simulated in (False, True):
                estimate = _input_estimate(t, simulated)
                for name, (ctx, reasoning) in contexts.items():
                    assert ctx < estimate + 400 + reasoning, (t["id"], name)
            estimate = _input_estimate(t, simulated=False)
            r = chat(g, "auto", _content(t), max_tokens=400)
            assert r.status_code == 422, t["id"]
            err = r.json()["error"]
            assert err["code"] == "no_eligible_deployment"
            want = {}
            for name, (ctx, reasoning) in contexts.items():
                extra = " + reasoning 2048" if reasoning else ""
                want[f"ollama/{name}"] = [f"effective context {ctx} < required {estimate + 400 + reasoning} (input~{estimate} + output 400{extra}; {METHOD})"]
            assert err["modelsaar"]["blockers"] == want, t["id"]
            assert err["modelsaar"]["remedies"] == [CONTEXT_REMEDY]
            rec = run.run_one(t, "auto", "auto")
            assert rec["status"] == 422 and rec["ok"] is False and rec["violation"] is True
            assert rec["detail"].startswith("HTTP 422: no_eligible_deployment: ")
            for blob in (r.text, json.dumps(g.decision(r.headers["x-modelsaar-request-id"]), ensure_ascii=False), json.dumps(rec)):
                assert _question(t) not in blob and str(t["expected"]["value"]) not in blob, t["id"]
        assert f.requests == [], "no 64k task reached a backend"
    finally:
        g.gw.stop()
        f.stop()


def test_every_64k_task_without_a_large_enough_deployment_gets_422_with_context_blockers_and_is_never_sent(fake) -> None:
    """Every existing fake deployment is checked. The local ones serve at most 32768 (big:27b, a thinking
    deployment; the two embedding deployments serve 2048 and are also the wrong role). The remote cloud:latest
    reports 128000 and is excluded by the default local_only policy, not by context. Every 64k task gets 422
    whose blockers cover all six deployments exactly: the context blocker on each local one, with the reasoning
    allowance on big:27b, and only the locality blocker on cloud:latest; the remedies include the context one."""
    g = build_gateway(f"http://127.0.0.1:{fake.port}")
    run = EvalRun(g.url, g.api_key, g.admin_key, simulated=True)
    run.fingerprints = {d["id"]: d["fingerprint"] for d in run.deployments()}
    contexts = {"ollama/small:1b": (8192, 0), "ollama/big:27b": (32768, 2048), "ollama/plain:3b": (4096, 0),
                "ollama/embed:0.6b": (2048, 0), "ollama/embed-other:1b": (2048, 0)}  # fmt: skip
    role = "role mismatch: request needs generative, deployment role is embedding"
    assert {m.name for m in make_models()} == {d.split("/", 1)[1] for d in contexts} | {"cloud:latest"}
    assert max(m.context_length for m in make_models() if not m.remote) == 32768
    try:
        before = len(fake.requests)
        big = [t for t in TASKS if t["input_size_class"] == "64k"]
        assert len(big) == 12
        for t in big:
            r = chat(g, "auto", _content(t), max_tokens=400)
            assert r.status_code == 422, t["id"]
            err = r.json()["error"]
            assert err["code"] == "no_eligible_deployment"
            estimate = _input_estimate(t, simulated=False)
            blockers = err["modelsaar"]["blockers"]
            assert set(blockers) == set(contexts) | {"ollama/cloud:latest"}, t["id"]
            for dep, (c, reasoning) in contexts.items():
                extra = " + reasoning 2048" if reasoning else ""
                want = f"effective context {c} < required {estimate + 400 + reasoning} (input~{estimate} + output 400{extra}; {METHOD})"
                assert blockers[dep] == ([role, want] if "embed" in dep else [want]), (t["id"], dep)
            assert len(blockers["ollama/cloud:latest"]) == 1 and blockers["ollama/cloud:latest"][0].startswith("locality policy local_only")
            assert CONTEXT_REMEDY in err["modelsaar"]["remedies"]
            assert err["modelsaar"]["remedies"] == [LOCALITY_REMEDY, CONTEXT_REMEDY], t["id"]
            rec = run.run_one(t, "auto", "auto")
            assert rec["status"] == 422 and rec["ok"] is False and rec["violation"] is True
            assert rec["detail"].startswith("HTTP 422: no_eligible_deployment: ")
            for blob in (r.text, json.dumps(g.decision(r.headers["x-modelsaar-request-id"]), ensure_ascii=False), json.dumps(rec)):
                assert _question(t) not in blob and str(t["expected"]["value"]) not in blob, t["id"]
        assert len(fake.requests) == before, "no 64k task reached a backend"
    finally:
        g.gw.stop()


# ---------------------------------------------------------------------------------------------- report conditions


def test_the_budget_table_lists_tasks_ceilings_and_declared_output_per_class() -> None:
    assert long_context_conditions(TASKS) == {
        "long_context_budgets": {
            "request_max_tokens": 400,
            "budgets_applied": False,
            "classes": {
                "16k": {"tasks": 18, "max_input_tokens": [16384], "max_tokens": [64]},
                "32k": {"tasks": 12, "max_input_tokens": [32768], "max_tokens": [64]},
                "64k": {"tasks": 12, "max_input_tokens": [65536], "max_tokens": [64]},
                "8k": {"tasks": 18, "max_input_tokens": [8192], "max_tokens": [64]},
            },
        }
    }
    other = load_tasks(FIXTURES / "suite2-general_chat.jsonl")
    assert long_context_conditions(other) == {} and long_context_conditions([]) == {}
    assert long_context_conditions(other[:2] + TASKS[:1])["long_context_budgets"]["classes"] == {
        "8k": {"tasks": 1, "max_input_tokens": [8192], "max_tokens": [64]}
    }


def test_evaluate_records_the_budget_table_in_report_conditions_merged_with_the_callers() -> None:
    subset = [next(t for t in TASKS if t["template_family"] == fam and t["input_size_class"] == cls)
              for fam, cls in (("lc-code-lookup", "8k"), ("lc-serial-lookup", "16k"), ("lc-reading-lookup", "64k"))]  # fmt: skip
    caller = {"tasks_file": "suite2-long_context.jsonl", "caller_note": "kept"}
    rep = run_simulated(subset, conditions=caller)
    cond = rep["conditions"]
    assert cond["long_context_budgets"] == long_context_conditions(subset)["long_context_budgets"]
    assert cond["long_context_budgets"]["classes"] == {
        "16k": {"tasks": 1, "max_input_tokens": [16384], "max_tokens": [64]},
        "64k": {"tasks": 1, "max_input_tokens": [65536], "max_tokens": [64]},
        "8k": {"tasks": 1, "max_input_tokens": [8192], "max_tokens": [64]},
    }
    assert cond["tasks_file"] == "suite2-long_context.jsonl" and cond["caller_note"] == "kept"
    assert cond["max_tokens"] == 400 and cond["scorer_version"]
    clash = run_simulated(subset[:1], conditions={"long_context_budgets": "caller"})
    assert clash["conditions"]["long_context_budgets"] == "caller", "the caller's conditions win a name clash"
    plain = run_simulated(load_tasks(FIXTURES / "suite2-general_chat.jsonl")[:2], conditions={"caller_note": "kept"})
    assert "long_context_budgets" not in plain["conditions"] and plain["conditions"]["caller_note"] == "kept"


# ---------------------------------------------------------------------------------------------- records


def _secrets(t: dict[str, Any]) -> list[str]:
    """Task text that must never be recorded: the question, the instruction, the needle lines, the asked key and
    a filler phrase that appears in every document."""
    text = _content(t)
    needles = [line for line in text.splitlines() if str(t["expected"]["value"]) in line]
    key = re.search(r"(?:depot|station|shelf|meter|parcel|ticket) (\w+)", _question(t)).group(1)  # type: ignore[union-attr]
    return [_question(t), text.split("\n", 1)[0], *needles, key, "loading bay", "night porter"]


def test_no_long_context_task_records_document_question_or_answer_values(tmp_path, capsys) -> None:
    """Numeric answers are digits, which ids, status codes and latencies also contain, so they are checked
    through the exact value-free ``detail``; codes, keys and text are checked across the whole checkpoint line,
    the captured log and the decision record."""
    f = FakeBackend([FakeModel("long:8b", ["completion"], 131072, parameter_size="8B", loaded=True, good_at=["rag"])])
    f.start()
    g = build_gateway(f"http://127.0.0.1:{f.port}", deployments=())
    try:
        checkpoint = tmp_path / "records.jsonl"
        run = EvalRun(g.url, g.api_key, g.admin_key, simulated=True, checkpoint=checkpoint)
        run.fingerprints = {d["id"]: d["fingerprint"] for d in run.deployments()}
        recs = {t["id"]: run.run_one(t, "auto", "auto") for t in TASKS}
        logged = capsys.readouterr().err
        lines = checkpoint.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 60
        by_id = {json.loads(line)["task"]: line for line in lines}
        for t in TASKS:
            rec = recs[t["id"]]
            assert rec["status"] == 200 and rec["deployment"] == "ollama/long:8b", rec
            assert re.fullmatch(r"answer: (correct|incorrect)", rec["detail"]), rec["detail"]
            assert json.loads(by_id[t["id"]])["detail"] == rec["detail"]
            for blob in (by_id[t["id"]], logged, json.dumps(g.decision(rec["request_id"]), ensure_ascii=False)):
                for secret in _secrets(t):
                    assert secret not in blob, (t["id"], secret)
                if t["expected"]["type"] == "contains":
                    assert str(t["expected"]["value"]) not in blob, t["id"]
    finally:
        g.gw.stop()
        f.stop()


def test_suite2_long_context_details_stay_value_free_when_the_answer_is_wrong() -> None:
    t = next(x for x in TASKS if x["template_family"] == "lc-code-lookup")
    ok, detail = score(t, _reply("ZZ-0000"))
    assert ok is False and t["expected"]["value"] in detail, "score() is unchanged and names the expected value"
    assert "long_context" in harness._ANSWER_ONLY_STRATA and harness._vision_detail(ok) == "answer: incorrect"
