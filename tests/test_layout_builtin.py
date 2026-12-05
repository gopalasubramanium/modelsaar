"""Gateway-side document layout, step 1 (expanded roadmap E7): the built-in classical segmentation
(``pipelines.ocr.layout.engine: builtin``). Synthetic pages drawn with Pillow: bars stand in for lines of
text. This establishes block finding and reading order on clean pages, nothing about real scans."""

from __future__ import annotations

import base64
import io

import pytest
from conftest import build_gateway, make_models

from modelsaar.config import OcrLayoutConfig, OcrPipelineConfig, PipelinesConfig
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

Image = pytest.importorskip("PIL.Image")
ImageDraw = pytest.importorskip("PIL.ImageDraw")

from modelsaar.layout_builtin import ink_mask, segment  # noqa: E402


def lines(draw, x1, x2, y, n, height=12, pitch=20, fill="black"):
    """n text lines as bars; returns the block's bounding box."""
    for i in range(n):
        draw.rectangle([x1, y + i * pitch, x2 - (40 if i == n - 1 else 0), y + i * pitch + height - 1], fill=fill)
    return [x1, y, x2, y + (n - 1) * pitch + height]


def two_column_page(bg="white", ink="black"):
    """A title across the page, then two columns with two paragraphs each. Returns (image, expected blocks
    in reading order: title, left 1, left 2, right 1, right 2)."""
    img = Image.new("RGB", (800, 700), bg)
    d = ImageDraw.Draw(img)
    d.rectangle([100, 40, 699, 63], fill=ink)
    expected = [[100, 40, 700, 64]]
    expected.append(lines(d, 60, 360, 120, 5, fill=ink))
    expected.append(lines(d, 60, 360, 270, 4, fill=ink))
    expected.append(lines(d, 440, 740, 120, 7, fill=ink))
    expected.append(lines(d, 440, 740, 320, 3, fill=ink))
    return img, expected


def close(got, want, tol=2):
    return all(abs(a - b) <= tol for a, b in zip(got, want, strict=True))


def data_url(img) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def test_title_then_columns_in_reading_order():
    img, expected = two_column_page()
    blocks = segment(img)
    assert [b["order"] for b in blocks] == [0, 1, 2, 3, 4] and all(b["label"] == "text" and b["score"] == 1.0 for b in blocks)
    for b, want in zip(blocks, expected, strict=True):
        assert close(b["bbox"], want), (b["bbox"], want)


def test_full_width_heading_stays_whole_on_a_tall_page():
    page = Image.new("L", (640, 4000), 255)
    draw = ImageDraw.Draw(page)
    draw.rectangle((65, 16, 565, 39), fill=0)
    lines(draw, 30, 270, 80, 175, fill=0)
    lines(draw, 350, 590, 80, 175, fill=0)
    blocks = segment(page)
    assert blocks[0]["bbox"] == [65, 16, 566, 40]
    assert len(blocks) == 3


def test_bands_of_columns_between_full_width_blocks_and_aligned_paragraph_breaks():
    """A title, two columns, a full-width paragraph, three columns. Each band of columns is read column by
    column — also when the paragraph breaks of neighbouring columns happen to line up — and a full-width
    block separates the bands."""
    img = Image.new("RGB", (900, 900), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([100, 40, 799, 63], fill="black")
    expected = [[100, 40, 800, 64]]
    # Two columns, two paragraphs each, with the paragraph break at the same height in both columns.
    left = [lines(d, 60, 400, 120, 3), lines(d, 60, 400, 220, 3)]
    right = [lines(d, 500, 840, 120, 3), lines(d, 500, 840, 220, 3)]
    expected += [*left, *right]
    expected.append(lines(d, 60, 840, 340, 3))
    expected += [lines(d, 60, 280, 460, 3), lines(d, 340, 560, 460, 5), lines(d, 620, 840, 460, 2)]
    blocks = segment(img)
    assert len(blocks) == len(expected), [b["bbox"] for b in blocks]
    for b, want in zip(blocks, expected, strict=True):
        assert close(b["bbox"], want), (b["bbox"], want)


def test_real_glyphs_two_columns_and_a_closing_paragraph():
    """Rendered text instead of bars: word gaps inside a line are not column gutters."""
    ImageFont = pytest.importorskip("PIL.ImageFont")
    try:
        body, title = ImageFont.load_default(size=16), ImageFont.load_default(size=30)
    except TypeError:  # an older Pillow without a scalable default font
        pytest.skip("needs Pillow with a scalable default font")
    img = Image.new("RGB", (900, 500), "white")
    d = ImageDraw.Draw(img)
    para = ["The gateway selects a deployment for", "each request from verified capability", "and measured performance. Nothing is", "sent to a remote host by default."]

    def block(x, y, text):
        for i, line in enumerate(text):
            d.text((x, y + i * 22), line, font=body, fill="black")

    d.text((120, 30), "Quarterly report on local model routing", font=title, fill="black")
    block(60, 110, para)
    block(60, 230, para[:3])
    block(500, 110, para + para[:2])
    block(500, 280, para[:2])
    d.text((60, 400), "A closing paragraph that spans the whole width of the page and follows the two columns above it.", font=body, fill="black")
    blocks = segment(img)
    assert len(blocks) == 6, [b["bbox"] for b in blocks]
    xs = [b["bbox"][0] for b in blocks]
    ys = [b["bbox"][1] for b in blocks]
    assert xs[1] < 100 and xs[2] < 100 and xs[3] > 450 and xs[4] > 450, "left column first, then the right column"
    assert ys[0] < ys[1] < ys[2] and ys[3] < ys[4] < ys[5] and blocks[5]["bbox"][2] - blocks[5]["bbox"][0] > 600


def test_lines_of_one_paragraph_stay_together_and_single_column_pages_work():
    img = Image.new("RGB", (600, 500), "white")
    d = ImageDraw.Draw(img)
    p1, p2, p3 = lines(d, 50, 550, 40, 6), lines(d, 50, 550, 200, 3), lines(d, 50, 550, 300, 8)
    blocks = segment(img)
    assert len(blocks) == 3 and all(close(b["bbox"], w) for b, w in zip(blocks, (p1, p2, p3), strict=True))
    # A wider paragraph gap setting merges the first two (gap 48 px = 4 line heights) but not at 5.
    assert len(segment(img, paragraph_gap=4.5)) <= 2


def test_light_text_on_a_dark_page_and_empty_pages():
    img, expected = two_column_page(bg="black", ink="white")
    blocks = segment(img)
    assert len(blocks) == 5 and close(blocks[0]["bbox"], expected[0]) and close(blocks[4]["bbox"], expected[4])
    assert ink_mask(img).getbbox() is not None
    assert segment(Image.new("RGB", (300, 300), "white")) == []
    speck = Image.new("RGB", (300, 300), "white")
    ImageDraw.Draw(speck).rectangle([10, 10, 12, 12], fill="black")
    assert segment(speck) == [], "a 3-pixel speck is not a text block"


def test_block_limit_is_an_error_not_a_truncation():
    img = Image.new("RGB", (400, 1200), "white")
    d = ImageDraw.Draw(img)
    for i in range(12):
        lines(d, 40, 360, 20 + i * 95, 2)
    assert len(segment(img)) == 12
    with pytest.raises(ValueError, match="more than 5 blocks"):
        segment(img, max_blocks=5)


@pytest.fixture
def ofake():
    f = FakeBackend([*make_models(), FakeModel("glm-ocr:latest", ["completion", "vision"], 8192, parameter_size="0.9B")])
    f.start()
    yield f
    f.stop()


def _gw(fake, **layout):
    return build_gateway(f"http://127.0.0.1:{fake.port}", pipelines=PipelinesConfig(ocr=OcrPipelineConfig(layout=OcrLayoutConfig(engine="builtin", **layout))))


def test_ocr_with_the_builtin_engine_needs_no_service_and_labels_its_result(ofake):
    img, expected = two_column_page()
    g = _gw(ofake)
    try:
        r = g.client.post("/v1/ocr", json={"model": "ollama/glm-ocr:latest", "image": data_url(img), "layout": True})
        if r.status_code == 422 and "role" in r.text:
            pytest.skip("the fixture gateway has no OCR-role deployment configured under this name")
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["layout_analysis"] is True and b["layout"]["engine"] == "builtin-xycut" and b["layout"]["boxes"] == 5 and b["layout"]["recognised"] == 5
        assert "not classified" in b["layout"]["note"]
        assert [x["label"] for x in b["regions"]] == ["text"] * 5 and [x["task"] for x in b["regions"]] == ["text"] * 5
        for region, want in zip(b["regions"], expected, strict=True):
            assert close(region["bbox"], want)
        assert ofake.layout_requests == [], "no layout service was called"
    finally:
        g.gw.stop()


def test_builtin_engine_bounds_and_refusals(ofake):
    img, _ = two_column_page()
    # The decoded-page limit applies before anything is decoded.
    g = _gw(ofake, max_page_pixels=100_000)
    try:
        n = len(ofake.requests)
        r = g.client.post("/v1/ocr", json={"model": "ollama/glm-ocr:latest", "image": data_url(img), "layout": True})
        assert r.status_code == 413 and r.json()["error"]["code"] == "image_too_large" and len(ofake.requests) == n
    finally:
        g.gw.stop()
    # More blocks than max_boxes: refused as a whole, nothing recognised.
    g = _gw(ofake, max_boxes=3)
    try:
        n = len(ofake.requests)
        r = g.client.post("/v1/ocr", json={"model": "ollama/glm-ocr:latest", "image": data_url(img), "layout": True})
        assert r.status_code == 422 and "more than 3 blocks" in r.text and len(ofake.requests) == n
        # An empty page has no region to recognise.
        r = g.client.post("/v1/ocr", json={"model": "ollama/glm-ocr:latest", "image": data_url(Image.new("RGB", (200, 200), "white")), "layout": True})
        assert r.status_code == 422 and r.json()["error"]["code"] == "layout_regions" and "built-in segmentation found no recognisable region" in r.text
    finally:
        g.gw.stop()
    # Without a service URL and without the builtin engine, layout stays unavailable (0.2.0 behaviour).
    g = build_gateway(f"http://127.0.0.1:{ofake.port}")
    try:
        r = g.client.post("/v1/ocr", json={"model": "ollama/glm-ocr:latest", "image": data_url(img), "layout": True})
        assert r.status_code == 501 and "engine: builtin" in r.text
    finally:
        g.gw.stop()
