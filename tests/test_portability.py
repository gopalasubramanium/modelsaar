"""Behaviour that differs between Linux, macOS and Windows, pinned so it cannot regress on any of them.

Each test states the difference it guards. They run on every OS in CI (the ``test`` and ``os-unit`` jobs);
where a difference cannot be produced on the OS running the test it is simulated at the system boundary
(the socket call, the output stream's encoding), never by pretending to be another OS.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import time

import httpx
import pytest
from conftest import build_gateway

from modelsaar import cli, localaddr
from modelsaar.config import BackendConfig, Config
from modelsaar.routing.admission import AdmissionRejected
from modelsaar.runtime import free_port


def _cfg(host: str, port: int) -> Config:
    cfg = Config(backends=(BackendConfig(id="o", type="ollama", base_url="http://127.0.0.1:11434"),), security={"allow_lan": True})
    return cfg.model_copy(update={"server": cfg.server.model_copy(update={"host": host, "port": port})})


def test_a_wildcard_bind_address_is_never_used_as_a_destination():
    """Linux and macOS route 0.0.0.0 to the local machine; Windows refuses it as a destination."""
    assert localaddr.client_host("0.0.0.0") == "127.0.0.1" and localaddr.client_host("::") == "::1"
    assert localaddr.client_host("192.168.1.20") == "192.168.1.20" and localaddr.client_host("localhost") == "localhost"
    assert localaddr.local_url(_cfg("0.0.0.0", 8484)) == "http://127.0.0.1:8484"
    assert localaddr.local_url(_cfg("::", 8484)) == "http://[::1]:8484"
    assert localaddr.local_url(_cfg("127.0.0.1", 9000)) == "http://127.0.0.1:9000"


def test_cli_reaches_a_gateway_bound_to_all_interfaces_over_loopback(fake):
    g = build_gateway(f"http://127.0.0.1:{fake.port}")
    try:
        port = int(g.url.rsplit(":", 1)[1])
        lan = _cfg("0.0.0.0", port)  # what an operator with LAN exposure has in config.yaml
        assert cli._gateway_listening(lan) == "gateway"
        assert cli.gateway_identity(localaddr.local_url(lan))[0] == "modelsaar"
    finally:
        g.gw.stop()


def test_a_closed_port_is_free_whether_the_connection_is_refused_or_only_times_out(monkeypatch):
    """A refused connection to a closed loopback port is immediate on Linux and macOS; on Windows the
    stack retries for about two seconds, so a short timeout reports a timeout instead. Neither is a listener:
    `modelsaar probe` and `modelsaar evaluate` must not refuse to run because of it."""
    port = free_port()
    assert localaddr.port_listening("127.0.0.1", port) is False
    assert cli._gateway_listening(_cfg("127.0.0.1", port)) is None

    def times_out(*a, **k):
        raise TimeoutError("timed out")

    monkeypatch.setattr(socket, "create_connection", times_out)
    assert localaddr.port_listening("127.0.0.1", port) is False
    assert cli._gateway_listening(_cfg("127.0.0.1", port)) is None

    def connect_timeout(*a, **k):
        raise httpx.ConnectTimeout("timed out")

    monkeypatch.setattr(httpx, "get", connect_timeout)
    assert cli.gateway_identity(f"http://127.0.0.1:{port}")[0] == "none"


def test_a_listener_that_is_not_a_gateway_is_still_a_collision():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    try:
        port = s.getsockname()[1]
        assert localaddr.port_listening("127.0.0.1", port) is True
        assert cli._gateway_listening(_cfg("127.0.0.1", port)) == "other"  # accepts TCP, never answers HTTP
    finally:
        s.close()


@pytest.mark.parametrize("encoding", ["ascii", "cp1252", "cp437"])
def test_printing_never_ends_a_command_on_a_narrow_console_code_page(encoding):
    """Model output is arbitrary text. A Windows console or pipe (cp1252, cp437) and an ASCII POSIX locale
    cannot represent all of it; the command prints a replacement character instead of crashing."""
    code = "from modelsaar.cli import _tolerant_output; _tolerant_output(); print('ok \\u2713 \\u65e5\\u672c'); import sys; print('err \\u2713', file=sys.stderr)"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, env={**__import__("os").environ, "PYTHONIOENCODING": encoding}, check=False)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == b"ok ? ??" and r.stderr.strip() == b"err ?"


def test_utf8_output_is_left_untouched():
    code = "from modelsaar.cli import _tolerant_output; _tolerant_output(); print('ok \\u2713')"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"}, check=False)
    assert r.returncode == 0 and r.stdout.strip() == "ok ✓".encode()


def test_admission_says_itself_which_bound_ended_the_wait(fake):
    """Whether a request ran out of its own deadline or out of the pool's queue timeout must not be decided
    by re-reading the clock afterwards: an event-loop timer may fire up to one clock tick (about 16 ms on
    Windows) before ``time.monotonic()`` reaches the deadline, and the request was then reported as an
    ordinary queue timeout (503) instead of its deadline."""
    g = build_gateway(f"http://127.0.0.1:{fake.port}")  # pool: 2 slots, queue timeout 2 s
    try:
        adm, dep = g.gw.router.admission, g.gw.router.registry.get("ollama/small:1b")

        async def scenario():
            held = [await adm.acquire(dep), await adm.acquire(dep)]
            try:
                out = {}
                for name, kw in (("deadline", {"deadline": time.monotonic() + 0.15}), ("queue", {"timeout": 0.15}), ("queue-first", {"timeout": 0.1, "deadline": time.monotonic() + 5})):
                    try:
                        await adm.acquire(dep, **kw)
                    except AdmissionRejected as e:
                        out[name] = e.deadline
                return out
            finally:
                for h in held:
                    await h.release()

        assert g.gw.run(scenario()) == {"deadline": True, "queue": False, "queue-first": False}
        assert all(v["active"] == 0 and v["waiting"] == 0 for v in adm.stats().values())
    finally:
        g.gw.stop()
