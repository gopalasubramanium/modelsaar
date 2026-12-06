"""Capability probes: cheap, bounded live checks that turn claims into evidence.

Probes are explicit (``modelsaar probe``) because they consume local compute.
Results are stored per deployment *fingerprint*; a changed model, template,
quantization or runtime invalidates them automatically.
"""

from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass, field
from importlib.resources import files
from typing import Any

from .adapters.base import AdapterError, BaseAdapter, UpstreamResponse, UpstreamStream
from .config import TokenEstimateConfig
from .protocol.sse import SSEParser, StreamObserver
from .registry import Deployment, Measurement
from .routing.tokens import estimate_chat_tokens, estimate_key
from .store import Store

# A 1x1 red PNG (generated with Pillow once; embedded to avoid a dependency).
# Thinking models spend output tokens on reasoning before the answer; keep probe budgets generous.
PROBE_MAX_TOKENS = 1024
PROBE_NAMES = frozenset({"streaming", "tools", "parallel_tools", "json_object", "json_schema", "vision", "continuation", "audio_in", "video_in", "token_estimate", "latency"})
STREAM_PROBE_MAX_TOKENS = 400

_RED_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)


@dataclass
class ProbeResult:
    capability: str
    value: str  # supported | unsupported | unknown
    note: str = ""
    latency_ms: float = 0.0
    details: dict[str, Any] = field(default_factory=dict)
    # True when the probe's inference timed out: the backend may still be computing, so the
    # runner stops and the caller keeps the slot/memory occupied (uncertain hold).
    uncertain: bool = False


@dataclass
class ProbeReport:
    deployment_id: str
    fingerprint: str
    results: list[ProbeResult] = field(default_factory=list)
    measurements: list[Measurement] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    uncertain: bool = False  # a probe timed out; later probes were not run
    skipped: list[str] = field(default_factory=list)  # probes not run because of an uncertain timeout

    def as_dict(self) -> dict[str, Any]:
        return {
            "deployment_id": self.deployment_id,
            "fingerprint": self.fingerprint,
            "results": [r.__dict__ for r in self.results],
            "measurements": [m.__dict__ for m in self.measurements],
            "errors": self.errors,
            "uncertain": self.uncertain,
            "skipped": self.skipped,
        }


def _error_result(capability: str, e: AdapterError) -> ProbeResult:
    """A probe that could not get an answer. A timeout is *uncertain*: the backend may still be
    generating, so it must not be followed by more probe inference on the same reservation."""
    if e.kind == "timeout":
        return ProbeResult(capability, "unknown", f"probe timed out ({e.message[:80]}); backend may still be computing", uncertain=True)
    return ProbeResult(capability, "unknown", f"probe error: {e.message[:100]}")


_TOOL = {
    "type": "function",
    "function": {
        "name": "get_current_time",
        "description": "Get the current time in a city.",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string", "description": "City name"}},
            "required": ["city"],
        },
    },
}
_TOOL2 = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get current weather in a city.",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
    },
}
_SCHEMA = {
    "type": "object",
    "properties": {"city": {"type": "string"}, "population_millions": {"type": "number"}},
    "required": ["city", "population_millions"],
    "additionalProperties": False,
}


async def _chat(adapter: BaseAdapter, dep: Deployment, body: dict[str, Any], timeout: float) -> UpstreamResponse:
    body = dict(body)
    body.setdefault("temperature", 0)
    body.setdefault("max_tokens", PROBE_MAX_TOKENS)
    return await adapter.chat(dep, body, stream=False, timeout=timeout)


def _budget_exhausted(resp: UpstreamResponse) -> bool:
    """Empty content with finish_reason=length: the model (probably thinking) used the whole budget."""
    try:
        ch = resp.body["choices"][0]
        return ch.get("finish_reason") == "length" and not (ch.get("message") or {}).get("content")
    except (KeyError, IndexError, TypeError):
        return False


_EXHAUSTED_NOTE = "output budget exhausted before an answer (thinking model?); increase PROBE_MAX_TOKENS or disable thinking"


def _content(resp: UpstreamResponse) -> str:
    try:
        c = resp.body["choices"][0]["message"].get("content")
        if isinstance(c, list):
            return "".join(p.get("text", "") for p in c if isinstance(p, dict))
        return c or ""
    except (KeyError, IndexError, TypeError):
        return ""


def _tool_calls(resp: UpstreamResponse) -> list[dict[str, Any]]:
    try:
        return resp.body["choices"][0]["message"].get("tool_calls") or []
    except (KeyError, IndexError, TypeError):
        return []


async def probe_tools(adapter: BaseAdapter, dep: Deployment, timeout: float) -> ProbeResult:
    t0 = time.monotonic()
    body = {
        "messages": [{"role": "user", "content": "What time is it in Paris right now? You must call the tool."}],
        "tools": [_TOOL],
    }
    try:
        r = await _chat(adapter, dep, body, timeout)
    except AdapterError as e:
        return _error_result("tools", e)
    ms = (time.monotonic() - t0) * 1000
    if r.status >= 500:
        return ProbeResult("tools", "unknown", f"backend returned {r.status} (transient?) for a tools request", ms)
    if r.status != 200:
        return ProbeResult("tools", "unsupported", f"backend returned {r.status} for a tools request", ms)
    calls = _tool_calls(r)
    for c in calls:
        fn = c.get("function") or {}
        if fn.get("name") == "get_current_time" and c.get("id"):
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                return ProbeResult("tools", "unsupported", "tool call emitted with non-JSON arguments", ms)
            ok = isinstance(args, dict) and "city" in args
            return ProbeResult("tools", "supported" if ok else "unsupported", "tool call with id and JSON args" if ok else "arguments missing required key", ms)
    return ProbeResult("tools", "unsupported", "no tool_calls returned for an explicit tool request", ms)


async def probe_parallel_tools(adapter: BaseAdapter, dep: Deployment, timeout: float) -> ProbeResult:
    t0 = time.monotonic()
    body = {
        "messages": [
            {"role": "user", "content": "Call both tools: get the current time in Tokyo AND the weather in Tokyo, in one turn."}
        ],
        "tools": [_TOOL, _TOOL2],
    }
    try:
        r = await _chat(adapter, dep, body, timeout)
    except AdapterError as e:
        return _error_result("parallel_tools", e)
    ms = (time.monotonic() - t0) * 1000
    names = {(c.get("function") or {}).get("name") for c in _tool_calls(r)}
    if {"get_current_time", "get_weather"} <= names:
        return ProbeResult("parallel_tools", "supported", "two distinct tool calls in one turn", ms)
    return ProbeResult("parallel_tools", "unsupported", f"got {sorted(n for n in names if n)}", ms)


async def probe_json_schema(adapter: BaseAdapter, dep: Deployment, timeout: float) -> ProbeResult:
    t0 = time.monotonic()
    body = {
        "messages": [{"role": "user", "content": "Give the city Paris and its population in millions."}],
        "response_format": {"type": "json_schema", "json_schema": {"name": "city", "schema": _SCHEMA, "strict": True}},
    }
    try:
        r = await _chat(adapter, dep, body, timeout)
    except AdapterError as e:
        return _error_result("json_schema", e)
    ms = (time.monotonic() - t0) * 1000
    if r.status >= 500:
        return ProbeResult("json_schema", "unknown", f"backend returned {r.status} (transient?)", ms)
    if r.status != 200:
        return ProbeResult("json_schema", "unsupported", f"backend returned {r.status} for response_format=json_schema", ms)
    if _budget_exhausted(r):
        return ProbeResult("json_schema", "unknown", _EXHAUSTED_NOTE, ms)
    txt = _content(r).strip()
    try:
        obj = json.loads(txt)
    except json.JSONDecodeError:
        return ProbeResult("json_schema", "unsupported", "content is not valid JSON", ms)
    ok = (
        isinstance(obj, dict)
        and isinstance(obj.get("city"), str)
        and isinstance(obj.get("population_millions"), (int, float))
        and set(obj.keys()) <= {"city", "population_millions"}
    )
    return ProbeResult("json_schema", "supported" if ok else "unsupported", "schema-conformant object" if ok else f"non-conformant: keys={sorted(obj) if isinstance(obj, dict) else type(obj).__name__}", ms)


async def probe_json_object(adapter: BaseAdapter, dep: Deployment, timeout: float) -> ProbeResult:
    t0 = time.monotonic()
    body = {
        "messages": [{"role": "user", "content": "Return a JSON object with a key 'answer' whose value is the number 42."}],
        "response_format": {"type": "json_object"},
    }
    try:
        r = await _chat(adapter, dep, body, timeout)
    except AdapterError as e:
        return _error_result("json_object", e)
    ms = (time.monotonic() - t0) * 1000
    if _budget_exhausted(r):
        return ProbeResult("json_object", "unknown", _EXHAUSTED_NOTE, ms)
    try:
        obj = json.loads(_content(r).strip())
        return ProbeResult("json_object", "supported" if isinstance(obj, dict) else "unsupported", "", ms)
    except json.JSONDecodeError:
        return ProbeResult("json_object", "unsupported", "content is not valid JSON", ms)


async def probe_video_in(adapter: BaseAdapter, dep: Deployment, timeout: float) -> ProbeResult:
    """Verify that the native chat endpoint distinguishes the ordered scenes of a small clip."""
    if dep.backend_type == "ollama":
        return ProbeResult("video_in", "unsupported", "Ollama chat accepts still images; native video_url is unavailable")
    payload = files("modelsaar").joinpath("probe_media", "sequence.mp4").read_bytes()
    url = "data:video/mp4;base64," + base64.b64encode(payload).decode("ascii")
    parts = [
        {"type": "text", "text": "List the three successive background colours in this video, in order. Reply with the three colour names only."},
        {"type": "video_url", "video_url": {"url": url}},
    ]
    start = time.monotonic()
    try:
        resp = await _chat(adapter, dep, {"messages": [{"role": "user", "content": parts}]}, timeout)
    except AdapterError as exc:
        return _error_result("video_in", exc)
    ms = (time.monotonic() - start) * 1000
    if resp.status != 200:
        error = resp.body.get("error") if isinstance(resp.body, dict) else None
        message = error.get("message") if isinstance(error, dict) else error
        rejected = resp.status in (400, 415, 422) and isinstance(message, str) and re.search(
            r"(?:unsupported|not supported|does not support|unknown (?:type|modality)).*video|video.*(?:unsupported|not supported|not allowed)",
            message, re.I,
        )
        return ProbeResult("video_in", "unsupported" if rejected else "unknown", f"native video request returned HTTP {resp.status}", ms)
    choices = resp.body.get("choices") if isinstance(resp.body, dict) else None
    choice = choices[0] if isinstance(choices, list) and len(choices) == 1 else None
    message = choice.get("message") if isinstance(choice, dict) and choice.get("finish_reason") == "stop" else None
    content = message.get("content") if isinstance(message, dict) and message.get("role") == "assistant" and not message.get("tool_calls") else None
    words = re.findall(r"[a-z]+", content.lower()) if isinstance(content, str) else []
    if words == ["blue", "red", "yellow"]:
        return ProbeResult("video_in", "supported", "correctly identified three successive colours from a native inline MP4", ms)
    return ProbeResult("video_in", "unknown", "response did not establish the three colours in the requested order", ms)


async def probe_vision(adapter: BaseAdapter, dep: Deployment, timeout: float) -> ProbeResult:
    t0 = time.monotonic()
    body = {
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "What single colour is this image? Answer with one word."},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + _RED_PNG_B64}},
                ],
            }
        ]
    }
    try:
        r = await _chat(adapter, dep, body, timeout)
    except AdapterError as e:
        return _error_result("vision", e)
    ms = (time.monotonic() - t0) * 1000
    if r.status >= 500:
        return ProbeResult("vision", "unknown", f"backend returned {r.status} (transient?)", ms)
    if r.status != 200:
        return ProbeResult("vision", "unsupported", f"backend returned {r.status} for an image request", ms)
    if _budget_exhausted(r):
        return ProbeResult("vision", "unknown", _EXHAUSTED_NOTE, ms)
    txt = _content(r).lower()
    if "red" in txt:
        return ProbeResult("vision", "supported", "accepted a base64 image and identified its colour", ms)
    return ProbeResult("vision", "unsupported", f"image accepted but answer did not identify the colour ({txt[:40]!r})", ms)


# The exact shape agentic clients (e.g. Odysseus) send on a follow-up turn: the previous assistant message
# is replayed with both its ``content`` and its ``reasoning_content``. Routing marks such requests
# ``needs_continuation``; this probe sends that shape through the adapter unchanged (adapters forward
# ``messages`` as received), so the backend's acceptance of ``reasoning_content`` in history is what is tested.
_CONTINUATION_HISTORY: list[dict[str, Any]] = [
    {"role": "user", "content": "What is 2 + 2? Reply with the number only."},
    {"role": "assistant", "content": "4", "reasoning_content": "The user asks for a simple sum. 2 + 2 = 4."},
    {"role": "user", "content": "Add 3 to your previous answer. Reply with the number only."},
]
_CONTINUATION_NOTE = (
    "accepted an assistant history carrying reasoning_content and answered (protocol acceptance; whether the "
    "model semantically uses the replayed reasoning is not verifiable through the OpenAI-compatible API)"
)


async def probe_continuation(adapter: BaseAdapter, dep: Deployment, timeout: float) -> ProbeResult:
    """Can this deployment take a follow-up turn whose assistant history carries ``reasoning_content``?

    ``supported``: HTTP 200 with a well-formed assistant answer to *this* request (the one carrying the
    reasoning history) — not inferred from any other request. ``unsupported``: the backend explicitly
    rejected the request (4xx) or answered without an assistant message. ``unknown``: 5xx, transport
    error, timeout (uncertain hold), malformed body, or output budget exhausted before an answer.
    """
    t0 = time.monotonic()
    body = {"messages": [dict(m) for m in _CONTINUATION_HISTORY]}
    try:
        r = await _chat(adapter, dep, body, timeout)
    except AdapterError as e:
        return _error_result("continuation", e)
    ms = (time.monotonic() - t0) * 1000
    if r.status >= 500:
        return ProbeResult("continuation", "unknown", f"backend returned {r.status} (transient?) for a history with reasoning_content", ms)
    if r.status != 200:
        msg = ""
        try:
            err = r.body.get("error") if isinstance(r.body, dict) else None
            msg = (err.get("message") if isinstance(err, dict) else err) or ""
        except Exception:  # noqa: BLE001
            msg = ""
        return ProbeResult(
            "continuation", "unsupported",
            f"backend rejected an assistant history carrying reasoning_content (HTTP {r.status}{': ' + str(msg)[:80] if msg else ''})", ms,
        )
    if not isinstance(r.body, dict) or not isinstance(r.body.get("choices"), list) or not r.body["choices"]:
        return ProbeResult("continuation", "unknown", "HTTP 200 without a choices array (malformed response)", ms)
    if _budget_exhausted(r):
        return ProbeResult("continuation", "unknown", _EXHAUSTED_NOTE, ms)
    msg_obj = (r.body["choices"][0] or {}).get("message")
    if not isinstance(msg_obj, dict) or msg_obj.get("role") not in (None, "assistant"):
        return ProbeResult("continuation", "unsupported", "HTTP 200 but no assistant message in the first choice", ms)
    answered = bool(_content(r).strip()) or bool(_tool_calls(r))
    if not answered:
        return ProbeResult("continuation", "unsupported", "HTTP 200 but the assistant message carried neither content nor tool_calls", ms)
    return ProbeResult("continuation", "supported", _CONTINUATION_NOTE, ms, details={"answer_mentions_7": "7" in _content(r)})


_AUDIO_NOTE = (
    "an inline input_audio part (0.25 s generated WAV tone) was accepted and answered with a well-formed assistant "
    "message: protocol acceptance of audio input on this path, not transcription or audio-understanding quality"
)


def _probe_wav() -> str:
    """A 0.25 s, 16 kHz mono 16-bit PCM 440 Hz tone, generated (no bundled media), base64-encoded."""
    import base64
    import io
    import math
    import struct
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(4000)))
    return base64.b64encode(buf.getvalue()).decode()


async def probe_audio_in(adapter: BaseAdapter, dep: Deployment, timeout: float) -> ProbeResult:
    """Does this backend path accept an inline ``input_audio`` content part for this model? ``supported`` only
    on HTTP 200 with a well-formed assistant message; ``unsupported`` on an explicit 4xx or an answer without
    content; ``unknown`` (capability untouched) on 5xx, transport errors or an exhausted output budget."""
    body = {
        "model": dep.model,
        "messages": [{"role": "user", "content": [{"type": "text", "text": "Reply with the single word: ok"}, {"type": "input_audio", "input_audio": {"data": _probe_wav(), "format": "wav"}}]}],
        "max_tokens": 512,
        "temperature": 0,
    }
    t0 = time.monotonic()
    try:
        r = await _chat(adapter, dep, body, timeout)
    except AdapterError as e:
        return _error_result("audio_in", e)
    ms = (time.monotonic() - t0) * 1000
    if r.status >= 500:
        return ProbeResult("audio_in", "unknown", f"backend returned {r.status} (transient?) for an input_audio part", ms)
    if r.status != 200:
        return ProbeResult("audio_in", "unsupported", f"backend rejected the input_audio part with HTTP {r.status}", ms)
    if _budget_exhausted(r):
        return ProbeResult("audio_in", "unknown", _EXHAUSTED_NOTE, ms)
    if not _content(r):
        return ProbeResult("audio_in", "unsupported", "HTTP 200 but no assistant content for a request with an input_audio part", ms)
    return ProbeResult("audio_in", "supported", _AUDIO_NOTE, ms)


async def probe_streaming(adapter: BaseAdapter, dep: Deployment, timeout: float) -> tuple[ProbeResult, float | None]:
    t0 = time.monotonic()
    body = {"messages": [{"role": "user", "content": "Count from 1 to 5, separated by spaces."}], "max_tokens": STREAM_PROBE_MAX_TOKENS, "temperature": 0}
    try:
        s: UpstreamStream = await adapter.chat(dep, body, stream=True, timeout=timeout)
    except AdapterError as e:
        return _error_result("streaming", e), None
    if s.status != 200:
        await s.close()
        return ProbeResult("streaming", "unknown" if s.status >= 500 else "unsupported", f"backend returned {s.status}"), None
    parser = SSEParser()
    obs = StreamObserver()
    ttft: float | None = None
    try:
        async for chunk in s.aiter_bytes():
            if ttft is None:
                ttft = (time.monotonic() - t0) * 1000
            for ev in parser.feed(chunk):
                obs.observe(ev)
    except AdapterError as e:
        await s.close()
        return _error_result("streaming", e), ttft
    finally:
        await s.close()
    ms = (time.monotonic() - t0) * 1000
    delivered = obs.content_chunks >= 1 or obs.reasoning_chunks >= 1
    ok = obs.events >= 2 and delivered and obs.saw_done
    value = "supported" if ok else ("unknown" if (obs.events >= 2 and obs.saw_done and obs.finish_reason == "length") else "unsupported")
    note = (
        f"events={obs.events} content_chunks={obs.content_chunks} reasoning_chunks={obs.reasoning_chunks} "
        f"done={obs.saw_done} finish={obs.finish_reason} usage={'yes' if obs.usage else 'no'}"
    )
    if value == "unknown":
        note += "; " + _EXHAUSTED_NOTE
    return ProbeResult("streaming", value, note, ms), ttft


async def measure_latency(adapter: BaseAdapter, dep: Deployment, timeout: float) -> tuple[Measurement, bool]:
    """Two short requests: the first may include model loading, the second is warm. The second
    value is True when a request timed out (the backend may still be computing)."""
    body = {"messages": [{"role": "user", "content": "Reply with the single word: ready"}], "max_tokens": 256, "temperature": 0}
    times: list[float] = []
    uncertain = False
    for _ in range(2):
        t0 = time.monotonic()
        try:
            r = await _chat(adapter, dep, body, timeout)
        except AdapterError as e:
            if e.kind == "timeout":
                uncertain = True
            break
        if r.status != 200:
            break
        times.append((time.monotonic() - t0) * 1000)
    m = Measurement(
        task="latency_probe",
        samples=len(times),
        source="probe",
        measured_at=time.time(),
        conditions={
            "workload": "single short prompt, max_tokens=256, temperature=0",
            "effective_context": dep.context_length,
            "runtime": f"{dep.runtime} {dep.runtime_version}".strip(),
            "endpoint": dep.endpoint,
            "resident_before": dep.loaded,
        },
    )
    if len(times) == 2:
        m.p50_ms = times[1]
        m.p95_ms = max(times)
        m.load_ms = max(0.0, times[0] - times[1]) if not dep.loaded else 0.0
    elif times:
        m.p50_ms = times[0]
    return m, uncertain


def _calibration_prompts() -> dict[str, dict[str, Any]]:
    """Fixed synthetic requests for the token-estimate calibration: no user content, deterministic, each
    a few hundred tokens. They cover what tokenizers treat most differently: prose, source code, digits and
    punctuation, a script outside Latin, and tool definitions."""
    prose = " ".join(["The gateway compares its estimate with the count the runtime reports for this text."] * 14)
    code = "\n".join(f"def f{i}(x, y={i}):\n    return {{'k{i}': [x ** {i}, y // 3], 'ok': x != y}}  # case {i}" for i in range(18))
    digits = " ".join(f"0x{(i * 2654435761) % 2**32:08x}:{(i * 40503) % 100000:05d};[{i}]=>{{{i % 7}.{i % 13}}}" for i in range(40))
    wide = "".join("网关把自己的估算与运行时报告的词元数量进行比较。" for _ in range(12))
    fn = {
        "name": "lookup_opening_hours",
        "description": "Look up the opening hours of a place on a weekday.",
        "parameters": {
            "type": "object",
            "properties": {
                "place": {"type": "string", "description": "Name of the place"},
                "weekday": {"type": "string", "enum": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]},
            },
            "required": ["place", "weekday"],
        },
    }

    def user(text: str) -> list[dict[str, Any]]:
        return [{"role": "user", "content": text}]

    return {
        "prose": {"messages": user(prose)},
        "code": {"messages": user(code)},
        "digits": {"messages": user(digits)},
        "wide_script": {"messages": user(wide)},
        "tools": {
            "messages": user("When does the library open on Tuesday?"),
            "tools": [{"type": "function", "function": fn}, {"type": "function", "function": {**fn, "name": "lookup_closing_hours"}}],
        },
    }


async def measure_token_estimate(
    adapter: BaseAdapter, dep: Deployment, timeout: float, token_cfg: TokenEstimateConfig | None = None
) -> tuple[Measurement, ProbeResult]:
    """Compare the gateway's input estimate with the runtime's own ``usage.prompt_tokens`` on fixed
    synthetic prompts (one output token each). The result is a per-deployment ratio: at most 1 means the
    estimate was conservative for every prompt; above 1 the router raises this deployment's estimates by
    that ratio. Only prompts that fit well inside the served context are used (a truncated prompt would
    under-report)."""
    cfg = token_cfg or TokenEstimateConfig()
    ratios: dict[str, float] = {}
    counts: dict[str, list[int]] = {}
    note = ""
    uncertain = False
    for name, body in _calibration_prompts().items():
        est = estimate_chat_tokens(body, cfg, thinking_possible=False).input_estimate
        if dep.context_length and est > dep.context_length // 2:
            continue
        try:
            r = await adapter.chat(dep, {**body, "max_tokens": 1, "temperature": 0}, stream=False, timeout=timeout)
        except AdapterError as e:
            uncertain = e.kind == "timeout"
            note = f"{name}: {e.message[:120]}"
            break
        usage = r.body.get("usage") if r.status == 200 and isinstance(r.body, dict) else None
        n = (usage or {}).get("prompt_tokens")
        if isinstance(n, bool) or not isinstance(n, int) or n <= 0:
            note = f"{name}: the runtime reported no usable usage.prompt_tokens"
            continue
        ratios[name] = round(n / est, 3)
        counts[name] = [n, est]
    m = Measurement(task="token_estimate", samples=len(ratios), source="probe", measured_at=time.time())
    if not ratios:
        return m, ProbeResult("token_estimate", "unknown", note or "no calibration prompt fits half of the served context", uncertain=uncertain)
    worst = max(ratios, key=lambda k: ratios[k])
    m.conditions = {
        "max_ratio": ratios[worst],
        "worst_prompt": worst,
        "ratios": ratios,
        "counts_runtime_vs_estimate": counts,
        "estimate_key": estimate_key(cfg),
        "runtime": f"{dep.runtime} {dep.runtime_version}".strip(),
        "effective_context": dep.context_length,
    }
    if ratios[worst] <= 1.0:
        verdict = f"estimate is conservative on all {len(ratios)} prompts (largest runtime/estimate ratio {ratios[worst]}, on {worst})"
    else:
        verdict = f"the runtime counted more than the estimate on {worst} (ratio {ratios[worst]}); this deployment's estimates are raised by that factor"
    return m, ProbeResult("token_estimate", "measured", verdict + (f"; {note}" if note else ""), details={"ratios": ratios}, uncertain=uncertain)


async def run_probes(
    adapter: BaseAdapter,
    dep: Deployment,
    store: Store | None,
    which: list[str] | None = None,
    timeout: float = 120.0,
    token_cfg: TokenEstimateConfig | None = None,
) -> ProbeReport:
    if not which:
        which = ["streaming", "tools", "parallel_tools", "json_object", "json_schema", "vision", "continuation", "latency", "token_estimate"]
        # The audio probe joins the default set only where the runtime does not already say "no audio"
        # (Ollama /api/show lists no audio capability for most models): no pointless inference.
        if dep.cap("audio_in") != "unsupported":
            which.insert(which.index("latency"), "audio_in")
    rep = ProbeReport(dep.id, dep.fingerprint)
    if dep.role != "generative":
        rep.errors.append(f"deployment role is {dep.role}; chat probes apply only to generative deployments")
        return rep

    async def _save(r: ProbeResult) -> None:
        rep.results.append(r)
        if r.value != "unknown":
            dep.set_cap(r.capability, r.value, "probe", r.note)  # type: ignore[arg-type]
            if store:
                store.save_probe(dep.id, dep.fingerprint, r.capability, r.value, r.note)
        if r.uncertain:
            rep.uncertain = True

    def _stop(after: str) -> None:
        # One reservation covers this run. After a timeout the backend may still be computing, so
        # no further inference is started on it; the caller holds the reservation as uncertain.
        rep.errors.append(
            f"probe {after!r} timed out; the backend may still be computing, so the remaining probes were "
            "not run and the slot is held as uncertain (re-run `modelsaar probe` later)"
        )

    order = ["streaming", "tools", "parallel_tools", "json_object", "json_schema", "vision", "continuation", "audio_in", "video_in", "latency", "token_estimate"]
    ttft: float | None = None
    for name in order:
        if name not in which:
            continue
        if rep.uncertain:
            rep.skipped.append(name)
            continue
        if name == "streaming":
            r, ttft = await probe_streaming(adapter, dep, timeout)
            await _save(r)
        elif name == "tools":
            if dep.cap("tools") == "unsupported" and dep.capabilities["tools"].provenance == "source_claim":
                rep.results.append(ProbeResult("tools", "unsupported", "skipped: backend metadata says tools unsupported"))
            else:
                await _save(await probe_tools(adapter, dep, timeout))
        elif name == "parallel_tools":
            if dep.cap("tools") == "supported":
                await _save(await probe_parallel_tools(adapter, dep, timeout))
        elif name == "json_object":
            await _save(await probe_json_object(adapter, dep, timeout))
        elif name == "json_schema":
            await _save(await probe_json_schema(adapter, dep, timeout))
        elif name == "vision":
            if dep.cap("vision") == "unsupported" and dep.capabilities["vision"].provenance == "source_claim":
                rep.results.append(ProbeResult("vision", "unsupported", "skipped: backend metadata says vision unsupported"))
            else:
                await _save(await probe_vision(adapter, dep, timeout))
        elif name == "continuation":
            await _save(await probe_continuation(adapter, dep, timeout))
        elif name == "audio_in":
            await _save(await probe_audio_in(adapter, dep, timeout))
        elif name == "video_in":
            await _save(await probe_video_in(adapter, dep, timeout))
        elif name == "token_estimate":
            tm, tr = await measure_token_estimate(adapter, dep, timeout, token_cfg)
            rep.results.append(tr)  # a measurement, not a capability: never merged into the tri-state table
            if tr.uncertain:
                rep.uncertain = True
            if tm.samples:
                rep.measurements.append(tm)
                dep.measurements[tm.task] = tm
                if store:
                    store.save_measurement(dep.id, dep.fingerprint, tm.__dict__)
        elif name == "latency":
            m, timed_out = await measure_latency(adapter, dep, timeout)
            if timed_out:
                rep.uncertain = True
            if ttft is not None:
                m.ttft_ms = ttft
            rep.measurements.append(m)
            dep.measurements[m.task] = m
            if store and m.samples:
                store.save_measurement(dep.id, dep.fingerprint, m.__dict__)
        if rep.uncertain and name not in rep.skipped:
            _stop(name)
    return rep
