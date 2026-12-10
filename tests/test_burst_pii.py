"""WO 4.5: optional PII redaction of text sent to a cloud deployment (ADR-002 section 5).

Every value here is synthetic (reserved example domains, documented test card and IBAN numbers, fictional
phone numbers). Every backend is a loopback fixture: the "cloud" is a ``FakeBackend`` declared
``locality: cloud`` that records the request bodies it receives, so a test can check what would have left the
machine. Its credential is a synthetic value set by ``monkeypatch.setenv`` (WO 4.6 reads it at dispatch and
fails closed without one); no real key is read and no provider is contacted. The heavier ``engine`` mode is exercised through a
fake engine module behind the same interface; Presidio itself is NOT RUN (the ``pii`` extra is not installed).
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest
from conftest import build_gateway

from modelsaar import pii
from modelsaar.burst_ledger import Periods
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
)
from modelsaar.pii import RedactionRefused, redact_builtin, redact_chat_body
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

ROOT = Path(__file__).resolve().parents[1]
CLOUD = "cloud/cloud-large"
T0 = datetime(2026, 12, 8, 15, 30, tzinfo=timezone.utc)
PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="

# Canary values: each must reach neither the cloud, the decision record nor the logs.
EMAIL = "canary.person@example.org"
PHONE = "+44 20 7946 0958"
CARD = "4111 1111 1111 1111"
IBAN = "GB82 WEST 1234 5698 7654 32"
CANARIES = (EMAIL, PHONE, CARD, IBAN, "4111111111111111", "GB82WEST12345698765432", "7946 0958")
PROMPT = f"Contact {EMAIL} or {PHONE}; card {CARD}; IBAN {IBAN}. Reply with one word."


def red(text: str) -> tuple[str, dict[str, int]]:
    return redact_builtin(text)


# --------------------------------------------------------------------------- #
# Built-in entity types, each with false-positive cases
# --------------------------------------------------------------------------- #
def test_pii_redact_email_and_false_positives():
    assert red("mail jane.doe+tag@example.co.uk now") == ("mail [REDACTED:email] now", {"email": 1})
    assert red("a@example.org, b_c@sub.example.net") == ("[REDACTED:email], [REDACTED:email]", {"email": 2})
    for kept in ("user@localhost", "a@b.c", "@handle on social", "price 3@4 each", "foo@bar"):
        assert red(kept) == (kept, {}), kept


def test_pii_redact_phone_and_false_positives():
    for text in ("call +44 20 7946 0958 now", "call +1-202-555-0143", "call (555) 123-4567", "call 555-123-4567", "call 555.123.4567"):
        out, counts = red(text)
        assert counts == {"phone": 1} and out == "call [REDACTED:phone]" + (" now" if text.endswith("now") else ""), (text, out)
    for kept in ("date 2026-12-08", "ip 192.168.1.10", "version 1.2.3", "id 1234567890", "year 2026 and 12345",
                 "time 12:30:45", "ratio 3/4", "+12", "room 101-202"):
        assert red(kept) == (kept, {}), kept


def test_pii_redact_payment_card_luhn_and_false_positives():
    for card in ("4111 1111 1111 1111", "4111-1111-1111-1111", "4111111111111111", "5555555555554444", "378282246310005"):
        assert red(f"card {card} ok") == ("card [REDACTED:payment_card] ok", {"payment_card": 1}), card
    for kept in ("order 4111111111111112", "ref 1234 5678 9012 3456", "short 411111111111", "isbn 978-3-16-148410-0"):
        assert red(kept) == (kept, {}), kept
    assert pii.luhn_ok("79927398713") and not pii.luhn_ok("79927398710")


def test_pii_redact_iban_and_false_positives():
    for iban in ("GB82WEST12345698765432", "GB82 WEST 1234 5698 7654 32", "DE89 3704 0044 0532 0130 00", "FR1420041010050500013M02606"):
        assert red(f"pay {iban} today") == ("pay [REDACTED:iban] today", {"iban": 1}), iban
    assert red("IBAN DE89 3704 0044 0532 0130 00 TODAY") == ("IBAN [REDACTED:iban] TODAY", {"iban": 1})
    for kept in ("DE89 3704 0044 0532 0130 01",  # wrong check digits
                 "DE89370400440532013000X",  # longer token
                 "ZZ89370400440532013000",  # not a registered country
                 "DE8937040044053201",  # too short for DE
                 "AB12 CDEF GHIJ KLMN"):
        assert red(kept) == (kept, {}), kept


def test_pii_redact_all_types_counts_only():
    out, counts = red(PROMPT)
    assert counts == {"email": 1, "phone": 1, "payment_card": 1, "iban": 1}
    assert not any(c in out for c in CANARIES) and out.endswith("Reply with one word.")


# --------------------------------------------------------------------------- #
# Applying redaction to a chat body
# --------------------------------------------------------------------------- #
TOOLS = [{"type": "function", "function": {"name": "lookup", "description": f"never redacted: {EMAIL}",
                                           "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}]
SCHEMA = {"type": "json_schema", "json_schema": {"name": "x", "schema": {"type": "object", "description": EMAIL}}}


def _body() -> dict:
    return {
        "model": "auto",
        "tools": TOOLS,
        "response_format": SCHEMA,
        "messages": [
            {"role": "system", "content": f"Escalate to {EMAIL}."},
            {"role": "user", "content": [{"type": "text", "text": f"My card is {CARD}."}, {"type": "image_url", "image_url": {"url": PNG}}]},
            {"role": "assistant", "content": None, "reasoning_content": f"call {PHONE}",
             "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "lookup", "arguments": json.dumps({"q": IBAN})}}]},
            {"role": "tool", "tool_call_id": "c1", "content": f"found {EMAIL}"},
            {"role": "user", "content": "thanks"},
        ],
    }


def test_pii_redact_chat_body_fields_tools_schemas_and_images_kept():
    body = _body()
    before = json.dumps(body, sort_keys=True)
    out, record = redact_chat_body(body, "builtin", False)
    assert json.dumps(body, sort_keys=True) == before  # the original body is not changed
    msgs = out["messages"]
    assert msgs[0]["content"] == "Escalate to [REDACTED:email]."
    assert msgs[1]["content"][0] == {"type": "text", "text": "My card is [REDACTED:payment_card]."}
    assert msgs[1]["content"][1] == {"type": "image_url", "image_url": {"url": PNG}}  # never dropped
    assert msgs[2]["reasoning_content"] == "call [REDACTED:phone]"
    assert json.loads(msgs[2]["tool_calls"][0]["function"]["arguments"]) == {"q": "[REDACTED:iban]"}  # still valid JSON
    assert msgs[3]["content"] == "found [REDACTED:email]" and msgs[4]["content"] == "thanks"
    assert out["tools"] == TOOLS and out["response_format"] == SCHEMA  # tools and schemas pass unchanged
    assert record == {
        "mode": "builtin", "require_redaction": False, "applied": True,
        "counts": {"email": 2, "iban": 1, "payment_card": 1, "phone": 1},
        "unredacted_parts": {"image_url": 1}, "passed_unchanged": ["tools", "response_format"],
    }
    assert not any(c in json.dumps(record) for c in CANARIES)


def test_pii_redact_require_redaction_refusals():
    with pytest.raises(RedactionRefused) as e:
        redact_chat_body(_body(), "builtin", True)
    assert e.value.cause == "the request has parts that cannot be redacted: image_url (1)"
    assert "remove the image, audio or video parts from the request" in e.value.remedies
    with pytest.raises(RedactionRefused) as e:
        redact_chat_body({"messages": [{"role": "user", "content": "hi"}]}, "off", True)
    assert e.value.cause == "pii_redaction is off but require_redaction is true"
    out, record = redact_chat_body({"messages": [{"role": "user", "content": EMAIL}]}, "off", False)
    assert out["messages"][0]["content"] == EMAIL and record == {"mode": "off", "require_redaction": False, "applied": False}


@pytest.fixture(autouse=True)
def _synthetic_cloud_credential(monkeypatch):
    """WO 4.6: a cloud dispatch reads its credential at dispatch and fails closed without one. The fixture
    provider's reference names this variable (its name predates WO 4.6); a synthetic value lets the fake cloud be
    dispatched to. No real key is read."""
    monkeypatch.setenv("MODELSAAR_TEST_FIXTURE_CLOUD_KEY_UNSET", "fixture-synthetic-not-a-real-key")


@pytest.fixture
def no_engine(monkeypatch):
    """The `pii` extra is absent: importing Presidio fails, whatever this environment has installed."""
    monkeypatch.setitem(sys.modules, "presidio_analyzer", None)
    monkeypatch.delitem(sys.modules, "modelsaar.pii_engine", raising=False)
    pii.reset_engine()
    yield
    pii.reset_engine()


def test_pii_redact_engine_missing_refuses_or_falls_back(no_engine):
    body = {"messages": [{"role": "user", "content": f"mail {EMAIL}"}]}
    with pytest.raises(RedactionRefused) as e:
        redact_chat_body(body, "engine", True)
    assert e.value.cause == "engine unavailable: the pii extra is not installed"
    assert "install the pii extra (pip install 'modelsaar[pii]')" in e.value.remedies
    out, record = redact_chat_body(body, "engine", False)
    assert out["messages"][0]["content"] == "mail [REDACTED:email]"
    assert record["fallback"] == "engine unavailable (the pii extra is not installed); builtin used"


@pytest.fixture
def fake_engine(monkeypatch):
    """A pluggable engine behind the same interface: replaces the word SECRETNAME and counts it as 'person'."""
    state = {"fail": False}

    class Engine:
        name = "fixture-engine"

        def redact(self, text):  # type: ignore[no-untyped-def]
            if state["fail"]:
                raise RuntimeError("synthetic engine failure")
            n = text.count("SECRETNAME")
            return text.replace("SECRETNAME", "[REDACTED:person]"), ({"person": n} if n else {})

    mod = types.ModuleType("modelsaar.pii_engine")
    mod.create = Engine  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "modelsaar.pii_engine", mod)
    pii.reset_engine()
    yield state
    pii.reset_engine()


def test_pii_redact_engine_is_pluggable(fake_engine):
    body = {"messages": [{"role": "user", "content": f"SECRETNAME wrote from {EMAIL}"}]}
    out, record = redact_chat_body(body, "engine", True)
    assert out["messages"][0]["content"] == f"[REDACTED:person] wrote from {EMAIL}"  # the engine decides what it covers
    assert record["engine"] == "fixture-engine" and record["counts"] == {"person": 1}
    fake_engine["fail"] = True
    with pytest.raises(RedactionRefused) as e:
        redact_chat_body(body, "engine", True)
    assert e.value.cause == "engine error (RuntimeError)"
    out, record = redact_chat_body(body, "engine", False)
    assert out["messages"][0]["content"] == "SECRETNAME wrote from [REDACTED:email]"
    assert record["fallback"] == "engine error (RuntimeError); builtin used" and record["counts"] == {"email": 1}


# Windows cannot start asyncio (WinError 10106 from _overlapped) in a child without these; they name the OS
# directory only, not the user or a home.
WINDOWS_BASE_ENV = {k: os.environ[k] for k in ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR") if os.name == "nt" and k in os.environ}


def test_pii_import_modelsaar_does_not_import_the_engine():
    code = (
        "import sys, modelsaar, modelsaar.server, modelsaar.cli, modelsaar.pii, modelsaar.routing.router\n"
        "bad = sorted(m for m in sys.modules if m == 'modelsaar.pii_engine' or m.split('.')[0] in ('presidio_analyzer', 'spacy'))\n"
        "print(bad)\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT, env={**WINDOWS_BASE_ENV, "PYTHONPATH": str(ROOT / "src")}, timeout=120)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[]"


def _toml_list(text: str, header: str, key: str) -> list[str]:
    """A string list from pyproject.toml without a TOML library (Python 3.10 has none)."""
    section = text.split(f"[{header}]", 1)[1].split("\n[", 1)[0]
    raw = section.split(f"\n{key} = [", 1)[1].split("]", 1)[0]
    return re.findall(r'"([^"]*)"', raw)


def test_pii_core_dependencies_unchanged_and_extra_declared():
    text = (ROOT / "pyproject.toml").read_text()
    assert _toml_list(text, "project", "dependencies") == [
        "starlette>=0.40,<2", "uvicorn>=0.30,<1", "httpx>=0.27,<1", "pydantic>=2.6,<3", "pyyaml>=6,<7",
    ]
    extras = text.split("[project.optional-dependencies]", 1)[1].split("\n[", 1)[0]
    assert '\npii = ["presidio-analyzer>=2.2"]\n' in extras


# --------------------------------------------------------------------------- #
# Gateway: only text sent to the cloud is redacted (loopback fixtures)
# --------------------------------------------------------------------------- #
class Captured:
    """A loopback fixture backend that records every path and request body it receives (in test memory only)."""

    def __init__(self, fake: FakeBackend) -> None:
        self.fake = fake
        self.hits: list[str] = []
        self.requests: list[dict] = []  # {"path", "body"}; the body once the app has read it
        inner = fake.app

        async def app(scope, receive, send):  # type: ignore[no-untyped-def]
            if scope["type"] != "http":
                return await inner(scope, receive, send)
            self.hits.append(scope["path"])
            entry: dict = {"path": scope["path"], "body": None}
            self.requests.append(entry)
            chunks: list[bytes] = []

            async def rec():  # type: ignore[no-untyped-def]
                msg = await receive()
                if msg["type"] == "http.request":
                    chunks.append(msg.get("body", b""))
                    if not msg.get("more_body"):
                        entry["body"] = b"".join(chunks)
                return msg

            await inner(scope, rec, send)

        fake.app = app  # type: ignore[assignment]

    def chat_bodies(self) -> list[dict]:
        return [json.loads(e["body"]) for e in self.requests if e["path"].endswith(("/api/chat", "/chat/completions")) and e["body"]]


@pytest.fixture
def cloud():
    c = Captured(FakeBackend([FakeModel("cloud-large", ["completion", "tools", "vision"], 128_000, loaded=True)], flavor="vllm"))
    c.fake.start()
    yield c
    c.fake.stop()


@pytest.fixture
def local():
    a = Captured(FakeBackend([FakeModel("alpha:8b", ["completion"], 8192, parameter_size="8B", loaded=True)]))
    a.fake.start()
    yield a
    a.fake.stop()


def _gw(local: Captured, cloud: Captured, *, mode="builtin", require=False, cloud_only=True):
    burst = BurstConfig(
        providers=(BurstProvider(name="fixture-cloud", hosts=(f"127.0.0.1:{cloud.fake.port}",),
                                 credential=BurstCredential(env="MODELSAAR_TEST_FIXTURE_CLOUD_KEY_UNSET")),),
        prices=(BurstPrice(backend="cloud", model="cloud-large", input_per_million=1, output_per_million=2),),
        daily_spend_cap=1.0, monthly_spend_cap=10.0, daily_request_cap=100, pii_redaction=mode, require_redaction=require,
    )
    return build_gateway(
        f"http://127.0.0.1:{local.fake.port}",
        security=SecurityConfig(locality_mode="local_first_burst"),
        resource_pools=(ResourcePool(id="host-a", max_concurrent=1, max_queue=4, queue_timeout_s=5.0),),
        backends=(
            BackendConfig(id="a", type="ollama", base_url=f"http://127.0.0.1:{local.fake.port}", resource_pool="host-a"),
            BackendConfig(id="cloud", type="openai_compatible", base_url=f"http://127.0.0.1:{cloud.fake.port}/v1", locality="cloud",
                          discover=False, models=(DeclaredModel(name="cloud-large", context_length=128_000,
                                                                capabilities=Capabilities(tools="supported", vision="supported")),)),
        ),
        deployments=(DeploymentOverride(backend="a", model="alpha:8b"),),
        aliases={"auto": AliasConfig(deployments=(CLOUD,))} if cloud_only else {"auto": AliasConfig()},
        burst=burst,
    )


def ask(g, content, **extra):
    return g.client.post("/v1/chat/completions", json={"model": "auto", "messages": [{"role": "user", "content": content}], "max_tokens": 100, **extra})


def fix_clock(g) -> None:
    g.gw.router.burst_ledger.clock = lambda: T0


def day_row(g) -> tuple[int, int, int]:
    p = Periods.at(T0)
    return g.gw.store.burst_ledger_read((p.day, p.month))[p.day]


def test_burst_pii_redact_cloud_body_canary_absent_from_record_and_logs(local, cloud, caplog):
    caplog.set_level(logging.DEBUG)
    g = _gw(local, cloud)
    try:
        fix_clock(g)
        r = ask(g, PROMPT)
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == CLOUD, r.text
        sent = cloud.chat_bodies()
        assert len(sent) == 1
        text = sent[0]["messages"][0]["content"]
        assert text == ("Contact [REDACTED:email] or [REDACTED:phone]; card [REDACTED:payment_card]; IBAN [REDACTED:iban]. "
                        "Reply with one word.")
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["escalated_to_cloud"] is True
        assert dec["redaction"] == {"mode": "builtin", "require_redaction": False, "applied": True,
                                    "counts": {"email": 1, "iban": 1, "payment_card": 1, "phone": 1}}
        recent = g.admin.get("/admin/decisions").text
        for c in CANARIES:
            assert c not in json.dumps(dec) and c not in recent, c
            assert c not in caplog.text, c
            assert c not in json.dumps(sent), c
        assert local.chat_bodies() == []
    finally:
        g.gw.stop()


def test_burst_pii_redact_never_applies_to_local_requests(local, cloud):
    g = _gw(local, cloud, require=True, cloud_only=False)
    try:
        r = ask(g, PROMPT)
        assert r.status_code == 200 and r.headers["x-modelsaar-deployment"] == "a/alpha:8b", r.text
        sent = local.chat_bodies()
        assert len(sent) == 1 and sent[0]["messages"][0]["content"] == PROMPT  # local: exactly as the client sent it
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["escalated_to_cloud"] is False and "redaction" not in dec
        assert cloud.hits == []
    finally:
        g.gw.stop()


def test_burst_pii_redact_required_image_part_is_422(local, cloud):
    g = _gw(local, cloud, require=True)
    try:
        fix_clock(g)
        r = ask(g, [{"type": "text", "text": f"what is this? {EMAIL}"}, {"type": "image_url", "image_url": {"url": PNG}}])
        assert r.status_code == 422, r.text
        err = r.json()["error"]
        assert err["code"] == "redaction_unavailable"
        assert err["modelsaar"]["redaction"] == {"mode": "builtin", "cause": "the request has parts that cannot be redacted: image_url (1)"}
        assert err["modelsaar"]["blockers"][CLOUD] == ["redaction_unavailable: the request has parts that cannot be redacted: image_url (1)"]
        assert err["modelsaar"]["remedies"] == ["remove the image, audio or video parts from the request", "set burst.require_redaction to false"]
        assert "nothing was dispatched" in err["message"] and EMAIL not in r.text
        assert cloud.hits == []  # nothing was sent
        assert day_row(g) == (0, 0, 0)  # the cap reservation was released
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["outcome"] == "redaction_unavailable" and dec["cloud"][CLOUD]["reservation"]["state"] == "released"
    finally:
        g.gw.stop()


def test_burst_pii_redact_required_engine_missing_is_422(local, cloud, no_engine):
    g = _gw(local, cloud, mode="engine", require=True)
    try:
        fix_clock(g)
        r = ask(g, PROMPT)
        assert r.status_code == 422, r.text
        err = r.json()["error"]
        assert err["code"] == "redaction_unavailable"
        assert err["modelsaar"]["redaction"] == {"mode": "engine", "cause": "engine unavailable: the pii extra is not installed"}
        assert "install the pii extra (pip install 'modelsaar[pii]')" in err["modelsaar"]["remedies"]
        assert cloud.hits == [] and day_row(g) == (0, 0, 0)
        assert not any(c in r.text for c in CANARIES)
    finally:
        g.gw.stop()


def test_burst_pii_redact_image_sent_as_is_when_not_required(local, cloud):
    g = _gw(local, cloud)
    try:
        fix_clock(g)
        r = ask(g, [{"type": "text", "text": f"what is this? {EMAIL}"}, {"type": "image_url", "image_url": {"url": PNG}}])
        assert r.status_code == 200, r.text
        sent = cloud.chat_bodies()[0]["messages"][0]["content"]
        assert sent[0] == {"type": "text", "text": "what is this? [REDACTED:email]"}
        assert sent[1]["type"] == "image_url" and sent[1]["image_url"]["url"] == PNG  # never dropped
        red_rec = g.decision(r.headers["x-modelsaar-request-id"])["redaction"]
        assert red_rec["counts"] == {"email": 1} and red_rec["unredacted_parts"] == {"image_url": 1}
    finally:
        g.gw.stop()


def _admission(g) -> dict:
    """Slot use per backend and pool (active, waiting, uncertain) and the pools' memory holders."""
    return {k: {f: v.get(f) for f in ("active", "waiting", "uncertain", "memory_holders")} for k, v in g.gw.router.admission.stats().items()}


def _no_canary(g, r, caplog) -> None:
    dec = g.decision(r.headers["x-modelsaar-request-id"])
    recent = g.admin.get("/admin/decisions").text
    for c in (EMAIL, "canary.person"):
        assert c not in r.text and c not in json.dumps(dec) and c not in recent and c not in caplog.text, c


def test_burst_pii_redact_required_refusal_holds_no_admission_slot_cloud_only(local, cloud, caplog):
    """L empty: the request is escalated at routing and refused by redaction before any admission acquire."""
    caplog.set_level(logging.DEBUG)
    g = _gw(local, cloud, require=True)
    try:
        fix_clock(g)
        baseline = _admission(g)
        r = ask(g, [{"type": "text", "text": f"see {EMAIL}"}, {"type": "image_url", "image_url": {"url": PNG}}])
        assert r.status_code == 422 and r.json()["error"]["code"] == "redaction_unavailable", r.text
        assert r.json()["error"]["modelsaar"]["remedies"] == ["remove the image, audio or video parts from the request", "set burst.require_redaction to false"]
        assert _admission(g) == baseline  # no slot taken or left behind
        assert cloud.hits == [] and day_row(g) == (0, 0, 0)
        assert g.decision(r.headers["x-modelsaar-request-id"])["cloud"][CLOUD]["reservation"]["state"] == "released"
        _no_canary(g, r, caplog)
    finally:
        g.gw.stop()


def test_burst_pii_redact_required_refusal_after_local_admission_wait(local, cloud, caplog):
    """The local candidate's admission wait reaches the request's max_wait_ms (B), so the dispatch loop escalates
    to the cloud member and redaction refuses it (text only, so the local candidate is not H; the refusal is
    ``pii_redaction: off`` with ``require_redaction: true``). The failed local wait took no slot, the refusal takes none:
    while a held request occupies the local slot the pool shows exactly that one, and once it finishes the
    pool is back at its baseline. The cap reservation is released and the cloud receives nothing."""
    caplog.set_level(logging.DEBUG)
    g = _gw(local, cloud, mode="off", require=True, cloud_only=False)
    model = local.fake.models["alpha:8b"]
    try:
        fix_clock(g)
        baseline = _admission(g)
        gate = model.hold = threading.Event()
        holder = threading.Thread(target=lambda: ask(g, "occupy the only local slot"), daemon=True)
        holder.start()
        end = time.monotonic() + 15
        while local.fake.active < 1:
            assert time.monotonic() < end, "the local backend never held the occupying request"
            time.sleep(0.005)
        model.hold = None
        occupied = _admission(g)
        try:
            r = ask(g, f"see {EMAIL}", modelsaar={"budget": {"max_wait_ms": 300}})
            during = _admission(g)
        finally:
            gate.set()
        assert r.status_code == 422 and r.json()["error"]["code"] == "redaction_unavailable", r.text
        err = r.json()["error"]["modelsaar"]
        assert err["redaction"] == {"mode": "off", "cause": "pii_redaction is off but require_redaction is true"}
        assert err["remedies"] == ["set burst.pii_redaction to builtin (or engine)", "set burst.require_redaction to false"]
        assert err["blockers"][CLOUD] == ["redaction_unavailable: pii_redaction is off but require_redaction is true"]
        assert "a/alpha:8b" in err["blockers"]  # the local B blocker is named
        dec = g.decision(r.headers["x-modelsaar-request-id"])
        assert dec["local_classification"]["a/alpha:8b"]["class"] == "B"
        assert dec["local_classification"]["a/alpha:8b"]["budget"]["kind"] == "admission_wait"
        assert dec["cloud"][CLOUD]["reservation"]["state"] == "released"
        assert during == occupied and during["pool:host-a"]["active"] == 1 and during["pool:host-a"]["waiting"] == 0
        holder.join(15)
        end = time.monotonic() + 15
        while _admission(g) != baseline:
            assert time.monotonic() < end, f"admission never returned to baseline: {_admission(g)} != {baseline}"
            time.sleep(0.01)
        assert cloud.hits == [] and day_row(g) == (0, 0, 0)
        _no_canary(g, r, caplog)
    finally:
        model.hold = None
        g.gw.stop()
