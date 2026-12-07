"""Generate the suite 2 evaluation task files (docs/evaluation-suite2.md).

    python scripts/gen_suite2.py            # write the files, print their SHA-256
    python scripts/gen_suite2.py --check    # regenerate in memory and compare; writes nothing

The templates and word lists are in this script. Every family draws from its own ``random.Random`` seeded
with ``"<seed>:<family>"``, so the output is byte-stable for a given seed and adding a family does not move
another. Each line is ``json.dumps(task, sort_keys=True, ensure_ascii=False)`` and ``"\\n"``, UTF-8, in a
fixed id order. All content is original and synthetic (Apache-2.0): names are invented combinations and email
addresses use the reserved example.org and example.com domains only.

Strata generated so far: ``general_chat`` and ``strict_json`` (WO 2.2), ``coding_with_tools`` (WO 2.3), ``vision``
(WO 2.4), ``long_context`` (WO 2.5), ``research`` (WO 2.6). Standard library only, except that the vision images are drawn with Pillow (the ``dev`` extra, imported
only when the vision files are built). Pillow draws only axis-aligned rectangles and a fixed 5x7 glyph table in a
fixed palette; the PNG bytes come from the standard-library encoder below, never from Pillow's PNG writer, so they
do not depend on the Pillow or zlib build. Nothing is fetched, nothing is read from outside this repository and no
model is called.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import random
import struct
import sys
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "src" / "modelsaar" / "evaluation" / "fixtures"
DEFAULT_SEED = 20261207
PER_FAMILY = 10

GENERAL_CHAT_BUDGET = {"max_output_tokens": 128}
STRICT_JSON_BUDGET = {"max_output_tokens": 256}
CODING_WITH_TOOLS_BUDGET = {"max_output_tokens": 512}
VISION_BUDGET = {"max_output_tokens": 64}
LONG_CONTEXT_MAX_TOKENS = 64  # declared output allowance (budget.max_tokens); the harness does not apply it
RESEARCH_BUDGET = {"max_output_tokens": 64}

Task = dict[str, Any]


def _user(text: str) -> list[dict[str, str]]:
    return [{"role": "user", "content": text}]


def _base(stratum: str, prefix: str, family: str, split: str, number: int, category: str, budget: dict[str, int]) -> Task:
    return {
        "id": f"s2-{prefix}-{family.split('-', 1)[1]}-{number:02d}",
        "stratum": stratum,
        "template_family": family,
        "split": split,
        "category": category,
        "budget": dict(budget),
    }


# ---------------------------------------------------------------------------------------------- general_chat

ECHO_WORDS = ["lantern", "marigold", "saxophone", "glacier", "pumpernickel", "origami", "tangerine", "cobblestone",
              "harmonica", "quicksilver"]  # fmt: skip
CAPITALS = [("France", "Paris"), ("Japan", "Tokyo"), ("Kenya", "Nairobi"), ("Canada", "Ottawa"), ("Peru", "Lima"),
            ("Norway", "Oslo"), ("Egypt", "Cairo"), ("Australia", "Canberra"), ("Argentina", "Buenos Aires"),
            ("Vietnam", "Hanoi")]  # fmt: skip
FRUITS = ["apple", "pear", "plum", "cherry", "mango", "grape", "lemon", "lime", "peach", "apricot", "banana", "kiwi",
          "melon", "fig", "guava", "papaya"]  # fmt: skip
PLURALS = [("mouse", ["mice"]), ("child", ["children"]), ("goose", ["geese"]), ("tooth", ["teeth"]), ("foot", ["feet"]),
           ("person", ["people", "persons"]), ("cactus", ["cacti", "cactuses"]), ("ox", ["oxen"]),
           ("knife", ["knives"]), ("woman", ["women"])]  # fmt: skip
OPPOSITES = [("hot", ["cold", "cool"]), ("early", ["late"]), ("ancient", ["modern", "new"]), ("victory", ["defeat", "loss"]),
             ("generous", ["stingy", "selfish", "mean"]), ("expand", ["contract", "shrink"]),
             ("accept", ["reject", "refuse", "decline"]), ("visible", ["invisible", "hidden"]),
             ("arrive", ["depart", "leave"]), ("increase", ["decrease", "reduce"])]  # fmt: skip
SENTENCE_WORDS = ["the", "quiet", "river", "carried", "a", "small", "boat", "past", "old", "stone", "bridge", "under",
                  "grey", "morning", "light", "while", "birds", "sang", "softly", "above"]  # fmt: skip


def _chat(family: str, split: str, number: int, prompt: str, expected: dict[str, Any]) -> Task:
    task = _base("general_chat", "gc", family, split, number, "conversation", GENERAL_CHAT_BUDGET)
    task["messages"] = _user(prompt)
    task["expected"] = expected
    return task


def gc_echo_word(rng: random.Random) -> list[Task]:
    words = ECHO_WORDS[:]
    rng.shuffle(words)
    return [_chat("gc-echo-word", "calib", i, f"Reply with exactly the word: {w}", {"type": "contains", "value": w})
            for i, w in enumerate(words, 1)]  # fmt: skip


def gc_capital(rng: random.Random) -> list[Task]:
    pairs = CAPITALS[:]
    rng.shuffle(pairs)
    return [
        _chat("gc-capital", "calib", i, f"What is the capital city of {country}? Answer with the city name only.",
              {"type": "contains", "value": city})
        for i, (country, city) in enumerate(pairs, 1)
    ]  # fmt: skip


def gc_list_count(rng: random.Random) -> list[Task]:
    sizes = list(range(3, 3 + PER_FAMILY))
    rng.shuffle(sizes)
    tasks = []
    for i, n in enumerate(sizes, 1):
        items = ", ".join(rng.sample(FRUITS, n))
        tasks.append(_chat("gc-list-count", "calib", i, f"How many items are in this list: {items}? Answer with a number.",
                           {"type": "number", "value": n}))  # fmt: skip
    return tasks


def gc_plural(rng: random.Random) -> list[Task]:
    nouns = PLURALS[:]
    rng.shuffle(nouns)
    return [
        _chat("gc-plural", "test", i, f"What is the plural of the English noun '{noun}'? Answer with one word.",
              {"type": "contains_any", "value": forms})
        for i, (noun, forms) in enumerate(nouns, 1)
    ]  # fmt: skip


def gc_opposite(rng: random.Random) -> list[Task]:
    words = OPPOSITES[:]
    rng.shuffle(words)
    return [
        _chat("gc-opposite", "test", i, f"Give the opposite of the word '{word}'. Answer with one word.",
              {"type": "contains_any", "value": answers})
        for i, (word, answers) in enumerate(words, 1)
    ]  # fmt: skip


def gc_word_count(rng: random.Random) -> list[Task]:
    sizes = list(range(4, 4 + PER_FAMILY))
    rng.shuffle(sizes)
    tasks = []
    for i, n in enumerate(sizes, 1):
        words = [rng.choice(SENTENCE_WORDS) for _ in range(n)]
        sentence = " ".join(words).capitalize() + "."
        tasks.append(_chat("gc-word-count", "test", i, f"How many words are in the sentence: '{sentence}'? Answer with a number.",
                           {"type": "number", "value": n}))  # fmt: skip
    return tasks


# ---------------------------------------------------------------------------------------------- strict_json

FIRST_NAMES = ["Asha", "Bruno", "Chiara", "Dmitri", "Elena", "Farid", "Greta", "Hiro", "Ines", "Jonas", "Kemi", "Luca"]
LAST_NAMES = ["Okafor", "Lindqvist", "Moreau", "Tanaka", "Castillo", "Novak", "Haddad", "Brennan", "Iyer", "Kowalski"]
EMAIL_DOMAINS = ["example.org", "example.com"]
ORDER_ITEMS = ["notebook", "stapler", "desk lamp", "USB cable", "coffee mug", "umbrella", "backpack", "water bottle",
               "headphones", "wall calendar"]  # fmt: skip
EVENT_TITLES = ["Board meeting", "Science fair", "Book launch", "Charity run", "Jazz evening", "Product demo",
                "Garden tour", "Chess final", "Film screening", "Coding workshop"]  # fmt: skip
EVENT_CITIES = ["Lisbon", "Nairobi", "Montreal", "Osaka", "Valparaiso", "Tallinn", "Hobart", "Accra", "Leipzig", "Cusco"]
INSTRUMENTS = [("bathroom scale", "kg"), ("ruler", "cm"), ("tyre gauge", "psi"), ("barometer", "kPa"),
               ("measuring jug", "mL"), ("voltmeter", "V"), ("ammeter", "A"), ("tachometer", "rpm"),
               ("sound meter", "dB"), ("light meter", "lux")]  # fmt: skip
COLOURS = ["red", "blue", "green", "yellow", "purple", "black", "white", "pink", "brown", "silver", "teal", "golden"]
COLOUR_NOUNS = ["kite", "scarf", "door", "bicycle", "teapot", "umbrella", "notebook", "balloon"]


def _object(properties: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def _strict(family: str, split: str, number: int, prompt: str, schema: dict[str, Any], checks: dict[str, Any]) -> Task:
    # Every extracted property is checked: the scorer verifies schema shape plus `checks` only.
    if set(checks) != set(schema["required"]):
        raise ValueError(f"{family}: checks must cover every required property")
    task = _base("strict_json", "sj", family, split, number, "extraction", STRICT_JSON_BUDGET)
    task["messages"] = _user(prompt)
    task["response_format"] = {
        "type": "json_schema",
        "json_schema": {"name": family.replace("-", "_"), "strict": True, "schema": schema},
    }
    task["expected"] = {"type": "json_schema", "schema": json.loads(json.dumps(schema)), "checks": checks}
    return task


def _price(rng: random.Random) -> float:
    return rng.randint(1, 80) * 0.25  # multiples of 0.25 are exact binary floats


def sj_contact(rng: random.Random) -> list[Task]:
    schema = _object({"name": {"type": "string"}, "email": {"type": "string"}, "age": {"type": "integer"}})
    names = [(f, la) for f in FIRST_NAMES for la in LAST_NAMES]
    tasks = []
    for i, (first, last) in enumerate(rng.sample(names, PER_FAMILY), 1):
        age = rng.randint(19, 79)
        email = f"{first.lower()}.{last.lower()}@{EMAIL_DOMAINS[i % 2]}"
        tasks.append(_strict("sj-contact", "calib", i, f"Extract the contact as JSON: '{first} {last}, age {age}, email {email}'",
                             schema, {"name": f"{first} {last}", "email": email, "age": age}))  # fmt: skip
    return tasks


def sj_order(rng: random.Random) -> list[Task]:
    schema = _object({"item": {"type": "string"}, "quantity": {"type": "integer"}, "unit_price": {"type": "number"}})
    items = ORDER_ITEMS[:]
    rng.shuffle(items)
    tasks = []
    for i, item in enumerate(items, 1):
        qty, price = rng.randint(2, 24), _price(rng)
        tasks.append(_strict("sj-order", "calib", i, f"Extract the order line as JSON: '{qty} x {item} at {price:.2f} each'",
                             schema, {"item": item, "quantity": qty, "unit_price": price}))  # fmt: skip
    return tasks


def sj_parity(rng: random.Random) -> list[Task]:
    schema = _object({"number": {"type": "integer"}, "even": {"type": "boolean"}})
    numbers = rng.sample(range(10, 10000), PER_FAMILY)
    return [
        _strict("sj-parity", "calib", i, f"Return JSON with the number {n} and whether it is even.", schema,
                {"number": n, "even": n % 2 == 0})
        for i, n in enumerate(numbers, 1)
    ]  # fmt: skip


def sj_event(rng: random.Random) -> list[Task]:
    schema = _object({"title": {"type": "string"}, "date": {"type": "string"}, "city": {"type": "string"}})
    titles, cities = EVENT_TITLES[:], EVENT_CITIES[:]
    rng.shuffle(titles)
    rng.shuffle(cities)
    tasks = []
    for i, (title, city) in enumerate(zip(titles, cities, strict=True), 1):
        date = f"2027-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        tasks.append(_strict("sj-event", "test", i, f"Extract the event as JSON: '{title} on {date} in {city}'",
                             schema, {"title": title, "date": date, "city": city}))  # fmt: skip
    return tasks


def sj_reading(rng: random.Random) -> list[Task]:
    schema = _object({"value": {"type": "number"}, "unit": {"type": "string"}})
    instruments = INSTRUMENTS[:]
    rng.shuffle(instruments)
    tasks = []
    for i, (thing, unit) in enumerate(instruments, 1):
        value = rng.randint(4, 4000) * 0.25
        tasks.append(_strict("sj-reading", "test", i, f"Extract the measurement as JSON: 'The {thing} read {value:g} {unit}.'",
                             schema, {"value": value, "unit": unit}))  # fmt: skip
    return tasks


def sj_colours(rng: random.Random) -> list[Task]:
    schema = _object({"colours": {"type": "array", "items": {"type": "string"}}, "count": {"type": "integer"}})
    tasks = []
    for i in range(1, PER_FAMILY + 1):
        k = 2 + (i - 1) % 4  # 2..5 colours
        colours, nouns = rng.sample(COLOURS, k), rng.sample(COLOUR_NOUNS, k)
        parts = [f"a {c} {n}" for c, n in zip(colours, nouns, strict=True)]
        sentence = "I saw " + ", ".join(parts[:-1]) + f" and {parts[-1]}."
        tasks.append(_strict("sj-colours", "test", i, f"Return JSON listing the colours named in: '{sentence}', with their count.",
                             schema, {"colours": colours, "count": k}))  # fmt: skip
    return tasks


# ---------------------------------------------------------------------------------------------- coding_with_tools
# Tool tasks (category ``agent``): single calls are scored with ``tool_call``. Two-turn tasks carry ``follow_up``:
# the harness sends turn 1, appends the actual tool call and a ``tool`` message with ``tool_result``, sends turn 2
# and scores it with ``follow_up.expected`` (docs/evaluation-suite2.md). Code tasks (category ``coding``) use
# ``code_exec``; their expected stdout is computed here from reference functions, never by running model code.


def _tool(name: str, description: str, properties: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": _object(properties)}}


BASH = _tool("bash", "Run a shell command in the workspace", {"command": {"type": "string"}})
READ_FILE = _tool("read_file", "Read a text file from the workspace", {"path": {"type": "string"}})
SEARCH_CODE = _tool("search_code", "Search the code base for a symbol", {"query": {"type": "string"}, "path": {"type": "string"}})

SHELL_ACTIONS = [("count the lines in notes.txt", "wc"), ("show the disk usage of the logs folder", "du"),
                 ("list the files in the build folder", "ls"), ("print the current working directory", "pwd"),
                 ("show the last 20 lines of app.log", "tail"), ("find every .csv file under the data folder", "find"),
                 ("pack the reports folder into reports.tar.gz", "tar"), ("show the five most recent git commits", "git log"),
                 ("search the src folder for the word TODO", "grep"), ("create a folder called archive", "mkdir")]  # fmt: skip
PROJECTS = ["harbour-maps", "tidepool", "lantern-api", "quill", "orchard-sync", "beacon-cli", "marmot", "saltmarsh",
            "kestrel-ui", "driftwood"]  # fmt: skip
SYMBOLS = ["parse_invoice", "RetryPolicy", "load_settings", "render_badge", "TokenBucket", "merge_ranges", "slugify_title",
           "CacheEntry", "flush_queue", "estimate_cost"]  # fmt: skip
PATTERNS = ["deprecated", "FIXME", "timeout", "legacy_mode", "retry_count", "feature_flag", "unsafe_cast", "print(",
            "sleep(", "hardcoded"]  # fmt: skip
LINE_WORDS = ["alpha", "bravo", "cedar", "delta", "ember", "fjord", "garnet", "heron", "indigo", "juniper", "kelp", "lumen"]
SOURCE_FILES = ["src/app.py", "src/cli.py", "src/models.py", "src/store.py", "src/views.py", "tests/test_app.py", "tests/test_cli.py"]


def _agent(family: str, split: str, number: int, prompt: str, tools: list[dict[str, Any]], expected: dict[str, Any]) -> Task:
    task = _base("coding_with_tools", "ct", family, split, number, "agent", CODING_WITH_TOOLS_BUDGET)
    task["messages"] = _user(prompt)
    task["tools"] = json.loads(json.dumps(tools))
    task["expected"] = expected
    return task


def ct_shell_call(rng: random.Random) -> list[Task]:
    actions = SHELL_ACTIONS[:]
    rng.shuffle(actions)
    return [
        _agent("ct-shell-call", "calib", i, f"Use the bash tool to {action}.", [BASH],
               {"type": "tool_call", "name": "bash", "args_contains": {"command": sub}})
        for i, (action, sub) in enumerate(actions, 1)
    ]  # fmt: skip


def ct_read_followup(rng: random.Random) -> list[Task]:
    projects = PROJECTS[:]
    rng.shuffle(projects)
    sizes = list(range(2, 2 + PER_FAMILY))
    rng.shuffle(sizes)
    tasks = []
    for i, (project, n) in enumerate(zip(projects, sizes, strict=True), 1):
        lines = [f"{k}. {rng.choice(LINE_WORDS)} section" for k in range(1, n + 1)]
        task = _agent("ct-read-followup", "calib", i,
                      f"Use the read_file tool to open README.md in the {project} project, then tell me how many lines it has. Answer with a number.",
                      [READ_FILE], {"type": "tool_call", "name": "read_file", "args_contains": {"path": "README"}})  # fmt: skip
        task["follow_up"] = {"tool_result": "\n".join(lines), "expected": {"type": "number", "value": n}}
        tasks.append(task)
    return tasks


def ct_search_call(rng: random.Random) -> list[Task]:
    symbols = SYMBOLS[:]
    rng.shuffle(symbols)
    return [
        _agent("ct-search-call", "test", i, f"Use the search_code tool to find where {symbol} is defined in the src folder.",
               [SEARCH_CODE], {"type": "tool_call", "name": "search_code", "args_contains": {"query": symbol}})
        for i, symbol in enumerate(symbols, 1)
    ]  # fmt: skip


def ct_grep_followup(rng: random.Random) -> list[Task]:
    patterns = PATTERNS[:]
    rng.shuffle(patterns)
    sizes = list(range(1, 1 + PER_FAMILY))
    rng.shuffle(sizes)
    tasks = []
    for i, (pattern, n) in enumerate(zip(patterns, sizes, strict=True), 1):
        hits = [f"{rng.choice(SOURCE_FILES)}:{rng.randint(1, 400)}: {pattern}" for _ in range(n)]
        task = _agent("ct-grep-followup", "test", i,
                      f"Use the bash tool to run git grep -n '{pattern}' in this repository, then tell me how many matching lines there are. Answer with a number.",
                      [BASH], {"type": "tool_call", "name": "bash", "args_contains": {"command": "git"}})  # fmt: skip
        task["follow_up"] = {"tool_result": "\n".join(hits), "expected": {"type": "number", "value": n}}
        tasks.append(task)
    return tasks


def _code(family: str, split: str, number: int, name: str, description: str, calls: list[str], outputs: list[Any]) -> Task:
    task = _base("coding_with_tools", "ct", family, split, number, "coding", CODING_WITH_TOOLS_BUDGET)
    task["messages"] = _user(f"Write a Python function `{name}` that {description}. Return only code in a ```python block.")
    task["expected"] = {
        "type": "code_exec",
        "harness": "\n".join(f"print({call})" for call in calls),
        "stdout": "\n".join(str(out) for out in outputs),
    }
    return task


# (name, description, reference function, argument generator); outputs are computed here, never by model code.
CODE_FUNCS: list[tuple[str, str, Callable[..., Any], Callable[[random.Random], tuple[Any, ...]]]] = [
    ("double_all", "takes a list of integers and returns a new list with every value doubled",
     lambda xs: [2 * x for x in xs], lambda r: ([r.randint(-9, 9) for _ in range(r.randint(2, 5))],)),
    ("count_vowels", "returns how many vowels (a, e, i, o, u, any case) a string contains",
     lambda s: sum(c in "aeiouAEIOU" for c in s), lambda r: (r.choice(["Harbour", "lantern", "QUEUE", "rhythm", "Ocean blue"]),)),
    ("reverse_words", "returns the words of a sentence in reverse order, joined by single spaces",
     lambda s: " ".join(s.split()[::-1]), lambda r: (" ".join(r.sample(LINE_WORDS, r.randint(2, 4))),)),
    ("sum_digits", "returns the sum of the decimal digits of a non-negative integer",
     lambda n: sum(int(d) for d in str(n)), lambda r: (r.randint(0, 99999),)),
    ("is_even", "returns True when an integer is even and False otherwise",
     lambda n: n % 2 == 0, lambda r: (r.randint(-50, 50),)),
    ("max_gap", "returns the largest difference between two neighbouring values of a list of at least two integers",
     lambda xs: max(abs(b - a) for a, b in zip(xs, xs[1:], strict=False)), lambda r: ([r.randint(0, 30) for _ in range(r.randint(2, 6))],)),
    ("title_case", "returns a string with the first letter of every space-separated word in upper case and the rest in lower case",
     lambda s: " ".join(w[:1].upper() + w[1:].lower() for w in s.split(" ")), lambda r: (" ".join(r.sample(LINE_WORDS, r.randint(1, 3))),)),
    ("dedupe", "returns a list without repeated values, keeping the first occurrence of each in order",
     lambda xs: list(dict.fromkeys(xs)), lambda r: ([r.randint(1, 4) for _ in range(r.randint(3, 7))],)),
    ("clamp", "takes x, lo and hi and returns x limited to the range lo..hi",
     lambda x, lo, hi: max(lo, min(hi, x)), lambda r: (r.randint(-20, 20), -5, 5)),
    ("second_largest", "returns the second largest distinct value of a list with at least two distinct integers",
     lambda xs: sorted(set(xs))[-2], lambda r: (r.sample(range(0, 50), r.randint(2, 6)),)),
]  # fmt: skip
TRANSFORM_FUNCS: list[tuple[str, str, Callable[..., Any], Callable[[random.Random], tuple[Any, ...]]]] = [
    ("caesar_shift", "shifts every lower-case letter of a string forward by k places in the alphabet, wrapping from z to a, and leaves other characters unchanged",
     lambda s, k: "".join(chr((ord(c) - 97 + k) % 26 + 97) if "a" <= c <= "z" else c for c in s), lambda r: (r.choice(LINE_WORDS), r.randint(1, 25))),
    ("interleave", "takes two lists of equal length and returns one list alternating their items, starting with the first list",
     lambda a, b: [x for pair in zip(a, b, strict=True) for x in pair], lambda r: (lambda n: ([r.randint(0, 9) for _ in range(n)], [r.randint(10, 99) for _ in range(n)]))(r.randint(1, 4))),
    ("chunk", "splits a list into consecutive sublists of size n; the last sublist may be shorter",
     lambda xs, n: [xs[i:i + n] for i in range(0, len(xs), n)], lambda r: ([r.randint(0, 9) for _ in range(r.randint(1, 7))], r.randint(1, 3))),
    ("flatten", "takes a list of lists of integers and returns one list with all the integers in order",
     lambda xss: [x for xs in xss for x in xs], lambda r: ([[r.randint(0, 9) for _ in range(r.randint(0, 3))] for _ in range(r.randint(1, 4))],)),
    ("rotate_left", "returns a list rotated left by k positions (k may exceed the length; an empty list stays empty)",
     lambda xs, k: xs[k % len(xs):] + xs[:k % len(xs)] if xs else [], lambda r: ([r.randint(0, 9) for _ in range(r.randint(1, 6))], r.randint(0, 9))),
    ("pairwise_sums", "returns a list with the sum of every pair of neighbouring values of a list of integers",
     lambda xs: [a + b for a, b in zip(xs, xs[1:], strict=False)], lambda r: ([r.randint(-9, 9) for _ in range(r.randint(2, 6))],)),
    ("digits_to_words", "returns the English words for each digit of a non-negative integer, joined by hyphens (for example 405 gives four-zero-five)",
     lambda n: "-".join(["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"][int(d)] for d in str(n)), lambda r: (r.randint(0, 9999),)),
    ("snake_to_camel", "converts a snake_case identifier to camelCase (the first word stays lower case)",
     lambda s: s.split("_")[0] + "".join(w[:1].upper() + w[1:] for w in s.split("_")[1:]), lambda r: ("_".join(r.sample(LINE_WORDS, r.randint(1, 3))),)),
    ("count_upper", "returns how many upper-case letters a string contains",
     lambda s: sum(c.isupper() for c in s), lambda r: (r.choice(["HarbourMaps", "lantern", "ABC def", "Quill And Ink", "x"]),)),
    ("running_total", "returns the running totals of a list of integers",
     lambda xs: [sum(xs[: i + 1]) for i in range(len(xs))], lambda r: ([r.randint(-5, 9) for _ in range(r.randint(1, 6))],)),
]  # fmt: skip


def _code_family(family: str, split: str, funcs: list[Any], rng: random.Random) -> list[Task]:
    order = funcs[:]
    rng.shuffle(order)
    tasks = []
    for i, (name, description, ref, make_args) in enumerate(order, 1):
        cases = [make_args(rng) for _ in range(3)]
        calls = [f"{name}({', '.join(repr(a) for a in args)})" for args in cases]
        tasks.append(_code(family, split, i, name, description, calls, [ref(*json.loads(json.dumps(args))) for args in cases]))
    return tasks


def ct_code_func(rng: random.Random) -> list[Task]:
    return _code_family("ct-code-func", "calib", CODE_FUNCS, rng)


def ct_code_transform(rng: random.Random) -> list[Task]:
    return _code_family("ct-code-transform", "test", TRANSFORM_FUNCS, rng)


# ---------------------------------------------------------------------------------------------- vision

IMAGE_WIDTH, IMAGE_HEIGHT = 128, 64
# Fixed palette: index -> (name, RGB). Index 0 is the white background and index 1 the black ink of printed text.
PALETTE = (("white", (255, 255, 255)), ("black", (0, 0, 0)), ("red", (220, 30, 30)), ("green", (30, 160, 60)),
           ("blue", (30, 70, 210)), ("yellow", (240, 210, 20)), ("orange", (245, 130, 20)),
           ("purple", (130, 40, 170)))  # fmt: skip
COLOUR_INDEX = {name: i for i, (name, _) in enumerate(PALETTE)}
# Answer colours: no word is a substring of another, so the contains scorer cannot confuse two of them.
ANSWER_COLOURS = ("red", "green", "blue", "yellow", "orange", "purple", "black")
COLOUR_CHOICES = ", ".join(ANSWER_COLOURS)
# Printed tokens leave out characters that are easy to confuse (0/O, 1/I, 5/S, 2/Z, 8/B).
TOKEN_CHARS = "ACDEFGHJKLMNPQRTUVWXY34679"
LABEL_LETTERS = "ACDEFGHJKLMNPQRTUVWXY"
GLYPH_SCALE = 3  # each glyph cell is drawn as a 3x3 block: 15x21 pixels per character
GLYPH_GAP = 3
# A fixed 5x7 glyph table ("#" = ink). Original to this script; no font file is loaded.
GLYPHS: dict[str, tuple[str, ...]] = {
    "A": (".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "C": (".####", "#....", "#....", "#....", "#....", "#....", ".####"),
    "D": ("####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."),
    "E": ("#####", "#....", "#....", "####.", "#....", "#....", "#####"),
    "F": ("#####", "#....", "#....", "####.", "#....", "#....", "#...."),
    "G": (".####", "#....", "#....", "#..##", "#...#", "#...#", ".####"),
    "H": ("#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "J": ("..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."),
    "K": ("#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"),
    "L": ("#....", "#....", "#....", "#....", "#....", "#....", "#####"),
    "M": ("#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"),
    "N": ("#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"),
    "P": ("####.", "#...#", "#...#", "####.", "#....", "#....", "#...."),
    "Q": (".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"),
    "R": ("####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
    "T": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "U": ("#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "V": ("#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."),
    "W": ("#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"),
    "X": ("#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"),
    "Y": ("#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."),
    "0": (".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."),
    "1": ("..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "2": (".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"),
    "3": ("#####", "...#.", "..#..", "...#.", "....#", "#...#", ".###."),
    "4": ("...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."),
    "5": ("#####", "#....", "####.", "....#", "....#", "#...#", ".###."),
    "6": ("..##.", ".#...", "#....", "####.", "#...#", "#...#", ".###."),
    "7": ("#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."),
    "8": (".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."),
    "9": (".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."),
    " ": (".....", ".....", ".....", ".....", ".....", ".....", "....."),
}
# Count families: squares sit in a fixed 8x4 grid of 16-pixel cells, 10x10 pixels each, 3 pixels from the cell edge.
GRID_COLUMNS, GRID_ROWS, CELL, SQUARE, SQUARE_OFFSET = 8, 4, 16, 10, 3

Rect = tuple[int, int, int, int, int]  # x0, y0, x1, y1 (inclusive), palette index


def text_origin(text: str) -> tuple[int, int]:
    """Top-left pixel of a centred line of glyphs."""
    width = len(text) * 5 * GLYPH_SCALE + (len(text) - 1) * GLYPH_GAP
    return (IMAGE_WIDTH - width) // 2, (IMAGE_HEIGHT - 7 * GLYPH_SCALE) // 2


def _text_rects(text: str) -> list[Rect]:
    x0, y0 = text_origin(text)
    rects = []
    for k, ch in enumerate(text):
        left = x0 + k * (5 * GLYPH_SCALE + GLYPH_GAP)
        for row, bits in enumerate(GLYPHS[ch]):
            for col, bit in enumerate(bits):
                if bit == "#":
                    x, y = left + col * GLYPH_SCALE, y0 + row * GLYPH_SCALE
                    rects.append((x, y, x + GLYPH_SCALE - 1, y + GLYPH_SCALE - 1, COLOUR_INDEX["black"]))
    return rects


def _square_rect(cell: int, colour: str) -> Rect:
    x = (cell % GRID_COLUMNS) * CELL + SQUARE_OFFSET
    y = (cell // GRID_COLUMNS) * CELL + SQUARE_OFFSET
    return (x, y, x + SQUARE - 1, y + SQUARE - 1, COLOUR_INDEX[colour])


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def encode_png(pixels: bytes, width: int = IMAGE_WIDTH, height: int = IMAGE_HEIGHT) -> bytes:
    """An 8-bit palette PNG built with the standard library only: filter 0 on every row, one IHDR, PLTE, IDAT and
    IEND chunk, zlib level 0 (stored blocks, so the bytes depend only on the pixels), CRC32, no metadata."""
    assert len(pixels) == width * height
    raw = b"".join(b"\x00" + pixels[y * width:(y + 1) * width] for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 3, 0, 0, 0)
    plte = b"".join(bytes(rgb) for _, rgb in PALETTE)
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"PLTE", plte)
            + _png_chunk(b"IDAT", zlib.compress(raw, 0)) + _png_chunk(b"IEND", b""))  # fmt: skip


def render(rects: list[Rect]) -> bytes:
    """Draw the rectangles with Pillow on a white palette image and return its pixel indices."""
    from PIL import Image, ImageDraw  # the dev extra; only the vision builder needs it

    image = Image.new("P", (IMAGE_WIDTH, IMAGE_HEIGHT), COLOUR_INDEX["white"])
    image.putpalette([c for _, rgb in PALETTE for c in rgb])
    draw = ImageDraw.Draw(image)
    for x0, y0, x1, y1, index in rects:
        draw.rectangle((x0, y0, x1, y1), fill=index)
    return image.tobytes()


def _data_url(rects: list[Rect]) -> str:
    return "data:image/png;base64," + base64.b64encode(encode_png(render(rects))).decode("ascii")


def _vision(family: str, split: str, number: int, prompt: str, rects: list[Rect], expected: dict[str, Any]) -> Task:
    task = _base("vision", "vi", family, split, number, "document_vision", VISION_BUDGET)
    task["messages"] = [{"role": "user", "content": [{"type": "text", "text": prompt},
                                                     {"type": "image_url", "image_url": {"url": _data_url(rects)}}]}]  # fmt: skip
    task["expected"] = expected
    return task


def _counts(rng: random.Random) -> list[int]:
    counts = list(range(1, 10)) + [rng.randint(1, 9)]
    rng.shuffle(counts)
    return counts


def _distinct(rng: random.Random, make: Callable[[random.Random], Any]) -> list[Any]:
    """PER_FAMILY distinct draws from ``make``, in draw order."""
    seen: list[Any] = []
    while len(seen) < PER_FAMILY:
        item = make(rng)
        if item not in seen:
            seen.append(item)
    return seen


def vi_count_squares(rng: random.Random) -> list[Task]:
    tasks = []
    for i, n in enumerate(_counts(rng), 1):
        colour = rng.choice(ANSWER_COLOURS)
        cells = rng.sample(range(GRID_COLUMNS * GRID_ROWS), n)
        prompt = f"How many {colour} squares are in this image? Reply with the number in digits only."
        tasks.append(_vision("vi-count-squares", "calib", i, prompt, [_square_rect(c, colour) for c in cells],
                             {"type": "number", "value": n, "tol": 0}))  # fmt: skip
    return tasks


def vi_colour_block(rng: random.Random) -> list[Task]:
    picks = _distinct(rng, lambda r: (r.choice(ANSWER_COLOURS), r.randint(0, 6) * 4, r.randint(0, 4) * 2))
    tasks = []
    for i, (colour, dx, dy) in enumerate(picks, 1):
        rect = (24 + dx, 14 + dy, 79 + dx, 41 + dy, COLOUR_INDEX[colour])
        prompt = f"What colour is the large block in this image? Reply with one word only, from: {COLOUR_CHOICES}."
        tasks.append(_vision("vi-colour-block", "calib", i, prompt, [rect], {"type": "contains", "value": colour}))
    return tasks


def vi_token_print(rng: random.Random) -> list[Task]:
    tokens = _distinct(rng, lambda r: "".join(r.choice(TOKEN_CHARS) for _ in range(4)))
    prompt = "What is the 4-character code printed in this image? Reply with the code only."
    return [_vision("vi-token-print", "calib", i, prompt, _text_rects(tok), {"type": "contains", "value": tok})
            for i, tok in enumerate(tokens, 1)]  # fmt: skip


def vi_count_mixed(rng: random.Random) -> list[Task]:
    tasks = []
    for i, n in enumerate(_counts(rng), 1):
        target, other = rng.sample(ANSWER_COLOURS, 2)
        m = rng.randint(1, 5)
        cells = rng.sample(range(GRID_COLUMNS * GRID_ROWS), n + m)
        rects = [_square_rect(c, target) for c in cells[:n]] + [_square_rect(c, other) for c in cells[n:]]
        prompt = (f"How many {target} squares are in this image? Do not count squares of any other colour. "
                  "Reply with the number in digits only.")  # fmt: skip
        tasks.append(_vision("vi-count-mixed", "test", i, prompt, rects, {"type": "number", "value": n, "tol": 0}))
    return tasks


def vi_colour_position(rng: random.Random) -> list[Task]:
    pairs = _distinct(rng, lambda r: tuple(r.sample(ANSWER_COLOURS, 2)))  # distinct pairs: every image differs
    tasks = []
    for i, (left, right) in enumerate(pairs, 1):
        side = rng.choice(("left", "right"))
        rects = [(8, 12, 55, 51, COLOUR_INDEX[left]), (72, 12, 119, 51, COLOUR_INDEX[right])]
        prompt = f"What colour is the block on the {side} of this image? Reply with one word only, from: {COLOUR_CHOICES}."
        answer = left if side == "left" else right
        tasks.append(_vision("vi-colour-position", "test", i, prompt, rects, {"type": "contains", "value": answer}))
    return tasks


def vi_token_label(rng: random.Random) -> list[Task]:
    labels = _distinct(rng, lambda r: ("".join(r.choice(LABEL_LETTERS) for _ in range(2)), r.randint(100, 999)))
    prompt = "What is the 3-digit number printed in this image? Reply with the digits only."
    return [_vision("vi-token-label", "test", i, prompt, _text_rects(f"{letters} {code}"),
                    {"type": "number", "value": code, "tol": 0})
            for i, (letters, code) in enumerate(labels, 1)]  # fmt: skip


# ---------------------------------------------------------------------------------------------- long_context

# Size classes bucket the gateway's input estimate (routing/tokens.py, default TokenEstimateConfig): half-open
# ranges (floor, ceiling]. Documents are generated to 85-95% of the ceiling.
SIZE_CLASSES = {"8k": (4096, 8192), "16k": (8192, 16384), "32k": (16384, 32768), "64k": (32768, 65536)}
# Each 10-task family: 3, 3, 2 and 2 tasks in the 8k, 16k, 32k and 64k classes.
CLASS_PLAN = ("8k", "8k", "8k", "16k", "16k", "16k", "32k", "32k", "64k", "64k")
# The default estimate parameters, mirrored here only to size documents; tests check every task with the real
# estimator (estimate_chat_tokens), so a drift between the two fails a test instead of mislabelling a task.
CHARS_PER_TOKEN, SAFETY_MARGIN, PER_MESSAGE_OVERHEAD = 3.0, 0.05, 8
SYLLABLES = ["bar", "cel", "dor", "fen", "gal", "hol", "kir", "lum", "mar", "nov", "pel", "quin", "ros", "sab", "tor",
             "ul", "vel", "wyn", "yar", "zel", "bri", "cas", "dun", "eth", "fal", "gry", "hav", "ist", "jor", "kel"]  # fmt: skip
FILLER_SUBJECTS = ["The morning crew", "A delivery van", "The night porter", "The east loading bay", "A visiting auditor",
                   "The weather station", "The canteen", "A maintenance team", "The north gate", "The records office"]  # fmt: skip
FILLER_VERBS = ["checked the shelves", "logged a routine visit", "swept the corridor", "restocked the cabinets",
                "noted no changes", "closed the side door", "updated the notice board", "tested the lights",
                "counted the crates", "filed the usual forms"]  # fmt: skip
FILLER_TIMES = ["before noon", "after the break", "late in the shift", "at the start of the day", "during the inspection",
                "while it rained", "near closing time", "on the second round"]  # fmt: skip
LC_INSTRUCTION = "Read the document below and answer the question that follows it."


def _estimated_input(chars: int) -> int:
    """The default input estimate of a one-message request of ``chars`` Latin characters."""
    return math.ceil((math.ceil(chars / CHARS_PER_TOKEN) + PER_MESSAGE_OVERHEAD) * (1 + SAFETY_MARGIN))


def _name(rng: random.Random) -> str:
    return "".join(rng.sample(SYLLABLES, 3)).capitalize()


def _names(rng: random.Random, n: int, avoid: set[str]) -> list[str]:
    """n distinct invented names, none a substring of another or of a name in ``avoid``."""
    out: list[str] = []
    while len(out) < n:
        cand = _name(rng)
        if all(cand not in o and o not in cand for o in out + sorted(avoid)):
            out.append(cand)
    return out


def _lc_code(rng: random.Random, letters: int, digits: int, sep: str = "-") -> str:
    return "".join(rng.choice("ACDEFHJKLMNPRTUVWXY") for _ in range(letters)) + sep + "".join(
        rng.choice("0123456789") for _ in range(digits))  # fmt: skip


def _filler(rng: random.Random) -> str:
    return f"{rng.choice(FILLER_SUBJECTS)} {rng.choice(FILLER_VERBS)} {rng.choice(FILLER_TIMES)}."


def _document(rng: random.Random, size_class: str, question: str, needles: list[str], record: Callable[[], str]) -> str:
    """The user message: an instruction, a document of filler lines and distractor records (one record per four
    lines) with the needle lines placed at seeded depths, and the question. Its estimated input lands at 85-95%
    of the class ceiling."""
    ceiling = SIZE_CLASSES[size_class][1]
    target = rng.randint(int(ceiling * 0.86), int(ceiling * 0.94))
    head, tail = f"{LC_INSTRUCTION}\n\n<document>\n", f"</document>\n\nQuestion: {question}"
    lines: list[str] = []
    size = len(head) + len(tail) + sum(len(n) + 1 for n in needles)
    while True:
        line = record() if len(lines) % 4 == 3 else _filler(rng)
        if _estimated_input(size + len(line) + 1) > target:
            break
        lines.append(line)
        size += len(line) + 1
    for needle in needles:
        lines.insert(int(len(lines) * rng.uniform(0.1, 0.9)), needle)
    return head + "".join(line + "\n" for line in lines) + tail


def _long(family: str, split: str, number: int, size_class: str, content: str, expected: dict[str, Any]) -> Task:
    task = _base("long_context", "lc", family, split, number, "rag",
                 {"max_tokens": LONG_CONTEXT_MAX_TOKENS, "max_input_tokens": SIZE_CLASSES[size_class][1]})  # fmt: skip
    task["input_size_class"] = size_class
    task["messages"] = _user(content)
    task["expected"] = expected
    return task


def _lookup_records(rng: random.Random, sentence: str, value: Callable[[random.Random], Any], used_keys: set[str],
                    used_values: set[str]) -> Callable[[], str]:  # fmt: skip
    """Distractor records for one lookup document: each key and value is new and no substring of another."""

    def record() -> str:
        while True:
            k, v = _name(rng), value(rng)
            if all(k not in u and u not in k for u in used_keys) and all(str(v) not in u and u not in str(v) for u in used_values):
                used_keys.add(k)
                used_values.add(str(v))
                return sentence.format(key=k, value=v)

    return record


def _chain_records(rng: random.Random, first: str, second: str, value: Callable[[random.Random], str], used_names: set[str],
                   used_values: set[str]) -> Callable[[], str]:  # fmt: skip
    """Distractor records for one two-hop document, alternating the two shapes; every name is fresh and the
    values appear only in the second shape."""
    turn = [0]

    def fresh_name() -> str:
        while True:
            k = _name(rng)
            if all(k not in u and u not in k for u in used_names):
                used_names.add(k)
                return k

    def record() -> str:
        turn[0] += 1
        if turn[0] % 2:
            return first.format(key=fresh_name(), middle=fresh_name())
        while True:
            v = value(rng)
            if all(v not in u and u not in v for u in used_values):
                used_values.add(v)
                return second.format(middle=fresh_name(), value=v)

    return record


def _lookup_family(family: str, split: str, rng: random.Random, sentence: str, question: str, value: Callable[[random.Random], Any],
                   expected: Callable[[Any], dict[str, Any]]) -> list[Task]:  # fmt: skip
    """One key-value lookup per task: the needle and the distractor records share ``sentence``; every key and
    value in a document is distinct, so the answer occurs exactly once."""
    tasks = []
    for i, size_class in enumerate(CLASS_PLAN, 1):
        key = _names(rng, 1, set())[0]
        answer = value(rng)
        record = _lookup_records(rng, sentence, value, {key}, {str(answer)})
        content = _document(rng, size_class, question.format(key=key), [sentence.format(key=key, value=answer)], record)
        tasks.append(_long(family, split, i, size_class, content, expected(answer)))
    return tasks


def _chain_family(family: str, split: str, rng: random.Random, first: str, second: str, question: str,
                  value: Callable[[random.Random], str]) -> list[Task]:  # fmt: skip
    """Two-hop lookups: ``first`` links a key to a middle name and ``second`` links that name to the answer.
    Distractor records come in the same two shapes with distinct names and values."""
    tasks = []
    for i, size_class in enumerate(CLASS_PLAN, 1):
        key, middle = _names(rng, 2, set())
        answer = value(rng)
        record = _chain_records(rng, first, second, value, {key, middle}, {answer})
        needles = [first.format(key=key, middle=middle), second.format(middle=middle, value=answer)]
        content = _document(rng, size_class, question.format(key=key), needles, record)
        tasks.append(_long(family, split, i, size_class, content, {"type": "contains", "value": answer}))
    return tasks


def lc_code_lookup(rng: random.Random) -> list[Task]:
    return _lookup_family("lc-code-lookup", "calib", rng, "Depot {key} logs courier code {value}.",
                          "Which courier code does depot {key} log? Reply with the code only.",
                          lambda r: _lc_code(r, 2, 4), lambda v: {"type": "contains", "value": v})  # fmt: skip


def lc_number_lookup(rng: random.Random) -> list[Task]:
    return _lookup_family("lc-number-lookup", "calib", rng, "Station {key} recorded {value} millimetres of rain.",
                          "How many millimetres of rain did station {key} record? Reply with the number in digits only.",
                          lambda r: r.randint(100, 9999), lambda v: {"type": "number", "value": v, "tol": 0})  # fmt: skip


def lc_two_hop(rng: random.Random) -> list[Task]:
    return _chain_family("lc-two-hop", "calib", rng, "Parcel {key} was handed to courier {middle}.",
                         "Courier {middle} carries badge {value}.",
                         "Which badge does the courier who received parcel {key} carry? Reply with the badge only.",
                         lambda r: _lc_code(r, 3, 3))  # fmt: skip


def lc_serial_lookup(rng: random.Random) -> list[Task]:
    return _lookup_family("lc-serial-lookup", "test", rng, "Archive shelf {key} holds the ledger with serial {value}.",
                          "What is the serial of the ledger on archive shelf {key}? Reply with the serial only.",
                          lambda r: _lc_code(r, 4, 5, sep=""), lambda v: {"type": "contains", "value": v})  # fmt: skip


def lc_reading_lookup(rng: random.Random) -> list[Task]:
    return _lookup_family("lc-reading-lookup", "test", rng, "Meter {key} showed a closing reading of {value} units.",
                          "What closing reading did meter {key} show? Reply with the number in digits only.",
                          lambda r: r.randint(10000, 99999), lambda v: {"type": "number", "value": v, "tol": 0})  # fmt: skip


def lc_chain_lookup(rng: random.Random) -> list[Task]:
    return _chain_family("lc-chain-lookup", "test", rng, "Ticket {key} was assigned to desk {middle}.",
                         "Desk {middle} answers with passphrase {value}.",
                         "Which passphrase does the desk assigned to ticket {key} answer with? Reply with the passphrase only.",
                         lambda r: _lc_code(r, 2, 2) + "-" + _lc_code(r, 2, 2))  # fmt: skip


# ---------------------------------------------------------------------------------------------- files

# ---------------------------------------------------------------------------------------------- research
# WO 2.6: questions over short synthetic passages supplied in the request, each passage labelled with an id. The
# reply is a JSON object naming the answer and the passage that states it; when no passage states it, the reply
# is the fixed abstention pair. Scored by the existing json_schema scorer with exact checks on both keys. The
# wording avoids research-intent phrases, so the requests are routed as questions over supplied text (rag).

ABSTAIN = {"answer": "UNANSWERABLE", "source_id": "NONE"}
RESEARCH_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}, "source_id": {"type": "string"}},
    "required": ["answer", "source_id"],
    "additionalProperties": False,
}
RESEARCH_INSTRUCTION = (
    "Read the passages below and answer the question using only what they say. Reply with only a JSON object "
    'with two keys: "answer", the value exactly as a passage writes it, and "source_id", the id of the passage '
    'that states it, such as "S2". If no passage states the answer, reply with exactly '
    '{"answer": "UNANSWERABLE", "source_id": "NONE"}.'
)
PASSAGE_OPENERS = ["According to the quarterly register,", "In the latest site notes,", "The operations bulletin says that",
                   "A short entry in the logbook records that", "The handover memo states that",
                   "The audit summary notes that"]  # fmt: skip
UNANSWERABLE_PER_FAMILY = 2


def _passages(rng: random.Random, facts: list[str]) -> list[str]:
    """One passage per fact: a filler sentence, the fact with an opener, and another filler sentence."""
    return [f"{_filler(rng)} {rng.choice(PASSAGE_OPENERS)} {fact[0].lower()}{fact[1:]} {_filler(rng)}" for fact in facts]


def _research_family(family: str, split: str, rng: random.Random, sentence: str, question: str,
                     value: Callable[[random.Random], str]) -> list[Task]:  # fmt: skip
    """Ten tasks: eight answerable (one passage states the asked key's value) and two unanswerable (the asked key
    is in no passage). Every key and value in a task is distinct and no substring of another."""
    abstain_at = set(rng.sample(range(1, PER_FAMILY + 1), UNANSWERABLE_PER_FAMILY))
    tasks = []
    for i in range(1, PER_FAMILY + 1):
        n = rng.randint(3, 5)
        keys = _names(rng, n + 1, set())
        values: list[str] = []
        while len(values) < n:
            v = value(rng)
            if all(v not in u and u not in v for u in values):
                values.append(v)
        asked, listed = keys[0], keys[1:]
        answerable = i not in abstain_at
        if answerable:
            listed[0] = asked  # the asked key, placed below at a seeded position
        facts = [sentence.format(key=k, value=v) for k, v in zip(listed, values, strict=True)]
        order = list(range(n))
        rng.shuffle(order)
        passages = _passages(rng, [facts[j] for j in order])
        source = f"S{order.index(0) + 1}"
        body = "\n".join(f"[S{j + 1}] {text}" for j, text in enumerate(passages))
        content = f"{RESEARCH_INSTRUCTION}\n\nPassages:\n{body}\n\nQuestion: {question.format(key=asked)}"
        checks = {"answer": values[0], "source_id": source} if answerable else dict(ABSTAIN)
        task = _base("research", "rs", family, split, i, "rag", RESEARCH_BUDGET)
        task["messages"] = _user(content)
        task["answerable"] = answerable
        task["expected"] = {"type": "json_schema", "schema": json.loads(json.dumps(RESEARCH_SCHEMA)), "checks": checks}
        tasks.append(task)
    return tasks


def rs_permit_office(rng: random.Random) -> list[Task]:
    return _research_family("rs-permit-office", "calib", rng, "The permit office in {key} issued licence code {value}.",
                            "Which licence code did the permit office in {key} issue?", lambda r: _lc_code(r, 2, 4))  # fmt: skip


def rs_lab_sample(rng: random.Random) -> list[Task]:
    return _research_family("rs-lab-sample", "calib", rng, "Laboratory {key} labelled its reference sample {value}.",
                            "What label did laboratory {key} give its reference sample?", lambda r: _lc_code(r, 3, 3))  # fmt: skip


def rs_ship_berth(rng: random.Random) -> list[Task]:
    return _research_family("rs-ship-berth", "calib", rng, "The vessel {key} was assigned berth {value}.",
                            "Which berth was the vessel {key} assigned?", lambda r: _lc_code(r, 1, 3))  # fmt: skip


def rs_shelf_mark(rng: random.Random) -> list[Task]:
    return _research_family("rs-shelf-mark", "test", rng, "The archive copy of the {key} ledger carries shelf mark {value}.",
                            "What shelf mark does the archive copy of the {key} ledger carry?", lambda r: _lc_code(r, 4, 2, sep=""))  # fmt: skip


def rs_sensor_unit(rng: random.Random) -> list[Task]:
    return _research_family("rs-sensor-unit", "test", rng, "Sensor unit {key} reports under the call sign {value}.",
                            "Under which call sign does sensor unit {key} report?", lambda r: _lc_code(r, 2, 2) + "-" + _lc_code(r, 2, 2))  # fmt: skip


def rs_orchard_plot(rng: random.Random) -> list[Task]:
    return _research_family("rs-orchard-plot", "test", rng, "Orchard plot {key} is registered under parcel number {value}.",
                            "Under which parcel number is orchard plot {key} registered?", lambda r: _lc_code(r, 3, 4, sep="/"))  # fmt: skip


FAMILIES: dict[str, list[tuple[str, Callable[[random.Random], list[Task]]]]] = {
    "general_chat": [("gc-echo-word", gc_echo_word), ("gc-capital", gc_capital), ("gc-list-count", gc_list_count),
                     ("gc-plural", gc_plural), ("gc-opposite", gc_opposite), ("gc-word-count", gc_word_count)],
    "strict_json": [("sj-contact", sj_contact), ("sj-order", sj_order), ("sj-parity", sj_parity),
                    ("sj-event", sj_event), ("sj-reading", sj_reading), ("sj-colours", sj_colours)],
    "coding_with_tools": [("ct-shell-call", ct_shell_call), ("ct-read-followup", ct_read_followup),
                          ("ct-code-func", ct_code_func), ("ct-search-call", ct_search_call),
                          ("ct-grep-followup", ct_grep_followup), ("ct-code-transform", ct_code_transform)],
    "vision": [("vi-count-squares", vi_count_squares), ("vi-colour-block", vi_colour_block),
               ("vi-token-print", vi_token_print), ("vi-count-mixed", vi_count_mixed),
               ("vi-colour-position", vi_colour_position), ("vi-token-label", vi_token_label)],
    "long_context": [("lc-code-lookup", lc_code_lookup), ("lc-number-lookup", lc_number_lookup),
                     ("lc-two-hop", lc_two_hop), ("lc-serial-lookup", lc_serial_lookup),
                     ("lc-reading-lookup", lc_reading_lookup), ("lc-chain-lookup", lc_chain_lookup)],
    "research": [("rs-permit-office", rs_permit_office), ("rs-lab-sample", rs_lab_sample),
                 ("rs-ship-berth", rs_ship_berth), ("rs-shelf-mark", rs_shelf_mark),
                 ("rs-sensor-unit", rs_sensor_unit), ("rs-orchard-plot", rs_orchard_plot)],
}  # fmt: skip


def generate(seed: int = DEFAULT_SEED) -> dict[str, bytes]:
    """{file name: file bytes} for every generated stratum."""
    out: dict[str, bytes] = {}
    for stratum, families in FAMILIES.items():
        tasks: list[Task] = []
        for family, build in families:
            tasks.extend(build(random.Random(f"{seed}:{family}")))
        text = "".join(json.dumps(t, sort_keys=True, ensure_ascii=False) + "\n" for t in tasks)
        out[f"suite2-{stratum}.jsonl"] = text.encode("utf-8")
    return out


def check(files: dict[str, bytes], out_dir: Path) -> list[str]:
    """Names of files under out_dir that are missing or differ from ``files``; reads only."""
    problems = []
    for name, data in files.items():
        path = out_dir / name
        if not path.is_file():
            problems.append(f"{name} is missing")
        elif path.read_bytes() != data:
            problems.append(f"{name} differs from the generator output")
    return problems


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Generate the suite 2 task files (no network, no model).")
    p.add_argument("--seed", type=int, default=DEFAULT_SEED, help=f"generator seed (default {DEFAULT_SEED})")
    p.add_argument("--out-dir", type=Path, default=FIXTURE_DIR, help="folder of the suite 2 files")
    p.add_argument("--check", action="store_true", help="compare with the files on disk; write nothing")
    args = p.parse_args(argv)
    files = generate(args.seed)
    if args.check:
        problems = check(files, args.out_dir)
        for problem in problems:
            print(f"gen_suite2: {problem}", file=sys.stderr)
        if problems:
            return 1
    else:
        if not args.out_dir.is_dir():
            print(f"gen_suite2: --out-dir {args.out_dir} is not an existing directory", file=sys.stderr)
            return 1
        for name, data in files.items():
            (args.out_dir / name).write_bytes(data)
    for name, data in files.items():
        print(f"{hashlib.sha256(data).hexdigest()}  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
