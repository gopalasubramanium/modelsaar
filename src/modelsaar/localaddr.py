"""How a program on this machine reaches the gateway it is configured next to.

``server.host`` is a *bind* address. Two things differ between operating systems when it is used as a
*destination*, and both are handled here instead of at each call site:

* A wildcard bind (``0.0.0.0``, ``::``) is not a destination. Linux and macOS happen to route it to the
  local machine; Windows refuses it. Local clients use loopback of the same family.
* A refused connection to a closed loopback port is immediate on Linux and macOS and takes about two
  seconds on Windows (the stack retries the SYN). A short connect timeout therefore says "timed out" where
  the other systems say "refused"; neither means that something is listening.
"""

from __future__ import annotations

import socket

from .config import Config

_WILDCARD = {"0.0.0.0": "127.0.0.1", "": "127.0.0.1", "::": "::1", "[::]": "::1"}


def client_host(host: str) -> str:
    """The destination a local client uses for a server bound to ``host``."""
    return _WILDCARD.get(host.strip(), host.strip())


def local_url(cfg: Config) -> str:
    """Base URL of this configuration's gateway as seen from this machine (no trailing slash)."""
    host = client_host(cfg.server.host).strip("[]")
    return f"http://[{host}]:{cfg.server.port}" if ":" in host else f"http://{host}:{cfg.server.port}"


def port_listening(host: str, port: int, timeout: float = 3.0) -> bool:
    """True when something completes a TCP handshake on ``host:port``. Refused, unreachable and timed out
    all mean nobody is listening there for our purposes (see the module note on Windows)."""
    try:
        with socket.create_connection((client_host(host).strip("[]"), port), timeout=timeout):
            return True
    except OSError:
        return False
