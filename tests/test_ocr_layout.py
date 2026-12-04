"""OCR with a layout stage: an operator-run layout service reports regions, the gateway crops and recognises."""

from __future__ import annotations

import base64
import io

import pytest
from conftest import build_gateway, make_models

from modelsaar.config import OcrLayoutConfig, OcrPipelineConfig, PipelinesConfig, SecurityConfig
from modelsaar.pipelines import parse_layout_boxes
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

Image = pytest.importorskip("PIL.Image")

BOXES = [
    {"cls_id": 1, "label": "table", "score": 0.97, "coordinate": [10.0, 120.0, 190.0, 180.0], "order": 2},
    {"cls_id": 0, "label": "doc_title", "score": 0.99, "coordinate": [10.0, 5.0, 190.0, 30.0], "order": 0},
    {"cls_id": 2, "label": "text", "score": 0.95, "coordinate": [10.0, 40.0, 190.0, 110.0], "order": 1},
    {"cls_id": 3, "label": "image", "score": 0.9, "coordinate": [100.0, 185.0, 190.0, 199.0], "order": 3},
    {"cls_id": 2, "label": "text", "score": 0.2, "coordinate": [0.0, 0.0, 5.0, 5.0], "order": 4},
]


def page() -> str:
    buf = io.BytesIO()
    Image.new("RGB", (200, 200), "white").save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


@pytest.fixture
def lfake():
    f = FakeBackend([*make_models(), FakeModel("glm-ocr:latest", ["completion", "vision"], 8192, parameter_size="0.9B")])
    f.layout_boxes = [dict(b) for b in BOXES]
    f.start()
    yield f
    f.stop()


def _gw(lfake, path="/layout-analysis", **kw):
    lay = OcrLayoutConfig(url=f"http://127.0.0.1:{lfake.port}{path}", **kw.pop("layout", {}))
    return build_gateway(f"http://127.0.0.1:{lfake.port}", pipelines=PipelinesConfig(ocr=OcrPipelineConfig(layout=lay, **kw.pop("ocr", {}))), **kw)


def test_box_parsing_reading_order_and_refusals():
    b = parse_layout_boxes({"res": {"boxes": BOXES}}, 0.5)
    assert [x["label"] for x in b] == ["doc_title", "text", "table", "image"], "the layout model's own order; low score dropped"
    no_order = [{k: v for k, v in x.items() if k != "order"} for x in BOXES[:3]]
    assert [x["label"] for x in parse_layout_boxes({"boxes": no_order}, 0.5)] == ["doc_title", "text", "table"], "fallback: top to bottom"
    assert parse_layout_boxes({"result": {"detectedObjects": [{"bbox": [0, 0, 5, 5], "categoryName": "Text", "score": 0.8}]}}, 0.5)[0]["label"] == "text"
    for bad in ({"res": {}}, {"boxes": [{"label": "text"}]}, {"boxes": [{"label": "text", "coordinate": [5, 5, 5, 9]}]}, {"boxes": ["x"]}):
        with pytest.raises(ValueError):
            parse_layout_boxes(bad, 0.5)


@pytest.mark.parametrize("path", ["/layout-analysis", "/object-detection"])
def test_layout_regions_are_cropped_recognised_in_order_and_labelled(lfake, path):
    g = _gw(lfake, path)
    try:
        r = g.client.post("/v1/ocr", json={"model": "auto", "image": page(), "layout": True})
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["layout_analysis"] is True and b["layout"]["boxes"] == 4 and b["layout"]["recognised"] == 3
        assert [s["label"] for s in b["layout"]["skipped"]] == ["image"]
        want = [("doc_title", "text"), ("text", "text"), ("table", "table")] if path == "/layout-analysis" else None
        got = [(x["label"], x["task"]) for x in b["regions"]]
        assert sorted(got) == sorted([("doc_title", "text"), ("text", "text"), ("table", "table")]) and (want is None or got == want)
        table = [x for x in b["regions"] if x["label"] == "table"][0]
        assert table["text"].startswith("| item | total |") and table["bbox"] == [10.0, 120.0, 190.0, 180.0]
        assert lfake.layout_requests[-1]["fields"] == ["image"] and lfake.layout_requests[-1]["path"] == path
        assert len([x for x in lfake.requests if x["model"] == "glm-ocr:latest"]) == 3, "one recognition per recognised region"
        assert g.decision(r.headers["x-modelsaar-request-id"])["requirements"]["signals"][-1].endswith("after layout")
    finally:
        g.gw.stop()


def test_layout_is_optional_bounded_and_never_guessed(lfake, gateway):
    # Not configured: an explicit 501; plain OCR without layout still says layout_analysis false.
    r = gateway.client.post("/v1/ocr", json={"model": "auto", "image": page(), "layout": True})
    assert r.status_code == 501 and r.json()["error"]["code"] == "layout_unavailable"
    g = _gw(lfake, ocr={"max_regions": 2})
    try:
        n = len(lfake.requests)
        r = g.client.post("/v1/ocr", json={"model": "auto", "image": page(), "layout": True})
        assert r.status_code == 413 and r.json()["error"]["code"] == "layout_regions"
        assert g.client.post("/v1/ocr", json={"model": "auto", "image": page(), "layout": True, "task": "table"}).status_code == 400
        lfake.layout_boxes = [{"label": "text", "score": 0.9, "coordinate": [500.0, 500.0, 600.0, 600.0]}]  # outside the page
        assert g.client.post("/v1/ocr", json={"model": "auto", "image": page(), "layout": True}).json()["error"]["code"] == "layout_contract_violation"
        lfake.layout_boxes = [{"label": "image", "score": 0.9, "coordinate": [0.0, 0.0, 50.0, 50.0]}]
        assert g.client.post("/v1/ocr", json={"model": "auto", "image": page(), "layout": True}).status_code == 422
        lfake.layout_boxes = None  # the service fails
        r = g.client.post("/v1/ocr", json={"model": "auto", "image": page(), "layout": True})
        assert r.status_code == 502 and r.json()["error"]["code"] == "layout_contract_violation"
        r = g.client.post("/v1/ocr", json={"model": "auto", "image": "data:image/png;base64,AAAA", "layout": True})
        assert r.status_code in (400, 502)
        assert len(lfake.requests) == n, "no recognition ran for any refused request"
        assert g.client.post("/v1/ocr", json={"model": "auto", "image": page()}).json()["layout_analysis"] is False
    finally:
        g.gw.stop()


def test_a_remote_layout_service_is_refused_under_local_only(lfake):
    g = _gw(lfake, layout={"locality": "remote"}, security=SecurityConfig(locality_mode="local_only"))
    try:
        n = len(lfake.layout_requests)
        r = g.client.post("/v1/ocr", json={"model": "auto", "image": page(), "layout": True})
        assert r.status_code == 422 and r.json()["error"]["code"] == "locality" and len(lfake.layout_requests) == n
    finally:
        g.gw.stop()


# ------------------------------------------------------------------ bounded resources (lowered limits; no load test)
def _png_header(width: int, height: int) -> str:
    """A PNG that only DECLARES its dimensions: signature, IHDR and an IDAT chunk holding a few bytes instead
    of the megabytes of pixel data the header promises."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\0" * 16))).decode()


def _counts(lfake):
    return len(lfake.layout_requests), len(lfake.requests)


def test_decoded_page_size_is_checked_from_the_header_before_any_decode_or_call(lfake):
    g = _gw(lfake, layout={"max_page_pixels": 10_000})
    try:
        before = _counts(lfake)
        r = g.client.post("/v1/ocr", json={"model": "auto", "image": page(), "layout": True})  # 200x200 = 40 000 px
        assert r.status_code == 413 and r.json()["error"]["code"] == "image_too_large" and "40000 pixels" in r.text
        assert _counts(lfake) == before, "neither the layout service nor the OCR model was contacted"
    finally:
        g.gw.stop()
    # Default limit: a tiny file that declares 9000x9000 (81 MP) is refused by its header alone. The file
    # has no pixel data, so reaching the size error at all shows that nothing tried to decode it.
    g = _gw(lfake)
    try:
        before = _counts(lfake)
        r = g.client.post("/v1/ocr", json={"model": "auto", "image": _png_header(9000, 9000), "layout": True})
        assert r.status_code == 413 and r.json()["error"]["code"] == "image_too_large" and "nothing was decoded" in r.text
        r = g.client.post("/v1/ocr", json={"model": "auto", "image": _png_header(60000, 60000), "layout": True})  # beyond the decoder's own bomb limit
        assert r.status_code == 413 and r.json()["error"]["code"] == "image_too_large"
        assert _counts(lfake) == before
        # A page within the limit whose pixel data is missing: a clean 400 after the layout call, no recognition.
        r = g.client.post("/v1/ocr", json={"model": "auto", "image": _png_header(200, 200), "layout": True})
        assert r.status_code == 400 and "cannot be decoded" in r.text and len(lfake.requests) == before[1]
    finally:
        g.gw.stop()


def test_cumulative_crop_budgets_are_enforced_before_the_allocation_they_protect(lfake):
    from modelsaar.config import OcrLayoutConfig, OcrPipelineConfig
    from modelsaar.pipelines import crop_regions, open_page, parse_layout_boxes
    from modelsaar.protocol.openai import ProtocolError

    boxes = parse_layout_boxes({"res": {"boxes": BOXES}}, 0.5)  # recognisable areas: 4500 + 12600 + 10800 = 27 900 px
    # Summed crop area: refused before the page is decoded (load() is never reached).
    cfg = OcrPipelineConfig(layout=OcrLayoutConfig(max_crop_pixels_total=20_000))
    pg = open_page(page(), cfg)
    pg.load = lambda *a, **k: (_ for _ in ()).throw(AssertionError("page was decoded before the budget check"))
    with pytest.raises(ProtocolError) as e:
        crop_regions(pg, boxes, cfg)
    assert e.value.status == 413 and e.value.code == "layout_budget_exceeded" and "27900 pixels" in e.value.message
    # Region count: also before any decode.
    cfg = OcrPipelineConfig(max_regions=2)
    pg = open_page(page(), cfg)
    pg.load = lambda *a, **k: (_ for _ in ()).throw(AssertionError("page was decoded before the region-count check"))
    with pytest.raises(ProtocolError) as e:
        crop_regions(pg, boxes, cfg)
    assert e.value.code == "layout_regions"
    # Summed encoded size: stops at the first region that crosses the budget.
    cfg = OcrPipelineConfig(layout=OcrLayoutConfig(max_crop_bytes_total=100))
    with pytest.raises(ProtocolError) as e:
        crop_regions(open_page(page(), cfg), boxes, cfg)
    assert e.value.status == 413 and e.value.code == "layout_budget_exceeded" and "max_crop_bytes_total=100" in e.value.message
    # Within generous limits the same input works, and overlapping boxes count per box (area is summed).
    out = crop_regions(open_page(page(), OcrPipelineConfig()), boxes, OcrPipelineConfig())
    assert [r.get("task") for r in out] == ["text", "text", "table", None] and all("_rect" not in r for r in out)
    # Over HTTP: typed 413s and no recognition.
    g = _gw(lfake, layout={"max_crop_pixels_total": 20_000})
    try:
        n = len(lfake.requests)
        r = g.client.post("/v1/ocr", json={"model": "auto", "image": page(), "layout": True})
        assert r.status_code == 413 and r.json()["error"]["code"] == "layout_budget_exceeded" and len(lfake.requests) == n
    finally:
        g.gw.stop()


def test_non_finite_and_oversized_layout_answers_are_rejected_cleanly(lfake):
    nan, inf = float("nan"), float("inf")
    for bad in (
        {"boxes": [{"label": "text", "score": 0.9, "coordinate": [0.0, nan, 5.0, 5.0]}]},
        {"boxes": [{"label": "text", "score": 0.9, "coordinate": [0.0, 0.0, inf, 5.0]}]},
        {"boxes": [{"label": "text", "score": nan, "coordinate": [0.0, 0.0, 5.0, 5.0]}]},
        {"boxes": [{"label": "text", "score": -inf, "coordinate": [0.0, 0.0, 5.0, 5.0]}]},
        {"boxes": [{"label": "text", "score": "high", "coordinate": [0.0, 0.0, 5.0, 5.0]}]},
        {"boxes": [{"label": "text", "score": True, "coordinate": [0.0, 0.0, 5.0, 5.0]}]},
        {"result": {"detectedObjects": [{"categoryName": "text", "score": 0.9, "bbox": [0, 0, True, 5]}]}},
    ):
        with pytest.raises(ValueError):
            parse_layout_boxes(bad, 0.5)
    with pytest.raises(ValueError, match="max_boxes=4"):
        parse_layout_boxes({"boxes": BOXES}, 0.5, max_boxes=4)
    g = _gw(lfake, layout={"max_response_bytes": 400})
    try:
        n = len(lfake.requests)
        # The service answers with JSON that carries NaN / Infinity literals.
        for raw in (b'{"res": {"boxes": [{"label": "text", "score": NaN, "coordinate": [0, 0, 5, 5]}]}}', b'{"res": {"boxes": [{"label": "text", "score": 0.9, "coordinate": [0, 0, Infinity, 5]}]}}', b"not json"):
            lfake.layout_raw = raw
            r = g.client.post("/v1/ocr", json={"model": "auto", "image": page(), "layout": True})
            assert r.status_code == 502 and r.json()["error"]["code"] == "layout_contract_violation", r.text
        lfake.layout_raw = b'{"res": {"boxes": [], "padding": "' + b"x" * 1000 + b'"}}'
        r = g.client.post("/v1/ocr", json={"model": "auto", "image": page(), "layout": True})
        assert r.status_code == 502 and "max_response_bytes=400" in r.text
        assert len(lfake.requests) == n
    finally:
        lfake.layout_raw = None
        g.gw.stop()


def test_request_extra_is_sent_and_the_documented_serving_shape_is_read(lfake):
    g = _gw(lfake, "/object-detection", layout={"request_extra": {"visualize": False}})
    try:
        r = g.client.post("/v1/ocr", json={"model": "auto", "image": page(), "layout": True})
        assert r.status_code == 200 and r.json()["layout"]["recognised"] == 3
        assert lfake.layout_requests[-1]["fields"] == ["image", "visualize"]
    finally:
        g.gw.stop()
