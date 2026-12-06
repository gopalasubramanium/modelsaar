"""Suite 2 schema validator (WO 2.1; docs/evaluation-suite2.md).

The validator lives here only and uses the standard library plus the routing task labels. It runs over every
``src/modelsaar/evaluation/fixtures/suite2-*.jsonl`` that exists (two after WO 2.2), and fixtures check each
refusal and a valid two-task suite. The count rule (>= 50 per stratum, >= 300 in total) applies to the real
files once all six stratum files exist; until then the real-file count check is NOT RUN.
"""

from __future__ import annotations

import copy
import fnmatch
import json
import re
from pathlib import Path
from typing import Any

import pytest

from modelsaar.evaluation import harness
from modelsaar.routing.requirements import TASKS

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "src" / "modelsaar" / "evaluation" / "fixtures"

STRATA = ("general_chat", "coding_with_tools", "vision", "strict_json", "long_context", "research")
SPLITS = ("calib", "test")
SCORERS = ("nonempty", "contains", "contains_any", "number", "json_schema", "tool_call", "code_exec")
REQUIRED = ("id", "stratum", "template_family", "split", "category", "messages", "budget", "expected")
BUDGET_KEYS = ("max_output_tokens", "max_input_tokens")
MIN_PER_STRATUM = 50
MIN_TOTAL = 300
FILE_NAME = re.compile(r"suite2-(.+)\.jsonl")


# ---------------------------------------------------------------------------------------------------- validator


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def file_stratum(name: str) -> str | None:
    """The stratum a suite 2 file name declares, or None when the name declares none of the six."""
    m = FILE_NAME.fullmatch(name)
    return m.group(1) if m and m.group(1) in STRATA else None


def parse_lines(name: str, text: str) -> tuple[list[tuple[str, Any]], list[str]]:
    """(where, record) pairs for each non-blank line, and errors for lines that are not JSON objects."""
    records: list[tuple[str, Any]] = []
    errors: list[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        where = f"{name}:{number}"
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            errors.append(f"{where}: not valid JSON")
            continue
        if not isinstance(obj, dict):
            errors.append(f"{where}: not a JSON object")
            continue
        records.append((where, obj))
    return records, errors


def record_errors(where: str, rec: dict[str, Any], stratum_of_file: str) -> list[str]:
    """Every rule one record breaks on its own."""
    errors = [f"{where}: missing field {field}" for field in REQUIRED if field not in rec]
    if "id" in rec and not _nonempty_str(rec["id"]):
        errors.append(f"{where}: id must be a non-empty string")
    if "stratum" in rec:
        if rec["stratum"] not in STRATA:
            errors.append(f"{where}: unknown stratum {rec['stratum']!r}")
        elif rec["stratum"] != stratum_of_file:
            errors.append(f"{where}: stratum {rec['stratum']!r} does not match the file's stratum {stratum_of_file!r}")
    if "template_family" in rec and not _nonempty_str(rec["template_family"]):
        errors.append(f"{where}: template_family must be a non-empty string")
    if "split" in rec and rec["split"] not in SPLITS:
        errors.append(f"{where}: unknown split {rec['split']!r}")
    if "category" in rec:
        # Type first, so the membership test never sees an unhashable value, whatever container TASKS is.
        if not isinstance(rec["category"], str):
            errors.append(f"{where}: category must be a string naming a routing label")
        elif rec["category"] not in TASKS:
            errors.append(f"{where}: unknown category {rec['category']!r}")
    if "messages" in rec and not (isinstance(rec["messages"], list) and rec["messages"]):
        errors.append(f"{where}: messages must be a non-empty list")
    if "budget" in rec:
        budget = rec["budget"]
        if not isinstance(budget, dict):
            errors.append(f"{where}: budget must be an object")
        else:
            if "max_output_tokens" not in budget:
                errors.append(f"{where}: budget lacks max_output_tokens")
            for key in BUDGET_KEYS:
                if key in budget and not _positive_int(budget[key]):
                    errors.append(f"{where}: budget {key} must be a positive integer")
            for key in sorted(set(budget) - set(BUDGET_KEYS)):
                errors.append(f"{where}: unknown budget key {key!r}")
    if "expected" in rec:
        expected = rec["expected"]
        kind = expected.get("type") if isinstance(expected, dict) else None
        if kind not in SCORERS:
            errors.append(f"{where}: unknown scorer {kind!r}")
    return errors


def validate_files(files: dict[str, str]) -> list[str]:
    """Every error in a suite given as {file name: file text}; an empty list means the suite is valid."""
    errors: list[str] = []
    seen_ids: dict[str, str] = {}
    family_splits: dict[str, set[str]] = {}
    for name in sorted(files):
        stratum = file_stratum(name)
        if stratum is None:
            errors.append(f"{name}: not a suite2-<stratum>.jsonl file for one of the six strata")
            continue
        records, parse_errors = parse_lines(name, files[name])
        errors.extend(parse_errors)
        for where, rec in records:
            errors.extend(record_errors(where, rec, stratum))
            rid = rec.get("id")
            if _nonempty_str(rid):
                if rid in seen_ids:
                    errors.append(f"{where}: id {rid!r} already used at {seen_ids[rid]}")
                else:
                    seen_ids[rid] = where
            family, split = rec.get("template_family"), rec.get("split")
            if _nonempty_str(family) and split in SPLITS:
                family_splits.setdefault(family, set()).add(split)
    for family in sorted(family_splits):
        if len(family_splits[family]) > 1:
            errors.append(f"template family {family!r} appears in both calib and test")
    return errors


def count_errors(strata_counts: dict[str, int]) -> list[str]:
    """The count rule: at least 50 tasks in each of the six strata and at least 300 in total."""
    errors = [
        f"stratum {s} has {strata_counts.get(s, 0)} tasks, fewer than {MIN_PER_STRATUM}"
        for s in STRATA
        if strata_counts.get(s, 0) < MIN_PER_STRATUM
    ]
    total = sum(strata_counts.get(s, 0) for s in STRATA)
    if total < MIN_TOTAL:
        errors.append(f"the suite has {total} tasks, fewer than {MIN_TOTAL}")
    return errors


# ---------------------------------------------------------------------------------------------------- fixtures


def _task(**overrides: Any) -> dict[str, Any]:
    task: dict[str, Any] = {
        "id": "s2-chat-calib-01",
        "stratum": "general_chat",
        "template_family": "chat-greeting",
        "split": "calib",
        "category": "conversation",
        "messages": [{"role": "user", "content": "Suggest a name for a small grey kitten."}],
        "budget": {"max_output_tokens": 128},
        "expected": {"type": "nonempty"},
    }
    task.update(overrides)
    return task


def _valid_pair() -> list[dict[str, Any]]:
    return [
        _task(),
        _task(
            id="s2-chat-test-01",
            template_family="chat-advice",
            split="test",
            messages=[{"role": "user", "content": "Reply with exactly the word: pineapple"}],
            budget={"max_output_tokens": 64, "max_input_tokens": 256},
            expected={"type": "contains", "value": "pineapple"},
        ),
    ]


def _jsonl(*tasks: dict[str, Any]) -> str:
    return "".join(json.dumps(t) + "\n" for t in tasks)


def _one(task: dict[str, Any], name: str = "suite2-general_chat.jsonl") -> list[str]:
    return validate_files({name: _jsonl(task)})


def _without(field: str) -> dict[str, Any]:
    task = _task()
    del task[field]
    return task


W = "suite2-general_chat.jsonl:1"


# ---------------------------------------------------------------------------------------------------- acceptance


def test_a_valid_two_task_suite_is_accepted() -> None:
    assert validate_files({"suite2-general_chat.jsonl": _jsonl(*_valid_pair())}) == []


def test_a_valid_suite_split_across_two_stratum_files_is_accepted() -> None:
    chat, other = _valid_pair()
    other = {**other, "stratum": "strict_json", "category": "extraction"}
    other["expected"] = {"type": "json_schema", "schema": {"type": "object"}}
    files = {"suite2-general_chat.jsonl": _jsonl(chat), "suite2-strict_json.jsonl": _jsonl(other)}
    assert validate_files(files) == []


def test_blank_lines_are_ignored() -> None:
    a, b = _valid_pair()
    assert validate_files({"suite2-general_chat.jsonl": "\n" + _jsonl(a) + "\n\n" + _jsonl(b)}) == []


# ---------------------------------------------------------------------------------------------------- refusals


def test_a_missing_stratum_is_refused() -> None:
    assert _one(_without("stratum")) == [f"{W}: missing field stratum"]


def test_a_missing_budget_is_refused() -> None:
    assert _one(_without("budget")) == [f"{W}: missing field budget"]


@pytest.mark.parametrize("field", REQUIRED)
def test_every_missing_required_field_is_refused(field: str) -> None:
    assert _one(_without(field)) == [f"{W}: missing field {field}"]


def test_an_unknown_stratum_is_refused() -> None:
    assert _one(_task(stratum="chitchat")) == [f"{W}: unknown stratum 'chitchat'"]


def test_a_stratum_that_differs_from_the_file_is_refused() -> None:
    assert _one(_task(stratum="vision")) == [
        f"{W}: stratum 'vision' does not match the file's stratum 'general_chat'"
    ]


def test_a_template_family_in_both_splits_is_refused() -> None:
    calib, test = _valid_pair()
    test["template_family"] = calib["template_family"]
    assert validate_files({"suite2-general_chat.jsonl": _jsonl(calib, test)}) == [
        "template family 'chat-greeting' appears in both calib and test"
    ]


def test_a_template_family_in_both_splits_across_strata_is_refused() -> None:
    calib, test = _valid_pair()
    test = {**test, "stratum": "vision", "category": "document_vision", "template_family": "chat-greeting"}
    files = {"suite2-general_chat.jsonl": _jsonl(calib), "suite2-vision.jsonl": _jsonl(test)}
    assert validate_files(files) == ["template family 'chat-greeting' appears in both calib and test"]


def test_an_unknown_scorer_is_refused() -> None:
    assert _one(_task(expected={"type": "llm_judge"})) == [f"{W}: unknown scorer 'llm_judge'"]


@pytest.mark.parametrize("expected", [{}, {"value": "x"}, "nonempty", None])
def test_an_expected_without_a_known_scorer_type_is_refused(expected: Any) -> None:
    assert _one(_task(expected=expected)) == [f"{W}: unknown scorer None"]


@pytest.mark.parametrize("scorer", SCORERS)
def test_each_existing_scorer_is_accepted(scorer: str) -> None:
    assert _one(_task(expected={"type": scorer})) == []


def test_an_unknown_split_is_refused() -> None:
    assert _one(_task(split="train")) == [f"{W}: unknown split 'train'"]


def test_an_unknown_category_is_refused() -> None:
    assert _one(_task(category="chitchat")) == [f"{W}: unknown category 'chitchat'"]


@pytest.mark.parametrize("category", [["conversation"], {"label": "conversation"}, 3, None, True])
def test_a_non_string_category_is_refused_without_raising(category: Any) -> None:
    assert _one(_task(category=category)) == [f"{W}: category must be a string naming a routing label"]


@pytest.mark.parametrize("category", [["conversation"], {"label": "conversation"}])
def test_a_non_string_category_is_refused_from_raw_json_lines(category: Any) -> None:
    line = json.dumps(_task(category=category))
    assert validate_files({"suite2-general_chat.jsonl": line + "\n"}) == [
        f"{W}: category must be a string naming a routing label"
    ]


@pytest.mark.parametrize("category", TASKS)
def test_each_routing_label_is_an_accepted_category(category: str) -> None:
    assert _one(_task(category=category)) == []


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("id", "", "id must be a non-empty string"),
        ("id", 7, "id must be a non-empty string"),
        ("template_family", " ", "template_family must be a non-empty string"),
        ("messages", [], "messages must be a non-empty list"),
        ("messages", "hello", "messages must be a non-empty list"),
    ],
)
def test_empty_or_mistyped_values_are_refused(field: str, value: Any, message: str) -> None:
    assert _one(_task(**{field: value})) == [f"{W}: {message}"]


@pytest.mark.parametrize(
    ("budget", "messages"),
    [
        ([128], ["budget must be an object"]),
        ({}, ["budget lacks max_output_tokens"]),
        ({"max_input_tokens": 100}, ["budget lacks max_output_tokens"]),
        ({"max_output_tokens": 0}, ["budget max_output_tokens must be a positive integer"]),
        ({"max_output_tokens": -5}, ["budget max_output_tokens must be a positive integer"]),
        ({"max_output_tokens": 1.5}, ["budget max_output_tokens must be a positive integer"]),
        ({"max_output_tokens": "128"}, ["budget max_output_tokens must be a positive integer"]),
        ({"max_output_tokens": True}, ["budget max_output_tokens must be a positive integer"]),
        ({"max_output_tokens": 128, "max_input_tokens": 0}, ["budget max_input_tokens must be a positive integer"]),
        ({"max_output_tokens": 128, "temperature": 0}, ["unknown budget key 'temperature'"]),
    ],
)
def test_a_malformed_budget_is_refused(budget: Any, messages: list[str]) -> None:
    assert _one(_task(budget=budget)) == [f"{W}: {m}" for m in messages]


def test_an_id_repeated_across_files_is_refused() -> None:
    chat, other = _valid_pair()
    other = {**other, "id": chat["id"], "stratum": "research", "category": "research"}
    files = {"suite2-general_chat.jsonl": _jsonl(chat), "suite2-research.jsonl": _jsonl(other)}
    assert validate_files(files) == [
        "suite2-research.jsonl:1: id 's2-chat-calib-01' already used at suite2-general_chat.jsonl:1"
    ]


@pytest.mark.parametrize("line", ["{not json", "[1, 2]"])
def test_a_line_that_is_not_a_json_object_is_refused(line: str) -> None:
    expected = "not valid JSON" if line.startswith("{") else "not a JSON object"
    assert validate_files({"suite2-general_chat.jsonl": line + "\n"}) == [f"{W}: {expected}"]


@pytest.mark.parametrize("name", ["suite2-chat.jsonl", "suite2-.jsonl", "suite2-vision.json", "tasks.jsonl"])
def test_a_file_that_names_no_stratum_is_refused(name: str) -> None:
    assert validate_files({name: _jsonl(_task())}) == [
        f"{name}: not a suite2-<stratum>.jsonl file for one of the six strata"
    ]


def test_every_error_in_one_record_is_reported() -> None:
    bad = _task(split="train", category="chitchat", expected={"type": "llm_judge"})
    del bad["budget"]
    assert _one(bad) == [
        f"{W}: missing field budget",
        f"{W}: unknown split 'train'",
        f"{W}: unknown category 'chitchat'",
        f"{W}: unknown scorer 'llm_judge'",
    ]


def test_the_validator_does_not_change_its_input() -> None:
    tasks = _valid_pair()
    before = copy.deepcopy(tasks)
    validate_files({"suite2-general_chat.jsonl": _jsonl(*tasks)})
    assert tasks == before


# ---------------------------------------------------------------------------------------------------- counts


def test_fifty_tasks_in_every_stratum_meet_the_count_rule() -> None:
    assert count_errors({s: MIN_PER_STRATUM for s in STRATA}) == []


def test_a_stratum_under_fifty_tasks_is_refused() -> None:
    counts = {s: 60 for s in STRATA}
    counts["vision"] = 49
    assert count_errors(counts) == ["stratum vision has 49 tasks, fewer than 50"]


def test_a_missing_stratum_fails_the_count_rule_and_the_total() -> None:
    counts = {s: 55 for s in STRATA if s != "research"}
    assert count_errors(counts) == [
        "stratum research has 0 tasks, fewer than 50",
        "the suite has 275 tasks, fewer than 300",
    ]


# ---------------------------------------------------------------------------------------------------- real files


def _real_suite_files() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(FIXTURE_DIR.glob("suite2-*.jsonl"))}


def test_every_real_suite2_file_is_valid() -> None:
    assert validate_files(_real_suite_files()) == []


def test_the_real_suite2_counts_once_every_stratum_file_exists() -> None:
    """Enforced only when all six stratum files exist. Until then (two exist after WO 2.2) this check is NOT
    RUN on real files (docs/evaluation-suite2.md), and the test asserts that the file set is a partial one."""
    files = _real_suite_files()
    present = {file_stratum(name) for name in files}
    if present == set(STRATA):
        counts: dict[str, int] = {}
        for name, text in files.items():
            records, _ = parse_lines(name, text)
            counts[file_stratum(name)] = len(records)  # type: ignore[index]
        assert count_errors(counts) == []
    else:
        assert present < set(STRATA)


def test_suite2_files_ship_with_the_existing_package_data_glob_and_the_harness_still_reads_tasks_jsonl() -> None:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"evaluation/fixtures/*.jsonl"' in text
    for stratum in STRATA:
        assert fnmatch.fnmatch(f"evaluation/fixtures/suite2-{stratum}.jsonl", "evaluation/fixtures/*.jsonl")
        assert file_stratum(f"suite2-{stratum}.jsonl") == stratum
    assert harness.FIXTURES == FIXTURE_DIR / "tasks.jsonl"
