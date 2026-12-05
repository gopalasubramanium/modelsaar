"""The normal OCR endpoint executes a pinned generated detector and refuses unusable models before OCR."""

from __future__ import annotations

import base64
import hashlib
import io

import pytest
from conftest import build_gateway
from PIL import Image

from modelsaar.config import OcrLayoutConfig, OcrPipelineConfig, PipelinesConfig
from modelsaar.testing.fakebackend import FakeBackend, FakeModel


@pytest.fixture
def detector(tmp_path):
    onnx = pytest.importorskip("onnx")
    pytest.importorskip("onnxruntime")
    h, t = onnx.helper, onnx.TensorProto.FLOAT
    ins = h.make_tensor_value_info("pixels", t, [1, 3, 1024, 1024])
    out = h.make_tensor_value_info("detections", t, [1, 2, 6])
    values = h.make_tensor("known", t, [1, 2, 6], [64, 320, 320, 512, 0.9, 0, 384, 520, 576, 640, 0.8, 5])
    graph = h.make_graph(
        [h.make_node("Constant", [], ["detections"], value=values)], "known regions", [ins], [out]
    )
    data = h.make_model(graph, opset_imports=[h.make_opsetid("", 17)], ir_version=8).SerializeToString()
    path = tmp_path / "example.onnx"
    path.write_bytes(data)
    return path, hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize(
    "case,status",
    [("ok", 200), ("digest", 503), ("missing", 503), ("limit", 413), ("empty", 422), ("timeout", 504)],
)
def test_onnx_ocr(case, status, detector):
    path, digest = detector
    changes = {"limit": {"max_boxes": 1}, "empty": {"min_score": 0.99}, "timeout": {"timeout_s": 0.001}}
    layout = OcrLayoutConfig(
        engine="onnx",
        onnx_path=str(path if case != "missing" else path.with_suffix(".absent")),
        onnx_sha256="0" * 64 if case == "digest" else digest,
        **changes.get(case, {}),
    )
    fake = FakeBackend([FakeModel("glm-ocr:latest", ["completion", "vision"], 8192, parameter_size="0.9B")])
    fake.start()
    try:
        gateway = build_gateway(
            f"http://127.0.0.1:{fake.port}", pipelines=PipelinesConfig(ocr=OcrPipelineConfig(layout=layout))
        )
        try:
            raw = io.BytesIO()
            Image.new("RGB", (256, 128), "white").save(raw, format="PNG")
            initial = len(fake.requests)
            r = gateway.client.post(
                "/v1/ocr",
                json={
                    "model": "ollama/glm-ocr:latest",
                    "layout": True,
                    "image": "data:image/png;base64," + base64.b64encode(raw.getvalue()).decode(),
                },
            )
            assert r.status_code == status, r.text
            if status == 200:
                assert r.json()["layout"]["model_sha256"] == digest
                assert [(v["label"], v["task"], v["bbox"]) for v in r.json()["regions"]] == [
                    ("title", "text", [16, 16, 80, 64]),
                    ("table", "table", [96, 66, 144, 96]),
                ]
            else:
                assert len(fake.requests) == initial
        finally:
            gateway.gw.stop()
    finally:
        fake.stop()
