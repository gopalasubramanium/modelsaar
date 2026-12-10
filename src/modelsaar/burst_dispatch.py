"""local_first_burst (ADR-002 section 2, WO 4.6): what a cloud dispatch needs at the moment it is made.

* The URL is confined to a host on the burst allow-list (``burst.providers[].hosts``). A cloud backend's own
  ``base_url`` host is not enough on its own: the provider's allow-list decides, at load time and again here.
* The credential is read from its reference (an environment-variable name or a file path) for this one
  dispatch, sent only as that request's ``Authorization`` header, and never stored on the adapter, the decision
  or any record. A missing or unusable credential refuses the dispatch before anything is sent.
* ``scrub`` removes the exact credential value from any text that could reach a log line, an error body or a
  decision record, in addition to the pattern-based ``security.redact``.
* A redirect from a cloud deployment is never followed; only the target's host is recorded.
* The HTTP client libraries' own log lines are scrubbed too: httpcore's DEBUG trace prints raw upstream response
  headers (a ``Location`` among them), so a provider that repeats the key there would otherwise put it in the log
  once an operator enables DEBUG. ``CredentialLogFilter`` rewrites, never drops, any such record, using only the
  value of the dispatch running in the current context (``log_scope``); log levels are not changed and no
  credential is kept in process-wide state.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, TypeVar
from urllib.parse import urlsplit

from .config import BurstProvider, Config
from .security import redact

SCRUBBED = "[REDACTED:credential]"
T = TypeVar("T")

# The loggers of the HTTP client stack (httpx and every httpcore module that logs).
CLIENT_LOGGERS = ("httpx", "httpcore.connection", "httpcore.http11", "httpcore.http2", "httpcore.proxy", "httpcore.socks")
# The credential values of the dispatch running in the current context (a task, or a thread), and nothing else.
# Set only for the duration of the HTTP exchange of one cloud dispatch (``log_scope``) and reset in ``finally``:
# no credential is kept in process-wide state, and concurrent requests, each in its own task, never see each
# other's values.
_SCOPE: ContextVar[tuple[str, ...]] = ContextVar("modelsaar_burst_credential_scope", default=())


def current_scope() -> tuple[str, ...]:
    """The credential values the log filter scrubs in the current context (empty outside a dispatch)."""
    return _SCOPE.get()


def _forms(secret: str) -> list[str]:
    """The value as it may be printed: as is, and escaped by ``repr`` of a str or of bytes (httpcore prints header
    values as bytes), longest first."""
    out = {secret, repr(secret)[1:-1], repr(secret.encode())[2:-1]}
    return sorted(out, key=len, reverse=True)


def _clean(text: str, secrets: tuple[str, ...]) -> str:
    for secret in secrets:
        for form in _forms(secret):
            text = text.replace(form, SCRUBBED)
    return text


class CredentialLogFilter(logging.Filter):
    """Replaces the current context's credential values (``current_scope``) in a record's message and its
    exception text with ``SCRUBBED``. Attached to the HTTP client loggers; it never suppresses a record, and
    outside a dispatch scope it changes nothing."""

    def filter(self, record: logging.LogRecord) -> bool:
        secrets = _SCOPE.get()
        if not secrets:
            return True
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - a malformed record is left to logging's own error handling
            return True
        cleaned = _clean(message, secrets)
        if record.exc_info and record.exc_info[1] is not None:
            text = logging.Formatter().formatException(record.exc_info)
            scrubbed = _clean(text, secrets)
            if scrubbed != text:
                cleaned = f"{cleaned}\n{scrubbed}"
                record.exc_info, record.exc_text = None, None
        if cleaned != message:
            record.msg, record.args = cleaned, None
        return True


_FILTER = CredentialLogFilter()


def _install_filter() -> None:
    for name in CLIENT_LOGGERS:
        lg = logging.getLogger(name)
        if _FILTER not in lg.filters:
            lg.addFilter(_FILTER)


@contextmanager
def log_scope(secret: str | None) -> Iterator[None]:
    """Scrub ``secret`` from the HTTP client loggers' records made in this context while the block runs. A
    ``None`` secret (not a cloud dispatch) changes nothing. The value is removed in ``finally``."""
    if not secret:
        yield
        return
    _install_filter()
    token = _SCOPE.set((*_SCOPE.get(), secret))
    try:
        yield
    finally:
        _SCOPE.reset(token)


async def scoped(make: Callable[[], Awaitable[T]], secret: str | None) -> T:
    """Run ``make()`` (the adapter call: request sent, response headers received, stream opened) inside
    ``log_scope(secret)``. The coroutine is created inside the scope, so wrapping this in ``asyncio.wait_for``
    (a new task with a copy of the context) still scrubs, and a wrapper that never runs creates nothing."""
    with log_scope(secret):
        return await make()


class DispatchRefused(Exception):
    """A cloud dispatch cannot be made; nothing was sent. ``code`` is the error code of the 422."""

    def __init__(self, code: str, cause: str, remedies: list[str]) -> None:
        super().__init__(cause)
        self.code = code
        self.cause = cause
        self.remedies = remedies


@dataclass
class CloudDispatch:
    """The confined provider and the credential for one dispatch. ``secret`` lives only as long as the attempt."""

    provider: str
    reference: str  # "env" or "file": the kind of reference, never its value
    secret: str = field(repr=False)

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.secret}"}

    def scrub(self, text: str) -> str:
        return scrub(text, self.secret)


def scrub(text: str, secret: str | None) -> str:
    """``text`` with the exact credential value removed, then the pattern-based redaction applied."""
    if secret:
        text = text.replace(secret, SCRUBBED)
    return redact(text)


def scrub_obj(obj: Any, secret: str | None) -> Any:
    """``scrub`` applied to every string of a JSON-shaped value (an upstream error body)."""
    if isinstance(obj, str):
        return scrub(obj, secret)
    if isinstance(obj, dict):
        return {scrub(str(k), secret): scrub_obj(v, secret) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub_obj(v, secret) for v in obj]
    return obj


def _usable(value: str) -> bool:
    # Sent as an HTTP header value: printable ASCII only, no spaces inside, no line breaks.
    return bool(value) and value.isascii() and value.isprintable() and " " not in value


def prepare(cfg: Config, base_url: str, backend_type: str, backend_id: str) -> CloudDispatch:
    """Confine the dispatch to an allow-listed host and read the credential for it, or raise DispatchRefused."""
    burst = cfg.burst
    provider: BurstProvider | None = burst.provider_for(base_url) if burst is not None else None
    if backend_type != "openai_compatible":
        raise DispatchRefused(
            "burst_dispatch_unavailable",
            f"cloud backend {backend_id} has type {backend_type}; cloud dispatch goes only through the OpenAI-compatible adapter",
            [f"declare backend {backend_id} with type: openai_compatible"],
        )
    if provider is None:
        host = urlsplit(base_url).netloc
        raise DispatchRefused(
            "burst_host_not_allowed",
            f"cloud backend {backend_id}: host {host} is not on the burst allow-list (burst.providers[].hosts)",
            [f"add {host} to the hosts of its provider in burst.providers, or remove the backend"],
        )
    ref = provider.credential
    where = f"burst.providers[{provider.name}].credential"
    if ref.env is not None:
        value = os.environ.get(ref.env)
        if value is None or not value.strip():
            raise DispatchRefused(
                "burst_credential_unavailable",
                f"the credential of provider {provider.name} is not available: the environment variable named in {where}.env is not set or empty",
                [f"set the environment variable named in {where}.env for the gateway process, then retry"],
            )
        secret, kind = value.strip(), "env"
    else:
        path = cfg.resolve(str(ref.file))
        try:
            secret = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as e:
            raise DispatchRefused(
                "burst_credential_unavailable",
                f"the credential of provider {provider.name} is not available: the file named in {where}.file could not be read ({e.__class__.__name__})",
                [f"make the file named in {where}.file readable by the gateway process and put the key in it, then retry"],
            ) from None
        if not secret:
            raise DispatchRefused(
                "burst_credential_unavailable",
                f"the credential of provider {provider.name} is not available: the file named in {where}.file is empty",
                [f"put the key in the file named in {where}.file, then retry"],
            )
        kind = "file"
    if not _usable(secret):
        raise DispatchRefused(
            "burst_credential_unavailable",
            f"the credential of provider {provider.name} is not usable as a request header (the value is not shown)",
            [f"store the key alone, as one line of printable ASCII, in the reference named in {where}"],
        )
    return CloudDispatch(provider=provider.name, reference=kind, secret=secret)


def redirect_target_host(location: str | None, base_url: str) -> str:
    """The host (and port) a redirect points to: never its path, query or user information. A relative
    ``Location`` points at the backend's own host."""
    if not location:
        return ""
    parts = urlsplit(location.strip())
    if not parts.netloc:
        parts = urlsplit(base_url)
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    return f"{host}:{port}" if port else host
