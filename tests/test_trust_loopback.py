"""WO 1.8: `security.trust_loopback` and `modelsaar serve --trust-loopback`: the setting, its refusal rules,
the run-only override, the startup warning, and the admin console keeping the run-only flag.

The request path (WO 1.9) is tested in tests/test_trust_loopback_authentication.py; every test here is about
configuration and startup. Every test name contains ``trust_loopback`` so that ``pytest -k trust_loopback``
selects them all."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import uvicorn
import yaml
from pydantic import ValidationError

from modelsaar import cli
from modelsaar import config as config_mod
from modelsaar.config import (
    BackendConfig,
    Config,
    SecurityConfig,
    example_config,
    generate_key,
    load_config,
    validation_messages,
    with_trust_loopback,
    write_config_atomic,
    write_key_file,
)
from modelsaar.runtime import GatewayThread, free_port

ROOT = Path(__file__).resolve().parents[1]
SECRET = "sk-inline-trust-loopback-secret-0123456789"
CONTAINER_ENV = ("MODELSAAR_IN_CONTAINER", "KUBERNETES_SERVICE_HOST", "container")
HOST_MESSAGE = "security.trust_loopback requires server.host to be exactly 127.0.0.1"
LAN_MESSAGE = "security.trust_loopback cannot be combined with security.allow_lan: true"
CONTAINER_MESSAGE = "security.trust_loopback is refused inside a container"
OLD_LAN_RULE = "server.host is not loopback but security.allow_lan is false"


@pytest.fixture
def no_container(monkeypatch):
    """The detector, injected: no container marker for this process."""
    monkeypatch.setattr(config_mod, "container_signals", lambda: [])


@pytest.fixture
def bare_host(monkeypatch, tmp_path):
    """The real detector on a host with no marker at all: the variables are cleared and the marker files are
    paths under tmp_path that a test may create."""
    for name in CONTAINER_ENV:
        monkeypatch.delenv(name, raising=False)
    files = (tmp_path / "dockerenv", tmp_path / "containerenv")
    monkeypatch.setattr(config_mod, "CONTAINER_FILES", tuple(str(f) for f in files))
    return files


def build(host: str = "127.0.0.1", allow_lan: bool = False, trust_loopback: bool = True) -> Config:
    return Config.model_validate(
        {"server": {"host": host}, "security": {"allow_lan": allow_lan, "trust_loopback": trust_loopback}}
    )


def refusal(host: str = "127.0.0.1", allow_lan: bool = False) -> str:
    with pytest.raises(ValidationError) as e:
        build(host, allow_lan)
    messages = validation_messages(e.value)
    assert len(messages) == 1, messages
    return messages[0]


def write_yaml(path: Path, server: dict, security: dict) -> Path:
    """A config.yaml with an inline backend secret, written last so it sits at the end of pydantic's input."""
    data = {
        "server": server,
        "security": security,
        "backends": [
            {"id": "ollama", "type": "ollama", "base_url": "http://127.0.0.1:11434", "api_key": SECRET}
        ],
    }
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def write_keys(home: Path) -> None:
    write_key_file(home / "keys/api_keys", [generate_key("msk")])
    write_key_file(home / "keys/admin_key", [generate_key("msa")])


@pytest.fixture
def no_server(monkeypatch):
    """uvicorn.run replaced: records the bind and returns at once."""
    calls: list[dict] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append(kw))
    return calls


def serve(config: Path, *extra: str) -> str | None:
    """`modelsaar --config <config> serve [extra]`, in this process. Returns the exit message, or None."""
    try:
        cli.main(["--config", str(config), "serve", *extra])
    except SystemExit as e:
        return str(e.code)
    return None


# --------------------------------------------------------------------------- #
# The default
# --------------------------------------------------------------------------- #
def test_trust_loopback_defaults_to_false_everywhere():
    assert SecurityConfig().trust_loopback is False
    assert Config().security.trust_loopback is False
    assert example_config().security.trust_loopback is False
    for name in ("config.example.yaml", "config.docker.yaml"):
        assert load_config(ROOT / "examples" / name).security.trust_loopback is False, name
    assert cli.build_parser().parse_args(["serve"]).trust_loopback is False


# --------------------------------------------------------------------------- #
# Refusals
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("allow_lan", [False, True], ids=["allow_lan_false", "allow_lan_true"])
@pytest.mark.parametrize(
    "host", ["0.0.0.0", "::", "192.168.1.20", "10.0.0.5", "localhost", "::1", "127.0.0.2", "127.1"]
)
def test_trust_loopback_refuses_every_host_but_127_0_0_1(no_container, host, allow_lan):
    message = refusal(host, allow_lan)
    assert message.startswith(HOST_MESSAGE) and f"not {host!r}" in message, message
    assert "set server.host: 127.0.0.1 or turn trust_loopback off" in message, "the remedy"
    assert OLD_LAN_RULE not in message, "trust_loopback is named as the blocker, not the LAN rule"


def test_trust_loopback_refuses_allow_lan(no_container):
    message = refusal("127.0.0.1", allow_lan=True)
    assert message.startswith(LAN_MESSAGE), message
    assert "set security.allow_lan: false or turn trust_loopback off" in message, "the remedy"


@pytest.mark.parametrize(
    "marker, named",
    [
        ("MODELSAAR_IN_CONTAINER", "MODELSAAR_IN_CONTAINER=1"),
        ("dockerenv", "dockerenv"),
        ("containerenv", "containerenv"),
        ("KUBERNETES_SERVICE_HOST", "KUBERNETES_SERVICE_HOST"),
        ("container", "the container environment variable"),
    ],
)
def test_trust_loopback_refuses_each_container_marker(bare_host, monkeypatch, marker, named):
    dockerenv, containerenv = bare_host
    if marker == "dockerenv":
        dockerenv.touch()
    elif marker == "containerenv":
        containerenv.touch()
    else:
        monkeypatch.setenv(
            marker,
            {"MODELSAAR_IN_CONTAINER": "1", "KUBERNETES_SERVICE_HOST": "10.96.0.1", "container": "podman"}[
                marker
            ],
        )
    assert len(config_mod.container_signals()) == 1
    message = refusal()
    assert message.startswith(CONTAINER_MESSAGE) and named in message, message
    assert "turn trust_loopback off and use the API key" in message, "the remedy"
    # The value of a variable is never part of the message: only its name.
    assert "10.96.0.1" not in message and "podman" not in message


def test_trust_loopback_container_detector_reads_only_its_documented_markers(bare_host, monkeypatch):
    assert config_mod.container_signals() == []
    for value in ("0", "", "yes"):
        monkeypatch.setenv("MODELSAAR_IN_CONTAINER", value)
        assert config_mod.container_signals() == [], "only MODELSAAR_IN_CONTAINER=1 is a marker"
    monkeypatch.setenv("MODELSAAR_IN_CONTAINER", "1")
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.96.0.1")
    bare_host[0].touch()
    assert config_mod.container_signals() == [
        "MODELSAAR_IN_CONTAINER=1",
        str(bare_host[0]),
        "KUBERNETES_SERVICE_HOST",
    ]
    assert config_mod.CONTAINER_FILES and all(Path(f).is_absolute() for f in config_mod.CONTAINER_FILES)


def test_trust_loopback_uses_the_injected_container_detector(monkeypatch):
    monkeypatch.setattr(config_mod, "container_signals", lambda: ["an injected marker"])
    message = refusal()
    assert message.startswith(CONTAINER_MESSAGE) and "(found: an injected marker)" in message


# --------------------------------------------------------------------------- #
# Acceptance, and no change while the flag is off
# --------------------------------------------------------------------------- #
def test_trust_loopback_is_accepted_at_127_0_0_1(no_container, tmp_path):
    cfg = build("127.0.0.1")
    assert (
        cfg.security.trust_loopback is True
        and cfg.server.host == "127.0.0.1"
        and cfg.security.allow_lan is False
    )
    path = write_yaml(tmp_path / "config.yaml", {"host": "127.0.0.1"}, {"trust_loopback": True})
    assert load_config(path).security.trust_loopback is True


def test_trust_loopback_is_accepted_on_a_host_without_markers(bare_host):
    assert build("127.0.0.1").security.trust_loopback is True


def test_trust_loopback_off_leaves_the_existing_rules_unchanged(monkeypatch):
    monkeypatch.setattr(config_mod, "container_signals", lambda: ["an injected marker"])
    for host in ("127.0.0.1", "localhost", "::1"):
        assert build(host, trust_loopback=False).server.host == host, (
            "loopback hosts stay accepted, in a container too"
        )
    assert build("0.0.0.0", allow_lan=True, trust_loopback=False).security.allow_lan is True
    with pytest.raises(ValidationError) as e:
        build("0.0.0.0", trust_loopback=False)
    assert validation_messages(e.value) == [
        f"{OLD_LAN_RULE}; set security.allow_lan: true explicitly to expose the gateway on the LAN"
    ]


# --------------------------------------------------------------------------- #
# The run-only override
# --------------------------------------------------------------------------- #
def test_trust_loopback_override_is_for_this_run_only(no_container, tmp_path):
    path = write_yaml(tmp_path / "config.yaml", {"host": "127.0.0.1"}, {"allow_lan": False})
    before = path.read_bytes()
    cfg = load_config(path)
    run = with_trust_loopback(cfg)
    assert run.security.trust_loopback is True and cfg.security.trust_loopback is False, (
        "the loaded configuration is not changed"
    )
    assert (run.config_path, run.config_hash) == (cfg.config_path, cfg.config_hash), (
        "still the file's own path and hash"
    )
    assert run.model_dump(exclude={"security"}) == cfg.model_dump(exclude={"security"})
    assert run.security.model_dump(exclude={"trust_loopback"}) == cfg.security.model_dump(
        exclude={"trust_loopback"}
    )
    assert path.read_bytes() == before and load_config(path).security.trust_loopback is False, (
        "the file is not written"
    )


def test_trust_loopback_override_is_validated_again(no_container, tmp_path):
    cfg = load_config(write_yaml(tmp_path / "config.yaml", {"host": "localhost"}, {}))
    with pytest.raises(ValidationError) as e:
        with_trust_loopback(cfg)
    assert validation_messages(e.value)[0].startswith(HOST_MESSAGE)
    assert cfg.security.trust_loopback is False


# --------------------------------------------------------------------------- #
# serve
# --------------------------------------------------------------------------- #
def test_trust_loopback_serve_still_requires_the_key_files(no_container, no_server, tmp_path, capsys):
    path = write_yaml(tmp_path / "config.yaml", {"host": "127.0.0.1", "port": free_port()}, {})
    message = serve(path, "--trust-loopback")
    assert message is not None and message.startswith("API/admin key files are missing"), message
    assert no_server == [], "the gateway did not start"
    assert cli.TRUST_LOOPBACK_WARNING not in capsys.readouterr().out
    write_key_file(tmp_path / "keys/api_keys", [generate_key("msk")])
    assert serve(path, "--trust-loopback").startswith("API/admin key files are missing"), (
        "the admin key file too"
    )
    assert no_server == []


def test_trust_loopback_serve_warns_once_and_binds_127_0_0_1(no_container, no_server, tmp_path, capsys):
    port = free_port()
    path = write_yaml(tmp_path / "config.yaml", {"host": "127.0.0.1", "port": port}, {})
    write_keys(tmp_path)
    before = path.read_bytes()
    assert serve(path, "--trust-loopback") is None
    out = capsys.readouterr().out
    assert out.count(cli.TRUST_LOOPBACK_WARNING) == 1 and out.startswith(cli.TRUST_LOOPBACK_WARNING + "\n"), (
        out
    )
    assert len(cli.TRUST_LOOPBACK_WARNING.splitlines()) == 1
    # With the setting on, uvicorn's proxy-header rewriting is off (request.client is the TCP peer).
    assert no_server == [{"host": "127.0.0.1", "port": port, "log_level": "warning", "proxy_headers": False}]
    assert path.read_bytes() == before, "the file is not written"
    # Accurate for this build: keyless requests from 127.0.0.1 are accepted as one shared caller, only on a
    # single-user desktop without a local tunnel or reverse proxy; a wrong key is refused; the admin key always.
    assert (
        "requests from 127.0.0.1 without a key are accepted as one shared caller"
        in cli.TRUST_LOOPBACK_WARNING
        and "single-user desktop only, with no local tunnel or reverse proxy" in cli.TRUST_LOOPBACK_WARNING
        and "a wrong key is still refused" in cli.TRUST_LOOPBACK_WARNING
        and "admin key is always required" in cli.TRUST_LOOPBACK_WARNING
    )
    # Without the flag: no warning.
    assert serve(path) is None
    assert cli.TRUST_LOOPBACK_WARNING not in capsys.readouterr().out
    assert no_server[1] == {"host": "127.0.0.1", "port": port, "log_level": "warning"}, (
        "unchanged with the setting off"
    )
    # Set in the file instead: the same warning.
    write_yaml(path, {"host": "127.0.0.1", "port": port}, {"trust_loopback": True})
    assert serve(path) is None
    assert capsys.readouterr().out.count(cli.TRUST_LOOPBACK_WARNING) == 1
    assert len(no_server) == 3 and no_server[2]["proxy_headers"] is False


@pytest.mark.parametrize(
    "server, security, expected",
    [
        ({"host": "localhost"}, {}, HOST_MESSAGE),
        ({"host": "0.0.0.0"}, {"allow_lan": True}, HOST_MESSAGE),
        ({"host": "127.0.0.1"}, {"allow_lan": True}, LAN_MESSAGE),
    ],
    ids=["localhost", "lan_bind", "allow_lan"],
)
def test_trust_loopback_serve_flag_refusal_names_blocker(
    no_container, no_server, tmp_path, server, security, expected
):
    path = write_yaml(tmp_path / "config.yaml", server, security)
    write_keys(tmp_path)
    message = serve(path, "--trust-loopback")
    assert message is not None and message.startswith(f"--trust-loopback refused: {expected}"), message
    assert no_server == []


def test_trust_loopback_serve_flag_refused_in_a_container(monkeypatch, no_server, tmp_path):
    monkeypatch.setattr(config_mod, "container_signals", lambda: ["MODELSAAR_IN_CONTAINER=1"])
    path = write_yaml(tmp_path / "config.yaml", {"host": "127.0.0.1"}, {})
    write_keys(tmp_path)
    message = serve(path, "--trust-loopback")
    assert (
        message
        == f"--trust-loopback refused: {CONTAINER_MESSAGE} (found: MODELSAAR_IN_CONTAINER=1): processes that share the container's network can reach it as 127.0.0.1; turn trust_loopback off and use the API key"
    )
    assert no_server == []


def test_trust_loopback_refused_config_diagnostics_do_not_echo_inline_secrets(
    no_container, no_server, tmp_path, capsys
):
    """pydantic's own error text quotes the input (here, a file whose backend has an inline API key). The
    diagnostics of `serve`, `serve --trust-loopback`, `config validate` and `doctor` give locations and
    messages only."""
    refused = write_yaml(tmp_path / "refused.yaml", {"host": "localhost"}, {"trust_loopback": True})
    with pytest.raises(ValidationError) as e:
        load_config(refused)
    assert "input_value" in str(e.value), "pydantic's own text quotes the input: the guard below is needed"
    loopback = write_yaml(tmp_path / "loopback.yaml", {"host": "localhost"}, {})
    write_keys(tmp_path)
    shown = []
    for config, extra in ((refused, ()), (loopback, ("--trust-loopback",))):
        message = serve(config, *extra)
        assert message is not None and HOST_MESSAGE in message, message
        shown.append(message)
    with pytest.raises(SystemExit) as validate:
        cli.main(["--config", str(refused), "config", "validate"])
    shown.append(str(validate.value.code))
    assert shown[0] == shown[2] and shown[0].startswith(f"invalid config {refused}: {HOST_MESSAGE}")
    with pytest.raises(SystemExit) as doctor:
        cli.main(["--config", str(refused), "doctor"])
    assert doctor.value.code == 1
    out = capsys.readouterr()
    assert HOST_MESSAGE in out.out
    for text in (*shown, out.out, out.err):
        assert SECRET not in text and "input_value" not in text and "sk-inline" not in text, text
    assert no_server == []


# --------------------------------------------------------------------------- #
# The admin console keeps the run-only flag
# --------------------------------------------------------------------------- #
def test_trust_loopback_run_only_flag_survives_a_console_settings_apply(no_container, fake, tmp_path):
    admin_key = generate_key("msa")
    write_key_file(tmp_path / "keys/api_keys", [generate_key("msk")])
    write_key_file(tmp_path / "keys/admin_key", [admin_key])
    cfg = Config(
        backends=(
            BackendConfig(
                id="ollama", type="ollama", base_url=f"http://127.0.0.1:{fake.port}", api_key=SECRET
            ),
        )
    )
    cfg = cfg.model_copy(
        update={
            "server": cfg.server.model_copy(
                update={"port": free_port(), "residency_refresh_s": 0.5, "discovery_refresh_s": 3600}
            )
        }
    )
    path = tmp_path / "config.yaml"
    write_config_atomic(cfg, path)
    gw = GatewayThread(with_trust_loopback(load_config(path)))  # as `serve --trust-loopback` runs it
    gw.start()
    try:
        admin = httpx.Client(base_url=gw.url, headers={"Authorization": f"Bearer {admin_key}"}, timeout=10)
        # Not an editable setting.
        r = admin.post(
            "/admin/console/settings/preview", json={"changes": {"security.trust_loopback": False}}
        )
        assert r.status_code == 400 and r.json()["fields"] == {
            "security.trust_loopback": "is not an editable setting"
        }
        settings = admin.get("/admin/console/settings").json()
        p = admin.post(
            "/admin/console/settings/preview", json={"changes": {"routing.load.mode": "prefer"}}
        ).json()
        assert p["valid"] is True and p["can_apply"] is True, p
        r = admin.post(
            "/admin/console/settings/apply",
            json={
                "changes": {"routing.load.mode": "prefer"},
                "base_hash": settings["config_hash"],
                "confirm": True,
            },
        )
        assert r.status_code == 200, r.text
        live = gw.app.state.gw.cfg
        assert live.routing.load.mode == "prefer" and live.security.trust_loopback is True, (
            "kept for the running gateway"
        )
        assert gw.router.cfg.security.trust_loopback is True
        on_disk = load_config(path)
        assert on_disk.routing.load.mode == "prefer" and on_disk.security.trust_loopback is False, (
            "never written to the file"
        )
        assert not yaml.safe_load(path.read_text(encoding="utf-8"))["security"].get("trust_loopback")
        assert live.config_hash == on_disk.config_hash, (
            "the running hash is the file's, so a further change can be applied"
        )
    finally:
        gw.stop()
