"""Generate the suite 2 evaluation task files (docs/evaluation-suite2.md).

    python scripts/gen_suite2.py            # write the files, print their SHA-256
    python scripts/gen_suite2.py --check    # regenerate in memory and compare; writes nothing

The templates and word lists are in this script. Every family draws from its own ``random.Random`` seeded
with ``"<seed>:<family>"``, so the output is byte-stable for a given seed and adding a family does not move
another. Each line is ``json.dumps(task, sort_keys=True, ensure_ascii=False)`` and ``"\\n"``, UTF-8, in a
fixed id order. All content is original and synthetic (Apache-2.0): names are invented combinations and email
addresses use the reserved example.org and example.com domains only.

Strata generated so far: ``general_chat`` and ``strict_json`` (WO 2.2). Standard library only; nothing is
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


# ---------------------------------------------------------------------------------------------- files

FAMILIES: dict[str, list[tuple[str, Callable[[random.Random], list[Task]]]]] = {
    "general_chat": [("gc-echo-word", gc_echo_word), ("gc-capital", gc_capital), ("gc-list-count", gc_list_count),
                     ("gc-plural", gc_plural), ("gc-opposite", gc_opposite), ("gc-word-count", gc_word_count)],
    "strict_json": [("sj-contact", sj_contact), ("sj-order", sj_order), ("sj-parity", sj_parity),
                    ("sj-event", sj_event), ("sj-reading", sj_reading), ("sj-colours", sj_colours)],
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
