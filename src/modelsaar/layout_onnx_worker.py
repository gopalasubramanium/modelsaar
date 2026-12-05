"""Private CPU worker for single-file DocLayout-YOLO detectors. No network or custom operators."""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import sys

CLASS_NAMES = (
    "title",
    "plain text",
    "abandon",
    "figure",
    "figure_caption",
    "table",
    "table_caption",
    "table_footnote",
    "formula",
    "formula_caption",
)
SIZE = 1024
MAX_MODEL_BYTES = 256 * 1024 * 1024


def has_external_tensor(message) -> bool:
    """Check nested attributes, sparse initializers and functions as well as top-level initializers."""
    if message.DESCRIPTOR.full_name == "onnx.TensorProto":
        return bool(message.external_data or message.data_location)
    for descriptor, value in message.ListFields():
        if descriptor.message_type is None:
            continue
        repeated = (
            descriptor.is_repeated
            if hasattr(descriptor, "is_repeated")
            else descriptor.label == descriptor.LABEL_REPEATED
        )
        values = value if repeated else (value,)
        if any(has_external_tensor(child) for child in values):
            return True
    return False


def run() -> int:
    import numpy as np
    import onnx
    import onnxruntime as ort
    from PIL import Image

    path, digest, cutoff, max_boxes, max_pixels = sys.argv[1:]
    with open(os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)), "rb", closefd=True) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_MODEL_BYTES:
            return 3
        data = stream.read(info.st_size + 1)
    if len(data) != info.st_size or hashlib.sha256(data).hexdigest() != digest:
        return 3
    graph = onnx.load_model_from_string(data)
    if has_external_tensor(graph) or any(entry.domain not in ("", "ai.onnx") for entry in graph.opset_import):
        return 3
    del graph
    try:
        with Image.open(io.BytesIO(sys.stdin.buffer.read())) as src:
            w, h = src.size
            if w * h > int(max_pixels):
                return 2
            scale = min(SIZE / w, SIZE / h)
            rw, rh = max(1, round(w * scale)), max(1, round(h * scale))
            left, top = (SIZE - rw) // 2, (SIZE - rh) // 2
            canvas = Image.new("RGB", (SIZE, SIZE), (114, 114, 114))
            canvas.paste(src.convert("RGB").resize((rw, rh), Image.Resampling.BILINEAR), (left, top))
    except (ValueError, OSError, Image.DecompressionBombError):
        return 2
    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(data, options, providers=["CPUExecutionProvider"])
    del data
    inputs, outputs = session.get_inputs(), session.get_outputs()
    if len(inputs) != 1 or len(outputs) != 1 or inputs[0].type != "tensor(float)":
        return 3
    tensor = np.ascontiguousarray(np.asarray(canvas, dtype=np.float32).transpose(2, 0, 1)[None] / 255)
    result = session.run([outputs[0].name], {inputs[0].name: tensor})[0]
    if result.ndim != 3 or result.shape[0] != 1 or result.shape[2] != 6 or result.shape[1] > 10000:
        return 3
    boxes = []
    for row in result[0]:
        x1, y1, x2, y2, score, cls = map(float, row)
        if not np.isfinite(row).all() or not 0 <= score <= 1:
            return 3
        if score == 0 or score < float(cutoff):
            continue
        if not cls.is_integer() or not 0 <= cls < len(CLASS_NAMES) or x2 <= x1 or y2 <= y1:
            return 3
        box = [
            max(0, (x1 - left) / scale),
            max(0, (y1 - top) / scale),
            min(w, (x2 - left) / scale),
            min(h, (y2 - top) / scale),
        ]
        if box[2] <= box[0] or box[3] <= box[1]:
            continue  # entirely in the letterbox padding
        boxes.append({"label": CLASS_NAMES[int(cls)], "score": score, "bbox": box})
        if len(boxes) > int(max_boxes):
            return 4
    print(json.dumps({"boxes": boxes}, allow_nan=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run())
    except Exception:  # noqa: BLE001 - the parent handles model/runtime incompatibility without leaking paths
        sys.exit(3)
