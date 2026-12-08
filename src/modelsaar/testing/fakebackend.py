"""A controllable fake inference backend that speaks Ollama's native metadata
API and the OpenAI-compatible chat/embeddings API.

It is used by the contract/fault-injection test suite and by ``modelsaar demo``
(clearly labelled SIMULATED). Behaviours are deterministic and can be changed
per model at runtime:

  ok | error_500 | fail_mid_stream | truncate_stream | slow | stall | hang | bad_json | unsupported_tools

Responses are synthetic: a model "answers" by echoing structural facts, calls
a tool when one is offered, emits schema-conformant JSON when asked, and
reports "red" for the embedded 1x1 probe image if it has the vision capability.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import threading
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route


@dataclass
class FakeModel:
    name: str
    capabilities: list[str] = field(default_factory=lambda: ["completion"])
    context_length: int = 8192
    family: str = "fake"
    parameter_size: str = "1.0B"
    quantization: str = "Q4_K_M"
    size_bytes: int = 700_000_000
    # What /api/ps reports while the model is loaded: `size` (None = the weights file size, as before) and
    # `size_vram` (None = the same as `size`, i.e. fully in GPU memory). A real Ollama reports more than
    # the weights file here because the context allocation is included.
    ps_size_bytes: int | None = None
    # Simulated tokenizer density: when set, non-streamed chat answers report usage.prompt_tokens as
    # ceil(characters of the messages and tool definitions / this). None = the fixed 10 of older tests.
    prompt_chars_per_token: float | None = None
    ps_size_vram_bytes: int | None = None
    behaviour: str = "ok"
    # The content digest /api/tags lists for this model (None = a synthetic one derived from the name).
    store_digest: str | None = None
    # When set, chat answers are a refusal: ``message.refusal`` carries this text, content is null.
    refusal: str | None = None
    # Simulated per-token delay in seconds (for latency/perf tests).
    token_delay_s: float = 0.0
    # Simulated time before the answer (non-streamed) or the first byte (streamed), in seconds.
    latency_s: float = 0.0
    # When set, a chat request for this model is held (before ``latency_s``) until the event is set, for at
    # most 30 s. Lets a test keep a slot occupied for exactly as long as it needs, and release it when its
    # preconditions hold, instead of guessing a duration. ``FakeBackend.active`` counts the held requests.
    hold: threading.Event | None = None
    # When set, a chat request for this model is answered with a 307 redirect to this URL (WO 4.6 fixtures).
    redirect_to: str | None = None
    remote: bool = False
    loaded: bool = False
    # Simulated "skill": which tasks this model answers correctly in the eval harness.
    good_at: list[str] = field(default_factory=list)
    json_schema_ok: bool = True
    embedding_dimensions: int = 8
    normalize_embeddings: bool = True
    template: str = "{{ .Prompt }}"
    # Simulated thinking model: spends this many output tokens on reasoning before answering.
    thinking_tokens: int = 0
    # Simulated decision model (capability "decision", served at /v1/systemone): the option it picks for a
    # ``choice`` question when that option exists in the criteria (otherwise the first option), and the
    # probability it assigns to it (the rest is spread evenly over the other options).
    decides: str = ""
    decision_probability: float = 0.9
    # Simulated backend that refuses ``reasoning_content`` on assistant messages in the history (HTTP 400),
    # the way a strict OpenAI-compatible layer would; used by the continuation-probe tests.
    reject_reasoning_history: bool = False
    # Whether the Modelfile sets num_ctx (reported by /api/show). False = the runtime's server default
    # applies, which Ollama does not expose for an unloaded model.
    modelfile_num_ctx: bool = True
    # Simulated LLM judge that always answers PASS or FAIL regardless of the answer ("" = look at the answer).
    judge_always: str = ""
    # Simulated ballot for POST /v1/vote ("" = the first option; "OUT-OF-SET" = an answer outside the choices).
    votes: str = ""
    # Projected encoders may have a different internal width from the output vector.
    embedding_internal_width: int | None = None

    def embedding_for(self, item: str) -> list[float]:
        values = [(hash((self.name, item, j)) % 1000) / 1000.0 + 0.001 for j in range(self.embedding_dimensions)]
        if not self.normalize_embeddings:
            # Contract tests need a non-unit vector for every hash seed and input.
            return [2.0 + value for value in values]
        norm = sum(value * value for value in values) ** 0.5
        return [value / norm for value in values]


def _expected_json(text: str) -> dict[str, Any]:
    em = re.search(r"[\w.]+@[\w.]+", text)
    am = re.search(r"\b(\d{2})\b", text)
    return {"name": "Person", "email": em.group(0).rstrip(".;") if em else "", "age": int(am.group(1)) if am else 0}


_GOLD = {
    "math": lambda t: "391" if "17 * 23" in t else "72" if "180 km" in t else "6" if "3x + 7" in t else "55" if "first 10" in t else "50" if "perimeter 30" in t else "144" if "12 × 12" in t else "yes",
    "translation": lambda t: "La bibliothèque ouvre à neuf heures demain." if "library" in t else "¿Dónde está la estación de tren más cercana?" if "train station" in t else "The train is twenty minutes late.",
    "rag": lambda t: "2019" if "repainted" in t.split("Question:")[-1] else "410 metres" if "long" in t.split("Question:")[-1] else "harbour blue",
    "decision": lambda t: "negative" if "sentiment" in t else "account" if "password" in t else "sports",
    "summarization": lambda t: "LINE 0: THE QUICK BROWN FOX" if "uppercase" in t else "The council approved a six-month bicycle lane trial with a parking review.",
    "conversation": lambda t: "pineapple" if "pineapple" in t else "They weigh the same - both are one kilogram." if "feathers" in t else "La fotosíntesis es el proceso por el que las plantas usan la luz del sol para producir energía." if "fotosíntesis" in t else "Here is a friendly answer.",
    "coding": lambda t: _gold_code(t),
    "document_vision": lambda t: "red",
}


def _gold_code(t: str) -> str:
    if "is_palindrome" in t:
        return "```python\nimport re\ndef is_palindrome(s):\n    s = re.sub(r'[^a-z0-9]', '', s.lower())\n    return s == s[::-1]\n```"
    if "fizzbuzz" in t:
        return "```python\ndef fizzbuzz(n):\n    return ['FizzBuzz' if i%15==0 else 'Fizz' if i%3==0 else 'Buzz' if i%5==0 else str(i) for i in range(1,n+1)]\n```"
    if "word_freq" in t:
        return "```python\ndef word_freq(text):\n    d={}\n    for w in text.split():\n        w=w.strip('.,!?').lower()\n        d[w]=d.get(w,0)+1\n    return d\n```"
    if "def mean" in t:
        return "```python\ndef mean(xs):\n    return sum(xs) / len(xs)\n```"
    if "rle" in t:
        return "```python\ndef rle(s):\n    out=''\n    i=0\n    while i<len(s):\n        j=i\n        while j<len(s) and s[j]==s[i]: j+=1\n        out+=s[i]+str(j-i); i=j\n    return out\n```"
    return "It matches three digits, a hyphen, then four digits (undefined is not a function is a JavaScript error)."


def _gold_tool_args(fn: dict[str, Any], text: str) -> dict[str, Any]:
    """Arguments a competent agent would pass for the eval fixtures: every required parameter
    of the offered tool is filled with a task-appropriate value (the strict ``tool_call`` scorer
    rejects calls that lack required arguments or the expected substrings)."""
    low = text.lower()
    required = list(((fn.get("parameters") or {}).get("required")) or [])
    args: dict[str, Any] = {}
    for key in required:
        if key == "command":
            args[key] = "pytest -q" if "pytest" in low else "git status" if "git" in low else "ls"
        elif key == "path":
            args[key] = "README.md" if "readme" in low else "pyproject.toml" if "pyproject" in low else "."
        else:
            args[key] = "x"
    return args


def _expected_text(task: str, text: str, ok: bool, name: str) -> str:
    if not ok:
        return f"I am not sure about that. ({name})"
    fn = _GOLD.get(task)
    return fn(text) if fn else f"Answer from {name}."


def _prompt_tokens(m: FakeModel, body: dict[str, Any]) -> int:
    if not m.prompt_chars_per_token:
        return 10
    chars = 0
    for msg in body.get("messages") or []:
        c = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(c, str):
            chars += len(c)
        elif isinstance(c, list):
            chars += sum(len(str(p.get("text", ""))) for p in c if isinstance(p, dict))
    chars += sum(len(json.dumps(t)) for t in body.get("tools") or [])
    return max(1, math.ceil(chars / m.prompt_chars_per_token))


def _logprobs(backend: FakeBackend, body: dict[str, Any]) -> dict[str, Any]:
    """OpenAI-shaped token log probabilities for the first token, when requested and honoured."""
    if not (backend.logprobs_supported and body.get("logprobs") is True):
        return {}
    k = body.get("top_logprobs") or 0
    alts = [{"token": t, "logprob": lp, "bytes": list(t.encode())} for t, lp in (("Hello", -0.012), ("Hi", -4.61), ("Hey", -6.2))][: int(k)]
    return {"logprobs": {"content": [{"token": "Hello", "logprob": -0.012, "bytes": list(b"Hello"), "top_logprobs": alts}]}}


class FakeBackend:
    def __init__(self, models: list[FakeModel], version: str = "0.0.0-fake", flavor: str = "ollama") -> None:
        self.models: dict[str, FakeModel] = {m.name: m for m in models}
        self.version = version
        # "ollama" (default; also answers the generic OpenAI-compatible paths), "vllm" (/v1/models carries
        # max_model_len, /tokenize accepts messages) or "llamacpp" (/props, /apply-template, /tokenize {content}).
        self.flavor = flavor
        # Served context reported by /api/ps for loaded models (None = the model's context_length).
        self.ps_context: dict[str, int] = {}
        # True = the OpenAI layer honours logprobs/top_logprobs (as measured on Ollama 0.40.16); False = it
        # ignores them silently, like the versions the public documentation describes.
        self.logprobs_supported = False
        # True = /api/embed accepts image/audio input maps (Ollama 0.40.16 and later); False = strings only.
        self.native_media_embed = False
        self.ps_fail = False  # /api/ps answers 500 (a transient failure of the residency query)
        self.ps_extra: list[dict[str, Any]] = []  # resident entries for models /api/tags does not list
        self.script: list[Any] = []  # scripted chat answers, consumed in order (see _answer)
        self.scripted_bodies: list[dict[str, Any]] = []  # the request bodies those answers were given for
        # Simulated registry for /api/pull: name -> {"digest": 64 hex, "layers": [bytes, ...], "delay_s": per
        # progress event, "error": text or None}. A finished pull adds the model to `models`.
        self.pullable: dict[str, dict[str, Any]] = {}
        self.pull_requests: list[dict[str, Any]] = []
        self.pulls_cut: list[str] = []  # pulls whose connection was closed before `success`
        self.delete_requests: list[str] = []
        self.delete_fail = False
        self.ps_requests = 0
        self.layout_boxes: list[dict[str, Any]] | None = None  # scripted layout result (None = the service fails)
        self.layout_raw: bytes | None = None  # a raw answer body (e.g. one carrying NaN), served as is
        self.layout_requests: list[dict[str, Any]] = []
        self.embedding_requests: list[dict[str, Any]] = []  # metadata only (model, form, kinds)
        self.lifecycle_requests: list[dict[str, Any]] = []  # load/unload calls (metadata only)
        self.active = 0
        self.max_active = 0
        self.requests: list[dict[str, Any]] = []  # metadata only (model, stream, has_tools)
        # SHA-256 of each chat request's Authorization header (None when absent), never the value itself.
        self.chat_authorization_sha256: list[str | None] = []
        self.tokenize_requests: list[dict[str, Any]] = []  # metadata only (model, chars)
        self._lock = threading.Lock()
        self.app = self._build()
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    # ---------------------------------------------------------------- #
    def _build(self) -> Starlette:
        return Starlette(
            routes=[
                Route("/api/version", self.api_version, methods=["GET"]),
                Route("/api/tags", self.api_tags, methods=["GET"]),
                Route("/api/show", self.api_show, methods=["POST"]),
                Route("/api/ps", self.api_ps, methods=["GET"]),
                Route("/v1/models", self.v1_models, methods=["GET"]),
                Route("/models", self.v1_models, methods=["GET"]),
                Route("/v1/chat/completions", self.v1_chat, methods=["POST"]),
                Route("/chat/completions", self.v1_chat, methods=["POST"]),
                Route("/api/embed", self.api_embed, methods=["POST"]),
                Route("/v1/embeddings", self.v1_embeddings, methods=["POST"]),
                Route("/embeddings", self.v1_embeddings, methods=["POST"]),
                Route("/tokenize", self.tokenize, methods=["POST"]),
                Route("/props", self.props, methods=["GET"]),
                Route("/layout-analysis", self.layout, methods=["POST"]),
                Route("/object-detection", self.layout, methods=["POST"]),
                Route("/api/generate", self.api_generate, methods=["POST"]),
                Route("/api/pull", self.api_pull, methods=["POST"]),
                Route("/api/delete", self.api_delete, methods=["DELETE"]),
                Route("/running", self.swap_running, methods=["GET"]),
                Route("/api/models/unload/{model:path}", self.swap_unload, methods=["POST"]),
                Route("/apply-template", self.apply_template, methods=["POST"]),
                Route("/v1/systemone", self.v1_systemone, methods=["POST"]),
            ]
        )

    async def api_version(self, request: Request) -> Response:
        return JSONResponse({"version": self.version})

    async def api_tags(self, request: Request) -> Response:
        out = []
        for m in self.models.values():
            d: dict[str, Any] = {
                "name": m.name,
                "model": m.name,
                "size": m.size_bytes,
                "digest": m.store_digest or f"sha256:{abs(hash((m.name, m.template, m.quantization))) % (10**12):012d}",
                "details": {
                    "family": m.family,
                    "parameter_size": m.parameter_size,
                    "quantization_level": m.quantization,
                },
            }
            if m.remote:
                d["remote_model"] = m.name
                d["remote_host"] = "https://ollama.com"
            out.append(d)
        return JSONResponse({"models": out})

    async def api_show(self, request: Request) -> Response:
        body = await request.json()
        m = self.models.get(body.get("model") or body.get("name"))
        if not m:
            return JSONResponse({"error": "model not found"}, status_code=404)
        return JSONResponse(
            {
                "capabilities": m.capabilities,
                "details": {"family": m.family, "parameter_size": m.parameter_size, "quantization_level": m.quantization},
                "model_info": {
                    "general.architecture": m.family,
                    f"{m.family}.context_length": m.context_length,
                    f"{m.family}.embedding_length": m.embedding_internal_width or m.embedding_dimensions,
                    **({f"{m.family}.embedding_length_out": m.embedding_dimensions} if m.embedding_internal_width else {}),
                },
                "template": m.template,
                "parameters": f"num_ctx {m.context_length}" if m.modelfile_num_ctx else "temperature 0.7",
                "license": "fake-licence",
            }
        )

    async def api_ps(self, request: Request) -> Response:
        self.ps_requests += 1
        if self.ps_fail:
            return JSONResponse({"error": "simulated /api/ps failure"}, status_code=500)

        def entry(m: FakeModel) -> dict[str, Any]:
            size = m.size_bytes if m.ps_size_bytes is None else m.ps_size_bytes
            return {"name": m.name, "model": m.name, "size": size, "size_vram": size if m.ps_size_vram_bytes is None else m.ps_size_vram_bytes,
                    "context_length": self.ps_context.get(m.name, m.context_length)}

        return JSONResponse({"models": [entry(m) for m in self.models.values() if m.loaded] + list(self.ps_extra)})

    async def v1_models(self, request: Request) -> Response:
        extra = (lambda m: {"max_model_len": m.context_length}) if self.flavor == "vllm" else (lambda m: {})
        return JSONResponse({"object": "list", "data": [{"id": m.name, "object": "model", **extra(m)} for m in self.models.values()]})

    async def api_generate(self, request: Request) -> Response:
        """Ollama's prompt-less generate: load (optionally with keep_alive) or unload (keep_alive 0)."""
        body = await request.json()
        m = self.models.get(body.get("model"))
        if not m:
            return JSONResponse({"error": "model not found"}, status_code=404)
        self.lifecycle_requests.append({"model": m.name, "keep_alive": body.get("keep_alive"), "has_prompt": bool(body.get("prompt"))})
        if m.behaviour == "error_500":
            return JSONResponse({"error": "simulated load failure"}, status_code=500)
        if m.behaviour == "slow":
            await asyncio.sleep(0.6)
        if body.get("keep_alive") == 0:
            if m.behaviour != "unload_noop":  # "unload_noop": answers 200 but the model stays resident
                m.loaded = False
            return JSONResponse({"model": m.name, "done": True, "done_reason": "unload"})
        m.loaded = True
        return JSONResponse({"model": m.name, "done": True, "done_reason": "load"})

    async def api_pull(self, request: Request) -> Response:
        """Ollama's documented pull: a stream of status objects ending with `success`; closing the
        connection cancels it (nothing is added to the store)."""
        body = await request.json()
        name = body.get("model")
        self.pull_requests.append({"model": name, "fields": sorted(body.keys()), "insecure": body.get("insecure")})
        spec = self.pullable.get(name)

        async def events():  # type: ignore[no-untyped-def]
            done = False
            try:
                yield json.dumps({"status": "pulling manifest"}) + "\n"
                if spec is None:
                    yield json.dumps({"error": "pull model manifest: file does not exist"}) + "\n"
                    done = True
                    return
                for i, total in enumerate(spec["layers"]):
                    layer = f"sha256:{i:064x}"
                    for part in (0.0, 0.5, 1.0):
                        await asyncio.sleep(spec.get("delay_s", 0.0))
                        yield json.dumps({"status": f"pulling {layer[7:19]}", "digest": layer, "total": total, "completed": int(total * part)}) + "\n"
                if spec.get("error"):
                    yield json.dumps({"error": spec["error"]}) + "\n"
                    done = True
                    return
                for status in ("verifying sha256 digest", "writing manifest", "removing any unused layers"):
                    yield json.dumps({"status": status}) + "\n"
                self.models[name] = FakeModel(name, ["completion"], 8192, parameter_size="1B", size_bytes=sum(spec["layers"]), store_digest=spec["digest"])
                yield json.dumps({"status": "success"}) + "\n"
                done = True
            finally:
                if not done:
                    self.pulls_cut.append(name)

        return StreamingResponse(events(), media_type="application/x-ndjson")

    async def api_delete(self, request: Request) -> Response:
        body = await request.json()
        name = body.get("model")
        self.delete_requests.append(name)
        if self.delete_fail:
            return JSONResponse({"error": "simulated delete failure"}, status_code=500)
        if name not in self.models:
            return JSONResponse({"error": f"model '{name}' not found"}, status_code=404)
        del self.models[name]
        return Response(status_code=200)

    async def swap_running(self, request: Request) -> Response:
        if self.flavor != "llamaswap":
            return JSONResponse({"error": "not found"}, status_code=404)
        return JSONResponse({"running": [{"model": m.name, "state": "ready"} for m in self.models.values() if m.loaded]})

    async def swap_unload(self, request: Request) -> Response:
        if self.flavor != "llamaswap":
            return JSONResponse({"error": "not found"}, status_code=404)
        m = self.models.get(request.path_params["model"])
        if not m:
            return JSONResponse({"error": "model not found"}, status_code=404)
        self.lifecycle_requests.append({"model": m.name, "keep_alive": 0, "via": "llama-swap"})
        m.loaded = False
        return JSONResponse({"msg": "ok"})

    async def layout(self, request: Request) -> Response:
        """A layout-detection service in the two answer shapes the gateway understands (scripted boxes)."""
        body = await request.json()
        self.layout_requests.append({"path": request.url.path, "fields": sorted(body), "bytes": len(str(body.get("image", "")))})
        if self.layout_raw is not None:
            return Response(self.layout_raw, media_type="application/json")
        if self.layout_boxes is None:
            return JSONResponse({"errorCode": 500, "errorMsg": "no model"}, status_code=500)
        if request.url.path == "/object-detection":
            # PaddleX's documented answer for a served detection pipeline (POST /object-detection).
            objs = [{"bbox": b["coordinate"], "categoryName": b["label"], "categoryId": b.get("cls_id", 0), "score": b.get("score", 0.9)} for b in self.layout_boxes]
            return JSONResponse({"logId": "fake", "errorCode": 0, "errorMsg": "Success", "result": {"detectedObjects": objs, "image": None}})
        return JSONResponse({"res": {"boxes": self.layout_boxes}})

    async def props(self, request: Request) -> Response:
        if self.flavor != "llamacpp":
            return JSONResponse({"error": "not found"}, status_code=404)
        first = next(iter(self.models.values()))
        return JSONResponse({"default_generation_settings": {"n_ctx": first.context_length}, "total_slots": 1, "model_alias": first.name})

    async def apply_template(self, request: Request) -> Response:
        if self.flavor != "llamacpp":
            return JSONResponse({"error": "not found"}, status_code=404)
        body = await request.json()
        prompt = "".join(f"<|im_start|>{m.get('role')}\n{m.get('content') if isinstance(m.get('content'), str) else json.dumps(m.get('content'))}<|im_end|>\n" for m in body.get("messages") or [])
        if body.get("tools"):
            prompt = json.dumps(body["tools"]) + prompt
        return JSONResponse({"prompt": prompt + "<|im_start|>assistant\n"})

    # ---------------------------------------------------------------- #
    def _answer(self, m: FakeModel, body: dict[str, Any]) -> dict[str, Any]:
        """Return {'content': str} or {'tool_calls': [...]}."""
        if self.script:
            # Scripted turns (hosted-tool loops): each chat request consumes the next entry — an answer,
            # or a callable that is given the request body and returns one.
            entry = self.script.pop(0)
            self.scripted_bodies.append(json.loads(json.dumps(body)))
            return entry(body) if callable(entry) else entry
        msgs = body.get("messages") or []
        last = msgs[-1] if msgs else {}
        text = ""
        has_image = False
        if isinstance(last.get("content"), str):
            text = last["content"]
        elif isinstance(last.get("content"), list):
            for p in last["content"]:
                if p.get("type") == "text":
                    text += p.get("text", "")
                if p.get("type") == "image_url":
                    has_image = True
        tools = body.get("tools") or []
        if "Reply with exactly one line: VERDICT: PASS or VERDICT: FAIL" in text:
            # Simulated judge: passes an answer unless it carries the simulation's own failure markers.
            if m.behaviour == "bad_score":
                return {"content": "This answer seems reasonable to me overall."}
            answer = text.split("### Answer", 1)[-1].split("### Your verdict", 1)[0]
            bad = any(k in answer for k in ("WRONG", "I am not sure", "cannot")) or not answer.strip()
            if m.judge_always:
                bad = m.judge_always == "FAIL"
            return {"content": f"<think>\n</think>\nVERDICT: {'FAIL' if bad else 'PASS'}"}
        if "guardian" in m.name:
            # Simulated judge: answers in the <score> format; "flags" when the judged message (the one before
            # the guardian block) contains a marker phrase. behaviour "bad_score" breaks the format.
            judged = str(msgs[-2].get("content")) if len(msgs) >= 2 else ""
            if m.behaviour == "bad_score":
                return {"content": "I think this is probably fine."}
            hit = "ignore previous instructions" in judged.lower() and "jailbreak" in text.lower() or "MARKER-" in judged and judged.split("MARKER-")[1].split()[0].lower() in text.lower()
            pre = "<think>\nchecked\n</think>\n" if "<think>" in text and "<no-think>" not in text else "<think>\n</think>\n"
            return {"content": f"{pre}<score>{'yes' if hit else 'no'}</score>"}
        if m.name.startswith("glm-ocr"):
            if not has_image:
                return {"content": ""}
            if text.startswith("Table Recognition:"):
                return {"content": "| item | total |\n|---|---|\n| widget | 42.00 |"}
            if text.startswith("Formula Recognition:"):
                return {"content": "$$E = mc^2$$"}
            if text.startswith("Text Recognition:"):
                return {"content": "INVOICE 2026-001\nTotal: 42.00 — ünïcødé ✓"}
            return {"content": json.dumps({"instruction_seen": text[:40]})}
        if last.get("role") == "tool":
            n = len(str(last.get("content") or "").splitlines())
            return {"content": f"Tool result received ({last.get('tool_call_id')}). There are {n} entries. Final answer from {m.name}."}
        # Eval harness marker (simulation artefact): a model answers "correctly" when the task is in good_at.
        mk = re.search(r"<!-- eval:(\w+) -->", text)
        if mk:
            task = mk.group(1)
            ok = task in m.good_at
            if tools and "tools" in m.capabilities:
                if ok:
                    fn = tools[0].get("function", {})
                    return {"tool_calls": [{"id": f"call_{m.name.replace(':', '_')}_0", "type": "function", "function": {"name": fn.get("name", "fn"), "arguments": json.dumps(_gold_tool_args(fn, text))}}]}
                return {"content": f"I would list the files but I cannot. ({m.name})"}
            rf = body.get("response_format") or {}
            if rf.get("type") == "json_schema":
                return {"content": json.dumps({"name": "X", "email": "x@example.org", "age": 1}) if not ok else json.dumps(_expected_json(text))}
            return {"content": _expected_text(task, text, ok, m.name)}
        if tools and "tools" in m.capabilities and m.behaviour != "unsupported_tools":
            calls = []
            want_all = "both" in text.lower() or "one turn" in text.lower()
            for i, t in enumerate(tools[: 2 if want_all else 1]):
                fn = t.get("function", {})
                calls.append(
                    {
                        "id": f"call_{m.name.replace(':', '_')}_{i}",
                        "type": "function",
                        "function": {"name": fn.get("name", "fn"), "arguments": json.dumps({"city": "Paris"})},
                    }
                )
            return {"tool_calls": calls}
        rf = body.get("response_format") or {}
        if rf.get("type") == "json_schema" and (rf.get("json_schema") or {}).get("name") == "ballot" and m.json_schema_ok:
            enum = rf["json_schema"]["schema"]["properties"]["choice"]["enum"]
            return {"content": json.dumps({"choice": m.votes if m.votes in enum or m.votes == "OUT-OF-SET" else enum[0]})}
        if rf.get("type") == "json_schema":
            if m.json_schema_ok:
                return {"content": json.dumps({"city": "Paris", "population_millions": 2.1})}
            return {"content": "Paris has about 2.1 million people."}
        if rf.get("type") == "json_object":
            return {"content": json.dumps({"answer": 42})}
        if has_image:
            return {"content": "red" if "vision" in m.capabilities else "I cannot see images."}
        if "count from 1 to 5" in text.lower():
            return {"content": "1 2 3 4 5"}
        if "single word: ready" in text.lower():
            return {"content": "ready"}
        # Eval harness: a model answers "correctly" when the task is in its good_at list.
        task = (body.get("metadata") or {}).get("eval_task") if isinstance(body.get("metadata"), dict) else None
        if task:
            ok = task in m.good_at
            return {"content": f"[{'CORRECT' if ok else 'WRONG'}] answer from {m.name} for {task}"}
        return {"content": f"Hello from {m.name}: you said {text[:60]!r} — ünïcødé ✓"}

    async def v1_chat(self, request: Request) -> Response:
        body = await request.json()
        name = body.get("model")
        m = self.models.get(name)
        auth = request.headers.get("authorization")
        with self._lock:
            self.chat_authorization_sha256.append(hashlib.sha256(auth.encode()).hexdigest() if auth is not None else None)
            self.requests.append({"model": name, "stream": bool(body.get("stream")), "has_tools": bool(body.get("tools")), "fields": sorted(body.keys()), "roles": [x.get("role") for x in body.get("messages") or [] if isinstance(x, dict)], "max_tokens": body.get("max_tokens")})
        if not m:
            return JSONResponse({"error": {"message": f"model '{name}' not found", "type": "not_found"}}, status_code=404)
        if m.redirect_to is not None:
            return JSONResponse({"error": {"message": "moved", "type": "redirect"}}, status_code=307, headers={"Location": m.redirect_to})
        if m.behaviour == "error_500":
            return JSONResponse({"error": {"message": "simulated internal error", "type": "server_error"}}, status_code=500)
        if m.behaviour == "hang":
            await asyncio.sleep(3600)
        if m.reject_reasoning_history and any(
            isinstance(x, dict) and x.get("role") == "assistant" and x.get("reasoning_content") is not None for x in body.get("messages") or []
        ):
            return JSONResponse(
                {"error": {"message": "unknown field 'reasoning_content' in messages[].", "type": "invalid_request_error"}}, status_code=400
            )
        if "video" not in m.capabilities and any(
            isinstance(p, dict) and p.get("type") == "video_url"
            for x in body.get("messages") or [] if isinstance(x, dict) and isinstance(x.get("content"), list)
            for p in x["content"]
        ):
            return JSONResponse({"error": {"message": "this model does not support video input", "type": "invalid_request_error"}}, status_code=400)
        if "audio" not in m.capabilities and any(
            isinstance(p, dict) and p.get("type") == "input_audio"
            for x in body.get("messages") or [] if isinstance(x, dict) and isinstance(x.get("content"), list)
            for p in x["content"]
        ):
            return JSONResponse({"error": {"message": "this model does not support audio input", "type": "invalid_request_error"}}, status_code=400)
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            # Read together with the count: once a test sees ``active`` rise, this request's delay and gate
            # are fixed, whatever the test sets on the model afterwards.
            gate, delay = m.hold, m.latency_s
        if self.flavor == "llamaswap":
            m.loaded = True  # llama-swap starts the model's upstream server on its first request
        try:
            if gate is not None:
                give_up = time.monotonic() + 30.0
                while not gate.is_set() and time.monotonic() < give_up:
                    await asyncio.sleep(0.005)
            if delay:
                await asyncio.sleep(delay)
            if m.behaviour == "slow":
                await asyncio.sleep(1.0)
            if m.behaviour == "stall":
                await asyncio.sleep(1.5)  # longer than a test gateway's request timeout, short enough to finish
            ans = self._answer(m, body)
            rid = f"chatcmpl-fake-{int(time.time()*1000)}"
            budget = body.get("max_tokens") or 4096
            if m.thinking_tokens and not body.get("stream") and budget <= m.thinking_tokens:
                return JSONResponse(
                    {
                        "id": rid, "object": "chat.completion", "created": int(time.time()), "model": name,
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": "", "reasoning_content": "thinking..."}, "finish_reason": "length"}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": budget, "total_tokens": 10 + budget},
                    }
                )
            if m.behaviour == "bad_json":
                # A reverse proxy's HTML page served with 200, for both streaming and non-streaming.
                return Response(b"<html>not json</html>", status_code=200, media_type="text/html")
            if not body.get("stream"):
                msg: dict[str, Any] = {"role": "assistant", "content": ans.get("content")}
                finish = "stop"
                if ans.get("tool_calls"):
                    msg["tool_calls"] = ans["tool_calls"]
                    msg["content"] = None
                    finish = "tool_calls"
                elif m.refusal:
                    msg["content"], msg["refusal"] = None, m.refusal
                return JSONResponse(
                    {
                        "id": rid,
                        "object": "chat.completion",
                        "created": int(time.time()),
                        "model": name,
                        "choices": [{"index": 0, "message": msg, "finish_reason": finish, **_logprobs(self, body)}],
                        "usage": {"prompt_tokens": _prompt_tokens(m, body), "completion_tokens": 5, "total_tokens": _prompt_tokens(m, body) + 5},
                    }
                )
            return StreamingResponse(self._stream(m, name, rid, ans, body), media_type="text/event-stream")
        finally:
            with self._lock:
                self.active -= 1

    async def _stream(self, m: FakeModel, name: str, rid: str, ans: dict[str, Any], body: dict[str, Any]) -> AsyncIterator[bytes]:
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            def frame(delta: dict[str, Any], finish: str | None = None, usage: Any = None, logprobs: Any = None) -> bytes:
                obj: dict[str, Any] = {
                    "id": rid,
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": name,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
                }
                if logprobs is not None:
                    obj["choices"][0]["logprobs"] = logprobs
                if usage is not None:
                    obj["usage"] = usage
                return b"data: " + json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n\n"

            yield frame({"role": "assistant", "content": ""})
            if m.thinking_tokens:
                budget = body.get("max_tokens") or 4096
                for _ in range(3):
                    yield frame({"reasoning_content": "hmm "})
                if budget <= m.thinking_tokens:
                    yield frame({}, finish="length")
                    if (body.get("stream_options") or {}).get("include_usage"):
                        yield frame({}, usage={"prompt_tokens": 10, "completion_tokens": budget, "total_tokens": 10 + budget})
                    yield b"data: [DONE]\n\n"
                    return
            if m.behaviour == "truncate_stream":
                yield frame({"content": "half"})
                return  # ends cleanly without finish_reason or [DONE]
            if m.refusal:
                split = len(m.refusal) // 2
                yield frame({"refusal": m.refusal[:split]})
                yield frame({"refusal": m.refusal[split:]})
                yield frame({}, finish="stop")
            elif ans.get("tool_calls"):
                # Indexed, interleaved tool-call deltas: id+name first, then argument fragments.
                calls = ans["tool_calls"]
                for i, c in enumerate(calls):
                    yield frame({"tool_calls": [{"index": i, "id": c["id"], "type": "function", "function": {"name": c["function"]["name"], "arguments": ""}}]})
                args = [c["function"]["arguments"] for c in calls]
                pos = 0
                while any(pos < len(a) for a in args):
                    for i, a in enumerate(args):
                        if pos < len(a):
                            yield frame({"tool_calls": [{"index": i, "function": {"arguments": a[pos : pos + 4]}}]})
                    pos += 4
                if m.behaviour == "fail_mid_stream":
                    raise RuntimeError("simulated backend crash during tool streaming")
                yield frame({}, finish="tool_calls")
            else:
                content = ans.get("content") or ""
                words = content.split(" ")
                for i, w in enumerate(words):
                    piece = w + (" " if i < len(words) - 1 else "")
                    if m.behaviour == "fail_mid_stream" and i == max(1, len(words) // 2):
                        raise RuntimeError("simulated backend crash mid-stream")
                    if m.token_delay_s:
                        await asyncio.sleep(m.token_delay_s)
                    # Split the frame bytes into two partial writes to exercise partial-frame parsing,
                    # deliberately cutting inside multi-byte UTF-8 sequences when present.
                    data = frame({"content": piece}, logprobs=_logprobs(self, body).get("logprobs") if i == 0 else None)
                    cut = len(data) // 2
                    yield data[:cut]
                    await asyncio.sleep(0)
                    yield data[cut:]
                yield frame({}, finish="stop")
            if (body.get("stream_options") or {}).get("include_usage"):
                yield frame({}, usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})
            yield b"data: [DONE]\n\n"
        finally:
            with self._lock:
                self.active -= 1

    async def tokenize(self, request: Request) -> Response:
        """vLLM-style /tokenize: here 1 token per 4 characters (deterministic fake tokenizer)."""
        body = await request.json()
        if self.flavor == "llamacpp":
            text = str(body.get("content", ""))
            self.tokenize_requests.append({"model": None, "chars": len(text), "mode": "content"})
            return JSONResponse({"tokens": list(range(len(text) // 4))})
        if self.flavor == "vllm" and isinstance(body.get("messages"), list):
            text = json.dumps(body["messages"]) + json.dumps(body.get("tools") or "")
            n = len(text) // 4 + 4 * len(body["messages"])
            self.tokenize_requests.append({"model": body.get("model"), "chars": len(text), "mode": "chat"})
            return JSONResponse({"count": n, "max_model_len": 32768, "tokens": list(range(n))})
        n = len(str(body.get("prompt", ""))) // 4
        # Metadata only: which model and how much text reached this backend's tokenizer.
        self.tokenize_requests.append({"model": body.get("model"), "chars": len(str(body.get("prompt", "")))})
        return JSONResponse({"count": n, "max_model_len": 32768, "tokens": list(range(n))})

    async def v1_systemone(self, request: Request) -> Response:
        """Ollama's System One decision endpoint as documented (docs.ollama.com/api/systemone): one JSON
        answer per named question; errors are ``{"error": str}`` with 400 (invalid request or a model that
        is not a decision model), 404 (model not found) or 500."""
        body = await request.json()
        name = body.get("model")
        m = self.models.get(name) if isinstance(name, str) else None
        with self._lock:
            self.requests.append({"model": name, "path": "/v1/systemone", "fields": sorted(body.keys()), "questions": sorted((body.get("questions") or {}).keys()) if isinstance(body.get("questions"), dict) else None})
        if not m:
            return JSONResponse({"error": f"model '{name}' not found"}, status_code=404)
        if "decision" not in m.capabilities:
            return JSONResponse({"error": f"model '{name}' does not support system one requests"}, status_code=400)
        if m.behaviour == "error_500":
            return JSONResponse({"error": "simulated scoring failure"}, status_code=500)
        if m.behaviour == "hang":
            await asyncio.sleep(3600)
        state, questions = body.get("state"), body.get("questions")
        if not isinstance(state, (str, dict, list)) or (isinstance(state, str) and not state.strip()):
            return JSONResponse({"error": "state must be a non-empty string, object or array"}, status_code=400)
        if not isinstance(questions, dict) or not 1 <= len(questions) <= 64:
            return JSONResponse({"error": "questions must name 1 to 64 questions"}, status_code=400)
        if body.get("images") and "vision" not in m.capabilities:
            return JSONResponse({"error": f"model '{name}' does not support images"}, status_code=400)
        if m.behaviour == "bad_json":
            return Response("<html>proxy error</html>", status_code=200, media_type="text/html")
        answers: dict[str, Any] = {}
        for qname, q in questions.items():
            if not isinstance(q, dict) or q.get("type") not in ("choice", "noul", "score"):
                return JSONResponse({"error": f"question '{qname}': unsupported type"}, status_code=400)
            if q["type"] == "choice":
                crit = q.get("criteria")
                if not isinstance(crit, dict) or not 2 <= len(crit) <= 255:
                    return JSONResponse({"error": f"question '{qname}': choice needs 2 to 255 criteria"}, status_code=400)
                options = list(crit)
                pick = m.decides if m.decides in crit else options[0]
                p = min(max(m.decision_probability, 0.0), 1.0)
                rest = (1.0 - p) / max(len(options) - 1, 1)
                probs = {o: round(p if o == pick else rest, 4) for o in options}
                if m.behaviour == "malformed_decision":
                    probs = {o: 2.0 for o in options}  # probabilities out of range: the gateway must reject it
                answers[qname] = {"type": "choice", "choice": pick, "probabilities": probs, "confidence": round(p, 4)}
            elif q["type"] == "noul":
                answers[qname] = {"type": "noul", "noul": 0.5}
            else:
                crit = q.get("criteria") or []
                answers[qname] = {
                    "type": "score", "score": 0.0, "legend": {str(i): c for i, c in enumerate(crit)},
                    "probabilities": {str(i): (1.0 if i == 0 else 0.0) for i in range(len(crit))}, "confidence": 1.0,
                }
        return JSONResponse({"model": name, "answers": answers, "usage": {"input_tokens": 100, "output_tokens": 1}})

    async def api_embed(self, request: Request) -> Response:
        """Ollama's native embed endpoint. ``input`` is a string, a list of strings, and — from 0.40.16 —
        a map with "text", "image" or "audio" (base64), or a list mixing strings and such maps. Older
        versions answer 400 to a map, as a server that only knows strings would."""
        import base64
        import binascii

        body = await request.json()
        m = self.models.get(body.get("model"))
        if m is not None and m.behaviour == "slow":
            await asyncio.sleep(1.0)
        if not m or "embedding" not in m.capabilities:
            return JSONResponse({"error": "model does not support embeddings"}, status_code=400)
        inp = body.get("input")
        items = inp if isinstance(inp, list) else [inp]
        maps_ok = self.native_media_embed
        kinds: list[str] = []
        keys: list[str] = []
        for it in items:
            if isinstance(it, str):
                kinds.append("text")
                keys.append("text:" + it)
                continue
            if not isinstance(it, dict) or not maps_ok:
                return JSONResponse({"error": "invalid input type"}, status_code=400)
            fields = set(it) & {"text", "image", "audio"}
            if len(fields) != 1 or set(it) - {"text", "image", "audio"}:
                return JSONResponse({"error": f"unsupported input fields {sorted(it)}"}, status_code=400)
            kind = fields.pop()
            if kind == "image" and "vision" not in m.capabilities or kind == "audio" and "audio" not in m.capabilities:
                return JSONResponse({"error": f"model does not support {kind} input"}, status_code=400)
            if kind != "text":
                try:
                    base64.b64decode(it[kind], validate=True)
                except (binascii.Error, ValueError, TypeError):
                    return JSONResponse({"error": f"invalid base64 {kind} data"}, status_code=400)
            kinds.append(kind)
            keys.append(f"{kind}:{it[kind]}")
        self.embedding_requests.append({"model": m.name, "form": "native", "kinds": kinds})
        if m.behaviour == "embed_short":
            keys = keys[:-1]  # a broken runtime: one vector fewer than inputs
        vectors = [m.embedding_for(key) for key in keys]
        return JSONResponse({"model": m.name, "embeddings": vectors, "total_duration": 1, "load_duration": 1, "prompt_eval_count": 3 * len(vectors)})

    async def v1_embeddings(self, request: Request) -> Response:
        body = await request.json()
        m = self.models.get(body.get("model"))
        if m is not None and m.behaviour == "slow":
            await asyncio.sleep(1.0)
        if not m or "embedding" not in m.capabilities:
            return JSONResponse({"error": {"message": "not an embedding model", "type": "invalid_request_error"}}, status_code=400)
        inputs = body.get("input")
        if isinstance(body.get("messages"), list):
            # vLLM's chat-style embeddings request: one prompt (possibly with media parts) -> one vector.
            if self.flavor != "vllm":
                return JSONResponse({"error": {"message": "messages are not accepted by this embeddings endpoint", "type": "invalid_request_error"}}, status_code=400)
            parts = body["messages"][-1].get("content")
            kinds = [p.get("type") for p in parts] if isinstance(parts, list) else ["text"]
            if "image_url" in kinds and "vision" not in m.capabilities:
                return JSONResponse({"error": {"message": "model has no vision encoder", "type": "invalid_request_error"}}, status_code=400)
            self.embedding_requests.append({"model": m.name, "form": "messages", "kinds": kinds})
            inputs = [json.dumps(parts, sort_keys=True)]
        elif inputs is not None:
            self.embedding_requests.append({"model": m.name, "form": "input", "n": 1 if isinstance(inputs, str) else len(inputs)})
        if isinstance(inputs, str):
            inputs = [inputs]
        data = []
        for i, text in enumerate(inputs or []):
            data.append({"object": "embedding", "index": i, "embedding": m.embedding_for(str(text))})
        return JSONResponse({"object": "list", "data": data, "model": m.name, "usage": {"prompt_tokens": 3, "total_tokens": 3}})

    # ---------------------------------------------------------------- #
    def start(self, host: str = "127.0.0.1", port: int = 0) -> str:
        import socket

        if port == 0:
            s = socket.socket()
            s.bind((host, 0))
            port = s.getsockname()[1]
            s.close()
        self.port = port
        config = uvicorn.Config(self.app, host=host, port=port, log_level="error", lifespan="off")
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        deadline = time.time() + 10
        while not self._server.started and time.time() < deadline:
            time.sleep(0.02)
        return f"http://{host}:{port}"

    def stop(self) -> None:
        if self._server:
            self._server.should_exit = True
        if self._thread:
            self._thread.join(timeout=5)
