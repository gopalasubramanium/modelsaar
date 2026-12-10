"""WO 3.8: refresh of ``modelsaar client-config opencode`` (V1) and ``opencode-v2``.

OpenCode's sources were re-read on 2026-12-08 (docs/clients/opencode.md, "Sources and schema changes"). The docs at
opencode.ai/docs now describe the V2 shape (opencode.ai/v2/docs redirects there). The config schema accepts both
shapes and marks V1's top-level ``provider`` key deprecated; the migration guide says the V1 format remains
supported. Every key both targets emit is still in the schema, so the emitted JSON is unchanged; only the
explanatory text changed.

The schema checks run against a pinned subset of the schema (tests/fixtures/opencode_schema_subset_2026-12-08.json),
never against the network. A real OpenCode run is NOT RUN here; the one recorded run is the 2026-12-05 V2 run.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from modelsaar.clientconfig import (
    CLIENTS,
    OPENCODE_CHECKED,
    OPENCODE_DOCS,
    OPENCODE_RUN,
    OPENCODE_SCHEMA,
    AliasInfo,
    ClientTarget,
    opencode_v1,
    opencode_v2,
    proposed_patch,
    render,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "opencode_schema_subset_2026-12-08.json"
SCHEMA = json.loads(FIXTURE.read_text(encoding="utf-8"))


def _target(**kw) -> ClientTarget:
    aliases = [AliasInfo("auto", 32768, True, False), AliasInfo("auto-vision", 32768, True, True), AliasInfo("tiny", 2048, False, False)]
    return ClientTarget("http://127.0.0.1:8484/", aliases=aliases, **kw)


def _props(section: str, part: str) -> set[str]:
    return set(SCHEMA[section][part]["properties"])


def test_client_config_opencode_sources_are_dated_and_v2_is_kept():
    assert "opencode" in CLIENTS and "opencode-v2" in CLIENTS, "opencode-v2 is retained"
    assert OPENCODE_CHECKED == "2026-12-08"
    assert OPENCODE_SCHEMA == "https://opencode.ai/config.json"
    assert OPENCODE_DOCS == ("https://opencode.ai/docs/providers/", "https://opencode.ai/docs/config/", "https://opencode.ai/docs/migrate-v1/")
    assert OPENCODE_RUN == "docs/live-runs/2026-12-05-agent-clients/README.md" and (ROOT / OPENCODE_RUN).is_file()


def test_client_config_opencode_schema_fixture_is_a_pinned_subset():
    assert SCHEMA["source"] == OPENCODE_SCHEMA and SCHEMA["fetched"] == "2026-12-08"
    assert re.fullmatch(r"[0-9a-f]{64}", SCHEMA["sha256"]), "the fixture names the exact schema bytes it came from"
    assert "pinned" in SCHEMA["_about"] and "never fetch" in SCHEMA["_about"]
    top = SCHEMA["top_level"]
    assert top["$id"] == OPENCODE_SCHEMA and top["additionalProperties"] is False
    assert top["provider"]["deprecated"] is True, "V1's top-level key is deprecated in the schema"
    assert top["providers"]["deprecated"] is False
    assert top["properties_used"] == {"$schema": True, "model": True, "provider": True, "providers": True}


def test_client_config_opencode_v1_emits_only_schema_keys():
    for t in (_target(), ClientTarget("http://127.0.0.1:8484"), _target(in_docker=True)):
        cfg = opencode_v1(t)
        assert set(cfg) <= {"$schema", "model", "provider"}
        prov = cfg["provider"]["modelsaar"]
        assert set(prov) <= _props("v1", "provider")
        assert set(prov["options"]) <= _props("v1", "options")
        for m in prov["models"].values():
            assert set(m) <= _props("v1", "model")
            assert set(SCHEMA["v1"]["model.limit"]["required"]) <= set(m["limit"]) and set(m["limit"]) <= _props("v1", "model.limit")
            assert set(SCHEMA["v1"]["model.cost"]["required"]) <= set(m["cost"]) and set(m["cost"]) <= _props("v1", "model.cost")
            assert set(m["modalities"]) <= _props("v1", "model.modalities")


def test_client_config_opencode_v2_emits_only_schema_keys_and_no_v1_keys():
    for t in (_target(), ClientTarget("http://127.0.0.1:8484"), _target(in_docker=True)):
        cfg = opencode_v2(t)
        assert set(cfg) <= {"$schema", "providers"}
        prov = cfg["providers"]["modelsaar"]
        assert set(prov) <= _props("v2", "provider")
        assert not {"npm", "options", "api"} & set(prov), "never mix V1 keys into a V2 entry"
        assert "compatibility" not in prov, "no undocumented-effect compatibility field is emitted"
        assert SCHEMA["v2"]["settings"]["closed"] is False, "settings is an open object, so baseURL is accepted"
        for m in prov["models"].values():
            assert set(m) <= _props("v2", "model") and "tool_call" not in m
            assert set(m["limit"]) <= _props("v2", "model.limit")
            assert set(m["capabilities"]) <= _props("v2", "model.capabilities")


def test_client_config_opencode_emitted_json_is_unchanged():
    t = ClientTarget("http://127.0.0.1:8484", aliases=[AliasInfo("auto", 24576, True, False), AliasInfo("auto-vision", 8192, True, True)])
    assert opencode_v1(t) == {
        "$schema": "https://opencode.ai/config.json",
        "model": "modelsaar/auto",
        "provider": {"modelsaar": {
            "npm": "@ai-sdk/openai-compatible",
            "name": "ModelSaar",
            "options": {"baseURL": "http://127.0.0.1:8484/v1", "apiKey": "{env:MODELSAAR_API_KEY}", "setCacheKey": True},
            "models": {
                "auto": {"name": "ModelSaar auto", "tool_call": True, "reasoning": False, "attachment": False,
                         "modalities": {"input": ["text"], "output": ["text"]}, "limit": {"context": 24576, "output": 6144},
                         "cost": {"input": 0, "output": 0}},
                "auto-vision": {"name": "ModelSaar auto-vision", "tool_call": True, "reasoning": False, "attachment": True,
                                "modalities": {"input": ["text", "image"], "output": ["text"]}, "limit": {"context": 8192, "output": 2048},
                                "cost": {"input": 0, "output": 0}},
            },
        }},
    }  # fmt: skip
    assert opencode_v2(t) == {
        "$schema": "https://opencode.ai/config.json",
        "providers": {"modelsaar": {
            "name": "ModelSaar",
            "env": ["MODELSAAR_API_KEY"],
            "package": "@opencode/ai/providers/openai-compatible",
            "settings": {"baseURL": "http://127.0.0.1:8484/v1"},
            "models": {
                "auto": {"name": "ModelSaar auto", "limit": {"context": 24576, "output": 6144},
                         "capabilities": {"tools": True, "input": ["text"], "output": ["text"]}},
                "auto-vision": {"name": "ModelSaar auto-vision", "limit": {"context": 8192, "output": 2048},
                                "capabilities": {"tools": True, "input": ["text", "image"], "output": ["text"]}},
            },
        }},
    }  # fmt: skip
    # The rendered text carries exactly the generated JSON, and --apply merges exactly it.
    assert json.dumps(opencode_v1(t), indent=2) in render("opencode", t) and proposed_patch("opencode", t) == opencode_v1(t)
    assert json.dumps(opencode_v2(t), indent=2) in render("opencode-v2", t) and proposed_patch("opencode-v2", t) == opencode_v2(t)


def test_client_config_opencode_v1_text_labels_the_deprecation_and_recommends_v2():
    out = render("opencode", _target())
    assert out.splitlines()[0] == "# OpenCode V1 -> ModelSaar  (sources checked 2026-12-08; V1 keys first checked 2026-10-11)"
    flat = " ".join(out.split("{", 1)[0].split())
    assert "DEPRECATED BUT STILL SUPPORTED: OpenCode's config schema (https://opencode.ai/config.json) marks V1's top-level `provider` key deprecated" in flat
    assert 'its migration guide (https://opencode.ai/docs/migrate-v1/) says "The V1 config format remains supported".' in flat
    assert "For a new config use `modelsaar client-config opencode-v2`. Real OpenCode use with this V1 config is NOT RUN." in flat
    # Aligned with docs/clients/opencode.md and docs/protocols.md: a Responses subset exists, not run with OpenCode.
    assert "it defaults to the Responses API, and ModelSaar's Responses subset (docs/protocols.md) has not been run with OpenCode (NOT RUN)." in flat
    assert "does not implement" not in flat


def test_client_config_opencode_v2_text_names_sources_and_the_recorded_run():
    out = render("opencode-v2", _target())
    assert out.splitlines()[0] == "# OpenCode V2 -> ModelSaar  (sources checked 2026-12-08)"
    flat = " ".join(out.split("{", 1)[0].split())
    for u in (*OPENCODE_DOCS, OPENCODE_SCHEMA):
        assert u in flat
    assert "(opencode.ai/v2/docs now redirects there)" in flat
    assert "V2 is the format OpenCode's docs now describe; use it for new configs." in flat
    assert f"on 2026-12-05 ({OPENCODE_RUN}); other OpenCode releases are NOT RUN." in flat
    assert "File: ~/.config/opencode/opencode.json(c), or <project>/opencode.json(c) or <project>/.opencode/opencode.json(c)." in flat
