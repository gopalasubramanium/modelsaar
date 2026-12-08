"""WO 4.3 review correction: diagnostics name the locality mode actually in force.

Under ``security.locality_mode: local_first_burst`` the user-facing refusals and diagnostics say so (not
"local_only"), and under ``local_only`` their wording is unchanged. ``modelsaar doctor`` never contacts a
``locality: cloud`` backend: a loopback counter on the fixture "cloud" proves zero requests. Fixtures only;
no credential exists and no provider is contacted.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import build_gateway
from pydantic import ValidationError

from modelsaar.config import (
    BackendConfig,
    BurstConfig,
    BurstCredential,
    BurstPrice,
    BurstProvider,
    Capabilities,
    Config,
    DeclaredModel,
    HostedToolsConfig,
    HttpTool,
    SecurityConfig,
)
from modelsaar.doctor import run_doctor_sync
from modelsaar.pulls import PullError
from modelsaar.routing.router import Router
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

FAR = BackendConfig(
    id="far", type="openai_compatible", base_url="http://10.0.0.9:8000/v1", locality="remote",
    models=(DeclaredModel(name="far-model", context_length=8192),),
)
OLD_NOT_CONTACTED = "not contacted: the backend is declared remote and security.locality_mode is local_only"


class Counted:
    """A loopback fixture backend that counts every HTTP request it receives (any path)."""

    def __init__(self, fake: FakeBackend) -> None:
        self.fake = fake
        self.hits: list[str] = []
        inner = fake.app

        async def app(scope, receive, send):  # type: ignore[no-untyped-def]
            if scope["type"] == "http":
                self.hits.append(scope["path"])
            await inner(scope, receive, send)

        fake.app = app  # type: ignore[assignment]


@pytest.fixture
def cloud():
    c = Counted(FakeBackend([FakeModel("cloud-large", ["completion", "tools"], 128_000, loaded=True)], flavor="vllm"))
    c.fake.start()
    yield c
    c.fake.stop()


def _cloud_backend(cloud: Counted) -> BackendConfig:
    return BackendConfig(
        id="cloud", type="openai_compatible", base_url=f"http://127.0.0.1:{cloud.fake.port}/v1", locality="cloud", discover=False,
        models=(DeclaredModel(name="cloud-large", context_length=128_000, capabilities=Capabilities(tools="supported")),),
    )


def _burst(cloud: Counted | None) -> BurstConfig:
    hosts = (f"127.0.0.1:{cloud.fake.port}",) if cloud else ("api.example.com",)
    return BurstConfig(
        providers=(BurstProvider(name="fixture-cloud", hosts=hosts, credential=BurstCredential(env="MODELSAAR_TEST_FIXTURE_CLOUD_KEY_UNSET")),),
        prices=(BurstPrice(backend="cloud", model="cloud-large", input_per_million=1, output_per_million=2),) if cloud else (),
        daily_spend_cap=1.0, monthly_spend_cap=10.0, daily_request_cap=10,
    )


def _burst_cfg(*backends: BackendConfig, cloud: Counted | None = None, **extra) -> Config:  # type: ignore[no-untyped-def]
    return Config(security=SecurityConfig(locality_mode="local_first_burst"), backends=backends, burst=_burst(cloud), **extra)


# --------------------------------------------------------------------------- #
def test_burst_diagnostics_not_contacted_note_names_the_mode():
    burst = Router(_burst_cfg(FAR))
    dep = burst._configured_only(burst.adapters["far"])[0]
    assert dep.last_error == "not contacted: the backend is declared remote and security.locality_mode is local_first_burst"
    assert "local_only" not in dep.last_error and "local_first_burst" in dep.locality_evidence
    # local_only: byte-for-byte the earlier text.
    plain = Router(Config(backends=(FAR,)))
    dep = plain._configured_only(plain.adapters["far"])[0]
    assert dep.last_error == OLD_NOT_CONTACTED and OLD_NOT_CONTACTED in dep.locality_evidence


def test_burst_diagnostics_pull_refusal_names_the_mode():
    with pytest.raises(PullError) as e:
        Router(_burst_cfg(FAR)).lifecycle.pulls._guard("far")
    assert e.value.status == 422 and "security.locality_mode=local_first_burst" in str(e.value) and "local_only" not in str(e.value)
    with pytest.raises(PullError) as e:
        Router(Config(backends=(FAR,))).lifecycle.pulls._guard("far")
    assert str(e.value) == "backend 'far' is declared remote; model downloads are refused under security.locality_mode=local_only"


def test_burst_diagnostics_hosted_tool_refusal_names_the_mode():
    params = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
    tool = HttpTool(name="weather", description="Current weather for a city.", url="http://10.0.0.5:8080/v1/weather/{city}", parameters=params)
    hosted = HostedToolsConfig(enabled=True, allowed_hosts=("10.0.0.5:8080",), default_tools=("weather",), http=(tool,))
    with pytest.raises(ValidationError, match="security.locality_mode=local_first_burst") as e:
        _burst_cfg(hosted_tools=hosted)
    assert "locality_mode=local_only" not in str(e.value)
    with pytest.raises(ValidationError, match="under security.locality_mode=local_only tool calls stay on this host"):
        Config(hosted_tools=hosted)


def test_burst_diagnostics_doctor_never_contacts_cloud_and_names_the_mode(cloud, tmp_path: Path):
    cfg = _burst_cfg(FAR, _cloud_backend(cloud), cloud=cloud)
    rep = run_doctor_sync(cfg, None, tmp_path / "config.yaml")
    msgs: dict[tuple[str, str], list[str]] = {}
    for f in rep.findings:
        msgs.setdefault((f.area, f.level), []).append(f.message)
    assert cloud.hits == [], f"doctor contacted the cloud backend: {cloud.hits}"
    assert any("not contacted (reachable only through burst escalation)" in m for m in msgs[("backend:cloud", "ok")])
    assert (
        "remote deployment discovered; excluded under local_first_burst, and an alias that includes it never escalates to cloud"
        in msgs[("deployment:far/far-model", "warn")]
    )
    assert any("none is eligible for ordinary routing under local_first_burst" in m for m in msgs[("locality", "fail")])
    assert not any("local_only" in f.message for f in rep.findings)


def test_burst_diagnostics_doctor_local_only_wording_unchanged(tmp_path: Path):
    rep = run_doctor_sync(Config(backends=(FAR,)), None, tmp_path / "config.yaml")
    msgs: dict[tuple[str, str], list[str]] = {}
    for f in rep.findings:
        msgs.setdefault((f.area, f.level), []).append(f.message)
    assert "cloud/remote alias discovered; excluded under local_only" in msgs[("deployment:far/far-model", "warn")]


def test_burst_diagnostics_probe_of_cloud_deployment_refused_with_mode(cloud):
    a = FakeBackend([FakeModel("alpha:8b", ["completion"], 2048, loaded=True)])
    a.start()
    g = build_gateway(
        f"http://127.0.0.1:{a.port}", security=SecurityConfig(locality_mode="local_first_burst"),
        backends=(BackendConfig(id="a", type="ollama", base_url=f"http://127.0.0.1:{a.port}", resource_pool="pool"), _cloud_backend(cloud)),
        deployments=(), burst=_burst(cloud),
    )
    try:
        r = g.admin.post("/admin/probe", json={"deployment": "cloud/cloud-large"})
        assert r.status_code == 422 and r.json()["error"]["code"] == "locality", r.text
        assert "refused under local_first_burst" in r.json()["error"]["message"]
        assert cloud.hits == []
    finally:
        g.gw.stop()
        a.stop()
