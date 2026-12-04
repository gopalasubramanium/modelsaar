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
