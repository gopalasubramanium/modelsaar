"""Explicit sampling of one short, inline MP4. The decoder runs in a time-limited child."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import os
import sys
from pathlib import Path

from .config import AliasConfig, VideoFramesConfig
from .protocol.openai import ProtocolError


async def sample_request(body: dict, cfg: VideoFramesConfig, lock: asyncio.Lock, *, alias: AliasConfig | None = None) -> int:
    """Replace one video part with ordered stills, keeping all other input in place."""
    mode = (body.get("modelsaar") or {}).get("video")
    alias_sampling = mode is None and alias is not None and alias.sample_video_frames
    if mode is None and not alias_sampling:
        return 0
    clips = [
        (content, index, part)
        for message in body["messages"] if isinstance(content := message.get("content"), list)
        for index, part in enumerate(content) if part.get("type") == "video_url"
    ]
    if not clips and alias_sampling:
        return 0
    if (mode != "frames" and not alias_sampling) or not cfg.enabled:
        raise ProtocolError("frame sampling requires an explicit frame request or alias and pipelines.video_frames.enabled", param="modelsaar.video")
    if len(clips) != 1:
        raise ProtocolError("frame sampling accepts exactly one inline MP4", param="messages")
    content, index, part = clips[0]
    mime, _, data = part["video_url"]["url"].partition(",")
    if mime.lower() != "data:video/mp4;base64" or not data:
        raise ProtocolError("frame sampling requires an inline base64 MP4", param="video_url")
    if len(data) > 4 * ((cfg.max_bytes + 2) // 3):
        raise ProtocolError("video exceeds decoder input budget", status=413, param="video_url")
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ProtocolError("invalid base64 MP4", param="video_url") from exc
    if len(raw) > cfg.max_bytes:
        raise ProtocolError("video exceeds decoder input budget", status=413, param="video_url")
    if lock.locked():
        raise ProtocolError("the video decoder is busy", status=503, code="decoder_busy")
    async with lock:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-I", str(Path(__file__).with_name("video_worker.py")), str(cfg.frames), str(cfg.max_seconds),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            env={
                **{key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "LANG") if key in os.environ},
                "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
            },
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(raw), timeout=cfg.timeout_s)
        except asyncio.TimeoutError as exc:
            raise ProtocolError("video decoding exceeded its deadline", status=422, param="video_url") from exc
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
    if proc.returncode == 3:
        raise ProtocolError("install modelsaar[video-frames] in the gateway environment", status=503, code="decoder_unavailable")
    if proc.returncode != 0:
        raise ProtocolError("invalid MP4 or video exceeds the duration, resolution or frame budget", status=422, param="video_url")
    frames = json.loads(out)
    content[index:index + 1] = [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + frame}} for frame in frames
    ]
    if alias_sampling:
        content.insert(index, {"type": "text", "text": "The following ordered stills were sampled from the video. Audio was not supplied."})
    return len(frames)
