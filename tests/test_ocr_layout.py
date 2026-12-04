"""OCR with a layout stage: an operator-run layout service reports regions, the gateway crops and recognises."""

from __future__ import annotations

import base64
import io

import pytest

from modelsaar.config import OcrLayoutConfig, OcrPipelineConfig, PipelinesConfig, SecurityConfig
from modelsaar.pipelines import parse_layout_boxes
from modelsaar.testing.fakebackend import FakeBackend, FakeModel
from tests.conftest import build_gateway, make_models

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
