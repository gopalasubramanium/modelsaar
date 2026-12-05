"""How a program on this machine reaches the gateway it is configured next to, and whether its port is free.

``server.host`` is a *bind* address. Two things differ between operating systems when it is used as a
*destination*, and both are handled here instead of at each call site:

* A wildcard bind (``0.0.0.0``, ``::``) is not a destination. Linux and macOS happen to route it to the
  local machine; Windows refuses it. Local clients use loopback of the same family.
* A connection to a closed loopback port is refused at once on Linux and macOS. On Windows the stack
  retries for about two seconds first, so a short timeout ends in "timed out" — which proves nothing: a
  listener that is busy or firewalled times out the same way. ``port_state`` therefore never reads a
  timeout as "free". It asks the operating system directly (an exclusive local bind) and otherwise needs a
  definite refusal; anything else is ``unknown`` and callers treat that as "in use".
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


def _family(host: str) -> socket.AddressFamily:
    return socket.AF_INET6 if ":" in host else socket.AF_INET


def _can_bind(host: str, port: int) -> bool:
    """True when this process could bind ``host:port`` exclusively right now — nothing else holds it. The
    socket is closed again at once and never listens. ``SO_EXCLUSIVEADDRUSE`` on Windows (a plain bind there
    can succeed next to another socket); on POSIX a bind without ``SO_REUSEADDR`` is already exclusive."""
    try:
        s = socket.socket(_family(host), socket.SOCK_STREAM)
    except OSError:
        return False
    try:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            s.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        s.bind((host, port))
        return True
    except OSError:
        return False  # in use, lingering, not permitted, not a local address: no proof that it is free
    finally:
        s.close()


def port_state(host: str, port: int, timeout: float = 3.0) -> tuple[str, str]:
    """``("free" | "listening" | "unknown", why)`` for the local address a gateway configured with ``host``
    and ``port`` would use.

    * ``free``: an exclusive bind of that address succeeded, or a connection to it was definitely refused.
    * ``listening``: something completed a TCP handshake there.
    * ``unknown``: the bind failed and the connection neither succeeded nor was refused (it timed out, or
      failed some other way). This is not evidence that the port is free; callers stay conservative.
    """
    bind_host = host.strip().strip("[]") or "0.0.0.0"
    if bind_host == "localhost":
        bind_host = "127.0.0.1"
    if _can_bind(bind_host, port):
        return "free", "an exclusive local bind succeeded"
    dest = client_host(host).strip("[]")
    try:
        with socket.create_connection((dest, port), timeout=timeout):
            return "listening", "a TCP connection was accepted"
    except ConnectionRefusedError:
        return "free", "the connection was refused"
    except OSError as e:
        return "unknown", f"the address could not be bound and a connection to it failed without a refusal ({type(e).__name__}: {e})"
