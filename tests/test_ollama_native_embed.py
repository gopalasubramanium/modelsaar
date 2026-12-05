"""Image and audio embeddings through Ollama's native ``POST /api/embed`` (expanded roadmap, E1).

Positive evidence for the wire form: the request type of the Ollama v0.40.16 tag (``api/types.go``,
``EmbedRequest.Input``: a string, a list of strings, a map with "text" / "image" / "audio", or a mixed
list) and the owner's measurement on the GX10 with ``embeddinggemma-2`` (issue #32, 2026-12-05). The
gateway uses it only at or above that version; everything else about an embedding request — the alias
contract's modalities, the deployment's capability, the index identity, the vector width and norm — is
checked exactly as for text. Video is not part of the native request and stays refused.
"""

from __future__ import annotations

import pytest
from conftest import build_gateway

from modelsaar.adapters.base import AdapterError
from modelsaar.adapters.ollama import OLLAMA_MEASURED_SINCE, OllamaAdapter
from modelsaar.config import BackendConfig, EmbeddingContract
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

PNG_A = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
PNG_B = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
IMG_A = {"type": "image_url", "image_url": {"url": PNG_A}}
IMG_B = {"type": "image_url", "image_url": {"url": PNG_B}}
AUDIO = {"type": "input_audio", "input_audio": {"data": "UklGRgAAAABXQVZF", "format": "wav"}}
VIDEO = {"type": "video_url", "video_url": {"url": "data:video/mp4;base64,AAAAIGZ0eXBpc29t"}}


@pytest.fixture
def ofake():
    f = FakeBackend(
        [
            FakeModel("mm-embed:latest", ["embedding", "vision", "audio"], 2048, embedding_dimensions=8),
            FakeModel("text-embed:latest", ["embedding"], 2048, embedding_dimensions=8),
            FakeModel("chat:1b", ["completion"], 8192),
        ],
        version="0.40.16",
    )
    f.native_media_embed = True
    f.start()
    yield f
    f.stop()


def _gateway(fake: FakeBackend, modalities=("text", "image", "audio"), dims=8, deployment="ollama/mm-embed:latest"):
    return build_gateway(
        f"http://127.0.0.1:{fake.port}",
        deployments=(),
        embeddings=(EmbeddingContract(alias="media-index", deployments=(deployment,), dimensions=dims, modalities=modalities),),
    )


def _native(fake: FakeBackend) -> list[dict]:
    return [r for r in fake.embedding_requests if r["form"] == "native"]


def test_measured_version_is_the_gate():
    assert OLLAMA_MEASURED_SINCE["native_media_embed"] == (0, 40, 16)
    a = OllamaAdapter(BackendConfig(id="ollama", type="ollama", base_url="http://127.0.0.1:1"), ("127.0.0.1:1",))
    for version, ok in (("0.40.16", True), ("0.41.0", True), ("0.40.15", False), ("0.32.13", False), ("0.40.16-rc1", False), ("", False)):
        a.runtime_version = version
        refusal = a._native_embed_refusal({"image", "text"})
        assert (refusal is None) is ok, version
        if refusal is not None:
            assert refusal.status == 501 and refusal.kind == "unsupported" and "measured on Ollama 0.40.16" in refusal.message
        # Video is refused on every version: the native request lists text, image and audio only.
        v = a._native_embed_refusal({"video"})
        assert isinstance(v, AdapterError) and v.status == 501 and "video embeddings are not available through an Ollama backend" in v.message


def test_mixed_text_image_audio_batch_is_one_native_request_in_one_space(ofake):
    g = _gateway(ofake)
    try:
        dep = g.router.registry.get("ollama/mm-embed:latest")
        assert dep.role == "embedding" and dep.cap("vision") == "supported" and dep.cap("audio_in") == "supported"
        r = g.client.post("/v1/embeddings", json={"model": "media-index", "input": ["a red square", IMG_A, AUDIO, {"type": "text", "text": "caption"}, IMG_B, IMG_A]})
        assert r.status_code == 200, r.text
        b = r.json()
        assert [d["index"] for d in b["data"]] == [0, 1, 2, 3, 4, 5] and all(len(d["embedding"]) == 8 for d in b["data"])
        assert b["model"] == "media-index" and r.headers["x-modelsaar-deployment"] == "ollama/mm-embed:latest"
        # One request carried everything, in order, in the native form.
        assert _native(ofake) == [{"model": "mm-embed:latest", "form": "native", "kinds": ["text", "image", "audio", "text", "image", "image"]}]
        vec = [d["embedding"] for d in b["data"]]
        assert vec[1] == vec[5] and vec[1] != vec[4] and vec[1] != vec[2] and vec[0] != vec[3]  # same input -> same vector; different -> different
        assert all(abs(sum(x * x for x in v) - 1.0) < 1e-6 for v in vec)  # the contract's unit norm holds for media too
        # A text-only request to the same alias keeps using the documented OpenAI-compatible endpoint.
        r = g.client.post("/v1/embeddings", json={"model": "media-index", "input": ["x", "y"]})
        assert r.status_code == 200 and len(_native(ofake)) == 1
    finally:
        g.gw.stop()


@pytest.mark.parametrize("version,maps", [("0.40.15", True), ("0.32.13", False), ("0.40.16-rc1", True), ("custom-build", True)])
def test_older_or_unreadable_runtime_is_refused_before_anything_is_sent(ofake, version, maps):
    """The version the runtime reports decides, not whether the endpoint would happen to accept the form."""
    ofake.version = version
    ofake.native_media_embed = maps
    g = _gateway(ofake)
    try:
        n = len(ofake.embedding_requests)
        r = g.client.post("/v1/embeddings", json={"model": "media-index", "input": ["caption", IMG_A]})
        assert r.status_code == 501 and r.json()["error"]["code"] == "unsupported_backend", r.text
        assert "measured on Ollama 0.40.16" in r.text and version in r.text
        assert len(ofake.embedding_requests) == n, "nothing reached the runtime"
        assert g.router.admission.stats()["pool:pool"]["active"] == 0  # the slot was released; nothing is assumed loaded
        assert g.client.post("/v1/embeddings", json={"model": "media-index", "input": "plain text"}).status_code == 200
    finally:
        g.gw.stop()


def test_contract_capability_and_video_gates_hold(ofake):
    # 1. The alias contract does not list audio: refused by the contract, whatever the model can do.
    g = _gateway(ofake, modalities=("text", "image"))
    try:
        n = len(ofake.embedding_requests)
        r = g.client.post("/v1/embeddings", json={"model": "media-index", "input": [AUDIO]})
        assert r.status_code == 400 and r.json()["error"]["code"] == "unsupported_contract_option" and "does not accept audio" in r.text
        assert len(ofake.embedding_requests) == n
    finally:
        g.gw.stop()
    # 2. A text-only embedding model is never given media, even when the contract (wrongly) lists it.
    g = _gateway(ofake, deployment="ollama/text-embed:latest")
    try:
        n = len(ofake.embedding_requests)
        r = g.client.post("/v1/embeddings", json={"model": "media-index", "input": [IMG_A]})
        assert r.status_code == 422 and "vision is unsupported" in r.text and len(ofake.embedding_requests) == n
    finally:
        g.gw.stop()
    # 3. Video: not in Ollama's native request. Refused even when the contract lists it and the version is new.
    g = _gateway(ofake, modalities=("text", "image", "audio", "video"))
    try:
        n = len(ofake.embedding_requests)
        r = g.client.post("/v1/embeddings", json={"model": "media-index", "input": [VIDEO]})
        assert r.status_code in (422, 501) and "video" in r.text and len(ofake.embedding_requests) == n
    finally:
        g.gw.stop()


def test_vector_contract_is_enforced_on_the_native_answer(ofake):
    # Width, before dispatch: the index was built with 16 dimensions, the model advertises 8.
    g = _gateway(ofake, dims=16)
    try:
        n = len(ofake.embedding_requests)
        r = g.client.post("/v1/embeddings", json={"model": "media-index", "input": [IMG_A]})
        assert r.status_code == 422 and len(ofake.embedding_requests) == n, r.text
    finally:
        g.gw.stop()
    # Width, on the answer: the runtime returns another width than it advertised at discovery.
    g = _gateway(ofake)
    try:
        ofake.models["mm-embed:latest"].embedding_dimensions = 12
        r = g.client.post("/v1/embeddings", json={"model": "media-index", "input": [IMG_A]})
        assert r.status_code == 502 and r.json()["error"]["code"] == "embedding_contract_violation" and "12 dimensions" in r.text, r.text
    finally:
        ofake.models["mm-embed:latest"].embedding_dimensions = 8
        g.gw.stop()
    # Count: a runtime that returns fewer vectors than inputs never yields a partial list.
    ofake.models["mm-embed:latest"].behaviour = "embed_short"
    g = _gateway(ofake)
    try:
        r = g.client.post("/v1/embeddings", json={"model": "media-index", "input": ["a", IMG_A]})
        assert r.status_code == 502 and "1 vector(s) for 2 input item(s)" in r.text
    finally:
        ofake.models["mm-embed:latest"].behaviour = "ok"
        g.gw.stop()
    # Not unit-norm although the contract says normalized: refused, as for text.
    ofake.models["mm-embed:latest"].normalize_embeddings = False
    g = _gateway(ofake)
    try:
        r = g.client.post("/v1/embeddings", json={"model": "media-index", "input": [IMG_A]})
        assert r.status_code == 502 and r.json()["error"]["code"] == "embedding_contract_violation"
    finally:
        g.gw.stop()


def test_only_inline_base64_media_is_sent(ofake):
    g = _gateway(ofake)
    try:
        n = len(ofake.embedding_requests)
        for bad in ([{"type": "image_url", "image_url": {"url": "https://example.org/cat.png"}}], [{"type": "image_url", "image_url": {"url": "data:image/svg+xml,<svg/>"}}]):
            r = g.client.post("/v1/embeddings", json={"model": "media-index", "input": bad})
            assert r.status_code == 400, r.text
        assert len(ofake.embedding_requests) == n, "the gateway fetched nothing and sent nothing"
    finally:
        g.gw.stop()


def test_index_identity_gate_applies_to_media_requests(ofake):
    """An alias pinned to a checkpoint identity serves media only from that checkpoint: a model that
    answers under the same name with another digest is not a member, and nothing is sent to it."""
    probe = _gateway(ofake)
    try:
        digest = probe.router.registry.get("ollama/mm-embed:latest").identity
        assert digest
    finally:
        probe.gw.stop()
    for identity, ok in ((digest, True), ("sha256:" + "0" * 64, False)):
        g = build_gateway(
            f"http://127.0.0.1:{ofake.port}",
            deployments=(),
            embeddings=(EmbeddingContract(alias="media-index", deployments=("ollama/mm-embed:latest",), dimensions=8, modalities=("text", "image"), identity=identity),),
        )
        try:
            n = len(ofake.embedding_requests)
            r = g.client.post("/v1/embeddings", json={"model": "media-index", "input": [IMG_A]})
            if ok:
                assert r.status_code == 200, r.text
            else:
                assert r.status_code in (404, 422) and len(ofake.embedding_requests) == n, r.text
        finally:
            g.gw.stop()
