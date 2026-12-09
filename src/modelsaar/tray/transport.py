"""The tray companion's only network path: ``GET /admin/status`` (WO 5.6) and ``GET /admin/decisions/feed``
(WO 5.7) on the loopback gateway (docs/tray.md).

* **Loopback only, numeric only.** The base URL comes from ``localaddr.local_url`` (a wildcard bind becomes
  loopback of the same family). The host must be a numeric loopback literal (``127.0.0.0/8`` or ``::1``); the
  exact name ``localhost`` is rewritten to ``127.0.0.1`` before the transport exists, so no name is ever resolved
  and resolution can never lead off loopback. Any other host is refused before a connection is made, so the tray
  never contacts a LAN or remote host.
* **No proxy, no redirect.** ``trust_env=False`` ignores ``HTTP_PROXY`` and friends, so a loopback request can
  never be sent through a proxy, and redirects are not followed.
* **The key.** The admin key is held in memory and sent only in the ``Authorization`` header to that loopback
  address. It is never shown, logged or copied (its ``repr`` hides it).
"""

from __future__ import annotations

import ipaddress
from typing import Any
from urllib.parse import urlsplit

import httpx

from .health import Unreachable

STATUS_PATH = "/admin/status"
FEED_PATH = "/admin/decisions/feed"
TIMEOUT_S = 3.0


class NotLoopback(ValueError):
    """The configured gateway address is not loopback: the companion refuses it."""


def loopback_base(url: str) -> str:
    """``http://<numeric loopback>[:port]`` for ``url`` (scheme, host and port only), or ``NotLoopback``.

    The host is returned as a literal address, never a name: ``localhost`` becomes ``127.0.0.1`` here, so the HTTP
    client is never asked to resolve a name."""
    parts = urlsplit(url)
    host = (parts.hostname or "").strip("[]")
    if host == "localhost":  # urlsplit lower-cases the host
        host = "127.0.0.1"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if parts.scheme != "http" or address is None or not address.is_loopback:
        raise NotLoopback(f"the gateway address {parts.scheme}://{host} is not loopback; the tray connects only to loopback")
    try:
        port = parts.port
    except ValueError:
        raise NotLoopback(f"the gateway address {url!r} has an invalid port") from None
    literal = f"[{address}]" if address.version == 6 else str(address)
    return f"http://{literal}" + (f":{port}" if port is not None else "")


class LoopbackTransport:
    def __init__(self, base_url: str, admin_key: str, client: httpx.Client | None = None) -> None:
        self.base_url = loopback_base(base_url)
        self._key = admin_key
        self._client = client or httpx.Client(timeout=TIMEOUT_S, follow_redirects=False, trust_env=False)

    def __repr__(self) -> str:
        return f"LoopbackTransport({self.base_url!r}, admin_key=<hidden>)"

    def _get(self, path: str, params: dict[str, Any] | None = None) -> tuple[int, Any]:
        try:
            r = self._client.get(self.base_url + path, params=params, headers={"Authorization": f"Bearer {self._key}"})
        except httpx.HTTPError as e:
            raise Unreachable(f"{self.base_url} ({type(e).__name__})") from None
        try:
            payload = r.json()
        except ValueError:
            payload = None
        return r.status_code, payload

    def get_status(self) -> tuple[int, Any]:
        return self._get(STATUS_PATH)

    def get_feed(self, since: str | None, limit: int) -> tuple[int, Any]:
        params: dict[str, Any] = {"limit": int(limit)}
        if since:
            params["since"] = since
        return self._get(FEED_PATH, params)

    def close(self) -> None:
        self._client.close()
