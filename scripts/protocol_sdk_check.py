"""Real entry points, real client libraries, SIMULATED models.

Starts the repository's fake backend, runs ``modelsaar init`` and ``modelsaar serve`` as the installed
console script (the same entry point a user runs) and drives ``/v1/responses`` with the official
``openai`` SDK and ``/v1/messages`` with the official ``anthropic`` SDK: plain turn, streaming, one tool
round trip each, and one refused stateful/hosted feature each. Prints one line per check and exits
non-zero on the first failure. No model is involved: the answers come from the scripted fake backend, so
this shows wire compatibility with the SDKs' own parsers, not model quality.

Usage:  pip install openai anthropic && python scripts/protocol_sdk_check.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

from modelsaar.runtime import free_port
from modelsaar.testing.fakebackend import FakeBackend, FakeModel


def main() -> int:
    import anthropic
    import openai

    exe = shutil.which("modelsaar") or str(Path(sys.executable).parent / "modelsaar")
    fake = FakeBackend(
        [
            FakeModel("small:1b", ["completion", "tools"], 8192, parameter_size="1.0B", loaded=True),
            FakeModel("big:27b", ["completion", "tools", "vision", "thinking"], 32768, parameter_size="27B", thinking_tokens=8),
        ]
    )
    fake.start()
    home = Path(tempfile.mkdtemp(prefix="modelsaar-sdk-check-"))
    port = free_port()
    env = {**os.environ, "MODELSAAR_HOME": str(home)}
    subprocess.run([exe, "init", "--endpoint", f"http://127.0.0.1:{fake.port}", "--type", "ollama", "--port", str(port)], env=env, check=True, capture_output=True)
    serve = subprocess.Popen([exe, "serve"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    ok = True

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal ok
        ok = ok and bool(cond)
        print(f"[{'PASS' if cond else 'FAIL'}] {name}{(' — ' + detail) if detail else ''}")

    try:
        for _ in range(100):
            try:
                if httpx.get(base + "/healthz", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        key = (home / "keys/api_keys").read_text().split()[0]
        print(f"versions: modelsaar {subprocess.run([exe, '--version'], capture_output=True, text=True).stdout.strip()}, openai {openai.__version__}, anthropic {anthropic.__version__}, python {sys.version.split()[0]}")

        oa = openai.OpenAI(base_url=base + "/v1", api_key=key, max_retries=0)
        r = oa.responses.create(model="auto", input="Reply with a single word: ready", instructions="be brief")
        check("openai SDK responses.create", r.status == "completed" and r.output_text == "ready" and r.store is False, f"output_text={r.output_text!r} usage={r.usage.total_tokens}")
        text, kinds = "", []
        with oa.responses.stream(model="ollama/big:27b", input="hello") as s:
            for ev in s:
                kinds.append(ev.type)
                if ev.type == "response.output_text.delta":
                    text += ev.delta
            final = s.get_final_response()
        check("openai SDK responses.stream (thinking model)", final.status == "completed" and final.output_text == text and "response.reasoning_text.delta" in kinds, f"{len(kinds)} events, reasoning item + {len(text)} chars")
        tool = {"type": "function", "name": "get_weather", "description": "weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}
        r1 = oa.responses.create(model="auto", input="Weather in Paris?", tools=[tool])
        call = [o for o in r1.output if o.type == "function_call"][0]
        r2 = oa.responses.create(
            model="auto",
            tools=[tool],
            input=[
                {"role": "user", "content": "Weather in Paris?"},
                {"type": "function_call", "call_id": call.call_id, "name": call.name, "arguments": call.arguments},
                {"type": "function_call_output", "call_id": call.call_id, "output": "sunny"},
            ],
        )
        check("openai SDK responses tool round trip", call.name == "get_weather" and call.call_id in r2.output_text, f"call_id={call.call_id}")
        try:
            oa.responses.create(model="auto", input="hi", previous_response_id="resp_123")
            check("openai SDK previous_response_id refused", False)
        except openai.BadRequestError as e:
            check("openai SDK previous_response_id refused", e.code == "unsupported_stateful_feature", f"400 {e.code}")

        an = anthropic.Anthropic(base_url=base, api_key=key, max_retries=0)
        m = an.messages.create(model="auto", max_tokens=64, system="be brief", messages=[{"role": "user", "content": "Reply with a single word: ready"}])
        check("anthropic SDK messages.create", m.content[0].text == "ready" and m.stop_reason == "end_turn", f"usage in={m.usage.input_tokens} out={m.usage.output_tokens}")
        with an.messages.stream(model="ollama/big:27b", max_tokens=64, messages=[{"role": "user", "content": "hello"}]) as s:
            streamed = "".join(s.text_stream)
            fm = s.get_final_message()
        check("anthropic SDK messages.stream (thinking model)", [b.type for b in fm.content] == ["thinking", "text"] and fm.content[1].text == streamed, f"blocks={[b.type for b in fm.content]}")
        atool = {"name": "get_weather", "description": "weather", "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}}}
        m1 = an.messages.create(model="auto", max_tokens=64, tools=[atool], messages=[{"role": "user", "content": "Weather in Paris?"}])
        use = [b for b in m1.content if b.type == "tool_use"][0]
        m2 = an.messages.create(
            model="auto",
            max_tokens=64,
            tools=[atool],
            messages=[
                {"role": "user", "content": "Weather in Paris?"},
                {"role": "assistant", "content": [{"type": "tool_use", "id": use.id, "name": use.name, "input": use.input}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use.id, "content": "sunny"}]},
            ],
        )
        check("anthropic SDK tool_use round trip", m1.stop_reason == "tool_use" and use.input == {"city": "Paris"} and use.id in m2.content[0].text, f"tool_use id={use.id}")
        with an.messages.stream(model="auto", max_tokens=64, tools=[atool, {**atool, "name": "get_time"}], messages=[{"role": "user", "content": "Call both tools in one turn"}]) as s:
            fm = s.get_final_message()
        check("anthropic SDK streamed tool_use x2", [b.name for b in fm.content if b.type == "tool_use"] == ["get_weather", "get_time"] and all(b.input == {"city": "Paris"} for b in fm.content))
        try:
            an.messages.create(model="auto", max_tokens=64, thinking={"type": "enabled", "budget_tokens": 1024}, messages=[{"role": "user", "content": "hi"}])
            check("anthropic SDK thinking budget refused", False)
        except anthropic.BadRequestError as e:
            check("anthropic SDK thinking budget refused", "thinking" in str(e), "400 invalid_request_error")
        n = len(fake.requests)
        print(f"backend chat requests seen by the fake backend: {n}")
    finally:
        serve.terminate()
        try:
            serve.wait(5)
        except subprocess.TimeoutExpired:
            serve.kill()
        fake.stop()
        shutil.rmtree(home, ignore_errors=True)
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
