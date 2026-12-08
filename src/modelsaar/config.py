"""Versioned configuration: one YAML file, typed validation, immutable snapshots.

The configuration is loaded into an immutable ``Config`` object; a request
captures the router/config snapshot at entry. Configuration changes take effect
by restarting ``modelsaar serve`` (there is no hot reload in 0.1).
"""

from __future__ import annotations

import hmac
import os
import re
import secrets
from enum import Enum
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StrictFloat,
    StrictInt,
    field_validator,
    model_serializer,
    model_validator,
)

from . import CONFIG_VERSION

Tri = Literal["supported", "unsupported", "unknown"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------- #
# Server / security
# --------------------------------------------------------------------------- #
class ServerConfig(StrictModel):
    host: str = "127.0.0.1"
    port: int = 8484
    # Paths are relative to the config directory unless absolute.
    api_keys_file: str = "keys/api_keys"
    admin_key_file: str = "keys/admin_key"
    state_db: str = "state/modelsaar.db"
    request_timeout_s: float = 600.0
    max_request_bytes: int = 32 * 1024 * 1024
    # What the `model` field of responses carries: the requested alias (safe
    # for clients that validate model ids) or the selected deployment id.
    # The selected deployment is always available in X-ModelSaar-Deployment.
    response_model_field: Literal["requested", "deployment"] = "requested"
    # Background refresh intervals.
    residency_refresh_s: float = 15.0
    discovery_refresh_s: float = 120.0

    @field_validator("port")
    @classmethod
    def _port(cls, v: int) -> int:
        if not (1 <= v <= 65535):
            raise ValueError("port must be 1..65535")
        return v


# Files a container runtime places in the container's root: Docker (/.dockerenv) and Podman (/run/.containerenv).
CONTAINER_FILES: tuple[str, ...] = ("/.dockerenv", "/run/.containerenv")


def container_signals() -> list[str]:
    """The container markers present for this process, by name (no values). No single signal is reliable
    everywhere, so any one of these counts:

    * ``MODELSAAR_IN_CONTAINER=1`` — set by this project's Dockerfile
    * ``/.dockerenv`` — created by Docker Engine
    * ``/run/.containerenv`` — created by Podman and Buildah
    * ``KUBERNETES_SERVICE_HOST`` — set by the kubelet in every Kubernetes pod (whose containers share loopback)
    * a non-empty ``container`` variable — set by systemd-nspawn, LXC and Podman, when it is inherited

    A runtime that sets none of these is not detected. A marker that is present without a container only
    refuses ``security.trust_loopback``, with its remedy."""
    found = []
    if os.environ.get("MODELSAAR_IN_CONTAINER") == "1":
        found.append("MODELSAAR_IN_CONTAINER=1")
    found += [f for f in CONTAINER_FILES if Path(f).exists()]
    if os.environ.get("KUBERNETES_SERVICE_HOST"):
        found.append("KUBERNETES_SERVICE_HOST")
    if os.environ.get("container"):
        found.append("the container environment variable")
    return found


class SecurityConfig(StrictModel):
    # LAN exposure is opt-in and must be paired with a non-loopback bind.
    allow_lan: bool = False
    # Opt-in for a single-user desktop: API requests from the TCP peer 127.0.0.1 that carry no credential are
    # served as the one shared caller "loopback-trusted" (security.loopback_trusted); a wrong key is still
    # refused. Refused unless server.host is exactly 127.0.0.1, allow_lan is false and no container marker is
    # present (Config._check). The admin key is always required. `modelsaar serve --trust-loopback` sets it for
    # one run without writing the file.
    trust_loopback: bool = False
    # local_only: only deployments with locality=local are eligible.
    # local_first_burst (opt-in, ADR-002): ordinary routing exactly as under local_only (see local_only_routing);
    # `locality: cloud` deployments are reached only through the escalation predicate (WO 4.3). The spend caps
    # (WO 4.4) and redaction (WO 4.5) are implemented; host confinement and the dispatch credential are WO 4.6.
    # Not production-usable until the WO 4.6 gates pass.
    locality_mode: Literal["local_only", "allow_remote", "local_first_burst"] = "local_only"
    # Backends may only be contacted at these hosts (exact host or host:port).
    # Populated from backend base_urls at load time; extra entries allowed.
    allowed_backend_hosts: tuple[str, ...] = ()
    # Media handling: the gateway never fetches remote image URLs by default.
    fetch_remote_media: bool = False
    # Never log prompts/responses/tool args/reasoning by default.
    log_prompts: bool = False
    telemetry_opt_in: bool = False

    @property
    def local_only_routing(self) -> bool:
        """True when ordinary routing, discovery and health checks may use only `locality: local` deployments:
        under `local_only`, and under `local_first_burst`, whose remote deployments stay excluded as under
        `local_only` and whose cloud deployments are never ranked with local ones (ADR-002 section 1)."""
        return self.locality_mode in ("local_only", "local_first_burst")


# --------------------------------------------------------------------------- #
# Backends / pools / deployments
# --------------------------------------------------------------------------- #
class ResourcePool(StrictModel):
    id: str
    kind: Literal["unified", "gpu", "cpu", "remote"] = "unified"
    memory_gb: float | None = None
    max_concurrent: int = 1
    max_queue: int = 16
    queue_timeout_s: float = 30.0
    # Memory headroom kept free on the pool. A dispatch is admitted only when the resident
    # set (distinct loaded deployments, including the classifier) plus the candidate's
    # memory estimate plus this margin fits in memory_gb.
    memory_margin_gb: float = 0.0
    # What to do with a deployment whose memory estimate is unknown when memory_gb is set:
    # "allow" admits it (counted as 0, labelled unknown in the decision); "reject" treats
    # it as not fitting — and applies to every counted member (resident, reserved or assumed
    # resident), not only the candidate: one unknown model makes the budget unverifiable.
    unknown_memory_policy: Literal["allow", "reject"] = "allow"
    # After a dispatch completes its request slot is released but the weights stay loaded. The
    # pool keeps counting them ("assumed resident") until the runtime's residency observation
    # (Ollama /api/ps on refresh) reconciles the registry. Runtimes that cannot report residency
    # keep the assumption indefinitely unless this TTL (seconds) is set; this is the conservative
    # choice because the gateway cannot see when such a runtime evicts a model.
    assumed_residency_ttl_s: float | None = None
    # Where the per-model figure comes from. "observed" (default): a resident model is counted at what
    # the runtime reports for it (Ollama /api/ps — `size` for unified pools, `size_vram` for gpu pools,
    # `size - size_vram` for cpu pools), which includes the context allocation that a weights-file estimate
    # cannot know; a model that is not resident is counted at the larger of its static estimate and its
    # last observation; resident models the registry does not know are counted too. "estimate": static
    # estimates only (the behaviour up to 0.2.0). The gateway never loads a model to measure it.
    memory_evidence: Literal["observed", "estimate"] = "observed"


KEEP_ALIVE_MAX_S = 7 * 24 * 3600  # 604800: the largest keep_alive_s the gateway accepts (7 days)
# WO 3.2: the largest routing.cold_load_penalty (ms), 10 minutes - the same ceiling as routing.load.min_gain_ms.
COLD_LOAD_PENALTY_MAX_MS = 600_000
_PULL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,180}:[A-Za-z0-9][A-Za-z0-9._-]{0,60}")


def normalise_digest(value: str) -> str:
    """A model digest as compared by the gateway: lower-case hex without the ``sha256:`` prefix."""
    v = value.strip().lower()
    return v[7:] if v.startswith("sha256:") else v


class PullAllow(StrictModel):
    """One model the gateway may ask a backend's runtime to download (docs/lifecycle.md)."""

    # The exact name with its tag, as the runtime lists it afterwards (``gemma3:4b``, not ``gemma3``).
    model: str
    # Expected content digest of the model as the runtime lists it (64 hex characters, ``sha256:`` optional).
    # When set, this name is registered for routing only while the runtime lists it at exactly this digest.
    digest: str | None = None
    # Declared size of the download in GB (1e9 bytes). Required when the backend has a store budget;
    # a transfer that turns out larger is cancelled.
    size_gb: float | None = Field(default=None, gt=0, le=4000)

    @model_validator(mode="after")
    def _check(self) -> PullAllow:
        if not _PULL_NAME.fullmatch(self.model):
            raise ValueError(
                f"pull_allowlist model {self.model!r}: write the exact name with an explicit tag (e.g. 'gemma3:4b'); "
                "letters, digits and . _ / - only"
            )
        if self.digest is not None and not re.fullmatch(r"[0-9a-f]{64}", normalise_digest(self.digest)):
            raise ValueError(f"pull_allowlist digest for {self.model!r} must be a SHA-256 digest (64 hex characters, optional 'sha256:' prefix)")
        return self


class LifecycleConfig(StrictModel):
    """Opt-in managed lifecycle for one backend (docs/lifecycle.md). Off by default: the gateway never
    loads or unloads a model on a backend that does not say ``managed: true``."""

    managed: bool = False
    # keep_alive sent with an explicit load (seconds; None = the runtime's own default).
    keep_alive_s: int | None = Field(default=None, ge=0, le=7 * 24 * 3600)
    load_timeout_s: float = Field(default=300.0, gt=0, le=3600)
    # Upper bound for an explicit lease created with a load (`hold_s`).
    max_lease_s: float = Field(default=3600.0, gt=0, le=7 * 24 * 3600)
    # Opt-in automatic eviction (docs/lifecycle.md). Off by default: a request or load that does not fit
    # the pool's memory budget is refused. When true (and `managed` is true), the gateway may unload idle
    # models of this backend — least recently used first — to make room for a request it is about to
    # dispatch here. Never a model with an in-flight or uncertain request, an explicit lease or a
    # lifecycle operation in progress; never a model on a backend that did not opt in.
    auto_evict: bool = False
    max_evictions_per_request: int = Field(default=1, ge=1, le=8)
    # A model that completed a request less than this many seconds ago is not evicted (0 = any idle model).
    evict_min_idle_s: float = Field(default=0.0, ge=0, le=24 * 3600)
    # Opt-in model downloads (docs/lifecycle.md). Off by default, and a separate switch from auto_evict.
    # When true (and `managed` is true), an administrator may ask this backend's runtime to download a
    # model that is named on `pull_allowlist` — through `modelsaar lifecycle pull` / the admin API only.
    # An inference request never starts a download. The runtime connects to its registry; the gateway
    # never fetches model data and never sets the runtime's `insecure` option.
    allow_pull: bool = False
    pull_allowlist: tuple[PullAllow, ...] = ()
    # Upper bound for the runtime's model store in GB (1e9 bytes): the sizes the runtime lists plus the
    # declared size of the model to pull must fit, checked before any transfer starts. None = no budget.
    pull_store_budget_gb: float | None = Field(default=None, gt=0, le=100000)
    pull_timeout_s: float = Field(default=7200.0, gt=0, le=7 * 24 * 3600)
    # A pull that reports nothing for this long is cancelled.
    pull_stall_timeout_s: float = Field(default=300.0, gt=0, le=3600)

    @field_validator("pull_allowlist", mode="before")
    @classmethod
    def _names_or_entries(cls, v: Any) -> Any:
        if isinstance(v, (list, tuple)):
            return tuple({"model": x} if isinstance(x, str) else x for x in v)
        return v

    @model_validator(mode="after")
    def _evict_needs_managed(self) -> LifecycleConfig:
        if self.auto_evict and not self.managed:
            raise ValueError("lifecycle.auto_evict requires lifecycle.managed: true (eviction is an unload by the gateway)")
        if self.allow_pull and not self.managed:
            raise ValueError("lifecycle.allow_pull requires lifecycle.managed: true (a download is started by the gateway)")
        if self.allow_pull and not self.pull_allowlist:
            raise ValueError("lifecycle.allow_pull requires a non-empty lifecycle.pull_allowlist (only listed models can be pulled)")
        names = [e.model for e in self.pull_allowlist]
        if len(set(names)) != len(names):
            raise ValueError("lifecycle.pull_allowlist lists a model more than once")
        if self.pull_store_budget_gb is not None and any(e.size_gb is None for e in self.pull_allowlist):
            raise ValueError("lifecycle.pull_store_budget_gb needs a size_gb on every pull_allowlist entry (the runtime does not report a size before it downloads)")
        return self

    def pull_entry(self, model: str) -> PullAllow | None:
        return next((e for e in self.pull_allowlist if e.model == model), None)


class BackendConfig(StrictModel):
    id: str
    type: Literal["ollama", "openai_compatible"]
    base_url: str
    api_key_env: str | None = None
    api_key: str | None = None
    # Declared execution locality. "local" is a trust declaration that is
    # cross-checked where the adapter has evidence (e.g. Ollama remote_model).
    # "cloud" (ADR-002) marks a third-party provider's backend; it is accepted only under
    # security.locality_mode: local_first_burst, on a host of the burst allow-list.
    locality: Literal["local", "remote", "cloud"] = "local"
    resource_pool: str | None = None
    discover: bool = True
    # Models to register when discovery is unavailable or incomplete.
    models: tuple[DeclaredModel, ...] = ()
    timeout_s: float = 600.0
    connect_timeout_s: float = 5.0
    # Largest verified number of alternatives in one native chat completion.
    max_chat_choices: int = Field(default=1, ge=1, le=16)
    # Per-backend concurrency ceiling (in addition to pool limits).
    max_concurrent: int = 4
    circuit_failure_threshold: int = 3
    circuit_cooldown_s: float = 30.0
    # Ollama only. The server-wide default context the operator configured on the runtime
    # (OLLAMA_CONTEXT_LENGTH / the app's context slider). Ollama does not expose that default for a
    # model that is not loaded, so without this the gateway assumes 4096 for every model whose
    # Modelfile sets no num_ctx. A declaration, with visible provenance; capped at the trained context.
    default_context_length: int | None = Field(default=None, ge=256, le=10_000_000)
    # Ollama only, opt-in. Remember the served context observed through /api/ps while a model was
    # loaded (per deployment fingerprint) and keep using it after the model unloads, instead of
    # falling back to the assumed default. Trade-off: if the runtime's context configuration is
    # lowered afterwards, the remembered value overstates the served context until the model is next
    # observed loaded - leave this off when the runtime's settings change often.
    remember_served_context: bool = False
    lifecycle: LifecycleConfig = LifecycleConfig()
    # openai_compatible only. How image/audio items are sent to an embedding model: "vllm_chat" is vLLM's
    # documented chat-style embeddings request (POST /v1/embeddings with `messages`); "auto" uses it when
    # the server is detected as vLLM; "none" refuses media items for this backend.
    multimodal_embeddings: Literal["auto", "vllm_chat", "none"] = "auto"
    # Ollama with lifecycle.managed: true only (WO 3.1). Seconds the runtime keeps a generative model loaded
    # after a chat call through the gateway, from 1 to 604800 (7 days). Applied by a prompt-less native
    # POST /api/generate after the answer, because the OpenAI-compatible endpoint does not document keep_alive
    # (docs/clients/ollama.md); that call can load a model, so it is a managed lifecycle operation, refreshed
    # only for a model observed resident and within admission (skipped otherwise).
    # Whole seconds only (a bool or a string such as "5m" is refused). Omitted: nothing is sent and the runtime's
    # own default applies. deployments[].keep_alive_s overrides it.
    keep_alive_s: StrictInt | None = Field(default=None, ge=1, le=KEEP_ALIVE_MAX_S)

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str) -> str:
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("base_url must start with http:// or https://")
        return v.rstrip("/")

    @model_validator(mode="after")
    def _keep_alive_backend(self) -> BackendConfig:
        if self.keep_alive_s is not None and self.type != "ollama":
            raise ValueError(f"backend {self.id}: keep_alive_s is supported only on type: ollama backends, not {self.type}")
        if self.keep_alive_s is not None and not self.lifecycle.managed:
            raise ValueError(
                f"backend {self.id}: keep_alive_s needs lifecycle.managed: true (the keep_alive call can load a model, "
                "and the gateway loads models only on managed backends)"
            )
        return self


class Capabilities(StrictModel):
    """Three-state capability declarations (operator overrides)."""

    tools: Tri = "unknown"
    tool_choice_required: Tri = "unknown"
    parallel_tools: Tri = "unknown"
    json_schema: Tri = "unknown"
    json_object: Tri = "unknown"
    streaming: Tri = "unknown"
    vision: Tri = "unknown"
    audio_in: Tri = "unknown"
    video_in: Tri = "unknown"
    thinking: Tri = "unknown"
    continuation: Tri = "unknown"


class DeclaredModel(StrictModel):
    name: str
    role: Literal["generative", "embedding", "decision", "ocr", "rerank", "guardrail"] = "generative"
    context_length: int | None = None
    max_output_tokens: int | None = None
    capabilities: Capabilities = Capabilities()
    tags: tuple[str, ...] = ()
    enabled: bool = True
    # Catalogue entry id for prior quality hints (optional).
    catalogue_id: str | None = None
    memory_gb_estimate: float | None = None
    embedding_dimensions: int | None = None
    # Operator-declared model identity (e.g. a weights digest or an exact revision id) for
    # backends that expose none. Used to prove that two embedding deployments are the same
    # model; a bare name match never is.
    identity: str | None = None


class DeploymentOverride(StrictModel):
    """Operator override applied after discovery, keyed by backend + model name."""

    backend: str
    model: str
    enabled: bool | None = None
    role: Literal["generative", "embedding", "decision", "ocr", "rerank", "guardrail"] | None = None
    context_length: int | None = None
    max_output_tokens: int | None = None
    capabilities: Capabilities | None = None
    tags: tuple[str, ...] | None = None
    catalogue_id: str | None = None
    memory_gb_estimate: float | None = None
    quality_prior: dict[str, float] | None = None  # task -> 0..1, labelled "operator"
    intended_use_note: str | None = None
    # Managed Ollama backends only (WO 3.1): overrides backends[].keep_alive_s for this deployment, 1 to 604800 s.
    keep_alive_s: StrictInt | None = Field(default=None, ge=1, le=KEEP_ALIVE_MAX_S)


# --------------------------------------------------------------------------- #
# Routing
# --------------------------------------------------------------------------- #
class ProfileWeights(StrictModel):
    quality: float = 1.0
    latency: float = 0.2
    residency: float = 0.15
    overhead: float = 0.05


class RoutingProfiles(StrictModel):
    quality: ProfileWeights = ProfileWeights(quality=1.0, latency=0.15, residency=0.1, overhead=0.05)
    balanced: ProfileWeights = ProfileWeights(quality=1.0, latency=0.45, residency=0.3, overhead=0.1)
    fast: ProfileWeights = ProfileWeights(quality=0.6, latency=1.0, residency=0.6, overhead=0.2)


class ClassifierConfig(StrictModel):
    enabled: bool = False
    backend: str | None = None
    model: str | None = None
    # How the classifier deployment is asked:
    #   "chat"     — a small generative model answers a JSON object through chat completions (default);
    #   "decision" — a decision model (role=decision, e.g. Ollama's nimble/clef/laya) answers one
    #                `choice` question over the task labels through its native decision endpoint
    #                (Ollama POST /v1/systemone) and returns per-label probabilities, no free text.
    mode: Literal["chat", "decision"] = "chat"
    timeout_s: float = 2.0
    max_input_chars: int = 1500
    # Only consult the classifier when deterministic classification is unsure.
    only_when_ambiguous: bool = True
    max_output_tokens: int = 64
    # The classifier receives an excerpt of the user's message. It must be a local deployment
    # unless the operator explicitly allows a remote one here AND security.locality_mode permits it.
    allow_remote: bool = False


class TokenEstimateConfig(StrictModel):
    chars_per_token: float = 3.0  # conservative (most tokenizers ~3.5-4.5 chars/token for English)
    per_message_overhead: int = 8
    image_tokens: int = 1200
    # Allowance per inline video part. No runtime reports video token cost before decoding; this is a
    # deliberately large placeholder so a video request is not squeezed into a small context.
    video_tokens: int = 8192
    tool_definition_overhead: int = 24
    default_max_output: int = 1024
    reasoning_budget: int = 2048
    safety_margin: float = 0.05
    # Total wall-clock budget for exact token counting across all candidate deployments.
    exact_count_deadline_s: float = 1.5


class LoadConfig(StrictModel):
    """Latency- and load-aware selection (routing/latency.py; docs/routing.md "Slow and saturated deployments").

    ``observe`` (default): the gateway measures serving latency on the requests it dispatches and every
    decision record shows, per candidate, the estimated wait, service time and where each number comes
    from — the choice itself is exactly what ranking decides. ``prefer``: among the candidates whose
    estimated quality is within ``max_quality_drop`` of the top-ranked one, the request goes to the one
    that is estimated to answer soonest, when that is at least ``min_gain_ms`` sooner. ``off``: nothing is
    measured or estimated. Hard filters (capability, context, privacy, health, memory), pinned sessions,
    tool round trips and continuations are never overridden in any mode."""

    mode: Literal["off", "observe", "prefer"] = "observe"
    # The most estimated quality a load-based move may give up, on the 0..1 scale of the candidates' quality.
    max_quality_drop: float = Field(default=0.05, ge=0.0, le=1.0)
    # A move must be estimated to answer at least this much sooner (hysteresis against flapping).
    min_gain_ms: float = Field(default=250.0, ge=0.0, le=600_000.0)
    # A load-based move never targets a deployment that is not resident (it would cost a model load and
    # possibly an eviction) unless this is set.
    allow_cold: bool = False
    # Observations: used from this many samples on, while the newest is younger than stale_after_s.
    min_samples: int = Field(default=3, ge=1, le=1000)
    stale_after_s: float = Field(default=900.0, gt=0, le=7 * 24 * 3600)
    ewma_alpha: float = Field(default=0.2, gt=0.0, le=1.0)


class BudgetConfig(StrictModel):
    """A time budget for requests of an alias (``aliases.<name>.budget``) or of one request
    (``"modelsaar": {"budget": {...}}``; a request can tighten its alias's budget, never loosen it).

    ``max_wait_ms`` is enforced exactly: the longest a request may wait for admission before it is
    dispatched. When it runs out the request moves to another eligible candidate that has a free slot (only
    where a load-based move is allowed) or is refused with ``503 wait_budget_exceeded`` — it never keeps
    queueing. ``max_latency_ms`` is a target on the *estimated* time to answer (first byte of a stream,
    the whole answer otherwise): the best-ranked candidate estimated to meet it is used; if none is,
    ``on_miss`` decides between the soonest candidate (``best_effort``) and ``503 latency_budget_unmeetable``
    (``reject``) before anything is dispatched."""

    max_wait_ms: int | None = Field(default=None, ge=0, le=3_600_000)
    max_latency_ms: int | None = Field(default=None, ge=1, le=3_600_000)
    on_miss: Literal["best_effort", "reject"] = "best_effort"

    def tightened_by(self, other: BudgetConfig | None) -> BudgetConfig:
        """This budget with ``other`` applied on top: each limit is the smaller one; ``reject`` is sticky."""
        if other is None:
            return self
        pick = lambda a, b: b if a is None else a if b is None else min(a, b)  # noqa: E731
        return BudgetConfig(
            max_wait_ms=pick(self.max_wait_ms, other.max_wait_ms),
            max_latency_ms=pick(self.max_latency_ms, other.max_latency_ms),
            on_miss="reject" if "reject" in (self.on_miss, other.on_miss) else "best_effort",
        )

    @property
    def active(self) -> bool:
        return self.max_wait_ms is not None or self.max_latency_ms is not None


class ResearchConfig(StrictModel):
    """Requests the user states as web research or as needing sources (task label ``research``;
    routing/requirements.py), and the measured evidence they are ranked on (routing/research.py).

    A deployment is ranked on research evidence only when an operator imported counts from real trials for
    its current fingerprint (``modelsaar research import``): how often a fresh web search was executed, and
    how many checked claims the cited sources supported. Without usable evidence a deployment is ranked on
    its labelled prior, as for any unmeasured task."""

    # Recognise explicit research / sourcing intent in the current user message. Off: such requests are
    # classified as in 1.0.0 (by tools, system prompt and history), and nothing below applies.
    detect: bool = True
    # A measurement is used from this many trials on ...
    min_trials: int = Field(default=5, ge=1, le=100_000)
    # ... and while the trials are younger than this (by the file's measured_at, not the import time).
    max_age_days: float = Field(default=30.0, gt=0, le=3650)
    # A session pinned to a deployment stays there whatever is asked (the 1.0 contract), so by default a
    # research turn in a conversation pinned elsewhere is answered by the pinned deployment. True: for a
    # new user turn that states research intent, when a usable research measurement exists for another
    # eligible deployment, the pin becomes a preference (the usual switching bonus) instead of a rule, so
    # measured research evidence can win; the session is then pinned to the deployment that answered.
    # Tool round trips and reasoning continuations are never affected.
    override_session_pin: bool = False


class RoutingConfig(StrictModel):
    default_profile: Literal["quality", "balanced", "fast"] = "quality"
    profiles: RoutingProfiles = RoutingProfiles()
    # Penalty subtracted from a non-resident deployment's score (hysteresis).
    switching_penalty: float = 0.08
    # WO 3.2. Milliseconds added to a non-resident candidate's estimated model load before its residency cost
    # is computed (resident candidates are unaffected). 0 (default) keeps ranking exactly as before; larger
    # values favour models that are already loaded. 0 to 600000 (10 minutes); negative values, booleans and
    # strings are refused. It changes ranking only: hard filters, pinned sessions, tool round trips and
    # continuations are never moved by it, and the time-to-answer estimates stay estimates of time.
    cold_load_penalty: StrictInt | StrictFloat = Field(default=0, ge=0, le=COLD_LOAD_PENALTY_MAX_MS)
    classifier: ClassifierConfig = ClassifierConfig()
    token_estimate: TokenEstimateConfig = TokenEstimateConfig()
    # Allow one bounded failover before response commitment on connection errors.
    pre_commit_failover: bool = True
    max_failover_attempts: int = 1
    # Conservative prior for deployments with no evidence (labelled uncalibrated).
    uncalibrated_prior: float = 0.5
    # Scheduling across hosts. "least_loaded": when the chosen deployment has verified replicas (the same
    # model identity served by another backend/host), dispatch to the replica whose backend and pool are
    # least occupied (in-flight + uncertain + queued, relative to their limits), and spill over to the next
    # replica when admission refuses the first. Different models are never treated as replicas, and a pinned
    # session, tool round trip or continuation stays where it is. "off": ranking order only (default).
    replica_scheduling: Literal["off", "least_loaded"] = "off"
    # Latency- and load-aware selection among candidates of comparable quality (see LoadConfig).
    load: LoadConfig = LoadConfig()
    # Explicit web-research requests and the measured evidence they are ranked on (see ResearchConfig).
    research: ResearchConfig = ResearchConfig()
    # Backends the administrator may target for capacity-based model placement.
    cluster_workers: tuple[str, ...] = ()
    cluster_job_lease_s: float = Field(default=30.0, ge=1, le=3600)
    cluster_max_jobs_per_key: int = Field(default=10_000, ge=1, le=10_000_000)
    cluster_max_job_records: int = Field(default=100_000, ge=1, le=10_000_000)


class CascadeConfig(StrictModel):
    """Opt-in cascade for one alias (routing/cascade.py): the best deployment under ``first_profile`` answers
    first; on a structural trigger the request is re-run on the next stage (the alias's own ranking).
    Non-streaming requests only; never inside a tool round trip, continuation or pinned session."""

    enabled: bool = False
    first_profile: Literal["fast", "balanced"] = "fast"
    escalate_on: tuple[Literal["length", "empty", "invalid_json", "missing_tool_call"], ...] = ("length", "empty", "invalid_json", "missing_tool_call")
    max_stages: int = Field(default=2, ge=2, le=3)


class AliasConfig(StrictModel):
    profile: Literal["quality", "balanced", "fast"] = "quality"
    sample_video_frames: bool = False  # opt-in for chat clients that cannot send per-request hints
    cascade: CascadeConfig = CascadeConfig()
    # Default time budget for requests of this alias (see BudgetConfig). None = no budget.
    budget: BudgetConfig | None = None
    require_tags: tuple[str, ...] = ()
    require_vision: bool = False
    # Restrict to these deployment ids (optional).
    deployments: tuple[str, ...] = ()
    description: str = ""


class AffinityConfig(StrictModel):
    mode: Literal["session", "stateless"] = "session"
    ttl_s: float = 3600.0
    max_sessions: int = 10000
    session_headers: tuple[str, ...] = ("X-ModelSaar-Session", "X-OpenWebUI-Chat-Id")
    body_fields: tuple[str, ...] = ("prompt_cache_key",)
    # Keep the same deployment while a tool round trip is outstanding even
    # without a session id (uses the tool_call ids as the continuity key).
    tool_round_trip_affinity: bool = True


class EmbeddingContract(StrictModel):
    alias: str
    deployments: tuple[str, ...]  # all must be the same model identity; validated at refresh
    dimensions: int | None = None
    normalized: bool = True
    # Reserved: the gateway never rewrites embedding inputs, so any non-empty prefix would be
    # a silent contract change. Rejected at load.
    query_prefix: str = ""
    document_prefix: str = ""
    # Optional expected identity (digest / revision) every member must match.
    identity: str | None = None
    note: str = ""
    # Input modalities of this index contract. Text-only by default: an image or audio item is refused
    # unless the contract lists the modality (and the deployment and backend path can embed it).
    modalities: tuple[Literal["text", "image", "audio", "video"], ...] = ("text",)

    @model_validator(mode="after")
    def _check(self) -> EmbeddingContract:
        if not self.deployments:
            raise ValueError(f"embedding contract {self.alias!r} lists no deployments")
        if self.query_prefix or self.document_prefix:
            raise ValueError(
                f"embedding contract {self.alias!r}: query_prefix/document_prefix are not applied by"
                " the gateway (inputs are forwarded verbatim); remove them"
            )
        return self


class ObservabilityConfig(StrictModel):
    decision_log: bool = True
    retention_days: int = 7
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class AdmissionConfig(StrictModel):
    # Hold an "uncertain" reservation after a disconnect until the backend is
    # confirmed idle or this many seconds elapse.
    uncertain_hold_s: float = 20.0
    max_queue: int = 32
    queue_timeout_s: float = 30.0


class GuardrailPipelineConfig(StrictModel):
    """``POST /v1/guardrails``. The guardian block follows the structure documented for IBM Granite
    Guardian (mode instruction, ``### Criteria:``, ``### Scoring Schema:``; block sent as the final user
    message). Its wording belongs to the judge model: adjust it to the model card you verified."""

    # Named criteria the operator vouches for (name -> criterion text). The gateway ships none.
    criteria: dict[str, str] = Field(default_factory=dict)
    template: str = (
        "<guardian>{mode}\n\n### Criteria: {criteria}\n\n"
        "### Scoring Schema: If the last {target}'s text meets the criteria, return 'yes'; otherwise, return 'no'."
    )
    think_instruction: str = "<think>"
    no_think_instruction: str = "<no-think>"
    max_criteria: int = Field(default=8, ge=1, le=32)
    max_output_tokens: int = Field(default=64, ge=8, le=4096)
    max_output_tokens_think: int = Field(default=1024, ge=64, le=16384)

    @property
    def custom_prompt(self) -> bool:
        fields = GuardrailPipelineConfig.model_fields
        return any(getattr(self, key) != fields[key].default for key in ("template", "think_instruction", "no_think_instruction"))

    @field_validator("template")
    @classmethod
    def _tpl(cls, v: str) -> str:
        for ph in ("{mode}", "{criteria}", "{target}"):
            if ph not in v:
                raise ValueError(f"pipelines.guardrail.template must contain {ph}")
        return v


class OcrLayoutConfig(StrictModel):
    """Optional layout stage for ``POST /v1/ocr`` (``"layout": true``): an operator-run layout-detection
    service is asked for the page's regions, the gateway crops them (needs the ``ocr-layout`` extra) and the
    OCR model recognises each one. The onnx engine instead runs a pinned local model. ``url`` is the full endpoint,
    e.g. a PaddleX-served PP-DocLayout model; the request is ``{<image_field>: <base64 image>}``."""

    # "service" (default): ask the operator-run layout service at `url`. "builtin": classical page
    # segmentation inside the gateway (layout_builtin.py; recursive X-Y cut, no model, no network call) —
    # text blocks in reading order on clean upright pages, without region classification.
    engine: Literal["service", "builtin", "onnx"] = "service"
    onnx_path: str | None = None
    onnx_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    # builtin only: white space, in multiples of the typical line height, that separates paragraphs / columns.
    builtin_paragraph_gap: float = Field(default=1.0, gt=0, le=20)
    builtin_column_gap: float = Field(default=2.0, gt=0, le=40)
    url: str | None = None
    image_field: str = "image"
    # Extra JSON fields sent with every layout request, e.g. {"visualize": false} for a PaddleX-served
    # pipeline so that it does not return a rendered image.
    request_extra: dict[str, bool | int | float | str | None] = Field(default_factory=dict)
    locality: Literal["local", "remote"] = "local"
    timeout_s: float = Field(default=60.0, gt=0, le=600)
    min_score: float = Field(default=0.5, ge=0.0, le=1.0)
    # Resource bounds of the layout stage. The compressed-size cap (max_image_bytes) does not bound what a
    # decoder allocates, so the DECODED page is limited by its header dimensions before any pixel is loaded,
    # and the crops by their summed area (before cropping) and summed encoded size (while cropping).
    max_page_pixels: int = Field(default=40_000_000, ge=1, le=400_000_000)
    max_crop_pixels_total: int = Field(default=80_000_000, ge=1, le=800_000_000)
    max_crop_bytes_total: int = Field(default=64_000_000, ge=1, le=1_000_000_000)
    # Bounds on the layout service's answer: bytes read and boxes accepted.
    max_response_bytes: int = Field(default=4_000_000, ge=64, le=64_000_000)
    max_boxes: int = Field(default=512, ge=1, le=10_000)
    # Layout label -> OCR task; labels listed in skip_labels are reported but not recognised; any other
    # label is recognised as text.
    label_tasks: dict[str, str] = Field(default_factory=lambda: {"table": "table", "formula": "formula", "display formula": "formula", "display_formula": "formula"})
    skip_labels: tuple[str, ...] = ("image", "figure", "chart", "seal", "header image", "footer image", "header_image", "footer_image")

    @field_validator("url")
    @classmethod
    def _u(cls, v: str | None) -> str | None:
        if v is not None and not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("pipelines.ocr.layout.url must start with http:// or https://")
        return v


class OcrPipelineConfig(StrictModel):
    """``POST /v1/ocr``: recognition stage only (no layout analysis). Task -> the model's task-prefix prompt."""

    task_prompts: dict[str, str] = Field(
        default_factory=lambda: {"text": "Text Recognition:", "table": "Table Recognition:", "formula": "Formula Recognition:"}
    )
    max_regions: int = Field(default=16, ge=1, le=256)
    max_output_tokens: int = Field(default=4096, ge=16, le=65536)
    max_image_bytes: int = Field(default=8_000_000, ge=1024, le=64_000_000)
    layout: OcrLayoutConfig = OcrLayoutConfig()


class LearningConfig(StrictModel):
    """Opt-in adaptive learning from outcomes (learning.py, docs/learning.md). Disabled = nothing recorded."""

    enabled: bool = False
    holdout_fraction: float = Field(default=0.2, gt=0.0, lt=0.9)
    # A (deployment, task) cell enters a policy only with at least this many training outcomes.
    min_samples: int = Field(default=20, ge=1)
    # A policy can be activated only when at least this many holdout outcomes were scored ...
    min_holdout: int = Field(default=10, ge=1)
    # ... and its Brier score beats the current estimates by at least this margin.
    min_improvement: float = Field(default=0.0, ge=0.0, le=1.0)
    retention_days: int = Field(default=30, ge=1, le=3650)


class ResponsesStoreConfig(StrictModel):
    """Opt-in local response store for ``POST /v1/responses`` (responses_store.py). Enabling it lets a
    request ask for ``store: true`` and continue with ``previous_response_id``; content is then kept at
    rest in the state database, per API key, until ``ttl_s`` passes or the response is deleted."""

    enabled: bool = False
    ttl_s: float = Field(default=86400.0, gt=0, le=90 * 86400)
    max_bytes: int = Field(default=2_000_000, ge=1024, le=64_000_000)
    max_chain: int = Field(default=64, ge=1, le=1024)


class ConversationsConfig(StrictModel):
    """Opt-in Conversations API (conversations.py): caller-scoped, bounded conversation state for
    ``POST /v1/responses``. Content at rest in the state database until ``ttl_s`` after the last write or
    until deleted. Needs ``protocols.responses_store.enabled``."""

    enabled: bool = False
    ttl_s: float = Field(default=7 * 86400.0, gt=0, le=365 * 86400)
    max_items: int = Field(default=500, ge=2, le=20_000)
    max_item_bytes: int = Field(default=200_000, ge=256, le=16_000_000)
    max_conversations_per_key: int = Field(default=1000, ge=1, le=1_000_000)
    # A response's hold on its conversation expires this long after its last sign of life (the start, or a
    # stream frame). Longer than any non-streaming request should take; a turn that outlives it and is
    # overtaken by another writer is not stored and says so.
    turn_timeout_s: float = Field(default=600.0, ge=0.05, le=86400)


class ProtocolsConfig(StrictModel):
    responses_store: ResponsesStoreConfig = ResponsesStoreConfig()
    conversations: ConversationsConfig = ConversationsConfig()

    @model_validator(mode="after")
    def _conversations_need_the_store(self) -> ProtocolsConfig:
        if self.conversations.enabled and not self.responses_store.enabled:
            raise ValueError("protocols.conversations.enabled requires protocols.responses_store.enabled: true (conversations are stored state)")
        return self


class EnsembleConfig(StrictModel):
    """Bounded ensembles over CLOSED choices only (``POST /v1/vote``; ``ensemble`` on ``/v1/guardrails``).
    Free-text answers are never aggregated."""

    max_members: int = Field(default=3, ge=2, le=9)
    max_choices: int = Field(default=16, ge=2, le=64)
    max_output_tokens: int = Field(default=1024, ge=16, le=8192)


class FreeTextEnsembleConfig(StrictModel):
    """Opt-in free-text ensembles (``POST /v1/ensemble``; ensemble_text.py). Off by default. Candidates from
    distinct deployments, then an explicit ``select`` (closed-choice vote by judges) or ``synthesize`` (one
    named deployment) step. Every bound here is a hard limit on one request."""

    enabled: bool = False
    max_candidates: int = Field(default=3, ge=2, le=5)
    max_judges: int = Field(default=3, ge=1, le=5)
    max_output_tokens: int = Field(default=1024, ge=16, le=8192)
    max_request_chars: int = Field(default=20_000, ge=100, le=400_000)
    # Wall-clock budget for the whole request; a candidate not started before it runs out is reported as skipped.
    deadline_s: float = Field(default=300.0, gt=0, le=3600)


class VideoFramesConfig(StrictModel):
    enabled: bool = False
    frames: int = Field(default=4, ge=2, le=12)
    max_seconds: float = Field(default=15, gt=0, le=30)
    max_bytes: int = Field(default=8 * 1024 * 1024, ge=1024, le=16 * 1024 * 1024)
    timeout_s: float = Field(default=8, gt=0, le=30)


class PipelinesConfig(StrictModel):
    video_frames: VideoFramesConfig = VideoFramesConfig()
    guardrail: GuardrailPipelineConfig = GuardrailPipelineConfig()
    ocr: OcrPipelineConfig = OcrPipelineConfig()
    ensemble: EnsembleConfig = EnsembleConfig()
    free_text_ensemble: FreeTextEnsembleConfig = FreeTextEnsembleConfig()


# --------------------------------------------------------------------------- #
# Hosted tools (opt-in; docs/hosted-tools.md)
# --------------------------------------------------------------------------- #
_TOOL_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}")
_PARAM_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,39}")
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
_HEADER_NAME = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,63}")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_FORBIDDEN_TOOL_HEADERS = frozenset({"host", "content-length", "transfer-encoding", "connection", "content-type", "accept", "accept-encoding", "mcp-session-id", "mcp-protocol-version"})
RESERVED_TOOL_NAMES = frozenset({"file_search"})


def _hostport(url: str) -> tuple[str, str]:
    """(hostname, host:port with the scheme's default port made explicit) of an http(s) URL."""
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return host, f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def _tool_url_problem(url: str) -> str | None:
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises on a malformed port
    except ValueError as e:
        return f"not a valid URL ({e})"
    if parts.scheme not in ("http", "https"):
        return "must start with http:// or https://"
    if not parts.hostname:
        return "has no host"
    if parts.username is not None or parts.password is not None:
        return "must not carry credentials (use header_env)"
    if parts.fragment:
        return "must not have a fragment"
    if "{" in parts.netloc or "}" in parts.netloc or "{" in parts.scheme:
        return "placeholders are allowed in the path and in query values only; the scheme, host and port are fixed"
    return None


def _check_header_env(where: str, header_env: dict[str, str]) -> None:
    for h, env in header_env.items():
        if not _HEADER_NAME.fullmatch(h) or h.lower() in _FORBIDDEN_TOOL_HEADERS:
            raise ValueError(f"{where}: header_env header {h!r} is not allowed")
        if not _ENV_NAME.fullmatch(env):
            raise ValueError(f"{where}: header_env[{h!r}] must name an environment variable (the value is read from the environment, never from this file)")


class FileSearchTool(StrictModel):
    """A local document set the operator registers (``modelsaar tools add-document``), searched by
    similarity through an existing embeddings alias. Plain UTF-8 text only; nothing is fetched."""

    name: str
    description: str = Field(default="", max_length=1024)
    embedding_alias: str
    max_results: int = Field(default=5, ge=1, le=20)
    chunk_chars: int = Field(default=1200, ge=200, le=8000)
    chunk_overlap: int = Field(default=150, ge=0, le=2000)
    max_documents: int = Field(default=200, ge=1, le=10000)
    max_document_bytes: int = Field(default=1_048_576, ge=1024, le=16 * 1024 * 1024)
    max_chunks: int = Field(default=5000, ge=1, le=50000)

    @model_validator(mode="after")
    def _check(self) -> FileSearchTool:
        if self.chunk_overlap >= self.chunk_chars:
            raise ValueError(f"hosted_tools.file_search[{self.name}]: chunk_overlap must be smaller than chunk_chars")
        return self


class HttpTool(StrictModel):
    """One fixed HTTP call the model may ask for: a fixed method and URL template on an allow-listed
    host, with declared scalar parameters. Path placeholders are percent-encoded; every other declared
    parameter is sent as a query value (GET) or as the JSON body (POST). Redirects are never followed."""

    name: str
    description: str = Field(max_length=1024)
    method: Literal["GET", "POST"] = "GET"
    url: str
    # JSON-schema subset: {"type": "object", "properties": {name: {"type": string|integer|number|boolean,
    # "description", "enum", "maxLength", "minimum", "maximum"}}, "required": [...]}.
    parameters: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    # Request headers whose VALUE is read from the named environment variable at call time (credentials
    # for the tool's endpoint). Values never appear in the config, in a response, in the audit or in logs.
    header_env: dict[str, str] = Field(default_factory=dict)
    timeout_s: float = Field(default=10.0, gt=0, le=120)
    max_response_bytes: int = Field(default=16384, ge=64, le=1_048_576)

    @model_validator(mode="after")
    def _check(self) -> HttpTool:
        where = f"hosted_tools.http[{self.name}]"
        problem = _tool_url_problem(self.url)
        if problem:
            raise ValueError(f"{where}: url {problem}")
        p = self.parameters
        if not isinstance(p, dict) or p.get("type") != "object" or not isinstance(p.get("properties", {}), dict) or set(p) - {"type", "properties", "required", "additionalProperties"}:
            raise ValueError(f"{where}: parameters must be {{type: object, properties: {{...}}, required: [...]}}")
        if p.get("additionalProperties") not in (None, False):
            raise ValueError(f"{where}: parameters.additionalProperties must be false (undeclared arguments are always refused)")
        props = p.get("properties", {})
        for pname, spec in props.items():
            if not _PARAM_NAME.fullmatch(str(pname)):
                raise ValueError(f"{where}: parameter name {pname!r} is not allowed")
            if not isinstance(spec, dict) or spec.get("type") not in ("string", "integer", "number", "boolean") or set(spec) - {"type", "description", "enum", "maxLength", "minimum", "maximum"}:
                raise ValueError(f"{where}: parameter {pname!r} must be a scalar (string, integer, number, boolean) with optional description, enum, maxLength, minimum, maximum")
            if "enum" in spec and (not isinstance(spec["enum"], list) or not spec["enum"] or any(isinstance(v, (dict, list)) or v is None for v in spec["enum"])):
                raise ValueError(f"{where}: parameter {pname!r}: enum must be a non-empty list of scalars")
        req = p.get("required", [])
        if not isinstance(req, list) or any(r not in props for r in req):
            raise ValueError(f"{where}: parameters.required must list declared parameters")
        from urllib.parse import urlsplit

        parts = urlsplit(self.url)
        used = _PLACEHOLDER.findall(parts.path) + _PLACEHOLDER.findall(parts.query)
        if "{" in _PLACEHOLDER.sub("", parts.path + parts.query) or "}" in _PLACEHOLDER.sub("", parts.path + parts.query):
            raise ValueError(f"{where}: url has an unbalanced placeholder")
        for ph in used:
            if ph not in props:
                raise ValueError(f"{where}: url placeholder {{{ph}}} is not a declared parameter")
        for ph in _PLACEHOLDER.findall(parts.path):
            if ph not in req:
                raise ValueError(f"{where}: path placeholder {{{ph}}} must be a required parameter")
        for piece in parts.query.split("&"):
            key = piece.split("=", 1)[0]
            if "{" in key:
                raise ValueError(f"{where}: placeholders are allowed in query values, not in query names")
        _check_header_env(where, self.header_env)
        return self


class McpTool(StrictModel):
    """One MCP server on a local (loopback) address, spoken to over the Streamable HTTP transport, with an
    explicit allowlist of its tool names. stdio servers are not supported: the gateway starts no processes."""

    name: str  # the `server_label` on the wire
    url: str
    tools: tuple[str, ...]
    header_env: dict[str, str] = Field(default_factory=dict)
    timeout_s: float = Field(default=15.0, gt=0, le=120)
    max_response_bytes: int = Field(default=16384, ge=64, le=1_048_576)

    @model_validator(mode="after")
    def _check(self) -> McpTool:
        import ipaddress

        where = f"hosted_tools.mcp[{self.name}]"
        problem = _tool_url_problem(self.url) or ("must not contain placeholders" if "{" in self.url else None)
        if problem:
            raise ValueError(f"{where}: url {problem}")
        host, _ = _hostport(self.url)
        try:
            local = ipaddress.ip_address(host).is_loopback
        except ValueError:
            local = host == "localhost"
        if not local:
            raise ValueError(f"{where}: MCP servers must be on a loopback address (127.0.0.0/8, ::1 or localhost); {host!r} is not")
        if not self.tools:
            raise ValueError(f"{where}: tools must list the MCP tool names this server may be asked for (nothing is offered by default)")
        if len(set(self.tools)) != len(self.tools):
            raise ValueError(f"{where}: tools lists a name more than once")
        for t in self.tools:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", t) or len(self.name) + 2 + len(t) > 64:
                raise ValueError(f"{where}: tool name {t!r} is not usable (letters, digits, _ and -; label and name together at most 62 characters)")
        _check_header_env(where, self.header_env)
        return self


class ToolAccess(StrictModel):
    """Which catalogue tools one API key may use. ``caller`` is the key's full identity: the SHA-256 of
    the key, 64 hex characters (`modelsaar tools callers` prints it), so no key appears in the config.
    Authorization compares the whole digest. The 12-character audit id shown in the hosted-tool call audit is
    a display prefix of it and is never used to authorize anything. Decision records carry no keyed caller id:
    their only caller field is ``"loopback-trusted"``, on keyless requests served under
    ``security.trust_loopback``."""

    caller: str
    tools: tuple[str, ...]

    @model_validator(mode="after")
    def _check(self) -> ToolAccess:
        if not re.fullmatch(r"[0-9a-f]{64}", self.caller):
            raise ValueError(
                "hosted_tools.access[].caller must be the full SHA-256 of the API key (64 lower-case hex characters; "
                "`modelsaar tools callers` prints it). The 12-character audit id of the hosted-tool call audit is a display prefix and is not accepted"
            )
        return self


class HostedToolsConfig(StrictModel):
    """Opt-in hosted tools on ``POST /v1/responses`` (hosted_tools.py; docs/hosted-tools.md). Off by default.

    The catalogue below is everything that exists: a document search over text the operator registered,
    fixed HTTP calls on allow-listed hosts, and tools of MCP servers on loopback addresses. There is no
    code interpreter, shell, computer use, image generation or open web search, and a request can never
    supply a URL, a host, a header or a command. A key can use a tool only if it is allowed to."""

    enabled: bool = False
    # Hard limits on one response.
    max_steps: int = Field(default=4, ge=1, le=16)  # model turns
    max_calls: int = Field(default=8, ge=1, le=64)  # hosted tool calls
    deadline_s: float = Field(default=120.0, gt=0, le=3600)  # wall clock for tool work; checked before every step and call
    max_result_bytes: int = Field(default=16384, ge=256, le=1_048_576)  # one tool result as handed to the model (UTF-8)
    max_total_result_bytes: int = Field(default=65536, ge=256, le=8 * 1024 * 1024)
    audit_max_rows: int = Field(default=10000, ge=100, le=1_000_000)
    # Hosts (host or host:port) the http and mcp tools may connect to. Every tool URL must be on it.
    allowed_hosts: tuple[str, ...] = ()
    # Catalogue names every authenticated key may use (default: none), and per-key allowlists.
    default_tools: tuple[str, ...] = ()
    access: tuple[ToolAccess, ...] = ()
    file_search: tuple[FileSearchTool, ...] = ()
    http: tuple[HttpTool, ...] = ()
    mcp: tuple[McpTool, ...] = ()

    def names(self) -> dict[str, str]:
        return {**{t.name: "file_search" for t in self.file_search}, **{t.name: "http" for t in self.http}, **{t.name: "mcp" for t in self.mcp}}

    @model_validator(mode="after")
    def _check(self) -> HostedToolsConfig:
        all_names = [t.name for t in (*self.file_search, *self.http, *self.mcp)]
        for n in all_names:
            if not _TOOL_NAME.fullmatch(n) or n in RESERVED_TOOL_NAMES or "__" in n:
                raise ValueError(f"hosted_tools: tool name {n!r} is not allowed (a letter, then letters, digits, _ or -; at most 40; not 'file_search'; no '__')")
        if len(set(all_names)) != len(all_names):
            raise ValueError("hosted_tools: tool names must be unique across file_search, http and mcp")
        allowed = {h.lower() for h in self.allowed_hosts}
        for t in (*self.http, *self.mcp):
            host, hostport = _hostport(t.url)
            if host not in allowed and f"[{host}]" not in allowed and hostport not in allowed:
                raise ValueError(f"hosted_tools: the host of tool {t.name!r} ({hostport}) is not on hosted_tools.allowed_hosts")
        known = set(all_names)
        for n in (*self.default_tools, *(n for a in self.access for n in a.tools)):
            if n not in known:
                raise ValueError(f"hosted_tools: access names tool {n!r}, which is not in the catalogue")
        callers = [a.caller for a in self.access]
        if len(set(callers)) != len(callers):
            raise ValueError("hosted_tools.access lists a caller more than once")
        if self.max_result_bytes > self.max_total_result_bytes:
            raise ValueError("hosted_tools.max_result_bytes cannot exceed max_total_result_bytes")
        return self

    def allowed_for(self, key_sha256: str) -> frozenset[str]:
        """The tools of the key whose full SHA-256 digest is ``key_sha256`` (never a prefix of it)."""
        own = next((a.tools for a in self.access if hmac.compare_digest(a.caller, key_sha256)), ()) if len(key_sha256) == 64 else ()
        return frozenset((*self.default_tools, *own))


# --------------------------------------------------------------------------- #
# Opt-in cloud burst (ADR-002, WO 4.2): configuration and load-time validation only. Nothing here routes to
# or contacts a cloud deployment; the escalation predicate, caps ledger, redaction and dispatch are WO 4.3-4.6.
# --------------------------------------------------------------------------- #
# Keys that would carry a secret inline. A burst credential is a reference (an environment-variable name or a
# file path), read at dispatch; a value under one of these keys is refused, and the message never repeats it.
_INLINE_SECRET_KEYS = frozenset({"api_key", "key", "secret", "token", "password", "authorization", "value"})
_PROVIDER_NAME = re.compile(r"[a-z][a-z0-9_-]{0,39}")
_BURST_HOST = re.compile(r"(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(:[0-9]{1,5})?")


def _refuse_inline_secret(where: str, data: Any) -> None:
    if isinstance(data, dict):
        found = sorted(str(k) for k in data if str(k).lower() in _INLINE_SECRET_KEYS)
        if found:
            raise ValueError(
                f"{where}: blocker: an inline secret is not accepted (key {', '.join(found)}; the value is not shown); "
                "remedy: remove it and give credential: {env: VARIABLE_NAME} or credential: {file: /path/to/key-file}, "
                "read at dispatch"
            )


class BurstCredential(StrictModel):
    """Where a provider's API key is read at dispatch: exactly one of an environment-variable name or a file
    path. Never the key itself."""

    env: str | None = None
    file: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_inline(cls, data: Any) -> Any:
        _refuse_inline_secret("burst.providers[].credential", data)
        return data

    @model_validator(mode="after")
    def _one_reference(self) -> BurstCredential:
        if (self.env is None) == (self.file is None):
            raise ValueError(
                "burst.providers[].credential: blocker: give exactly one of env or file; "
                "remedy: credential: {env: VARIABLE_NAME} or credential: {file: /path/to/key-file}"
            )
        if self.env is not None and not _ENV_NAME.fullmatch(self.env):
            raise ValueError(
                "burst.providers[].credential.env: blocker: not an environment-variable name (letters, digits and _, "
                "not starting with a digit; the value is not shown); remedy: name the variable that holds the key, "
                "never the key itself"
            )
        if self.file is not None and (not self.file.strip() or "\n" in self.file):
            raise ValueError("burst.providers[].credential.file: blocker: not a file path; remedy: give the path of the key file")
        return self


class BurstProvider(StrictModel):
    """An allow-listed cloud provider: its name, the hosts a `locality: cloud` backend of it may use (exact host
    or host:port), and its credential reference."""

    name: str
    hosts: tuple[str, ...] = Field(min_length=1)
    credential: BurstCredential

    @model_validator(mode="before")
    @classmethod
    def _no_inline(cls, data: Any) -> Any:
        _refuse_inline_secret("burst.providers[]", data)
        return data

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not _PROVIDER_NAME.fullmatch(v):
            raise ValueError("provider name must be a lower-case letter, then lower-case letters, digits, _ or -; at most 40")
        return v

    @field_validator("hosts")
    @classmethod
    def _hosts(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        out = []
        for h in v:
            if not _BURST_HOST.fullmatch(h):
                raise ValueError(f"host {h!r} must be an exact host or host:port (no scheme, path, user or wildcard)")
            out.append(h.lower())
        return tuple(out)


class BurstPrice(StrictModel):
    """Declared price of one cloud deployment (backend + model), per million input and output tokens, in the one
    currency unit the operator uses for every price and spend cap (no conversion)."""

    backend: str
    model: str
    input_per_million: StrictFloat | StrictInt = Field(ge=0)
    output_per_million: StrictFloat | StrictInt = Field(ge=0)


class BurstConfig(StrictModel):
    """The `burst:` section, used only with `security.locality_mode: local_first_burst` (ADR-002)."""

    providers: tuple[BurstProvider, ...] = ()
    prices: tuple[BurstPrice, ...] = ()
    # Hard caps over all callers (UTC day and month), in the price table's currency unit; all three are
    # required in burst mode. Enforced by WO 4.4.
    daily_spend_cap: StrictFloat | StrictInt | None = Field(default=None, gt=0)
    monthly_spend_cap: StrictFloat | StrictInt | None = Field(default=None, gt=0)
    daily_request_cap: StrictInt | None = Field(default=None, gt=0)
    # Redaction of text sent to a cloud deployment only (WO 4.5). `engine` needs the optional `pii` extra.
    pii_redaction: Literal["off", "builtin", "engine"] = "off"
    require_redaction: bool = False

    @model_validator(mode="before")
    @classmethod
    def _no_inline(cls, data: Any) -> Any:
        _refuse_inline_secret("burst", data)
        return data

    @model_validator(mode="after")
    def _check(self) -> BurstConfig:
        names = [p.name for p in self.providers]
        if len(set(names)) != len(names):
            raise ValueError("burst.providers: blocker: a provider name is listed more than once; remedy: give each provider once")
        hosts = [h for p in self.providers for h in p.hosts]
        if len(set(hosts)) != len(hosts):
            raise ValueError("burst.providers: blocker: a host is listed more than once; remedy: list each host under one provider only")
        keys = [(p.backend, p.model) for p in self.prices]
        if len(set(keys)) != len(keys):
            raise ValueError("burst.prices: blocker: a deployment has more than one price entry; remedy: keep one entry per backend and model")
        return self

    def provider_for(self, base_url: str) -> BurstProvider | None:
        """The provider whose allow-listed hosts contain this URL's host (exact host, or host:port with the
        scheme's default port made explicit), or None."""
        host, hostport = _hostport(base_url)
        for p in self.providers:
            for h in p.hosts:
                if h in (host, hostport, f"[{host}]"):
                    return p
        return None


class Config(StrictModel):
    version: int = CONFIG_VERSION
    server: ServerConfig = ServerConfig()
    security: SecurityConfig = SecurityConfig()
    resource_pools: tuple[ResourcePool, ...] = ()
    backends: tuple[BackendConfig, ...] = ()
    deployments: tuple[DeploymentOverride, ...] = ()
    aliases: dict[str, AliasConfig] = Field(
        default_factory=lambda: {
            "auto": AliasConfig(profile="quality", description="Best expected quality within limits"),
            "auto-quality": AliasConfig(profile="quality"),
            "auto-balanced": AliasConfig(profile="balanced"),
            "auto-fast": AliasConfig(profile="fast"),
            "auto-code": AliasConfig(profile="quality", require_tags=("code",)),
            "auto-vision": AliasConfig(profile="quality", require_vision=True),
        }
    )
    routing: RoutingConfig = RoutingConfig()
    affinity: AffinityConfig = AffinityConfig()
    embeddings: tuple[EmbeddingContract, ...] = ()
    admission: AdmissionConfig = AdmissionConfig()
    observability: ObservabilityConfig = ObservabilityConfig()
    pipelines: PipelinesConfig = PipelinesConfig()
    learning: LearningConfig = LearningConfig()
    protocols: ProtocolsConfig = ProtocolsConfig()
    hosted_tools: HostedToolsConfig = HostedToolsConfig()
    # Opt-in cloud burst (ADR-002). Absent unless configured, and then left out of every dump, so a
    # configuration without it serialises exactly as before WO 4.2.
    burst: BurstConfig | None = None

    # Set by the loader; not part of the file.
    config_path: str | None = Field(default=None, exclude=True)
    config_hash: str = Field(default="", exclude=True)

    @model_validator(mode="after")
    def _check(self) -> Config:
        if self.version != CONFIG_VERSION:
            raise ValueError(
                f"config version {self.version} is not supported by this build (expected {CONFIG_VERSION}); "
                "run `modelsaar config migrate`"
            )
        ids = [b.id for b in self.backends]
        if len(ids) != len(set(ids)):
            raise ValueError("backend ids must be unique")
        contracts = {c.alias: c for c in self.embeddings}
        for fs in self.hosted_tools.file_search:
            c = contracts.get(fs.embedding_alias)
            if c is None or "text" not in c.modalities:
                raise ValueError(f"hosted_tools.file_search[{fs.name}]: embedding_alias {fs.embedding_alias!r} must be an embeddings[] alias that accepts text")
        pools = {p.id for p in self.resource_pools}
        workers = self.routing.cluster_workers
        if len(set(workers)) != len(workers) or set(workers) - set(ids):
            raise ValueError("routing.cluster_workers must contain unique configured backend ids")
        for b in self.backends:
            if b.resource_pool and b.resource_pool not in pools:
                raise ValueError(f"backend {b.id} references unknown resource_pool {b.resource_pool}")
        backend_cfgs = {b.id: b for b in self.backends}
        for o in self.deployments:
            if o.keep_alive_s is None:
                continue
            b = backend_cfgs.get(o.backend)
            if b is None or b.type != "ollama":
                raise ValueError(
                    f"deployments[{o.backend}/{o.model}]: keep_alive_s needs a configured type: ollama backend "
                    f"(backend {o.backend!r} is {b.type if b is not None else 'not configured'})"
                )
            if not b.lifecycle.managed:
                raise ValueError(
                    f"deployments[{o.backend}/{o.model}]: keep_alive_s needs lifecycle.managed: true on backend {o.backend!r} "
                    "(the keep_alive call can load a model, and the gateway loads models only on managed backends)"
                )
        if self.security.trust_loopback:
            # Checked before the LAN rule so that each refusal names trust_loopback as the blocker.
            if self.server.host != "127.0.0.1":
                raise ValueError(
                    f"security.trust_loopback requires server.host to be exactly 127.0.0.1, not {self.server.host!r} "
                    "(localhost and ::1 are refused too: only the IPv4 loopback peer 127.0.0.1 is trusted); "
                    "set server.host: 127.0.0.1 or turn trust_loopback off"
                )
            if self.security.allow_lan:
                raise ValueError(
                    "security.trust_loopback cannot be combined with security.allow_lan: true; "
                    "set security.allow_lan: false or turn trust_loopback off"
                )
            signals = container_signals()
            if signals:
                raise ValueError(
                    f"security.trust_loopback is refused inside a container (found: {', '.join(signals)}): processes that "
                    "share the container's network can reach it as 127.0.0.1; turn trust_loopback off and use the API key"
                )
        if self.security.allow_lan is False and self.server.host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError(
                "server.host is not loopback but security.allow_lan is false; "
                "set security.allow_lan: true explicitly to expose the gateway on the LAN"
            )
        if self.security.local_only_routing and self.hosted_tools.enabled:
            import ipaddress

            for t in self.hosted_tools.http:
                host, hostport = _hostport(t.url)
                try:
                    local = ipaddress.ip_address(host).is_loopback
                except ValueError:
                    local = host == "localhost"
                if not local:
                    raise ValueError(
                        f"hosted_tools.http[{t.name}]: {hostport} is not a loopback address; under security.locality_mode={self.security.locality_mode} "
                        "tool calls stay on this host (set security.locality_mode: allow_remote only if remote tool calls are acceptable)"
                    )
        for a in self.aliases:
            if not a.startswith("auto"):
                raise ValueError(f"alias names must start with 'auto' (got {a!r})")
        cl = self.routing.classifier
        if cl.enabled and (not cl.backend or not cl.model):
            raise ValueError("routing.classifier.enabled requires backend and model")
        self._check_burst()
        return self

    def _check_burst(self) -> None:
        """Load-time refusals for the opt-in cloud burst (ADR-002, WO 4.2). Each names its blocker and remedy."""
        mode = self.security.locality_mode
        cloud = [b for b in self.backends if b.locality == "cloud"]
        if mode != "local_first_burst":
            if cloud:
                raise ValueError(
                    f"backend {cloud[0].id}: blocker: locality: cloud is configured under security.locality_mode: {mode}, "
                    "and a cloud backend may exist only in burst mode; remedy: remove the backend, or set "
                    "security.locality_mode: local_first_burst with a burst: section (allow-list, credential "
                    "reference and caps)"
                )
            if self.burst is not None:
                raise ValueError(
                    f"burst: blocker: a burst: section is configured under security.locality_mode: {mode}, where it "
                    "would have no effect; remedy: remove it, or set security.locality_mode: local_first_burst"
                )
            return
        b = self.burst
        if b is None:
            raise ValueError(
                "security.locality_mode: local_first_burst: blocker: the burst: section is missing, so there are no "
                "caps; remedy: add burst: with daily_spend_cap, monthly_spend_cap and daily_request_cap"
            )
        missing = [n for n in ("daily_spend_cap", "monthly_spend_cap", "daily_request_cap") if getattr(b, n) is None]
        if missing:
            raise ValueError(
                f"burst: blocker: burst mode needs hard caps, and {', '.join(missing)} {'is' if len(missing) == 1 else 'are'} "
                f"missing; remedy: set {', '.join(f'burst.{n}' for n in missing)} to a positive limit"
            )
        for c in cloud:
            if c.api_key is not None:
                raise ValueError(
                    f"backend {c.id}: blocker: an inline secret (api_key) is not accepted on a cloud backend (the value "
                    "is not shown); remedy: remove api_key and give the provider's credential in "
                    "burst.providers[].credential as {env: VARIABLE_NAME} or {file: /path/to/key-file}"
                )
            if c.api_key_env is not None:
                raise ValueError(
                    f"backend {c.id}: blocker: a cloud backend takes its credential from its burst provider, not from "
                    "api_key_env; remedy: remove api_key_env and set burst.providers[].credential: {env: "
                    "VARIABLE_NAME}"
                )
            if b.provider_for(c.base_url) is None:
                host, hostport = _hostport(c.base_url)
                raise ValueError(
                    f"backend {c.id}: blocker: cloud host {hostport} is not on the burst allow-list; remedy: add "
                    f"{host} or {hostport} to the hosts of its provider in burst.providers, or remove the backend"
                )
        cloud_ids = {c.id for c in cloud}
        for pr in b.prices:
            if pr.backend not in cloud_ids:
                raise ValueError(
                    f"burst.prices[{pr.backend}/{pr.model}]: blocker: backend {pr.backend!r} is not a configured "
                    "locality: cloud backend; remedy: price only deployments of cloud backends"
                )

    @model_serializer(mode="wrap")
    def _omit_absent_burst(self, handler: SerializerFunctionWrapHandler) -> Any:
        # A configuration without `burst:` dumps exactly as before WO 4.2 (golden test against the Phase 3 tip).
        data = handler(self)
        if self.burst is None and isinstance(data, dict):
            data.pop("burst", None)
        return data

    # Resolve a path relative to the config directory.
    def resolve(self, p: str) -> Path:
        path = Path(p).expanduser()
        if path.is_absolute():
            return path
        base = Path(self.config_path).parent if self.config_path else Path.cwd()
        return base / path

    @property
    def config_dir(self) -> Path:
        return Path(self.config_path).parent if self.config_path else Path.cwd()


def default_config_path() -> Path:
    env = os.environ.get("MODELSAAR_CONFIG")
    if env:
        return Path(env).expanduser()
    home = os.environ.get("MODELSAAR_HOME")
    base = Path(home).expanduser() if home else Path.home() / ".modelsaar"
    return base / "config.yaml"


def load_config(path: Path | None = None) -> Config:
    path = path or default_config_path()
    raw = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw) or {}
    if not isinstance(data, dict):
        raise ValueError("config root must be a mapping")
    cfg = Config.model_validate(data)
    import hashlib

    h = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return cfg.model_copy(update={"config_path": str(path), "config_hash": h})


def with_trust_loopback(cfg: Config) -> Config:
    """``cfg`` with ``security.trust_loopback`` on, for one run (``modelsaar serve --trust-loopback``). The whole
    configuration is validated again (``model_copy`` would skip the validators, and with them the refusals);
    ``config_path`` and ``config_hash`` stay those of the file, which is not written."""
    data = cfg.model_dump(mode="json", exclude={"config_path", "config_hash"})
    data["security"]["trust_loopback"] = True
    return Config.model_validate(data).model_copy(update={"config_path": cfg.config_path, "config_hash": cfg.config_hash})


def validation_messages(e: Exception) -> list[str]:
    """The messages of a pydantic configuration error, each prefixed by its location when it has one, without
    the input pydantic's own text quotes beside them (which can be any part of the file, inline API keys
    included). Anything else is returned as its own text."""
    errors = getattr(e, "errors", None)
    if callable(errors):
        try:
            out = []
            for err in errors(include_input=False, include_url=False):
                msg = str(err.get("msg", "")).removeprefix("Value error, ")
                loc = ".".join(str(x) for x in err.get("loc", ()))
                out.append(f"{loc}: {msg}" if loc else msg)
            return out
        except Exception:  # noqa: BLE001 - not a pydantic error after all
            pass
    return [str(e)]


def config_to_yaml(cfg: Config) -> str:
    data = cfg.model_dump(mode="json", exclude_none=True)
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def _write_private_atomic(path: Path, text: str) -> None:
    """Create with mode 0600 from the first byte (no world-readable window), fsync, then replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def write_config_atomic(cfg: Config, path: Path) -> None:
    _write_private_atomic(path, config_to_yaml(cfg))


def generate_key(prefix: str = "msk") -> str:
    return f"{prefix}_{secrets.token_urlsafe(32)}"


def read_keys(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]


def write_key_file(path: Path, keys: list[str]) -> None:
    _write_private_atomic(path, "\n".join(keys) + "\n")


class ExampleKind(str, Enum):
    ollama = "ollama"


def example_config(backend_url: str = "http://127.0.0.1:11434", backend_type: str = "ollama") -> Config:
    return Config(
        resource_pools=(ResourcePool(id="local-machine", kind="unified", max_concurrent=1),),
        backends=(
            BackendConfig(
                id="ollama",
                type=backend_type,  # type: ignore[arg-type]
                base_url=backend_url,
                resource_pool="local-machine",
            ),
        ),
    )


def dump_any(obj: Any) -> Any:
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    return obj
