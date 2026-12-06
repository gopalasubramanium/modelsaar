"""Authentication, caller scoping and log redaction."""

from __future__ import annotations

import hashlib
import hmac
import re
from pathlib import Path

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
