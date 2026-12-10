"""Deployment registry.

The routing unit is an exact *deployment*: a model served by a specific
backend with a specific runtime, template, quantization, context and
resource pool. The registry keeps distinct states (configured, discovered,
available, loaded, healthy) and three-state capabilities with provenance.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Tri = Literal["supported", "unsupported", "unknown"]
Role = Literal["generative", "embedding", "decision", "ocr", "rerank", "guardrail"]

CAPABILITY_KEYS = (
    "tools",
    "tool_choice_required",
    "parallel_tools",
    "json_schema",
    "json_object",
    "streaming",
    "vision",
    "audio_in",
    "video_in",
    "thinking",
    "continuation",
)


@dataclass
class CapValue:
    value: Tri = "unknown"
    # "source_claim" (backend metadata / model card), "probe", "operator", "adapter"
    provenance: str = "none"
    checked_at: float | None = None
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Measurement:
    """Measured latency/quality evidence for a deployment (per fingerprint)."""

    task: str
    quality: float | None = None  # 0..1 measured success rate
    samples: int = 0
    p50_ms: float | None = None
    p95_ms: float | None = None
    ttft_ms: float | None = None
    load_ms: float | None = None
    source: str = "eval"  # eval | probe | live
    measured_at: float | None = None
    # Measurement conditions (hardware/context/generation settings/workload) so a number is never
    # read outside the conditions it was taken under.
    conditions: dict[str, Any] = field(default_factory=dict)


def observation_gb(o: dict[str, Any], pool_kind: str) -> float | None:
    """A runtime memory observation (see ``Deployment.memory_observation``) in the units of a pool of
    ``pool_kind``, or None when nothing usable was reported. ``unified``: the whole model (`size`) — GPU
    and CPU share one memory. ``gpu``: the part in GPU memory (`size_vram`; the whole `size` when the
    runtime did not say, which can only overcount). ``cpu``: what is not in GPU memory
    (`size - size_vram`). Other kinds: None."""
    def num(v: Any, positive: bool) -> float | None:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None
        return v if (v > 0 if positive else v >= 0) else None

    size, vram = num(o.get("size"), True), num(o.get("size_vram"), False)
    if pool_kind == "unified":
        # A GPU-only observation omits the host share of a unified pool.
        b = size
    elif pool_kind == "gpu":
        b = vram if vram is not None else size
    elif pool_kind == "cpu":
        b = None if size is None else (size if vram is None else max(size - vram, 0))
    else:
        b = None
    return None if b is None else round(b / 1e9, 2)


@dataclass
class Deployment:
    id: str  # "<backend_id>/<model_name>"
    backend_id: str
    backend_type: str
    model: str
    role: Role = "generative"
    publisher: str = ""
    family: str = ""
    parameter_size: str = ""
    quantization: str = ""
    digest: str = ""
    # Checkpoint identity: a weights digest from the runtime or an operator declaration. Empty
    # means unknown; a bare model-name match is never an identity.
    identity: str = ""
    identity_source: str = ""
    # Execution endpoint (scheme://host:port/path of the backend base URL). Part of the
    # fingerprint: the same backend id and model name on another server is other evidence.
    endpoint: str = ""
    runtime: str = ""
    runtime_version: str = ""
    template_hash: str = ""
    context_length: int | None = None
    max_output_tokens: int | None = None
    embedding_dimensions: int | None = None
    resource_pool: str | None = None
    locality: Literal["local", "remote", "unknown"] = "unknown"
    locality_evidence: str = ""
    capabilities: dict[str, CapValue] = field(default_factory=lambda: {k: CapValue() for k in CAPABILITY_KEYS})
    tags: list[str] = field(default_factory=list)
    catalogue_id: str | None = None
    memory_gb_estimate: float | None = None
    memory_estimate_provenance: str = ""
    # What the runtime itself reported for this model while it was resident (Ollama /api/ps): total bytes
    # (`size`: the loaded model including its context allocation, wherever it lives) and the share of that
    # in GPU memory (`size_vram`). Kept after the model unloads as the *last* observation; `loaded` says
    # whether it describes the present. Keys: size, size_vram, context_length, observed_at, source.
    # Never obtained by loading a model: it exists only if the model was resident when the runtime was asked.
    memory_observation: dict[str, Any] = field(default_factory=dict)
    intended_use_note: str = ""
    # Operator keep_alive for chat on an Ollama runtime (WO 3.1): deployments[].keep_alive_s, else
    # backends[].keep_alive_s, else None (nothing is sent). Not a fingerprint input.
    keep_alive_s: int | None = None
    enabled: bool = True
    # Observed state
    configured: bool = False
    discovered: bool = False
    available_on_disk: bool = False
    loaded: bool = False
    loaded_observed_at: float | None = None
    healthy: bool = False
    health_checked_at: float | None = None
    last_error: str = ""
    # Evidence
    quality_prior: dict[str, float] = field(default_factory=dict)
    quality_prior_provenance: str = "uncalibrated"
    measurements: dict[str, Measurement] = field(default_factory=dict)
    fingerprint: str = ""
    discovered_at: float | None = None
    raw_metadata: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ #
    def compute_fingerprint(self) -> str:
        # Intrinsic identity only. The *served* context length and residency change whenever a
        # runtime loads/unloads a model (Ollama reports it only while loaded); they affect eligibility
        # per request but do not change what the checkpoint can do, so they must not invalidate evidence.
        parts = self.fingerprint_inputs()
        s = json.dumps(parts, sort_keys=True)
        self.fingerprint = hashlib.sha256(s.encode()).hexdigest()[:16]
        return self.fingerprint

    def cap(self, key: str) -> Tri:
        cv = self.capabilities.get(key)
        return cv.value if cv else "unknown"

    def set_cap(self, key: str, value: Tri, provenance: str, note: str = "") -> None:
        self.capabilities[key] = CapValue(value=value, provenance=provenance, checked_at=time.time(), note=note)

    def is_eligible_base(self) -> bool:
        return self.enabled and self.healthy

    def fingerprint_inputs(self) -> dict[str, Any]:
        """Checkpoint identity + serving configuration that affects capabilities. Empty values are
        unknown and are shown as such in `modelsaar discover` / the admin status."""
        return {
            "backend": self.backend_id,
            "endpoint": self.endpoint,
            "model": self.model,
            "digest": self.digest,
            "identity": self.identity,
            "runtime": self.runtime,
            "runtime_version": self.runtime_version,
            "template": self.template_hash,
            "quant": self.quantization,
            "pool": self.resource_pool,
        }

    # ------------------------------------------------------------------ #
    # Memory accounting (resource pools)
    # ------------------------------------------------------------------ #
    def observed_memory_gb(self, pool_kind: str) -> float | None:
        """The runtime-reported footprint of this deployment in a pool's units (``observation_gb``)."""
        return observation_gb(self.memory_observation, pool_kind)

    def pool_memory(self, pool_kind: str, evidence: str = "observed") -> tuple[float | None, str]:
        """(GB, source) to count for this deployment against a pool budget.

        * resident and observed -> the runtime's own figure (an operator override stays a floor);
        * otherwise (cold, or assumed resident without an observation) -> the larger of the static estimate
          and the last observation for this checkpoint: a cold model is never counted below what it was
          last seen to occupy, and never loaded just to find out;
        * nothing known -> (None, "unknown").
        ``evidence="estimate"`` restores the 0.1/0.2.0 behaviour (static estimates only)."""
        est = self.memory_gb_estimate
        est_src = self.memory_estimate_provenance or "estimate"
        if evidence != "observed":
            return (est, est_src) if est is not None else (None, "unknown")
        obs = self.observed_memory_gb(pool_kind)
        osrc = str(self.memory_observation.get("source") or "runtime")
        operator = est is not None and est_src.startswith("operator")
        if self.loaded and obs is not None:
            if operator and est > obs:
                return est, f"operator override (floor; {osrc} observed {obs} GB)"
            return obs, f"observed: {osrc}"
        if obs is not None and (est is None or obs > est):
            return obs, f"last observed: {osrc} (not resident now; kept as the cold estimate)"
        if est is not None:
            return est, est_src
        return None, "unknown"

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "backend": self.backend_id,
            "backend_type": self.backend_type,
            "model": self.model,
            "role": self.role,
            "family": self.family,
            "parameter_size": self.parameter_size,
            "quantization": self.quantization,
            "identity": self.identity,
            "identity_source": self.identity_source,
            "endpoint": self.endpoint,
            "fingerprint_inputs": {k: (v if v not in ("", None) else "unknown") for k, v in self.fingerprint_inputs().items()},
            "context_length": self.context_length,
            "context_source": self.raw_metadata.get("num_ctx_source") or self.raw_metadata.get("context_source") or "",
            "max_output_tokens": self.max_output_tokens,
            "locality": self.locality,
            "locality_evidence": self.locality_evidence,
            "resource_pool": self.resource_pool,
            "capabilities": {k: v.as_dict() for k, v in self.capabilities.items()},
            "tags": self.tags,
            "catalogue_id": self.catalogue_id,
            "memory_gb_estimate": self.memory_gb_estimate,
            "memory_estimate_provenance": self.memory_estimate_provenance,
            "memory_observation": dict(self.memory_observation),
            "enabled": self.enabled,
            "state": {
                "configured": self.configured,
                "discovered": self.discovered,
                "available_on_disk": self.available_on_disk,
                "loaded": self.loaded,
                "healthy": self.healthy,
                "last_error": self.last_error,
            },
            "quality_prior": self.quality_prior,
            "quality_prior_provenance": self.quality_prior_provenance,
            "measurements": {k: asdict(v) for k, v in self.measurements.items()},
            "fingerprint": self.fingerprint,
            "intended_use_note": self.intended_use_note,
        }


class Registry:
    """In-memory registry of deployments keyed by id. Replaced atomically on refresh."""

    def __init__(self) -> None:
        self._deployments: dict[str, Deployment] = {}
        self.version: int = 0
        self.refreshed_at: float | None = None

    def replace(self, deployments: list[Deployment]) -> None:
        self._deployments = {d.id: d for d in deployments}
        self.version += 1
        self.refreshed_at = time.time()

    def get(self, dep_id: str) -> Deployment | None:
        return self._deployments.get(dep_id)

    def all(self) -> list[Deployment]:
        return list(self._deployments.values())

    def by_backend(self, backend_id: str) -> list[Deployment]:
        return [d for d in self._deployments.values() if d.backend_id == backend_id]

    def snapshot(self) -> list[dict[str, Any]]:
        return [d.summary() for d in self._deployments.values()]


def capability_evidence(cv: CapValue) -> str:
    """The kind of evidence behind one capability value, for explanations. ``probe``, ``operator``,
    ``catalogue`` and ``unknown`` are the kinds most values have. Two more are named rather than folded into
    one of those, so that nothing is mislabelled: ``runtime claim`` (the runtime's own metadata, such as the
    capabilities Ollama's /api/show lists) and ``adapter`` (what the gateway's path to that runtime can or
    cannot carry, whatever the model can do)."""
    prov = cv.provenance
    if prov in ("probe", "operator", "adapter"):
        return prov
    if prov == "source_claim":
        return "catalogue" if cv.note.startswith("catalogue") else "runtime claim"
    return "unknown"


def merge_capabilities(dep: Deployment, caps: dict[str, Tri], provenance: str, note: str = "") -> None:
    """Merge capability values respecting provenance priority: operator > probe > adapter > source_claim."""
    priority = {"none": 0, "source_claim": 1, "adapter": 2, "probe": 3, "operator": 4}
    for k, v in caps.items():
        if k not in CAPABILITY_KEYS:
            continue
        cur = dep.capabilities.get(k, CapValue())
        if priority.get(provenance, 0) >= priority.get(cur.provenance, 0):
            dep.set_cap(k, v, provenance, note)
