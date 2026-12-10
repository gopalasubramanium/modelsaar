"""Authentication, caller scoping and log redaction."""

from __future__ import annotations

import hashlib
import hmac
import re
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from .config import Config, read_keys

_SECRET_RX = re.compile(
    r"(?i)(bearer\s+[a-z0-9_\-\.]{8,}|msk_[A-Za-z0-9_\-]{16,}|msa_[A-Za-z0-9_\-]{16,}|sk-[A-Za-z0-9]{8,}|"
    r"(api[_-]?key|authorization|token)\s*[=:]\s*['\"]?[A-Za-z0-9_\-\.]{8,})"
)


def redact(text: str) -> str:
    return _SECRET_RX.sub("[REDACTED]", text)


# security.trust_loopback (opt-in, single-user desktop): the caller id of an API request accepted without a key.
# It cannot collide with a key's caller id, which is hexadecimal. Every such request shares this one identity.
LOOPBACK_CALLER = "loopback-trusted"
LOOPBACK_PEER = "127.0.0.1"
_CREDENTIAL_HEADERS = ("authorization", "x-api-key")


def loopback_trusted(cfg: Config, headers: dict[str, str], peer: str | None) -> bool:
    """Whether an API request that carried no valid key may still be served as ``LOOPBACK_CALLER``: only
    with ``security.trust_loopback`` on, only when the TCP peer is exactly ``127.0.0.1``, and only when the
    request supplied no credential at all (a wrong key stays a refusal). ``peer`` is the connection's own
    address; forwarding headers (X-Forwarded-For, X-Real-IP, Forwarded) are never consulted. Admin access is
    not affected: it always needs the admin key (``Auth.is_admin``)."""
    if not cfg.security.trust_loopback or peer != LOOPBACK_PEER:
        return False
    return not any(k.lower() in _CREDENTIAL_HEADERS for k in headers)


# Audit pseudonym of the authenticated caller (WO 5.2, docs/audit-export.md section 3.1). Bound once per request
# where the key is checked; read when a Decision is created, so every record of a keyed request made since WO 5.2
# carries it. Only the derived value is ever stored: never the key, its full digest or the 12-hex caller id.
AUDIT_CALLER_DOMAIN = b"modelsaar.audit.caller.v1"
_AUDIT_CALLER: ContextVar[str] = ContextVar("modelsaar_audit_caller_hash", default="")


def audit_caller_hash(caller_digest: str) -> str:
    """``sha256("modelsaar.audit.caller.v1" || 0x00 || caller_digest)`` as 64 lower-case hex, where
    ``caller_digest`` is the full hex digest ``Auth.caller(full=True)`` returns. Domain-separated, so it is neither
    the caller id nor the HMAC key of ``feedback_binding``; no per-installation secret is mixed in (see
    docs/privacy.md: it is stable and linkable per key, and a weak operator-chosen key could be guessed)."""
    return hashlib.sha256(AUDIT_CALLER_DOMAIN + b"\x00" + caller_digest.encode("ascii")).hexdigest()


def bind_audit_caller(caller_digest: str | None) -> None:
    """Set the current request's audit pseudonym: derived from ``caller_digest`` for a keyed caller, empty for a
    loopback-trusted or unauthenticated one. Called on every authentication, inside the request's
    ``AuditCallerScope``, which resets it when the request ends."""
    _AUDIT_CALLER.set(audit_caller_hash(caller_digest) if caller_digest else "")


class AuditCallerScope:
    """Pure ASGI middleware: every HTTP request starts with no audit pseudonym and, in ``finally``, the value is
    reset to what it was before the request, whatever the request bound and however it ended (response sent,
    stream finished or cut, exception). Concurrent requests each run in their own context, so one caller's
    pseudonym cannot reach another's decisions."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        token = _AUDIT_CALLER.set("")
        try:
            await self.app(scope, receive, send)
        finally:
            _AUDIT_CALLER.reset(token)


def current_audit_caller_hash() -> str:
    return _AUDIT_CALLER.get()


def recorded_caller(caller_id: str) -> str:
    """The caller a decision record names: ``LOOPBACK_CALLER`` for a request accepted without a key, and
    nothing otherwise (records of keyed requests carry no caller field)."""
    return caller_id if caller_id == LOOPBACK_CALLER else ""


class Auth:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.api_keys = read_keys(cfg.resolve(cfg.server.api_keys_file))
        self.admin_keys = read_keys(cfg.resolve(cfg.server.admin_key_file))

    @staticmethod
    def _bearer(headers: dict[str, str]) -> str | None:
        h = headers.get("authorization") or headers.get("Authorization")
        if not h:
            # Some clients send x-api-key.
            return headers.get("x-api-key")
        parts = h.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
        return None

    @staticmethod
    def _match(token: str, keys: list[str]) -> bool:
        t = token.encode("utf-8", "surrogateescape")
        return any(hmac.compare_digest(t, k.encode("utf-8")) for k in keys)

    def caller(self, headers: dict[str, str], *, full: bool = False) -> str | None:
        """Return a stable caller id (hash of the key) or None if unauthenticated."""
        tok = self._bearer(headers)
        if not tok:
            return None
        if self._match(tok, self.api_keys) or self._match(tok, self.admin_keys):
            digest = hashlib.sha256(tok.encode()).hexdigest()
            return digest if full else digest[:12]
        return None

    def is_admin(self, headers: dict[str, str]) -> bool:
        tok = self._bearer(headers)
        return bool(tok) and self._match(tok, self.admin_keys)

    @property
    def configured(self) -> bool:
        return bool(self.api_keys) and bool(self.admin_keys)


def key_paths(cfg: Config) -> tuple[Path, Path]:
    return cfg.resolve(cfg.server.api_keys_file), cfg.resolve(cfg.server.admin_key_file)
