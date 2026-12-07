"""Ollama adapter.

Discovery uses Ollama's native API for truthful metadata (``/api/tags``,
``/api/show``, ``/api/ps``, ``/api/version``); inference is forwarded through
Ollama's OpenAI-compatible endpoints so tool semantics are preserved exactly
as Ollama implements them.

Request fields on Ollama's OpenAI layer follow positive evidence only
(https://docs.ollama.com/api/openai-compatibility, checked 2026-12-05):

* documented as supported and forwarded: ``messages`` (text, base64 images), ``tools``, ``response_format``,
  ``stream``, ``stream_options.include_usage``, ``temperature``, ``top_p``, ``max_tokens``, ``stop``, ``seed``,
  ``frequency_penalty``, ``presence_penalty``, ``reasoning_effort``;
* documented as unsupported: ``tool_choice``, ``logit_bias``, ``user``, ``n``, image URLs, and the feature
  "Logprobs";
* measured against the documentation: ``logprobs`` / ``top_logprobs`` are honoured by Ollama 0.40.16
  (owner's GX10, 2026-12-05, streamed and non-streamed; the translation is in ``openai/openai.go`` of that
  tag). They are forwarded only to a runtime whose reported version is at least the measured one; an older
  or unreadable version keeps the documented exclusion;
* not listed at all (``max_completion_tokens``, ``parallel_tool_calls``, ``modalities``, ``audio``,
  ``prediction``, ``web_search_options`` ...): never forwarded as they are — translated to a documented
  field where the meaning is the same, dropped with a recorded note where the field asks for nothing the
  answer depends on, and refused otherwise. ``OLLAMA_FIELD_POLICY`` is the whole table.

``keep_alive`` (WO 3.1) is an operator setting, never a client field: a client's ``keep_alive`` is refused
by the protocol layer as before. The OpenAI-compatible page does not list ``keep_alive``, while the native
``/api/chat`` and ``/api/generate`` document it (docs/clients/ollama.md has the URLs and the check date). So the
configured value (``deployments[].keep_alive_s``, else ``backends[].keep_alive_s``; managed backends only) is
applied after the answer with the documented prompt-less native ``POST /api/generate`` - the same call as an
explicit load, which loads a model that is not resident - in the background: after a 200 answer, or when a 200
stream is closed. It is sent only through ``LifecycleManager.keep_alive_after_chat`` (fresh residency, lifecycle
lock, a reservation taken without queueing or eviction); otherwise it is skipped. Nothing is sent when nothing is
configured.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from ..config import BackendConfig
from ..registry import CAPABILITY_KEYS, Deployment, merge_capabilities
from .base import AdapterError, BaseAdapter, UpstreamResponse

log = logging.getLogger("modelsaar.adapters.ollama")

# How long the background keep_alive call may take (seconds). It runs after the client's answer, so it
# never delays it; the bound only limits how long a lifecycle operation can wait behind it.
KEEP_ALIVE_CALL_TIMEOUT_S = 30.0

# The lifecycle manager's guard: (deployment, configured seconds, send(seconds)) -> outcome. It decides
# whether to send (not while the model drains or a lifecycle operation runs) and with what value.
KeepAliveRunner = Callable[[Deployment, int, Callable[[int], Awaitable[None]]], Awaitable[str]]

_CLOUD_NAME = re.compile(r"(:cloud$|-cloud$|-cloud:)")

# Ollama does not expose the server's default context length through the API for a model that is not
# loaded. Its documented default depends on the machine (docs.ollama.com/context-length, checked
# 2026-12-05): 4k below 24 GiB of VRAM, 32k from 24 to 48 GiB, 256k from 48 GiB, unless
# OLLAMA_CONTEXT_LENGTH, the app setting or a Modelfile num_ctx says otherwise. The gateway cannot see
# which applies, so it assumes the smallest documented default: never more than the runtime serves.
OLLAMA_ASSUMED_DEFAULT_NUM_CTX = 4096


PS_MEMORY_SOURCE = "ollama /api/ps"

# First Ollama version on which a behaviour that the public documentation does not (yet) list was measured.
# A runtime reporting an older, pre-release or unreadable version is treated as the documentation describes.
OLLAMA_MEASURED_SINCE: dict[str, tuple[int, int, int]] = {
    "logprobs": (0, 40, 16),  # chat logprobs + top_logprobs, streamed and non-streamed (issue #32, 2026-12-05)
    # POST /api/embed with `input` items that are maps carrying "image" or "audio" (base64), alone or mixed
    # with strings. The request type of the v0.40.16 tag says so (api/types.go, EmbedRequest.Input); the public
    # endpoint page describes text only. Measured by the owner on the GX10 with embeddinggemma-2: two images
    # and two audio clips each returned distinct 768-dimensional vectors (issue #32, 2026-12-05).
    "native_media_embed": (0, 40, 16),
}

# Every chat field the gateway accepts, and what the Ollama path does with it.
#   forward    documented as supported: sent unchanged
#   translate  not documented under this name; sent as the documented field with the same meaning
#   measured   forwarded only to a runtime at or above OLLAMA_MEASURED_SINCE[<key>]; refused otherwise
#   drop       asks for nothing the answer depends on: not sent, noted in the decision record
#   consume    a gateway-level field: used by the gateway, never sent
#   refuse     cannot be honoured: a request that actively uses it is not routed here
#   special    tool_choice (auto/none are expressible, required/named are refused) and model
OLLAMA_FIELD_POLICY: dict[str, str] = {
    "model": "special", "tool_choice": "special",
    "messages": "forward", "tools": "forward", "response_format": "forward", "stream": "forward", "stream_options": "forward",
    "temperature": "forward", "top_p": "forward", "max_tokens": "forward", "stop": "forward", "presence_penalty": "forward",
    "frequency_penalty": "forward", "seed": "forward", "reasoning_effort": "forward",
    "max_completion_tokens": "translate",
    "logprobs": "measured", "top_logprobs": "measured",
    "user": "drop", "metadata": "drop", "store": "drop", "prompt_cache_key": "drop", "service_tier": "drop",
    "prediction": "drop", "parallel_tool_calls": "drop",
    "modelsaar": "consume", "session_id": "consume", "cache_prompt": "consume",
    "logit_bias": "refuse", "n": "refuse", "modalities": "refuse", "audio": "refuse", "web_search_options": "refuse",
}
_DROP_NOTES = {
    "prediction": "prediction is a latency hint that Ollama's OpenAI layer does not document; not forwarded (the answer does not depend on it)",
    "parallel_tool_calls": (
        "parallel_tool_calls is not a documented field of Ollama's OpenAI layer; not forwarded (true is routed only to a "
        "deployment whose parallel tool calls were probed; false cannot be enforced by this runtime)"
    ),
}


def version_tuple(version: str) -> tuple[int, int, int] | None:
    """``"0.40.16"`` -> ``(0, 40, 16)``. Anything that is not exactly three dot-separated numbers — a
    pre-release (``0.41.0-rc1``), a build suffix, an empty string — is None: not a version a measurement
    can be tied to."""
    m = re.fullmatch(r"(\d{1,4})\.(\d{1,4})\.(\d{1,4})", (version or "").strip())
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def memory_observation(entry: dict[str, Any]) -> dict[str, Any]:
    """One /api/ps entry as a memory observation. Documented fields (docs.ollama.com/api/ps, checked
    2026-12-05): ``size`` "Size of the model in bytes" — for a running model this is what the loaded model
    occupies in total, GPU and CPU together, including the allocation for ``context_length``; ``size_vram``
    "VRAM usage in bytes" — the part of it in GPU memory (`ollama ps` derives its CPU/GPU split from the two).
    Values that are not non-negative numbers are dropped rather than guessed."""
    def num(v: Any) -> int | None:
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0 else None

    size, vram = num(entry.get("size")), num(entry.get("size_vram"))
    if size is not None and size == 0:
        size = None  # a running model occupying nothing is not an observation
    if size is not None and vram is not None and vram > size:
        vram = size  # the GPU share cannot exceed the whole
    out: dict[str, Any] = {"source": PS_MEMORY_SOURCE, "observed_at": time.time()}
    if size is not None:
        out["size"] = size
    if vram is not None:
        out["size_vram"] = vram
    lc = entry.get("context_length")
    if isinstance(lc, int) and not isinstance(lc, bool) and lc > 0:
        out["context_length"] = lc
    return out if ("size" in out or "size_vram" in out) else {}


class OllamaAdapter(BaseAdapter):
    type_name = "ollama"
    reports_residency = True  # /api/ps is a real observation of resident models
    reports_resident_memory = True  # ... and of what each one occupies (size, size_vram)
    adapter_capabilities = {
        # Ollama's OpenAI-compatible layer documents no video content parts (checked 2026-12-05).
        "video_in": "unsupported",
        "tool_choice_required": "unsupported",  # OpenAI layer ignores tool_choice
        "json_object": "supported",
        "streaming": "supported",
    }

    def __init__(self, cfg: BackendConfig, allowed_hosts: set[str]) -> None:
        super().__init__(cfg, allowed_hosts)
        # Operator keep_alive after chat (WO 3.1): the lifecycle manager installs its guard here.
        self.keep_alive_runner: KeepAliveRunner | None = None
        self._keep_alive_tasks: set[asyncio.Task[None]] = set()

    async def health(self) -> tuple[bool, str]:
        try:
            v = await self._get_json("/api/version")
            self.runtime_version = str(v.get("version", ""))
            return True, f"ollama {self.runtime_version}"
        except AdapterError as e:
            return False, e.message

    async def loaded_models(self) -> dict[str, dict[str, Any]] | None:
        try:
            ps = await self._get_json("/api/ps")
        except AdapterError:
            self.last_residency_observation_ok = False
            return None  # failed query: not an observation, never "nothing is resident"
        self.last_residency_observation_ok = True
        out: dict[str, dict[str, Any]] = {}
        for m in ps.get("models", []) or []:
            if not isinstance(m, dict):
                continue
            name = m.get("name") or m.get("model")
            if name:
                out[name] = {
                    "size_vram": m.get("size_vram"),
                    "size": m.get("size"),
                    "expires_at": m.get("expires_at"),
                    "context_length": m.get("context_length"),
                }
        self.last_loaded = out
        self.last_residency_observed_at = time.monotonic()
        return out

    async def discover(self) -> list[Deployment]:
        tags = await self._get_json("/api/tags")
        ok, _ = await self.health()
        loaded = (await self.loaded_models() if ok else None) or {}
        deps: list[Deployment] = []
        for m in tags.get("models", []) or []:
            name = m.get("name") or m.get("model")
            if not name:
                continue
            details = m.get("details") or {}
            dep = Deployment(
                id=f"{self.cfg.id}/{name}",
                backend_id=self.cfg.id,
                backend_type="ollama",
                model=name,
                family=str(details.get("family", "")),
                parameter_size=str(details.get("parameter_size", "")),
                quantization=str(details.get("quantization_level", "")),
                digest=str(m.get("digest", "")),
                identity=str(m.get("digest", "")),
                identity_source="ollama digest" if m.get("digest") else "",
                runtime="ollama",
                runtime_version=self.runtime_version,
                endpoint=self.endpoint,
                resource_pool=self.cfg.resource_pool,
                discovered=True,
                available_on_disk=True,
                discovered_at=time.time(),
            )
            # Locality: a locally addressed Ollama can forward to Ollama Cloud.
            remote = bool(m.get("remote_model") or m.get("remote_host")) or bool(_CLOUD_NAME.search(name))
            if remote:
                dep.locality = "remote"
                dep.locality_evidence = (
                    f"ollama /api/tags reports remote_model/remote_host or cloud-suffixed name "
                    f"({m.get('remote_host') or 'cloud'}): inference does not run on this host"
                )
            else:
                dep.locality = self.cfg.locality
                dep.locality_evidence = (
                    f"operator declared backend locality={self.cfg.locality}; /api/tags shows no remote_model "
                    "(trust assumption: the gateway cannot inspect the runtime's internals)"
                )
            size = m.get("size")
            if isinstance(size, (int, float)) and size > 0:
                dep.memory_gb_estimate = round(size / 1e9 * 1.15, 2)
                dep.memory_estimate_provenance = (
                    "weights file size x1.15 runtime overhead; KV cache for the served context is NOT included"
                )
            await self._enrich(dep)
            if name in loaded:
                dep.loaded = True
                dep.loaded_observed_at = time.time()
                dep.memory_observation = memory_observation(loaded[name])
                lc = loaded[name].get("context_length")
                if isinstance(lc, int) and lc > 0:
                    dep.raw_metadata["observed_served_context"] = lc
                if isinstance(lc, int) and lc > 0 and dep.raw_metadata.get("num_ctx_source") != "modelfile":
                    dep.context_length = lc
                    dep.raw_metadata["num_ctx_source"] = "ollama /api/ps (currently loaded)"
            dep.healthy = ok
            dep.health_checked_at = time.time()
            dep.compute_fingerprint()
            deps.append(dep)
        return deps

    async def _enrich(self, dep: Deployment) -> None:
        try:
            show = await self._client.post(self._url("/api/show"), json={"model": dep.model})
            info = show.json() if show.status_code == 200 else {}
        except Exception:
            info = {}
        caps_list = info.get("capabilities") or []
        model_info = info.get("model_info") or {}
        details = info.get("details") or {}
        arch = str(model_info.get("general.architecture", "")) or str(details.get("family", ""))
        dep.family = dep.family or arch
        if not dep.publisher:
            dep.publisher = str(model_info.get("general.basename", "")) or ""
        # Trained context length (model-card value) vs served context (num_ctx).
        trained_ctx = None
        for k, v in model_info.items():
            if k.endswith(".context_length") and isinstance(v, int):
                trained_ctx = v
                break
        dep.raw_metadata["trained_context_length"] = trained_ctx
        params_text = str(info.get("parameters", "") or "")
        m = re.search(r"num_ctx\s+(\d+)", params_text)
        if m:
            dep.context_length = int(m.group(1))
            dep.raw_metadata["num_ctx_source"] = "modelfile"
        elif self.cfg.default_context_length:
            declared = self.cfg.default_context_length
            dep.context_length = min(trained_ctx, declared) if trained_ctx else declared
            dep.raw_metadata["num_ctx_source"] = (
                f"operator declaration backends[].default_context_length={declared} (the runtime's server-wide default, "
                "e.g. OLLAMA_CONTEXT_LENGTH; capped at the trained context)"
            )
        else:
            dep.context_length = min(trained_ctx, OLLAMA_ASSUMED_DEFAULT_NUM_CTX) if trained_ctx else OLLAMA_ASSUMED_DEFAULT_NUM_CTX
            dep.raw_metadata["num_ctx_source"] = (
                f"assumed Ollama default ({OLLAMA_ASSUMED_DEFAULT_NUM_CTX}: the smallest of Ollama's documented "
                "memory-dependent defaults, because the server's actual default is not exposed for an unloaded model); "
                "it is replaced by the served value while the model is loaded (/api/ps) — or declare "
                "backends[].default_context_length, set num_ctx in the Modelfile, or add an operator override"
            )
        if "embedding" in caps_list:
            # Projected encoders expose both the internal width and the returned vector width.
            for field in ("embedding_length_out", "embedding_length"):
                width = model_info.get(f"{arch}.{field}")
                if width is None:
                    widths = {v for k, v in model_info.items() if k.endswith(f".{field}") and type(v) is int and v > 0}
                    if len(widths) == 1:
                        width = widths.pop()
                if type(width) is int and width > 0:
                    dep.embedding_dimensions = width
                    break
        template = str(info.get("template", "") or "")
        template_digest = hashlib.sha256(template.encode()).hexdigest() if template else ""
        dep.template_hash = template_digest[:12]
        # The upstream Granite 4.1 Guardian template builds its own final scoring turn.
        # Detect the actual template, including models installed under a different name.
        if template_digest == "c1724631173922a8a2cb88eda13d810224955a2edc7fa238413f9a0b4cac60eb":
            dep.raw_metadata["guardian_system_criterion"] = True
        dep.raw_metadata["license_excerpt"] = str(info.get("license", "") or "")[:200]
        # Role from capabilities. A model that declares "decision" and not "completion" is a System One
        # decision model (Ollama /v1/systemone: per-option probabilities, no generation) and is never
        # offered as a chat model; the catalogue may still refine the role afterwards.
        if "embedding" in caps_list and "completion" not in caps_list:
            dep.role = "embedding"
        elif "decision" in caps_list and "completion" not in caps_list:
            dep.role = "decision"
        else:
            dep.role = "generative"
        claims: dict[str, str] = {}
        claims["tools"] = "supported" if "tools" in caps_list else ("unsupported" if caps_list else "unknown")
        claims["vision"] = "supported" if ("vision" in caps_list or "image" in caps_list) else (
            "unsupported" if caps_list else "unknown"
        )
        claims["audio_in"] = "supported" if "audio" in caps_list else ("unsupported" if caps_list else "unknown")
        claims["thinking"] = "supported" if "thinking" in caps_list else ("unsupported" if caps_list else "unknown")
        merge_capabilities(dep, claims, "source_claim", note="ollama /api/show capabilities")  # type: ignore[arg-type]
        merge_capabilities(dep, dict(self.adapter_capabilities), "adapter", note="ollama OpenAI-compatible layer")  # type: ignore[arg-type]
        # Parallel tools / json_schema / continuation remain unknown until probed.
        for k in CAPABILITY_KEYS:
            dep.capabilities.setdefault(k, dep.capabilities.get(k))  # keep unknowns explicit
        dep.raw_metadata["capabilities_list"] = caps_list

    # --------------------------------------------------------------- #
    def lifecycle_operations(self) -> frozenset[str]:
        return frozenset({"load", "unload", "pull"})

    # --- model store (opt-in downloads; docs/lifecycle.md) ----------- #
    # Documented interfaces only (docs.ollama.com/api/tags, /api/pull, /api/delete, checked 2026-12-05):
    # GET /api/tags lists each model's `size` on disk and content `digest`; POST /api/pull streams
    # status objects (`status`, `digest`, `total`, `completed`) and ends with `success`; DELETE
    # /api/delete removes a model by name. The runtime connects to its registry — the gateway does not
    # — and `insecure` is never sent.
    async def list_store(self, timeout: float = 15.0) -> dict[str, dict[str, Any]]:
        """``{name: {"digest": <hex>, "size": <bytes or None>}}`` for every model the runtime lists."""
        try:
            r = await self._client.get(self._url("/api/tags"), timeout=self._deadline(timeout))
        except httpx.HTTPError as e:
            raise AdapterError(f"cannot list the runtime's models: {e.__class__.__name__}", kind="connect" if isinstance(e, httpx.ConnectError) else "upstream") from e
        if r.status_code != 200:
            raise AdapterError(f"ollama answered {r.status_code} to /api/tags")
        try:
            models = r.json()["models"]
        except (ValueError, AttributeError, KeyError, TypeError) as e:
            raise AdapterError("ollama's /api/tags answer is not a JSON object") from e
        if not isinstance(models, list):
            raise AdapterError("the runtime did not return a model listing")
        out: dict[str, dict[str, Any]] = {}
        for m in models:
            name = (m.get("name") or m.get("model")) if isinstance(m, dict) else None
            if not isinstance(name, str) or not name:
                raise AdapterError("the runtime returned a model without a name in its store listing")
            size = m.get("size")
            out[name] = {"digest": str(m.get("digest") or ""), "size": size if isinstance(size, int) and not isinstance(size, bool) and size >= 0 else None}
        return out

    async def pull_model(self, model: str, stall_timeout: float):  # type: ignore[no-untyped-def]
        """Ask the runtime to download ``model``; yields its status objects as they arrive. Leaving the
        iteration closes the connection, which is how a pull is cancelled."""
        timeout = httpx.Timeout(stall_timeout, connect=min(self.cfg.connect_timeout_s, stall_timeout))
        try:
            async with self._client.stream("POST", self._url("/api/pull"), json={"model": model, "stream": True}, timeout=timeout) as r:
                if r.status_code != 200:
                    body = (await r.aread())[:200].decode("utf-8", "replace")
                    raise AdapterError(f"ollama answered {r.status_code} to the pull request: {body}", status=502)
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        ev = json.loads(line)
                    except ValueError as e:
                        raise AdapterError("ollama sent an unreadable pull status line") from e
                    if not isinstance(ev, dict):
                        raise AdapterError("ollama sent a pull status that is not an object")
                    yield ev
        except httpx.TimeoutException as e:
            raise AdapterError(f"ollama reported nothing about the pull for {stall_timeout:g}s", kind="timeout") from e
        except httpx.ConnectError as e:
            raise AdapterError(f"cannot connect to ollama: {e}", kind="connect") from e
        except httpx.HTTPError as e:
            raise AdapterError(f"the pull connection failed: {e.__class__.__name__}") from e

    async def _lifecycle_call(self, dep: Deployment, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        """Ollama's documented load/unload: a generate request without a prompt (docs.ollama.com/faq,
        "preload"/"unload"; keep_alive 0 unloads). No prompt text is involved."""
        try:
            r = await self._client.post(self._url("/api/generate"), json={"model": dep.model, "stream": False, **payload}, timeout=self._deadline(timeout))
        except httpx.TimeoutException as e:
            raise AdapterError(f"ollama did not answer the lifecycle request within {timeout:g}s", kind="timeout") from e
        except httpx.ConnectError as e:
            raise AdapterError(f"cannot connect to ollama: {e}", kind="connect") from e
        except httpx.HTTPError as e:
            raise AdapterError(f"ollama lifecycle request failed: {e}") from e
        if r.status_code != 200:
            raise AdapterError(f"ollama answered {r.status_code} to the lifecycle request: {r.text[:200]}")
        try:
            return r.json()
        except ValueError:
            return {}

    async def load_model(self, dep: Deployment, keep_alive_s: int | None, timeout: float) -> None:
        if dep.role != "generative":
            raise AdapterError(f"only generative models are loaded through /api/generate (role {dep.role})", status=422, kind="unsupported")
        await self._lifecycle_call(dep, {} if keep_alive_s is None else {"keep_alive": f"{int(keep_alive_s)}s"}, timeout)

    async def unload_model(self, dep: Deployment, timeout: float) -> None:
        await self._lifecycle_call(dep, {"keep_alive": 0}, timeout)

    def measured(self, behaviour: str) -> bool:
        """Whether this runtime's reported version is at least the one ``behaviour`` was measured on."""
        v, since = version_tuple(self.runtime_version), OLLAMA_MEASURED_SINCE.get(behaviour)
        return v is not None and since is not None and v >= since

    def unsupported_fields(self) -> frozenset[str]:
        refused = {k for k, v in OLLAMA_FIELD_POLICY.items() if v == "refuse"}
        if not self.measured("logprobs"):
            refused |= {"logprobs", "top_logprobs"}
        return frozenset(refused)

    def translate_chat_body(self, body: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """Typed, allow-listed translation. Returns (body, notes)."""
        out = dict(body)
        notes: list[str] = []
        tc = out.get("tool_choice")
        if tc is not None:
            if tc == "auto":
                out.pop("tool_choice")
                notes.append("tool_choice=auto is Ollama's default; field omitted")
            elif tc == "none":
                out.pop("tool_choice")
                if out.get("tools"):
                    out.pop("tools")
                    notes.append("tool_choice=none translated by omitting tool definitions (faithful semantics)")
            else:
                raise AdapterError(
                    "Ollama's OpenAI-compatible layer does not support tool_choice=required/named",
                    status=400,
                    kind="unsupported_semantics",
                )
        if "max_completion_tokens" in out:
            mct = out.pop("max_completion_tokens")
            if mct is not None:
                # The same bound under the name Ollama documents (it limits all generated tokens, thinking
                # included, which is what max_completion_tokens means). It wins over a deprecated max_tokens.
                out["max_tokens"] = mct
                notes.append("max_completion_tokens sent as max_tokens (the field Ollama's OpenAI layer documents; same meaning)")
        for k, policy in OLLAMA_FIELD_POLICY.items():
            if k not in out:
                continue
            if policy == "drop":
                out.pop(k)
                notes.append(_DROP_NOTES.get(k) or f"non-semantic field {k} not forwarded")
            elif policy == "consume":
                out.pop(k)
                if k != "modelsaar":
                    notes.append(f"client-compatibility field {k} consumed by the gateway; not forwarded")
            elif policy == "refuse" or (policy == "measured" and not self.measured("logprobs")):
                # Reached only with a neutral value (n: 1, logprobs: false, modalities: ["text"], null ...):
                # the router refuses a request that actively uses the field before any dispatch.
                out.pop(k)
                notes.append(f"{k} carries its neutral value; not forwarded (this runtime cannot honour the field)")
            elif policy == "measured" and out.get("logprobs") is not True:
                out.pop(k)  # logprobs: false / a stray top_logprobs: nothing is being asked for
        return out, notes

    async def chat(self, dep: Deployment, body: dict[str, Any], stream: bool, timeout: float | None = None):
        fwd, _ = self.translate_chat_body(body)
        fwd["model"] = dep.model
        fwd["stream"] = stream
        if stream:
            so = dict(fwd.get("stream_options") or {})
            so.setdefault("include_usage", True)
            fwd["stream_options"] = so
            s = await self._post_stream("/v1/chat/completions", fwd, timeout=timeout)
            if s.status == 200 and self._keep_alive_for(dep) is not None:
                s.on_close = lambda: self._schedule_keep_alive(dep)
            return s
        r = await self._post_json("/v1/chat/completions", fwd, timeout=timeout)
        if r.status == 200:
            self._schedule_keep_alive(dep)
        return r

    # ---- operator keep_alive after a chat answer (WO 3.1) ---------------------------------------------------
    @staticmethod
    def _keep_alive_for(dep: Deployment) -> int | None:
        """The configured keep_alive for chat on ``dep``, or None: only generative models, only when set."""
        return dep.keep_alive_s if dep.role == "generative" and dep.keep_alive_s else None

    def _schedule_keep_alive(self, dep: Deployment) -> None:
        """Start the keep_alive call in the background; the client's answer never waits for it."""
        configured = self._keep_alive_for(dep)
        if configured is None:
            return
        task = asyncio.get_running_loop().create_task(self._keep_alive(dep, configured))
        self._keep_alive_tasks.add(task)
        task.add_done_callback(self._keep_alive_tasks.discard)

    async def _send_keep_alive(self, dep: Deployment, seconds: int) -> None:
        await self._lifecycle_call(dep, {"keep_alive": f"{int(seconds)}s"}, KEEP_ALIVE_CALL_TIMEOUT_S)

    async def _keep_alive(self, dep: Deployment, configured: int) -> None:
        # Logged values: the deployment id and an outcome word or error kind. Never a request or answer text.
        # Without the lifecycle manager's guard nothing is sent: an unguarded call could load a model outside
        # admission. The guard returns a fixed outcome code.
        try:
            if self.keep_alive_runner is None:
                outcome = "skipped_no_guard"
            else:
                outcome = await self.keep_alive_runner(dep, configured, lambda n: self._send_keep_alive(dep, n))
            if outcome.startswith("failed"):
                log.warning("keep_alive for %s: %s", dep.id, outcome)
            else:
                log.debug("keep_alive for %s: %s", dep.id, outcome)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # pragma: no cover - background work must never surface into a request
            log.warning("keep_alive for %s failed (%s)", dep.id, e.__class__.__name__)

    async def settle_keep_alive(self) -> None:
        """Wait for the keep_alive calls started so far (tests and orderly shutdown)."""
        tasks = list(self._keep_alive_tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def aclose(self) -> None:
        for t in list(self._keep_alive_tasks):
            t.cancel()
        await self.settle_keep_alive()
        await super().aclose()

    async def embeddings(self, dep: Deployment, body: dict[str, Any], timeout: float | None = None) -> UpstreamResponse:
        fwd = {k: v for k, v in body.items() if k in ("input", "encoding_format", "dimensions")}
        fwd["model"] = dep.model
        return await self._post_json("/v1/embeddings", fwd, timeout=timeout)

    # ---- image and audio embeddings: Ollama's native embed request, version-gated ---------------------------
    def _native_embed_refusal(self, modalities: set[str]) -> AdapterError | None:
        """Why this runtime cannot embed the given media, or None when it can. Checked before anything is sent."""
        if "video" in modalities:
            return AdapterError(
                "Ollama's native embed request lists text, image and audio inputs (api/types.go EmbedRequest, v0.40.16) and "
                "its OpenAI-compatible /v1/embeddings accepts text only (docs.ollama.com, checked 2026-12-05): video embeddings "
                "are not available through an Ollama backend. Serve the model with a runtime that documents video embedding "
                "input (e.g. vLLM) and declare it as an openai_compatible backend",
                status=501,
                kind="unsupported",
            )
        if not self.measured("native_media_embed"):
            since = ".".join(str(x) for x in OLLAMA_MEASURED_SINCE["native_media_embed"])
            return AdapterError(
                f"image/audio embeddings through Ollama use the input-map form of its native /api/embed, which was measured on "
                f"Ollama {since}; this runtime reports {self.runtime_version or 'no readable version'!s}. Its OpenAI-compatible "
                f"/v1/embeddings accepts text only (docs.ollama.com, checked 2026-12-05), so nothing was sent. Upgrade Ollama to "
                f"{since} or later, or serve the model with a runtime that documents multimodal embedding input (e.g. vLLM)",
                status=501,
                kind="unsupported",
            )
        return None

    @staticmethod
    def _native_embed_input(item: dict[str, Any], index: int) -> Any:
        """One normalised gateway item -> one element of Ollama's native ``input`` list: a string for text,
        ``{"image": <base64>}`` or ``{"audio": <base64>}`` for media. Only inline base64 is accepted."""
        if item["modality"] == "text":
            return item["text"]
        part = item["part"]
        if item["modality"] == "image":
            url = str((part.get("image_url") or {}).get("url") or "")
            head, sep, b64 = url.partition(",")
            if not sep or not head.startswith("data:image/") or not head.endswith(";base64") or not b64:
                raise AdapterError(f"input[{index}]: an image embedding item must be an inline base64 data:image/... URL", status=400, kind="unsupported_semantics")
            return {"image": b64}
        if item["modality"] == "audio":
            b64 = str((part.get("input_audio") or {}).get("data") or "")
            if not b64:
                raise AdapterError(f"input[{index}]: an audio embedding item must carry inline base64 input_audio.data", status=400, kind="unsupported_semantics")
            return {"audio": b64}
        raise AdapterError(f"input[{index}]: modality {item['modality']!r} has no Ollama embedding form", status=501, kind="unsupported")

    async def embed_items(self, dep: Deployment, items: list[dict[str, Any]], timeout: float | None = None) -> UpstreamResponse | None:
        """A list that contains at least one image or audio item, as ONE native ``POST /api/embed`` — text
        and media in the same request and therefore the same vector space. The answer (``embeddings``: one
        vector per input, in order) is returned in the OpenAI shape; the caller validates count, width,
        finiteness and norm against the index contract. Nothing is sent to a runtime below the measured
        version, and never for video."""
        refusal = self._native_embed_refusal({it["modality"] for it in items})
        if refusal:
            raise refusal
        native = [self._native_embed_input(it, i) for i, it in enumerate(items)]
        r = await self._post_json("/api/embed", {"model": dep.model, "input": native}, timeout=timeout)
        if r.status != 200:
            return r
        vectors = r.body.get("embeddings") if isinstance(r.body, dict) else None
        if not isinstance(vectors, list) or len(vectors) != len(items) or not all(isinstance(v, list) for v in vectors):
            got = len(vectors) if isinstance(vectors, list) else "no"
            return UpstreamResponse(
                status=502,
                headers={},
                body={"error": {"message": f"Ollama /api/embed returned {got} vector(s) for {len(items)} input item(s)", "type": "embedding_contract_violation", "code": "embedding_contract_violation"}},
                elapsed_ms=r.elapsed_ms,
            )
        n = r.body.get("prompt_eval_count")
        n = n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0
        data = [{"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(vectors)]
        return UpstreamResponse(status=200, headers={}, body={"object": "list", "data": data, "model": dep.model, "usage": {"prompt_tokens": n, "total_tokens": n}}, elapsed_ms=r.elapsed_ms)

    async def embed_media(self, dep: Deployment, part: dict[str, Any], timeout: float | None = None) -> UpstreamResponse:
        """One media part (the item-by-item path). Same gates and the same native request as ``embed_items``."""
        modality = {"image_url": "image", "input_audio": "audio", "video_url": "video"}.get(str(part.get("type")), "unknown")
        r = await self.embed_items(dep, [{"modality": modality, "part": part}], timeout=timeout)
        assert r is not None
        return r

    async def decide(
        self,
        dep: Deployment,
        state: Any,
        questions: dict[str, Any],
        timeout: float | None = None,
        images: list[str] | None = None,
    ) -> UpstreamResponse:
        """Ollama's System One endpoint (``POST /v1/systemone``, Ollama >= 0.35.0): ``state`` is the
        text to judge (a non-empty string, or an object/array; never chat messages), ``questions`` maps
        1..64 names to typed questions (``choice`` with 2..255 criteria, ``noul``, ``score``), ``images``
        are base64 strings shared by all questions; the answer carries per-option probabilities and a
        concentration ``confidence``. No streaming, tools or generation controls exist on this endpoint,
        and model lifecycle (``keep_alive``) is not forwarded."""
        if isinstance(state, str):
            if not state.strip():
                raise AdapterError(f"{self.cfg.id}: decision state must be a non-empty string", status=400, kind="internal")
        elif not isinstance(state, (dict, list)):
            raise AdapterError(f"{self.cfg.id}: decision state must be a string, object or array", status=400, kind="internal")
        if not isinstance(questions, dict) or not 1 <= len(questions) <= 64:
            raise AdapterError(f"{self.cfg.id}: decision requests take 1..64 questions", status=400, kind="internal")
        body: dict[str, Any] = {"model": dep.model, "state": state, "questions": questions}
        if images:
            body["images"] = list(images)
        return await self._post_json("/v1/systemone", body, timeout=timeout)
