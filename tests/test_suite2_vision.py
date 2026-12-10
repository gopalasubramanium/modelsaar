"""Suite 2 vision tasks (WO 2.4; docs/evaluation-suite2.md).

* The data: 60 tasks in six 10-task families, one synthetic inline PNG each, at most 2 MiB in all, no remote or
  file reference anywhere.
* The images: every PNG is decoded with the standard library (exact chunk list, CRC32, palette, filter-0 rows,
  stored zlib blocks) and with Pillow, and its pixels are read back to the task's answer: counted squares, block
  colours and the printed glyphs. The generator's encoder reproduces every PNG byte for byte.
* The scorers: every gold answer passes the real ``score()`` and a wrong count, colour or token fails it. The
  documented limits of ``contains`` (a substring test) and ``number`` (the last number) hold as stated.
* Routing: with vision unsupported or unknown on every deployment each vision task gets HTTP 422 with blockers
  and remedies and reaches no backend; a positive control shows the image part reaches the vision deployment
  byte for byte.
* Records: no prompt, image data or answer value reaches decision, checkpoint or log records.

Fake backends on loopback only; no model is called and nothing is fetched.
"""

from __future__ import annotations

import base64
import collections
import importlib.util
import io
import json
import re
import struct
import zlib
from pathlib import Path
from typing import Any

from conftest import build_gateway, chat
from PIL import Image

from modelsaar.config import Capabilities, DeploymentOverride
from modelsaar.evaluation.harness import EvalRun, load_tasks
from modelsaar.evaluation.scoring import score
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "src" / "modelsaar" / "evaluation" / "fixtures" / "suite2-vision.jsonl"
TASKS = load_tasks(FILE)
PREFIX = "data:image/png;base64,"
MAX_BYTES = 2 * 1024 * 1024


def _generator():
    spec = importlib.util.spec_from_file_location("modelsaar_gen_suite2_vision", ROOT / "scripts" / "gen_suite2.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


GEN = _generator()
WHITE, BLACK = GEN.COLOUR_INDEX["white"], GEN.COLOUR_INDEX["black"]
FAMILY = {t["id"]: t["template_family"] for t in TASKS}


def _prompt(t: dict[str, Any]) -> str:
    return t["messages"][0]["content"][0]["text"]


def _url(t: dict[str, Any]) -> str:
    return t["messages"][0]["content"][1]["image_url"]["url"]


def _png(t: dict[str, Any]) -> bytes:
    return base64.b64decode(_url(t)[len(PREFIX):], validate=True)


def _reply(content: str) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


# ---------------------------------------------------------------------------------------------- the data


def test_vision_has_sixty_tasks_in_six_disjoint_families_with_the_approved_fields() -> None:
    assert len(TASKS) == 60
    assert collections.Counter(t["split"] for t in TASKS) == {"calib": 30, "test": 30}
    assert collections.Counter((t["template_family"], t["split"]) for t in TASKS) == {
        ("vi-count-squares", "calib"): 10, ("vi-colour-block", "calib"): 10, ("vi-token-print", "calib"): 10,
        ("vi-count-mixed", "test"): 10, ("vi-colour-position", "test"): 10, ("vi-token-label", "test"): 10,
    }  # fmt: skip
    assert {t["stratum"] for t in TASKS} == {"vision"}
    assert {t["category"] for t in TASKS} == {"document_vision"}
    assert {json.dumps(t["budget"]) for t in TASKS} == {'{"max_output_tokens": 64}'}
    assert len({t["id"] for t in TASKS}) == 60
    for t in TASKS:
        kind = t["expected"]["type"]
        if t["template_family"] in ("vi-count-squares", "vi-count-mixed", "vi-token-label"):
            assert kind == "number" and t["expected"]["tol"] == 0 and isinstance(t["expected"]["value"], int)
        else:
            assert kind == "contains" and set(t["expected"]) == {"type", "value"}


def test_each_task_has_one_inline_png_and_the_file_has_no_remote_or_file_reference() -> None:
    raw = FILE.read_bytes()
    assert len(raw) <= MAX_BYTES, len(raw)
    for marker in (b"http://", b"https://", b"file:", b"ftp:", b'"//'):
        assert marker not in raw
    for t in TASKS:
        assert len(t["messages"]) == 1 and t["messages"][0]["role"] == "user"
        content = t["messages"][0]["content"]
        assert [p["type"] for p in content] == ["text", "image_url"]
        assert set(content[1]["image_url"]) == {"url"} and _url(t).startswith(PREFIX)
    assert len({_url(t) for t in TASKS}) == 60, "every image is distinct"


def test_answers_are_sole_words_or_digits_from_sets_where_no_answer_contains_another() -> None:
    colours = GEN.ANSWER_COLOURS
    assert not [(a, b) for a in colours for b in colours if a != b and a in b]
    tokens = [t["expected"]["value"] for t in TASKS if t["template_family"] == "vi-token-print"]
    assert len(set(tokens)) == 10 and all(len(tok) == 4 and set(tok) <= set(GEN.TOKEN_CHARS) for tok in tokens)
    for t in TASKS:
        prompt = _prompt(t)
        if t["expected"]["type"] == "number":
            assert prompt.endswith(("Reply with the number in digits only.", "Reply with the digits only."))
        elif t["template_family"] == "vi-token-print":
            assert prompt.endswith("Reply with the code only.")
        else:
            assert prompt.endswith(f"Reply with one word only, from: {', '.join(colours)}.")
            assert t["expected"]["value"] in colours


# ---------------------------------------------------------------------------------------------- the images


def _decode(png: bytes) -> bytes:
    """Pixel indices of a suite 2 PNG, checking every structural rule of the generator's encoder."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pos, chunks = 8, []
    while pos < len(png):
        (length,) = struct.unpack(">I", png[pos:pos + 4])
        kind, data = png[pos + 4:pos + 8], png[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack(">I", png[pos + 8 + length:pos + 12 + length])
        assert crc == zlib.crc32(kind + data), kind
        chunks.append((kind, data))
        pos += 12 + length
    assert pos == len(png)
    assert [k for k, _ in chunks] == [b"IHDR", b"PLTE", b"IDAT", b"IEND"], "no metadata chunks"
    assert chunks[0][1] == struct.pack(">IIBBBBB", GEN.IMAGE_WIDTH, GEN.IMAGE_HEIGHT, 8, 3, 0, 0, 0)
    assert chunks[1][1] == b"".join(bytes(rgb) for _, rgb in GEN.PALETTE)
    idat = chunks[2][1]
    assert idat[:2] == b"\x78\x01" and idat[2] & 0x06 == 0, "zlib level 0: stored blocks"
    raw = zlib.decompress(idat)
    stride = GEN.IMAGE_WIDTH + 1
    assert len(raw) == stride * GEN.IMAGE_HEIGHT
    assert all(raw[y * stride] == 0 for y in range(GEN.IMAGE_HEIGHT)), "filter 0 on every row"
    return b"".join(raw[y * stride + 1:(y + 1) * stride] for y in range(GEN.IMAGE_HEIGHT))


def _at(pixels: bytes, x: int, y: int) -> int:
    return pixels[y * GEN.IMAGE_WIDTH + x]


def _squares(pixels: bytes, index: int) -> int:
    """Solid SQUARE x SQUARE squares of one palette index; any other shape of that colour fails the test."""
    w, h, size = GEN.IMAGE_WIDTH, GEN.IMAGE_HEIGHT, GEN.SQUARE
    corners = [(x, y) for y in range(h) for x in range(w)
               if _at(pixels, x, y) == index and (x == 0 or _at(pixels, x - 1, y) != index)
               and (y == 0 or _at(pixels, x, y - 1) != index)]  # fmt: skip
    for x, y in corners:
        assert all(_at(pixels, x + dx, y + dy) == index for dx in range(size) for dy in range(size))
    assert sum(p == index for p in pixels) == len(corners) * size * size
    return len(corners)


def _read_text(pixels: bytes) -> str:
    """The one centred line of glyphs that accounts for every black pixel, read cell by cell. A line padded with a
    blank glyph at each end lands on the same pixels, so a reading that starts or ends with a space is not one."""
    scale, step = GEN.GLYPH_SCALE, 5 * GEN.GLYPH_SCALE + GEN.GLYPH_GAP
    by_bits = {bits: ch for ch, bits in GEN.GLYPHS.items()}
    ink = sum(p == BLACK for p in pixels)
    found = []
    for n in range(1, 9):
        x0, y0 = GEN.text_origin(" " * n)
        if x0 < 0:
            break
        text, lit = "", 0
        for k in range(n):
            rows = []
            for row in range(7):
                bits = ""
                for col in range(5):
                    block = {_at(pixels, x0 + k * step + col * scale + dx, y0 + row * scale + dy) for dx in range(scale) for dy in range(scale)}
                    bits += "#" if block == {BLACK} else "." if block == {WHITE} else "?"
                rows.append(bits)
            text += by_bits.get(tuple(rows), "\x00")
            lit += sum(r.count("#") for r in rows) * scale * scale
        if "\x00" not in text and lit == ink and text == text.strip():
            found.append(text)
    assert len(found) == 1, found
    return found[0]


def test_every_png_has_the_exact_encoder_structure_and_pillow_reads_the_same_pixels() -> None:
    for t in TASKS:
        png = _png(t)
        pixels = _decode(png)
        image = Image.open(io.BytesIO(png))
        assert image.size == (GEN.IMAGE_WIDTH, GEN.IMAGE_HEIGHT) and image.mode == "P"
        assert image.tobytes() == pixels
        assert GEN.encode_png(pixels) == png, "the standard-library encoder reproduces the bytes"
        assert set(pixels) <= set(range(len(GEN.PALETTE)))


def test_every_image_shows_its_task_answer() -> None:
    names = {i: name for name, i in GEN.COLOUR_INDEX.items()}
    for t in TASKS:
        pixels, family, want = _decode(_png(t)), t["template_family"], t["expected"]["value"]
        colours = {names[p] for p in set(pixels)} - {"white"}
        if family in ("vi-count-squares", "vi-count-mixed"):
            target = re.match(r"How many (\w+) squares", _prompt(t)).group(1)  # type: ignore[union-attr]
            assert _squares(pixels, GEN.COLOUR_INDEX[target]) == want, t["id"]
            others = colours - {target}
            assert (others == set()) if family == "vi-count-squares" else (len(others) == 1), t["id"]
            for other in others:
                assert 1 <= _squares(pixels, GEN.COLOUR_INDEX[other]) <= 5, t["id"]
        elif family == "vi-colour-block":
            assert colours == {want}, t["id"]
        elif family == "vi-colour-position":
            side = re.search(r"on the (left|right) of", _prompt(t)).group(1)  # type: ignore[union-attr]
            left, right = names[_at(pixels, 32, 32)], names[_at(pixels, 96, 32)]
            assert len(colours) == 2 and colours == {left, right} and left != right, t["id"]
            assert (left if side == "left" else right) == want, t["id"]
        elif family == "vi-token-print":
            assert colours == {"black"} and _read_text(pixels) == want, t["id"]
        else:
            text = _read_text(pixels)
            assert re.fullmatch(rf"[{GEN.LABEL_LETTERS}]{{2}} \d{{3}}", text), (t["id"], text)
            assert int(text[3:]) == want, t["id"]


def test_the_glyph_table_is_a_fixed_5x7_table_of_distinct_glyphs() -> None:
    assert all(len(rows) == 7 and all(len(r) == 5 and set(r) <= {"#", "."} for r in rows) for rows in GEN.GLYPHS.values())
    assert len(set(GEN.GLYPHS.values())) == len(GEN.GLYPHS)
    assert set(GEN.TOKEN_CHARS) | set(GEN.LABEL_LETTERS) | set("0123456789 ") == set(GEN.GLYPHS)


# ---------------------------------------------------------------------------------------------- the scorers


def _gold(t: dict[str, Any]) -> str:
    return str(t["expected"]["value"])


def _wrong(t: dict[str, Any]) -> list[str]:
    family, want = t["template_family"], t["expected"]["value"]
    if t["expected"]["type"] == "number":
        return [str(want + 1)] + ([str(want - 1)] if want > 1 else [])
    if family == "vi-token-print":
        swap = next(c for c in GEN.TOKEN_CHARS if c != want[0])
        return [swap + want[1:], want[:3] + next(c for c in GEN.TOKEN_CHARS if c != want[3])]
    return [c for c in GEN.ANSWER_COLOURS if c != want]


def test_every_gold_answer_passes_and_every_wrong_count_colour_or_token_fails_the_real_scorer() -> None:
    for t in TASKS:
        ok, _ = score(t, _reply(_gold(t)))
        assert ok is True, t["id"]
        for wrong in _wrong(t):
            ok, _ = score(t, _reply(wrong))
            assert ok is False, (t["id"], wrong)


def test_the_documented_scorer_limits_hold_under_the_controlled_answers() -> None:
    """docs/evaluation-suite2.md: ``contains`` is a case-insensitive substring test and ``number`` reads the last
    number in the answer. These are the scorers' existing rules, not stricter ones."""
    colour = next(t for t in TASKS if t["template_family"] == "vi-colour-block")
    want = colour["expected"]["value"]
    assert score(colour, _reply(want.upper()))[0] is True
    assert score(colour, _reply(f"It is not {want}."))[0] is True, "a substring test does not read negation"
    count = next(t for t in TASKS if t["template_family"] == "vi-count-squares")
    n = count["expected"]["value"]
    assert score(count, _reply(f"{n + 1}, no: {n}"))[0] is True, "only the last number counts"
    assert score(count, _reply(f"{n}, no: {n + 1}"))[0] is False
    assert score(count, _reply("I cannot tell"))[0] is False


# ---------------------------------------------------------------------------------------------- routing: 422 and control


def _assert_refused(g, fake: FakeBackend, value: str, blocked: list[str]) -> None:
    before = len(fake.requests)
    for t in TASKS:
        r = chat(g, "auto", t["messages"][0]["content"])
        assert r.status_code == 422, t["id"]
        err = r.json()["error"]
        assert err["code"] == "no_eligible_deployment"
        blockers = err["modelsaar"]["blockers"]
        for dep in blocked:
            assert any(f"capability vision is {value}" in b for b in blockers[dep]), (t["id"], dep, blockers[dep])
        assert err["modelsaar"]["remedies"]
        decision = g.decision(r.headers["x-modelsaar-request-id"])
        assert decision["requirements"]["needs_vision"] is True
        assert decision["requirements"]["has_remote_image_url"] is False
        for blob in (r.text, json.dumps(decision, ensure_ascii=False)):
            assert _prompt(t) not in blob and _url(t)[len(PREFIX):][:64] not in blob and PREFIX not in blob, t["id"]
    assert len(fake.requests) == before, "no vision task reached a backend, so none was answered text-only"


def test_every_vision_task_without_a_vision_capable_deployment_gets_422_and_is_never_sent(fake) -> None:
    g = build_gateway(
        f"http://127.0.0.1:{fake.port}",
        deployments=(
            DeploymentOverride(backend="ollama", model="big:27b", tags=("code",), capabilities=Capabilities(vision="unsupported", json_schema="supported")),
            DeploymentOverride(backend="ollama", model="cloud:latest", capabilities=Capabilities(vision="unsupported")),
        ),
    )  # fmt: skip
    try:
        _assert_refused(g, fake, "unsupported", ["ollama/big:27b", "ollama/small:1b", "ollama/plain:3b"])
    finally:
        g.gw.stop()


def test_every_vision_task_with_vision_unknown_gets_422_because_unknown_never_qualifies() -> None:
    f = FakeBackend([FakeModel("mystery:7b", [], 16384, parameter_size="7B", loaded=True)])
    f.start()
    g = build_gateway(f"http://127.0.0.1:{f.port}", deployments=())
    try:
        deps = g.admin.get("/admin/status").json()["deployments"]
        assert next(d for d in deps if d["id"] == "ollama/mystery:7b")["capabilities"]["vision"]["value"] == "unknown"
        _assert_refused(g, f, "unknown", ["ollama/mystery:7b"])
    finally:
        g.gw.stop()
        f.stop()


def test_a_vision_task_reaches_the_vision_deployment_with_its_image_part_byte_for_byte(gateway, fake) -> None:
    for t in (TASKS[0], TASKS[-1]):
        fake.script = [{"content": _gold(t)}]
        fake.scripted_bodies.clear()
        r = chat(gateway, "auto", t["messages"][0]["content"])
        assert r.status_code == 200, r.text
        assert r.headers["x-modelsaar-deployment"] == "ollama/big:27b"
        assert score(t, r.json())[0] is True
        (sent,) = fake.scripted_bodies
        images = [p for m in sent["messages"] if isinstance(m.get("content"), list) for p in m["content"] if p.get("type") == "image_url"]
        assert images == [t["messages"][0]["content"][1]], "the image part is forwarded unchanged"
        assert images[0]["image_url"]["url"].encode("ascii") == _url(t).encode("ascii")


# ---------------------------------------------------------------------------------------------- records


def _vision_backend() -> FakeBackend:
    f = FakeBackend([FakeModel("eye:7b", ["completion", "vision"], 16384, parameter_size="7B", good_at=["document_vision"]),
                     FakeModel("chat:1b", ["completion"], 8192, parameter_size="1B", loaded=True)])  # fmt: skip
    f.start()
    return f


def _words(t: dict[str, Any]) -> list[str]:
    """Answer words that must never be recorded: the colour words and printed tokens of the task, and the fake
    vision model's own answer ("red"). Matched as whole words after task ids are removed."""
    words = list(GEN.ANSWER_COLOURS)
    if t["template_family"] == "vi-token-print":
        words.append(t["expected"]["value"])
    return words


def test_no_vision_task_records_prompt_image_data_or_answer_values(tmp_path, capsys) -> None:
    """Counts and printed numbers are digits, which ids, status codes and latencies also contain, so a numeric
    answer is checked through the exact value-free ``detail``; every other text is checked across the whole
    checkpoint line, the captured log and both decision records."""
    f = _vision_backend()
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
            assert rec["status"] == 200 and rec["deployment"] == "ollama/eye:7b", rec
            assert re.fullmatch(r"answer: (correct|incorrect)", rec["detail"]), rec["detail"]
            assert json.loads(by_id[t["id"]])["detail"] == rec["detail"]
            assert rec["ok"] is (t["expected"]["value"] == "red"), "the fake vision model always answers red"
            for blob in (by_id[t["id"]], logged, json.dumps(g.decision(rec["request_id"]), ensure_ascii=False)):
                assert _prompt(t) not in blob and PREFIX not in blob and _url(t)[len(PREFIX):][:64] not in blob, t["id"]
                without_ids = re.sub(r"s2-vi-[a-z-]+-\d{2}", "", blob)
                for word in _words(t):
                    assert not re.search(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", without_ids, re.IGNORECASE), (t["id"], word)
        assert sum(r["ok"] for r in recs.values()) == sum(t["expected"]["value"] == "red" for t in TASKS)
    finally:
        g.gw.stop()
        f.stop()


def test_suite2_vision_details_stay_value_free_when_the_answer_is_wrong() -> None:
    """The harness keeps correct/incorrect only; the scorer's own detail names the expected value."""
    t = next(x for x in TASKS if x["template_family"] == "vi-token-print")
    ok, detail = score(t, _reply("ZZZZ"))
    assert ok is False and t["expected"]["value"] in detail, "score() is unchanged"
    from modelsaar.evaluation import harness

    assert harness._vision_detail(ok) == "answer: incorrect" and harness._vision_detail(True) == "answer: correct"
