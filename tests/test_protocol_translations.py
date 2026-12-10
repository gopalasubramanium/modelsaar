"""Responses (stateless subset) and Anthropic Messages, exercised over real HTTP against the fake
backend. Both are translations onto the chat path: same routing, same admission, same commitment
rules; anything stateful or hosted is refused before a backend is contacted."""

from __future__ import annotations

import json

import httpx
import pytest

from modelsaar.protocol.anthropic import MessagesStreamTranslator, chat_to_message, messages_to_chat
from modelsaar.protocol.openai import ProtocolError
from modelsaar.protocol.responses import ResponsesStreamTranslator, chat_to_response, responses_to_chat

TOOL = {"type": "function", "name": "get_weather", "description": "weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}
A_TOOL = {"name": "get_weather", "description": "weather", "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}}}
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


def sse(resp: httpx.Response) -> list[tuple[str, dict]]:
    raw = b"".join(resp.iter_bytes()).decode("utf-8")
    out = []
    for fr in raw.split("\n\n"):
        if not fr.strip():
            continue
        name, data = "", None
        for line in fr.split("\n"):
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        out.append((name, data))
    return out


def dispatched(fake) -> int:
    return len(fake.requests)


# ------------------------------------------------------------------ Responses
def test_responses_string_input_returns_a_stateless_response_object(gateway, fake):
    r = gateway.client.post("/v1/responses", json={"model": "auto", "input": "Reply with a single word: ready", "instructions": "be brief"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["object"] == "response" and b["status"] == "completed" and b["id"].startswith("resp_")
    assert b["store"] is False and b["previous_response_id"] is None and b["model"] == "auto"
    msg = [o for o in b["output"] if o["type"] == "message"][0]
    assert msg["role"] == "assistant" and msg["content"][0] == {"type": "output_text", "text": "ready", "annotations": []}
    assert b["usage"]["input_tokens"] == 10 and b["usage"]["output_tokens"] == 5 and b["usage"]["total_tokens"] == 15
    assert r.headers["x-modelsaar-deployment"].startswith("ollama/")
    dec = gateway.decision(r.headers["x-modelsaar-request-id"])
    assert dec["endpoint"] == "responses" and dec["outcome"] == "ok" and "stateless" in dec["compat"]["protocol"]
    # The instructions became the system message; nothing else was added.
    assert fake.requests[-1]["fields"] == sorted(["model", "messages", "stream"])


def test_responses_tool_round_trip_keeps_ids_and_affinity(gateway, fake):
    r1 = gateway.client.post("/v1/responses", json={"model": "auto", "input": "What is the weather in Paris?", "tools": [TOOL]})
    assert r1.status_code == 200, r1.text
    calls = [o for o in r1.json()["output"] if o["type"] == "function_call"]
    assert len(calls) == 1 and calls[0]["name"] == "get_weather" and json.loads(calls[0]["arguments"]) == {"city": "Paris"}
    dep = r1.headers["x-modelsaar-deployment"]
    follow = [
        {"role": "user", "content": [{"type": "input_text", "text": "What is the weather in Paris?"}]},
        {"type": "function_call", "call_id": calls[0]["call_id"], "name": "get_weather", "arguments": calls[0]["arguments"]},
        {"type": "function_call_output", "call_id": calls[0]["call_id"], "output": "sunny\n21C"},
    ]
    r2 = gateway.client.post("/v1/responses", json={"model": "auto", "input": follow, "tools": [TOOL]})
    assert r2.status_code == 200, r2.text
    assert r2.headers["x-modelsaar-deployment"] == dep, "the tool-result turn must stay on the issuing deployment"
    text = r2.json()["output"][-1]["content"][0]["text"]
    assert calls[0]["call_id"] in text and "2 entries" in text


def test_responses_streaming_event_sequence_and_unicode(gateway):
    with gateway.client.stream("POST", "/v1/responses", json={"model": "auto", "input": "hello", "stream": True}) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        events = sse(r)
    names = [n for n, _ in events]
    assert names[0] == "response.created" and names[1] == "response.in_progress" and names[-1] == "response.completed"
    assert [d["sequence_number"] for _, d in events] == list(range(len(events)))
    assert all(n == d["type"] for n, d in events)
    deltas = "".join(d["delta"] for n, d in events if n == "response.output_text.delta")
    done = [d for n, d in events if n == "response.output_text.done"][0]
    assert deltas == done["text"] and "ünïcødé ✓" in deltas
    final = events[-1][1]["response"]
    assert final["status"] == "completed" and final["output"][0]["content"][0]["text"] == deltas
    assert final["usage"]["total_tokens"] == 15 and final["store"] is False
    for want in ("response.output_item.added", "response.content_part.added", "response.content_part.done", "response.output_item.done"):
        assert want in names


def test_responses_streaming_interleaved_tool_calls(gateway):
    t2 = {**TOOL, "name": "get_time"}
    body = {"model": "auto", "input": "Call both tools in one turn", "tools": [TOOL, t2], "stream": True}
    with gateway.client.stream("POST", "/v1/responses", json=body) as r:
        events = sse(r)
    done = [d for n, d in events if n == "response.function_call_arguments.done"]
    assert len(done) == 2 and all(json.loads(d["arguments"]) == {"city": "Paris"} for d in done)
    items = [d["item"] for n, d in events if n == "response.output_item.done"]
    assert [i["name"] for i in items] == ["get_weather", "get_time"] and all(i["call_id"].startswith("call_") for i in items)
    per_item: dict[str, str] = {}
    for n, d in events:
        if n == "response.function_call_arguments.delta":
            per_item[d["item_id"]] = per_item.get(d["item_id"], "") + d["delta"]
    assert sorted(per_item.values()) == sorted(i["arguments"] for i in items)


@pytest.mark.parametrize(
    "extra,code",
    [
        ({"previous_response_id": "resp_1"}, "unsupported_stateful_feature"),
        ({"conversation": "conv_1"}, "unsupported_stateful_feature"),
        ({"store": True}, "unsupported_stateful_feature"),
        ({"background": True}, "unsupported_stateful_feature"),
        ({"truncation": "auto"}, "unsupported_responses_feature"),
        ({"include": ["reasoning.encrypted_content"]}, "unsupported_responses_feature"),
        ({"tools": [{"type": "web_search"}]}, "unsupported_responses_feature"),
        ({"tools": [{"type": "mcp", "server_label": "x", "server_url": "https://example.org"}]}, "unsupported_responses_feature"),
        ({"input": [{"type": "item_reference", "id": "msg_1"}]}, "unsupported_stateful_feature"),
        ({"input": [{"type": "reasoning", "encrypted_content": "gAAAA", "summary": []}, {"role": "assistant", "content": "x"}]}, "unsupported_stateful_feature"),
        ({"input": [{"role": "user", "content": [{"type": "input_file", "file_id": "file_1"}]}]}, "unsupported_content_type"),
        ({"some_future_field": 1}, "unsupported_responses_feature"),
    ],
)
def test_responses_stateful_and_hosted_features_refused_before_dispatch(gateway, fake, extra, code):
    before = dispatched(fake)
    r = gateway.client.post("/v1/responses", json={"model": "auto", "input": "hi", **extra})
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == code
    assert dispatched(fake) == before, "nothing may reach a backend"


def test_responses_json_schema_goes_only_to_a_verified_deployment(gateway, fake):
    fmt = {"type": "json_schema", "name": "city", "strict": True, "schema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}
    r = gateway.client.post("/v1/responses", json={"model": "auto", "input": "Paris facts", "text": {"format": fmt}})
    assert r.status_code == 200, r.text
    assert r.headers["x-modelsaar-deployment"] == "ollama/big:27b"  # the only json_schema=supported deployment
    assert json.loads(r.json()["output"][-1]["content"][0]["text"])["city"] == "Paris"
    assert "response_format" in fake.requests[-1]["fields"]


def test_responses_stream_failure_after_commit_is_response_failed(gateway, fake):
    for m in fake.models.values():
        m.behaviour = "fail_mid_stream"
    with gateway.client.stream("POST", "/v1/responses", json={"model": "auto", "input": "tell me a long story please now", "stream": True}) as r:
        events = sse(r)
    names = [n for n, _ in events]
    assert names[-1] == "response.failed" and "response.completed" not in names
    failed = events[-1][1]["response"]
    assert failed["status"] == "failed" and failed["error"]["code"] == "upstream_stream_error"
    assert failed["error"]["modelsaar"]["outcome"].endswith("_after_commit")


def test_responses_errors_keep_the_gateway_diagnostics(gateway):
    r = gateway.client.post("/v1/responses", json={"model": "nope:1", "input": "hi"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "model_not_found"
    img = {"role": "user", "content": [{"type": "input_image", "image_url": f"data:image/png;base64,{PNG}"}, {"type": "input_text", "text": "colour?"}]}
    r = gateway.client.post("/v1/responses", json={"model": "ollama/plain:3b", "input": [img]})
    assert r.status_code == 422 and r.json()["error"]["modelsaar"]["blockers"], r.text
    anon = httpx.Client(base_url=gateway.url)
    assert anon.post("/v1/responses", json={"model": "auto", "input": "hi"}).status_code == 401


def test_responses_translators_unit():
    chat, ctx = responses_to_chat(
        {
            "model": "auto",
            "input": [
                {"role": "user", "content": "q"},
                {"type": "reasoning", "summary": [], "content": [{"type": "reasoning_text", "text": "think"}]},
                {"role": "assistant", "content": [{"type": "output_text", "text": "a"}]},
                {"type": "function_call", "call_id": "c1", "name": "f", "arguments": "{}"},
                {"type": "function_call_output", "call_id": "c1", "output": "ok"},
            ],
            "max_output_tokens": 50,
            "tool_choice": {"type": "function", "name": "f"},
            "tools": [{"type": "function", "name": "f", "parameters": {"type": "object"}}],
            "reasoning": {"effort": "low"},
        }
    )
    assert chat["messages"][1] == {"role": "assistant", "content": "a", "reasoning_content": "think", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{}"}}]}
    assert chat["messages"][2] == {"role": "tool", "tool_call_id": "c1", "content": "ok"}
    assert chat["max_completion_tokens"] == 50 and chat["reasoning_effort"] == "low"
    assert chat["tool_choice"] == {"type": "function", "function": {"name": "f"}}
    out = chat_to_response({"choices": [{"message": {"content": "", "reasoning_content": "r"}, "finish_reason": "length"}], "usage": {"prompt_tokens": 3, "completion_tokens": 50}}, ctx)
    assert out["status"] == "incomplete" and out["incomplete_details"] == {"reason": "max_output_tokens"}
    assert out["output"][0]["type"] == "reasoning" and out["usage"]["total_tokens"] == 53
    with pytest.raises(ValueError):
        chat_to_response({"choices": [{"message": {"tool_calls": [{"function": {"name": "f", "arguments": "{}"}}]}}]}, ctx)
    with pytest.raises(ProtocolError):
        responses_to_chat({"model": "auto", "input": [{"type": "reasoning", "content": [{"type": "reasoning_text", "text": "dangling"}]}]})
    t = ResponsesStreamTranslator(ctx)
    frames = t.feed({"choices": [{"delta": {"reasoning_content": "hm"}}]}) + t.feed({"choices": [{"delta": {"content": "x"}, "finish_reason": "length"}]}) + t.finish()
    names = [f.split(b"\n")[0].decode()[7:] for f in frames]
    assert names[-1] == "response.incomplete" and "response.reasoning_text.done" in names and t.finish() == []


# ------------------------------------------------------------------- Messages
def amsg(g, body, key_header="x-api-key"):
    c = httpx.Client(base_url=g.url, headers={key_header: g.api_key, "anthropic-version": "2023-06-01"} if key_header == "x-api-key" else {"Authorization": f"Bearer {g.api_key}"}, timeout=30)
    return c.post("/v1/messages", json=body)


def test_messages_basic_with_x_api_key(gateway, fake):
    body = {"model": "auto", "max_tokens": 64, "system": [{"type": "text", "text": "be brief", "cache_control": {"type": "ephemeral"}}], "messages": [{"role": "user", "content": "Reply with a single word: ready"}]}
    r = amsg(gateway, body)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["type"] == "message" and b["role"] == "assistant" and b["model"] == "auto" and b["id"].startswith("msg_")
    assert b["content"] == [{"type": "text", "text": "ready"}] and b["stop_reason"] == "end_turn" and b["stop_sequence"] is None
    assert b["usage"] == {"input_tokens": 10, "output_tokens": 5}
    dec = gateway.decision(r.headers["x-modelsaar-request-id"])
    assert dec["endpoint"] == "messages" and "cache_control is advisory" in dec["compat"]["protocol_notes"]
    assert "max_tokens" in fake.requests[-1]["fields"]
    assert amsg(gateway, body, key_header="authorization").status_code == 200


def test_messages_tool_use_round_trip(gateway):
    q = {"role": "user", "content": "Weather in Paris?"}
    r1 = amsg(gateway, {"model": "auto", "max_tokens": 200, "tools": [A_TOOL], "messages": [q]})
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    use = [c for c in b1["content"] if c["type"] == "tool_use"][0]
    assert b1["stop_reason"] == "tool_use" and use["name"] == "get_weather" and use["input"] == {"city": "Paris"}
    result = {"type": "tool_result", "tool_use_id": use["id"], "content": [{"type": "text", "text": "sunny\n21C\nwindy"}], "is_error": True}
    r2 = amsg(gateway, {"model": "auto", "max_tokens": 200, "tools": [A_TOOL], "messages": [q, {"role": "assistant", "content": b1["content"]}, {"role": "user", "content": [result]}]})
    assert r2.status_code == 200, r2.text
    assert r2.headers["x-modelsaar-deployment"] == r1.headers["x-modelsaar-deployment"]
    text = r2.json()["content"][0]["text"]
    assert use["id"] in text and "3 entries" in text
    assert "is_error is not representable" in gateway.decision(r2.headers["x-modelsaar-request-id"])["compat"]["protocol_notes"]


def test_messages_streaming_text_blocks(gateway):
    c = httpx.Client(base_url=gateway.url, headers={"x-api-key": gateway.api_key}, timeout=30)
    with c.stream("POST", "/v1/messages", json={"model": "auto", "max_tokens": 64, "stream": True, "messages": [{"role": "user", "content": "hello"}]}) as r:
        assert r.status_code == 200
        events = sse(r)
    names = [n for n, _ in events]
    assert names[0] == "message_start" and names[1] == "content_block_start" and names[-2:] == ["message_delta", "message_stop"]
    assert events[1][1]["content_block"] == {"type": "text", "text": ""} and events[1][1]["index"] == 0
    text = "".join(d["delta"]["text"] for n, d in events if n == "content_block_delta")
    assert "ünïcødé ✓" in text
    assert names.count("content_block_stop") == 1
    md = events[-2][1]
    assert md["delta"]["stop_reason"] == "end_turn" and md["usage"]["output_tokens"] == 5


def test_messages_streaming_two_tool_calls_are_sequential_blocks(gateway):
    c = httpx.Client(base_url=gateway.url, headers={"x-api-key": gateway.api_key}, timeout=30)
    body = {"model": "auto", "max_tokens": 64, "stream": True, "tools": [A_TOOL, {**A_TOOL, "name": "get_time"}], "messages": [{"role": "user", "content": "Call both tools in one turn"}]}
    with c.stream("POST", "/v1/messages", json=body) as r:
        events = sse(r)
    starts = [d for n, d in events if n == "content_block_start"]
    assert [s["content_block"]["name"] for s in starts] == ["get_weather", "get_time"] and [s["index"] for s in starts] == [0, 1]
    # Blocks never interleave: start(i) ... stop(i) before start(i+1); each input is one valid JSON document.
    order = [(n, d.get("index")) for n, d in events if n.startswith("content_block")]
    assert order == [("content_block_start", 0), ("content_block_delta", 0), ("content_block_stop", 0), ("content_block_start", 1), ("content_block_delta", 1), ("content_block_stop", 1)]
    assert all(json.loads(d["delta"]["partial_json"]) == {"city": "Paris"} for n, d in events if n == "content_block_delta")
    assert events[-2][1]["delta"]["stop_reason"] == "tool_use"


@pytest.mark.parametrize(
    "extra",
    [
        {"thinking": {"type": "enabled", "budget_tokens": 2000}},
        {"top_k": 40},
        {"tools": [{"type": "web_search_20250305", "name": "web_search"}]},
        {"tools": [{"type": "bash_20250124", "name": "bash"}]},
        {"mcp_servers": [{"type": "url", "url": "https://example.org", "name": "x"}]},
        {"messages": [{"role": "user", "content": [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": "AAAA"}}]}]},
        {"messages": [{"role": "user", "content": "x"}, {"role": "assistant", "content": [{"type": "redacted_thinking", "data": "abc"}]}, {"role": "user", "content": "y"}]},
        {"messages": [{"role": "user", "content": [{"type": "image", "source": {"type": "file", "file_id": "file_1"}}]}]},
        {"some_future_field": True},
    ],
)
def test_messages_fail_closed_before_dispatch(gateway, fake, extra):
    before = dispatched(fake)
    r = amsg(gateway, {"model": "auto", "max_tokens": 64, "messages": [{"role": "user", "content": "hi"}], **extra})
    assert r.status_code == 400, r.text
    b = r.json()
    assert b["type"] == "error" and b["error"]["type"] == "invalid_request_error" and b["error"]["message"]
    assert dispatched(fake) == before


def test_messages_tool_choice_any_is_not_silently_weakened_on_the_ollama_path(gateway, fake):
    before = dispatched(fake)
    r = amsg(gateway, {"model": "auto", "max_tokens": 64, "tools": [A_TOOL], "tool_choice": {"type": "any"}, "messages": [{"role": "user", "content": "weather?"}]})
    assert r.status_code in (400, 422), r.text
    assert r.json()["type"] == "error" and dispatched(fake) == before


def test_messages_image_goes_to_a_vision_deployment(gateway):
    img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PNG}}
    r = amsg(gateway, {"model": "auto", "max_tokens": 64, "messages": [{"role": "user", "content": [img, {"type": "text", "text": "What colour?"}]}]})
    assert r.status_code == 200, r.text
    assert r.headers["x-modelsaar-deployment"] == "ollama/big:27b" and r.json()["content"][0]["text"] == "red"


def test_messages_stream_failure_and_error_envelopes(gateway, fake):
    r = httpx.Client(base_url=gateway.url).post("/v1/messages", json={"model": "auto", "max_tokens": 5, "messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 401 and r.json() == {"type": "error", "error": {"type": "authentication_error", "message": "missing or invalid API key", "code": "authentication_error"}}
    r = amsg(gateway, {"model": "nope:1", "max_tokens": 5, "messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 404 and r.json()["error"]["type"] == "not_found_error" and r.json()["error"]["modelsaar"]["request_id"]
    for m in fake.models.values():
        m.behaviour = "fail_mid_stream"
    c = httpx.Client(base_url=gateway.url, headers={"x-api-key": gateway.api_key}, timeout=30)
    with c.stream("POST", "/v1/messages", json={"model": "auto", "max_tokens": 64, "stream": True, "messages": [{"role": "user", "content": "tell me a long story please now"}]}) as resp:
        events = sse(resp)
    names = [n for n, _ in events]
    assert names[-1] == "error" and "message_stop" not in names
    assert events[-1][1]["type"] == "error" and events[-1][1]["error"]["code"] == "upstream_stream_error"


def test_messages_translators_unit():
    chat, ctx = messages_to_chat(
        {
            "model": "auto",
            "max_tokens": 10,
            "stop_sequences": ["END"],
            "metadata": {"user_id": "u1"},
            "tool_choice": {"type": "tool", "name": "f", "disable_parallel_tool_use": True},
            "tools": [{"name": "f", "input_schema": {"type": "object"}}],
            "messages": [
                {"role": "user", "content": "q"},
                {"role": "assistant", "content": [{"type": "thinking", "thinking": "hm", "signature": "sig"}, {"type": "text", "text": "a"}, {"type": "tool_use", "id": "t1", "name": "f", "input": {"x": 1}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "r"}, {"type": "text", "text": "and now?"}]},
            ],
        }
    )
    assert chat["messages"][1] == {"role": "assistant", "content": "a", "tool_calls": [{"id": "t1", "type": "function", "function": {"name": "f", "arguments": '{"x":1}'}}], "reasoning_content": "hm"}
    assert chat["messages"][2] == {"role": "tool", "tool_call_id": "t1", "content": "r"} and chat["messages"][3] == {"role": "user", "content": "and now?"}
    assert chat["stop"] == ["END"] and chat["user"] == "u1" and chat["parallel_tool_calls"] is False
    assert chat["tool_choice"] == {"type": "function", "function": {"name": "f"}}
    assert any("signature" in n for n in ctx["notes"])
    m = chat_to_message({"choices": [{"message": {"content": "x", "reasoning_content": "r"}, "finish_reason": "length"}]}, ctx)
    assert m["stop_reason"] == "max_tokens" and [c["type"] for c in m["content"]] == ["thinking", "text"]
    with pytest.raises(ValueError):
        chat_to_message({"choices": [{"message": {"tool_calls": [{"id": "c", "function": {"name": "f", "arguments": "[1]"}}]}}]}, ctx)
    with pytest.raises(ValueError):
        chat_to_message({"choices": [{"message": {"tool_calls": [{"id": "c", "function": {"name": "f", "arguments": "{not json"}}]}}]}, ctx)
    t = MessagesStreamTranslator(ctx)
    frames = t.feed({"choices": [{"delta": {"reasoning_content": "hm"}}]}) + t.feed({"choices": [{"delta": {"content": "x"}, "finish_reason": "stop"}]}) + t.finish()
    kinds = [json.loads(f.split(b"data: ")[1])["type"] for f in frames]
    assert kinds == ["message_start", "content_block_start", "content_block_delta", "content_block_stop", "content_block_start", "content_block_delta", "content_block_stop", "message_delta", "message_stop"]


@pytest.mark.parametrize("path,body", [
    ("/v1/responses", {"model": "ollama/small:1b", "stream": True, "input": "a b c d e f g h i j"}),
    ("/v1/messages", {"model": "ollama/small:1b", "stream": True, "max_tokens": 64, "messages": [{"role": "user", "content": "a b c d e f g h i j"}]}),
])
def test_translated_stream_disconnect_holds_uncertain_occupancy(gateway, fake, path, body):
    """The translation wraps the chat relay; a client disconnect must reach it (same rule as chat)."""
    import time

    fake.models["small:1b"].token_delay_s = 0.2
    with gateway.client.stream("POST", path, json=body) as r:
        next(r.iter_bytes())
    time.sleep(0.6)
    stats = gateway.router.admission.stats()
    assert gateway.router.admission.uncertain_events >= 1
    assert stats["pool:pool"]["uncertain"] >= 1 or stats["backend:ollama"]["uncertain"] >= 1
    decs = gateway.admin.get("/admin/decisions?limit=5").json()["decisions"]
    assert any(d["outcome"] == "client_disconnected" and d["endpoint"] == path.rsplit("/", 1)[1] for d in decs)


# ------------------------------------------------- WO 3.5: Claude Code-shaped Messages traffic
# Modelled on what Claude Code's gateway documentation says it sends (code.claude.com/docs/en/llm-gateway-protocol,
# read 2026-12-08): block-form `system` with cache_control, several custom tools, streamed turns, tool results,
# `thinking: {"type": "adaptive"}` for model ids it does not recognise, `output_config`, `context_management`,
# `role: "system"` entries, tool `strict`/`defer_loading`, and the optional count_tokens endpoint. Fixture backend
# only; a real Claude Code run is NOT RUN. Every request carries CC_CANARY in its text, which must reach no decision
# record and no log line.
CC_CANARY = "WO35-CANARY-claude-code-7d1e"
CC_SYSTEM = [
    {"type": "text", "text": f"You are a coding agent. {CC_CANARY} system part one."},
    {"type": "text", "text": "Use the tools to inspect files.", "cache_control": {"type": "ephemeral"}},
]
CC_TOOLS = [
    {"name": "get_weather", "description": "weather", "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}}},
    {"name": "get_time", "description": "time", "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}}},
    {"name": "read_file", "description": "read a file", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}}, "cache_control": {"type": "ephemeral"}},
]


def _cc(body: dict) -> dict:
    return {"model": "auto", "max_tokens": 1024, "system": CC_SYSTEM, "metadata": {"user_id": "user_abc"}, **body}


def _no_canary(gateway, *request_ids: str) -> None:
    for rid in request_ids:
        assert CC_CANARY not in json.dumps(gateway.decision(rid)), "no prompt text in the decision record"


def _refused(gateway, fake, body: dict, param: str) -> dict:
    before = dispatched(fake)
    r = amsg(gateway, body)
    assert r.status_code == 400, r.text
    b = r.json()
    assert b["type"] == "error" and b["error"]["type"] == "invalid_request_error" and b["error"]["param"] == param
    assert b["error"]["code"] in ("unsupported_messages_feature", "unsupported_content_type", "invalid_request_error")
    assert b["error"]["modelsaar"]["remedies"] and all(isinstance(x, str) and x for x in b["error"]["modelsaar"]["remedies"]), "a typed refusal names a remedy"
    assert dispatched(fake) == before, "refused before any backend is contacted"
    assert CC_CANARY not in r.text
    return b["error"]


def test_messages_claude_code_system_blocks_and_several_tools_are_translated_not_dropped(gateway, fake):
    body = _cc({"tools": CC_TOOLS, "tool_choice": {"type": "auto"}, "messages": [{"role": "user", "content": [{"type": "text", "text": f"Weather in Paris? {CC_CANARY}", "cache_control": {"type": "ephemeral"}}]}]})
    # The translation: both system blocks, in order, as one system message; every tool with its schema.
    chat, ctx = messages_to_chat(body)
    assert chat["messages"][0] == {"role": "system", "content": f"You are a coding agent. {CC_CANARY} system part one.\n\nUse the tools to inspect files."}
    assert [t["function"]["name"] for t in chat["tools"]] == ["get_weather", "get_time", "read_file"]
    assert chat["tools"][2]["function"]["parameters"] == CC_TOOLS[2]["input_schema"] and chat["tool_choice"] == "auto" and chat["user"] == "user_abc"
    r = amsg(gateway, body)
    assert r.status_code == 200, r.text
    sent = fake.requests[-1]
    assert sent["roles"] == ["system", "user"] and sent["has_tools"] is True, "the system message and the tools reach the backend"
    b = r.json()
    assert b["stop_reason"] == "tool_use" and [c["name"] for c in b["content"] if c["type"] == "tool_use"] == ["get_weather"]
    dec = gateway.decision(r.headers["x-modelsaar-request-id"])
    assert "cache_control is advisory; prompt caching is managed by the backend (not forwarded, no cache hit promised)" in dec["compat"]["protocol_notes"]
    _no_canary(gateway, r.headers["x-modelsaar-request-id"])


def test_messages_claude_code_tool_choice_forms(gateway, fake):
    msgs = [{"role": "user", "content": f"Call both tools in one turn {CC_CANARY}"}]
    # auto with parallel tool use disabled: forwarded as parallel_tool_calls=false, never dropped.
    r = amsg(gateway, _cc({"tools": CC_TOOLS, "tool_choice": {"type": "auto", "disable_parallel_tool_use": True}, "messages": msgs}))
    assert r.status_code == 200, r.text
    assert messages_to_chat(_cc({"tools": CC_TOOLS, "tool_choice": {"type": "auto", "disable_parallel_tool_use": True}, "messages": msgs}))[0]["parallel_tool_calls"] is False
    # Ollama's OpenAI layer does not document parallel_tool_calls: the adapter does not forward it and records why.
    assert "parallel_tool_calls" not in fake.requests[-1]["fields"]
    assert "parallel_tool_calls is not a documented field of Ollama's OpenAI layer" in json.dumps(gateway.decision(r.headers["x-modelsaar-request-id"])), "recorded, not silent"
    # none: the model is not offered the tools (Ollama's faithful translation), and that is recorded.
    r = amsg(gateway, _cc({"tools": CC_TOOLS, "tool_choice": {"type": "none"}, "messages": msgs}))
    assert r.status_code == 200, r.text
    assert fake.requests[-1]["has_tools"] is False and r.json()["stop_reason"] == "end_turn"
    assert any("tool_choice=none" in n for n in json.dumps(gateway.decision(r.headers["x-modelsaar-request-id"])).split('"'))
    # any / a named tool: Ollama cannot force a tool call, so the request is refused, not weakened to auto.
    for choice in ({"type": "any"}, {"type": "tool", "name": "get_time"}):
        before = dispatched(fake)
        r = amsg(gateway, _cc({"tools": CC_TOOLS, "tool_choice": choice, "messages": msgs}))
        assert r.status_code in (400, 422), r.text
        e = r.json()["error"]
        assert r.json()["type"] == "error" and e["message"] and dispatched(fake) == before and CC_CANARY not in r.text
        if r.status_code == 422:
            assert e["modelsaar"]["blockers"] and e["modelsaar"]["remedies"]


def test_messages_claude_code_streamed_tool_use_then_tool_result_stays_pinned_with_no_failover(gateway, fake):
    c = httpx.Client(base_url=gateway.url, headers={"x-api-key": gateway.api_key, "anthropic-version": "2023-06-01"}, timeout=30)
    q = {"role": "user", "content": f"Call both tools in one turn {CC_CANARY}"}
    with c.stream("POST", "/v1/messages", json=_cc({"stream": True, "tools": CC_TOOLS, "messages": [q]})) as r1:
        assert r1.status_code == 200
        dep, rid1 = r1.headers["x-modelsaar-deployment"], r1.headers["x-modelsaar-request-id"]
        events = sse(r1)
    names = [n for n, _ in events]
    assert names[0] == "message_start" and names[-2:] == ["message_delta", "message_stop"], "the full event sequence, in order"
    uses = [d["content_block"] for n, d in events if n == "content_block_start" and d["content_block"]["type"] == "tool_use"]
    assert [u["name"] for u in uses] == ["get_weather", "get_time"] and all(u["id"] for u in uses)
    assert events[-2][1]["delta"]["stop_reason"] == "tool_use"
    assistant = {"role": "assistant", "content": [{"type": "tool_use", "id": u["id"], "name": u["name"], "input": {"city": "Paris"}} for u in uses]}
    results = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": u["id"], "content": [{"type": "text", "text": f"ok {CC_CANARY}"}]} for u in uses]}
    follow = _cc({"stream": True, "tools": CC_TOOLS, "messages": [q, assistant, results]})

    # The deployment that issued the calls now fails with HTTP 500 before answering.
    model = dep.split("/", 1)[1]
    fake.models[model].behaviour = "error_500"
    try:
        # Control: an ordinary turn fails over to another eligible deployment, so failover is available here.
        ctl = amsg(gateway, _cc({"tools": CC_TOOLS, "messages": [{"role": "user", "content": f"hello {CC_CANARY}"}]}))
        assert ctl.status_code == 200, ctl.text
        assert ctl.headers["x-modelsaar-deployment"] != dep and gateway.decision(ctl.headers["x-modelsaar-request-id"])["failover"][0]["deployment"] == dep

        n = dispatched(fake)
        with c.stream("POST", "/v1/messages", json=follow) as r2:
            status, rid2 = r2.status_code, r2.headers["x-modelsaar-request-id"]
            raw = b"".join(r2.iter_bytes()).decode()
        assert status == 502, raw
        err = json.loads(raw)
        assert err["type"] == "error" and err["error"]["type"] == "api_error" and err["error"]["code"] == "upstream_error"
        assert [q_["model"] for q_ in fake.requests[n:]] == [model], "only the pinned deployment was asked; no failover"
        dec = gateway.decision(rid2)
        assert dec["failover_allowed"] is False and dec["pin_reason"] == "tool_round_trip"
        assert dec["affinity"]["tool_round_trip"] == dep and dec["chosen"] == dep
        assert [f["deployment"] for f in dec.get("failover") or []] in ([], [dep]), "only the pinned deployment's own failure is recorded"
        assert "tool" in dec["failover_note"]
        assert dec["endpoint"] == "messages"
    finally:
        fake.models[model].behaviour = "ok"
    # Once the deployment answers again, the same follow-up is served there, streamed.
    with c.stream("POST", "/v1/messages", json=follow) as r3:
        assert r3.status_code == 200 and r3.headers["x-modelsaar-deployment"] == dep
        rid3 = r3.headers["x-modelsaar-request-id"]
        ev3 = sse(r3)
    assert [n for n, _ in ev3][-1] == "message_stop"
    dec3 = gateway.decision(rid3)
    assert dec3["failover_allowed"] is False and dec3["pin_reason"] == "tool_round_trip"
    _no_canary(gateway, rid1, rid2, rid3, ctl.headers["x-modelsaar-request-id"])


def test_messages_claude_code_image_blocks(gateway, fake):
    img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PNG}}
    r = amsg(gateway, _cc({"tools": CC_TOOLS, "messages": [{"role": "user", "content": [img, {"type": "text", "text": f"What colour? {CC_CANARY}"}]}]}))
    assert r.status_code == 200, r.text
    assert r.headers["x-modelsaar-deployment"] == "ollama/big:27b", "only a vision deployment qualifies; the image is not dropped"
    parts = messages_to_chat(_cc({"messages": [{"role": "user", "content": [img, {"type": "text", "text": "What colour?"}]}]}))[0]["messages"][-1]["content"]
    assert parts[0] == {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PNG}"}} and parts[1] == {"type": "text", "text": "What colour?"}
    assert fake.requests[-1]["model"] == "big:27b"
    assert PNG not in json.dumps(gateway.decision(r.headers["x-modelsaar-request-id"]))
    _no_canary(gateway, r.headers["x-modelsaar-request-id"])
    # An image inside a tool result (what a file-reading tool may return) is refused with a remedy, not dropped.
    use = {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {"path": "a.png"}}]}
    res = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": [img]}]}
    e = _refused(gateway, fake, _cc({"tools": CC_TOOLS, "messages": [{"role": "user", "content": f"look {CC_CANARY}"}, use, res]}), "messages[2].content[0].content[0]")
    assert "only text blocks" in e["message"] and "tool result" in e["modelsaar"]["remedies"][0]
    # A file-id image needs Anthropic's file store: refused with a remedy.
    e = _refused(gateway, fake, _cc({"messages": [{"role": "user", "content": [{"type": "image", "source": {"type": "file", "file_id": "file_1"}}]}]}), "messages[0].content[0]")
    assert "base64" in e["modelsaar"]["remedies"][0]


@pytest.mark.parametrize("thinking", [{"type": "adaptive"}, {"type": "enabled", "budget_tokens": 4096}])
def test_messages_claude_code_thinking_requests_are_refused_with_a_remedy(gateway, fake, thinking):
    e = _refused(gateway, fake, _cc({"thinking": thinking, "messages": [{"role": "user", "content": f"hi {CC_CANARY}"}]}), "thinking")
    assert e["code"] == "unsupported_messages_feature" and "thinking budgets are an Anthropic-model contract" in e["message"]
    assert e["modelsaar"]["remedies"] == ['omit `thinking` or send {"type": "disabled"}; a local deployment decides its own reasoning']


def test_messages_claude_code_thinking_disabled_is_served_and_thinking_history_needs_continuation(gateway, fake):
    r = amsg(gateway, _cc({"thinking": {"type": "disabled"}, "messages": [{"role": "user", "content": f"hi {CC_CANARY}"}]}))
    assert r.status_code == 200, r.text
    _no_canary(gateway, r.headers["x-modelsaar-request-id"])
    # Replayed assistant thinking is reasoning-continuation state. No fixture deployment has continuation
    # verified (unknown never qualifies), so the request is refused with 422, blockers and remedies, before
    # dispatch: the thinking is not silently dropped to make the turn fit.
    hist = [
        {"role": "user", "content": f"q {CC_CANARY}"},
        {"role": "assistant", "content": [{"type": "thinking", "thinking": f"hm {CC_CANARY}", "signature": "sig"}, {"type": "text", "text": "a"}]},
        {"role": "user", "content": "and now?"},
    ]
    before = dispatched(fake)
    r = amsg(gateway, _cc({"thinking": {"type": "disabled"}, "messages": hist}))
    assert r.status_code == 422, r.text
    e = r.json()["error"]
    assert r.json()["type"] == "error" and e["code"] == "no_eligible_deployment" and dispatched(fake) == before
    assert all(any("continuation" in b for b in bl) for bl in e["modelsaar"]["blockers"].values())
    assert any("--which continuation" in x for x in e["modelsaar"]["remedies"]) and CC_CANARY not in r.text
    assert any("thinking.signature" in n for n in messages_to_chat(_cc({"messages": hist}))[1]["notes"]), "the signature is recorded as not forwarded"


@pytest.mark.parametrize(
    "extra,param,remedy",
    [
        ({"output_config": {"effort": "high"}}, "output_config", "omit `output_config`"),
        ({"context_management": {"edits": [{"type": "clear_tool_uses_20250919"}]}}, "context_management", "omit `context_management`"),
        ({"tools": [{**CC_TOOLS[0], "strict": True}]}, "tools[0]", "remove ['strict'] from the tool definition"),
        ({"tools": [{**CC_TOOLS[0], "defer_loading": True}]}, "tools[0]", "remove ['defer_loading'] from the tool definition"),
        ({"tools": [{"type": "web_search_20250305", "name": "web_search"}]}, "tools[0]", "declare it as a custom tool (name, description, input_schema) that your client executes, or remove it"),
        ({"top_k": 5}, "top_k", "omit top_k (temperature and top_p are translated)"),
        ({"some_future_field": 1}, "some_future_field", "remove ['some_future_field'] from the request"),
        ({"metadata": {"user_id": "u", "session": "s"}}, "metadata", "send only metadata.user_id"),
        ({"messages": [{"role": "user", "content": [{"type": "text", "text": "x", "citations": [{"type": "char_location"}]}]}]}, "messages[0].content[0]", "remove `citations` from the text block"),
        ({"system": [{"type": "text", "text": "x", "citations": []}]}, "system[0]", "remove ['citations'] from the text block"),
        ({"messages": [{"role": "system", "content": "be terse"}, {"role": "user", "content": "hi"}]}, "messages[0]",
         "put system instructions in the top-level `system` field; messages take only user and assistant roles"),
        ({"messages": [{"role": "user", "content": [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": "AAAA"}}]}]}, "messages[0].content[0]",
         "send text, image (base64), tool_use, tool_result or thinking blocks; extract a document's text in the client first"),
    ],
)
def test_messages_claude_code_unsupported_fields_are_refused_with_a_typed_error_and_remedy(gateway, fake, extra, param, remedy):
    body = _cc({"messages": [{"role": "user", "content": f"hi {CC_CANARY}"}], **extra})
    e = _refused(gateway, fake, body, param)
    assert e["modelsaar"]["remedies"] == [remedy]


def test_messages_claude_code_count_tokens_is_a_typed_refusal_and_reaches_no_model(gateway, fake):
    """Claude Code's gateway page calls token counting optional and says Claude Code then estimates from
    characters. ModelSaar keeps its typed 501 refusal (claim A17); how a real Claude Code reacts to the 501 is
    NOT RUN."""
    before = dispatched(fake)
    c = httpx.Client(base_url=gateway.url, headers={"x-api-key": gateway.api_key, "anthropic-version": "2023-06-01"}, timeout=30)
    r = c.post("/v1/messages/count_tokens", json={"model": "auto", "system": CC_SYSTEM, "tools": CC_TOOLS, "messages": [{"role": "user", "content": f"hi {CC_CANARY}"}]})
    assert r.status_code == 501 and r.json()["error"]["code"] == "unsupported_protocol"
    assert "/v1/messages/count_tokens is not implemented by ModelSaar" in r.json()["error"]["message"] and CC_CANARY not in r.text
    assert dispatched(fake) == before


def test_messages_claude_code_traffic_logs_no_prompt_text(gateway, fake, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    amsg(gateway, _cc({"tools": CC_TOOLS, "messages": [{"role": "user", "content": f"Weather in Paris? {CC_CANARY}"}]}))
    amsg(gateway, _cc({"thinking": {"type": "adaptive"}, "messages": [{"role": "user", "content": f"hi {CC_CANARY}"}]}))
    with httpx.Client(base_url=gateway.url, headers={"x-api-key": gateway.api_key}, timeout=30) as c:
        with c.stream("POST", "/v1/messages", json=_cc({"stream": True, "messages": [{"role": "user", "content": f"hello {CC_CANARY}"}]})) as r:
            sse(r)
    assert caplog.records, "the gateway logged something, so the check is not vacuous"
    assert CC_CANARY not in caplog.text and all(CC_CANARY not in str(rec.args) for rec in caplog.records)
    decs = gateway.admin.get("/admin/decisions?limit=20").json()["decisions"]
    assert decs and CC_CANARY not in json.dumps(decs)


def test_messages_refusal_remedies_unit():
    with pytest.raises(ProtocolError) as e:
        messages_to_chat({"model": "auto", "max_tokens": 5, "thinking": {"type": "adaptive"}, "messages": [{"role": "user", "content": "x"}]})
    assert e.value.body()["error"]["modelsaar"] == {"remedies": ['omit `thinking` or send {"type": "disabled"}; a local deployment decides its own reasoning']}
    # A malformed request is typed too, and carries no remedy unless one is given; other error bodies are unchanged.
    with pytest.raises(ProtocolError) as e:
        messages_to_chat({"model": "auto", "max_tokens": 0, "messages": [{"role": "user", "content": "x"}]})
    assert "modelsaar" not in e.value.body()["error"]
    assert ProtocolError("x").body() == {"error": {"message": "x", "type": "invalid_request_error", "param": None, "code": "invalid_request_error"}}
    # A refusal of an untranslated feature always carries a remedy, even where none is spelled out.
    from modelsaar.protocol.anthropic import _bad

    assert _bad("nope", "some_field").remedies == ["remove `some_field` from the request; the gateway refuses what it does not translate instead of dropping it (docs/protocols.md lists what is translated)"]
    assert _bad("malformed", "x", "invalid_request_error").remedies == []
