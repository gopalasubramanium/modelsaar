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
    """A socket that owns a port but does not accept connections (bound, not listening)."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    return s, s.getsockname()[1]


def test_neither_a_timeout_nor_a_refusal_proves_the_port_free(monkeypatch, capsys):
    """The protection for offline probing and live evaluation. While another socket holds the configured
    address, no failed connection is read as "free": a timeout proves nothing, and a refusal does not
    either (Windows and macOS refuse connections to a listener whose accept queue is full)."""
    holder, port = _held_without_accepting()
    try:

        def refused(*a, **k):
            raise ConnectionRefusedError(111, "Connection refused")

        def timed_out(*a, **k):
            raise TimeoutError("timed out")

        def unreachable(*a, **k):
            raise OSError(101, "Network is unreachable")

        for failure in (refused, timed_out, unreachable):
            monkeypatch.setattr(socket, "create_connection", failure)
            state, why = localaddr.port_state("127.0.0.1", port)
            assert state == "unknown" and "another socket holds the address" in why, (failure.__name__, state, why)
            assert cli._gateway_listening(_cfg("127.0.0.1", port)) == "other", "kept conservative"
            assert "could not establish" in capsys.readouterr().err
    finally:
        holder.close()
    monkeypatch.undo()
    assert localaddr.port_state("127.0.0.1", port)[0] == "free", "released: an exclusive bind answers at once"


def test_a_listener_with_a_full_accept_queue_is_not_mistaken_for_a_free_port(monkeypatch):
    """Found on Windows: a listener that is not accepting fast enough refuses new connections (macOS does
    the same; Linux lets them time out). The first check after the queue filled reported the port as free."""
    monkeypatch.setattr(localaddr, "CONNECT_TIMEOUT_S", 0.4)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    parked: list[socket.socket] = []
    try:
        assert localaddr.port_state("127.0.0.1", port)[0] == "listening"
        for _ in range(24):  # fill the accept queue: nobody calls accept()
            c = socket.socket()
            c.settimeout(0.2)
            try:
                c.connect(("127.0.0.1", port))
                parked.append(c)
            except OSError:
                c.close()
                break
        for _ in range(3):
            state, _why = localaddr.port_state("127.0.0.1", port)
            assert state in ("listening", "unknown"), state
            assert cli._gateway_listening(_cfg("127.0.0.1", port)) == "other"
    finally:
        for c in parked:
            c.close()
        srv.close()


def test_a_port_is_free_again_right_after_its_gateway_stopped(fake):
    """The exclusive bind is refused for a while after a server stops, while its connections finish closing.
    On Linux that case is told apart from a live listener; elsewhere the answer may stay conservative for
    up to a minute, never wrong in the unsafe direction."""
    g = build_gateway(f"http://127.0.0.1:{fake.port}")
    cfg = _cfg("127.0.0.1", int(g.url.rsplit(":", 1)[1]))
    try:
        assert g.client.get("/v1/models").status_code == 200
        assert cli._gateway_listening(cfg) == "gateway"
    finally:
        g.gw.stop()
    after = cli._gateway_listening(cfg)
    assert after is None if sys.platform.startswith("linux") else after in (None, "other"), after


def test_an_unverifiable_port_blocks_offline_probing_unless_the_operator_accepts_it(fake, tmp_path):
    """End to end through the CLI: another socket holds the configured port without answering. `modelsaar
    probe` refuses to run inference next to a gateway it cannot rule out, and says how to proceed."""
    home = tmp_path / "home"
    env = {**__import__("os").environ, "MODELSAAR_HOME": str(home)}
    run = lambda *a: subprocess.run([sys.executable, "-m", "modelsaar.cli", *a], capture_output=True, text=True, env=env, check=False)  # noqa: E731
    holder, port = _held_without_accepting()
    try:
        assert run("init", "--endpoint", f"http://127.0.0.1:{fake.port}", "--type", "ollama", "--port", str(port)).returncode == 0
        n = len(fake.requests)
        r = run("probe", "ollama/big:27b", "--which", "json_schema")
        assert r.returncode != 0 and "could not establish" in r.stderr and "--allow-concurrent" in r.stderr, r.stdout + r.stderr
        assert len(fake.requests) == n, "nothing was sent to the backend"
        r = run("probe", "ollama/big:27b", "--which", "json_schema", "--allow-concurrent")
        assert r.returncode == 0 and len(fake.requests) > n, r.stdout + r.stderr
    finally:
        holder.close()
    r = run("probe", "ollama/big:27b", "--which", "json_schema")
    assert r.returncode == 0, "with the port free again the command runs without any flag: " + r.stdout + r.stderr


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


# --------------------------------------------------------------------------- #
# A coarse clock (Windows: 15.6 ms per tick), reproduced on every system
# --------------------------------------------------------------------------- #
@pytest.fixture
def coarse_clock(monkeypatch):
    """Give this process the monotonic clock of a Windows host: it advances in steps of 15.625 ms, and an
    event loop created now treats a timer as due one step early (that is what asyncio does with the
    clock's resolution). With it, a timeout that ends a wait at a deadline fires while ``time.monotonic()``
    still reads slightly less than the deadline — the condition behind the Windows-only failures."""
    import math
    import types

    from modelsaar import clock

    tick, real, real_info = 0.015625, time.monotonic, time.get_clock_info

    def info(name):
        i = real_info(name)
        return types.SimpleNamespace(resolution=tick, implementation=i.implementation, monotonic=i.monotonic, adjustable=i.adjustable) if name == "monotonic" else i

    monkeypatch.setattr(time, "monotonic", lambda: math.floor(real() / tick) * tick)
    monkeypatch.setattr(time, "get_clock_info", info)
    monkeypatch.setattr(clock, "TICK", tick)
    return tick


def test_the_last_tick_before_a_deadline_counts_as_the_deadline(coarse_clock):
    from modelsaar import clock

    now = time.monotonic()
    assert clock.expired(None) is False and clock.expired(now + 1.0) is False and clock.time_left(now + 1.0) > 0.9
    assert clock.expired(now) and clock.expired(now - 1.0) and clock.time_left(now - 1.0) == 0.0
    assert clock.expired(now + coarse_clock / 2), "a timer for this deadline is already due on this clock"
    assert clock.time_left(now + coarse_clock / 2) == 0.0


def test_nothing_is_dispatched_in_the_last_tick_of_an_ensemble_deadline(coarse_clock, fake):
    """Found on Windows: after the first candidate was cut at the deadline the clock still read a few
    milliseconds less than it, so the second candidate was dispatched too — only to be cut at once, leaving
    a second uncertain slot hold. The rest must be skipped, never dispatched."""
    import test_free_text_ensemble as ens

    for _ in range(4):  # the race needs the cut to land inside a tick; four runs cover the tick's phases
        ens.test_the_deadline_is_wall_clock_a_slow_call_is_cut_and_its_slot_is_accounted(fake)
        for m in ens.LOCAL:
            fake.models[m].behaviour = "ok"


def test_a_wait_budget_or_deadline_that_ends_in_admission_is_reported_as_itself(coarse_clock):
    """Found on Windows: a wait that ended at the request's own budget or deadline was reported as the
    pool's queue timeout, because the clock had not reached the bound yet when the code looked."""
    import test_load_aware_routing as lar

    for case in (lar.test_wait_budget_bounds_the_queue_wait_exactly, lar.test_wait_budget_moves_to_a_free_comparable_deployment_when_it_runs_out):
        a = lar.FakeBackend([lar.FakeModel("alpha:8b", ["completion", "tools"], 8192, parameter_size="8B", loaded=True)])
        b = lar.FakeBackend([lar.FakeModel("beta:8b", ["completion", "tools"], 8192, parameter_size="8B", loaded=True)])
        a.start()
        b.start()
        try:
            case((a, b))
        finally:
            a.stop()
            b.stop()


def test_a_hosted_tools_deadline_that_ends_in_admission_is_an_incomplete_response(coarse_clock, fake):
    """Found on Windows: the same clock race turned the documented ``incomplete`` response into a 503."""
    import test_hosted_tools as ht

    for _ in range(3):
        api, mcp = ht.ToolApi(), ht.McpServer()
        api.start()
        mcp.start()
        try:
            ht.test_deadline_covers_the_admission_wait_and_dispatches_nothing(fake, api, mcp)
        finally:
            api.stop()
            mcp.stop()
