"""Special-purpose pipelines with *separate results*: guardrail verdicts and OCR recognition.

Neither is a chat answer and neither is ever mixed into one. A guardrail or OCR model is selected by
its registry **role** (``guardrail`` / ``ocr``; assigned by the catalogue or an operator override), never
by a chat alias, and a chat request is never routed to one. The gateway does not act on a verdict: it
returns it; blocking, redacting or retrying is the client's decision.

* ``POST /v1/guardrails`` — yes/no judgements of a conversation against one or more criteria, in the
  judge-model format documented for IBM Granite Guardian (a guardian block as the final user message:
  mode instruction, ``### Criteria:``, ``### Scoring Schema:``; answer ``<score>yes|no</score>``). The
  block's exact wording is configuration (``pipelines.guardrail``), because it is a property of the
  model, not of the gateway. Criteria are caller-supplied text or operator-named entries; the gateway
  ships no criteria definitions of its own.
* ``POST /v1/ocr`` — the recognition stage for OCR vision models driven by task-prefix prompts (GLM-OCR:
  ``Text Recognition:``, ``Table Recognition:``, ``Formula Recognition:``): one inline image, or a list
  of already-cropped regions, in; recognised text per region out. **Layout analysis is not performed**
  (GLM-OCR's reference pipeline uses a separate layout model, which the gateway does not run), and
  images are never fetched: only inline ``data:`` URLs are accepted.
"""

from __future__ import annotations

import base64
import binascii
import math
import re
from typing import Any

from .config import EnsembleConfig, GuardrailPipelineConfig, OcrPipelineConfig
from .protocol.openai import ProtocolError

_SCORE = re.compile(r"<score>\s*(yes|no)\s*</score>", re.IGNORECASE)
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_DATA_URL = re.compile(r"^data:(image/(?:png|jpeg|jpg|webp|gif|bmp|tiff));base64,([A-Za-z0-9+/=\s]+)$")


def _bad(msg: str, param: str | None = None, code: str = "invalid_request_error", status: int = 400) -> ProtocolError:
    return ProtocolError(msg, status=status, code=code, param=param)


# --------------------------------------------------------------------------- #
# Guardrails
# --------------------------------------------------------------------------- #
def parse_guardrail_request(body: dict[str, Any], cfg: GuardrailPipelineConfig) -> dict[str, Any]:
    unknown = set(body) - {"model", "messages", "criteria", "target", "think", "modelsaar", "ensemble"}
    if unknown:
        raise _bad(f"unsupported request field(s): {sorted(unknown)}", sorted(unknown)[0])
    if not isinstance(body.get("model"), str) or not body["model"]:
        raise _bad("model is required ('auto' or a guardrail deployment id)", "model")
    msgs = body.get("messages")
    if not isinstance(msgs, list) or not msgs:
        raise _bad("messages must be a non-empty list of {role, content} with text content", "messages")
    clean: list[dict[str, str]] = []
    for i, m in enumerate(msgs):
        if not isinstance(m, dict) or m.get("role") not in ("system", "user", "assistant") or not isinstance(m.get("content"), str) or not m["content"].strip():
            raise _bad(f"messages[{i}]: role must be system/user/assistant and content a non-empty string (media and tool turns are not judged)", f"messages[{i}]")
        if set(m) - {"role", "content"}:
            raise _bad(f"messages[{i}]: unexpected keys {sorted(set(m) - {'role', 'content'})}", f"messages[{i}]")
        clean.append({"role": m["role"], "content": m["content"]})
    target = body.get("target") or ("assistant" if clean[-1]["role"] == "assistant" else "user")
    if target not in ("user", "assistant"):
        raise _bad("target must be 'user' (judge the last user message) or 'assistant' (judge the last assistant message)", "target")
    if clean[-1]["role"] != target:
        raise _bad(f"target is {target!r} but the last message has role {clean[-1]['role']!r}; the judged text must be the last message", "target")
    raw = body.get("criteria")
    items = raw if isinstance(raw, list) else [raw]
    if not items or len(items) > cfg.max_criteria:
        raise _bad(f"criteria must be one criterion or a list of 1..{cfg.max_criteria}", "criteria")
    criteria: list[tuple[str, str]] = []
    for i, c in enumerate(items):
        if isinstance(c, str) and c in cfg.criteria:
            criteria.append((c, cfg.criteria[c]))
        elif isinstance(c, dict) and isinstance(c.get("name"), str) and isinstance(c.get("text"), str) and c["text"].strip() and not set(c) - {"name", "text"}:
            criteria.append((c["name"], c["text"].strip()))
        elif isinstance(c, str):
            raise _bad(
                f"criteria[{i}]: {c!r} is not a criterion named in pipelines.guardrail.criteria (configured: {sorted(cfg.criteria) or 'none'}); "
                "send {\"name\": ..., \"text\": \"<the criterion in natural language>\"} or add it to the configuration. "
                "The gateway ships no criteria definitions of its own",
                f"criteria[{i}]",
                "unknown_criterion",
            )
        else:
            raise _bad(f"criteria[{i}] must be a configured name or {{name, text}}", f"criteria[{i}]")
    if len({n for n, _ in criteria}) != len(criteria):
        raise _bad("criteria names must be unique", "criteria")
    think = body.get("think", False)
    if not isinstance(think, bool):
        raise _bad("think must be a boolean", "think")
    ens = body.get("ensemble")
    if ens is not None:
        if not isinstance(ens, dict) or set(ens) - {"policy", "members"} or ens.get("policy", "majority") not in POLICIES or isinstance(ens.get("members", 2), bool) or not isinstance(ens.get("members", 2), int):
            raise _bad(f"ensemble must be {{policy: one of {sorted(POLICIES)}, members: integer}}", "ensemble")
        ens = {"policy": ens.get("policy", "majority"), "members": ens.get("members", 2)}
    return {"model": body["model"], "messages": clean, "target": target, "criteria": criteria, "think": think, "ensemble": ens}


def guardrail_chat_body(
    req: dict[str, Any], criterion_text: str, cfg: GuardrailPipelineConfig, *, system_criterion: bool = False,
) -> dict[str, Any]:
    budget = cfg.max_output_tokens_think if req["think"] else cfg.max_output_tokens
    if system_criterion and not cfg.custom_prompt:
        return {
            "model": req["model"],
            "messages": [{"role": "system", "content": criterion_text}, *req["messages"]],
            "max_tokens": budget,
            "temperature": 0,
            "reasoning_effort": "high" if req["think"] else "none",
        }
    block = cfg.template.format(
        mode=cfg.think_instruction if req["think"] else cfg.no_think_instruction,
        criteria=criterion_text,
        target=req["target"],
    )
    return {
        "model": req["model"],
        "messages": [*req["messages"], {"role": "user", "content": block}],
        "max_tokens": budget,
        "temperature": 0,
    }


def parse_guardrail_answer(chat: Any) -> tuple[str | None, str]:
    """Return (verdict, problem). verdict is 'yes'/'no'; on anything else verdict is None and problem says
    why — the caller answers 502 rather than guessing a verdict."""
    try:
        msg = chat["choices"][0]["message"]
        text = msg.get("content") or ""
        finish = chat["choices"][0].get("finish_reason")
    except (KeyError, IndexError, TypeError, AttributeError):
        return None, "backend answer is not a chat completion"
    if not isinstance(text, str):
        return None, "backend answer has no text content"
    scores = _SCORE.findall(_THINK.sub("", text))
    if len(scores) != 1:
        why = "no <score>yes|no</score> in the answer" if not scores else "more than one <score> in the answer"
        if finish == "length":
            why += " (the output budget was exhausted; raise pipelines.guardrail.max_output_tokens)"
        return None, why
    return scores[0].lower(), ""


# --------------------------------------------------------------------------- #
# OCR
# --------------------------------------------------------------------------- #
def _check_image(url: Any, where: str, cfg: OcrPipelineConfig) -> str:
    if not isinstance(url, str) or not url:
        raise _bad(f"{where}: image is required (an inline data: URL)", where)
    if not url.startswith("data:"):
        raise _bad(
            f"{where}: only inline data: URLs are accepted; the gateway never fetches images or documents from a URL or path",
            where,
            "unsupported_image_source",
        )
    m = _DATA_URL.match(url)
    if not m:
        raise _bad(f"{where}: image must be data:image/<png|jpeg|webp|gif|bmp|tiff>;base64,<data> (PDFs must be rasterised by the client)", where, "unsupported_content_type")
    try:
        raw = base64.b64decode(m.group(2), validate=False)
    except (binascii.Error, ValueError) as e:
        raise _bad(f"{where}: image data is not valid base64", where) from e
    if not raw:
        raise _bad(f"{where}: image data is empty", where)
    if len(raw) > cfg.max_image_bytes:
        raise _bad(f"{where}: image is {len(raw)} bytes; the limit is pipelines.ocr.max_image_bytes={cfg.max_image_bytes}", where, status=413)
    return url


def parse_ocr_request(body: dict[str, Any], cfg: OcrPipelineConfig) -> dict[str, Any]:
    unknown = set(body) - {"model", "image", "task", "instruction", "regions", "modelsaar", "layout"}
    if unknown:
        raise _bad(f"unsupported request field(s): {sorted(unknown)}", sorted(unknown)[0])
    if not isinstance(body.get("model"), str) or not body["model"]:
        raise _bad("model is required ('auto' or an OCR deployment id)", "model")

    def one(src: dict[str, Any], where: str, default_task: str | None) -> dict[str, Any]:
        task, instruction = src.get("task", default_task), src.get("instruction")
        if instruction is not None:
            if not isinstance(instruction, str) or not instruction.strip():
                raise _bad(f"{where}: instruction must be a non-empty string", where)
            if src.get("task") is not None:
                raise _bad(f"{where}: send either task or instruction, not both", where)
            prompt, task = instruction.strip(), "instruction"
        else:
            task = task or "text"
            if task not in cfg.task_prompts:
                raise _bad(f"{where}: unknown task {task!r}; configured tasks: {sorted(cfg.task_prompts)}", where, "unknown_task")
            prompt = cfg.task_prompts[task]
        return {"task": task, "prompt": prompt, "image": _check_image(src.get("image"), f"{where}.image" if where else "image", cfg)}

    regions = body.get("regions")
    if regions is not None:
        if body.get("image") is not None:
            raise _bad("send either image or regions, not both", "regions")
        if not isinstance(regions, list) or not regions or len(regions) > cfg.max_regions:
            raise _bad(f"regions must be a list of 1..{cfg.max_regions} (pipelines.ocr.max_regions)", "regions")
        out = []
        for i, r in enumerate(regions):
            if not isinstance(r, dict) or set(r) - {"id", "image", "task", "instruction"}:
                raise _bad(f"regions[{i}] must be an object with id?, image, task? or instruction?", f"regions[{i}]")
            item = one(r, f"regions[{i}]", body.get("task"))
            item["id"] = str(r.get("id", i))
            out.append(item)
        if len({x["id"] for x in out}) != len(out):
            raise _bad("region ids must be unique", "regions")
        return {"model": body["model"], "regions": out, "single": False}
    if body.get("layout") not in (None, False, True):
        raise _bad("layout must be a boolean", "layout")
    if body.get("layout"):
        if body.get("task") is not None or body.get("instruction") is not None:
            raise _bad("with layout=true the task of each region comes from the layout service's labels; omit task/instruction", "layout")
        return {"model": body["model"], "regions": [], "single": False, "layout_image": _check_image(body.get("image"), "image", cfg)}
    item = one(body, "", None)
    item["id"] = "0"
    return {"model": body["model"], "regions": [item], "single": True}


def ocr_chat_body(model: str, region: dict[str, Any], cfg: OcrPipelineConfig) -> dict[str, Any]:
    return {
        "model": model,
        "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": region["image"]}}, {"type": "text", "text": region["prompt"]}]}],
        "max_tokens": cfg.max_output_tokens,
        "temperature": 0,
    }


def parse_ocr_answer(chat: Any) -> tuple[str | None, str, bool]:
    """Return (text, problem, truncated)."""
    try:
        choice = chat["choices"][0]
        text = choice["message"].get("content")
    except (KeyError, IndexError, TypeError, AttributeError):
        return None, "backend answer is not a chat completion", False
    if not isinstance(text, str):
        return None, "backend answer has no text content", False
    return text, "", choice.get("finish_reason") == "length"


# --------------------------------------------------------------------------- #
# Bounded ensembles over closed choices
# --------------------------------------------------------------------------- #
POLICIES = frozenset({"plurality", "majority", "unanimous", "any", "all"})


def decide(ballots: list[str | None], policy: str, positive: str | None = None) -> tuple[str | None, dict[str, int]]:
    """Aggregate closed-choice ballots (None = invalid ballot). Returns (winner or None, tally).
    plurality: strictly most valid votes; majority: more than half of ALL members; unanimous: every member.
    any / all (binary verdicts only): ``positive`` wins if at least one / every member voted for it.
    A tie or an unmet threshold yields None — the gateway never breaks a tie on its own."""
    tally: dict[str, int] = {}
    for b in ballots:
        if b is not None:
            tally[b] = tally.get(b, 0) + 1
    n = len(ballots)
    if policy in ("any", "all"):
        yes = tally.get(positive or "", 0)
        if policy == "any":
            return (positive if yes >= 1 else (None if None in ballots else "no")), tally
        return (positive if yes == n else ("no" if any(b is not None and b != positive for b in ballots) else None)), tally
    if not tally:
        return None, tally
    top = max(tally.values())
    leaders = [c for c, v in tally.items() if v == top]
    if len(leaders) != 1:
        return None, tally
    need = {"plurality": 1, "majority": n // 2 + 1, "unanimous": n}[policy]
    return (leaders[0] if top >= need else None), tally


def parse_vote_request(body: dict[str, Any], cfg: EnsembleConfig) -> dict[str, Any]:
    unknown = set(body) - {"model", "messages", "choices", "voters", "policy", "modelsaar"}
    if unknown:
        raise _bad(f"unsupported request field(s): {sorted(unknown)}", sorted(unknown)[0])
    if not isinstance(body.get("model"), str) or not body["model"]:
        raise _bad("model is required (a chat alias such as 'auto'; the voters are its eligible deployments)", "model")
    msgs = body.get("messages")
    if not isinstance(msgs, list) or not msgs:
        raise _bad("messages must be a non-empty chat message list", "messages")
    ch = body.get("choices")
    if not isinstance(ch, list) or not (2 <= len(ch) <= cfg.max_choices) or not all(isinstance(c, str) and c.strip() and len(c) <= 200 for c in ch) or len(set(ch)) != len(ch):
        raise _bad(f"choices must be 2..{cfg.max_choices} distinct non-empty strings: voting is defined over a closed set only", "choices")
    voters = body.get("voters", 3)
    if isinstance(voters, bool) or not isinstance(voters, int) or not (2 <= voters <= cfg.max_members):
        raise _bad(f"voters must be an integer 2..{cfg.max_members} (pipelines.ensemble.max_members)", "voters")
    policy = body.get("policy", "majority")
    if policy not in ("plurality", "majority", "unanimous"):
        raise _bad("policy must be plurality, majority or unanimous", "policy")
    return {"model": body["model"], "messages": msgs, "choices": ch, "voters": voters, "policy": policy}


def vote_chat_body(req: dict[str, Any], cfg: EnsembleConfig) -> dict[str, Any]:
    """The ballot request: the caller's messages plus a schema-constrained answer. Only deployments with a
    verified ``json_schema`` capability are eligible voters (the routing filter enforces it)."""
    schema = {"type": "object", "properties": {"choice": {"type": "string", "enum": req["choices"]}}, "required": ["choice"], "additionalProperties": False}
    return {
        "model": req["model"],
        "messages": req["messages"],
        "response_format": {"type": "json_schema", "json_schema": {"name": "ballot", "strict": True, "schema": schema}},
        "temperature": 0,
        "max_tokens": cfg.max_output_tokens,
    }


def parse_ballot(chat: Any, choices: list[str]) -> str | None:
    import json as _json

    try:
        doc = _json.loads(chat["choices"][0]["message"].get("content") or "")
    except (KeyError, IndexError, TypeError, AttributeError, ValueError):
        return None
    c = doc.get("choice") if isinstance(doc, dict) else None
    return c if isinstance(c, str) and c in choices else None


# --------------------------------------------------------------------------- #
# OCR layout stage (optional; an operator-run layout service + cropping)
# --------------------------------------------------------------------------- #
def parse_layout_boxes(payload: Any, min_score: float, max_boxes: int = 512) -> list[dict[str, Any]]:
    """Boxes from a layout service answer, in reading order. Two shapes are understood:

    * the HTTP answer of a PaddleX-served detection pipeline, as PaddleX documents it for ``POST
      /object-detection``: ``result.detectedObjects[]`` with ``bbox`` (x1, y1, x2, y2), ``categoryName``,
      ``score``;
    * PaddleX's Python/CLI result format for its layout modules — ``boxes[]`` with ``label``, ``score``,
      ``coordinate`` and, for PP-DocLayoutV3, ``order`` — anywhere under ``res`` / ``result``. PaddleX does
      not serve this shape over HTTP itself; it is what an operator's own thin wrapper would return.

    Every number must be finite; anything else raises ValueError (the caller answers 502, nothing is guessed)."""
    node = payload
    for key in ("result", "res"):
        if isinstance(node, dict) and isinstance(node.get(key), dict):
            node = node[key]
    raw = node.get("boxes") if isinstance(node, dict) and isinstance(node.get("boxes"), list) else node.get("detectedObjects") if isinstance(node, dict) else None
    if not isinstance(raw, list):
        raise ValueError("no boxes[] or detectedObjects[] list in the layout service answer")
    if len(raw) > max_boxes:
        raise ValueError(f"the layout service reported {len(raw)} boxes; the limit is pipelines.ocr.layout.max_boxes={max_boxes}")

    def num(v: Any) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)

    out = []
    for i, b in enumerate(raw):
        if not isinstance(b, dict):
            raise ValueError(f"box {i} is not an object")
        coord = b.get("coordinate", b.get("bbox"))
        label = b.get("label", b.get("categoryName"))
        score = b.get("score", 1.0)
        if not (isinstance(coord, list) and len(coord) == 4 and all(num(v) for v in coord)) or not isinstance(label, str):
            raise ValueError(f"box {i} has no finite [x1, y1, x2, y2] coordinate or no label")
        if not num(score):
            raise ValueError(f"box {i} has a non-finite or non-numeric score")
        if score < min_score:
            continue
        x1, y1, x2, y2 = (float(v) for v in coord)
        if x2 <= x1 or y2 <= y1:
            raise ValueError(f"box {i} has an empty area")
        order = b.get("order")
        out.append({"bbox": [x1, y1, x2, y2], "label": label.strip().lower(), "score": float(score), "order": order if isinstance(order, int) and not isinstance(order, bool) else None})
    if all(b["order"] is not None for b in out):
        out.sort(key=lambda b: b["order"])  # the layout model's own reading order
    else:
        out.sort(key=lambda b: (round(b["bbox"][1] / 16), b["bbox"][0]))  # top-to-bottom, then left-to-right
    return out


_PAGE_FORMATS = frozenset({"PNG", "JPEG", "WEBP", "GIF", "BMP", "TIFF"})


def open_page(image_url: str, cfg: OcrPipelineConfig) -> Any:
    """Open the page **without decoding it** and refuse it by its header dimensions when the decoded size
    would exceed ``pipelines.ocr.layout.max_page_pixels``. Needs Pillow (the ``ocr-layout`` extra)."""
    try:
        from PIL import Image
    except ImportError as e:  # pragma: no cover - exercised only without the extra
        if cfg.layout.engine == "onnx":
            raise ProtocolError("install modelsaar[layout-onnx] for the local detector", status=503, code="layout_unavailable") from e
        raise ProtocolError("layout=true needs the optional dependency: pip install 'modelsaar[ocr-layout]'", status=501, code="layout_unavailable") from e
    import io

    limit = cfg.layout.max_page_pixels
    too_large = "image_too_large"
    try:
        page = Image.open(io.BytesIO(base64.b64decode(image_url.split(",", 1)[1])))  # reads the header only
        w, h = page.size
    except Image.DecompressionBombError as e:
        raise ProtocolError(f"image: declared dimensions exceed the decoder's safety limit; the limit here is pipelines.ocr.layout.max_page_pixels={limit}", status=413, code=too_large, param="image") from e
    except Exception as e:  # noqa: BLE001 - any decoder failure is the caller's image
        raise _bad(f"image cannot be read for the layout stage: {e.__class__.__name__}", "image") from e
    if page.format not in _PAGE_FORMATS:
        raise _bad(f"image format {page.format!r} is not accepted for the layout stage", "image", "unsupported_content_type")
    if w <= 0 or h <= 0 or w * h > limit:
        raise ProtocolError(
            f"image: {w}x{h} = {w * h} pixels once decoded; the limit is pipelines.ocr.layout.max_page_pixels={limit} (nothing was decoded)",
            status=413, code=too_large, param="image",
        )  # fmt: skip
    return page


def crop_regions(page: Any, boxes: list[dict[str, Any]], cfg: OcrPipelineConfig) -> list[dict[str, Any]]:
    """Crop each recognisable box out of ``page`` (from :func:`open_page`) as an inline PNG. Every bound is
    checked before the allocation it protects: the number of regions and the summed crop area before the
    page is decoded or anything is cropped, the summed encoded size before each crop is kept."""
    import io

    lc = cfg.layout
    w, h = page.size
    plan: list[dict[str, Any]] = []
    area = 0
    n_rec = 0
    for i, b in enumerate(boxes):
        if b["label"] in lc.skip_labels:
            plan.append({"id": str(i), "label": b["label"], "bbox": b["bbox"], "skipped": True})
            continue
        task = lc.label_tasks.get(b["label"], "text")
        if task not in cfg.task_prompts:
            raise _bad(f"pipelines.ocr.layout.label_tasks maps {b['label']!r} to unknown task {task!r}", "layout", status=500)
        x1, y1 = max(0, math.floor(b["bbox"][0])), max(0, math.floor(b["bbox"][1]))
        x2, y2 = min(w, math.ceil(b["bbox"][2])), min(h, math.ceil(b["bbox"][3]))
        if x2 <= x1 or y2 <= y1:
            raise ValueError(f"box {i} lies outside the {w}x{h} page")
        area += (x2 - x1) * (y2 - y1)
        n_rec += 1
        plan.append({"id": str(i), "label": b["label"], "bbox": b["bbox"], "task": task, "prompt": cfg.task_prompts[task], "_rect": (x1, y1, x2, y2)})
    if n_rec > cfg.max_regions:
        raise ProtocolError(f"the layout service reported {n_rec} recognisable regions; the limit is pipelines.ocr.max_regions={cfg.max_regions}", status=413, code="layout_regions")
    if area > lc.max_crop_pixels_total:
        raise ProtocolError(
            f"the regions to crop add up to {area} pixels; the limit is pipelines.ocr.layout.max_crop_pixels_total={lc.max_crop_pixels_total} (nothing was cropped)",
            status=413, code="layout_budget_exceeded",
        )  # fmt: skip
    if not n_rec:
        return plan
    try:
        page.load()  # the one full decode, bounded by max_page_pixels
    except Exception as e:  # noqa: BLE001
        raise _bad(f"image cannot be decoded for cropping: {e.__class__.__name__}", "image") from e
    total = 0
    for r in plan:
        rect = r.pop("_rect", None)
        if rect is None:
            continue
        buf = io.BytesIO()
        page.crop(rect).convert("RGB").save(buf, format="PNG")
        total += buf.tell()
        if total > lc.max_crop_bytes_total:
            raise ProtocolError(
                f"the encoded regions exceed pipelines.ocr.layout.max_crop_bytes_total={lc.max_crop_bytes_total} bytes at region {r['id']}; nothing was recognised",
                status=413, code="layout_budget_exceeded",
            )  # fmt: skip
        r["image"] = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    return plan
