"""Private decoder entry point. Accept a self-contained MP4 on stdin; return sampled JPEGs on stdout."""
from __future__ import annotations

import base64
import io
import json
import math
import sys


def sample(data: bytes, count: int, seconds: float) -> list[str]:
    import av

    opts = {"enable_drefs": "0", "use_absolute_path": "0", "protocol_whitelist": "pipe", "max_pixels": "2073600"}
    with av.open(io.BytesIO(data), format="mov", options=opts) as container:
        if len(container.streams.video) != 1:
            raise ValueError("expected one video stream")
        stream = container.streams.video[0]
        stream.codec_context.thread_count = 1
        duration = float(stream.duration * stream.time_base) if stream.duration else (container.duration or 0) / av.time_base
        if not 0 < duration <= seconds or not 0 < stream.width * stream.height <= 2_073_600:
            raise ValueError("video dimensions or duration exceed budget")
        selected: list[str] = []
        last = None
        start = None
        previous = None
        pixels = 0
        for i, frame in enumerate(container.decode(stream)):
            pixels += frame.width * frame.height
            if i >= 900 or frame.width * frame.height > 2_073_600 or pixels > 240_000_000 or frame.time is None:
                raise ValueError("decoded video exceeds budget")
            if start is None:
                start = frame.time
            elapsed = frame.time - start
            if not math.isfinite(elapsed) or elapsed > seconds or (previous is not None and elapsed < previous):
                raise ValueError("invalid video timeline")
            previous = elapsed
            # Keep intermediate samples at uniform time intervals, reserving the last for the final frame.
            if len(selected) < count - 1 and elapsed >= len(selected) * duration / (count - 1):
                selected.append(_jpeg(frame))
                last = None
            else:
                last = frame
        if last is not None:
            selected.append(_jpeg(last))
        if not selected:
            raise ValueError("no frames")
        return selected


def _jpeg(frame) -> str:
    image = frame.to_image()
    image.thumbnail((512, 512))
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=82)
    return base64.b64encode(out.getvalue()).decode("ascii")


if __name__ == "__main__":
    if sys.platform.startswith("linux"):
        import resource

        budget = 2 * 1024**3
        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        if hard != resource.RLIM_INFINITY:
            budget = min(budget, hard)
        resource.setrlimit(resource.RLIMIT_AS, (budget, budget))
    try:
        import av  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError:
        sys.exit(3)
    try:
        print(json.dumps(sample(sys.stdin.buffer.read(), int(sys.argv[1]), float(sys.argv[2]))))
    except Exception:
        sys.exit(2)
