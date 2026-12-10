"""WO 1.9: `security.trust_loopback` on the request path. With the setting on, an API request whose TCP peer is
127.0.0.1 and that carries no credential is served as the one shared caller ``loopback-trusted``; a wrong
key, any other peer, forwarding headers and admin routes are unaffected; every decision record such a request
produces says ``"caller": "loopback-trusted"`` and holds no prompt or completion text.

Every test name contains both ``trust_loopback`` and ``authentication`` (``pytest -k "trust_loopback or
authentication"``)."""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest
from conftest import build_gateway, make_models
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from modelsaar import config as config_mod
from modelsaar import server as server_mod
from modelsaar.config import (
    Config,
    ConversationsConfig,
    FreeTextEnsembleConfig,
    GuardrailPipelineConfig,
    PipelinesConfig,
    ProtocolsConfig,
    ResponsesStoreConfig,
    SecurityConfig,
)
from modelsaar.protocol.openai import parse_chat_request
from modelsaar.routing.decision import Decision
from modelsaar.security import LOOPBACK_CALLER, loopback_trusted, recorded_caller
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

PRIVATE = "the-user-typed-this-PRIVATE-sentence-wo19"
PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
CHOICE = {
    "type": "choice",
    "instructions": "Which label fits this ticket?",
    "criteria": {"bug": "Software errors", "billing": "Payments and refunds"},
}
CHAT = {"model": "auto", "messages": [{"role": "user", "content": PRIVATE}]}
FORGED = (
    {"X-Forwarded-For": "127.0.0.1"},
    {"X-Real-IP": "127.0.0.1"},
    {"Forwarded": "for=127.0.0.1"},
    {"X-Forwarded-For": "127.0.0.1", "X-Real-IP": "127.0.0.1", "Forwarded": "for=127.0.0.1;proto=http"},
)
REMOTE_PEERS = (("192.168.1.20", 5555), ("10.0.0.5", 40000), ("::1", 5555), ("127.0.0.2", 5555))


@pytest.fixture
def no_container(monkeypatch):
    monkeypatch.setattr(config_mod, "container_signals", lambda: [])


@pytest.fixture
def lfake():
    f = FakeBackend(
        [
            *make_models(),
            FakeModel("granite4.1-guardian:8b", ["completion"], 8192, parameter_size="8B"),
            FakeModel("glm-ocr:latest", ["completion", "vision"], 8192, parameter_size="0.9B"),
            FakeModel("decider:9b", ["decision"], 8192, parameter_size="9B", loaded=True, decides="bug"),
        ]
    )
    f.start()
    yield f
    f.stop()


def start(lfake, trust: bool):
    return build_gateway(
        f"http://127.0.0.1:{lfake.port}",
        security=SecurityConfig(trust_loopback=trust),
        protocols=ProtocolsConfig(
            responses_store=ResponsesStoreConfig(enabled=True),
            conversations=ConversationsConfig(enabled=True),
        ),
        pipelines=PipelinesConfig(
            guardrail=GuardrailPipelineConfig(criteria={"profanity": "The text contains MARKER-profanity."}),
            free_text_ensemble=FreeTextEnsembleConfig(enabled=True),
        ),
    )


@pytest.fixture
def on(no_container, lfake):
    g = start(lfake, True)
    yield g
    g.gw.stop()


@pytest.fixture
def off(lfake):
    g = start(lfake, False)
    yield g
    g.gw.stop()


def keyless(g, **headers) -> httpx.Client:
    """A client on a real loopback connection (TCP peer 127.0.0.1) that sends no credential."""
    return httpx.Client(base_url=g.url, headers=headers, timeout=30)


def asgi(app, peer: tuple[str, int], method: str, path: str, **kw) -> httpx.Response:
    """One request through the ASGI app with the scope's ``client`` set to ``peer`` (no socket involved)."""

    async def go() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=peer), base_url="http://gateway"
        ) as c:
            return await c.request(method, path, **kw)

    return asyncio.run(go())


def record_of(g, response: httpx.Response) -> dict:
    """The decision record a response names, through the admin API, checked against the state database."""
    rid = response.headers["x-modelsaar-request-id"]
    dec = g.decision(rid)
    assert dec == g.router.store.get_decision(rid)
    return dec


def assert_no_content(record: dict, *texts: str) -> None:
    raw = json.dumps(record)
    for t in texts:
        assert t and t not in raw, f"{t!r} is in the decision record"


# --------------------------------------------------------------------------- #
# The rule itself
# --------------------------------------------------------------------------- #
def test_trust_loopback_authentication_rule_needs_the_setting_the_peer_and_no_credential(no_container):
    on = Config.model_validate({"security": {"trust_loopback": True}})
    off = Config()
    assert loopback_trusted(on, {}, "127.0.0.1") is True
    assert (
        loopback_trusted(
            on,
            {"x-forwarded-for": "10.0.0.9", "x-real-ip": "10.0.0.9", "forwarded": "for=10.0.0.9"},
            "127.0.0.1",
        )
        is True
    )
    assert loopback_trusted(off, {}, "127.0.0.1") is False
    for peer in ("::1", "127.0.0.2", "localhost", "0.0.0.0", "192.168.1.20", "", None):
        assert loopback_trusted(on, {}, peer) is False, peer
        assert (
            loopback_trusted(
                on,
                {"x-forwarded-for": "127.0.0.1", "x-real-ip": "127.0.0.1", "forwarded": "for=127.0.0.1"},
                peer,
            )
            is False
        ), peer
    for headers in (
        {"authorization": "Bearer msk_wrong"},
        {"Authorization": ""},
        {"AUTHORIZATION": "Basic eDp5"},
        {"x-api-key": "msk_wrong"},
        {"X-Api-Key": ""},
    ):
        assert loopback_trusted(on, headers, "127.0.0.1") is False, headers
    assert recorded_caller(LOOPBACK_CALLER) == LOOPBACK_CALLER == "loopback-trusted"
    for keyed in ("0123456789ab", "admin", "explain", "console-dry-run", ""):
        assert recorded_caller(keyed) == "", keyed


# --------------------------------------------------------------------------- #
# Acceptance: keyless from 127.0.0.1 → 200 with the setting on, 401 with it off
# --------------------------------------------------------------------------- #
def test_trust_loopback_authentication_keyless_chat_from_127_0_0_1_is_served_and_recorded(on):
    with keyless(on) as c:
        r = c.post("/v1/chat/completions", json=CHAT)
        assert r.status_code == 200, r.text
        answer = r.json()["choices"][0]["message"]["content"]
        assert c.get("/v1/models").status_code == 200
    dec = record_of(on, r)
    assert dec["caller"] == "loopback-trusted" and dec["outcome"] == "ok" and dec["endpoint"] == "chat"
    assert_no_content(dec, PRIVATE, answer)


def test_trust_loopback_authentication_same_keyless_request_with_the_setting_off_is_401(off):
    with keyless(off) as c:
        for r in (c.post("/v1/chat/completions", json=CHAT), c.get("/v1/models")):
            assert r.status_code == 401 and r.json()["error"]["code"] == "authentication_error", r.text
    assert off.gw.cfg.security.trust_loopback is False


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer msk_this-key-does-not-exist-0123456789"},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": ""},
        {"x-api-key": "msk_this-key-does-not-exist-0123456789"},
        {"x-api-key": ""},
    ],
    ids=["wrong_bearer", "basic", "empty_authorization", "wrong_x_api_key", "empty_x_api_key"],
)
def test_trust_loopback_authentication_a_wrong_credential_from_loopback_stays_401(on, headers):
    with keyless(on, **headers) as c:
        for r in (c.post("/v1/chat/completions", json=CHAT), c.get("/v1/models")):
            assert r.status_code == 401 and r.json()["error"]["code"] == "authentication_error", r.text


def test_trust_loopback_authentication_valid_keys_keep_their_own_identity(on):
    for key in (on.api_key, on.admin_key):
        r = httpx.post(
            on.url + "/v1/chat/completions", json=CHAT, headers={"Authorization": f"Bearer {key}"}, timeout=30
        )
        assert r.status_code == 200, r.text
        assert "caller" not in record_of(on, r), "records of keyed requests are unchanged"


# --------------------------------------------------------------------------- #
# Admin routes always need the admin key
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "method, path, body",
    [
        ("GET", "/admin/status", None),
        ("GET", "/admin/decisions", None),
        ("GET", "/admin/decisions/feed", None),
        ("POST", "/admin/refresh", None),
        ("POST", "/admin/explain", CHAT),
        ("GET", "/admin/learning", None),
        ("GET", "/admin/lifecycle", None),
        ("GET", "/admin/hosted-tools", None),
        ("GET", "/admin/console/dashboard", None),
        ("GET", "/admin/console/requests", None),
        ("GET", "/admin/console/settings", None),
        ("POST", "/admin/console/settings/preview", {"changes": {"routing.load.mode": "prefer"}}),
    ],
)
def test_trust_loopback_authentication_admin_routes_still_need_the_admin_key(on, method, path, body):
    kw = {"json": body} if body is not None else {}
    for headers in ({}, {"Authorization": f"Bearer {on.api_key}"}):
        with keyless(on, **headers) as c:
            r = c.request(method, path, **kw)
            assert r.status_code == 403 and r.json()["error"]["code"] == "permission_error", (headers, r.text)
    assert on.admin.get("/admin/status").status_code == 200


def test_trust_loopback_authentication_cluster_jobs_still_need_a_key(on):
    with keyless(on) as c:
        r = c.post("/v1/cluster/jobs", json=CHAT, headers={"Idempotency-Key": "k1"})
        assert r.status_code == 401 and r.json()["error"]["code"] == "authentication_error", r.text


# --------------------------------------------------------------------------- #
# Forwarding headers
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("peer", REMOTE_PEERS, ids=[p[0] for p in REMOTE_PEERS])
def test_trust_loopback_authentication_forged_forwarding_headers_gain_no_trust(on, peer):
    app = on.gw.app
    for headers in ({}, *FORGED):
        for method, path, kw in (("POST", "/v1/chat/completions", {"json": CHAT}), ("GET", "/v1/models", {})):
            r = asgi(app, peer, method, path, headers=headers, **kw)
            assert r.status_code == 401 and r.json()["error"]["code"] == "authentication_error", (
                peer,
                headers,
                r.text,
            )
    # The same transport with the peer 127.0.0.1 is served: the refusals above are about the peer.
    assert asgi(app, ("127.0.0.1", 5555), "GET", "/v1/models").status_code == 200


def test_trust_loopback_authentication_real_loopback_peer_stays_the_tcp_peer(on, off):
    """A real connection from 127.0.0.1 that claims another address in every forwarding header is still the
    peer 127.0.0.1: uvicorn's proxy-header rewriting is off while the setting is on."""
    assert on.gw._server.config.proxy_headers is False
    assert off.gw._server.config.proxy_headers is True, "unchanged with the setting off"
    claims = {"X-Forwarded-For": "10.0.0.9", "X-Real-IP": "10.0.0.9", "Forwarded": "for=10.0.0.9"}
    with keyless(on, **claims) as c:
        assert c.get("/v1/models").status_code == 200
        r = c.post("/v1/chat/completions", json=CHAT)
        assert r.status_code == 200, r.text
    assert record_of(on, r)["caller"] == "loopback-trusted"
    # Control: with uvicorn's rewriting in front (its default), the same claim would have replaced the peer.
    rewriting = ProxyHeadersMiddleware(on.gw.app, trusted_hosts="127.0.0.1")
    assert (
        asgi(
            rewriting, ("127.0.0.1", 5555), "GET", "/v1/models", headers={"X-Forwarded-For": "10.0.0.9"}
        ).status_code
        == 401
    )
    assert (
        asgi(
            on.gw.app, ("127.0.0.1", 5555), "GET", "/v1/models", headers={"X-Forwarded-For": "10.0.0.9"}
        ).status_code
        == 200
    )


# --------------------------------------------------------------------------- #
# Decision records on every path
# --------------------------------------------------------------------------- #
def test_trust_loopback_authentication_every_routed_endpoint_records_the_caller(on):
    requests = [
        ("chat", "/v1/chat/completions", CHAT),
        ("responses", "/v1/responses", {"model": "auto", "input": PRIVATE}),
        (
            "messages",
            "/v1/messages",
            {"model": "auto", "max_tokens": 64, "messages": [{"role": "user", "content": PRIVATE}]},
        ),
        ("embeddings", "/v1/embeddings", {"model": "ollama/embed:0.6b", "input": PRIVATE}),
        ("decisions", "/v1/decisions", {"model": "auto", "state": PRIVATE, "questions": {"label": CHOICE}}),
        (
            "guardrails",
            "/v1/guardrails",
            {"model": "auto", "messages": [{"role": "user", "content": PRIVATE}], "criteria": "profanity"},
        ),
        ("ocr", "/v1/ocr", {"model": "auto", "image": PNG}),
    ]
    with keyless(on) as c:
        for endpoint, path, body in requests:
            r = c.post(path, json=body)
            assert r.status_code == 200, (endpoint, r.text)
            dec = record_of(on, r)
            assert dec["caller"] == "loopback-trusted" and dec["endpoint"] == endpoint, (endpoint, dec)
            assert_no_content(dec, PRIVATE)


def test_trust_loopback_authentication_refused_routing_records_the_caller(on):
    """A routing refusal (no eligible deployment) is recorded with the caller too."""
    with keyless(on) as c:
        r = c.post(
            "/v1/chat/completions",
            json={
                **CHAT,
                "model": "ollama/plain:3b",
                "tools": [{"type": "function", "function": {"name": "f", "parameters": {"type": "object"}}}],
            },
        )
        assert r.status_code == 422, r.text
        dec = record_of(on, r)
        assert dec["caller"] == "loopback-trusted" and dec["outcome"] == "no_eligible", dec
        assert_no_content(dec, PRIVATE)


def test_trust_loopback_authentication_server_fallback_records_carry_the_caller(on, monkeypatch):
    state = on.gw.app.state.gw
    # _chat_core's own record when the deadline passed before routing (the hosted-tools loop's path).
    for caller, expected in ((LOOPBACK_CALLER, "loopback-trusted"), ("0123456789ab", None)):
        body = {"model": "auto", "messages": [{"role": "user", "content": PRIVATE}]}
        resp = asyncio.run(
            server_mod._chat_core(
                state, state.router, caller, {}, body, parse_chat_request(body), deadline=time.monotonic() - 1
            )
        )
        assert resp.status_code == 504
        dec = on.router.store.get_decision(resp.headers["x-modelsaar-request-id"])
        assert dec["outcome"] == "deadline" and dec.get("caller") == expected, dec
        assert_no_content(dec, PRIVATE)
    # The ensemble's own record when its deadline runs out while routing.
    monkeypatch.setattr(server_mod, "time_left", lambda deadline: 0.0)
    with keyless(on) as c:
        r = c.post("/v1/ensemble", json={**CHAT, "method": "select"})
    assert r.status_code == 424 and r.json()["error"]["code"] == "ensemble_deadline", r.text
    dec = record_of(on, r)
    assert (
        dec["caller"] == "loopback-trusted"
        and dec["endpoint"] == "ensemble"
        and dec["outcome"] == "ensemble_deadline"
    )
    assert_no_content(dec, PRIVATE)


def test_trust_loopback_authentication_records_stay_readable_without_a_caller(on):
    assert "caller" not in Decision().as_dict() and "caller" not in Decision(caller="").as_dict()
    assert Decision(caller=LOOPBACK_CALLER).as_dict()["caller"] == "loopback-trusted"
    # A record written before the field existed is read and explained as before.
    old = {k: v for k, v in Decision(requested_model="auto", outcome="ok").as_dict().items() if k != "caller"}
    on.router.store.save_decision(old["request_id"], old)
    assert on.decision(old["request_id"]) == old
    assert on.admin.get(f"/admin/console/requests/{old['request_id']}").status_code == 200


# --------------------------------------------------------------------------- #
# One shared identity (documented)
# --------------------------------------------------------------------------- #
def test_trust_loopback_authentication_keyless_callers_share_one_identity(on):
    with keyless(on) as a, keyless(on) as b:
        stored = a.post("/v1/responses", json={"model": "auto", "input": PRIVATE, "store": True})
        assert stored.status_code == 200, stored.text
        rid = stored.json()["id"]
        conv = a.post(
            "/v1/conversations",
            json={
                "items": [
                    {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hello"}]}
                ]
            },
        )
        assert conv.status_code == 200, conv.text
        cid = conv.json()["id"]
        # Another keyless client is the same caller: it reads both.
        assert b.get(f"/v1/responses/{rid}").json() == stored.json()
        assert b.get(f"/v1/conversations/{cid}").json() == conv.json()
        # A keyed caller is someone else.
        assert on.client.get(f"/v1/responses/{rid}").status_code == 404
        assert on.client.get(f"/v1/conversations/{cid}").status_code == 404
        # And the other keyless client can delete them.
        assert b.delete(f"/v1/responses/{rid}").json()["deleted"] is True
        assert a.get(f"/v1/responses/{rid}").status_code == 404
