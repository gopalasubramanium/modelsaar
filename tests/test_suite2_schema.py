"""Suite 2 schema validator (WO 2.1; docs/evaluation-suite2.md).

The validator lives here only and uses the standard library plus the routing task labels. It runs over every
``src/modelsaar/evaluation/fixtures/suite2-*.jsonl`` that exists (all six after WO 2.6), and fixtures check each
refusal and a valid two-task suite. The count rule (>= 50 per stratum, >= 300 in total) applies to the real
files once all six stratum files exist, which they do from WO 2.6.
"""

from __future__ import annotations

import base64
import binascii
import copy
import fnmatch
import json
import re
import struct
import zlib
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
BUDGET_KEYS = ("max_output_tokens", "max_input_tokens", "max_tokens")
# WO 2.5: ``max_tokens`` is an exclusive alias of ``max_output_tokens`` (the declared output allowance), and a
# long_context task's ``input_size_class`` buckets the gateway's input estimate; ``max_input_tokens`` is its ceiling.
SIZE_CLASSES = {"8k": 8192, "16k": 16384, "32k": 32768, "64k": 65536}
# WO 2.3: a two-turn tool task's final turn is scored on text; tool schemas use what _basic_schema_check enforces.
FOLLOW_UP_KEYS = {"tool_result", "expected"}
FOLLOW_UP_SCORERS = ("contains", "contains_any", "number")
SCHEMA_KEYWORDS = {"type", "properties", "required", "additionalProperties", "items"}
SCHEMA_TYPES = {"object", "array", "string", "integer", "number", "boolean"}
# WO 2.4: image parts are inline base64 PNG data; the router treats these part types as images.
IMAGE_PART_TYPES = ("image_url", "input_image", "image")
IMAGE_PREFIX = "data:image/png;base64,"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# WO 2.6: every research task says whether its passages answer the question; an unanswerable task's gold is the
# fixed abstention pair, and an answerable task's gold is a real answer and passage id, never that pair.
ABSTAIN = {"answer": "UNANSWERABLE", "source_id": "NONE"}
# WO 2.6 (review): a research task is scored by json_schema on exactly this object, with exact checks on both keys.
RESEARCH_KEYS = ("answer", "source_id")
RESEARCH_SCHEMA = {"type": "object", "properties": {k: {"type": "string"} for k in RESEARCH_KEYS},
                   "required": list(RESEARCH_KEYS), "additionalProperties": False}  # fmt: skip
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
            if "max_output_tokens" not in budget and "max_tokens" not in budget:
                errors.append(f"{where}: budget lacks an output allowance: max_output_tokens or its alias max_tokens")
            if "max_output_tokens" in budget and "max_tokens" in budget:
                errors.append(f"{where}: budget holds both max_output_tokens and its alias max_tokens; use exactly one")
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
    errors.extend(_tool_errors(where, rec))
    errors.extend(_follow_up_errors(where, rec))
    errors.extend(_image_errors(where, rec, stratum_of_file))
    errors.extend(_size_class_errors(where, rec, stratum_of_file))
    errors.extend(_research_scorer_errors(where, rec, stratum_of_file))
    errors.extend(_answerable_errors(where, rec, stratum_of_file))
    return errors


def _schema_supported(schema: Any) -> bool:
    """Only keywords and types the scorer's schema check enforces, recursively."""
    if not isinstance(schema, dict) or not set(schema) <= SCHEMA_KEYWORDS or schema.get("type") not in SCHEMA_TYPES:
        return False
    props = schema.get("properties", {})
    if not isinstance(props, dict) or not all(_schema_supported(s) for s in props.values()):
        return False
    required = schema.get("required", [])
    if not isinstance(required, list) or not set(required) <= set(props):
        return False
    return "items" not in schema or _schema_supported(schema["items"])


def _tool_errors(where: str, rec: dict[str, Any]) -> list[str]:
    """WO 2.3: when a task declares ``tools``, each is a function tool whose parameters are a supported object
    schema, and a ``tool_call`` expectation names one of them with ``args_contains`` over required parameters."""
    if "tools" not in rec:
        return []
    tools = rec["tools"]
    if not isinstance(tools, list) or not tools:
        return [f"{where}: tools must be a non-empty list of function tools"]
    errors: list[str] = []
    params: dict[str, dict[str, Any]] = {}
    for i, tool in enumerate(tools):
        fn = tool.get("function") if isinstance(tool, dict) else None
        if not (isinstance(tool, dict) and tool.get("type") == "function" and isinstance(fn, dict) and _nonempty_str(fn.get("name"))):
            errors.append(f"{where}: tool {i} must be a function tool with a non-empty name")
            continue
        schema = fn.get("parameters")
        if not (_schema_supported(schema) and schema.get("type") == "object"):
            errors.append(f"{where}: tool {fn['name']!r} parameters must be an object schema using only supported keywords")
            continue
        params[fn["name"]] = schema
    expected = rec.get("expected")
    if isinstance(expected, dict) and expected.get("type") == "tool_call" and not errors:
        name = expected.get("name")
        if name not in params:
            errors.append(f"{where}: tool_call names {name!r}, which is not one of the task's tools")
        else:
            required = params[name].get("required", [])
            args_contains = expected.get("args_contains") or {}
            for key in sorted(args_contains) if isinstance(args_contains, dict) else []:
                if key not in required:
                    errors.append(f"{where}: args_contains key {key!r} is not a required parameter of {name}")
    return errors


def _follow_up_errors(where: str, rec: dict[str, Any]) -> list[str]:
    """WO 2.3: the optional ``follow_up`` of a two-turn tool task."""
    if "follow_up" not in rec:
        return []
    follow = rec["follow_up"]
    if not isinstance(follow, dict) or set(follow) != FOLLOW_UP_KEYS:
        return [f"{where}: follow_up must be an object with exactly tool_result and expected"]
    errors: list[str] = []
    expected = rec.get("expected")
    if not (isinstance(expected, dict) and expected.get("type") == "tool_call" and "tools" in rec):
        errors.append(f"{where}: follow_up needs a tool_call task with tools")
    if not _nonempty_str(follow["tool_result"]):
        errors.append(f"{where}: follow_up tool_result must be a non-empty string")
    final = follow["expected"]
    kind = final.get("type") if isinstance(final, dict) else None
    if kind not in FOLLOW_UP_SCORERS:
        errors.append(f"{where}: follow_up scorer must be one of {', '.join(FOLLOW_UP_SCORERS)}, not {kind!r}")
    return errors


def _image_url(part: dict[str, Any]) -> Any:
    ref = part.get("image_url")
    return ref.get("url") if isinstance(ref, dict) else ref


def _image_errors(where: str, rec: dict[str, Any], stratum_of_file: str) -> list[str]:
    """WO 2.4: every image part carries inline base64 PNG data (remote, file and other references are refused),
    and each task in the vision file has exactly one image part."""
    messages = rec.get("messages")
    if not isinstance(messages, list):
        return []
    parts = [
        part
        for message in messages
        if isinstance(message, dict) and isinstance(message.get("content"), list)
        for part in message["content"]
        if isinstance(part, dict) and part.get("type") in IMAGE_PART_TYPES
    ]
    errors: list[str] = []
    for n, part in enumerate(parts):
        url = _image_url(part)
        if not (isinstance(url, str) and url.startswith(IMAGE_PREFIX)):
            errors.append(f"{where}: image part {n} must be an inline data:image/png;base64 URL; remote and file URLs are refused")
            continue
        try:
            data = base64.b64decode(url[len(IMAGE_PREFIX):], validate=True)
        except (binascii.Error, ValueError):
            data = b""
        if not data.startswith(PNG_SIGNATURE):
            errors.append(f"{where}: image part {n} is not base64-encoded PNG data")
    if stratum_of_file == "vision" and len(parts) != 1:
        errors.append(f"{where}: a vision task needs exactly one image part, not {len(parts)}")
    return errors


def _size_class_errors(where: str, rec: dict[str, Any], stratum_of_file: str) -> list[str]:
    """WO 2.5: ``input_size_class`` names one of the four classes; every task in the long_context file has one,
    and its budget's ``max_input_tokens`` is that class's ceiling."""
    if "input_size_class" not in rec:
        return [f"{where}: a long_context task needs an input_size_class"] if stratum_of_file == "long_context" else []
    size_class = rec["input_size_class"]
    if not isinstance(size_class, str) or size_class not in SIZE_CLASSES:
        return [f"{where}: input_size_class must be one of {', '.join(SIZE_CLASSES)}, not {size_class!r}"]
    budget = rec.get("budget")
    ceiling = SIZE_CLASSES[size_class]
    if isinstance(budget, dict) and budget.get("max_input_tokens") != ceiling:
        return [f"{where}: budget max_input_tokens must be the {size_class} class ceiling {ceiling}"]
    return []


def _research_scorer_errors(where: str, rec: dict[str, Any], stratum_of_file: str) -> list[str]:
    """WO 2.6 (review): in the research file, ``expected`` must be the ``json_schema`` scorer on an object of exactly
    two string properties, ``answer`` and ``source_id``, both required, with ``additionalProperties`` false; and
    its ``checks`` must compare exactly those two keys, each a string."""
    if stratum_of_file != "research" or "expected" not in rec:
        return []
    expected = rec["expected"]
    kind = expected.get("type") if isinstance(expected, dict) else None
    if kind != "json_schema":
        return [f"{where}: a research task must use the json_schema scorer, not {kind!r}"]
    errors = []
    schema = expected.get("schema")
    schema = schema if isinstance(schema, dict) else {}
    if schema.get("type") != "object" or schema.get("properties") != RESEARCH_SCHEMA["properties"]:
        errors.append(f"{where}: a research schema must be an object with only the string properties answer and source_id")
    required = schema.get("required")
    if not (isinstance(required, list) and len(required) == len(RESEARCH_KEYS) and set(required) == set(RESEARCH_KEYS)):
        errors.append(f"{where}: a research schema must require both answer and source_id")
    if schema.get("additionalProperties") is not False:
        errors.append(f"{where}: a research schema must set additionalProperties to false")
    if set(schema) - set(RESEARCH_SCHEMA):
        errors.append(f"{where}: a research schema has keys beyond type, properties, required and additionalProperties")
    checks = expected.get("checks")
    if not (isinstance(checks, dict) and set(checks) == set(RESEARCH_KEYS) and all(isinstance(v, str) for v in checks.values())):
        errors.append(f"{where}: a research task must check exactly answer and source_id, each a string")
    return errors


def _answerable_errors(where: str, rec: dict[str, Any], stratum_of_file: str) -> list[str]:
    """WO 2.6: ``answerable`` is required in the research file and must be a real boolean wherever it appears;
    false needs the exact abstention pair as the gold checks, true needs gold that is not that pair."""
    if "answerable" not in rec:
        return [f"{where}: a research task needs a boolean answerable"] if stratum_of_file == "research" else []
    answerable = rec["answerable"]
    if not isinstance(answerable, bool):
        return [f"{where}: answerable must be true or false, not {answerable!r}"]
    expected = rec.get("expected")
    checks = expected.get("checks") if isinstance(expected, dict) else None
    if not answerable and checks != ABSTAIN:
        return [f"{where}: an unanswerable task's gold must be exactly the abstention pair UNANSWERABLE/NONE"]
    if answerable:
        ok = (isinstance(checks, dict) and _nonempty_str(checks.get("answer")) and _nonempty_str(checks.get("source_id"))
              and checks.get("answer") != ABSTAIN["answer"] and checks.get("source_id") != ABSTAIN["source_id"])  # fmt: skip
        if not ok:
            return [f"{where}: an answerable task needs a gold answer and source id, not the abstention pair"]
    return []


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
    # WO 2.4: a task in the vision file carries exactly one inline PNG part, so this fixture stays a valid task.
    test["messages"] = [{"role": "user", "content": [{"type": "text", "text": test["messages"][0]["content"]}, _image(PNG_URL)]}]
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
        ({}, ["budget lacks an output allowance: max_output_tokens or its alias max_tokens"]),
        ({"max_input_tokens": 100}, ["budget lacks an output allowance: max_output_tokens or its alias max_tokens"]),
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
    other = {**other, "id": chat["id"], "stratum": "research", "category": "research", "answerable": True,
             "expected": {"type": "json_schema", "schema": RESEARCH_SCHEMA, "checks": {"answer": "pineapple", "source_id": "S1"}}}  # fmt: skip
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


# ---------------------------------------------------------------------------------------------------- tools and follow_up (WO 2.3)

CT = "suite2-coding_with_tools.jsonl:1"
READ_TOOL = {
    "type": "function",
    "function": {
        "name": "read_file",
        "description": "Read a file",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False},
    },
}


def _tool_task(**overrides: Any) -> dict[str, Any]:
    task = _task(
        id="s2-ct-read-01",
        stratum="coding_with_tools",
        template_family="ct-read",
        category="agent",
        tools=[copy.deepcopy(READ_TOOL)],
        expected={"type": "tool_call", "name": "read_file", "args_contains": {"path": "README"}},
        follow_up={"tool_result": "one\ntwo", "expected": {"type": "number", "value": 2}},
    )
    task.update(overrides)
    return task


def _ct(task: dict[str, Any]) -> list[str]:
    return validate_files({"suite2-coding_with_tools.jsonl": _jsonl(task)})


def test_a_valid_two_turn_tool_task_and_a_single_tool_call_are_accepted() -> None:
    single = _tool_task(id="s2-ct-read-02")
    del single["follow_up"]
    assert validate_files({"suite2-coding_with_tools.jsonl": _jsonl(_tool_task(), single)}) == []


@pytest.mark.parametrize(
    ("follow_up", "message"),
    [
        ("two", "follow_up must be an object with exactly tool_result and expected"),
        ({"tool_result": "x"}, "follow_up must be an object with exactly tool_result and expected"),
        ({"tool_result": "x", "expected": {"type": "number", "value": 1}, "tool_call_id": "call_1"},
         "follow_up must be an object with exactly tool_result and expected"),
        ({"tool_result": "", "expected": {"type": "number", "value": 1}}, "follow_up tool_result must be a non-empty string"),
        ({"tool_result": ["x"], "expected": {"type": "number", "value": 1}}, "follow_up tool_result must be a non-empty string"),
        ({"tool_result": "x", "expected": {"type": "code_exec"}}, "follow_up scorer must be one of contains, contains_any, number, not 'code_exec'"),
        ({"tool_result": "x", "expected": {"type": "tool_call"}}, "follow_up scorer must be one of contains, contains_any, number, not 'tool_call'"),
        ({"tool_result": "x", "expected": "number"}, "follow_up scorer must be one of contains, contains_any, number, not None"),
    ],
)  # fmt: skip
def test_a_malformed_follow_up_is_refused(follow_up: Any, message: str) -> None:
    assert _ct(_tool_task(follow_up=follow_up)) == [f"{CT}: {message}"]


def test_a_follow_up_without_a_tool_call_task_with_tools_is_refused() -> None:
    no_tools = _tool_task()
    del no_tools["tools"]
    assert _ct(no_tools) == [f"{CT}: follow_up needs a tool_call task with tools"]
    assert _ct(_tool_task(expected={"type": "nonempty"})) == [f"{CT}: follow_up needs a tool_call task with tools"]


@pytest.mark.parametrize(
    ("tools", "message"),
    [
        ([], "tools must be a non-empty list of function tools"),
        ("read_file", "tools must be a non-empty list of function tools"),
        ([{"type": "web_search"}], "tool 0 must be a function tool with a non-empty name"),
        ([{"type": "function", "function": {"name": ""}}], "tool 0 must be a function tool with a non-empty name"),
    ],
)
def test_a_malformed_tool_list_is_refused(tools: Any, message: str) -> None:
    assert _ct(_tool_task(tools=tools)) == [f"{CT}: {message}"]


@pytest.mark.parametrize(
    "parameters",
    [
        {"type": "object", "properties": {"path": {"type": "string", "pattern": "^R"}}, "required": ["path"]},
        {"type": "object", "properties": {"path": {"type": "string", "enum": ["a"]}}, "required": ["path"]},
        {"type": "object", "properties": {"path": {"type": "uri"}}, "required": ["path"]},
        {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path", "mode"]},
        {"type": "array", "items": {"type": "string"}},
        None,
    ],
)
def test_tool_parameters_outside_the_scorer_schema_check_are_refused(parameters: Any) -> None:
    tool = copy.deepcopy(READ_TOOL)
    tool["function"]["parameters"] = parameters
    assert _ct(_tool_task(tools=[tool])) == [f"{CT}: tool 'read_file' parameters must be an object schema using only supported keywords"]


def test_a_tool_call_naming_an_undeclared_tool_or_a_non_required_argument_is_refused() -> None:
    assert _ct(_tool_task(expected={"type": "tool_call", "name": "bash"})) == [
        f"{CT}: tool_call names 'bash', which is not one of the task's tools"
    ]
    assert _ct(_tool_task(expected={"type": "tool_call", "name": "read_file", "args_contains": {"mode": "r"}})) == [
        f"{CT}: args_contains key 'mode' is not a required parameter of read_file"
    ]


# ---------------------------------------------------------------------------------------------------- images (WO 2.4)

VI = "suite2-vision.jsonl:1"


def _png() -> bytes:
    """A 1x1 white palette PNG built with the standard library."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 3, 0, 0, 0)) + chunk(b"PLTE", b"\xff\xff\xff")
            + chunk(b"IDAT", zlib.compress(b"\x00\x00", 0)) + chunk(b"IEND", b""))  # fmt: skip


PNG_URL = IMAGE_PREFIX + base64.b64encode(_png()).decode("ascii")


def _image(url: Any) -> dict[str, Any]:
    return {"type": "image_url", "image_url": {"url": url}}


def _vision_task(*images: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    content = [{"type": "text", "text": "What colour is the block? Reply with one word only."}, *images]
    task = _task(id="s2-vi-block-01", stratum="vision", template_family="vi-block", category="document_vision",
                 messages=[{"role": "user", "content": content}], expected={"type": "contains", "value": "white"})  # fmt: skip
    task.update(overrides)
    return task


def _vi(task: dict[str, Any]) -> list[str]:
    return validate_files({"suite2-vision.jsonl": _jsonl(task)})


def test_a_vision_task_with_one_inline_png_part_is_accepted() -> None:
    assert _vi(_vision_task(_image(PNG_URL))) == []


def test_a_vision_task_needs_exactly_one_image_part() -> None:
    assert _vi(_vision_task()) == [f"{VI}: a vision task needs exactly one image part, not 0"]
    assert _vi(_vision_task(_image(PNG_URL), _image(PNG_URL))) == [f"{VI}: a vision task needs exactly one image part, not 2"]
    assert _vi(_vision_task(messages=[{"role": "user", "content": "What colour is the block?"}])) == [
        f"{VI}: a vision task needs exactly one image part, not 0"
    ]


@pytest.mark.parametrize(
    "url",
    [
        "https://images.example.com/block.png",
        "http://169.254.169.254/latest/meta-data",
        "file:///etc/passwd",
        "//images.example.com/block.png",
        "data:image/jpeg;base64," + base64.b64encode(_png()).decode("ascii"),
        "data:image/png," + "x",
        "",
        None,
    ],
)
def test_remote_file_and_other_image_references_are_refused(url: Any) -> None:
    assert _vi(_vision_task(_image(url))) == [
        f"{VI}: image part 0 must be an inline data:image/png;base64 URL; remote and file URLs are refused"
    ]


@pytest.mark.parametrize("payload", ["not base64!", base64.b64encode(b"GIF89a....").decode("ascii")])
def test_an_image_part_that_is_not_base64_png_data_is_refused(payload: str) -> None:
    assert _vi(_vision_task(_image(IMAGE_PREFIX + payload))) == [f"{VI}: image part 0 is not base64-encoded PNG data"]


def test_image_parts_of_other_types_and_in_other_strata_are_checked_too() -> None:
    remote = {"type": "input_image", "image_url": "https://images.example.com/block.png"}
    assert _vi(_vision_task(remote)) == [
        f"{VI}: image part 0 must be an inline data:image/png;base64 URL; remote and file URLs are refused"
    ]
    chat = _task(messages=[{"role": "user", "content": [{"type": "text", "text": "Hi"}, _image("https://example.com/a.png")]}])
    assert _one(chat) == [f"{W}: image part 0 must be an inline data:image/png;base64 URL; remote and file URLs are refused"]


# ---------------------------------------------------------------------------------------------------- budgets and size classes (WO 2.5)

LC = "suite2-long_context.jsonl:1"


def _lc_task(**overrides: Any) -> dict[str, Any]:
    task = _task(id="s2-lc-code-01", stratum="long_context", template_family="lc-code", category="rag",
                 budget={"max_tokens": 64, "max_input_tokens": 8192}, input_size_class="8k",
                 expected={"type": "contains", "value": "AB-1234"})  # fmt: skip
    task.update(overrides)
    return task


def _lc(task: dict[str, Any]) -> list[str]:
    return validate_files({"suite2-long_context.jsonl": _jsonl(task)})


@pytest.mark.parametrize("size_class", ["8k", "16k", "32k", "64k"])
def test_a_long_context_task_with_a_size_class_and_its_ceiling_is_accepted(size_class: str) -> None:
    budget = {"max_tokens": 64, "max_input_tokens": SIZE_CLASSES[size_class]}
    assert _lc(_lc_task(input_size_class=size_class, budget=budget)) == []


def test_max_tokens_is_an_exclusive_alias_of_max_output_tokens() -> None:
    assert _one(_task(budget={"max_tokens": 128})) == []
    assert _one(_task(budget={"max_tokens": 128, "max_output_tokens": 128})) == [
        f"{W}: budget holds both max_output_tokens and its alias max_tokens; use exactly one"
    ]
    assert _one(_task(budget={"max_tokens": 0})) == [f"{W}: budget max_tokens must be a positive integer"]
    assert _one(_task(budget={"max_input_tokens": 100})) == [f"{W}: budget lacks an output allowance: max_output_tokens or its alias max_tokens"]


def test_a_long_context_task_needs_a_known_size_class_with_its_ceiling() -> None:
    no_class = _lc_task()
    del no_class["input_size_class"]
    assert _lc(no_class) == [f"{LC}: a long_context task needs an input_size_class"]
    assert _lc(_lc_task(input_size_class="128k")) == [f"{LC}: input_size_class must be one of 8k, 16k, 32k, 64k, not '128k'"]
    assert _lc(_lc_task(input_size_class=8192)) == [f"{LC}: input_size_class must be one of 8k, 16k, 32k, 64k, not 8192"]
    assert _lc(_lc_task(budget={"max_tokens": 64, "max_input_tokens": 16384})) == [
        f"{LC}: budget max_input_tokens must be the 8k class ceiling 8192"
    ]
    assert _lc(_lc_task(budget={"max_tokens": 64})) == [f"{LC}: budget max_input_tokens must be the 8k class ceiling 8192"]


def test_a_size_class_outside_long_context_is_optional_but_still_checked() -> None:
    assert _one(_task()) == []
    assert _one(_task(input_size_class="huge")) == [f"{W}: input_size_class must be one of 8k, 16k, 32k, 64k, not 'huge'"]


# ---------------------------------------------------------------------------------------------------- real files


def _real_suite_files() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(FIXTURE_DIR.glob("suite2-*.jsonl"))}


def test_every_real_suite2_file_is_valid() -> None:
    assert validate_files(_real_suite_files()) == []


def test_the_real_suite2_counts_once_every_stratum_file_exists() -> None:
    """Enforced only when all six stratum files exist. Until then (five existed after WO 2.5) this check is NOT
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


# ---------------------------------------------------------------------------------------------------- research (WO 2.6)

RS = "suite2-research.jsonl:1"


def _rs_task(**overrides: Any) -> dict[str, Any]:
    task = _task(id="s2-rs-calib-01", stratum="research", template_family="rs-sample", category="rag", answerable=True,
                 expected={"type": "json_schema", "schema": RESEARCH_SCHEMA, "checks": {"answer": "RX-2065", "source_id": "S1"}})  # fmt: skip
    task.update(overrides)
    return task


def _rs(task: dict[str, Any]) -> list[str]:
    return validate_files({"suite2-research.jsonl": _jsonl(task)})


def test_research_tasks_with_a_consistent_answerable_marker_are_accepted() -> None:
    assert _rs(_rs_task()) == []
    abstain = {"type": "json_schema", "schema": RESEARCH_SCHEMA, "checks": dict(ABSTAIN)}
    assert _rs(_rs_task(answerable=False, expected=abstain)) == []


def test_a_research_task_without_a_real_boolean_answerable_is_refused() -> None:
    missing = _rs_task()
    del missing["answerable"]
    assert _rs(missing) == [f"{RS}: a research task needs a boolean answerable"]
    for value in ("true", 1, 0, None, "no"):
        assert _rs(_rs_task(answerable=value)) == [f"{RS}: answerable must be true or false, not {value!r}"], value
    assert _one(_task()) == [], "outside the research file the marker is optional"
    assert _one(_task(answerable="yes")) == [f"{W}: answerable must be true or false, not 'yes'"]


def test_the_answerable_marker_must_match_the_gold() -> None:
    unanswerable = f"{RS}: an unanswerable task's gold must be exactly the abstention pair UNANSWERABLE/NONE"
    answerable = f"{RS}: an answerable task needs a gold answer and source id, not the abstention pair"
    exp = lambda checks: {"type": "json_schema", "schema": RESEARCH_SCHEMA, "checks": checks}  # noqa: E731
    exactly = f"{RS}: a research task must check exactly answer and source_id, each a string"
    assert _rs(_rs_task(answerable=False)) == [unanswerable]
    assert _rs(_rs_task(answerable=False, expected=exp({"answer": "UNANSWERABLE", "source_id": "S1"}))) == [unanswerable]
    assert _rs(_rs_task(answerable=False, expected=exp({**ABSTAIN, "note": "x"}))) == [exactly, unanswerable]
    assert _rs(_rs_task(answerable=True, expected=exp(dict(ABSTAIN)))) == [answerable]
    assert _rs(_rs_task(answerable=True, expected=exp({"answer": "UNANSWERABLE", "source_id": "S2"}))) == [answerable]
    assert _rs(_rs_task(answerable=True, expected=exp({"answer": "RX-2065", "source_id": "NONE"}))) == [answerable]
    assert _rs(_rs_task(answerable=True, expected=exp({"answer": ""}))) == [exactly, answerable]


SCORER_MSG = {
    "scorer": f"{RS}: a research task must use the json_schema scorer, not 'contains'",
    "shape": f"{RS}: a research schema must be an object with only the string properties answer and source_id",
    "required": f"{RS}: a research schema must require both answer and source_id",
    "additional": f"{RS}: a research schema must set additionalProperties to false",
    "keys": f"{RS}: a research schema has keys beyond type, properties, required and additionalProperties",
    "checks": f"{RS}: a research task must check exactly answer and source_id, each a string",
}


def _rs_expected(schema: Any = None, checks: Any = None) -> dict[str, Any]:
    schema = copy.deepcopy(RESEARCH_SCHEMA) if schema is None else schema
    return {"type": "json_schema", "schema": schema, "checks": {"answer": "RX-2065", "source_id": "S1"} if checks is None else checks}


def _schema(**changes: Any) -> dict[str, Any]:
    schema = copy.deepcopy(RESEARCH_SCHEMA)
    for k, v in changes.items():
        if v is _DROP:
            del schema[k]
        else:
            schema[k] = v
    return schema


_DROP = object()


def test_a_research_task_with_another_scorer_is_refused() -> None:
    contains = {"type": "contains", "value": "RX-2065"}
    assert _rs(_rs_task(expected=contains)) == [
        SCORER_MSG["scorer"], f"{RS}: an answerable task needs a gold answer and source id, not the abstention pair"
    ]
    for kind in ("number", "contains_any", "nonempty", "tool_call", "code_exec"):
        errors = _rs(_rs_task(expected={"type": kind, "value": 1}))
        assert errors[0] == f"{RS}: a research task must use the json_schema scorer, not {kind!r}", kind
    assert _one(_task(expected={"type": "contains", "value": "x"})) == [], "other strata keep their own scorers"


def test_a_research_task_whose_checks_are_not_exactly_answer_and_source_id_is_refused() -> None:
    no_source = _rs(_rs_task(expected=_rs_expected(checks={"answer": "RX-2065"})))
    assert no_source == [SCORER_MSG["checks"], f"{RS}: an answerable task needs a gold answer and source id, not the abstention pair"]
    assert _rs(_rs_task(expected=_rs_expected(checks={"answer": "RX-2065", "source_id": "S1", "note": "x"}))) == [SCORER_MSG["checks"]]
    assert _rs(_rs_task(expected=_rs_expected(checks={"answer": "RX-2065", "source_id": ["S1", "S2"]}))) == [
        SCORER_MSG["checks"], f"{RS}: an answerable task needs a gold answer and source id, not the abstention pair"
    ]
    no_checks = _rs_task(expected={"type": "json_schema", "schema": copy.deepcopy(RESEARCH_SCHEMA)})
    assert SCORER_MSG["checks"] in _rs(no_checks)


@pytest.mark.parametrize(
    ("schema", "messages"),
    [
        (_schema(properties={"answer": {"type": "string"}, "source_id": {"type": "integer"}}), ["shape"]),  # wrong property type
        (_schema(properties={"answer": {"type": "string"}}, required=["answer"]), ["shape", "required"]),  # source dropped
        (_schema(properties={"answer": {"type": "string"}, "source_id": {"type": "string"}, "note": {"type": "string"}}), ["shape"]),
        (_schema(type="array"), ["shape"]),
        (_schema(required=["answer"]), ["required"]),  # missing required key
        (_schema(required=_DROP), ["required"]),
        (_schema(required=["answer", "source_id", "source_id"]), ["required"]),
        (_schema(additionalProperties=True), ["additional"]),  # additionalProperties not false
        (_schema(additionalProperties=_DROP), ["additional"]),
        (_schema(additionalProperties=0), ["additional"]),
        (_schema(items={"type": "string"}), ["keys"]),
        ({"type": "object"}, ["shape", "required", "additional"]),  # the weak schema the review named
        ("object", ["shape", "required", "additional"]),
    ],
)
def test_a_research_schema_other_than_the_declared_two_string_object_is_refused(schema: Any, messages: list[str]) -> None:
    assert _rs(_rs_task(expected=_rs_expected(schema=schema))) == [SCORER_MSG[m] for m in messages]


def test_the_declared_research_schema_is_accepted_in_any_required_order_and_is_the_one_every_fixture_task_uses() -> None:
    assert _rs(_rs_task(expected=_rs_expected(schema=_schema(required=["source_id", "answer"])))) == []
    rows = [json.loads(line) for line in (FIXTURE_DIR / "suite2-research.jsonl").read_text(encoding="utf-8").splitlines()]
    assert all(r["expected"]["type"] == "json_schema" and r["expected"]["schema"] == RESEARCH_SCHEMA for r in rows)


def test_a_corrupt_copy_of_the_research_file_with_weak_scoring_is_refused_and_the_fixture_is_unchanged(tmp_path: Path) -> None:
    real = FIXTURE_DIR / "suite2-research.jsonl"
    before = real.read_bytes()
    records = [json.loads(line) for line in before.decode("utf-8").splitlines()]
    records[0]["expected"] = {"type": "contains", "value": records[0]["expected"]["checks"]["answer"]}
    del records[1]["expected"]["checks"]["source_id"]
    records[2]["expected"]["schema"]["additionalProperties"] = True
    copy_path = tmp_path / "suite2-research.jsonl"
    copy_path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    errors = validate_files({copy_path.name: copy_path.read_text(encoding="utf-8")})
    assert "suite2-research.jsonl:1: a research task must use the json_schema scorer, not 'contains'" in errors
    assert "suite2-research.jsonl:2: a research task must check exactly answer and source_id, each a string" in errors
    assert errors[-1] == "suite2-research.jsonl:3: a research schema must set additionalProperties to false"
    assert {e.split(":")[1] for e in errors} == {"1", "2", "3"}
    assert real.read_bytes() == before and validate_files(_real_suite_files()) == []


def test_a_corrupt_copy_of_the_research_file_is_refused_and_the_fixture_is_unchanged(tmp_path: Path) -> None:
    real = FIXTURE_DIR / "suite2-research.jsonl"
    before = real.read_bytes()
    copy_path = tmp_path / "suite2-research.jsonl"
    copy_path.write_bytes(before)
    records = [json.loads(line) for line in copy_path.read_text(encoding="utf-8").splitlines()]
    first_true = next(i for i, r in enumerate(records) if r["answerable"])
    first_false = next(i for i, r in enumerate(records) if not r["answerable"])
    del records[first_true]["answerable"]
    records[first_false]["answerable"] = True  # an abstention pair marked answerable
    second_true = next(i for i, r in enumerate(records) if r.get("answerable") is True and i != first_false)
    records[second_true]["answerable"] = "yes"
    copy_path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    errors = validate_files({copy_path.name: copy_path.read_text(encoding="utf-8")})
    assert errors == sorted(
        [
            f"suite2-research.jsonl:{first_true + 1}: a research task needs a boolean answerable",
            f"suite2-research.jsonl:{first_false + 1}: an answerable task needs a gold answer and source id, not the abstention pair",
            f"suite2-research.jsonl:{second_true + 1}: answerable must be true or false, not 'yes'",
        ],
        key=lambda e: int(e.split(":")[1]),
    )
    assert real.read_bytes() == before and validate_files(_real_suite_files()) == []


def test_the_research_file_has_eight_answerable_and_two_unanswerable_tasks_per_family() -> None:
    records, _ = parse_lines("suite2-research.jsonl", (FIXTURE_DIR / "suite2-research.jsonl").read_text(encoding="utf-8"))
    tasks = [r for _, r in records]
    per_family: dict[str, list[bool]] = {}
    for t in tasks:
        per_family.setdefault(t["template_family"], []).append(t["answerable"])
    assert len(per_family) == 6
    for family, marks in per_family.items():
        assert (marks.count(True), marks.count(False)) == (8, 2), family
    assert sum(t["answerable"] for t in tasks) == 48 and sum(not t["answerable"] for t in tasks) == 12
    for split in SPLITS:
        marks = [t["answerable"] for t in tasks if t["split"] == split]
        assert (marks.count(True), marks.count(False)) == (24, 6), split


def test_all_six_stratum_files_exist_and_meet_the_count_rule() -> None:
    files = _real_suite_files()
    assert {file_stratum(name) for name in files} == set(STRATA)
    counts = {file_stratum(name): len(parse_lines(name, text)[0]) for name, text in files.items()}
    assert counts == {s: 60 for s in STRATA} and count_errors(counts) == []  # type: ignore[arg-type]
