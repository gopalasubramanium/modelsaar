"""Opt-in hosted tools for ``POST /v1/responses`` (``hosted_tools`` in the config; docs/hosted-tools.md).

What exists is exactly what the operator declared:

* ``file_search`` — similarity search over UTF-8 text the administrator registered, embedded through an
  existing embeddings alias. Nothing is fetched; no path on the gateway's host is opened on request.
* ``http`` — one fixed method and URL template on an allow-listed host, with declared scalar parameters.
  The model supplies argument values only; they are validated, then percent-encoded into the path or
  sent as query values / a JSON body. Redirects are never followed.
* ``mcp`` — tools of an MCP server on a loopback address (Streamable HTTP transport, MCP 2025-06-18),
  restricted to an allowlist of tool names. No stdio servers: the gateway starts no processes.

What does not exist: a code interpreter, a shell, computer use, image generation, open web search, and
any way for a request to supply a URL, host, header or command.

Rules this module enforces:

* A key can use a tool only if ``hosted_tools.default_tools`` or its ``access`` entry names it. An
  unknown tool and a tool the key may not use are refused with the same error.
* Tool output is data. It is handed to the model as a tool message and returned in the response item;
  the gateway never parses it for addresses, commands or instructions and never acts on it.
* Every call is bounded (time, response bytes) and recorded: tool, kind, duration, sizes, outcome —
  arguments and results only when ``security.log_prompts`` is on. Credentials (``header_env``) are read
  from the environment at call time and appear nowhere else.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import heapq
import json
import math
import os
import time
import uuid
from array import array
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from http.cookiejar import CookieJar, DefaultCookiePolicy
from operator import mul
from typing import Any
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

import httpx

from .clock import time_left
from .config import _PLACEHOLDER, Config, HttpTool, McpTool, _hostport
from .protocol.openai import ProtocolError
from .protocol.responses import HOSTED_ITEM_PREFIX, hosted_item_text
from .security import redact
from .store import Store

HOSTED_TOOL_TYPES = ("file_search", "modelsaar_http", "mcp")
MCP_PROTOCOL = "2025-06-18"
MCP_ACCEPTED = ("2025-06-18", "2025-03-26")  # revisions with the Streamable HTTP transport
MCP_TOOLS_TTL_S = 300.0
MAX_ARGUMENT_BYTES = 16384
EMBED_BATCH = 16

_SCHEMA = """
CREATE TABLE IF NOT EXISTS hosted_docs (
  store TEXT NOT NULL, file_id TEXT NOT NULL, filename TEXT NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL,
  chunks INTEGER NOT NULL, registered_at REAL NOT NULL, PRIMARY KEY (store, file_id));
CREATE TABLE IF NOT EXISTS hosted_chunks (
  store TEXT NOT NULL, file_id TEXT NOT NULL, idx INTEGER NOT NULL, text TEXT NOT NULL, vector BLOB NOT NULL,
  PRIMARY KEY (store, file_id, idx));
CREATE TABLE IF NOT EXISTS hosted_tool_calls (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, caller TEXT NOT NULL, response_id TEXT NOT NULL,
  request_id TEXT, step INTEGER NOT NULL, item_id TEXT NOT NULL, tool TEXT NOT NULL, kind TEXT NOT NULL, target TEXT,
  duration_ms REAL NOT NULL, argument_bytes INTEGER NOT NULL, result_bytes INTEGER NOT NULL, outcome TEXT NOT NULL,
  error_code TEXT, arguments TEXT, result TEXT);
"""


class ToolFailure(Exception):
    """One tool call that did not produce a result. Reported to the model and in the item; never raised
    to the caller as a request failure."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def _refuse(message: str, param: str | None = "tools", status: int = 400, code: str = "hosted_tool_unavailable") -> ProtocolError:
    return ProtocolError(message, status=status, code=code, param=param)


@dataclass
class Binding:
    """One function the model may call in this response, bound to a catalogue tool."""

    fn: str
    kind: str  # file_search | http | mcp
    name: str  # catalogue name (for file_search: the stores, comma-separated)
    tool: Any  # HttpTool | McpTool | tuple[FileSearchTool, ...]
    definition: dict[str, Any]
    mcp_tool: str | None = None
    max_results: int = 0


@dataclass
class Plan:
    bindings: dict[str, Binding]
    key_sha256: str = ""  # the full identity of the key this plan was authorized for (scopes MCP sessions)

    @property
    def chat_tools(self) -> list[dict[str, Any]]:
        return [b.definition for b in self.bindings.values()]


# --------------------------------------------------------------------------- #
# Argument validation for http tools (the declared JSON-schema subset)
# --------------------------------------------------------------------------- #
def check_arguments(tool: HttpTool, args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise ToolFailure("invalid_arguments", "arguments must be a JSON object")
    props: dict[str, dict[str, Any]] = tool.parameters.get("properties", {})
    unknown = sorted(set(args) - set(props))
    if unknown:
        raise ToolFailure("invalid_arguments", f"undeclared argument(s): {unknown}")
    missing = [r for r in tool.parameters.get("required", []) if r not in args]
    if missing:
        raise ToolFailure("invalid_arguments", f"missing required argument(s): {missing}")
    out: dict[str, Any] = {}
    for k, v in args.items():
        spec = props[k]
        t = spec["type"]
        ok = (
            (t == "string" and isinstance(v, str))
            or (t == "boolean" and isinstance(v, bool))
            or (t == "integer" and isinstance(v, int) and not isinstance(v, bool))
            or (t == "number" and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v))
        )
        if not ok:
            raise ToolFailure("invalid_arguments", f"argument {k!r} must be a {t}")
        if t == "string":
            if len(v) > int(spec.get("maxLength", 256)):
                raise ToolFailure("invalid_arguments", f"argument {k!r} is longer than {int(spec.get('maxLength', 256))} characters")
            if any(ord(c) < 32 or ord(c) == 127 for c in v):
                raise ToolFailure("invalid_arguments", f"argument {k!r} contains control characters")
        if t in ("integer", "number"):
            if ("minimum" in spec and v < spec["minimum"]) or ("maximum" in spec and v > spec["maximum"]):
                raise ToolFailure("invalid_arguments", f"argument {k!r} is out of range")
        if "enum" in spec and v not in spec["enum"]:
            raise ToolFailure("invalid_arguments", f"argument {k!r} must be one of {spec['enum']}")
        out[k] = v
    return out


def _scalar(v: Any) -> str:
    return ("true" if v else "false") if isinstance(v, bool) else str(v)


def build_http_request(tool: HttpTool, args: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """The exact URL and JSON body for validated ``args``. The scheme, host and port are those of the
    configured template; argument values can only become path segments (percent-encoded, never ``.`` or
    ``..``), query values or body fields."""
    parts = urlsplit(tool.url)
    used: set[str] = set()

    def seg(m: Any) -> str:
        name = m.group(1)
        used.add(name)
        value = _scalar(args[name])
        if value in ("", ".", ".."):
            raise ToolFailure("invalid_arguments", f"argument {name!r} cannot be used as a path segment")
        return quote(value, safe="")

    path = _PLACEHOLDER.sub(seg, parts.path)
    query: list[str] = []
    for piece in [p for p in parts.query.split("&") if p]:
        names = _PLACEHOLDER.findall(piece)
        if any(n not in args for n in names):
            used.update(names)
            continue  # an optional parameter that was not supplied: the pair is left out
        used.update(names)
        query.append(_PLACEHOLDER.sub(lambda m: quote(_scalar(args[m.group(1)]), safe=""), piece))
    rest = {k: v for k, v in args.items() if k not in used}
    body = None
    if tool.method == "GET":
        if rest:
            query.append(urlencode({k: _scalar(v) for k, v in rest.items()}))
    else:
        body = rest
    url = urlunsplit((parts.scheme, parts.netloc, path, "&".join(query), ""))
    if _hostport(url) != _hostport(tool.url) or urlsplit(url).scheme != parts.scheme:  # cannot happen; checked anyway
        raise ToolFailure("destination_refused", "the request would leave the configured destination")
    return url, body


def _header_values(header_env: dict[str, str]) -> dict[str, str]:
    out = {}
    for header, env in header_env.items():
        value = os.environ.get(env)
        if not value:
            raise ToolFailure("tool_misconfigured", f"the credential for header {header} is not set in the gateway's environment")
        out[header] = value
    return out


def chunk_text(text: str, size: int, overlap: int) -> list[str]:
    """Fixed-size character windows that prefer to end at a paragraph, line or sentence break."""
    text = text.replace("\r\n", "\n").strip()
    out: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            window = text[start:end]
            cut = max(window.rfind("\n\n"), window.rfind("\n"), window.rfind(". "))
            if cut > size // 2:
                end = start + cut + 1
        piece = text[start:end].strip()
        if piece:
            out.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return out


class _NoToolCookies(DefaultCookiePolicy):
    """Only explicitly configured headers carry credentials between tool requests."""

    def set_ok(self, cookie, request):
        return False


async def _bounded_bytes(response: httpx.Response, limit: int) -> AsyncIterator[bytes]:
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise ToolFailure("unsupported_content_encoding", "the tool must return an uncompressed response")
    seen = 0
    async for chunk in response.aiter_raw():
        seen += len(chunk)
        if seen > limit:
            raise ToolFailure("response_too_large", f"the tool response exceeds {limit} bytes")
        yield chunk


def _unit(vec: list[float]) -> array:
    n = math.sqrt(sum(x * x for x in vec))
    if not n or not math.isfinite(n):
        raise ToolFailure("embedding_failed", "the embedding model returned an unusable vector")
    return array("f", [x / n for x in vec])


# --------------------------------------------------------------------------- #
class HostedTools:
    """Catalogue, authorization, executors, document index and audit for hosted tools."""

    def __init__(self, cfg: Config, store: Store | None, embed: Callable[[str, str, list[str], float | None], Awaitable[tuple[list[list[float]], str, str]]]) -> None:
        self.cfg = cfg
        self.hc = cfg.hosted_tools
        self.store = store
        self._embed = embed  # (caller, alias, texts, deadline) -> (vectors, deployment id, alias identity); raises ToolFailure
        self._client: httpx.AsyncClient | None = None
        # MCP state is per (full key identity, server): {"session", "version", "tools", "at"}. Two keys that
        # may both use one server never share an upstream session, a negotiated version or a tool listing.
        self._mcp: dict[tuple[str, str], dict[str, Any]] = {}
        self._mcp_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._index_cache: dict[str, tuple[int, list[tuple[str, str, int, str, array]]]] = {}
        self._index_version: dict[str, int] = {}
        self._audit_mem: deque[dict[str, Any]] = deque(maxlen=1000)
        self.fs = {t.name: t for t in self.hc.file_search}
        self.http = {t.name: t for t in self.hc.http}
        self.mcp = {t.name: t for t in self.hc.mcp}
        if self.enabled and store is not None:
            with store._lock:
                store._conn.executescript(_SCHEMA)
                store._conn.commit()

    @property
    def enabled(self) -> bool:
        return bool(self.hc.enabled)

    def _http_client(self) -> httpx.AsyncClient:
        if self._client is None:
            # No redirects, ever: a tool answers from the destination that was configured or not at all.
            # trust_env=False: proxy variables in the gateway's environment are ignored, so "loopback" and
            # "this allow-listed host" mean a direct connection there and not a hop through something else.
            self._client = httpx.AsyncClient(follow_redirects=False, trust_env=False, headers={"User-Agent": "modelsaar-hosted-tool", "Accept-Encoding": "identity"}, cookies=CookieJar(policy=_NoToolCookies()), limits=httpx.Limits(max_connections=16))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _q(self, sql: str, args: tuple = ()) -> list[tuple]:
        if self.store is None:
            raise ToolFailure("tool_unavailable", "the gateway has no state database")
        with self.store._lock:
            rows = self.store._conn.execute(sql, args).fetchall()
            self.store._conn.commit()
            return rows

    # ------------------------------------------------------------------ #
    # Request planning: which functions the model gets, for this key
    # ------------------------------------------------------------------ #
    def split_tools(self, tools: Any) -> tuple[list[Any], list[dict[str, Any]]]:
        """(caller-executed tools, hosted tool declarations) of a request's ``tools``."""
        if not isinstance(tools, list):
            return tools, []
        client = [t for t in tools if not (isinstance(t, dict) and t.get("type") in HOSTED_TOOL_TYPES)]
        return client, [t for t in tools if isinstance(t, dict) and t.get("type") in HOSTED_TOOL_TYPES]

    async def plan(self, declared: list[dict[str, Any]], key_sha256: str, client_names: set[str], deadline: float | None = None) -> Plan:
        """Resolve a request's hosted tool declarations against the catalogue and the key's allowlist.
        Every refusal happens here, before any model or tool is contacted. ``key_sha256`` is the key's full
        identity (the whole digest; the short caller id authorizes nothing). ``deadline`` is the response's
        wall clock: asking an MCP server what it offers runs against what is left of it."""
        allowed = self.hc.allowed_for(key_sha256)

        def unavailable(name: Any, loc: str) -> ProtocolError:
            # One answer for "does not exist" and "not for this key": existence is not disclosed.
            return _refuse(f"{loc}: hosted tool {str(name)[:60]!r} is not available to this API key", loc)

        bindings: dict[str, Binding] = {}

        def add(b: Binding, loc: str) -> None:
            if b.fn in bindings or b.fn in client_names:
                raise _refuse(f"{loc}: the function name {b.fn!r} is used twice in this request", loc, code="invalid_request_error")
            bindings[b.fn] = b

        for i, t in enumerate(declared):
            loc = f"tools[{i}]"
            kind = t["type"]
            if kind == "file_search":
                extra = set(t) - {"type", "vector_store_ids", "max_num_results"}
                if extra:
                    raise _refuse(f"{loc}: unsupported file_search option(s) {sorted(extra)} (filters and ranking options are not implemented)", loc, code="unsupported_responses_feature")
                ids = t.get("vector_store_ids")
                if not isinstance(ids, list) or not ids or len(ids) > 4 or not all(isinstance(x, str) for x in ids) or len(set(ids)) != len(ids):
                    raise _refuse(f"{loc}: vector_store_ids must list one to four distinct document sets of the catalogue", loc, code="invalid_request_error")
                for sid in ids:
                    if sid not in self.fs or sid not in allowed:
                        raise unavailable(sid, loc)
                stores = tuple(self.fs[sid] for sid in ids)
                limit = min(s.max_results for s in stores)
                n = t.get("max_num_results", limit)
                if not isinstance(n, int) or isinstance(n, bool) or n < 1:
                    raise _refuse(f"{loc}: max_num_results must be a positive integer", loc, code="invalid_request_error")
                desc = " ".join(s.description for s in stores if s.description) or "Search the registered documents."
                add(
                    Binding(
                        "file_search", "file_search", ",".join(ids), stores,
                        {"type": "function", "function": {
                            "name": "file_search",
                            "description": f"Search the registered documents ({', '.join(ids)}) and return the most relevant passages. {desc}"[:1024],
                            "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "What to look for, in natural language."}}, "required": ["query"], "additionalProperties": False},
                        }},
                        max_results=min(n, limit),
                    ),
                    loc,
                )  # fmt: skip
            elif kind == "modelsaar_http":
                if set(t) - {"type", "name"} or not isinstance(t.get("name"), str):
                    raise _refuse(f"{loc}: a modelsaar_http tool takes exactly: name (a catalogue name). The URL, method, headers and parameters come from the catalogue only", loc, code="invalid_request_error")
                tool = self.http.get(t["name"])
                if tool is None or tool.name not in allowed:
                    raise unavailable(t["name"], loc)
                params = {**tool.parameters, "properties": tool.parameters.get("properties", {}), "additionalProperties": False}
                add(Binding(tool.name, "http", tool.name, tool, {"type": "function", "function": {"name": tool.name, "description": tool.description, "parameters": params}}), loc)
            else:  # mcp
                bad = set(t) - {"type", "server_label", "allowed_tools", "require_approval", "server_description"}
                if bad:
                    raise _refuse(
                        f"{loc}: unsupported mcp field(s) {sorted(bad)}. A request names a catalogue server by server_label; its address, headers and connector are the operator's configuration and cannot be supplied",
                        loc, code="unsupported_responses_feature",
                    )  # fmt: skip
                if t.get("require_approval") != "never":
                    raise _refuse(
                        f"{loc}: require_approval must be \"never\". This gateway has no approval round trip; the operator's catalogue and this key's allowlist are the approval, so say so explicitly",
                        loc, code="unsupported_responses_feature",
                    )  # fmt: skip
                label = t.get("server_label")
                tool = self.mcp.get(label) if isinstance(label, str) else None
                if tool is None or tool.name not in allowed:
                    raise unavailable(label, loc)
                want = t.get("allowed_tools")
                if want is not None and (not isinstance(want, list) or not want or not all(isinstance(x, str) for x in want)):
                    raise _refuse(f"{loc}: allowed_tools must be a non-empty list of tool names", loc, code="invalid_request_error")
                for x in want or []:
                    if x not in tool.tools:
                        raise unavailable(f"{label}/{x}", loc)
                left = tool.timeout_s if deadline is None else min(tool.timeout_s, time_left(deadline))
                try:
                    if left <= 0:
                        raise ToolFailure("deadline", "the response's deadline passed while preparing its tools")
                    offered = await asyncio.wait_for(self.mcp_tools(tool, key_sha256, left), left)
                except asyncio.TimeoutError:
                    raise _refuse(f"{loc}: MCP server {label!r} did not say what it offers in time", loc, status=502, code="hosted_tool_unreachable") from None
                except ToolFailure as e:
                    raise _refuse(f"{loc}: MCP server {label!r} cannot be used right now ({e.message})", loc, status=502, code="hosted_tool_unreachable") from e
                names = [x for x in (want or tool.tools) if x in offered]
                if not names:
                    raise _refuse(f"{loc}: MCP server {label!r} offers none of the allowed tools right now", loc, status=502, code="hosted_tool_unreachable")
                for x in names:
                    spec = offered[x]
                    add(Binding(f"{label}__{x}", "mcp", tool.name, tool, {"type": "function", "function": {"name": f"{label}__{x}", "description": spec["description"], "parameters": spec["schema"]}}, mcp_tool=x), loc)
        return Plan(bindings, key_sha256)

    def choice_to_function(self, tc: Any, plan: Plan) -> Any:
        """A hosted ``tool_choice`` object as the function choice the model path understands."""
        if not isinstance(tc, dict) or tc.get("type") not in HOSTED_TOOL_TYPES:
            return tc
        kind = tc["type"]
        fn = "file_search" if kind == "file_search" else tc.get("name") if kind == "modelsaar_http" else f"{tc.get('server_label')}__{tc.get('name')}"
        if fn not in plan.bindings:
            raise _refuse("tool_choice names a hosted tool that is not in this request's tools", "tool_choice", code="invalid_request_error")
        return {"type": "function", "name": fn}

    # ------------------------------------------------------------------ #
    # Execution
    # ------------------------------------------------------------------ #
    async def execute(self, b: Binding, call_id: str, arguments: str, caller: str, deadline: float, max_bytes: int, item_id: str | None = None, key_sha256: str = "") -> dict[str, Any]:
        """Run one hosted call and return its output item (``completed`` or ``failed``; never raises for
        a tool's own failure). ``deadline`` is the response's absolute wall clock (``time.monotonic()``):
        an HTTP or MCP call is cut at it, and a file search embeds its query under it (admission wait and
        dispatch included). ``max_bytes`` is the largest result the response can still take."""
        timeout_s = time_left(deadline)
        item_type = {"file_search": "file_search_call", "http": "modelsaar_http_call", "mcp": "mcp_call"}[b.kind]
        item: dict[str, Any] = {"id": item_id or f"{HOSTED_ITEM_PREFIX[item_type]}_{uuid.uuid4().hex[:24]}", "type": item_type, "status": "completed", "call_id": call_id, "error": None}
        if b.kind == "file_search":
            item.update(queries=[], results=[])
        elif b.kind == "http":
            item.update(name=b.name, arguments=arguments, output=None)
        else:
            item.update(server_label=b.name, name=b.mcp_tool, arguments=arguments, output=None)
        try:
            if len(arguments.encode("utf-8", "replace")) > MAX_ARGUMENT_BYTES:
                raise ToolFailure("invalid_arguments", f"arguments are larger than {MAX_ARGUMENT_BYTES} bytes")
            try:
                args = json.loads(arguments or "{}")
            except ValueError:
                raise ToolFailure("invalid_arguments", "arguments are not valid JSON") from None
            if not isinstance(args, dict):
                raise ToolFailure("invalid_arguments", "arguments must be a JSON object")
            if timeout_s <= 0:
                raise ToolFailure("deadline", "the response's tool deadline passed before this call started")
            if b.kind == "file_search":
                query = args.get("query")
                if set(args) - {"query"} or not isinstance(query, str) or not query.strip() or len(query) > 2000:
                    raise ToolFailure("invalid_arguments", "file_search takes exactly: query (a non-empty string of at most 2000 characters)")
                item["queries"] = [query]
                # No blanket cancellation here: the embeddings dispatch enforces the deadline itself, so a
                # query cut in flight keeps an uncertain slot instead of being torn down at an arbitrary point.
                item["results"] = await self._search(b, query, caller, max_bytes, deadline)
            elif b.kind == "http":
                item["output"] = await asyncio.wait_for(self._http_call(b.tool, check_arguments(b.tool, args), min(timeout_s, b.tool.timeout_s)), min(timeout_s, b.tool.timeout_s) + 1)
            else:
                item["output"] = await asyncio.wait_for(self._mcp_call(b.tool, key_sha256, b.mcp_tool or "", args, min(timeout_s, b.tool.timeout_s)), min(timeout_s, b.tool.timeout_s) + 1)
            if len(hosted_item_text(item).encode("utf-8")) > max_bytes:
                raise ToolFailure("result_too_large", f"the result is larger than the {max_bytes} bytes this response can still take")
        except ToolFailure as e:
            self._fail(item, b, e.code, e.message)
        except asyncio.TimeoutError:
            self._fail(item, b, "timeout", "the tool did not answer in time")
        except httpx.TimeoutException:
            self._fail(item, b, "timeout", "the tool did not answer in time")
        except httpx.HTTPError as e:
            self._fail(item, b, "unreachable", f"the tool could not be reached ({e.__class__.__name__})")
        return item

    @staticmethod
    def _fail(item: dict[str, Any], b: Binding, code: str, message: str) -> None:
        item["status"] = "failed"
        item["error"] = {"code": code, "message": redact(message)[:500]}
        if b.kind == "file_search":
            item["results"] = []
        else:
            item["output"] = None

    # --- http ----------------------------------------------------------- #
    async def _http_call(self, tool: HttpTool, args: dict[str, Any], timeout: float) -> str:
        url, body = build_http_request(tool, args)
        headers = {"Accept": "application/json, text/plain;q=0.9", **_header_values(tool.header_env)}
        kw: dict[str, Any] = {"headers": headers, "timeout": httpx.Timeout(timeout)}
        if body is not None:
            kw["json"] = body
        async with self._http_client().stream(tool.method, url, **kw) as r:
            if 300 <= r.status_code < 400:
                raise ToolFailure("redirect_refused", f"the tool's endpoint answered with a redirect (HTTP {r.status_code}); redirects are never followed")
            if not 200 <= r.status_code < 300:
                raise ToolFailure("http_status", f"the tool's endpoint answered HTTP {r.status_code}")
            ctype = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
            if not (ctype == "application/json" or ctype.endswith("+json") or ctype.startswith("text/")):
                raise ToolFailure("unsupported_content_type", f"the tool's endpoint answered with content type {ctype or 'none'!r} (JSON or text only)")
            data = bytearray()
            async for chunk in _bounded_bytes(r, tool.max_response_bytes):
                data += chunk
        return bytes(data).decode("utf-8", "replace")

    # --- mcp (Streamable HTTP, MCP 2025-06-18) -------------------------- #
    async def _mcp_post(self, tool: McpTool, key: str, payload: dict[str, Any], timeout: float) -> dict[str, Any] | None:
        """POST one JSON-RPC message in the session of ``key`` (a full key identity) with this server.
        Returns the JSON-RPC response for a request, None for a notification."""
        st = self._mcp.setdefault((key, tool.name), {})
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", **_header_values(tool.header_env)}
        if st.get("version") and payload.get("method") != "initialize":
            headers["MCP-Protocol-Version"] = st["version"]
        if st.get("session") and payload.get("method") != "initialize":
            headers["Mcp-Session-Id"] = st["session"]
        want = payload.get("id")
        async with self._http_client().stream("POST", tool.url, json=payload, headers=headers, timeout=httpx.Timeout(timeout)) as r:
            if 300 <= r.status_code < 400:
                raise ToolFailure("redirect_refused", "the MCP server answered with a redirect; redirects are never followed")
            if r.status_code == 404 and "Mcp-Session-Id" in headers:
                raise _SessionGone
            if want is None:
                if r.status_code not in (200, 202, 204):
                    raise ToolFailure("mcp_error", f"the MCP server answered HTTP {r.status_code} to a notification")
                return None
            if r.status_code != 200:
                raise ToolFailure("mcp_error", f"the MCP server answered HTTP {r.status_code}")
            if payload.get("method") == "initialize":
                sid = r.headers.get("mcp-session-id")
                st["session"] = sid if sid and len(sid) <= 512 and all(0x21 <= ord(c) <= 0x7E for c in sid) else None
            ctype = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
            cap = max(tool.max_response_bytes * 4, 65536)  # JSON-RPC framing and schemas around the bounded result
            data = bytearray()
            if ctype == "application/json":
                async for chunk in _bounded_bytes(r, cap):
                    data += chunk
                return _rpc_result(json.loads(bytes(data)), want)
            if ctype != "text/event-stream":
                raise ToolFailure("mcp_error", f"the MCP server answered with content type {ctype or 'none'!r}")
            event: list[str] = []
            # Apply the byte limit before the line decoder buffers a complete SSE line.
            bounded = httpx.Response(200, content=_bounded_bytes(r, cap))
            async for line in bounded.aiter_lines():
                if line.startswith("data:"):
                    event.append(line[5:].lstrip(" "))
                elif line == "" and event:
                    try:
                        msg = json.loads("\n".join(event))
                    except ValueError:
                        msg = None
                    event = []
                    # Server-initiated requests and notifications on this stream are not acted on: the
                    # gateway declared no client capabilities (no sampling, no elicitation, no roots).
                    if isinstance(msg, dict) and msg.get("id") == want and ("result" in msg or "error" in msg):
                        return _rpc_result(msg, want)
            raise ToolFailure("mcp_error", "the MCP server closed the stream without answering")

    async def _mcp_rpc(self, tool: McpTool, key: str, method: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        for attempt in (0, 1):
            st = self._mcp.setdefault((key, tool.name), {})
            try:
                if not st.get("version"):
                    st["n"] = st.get("n", 0) + 1  # JSON-RPC ids count per session, not across keys
                    init = await self._mcp_post(
                        tool,
                        key,
                        {"jsonrpc": "2.0", "id": st["n"], "method": "initialize", "params": {"protocolVersion": MCP_PROTOCOL, "capabilities": {}, "clientInfo": {"name": "modelsaar", "version": "hosted-tools"}}},
                        max(0.1, deadline - time.monotonic()),
                    )
                    version = (init or {}).get("protocolVersion")
                    if version not in MCP_ACCEPTED:
                        raise ToolFailure("mcp_error", f"the MCP server speaks protocol {str(version)[:20]!r}; this gateway supports {', '.join(MCP_ACCEPTED)}")
                    st["version"] = version
                    await self._mcp_post(tool, key, {"jsonrpc": "2.0", "method": "notifications/initialized"}, max(0.1, deadline - time.monotonic()))
                st["n"] = rid = st.get("n", 0) + 1
                try:
                    out = await self._mcp_post(tool, key, {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, max(0.1, deadline - time.monotonic()))
                except httpx.TimeoutException:
                    # The specification asks a client that stops waiting to say so; best effort, bounded.
                    with contextlib.suppress(Exception):
                        await self._mcp_post(tool, key, {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": rid, "reason": "timeout"}}, 1.0)
                    raise
                return out or {}
            except _SessionGone:
                # The server ended the session: start a new one, once. What it offers is kept until its own expiry.
                self._mcp[(key, tool.name)] = {k: v for k, v in self._mcp.get((key, tool.name), {}).items() if k in ("tools", "at", "n")}
                if attempt:
                    raise ToolFailure("mcp_error", "the MCP server keeps ending the session") from None
            except httpx.TimeoutException:
                raise ToolFailure("timeout", "the MCP server did not answer in time") from None
            except httpx.HTTPError as e:
                raise ToolFailure("unreachable", f"the MCP server could not be reached ({e.__class__.__name__})") from None
            except (ValueError, KeyError, TypeError):
                raise ToolFailure("mcp_error", "the MCP server sent an answer that is not a JSON-RPC response") from None
        raise ToolFailure("mcp_error", "the MCP server could not be used")

    async def mcp_tools(self, tool: McpTool, key: str, timeout: float | None = None) -> dict[str, dict[str, Any]]:
        """The allow-listed tools the server currently offers to ``key``'s session: ``{name: {"description",
        "schema"}}``. Descriptions and schemas are the server's text, bounded, and shown to the model as
        tool metadata. The listing is cached per key and server, like the session it was asked in."""
        lock = self._mcp_locks.setdefault((key, tool.name), asyncio.Lock())
        async with lock:
            st = self._mcp.setdefault((key, tool.name), {})
            if st.get("tools") is not None and time.monotonic() - st.get("at", 0) < MCP_TOOLS_TTL_S:
                return st["tools"]
            found: dict[str, dict[str, Any]] = {}
            cursor: str | None = None
            for _ in range(5):
                res = await self._mcp_rpc(tool, key, "tools/list", {"cursor": cursor} if cursor else {}, timeout or tool.timeout_s)
                for t in res.get("tools") or []:
                    name = t.get("name") if isinstance(t, dict) else None
                    if name not in tool.tools:
                        continue
                    schema = t.get("inputSchema")
                    if not isinstance(schema, dict) or schema.get("type") != "object" or len(json.dumps(schema)) > 8192:
                        continue  # not offered: the model would be given a schema the gateway cannot show
                    found[name] = {"description": str(t.get("description") or "")[:1024], "schema": schema}
                cursor = res.get("nextCursor") if isinstance(res.get("nextCursor"), str) else None
                if not cursor:
                    break
            st = self._mcp.setdefault((key, tool.name), {})
            st["tools"], st["at"] = found, time.monotonic()
            return found

    async def _mcp_call(self, tool: McpTool, key: str, name: str, args: dict[str, Any], timeout: float) -> str:
        if name not in tool.tools:
            raise ToolFailure("tool_unavailable", "this MCP tool is not on the catalogue's allowlist")
        res = await self._mcp_rpc(tool, key, "tools/call", {"name": name, "arguments": args}, timeout)
        parts: list[str] = []
        for c in res.get("content") or []:
            if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str):
                parts.append(c["text"])
            elif isinstance(c, dict):
                # Images, audio and resource links are not fetched or forwarded; the model is told one was there.
                parts.append(f"[{str(c.get('type'))[:20]} content omitted]")
        text = "\n".join(parts)
        if not parts and isinstance(res.get("structuredContent"), dict):
            text = json.dumps(res["structuredContent"], ensure_ascii=False)
        if len(text.encode("utf-8")) > tool.max_response_bytes:
            raise ToolFailure("response_too_large", f"the tool's answer exceeds max_response_bytes={tool.max_response_bytes}")
        if res.get("isError"):
            raise ToolFailure("tool_error", text[:400] or "the tool reported an error")
        return text

    # --- file_search ---------------------------------------------------- #
    def _index_meta(self, store: str) -> dict[str, Any]:
        raw = self.store.get_meta(f"hosted_index:{store}") if self.store is not None else None
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            return {}

    def _chunks(self, store: str) -> list[tuple[str, str, int, str, array]]:
        version = self._index_version.get(store, 0)
        cached = self._index_cache.get(store)
        if cached is not None and cached[0] == version:
            return cached[1]
        names = dict(self._q("SELECT file_id, filename FROM hosted_docs WHERE store=?", (store,)))
        rows = []
        for file_id, idx, text, blob in self._q("SELECT file_id, idx, text, vector FROM hosted_chunks WHERE store=? ORDER BY file_id, idx", (store,)):
            vec = array("f")
            vec.frombytes(blob)
            rows.append((file_id, names.get(file_id, ""), idx, text, vec))
        self._index_cache[store] = (version, rows)
        return rows

    async def _search(self, b: Binding, query: str, caller: str, max_bytes: int, deadline: float | None = None) -> list[dict[str, Any]]:
        hits: list[tuple[float, str, str, str]] = []
        for fs in b.tool:
            meta = self._index_meta(fs.name)
            rows = self._chunks(fs.name)
            if not rows:
                continue
            vectors, dep, identity = await self._embed(caller, fs.embedding_alias, [query], deadline)
            q = _unit(vectors[0])
            if len(q) != meta.get("dimensions") or (identity or dep) != (meta.get("identity") or meta.get("deployment")):
                # The alias is now answered from another embedding space than the one the index was built in.
                raise ToolFailure("index_stale", f"document set {fs.name!r} was indexed with another embedding model; the administrator must register its documents again")
            scores = await asyncio.to_thread(lambda rows=rows, q=q: [sum(map(mul, q, r[4])) for r in rows])
            for score, r in zip(scores, rows, strict=False):
                hits.append((score, r[0], r[1], r[3]))
        results = []
        used = 64
        for score, file_id, filename, text in heapq.nlargest(b.max_results, hits, key=lambda h: h[0]):
            entry = {"file_id": file_id, "filename": filename, "score": round(float(score), 4), "text": text}
            size = len(json.dumps(entry, ensure_ascii=False).encode("utf-8")) + 8
            if used + size > max_bytes:
                break  # fewer whole passages, never a cut one
            used += size
            results.append(entry)
        return results

    async def add_document(self, store: str, filename: str, text: str, caller: str) -> dict[str, Any]:
        """Register (or replace) one UTF-8 text document. Admin only; the text arrives in the request."""
        fs = self.fs.get(store)
        if fs is None:
            raise ProtocolError(f"document set {store!r} is not in hosted_tools.file_search", status=404, code="not_found")
        if not isinstance(filename, str) or not filename.strip() or len(filename) > 200 or any(ord(c) < 32 for c in filename):
            raise ProtocolError("filename must be a short printable name", status=400, code="invalid_request_error", param="filename")
        if not isinstance(text, str) or not text.strip():
            raise ProtocolError("text must be a non-empty string (UTF-8 text; other formats are not parsed)", status=400, code="invalid_request_error", param="text")
        raw = text.encode("utf-8")
        if len(raw) > fs.max_document_bytes:
            raise ProtocolError(f"the document is {len(raw)} bytes; hosted_tools.file_search[{store}].max_document_bytes={fs.max_document_bytes}", status=413, code="document_too_large")
        chunks = chunk_text(text, fs.chunk_chars, fs.chunk_overlap)
        file_id = "file_" + hashlib.sha256(f"{store}\0{filename}".encode()).hexdigest()[:24]
        usage_query = "SELECT COUNT(*), COALESCE(SUM(chunks), 0) FROM hosted_docs WHERE store=? AND file_id<>?"

        def check_capacity(docs: int, total: int) -> None:
            if docs + 1 > fs.max_documents or total + len(chunks) > fs.max_chunks:
                raise ProtocolError(f"document set {store!r} would exceed max_documents={fs.max_documents} or max_chunks={fs.max_chunks}", status=413, code="document_set_full")

        check_capacity(*self._q(usage_query, (store, file_id))[0])
        vectors: list[array] = []
        dep = identity = ""
        space: tuple[str, int] | None = None
        try:
            for i in range(0, len(chunks), EMBED_BATCH):
                batch = chunks[i : i + EMBED_BATCH]
                vecs, dep, identity = await self._embed(caller, fs.embedding_alias, batch, None)
                if len(vecs) != len(batch) or not vecs:
                    raise ToolFailure("embedding_failed", "the embedding batch returned an unexpected number of vectors")
                for vec in vecs:
                    observed = (identity or dep, len(vec))
                    if space is not None and space != observed:
                        raise ToolFailure("index_stale", "the embedding identity or vector width changed during registration")
                    space = observed
                    vectors.append(_unit(vec))
        except ToolFailure as e:
            if e.code == "index_stale":
                raise ProtocolError(e.message, status=409, code="index_stale") from e
            raise ProtocolError(f"the document could not be embedded through alias {fs.embedding_alias!r}: {e.message}", status=502, code="embedding_failed") from e
        dims = len(vectors[0])
        assert self.store is not None
        with self.store._lock:
            conn = self.store._conn
            try:
                conn.execute("BEGIN IMMEDIATE")
                # Other registrations can finish while the model embeds this document.
                docs, total = conn.execute(usage_query, (store, file_id)).fetchone()
                check_capacity(docs, total)
                if docs:
                    row = conn.execute("SELECT value FROM meta WHERE key=?", (f"hosted_index:{store}",)).fetchone()
                    meta = json.loads(row[0]) if row else {}
                    if (meta.get("identity") or meta.get("deployment"), meta.get("dimensions")) != space:
                        raise ProtocolError(f"document set {store!r} uses a different embedding space; remove its documents before registering with the current model", status=409, code="index_stale")
                conn.execute("DELETE FROM hosted_chunks WHERE store=? AND file_id=?", (store, file_id))
                conn.execute("INSERT OR REPLACE INTO hosted_docs VALUES (?,?,?,?,?,?,?)", (store, file_id, filename, hashlib.sha256(raw).hexdigest(), len(raw), len(chunks), time.time()))
                conn.executemany("INSERT INTO hosted_chunks VALUES (?,?,?,?,?)", [(store, file_id, i, c, v.tobytes()) for i, (c, v) in enumerate(zip(chunks, vectors, strict=True))])
                conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (f"hosted_index:{store}", json.dumps({"identity": identity, "deployment": dep, "dimensions": dims})))
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        self._index_version[store] = self._index_version.get(store, 0) + 1
        return {"store": store, "file_id": file_id, "filename": filename, "bytes": len(raw), "chunks": len(chunks), "embedding": {"alias": fs.embedding_alias, "deployment": dep, "dimensions": dims}}

    def remove_document(self, store: str, file_id: str) -> bool:
        if store not in self.fs:
            raise ProtocolError(f"document set {store!r} is not in hosted_tools.file_search", status=404, code="not_found")
        assert self.store is not None
        with self.store._lock, self.store._conn as conn:
            conn.execute("DELETE FROM hosted_chunks WHERE store=? AND file_id=?", (store, file_id))
            found = conn.execute("DELETE FROM hosted_docs WHERE store=? AND file_id=?", (store, file_id)).rowcount > 0
        self._index_version[store] = self._index_version.get(store, 0) + 1
        return found

    def documents(self, store: str) -> list[dict[str, Any]]:
        if store not in self.fs:
            raise ProtocolError(f"document set {store!r} is not in hosted_tools.file_search", status=404, code="not_found")
        rows = self._q("SELECT file_id, filename, sha256, bytes, chunks, registered_at FROM hosted_docs WHERE store=? ORDER BY registered_at", (store,))
        return [{"file_id": r[0], "filename": r[1], "sha256": r[2], "bytes": r[3], "chunks": r[4], "registered_at": r[5]} for r in rows]

    # ------------------------------------------------------------------ #
    # Audit (admin only)
    # ------------------------------------------------------------------ #
    def audit(self, *, caller: str, response_id: str, request_id: str | None, step: int, b: Binding, item: dict[str, Any], arguments: str, duration_ms: float) -> None:
        """Record one call: metadata always; arguments and the result only with ``security.log_prompts``."""
        text = hosted_item_text(item)
        log_content = self.cfg.security.log_prompts
        row = {
            "at": time.time(), "caller": caller, "response_id": response_id, "request_id": request_id, "step": step, "item_id": item["id"],
            "tool": b.name, "kind": b.kind, "target": b.mcp_tool if b.kind == "mcp" else b.tool.method if b.kind == "http" else None,
            "duration_ms": round(duration_ms, 1), "argument_bytes": len(arguments.encode("utf-8", "replace")), "result_bytes": len(text.encode("utf-8")) if item["status"] == "completed" else 0,
            "outcome": item["status"], "error_code": (item.get("error") or {}).get("code"),
            "arguments": redact(arguments)[:4000] if log_content else None, "result": redact(text)[:4000] if log_content else None,
        }  # fmt: skip
        if self.store is None:
            self._audit_mem.append(row)
            return
        try:
            self._q("INSERT INTO hosted_tool_calls (at, caller, response_id, request_id, step, item_id, tool, kind, target, duration_ms, argument_bytes, result_bytes, outcome, error_code, arguments, result) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", tuple(row.values()))
            self._q("DELETE FROM hosted_tool_calls WHERE seq <= (SELECT MAX(seq) FROM hosted_tool_calls) - ?", (self.hc.audit_max_rows,))
        except Exception:  # noqa: BLE001 - the audit must not turn a finished call into a failure; it is logged
            import logging

            logging.getLogger("modelsaar.hosted_tools").exception("hosted tool audit row could not be written")

    def calls(self, limit: int = 50, response_id: str | None = None) -> list[dict[str, Any]]:
        cols = ("at", "caller", "response_id", "request_id", "step", "item_id", "tool", "kind", "target", "duration_ms", "argument_bytes", "result_bytes", "outcome", "error_code", "arguments", "result")
        if self.store is None:
            rows = [r for r in reversed(self._audit_mem) if response_id is None or r["response_id"] == response_id]
            return rows[:limit]
        where, args = ("WHERE response_id=?", (response_id,)) if response_id else ("", ())
        rows = self._q(f"SELECT {', '.join(cols)} FROM hosted_tool_calls {where} ORDER BY seq DESC LIMIT ?", (*args, max(1, min(int(limit), 500))))
        return [dict(zip(cols, r, strict=False)) for r in rows]

    def status(self, key_ids: list[str]) -> dict[str, Any]:
        """The catalogue as the administrator configured it. No URL credentials exist to show; header
        names are listed, their values never."""
        hc = self.hc
        stores = {}
        for name, fs in self.fs.items():
            try:
                docs, chunks = self._q("SELECT COUNT(*), COALESCE(SUM(chunks), 0) FROM hosted_docs WHERE store=?", (name,))[0] if self.enabled and self.store is not None else (0, 0)
            except Exception:  # noqa: BLE001
                docs, chunks = 0, 0
            stores[name] = {"embedding_alias": fs.embedding_alias, "documents": docs, "chunks": chunks, "index": self._index_meta(name) if self.store is not None else {}, "max_results": fs.max_results}
        return {
            "enabled": hc.enabled,
            "limits": {"max_steps": hc.max_steps, "max_calls": hc.max_calls, "deadline_s": hc.deadline_s, "max_result_bytes": hc.max_result_bytes, "max_total_result_bytes": hc.max_total_result_bytes},
            "allowed_hosts": list(hc.allowed_hosts),
            "file_search": stores,
            "http": {t.name: {"method": t.method, "host": _hostport(t.url)[1], "parameters": sorted(t.parameters.get("properties", {})), "headers_from_env": sorted(t.header_env), "timeout_s": t.timeout_s, "max_response_bytes": t.max_response_bytes} for t in hc.http},
            "mcp": {
                t.name: {
                    "host": _hostport(t.url)[1], "tools": list(t.tools),
                    # One upstream session per key: what each has been offered, by the key's audit id.
                    "sessions": {k[:12]: {"offered": sorted(st.get("tools") or {}), "protocol": st.get("version")} for (k, name), st in self._mcp.items() if name == t.name},
                }
                for t in hc.mcp
            },  # fmt: skip
            "default_tools": list(hc.default_tools),
            "access": {a.caller: list(a.tools) for a in hc.access},
            # key_sha256 is what `access[].caller` must contain; audit_id is the short display id in the audit.
            "callers": [{"key_sha256": k, "audit_id": k[:12], "tools": sorted(hc.allowed_for(k))} for k in key_ids],
            "log_content": self.cfg.security.log_prompts,
        }


class _SessionGone(Exception):
    pass


def _rpc_result(msg: Any, want: Any) -> dict[str, Any]:
    if not isinstance(msg, dict) or msg.get("id") != want:
        raise ToolFailure("mcp_error", "the MCP server answered a different request")
    if isinstance(msg.get("error"), dict):
        raise ToolFailure("mcp_error", f"the MCP server refused the request: {str(msg['error'].get('message'))[:300]}")
    if not isinstance(msg.get("result"), dict):
        raise ToolFailure("mcp_error", "the MCP server sent no result")
    return msg["result"]
