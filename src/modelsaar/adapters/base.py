"""Adapter base: a backend is contacted only at its configured host (allow-list)."""

from __future__ import annotations

import os
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from ..config import BackendConfig
from ..registry import Deployment


class AdapterError(Exception):
    """Transport-level or backend-level failure. ``retryable`` is only True when
    the failure happened before any response bytes were received and the
    operation is safe to repeat."""

    def __init__(self, message: str, status: int = 502, retryable: bool = False, kind: str = "upstream_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.retryable = retryable
        self.kind = kind


@dataclass
class UpstreamResponse:
    status: int
    body: dict[str, Any]
    headers: dict[str, str]
    elapsed_ms: float


@dataclass
class UpstreamStream:
    """An open streaming response. ``aiter_bytes`` yields raw bytes; ``close``
    must be awaited exactly once."""

    status: int
    headers: dict[str, str]
    _response: httpx.Response
    _stream_ctx: Any
    started_at: float = field(default_factory=time.monotonic)
    # Called once after the stream is closed (WO 3.1: the Ollama adapter schedules its keep_alive call here).
    # It must not raise into the caller or delay it: it only schedules work.
    on_close: Callable[[], None] | None = None

    async def aiter_bytes(self) -> AsyncIterator[bytes]:
        """Yield raw bytes. A read timeout while the stream is open is typed as an
        ``AdapterError(kind="timeout")`` so callers can hold occupancy as uncertain: the backend may
        still be generating after the gateway stops waiting."""
        try:
            async for chunk in self._response.aiter_bytes():
                yield chunk
        except httpx.ReadTimeout as e:
            raise AdapterError("read timeout while streaming", status=504, retryable=False, kind="timeout") from e
        except httpx.HTTPError as e:
            raise AdapterError(f"{e.__class__.__name__}: {e}", status=502, retryable=False, kind="transport") from e

    async def aread(self) -> bytes:
        return await self._response.aread()

    async def close(self) -> None:
        try:
            await self._stream_ctx.__aexit__(None, None, None)
        except Exception:  # pragma: no cover - best effort
            pass
        hook, self.on_close = self.on_close, None
        if hook is not None:
            try:
                hook()
            except Exception:  # pragma: no cover - a hook only schedules work; never break the close
                pass


class BaseAdapter:
    type_name = "base"
    # Capabilities the *adapter path* itself cannot provide regardless of model.
    adapter_capabilities: dict[str, str] = {}

    def __init__(self, cfg: BackendConfig, allowed_hosts: set[str]) -> None:
        self.cfg = cfg
        self.base_url = cfg.base_url
        parts = urlsplit(self.base_url)
        self.host = parts.netloc
        if self.host not in allowed_hosts and parts.hostname not in allowed_hosts:
            raise ValueError(f"backend {cfg.id}: host {self.host} is not in security.allowed_backend_hosts")
        api_key = cfg.api_key or (os.environ.get(cfg.api_key_env) if cfg.api_key_env else None)
        headers = {"User-Agent": "modelsaar/0.2"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            timeout=httpx.Timeout(cfg.timeout_s, connect=cfg.connect_timeout_s),
            follow_redirects=False,  # never follow redirects to other hosts
            limits=httpx.Limits(max_connections=cfg.max_concurrent + 4),
        )
        self.runtime_version: str = ""
        # Execution endpoint identity used in deployment fingerprints (no credentials).
        self.endpoint = f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}"
        # Server root on the SAME host (base_url without a trailing /v1): some runtimes serve native
        # operations (vLLM /tokenize, llama.cpp /props, /tokenize, /apply-template) outside /v1.
        root_path = parts.path.rstrip("/")
        if root_path.endswith("/v1"):
            root_path = root_path[: -len("/v1")]
        self._root = f"{parts.scheme}://{parts.netloc}{root_path}"

    def _root_url(self, path: str) -> str:
        """Absolute URL of a native (non-/v1) path on this backend's own host. The path must be relative;
        the host is fixed at construction and cannot be influenced by a request."""
        if "://" in path or path.startswith("//") or not path.startswith("/"):
            raise AdapterError("adapter paths must be relative", status=500, kind="internal")
        return self._root + path

    async def aclose(self) -> None:
        await self._client.aclose()

    # ----------------------------------------------------------------- #
    def _url(self, path: str) -> str:
        # Defensive: a path must be relative; it can never change the host.
        if "://" in path or path.startswith("//"):
            raise AdapterError("adapter paths must be relative", status=500, kind="internal")
        return path

    async def _get_json(self, path: str, **kw: Any) -> dict[str, Any]:
        try:
            r = await self._client.get(self._url(path), **kw)
        except httpx.HTTPError as e:
            raise AdapterError(f"{self.cfg.id}: {e.__class__.__name__}: {e}", retryable=True, kind="connect") from e
        if r.status_code >= 400:
            raise AdapterError(f"{self.cfg.id}: GET {path} -> {r.status_code}", status=502)
        try:
            return r.json()
        except ValueError as e:
            raise AdapterError(f"{self.cfg.id}: non-JSON response from {path}", status=502) from e

    def _deadline(self, timeout: float | None) -> httpx.Timeout:
        """The effective deadline for one upstream call: the backend's configured ``timeout_s`` or the
        caller's (server) deadline, whichever is tighter. A caller passing ``None`` gets the backend
        deadline, never "no timeout" (an explicit ``None`` would disable the client timeout in httpx)."""
        read = self.cfg.timeout_s if timeout is None else min(float(timeout), self.cfg.timeout_s)
        return httpx.Timeout(read, connect=min(self.cfg.connect_timeout_s, read))

    async def _post_json(
        self, path: str, body: dict[str, Any], timeout: float | None = None, headers: dict[str, str] | None = None
    ) -> UpstreamResponse:
        """``headers``: extra headers for this one request only (a cloud dispatch's credential, WO 4.6); they are
        never stored on the client."""
        t0 = time.monotonic()
        try:
            r = await self._client.post(self._url(path), json=body, timeout=self._deadline(timeout), headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise AdapterError(f"{self.cfg.id}: connection failed: {e}", retryable=True, kind="connect") from e
        except httpx.ReadTimeout as e:
            raise AdapterError(f"{self.cfg.id}: read timeout", status=504, retryable=False, kind="timeout") from e
        except httpx.HTTPError as e:
            raise AdapterError(f"{self.cfg.id}: {e.__class__.__name__}: {e}", retryable=False, kind="transport") from e
        elapsed = (time.monotonic() - t0) * 1000
        try:
            data = r.json()
        except ValueError:
            data = {"error": {"message": r.text[:500], "type": "upstream_non_json"}}
        return UpstreamResponse(status=r.status_code, body=data, headers=dict(r.headers), elapsed_ms=elapsed)

    async def _post_stream(
        self, path: str, body: dict[str, Any], timeout: float | None = None, headers: dict[str, str] | None = None
    ) -> UpstreamStream:
        req = self._client.build_request("POST", self._url(path), json=body, timeout=self._deadline(timeout), headers=headers)
        try:
            resp = await self._client.send(req, stream=True)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise AdapterError(f"{self.cfg.id}: connection failed: {e}", retryable=True, kind="connect") from e
        except httpx.ReadTimeout as e:
            raise AdapterError(f"{self.cfg.id}: read timeout", status=504, retryable=False, kind="timeout") from e
        except httpx.HTTPError as e:
            raise AdapterError(f"{self.cfg.id}: {e.__class__.__name__}: {e}", retryable=False, kind="transport") from e

        class _Ctx:
            async def __aexit__(self_inner, *a: object) -> None:
                await resp.aclose()

        return UpstreamStream(status=resp.status_code, headers=dict(resp.headers), _response=resp, _stream_ctx=_Ctx())

    # ----------------------------------------------------------------- #
    # Interface
    async def health(self) -> tuple[bool, str]:
        raise NotImplementedError

    async def discover(self) -> list[Deployment]:
        raise NotImplementedError

    # True when ``loaded_models`` is a real observation of the runtime (e.g. Ollama /api/ps). Pools
    # keep assumed residency for deployments of a backend that cannot report it.
    reports_residency: bool = False
    # Outcome of the most recent residency query: True = observed, False = the query failed (the
    # runtime is up but did not answer /api/ps), None = never asked / not a reporting runtime.
    # A failed query is NOT an empty resident set; callers keep known/assumed occupancy.
    last_residency_observation_ok: bool | None = None
    # True when the residency observation also carries per-model memory figures (Ollama /api/ps
    # size / size_vram). Only then are resident models outside the registry counted against a pool.
    reports_resident_memory: bool = False
    # The most recent successful residency listing ({name: info}); None until one succeeded.
    last_loaded: dict[str, dict[str, Any]] | None = None
    # Monotonic time of the most recent *successful* residency query (None: never). An unload is confirmed
    # only by a listing taken after it.
    last_residency_observed_at: float | None = None

    async def loaded_models(self) -> dict[str, dict[str, Any]] | None:
        """Return {model_name: info} for models currently resident in memory when the runtime exposes
        it, ``{}`` when it does not report residency, and ``None`` when the query failed."""
        return {}

    async def chat(self, dep: Deployment, body: dict[str, Any], stream: bool, timeout: float | None = None):
        raise NotImplementedError

    async def embeddings(self, dep: Deployment, body: dict[str, Any], timeout: float | None = None) -> UpstreamResponse:
        raise NotImplementedError

    async def embed_items(self, dep: Deployment, items: list[dict[str, Any]], timeout: float | None = None) -> UpstreamResponse | None:
        """Embed a whole mixed list (text and media items, as normalised by ``embedding_media_items``) in ONE
        request, when the backend has a verified form for that. Returns an OpenAI-shaped embeddings response
        with one row per item in order, or None when this backend has no batched form (the caller then
        embeds item by item through ``embeddings`` / ``embed_media``)."""
        return None

    async def embed_media(self, dep: Deployment, part: dict[str, Any], timeout: float | None = None) -> UpstreamResponse:
        """Embed ONE inline image or audio content part. Backends without a verified wire contract refuse."""
        raise AdapterError(
            f"the {self.type_name} backend path has no verified wire contract for image/audio embeddings",
            status=501,
            kind="unsupported",
        )

    async def decide(
        self,
        dep: Deployment,
        state: Any,
        questions: dict[str, Any],
        timeout: float | None = None,
        images: list[str] | None = None,
    ) -> UpstreamResponse:
        """Ask a decision model (``role == "decision"``) one or more typed questions about ``state`` (a
        non-empty string, or an object/array) and return its native answer (per-option probabilities, no
        generated text). ``images`` are base64 strings shared by all questions (vision decision models
        only). Backends without a decision endpoint raise ``AdapterError(kind="unsupported")`` so callers
        fail closed."""
        raise AdapterError(
            f"{self.cfg.id}: backend type {getattr(self.cfg, 'type', 'backend')!r} has no decision-model endpoint",
            status=501,
            kind="unsupported",
        )

    async def tokenize(self, dep: Deployment, text: str) -> int | None:
        """Exact token count if the runtime supports it; None otherwise."""
        return None

    # ---- managed lifecycle (only ever called for a backend with lifecycle.managed: true) ----
    def lifecycle_operations(self) -> frozenset[str]:
        """Which of {"load", "unload"} this backend path can perform."""
        return frozenset()

    async def load_model(self, dep: Deployment, keep_alive_s: int | None, timeout: float) -> None:
        raise AdapterError(f"{self.type_name} cannot load models", status=501, kind="unsupported")

    async def unload_model(self, dep: Deployment, timeout: float) -> None:
        raise AdapterError(f"{self.type_name} cannot unload models", status=501, kind="unsupported")

    async def tokenize_chat(self, dep: Deployment, body: dict[str, Any]) -> tuple[int, str] | None:
        """Exact input-token count of the whole chat request as the runtime itself would render it (chat
        template applied, tool definitions included), with a label naming how it was obtained; None when
        the runtime offers no such operation. Media tokens are not included (the caller keeps its
        per-image allowance)."""
        return None

    def forwardable_fields(self) -> frozenset[str]:
        from ..protocol.openai import FORWARDABLE_CHAT_FIELDS

        return FORWARDABLE_CHAT_FIELDS

    def unsupported_fields(self) -> frozenset[str]:
        """Fields that this backend path cannot honour; the router rejects requests using them."""
        return frozenset()

    def cache_prompt_policy(self, value: bool) -> tuple[bool, str]:
        """Disposition of the client-compatibility hint ``cache_prompt`` for this backend path.

        Returns (accepted, note). No shipped backend path offers per-request cache control through the
        OpenAI-compatible surface the gateway uses: the backend manages its own prompt cache. ``true`` is
        therefore an advisory no-op (nothing is forwarded, no cache hit is promised); ``false`` asks for a
        guaranteed bypass that cannot be honoured, so it is refused with a precise explanation rather than
        silently accepted."""
        kind = getattr(self.cfg, "type", "backend")
        if value:
            return True, f"advisory; prompt caching is managed by the {kind} backend itself (not forwarded, no cache hit promised)"
        return False, (
            f"cache_prompt=false asks for a guaranteed prompt-cache bypass, which the {kind} backend path cannot honour "
            "per request (its cache is backend-managed); omit the field or send cache_prompt=true"
        )
