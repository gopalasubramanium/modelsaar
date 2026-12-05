"""Gateway-side document layout, step 1: classical page segmentation (recursive X-Y cut).

``pipelines.ocr.layout.engine: builtin`` splits a page into text blocks without any model and without any
network call, so ``"layout": true`` on ``POST /v1/ocr`` works with no layout service. It is deliberately
modest and says so in every result (``engine: "builtin-xycut"``):

* it finds blocks separated by white space on clean, upright, axis-aligned pages (typed or printed text,
  one or more columns) and orders them the way the cuts nest: top to bottom, and inside a row of columns
  left to right;
* it does **not** classify regions — every block is labelled ``text`` — so tables, formulas and figures
  are not recognised as such (use the ``service`` engine with a layout model for that);
* it does not deskew, dewarp or denoise: a rotated scan, a photo of a page or text over a picture will be
  cut badly or not at all.

Method. The page is reduced to an ink mask (Otsu threshold on the grey levels; a dark page is inverted).
A region with an ink-free vertical band wider than a column-gap threshold through all of it is cut into
columns; otherwise it is cut into horizontal bands at ink-free runs of rows at least a paragraph gap high
(so the lines of one paragraph stay together), where neighbouring bands that share a gutter stay together
as one band of columns. This repeats inside each part until neither cut applies. Projections are computed by Pillow in C (a box resize to one
pixel per row or column); no array library is needed.

Bounds: the page was already limited by ``max_page_pixels`` before decoding; the recursion depth, the
number of blocks and the minimum block size are fixed limits here; the existing crop budgets apply to the
result exactly as for a layout service's boxes.
"""

from __future__ import annotations

from typing import Any

MAX_DEPTH = 10
MIN_BLOCK_PX = 8  # a block narrower or lower than this is noise, not text
EMPTY = 2  # mean ink level (0..255) of a row/column at or below which it counts as white space


def _otsu(hist: list[int]) -> int:
    total = sum(hist)
    if total == 0:
        return 128
    sum_all = sum(i * h for i, h in enumerate(hist))
    w_b = sum_b = 0
    best, thr = -1.0, 128
    for t in range(256):
        w_b += hist[t]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += t * hist[t]
        m_b, m_f = sum_b / w_b, (sum_all - sum_b) / w_f
        var = w_b * w_f * (m_b - m_f) ** 2
        if var > best:
            best, thr = var, t
    return thr


def ink_mask(page: Any) -> Any:
    """An ``L`` image in which ink is 255 and paper is 0. ``page`` is a Pillow image."""
    grey = page.convert("L")
    hist = grey.histogram()
    thr = _otsu(hist)
    dark = sum(hist[: thr + 1])
    light = sum(hist[thr + 1 :])
    if dark <= light:  # the usual case: dark ink on light paper
        return grey.point(lambda v: 255 if v <= thr else 0)
    return grey.point(lambda v: 255 if v > thr else 0)  # light text on a dark page


def _profile(mask: Any, box: tuple[int, int, int, int], axis: str) -> list[int]:
    """Mean ink per row (axis 'y') or per column (axis 'x') of ``box``."""
    from PIL import Image

    region = mask.crop(box)
    w, h = region.size
    line = region.resize((1, h), Image.BOX) if axis == "y" else region.resize((w, 1), Image.BOX)
    return list(line.tobytes())  # mode L: one byte per row or column


def _runs(profile: list[int]) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """(ink runs, gap runs) as half-open index ranges; leading and trailing white space is not a gap."""
    ink: list[tuple[int, int]] = []
    start = None
    for i, v in enumerate(profile):
        if v > EMPTY and start is None:
            start = i
        elif v <= EMPTY and start is not None:
            ink.append((start, i))
            start = None
    if start is not None:
        ink.append((start, len(profile)))
    gaps = [(a[1], b[0]) for a, b in zip(ink, ink[1:], strict=False)]
    return ink, gaps


def _median(values: list[int]) -> float:
    s = sorted(values)
    return float(s[len(s) // 2]) if s else 0.0


def _split(extent: tuple[int, int], ink: list[tuple[int, int]], gaps: list[tuple[int, int]], min_gap: float) -> list[tuple[int, int]]:
    """Segments of ``ink`` merged across gaps smaller than ``min_gap`` (absolute coordinates)."""
    if not ink:
        return []
    out = [list(ink[0])]
    for (g0, g1), nxt in zip(gaps, ink[1:], strict=True):
        if g1 - g0 >= min_gap:
            out.append(list(nxt))
        else:
            out[-1][1] = nxt[1]
    return [(extent[0] + a, extent[0] + b) for a, b in out]


def segment(page: Any, max_blocks: int = 512, paragraph_gap: float = 1.0, column_gap: float = 2.0) -> list[dict[str, Any]]:
    """Text blocks of ``page`` in reading order: ``[{"bbox": [x1, y1, x2, y2], "label": "text", "score":
    1.0, "order": i}]``. ``paragraph_gap`` and ``column_gap`` are multiples of the region's typical line
    height: a horizontal white band at least ``paragraph_gap`` lines high separates blocks, a vertical one
    at least ``column_gap`` lines wide separates columns. Raises ValueError when the page yields more than
    ``max_blocks`` blocks (the caller reports it; nothing is truncated silently)."""
    mask = ink_mask(page)
    blocks: list[tuple[int, int, int, int]] = []
    Box = tuple[int, int, int, int]

    def analyse(box: Box) -> tuple[Box, list[tuple[int, int]], list[tuple[int, int]]] | None:
        """(tight box, horizontal bands, columns) of a region, or None when it holds no usable ink."""
        x1, y1, x2, y2 = box
        inner = mask.crop(box).getbbox()
        if inner is None:
            return None
        x1, y1, x2, y2 = x1 + inner[0], y1 + inner[1], x1 + inner[2], y1 + inner[3]
        if x2 - x1 < MIN_BLOCK_PX or y2 - y1 < MIN_BLOCK_PX:
            return None
        tight = (x1, y1, x2, y2)
        rows_ink, rows_gap = _runs(_profile(mask, tight, "y"))
        line_h = _median([b - a for a, b in rows_ink]) or float(y2 - y1)
        cols_ink, cols_gap = _runs(_profile(mask, tight, "x"))
        cols = _split((x1, x2), cols_ink, cols_gap, max(column_gap * line_h, MIN_BLOCK_PX))
        rows = _split((y1, y2), rows_ink, rows_gap, max(paragraph_gap * line_h, 2.0))
        return tight, rows, cols

    def bands(box: Box, rows: list[tuple[int, int]]) -> list[tuple[int, int]]:
        """``rows`` with neighbours merged while the merged band still has a gutter running through all of
        it. Two columns whose paragraph breaks happen to line up are one band of columns, read column by
        column; a heading or a full-width paragraph has no gutter and stays a band of its own."""
        x1, _, x2, _ = box
        out: list[tuple[int, int]] = []
        columnar = False  # whether the last band in ``out`` is split by a gutter
        for a, b in rows:
            if out and columnar:
                merged = analyse((x1, out[-1][0], x2, b))
                if merged is not None and len(merged[2]) > 1:
                    out[-1] = (out[-1][0], b)
                    continue
            own = analyse((x1, a, x2, b))
            out.append((a, b))
            columnar = own is not None and len(own[2]) > 1
        return out

    def cut(box: Box, depth: int) -> None:
        found = analyse(box)
        if found is None:
            return
        box, rows, cols = found
        x1, y1, x2, y2 = box
        if depth < MAX_DEPTH:
            # 1. A gutter through the whole region: these are columns, read left to right, each to its end.
            if len(cols) > 1:
                for a, b in cols:
                    cut((a, y1, b, y2), depth + 1)
                return
            # 2. Otherwise horizontal bands, top to bottom (paragraphs; a heading above a band of columns).
            if len(rows) > 1:
                parts = bands(box, rows)
                for a, b in parts if len(parts) > 1 else rows:
                    cut((x1, a, x2, b), depth + 1)
                return
        blocks.append(box)
        if len(blocks) > max_blocks:
            raise ValueError(f"the page yields more than {max_blocks} blocks")

    cut((0, 0, mask.size[0], mask.size[1]), 0)
    return [{"bbox": [float(v) for v in b], "label": "text", "score": 1.0, "order": i} for i, b in enumerate(blocks)]
