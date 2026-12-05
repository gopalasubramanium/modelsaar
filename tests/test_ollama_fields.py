"""Ollama's OpenAI layer: every accepted chat field has an explicit, evidence-based disposition.

Documentation (docs.ollama.com/api/openai-compatibility, checked 2026-12-05) decides, except where a
behaviour was measured on a specific Ollama version; an older or unreadable version falls back to the
documentation.
"""

from __future__ import annotations

import json

import pytest
from conftest import build_gateway, chat, stream_events

from modelsaar.adapters.ollama import OLLAMA_FIELD_POLICY, OLLAMA_MEASURED_SINCE, OllamaAdapter, version_tuple
from modelsaar.config import BackendConfig
from modelsaar.protocol.openai import (
    CLIENT_COMPAT_FIELDS,
    FORWARDABLE_CHAT_FIELDS,
    MODELSAAR_FIELDS,
    active_fields,
)


def _adapter(version: str) -> OllamaAdapter:
    a = OllamaAdapter(BackendConfig(id="ollama", type="ollama", base_url="http://127.0.0.1:1"), ("127.0.0.1:1",))
    a.runtime_version = version
    return a


def test_every_accepted_chat_field_is_classified_for_ollama():
    """A field added to the gateway's accepted set cannot reach Ollama without a decision."""
    accepted = FORWARDABLE_CHAT_FIELDS | MODELSAAR_FIELDS | CLIENT_COMPAT_FIELDS
    assert set(OLLAMA_FIELD_POLICY) == accepted, sorted(accepted ^ set(OLLAMA_FIELD_POLICY))
    assert set(OLLAMA_FIELD_POLICY.values()) <= {"forward", "translate", "measured", "drop", "consume", "refuse", "special"}
    # What the documentation lists as unsupported stays refused or dropped; nothing undocumented is forwarded.
    assert {k for k, v in OLLAMA_FIELD_POLICY.items() if v == "forward"} == {
        "messages", "tools", "response_format", "stream", "stream_options", "temperature", "top_p", "max_tokens",
        "stop", "presence_penalty", "frequency_penalty", "seed", "reasoning_effort",
    }
    assert OLLAMA_FIELD_POLICY["logit_bias"] == OLLAMA_FIELD_POLICY["n"] == "refuse" and OLLAMA_FIELD_POLICY["user"] == "drop"


@pytest.mark.parametrize(
    "version,expected",
    [("0.40.16", (0, 40, 16)), ("0.41.2", (0, 41, 2)), ("1.0.0", (1, 0, 0)), ("0.40.16-rc1", None), ("0.40", None), ("", None), ("v0.40.16", None), ("0.0.0-fake", None)],
)
def test_version_parsing_is_strict(version, expected):
    assert version_tuple(version) == expected


def test_logprobs_follow_the_measured_version_and_fall_back_conservatively():
    assert OLLAMA_MEASURED_SINCE["logprobs"] == (0, 40, 16)
    for v in ("0.40.16", "0.40.17", "0.41.0", "1.2.3"):
        assert not {"logprobs", "top_logprobs"} & _adapter(v).unsupported_fields(), v
    for v in ("0.40.15", "0.32.13", "0.40.16-rc1", "", "unknown"):
        assert {"logprobs", "top_logprobs"} <= _adapter(v).unsupported_fields(), v
    # The other exclusions do not move with the version: each needs its own evidence.
    for v in ("0.40.16", "0.32.13"):
        assert {"logit_bias", "n", "audio", "modalities", "web_search_options"} <= _adapter(v).unsupported_fields()


def test_neutral_values_ask_for_nothing():
    base = {"model": "auto", "messages": [{"role": "user", "content": "x"}]}
    neutral = {**base, "n": 1, "logprobs": False, "top_logprobs": 0, "logit_bias": {}, "modalities": ["text"], "audio": None}
    assert active_fields(neutral) == {"model", "messages"}
    assert {"n", "logprobs", "top_logprobs", "logit_bias", "modalities"} <= active_fields(
        {**base, "n": 2, "logprobs": True, "top_logprobs": 2, "logit_bias": {"5": 1}, "modalities": ["text", "audio"]}
    )
    assert "top_logprobs" not in active_fields({**base, "top_logprobs": 3})  # meaningless without logprobs: true


def test_translation_sends_only_documented_fields():
    body = {
        "model": "auto", "messages": [{"role": "user", "content": "x"}], "max_completion_tokens": 77, "max_tokens": 5,
        "user": "u", "metadata": {"a": "b"}, "store": True, "prediction": {"type": "content", "content": "x"},
        "parallel_tool_calls": False, "n": 1, "logprobs": False, "modalities": ["text"], "session_id": "s", "modelsaar": {"profile": "fast"},
        "temperature": 0.2, "seed": 7, "stop": ["x"], "reasoning_effort": "low",
    }
    out, notes = _adapter("0.32.13").translate_chat_body(body)
    assert set(out) == {"model", "messages", "max_tokens", "temperature", "seed", "stop", "reasoning_effort"}
    assert out["max_tokens"] == 77  # the documented name, the newer field's value
    text = " | ".join(notes)
    assert "max_completion_tokens sent as max_tokens" in text and "parallel_tool_calls is not a documented field" in text
    assert "prediction is a latency hint" in text and "n carries its neutral value" in text
    # On the measured version an active logprobs request is forwarded unchanged.
    out, _ = _adapter("0.40.16").translate_chat_body({**body, "logprobs": True, "top_logprobs": 2})
    assert out["logprobs"] is True and out["top_logprobs"] == 2


def test_logprobs_through_the_gateway_only_on_the_measured_version(fake):
    """Old or unknown runtime: refused before dispatch, as documented. 0.40.16: forwarded and returned,
    non-streamed and streamed. n: 1 is no longer a reason to refuse; logit_bias still is."""
    g = build_gateway(f"http://127.0.0.1:{fake.port}")  # the fake reports 0.0.0-fake
    try:
        n = len(fake.requests)
        r = chat(g, "ollama/small:1b", "hi", logprobs=True, top_logprobs=2)
        assert r.status_code == 422 and "logprobs" in r.text and len(fake.requests) == n
        assert chat(g, "ollama/small:1b", "hi", n=1, logprobs=False).status_code == 200
    finally:
        g.gw.stop()
    fake.version = "0.40.16"
    fake.logprobs_supported = True
    g = build_gateway(f"http://127.0.0.1:{fake.port}")
    try:
        r = chat(g, "ollama/small:1b", "hi", logprobs=True, top_logprobs=2)
        assert r.status_code == 200, r.text
        lp = r.json()["choices"][0]["logprobs"]["content"][0]
        assert lp["logprob"] < 0 and len(lp["top_logprobs"]) == 2
        with g.client.stream("POST", "/v1/chat/completions", json={"model": "ollama/small:1b", "stream": True, "logprobs": True, "top_logprobs": 2,
                                                                  "messages": [{"role": "user", "content": "hi"}]}) as resp:
            assert resp.status_code == 200
            frames = [json.loads(f[6:]) for f in stream_events(resp) if f.startswith("data: {")]
        got = [c["logprobs"] for f in frames for c in f.get("choices", []) if c.get("logprobs")]
        assert got and len(got[0]["content"][0]["top_logprobs"]) == 2
        # Individually unverified exclusions stay.
        r = chat(g, "ollama/small:1b", "hi", logit_bias={"5": 2})
        assert r.status_code == 422 and "logit_bias" in r.text
        # max_completion_tokens reaches the runtime under the documented name, and the record says so.
        r = chat(g, "ollama/small:1b", "hi", max_completion_tokens=33)
        assert r.status_code == 200
        rec = g.admin.get(f"/admin/decisions/{r.headers['x-modelsaar-request-id']}").json()
        assert any("max_completion_tokens sent as max_tokens" in x for x in rec.get("translation_notes", [])), rec.get("translation_notes")
    finally:
        g.gw.stop()
