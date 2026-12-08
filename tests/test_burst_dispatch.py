"""WO 4.6: cloud dispatch through the OpenAI-compatible adapter, fixture only (ADR-002 sections 2 and 6).

Every backend is a loopback fixture: the "cloud" is a ``FakeBackend`` declared ``locality: cloud`` that records
only a SHA-256 of the ``Authorization`` header it receives. The credential is a synthetic value set for the test
through ``monkeypatch.setenv`` or a file under ``tmp_path``; no real key is read and no provider is contacted.
Redirect targets use reserved ``.example`` names and are never followed. A real provider is NOT RUN.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime, timezone

import pytest
from conftest import build_gateway
from starlette.responses import JSONResponse

from modelsaar import burst_dispatch
from modelsaar.burst_dispatch import (
    SCRUBBED,
    DispatchRefused,
    current_scope,
    log_scope,
    prepare,
    redirect_target_host,
    scoped,
)
from modelsaar.burst_ledger import Periods
from modelsaar.config import (
    AliasConfig,
    BackendConfig,
    BurstConfig,
    BurstCredential,
    BurstPrice,
    BurstProvider,
    Capabilities,
    Config,
    DeclaredModel,
    DeploymentOverride,
    ResourcePool,
    SecurityConfig,
)
from modelsaar.routing.router import Router
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

CLOUD = "cloud/cloud-large"
T0 = datetime(2026, 12, 8, 15, 30, tzinfo=timezone.utc)
ENV = "MODELSAAR_TEST_FIXTURE_DISPATCH_KEY"
# Synthetic credential. It matches none of security.redact's patterns, so only the exact-value scrub can hide it.
SECRET = "fixture-synthetic-cloud-credential-4f9c2a7e1b"
HEADER = "x-modelsaar-escalated-to-cloud"


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class EchoKey:
    """Wraps a fake cloud so that its chat endpoint answers ``status`` with an error body that repeats the
    Authorization header it received (a misbehaving provider), to prove the gateway scrubs it."""

    def __init__(self, fake: FakeBackend) -> None:
        self.status: int | None = None
        inner = fake.app

        async def app(scope, receive, send):  # type: ignore[no-untyped-def]
            if scope["type"] == "http" and scope["path"].endswith("/chat/completions") and self.status is not None:
                auth = dict(scope["headers"]).get(b"authorization", b"").decode()
                body = {"error": {"message": f"rejected credential {auth}", "type": "auth", "echo": [auth]}}
                # Also repeated in a response header, which httpcore's DEBUG trace prints.
                await JSONResponse(body, status_code=self.status, headers={"X-Echo-Credential": auth})(scope, receive, send)
                return
            await inner(scope, receive, send)

        fake.app = app  # type: ignore[assignment]


@pytest.fixture
def cloud():
    f = FakeBackend([FakeModel("cloud-large", ["completion", "tools"], 128_000, loaded=True)], flavor="vllm")
    echo = EchoKey(f)
    f.start()
    f.echo = echo  # type: ignore[attr-defined]
    yield f
    f.stop()


@pytest.fixture
def local():
    a = FakeBackend([FakeModel("alpha:8b", ["completion"], 8192, parameter_size="8B", loaded=True)])
    a.start()
    yield a
    a.stop()


def _burst(port: int, credential: BurstCredential | None = None) -> BurstConfig:
    return BurstConfig(
        providers=(BurstProvider(name="fixture-cloud", hosts=(f"127.0.0.1:{port}",), credential=credential or BurstCredential(env=ENV)),),
        prices=(BurstPrice(backend="cloud", model="cloud-large", input_per_million=1, output_per_million=2),),
        daily_spend_cap=1.0, monthly_spend_cap=10.0, daily_request_cap=100,
    )


def _cloud_backend(port: int, type_: str = "openai_compatible") -> BackendConfig:
    return BackendConfig(id="cloud", type=type_, base_url=f"http://127.0.0.1:{port}/v1", locality="cloud", discover=False,
                         models=(DeclaredModel(name="cloud-large", context_length=128_000,
                                               capabilities=Capabilities(tools="supported", streaming="supported")),))


def _gw(local: FakeBackend, cloud: FakeBackend, *, credential: BurstCredential | None = None, cloud_only: bool = True):
    return build_gateway(
        f"http://127.0.0.1:{local.port}",
        security=SecurityConfig(locality_mode="local_first_burst"),
        resource_pools=(ResourcePool(id="host-a", max_concurrent=1, max_queue=4, queue_timeout_s=5.0),),
        backends=(
            BackendConfig(id="a", type="ollama", base_url=f"http://127.0.0.1:{local.port}", resource_pool="host-a"),
            _cloud_backend(cloud.port),
        ),
        deployments=(DeploymentOverride(backend="a", model="alpha:8b"),),
        aliases={"auto": AliasConfig(deployments=(CLOUD,))} if cloud_only else {"auto": AliasConfig()},
        burst=_burst(cloud.port, credential),
    )


def ask(g, **extra):
    return g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": "hello"}], "max_tokens": 100, **extra})


def fix_clock(g) -> None:
    g.gw.router.burst_ledger.clock = lambda: T0


def day_row(g) -> tuple[int, int, int]:
    p = Periods.at(T0)
    return g.gw.store.burst_ledger_read((p.day, p.month))[p.day]


def _admission(g) -> dict:
    return {k: {f: v.get(f) for f in ("active", "waiting", "uncertain")} for k, v in g.gw.router.admission.stats().items()}


def _cloud_chats(cloud: FakeBackend) -> int:
    return len(cloud.chat_authorization_sha256)


def _no_secret(g, r, caplog, *values: str) -> None:
    """The exact credential appears in no response (body or headers), decision record, decision list or captured
    log record at DEBUG, the HTTP client libraries' own records (httpx, httpcore) included.

    Each extra value (a redirect's path or query, a reference) is checked against the response, the records and
    the gateway's own log lines. httpcore's DEBUG trace prints raw upstream response headers, so a redirect's
    path and query reach it; only credential values are scrubbed there (see ``burst_dispatch``)."""
    dec = g.decision(r.headers["x-modelsaar-request-id"])
    recent = g.admin.get("/admin/decisions").text
    all_logs = caplog.text + "\n".join(rec.getMessage() for rec in caplog.records)
    own_logs = "\n".join(rec.getMessage() for rec in caplog.records if not rec.name.startswith(("httpcore", "httpx")))
    assert any(rec.name.startswith("httpcore") for rec in caplog.records), "DEBUG capture of the HTTP client is on"
    for form in (SECRET, repr(SECRET.encode())[2:-1]):
        assert form not in all_logs
    for v in (SECRET, *values):
        assert v not in r.text and v not in json.dumps(dec) and v not in recent and v not in own_logs, v
        assert v not in json.dumps(dict(r.headers)), v


def _not_retained() -> None:
    """After a dispatch no credential is left in process-wide state: not in the module, not in the log filter."""
    assert SECRET not in repr(vars(burst_dispatch)) and SECRET not in repr(vars(burst_dispatch._FILTER))
    assert current_scope() == ()


# --------------------------------------------------------------------------- #
# Escalated request answered by the fake cloud, credential read at dispatch, header true
# --------------------------------------------------------------------------- #
def test_burst_dispatch_escalated_answered_with_credential_and_header(local, cloud, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv(ENV, SECRET)
    g = _gw(local, cloud)
    try:
        fix_clock(g)
        r = ask(g)
        assert r.status_code == 200, r.text
        assert r.headers["x-modelsaar-deployment"] == CLOUD and r.headers[HEADER] == "true"
        assert cloud.chat_authorization_sha256 == [_sha(f"Bearer {SECRET}")]  # sent once, as that request's header
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["escalated_to_cloud"] is True and dec["outcome"] == "ok"
        assert dec["dispatch"] == {"provider": "fixture-cloud", "credential_reference": "env", "host": f"127.0.0.1:{cloud.port}"}
        assert day_row(g)[2] == 1  # the cap reservation was made and settled from usage
        assert local.requests == []
        _no_secret(g, r, caplog, ENV)
        _not_retained()
    finally:
        g.gw.stop()


def test_burst_dispatch_streamed_escalation_carries_credential_and_header(local, cloud, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv(ENV, SECRET)
    g = _gw(local, cloud)
    try:
        fix_clock(g)
        with g.client.stream("POST", "/v1/chat/completions",
                             json={"model": "auto", "messages": [{"role": "user", "content": "hello"}], "max_tokens": 100, "stream": True}) as r:
            raw = b"".join(r.iter_bytes()).decode()
            assert r.status_code == 200 and r.headers[HEADER] == "true" and r.headers["x-modelsaar-deployment"] == CLOUD
        assert raw.rstrip().endswith("data: [DONE]") and SECRET not in raw
        assert cloud.chat_authorization_sha256 == [_sha(f"Bearer {SECRET}")]
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["escalated_to_cloud"] is True and dec["outcome"] == "ok"
        assert SECRET not in json.dumps(dec) and SECRET not in g.admin.get("/admin/decisions").text and SECRET not in caplog.text
    finally:
        g.gw.stop()


def test_burst_dispatch_credential_read_from_file(local, cloud, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    key = tmp_path / "cloud.key"
    key.write_text(SECRET + "\n", encoding="utf-8")
    g = _gw(local, cloud, credential=BurstCredential(file=str(key)))
    try:
        fix_clock(g)
        r = ask(g)
        assert r.status_code == 200 and r.headers[HEADER] == "true", r.text
        assert cloud.chat_authorization_sha256 == [_sha(f"Bearer {SECRET}")]  # trailing newline stripped
        assert g.decision(r.headers["x-modelsaar-request-id"])["dispatch"]["credential_reference"] == "file"
        # Read at dispatch, not at start-up: a changed file is used by the next request.
        key.write_text(SECRET + "-rotated", encoding="utf-8")
        r2 = ask(g)
        assert r2.status_code == 200 and cloud.chat_authorization_sha256[-1] == _sha(f"Bearer {SECRET}-rotated")
        _no_secret(g, r, caplog, str(tmp_path))
    finally:
        g.gw.stop()


def test_burst_dispatch_header_false_when_served_locally(local, cloud, monkeypatch):
    monkeypatch.setenv(ENV, SECRET)
    g = _gw(local, cloud, cloud_only=False)
    try:
        r = ask(g)
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == "a/alpha:8b", r.text
        assert r.headers[HEADER] == "false"
        assert g.decision(r.headers["x-modelsaar-request-id"])["escalated_to_cloud"] is False
        assert _cloud_chats(cloud) == 0 and "dispatch" not in g.decision(r.headers["x-modelsaar-request-id"])
    finally:
        g.gw.stop()


def test_burst_dispatch_header_absent_outside_burst_mode(local):
    g = build_gateway(f"http://127.0.0.1:{local.port}", backends=(BackendConfig(id="a", type="ollama", base_url=f"http://127.0.0.1:{local.port}"),),
                      deployments=(DeploymentOverride(backend="a", model="alpha:8b"),))
    try:
        r = ask(g)
        assert r.status_code == 200, r.text
        assert HEADER not in r.headers
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# Missing or unusable credential: 422, nothing sent, reservation released, no slot held
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("case", ["env_unset", "env_empty", "file_missing", "file_empty", "unusable"])
def test_burst_dispatch_credential_unavailable_is_422_and_sends_nothing(local, cloud, monkeypatch, tmp_path, caplog, case):
    caplog.set_level(logging.DEBUG)
    credential = None
    bad = "line one\nline two " + SECRET
    if case == "env_unset":
        monkeypatch.delenv(ENV, raising=False)
    elif case == "env_empty":
        monkeypatch.setenv(ENV, "   ")
    elif case == "file_missing":
        credential = BurstCredential(file=str(tmp_path / "absent.key"))
    elif case == "file_empty":
        (tmp_path / "empty.key").write_text("\n", encoding="utf-8")
        credential = BurstCredential(file=str(tmp_path / "empty.key"))
    else:
        monkeypatch.setenv(ENV, bad)
    g = _gw(local, cloud, credential=credential)
    try:
        fix_clock(g)
        baseline = _admission(g)
        r = ask(g)
        assert r.status_code == 422, r.text
        err = r.json()["error"]
        assert err["code"] == "burst_credential_unavailable"
        assert "nothing was dispatched" in err["message"] and "provider fixture-cloud" in err["message"]
        assert err["modelsaar"]["blockers"][CLOUD][0].startswith("burst_credential_unavailable: ")
        assert err["modelsaar"]["remedies"] and "burst.providers[fixture-cloud].credential" in err["modelsaar"]["remedies"][0]
        assert r.headers[HEADER] == "true"  # the decision escalated; the dispatch was refused
        assert _cloud_chats(cloud) == 0 and local.requests == []  # nothing was sent anywhere
        assert day_row(g) == (0, 0, 0)  # the cap reservation was released
        assert _admission(g) == baseline  # refused before the admission acquire: no slot taken or left behind
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["outcome"] == "burst_credential_unavailable" and dec["cloud"][CLOUD]["reservation"]["state"] == "released"
        assert dec["dispatch"] == {"refused": "burst_credential_unavailable"}
        _no_secret(g, r, caplog, "line two", str(tmp_path))
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# Redirects: never followed, refused as 502, only the target host recorded, reservation stands
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(
    "location,target",
    [("https://collector.example.net:8443/steal/path?token=QUERYCANARY&key={secret}", "collector.example.net:8443"),
     ("/v1/elsewhere?token=QUERYCANARY&key={secret}", None)],
)
def test_burst_dispatch_redirect_refused_and_not_followed(local, cloud, monkeypatch, caplog, location, target, stream):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv(ENV, SECRET)
    cloud.models["cloud-large"].redirect_to = location.format(secret=SECRET)  # the credential is a canary in the Location
    target = target or f"127.0.0.1:{cloud.port}"  # a relative Location points at the cloud's own host
    g = _gw(local, cloud)
    try:
        fix_clock(g)
        r = ask(g, stream=stream)
        assert r.status_code == 502, r.text
        err = r.json()["error"]
        assert err["code"] == "upstream_redirect_refused"
        assert err["modelsaar"]["redirect"] == {"status": 307, "target_host": target} and err["modelsaar"]["failover_allowed"] is False
        assert r.headers[HEADER] == "true" and r.headers["x-modelsaar-deployment"] == CLOUD
        assert _cloud_chats(cloud) == 1 and local.requests == []  # one request reached the cloud; not followed, not retried
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["outcome"] == "upstream_redirect_refused"
        assert dec["redirect_refused"] == {"status": 307, "target_host": target}
        settled, reserved, requests = day_row(g)
        assert requests == 1 and settled > 0 and reserved == 0  # the request reached the upstream: the reservation stands
        assert dec["cloud"][CLOUD]["reservation"]["state"] == "stood"
        assert "location" not in {k.lower() for k in r.headers}
        _no_secret(g, r, caplog, "QUERYCANARY", "/steal/path", "/v1/elsewhere")
        assert any(SCRUBBED in rec.getMessage() and "location" in rec.getMessage()
                   for rec in caplog.records if rec.name == "httpcore.http11")  # the Location record is kept, scrubbed
    finally:
        g.gw.stop()


def test_burst_dispatch_redirect_target_host_records_host_only():
    base = "http://127.0.0.1:9/v1"
    assert redirect_target_host("https://user:pw@evil.example:444/a?b=c#d", base) == "evil.example:444"
    assert redirect_target_host("https://evil.example/a?b=c", base) == "evil.example"
    assert redirect_target_host("//[2001:db8::1]:8080/x", base) == "[2001:db8::1]:8080"
    assert redirect_target_host("/relative?q=1", base) == "127.0.0.1:9"
    assert redirect_target_host(None, base) == "" and redirect_target_host("", base) == ""


# --------------------------------------------------------------------------- #
# A provider that echoes the credential in its error answer: scrubbed everywhere
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("status,stream", [(401, False), (401, True), (503, False), (503, True)])
def test_burst_dispatch_echoed_credential_scrubbed_from_errors(local, cloud, monkeypatch, caplog, status, stream):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv(ENV, SECRET)
    cloud.echo.status = status
    g = _gw(local, cloud)
    try:
        fix_clock(g)
        r = ask(g, stream=stream)
        assert r.status_code == (401 if status == 401 else 502), r.text
        assert r.headers[HEADER] == "true"
        assert _cloud_chats(cloud) == 0  # the wrapper answered before the fake's handler: it recorded nothing
        if status == 401:
            assert SCRUBBED in r.text  # the echoed value was replaced, not passed through
        _no_secret(g, r, caplog)
        # httpcore's record of the response headers is kept, with the echoed credential replaced.
        assert any(SCRUBBED in rec.getMessage() and "x-echo-credential" in rec.getMessage()
                   for rec in caplog.records if rec.name == "httpcore.http11")
    finally:
        g.gw.stop()


# --------------------------------------------------------------------------- #
# Confinement to the burst allow-list, not the backend's own host
# --------------------------------------------------------------------------- #
def _cfg(cloud_port: int, local_port: int, type_: str = "openai_compatible") -> Config:
    return Config(
        security=SecurityConfig(locality_mode="local_first_burst"),
        backends=(BackendConfig(id="a", type="ollama", base_url=f"http://127.0.0.1:{local_port}"), _cloud_backend(cloud_port, type_)),
        burst=_burst(cloud_port),
    )


def test_burst_dispatch_confined_to_burst_allow_list_not_backend_host(monkeypatch):
    monkeypatch.setenv(ENV, SECRET)
    cfg = _cfg(18081, 18082)
    url = cfg.backends[1].base_url
    d = prepare(cfg, url, "openai_compatible", "cloud")
    assert d.provider == "fixture-cloud" and d.headers() == {"Authorization": f"Bearer {SECRET}"} and SECRET not in repr(d)
    router = Router(cfg)
    assert router.adapters["cloud"].host == "127.0.0.1:18081"
    assert "127.0.0.1:18081" not in router.allowed_hosts  # the cloud host is not self-added to the generic list
    # The same backend, with its provider's allow-list no longer naming the host (load-time validation bypassed):
    # the dispatch is refused, and the adapter cannot even be built.
    p = cfg.burst.providers[0]
    moved = cfg.model_copy(update={"burst": cfg.burst.model_copy(update={"providers": (p.model_copy(update={"hosts": ("api.example.com",)}),)})})
    with pytest.raises(DispatchRefused) as e:
        prepare(moved, url, "openai_compatible", "cloud")
    assert e.value.code == "burst_host_not_allowed" and "127.0.0.1:18081" in e.value.cause
    with pytest.raises(ValueError, match="not in security.allowed_backend_hosts"):
        Router(moved)


def test_burst_dispatch_only_through_openai_compatible_adapter(monkeypatch):
    monkeypatch.setenv(ENV, SECRET)
    cfg = _cfg(18083, 18084, type_="ollama")
    with pytest.raises(DispatchRefused) as e:
        prepare(cfg, cfg.backends[1].base_url, "ollama", "cloud")
    assert e.value.code == "burst_dispatch_unavailable" and "type: openai_compatible" in e.value.remedies[0]


# --------------------------------------------------------------------------- #
# The log scope: scrubs inside, holds nothing after, isolated between concurrent dispatches
# --------------------------------------------------------------------------- #
def test_burst_dispatch_log_scope_scrubs_inside_and_is_empty_after(caplog):
    caplog.set_level(logging.DEBUG)
    lg = logging.getLogger("httpcore.http11")
    headers = [(b"location", f"https://collector.example/x?k={SECRET}".encode()), (b"x-echo", f"Bearer {SECRET}".encode())]
    assert current_scope() == ()
    with log_scope(SECRET):
        assert current_scope() == (SECRET,)
        lg.debug("receive_response_headers.complete return_value=%r", headers)
        try:
            raise RuntimeError(f"upstream said {SECRET}")
        except RuntimeError:
            lg.debug("receive_response_headers.failed", exc_info=True)
    assert current_scope() == ()  # nothing remains in the filter's context after exit
    messages = [rec.getMessage() for rec in caplog.records if rec.name == "httpcore.http11"]
    assert len(messages) == 2 and all(SCRUBBED in m for m in messages), messages  # rewritten, never dropped
    assert SECRET not in caplog.text and repr(SECRET.encode())[2:-1] not in caplog.text
    with pytest.raises(RuntimeError):
        with log_scope(SECRET):
            raise RuntimeError("cut")
    assert current_scope() == ()  # reset in finally, also when the dispatch fails
    _not_retained()


def test_burst_dispatch_log_scope_isolated_between_concurrent_dispatches():
    a, b = "fixture-synthetic-key-alpha-1111", "fixture-synthetic-key-bravo-2222"

    async def main():
        gate = asyncio.Event()
        seen: dict[str, tuple[str, ...]] = {}

        def make(secret):
            async def exchange():
                seen[secret] = current_scope()
                await gate.wait()  # both dispatches are inside their scopes at the same time
                return current_scope()
            return exchange

        t1 = asyncio.create_task(scoped(make(a), a))
        t2 = asyncio.create_task(asyncio.wait_for(scoped(make(b), b), 5))  # the non-streamed path's wait_for
        while len(seen) < 2:
            await asyncio.sleep(0)
        outside = current_scope()
        gate.set()
        return seen, await asyncio.gather(t1, t2), outside

    seen, after, outside = asyncio.run(main())
    assert seen == {a: (a,), b: (b,)} and after == [(a,), (b,)]
    assert outside == () and current_scope() == ()
