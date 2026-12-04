"""Audio input for chat (capability-routed, probe-verified) and multimodal embeddings (contract-bound,
only through a backend path with a verified wire form). Fixture backends; no real model."""

from __future__ import annotations

import pytest

from modelsaar.config import BackendConfig, Capabilities, DeclaredModel, EmbeddingContract
from modelsaar.probes import run_probes
from modelsaar.testing.fakebackend import FakeBackend, FakeModel
from tests.conftest import build_gateway, chat, make_models

PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
AUDIO = {"type": "input_audio", "input_audio": {"data": "UklGRgAAAABXQVZF", "format": "wav"}}
IMG = {"type": "image_url", "image_url": {"url": PNG}}


# ------------------------------------------------------------------ audio input for chat
@pytest.fixture
def afake():
    f = FakeBackend([*make_models(), FakeModel("omni:4b", ["completion", "audio", "vision"], 16384, parameter_size="4B")])
    f.start()
    yield f
    f.stop()


def test_audio_request_routes_only_to_an_audio_capable_deployment(afake):
    g = build_gateway(f"http://127.0.0.1:{afake.port}")
    try:
        r = chat(g, "auto", [{"type": "text", "text": "what do you hear?"}, AUDIO])
        assert r.status_code == 200, r.text
        assert r.headers["x-modelsaar-deployment"] == "ollama/omni:4b"
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["requirements"]["needs_audio"] is True
        assert all(any("audio" in b for b in why) for d, why in dec["exclusions"].items() if "embed" not in d and "cloud" not in d)
        # Explicitly asking a text-only model: refused before dispatch, the audio is not dropped.
        n = len(afake.requests)
        r = chat(g, "ollama/small:1b", [{"type": "text", "text": "transcribe"}, AUDIO])
        assert r.status_code == 422 and len(afake.requests) == n
        # Video and remote audio stay rejected by the protocol layer.
        for part in ({"type": "video_url", "video_url": {"url": "https://example.org/v.mp4"}}, {"type": "input_video", "input_video": {"data": "AAAA"}}, {"type": "audio_url", "audio_url": {"url": "https://example.org/a.wav"}}):
            r = chat(g, "auto", [{"type": "text", "text": "x"}, part])
            assert r.status_code == 400 and r.json()["error"]["code"] == "unsupported_content_type"
    finally:
        g.gw.stop()


def test_audio_probe_is_protocol_acceptance_and_joins_the_default_set_selectively(afake):
    afake.models["mystery:2b"] = FakeModel("mystery:2b", ["completion"], 8192)
    g = build_gateway(
        f"http://127.0.0.1:{afake.port}",
        backends=(BackendConfig(id="oai", type="openai_compatible", base_url=f"http://127.0.0.1:{afake.port}", resource_pool="pool", models=(DeclaredModel(name="omni:4b", context_length=16384), DeclaredModel(name="mystery:2b", context_length=8192))),),
        deployments=(),
    )
    try:
        omni, mystery = g.router.registry.get("oai/omni:4b"), g.router.registry.get("oai/mystery:2b")
        assert omni.cap("audio_in") == "unknown"  # a generic endpoint reports nothing
        assert chat(g, "oai/omni:4b", [{"type": "text", "text": "x"}, AUDIO]).status_code == 422  # unknown never qualifies
        rep = g.gw.run(run_probes(g.router.adapters["oai"], omni, g.gw.store, ["audio_in"]))
        assert rep.results[0].value == "supported" and "protocol acceptance" in rep.results[0].note
        rep = g.gw.run(run_probes(g.router.adapters["oai"], mystery, g.gw.store, ["audio_in"]))
        assert rep.results[0].value == "unsupported" and "HTTP 400" in rep.results[0].note
        g.refresh()
        assert g.router.registry.get("oai/omni:4b").capabilities["audio_in"].provenance == "probe"
        assert chat(g, "oai/omni:4b", [{"type": "text", "text": "x"}, AUDIO]).status_code == 200
        # The 422 remedy names the probe that exists.
        r = chat(g, "oai/mystery:2b", [{"type": "text", "text": "x"}, AUDIO])
        assert r.status_code == 422
    finally:
        g.gw.stop()
    # Default probe set: skipped where the runtime already reports "no audio" (Ollama /api/show).
    g = build_gateway(f"http://127.0.0.1:{afake.port}")
    try:
        n = len(afake.requests)
        rep = g.gw.run(run_probes(g.router.adapters["ollama"], g.router.registry.get("ollama/plain:3b"), g.gw.store, None))
        assert "audio_in" not in [r.capability for r in rep.results]
        rep = g.gw.run(run_probes(g.router.adapters["ollama"], g.router.registry.get("ollama/omni:4b"), g.gw.store, None))
        assert "audio_in" in [r.capability for r in rep.results] and len(afake.requests) > n
    finally:
        g.gw.stop()


# ------------------------------------------------------------------ multimodal embeddings
@pytest.fixture
def mm():
    f = FakeBackend(
        [FakeModel("mm-embed", ["embedding", "vision"], 8192, embedding_dimensions=8), FakeModel("text-embed", ["embedding"], 8192, embedding_dimensions=8)],
        flavor="vllm",
    )
    f.start()
    yield f
    f.stop()


def _mm_gateway(mm, modalities=("text", "image"), **bk):
    models = (
        DeclaredModel(name="mm-embed", role="embedding", embedding_dimensions=8, identity="rev-mm-1", capabilities=Capabilities(vision="supported")),
        DeclaredModel(name="text-embed", role="embedding", embedding_dimensions=8, identity="rev-text-1"),
    )
    return build_gateway(
        f"http://127.0.0.1:{mm.port}",
        backends=(BackendConfig(id="vllm", type="openai_compatible", base_url=f"http://127.0.0.1:{mm.port}/v1", resource_pool="pool", models=models, **bk),),
        deployments=(),
        embeddings=(
            EmbeddingContract(alias="mm-index", deployments=("vllm/mm-embed",), dimensions=8, modalities=modalities),
            EmbeddingContract(alias="text-index", deployments=("vllm/text-embed",), dimensions=8),
        ),
    )


def test_image_and_text_items_share_one_deployment_and_one_space(mm):
    g = _mm_gateway(mm)
    try:
        r = g.client.post("/v1/embeddings", json={"model": "mm-index", "input": ["a red square", IMG, {"type": "text", "text": "caption"}]})
        assert r.status_code == 200, r.text
        b = r.json()
        assert [d["index"] for d in b["data"]] == [0, 1, 2] and all(len(d["embedding"]) == 8 for d in b["data"])
        assert b["model"] == "mm-index" and r.headers["x-modelsaar-deployment"] == "vllm/mm-embed"
        forms = [(x["form"], x.get("kinds")) for x in mm.embedding_requests]
        assert forms == [("input", None), ("messages", ["image_url"]), ("input", None)]
        assert g.decision(r.headers["x-modelsaar-request-id"])["outcome"] == "ok"
        # The plain text contract path is unchanged.
        r = g.client.post("/v1/embeddings", json={"model": "mm-index", "input": ["x", "y"]})
        assert r.status_code == 200 and len(r.json()["data"]) == 2
    finally:
        g.gw.stop()


def test_media_is_refused_by_a_text_contract_a_text_model_and_unlisted_modalities(mm):
    g = _mm_gateway(mm)
    try:
        n = len(mm.embedding_requests)
        r = g.client.post("/v1/embeddings", json={"model": "text-index", "input": [IMG]})
        assert r.status_code == 400 and r.json()["error"]["code"] == "unsupported_contract_option" and "text contract" in r.text
        r = g.client.post("/v1/embeddings", json={"model": "mm-index", "input": [AUDIO]})  # audio not listed in the contract
        assert r.status_code == 400 and "does not accept audio" in r.text
        r = g.client.post("/v1/embeddings", json={"model": "vllm/text-embed", "input": [IMG]})  # explicit text-only deployment
        assert r.status_code == 422 and "vision is unknown" in r.text
        for bad, code in (
            ([{"type": "image_url", "image_url": {"url": "https://example.org/x.png"}}], "unsupported_image_source"),
            ([{"type": "video_url", "video_url": {"url": "https://example.org/v.mp4"}}], "unsupported_content_type"),
            ([{"type": "input_file", "file_id": "f1"}], "unsupported_content_type"),
        ):
            r = g.client.post("/v1/embeddings", json={"model": "mm-index", "input": bad})
            assert r.status_code == 400 and r.json()["error"]["code"] == code
        assert len(mm.embedding_requests) == n, "nothing reached a backend"
    finally:
        g.gw.stop()


def test_backend_without_a_verified_wire_form_refuses_media(mm, fake):
    # 1. An OpenAI-compatible server that is not vLLM and was not declared vllm_chat.
    g = _mm_gateway(mm, multimodal_embeddings="none")
    try:
        r = g.client.post("/v1/embeddings", json={"model": "mm-index", "input": [IMG]})
        assert r.status_code == 501 and r.json()["error"]["code"] == "unsupported_backend"
        assert g.router.admission.stats()["pool:pool"]["active"] == 0
    finally:
        g.gw.stop()
    # 2. Ollama: its documented embed API is text-only, so media is refused with the exact reason.
    fake.models["embed:0.6b"].capabilities = ["embedding", "vision"]
    g = build_gateway(f"http://127.0.0.1:{fake.port}", embeddings=(EmbeddingContract(alias="idx", deployments=("ollama/embed:0.6b",), dimensions=8, modalities=("text", "image")),))
    try:
        r = g.client.post("/v1/embeddings", json={"model": "idx", "input": [IMG]})
        assert r.status_code == 501 and "accepts text" in r.text and "docs.ollama.com" in r.text
        assert g.client.post("/v1/embeddings", json={"model": "idx", "input": "plain text"}).status_code == 200
    finally:
        g.gw.stop()


# ------------------------------------------------------------------ video (vLLM-documented video_url parts)
VIDEO = {"type": "video_url", "video_url": {"url": "data:video/mp4;base64,AAAAIGZ0eXBpc29t"}}


def test_inline_video_needs_a_declared_video_capability_on_a_path_that_documents_it(afake):
    afake.models["vl:8b"] = FakeModel("vl:8b", ["completion", "vision", "video"], 65536, parameter_size="8B")
    models = (
        DeclaredModel(name="vl:8b", context_length=65536, capabilities=Capabilities(vision="supported", video_in="supported")),
        DeclaredModel(name="omni:4b", context_length=16384),
    )
    g = build_gateway(
        f"http://127.0.0.1:{afake.port}",
        backends=(
            BackendConfig(id="ollama", type="ollama", base_url=f"http://127.0.0.1:{afake.port}", resource_pool="pool"),
            BackendConfig(id="vllm", type="openai_compatible", base_url=f"http://127.0.0.1:{afake.port}", resource_pool="pool", models=models),
        ),
        deployments=(),
    )
    try:
        r = chat(g, "auto", [{"type": "text", "text": "what happens in the clip?"}, VIDEO])
        assert r.status_code == 200, r.text
        assert r.headers["x-modelsaar-deployment"] == "vllm/vl:8b"
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["requirements"]["needs_video"] is True and dec["requirements"]["tokens"]["input_estimate"] > 8192
        # Every Ollama deployment is excluded by the adapter path itself; the undeclared one by "unknown".
        assert any("video" in b for b in dec["exclusions"]["ollama/vl:8b"]) and any("video" in b for b in dec["exclusions"]["vllm/omni:4b"])
        n = len(afake.requests)
        assert chat(g, "ollama/vl:8b", [{"type": "text", "text": "x"}, VIDEO]).status_code == 422 and len(afake.requests) == n
    finally:
        g.gw.stop()


def test_video_embedding_item_through_the_vllm_form(mm):
    mm.models["mm-embed"].capabilities = ["embedding", "vision", "video"]
    models = (DeclaredModel(name="mm-embed", role="embedding", embedding_dimensions=8, identity="rev-mm-1", capabilities=Capabilities(vision="supported", video_in="supported")),)
    g = build_gateway(
        f"http://127.0.0.1:{mm.port}",
        backends=(BackendConfig(id="vllm", type="openai_compatible", base_url=f"http://127.0.0.1:{mm.port}/v1", resource_pool="pool", models=models),),
        deployments=(),
        embeddings=(EmbeddingContract(alias="clips", deployments=("vllm/mm-embed",), dimensions=8, modalities=("text", "video")),),
    )
    try:
        r = g.client.post("/v1/embeddings", json={"model": "clips", "input": ["a cat jumps", VIDEO]})
        assert r.status_code == 200 and len(r.json()["data"]) == 2
        assert mm.embedding_requests[-1] == {"model": "mm-embed", "form": "messages", "kinds": ["video_url"]}
        r = g.client.post("/v1/embeddings", json={"model": "clips", "input": [IMG]})
        assert r.status_code == 400 and "does not accept image" in r.text
    finally:
        g.gw.stop()
