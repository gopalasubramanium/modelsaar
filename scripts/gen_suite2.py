"""Generate the suite 2 evaluation task files (docs/evaluation-suite2.md).

    python scripts/gen_suite2.py            # write the files, print their SHA-256
    python scripts/gen_suite2.py --check    # regenerate in memory and compare; writes nothing

The templates and word lists are in this script. Every family draws from its own ``random.Random`` seeded
with ``"<seed>:<family>"``, so the output is byte-stable for a given seed and adding a family does not move
another. Each line is ``json.dumps(task, sort_keys=True, ensure_ascii=False)`` and ``"\\n"``, UTF-8, in a
fixed id order. All content is original and synthetic (Apache-2.0): names are invented combinations and email
addresses use the reserved example.org and example.com domains only.

Strata generated so far: ``general_chat`` and ``strict_json`` (WO 2.2), ``coding_with_tools`` (WO 2.3). Standard library only; nothing is
fetched and no model is called.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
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


# ---------------------------------------------------------------------------------------------- files

FAMILIES: dict[str, list[tuple[str, Callable[[random.Random], list[Task]]]]] = {
    "general_chat": [("gc-echo-word", gc_echo_word), ("gc-capital", gc_capital), ("gc-list-count", gc_list_count),
                     ("gc-plural", gc_plural), ("gc-opposite", gc_opposite), ("gc-word-count", gc_word_count)],
    "strict_json": [("sj-contact", sj_contact), ("sj-order", sj_order), ("sj-parity", sj_parity),
                    ("sj-event", sj_event), ("sj-reading", sj_reading), ("sj-colours", sj_colours)],
    "coding_with_tools": [("ct-shell-call", ct_shell_call), ("ct-read-followup", ct_read_followup),
                          ("ct-code-func", ct_code_func), ("ct-search-call", ct_search_call),
                          ("ct-grep-followup", ct_grep_followup), ("ct-code-transform", ct_code_transform)],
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
