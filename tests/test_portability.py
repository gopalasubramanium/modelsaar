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


def test_a_free_port_is_recognised_without_waiting_for_a_refusal():
    """A refused connection to a closed loopback port is immediate on Linux and macOS and takes about two
    seconds on Windows. Asking the OS for an exclusive bind answers at once everywhere."""
    port = free_port()
    t0 = time.monotonic()
    assert localaddr.port_state("127.0.0.1", port)[0] == "free"
    assert localaddr.port_state("0.0.0.0", port)[0] == "free"
    assert cli._gateway_listening(_cfg("127.0.0.1", port)) is None
    assert time.monotonic() - t0 < 1.5
    s = socket.socket()  # the check itself left nothing bound
    s.bind(("127.0.0.1", port))
    s.close()


def _held_without_accepting():
    """A socket that owns a port but does not accept connections yet (bound, not listening)."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    return s, s.getsockname()[1]


def test_a_definite_refusal_means_free_but_a_timeout_never_does(monkeypatch, capsys):
    """The protection for offline probing and live evaluation: "the connection timed out" is not proof that
    the configured port is free (a busy or filtered listener times out too). Only a successful exclusive
    bind or a definite refusal counts; anything else is treated as in use."""
    holder, port = _held_without_accepting()
    try:
        real = socket.create_connection

        def refused(*a, **k):
            raise ConnectionRefusedError(111, "Connection refused")

        def timed_out(*a, **k):
            raise TimeoutError("timed out")

        def unreachable(*a, **k):
            raise OSError(101, "Network is unreachable")

        monkeypatch.setattr(socket, "create_connection", refused)
        assert localaddr.port_state("127.0.0.1", port) == ("free", "the connection was refused")
        assert cli._gateway_listening(_cfg("127.0.0.1", port)) is None
        for ambiguous in (timed_out, unreachable):
            monkeypatch.setattr(socket, "create_connection", ambiguous)
            state, why = localaddr.port_state("127.0.0.1", port)
            assert state == "unknown" and "without a refusal" in why
            assert cli._gateway_listening(_cfg("127.0.0.1", port)) == "other", "kept conservative"
            assert "could not establish" in capsys.readouterr().err
        monkeypatch.setattr(socket, "create_connection", real)
    finally:
        holder.close()


def test_an_ambiguous_port_blocks_offline_probing_unless_the_operator_accepts_it(fake, tmp_path, monkeypatch):
    """End to end through the CLI: with the port's state unknown, `modelsaar probe` refuses to run inference
    next to a gateway it cannot rule out, and says how to proceed."""
    home = tmp_path / "home"
    env = {**__import__("os").environ, "MODELSAAR_HOME": str(home)}
    run = lambda *a: subprocess.run([sys.executable, "-m", "modelsaar.cli", *a], capture_output=True, text=True, env=env, check=False)  # noqa: E731
    holder, port = _held_without_accepting()
    try:
        assert run("init", "--endpoint", f"http://127.0.0.1:{fake.port}", "--type", "ollama", "--port", str(port)).returncode == 0
        n = len(fake.requests)
        state = localaddr.port_state("127.0.0.1", port)[0]
        r = run("probe", "ollama/big:27b", "--which", "json_schema")
        if state == "free":
            # Linux and macOS refuse a connection to a bound, non-listening socket outright: definite.
            assert r.returncode == 0, r.stdout + r.stderr
        else:
            assert r.returncode != 0 and "--allow-concurrent" in r.stderr and len(fake.requests) == n, r.stdout + r.stderr
            assert run("probe", "ollama/big:27b", "--which", "json_schema", "--allow-concurrent").returncode == 0
    finally:
        holder.close()


def test_identity_check_keeps_a_connect_timeout_as_a_collision(monkeypatch):
    def connect_timeout(*a, **k):
        raise httpx.ConnectTimeout("timed out")

    def refused(*a, **k):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "get", connect_timeout)
    assert cli.gateway_identity("http://127.0.0.1:9")[0] == "other"
    monkeypatch.setattr(httpx, "get", refused)
    assert cli.gateway_identity("http://127.0.0.1:9")[0] == "none"


def test_a_listener_that_is_not_a_gateway_is_still_a_collision():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(16)  # room for every connection this test makes: a full backlog refuses on some systems
    try:
        port = s.getsockname()[1]
        assert localaddr.port_state("127.0.0.1", port)[0] == "listening"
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
