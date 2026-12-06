import asyncio
import base64
import io

import av
import pytest
from conftest import build_gateway
from PIL import Image

from modelsaar.config import AliasConfig, PipelinesConfig, VideoFramesConfig
from modelsaar.protocol.openai import ProtocolError
from modelsaar.video_frames import sample_request


def clip():
    out = io.BytesIO()
    with av.open(out, "w", format="mp4") as movie:
        stream = movie.add_stream("mpeg4", rate=4)
        stream.width = stream.height = 80
        stream.pix_fmt = "yuv420p"
        for color in ["red"] * 4 + ["blue"] * 4:
            frame = av.VideoFrame.from_image(Image.new("RGB", (80, 80), color))
            for pkt in stream.encode(frame):
                movie.mux(pkt)
        for pkt in stream.encode():
            movie.mux(pkt)
    return "data:video/mp4;base64," + base64.b64encode(out.getvalue()).decode()


def request(url):
    return {"model": "auto", "modelsaar": {"video": "frames"}, "messages": [{"role": "user", "content": [
        {"type": "text", "text": "Name the first and last colours."},
        {"type": "video_url", "video_url": {"url": url}},
    ]}]}


def test_decoder_returns_ordered_first_and_last_stills():
    body = request(clip())
    n = asyncio.run(sample_request(body, VideoFramesConfig(enabled=True, frames=2), asyncio.Lock()))
    assert n == 2
    parts = body["messages"][0]["content"]
    assert parts[0]["type"] == "text"
    colors = []
    for part in parts[1:]:
        encoded = part["image_url"]["url"].removeprefix("data:image/jpeg;base64,")
        colors.append(Image.open(io.BytesIO(base64.b64decode(encoded))).getpixel((40, 40)))
    assert colors[0][0] > 220 and colors[0][2] < 20
    assert colors[1][2] > 220 and colors[1][0] < 20


def test_gateway_uses_vision_and_records_sample_count(fake):
    g = build_gateway(f"http://127.0.0.1:{fake.port}", pipelines=PipelinesConfig(video_frames=VideoFramesConfig(enabled=True, frames=2)))
    try:
        body = request(clip())
        r = g.client.post("/v1/chat/completions", json=body)
        assert r.status_code == 200, r.text
        assert r.headers["x-modelsaar-video-frames"] == "2"
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["compat"]["video_frames"] == "2" and dec["requirements"]["needs_vision"]
        assert not dec["requirements"].get("needs_video")
        del body["modelsaar"]
        assert g.client.post("/v1/chat/completions", json=body).status_code == 422
    finally:
        g.gw.stop()


def test_disabled_duration_bytes_and_malformed_video_refused():
    for config, url, status in [
        (VideoFramesConfig(), clip(), 400),
        (VideoFramesConfig(enabled=True, max_seconds=0.25), clip(), 422),
        (VideoFramesConfig(enabled=True, max_bytes=1024), "data:video/mp4;base64," + "AAAA" * 1024, 413),
        (VideoFramesConfig(enabled=True), "data:video/mp4;base64,AA==", 422),
        (VideoFramesConfig(enabled=True), "data:video/mp4;base64,zz!", 400),
    ]:
        with pytest.raises(ProtocolError) as exc:
            asyncio.run(sample_request(request(url), config, asyncio.Lock()))
        assert exc.value.status == status

def test_named_alias_samples_only_video_and_reports_frames(fake):
    g = build_gateway(
        f"http://127.0.0.1:{fake.port}",
        aliases={"auto-video-as-stills": AliasConfig(sample_video_frames=True, require_vision=True)},
        pipelines=PipelinesConfig(video_frames=VideoFramesConfig(enabled=True, frames=2)),
    )
    try:
        body = request(clip())
        del body["modelsaar"]
        body["model"] = "auto-video-as-stills"
        r = g.client.post("/v1/chat/completions", json=body)
        assert r.status_code == 200 and r.headers["x-modelsaar-video-frames"] == "2"
        assert g.decision(r.headers["x-modelsaar-request-id"])["compat"]["video_frames"] == "2"
        body["messages"][0]["content"] = "Hello"
        plain = g.client.post("/v1/chat/completions", json=body)
        assert plain.status_code == 200 and "x-modelsaar-video-frames" not in plain.headers
    finally:
        g.gw.stop()
