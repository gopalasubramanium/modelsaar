"""Suite 2 generated tasks: general_chat and strict_json (WO 2.2; docs/evaluation-suite2.md).

The generator is deterministic and ``--check`` is read-only. Every task's gold answer passes the real scorer
and a wrong answer fails it. Strict schemas use only what ``_basic_schema_check`` enforces. A strict_json
task with no schema-capable deployment gets HTTP 422 with blockers and remedies, reaches no backend and leaves
no prompt text in the decision record or the error body. Fake backends on loopback only; no model is called.
"""

from __future__ import annotations

import collections
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from conftest import build_gateway, chat

from modelsaar.config import Capabilities, DeploymentOverride
from modelsaar.evaluation.scoring import score

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "gen_suite2.py"
FIXTURE_DIR = ROOT / "src" / "modelsaar" / "evaluation" / "fixtures"
GENERATED = ("suite2-general_chat.jsonl", "suite2-strict_json.jsonl", "suite2-coding_with_tools.jsonl", "suite2-vision.jsonl",
             "suite2-long_context.jsonl", "suite2-research.jsonl")
# The WO 2.2 files stay byte-identical when later strata are added (per-family seeds).
WO_2_2_SHA256 = {
    "suite2-general_chat.jsonl": "f4a1959d5863af0d79e1bfe4298eb825f8ed81ad591339774cabb70e846d2f55",
    "suite2-strict_json.jsonl": "9535161be2ba076ffb5f4e8a3b416bad91ca409e27c994dee3b5323bff39d7a7",
}
# The WO 2.3 file stays byte-identical when the vision stratum is added (WO 2.4).
WO_2_3_SHA256 = {
    "suite2-coding_with_tools.jsonl": "13383586acb96d1a55363160a456e89d272da4aaaf605572b16e80fe7164643f",
}
# The WO 2.4 file stays byte-identical when the long_context stratum is added (WO 2.5).
WO_2_4_SHA256 = {
    "suite2-vision.jsonl": "37dff0a4f0250ad1111f120c85a1f05ac0e5caeb5cd80a0138ea60dfbf299b13",
}
# The WO 2.5 file stays byte-identical when the research stratum is added (WO 2.6).
WO_2_5_SHA256 = {
    "suite2-long_context.jsonl": "08e91d77e87ab8a2f90cb48db96fdfe016b3a16dc99d2a70c47634990ec24838",
}
SCHEMA_KEYS = {"type", "properties", "required", "additionalProperties", "items"}
SCHEMA_TYPES = {"object", "array", "string", "integer", "number", "boolean"}
WRONG_TEXT = "I do not know."


def _generator():
    spec = importlib.util.spec_from_file_location("modelsaar_gen_suite2", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _load(name: str) -> list[dict[str, Any]]:
    text = (FIXTURE_DIR / name).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


CHAT = _load("suite2-general_chat.jsonl")
STRICT = _load("suite2-strict_json.jsonl")


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True, check=False)


def _response(content: str) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


# ---------------------------------------------------------------------------------------------- generator


def test_the_generator_is_deterministic_and_matches_the_files_on_disk() -> None:
    gen = _generator()
    first, second = gen.generate(), gen.generate()
    assert first == second
    assert sorted(first) == sorted(GENERATED)
    for name, data in first.items():
        assert (FIXTURE_DIR / name).read_bytes() == data
        assert data.decode("utf-8").endswith("\n")


def test_the_wo_2_2_files_keep_their_exact_sha256() -> None:
    gen = _generator().generate()
    for name, digest in WO_2_2_SHA256.items():
        assert hashlib.sha256((FIXTURE_DIR / name).read_bytes()).hexdigest() == digest
        assert hashlib.sha256(gen[name]).hexdigest() == digest


def test_the_wo_2_3_file_keeps_its_exact_sha256() -> None:
    gen = _generator().generate()
    for name, digest in WO_2_3_SHA256.items():
        assert hashlib.sha256((FIXTURE_DIR / name).read_bytes()).hexdigest() == digest
        assert hashlib.sha256(gen[name]).hexdigest() == digest


def test_the_wo_2_4_file_keeps_its_exact_sha256() -> None:
    gen = _generator().generate()
    for name, digest in WO_2_4_SHA256.items():
        assert hashlib.sha256((FIXTURE_DIR / name).read_bytes()).hexdigest() == digest
        assert hashlib.sha256(gen[name]).hexdigest() == digest


def test_the_wo_2_5_file_keeps_its_exact_sha256() -> None:
    gen = _generator().generate()
    for name, digest in WO_2_5_SHA256.items():
        assert hashlib.sha256((FIXTURE_DIR / name).read_bytes()).hexdigest() == digest
        assert hashlib.sha256(gen[name]).hexdigest() == digest


def test_writing_twice_gives_byte_identical_files(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    ra, rb = _run("--out-dir", str(a)), _run("--out-dir", str(b))
    assert ra.returncode == 0 and rb.returncode == 0
    assert ra.stdout == rb.stdout
    for name in GENERATED:
        assert (a / name).read_bytes() == (b / name).read_bytes() == (FIXTURE_DIR / name).read_bytes()
        digest = hashlib.sha256((a / name).read_bytes()).hexdigest()
        assert f"{digest}  {name}\n" in ra.stdout


def test_check_passes_on_the_committed_files_and_prints_their_sha256() -> None:
    before = {name: (FIXTURE_DIR / name).read_bytes() for name in GENERATED}
    r = _run("--check")
    assert r.returncode == 0, r.stderr
    assert r.stderr == ""
    assert r.stdout == "".join(f"{hashlib.sha256(before[n]).hexdigest()}  {n}\n" for n in GENERATED)
    assert {name: (FIXTURE_DIR / name).read_bytes() for name in GENERATED} == before


def test_check_fails_naming_a_drifted_or_missing_file_and_writes_nothing(tmp_path: Path) -> None:
    for name in GENERATED:
        shutil.copyfile(FIXTURE_DIR / name, tmp_path / name)
    drifted = tmp_path / "suite2-strict_json.jsonl"
    drifted.write_bytes(drifted.read_bytes().replace(b"example.org", b"example.net", 1))
    edited = drifted.read_bytes()
    r = _run("--check", "--out-dir", str(tmp_path))
    assert r.returncode == 1
    assert r.stderr == "gen_suite2: suite2-strict_json.jsonl differs from the generator output\n"
    assert r.stdout == ""
    assert drifted.read_bytes() == edited

    (tmp_path / "suite2-general_chat.jsonl").unlink()
    r = _run("--check", "--out-dir", str(tmp_path))
    assert r.returncode == 1
    assert r.stderr == (
        "gen_suite2: suite2-general_chat.jsonl is missing\n"
        "gen_suite2: suite2-strict_json.jsonl differs from the generator output\n"
    )
    assert not (tmp_path / "suite2-general_chat.jsonl").exists()


# ---------------------------------------------------------------------------------------------- counts and families


def test_each_stratum_has_sixty_tasks_thirty_per_split_in_six_families_of_ten() -> None:
    for tasks, stratum, category in ((CHAT, "general_chat", "conversation"), (STRICT, "strict_json", "extraction")):
        assert len(tasks) == 60
        assert collections.Counter(t["split"] for t in tasks) == {"calib": 30, "test": 30}
        families = collections.Counter(t["template_family"] for t in tasks)
        assert len(families) == 6 and set(families.values()) == {10}
        assert {t["stratum"] for t in tasks} == {stratum}
        assert {t["category"] for t in tasks} == {category}


def test_template_families_are_disjoint_between_splits_and_ids_are_unique() -> None:
    tasks = CHAT + STRICT
    by_family: dict[str, set[str]] = collections.defaultdict(set)
    for t in tasks:
        by_family[t["template_family"]].add(t["split"])
    assert all(len(splits) == 1 for splits in by_family.values())
    assert sorted(f for f, s in by_family.items() if s == {"calib"}) == [
        "gc-capital", "gc-echo-word", "gc-list-count", "sj-contact", "sj-order", "sj-parity",
    ]  # fmt: skip
    assert len({t["id"] for t in tasks}) == 120


def test_budgets_are_the_approved_per_stratum_values() -> None:
    assert {json.dumps(t["budget"]) for t in CHAT} == {'{"max_output_tokens": 128}'}
    assert {json.dumps(t["budget"]) for t in STRICT} == {'{"max_output_tokens": 256}'}


def test_no_prompt_is_repeated_or_copied_from_tasks_jsonl() -> None:
    prompts = [t["messages"][0]["content"] for t in CHAT + STRICT]
    assert len(set(prompts)) == len(prompts) == 120
    existing = (FIXTURE_DIR / "tasks.jsonl").read_text(encoding="utf-8").splitlines()
    old = {m["content"] for line in existing if line.strip() for m in json.loads(line)["messages"] if isinstance(m.get("content"), str)}
    assert not old & set(prompts)


def test_only_reserved_example_domains_appear_in_email_addresses() -> None:
    for t in STRICT:
        email = t["expected"]["checks"].get("email")
        if email is not None:
            assert email.rsplit("@", 1)[1] in {"example.org", "example.com"}
            assert email in t["messages"][0]["content"]
    assert sum("email" in t["expected"]["checks"] for t in STRICT) == 10


# ---------------------------------------------------------------------------------------------- scorers and schemas


def _schema_nodes(schema: dict[str, Any]):
    yield schema
    for sub in (schema.get("properties") or {}).values():
        yield from _schema_nodes(sub)
    if "items" in schema:
        yield from _schema_nodes(schema["items"])


def test_general_chat_uses_only_exact_or_reference_scorers() -> None:
    assert {t["expected"]["type"] for t in CHAT} == {"contains", "contains_any", "number"}
    assert all("response_format" not in t and "tools" not in t for t in CHAT)


def test_strict_tasks_carry_an_identical_strict_schema_the_scorer_fully_understands() -> None:
    for t in STRICT:
        rf, exp = t["response_format"], t["expected"]
        assert rf["type"] == "json_schema" and rf["json_schema"]["strict"] is True
        assert exp["type"] == "json_schema"
        schema = rf["json_schema"]["schema"]
        assert exp["schema"] == schema
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert sorted(schema["required"]) == sorted(schema["properties"])
        # score() verifies schema shape plus `checks` only, so every extracted property must be checked.
        assert set(exp["checks"]) == set(schema["required"]), t["id"]
        for node in _schema_nodes(schema):
            assert set(node) <= SCHEMA_KEYS, node
            assert node["type"] in SCHEMA_TYPES, node


def _gold(task: dict[str, Any]) -> str:
    exp = task["expected"]
    kind = exp["type"]
    if kind == "contains":
        return f"The answer is {exp['value']}."
    if kind == "contains_any":
        return exp["value"][0]
    if kind == "number":
        return f"The answer is {exp['value']}."
    return json.dumps({k: exp["checks"][k] for k in exp["schema"]["required"]})


def _wrong_value(value: Any) -> Any:
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value + 1
    if isinstance(value, list):
        return [*value, "grey"]
    return value + "x"


def test_every_gold_answer_passes_the_real_scorer_and_a_wrong_answer_fails() -> None:
    for t in CHAT + STRICT:
        ok, detail = score(t, _response(_gold(t)))
        assert ok is True, (t["id"], detail)
        if t["expected"]["type"] == "number":
            wrong = f"The answer is {t['expected']['value'] + 1}."
        elif t["expected"]["type"] == "json_schema":
            continue  # every checked property is mutated in the next test
        else:
            wrong = WRONG_TEXT
        ok, detail = score(t, _response(wrong))
        assert ok is False, (t["id"], detail)


def test_a_wrong_value_in_any_extracted_property_fails_the_real_scorer() -> None:
    mutated = collections.Counter()
    for t in STRICT:
        gold = json.loads(_gold(t))
        for key in sorted(t["expected"]["checks"]):
            wrong = {**gold, key: _wrong_value(gold[key])}
            ok, detail = score(t, _response(json.dumps(wrong)))
            assert ok is False and detail.startswith(f"field {key}="), (t["id"], key, detail)
            mutated[t["template_family"]] += 1
    assert mutated == {
        "sj-contact": 30, "sj-order": 30, "sj-parity": 20, "sj-event": 30, "sj-reading": 20, "sj-colours": 20,
    }  # fmt: skip


def test_a_reordered_or_recased_extraction_fails_the_exact_checks() -> None:
    by_family = {t["template_family"]: t for t in reversed(STRICT)}
    contact, colours = by_family["sj-contact"], by_family["sj-colours"]
    gold = json.loads(_gold(contact))
    assert score(contact, _response(json.dumps({**gold, "name": gold["name"].upper()})))[0] is False
    gold = json.loads(_gold(colours))
    assert score(colours, _response(json.dumps({**gold, "colours": gold["colours"][::-1]})))[0] is False


def test_strict_answers_that_break_the_schema_or_are_fenced_fail_the_real_scorer() -> None:
    for t in STRICT:
        gold = json.loads(_gold(t))
        fenced = "```json\n" + json.dumps(gold) + "\n```"
        extra = json.dumps({**gold, "note": "x"})
        missing = json.dumps({k: v for k, v in gold.items() if k != t["expected"]["schema"]["required"][0]})
        for bad in (fenced, extra, missing, "[]"):
            assert score(t, _response(bad))[0] is False, (t["id"], bad)


# ---------------------------------------------------------------------------------------------- routing: 422 and control


def _no_schema_capable_gateway(fake):
    return build_gateway(
        f"http://127.0.0.1:{fake.port}",
        deployments=(
            DeploymentOverride(backend="ollama", model="big:27b", tags=("code",), capabilities=Capabilities(json_schema="unsupported", parallel_tools="supported")),
            DeploymentOverride(backend="ollama", model="small:1b", capabilities=Capabilities(json_schema="unsupported")),
        ),
    )  # fmt: skip


def test_every_strict_task_without_a_schema_capable_deployment_gets_422_and_never_a_schema_free_answer(fake) -> None:
    g = _no_schema_capable_gateway(fake)
    try:
        before = len(fake.requests)
        for t in STRICT:
            prompt = t["messages"][0]["content"]
            r = chat(g, "auto", prompt, response_format=t["response_format"])
            assert r.status_code == 422, t["id"]
            err = r.json()["error"]
            assert err["code"] == "no_eligible_deployment"
            blockers = err["modelsaar"]["blockers"]
            assert any("json_schema is unsupported" in b for b in blockers["ollama/big:27b"])
            assert any("json_schema is unsupported" in b for b in blockers["ollama/small:1b"])
            assert any("json_schema is unknown" in b for b in blockers["ollama/plain:3b"])
            assert err["modelsaar"]["remedies"]
            assert any("json_schema" in remedy for remedy in err["modelsaar"]["remedies"])
            decision = g.decision(r.headers["x-modelsaar-request-id"])
            assert decision["requirements"]["needs_json_schema"] is True
            assert prompt not in r.text and prompt not in json.dumps(decision, ensure_ascii=False)
            for value in t["expected"]["checks"].values():
                # Distinctive prompt values (emails, dates, cities); short unit symbols such as "A" or "V"
                # could match unrelated text, so they are covered by the whole-prompt check above.
                if isinstance(value, str) and len(value) >= 5:
                    assert value not in r.text and value not in json.dumps(decision, ensure_ascii=False), t["id"]
        assert len(fake.requests) == before, "no request reached a backend"
    finally:
        g.gw.stop()


def test_a_strict_task_routes_to_the_verified_schema_capable_deployment(gateway, fake) -> None:
    t = STRICT[0]
    before = len(fake.requests)
    r = chat(gateway, "auto", t["messages"][0]["content"], response_format=t["response_format"])
    assert r.status_code == 200
    assert r.headers["x-modelsaar-deployment"] == "ollama/big:27b"
    dec = gateway.decision(r.headers["x-modelsaar-request-id"])
    assert any("json_schema" in b for b in dec["exclusions"]["ollama/small:1b"])
    assert any("json_schema" in b and "unknown" in b for b in dec["exclusions"]["ollama/plain:3b"])
    sent = fake.requests[before:]
    assert [s["model"] for s in sent] == ["big:27b"]
    assert "response_format" in sent[0]["fields"], "the schema is forwarded, not dropped"
