"""WO 3.8: Chat Completions traffic shaped like OpenCode's openai-compatible transport, against the fake backend.

Only what the 2026-10-11 source notes support is sent (docs/research/clients-2026-10-11.md, section 3, and
docs/clients/opencode.md): native ``tools``, ``stream: true``, and no ``tool_choice``, because OpenCode forwards it
only when a caller sets it. No other optional field (stream options, token limits, temperature) is assumed. The
follow-up turn carries the assistant's ``tool_calls`` and one ``role: "tool"`` message per call. The system prompt
and tool definitions are illustrative, not OpenCode's own; ``read`` is the tool the 2026-12-05 run record names. Real
OpenCode use beyond the recorded 2026-12-05 run is NOT RUN.
"""

from __future__ import annotations

import json
import logging

import httpx

from modelsaar.protocol.openai import FORWARDABLE_CHAT_FIELDS, parse_chat_request

OC_CANARY = "WO38-CANARY-opencode-7e1d"
OC_SYSTEM = f"A coding agent with file tools. {OC_CANARY}"
OC_TOOLS = [
    {"type": "function", "function": {"name": "read", "description": "read a file", "parameters": {"type": "object", "properties": {"filePath": {"type": "string"}}, "required": ["filePath"]}}},
    {"type": "function", "function": {"name": "bash", "description": "run a command", "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}},
]


def _opencode(messages: list[dict]) -> dict:
    """A request with only the fields the source notes support: model, messages, native tools, streamed."""
    return {"model": "auto", "messages": [{"role": "system", "content": OC_SYSTEM}, *messages], "tools": OC_TOOLS, "stream": True}


def _user(text: str) -> dict:
    return {"role": "user", "content": f"{text} {OC_CANARY}"}


def _client(gateway) -> httpx.Client:
    return httpx.Client(base_url=gateway.url, headers={"Authorization": f"Bearer {gateway.api_key}"}, timeout=30)


def _chunks(resp: httpx.Response) -> tuple[list[dict], bool]:
    """The data chunks of a Chat Completions stream, and whether it ended with [DONE]."""
    raw = b"".join(resp.iter_bytes()).decode("utf-8")
    out, done = [], False
    for fr in raw.split("\n\n"):
        for line in fr.split("\n"):
            if line == "data: [DONE]":
                done = True
            elif line.startswith("data: "):
                out.append(json.loads(line[6:]))
    return out, done


def _tool_calls(chunks: list[dict]) -> list[dict]:
    """Reassemble streamed tool calls by index, the way an OpenAI-compatible client does."""
    calls: dict[int, dict] = {}
    for ch in chunks:
        for choice in ch.get("choices") or []:
            for d in (choice.get("delta") or {}).get("tool_calls") or []:
                c = calls.setdefault(d["index"], {"id": None, "type": "function", "function": {"name": "", "arguments": ""}})
                c["id"] = d.get("id") or c["id"]
                fn = d.get("function") or {}
                c["function"]["name"] += fn.get("name") or ""
                c["function"]["arguments"] += fn.get("arguments") or ""
    return [calls[i] for i in sorted(calls)]


def _finish(chunks: list[dict]) -> str | None:
    return next((c["finish_reason"] for ch in chunks for c in ch.get("choices") or [] if c.get("finish_reason")), None)


def _no_canary(gateway, *request_ids: str) -> None:
    for rid in request_ids:
        assert OC_CANARY not in json.dumps(gateway.decision(rid)), "no prompt text in the decision record"


def test_opencode_request_shape_is_accepted_without_tool_choice():
    body = _opencode([_user("Read the file")])
    assert set(body) <= FORWARDABLE_CHAT_FIELDS
    assert "tool_choice" not in body, "OpenCode sets tool_choice only when a caller asks"
    req = parse_chat_request(body)
    assert req.stream is True and len(req.tools) == 2 and req.tool_choice is None


def test_opencode_streamed_turn_returns_native_tool_calls(gateway, fake):
    with _client(gateway) as c, c.stream("POST", "/v1/chat/completions", json=_opencode([_user("Read both files in one turn")])) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        rid = r.headers["x-modelsaar-request-id"]
        chunks, done = _chunks(r)
    assert done, "the stream ends with [DONE]"
    calls = _tool_calls(chunks)
    assert len(calls) == 2 and all(x["id"] and x["function"]["name"] for x in calls)
    assert all(isinstance(json.loads(x["function"]["arguments"]), dict) for x in calls), "arguments reassemble to JSON"
    assert _finish(chunks) == "tool_calls"
    sent = fake.requests[-1]
    assert sent["stream"] is True and sent["has_tools"] is True and sent["roles"] == ["system", "user"]
    assert "tools" in sent["fields"] and "tool_choice" not in sent["fields"], "tools forwarded; no tool_choice invented"
    dec = gateway.decision(rid)
    assert dec["outcome"] == "ok" and dec["stream"] is True and dec["requirements"]["needs_tools"]
    _no_canary(gateway, rid)


def test_opencode_follow_up_turn_stays_pinned_with_no_failover(gateway, fake):
    q = _user("Read both files in one turn")
    with _client(gateway) as c:
        with c.stream("POST", "/v1/chat/completions", json=_opencode([q])) as r1:
            assert r1.status_code == 200
            dep, rid1 = r1.headers["x-modelsaar-deployment"], r1.headers["x-modelsaar-request-id"]
            calls = _tool_calls(_chunks(r1)[0])
        assert len(calls) == 2
        follow = _opencode([q, {"role": "assistant", "content": "", "tool_calls": calls}, *({"role": "tool", "tool_call_id": x["id"], "content": f"contents {OC_CANARY}"} for x in calls)])

        model = dep.split("/", 1)[1]
        fake.models[model].behaviour = "error_500"
        try:
            # Control: an ordinary turn fails over to another eligible deployment, so failover is available here.
            ctl = c.post("/v1/chat/completions", json={**_opencode([_user("hello")]), "stream": False})
            assert ctl.status_code == 200, ctl.text
            assert ctl.headers["x-modelsaar-deployment"] != dep
            assert gateway.decision(ctl.headers["x-modelsaar-request-id"])["failover"][0]["deployment"] == dep

            n = len(fake.requests)
            with c.stream("POST", "/v1/chat/completions", json=follow) as r2:
                status, rid2 = r2.status_code, r2.headers["x-modelsaar-request-id"]
                raw = b"".join(r2.iter_bytes()).decode()
            assert status == 502, raw
            assert json.loads(raw)["error"]["code"] == "upstream_error"
            assert [x["model"] for x in fake.requests[n:]] == [model], "only the pinned deployment was asked; no failover"
            dec = gateway.decision(rid2)
            assert dec["failover_allowed"] is False and dec["pin_reason"] == "tool_round_trip"
            assert dec["affinity"]["tool_round_trip"] == dep and dec["chosen"] == dep
            assert sorted(dec["requirements"]["outstanding_tool_call_ids"]) == sorted(x["id"] for x in calls)
            assert [f["deployment"] for f in dec.get("failover") or []] in ([], [dep]), "only the pinned deployment's own failure is recorded"
        finally:
            fake.models[model].behaviour = "ok"

        # Once the deployment answers again, the same follow-up is served there, streamed, with the tool_call_id intact.
        with c.stream("POST", "/v1/chat/completions", json=follow) as r3:
            assert r3.status_code == 200 and r3.headers["x-modelsaar-deployment"] == dep
            rid3 = r3.headers["x-modelsaar-request-id"]
            chunks3, done3 = _chunks(r3)
    text = "".join((ch["choices"][0].get("delta") or {}).get("content") or "" for ch in chunks3 if ch.get("choices"))
    assert done3 and calls[-1]["id"] in text and _finish(chunks3) == "stop"
    assert fake.requests[-1]["roles"] == ["system", "user", "assistant", "tool", "tool"]
    dec3 = gateway.decision(rid3)
    assert dec3["failover_allowed"] is False and dec3["pin_reason"] == "tool_round_trip"
    _no_canary(gateway, rid1, rid2, rid3, ctl.headers["x-modelsaar-request-id"])


def test_opencode_traffic_logs_no_prompt_text(gateway, fake, caplog):
    caplog.set_level(logging.DEBUG)
    with _client(gateway) as c:
        with c.stream("POST", "/v1/chat/completions", json=_opencode([_user("Read both files in one turn")])) as r:
            calls = _tool_calls(_chunks(r)[0])
        follow = _opencode([_user("Read both files in one turn"), {"role": "assistant", "content": "", "tool_calls": calls}, *({"role": "tool", "tool_call_id": x["id"], "content": f"ok {OC_CANARY}"} for x in calls)])
        with c.stream("POST", "/v1/chat/completions", json=follow) as r:
            _chunks(r)
    assert caplog.records, "the gateway logged something, so the check is not vacuous"
    assert OC_CANARY not in caplog.text and all(OC_CANARY not in str(rec.args) for rec in caplog.records)
    decs = gateway.admin.get("/admin/decisions?limit=20").json()["decisions"]
    assert decs and OC_CANARY not in json.dumps(decs)
