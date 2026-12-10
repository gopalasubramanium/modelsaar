"""Generic OpenAI-compatible adapter (vLLM, llama.cpp server, LM Studio, SGLang, ...).

Discovery via ``GET /models`` yields names only; capabilities stay ``unknown``
until declared by the operator (``backends[].models``) or verified by probes.
vLLM's ``/tokenize`` endpoint is used for tokenizer-based text counts when present (template overhead stays estimated).
"""

from __future__ import annotations

import time
from typing import Any

from ..config import DeclaredModel
from ..registry import Deployment, merge_capabilities
from .base import AdapterError, BaseAdapter, UpstreamResponse


class OpenAICompatAdapter(BaseAdapter):
    type_name = "openai_compatible"
    adapter_capabilities = {"streaming": "supported"}

    def __init__(self, cfg, allowed_hosts):  # type: ignore[no-untyped-def]
        super().__init__(cfg, allowed_hosts)
        self._tokenize_supported: bool | None = None
        # Detected server flavour: "vllm" (/v1/models reports max_model_len), "llama.cpp" (/props answers
        # with n_ctx) or "generic". Detection uses metadata endpoints only; it never sends request content.
        self.flavor: str = "generic"
        self._served_ctx: dict[str, tuple[int, str]] = {}
        self._chat_tokenize_supported: bool | None = None
        self._swap_running: set[str] | None = None

    async def _detect(self, models: list[dict[str, Any]]) -> None:
        self._served_ctx = {}
        flavor = "generic"
        for m in models:
            mml = m.get("max_model_len")
            if isinstance(mml, int) and mml > 0 and m.get("id"):
                flavor = "vllm"
                self._served_ctx[str(m["id"])] = (mml, "vLLM /v1/models max_model_len (served)")
        self._swap_running = None
        if flavor == "generic":
            running = await self._swap_query()
            if running is not None:
                # llama-swap: an OpenAI-compatible proxy that starts/stops one upstream server per model.
                flavor = "llama-swap"
        if flavor == "generic":
            try:
                r = await self._client.get(self._root_url("/props"), timeout=3.0)
                props = r.json() if r.status_code == 200 else None
            except Exception:  # noqa: BLE001 - metadata only; a server without /props is simply generic
                props = None
            if isinstance(props, dict) and isinstance(props.get("default_generation_settings"), dict):
                flavor = "llama.cpp"
                n_ctx = props["default_generation_settings"].get("n_ctx")
                # /props describes the one loaded model. It is applied only when the server lists exactly
                # one model (classic llama-server); a router-mode server needs declared context lengths.
                if isinstance(n_ctx, int) and n_ctx > 0 and len(models) == 1 and models[0].get("id"):
                    self._served_ctx[str(models[0]["id"])] = (n_ctx, "llama.cpp /props default_generation_settings.n_ctx (served, per slot)")
        if flavor != self.flavor:
            self._tokenize_supported = None
            self._chat_tokenize_supported = None
        self.flavor = flavor

    async def health(self) -> tuple[bool, str]:
        try:
            await self._get_json("/models")
            return True, "openai-compatible endpoint reachable"
        except AdapterError as e:
            return False, e.message

    async def discover(self) -> list[Deployment]:
        declared: dict[str, DeclaredModel] = {m.name: m for m in self.cfg.models}
        names: list[str] = []
        ok, _ = await self.health()
        if self.cfg.discover and ok:
            try:
                data = await self._get_json("/models")
                listed = [m for m in data.get("data", []) or [] if isinstance(m, dict) and m.get("id")]
                names.extend(str(m["id"]) for m in listed)
                await self._detect(listed)
            except AdapterError:
                pass
        for n in declared:
            if n not in names:
                names.append(n)
        loaded = await self.loaded_models() if self.flavor == "llama-swap" else None
        deps: list[Deployment] = []
        for name in names:
            dep = Deployment(
                id=f"{self.cfg.id}/{name}",
                backend_id=self.cfg.id,
                backend_type="openai_compatible",
                model=name,
                runtime="openai_compatible",
                endpoint=self.endpoint,
                resource_pool=self.cfg.resource_pool,
                discovered=name in names,
                available_on_disk=ok,
                discovered_at=time.time(),
                healthy=ok,
                health_checked_at=time.time(),
                locality=self.cfg.locality,
                locality_evidence=(
                    f"operator declared backend locality={self.cfg.locality} (trust assumption: a generic endpoint "
                    "exposes no execution-location evidence)"
                ),
            )
            merge_capabilities(dep, dict(self.adapter_capabilities), "adapter")  # type: ignore[arg-type]
            dep.raw_metadata["server_flavor"] = self.flavor
            if self.flavor == "llama-swap" and loaded is not None and name in loaded:
                dep.loaded = True
                dep.loaded_observed_at = time.time()
            if name in self._served_ctx:
                # Served context reported by the runtime itself. An operator declaration below still wins.
                dep.context_length, dep.raw_metadata["context_source"] = self._served_ctx[name]
            d = declared.get(name)
            if d:
                dep.configured = True
                dep.role = d.role
                if d.context_length is not None:
                    if name in self._served_ctx and self._served_ctx[name][0] != d.context_length:
                        dep.raw_metadata["context_source"] = (
                            f"operator declaration ({d.context_length}); the runtime reports {self._served_ctx[name][0]} "
                            f"via {self._served_ctx[name][1]}"
                        )
                    else:
                        dep.raw_metadata["context_source"] = "operator declaration"
                    dep.context_length = d.context_length
                dep.max_output_tokens = d.max_output_tokens
                dep.tags = list(d.tags)
                dep.enabled = d.enabled
                dep.catalogue_id = d.catalogue_id
                dep.memory_gb_estimate = d.memory_gb_estimate
                dep.embedding_dimensions = d.embedding_dimensions
                if d.identity:
                    dep.identity = d.identity
                    dep.identity_source = "operator declaration"
                if d.memory_gb_estimate:
                    dep.memory_estimate_provenance = "operator declaration"
                merge_capabilities(
                    dep,
                    {k: v for k, v in d.capabilities.model_dump().items() if v != "unknown"},
                    "operator",
                    note="backends[].models declaration",
                )
            dep.compute_fingerprint()
            deps.append(dep)
        return deps

    async def embed_media(self, dep: Deployment, part: dict[str, Any], timeout: float | None = None) -> UpstreamResponse:
        mode = self.cfg.multimodal_embeddings
        if mode == "none" or (mode == "auto" and self.flavor != "vllm"):
            raise AdapterError(
                f"backend {self.cfg.id}: image/audio embeddings are not enabled for this OpenAI-compatible server "
                f"(detected flavour {self.flavor}); set backends[].multimodal_embeddings: vllm_chat if it implements vLLM's "
                "chat-style embeddings request",
                status=501,
                kind="unsupported",
            )
        # vLLM's documented chat-style embeddings request: one prompt (here one media part) -> one vector.
        body = {"model": dep.model, "messages": [{"role": "user", "content": [part]}], "encoding_format": "float"}
        return await self._post_json("/embeddings", body, timeout=timeout)

    # ---- llama-swap composition: residency from /running, per-model unload ----
    @property
    def reports_residency(self) -> bool:  # type: ignore[override]
        return self.flavor == "llama-swap"

    async def _swap_query(self) -> set[str] | None:
        """Model ids llama-swap reports as running (``GET /running``); None when the server is not
        llama-swap or the query failed (a failed query is never read as "nothing is running")."""
        try:
            r = await self._client.get(self._root_url("/running"), timeout=3.0)
            data = r.json() if r.status_code == 200 else None
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(data, dict) or not isinstance(data.get("running"), list):
            return None
        out: set[str] = set()
        for item in data["running"]:
            if isinstance(item, str):
                out.add(item)
            elif isinstance(item, dict) and item.get("model") and item.get("state", "ready") in ("ready", "running"):
                out.add(str(item["model"]))
        return out

    async def loaded_models(self) -> dict[str, dict[str, Any]] | None:
        if self.flavor != "llama-swap":
            return None
        running = await self._swap_query()
        self.last_residency_observation_ok = running is not None
        if running is None:
            return None
        self.last_loaded = {m: {} for m in running}
        self.last_residency_observed_at = time.monotonic()
        return self.last_loaded

    def lifecycle_operations(self) -> frozenset[str]:
        # llama-swap loads a model on its first request (no separate load call is documented).
        return frozenset({"unload"}) if self.flavor == "llama-swap" else frozenset()

    async def unload_model(self, dep: Deployment, timeout: float) -> None:
        if self.flavor != "llama-swap":
            await super().unload_model(dep, timeout)
            return
        from urllib.parse import quote

        try:
            r = await self._client.post(self._root_url("/api/models/unload/" + quote(dep.model, safe="")), timeout=self._deadline(timeout))
        except Exception as e:  # noqa: BLE001
            raise AdapterError(f"llama-swap unload request failed: {e}") from e
        if r.status_code not in (200, 204):
            raise AdapterError(f"llama-swap answered {r.status_code} to the unload request: {r.text[:200]}")

    async def tokenize(self, dep: Deployment, text: str) -> int | None:
        """Tokenizer count of a text. vLLM serves ``/tokenize`` at the server root with ``{model, prompt}``;
        llama.cpp at the root with ``{content}``; a generic server is tried at the base URL as before."""
        if self._tokenize_supported is False:
            return None
        if self.flavor == "llama.cpp":
            url, payload = self._root_url("/tokenize"), {"content": text}
        elif self.flavor == "vllm":
            url, payload = self._root_url("/tokenize"), {"model": dep.model, "prompt": text}
        else:
            url, payload = self._url("/tokenize"), {"model": dep.model, "prompt": text}
        data = await self._tok_post(url, payload)
        if data is None:
            self._tokenize_supported = False
            return None
        self._tokenize_supported = True
        if isinstance(data.get("count"), int):
            return data["count"]
        toks = data.get("tokens")
        return len(toks) if isinstance(toks, list) else None

    async def _tok_post(self, url: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        try:
            r = await self._client.post(url, json=payload, timeout=5.0)
            if r.status_code != 200:
                return None
            data = r.json()
        except Exception:  # noqa: BLE001 - counting is best effort
            return None
        return data if isinstance(data, dict) else None

    async def tokenize_chat(self, dep: Deployment, body: dict[str, Any]) -> tuple[int, str] | None:
        """Exact input count with the runtime's own chat template. vLLM: ``POST /tokenize`` with the
        messages and tools. llama.cpp: ``POST /apply-template`` renders the prompt, ``POST /tokenize``
        counts it. Generic servers: not available (the text count plus template estimate is used)."""
        if self._chat_tokenize_supported is False or self.flavor == "generic":
            return None
        chat: dict[str, Any] = {"messages": body.get("messages") or []}
        if body.get("tools"):
            chat["tools"] = body["tools"]
        count: int | None = None
        label = ""
        if self.flavor == "vllm":
            data = await self._tok_post(self._root_url("/tokenize"), {"model": dep.model, **chat, "add_generation_prompt": True})
            if data is not None and isinstance(data.get("count"), int):
                count, label = data["count"], f"tokenize:{self.cfg.id} vllm chat template (exact)"
        elif self.flavor == "llama.cpp":
            data = await self._tok_post(self._root_url("/apply-template"), chat)
            if data is not None and isinstance(data.get("prompt"), str):
                tk = await self._tok_post(self._root_url("/tokenize"), {"content": data["prompt"], "add_special": True})
                if tk is not None and isinstance(tk.get("tokens"), list):
                    count, label = len(tk["tokens"]), f"tokenize:{self.cfg.id} llama.cpp apply-template (exact)"
        if count is None:
            self._chat_tokenize_supported = False
            return None
        self._chat_tokenize_supported = True
        return count, label

    def translate_chat_body(self, body: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        out = dict(body)
        notes: list[str] = []
        for k in ("modelsaar",):
            out.pop(k, None)
        # llama.cpp-style hints are consumed by the gateway; a private address does not mean the server
        # implements llama.cpp's extensions, so they are not forwarded to any OpenAI-compatible backend.
        for k in ("session_id", "cache_prompt"):
            if k in out:
                out.pop(k)
                notes.append(f"client-compatibility field {k} consumed by the gateway; not forwarded")
        return out, notes

    async def chat(self, dep: Deployment, body: dict[str, Any], stream: bool, timeout: float | None = None,
                   headers: dict[str, str] | None = None):
        """``headers``: extra headers for this request only (a cloud dispatch's credential, WO 4.6)."""
        fwd, _ = self.translate_chat_body(body)
        fwd["model"] = dep.model
        fwd["stream"] = stream
        if stream:
            so = dict(fwd.get("stream_options") or {})
            so.setdefault("include_usage", True)
            fwd["stream_options"] = so
            return await self._post_stream("/chat/completions", fwd, timeout=timeout, headers=headers)
        return await self._post_json("/chat/completions", fwd, timeout=timeout, headers=headers)

    async def embeddings(self, dep: Deployment, body: dict[str, Any], timeout: float | None = None) -> UpstreamResponse:
        fwd = {k: v for k, v in body.items() if k in ("input", "encoding_format", "dimensions", "user")}
        fwd["model"] = dep.model
        return await self._post_json("/embeddings", fwd, timeout=timeout)
