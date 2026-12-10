"""WO 4.4: hard daily and monthly spend caps and the daily request cap on cloud burst (ADR-002 section 4).

The ledger is a table in the SQLite state store, keyed by UTC day and month, with an injected UTC clock. Each
cloud dispatch reserves its maximum cost and one request atomically before anything is sent; the reported
usage replaces the reservation afterwards; missing usage leaves it standing; a dispatch that provably sent
nothing gives it back. A cap that would be exceeded excludes the cloud candidate, and with nothing else
eligible the answer is ``422 burst_cap_exhausted`` naming the cap, its use, its reset time and the remedy.

Every backend is a loopback fixture. The "cloud" is a ``FakeBackend`` declared ``locality: cloud``; its
credential is a synthetic value set by ``monkeypatch.setenv`` (WO 4.6 reads it at dispatch and fails closed
without one), no real key is read and no provider is contacted. Redaction (WO 4.5) and host confinement,
credentials and the response header (WO 4.6) are tested in their own files; nothing here claims them, and use
with a real cloud provider is NOT RUN.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import build_gateway

from modelsaar.burst_ledger import BurstLedger, Periods, usage_tokens
from modelsaar.config import (
    AliasConfig,
    BackendConfig,
    BurstConfig,
    BurstCredential,
    BurstPrice,
    BurstProvider,
    Capabilities,
    DeclaredModel,
    DeploymentOverride,
    ResourcePool,
    SecurityConfig,
    ServerConfig,
)
from modelsaar.store import Store
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

UTC = timezone.utc
CLOUD = "cloud/cloud-large"
A, B = "a/alpha:8b", "b/beta:8b"
TOOLS = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object", "properties": {}}}}]
PROMPT = "Reply with one word: ready"
MSG = [{"role": "user", "content": PROMPT}]
PRICE = BurstPrice(backend="cloud", model="cloud-large", input_per_million=1, output_per_million=2)
T0 = datetime(2026, 12, 8, 15, 30, tzinfo=UTC)


class Clock:
    def __init__(self, t: datetime) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t


def caps(daily: float = 1.0, monthly: float = 10.0, requests: int = 100, hosts: tuple[str, ...] = ("api.example.com",)) -> BurstConfig:
    return BurstConfig(
        providers=(BurstProvider(name="fixture-cloud", hosts=hosts, credential=BurstCredential(env="MODELSAAR_TEST_FIXTURE_CLOUD_KEY_UNSET")),),
        prices=(PRICE,), daily_spend_cap=daily, monthly_spend_cap=monthly, daily_request_cap=requests,
    )


def ledger(tmp_path: Path, t: datetime = T0, name: str = "state.db") -> tuple[BurstLedger, Clock, Store]:
    clock = Clock(t)
    store = Store(tmp_path / name)
    return BurstLedger(store, clock), clock, store


def M(units: float) -> int:  # noqa: N802 - micro-units, as the ledger counts them
    return round(units * 1_000_000)


def rows(store: Store, t: datetime) -> dict[str, tuple[int, int, int]]:
    p = Periods.at(t)
    return store.burst_ledger_read((p.day, p.month))


# --------------------------------------------------------------------------- #
# Ledger unit tests (injected UTC clock)
# --------------------------------------------------------------------------- #
def test_burst_spend_cap_periods_and_reset_times():
    p = Periods.at(datetime(2026, 12, 31, 23, 59, 59, 999999, tzinfo=UTC))
    assert (p.day, p.month) == ("day:2026-12-31", "month:2026-12")
    assert p.day_resets_at == p.month_resets_at == "2027-01-01T00:00:00Z"
    p = Periods.at(datetime(2028, 2, 28, 12, tzinfo=UTC))  # leap year
    assert (p.day_resets_at, p.month_resets_at) == ("2028-02-29T00:00:00Z", "2028-03-01T00:00:00Z")
    # A clock in another zone is read as UTC: 2026-12-09 01:30 at +05:00 is 2026-12-08 20:30 UTC.
    p = Periods.at(datetime(2026, 12, 9, 1, 30, tzinfo=timezone(timedelta(hours=5))))
    assert (p.day, p.day_resets_at) == ("day:2026-12-08", "2026-12-09T00:00:00Z")
    with pytest.raises(ValueError, match="timezone-aware"):
        Periods.at(datetime(2026, 12, 8, 12))


def test_burst_spend_cap_daily_rollover(tmp_path):
    led, clock, store = ledger(tmp_path, datetime(2026, 12, 8, 23, 59, 59, 999999, tzinfo=UTC))
    burst = caps(daily=1.0, monthly=10.0)
    r1, over, _ = led.reserve(burst, CLOUD, M(0.6))
    assert r1 is not None and over == []
    r2, over, use = led.reserve(burst, CLOUD, M(0.6))
    assert r2 is None and over == ["daily_spend_cap"]
    assert use["daily_spend_cap"] == {"limit": 1.0, "used": 0.0, "reserved": 0.6, "requested": 0.6, "resets_at": "2026-12-09T00:00:00Z"}
    clock.t = datetime(2026, 12, 9, 0, 0, 0, tzinfo=UTC)  # the next UTC day
    r3, over, use = led.reserve(burst, CLOUD, M(0.6))
    assert r3 is not None and over == [] and use["daily_spend_cap"]["reserved"] == 0.0
    # Both days count toward the month.
    assert use["monthly_spend_cap"]["reserved"] == 0.6 and rows(store, clock.t)["month:2026-12"] == (0, M(1.2), 0)
    # A settlement after midnight adjusts the day the cost was reserved in, not today.
    led.reconcile(r1, M(0.1))
    assert rows(store, datetime(2026, 12, 8, tzinfo=UTC))["day:2026-12-08"] == (M(0.1), 0, 1)
    assert rows(store, clock.t)["day:2026-12-09"] == (0, M(0.6), 1)


def test_burst_spend_cap_monthly_rollover(tmp_path):
    led, clock, _ = ledger(tmp_path, datetime(2026, 12, 1, 9, tzinfo=UTC))
    burst = caps(daily=0.5, monthly=1.0)
    for day in (1, 2):  # 0.4 a day, within the daily cap; 0.8 of the month
        clock.t = datetime(2026, 12, day, 9, tzinfo=UTC)
        res, over, _ = led.reserve(burst, CLOUD, M(0.4))
        assert res is not None and over == []
        led.reconcile(res, M(0.4))
    clock.t = datetime(2026, 12, 31, 23, 0, tzinfo=UTC)
    res, over, use = led.reserve(burst, CLOUD, M(0.4))
    assert res is None and over == ["monthly_spend_cap"]
    assert use["monthly_spend_cap"] == {"limit": 1.0, "used": 0.8, "reserved": 0.0, "requested": 0.4, "resets_at": "2027-01-01T00:00:00Z"}
    # When the daily and the monthly cap would both be exceeded, the monthly one (later reset) is named first.
    res, over, _ = led.reserve(burst, CLOUD, M(0.6))
    assert res is None and over == ["monthly_spend_cap", "daily_spend_cap"]
    clock.t = datetime(2027, 1, 1, 0, 0, tzinfo=UTC)  # the next UTC month
    res, over, use = led.reserve(burst, CLOUD, M(0.4))
    assert res is not None and over == [] and use["monthly_spend_cap"]["used"] == 0.0


def test_burst_request_cap_daily_and_release(tmp_path):
    led, clock, store = ledger(tmp_path)
    burst = caps(daily=100.0, monthly=1000.0, requests=2)
    r1, _, _ = led.reserve(burst, CLOUD, 1)
    r2, _, _ = led.reserve(burst, CLOUD, 1)
    r3, over, use = led.reserve(burst, CLOUD, 1)
    assert r1 and r2 and r3 is None and over == ["daily_request_cap"]
    assert use["daily_request_cap"] == {"limit": 2, "used": 2, "reserved": 0, "requested": 1, "resets_at": "2026-12-09T00:00:00Z"}
    led.release(r2)  # nothing was sent: the request and its cost are given back
    assert rows(store, T0)["day:2026-12-08"] == (0, 1, 1)
    r4, over, _ = led.reserve(burst, CLOUD, 1)
    assert r4 is not None and over == []
    led.release(r2)  # settling twice changes nothing
    assert rows(store, T0)["day:2026-12-08"] == (0, 2, 2) and r2.state == "released"


@pytest.mark.parametrize("stores", [1, 2], ids=["one-connection", "two-connections"])
def test_burst_spend_cap_concurrent_reservations_never_exceed(tmp_path, stores):
    """32 threads race for a daily cap with room for exactly 5 reservations. With two Store connections on
    the same file (as two processes would have) the database write lock still serialises them."""
    burst = caps(daily=0.5, monthly=10.0, requests=1000)
    clock = Clock(T0)
    conns = [Store(tmp_path / "state.db") for _ in range(stores)]
    ledgers = [BurstLedger(s, clock) for s in conns]
    start = threading.Barrier(32)
    won: list[object] = []
    lock = threading.Lock()

    def one(i: int) -> None:
        start.wait()
        res, _, _ = ledgers[i % stores].reserve(burst, CLOUD, M(0.1))
        if res is not None:
            with lock:
                won.append(res)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(32)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(won) == 5
    assert rows(conns[0], T0) == {"day:2026-12-08": (0, M(0.5), 5), "month:2026-12": (0, M(0.5), 0)}


def test_burst_spend_cap_missing_usage_keeps_reservation(tmp_path):
    led, _, store = ledger(tmp_path)
    burst = caps()
    res, _, _ = led.reserve(burst, CLOUD, M(0.3))
    led.stand(res)  # usage missing
    assert res.state == "stood" and rows(store, T0)["day:2026-12-08"] == (M(0.3), 0, 1)
    led.reconcile(res, 7)  # a late usage report cannot shrink a reservation that already stood
    assert rows(store, T0)["day:2026-12-08"] == (M(0.3), 0, 1)
    res2, _, _ = led.reserve(burst, CLOUD, M(0.3))
    led.reconcile(res2, 1234)
    assert res2.state == "reconciled" and rows(store, T0)["day:2026-12-08"] == (M(0.3) + 1234, 0, 2)
    # Usage objects that are incomplete or malformed count as missing.
    assert usage_tokens({"prompt_tokens": 3, "completion_tokens": 4}) == (3, 4)
    for bad in (None, {}, {"prompt_tokens": 3}, {"prompt_tokens": 3, "completion_tokens": "4"},
                {"prompt_tokens": True, "completion_tokens": 4}, {"prompt_tokens": -1, "completion_tokens": 4}, [3, 4]):
        assert usage_tokens(bad) is None, bad


def test_burst_spend_cap_restart_preserves_counters(tmp_path):
    led, _, store = ledger(tmp_path)
    burst = caps(daily=1.0, monthly=10.0, requests=3)
    done, _, _ = led.reserve(burst, CLOUD, M(0.5))
    led.reconcile(done, M(0.25))
    in_flight, _, _ = led.reserve(burst, CLOUD, M(0.5))  # never settled: the gateway stopped mid-dispatch
    assert in_flight is not None
    store.close()
    led2, _, store2 = ledger(tmp_path)  # a new process on the same state file
    assert rows(store2, T0)["day:2026-12-08"] == (M(0.25), M(0.5), 2)
    over, use = led2.check(burst, M(0.3))
    assert over == ["daily_spend_cap"] and use["daily_spend_cap"]["used"] == 0.25 and use["daily_spend_cap"]["reserved"] == 0.5
    res, over, _ = led2.reserve(burst, CLOUD, M(0.25))  # exactly reaches the 1.0 daily spend cap: allowed
    assert res is not None and over == []
    res, over, _ = led2.reserve(burst, CLOUD, 0)  # no spend left to add; the third request is the request cap's
    assert res is None and over == ["daily_request_cap"]
    store2.close()


# --------------------------------------------------------------------------- #
# Gateway tests (loopback fixtures; the fake cloud counts every request it receives)
# --------------------------------------------------------------------------- #
class Counted:
    """A loopback fixture backend that counts every HTTP request (any path) and can drop ``usage`` from its
    non-streamed answers (a provider that reports none)."""

    def __init__(self, fake: FakeBackend) -> None:
        self.fake = fake
        self.hits: list[str] = []
        self.strip_usage = False
        inner = fake.app

        async def app(scope, receive, send):  # type: ignore[no-untyped-def]
            if scope["type"] != "http":
                return await inner(scope, receive, send)
            self.hits.append(scope["path"])
            if not self.strip_usage:
                return await inner(scope, receive, send)
            start: dict = {}
            chunks: list[bytes] = []

            async def capture(message):  # type: ignore[no-untyped-def]
                if message["type"] == "http.response.start":
                    start.update(message)
                    return
                chunks.append(message.get("body", b""))
                if message.get("more_body"):
                    return
                body = json.loads(b"".join(chunks))
                body.pop("usage", None)
                raw = json.dumps(body).encode()
                headers = [(k, v) for k, v in start["headers"] if k.lower() != b"content-length"]
                await send({**start, "headers": [*headers, (b"content-length", str(len(raw)).encode())]})
                await send({"type": "http.response.body", "body": raw})

            await inner(scope, receive, capture)

        fake.app = app  # type: ignore[assignment]

    @property
    def chat_count(self) -> int:
        return sum(1 for p in self.hits if p.endswith("/chat/completions"))


@pytest.fixture(autouse=True)
def _synthetic_cloud_credential(monkeypatch):
    """WO 4.6: a cloud dispatch reads its credential at dispatch and fails closed without one. The fixture
    provider's reference names this variable (its name predates WO 4.6); a synthetic value lets the fake cloud be
    dispatched to. No real key is read."""
    monkeypatch.setenv("MODELSAAR_TEST_FIXTURE_CLOUD_KEY_UNSET", "fixture-synthetic-not-a-real-key")


@pytest.fixture
def cloud():
    c = Counted(FakeBackend([FakeModel("cloud-large", ["completion", "tools"], 128_000, loaded=True)], flavor="vllm"))
    c.fake.start()
    yield c
    c.fake.stop()


@pytest.fixture
def hosts():
    a = FakeBackend([FakeModel("alpha:8b", ["completion"], 2048, parameter_size="8B", loaded=True)])
    b = FakeBackend([FakeModel("beta:8b", ["completion"], 2048, parameter_size="8B", loaded=True)])
    a.start()
    b.start()
    yield a, b
    a.stop()
    b.stop()


def _gw(hosts, cloud: Counted, *, daily=1.0, monthly=10.0, requests=100, cloud_only=False, state_db: str | None = None):
    """Local hosts a and b (no tools support, so a tool request makes both H) and the fake cloud. With
    ``cloud_only`` the alias names only the cloud member (L empty, ``no_local_candidate``)."""
    a, b = hosts
    burst = caps(daily, monthly, requests, hosts=(f"127.0.0.1:{cloud.fake.port}",))
    cloud_backend = BackendConfig(
        id="cloud", type="openai_compatible", base_url=f"http://127.0.0.1:{cloud.fake.port}/v1", locality="cloud", discover=False,
        max_concurrent=8,
        models=(DeclaredModel(name="cloud-large", context_length=128_000, capabilities=Capabilities(tools="supported", streaming="supported")),),
    )
    extra = {"server": ServerConfig(state_db=state_db)} if state_db else {}
    return build_gateway(
        f"http://127.0.0.1:{a.port}",
        security=SecurityConfig(locality_mode="local_first_burst"),
        resource_pools=(ResourcePool(id="host-a", max_concurrent=1, max_queue=4, queue_timeout_s=5.0),
                        ResourcePool(id="host-b", max_concurrent=1, max_queue=4, queue_timeout_s=5.0)),
        backends=(
            BackendConfig(id="a", type="ollama", base_url=f"http://127.0.0.1:{a.port}", resource_pool="host-a"),
            BackendConfig(id="b", type="ollama", base_url=f"http://127.0.0.1:{b.port}", resource_pool="host-b"),
            cloud_backend,
        ),
        deployments=(DeploymentOverride(backend="a", model="alpha:8b"), DeploymentOverride(backend="b", model="beta:8b")),
        aliases={"auto": AliasConfig(deployments=(CLOUD,))} if cloud_only else {"auto": AliasConfig()},
        burst=burst,
        **extra,
    )


def ask(g, **extra):
    return g.client.post("/v1/chat/completions", json={"model": "auto", "messages": MSG, **extra})


def decision(g, r) -> dict:
    return g.decision(r.headers["x-modelsaar-request-id"])


def ledger_rows(g, t: datetime = T0) -> dict[str, tuple[int, int, int]]:
    return rows(g.gw.store, t)


def fix_clock(g, t: datetime = T0) -> Clock:
    clock = Clock(t)
    g.gw.router.burst_ledger.clock = clock
    return clock


def test_burst_spend_cap_gateway_reserves_then_reconciles(hosts, cloud):
    g = _gw(hosts, cloud)
    try:
        fix_clock(g)
        r = ask(g, tools=TOOLS)
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == CLOUD, r.text
        assert cloud.chat_count == 1
        dec = decision(g, r)
        assert dec["escalated_to_cloud"] is True and dec["escalation_reason"] == "all_local_hard_ineligible"
        res = dec["cloud"][CLOUD]["reservation"]
        usage = r.json()["usage"]
        actual = usage["prompt_tokens"] * 1 + usage["completion_tokens"] * 2
        assert res["state"] == "reconciled" and res["output_source"] == "deployment context_length minus the input estimate"
        assert res["max_output_tokens"] == 128_000 - res["input_tokens"]
        assert res["cost"] == round((res["input_tokens"] + 2 * res["max_output_tokens"]) / 1e6, 6)
        assert res["usage"] == {"prompt_tokens": usage["prompt_tokens"], "completion_tokens": usage["completion_tokens"]}
        assert res["reconciled_cost"] == actual / 1e6
        assert dec["cloud"][CLOUD]["cap_use"]["daily_request_cap"]["used"] == 0
        assert ledger_rows(g) == {"day:2026-12-08": (actual, 0, 1), "month:2026-12": (actual, 0, 0)}
        assert PROMPT not in json.dumps(dec)  # invariant 1: metadata only
    finally:
        g.gw.stop()


def test_burst_spend_cap_gateway_request_cap_422_body(hosts, cloud):
    g = _gw(hosts, cloud, requests=1)
    try:
        fix_clock(g)
        assert ask(g, tools=TOOLS).status_code == 200
        r = ask(g, tools=TOOLS)
        assert r.status_code == 422, r.text
        err = r.json()["error"]
        assert err["code"] == "burst_cap_exhausted"
        assert err["modelsaar"]["cap"] == {
            "deployment": CLOUD, "name": "daily_request_cap", "limit": 1, "used": 1, "reserved": 0, "requested": 1,
            "resets_at": "2026-12-09T00:00:00Z", "exceeded": ["daily_request_cap"],
        }
        blockers = err["modelsaar"]["blockers"]
        assert set(blockers) == {A, B, CLOUD}  # the local H blockers and the cloud cap blocker
        assert all("tools" in " ".join(blockers[d]) for d in (A, B))
        assert blockers[CLOUD] == [
            "burst_cap_exhausted: daily_request_cap 1 would be exceeded (used 1, reserved 0, this request 1); resets at 2026-12-09T00:00:00Z"
        ]
        assert {"wait for the daily_request_cap reset at 2026-12-09T00:00:00Z (UTC)", "raise burst.daily_request_cap in the configuration"} <= set(err["modelsaar"]["remedies"])
        assert "nothing was dispatched" in err["message"] and PROMPT not in r.text
        assert cloud.chat_count == 1  # the refused request never reached the cloud
        dec = decision(g, r)
        assert dec["outcome"] == "burst_cap_exhausted" and dec["escalated_to_cloud"] is False
        assert dec["escalation_reason"] == "burst_cap_exhausted" and dec["cap_exhausted"]["name"] == "daily_request_cap"
        assert {k: v["class"] for k, v in dec["local_classification"].items()} == {A: "H", B: "H"}
    finally:
        g.gw.stop()


def test_burst_spend_cap_gateway_spend_cap_422_body(hosts, cloud):
    """The reservation is the input estimate plus the request's max_tokens (or the deployment's limit when the
    request sets none). 128k of output at 2 per million is 0.256: over a 0.1 daily cap, refused before any
    dispatch; max_tokens 1000 fits and is served."""
    g = _gw(hosts, cloud, daily=0.1, cloud_only=True)
    try:
        fix_clock(g)
        r = ask(g)
        assert r.status_code == 422, r.text
        err = r.json()["error"]
        assert err["code"] == "burst_cap_exhausted"
        cap = err["modelsaar"]["cap"]
        assert {k: cap[k] for k in ("deployment", "name", "limit", "used", "reserved", "resets_at", "exceeded")} == {
            "deployment": CLOUD, "name": "daily_spend_cap", "limit": 0.1, "used": 0.0, "reserved": 0.0,
            "resets_at": "2026-12-09T00:00:00Z", "exceeded": ["daily_spend_cap"],
        }
        assert cap["requested"] > 0.25  # input estimate plus 128k of output at 2 per million
        assert err["modelsaar"]["blockers"][CLOUD] == [
            f"burst_cap_exhausted: daily_spend_cap 0.1 would be exceeded (used 0.0, reserved 0.0, this request {cap['requested']}); "
            "resets at 2026-12-09T00:00:00Z"
        ]
        assert {"wait for the daily_spend_cap reset at 2026-12-09T00:00:00Z (UTC)", "raise burst.daily_spend_cap in the configuration"} <= set(err["modelsaar"]["remedies"])
        assert r.headers["x-modelsaar-request-id"] == err["modelsaar"]["request_id"] and PROMPT not in r.text
        assert cloud.hits == [] and ledger_rows(g)["day:2026-12-08"] == (0, 0, 0)
        r = ask(g, max_tokens=1000)
        assert r.status_code == 200, r.text
        res = decision(g, r)["cloud"][CLOUD]["reservation"]
        assert res["output_source"] == "request" and res["max_output_tokens"] == 1000 and res["state"] == "reconciled"
        assert decision(g, r)["escalation_reason"] == "no_local_candidate"
    finally:
        g.gw.stop()


def test_burst_spend_cap_gateway_concurrent_requests_never_exceed(hosts, cloud):
    """Six concurrent requests, a daily spend cap with room for two reservations of max_tokens 100000: while two
    are held in flight by the fake cloud, the other four are refused with the cap and never reach it. Once
    the two answers are reconciled to their small usage, the headroom returns."""
    g = _gw(hosts, cloud, daily=0.45, cloud_only=True)
    model = cloud.fake.models["cloud-large"]
    gate = model.hold = threading.Event()
    try:
        fix_clock(g)
        results: list = []
        lock = threading.Lock()

        def one() -> None:
            r = ask(g, max_tokens=100_000)
            with lock:
                results.append(r)

        threads = [threading.Thread(target=one) for _ in range(6)]
        for t in threads:
            t.start()
        pause = threading.Event()
        for _ in range(3000):
            with lock:
                refused = sum(1 for r in results if r.status_code == 422)
            if refused == 4 and cloud.fake.active == 2:
                break
            pause.wait(0.005)
        assert refused == 4 and cloud.fake.active == 2
        day = ledger_rows(g)["day:2026-12-08"]
        assert day[2] == 2 and 400_000 < day[1] <= 450_000 and day[0] == 0  # two outstanding reservations, nothing settled
        gate.set()
        for t in threads:
            t.join()
        codes = sorted(r.status_code for r in results)
        assert codes == [200, 200, 422, 422, 422, 422]
        assert all(r.json()["error"]["modelsaar"]["cap"]["name"] == "daily_spend_cap" for r in results if r.status_code == 422)
        assert cloud.chat_count == 2 and cloud.fake.max_active == 2
        model.hold = None
        settled, reserved, requests = ledger_rows(g)["day:2026-12-08"]
        assert reserved == 0 and requests == 2 and 0 < settled < 1000
        assert ask(g, max_tokens=100_000).status_code == 200  # headroom is back after reconciliation
    finally:
        gate.set()
        model.hold = None
        g.gw.stop()


def test_burst_spend_cap_gateway_missing_usage_keeps_reservation(hosts, cloud):
    g = _gw(hosts, cloud, cloud_only=True)
    cloud.strip_usage = True
    try:
        fix_clock(g)
        r = ask(g, max_tokens=1000)
        assert r.status_code == 200 and "usage" not in r.json(), r.text
        res = decision(g, r)["cloud"][CLOUD]["reservation"]
        reserved = round(res["cost"] * 1e6)
        assert res["state"] == "stood" and res["note"] == "usage missing; the reservation stands as spent" and "reconciled_cost" not in res
        assert ledger_rows(g)["day:2026-12-08"] == (reserved, 0, 1)
    finally:
        g.gw.stop()


def test_burst_spend_cap_gateway_restart_preserves_counters(hosts, cloud, tmp_path):
    db = str(tmp_path / "shared-state.db")
    g = _gw(hosts, cloud, requests=1, cloud_only=True, state_db=db)
    try:
        fix_clock(g)
        assert ask(g, max_tokens=1000).status_code == 200
    finally:
        g.gw.stop()
    g2 = _gw(hosts, cloud, requests=1, cloud_only=True, state_db=db)  # a restarted gateway on the same state
    try:
        fix_clock(g2)
        r = ask(g2, max_tokens=1000)
        assert r.status_code == 422 and r.json()["error"]["modelsaar"]["cap"]["name"] == "daily_request_cap"
        assert cloud.chat_count == 1
        fix_clock(g2, T0 + timedelta(days=1))  # the next UTC day
        assert ask(g2, max_tokens=1000).status_code == 200 and cloud.chat_count == 2
    finally:
        g2.gw.stop()
