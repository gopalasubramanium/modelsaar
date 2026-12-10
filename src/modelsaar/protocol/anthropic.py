"""Anthropic Messages API — a fail-closed translation onto the chat path.

``POST /v1/messages`` requests are translated into the gateway's chat-completions request, routed and
dispatched under exactly the same rules, and the answer is translated back. Fail-closed means:
anything that would change what the model is asked, or that depends on Anthropic-hosted state or
tools, is refused with a typed Anthropic error (HTTP 400) before any backend is contacted — server
tools (web search, code execution, computer use, bash, text editor), ``thinking`` budgets,
``top_k``, ``redacted_thinking`` blocks, document/file blocks, images inside tool results, MCP
servers, containers and unknown fields.

Two things have no chat-completions equivalent and are *recorded*, never silently dropped (they
appear as translation notes on the routing decision): ``cache_control`` markers (an advisory
performance hint; the backend manages its own cache) and ``tool_result.is_error`` (the result text
is forwarded unchanged; the flag itself is not representable).
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from .openai import ProtocolError

_TOP_LEVEL = frozenset(
    {
        "model", "max_tokens", "messages", "system", "tools", "tool_choice", "temperature", "top_p", "top_k",
        "stop_sequences", "stream", "metadata", "thinking", "service_tier", "mcp_servers", "container",
        "context_management", "output_config", "modelsaar",
    }
)  # fmt: skip
_STOP = {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use", "function_call": "tool_use", "content_filter": "refusal"}


def _bad(msg: str, param: str | None = None, code: str = "unsupported_messages_feature", remedy: str | None = None) -> ProtocolError:
    """A typed 400 refusal. A refusal of something the gateway does not translate (any code but
    ``invalid_request_error``) always carries a remedy (``error.modelsaar.remedies``): the given one, else
    removing the named field. A malformed request carries one only when given."""
    if remedy is None and code != "invalid_request_error" and param:
        remedy = f"remove `{param}` from the request; the gateway refuses what it does not translate instead of dropping it (docs/protocols.md lists what is translated)"
    return ProtocolError(msg, status=400, code=code, param=param, remedies=[remedy] if remedy else None)


def _mid(prefix: str = "msg") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:24]}"


def _cache_note(block: dict[str, Any], where: str, notes: list[str]) -> None:
    if block.get("cache_control") is not None:
        n = "cache_control is advisory; prompt caching is managed by the backend (not forwarded, no cache hit promised)"
        if n not in notes:
            notes.append(n)


def _text_blocks(content: Any, where: str, notes: list[str]) -> str:
    """A string or a list of text blocks -> one string. Anything else is refused."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        raise _bad(f"{where} must be a string or a list of text blocks", where, "invalid_request_error")
    out = []
    for i, b in enumerate(content):
        if not isinstance(b, dict) or b.get("type") != "text" or not isinstance(b.get("text"), str):
            t = b.get("type") if isinstance(b, dict) else type(b).__name__
            raise _bad(f"{where}[{i}]: only text blocks are supported here (got {t!r})", f"{where}[{i}]",
                       remedy="send only text blocks here; images and other blocks inside a tool result or system prompt are not translated")
        if set(b) - {"type", "text", "cache_control"}:
            raise _bad(f"{where}[{i}]: unsupported keys {sorted(set(b) - {'type', 'text', 'cache_control'})} (citations are not translated)", f"{where}[{i}]",
                       remedy=f"remove {sorted(set(b) - {'type', 'text', 'cache_control'})} from the text block")
        _cache_note(b, where, notes)
        out.append(b["text"])
    return "\n\n".join(out)


def _image(block: dict[str, Any], loc: str) -> dict[str, Any]:
    src = block.get("source")
    if not isinstance(src, dict):
        raise _bad(f"{loc}: image block requires a source", loc, "invalid_request_error")
    if src.get("type") == "base64" and isinstance(src.get("data"), str) and isinstance(src.get("media_type"), str):
        return {"type": "image_url", "image_url": {"url": f"data:{src['media_type']};base64,{src['data']}"}}
    if src.get("type") == "url" and isinstance(src.get("url"), str):
        # Passed on as an external URL: the routing layer refuses to fetch it and excludes backends that would.
        return {"type": "image_url", "image_url": {"url": src["url"]}}
    raise _bad(f"{loc}: image source type {src.get('type')!r} is not supported (file ids need Anthropic's file store)", loc,
               remedy="send the image inline as a base64 source (or a url source)")


def messages_to_chat(body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    unknown = set(body) - _TOP_LEVEL
    if unknown:
        raise _bad(f"unsupported request field(s): {sorted(unknown)}", sorted(unknown)[0], remedy=f"remove {sorted(unknown)} from the request")
    if not isinstance(body.get("model"), str) or not body["model"]:
        raise _bad("model is required", "model", "invalid_request_error")
    mt = body.get("max_tokens")
    if not isinstance(mt, int) or isinstance(mt, bool) or mt < 1:
        raise _bad("max_tokens is required and must be a positive integer", "max_tokens", "invalid_request_error")
    if body.get("top_k") is not None:
        raise _bad("top_k has no chat-completions equivalent on this gateway and is not silently dropped", "top_k",
                   remedy="omit top_k (temperature and top_p are translated)")
    th = body.get("thinking")
    if th is not None and not (isinstance(th, dict) and th.get("type") == "disabled"):
        raise _bad(
            "thinking budgets are an Anthropic-model contract and are not translated; omit `thinking` (a local "
            "deployment decides its own reasoning) or send {\"type\": \"disabled\"}",
            "thinking",
            remedy="omit `thinking` or send {\"type\": \"disabled\"}; a local deployment decides its own reasoning",
        )
    for k in ("mcp_servers", "container", "context_management", "output_config", "service_tier"):
        if body.get(k):
            raise _bad(f"{k} needs Anthropic-hosted functionality and is not supported", k, remedy=f"omit `{k}`")
    notes: list[str] = []
    messages: list[dict[str, Any]] = []
    if body.get("system") is not None:
        messages.append({"role": "system", "content": _text_blocks(body["system"], "system", notes)})
    raw = body.get("messages")
    if not isinstance(raw, list) or not raw:
        raise _bad("messages must be a non-empty list", "messages", "invalid_request_error")
    for i, m in enumerate(raw):
        loc = f"messages[{i}]"
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
            raise _bad(f"{loc}: role must be user or assistant", loc, "invalid_request_error",
                       remedy="put system instructions in the top-level `system` field; messages take only user and assistant roles")
        role, content = m["role"], m.get("content")
        if isinstance(content, str):
            messages.append({"role": role, "content": content})
            continue
        if not isinstance(content, list) or not content:
            raise _bad(f"{loc}: content must be a string or a non-empty list of blocks", loc, "invalid_request_error")
        parts: list[dict[str, Any]] = []
        tool_calls: list[dict[str, Any]] = []
        tool_results: list[dict[str, Any]] = []
        reasoning: list[str] = []
        for j, b in enumerate(content):
            bloc = f"{loc}.content[{j}]"
            if not isinstance(b, dict):
                raise _bad(f"{bloc}: content block must be an object", bloc, "invalid_request_error")
            t = b.get("type")
            _cache_note(b, bloc, notes)
            if t == "text":
                if not isinstance(b.get("text"), str):
                    raise _bad(f"{bloc}: text block requires a string 'text'", bloc, "invalid_request_error")
                if b.get("citations"):
                    raise _bad(f"{bloc}: citations are not translated", bloc, remedy="remove `citations` from the text block")
                parts.append({"type": "text", "text": b["text"]})
            elif t == "image" and role == "user":
                parts.append(_image(b, bloc))
            elif t == "tool_use" and role == "assistant":
                if not (isinstance(b.get("id"), str) and isinstance(b.get("name"), str) and isinstance(b.get("input"), dict)):
                    raise _bad(f"{bloc}: tool_use requires id, name and input (object)", bloc, "invalid_request_error")
                tool_calls.append({"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b["input"], separators=(",", ":"), ensure_ascii=False)}})
            elif t == "tool_result" and role == "user":
                if not isinstance(b.get("tool_use_id"), str) or not b["tool_use_id"]:
                    raise _bad(f"{bloc}: tool_result requires tool_use_id", bloc, "invalid_request_error")
                c = b.get("content", "")
                text = _text_blocks(c if c is not None else "", f"{bloc}.content", notes)
                if b.get("is_error"):
                    notes.append("tool_result.is_error is not representable in chat completions; the result text is forwarded unchanged")
                tool_results.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": text})
            elif t == "thinking" and role == "assistant":
                if not isinstance(b.get("thinking"), str):
                    raise _bad(f"{bloc}: thinking block requires 'thinking' text", bloc, "invalid_request_error")
                reasoning.append(b["thinking"])
                if b.get("signature"):
                    n = "thinking.signature is Anthropic-specific verification state; a local deployment cannot verify it (not forwarded)"
                    if n not in notes:
                        notes.append(n)
            elif t == "redacted_thinking":
                raise _bad(f"{bloc}: redacted_thinking is opaque provider state and cannot be consumed by another deployment", bloc, "unsupported_stateful_feature",
                           remedy="remove redacted_thinking blocks from the history, or start a new conversation")
            else:
                raise _bad(
                    f"{bloc}: unsupported content block type {t!r} for role {role} (supported: text, image, tool_use, "
                    "tool_result, thinking; documents, files and server-tool blocks are not forwarded)",
                    bloc,
                    "unsupported_content_type",
                    remedy="send text, image (base64), tool_use, tool_result or thinking blocks; extract a document's text in the client first",
                )
        if role == "user":
            # Tool results first (they answer the previous assistant turn), then any accompanying user text.
            messages.extend(tool_results)
            if parts:
                only_text = all(p["type"] == "text" for p in parts)
                messages.append({"role": "user", "content": "\n\n".join(p["text"] for p in parts) if only_text else parts})
        else:
            msg: dict[str, Any] = {"role": "assistant", "content": "".join(p["text"] for p in parts) if parts else None}
            if tool_calls:
                msg["tool_calls"] = tool_calls
            if reasoning:
                msg["reasoning_content"] = "".join(reasoning)
            messages.append(msg)

    chat: dict[str, Any] = {"model": body["model"], "messages": messages, "max_tokens": mt}
    tools = body.get("tools")
    if tools:
        if not isinstance(tools, list):
            raise _bad("tools must be a list", "tools", "invalid_request_error")
        out_tools = []
        for i, t in enumerate(tools):
            loc = f"tools[{i}]"
            if not isinstance(t, dict):
                raise _bad(f"{loc}: tool must be an object", loc, "invalid_request_error")
            if t.get("type") not in (None, "custom"):
                raise _bad(
                    f"{loc}: tool type {t.get('type')!r} is an Anthropic server/client-defined tool; the gateway executes "
                    "no tools and supports only custom tools with an input_schema",
                    loc,
                    remedy="declare it as a custom tool (name, description, input_schema) that your client executes, or remove it",
                )
            if not isinstance(t.get("name"), str) or not isinstance(t.get("input_schema"), dict):
                raise _bad(f"{loc}: custom tool requires name and input_schema", loc, "invalid_request_error")
            extra = set(t) - {"type", "name", "description", "input_schema", "cache_control"}
            if extra:
                raise _bad(f"{loc}: unsupported keys {sorted(extra)}", loc, remedy=f"remove {sorted(extra)} from the tool definition")
            _cache_note(t, loc, notes)
            fn: dict[str, Any] = {"name": t["name"], "parameters": t["input_schema"]}
            if t.get("description") is not None:
                fn["description"] = t["description"]
            out_tools.append({"type": "function", "function": fn})
        chat["tools"] = out_tools
    tc = body.get("tool_choice")
    if tc is not None:
        if not isinstance(tc, dict) or tc.get("type") not in ("auto", "any", "tool", "none"):
            raise _bad("tool_choice.type must be auto, any, tool or none", "tool_choice", "invalid_request_error")
        if tc["type"] == "tool":
            if not isinstance(tc.get("name"), str):
                raise _bad("tool_choice type tool requires a name", "tool_choice", "invalid_request_error")
            chat["tool_choice"] = {"type": "function", "function": {"name": tc["name"]}}
        else:
            chat["tool_choice"] = {"auto": "auto", "any": "required", "none": "none"}[tc["type"]]
        if tc.get("disable_parallel_tool_use") is not None:
            chat["parallel_tool_calls"] = not bool(tc["disable_parallel_tool_use"])
    for src, dst in (("temperature", "temperature"), ("top_p", "top_p"), ("modelsaar", "modelsaar")):
        if body.get(src) is not None:
            chat[dst] = body[src]
    ss = body.get("stop_sequences")
    if ss:
        if not isinstance(ss, list) or not all(isinstance(s, str) for s in ss):
            raise _bad("stop_sequences must be a list of strings", "stop_sequences", "invalid_request_error")
        chat["stop"] = ss
    md = body.get("metadata")
    if md is not None:
        if not isinstance(md, dict) or set(md) - {"user_id"}:
            raise _bad("metadata supports only user_id", "metadata", remedy="send only metadata.user_id")
        if md.get("user_id") is not None:
            chat["user"] = str(md["user_id"])
    if body.get("stream"):
        chat["stream"] = True
    return chat, {"model": body["model"], "notes": notes, "stop_sequences": list(ss or [])}


# --------------------------------------------------------------------------- #
def _usage(u: Any) -> dict[str, int]:
    u = u if isinstance(u, dict) else {}
    return {"input_tokens": int(u.get("prompt_tokens") or 0), "output_tokens": int(u.get("completion_tokens") or 0)}


def chat_to_message(chat: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    """Non-streaming chat completion -> Anthropic message. Raises ValueError when a tool call's
    arguments are not a JSON object (``tool_use.input`` must be one; nothing is invented)."""
    choice = (chat.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    content: list[dict[str, Any]] = []
    rc = msg.get("reasoning_content") or msg.get("reasoning")
    if isinstance(rc, str) and rc:
        content.append({"type": "thinking", "thinking": rc, "signature": ""})
    text = msg.get("content")
    if isinstance(text, list):
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict) and p.get("type") == "text")
    if isinstance(text, str) and text:
        content.append({"type": "text", "text": text})
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") if isinstance(tc, dict) else None
        if not isinstance(fn, dict) or not tc.get("id") or not isinstance(fn.get("name"), str):
            raise ValueError("upstream tool call without id/name cannot be represented as a tool_use block")
        args = fn.get("arguments")
        try:
            parsed = json.loads(args) if isinstance(args, str) else args
        except json.JSONDecodeError as e:
            raise ValueError(f"upstream tool-call arguments are not valid JSON ({e.msg})") from e
        if parsed is None or parsed == "":
            parsed = {}
        if not isinstance(parsed, dict):
            raise ValueError("upstream tool-call arguments are not a JSON object")
        content.append({"type": "tool_use", "id": str(tc["id"]), "name": fn["name"], "input": parsed})
    fr = choice.get("finish_reason")
    return {
        "id": _mid(),
        "type": "message",
        "role": "assistant",
        "model": ctx["model"],
        "content": content,
        "stop_reason": _STOP.get(fr or "stop", "end_turn"),
        "stop_sequence": None,
        "usage": _usage(chat.get("usage")),
    }


_ERR_TYPES = {400: "invalid_request_error", 401: "authentication_error", 403: "permission_error", 404: "not_found_error", 413: "request_too_large", 429: "rate_limit_error", 503: "overloaded_error"}


def error_to_anthropic(status: int, body: Any) -> dict[str, Any]:
    """OpenAI-style error envelope -> Anthropic error envelope. The gateway's own code and diagnostic
    block (``modelsaar``: request id, blockers, remedies) are preserved."""
    e = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
    err: dict[str, Any] = {"type": _ERR_TYPES.get(status, "invalid_request_error" if status < 500 else "api_error"), "message": e.get("message") or "error"}
    if e.get("code"):
        err["code"] = e["code"]
    if e.get("param"):
        err["param"] = e["param"]
    if isinstance(e.get("modelsaar"), dict):
        err["modelsaar"] = e["modelsaar"]
    return {"type": "error", "error": err}


class MessagesStreamTranslator:
    """Chat-completion chunks -> Anthropic streaming events. Content blocks are opened and closed
    strictly in order (thinking, text, one block per tool call); a post-commit upstream failure
    becomes an ``error`` event and no ``message_stop`` — never a fabricated ending."""

    def __init__(self, ctx: dict[str, Any]) -> None:
        self.ctx = ctx
        self.id = _mid()
        self.started = False
        self.index = -1
        self.open: str | None = None  # "thinking" | "text" | "tool"
        self.tools: dict[int, dict[str, str]] = {}  # chat tool index -> buffered {id, name, args}
        self.finish_reason: str | None = None
        self.usage = {"input_tokens": 0, "output_tokens": 0}
        self.closed = False
        self.created = int(time.time())

    @staticmethod
    def _ev(name: str, data: dict[str, Any]) -> bytes:
        return f"event: {name}\ndata: {json.dumps(data, separators=(',', ':'), ensure_ascii=False)}\n\n".encode()

    def _start(self) -> list[bytes]:
        if self.started:
            return []
        self.started = True
        m = {"id": self.id, "type": "message", "role": "assistant", "model": self.ctx["model"], "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 0, "output_tokens": 0}}
        return [self._ev("message_start", {"type": "message_start", "message": m})]

    def _close_open(self) -> list[bytes]:
        if self.open is None:
            return []
        self.open = None
        return [self._ev("content_block_stop", {"type": "content_block_stop", "index": self.index})]

    def _open(self, kind: str, block: dict[str, Any]) -> list[bytes]:
        out = self._close_open()
        self.index += 1
        self.open = kind
        out.append(self._ev("content_block_start", {"type": "content_block_start", "index": self.index, "content_block": block}))
        return out

    def feed(self, chunk: dict[str, Any]) -> list[bytes]:
        out = self._start()
        if isinstance(chunk.get("usage"), dict):
            self.usage = _usage(chunk["usage"])
        for ch in chunk.get("choices") or []:
            delta = ch.get("delta") or {}
            rc = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(rc, str) and rc:
                if self.open != "thinking":
                    out += self._open("thinking", {"type": "thinking", "thinking": "", "signature": ""})
                out.append(self._ev("content_block_delta", {"type": "content_block_delta", "index": self.index, "delta": {"type": "thinking_delta", "thinking": rc}}))
            text = delta.get("content")
            if isinstance(text, str) and text:
                if self.open != "text":
                    out += self._open("text", {"type": "text", "text": ""})
                out.append(self._ev("content_block_delta", {"type": "content_block_delta", "index": self.index, "delta": {"type": "text_delta", "text": text}}))
            for tc in delta.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                # Chat tool-call deltas may interleave across indexes; Anthropic content blocks are strictly
                # sequential. Arguments are therefore buffered per call and each tool_use block is emitted
                # whole (start, one input_json_delta, stop) at the end of the turn, in index order.
                fn = tc.get("function") or {}
                st = self.tools.setdefault(tc.get("index", 0), {"id": "", "name": "", "args": ""})
                if tc.get("id") and not st["id"]:
                    st["id"] = str(tc["id"])
                if fn.get("name") and not st["name"]:
                    st["name"] = fn["name"]
                if isinstance(fn.get("arguments"), str):
                    st["args"] += fn["arguments"]
            if ch.get("finish_reason"):
                self.finish_reason = ch["finish_reason"]
        return out

    def error(self, err: dict[str, Any]) -> list[bytes]:
        out = self._start()
        self.closed = True
        out.append(self._ev("error", error_to_anthropic(502, err)))
        return out

    def finish(self) -> list[bytes]:
        if self.closed:
            return []
        self.closed = True
        out = self._start() + self._close_open()
        for idx in sorted(self.tools):
            st = self.tools[idx]
            out += self._open("tool", {"type": "tool_use", "id": st["id"] or _mid("toolu"), "name": st["name"], "input": {}})
            if st["args"]:
                out.append(self._ev("content_block_delta", {"type": "content_block_delta", "index": self.index, "delta": {"type": "input_json_delta", "partial_json": st["args"]}}))
            out += self._close_open()
        out.append(
            self._ev(
                "message_delta",
                {"type": "message_delta", "delta": {"stop_reason": _STOP.get(self.finish_reason or "stop", "end_turn"), "stop_sequence": None}, "usage": {"output_tokens": self.usage["output_tokens"], "input_tokens": self.usage["input_tokens"]}},
            )
        )
        out.append(self._ev("message_stop", {"type": "message_stop"}))
        return out
