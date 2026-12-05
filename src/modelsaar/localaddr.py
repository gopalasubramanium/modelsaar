"""How a program on this machine reaches the gateway it is configured next to, and whether its port is free.

``server.host`` is a *bind* address. Used as a *destination* it behaves differently per operating system,
and so does a closed or busy port. Both are handled here instead of at each call site:

* A wildcard bind (``0.0.0.0``, ``::``) is not a destination. Linux and macOS happen to route it to the
  local machine; Windows refuses it. Local clients use loopback of the same family.
* "Is the port free?" cannot be answered by trying to connect. A connection that **times out** proves
  nothing (Windows takes about two seconds to refuse a closed loopback port; a filtered or stalled
  listener times out everywhere). A connection that is **refused** proves nothing either: Windows and
  macOS refuse connections to a listener whose accept queue is full, so a busy gateway can look exactly
  like no gateway. ``port_state`` therefore asks the operating system the direct question — can this
  address be bound exclusively right now? — and reports ``free`` only on that evidence. Everything else
  is ``listening`` or ``unknown``, and callers treat ``unknown`` as "in use".
"""

from __future__ import annotations

import socket
import sys

from .config import Config

_WILDCARD = {"0.0.0.0": "127.0.0.1", "": "127.0.0.1", "::": "::1", "[::]": "::1"}


def client_host(host: str) -> str:
    """The destination a local client uses for a server bound to ``host``."""
    return _WILDCARD.get(host.strip(), host.strip())


def local_url(cfg: Config) -> str:
    """Base URL of this configuration's gateway as seen from this machine (no trailing slash)."""
    host = client_host(cfg.server.host).strip("[]")
    return f"http://[{host}]:{cfg.server.port}" if ":" in host else f"http://{host}:{cfg.server.port}"


# How long a connection attempt may take before it counts as unanswered.
CONNECT_TIMEOUT_S = 3.0


def _family(host: str) -> socket.AddressFamily:
    return socket.AF_INET6 if ":" in host else socket.AF_INET


def _can_bind(host: str, port: int, over_closing: bool = False) -> bool:
    """True when this process could bind ``host:port`` right now. The socket is closed again at once and
    never listens.

    Default: an exclusive bind — it fails if any other socket holds the address. ``SO_EXCLUSIVEADDRUSE`` on
    Windows (a plain bind there can succeed next to another socket); on POSIX a bind without
    ``SO_REUSEADDR`` is already exclusive, and is also refused while connections of a server that just
    stopped are still closing (TIME_WAIT).

    ``over_closing`` (Linux only): bind with ``SO_REUSEADDR``. On Linux that ignores closing connections
    but still fails while another socket listens on the address or holds it without the same option. The
    option means something else on macOS/BSD (it would bind next to a wildcard listener) and on Windows
    (it would bind next to anything), so it is never used there."""
    try:
        s = socket.socket(_family(host), socket.SOCK_STREAM)
    except OSError:
        return False
    try:
        if over_closing:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        else:
            exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if exclusive is not None:
                s.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        s.bind((host, port))
        return True
    except OSError:
        return False  # in use, lingering, not permitted, not a local address: no proof that it is free
    finally:
        s.close()


def port_state(host: str, port: int, timeout: float | None = None) -> tuple[str, str]:
    """``("free" | "listening" | "unknown", why)`` for the local address a gateway configured with ``host``
    and ``port`` would use.

    * ``free``: the address can be bound exclusively — nothing holds it. (On Linux also: the only thing in
      the way is closing connections of a server that has stopped, and a connection is refused.)
    * ``listening``: something completed a TCP handshake there.
    * ``unknown``: another socket holds the address and it is not established that nothing is serving on
      it — the connection timed out, failed some other way, or was refused (a listener with a full accept
      queue refuses on Windows and macOS). Never evidence that the port is free; callers stay conservative.
    """
    bind_host = host.strip().strip("[]") or "0.0.0.0"
    if bind_host == "localhost":
        bind_host = "127.0.0.1"
    if _can_bind(bind_host, port):
        return "free", "an exclusive local bind succeeded"
    dest = client_host(host).strip("[]")
    try:
        with socket.create_connection((dest, port), timeout=CONNECT_TIMEOUT_S if timeout is None else timeout):
            return "listening", "a TCP connection was accepted"
    except ConnectionRefusedError:
        if sys.platform.startswith("linux") and _can_bind(bind_host, port, over_closing=True):
            return "free", "the connection was refused and only closing connections of a stopped server still hold the address"
        return "unknown", (
            "another socket holds the address and refused the connection: a listener whose accept queue is full, a socket "
            "that is bound but not accepting, or a server stopped moments ago whose connections are still closing"
        )
    except OSError as e:
        return "unknown", f"another socket holds the address and a connection to it failed without an answer ({type(e).__name__}: {e})"
