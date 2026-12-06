import asyncio
import base64
from unittest.mock import AsyncMock

import pytest

from modelsaar.adapters.base import UpstreamResponse
from modelsaar.probes import run_probes
from modelsaar.registry import Deployment


@pytest.mark.parametrize(
    ("status", "answer", "expected"),
    [
        (200, "Blue, red, yellow.", "supported"),
        (200, "Yellow, red, blue.", "unknown"),
        (200, "", "unknown"),
        (400, "this model does not support video input", "unsupported"),
        (400, "context window is too small", "unknown"),
        (401, "authentication required", "unknown"),
        (503, "backend busy", "unknown"),
    ],
)
def test_probe_checks_native_video_order(status, answer, expected):
    dep = Deployment(id="local/vision", backend_id="local", backend_type="openai_compatible", model="vision")
    adapter = AsyncMock()
    body = {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": answer}}]} if status == 200 else {"error": {"message": answer}}
    adapter.chat.return_value = UpstreamResponse(status=status, body=body, headers={}, elapsed_ms=5)
    rep = asyncio.run(run_probes(adapter, dep, None, ["video_in"]))
    assert rep.results[0].value == expected
    assert dep.cap("video_in") == expected
    parts = adapter.chat.await_args.args[1]["messages"][0]["content"]
    assert parts[1]["type"] == "video_url" and "blue" not in parts[0]["text"]
    assert base64.b64decode(parts[1]["video_url"]["url"].split(",")[1])[4:8] == b"ftyp"


def test_native_video_probe_skips_ollama_inference():
    dep = Deployment(id="local/vision", backend_id="local", backend_type="ollama", model="vision")
    adapter = AsyncMock()
    rep = asyncio.run(run_probes(adapter, dep, None, ["video_in"]))
    assert rep.results[0].value == "unsupported"
    adapter.chat.assert_not_called()


@pytest.mark.parametrize("choice", [
    {"message": None},
    {"finish_reason": "stop", "message": {"role": "user", "content": "blue red yellow"}},
    {"message": {"role": "assistant", "content": "blue red yellow"}, "finish_reason": "length"},
])
def test_inconclusive_video_probe_preserves_existing_evidence(choice):
    dep = Deployment(id="v/x", backend_id="v", backend_type="openai_compatible", model="x")
    dep.set_cap("video_in", "supported", "operator", "previous verification")
    adapter = AsyncMock()
    adapter.chat.return_value = UpstreamResponse(200, {"choices": [choice]}, {}, 1)
    report = asyncio.run(run_probes(adapter, dep, None, ["video_in"]))
    assert report.results[0].value == "unknown"
    assert dep.capabilities["video_in"].provenance == "operator"
