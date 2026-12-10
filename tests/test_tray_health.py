"""WO 5.6: the tray companion's gateway health, model layer tested headlessly (docs/tray.md section 6).

Every test uses a fake transport, or httpx's ``MockTransport`` for the real transport class: nothing connects to
any host. Environment variables that locate configuration (``HOME``, ``USERPROFILE``, ``APPDATA``,
``XDG_CONFIG_HOME``, ``MODELSAAR_HOME``, ``MODELSAAR_CONFIG``) point under ``tmp_path`` in every test, and the only
key is a synthetic one written there. The GUI smoke test runs only where the optional ``tray`` extra is installed;
running the tray on a desktop is NOT RUN.
"""

from __future__ import annotations

import ipaddress
import os
import sys
import types
from urllib.parse import urlsplit

import httpx
import pytest

import modelsaar.tray as tray
from modelsaar.tray import health as h
from modelsaar.tray.transport import LoopbackTransport, NotLoopback, loopback_base

SYNTHETIC_KEY = "msa_" + "s" * 40  # a synthetic admin key, shaped like a real one so redaction would catch it


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(home))
    monkeypatch.setenv("APPDATA", str(home / "AppData"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("MODELSAAR_HOME", str(home / ".modelsaar"))
    monkeypatch.delenv("MODELSAAR_CONFIG", raising=False)
    return home


def dep(id_: str, healthy: bool = True, role: str = "generative", enabled: bool = True) -> dict:
    return {"id": id_, "role": role, "enabled": enabled, "state": {"healthy": healthy, "loaded": True}}


def status(deployments=None, ready=True, refresh_error=None, version="1.2.0") -> dict:
    return {
        "version": version, "ready": ready, "last_refresh_error": refresh_error, "uptime_s": 1.0,
        "deployments": [dep("ollama/a:1b"), dep("ollama/b:8b")] if deployments is None else deployments,
    }


class FakeTransport:
    """Scripted responses: each item is ``(http_status, payload)`` or an exception to raise."""

    def __init__(self, *script) -> None:
        self.script = list(script)
        self.calls = 0

    def get_status(self):
        self.calls += 1
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


# --------------------------------------------------------------------------- #
# State mapping
# --------------------------------------------------------------------------- #
def test_tray_healthy():
    got = h.classify(200, status())
    assert got.state == h.HEALTHY and got.reasons == () and not got.failed
    assert (got.generative_healthy, got.generative_total, got.version) == (2, 2, "1.2.0")
    assert got.tooltip() == "ModelSaar: healthy · v1.2.0 · 2/2 generative healthy"


@pytest.mark.parametrize(
    "payload, reason",
    [
        (status([dep("ollama/a:1b"), dep("ollama/b:8b", healthy=False)]), "1 of 2 generative deployments are unhealthy"),
        (status(refresh_error="backend timed out"), "last discovery refresh reported: backend timed out"),
    ],
    ids=["one_unhealthy", "refresh_error"],
)
def test_tray_degraded(payload, reason):
    got = h.classify(200, payload)
    assert got.state == h.DEGRADED and not got.failed
    assert got.reasons[0] == reason and reason in got.tooltip()


@pytest.mark.parametrize(
    "code, payload, reason",
    [
        (200, status(ready=False), "the gateway has not finished its first discovery"),
        (200, status([dep("ollama/a:1b", healthy=False)]), "no generative deployment is healthy"),
        (200, status([dep("embed/e", role="embedding"), dep("ollama/off", enabled=False)]),
         "no generative deployment is configured or discovered"),
        (500, {"error": "boom"}, "the status request returned HTTP 500"),
        (200, {"unexpected": True}, "the status response was not in the expected form"),
        (200, None, "the status response was not in the expected form"),
    ],
    ids=["not_ready", "none_healthy", "no_generative", "http_500", "malformed", "not_json"],
)
def test_tray_down(code, payload, reason):
    got = h.classify(code, payload)
    assert got.state == h.DOWN and got.failed
    assert reason in got.reasons


def test_tray_down_when_unreachable():
    poller = h.Poller(FakeTransport(h.Unreachable("http://127.0.0.1:8484 (ConnectError)")))
    got = poller.poll()
    assert got.state == h.DOWN and got.reasons == ("gateway not reachable: http://127.0.0.1:8484 (ConnectError)",)
    assert got.remedy == "start it with `modelsaar serve`"


@pytest.mark.parametrize("code", [401, 403])
def test_tray_auth_failure(code):
    got = h.classify(code, {"error": {"message": "invalid admin key"}})
    assert got.state == h.AUTH_FAILURE and got.failed
    assert got.remedy == h.AUTH_REMEDY and f"HTTP {code}" in got.reasons[0]
    assert got.tooltip().startswith("ModelSaar: admin key refused")


def test_tray_auth_failure_without_a_key_makes_no_request():
    poller = h.Poller(None)
    got = poller.poll()
    assert got is h.NO_KEY and got.state == h.AUTH_FAILURE and got.failed
    assert "missing or empty" in got.reasons[0]


# --------------------------------------------------------------------------- #
# Poll state machine and backoff
# --------------------------------------------------------------------------- #
def test_tray_backoff_doubles_to_the_cap_and_resets_on_success():
    down = h.Unreachable("refused")
    t = FakeTransport(down, down, (401, None), down, down, down, (200, status()), down, (200, status(refresh_error="x")))
    poller = h.Poller(t)
    assert poller.health.state == h.CHECKING and poller.interval == h.BASE_INTERVAL_S
    seen = []
    for _ in range(9):
        got = poller.poll()
        seen.append((got.state, poller.interval, poller.failures))
    assert seen == [
        (h.DOWN, 10.0, 1), (h.DOWN, 20.0, 2), (h.AUTH_FAILURE, 40.0, 3), (h.DOWN, 60.0, 4), (h.DOWN, 60.0, 5),
        (h.DOWN, 60.0, 6), (h.HEALTHY, 5.0, 0), (h.DOWN, 10.0, 1), (h.DEGRADED, 5.0, 0),
    ]
    assert t.calls == 9 and t.script == []
    assert poller.history[-3:] == [h.HEALTHY, h.DOWN, h.DEGRADED]


def test_tray_backoff_for_a_missing_key_too():
    poller = h.Poller(None)
    assert [(poller.poll(), poller.interval)[1] for _ in range(5)] == [10.0, 20.0, 40.0, 60.0, 60.0]


# --------------------------------------------------------------------------- #
# Tooltip safety and menu enablement
# --------------------------------------------------------------------------- #
def test_tray_tooltip_scrubs_urls_and_key_like_text_and_stays_short():
    leak = f"GET http://user:pw@10.1.2.3:11434/api/tags?key=QUERYSECRET failed; Authorization: Bearer {SYNTHETIC_KEY}"
    got = h.classify(200, status(refresh_error=leak + " " + "x" * 400))
    text = got.tooltip() + " ".join(got.reasons)
    for secret in ("user:pw", "QUERYSECRET", SYNTHETIC_KEY, "\n"):
        assert secret not in text
    assert "[credentials not shown]@10.1.2.3:11434" in got.reasons[0]
    assert len(got.tooltip()) <= h.TOOLTIP_MAX and got.tooltip().endswith("…")


def test_tray_version_is_shown_only_when_plain():
    assert h.classify(200, status(version="1.2.0")).version == "1.2.0"
    assert h.classify(200, status(version="1.2 <script>")).version is None
    assert "v" + "9" * 40 not in h.classify(200, status(version="9" * 40)).tooltip()


@pytest.mark.parametrize("state", [h.HEALTHY, h.DEGRADED, h.DOWN, h.AUTH_FAILURE, h.CHECKING])
def test_tray_menu_actions(state):
    health = h.Health(state)
    assert h.menu_actions(health, True) == {"open_console": True, "open_status": True, "quit": True}
    assert h.menu_actions(health, False) == {"open_console": False, "open_status": False, "quit": True}


@pytest.mark.parametrize(
    "health, remedy",
    [
        (h.classify(401, None), h.AUTH_REMEDY),
        (h.classify(403, None), h.AUTH_REMEDY),
        (h.NO_KEY, "run `modelsaar keys rotate --admin` or `modelsaar init`"),
        (h.unreachable("http://127.0.0.1:8484 (ConnectError)"), "start it with `modelsaar serve`"),
        (h.unreachable("z" * 500), "start it with `modelsaar serve`"),
    ],
    ids=["auth_401", "auth_403", "missing_key", "unreachable", "unreachable_long_reason"],
)
def test_tray_tooltip_shows_the_remedy_whole_within_the_limit(health, remedy):
    text = health.tooltip()
    assert health.remedy == remedy
    assert text.endswith(" · " + remedy) and len(text) <= h.TOOLTIP_MAX
    assert text.startswith(f"ModelSaar: {h.LABELS[health.state]} · ")
    assert health.reasons[0][:20] in text  # the reason is kept, shortened if it must be


# --------------------------------------------------------------------------- #
# The real transport: loopback only, no proxy, key only in the header (httpx MockTransport; no connection)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "url, base",
    [
        ("http://127.0.0.1:8484", "http://127.0.0.1:8484"),
        ("http://127.0.0.2:9", "http://127.0.0.2:9"),
        ("http://[::1]:8484", "http://[::1]:8484"),
        ("http://127.0.0.1", "http://127.0.0.1"),
        ("http://localhost:8484", "http://127.0.0.1:8484"),  # the one name: rewritten to a literal, never resolved
        ("http://LocalHost:8484", "http://127.0.0.1:8484"),
    ],
)
def test_tray_transport_accepts_loopback_as_a_numeric_literal(url, base):
    got = loopback_base(url + "/ignored?x=1")
    assert got == base
    assert ipaddress.ip_address(urlsplit(got).hostname).is_loopback  # a literal address, not a name


def test_tray_transport_never_hands_a_name_to_the_client():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=status())

    t = LoopbackTransport("http://localhost:8484", SYNTHETIC_KEY, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert t.base_url == "http://127.0.0.1:8484"
    t.get_status()
    (req,) = seen
    assert str(req.url) == "http://127.0.0.1:8484/admin/status"
    ipaddress.ip_address(req.url.host)  # raises if the client was given a name


@pytest.mark.parametrize(
    "url", ["http://192.168.1.20:8484", "http://10.0.0.9:8000", "http://example.com:8484", "http://0.0.0.0:8484",
            "https://127.0.0.1:8484", "http://[fe80::1]:8484", "http://localhost.example.com:8484",
            "http://localhost.:8484", "http://ip6-localhost:8484"],
)
def test_tray_transport_refuses_anything_but_loopback(url):
    with pytest.raises(NotLoopback, match="not loopback"):
        loopback_base(url)
    with pytest.raises(NotLoopback):
        LoopbackTransport(url, SYNTHETIC_KEY, client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))))


def test_tray_transport_sends_the_key_only_in_the_header_to_admin_status():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=status())

    t = LoopbackTransport("http://127.0.0.1:8484", SYNTHETIC_KEY, client=httpx.Client(transport=httpx.MockTransport(handler)))
    code, payload = t.get_status()
    assert code == 200 and h.classify(code, payload).state == h.HEALTHY
    (req,) = seen
    assert req.method == "GET" and str(req.url) == "http://127.0.0.1:8484/admin/status"
    assert req.headers["authorization"] == f"Bearer {SYNTHETIC_KEY}"
    assert SYNTHETIC_KEY not in repr(t) and "<hidden>" in repr(t)


def test_tray_transport_maps_errors():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    t = LoopbackTransport("http://127.0.0.1:8484", SYNTHETIC_KEY, client=httpx.Client(transport=httpx.MockTransport(refuse)))
    with pytest.raises(h.Unreachable, match=r"127\.0\.0\.1:8484 \(ConnectError\)"):
        t.get_status()
    poller = h.Poller(t)
    assert poller.poll().state == h.DOWN and SYNTHETIC_KEY not in poller.health.tooltip()
    bad = LoopbackTransport("http://127.0.0.1:8484", SYNTHETIC_KEY,
                            client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>"))))
    assert h.classify(*bad.get_status()).state == h.DOWN


def test_tray_transport_default_client_ignores_proxies_and_redirects(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.invalid:3128")
    t = LoopbackTransport("http://127.0.0.1:8484", SYNTHETIC_KEY)
    try:
        assert t._client._trust_env is False and t._client.follow_redirects is False
        assert t._client.timeout.connect == 3.0
    finally:
        t.close()


# --------------------------------------------------------------------------- #
# The entry point (in process; the extra's presence is simulated, the GUI is never reached)
# --------------------------------------------------------------------------- #
def _run_main(capsys, argv):
    with pytest.raises(SystemExit) as e:
        tray.main(argv)
    return e.value.code, capsys.readouterr().err


def test_tray_main_without_the_extra_keeps_its_remedy(monkeypatch, capsys):
    monkeypatch.setattr(tray, "missing_extra", lambda: ["pystray"])
    code, err = _run_main(capsys, [])
    assert code == 2 and "pip install 'modelsaar[tray]'" in err and "missing: pystray" in err


def test_tray_main_refuses_a_missing_config(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(tray, "missing_extra", lambda: [])
    code, err = _run_main(capsys, ["--config", str(tmp_path / "nope.yaml")])
    assert code == 2 and "config not found" in err


def test_tray_main_refuses_a_non_loopback_gateway_before_any_gui_or_network(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(tray, "missing_extra", lambda: [])
    cfg = tmp_path / "config.yaml"
    cfg.write_text("server: {host: 192.168.1.20, port: 8484}\nsecurity: {allow_lan: true}\n")

    def no_client(*a, **k):
        raise AssertionError("no HTTP client may be created")

    monkeypatch.setattr(httpx, "Client", no_client)
    code, err = _run_main(capsys, ["--config", str(cfg)])
    assert code == 2 and "is not loopback" in err and "192.168.1.20" in err


def _config(tmp_path, host="127.0.0.1", key_file="keys/admin_key"):
    cfg = tmp_path / "gw" / "config.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(f"server: {{host: {host}, port: 8484, admin_key_file: {key_file}}}\n")
    return cfg


def test_tray_main_reports_an_unreadable_admin_key_file_by_type_only(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(tray, "missing_extra", lambda: [])
    cfg = _config(tmp_path)
    (cfg.parent / "keys" / "admin_key").mkdir(parents=True)  # a directory where the key file should be
    try:  # what this OS raises for reading a directory: IsADirectoryError on POSIX, PermissionError on Windows
        (cfg.parent / "keys" / "admin_key").read_bytes()
    except OSError as e:
        expected = type(e).__name__
    assert expected == ("PermissionError" if os.name == "nt" else "IsADirectoryError")
    code, err = _run_main(capsys, ["--config", str(cfg)])
    assert code == 2
    assert err.strip() == (f"modelsaar-tray: cannot read the admin key file ({expected}); "
                           "check server.admin_key_file and its permissions")
    assert "Traceback" not in err and str(tmp_path) not in err


def test_tray_main_never_shows_the_error_text_or_the_key(monkeypatch, capsys, tmp_path):
    import modelsaar.config as config

    monkeypatch.setattr(tray, "missing_extra", lambda: [])
    cfg = _config(tmp_path)

    def denied(path):
        assert str(path).startswith(str(tmp_path)), path  # only the configured file under tmp_path is read
        raise PermissionError(13, f"denied, file begins {SYNTHETIC_KEY}", str(path))

    monkeypatch.setattr(config, "read_keys", denied)
    code, err = _run_main(capsys, ["--config", str(cfg)])
    assert code == 2 and "(PermissionError)" in err and err.count("\n") == 1
    assert SYNTHETIC_KEY not in err and "denied" not in err and str(tmp_path) not in err


def test_tray_main_builds_the_transport_on_a_literal_loopback_url(monkeypatch, capsys, tmp_path):
    """The whole entry point with a stand-in GUI adapter: a ``localhost`` gateway reaches the transport, and so the
    HTTP client, only as ``127.0.0.1``. The stand-in never polls, so nothing connects."""
    monkeypatch.setattr(tray, "missing_extra", lambda: [])
    cfg = _config(tmp_path, host="localhost")
    (cfg.parent / "keys").mkdir()
    (cfg.parent / "keys" / "admin_key").write_text(SYNTHETIC_KEY + "\n")
    built = {}

    class StandIn:
        def __init__(self, poller, base):
            built.update(poller=poller, base=base)

        def run(self):
            built["ran"] = True

    monkeypatch.setitem(sys.modules, "modelsaar.tray.gui", types.SimpleNamespace(TrayApp=StandIn))
    monkeypatch.setattr(tray, "gui", sys.modules["modelsaar.tray.gui"], raising=False)
    code, err = _run_main(capsys, ["--config", str(cfg)])
    assert code == 0 and err == "" and built["ran"]
    transport = built["poller"].transport
    assert built["base"] == transport.base_url == "http://127.0.0.1:8484"
    assert SYNTHETIC_KEY not in repr(built["poller"])
    transport.close()


# --------------------------------------------------------------------------- #
# GUI smoke test: only where the optional extra is installed (never installed by this repository's gate)
# --------------------------------------------------------------------------- #
def test_tray_gui_smoke_builds_the_icon_without_running_it():
    pytest.importorskip("pystray", reason="optional extra `tray` not installed: GUI smoke test NOT RUN")
    from modelsaar.tray import gui

    app = gui.TrayApp(h.Poller(FakeTransport((200, status()))), "http://127.0.0.1:8484")
    app.refresh()
    assert app.icon.title == "ModelSaar: healthy · v1.2.0 · 2/2 generative healthy"
