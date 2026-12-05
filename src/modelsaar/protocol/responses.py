"""OpenAI Responses API — a *stateless*, fail-closed translation onto the chat path.

The gateway keeps no response store and no conversation state. The supported contract is therefore
the subset of ``POST /v1/responses`` that is fully described by the request itself:

* ``input`` as a string or a list of message / ``function_call`` / ``function_call_output`` /
  plain-text ``reasoning`` items, ``instructions``, function tools, ``tool_choice``, ``text.format``
  (text, json_object, json_schema), ``max_output_tokens``, sampling parameters, ``reasoning.effort``,
  ``stream``.
* Everything that needs server-side state or a hosted tool is refused with a typed 400 *before* any
  backend is contacted: ``previous_response_id``, ``conversation``, ``store: true``, ``background``,
  ``include``, ``prompt`` templates, ``truncation: auto`` (the gateway never truncates history),
  built-in tools (web search, code interpreter, computer use, image generation — and file search and
  MCP unless the operator enabled the hosted-tool catalogue; hosted_tools.py),
  ``item_reference`` items, file inputs and encrypted reasoning items.

The translated request goes through exactly the same routing, eligibility, admission and
commitment rules as ``/v1/chat/completions``; nothing is renamed to look stateful: the response
object always reports ``"store": false`` and ``"previous_response_id": null``.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from .openai import ProtocolError

_TOP_LEVEL = frozenset(
    {
        "model", "input", "instructions", "tools", "tool_choice", "parallel_tool_calls", "max_output_tokens",
        "temperature", "top_p", "stream", "text", "reasoning", "metadata", "user", "store", "previous_response_id",
        "conversation", "background", "include", "truncation", "prompt", "stream_options", "modelsaar",
        "prompt_cache_key", "service_tier", "safety_identifier", "top_logprobs", "max_tool_calls",
    }
)  # fmt: skip
_STATEFUL = {
    "previous_response_id": "the gateway stores no responses; send the full conversation in `input`",
    "conversation": "the gateway stores no conversations; send the full conversation in `input`",
    "prompt": "stored prompt templates do not exist on this gateway",
}
_ROLES = {"user", "assistant", "system", "developer"}


def _bad(msg: str, param: str | None = None, code: str = "unsupported_responses_feature") -> ProtocolError:
    return ProtocolError(msg, status=400, code=code, param=param)


def _rid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:24]}"


def _parts_to_chat(parts: Any, role: str, where: str) -> Any:
    """Responses content parts -> chat content (a string when every part is text)."""
    if isinstance(parts, str):
        return parts
    if not isinstance(parts, list):
        raise _bad(f"{where}: content must be a string or a list of content parts", where, "invalid_request_error")
    out: list[dict[str, Any]] = []
    for i, p in enumerate(parts):
        loc = f"{where}.content[{i}]"
        if not isinstance(p, dict):
            raise _bad(f"{loc}: content part must be an object", loc, "invalid_request_error")
        t = p.get("type")
        if t in ("input_text", "output_text", "text"):
            if not isinstance(p.get("text"), str):
                raise _bad(f"{loc}: {t} requires a string 'text'", loc, "invalid_request_error")
            out.append({"type": "text", "text": p["text"]})
        elif t == "input_image":
            if role == "assistant":
                raise _bad(f"{loc}: input_image is not valid in an assistant message", loc, "invalid_request_error")
            if p.get("file_id"):
                raise _bad(f"{loc}: input_image.file_id needs a file store, which this gateway does not have", loc)
            url = p.get("image_url")
            if not isinstance(url, str) or not url:
                raise _bad(f"{loc}: input_image requires image_url (string)", loc, "invalid_request_error")
            iu: dict[str, Any] = {"url": url}
            if p.get("detail") is not None:
                iu["detail"] = p["detail"]
            out.append({"type": "image_url", "image_url": iu})
        elif t == "refusal":
            raise _bad(f"{loc}: refusal parts cannot be replayed through chat completions", loc)
        else:
            raise _bad(
                f"{loc}: unsupported content part type {t!r} (supported: input_text, output_text, input_image); "
                "files and audio are not forwarded",
                loc,
                "unsupported_content_type",
            )
    if all(p["type"] == "text" for p in out):
        return "".join(p["text"] for p in out) if len(out) != 1 else out[0]["text"]
    return out


def _tools_to_chat(tools: Any) -> list[dict[str, Any]]:
    if not isinstance(tools, list):
        raise _bad("tools must be a list", "tools", "invalid_request_error")
    out = []
    for i, t in enumerate(tools):
        loc = f"tools[{i}]"
        if not isinstance(t, dict) or t.get("type") != "function":
            kind = t.get("type") if isinstance(t, dict) else type(t).__name__
            raise _bad(
                f"{loc}: tool type {kind!r} is not offered by this gateway. Client-executed `function` tools are always "
                "supported; hosted tools exist only as the operator's catalogue (file_search, modelsaar_http, mcp) and only "
                "when hosted_tools.enabled is set (docs/hosted-tools.md). There is no code interpreter, shell, computer use, "
                "image generation or open web search",
                loc,
            )
        if not isinstance(t.get("name"), str) or not t["name"]:
            raise _bad(f"{loc}: function tool requires a name", loc, "invalid_request_error")
        extra = set(t) - {"type", "name", "description", "parameters", "strict"}
        if extra:
            raise _bad(f"{loc}: unsupported keys {sorted(extra)}", loc)
        fn: dict[str, Any] = {"name": t["name"]}
        for k in ("description", "parameters", "strict"):
            if t.get(k) is not None:
                fn[k] = t[k]
        out.append({"type": "function", "function": fn})
    return out


def _tool_choice_to_chat(tc: Any) -> Any:
    if tc in ("auto", "none", "required"):
        return tc
    if isinstance(tc, dict) and tc.get("type") == "function" and isinstance(tc.get("name"), str):
        return {"type": "function", "function": {"name": tc["name"]}}
    raise _bad("tool_choice must be auto, none, required or {type: function, name}; hosted tool choices are not supported", "tool_choice")


# --------------------------------------------------------------------------- #
# Hosted tool items (opt-in hosted tools; hosted_tools.py)
# --------------------------------------------------------------------------- #
# A hosted call is one output item that carries the call AND its result. The model saw it as an
# ordinary function call followed by a tool message; these helpers are the one definition of that
# mapping, used while the loop runs and whenever the item is replayed as history (a later request's
# `input`, a stored response, a conversation).
HOSTED_ITEM_TYPES = ("file_search_call", "mcp_call", "modelsaar_http_call")
HOSTED_ITEM_PREFIX = {"file_search_call": "fs", "mcp_call": "mcp", "modelsaar_http_call": "http"}


def hosted_item_function(item: dict[str, Any]) -> str:
    """The function name the model called for this item."""
    t = item.get("type")
    if t == "file_search_call":
        return "file_search"
    if t == "mcp_call":
        return f"{item.get('server_label')}__{item.get('name')}"
    return str(item.get("name"))


def hosted_item_arguments(item: dict[str, Any]) -> str:
    if item.get("type") == "file_search_call":
        queries = item.get("queries") or [""]
        return json.dumps({"query": queries[0]}, ensure_ascii=False)
    return item.get("arguments") if isinstance(item.get("arguments"), str) else "{}"


def hosted_item_text(item: dict[str, Any]) -> str:
    """The tool message the model is given for this item: the result, or the error. Tool output is data."""
    err = item.get("error")
    if err:
        return json.dumps({"error": err if isinstance(err, (str, dict)) else str(err)}, ensure_ascii=False)
    if item.get("type") == "file_search_call":
        results = [{"file": r.get("filename"), "score": r.get("score"), "text": r.get("text")} for r in item.get("results") or [] if isinstance(r, dict)]
        return json.dumps({"results": results} if results else {"results": [], "note": "no matching passage in the registered documents"}, ensure_ascii=False)
    out = item.get("output")
    return out if isinstance(out, str) else ""


def hosted_item_messages(item: dict[str, Any], loc: str = "item") -> tuple[dict[str, Any], dict[str, Any]]:
    """(tool call, tool message) for one hosted item. Raises ProtocolError for a malformed item."""
    t = item.get("type")
    cid = item.get("call_id")
    ok = isinstance(cid, str) and cid
    if t == "file_search_call":
        ok = ok and isinstance(item.get("queries"), list) and all(isinstance(q, str) for q in item["queries"]) and isinstance(item.get("results") or [], list)
    elif t == "mcp_call":
        ok = ok and isinstance(item.get("server_label"), str) and isinstance(item.get("name"), str) and isinstance(item.get("arguments"), str)
    else:
        ok = ok and isinstance(item.get("name"), str) and isinstance(item.get("arguments"), str)
    if not ok or not isinstance(item.get("output") or "", str):
        raise _bad(f"{loc}: {t} item is not one this gateway produced (call_id and its call fields are required)", loc, "invalid_request_error")
    call = {"id": cid, "type": "function", "function": {"name": hosted_item_function(item), "arguments": hosted_item_arguments(item)}}
    return call, {"role": "tool", "tool_call_id": cid, "content": hosted_item_text(item)}


def input_as_items(inp: Any) -> list[dict[str, Any]]:
    """A request's ``input`` in item form (what a conversation stores): a bare string is one user message."""
    if isinstance(inp, str):
        return [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": inp}]}]
    return [dict(x) if isinstance(x, dict) else x for x in (inp or [])]


def responses_to_chat(body: dict[str, Any], stateful: bool = False, conversations: bool = False, hosted: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    """Translate a Responses request into a chat-completions body. Raises ProtocolError (400) for
    anything outside the stateless contract. Returns ``(chat_body, ctx)``; ``ctx`` carries what the
    response object echoes back and the lossless translation notes."""
    unknown = set(body) - _TOP_LEVEL
    if unknown:
        raise _bad(f"unsupported request field(s): {sorted(unknown)}", sorted(unknown)[0])
    if not isinstance(body.get("model"), str) or not body["model"]:
        raise _bad("model is required", "model", "invalid_request_error")
    for k, why in _STATEFUL.items():
        if body.get(k) is not None and not (stateful and k == "previous_response_id") and not (conversations and k == "conversation"):
            if k == "conversation" and stateful:
                why = "the Conversations API is disabled on this gateway (protocols.conversations.enabled)"
            elif stateful:
                why = "it is not part of the local response store (only store and previous_response_id are)"
            raise _bad(f"{k} is not supported: {why}", k, "unsupported_stateful_feature")
    conversation_id = None
    if conversations and body.get("conversation") is not None:
        conv = body["conversation"]
        conversation_id = conv if isinstance(conv, str) else conv.get("id") if isinstance(conv, dict) and set(conv) <= {"id"} else None
        if not isinstance(conversation_id, str) or not conversation_id:
            raise _bad("conversation must be a conversation id or {\"id\": \"conv_...\"}", "conversation", "invalid_request_error")
        if body.get("previous_response_id") is not None:
            raise _bad("conversation and previous_response_id are two different ways to continue; send one of them", "conversation", "invalid_request_error")
    if stateful and body.get("previous_response_id") is not None and not isinstance(body["previous_response_id"], str):
        raise _bad("previous_response_id must be a string", "previous_response_id", "invalid_request_error")
    if body.get("store") not in (None, True, False):
        raise _bad("store must be a boolean", "store", "invalid_request_error")
    if body.get("store") is True and not stateful:
        raise _bad(
            "store=true is not supported: this gateway's response store is disabled (protocols.responses_store.enabled). "
            "Send store=false (or omit it); the response object reports store=false",
            "store",
            "unsupported_stateful_feature",
        )
    if body.get("background"):
        raise _bad("background responses need server-side state and are not supported", "background", "unsupported_stateful_feature")
    if body.get("include"):
        raise _bad(f"include={body['include']!r} is not supported (no stored or encrypted items exist on this gateway)", "include")
    if body.get("truncation") not in (None, "disabled"):
        raise _bad("truncation=auto is not supported: the gateway never truncates conversation history", "truncation")
    for k in ("top_logprobs", "max_tool_calls", "service_tier", "safety_identifier"):
        if body.get(k) is not None and not (hosted and k == "max_tool_calls"):
            raise _bad(f"{k} is not supported on the Responses path", k)
    mtc = body.get("max_tool_calls")
    if mtc is not None and (not isinstance(mtc, int) or isinstance(mtc, bool) or mtc < 1):
        raise _bad("max_tool_calls must be a positive integer", "max_tool_calls", "invalid_request_error")

    messages: list[dict[str, Any]] = []
    if body.get("instructions") is not None:
        if not isinstance(body["instructions"], str):
            raise _bad("instructions must be a string", "instructions", "invalid_request_error")
        messages.append({"role": "system", "content": body["instructions"]})

    inp = body.get("input")
    if isinstance(inp, str):
        messages.append({"role": "user", "content": inp})
    elif isinstance(inp, list) and inp:
        pending_reasoning: str | None = None
        for i, item in enumerate(inp):
            loc = f"input[{i}]"
            if not isinstance(item, dict):
                raise _bad(f"{loc}: input item must be an object", loc, "invalid_request_error")
            t = item.get("type") or ("message" if "role" in item else None)
            if t == "message":
                role = item.get("role")
                if role not in _ROLES:
                    raise _bad(f"{loc}: unsupported role {role!r}", loc, "invalid_request_error")
                msg: dict[str, Any] = {"role": role, "content": _parts_to_chat(item.get("content"), role, loc)}
                if role == "assistant" and pending_reasoning is not None:
                    msg["reasoning_content"] = pending_reasoning
                    pending_reasoning = None
                messages.append(msg)
            elif t == "function_call":
                cid, name, args = item.get("call_id"), item.get("name"), item.get("arguments")
                if not (isinstance(cid, str) and cid and isinstance(name, str) and name and isinstance(args, str)):
                    raise _bad(f"{loc}: function_call requires call_id, name and arguments (string)", loc, "invalid_request_error")
                call = {"id": cid, "type": "function", "function": {"name": name, "arguments": args}}
                last = messages[-1] if messages else None
                if last and last["role"] == "assistant":
                    last.setdefault("tool_calls", []).append(call)
                else:
                    msg = {"role": "assistant", "content": None, "tool_calls": [call]}
                    messages.append(msg)
                    last = msg
                if pending_reasoning is not None:
                    last["reasoning_content"] = pending_reasoning
                    pending_reasoning = None
            elif t == "function_call_output":
                cid, output = item.get("call_id"), item.get("output")
                if not (isinstance(cid, str) and cid):
                    raise _bad(f"{loc}: function_call_output requires call_id", loc, "invalid_request_error")
                if not isinstance(output, str):
                    raise _bad(
                        f"{loc}: function_call_output.output must be a string (structured/media tool outputs are not "
                        "translated)",
                        loc,
                    )
                messages.append({"role": "tool", "tool_call_id": cid, "content": output})
            elif t == "reasoning":
                if item.get("encrypted_content"):
                    raise _bad(
                        f"{loc}: encrypted reasoning items are opaque state of the provider that produced them and "
                        "cannot be consumed by a local deployment; drop them or send plain reasoning text",
                        loc,
                        "unsupported_stateful_feature",
                    )
                texts = [
                    c.get("text", "")
                    for c in (item.get("content") or [])
                    if isinstance(c, dict) and c.get("type") == "reasoning_text" and isinstance(c.get("text"), str)
                ]
                if not texts:
                    raise _bad(f"{loc}: reasoning item carries no reasoning_text content to replay", loc)
                pending_reasoning = (pending_reasoning or "") + "".join(texts)
            elif t in HOSTED_ITEM_TYPES and hosted:
                # A hosted call this gateway ran earlier, replayed as the call and result the model saw.
                call, tool_msg = hosted_item_messages(item, loc)
                last = messages[-1] if messages else None
                if last and last["role"] == "assistant":
                    last.setdefault("tool_calls", []).append(call)
                else:
                    last = {"role": "assistant", "content": None, "tool_calls": [call]}
                    messages.append(last)
                if pending_reasoning is not None:
                    last["reasoning_content"] = pending_reasoning
                    pending_reasoning = None
                messages.append(tool_msg)
            elif t == "item_reference":
                raise _bad(f"{loc}: item_reference needs stored items; send the item itself", loc, "unsupported_stateful_feature")
            else:
                raise _bad(f"{loc}: unsupported input item type {t!r}", loc)
        if pending_reasoning is not None:
            raise _bad("a reasoning item must be followed by the assistant message or function_call it belongs to", "input")
    else:
        raise _bad("input must be a non-empty string or list of input items", "input", "invalid_request_error")

    chat: dict[str, Any] = {"model": body["model"], "messages": messages}
    if body.get("tools"):
        chat["tools"] = _tools_to_chat(body["tools"])
    if body.get("tool_choice") is not None:
        chat["tool_choice"] = _tool_choice_to_chat(body["tool_choice"])
    for src, dst in (
        ("parallel_tool_calls", "parallel_tool_calls"),
        ("max_output_tokens", "max_completion_tokens"),
        ("temperature", "temperature"),
        ("top_p", "top_p"),
        ("user", "user"),
        ("metadata", "metadata"),
        ("prompt_cache_key", "prompt_cache_key"),
        ("modelsaar", "modelsaar"),
    ):
        if body.get(src) is not None:
            chat[dst] = body[src]
    text = body.get("text")
    fmt_echo: dict[str, Any] = {"type": "text"}
    if text is not None:
        if not isinstance(text, dict) or set(text) - {"format", "verbosity"}:
            raise _bad("text supports only `format`", "text")
        if text.get("verbosity") is not None:
            raise _bad("text.verbosity is not supported", "text.verbosity")
        fmt = text.get("format")
        if fmt is not None:
            if not isinstance(fmt, dict) or fmt.get("type") not in ("text", "json_object", "json_schema"):
                raise _bad("text.format.type must be text, json_object or json_schema", "text.format")
            fmt_echo = fmt
            if fmt["type"] == "json_object":
                chat["response_format"] = {"type": "json_object"}
            elif fmt["type"] == "json_schema":
                if not isinstance(fmt.get("schema"), dict) or not isinstance(fmt.get("name"), str):
                    raise _bad("text.format json_schema requires name and schema", "text.format", "invalid_request_error")
                js: dict[str, Any] = {"name": fmt["name"], "schema": fmt["schema"]}
                for k in ("strict", "description"):
                    if fmt.get(k) is not None:
                        js[k] = fmt[k]
                chat["response_format"] = {"type": "json_schema", "json_schema": js}
    reasoning = body.get("reasoning")
    if reasoning is not None:
        if not isinstance(reasoning, dict) or set(reasoning) - {"effort", "summary"}:
            raise _bad("reasoning supports only `effort`", "reasoning")
        if reasoning.get("summary") not in (None, "auto"):
            raise _bad("reasoning.summary other than auto is not supported", "reasoning.summary")
        if reasoning.get("effort") is not None:
            chat["reasoning_effort"] = reasoning["effort"]
    if body.get("stream"):
        chat["stream"] = True
        so = body.get("stream_options")
        if so is not None and (not isinstance(so, dict) or set(so) - {"include_obfuscation"}):
            raise _bad("stream_options supports only include_obfuscation", "stream_options")
    ctx = {
        "store": bool(stateful and body.get("store") is True),
        "previous_response_id": body.get("previous_response_id") if stateful else None,
        "conversation": conversation_id,
        "input_messages": messages[1:] if body.get("instructions") is not None else list(messages),
        "model": body["model"],
        "instructions": body.get("instructions"),
        "tools": body.get("tools") or [],
        "tool_choice": body.get("tool_choice", "auto"),
        "parallel_tool_calls": body.get("parallel_tool_calls", True),
        "max_output_tokens": body.get("max_output_tokens"),
        "temperature": body.get("temperature"),
        "top_p": body.get("top_p"),
        "metadata": body.get("metadata") or {},
        "text": {"format": fmt_echo},
        "reasoning": {"effort": (reasoning or {}).get("effort"), "summary": None},
        "user": body.get("user"),
        "max_tool_calls": mtc,
    }
    return chat, ctx


# --------------------------------------------------------------------------- #
# Response objects
# --------------------------------------------------------------------------- #
def _usage(u: Any) -> dict[str, Any] | None:
    if not isinstance(u, dict):
        return None
    i, o = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
    rt = (u.get("completion_tokens_details") or {}).get("reasoning_tokens") if isinstance(u.get("completion_tokens_details"), dict) else None
    ct = (u.get("prompt_tokens_details") or {}).get("cached_tokens") if isinstance(u.get("prompt_tokens_details"), dict) else None
    return {
        "input_tokens": i,
        "input_tokens_details": {"cached_tokens": int(ct or 0)},
        "output_tokens": o,
        "output_tokens_details": {"reasoning_tokens": int(rt or 0)},
        "total_tokens": int(u.get("total_tokens") or (i + o)),
    }


def response_skeleton(ctx: dict[str, Any], rid: str, created: int, status: str) -> dict[str, Any]:
    return {
        "id": rid,
        "object": "response",
        "created_at": created,
        "status": status,
        "background": False,
        "error": None,
        "incomplete_details": None,
        "instructions": ctx.get("instructions"),
        "max_output_tokens": ctx.get("max_output_tokens"),
        "model": ctx["model"],
        "output": [],
        "parallel_tool_calls": ctx.get("parallel_tool_calls", True),
        "previous_response_id": ctx.get("previous_response_id"),
        **({"conversation": {"id": ctx["conversation"]}} if ctx.get("conversation") else {}),
        "reasoning": ctx.get("reasoning") or {"effort": None, "summary": None},
        "store": bool(ctx.get("store")),
        "temperature": ctx.get("temperature"),
        "text": ctx.get("text") or {"format": {"type": "text"}},
        "tool_choice": ctx.get("tool_choice", "auto"),
        "tools": ctx.get("tools") or [],
        "top_p": ctx.get("top_p"),
        "truncation": "disabled",
        "usage": None,
        "user": ctx.get("user"),
        "metadata": ctx.get("metadata") or {},
    }


def _finish(resp: dict[str, Any], finish_reason: str | None) -> None:
    if finish_reason == "length":
        resp["status"] = "incomplete"
        resp["incomplete_details"] = {"reason": "max_output_tokens"}
    elif finish_reason == "content_filter":
        resp["status"] = "incomplete"
        resp["incomplete_details"] = {"reason": "content_filter"}
    else:
        resp["status"] = "completed"


def chat_to_response(chat: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    """Non-streaming chat completion -> Response object. Raises ValueError when the upstream message
    cannot be represented faithfully (the caller answers 502; nothing is invented)."""
    choice = (chat.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    resp = response_skeleton(ctx, ctx.get("response_id") or _rid("resp"), int(chat.get("created") or time.time()), "completed")
    out: list[dict[str, Any]] = []
    rc = msg.get("reasoning_content") or msg.get("reasoning")
    if isinstance(rc, str) and rc:
        out.append({"id": _rid("rs"), "type": "reasoning", "summary": [], "content": [{"type": "reasoning_text", "text": rc}], "status": "completed"})
    content = msg.get("content")
    if isinstance(content, list):  # some servers answer with text parts
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    refusal = msg.get("refusal")
    if (isinstance(content, str) and content) or refusal or not msg.get("tool_calls"):
        parts: list[dict[str, Any]] = []
        if isinstance(content, str) and (content or not refusal):
            parts.append({"type": "output_text", "text": content, "annotations": []})
        if refusal:
            parts.append({"type": "refusal", "refusal": str(refusal)})
        out.append({"id": _rid("msg"), "type": "message", "role": "assistant", "status": "completed", "content": parts})
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") if isinstance(tc, dict) else None
        if not isinstance(fn, dict) or not tc.get("id") or not isinstance(fn.get("name"), str):
            raise ValueError("upstream tool call without id/name cannot be represented as a function_call item")
        args = fn.get("arguments")
        if not isinstance(args, str):
            args = json.dumps(args if args is not None else {}, separators=(",", ":"))
        out.append({"id": _rid("fc"), "type": "function_call", "call_id": str(tc["id"]), "name": fn["name"], "arguments": args, "status": "completed"})
    resp["output"] = out
    resp["usage"] = _usage(chat.get("usage"))
    _finish(resp, choice.get("finish_reason"))
    return resp


def error_to_responses(body: Any) -> dict[str, Any]:
    """The Responses API uses the same error envelope as chat completions."""
    return body if isinstance(body, dict) else {"error": {"message": str(body), "type": "upstream_error", "code": "upstream_error", "param": None}}


# --------------------------------------------------------------------------- #
# Streaming
# --------------------------------------------------------------------------- #
class ResponsesStreamTranslator:
    """Chat-completion chunks -> Responses streaming events (typed, sequence-numbered).

    Fed with the gateway's own validated chat SSE (``feed`` per parsed JSON chunk, ``error`` for the
    gateway's post-commit error frame, ``finish`` at ``[DONE]``). It never synthesises content: an
    upstream failure after commitment becomes ``response.failed`` with what was delivered so far."""

    def __init__(self, ctx: dict[str, Any]) -> None:
        self.ctx = ctx
        self.seq = 0
        self.resp = response_skeleton(ctx, ctx.get("response_id") or _rid("resp"), int(time.time()), "in_progress")
        self.started = False
        self.items: list[dict[str, Any]] = []
        self.msg: dict[str, Any] | None = None
        self.msg_index = -1
        self.reasoning: dict[str, Any] | None = None
        self.reasoning_index = -1
        self.calls: dict[int, dict[str, Any]] = {}  # chat tool index -> {"item":…, "index": output_index}
        self.finish_reason: str | None = None
        self.usage: dict[str, Any] | None = None
        self.failed = False
        self.closed = False

    def _ev(self, name: str, **data: Any) -> bytes:
        payload = {"type": name, "sequence_number": self.seq, **data}
        self.seq += 1
        return f"event: {name}\ndata: {json.dumps(payload, separators=(',', ':'), ensure_ascii=False)}\n\n".encode()

    def _start(self) -> list[bytes]:
        if self.started:
            return []
        self.started = True
        return [self._ev("response.created", response=dict(self.resp)), self._ev("response.in_progress", response=dict(self.resp))]

    def _close_reasoning(self) -> list[bytes]:
        if not self.reasoning or self.reasoning.get("status") == "completed":
            return []
        it = self.reasoning
        text = it["content"][0]["text"]
        it["status"] = "completed"
        return [
            self._ev("response.reasoning_text.done", item_id=it["id"], output_index=self.reasoning_index, content_index=0, text=text),
            self._ev("response.output_item.done", output_index=self.reasoning_index, item=it),
        ]

    def _close_message(self) -> list[bytes]:
        if not self.msg or self.msg.get("status") == "completed":
            return []
        it = self.msg
        it["status"] = "completed"
        events = []
        for index, part in enumerate(it["content"]):
            field = "refusal" if part["type"] == "refusal" else "text"
            where = {"item_id": it["id"], "output_index": self.msg_index, "content_index": index}
            events.append(self._ev(f"response.{part['type']}.done", **where, **{field: part[field]}))
            events.append(self._ev("response.content_part.done", **where, part=part))
        events.append(self._ev("response.output_item.done", output_index=self.msg_index, item=it))
        return events

    def _message_delta(self, kind: str, field: str, value: str) -> list[bytes]:
        events = self._close_reasoning()
        if self.msg is None or self.msg["status"] == "completed":
            self.msg = {"id": _rid("msg"), "type": "message", "role": "assistant", "status": "in_progress", "content": []}
            self.msg_index = len(self.items)
            self.items.append(self.msg)
            events.append(self._ev("response.output_item.added", output_index=self.msg_index, item=self.msg))
        parts = self.msg["content"]
        index = next((i for i, part in enumerate(parts) if part["type"] == kind), len(parts))
        where = {"item_id": self.msg["id"], "output_index": self.msg_index, "content_index": index}
        if index == len(parts):
            part = {"type": kind, field: ""}
            if kind == "output_text":
                part["annotations"] = []
            parts.append(part)
            events.append(self._ev("response.content_part.added", **where, part=part))
        parts[index][field] += value
        events.append(self._ev(f"response.{kind}.delta", **where, delta=value))
        return events

    def _close_calls(self) -> list[bytes]:
        out: list[bytes] = []
        for st in self.calls.values():
            it = st["item"]
            if it.get("status") == "completed":
                continue
            it["status"] = "completed"
            out.append(self._ev("response.function_call_arguments.done", item_id=it["id"], output_index=st["index"], arguments=it["arguments"]))
            out.append(self._ev("response.output_item.done", output_index=st["index"], item=it))
        return out

    def feed(self, chunk: dict[str, Any]) -> list[bytes]:
        out = self._start()
        if isinstance(chunk.get("usage"), dict):
            self.usage = _usage(chunk["usage"])
        for ch in chunk.get("choices") or []:
            delta = ch.get("delta") or {}
            rc = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(rc, str) and rc:
                if self.reasoning is None:
                    self.reasoning = {"id": _rid("rs"), "type": "reasoning", "summary": [], "content": [{"type": "reasoning_text", "text": ""}], "status": "in_progress"}
                    self.reasoning_index = len(self.items)
                    self.items.append(self.reasoning)
                    out.append(self._ev("response.output_item.added", output_index=self.reasoning_index, item={**self.reasoning, "content": []}))
                self.reasoning["content"][0]["text"] += rc
                out.append(self._ev("response.reasoning_text.delta", item_id=self.reasoning["id"], output_index=self.reasoning_index, content_index=0, delta=rc))
            text = delta.get("content")
            if isinstance(text, str) and text:
                out += self._message_delta("output_text", "text", text)
            refusal = delta.get("refusal")
            if isinstance(refusal, str) and refusal:
                out += self._message_delta("refusal", "refusal", refusal)
            for tc in delta.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                idx = tc.get("index", 0)
                fn = tc.get("function") or {}
                st = self.calls.get(idx)
                if st is None:
                    out += self._close_reasoning()
                    out += self._close_message()
                    item = {"id": _rid("fc"), "type": "function_call", "call_id": str(tc.get("id") or ""), "name": fn.get("name") or "", "arguments": "", "status": "in_progress"}
                    st = {"item": item, "index": len(self.items)}
                    self.calls[idx] = st
                    self.items.append(item)
                    out.append(self._ev("response.output_item.added", output_index=st["index"], item=dict(item)))
                else:
                    if tc.get("id") and not st["item"]["call_id"]:
                        st["item"]["call_id"] = str(tc["id"])
                    if fn.get("name") and not st["item"]["name"]:
                        st["item"]["name"] = fn["name"]
                args = fn.get("arguments")
                if isinstance(args, str) and args:
                    st["item"]["arguments"] += args
                    out.append(self._ev("response.function_call_arguments.delta", item_id=st["item"]["id"], output_index=st["index"], delta=args))
            if ch.get("finish_reason"):
                self.finish_reason = ch["finish_reason"]
        return out

    def error(self, err: dict[str, Any]) -> list[bytes]:
        """The gateway's post-commit error frame: terminate as ``response.failed``; never ``completed``."""
        out = self._start()
        self.failed = True
        e = err.get("error") if isinstance(err.get("error"), dict) else err
        self.resp["status"] = "failed"
        self.resp["error"] = {"code": e.get("code") or "upstream_stream_error", "message": e.get("message") or "upstream stream failed"}
        if isinstance(e.get("modelsaar"), dict):
            self.resp["error"]["modelsaar"] = e["modelsaar"]
        self.resp["output"] = self.items
        out.append(self._ev("response.failed", response=dict(self.resp)))
        self.closed = True
        return out

    def store_failed(self, code: str, message: str) -> list[bytes]:
        """The terminal event when the answer was produced but its state could not be committed (a
        conversation turn that was lost, a response too large to store): ``response.failed`` in place of
        ``response.completed``, carrying the output that was streamed."""
        self.failed = True
        self.resp["status"] = "failed"
        self.resp["error"] = {"code": code, "message": message}
        return [self._ev("response.failed", response=dict(self.resp))]

    def finish(self) -> list[bytes]:
        if self.closed:
            return []
        self.closed = True
        out = self._start()
        out += self._close_reasoning() + self._close_message() + self._close_calls()
        self.resp["output"] = self.items
        self.resp["usage"] = self.usage
        _finish(self.resp, self.finish_reason)
        name = "response.completed" if self.resp["status"] == "completed" else "response.incomplete"
        out.append(self._ev(name, response=dict(self.resp)))
        return out
