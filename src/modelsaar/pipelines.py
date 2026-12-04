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
import re
from typing import Any

from .config import GuardrailPipelineConfig, OcrPipelineConfig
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
    unknown = set(body) - {"model", "messages", "criteria", "target", "think", "modelsaar"}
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
    return {"model": body["model"], "messages": clean, "target": target, "criteria": criteria, "think": think}


def guardrail_chat_body(req: dict[str, Any], criterion_text: str, cfg: GuardrailPipelineConfig) -> dict[str, Any]:
    block = cfg.template.format(
        mode=cfg.think_instruction if req["think"] else cfg.no_think_instruction,
        criteria=criterion_text,
        target=req["target"],
    )
    return {
        "model": req["model"],
        "messages": [*req["messages"], {"role": "user", "content": block}],
        "max_tokens": cfg.max_output_tokens_think if req["think"] else cfg.max_output_tokens,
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
    unknown = set(body) - {"model", "image", "task", "instruction", "regions", "modelsaar"}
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
