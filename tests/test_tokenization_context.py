"""Exact tokenization for vLLM / llama.cpp style servers and served-context detection (Ollama, vLLM,
llama.cpp). Fixture servers emulate the documented endpoint shapes; no real runtime is involved."""

from __future__ import annotations

import pytest
from conftest import build_gateway, chat

from modelsaar.config import BackendConfig, Capabilities, DeclaredModel
from modelsaar.testing.fakebackend import FakeBackend, FakeModel


def _oai_gateway(fake, base_suffix="/v1", models=(), **bk):
    return build_gateway(
        f"http://127.0.0.1:{fake.port}",
        backends=(BackendConfig(id="oai", type="openai_compatible", base_url=f"http://127.0.0.1:{fake.port}{base_suffix}", resource_pool="pool", models=models, **bk),),
        deployments=(),
    )


@pytest.fixture
def vllm():
    f = FakeBackend([FakeModel("qwen-vllm", ["completion", "tools"], 8192)], flavor="vllm")
    f.start()
    yield f
    f.stop()


@pytest.fixture
def llamacpp():
    f = FakeBackend([FakeModel("gguf-model", ["completion"], 6144)], flavor="llamacpp")
    f.start()
    yield f
    f.stop()


def test_vllm_served_context_is_detected_without_a_declaration(vllm):
    g = _oai_gateway(vllm)
    try:
        dep = g.router.registry.get("oai/qwen-vllm")
        assert dep.context_length == 8192 and dep.raw_metadata["server_flavor"] == "vllm"
        assert "max_model_len" in dep.raw_metadata["context_source"]
        status = g.admin.get("/admin/status").json()
        d = [x for x in status["deployments"] if x["id"] == "oai/qwen-vllm"][0]
        assert d["context_length"] == 8192 and "max_model_len" in d["context_source"]
        # A deployment with a known context is routable without any operator declaration.
        assert chat(g, "oai/qwen-vllm", "hi").status_code == 200
    finally:
        g.gw.stop()


def test_vllm_chat_template_count_is_exact_and_root_level(vllm):
    """base_url ends in /v1; vLLM serves /tokenize at the server root. The whole request (messages and
    tools) is counted with the runtime's template; the decision labels the count as exact."""
    g = _oai_gateway(vllm, models=(DeclaredModel(name="qwen-vllm", capabilities=Capabilities(tools="supported")),))
    try:
        r = chat(g, "oai/qwen-vllm", "word " * 1400, max_tokens=6000)
        assert r.status_code == 200, r.text
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert "vllm chat template (exact)" in dec["requirements_note"]
        assert vllm.tokenize_requests and vllm.tokenize_requests[-1]["mode"] == "chat"
        # Estimate alone (chars/3 + margin + 6000) would not fit 8192; the exact count does.
        assert dec["requirements"]["tokens"]["input_estimate"] + 6000 > 8192
        # Too large even when counted exactly: a clear 422, never a truncated dispatch.
        n = len(vllm.requests)
        r = chat(g, "oai/qwen-vllm", "word " * 3000, max_tokens=6000)
        assert r.status_code == 422 and len(vllm.requests) == n
    finally:
        g.gw.stop()


def test_llamacpp_props_context_and_apply_template_count(llamacpp):
    g = _oai_gateway(llamacpp)
    try:
        dep = g.router.registry.get("oai/gguf-model")
        assert dep.context_length == 6144 and dep.raw_metadata["server_flavor"] == "llama.cpp"
        assert "/props" in dep.raw_metadata["context_source"]
        r = chat(g, "oai/gguf-model", "word " * 1000, max_tokens=4000)
        assert r.status_code == 200, r.text
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert "llama.cpp apply-template (exact)" in dec["requirements_note"]
        assert llamacpp.tokenize_requests[-1]["mode"] == "content"
    finally:
        g.gw.stop()


def test_operator_declaration_wins_and_mismatch_is_visible(vllm):
    g = _oai_gateway(vllm, models=(DeclaredModel(name="qwen-vllm", context_length=4096),))
    try:
        dep = g.router.registry.get("oai/qwen-vllm")
        assert dep.context_length == 4096
        assert "operator declaration (4096); the runtime reports 8192" in dep.raw_metadata["context_source"]
    finally:
        g.gw.stop()


def test_generic_server_without_metadata_still_needs_a_declared_context(fake):
    g = _oai_gateway(fake, base_suffix="")
    try:
        dep = g.router.registry.get("oai/small:1b")
        assert dep.context_length is None and dep.raw_metadata["server_flavor"] == "generic"
        assert chat(g, "oai/small:1b", "hi").status_code == 422  # unknown context is a hard exclusion
    finally:
        g.gw.stop()


# ------------------------------------------------------------------ Ollama served context
def _ollama(fake, **bk):
    return build_gateway(
        f"http://127.0.0.1:{fake.port}",
        backends=(BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool", max_concurrent=4, **bk),),
        deployments=(),
    )


@pytest.fixture
def ollama_no_modelfile_ctx():
    f = FakeBackend([FakeModel("m:1b", ["completion"], 131072, modelfile_num_ctx=False)])
    f.start()
    yield f
    f.stop()


def test_ollama_default_stays_the_conservative_assumption(ollama_no_modelfile_ctx):
    g = _ollama(ollama_no_modelfile_ctx)
    try:
        dep = g.router.registry.get("ollama/m:1b")
        assert dep.context_length == 4096 and dep.raw_metadata["num_ctx_source"].startswith("assumed")
    finally:
        g.gw.stop()


def test_ollama_declared_backend_default_context(ollama_no_modelfile_ctx):
    g = _ollama(ollama_no_modelfile_ctx, default_context_length=32768)
    try:
        dep = g.router.registry.get("ollama/m:1b")
        assert dep.context_length == 32768 and "default_context_length=32768" in dep.raw_metadata["num_ctx_source"]
        r = chat(g, "ollama/m:1b", "word " * 3000)  # ~5k tokens: impossible under the 4096 assumption
        assert r.status_code == 200, r.text
    finally:
        g.gw.stop()


def test_ollama_served_context_observed_on_residency_refresh_and_remembered_only_on_opt_in(ollama_no_modelfile_ctx):
    fake = ollama_no_modelfile_ctx
    for remember in (False, True):
        fake.models["m:1b"].loaded = False
        g = _ollama(fake, remember_served_context=remember)
        try:
            assert g.router.registry.get("ollama/m:1b").context_length == 4096
            # The model gets loaded with a 65536 context; the cheap residency refresh picks it up.
            fake.models["m:1b"].loaded = True
            fake.ps_context["m:1b"] = 65536
            g.gw.run(g.router.refresh_residency())
            dep = g.router.registry.get("ollama/m:1b")
            assert dep.context_length == 65536 and dep.raw_metadata["num_ctx_source"].startswith("ollama /api/ps")
            # Unloaded again, then a full discovery.
            fake.models["m:1b"].loaded = False
            g.refresh()
            dep = g.router.registry.get("ollama/m:1b")
            if remember:
                assert dep.context_length == 65536 and dep.raw_metadata["num_ctx_source"].startswith("remembered: last observed")
            else:
                assert dep.context_length == 4096 and dep.raw_metadata["num_ctx_source"].startswith("assumed")
            # A changed model (new digest -> new fingerprint) never inherits the remembered value.
            fake.models["m:1b"].template = "{{ .System }}{{ .Prompt }}"
            g.refresh()
            assert g.router.registry.get("ollama/m:1b").context_length == 4096
            fake.models["m:1b"].template = "{{ .Prompt }}"
        finally:
            g.gw.stop()


def test_doctor_fails_when_the_runtime_serves_less_than_the_gateway_assumes(ollama_no_modelfile_ctx):
    from pathlib import Path

    from modelsaar.config import DeploymentOverride
    from modelsaar.doctor import run_doctor_sync

    fake = ollama_no_modelfile_ctx
    fake.models["m:1b"].loaded = True
    fake.ps_context["m:1b"] = 8192
    g = build_gateway(
        f"http://127.0.0.1:{fake.port}",
        backends=(BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{fake.port}", resource_pool="pool"),),
        deployments=(DeploymentOverride(backend="ollama", model="m:1b", context_length=32768),),
    )
    try:
        dep = g.router.registry.get("ollama/m:1b")
        # The override claims 32768; the runtime serves 8192. Routing follows what is served (a request
        # sized to the claim would be truncated by the runtime without an error) and keeps the claim visible.
        assert dep.context_length == 8192 and dep.raw_metadata["observed_served_context"] == 8192
        assert dep.raw_metadata["configured_context_length"] == 32768
        assert dep.raw_metadata["num_ctx_source"].startswith("ollama /api/ps (currently loaded): the runtime serves 8192, below the configured 32768")
        n = len(fake.requests)
        r = chat(g, "ollama/m:1b", "word " * 6000, max_tokens=64)  # ~10.5k tokens: between the two sizes
        assert r.status_code == 422 and "context" in r.text and len(fake.requests) == n
        rep = run_doctor_sync(g.gw.cfg, None, Path(g.gw.cfg.config_path))
        assert any(f.level == "fail" and "serves context 8192" in f.message and "claims 32768" in f.message for f in rep.findings)
        # After the model unloads, the same checkpoint stays capped at the last served value (conservative
        # only: the cap never raises anything) until it is seen loaded again.
        fake.models["m:1b"].loaded = False
        g.refresh()
        dep = g.router.registry.get("ollama/m:1b")
        assert not dep.loaded and dep.context_length == 8192 and dep.raw_metadata["num_ctx_source"].startswith("capped: last served context")
        # A served value at or above the claim changes nothing: an operator override is never raised.
        fake.models["m:1b"].loaded = True
        fake.ps_context["m:1b"] = 65536
        g.refresh()
        dep = g.router.registry.get("ollama/m:1b")
        assert dep.context_length == 32768 and dep.raw_metadata["num_ctx_source"] == "operator override"
    finally:
        g.gw.stop()
