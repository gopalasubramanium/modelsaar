"""Run one operator-configured detector per gateway, with a deadline and bounded output."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
from pathlib import Path

from .config import OcrLayoutConfig
from .pipelines import parse_layout_boxes
from .protocol.openai import ProtocolError


async def detect(image_url: str, cfg: OcrLayoutConfig, lock: asyncio.Lock) -> list[dict]:
    if not cfg.onnx_path or not Path(cfg.onnx_path).is_absolute() or not cfg.onnx_sha256:
        raise ProtocolError(
            "set an absolute onnx_path and its onnx_sha256", status=503, code="layout_unavailable"
        )
    if lock.locked():
        raise ProtocolError("the layout detector is busy", status=503, code="layout_busy")
    raw = base64.b64decode(image_url.split(",", 1)[1], validate=True)
    async with lock:
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            str(Path(__file__).with_name("layout_onnx_worker.py")),
            cfg.onnx_path,
            cfg.onnx_sha256,
            str(cfg.min_score),
            str(cfg.max_boxes),
            str(cfg.max_page_pixels),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={
                **{k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "LANG") if k in os.environ},
                "OPENBLAS_NUM_THREADS": "1",
                "OMP_NUM_THREADS": "1",
            },
        )
        try:
            stdout, _ = await asyncio.wait_for(child.communicate(raw), timeout=cfg.timeout_s)
        except asyncio.TimeoutError as exc:
            raise ProtocolError(
                "layout detector exceeded its deadline", status=504, code="layout_timeout"
            ) from exc
        finally:
            if child.returncode is None:
                try:
                    child.kill()
                except ProcessLookupError:
                    pass
                await child.wait()
    if child.returncode == 2:
        raise ProtocolError("page could not be decoded for layout", status=400, param="image")
    if child.returncode == 4:
        raise ProtocolError("layout detector exceeded the box budget", status=413, code="layout_regions")
    if child.returncode != 0:
        raise ProtocolError(
            "check the layout-onnx extra, operator model file, digest and detector contract",
            status=503,
            code="layout_unavailable",
        )
    if len(stdout) > cfg.max_response_bytes:
        raise ProtocolError("layout detector exceeded the response budget", status=413, code="layout_regions")
    return parse_layout_boxes(json.loads(stdout), cfg.min_score, cfg.max_boxes)
