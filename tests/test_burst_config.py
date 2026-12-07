"""WO 4.2: the opt-in cloud-burst configuration (ADR-002) and its load-time refusals.

Configuration and validation only: nothing here routes to, or contacts, a cloud deployment. Every host below is
a reserved example name or loopback; no request is made.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from modelsaar.config import Config, config_to_yaml, example_config, load_config, validation_messages

FIXTURES = Path(__file__).parent / "fixtures"
PHASE3 = json.loads((FIXTURES / "config_defaults_phase3_eb6d69f.json").read_text(encoding="utf-8"))
EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "config.example.yaml"

CAPS = {"daily_spend_cap": 5, "monthly_spend_cap": 50.0, "daily_request_cap": 200}
PROVIDER = {"name": "example-cloud", "hosts": ["api.example.com", "127.0.0.1:18080"], "credential": {"env": "EXAMPLE_CLOUD_KEY"}}
CLOUD_BACKEND = {"id": "cloud", "type": "openai_compatible", "base_url": "https://api.example.com/v1", "locality": "cloud"}
LOCAL_BACKEND = {"id": "ollama", "type": "ollama", "base_url": "http://127.0.0.1:11434"}
SECRET = "sk-test-not-a-real-key-0123456789"


def _digest(d: Any) -> str:
    return hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _burst(**over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "security": {"locality_mode": "local_first_burst"},
        "backends": [LOCAL_BACKEND, CLOUD_BACKEND],
        "burst": {"providers": [PROVIDER], **CAPS},
    }
    data.update(over)
    return data


def _refusal(data: dict[str, Any]) -> str:
    with pytest.raises(ValueError) as e:
        Config.model_validate(data)
    msg = "\n".join(validation_messages(e.value))
    print(msg)  # the refusal message, shown with `pytest -rs -s` as WO 4.2 evidence
    assert "blocker" in msg and "remedy" in msg
    assert SECRET not in msg
    return msg


def _load_refusal(tmp_path: Path, data: dict[str, Any]) -> str:
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    with pytest.raises(ValueError) as e:
        load_config(p)
    msg = "\n".join(validation_messages(e.value))
    print(msg)
    assert "blocker" in msg and "remedy" in msg
    assert SECRET not in msg
    return msg


# --------------------------------------------------------------------------- #
# Defaults and hashes: unchanged from the Phase 3 tip (eb6d69f)
# --------------------------------------------------------------------------- #
def test_burst_config_golden_defaults_match_phase3_tip():
    d = Config().model_dump(mode="json")
    assert sorted(d) == PHASE3["defaults_top_level_keys"]
    assert "burst" not in d
    assert d["security"] == PHASE3["security_defaults"]
    assert d["security"]["locality_mode"] == "local_only"
    assert _digest(d) == PHASE3["defaults_dump_sha256"]
    assert hashlib.sha256(config_to_yaml(Config()).encode("utf-8")).hexdigest() == PHASE3["default_yaml_sha256"]
    assert hashlib.sha256(config_to_yaml(example_config()).encode("utf-8")).hexdigest() == PHASE3["example_config_yaml_sha256"]


def test_burst_config_local_only_and_allow_remote_dumps_match_phase3_tip():
    for mode, key in (("local_only", "local_only_with_remote_backend_dump_sha256"), ("allow_remote", "allow_remote_with_remote_backend_dump_sha256")):
        cfg = Config.model_validate(
            {
                "security": {"locality_mode": mode},
                # Exactly the input the fixture's digests were computed from at the Phase 3 tip.
                "backends": [
                    {"id": "local", "type": "ollama", "base_url": "http://127.0.0.1:11434"},
                    {"id": "lan", "type": "openai_compatible", "base_url": "http://192.168.1.20:8000/v1", "locality": "remote", "api_key_env": "LAN_KEY"},
                ],
            }
        )
        assert _digest(cfg.model_dump(mode="json")) == PHASE3[key], mode


def test_burst_config_hash_is_stable_for_unchanged_configs(tmp_path: Path):
    assert load_config(EXAMPLE).config_hash == PHASE3["examples_config_example_yaml_config_hash"]
    assert load_config(EXAMPLE).config_hash == load_config(EXAMPLE).config_hash
    p = tmp_path / "burst.yaml"
    p.write_text(yaml.safe_dump(_burst(), sort_keys=False), encoding="utf-8")
    first, second = load_config(p), load_config(p)
    assert first.config_hash == second.config_hash and len(first.config_hash) == 16
    # A burst setting that changes changes the hash; changing it back restores it.
    p.write_text(yaml.safe_dump(_burst(burst={"providers": [PROVIDER], **CAPS, "daily_request_cap": 201}), sort_keys=False), encoding="utf-8")
    assert load_config(p).config_hash != first.config_hash
    p.write_text(yaml.safe_dump(_burst(), sort_keys=False), encoding="utf-8")
    assert load_config(p).config_hash == first.config_hash


# --------------------------------------------------------------------------- #
# A valid burst configuration
# --------------------------------------------------------------------------- #
def test_burst_config_valid_section_loads_and_round_trips(tmp_path: Path):
    data = _burst(
        burst={
            "providers": [PROVIDER, {"name": "filed", "hosts": ["llm.example.net:8443"], "credential": {"file": "keys/filed_cloud"}}],
            "prices": [{"backend": "cloud", "model": "example-large", "input_per_million": 3, "output_per_million": 15.5}],
            **CAPS,
            "pii_redaction": "builtin",
            "require_redaction": True,
        }
    )
    cfg = Config.model_validate(data)
    b = cfg.burst
    assert cfg.security.locality_mode == "local_first_burst"
    assert b is not None and (b.daily_spend_cap, b.monthly_spend_cap, b.daily_request_cap) == (5, 50.0, 200)
    assert b.pii_redaction == "builtin" and b.require_redaction is True
    assert b.providers[0].credential.env == "EXAMPLE_CLOUD_KEY" and b.providers[1].credential.file == "keys/filed_cloud"
    assert b.provider_for("https://api.example.com/v1").name == "example-cloud"
    assert b.provider_for("https://llm.example.net:8443/v1").name == "filed"
    assert b.provider_for("https://llm.example.net/v1") is None  # host:port entries match that port only
    assert b.prices[0].output_per_million == 15.5
    p = tmp_path / "c.yaml"
    p.write_text(config_to_yaml(cfg), encoding="utf-8")
    again = load_config(p)
    assert again.burst == cfg.burst and again.security.locality_mode == "local_first_burst"


def test_burst_config_defaults_inside_the_section():
    cfg = Config.model_validate(_burst(backends=[LOCAL_BACKEND], burst={**CAPS}))
    assert cfg.burst is not None
    assert cfg.burst.pii_redaction == "off" and cfg.burst.require_redaction is False
    assert cfg.burst.providers == () and cfg.burst.prices == ()
    assert "burst" in cfg.model_dump(mode="json")


# --------------------------------------------------------------------------- #
# Refusal 1: a cloud backend outside burst mode
# --------------------------------------------------------------------------- #
def test_burst_config_refuses_cloud_backend_under_local_only(tmp_path: Path):
    msg = _load_refusal(tmp_path, {"backends": [LOCAL_BACKEND, CLOUD_BACKEND]})
    assert "backend cloud" in msg and "security.locality_mode: local_only" in msg
    assert "local_first_burst" in msg


def test_burst_config_refuses_cloud_backend_under_allow_remote():
    msg = _refusal({"security": {"locality_mode": "allow_remote"}, "backends": [CLOUD_BACKEND]})
    assert "security.locality_mode: allow_remote" in msg and "local_first_burst" in msg


def test_burst_config_refuses_burst_section_outside_burst_mode():
    msg = _refusal({"backends": [LOCAL_BACKEND], "burst": {**CAPS}})
    assert "burst:" in msg and "would have no effect" in msg


# --------------------------------------------------------------------------- #
# Refusal 2: a cloud host not on the allow-list
# --------------------------------------------------------------------------- #
def test_burst_config_refuses_cloud_host_not_on_allow_list(tmp_path: Path):
    other = {**CLOUD_BACKEND, "base_url": "https://other.example.org/v1"}
    msg = _load_refusal(tmp_path, _burst(backends=[LOCAL_BACKEND, other]))
    assert "other.example.org:443 is not on the burst allow-list" in msg and "burst.providers" in msg
    # A listed host:port admits that port only.
    wrong_port = {**CLOUD_BACKEND, "base_url": "http://127.0.0.1:18081/v1"}
    assert "127.0.0.1:18081 is not on the burst allow-list" in _refusal(_burst(backends=[wrong_port]))
    # No provider at all: every cloud host is refused.
    assert "not on the burst allow-list" in _refusal(_burst(burst={**CAPS}))


# --------------------------------------------------------------------------- #
# Refusal 3: caps missing in burst mode
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("cap", ["daily_spend_cap", "monthly_spend_cap", "daily_request_cap"])
def test_burst_config_refuses_each_missing_cap(cap: str):
    caps = {k: v for k, v in CAPS.items() if k != cap}
    msg = _refusal(_burst(burst={"providers": [PROVIDER], **caps}))
    assert f"{cap} is missing" in msg and f"burst.{cap}" in msg


def test_burst_config_refuses_burst_mode_without_caps_or_section(tmp_path: Path):
    msg = _refusal(_burst(burst={"providers": [PROVIDER]}))
    assert "daily_spend_cap, monthly_spend_cap, daily_request_cap are missing" in msg
    msg = _load_refusal(tmp_path, {"security": {"locality_mode": "local_first_burst"}, "backends": [LOCAL_BACKEND]})
    assert "the burst: section is missing, so there are no caps" in msg


@pytest.mark.parametrize("bad", [0, -1, True, "5"])
def test_burst_config_refuses_non_positive_or_mistyped_caps(bad: Any):
    with pytest.raises(ValueError):
        Config.model_validate(_burst(burst={"providers": [PROVIDER], **CAPS, "daily_request_cap": bad}))
    with pytest.raises(ValueError):
        Config.model_validate(_burst(burst={"providers": [PROVIDER], **CAPS, "daily_spend_cap": bad}))


# --------------------------------------------------------------------------- #
# Refusal 4: an inline secret
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "where",
    [
        lambda: {"providers": [{**PROVIDER, "credential": {"api_key": SECRET}}], **CAPS},
        lambda: {"providers": [{**PROVIDER, "credential": {"value": SECRET}}], **CAPS},
        lambda: {"providers": [{**PROVIDER, "api_key": SECRET}], **CAPS},
        lambda: {"providers": [PROVIDER], "token": SECRET, **CAPS},
    ],
    ids=["credential.api_key", "credential.value", "provider.api_key", "burst.token"],
)
def test_burst_config_refuses_inline_secret_in_burst_section(tmp_path: Path, where: Any):
    msg = _load_refusal(tmp_path, _burst(burst=where()))
    assert "an inline secret is not accepted" in msg and "the value is not shown" in msg
    assert "credential: {env: VARIABLE_NAME}" in msg


def test_burst_config_refuses_inline_secret_on_cloud_backend(tmp_path: Path):
    msg = _load_refusal(tmp_path, _burst(backends=[{**CLOUD_BACKEND, "api_key": SECRET}]))
    assert "backend cloud" in msg and "inline secret (api_key)" in msg and "burst.providers[].credential" in msg


def test_burst_config_refuses_secret_given_as_env_name_and_bad_references():
    msg = _refusal(_burst(burst={"providers": [{**PROVIDER, "credential": {"env": SECRET}}], **CAPS}))
    assert "not an environment-variable name" in msg
    assert "exactly one of env or file" in _refusal(_burst(burst={"providers": [{**PROVIDER, "credential": {}}], **CAPS}))
    both = {"env": "EXAMPLE_CLOUD_KEY", "file": "keys/k"}
    assert "exactly one of env or file" in _refusal(_burst(burst={"providers": [{**PROVIDER, "credential": both}], **CAPS}))
    msg = _refusal(_burst(backends=[{**CLOUD_BACKEND, "api_key_env": "EXAMPLE_CLOUD_KEY"}]))
    assert "not from api_key_env" in msg


# --------------------------------------------------------------------------- #
# Other section checks
# --------------------------------------------------------------------------- #
def test_burst_config_refuses_malformed_or_duplicate_section_entries():
    assert "listed more than once" in _refusal(_burst(burst={"providers": [PROVIDER, {**PROVIDER, "name": "dup", "hosts": ["api.example.com"]}], **CAPS}))
    assert "provider name is listed more than once" in _refusal(_burst(burst={"providers": [PROVIDER, {**PROVIDER, "hosts": ["b.example.com"]}], **CAPS}))
    price = {"backend": "cloud", "model": "m", "input_per_million": 1, "output_per_million": 2}
    assert "more than one price entry" in _refusal(_burst(burst={"providers": [PROVIDER], "prices": [price, price], **CAPS}))
    msg = _refusal(_burst(burst={"providers": [PROVIDER], "prices": [{**price, "backend": "ollama"}], **CAPS}))
    assert "is not a configured locality: cloud backend" in msg
    for host in ("https://api.example.com", "api.example.com/v1", "*.example.com", "user@api.example.com"):
        with pytest.raises(ValueError):
            Config.model_validate(_burst(burst={"providers": [{**PROVIDER, "hosts": [host]}], **CAPS}))
    with pytest.raises(ValueError):
        Config.model_validate(_burst(burst={"providers": [PROVIDER], **CAPS, "pii_redaction": "on"}))
    with pytest.raises(ValueError):
        Config.model_validate(_burst(burst={"providers": [PROVIDER], "prices": [{**price, "input_per_million": -1}], **CAPS}))
