"""Router: orchestrates discovery, evidence, eligibility, classification, ranking
and decision recording. It never dispatches; the server does that so that
response-commitment rules stay in one place.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from typing import Any
from urllib.parse import urlsplit

from ..adapters import ADAPTER_TYPES, BaseAdapter
from ..burst_ledger import BurstLedger, Reservation, cost_micros, units, usage_tokens
from ..catalogue import apply_catalogue, load_catalogue
from ..config import BudgetConfig, Config
from ..protocol.openai import active_fields, request_budget
from ..registry import Deployment, Measurement, Registry, merge_capabilities
from ..security import recorded_caller
from ..store import Store
from .admission import Admission, AdmissionRejected
from .affinity import AffinityStore
from .classifier import LocalClassifier
from .decision import Decision
from .eligibility import filter_deployments, unsupported_remedy
from .latency import LatencyTracker, ms_up
from .requirements import Requirements, analyze_chat
from .research import IMPORT_SOURCE, RESEARCH
from .scoring import Candidate, load_estimate_ms, rank
from .tokens import estimate_chat_tokens

log = logging.getLogger("modelsaar.router")


# Remedies of the embeddings route, one text each, used both in the flat ``Decision.remedies`` and as the
# per-deployment remedy of the blockers that route builds by hand (``Decision.exclusion_remedies``).
EMBED_CONTRACT_REMEDY = "restore the contract's model or run an explicit re-indexing migration"
EMBED_IDENTITY_REMEDY = (
    "members of an embeddings alias must be one verified identity (shared digest or a declared "
    "backends[].models[].identity); after changing the model, re-index and set embeddings[].identity"
)


class _AllLocalOverBudget(Exception):
    """Raised by ``_load_select`` in local_first_burst when every eligible local candidate is B by a measured
    estimate and the request may escalate (ADR-002); ``route_chat`` turns it into the cloud decision."""


class NoEligibleDeployment(Exception):
    def __init__(self, decision: Decision) -> None:
        super().__init__("no eligible deployment")
        self.decision = decision


class Router:
    def __init__(self, cfg: Config, store: Store | None = None) -> None:
        self.cfg = cfg
        self.store = store
        self.registry = Registry()
        allowed = set(cfg.security.allowed_backend_hosts)
        for b in cfg.backends:
            if b.locality == "cloud":
                continue  # confined by the burst allow-list below, never by its own base_url
            parts = urlsplit(b.base_url)
            allowed.add(parts.netloc)
            if parts.hostname:
                allowed.add(parts.hostname)
        self.allowed_hosts = allowed
        self.adapters: dict[str, BaseAdapter] = {}
        for b in cfg.backends:
            cls = ADAPTER_TYPES.get(b.type)
            if not cls:
                raise ValueError(f"unknown backend type {b.type}")
            self.adapters[b.id] = cls(b, self._cloud_hosts(b) if b.locality == "cloud" else allowed)
        self.admission = Admission(cfg.admission, list(cfg.resource_pools), list(cfg.backends))
        self.admission.pool_members = lambda pool_id: [d for d in self.registry.all() if d.resource_pool == pool_id]
        self.affinity = AffinityStore(cfg.affinity)
        # local_first_burst: the persisted spend and request ledger (WO 4.4). Without a state store the caps
        # cannot be enforced, so no cloud candidate qualifies (fail closed).
        self.burst_ledger = BurstLedger(store) if store is not None and cfg.burst is not None else None
        self.classifier = LocalClassifier(cfg.routing.classifier)
        self.catalogue = load_catalogue()
        self._refresh_lock = asyncio.Lock()
        self.last_refresh_error: str = ""
        # Alias -> established embedding identity (process memory; mirrored in the state DB).
        self._alias_identity_memory: dict[str, str] = {}
        # Managed lifecycle (opt-in per backend; inert unless a backend sets lifecycle.managed).
        from ..learning import Learning
        from ..lifecycle import LifecycleManager

        self.latency = LatencyTracker(cfg.routing.load)  # observed serving latency per deployment (in memory)
        self.lifecycle = LifecycleManager(self)
        # Opt-in adaptive learning (inert unless learning.enabled).
        self.learning = Learning(store, cfg.learning)

    def _cloud_hosts(self, b) -> set[str]:  # type: ignore[no-untyped-def]
        """A `locality: cloud` backend may be contacted only at its own host, and only when that host is on its
        burst provider's allow-list (ADR-002 section 2, WO 4.6); otherwise at no host at all. Load-time
        validation refuses such a configuration first; this keeps the adapter confined if it is bypassed."""
        if self.cfg.burst is None or self.cfg.burst.provider_for(b.base_url) is None:
            return set()
        parts = urlsplit(b.base_url)
        return {parts.netloc}

    async def aclose(self) -> None:
        await self.lifecycle.pulls.aclose()
        for a in self.adapters.values():
            await a.aclose()

    # ------------------------------------------------------------------ #
    # Discovery & evidence
    # ------------------------------------------------------------------ #
    async def refresh(self) -> None:
        async with self._refresh_lock:
            deps: list[Deployment] = []
            errors: list[str] = []
            results = await asyncio.gather(
                *[self._discover_backend(bid, a) for bid, a in self.adapters.items()], return_exceptions=True
            )
            for (bid, _), res in zip(self.adapters.items(), results, strict=True):
                if isinstance(res, Exception):
                    errors.append(f"{bid}: {res}")
                    # keep previous records for this backend but mark unhealthy
                    for d in self.registry.by_backend(bid):
                        d.healthy = False
                        d.last_error = str(res)[:200]
                        deps.append(d)
                else:
                    deps.extend(res)
            # A model name with a pinned digest (lifecycle.pull_allowlist) is routable only at that digest,
            # whoever put the model there: anything else is withheld here and shown in the lifecycle status.
            withheld: dict[str, dict[str, str]] = {}
            for d in list(deps):
                pin = self.lifecycle.pulls.pin_violation(d.backend_id, d.model, d.digest)
                if pin is not None:
                    withheld[d.id] = {"listed_digest": d.digest, "pinned_digest": pin}
                    deps.remove(d)
                elif self.lifecycle.pulls.quarantined(d.backend_id, d.model):
                    withheld[d.id] = {"listed_digest": d.digest, "reason": "pull awaiting administrative verification"}
                    deps.remove(d)
            self.lifecycle.pulls.withheld = withheld
            for d in deps:
                self._apply_overrides(d)
                apply_catalogue(d, self.catalogue)
                d.compute_fingerprint()
                self._served_context_memory(d)
                self._apply_stored_evidence(d)
                # A failed residency query must not turn a known-loaded model into "unloaded":
                # carry the previous observation forward until the runtime answers again.
                a = self.adapters.get(d.backend_id)
                prev = self.registry.get(d.id)
                if a is not None and getattr(a, "reports_residency", False) and a.last_residency_observation_ok is False:
                    if prev is not None:
                        d.loaded = prev.loaded
                        d.loaded_observed_at = prev.loaded_observed_at
                self._memory_observation_memory(d, prev)
                self._cap_context_to_observation(d)
            self.registry.replace(deps)
            self.last_refresh_error = "; ".join(errors)
            for bid, a in self.adapters.items():
                self._note_unattributed(bid, a, a.last_loaded if a.last_residency_observation_ok else None)
            self._reconcile_residency(errors)

    def _reconcile_residency(self, errors: list[str] | None = None) -> None:
        """Hand the admission layer the backends whose residency was just observed (healthy adapters
        that report it), so assumed-resident weights are replaced by the observation."""
        failed = {e.split(":", 1)[0] for e in (errors or [])}
        observed = {
            bid for bid, a in self.adapters.items()
            if getattr(a, "reports_residency", False) and bid not in failed
            and a.last_residency_observation_ok is True  # the residency query itself succeeded
            and all(d.healthy for d in self.registry.by_backend(bid))
        }
        self.admission.reconcile_residency(self.registry.all(), observed)

    def _residency_of(self, d: Deployment) -> tuple[bool | str, str]:
        """(resident, basis) for one deployment as the gateway knows it now: "unknown" when its runtime does
        not report residency, never read as "not resident"."""
        a = self.adapters.get(d.backend_id)
        if a is None or not getattr(a, "reports_residency", False):
            return "unknown", "not_reported"
        ok = a.last_residency_observation_ok
        if ok is False:
            return bool(d.loaded), "carried_forward"
        if ok is True:  # a successful listing: present means resident, absent means not resident
            return bool(d.loaded), "observed"
        return "unknown", "not_yet_observed"

    def _memory_explanation(self, dep: Deployment, mv: dict[str, Any] | None) -> dict[str, Any]:
        """WO 3.3: residency and the pool memory budget as they stood when ``dep`` was ranked. Read-only: it
        applies no admission rule and changes nothing (the eviction plan is asked, never carried out; whether
        an eviction really happened is ``Decision.evictions``). Ids, numbers and labels only. A figure the
        gateway does not have is the string "unknown", never 0."""
        resident, basis = self._residency_of(dep)
        pool = dep.resource_pool
        scope_deps = self.admission.pool_members(pool) if pool else self.registry.by_backend(dep.backend_id)
        scope_deps = scope_deps or self.registry.by_backend(dep.backend_id)
        resident_set: list[str] = []
        not_reported: list[str] = []
        for d in sorted(scope_deps, key=lambda x: x.id):
            r, _ = self._residency_of(d)
            if r == "unknown":
                not_reported.append(d.id)
            elif r:
                resident_set.append(d.id)
        out: dict[str, Any] = {
            "resident": resident,
            "residency_basis": basis,
            "residency_observed_age_s": round(time.time() - dep.loaded_observed_at, 1) if dep.loaded_observed_at and resident != "unknown" else None,
            "scope": f"pool {pool}" if pool else f"backend {dep.backend_id}",
            # Every member's runtime is silent about residency: the resident set itself is unknown.
            "resident_set": resident_set if (resident_set or not not_reported) else "unknown",
            "residency_not_reported": not_reported,
        }
        if mv is None:
            out["budget"] = None
            out["would_evict"] = False
            out["evict"] = []
            out["evict_basis"] = "no_budget"
            return out
        unknown = [str(u) for u in mv["unknown"]]
        own = mv["sources"].get(dep.id) or {}
        own_gb = own.get("gb")
        # Already counted without this choice: resident (observed or assumed) under this or another name.
        alias_resident = any(
            str(src.get("source") or "").startswith(f"same model on the same server as {dep.id} ") and did in mv["counted"]
            for did, src in mv["sources"].items()
        )
        already = resident is True or dep.id in mv["assumed_resident"] or alias_resident or (self.admission.memory_holders(dep) > 0)
        others_unknown = [u for u in unknown if u != dep.id]
        # In use without this choice is unknown when an unknown figure is in it: another member's, or this
        # candidate's own when it is already counted (resident, assumed resident after it answered, or held).
        if others_unknown or (already and own_gb is None):
            in_use: float | str = "unknown"
        elif already:
            in_use = mv["estimated_gb"]
        else:
            in_use = "unknown" if own_gb is None else round(mv["estimated_gb"] - own_gb, 2)
        out["budget"] = {
            "pool": mv["pool"], "kind": mv["kind"], "evidence": mv["evidence"],
            "memory_gb": mv["memory_gb"], "margin_gb": mv["margin_gb"],
            "in_use_gb": in_use,
            "with_choice_gb": "unknown" if unknown else mv["estimated_gb"],
            "this_model_gb": "unknown" if own_gb is None else own_gb,
            "this_model_source": own.get("source") or "unknown",
            "already_counted": already,
            "unknown": unknown,
            "unattributed": [f"{u['backend']}/{u['model']}" for u in mv["unattributed"]],
            "fits": mv["fits"],
            "policy_unknown": mv["policy_unknown"],
            "observation_age_s": mv["observation_age_s"],
        }  # fmt: skip
        plan_fn = self.admission.eviction_plan
        plan = plan_fn(dep) if (plan_fn is not None and not mv["fits"]) else None
        if unknown:
            out["would_evict"], out["evict_basis"] = "unknown", "memory_unknown"
            out["evict"] = list(plan or [])
        elif mv["fits"]:
            out["would_evict"], out["evict"], out["evict_basis"] = False, [], "fits"
        elif plan:
            out["would_evict"], out["evict"], out["evict_basis"] = True, list(plan), "auto_evict_plan"
        else:
            out["would_evict"], out["evict"], out["evict_basis"] = False, [], "does_not_fit"
        return out

    def not_contacted(self, adapter: BaseAdapter) -> bool:
        """Under local_only (and local_first_burst) a backend declared remote is never contacted: no discovery,
        health or residency request, so neither metadata requests nor the backend's configured key leave the
        host. A `locality: cloud` backend (burst mode only, ADR-002) is never contacted either: its deployments
        come from its `models` declarations, and the only request it ever receives is an escalated dispatch."""
        return adapter.cfg.locality == "cloud" or (self.cfg.security.local_only_routing and adapter.cfg.locality != "local")

    # Formatted with the backend's declared locality and the locality mode in force (identical to the earlier
    # fixed text under local_only for a remote backend).
    NOT_CONTACTED = "not contacted: the backend is declared {locality} and security.locality_mode is {mode}"
    NOT_CONTACTED_CLOUD = (
        "declared cloud deployment, not contacted for discovery or health; reachable only through burst escalation"
    )

    def _configured_only(self, adapter: BaseAdapter) -> list[Deployment]:
        """The deployments the configuration names for a backend that is not contacted (``backends[].models`` and
        ``deployments[]``), registered unhealthy so that a request naming one is refused with its locality reason
        instead of being reported as an unknown model. Overrides are applied by ``refresh`` as for any deployment."""
        cfg = adapter.cfg
        declared = {m.name: m for m in cfg.models}
        names = list(dict.fromkeys([*declared, *(o.model for o in self.cfg.deployments if o.backend == cfg.id)]))
        out: list[Deployment] = []
        cloud = cfg.locality == "cloud"
        note = self.NOT_CONTACTED_CLOUD if cloud else self.NOT_CONTACTED.format(locality=cfg.locality, mode=self.cfg.security.locality_mode)
        for name in names:
            dep = Deployment(
                id=f"{cfg.id}/{name}", backend_id=cfg.id, backend_type=cfg.type, model=name, runtime=cfg.type,
                endpoint=adapter.endpoint, resource_pool=cfg.resource_pool, discovered=False, available_on_disk=False,
                # A declared cloud deployment counts as available (its circuit breaker still applies); it is
                # never ranked with local deployments, so this only lets the escalation predicate consider it.
                discovered_at=time.time(), healthy=cloud, locality=cfg.locality,
                locality_evidence=f"operator declared backend locality={cfg.locality}; {note}",
            )
            dep.last_error = "" if cloud else note
            d = declared.get(name)
            if d:
                dep.configured = True
                dep.role = d.role
                dep.context_length = d.context_length
                dep.max_output_tokens = d.max_output_tokens
                dep.tags = list(d.tags)
                dep.enabled = d.enabled
                dep.embedding_dimensions = d.embedding_dimensions
                merge_capabilities(dep, {k: v for k, v in d.capabilities.model_dump().items() if v != "unknown"}, "operator", note="backends[].models declaration")
            out.append(dep)
        return out

    async def _discover_backend(self, bid: str, adapter: BaseAdapter) -> list[Deployment]:
        if self.not_contacted(adapter):
            return self._configured_only(adapter)
        return await adapter.discover()

    def _apply_overrides(self, d: Deployment) -> None:
        backend = next((b for b in self.cfg.backends if b.id == d.backend_id), None)
        d.keep_alive_s = backend.keep_alive_s if backend is not None else None
        for o in self.cfg.deployments:
            if o.backend != d.backend_id or o.model != d.model:
                continue
            d.configured = True
            if o.enabled is not None:
                d.enabled = o.enabled
            if o.role:
                d.role = o.role
            if o.context_length:
                d.context_length = o.context_length
                d.raw_metadata["num_ctx_source"] = "operator override"
            if o.max_output_tokens:
                d.max_output_tokens = o.max_output_tokens
            if o.tags is not None:
                d.tags = list(o.tags)
            if o.catalogue_id:
                d.catalogue_id = o.catalogue_id
            if o.memory_gb_estimate:
                d.memory_gb_estimate = o.memory_gb_estimate
                d.memory_estimate_provenance = "operator override"
            if o.capabilities:
                merge_capabilities(
                    d, {k: v for k, v in o.capabilities.model_dump().items() if v != "unknown"}, "operator",
                    note="config deployments[] override",
                )
            if o.quality_prior:
                d.quality_prior = dict(o.quality_prior)
                d.quality_prior_provenance = "operator"
            if o.intended_use_note:
                d.intended_use_note = o.intended_use_note
            if o.keep_alive_s is not None:
                d.keep_alive_s = o.keep_alive_s

    def _apply_stored_evidence(self, d: Deployment) -> None:
        if not self.store:
            return
        probes = self.store.load_probes(d.id, d.fingerprint)
        caps = {k: v["value"] for k, v in probes.items()}
        if caps:
            merge_capabilities(d, caps, "probe", note="stored probe for current fingerprint")  # type: ignore[arg-type]
        stale = self.store.stale_probe_fingerprints(d.id, d.fingerprint)
        if stale:
            d.raw_metadata["invalidated_probe_fingerprints"] = stale
        for m in sorted(self.store.load_measurements(d.id, d.fingerprint), key=lambda m: m["source"] == IMPORT_SOURCE):
            d.measurements[m["task"]] = Measurement(**m)  # one per task; an operator's import is applied last
        d.raw_metadata["research_other_fingerprints"] = self.store.count_other_fingerprints(d.id, d.fingerprint, RESEARCH, IMPORT_SOURCE)
        self.learning.apply(d)

    def _memory_observation_memory(self, d: Deployment, prev: Deployment | None = None) -> None:
        """Keep what the runtime reported for a resident model as the *last* observation of this checkpoint
        (same fingerprint), in the process and in the state DB, so that a model that is not resident —
        after an unload, a failed residency query or a gateway restart — is not counted below what it was
        last seen to occupy. Numbers only (bytes, context length, a timestamp); never obtained by loading."""
        key = f"resident_mem:{d.id}:{d.fingerprint}"
        if d.memory_observation:
            if self.store and d.loaded:
                o = d.memory_observation
                self.store.set_meta(key, json.dumps({k: o[k] for k in ("size", "size_vram", "context_length", "observed_at", "source") if k in o}))
            return
        if prev is not None and prev.fingerprint == d.fingerprint and prev.memory_observation:
            d.memory_observation = dict(prev.memory_observation)
            return
        if not self.store:
            return
        raw = self.store.get_meta(key)
        if not raw:
            return
        try:
            o = json.loads(raw)
        except ValueError:
            return
        if isinstance(o, dict) and (isinstance(o.get("size"), (int, float)) or isinstance(o.get("size_vram"), (int, float))):
            d.memory_observation = o

    def _note_unattributed(self, bid: str, adapter: BaseAdapter, loaded: dict[str, dict[str, Any]] | None) -> None:
        """Tell admission which resident models of a backend match no registry deployment (only for
        runtimes whose residency listing carries memory figures). ``None`` = no observation: nothing changes."""
        if not getattr(adapter, "reports_resident_memory", False) or loaded is None:
            return
        from ..adapters.ollama import memory_observation

        known = {d.model for d in self.registry.by_backend(bid)}
        extra = {name: memory_observation(info) for name, info in loaded.items() if name not in known}
        self.admission.observe_unattributed(bid, adapter.endpoint, extra)

    _PS_SOURCE = "ollama /api/ps (currently loaded)"

    def _cap_context_to_observation(self, d: Deployment) -> None:
        """A configured context (Modelfile ``num_ctx``, a declared backend default, an operator override) is a
        claim; ``/api/ps`` is what the runtime serves. When the runtime reports *less* than the claim, routing
        uses the smaller figure — while the model is resident and, for the same checkpoint, afterwards (the
        last such observation is kept in the state DB) — because a request sized to the claim would be
        truncated by the runtime without an error. The cap only ever lowers; a larger observation never
        raises a configured value (that stays the job of the opt-in ``remember_served_context``).
        ``doctor`` keeps reporting the mismatch so the declaration gets fixed."""
        if d.backend_type != "ollama" or not d.context_length:
            return
        key = f"served_ctx_cap:{d.id}:{d.fingerprint}"
        obs = d.raw_metadata.get("observed_served_context") if d.loaded else None
        src = str(d.raw_metadata.get("num_ctx_source") or "configured")
        if isinstance(obs, int) and obs > 0:
            if self.store:
                self.store.set_meta(key, f"{obs}|{time.time():.0f}")
            if obs < d.context_length:
                d.raw_metadata["configured_context_length"] = d.context_length
                d.raw_metadata["configured_context_source"] = src
                d.raw_metadata["num_ctx_source"] = f"{self._PS_SOURCE}: the runtime serves {obs}, below the configured {d.context_length} ({src[:80]})"
                d.context_length = obs
            return
        raw = self.store.get_meta(key) if self.store else None
        if not raw:
            return
        try:
            ctx, at = int(raw.split("|", 1)[0]), float(raw.split("|", 1)[1])
        except (ValueError, IndexError):
            return
        if 0 < ctx < d.context_length:
            d.raw_metadata["configured_context_length"] = d.context_length
            d.raw_metadata["configured_context_source"] = src
            d.raw_metadata["num_ctx_source"] = (
                f"capped: last served context observed via ollama /api/ps was {ctx} "
                f"({time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(at))}), below the configured {d.context_length} ({src[:80]}); "
                "re-checked the next time the model is loaded"
            )
            d.context_length = ctx

    def _served_context_memory(self, d: Deployment) -> None:
        """Ollama reports the served context only while a model is loaded. Every observation is recorded
        per deployment fingerprint; a backend that opted in (``remember_served_context``) keeps using the
        last observation after the model unloads instead of the assumed default. A Modelfile ``num_ctx``,
        an operator override or a declared backend default always win."""
        if d.backend_type != "ollama" or not self.store:
            return
        key = f"served_ctx:{d.id}:{d.fingerprint}"
        src = str(d.raw_metadata.get("num_ctx_source") or "")
        if src == self._PS_SOURCE and d.context_length:
            self.store.set_meta(key, f"{d.context_length}|{time.time():.0f}")
            return
        a = self.adapters.get(d.backend_id)
        if not src.startswith("assumed") or a is None or not getattr(a.cfg, "remember_served_context", False):
            return
        raw = self.store.get_meta(key)
        if not raw:
            return
        try:
            ctx_s, at_s = raw.split("|", 1)
            ctx, at = int(ctx_s), float(at_s)
        except ValueError:
            return
        if ctx > 0:
            d.context_length = ctx
            d.raw_metadata["num_ctx_source"] = (
                f"remembered: last observed via ollama /api/ps at {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(at))} "
                "for this fingerprint (opt-in backends[].remember_served_context; not re-verified while unloaded)"
            )

    async def refresh_residency(self) -> None:
        """Cheap update of loaded/healthy flags without full discovery."""
        for bid, a in self.adapters.items():
            if self.not_contacted(a):
                continue
            ok, msg = await a.health()
            loaded = await a.loaded_models() if ok else None
            for d in self.registry.by_backend(bid):
                d.healthy = ok
                d.health_checked_at = time.time()
                d.last_error = "" if ok else msg
                if loaded is None:
                    continue  # no observation (runtime down or /api/ps failed): keep the previous flags
                d.loaded = d.model in loaded
                if d.loaded:
                    d.loaded_observed_at = time.time()
                    if getattr(a, "reports_resident_memory", False):
                        from ..adapters.ollama import memory_observation

                        obs = memory_observation(loaded.get(d.model) or {})
                        if obs:
                            d.memory_observation = obs
                            self._memory_observation_memory(d)
                    # The served context is observable only now: pick it up on the cheap residency refresh
                    # too (not only on full discovery), unless a Modelfile or the operator fixed it.
                    lc = (loaded.get(d.model) or {}).get("context_length")
                    src = str(d.raw_metadata.get("num_ctx_source") or "")
                    if d.backend_type == "ollama" and isinstance(lc, int) and lc > 0:
                        d.raw_metadata["observed_served_context"] = lc
                        if src != "modelfile" and not src.startswith("operator") and not src.startswith(self._PS_SOURCE + ":") and not src.startswith("capped"):
                            d.context_length = lc
                            d.raw_metadata["num_ctx_source"] = self._PS_SOURCE
                            self._served_context_memory(d)
                        else:
                            self._cap_context_to_observation(d)
            self._note_unattributed(bid, a, loaded)
        self._reconcile_residency()

    # ------------------------------------------------------------------ #
    # Alias availability (truthful /v1/models)
    # ------------------------------------------------------------------ #
    def usable_generative(self) -> list[Deployment]:
        return [
            d
            for d in self.registry.all()
            if d.enabled and d.healthy and d.role == "generative"
            and (self.cfg.security.locality_mode == "allow_remote" or d.locality == "local")
        ]

    def alias_contract(self, name: str) -> dict[str, Any] | None:
        a = self.cfg.aliases.get(name)
        if not a:
            return None
        pool = self.usable_generative()
        if a.deployments:
            pool = [d for d in pool if d.id in a.deployments]
        if a.require_tags:
            pool = [d for d in pool if set(a.require_tags) <= set(d.tags)]
        if a.require_vision:
            pool = [d for d in pool if d.cap("vision") == "supported"]
        if not pool:
            return None
        ctx = [d.context_length for d in pool if d.context_length]
        return {
            "id": name,
            "profile": a.profile,
            "deployments": [d.id for d in pool],
            # Truthful contract: the alias guarantees only what *every* member provides.
            "context_length_min": min(ctx) if ctx else None,
            "context_length_max": max(ctx) if ctx else None,
            "tools": "supported" if all(d.cap("tools") == "supported" for d in pool) else (
                "partial" if any(d.cap("tools") == "supported" for d in pool) else "unsupported"
            ),
            "vision": "supported" if all(d.cap("vision") == "supported" for d in pool) else (
                "partial" if any(d.cap("vision") == "supported" for d in pool) else "unsupported"
            ),
            "json_schema": "supported" if all(d.cap("json_schema") == "supported" for d in pool) else (
                "partial" if any(d.cap("json_schema") == "supported" for d in pool) else "unsupported"
            ),
            "description": a.description,
        }

    def models_listing(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        now = int(time.time())
        for name in self.cfg.aliases:
            c = self.alias_contract(name)
            if c:
                out.append({"id": name, "object": "model", "created": now, "owned_by": "modelsaar", "modelsaar": c})
        for d in self.registry.all():
            if not (d.enabled and d.healthy):
                continue
            if self.cfg.security.local_only_routing and d.locality != "local":
                continue
            out.append(
                {
                    "id": d.id,
                    "object": "model",
                    "created": now,
                    "owned_by": d.backend_id,
                    "modelsaar": {
                        "role": d.role,
                        "context_length": d.context_length,
                        "tools": d.cap("tools"),
                        "vision": d.cap("vision"),
                        "json_schema": d.cap("json_schema"),
                        "locality": d.locality,
                    },
                }
            )
        return out

    # ------------------------------------------------------------------ #
    # Routing
    # ------------------------------------------------------------------ #
    def resolve_model(self, requested: str) -> tuple[str | None, Deployment | None]:
        """Return (alias_name, explicit_deployment)."""
        if requested in self.cfg.aliases:
            return requested, None
        d = self.registry.get(requested)
        if d:
            return None, d
        # Allow bare model names when unambiguous across backends.
        matches = [x for x in self.registry.all() if x.model == requested]
        if len(matches) == 1:
            return None, matches[0]
        return None, None

    def with_config(self, cfg: Config) -> Router:
        """A view of this router that decides under ``cfg`` — for a dry run (``route_chat(..., dry=True)``)
        of a proposed configuration. It shares the registry, admission state and evidence (read only in a
        dry run) and replaces only what reads the configuration; the running router is not touched."""
        import copy

        view = copy.copy(self)
        view.cfg = cfg
        view.latency = copy.copy(self.latency)
        view.latency.cfg = cfg.routing.load
        return view

    async def route_chat(self, body: dict[str, Any], headers: dict[str, str], caller_id: str, job: bool = False, dry: bool = False) -> Decision:
        """``dry``: decide and explain only. Nothing leaves the gateway and nothing is kept: no tokenizer
        endpoint is asked (context is checked on the gateway's own estimate), the optional classifier is not
        consulted, and the decision is not written to the decision log. What was skipped is recorded in the
        decision (``dry_run``) so the explanation can say how a live request may differ.

        ``job``: the request is a cluster job. Its placement is decided afterwards among the job's verified
        replicas (same weights, configured workers) under a lease, so load-aware selection only records its
        estimates here — it neither moves the job nor names deployments it could spill to — and time
        budgets, which describe a caller waiting on a connection, are not applied (and are recorded as such)."""
        t0 = time.monotonic()
        dec = Decision(config_hash=self.cfg.config_hash, registry_version=self.registry.version, caller=recorded_caller(caller_id))
        dec.requested_model = str(body.get("model", ""))
        dec.stream = bool(body.get("stream"))
        if dry:
            dec.dry_run = {"dispatched": False, "recorded": False, "skipped": []}
        alias_name, explicit = self.resolve_model(dec.requested_model)
        if alias_name is None and explicit is None:
            dec.outcome = "unknown_model"
            dec.reasons.append(f"model {dec.requested_model!r} is neither an alias nor a known deployment")
            dec.remedies.append("GET /v1/models lists the available aliases and deployments")
            dec.overhead_ms = (time.monotonic() - t0) * 1000
            raise NoEligibleDeployment(dec)
        alias = self.cfg.aliases.get(alias_name) if alias_name else None
        dec.alias = alias_name
        dec.explicit = explicit is not None
        if explicit is not None and explicit.locality == "cloud":
            # ADR-002 refinement 7: a cloud deployment is reachable only through escalation from an alias.
            dec.outcome = "no_eligible"
            dec.locality_mode = self.cfg.security.locality_mode
            dec.reasons.append(f"{explicit.id} is a cloud deployment; a cloud deployment cannot be requested directly")
            dec.remedies.append("request an alias: a cloud deployment is used only when no local deployment can serve the request")
            dec.exclusions = {explicit.id: ["cloud deployments are reachable only through burst escalation from an alias"]}
            dec.exclusion_remedies = {explicit.id: list(dec.remedies)}
            dec.overhead_ms = (time.monotonic() - t0) * 1000
            self._record(dec)
            raise NoEligibleDeployment(dec)
        hint = body.get("modelsaar") if isinstance(body.get("modelsaar"), dict) else {}
        profile = hint.get("profile") if hint else None
        if profile not in ("quality", "balanced", "fast"):
            profile = alias.profile if alias else self.cfg.routing.default_profile
        dec.profile = profile

        # Cloud deployments (local_first_burst only) are never ranked with local ones: ordinary routing sees
        # only the others, and the escalation predicate alone may consider the cloud ones (ADR-002).
        burst_on = self.cfg.security.locality_mode == "local_first_burst"
        cloud_deps = [d for d in self.registry.all() if d.locality == "cloud"]
        thinking_possible = any(d.cap("thinking") == "supported" for d in self.registry.all() if d.locality != "cloud")
        req = analyze_chat(body, self.cfg.routing.token_estimate, thinking_possible, detect_research=self.cfg.routing.research.detect)
        request_fields = active_fields(body)
        requested_choices = body.get("n") or 1

        def feasible(dep: Deployment) -> str | None:
            limit = self.adapters[dep.backend_id].cfg.max_chat_choices
            if requested_choices > limit:
                return f"requested n={requested_choices} exceeds backends[].max_chat_choices={limit}"
            return self.admission.feasibility(dep)


        # --- hard filters, pass 1: estimates only. No request content leaves the gateway here. ---
        deps = [d for d in self.registry.all() if d.locality != "cloud"]

        labels: dict[str, str] = {}

        def _filter(exact: dict[str, int] | None):
            return filter_deployments(
                deps,
                req,
                self.cfg.security,
                alias=alias,
                explicit_model=explicit.id if explicit else None,
                feasibility=feasible,
                backend_unsupported_fields=lambda d: self.adapters[d.backend_id].unsupported_fields(),
                request_fields=request_fields,
                exact_input_tokens=exact,
                exact_labels=labels,
            )

        res = _filter(None)
        # Pass 2: tokenizer-based counts, only for deployments that passed every policy and
        # capability filter (eligible, or excluded by the context estimate alone). A deployment
        # that is remote under local_only, disabled, unhealthy or lacks a capability never
        # receives the prompt.
        allowed = [d for d in res.eligible] + [
            d
            for d in deps
            for e in res.exclusions
            if e.deployment_id == d.id and e.reasons and all(r.startswith("effective context ") and "<" in r for r in e.reasons)
        ]
        if dry:
            # A tokenizer endpoint receives the prompt; a dry run sends nothing anywhere.
            exact = {}
            askable = sorted(d.id for d in allowed if self._would_count(d, req))
            if askable:
                dec.dry_run["skipped"].append(
                    "tokenizer counts: a live request would ask the runtime's tokenizer endpoint for " + ", ".join(askable[:8])
                    + "; this dry run checked context on the gateway's own estimate, so a request close to a context limit may be judged differently"
                )
        else:
            exact = await self._exact_counts(body, req, allowed, labels)
        if exact:
            dec.requirements_note = "tokenizer counts used: " + ", ".join(
                f"{did}={exact[did]} ({labels.get(did) or 'tokenize:' + did.split('/', 1)[0] + '+template-estimate'})" for did in sorted(exact)
            )
            res = _filter(exact)
        dec.exclusions = res.blockers_summary()
        dec.remedies = sorted({r for e in res.exclusions for r in e.remedies})
        dec.exclusion_remedies = {e.deployment_id: list(e.remedies) for e in res.exclusions}

        # --- optional classifier (only refines the task label) ------------
        if dry and res.eligible and self.classifier.should_run(req):
            dec.classifier = {"used": False, "status": "skipped", "note": "dry run: the classifier receives an excerpt of the message, so it was not asked"}
            dec.dry_run["skipped"].append(
                "classifier: the deterministic task label was ambiguous and a live request would ask the configured classifier, which may refine the label; this dry run used the deterministic label"
            )
        elif res.eligible and self.classifier.should_run(req):
            cdep, why = self._classifier_deployment()
            if cdep is None:
                dec.classifier = {"used": False, "status": "unavailable", "note": why}
            else:
                try:
                    reservation = await self.admission.acquire(cdep, timeout=self.cfg.routing.classifier.timeout_s)
                except AdmissionRejected:
                    reservation = None
                    dec.classifier = {"used": False, "status": "skipped", "note": "classifier deployment at capacity"}
                if reservation is not None:
                    out = None
                    cancelled = False
                    try:
                        out = await self.classifier.classify(self.adapters[cdep.backend_id], cdep, body, req)
                    except asyncio.CancelledError:
                        cancelled = True  # the caller's deadline or a disconnect cut the call in flight
                        raise
                    finally:
                        if cancelled or (out is not None and out.status == "timeout"):
                            # The classifier may still be generating: hold its slot as uncertain.
                            await reservation.mark_uncertain()
                        else:
                            await reservation.release()
                    dec.classifier = out.as_dict()
                    if out.used and out.task and out.confidence is not None and out.confidence >= 0.5:
                        req.tasks[out.task] = max(req.tasks.get(out.task, 0.0), round(out.confidence, 2))
                        req.primary_task = out.task
                        req.signals.append(f"classifier:{out.task}@{out.confidence:.2f}")
        elif self.cfg.routing.classifier.enabled:
            dec.classifier = {"used": False, "status": "skipped", "note": "deterministic classification was not ambiguous"}
        dec.requirements = req.as_dict()

        bstate = self._burst_state(req, alias, explicit, res, deps, headers, body, caller_id) if burst_on and not job else None
        if not res.eligible:
            if bstate is not None:
                if bstate["can_escalate"]:
                    reason = "no_local_candidate" if not bstate["local"] else "all_local_hard_ineligible"
                    return self._burst_escalate(dec, req, alias, explicit, cloud_deps, request_fields, feasible, bstate, reason, t0)
                dec.burst = self._burst_record(bstate, False)
            only_admission = [
                e for e in res.exclusions if e.reasons and all(r.startswith(("admission queue", "circuit open")) for r in e.reasons)
            ]
            if only_admission:
                dec.outcome = "admission_rejected"
                dec.reasons.append(
                    f"{len(only_admission)} otherwise-eligible deployment(s) are at capacity or circuit-broken; retry shortly"
                )
            else:
                dec.outcome = "no_eligible"
                dec.reasons.append("no deployment satisfies all hard requirements")
            dec.overhead_ms = (time.monotonic() - t0) * 1000
            self._record(dec)
            raise NoEligibleDeployment(dec)

        # --- affinity ------------------------------------------------------
        affinity_dep: str | None = None
        session_key, source, ignored_hints = self.affinity.extract_session(headers, body)
        if "session_id" in body:
            dec.compat["session_id"] = (
                "consumed as caller-scoped conversation affinity (client-compatibility field; not forwarded to the backend)"
                if source == "body:session_id" else f"present but superseded by {source} (fixed precedence); not forwarded"
            )
        if self.cfg.affinity.mode == "session" and session_key:
            e = self.affinity.get(caller_id, session_key)
            if e:
                affinity_dep = e.deployment_id
                dec.affinity = {"session_source": source, "pinned": e.deployment_id, "status": "found"}
            else:
                dec.affinity = {"session_source": source, "status": "new"}
        else:
            dec.affinity = {"session_source": source, "status": "stateless" if not session_key else "disabled"}
        if ignored_hints:
            dec.affinity["ignored_hints"] = ignored_hints  # other sources carried a different id; precedence is fixed
        if self.cfg.affinity.tool_round_trip_affinity and req.is_tool_result_turn and req.outstanding_tool_call_ids:
            e = self.affinity.lookup_tool_round(caller_id, req.outstanding_tool_call_ids)
            if e:
                affinity_dep = e.deployment_id
                dec.affinity["tool_round_trip"] = e.deployment_id
        eligible_ids = {d.id for d in res.eligible}
        if affinity_dep and affinity_dep not in eligible_ids:
            # Hard policy is revalidated every request: a pinned deployment that no longer
            # qualifies is not used; a tool round trip must not be handed to another model.
            if req.is_tool_result_turn and dec.affinity.get("tool_round_trip"):
                dec.outcome = "affinity_broken"
                # The round trip stays pinned even though it cannot be served: nothing may hand it over.
                dec.failover_allowed = False
                dec.failover_note = "tool round trip in progress; cross-model handover refused"
                dec.pin_reason = "tool_round_trip"
                dec.reasons.append(
                    f"tool round trip was started on {affinity_dep}, which is no longer eligible; refusing cross-model handover"
                )
                dec.remedies.append("retry once the original deployment is healthy, or start a new run")
                dec.overhead_ms = (time.monotonic() - t0) * 1000
                self._record(dec)
                raise NoEligibleDeployment(dec)
            dec.affinity["status"] = "pinned_ineligible_rerouted"
            affinity_dep = None

        # --- rank ----------------------------------------------------------
        weights = getattr(self.cfg.routing.profiles, profile)
        # A request whose task is research by the user's explicit words is judged on research evidence
        # alone: whatever other labels its text picked up (and whatever the client's tool list would
        # suggest) are not blended into its quality. Costs, affinity and every hard filter are unchanged.
        pure_research = bool(req.research.get("primary")) and req.primary_task == RESEARCH
        cands = rank(res.eligible, req.primary_task, weights, self.cfg.routing, affinity_dep, tasks={RESEARCH: 1.0} if pure_research else req.tasks)
        pin_forced = bool(affinity_dep)
        if req.research:
            pin_forced = self._research_decision(dec, req, cands, affinity_dep)
        # A pinned deployment that is still eligible always wins (continuity beats score) — except for a
        # new research turn when measured research evidence exists elsewhere (see _research_decision).
        if affinity_dep and pin_forced:
            for i, c in enumerate(cands):
                if c.deployment.id == affinity_dep:
                    if i != 0:
                        cands.insert(0, cands.pop(i))
                    c.notes.append("affinity: pinned deployment kept")
                    break
        if self.cfg.routing.replica_scheduling == "least_loaded" and not affinity_dep and cands:
            top = cands[0].deployment
            group = [c for c in cands if c.deployment.identity and c.deployment.identity == top.identity and c.deployment.role == top.role]
            if len({c.deployment.backend_id for c in group}) > 1:
                occ = {c.deployment.id: round(self.admission.occupancy(c.deployment), 3) for c in group}
                order = sorted(group, key=lambda c: (occ[c.deployment.id], cands.index(c)))
                dec.scheduling = {"policy": "least_loaded", "replicas": [c.deployment.id for c in order], "occupancy": occ}
                if order[0] is not cands[0]:
                    order[0].notes.append(f"replica scheduling: least occupied replica of {top.id} ({occ[order[0].deployment.id]} vs {occ[top.id]})")
                    cands.insert(0, cands.pop(cands.index(order[0])))
        for c in cands:
            mv = self.admission.memory_view(c.deployment)
            if mv is not None:
                own = mv["sources"].get(c.deployment.id) or {}
                c.notes.append(
                    f"memory: pool {mv['pool']} ({mv['kind']}) ~{mv['estimated_gb']}/{mv['memory_gb']} GB with this deployment "
                    f"[{own.get('gb')} GB, {own.get('source') or 'unknown'}]"
                    + (f"; {len(mv['unattributed'])} resident model(s) outside the registry counted" if mv["unattributed"] else "")
                )
                if c.deployment.id in mv["unknown"]:
                    c.notes.append("memory estimate unknown for this deployment (admitted under unknown_memory_policy=allow)")
            c.memory = self._memory_explanation(c.deployment, mv)
        # --- slow and saturated deployments: estimates, an optional move, time budgets -------------
        ranked_first = cands[0]
        tool_bound = bool(req.is_tool_result_turn and dec.affinity.get("tool_round_trip"))
        fixed = (
            "a cluster job is placed among its verified replicas by the job scheduler" if job
            else "a tool round trip is in progress on this deployment" if tool_bound
            else "reasoning continuation state ties the request to this deployment" if req.needs_continuation
            else f"the session is pinned to {affinity_dep}" if affinity_dep and ranked_first.deployment.id == affinity_dep
            else "an explicit deployment was requested" if dec.explicit
            else "the alias uses a cascade (its stages are fixed by the cascade plan)" if alias and alias.cascade.enabled
            else None
        )
        budget = (alias.budget if alias and alias.budget else BudgetConfig()).tightened_by(request_budget(body))
        if job:
            configured, budget = budget, BudgetConfig()
        if bstate is not None and fixed is not None:
            bstate["can_escalate"] = False  # a pinned, continuity-bound, explicit or cascade request stays put
        try:
            self._load_select(dec, cands, req, budget, fixed, t0, bstate)
        except _AllLocalOverBudget:
            reason = "local_hard_and_over_budget" if any(v["class"] == "H" for v in bstate["local"].values()) else "all_local_over_budget"  # type: ignore[index]
            return self._burst_escalate(dec, req, alias, explicit, cloud_deps, request_fields, feasible, bstate, reason, t0)  # type: ignore[arg-type]
        if bstate is not None:
            for c in cands:
                bstate["local"].setdefault(c.deployment.id, {"class": "Q"})
            dec.burst = self._burst_record(bstate, False)
            # The dispatch loop (server) may still find a candidate B by its admission wait (ADR-002 rule 5).
            dec._burst = {**bstate, "req": req, "alias": alias, "explicit": explicit, "cloud_deps": cloud_deps,  # type: ignore[attr-defined]
                          "request_fields": request_fields, "feasible": feasible, "t0": t0, "budget": budget}
        if job and configured.active:
            dec.budget = {
                "applied": False,
                "configured": {k: v for k, v in configured.model_dump().items() if v is not None},
                "reason": "cluster jobs are asynchronous and wait for one of their verified replicas; a time budget is not applied to them",
            }
        dec.candidates = [c.as_dict() for c in cands]
        chosen = cands[0]
        # Continuity: a request that is tied to the deployment that started the exchange is never
        # handed to another model by failover; it fails and the client decides.
        if req.is_tool_result_turn and dec.affinity.get("tool_round_trip"):
            dec.failover_allowed = False
            dec.failover_note = "tool round trip in progress; cross-model handover refused"
            dec.pin_reason = "tool_round_trip"
        elif req.needs_continuation:
            dec.failover_allowed = False
            dec.failover_note = "reasoning continuation state present; cross-model handover refused"
            dec.pin_reason = "continuation"
        elif affinity_dep and chosen.deployment.id == affinity_dep:
            dec.failover_allowed = False
            dec.failover_note = f"session pinned to {affinity_dep}; failover would break continuity"
            dec.pin_reason = "session"
        dec.chosen = chosen.deployment.id
        dec.evidence = chosen.evidence.split(' (blend')[0]
        dec.reasons.extend(self._reasons(dec, ranked_first, len(res.eligible), len(res.exclusions)))
        if dec.research:
            ev = chosen.research
            how = (
                f"{chosen.deployment.id}: search executed in {ev['search_execution']['executed']}/{ev['trials']} trials, "
                f"{ev['citation_accuracy']['supported']}/{ev['citation_accuracy']['checked']} checked claims supported, "
                f"joint {ev['joint']['score']} ({ev['joint']['method']}), measured {ev['age_days']} days ago"
                if ev.get("used_for_ranking") else f"{chosen.deployment.id} has no usable research measurement ({ev.get('status', 'missing')}): ranked on {chosen.evidence.split(' (blend')[0]}"
            )
            lead = "research request (explicit in the current user message)" if req.research.get("primary") else "research is one part of a mixed request"
            dec.reasons.append(f"{lead}; {dec.research['ranked_on']}; {how}" + (f"; session pin {dec.research['session_pin']}" if dec.research.get("session_pin") else ""))
        if dec.load.get("moved"):
            dec.reasons.append(f"load-aware selection: {dec.load['why']}")
        elif dec.load.get("would_move"):
            dec.reasons.append(f"load-aware selection is in observe mode and changed nothing; with routing.load.mode: prefer — {dec.load['would_move']['why']}")
        if dec.scheduling:
            dec.reasons.append(
                f"replica scheduling: {dec.chosen} is the least occupied of {len(dec.scheduling['replicas'])} verified replicas "
                f"(same model identity on different backends); occupancy {dec.scheduling['occupancy']}"
            )
        cas = alias.cascade if alias else None
        if cas and cas.enabled:
            if body.get("stream"):
                dec.cascade = {"not_applied": "streaming request: the first byte commits the response, so no second stage is possible"}
            elif requested_choices > 1:
                dec.cascade = {"not_applied": "multiple alternatives requested as one native batch"}
            elif not dec.failover_allowed:
                dec.cascade = {"not_applied": dec.failover_note}
            else:
                first = rank(res.eligible, req.primary_task, getattr(self.cfg.routing.profiles, cas.first_profile), self.cfg.routing, None, tasks=req.tasks)
                stages = [first[0].deployment.id]
                for c in cands:  # later stages follow the alias's own ranking
                    if c.deployment.id not in stages and len(stages) < cas.max_stages:
                        stages.append(c.deployment.id)
                if len(stages) < 2:
                    dec.cascade = {"not_applied": "only one eligible deployment"}
                else:
                    dec.cascade = {"stages": stages, "escalate_on": list(cas.escalate_on), "trace": []}
                    dec.chosen = stages[0]
                    dec.reasons.append(
                        f"cascade: {stages[0]} answers first (best under the {cas.first_profile} profile); escalation to "
                        f"{' then '.join(stages[1:])} only on a structural trigger ({', '.join(cas.escalate_on)})"
                    )
        dec.overhead_ms = (time.monotonic() - t0) * 1000
        dec.outcome = "routed"
        # Session pinning happens after a successful dispatch (server calls pin_session), so a
        # pre-commit failover pins the deployment that actually answered.
        if self.cfg.affinity.mode == "session" and session_key:
            dec._session = (session_key, source)  # type: ignore[attr-defined]  # not serialized
        return dec

    # ------------------------------------------------------------------ #
    # Embedding contracts
    # ------------------------------------------------------------------ #
    def _embedding_identity_blocker(self, contract, d: Deployment, expected: str) -> str | None:  # type: ignore[no-untyped-def]
        """A member is interchangeable only when its identity is known and equal to the alias's
        established identity (see ``_alias_identity``). Single-member aliases with an unknown
        identity are allowed (nothing to interchange) but the decision says so."""
        if len(contract.deployments) == 1 and not expected:
            return None
        if not d.identity:
            return (
                f"identity unknown for {d.id} (a model-name match is not an identity); declare "
                f"backends[].models[].identity to treat it as a replica of alias {contract.alias!r}"
            )
        if expected and d.identity != expected:
            src = "embeddings[].identity" if contract.identity else "the identity established for this alias"
            return (
                f"identity {d.identity[:24]} ({d.identity_source}) differs from {src} {expected[:24]}; "
                "changed identity requires an explicit re-indexing decision"
            )
        return None

    def _alias_identity(self, contract, members: list[Deployment]) -> tuple[str, str | None]:  # type: ignore[no-untyped-def]
        """Establish the alias's identity BEFORE any dispatch, atomically for this process (this
        runs synchronously inside the event loop and the anchor is persisted before returning, so
        two concurrent first requests see the same anchor).

        Precedence: ``embeddings[].identity`` (declared) > the identity recorded for the alias >
        the verified identity of the first member *in contract order* whose identity is known.
        Members with a different known identity are excluded from then on; members with an unknown
        identity are never interchangeable (single-member aliases excepted). The anchor is a
        configured member's verified identity, never something learned from a response, so the
        first-use race cannot bind two embedding spaces. The second value is a note when the
        configuration was ambiguous (several known identities) and the deterministic choice was made."""
        expected = contract.identity or self._recorded_embedding_identity(contract.alias)
        if expected:
            return expected, None
        by_id = {d.id: d for d in members}
        ordered = [by_id[did] for did in contract.deployments if did in by_id]
        known = [d.identity for d in ordered if d.identity]
        if not known:
            return "", None
        anchor = known[0]
        self._anchor_embedding_identity(contract.alias, anchor)
        note = None
        if len(set(known)) > 1:
            note = (
                f"alias {contract.alias!r} members declare {len(set(known))} different identities; anchored to "
                f"{anchor[:16]} (first member in contract order with a verified identity) before dispatch — "
                "declare embeddings[].identity to make this explicit"
            )
        return anchor, note

    def _anchor_embedding_identity(self, alias: str, identity: str) -> None:
        self._alias_identity_memory[alias] = identity
        if self.store:
            try:
                self.store.set_meta(f"embedding_identity:{alias}", identity)
            except Exception:  # pragma: no cover
                pass

    def _recorded_embedding_identity(self, alias: str) -> str:
        mem = self._alias_identity_memory.get(alias)
        if mem:
            return mem
        if not self.store:
            return ""
        try:
            v = self.store.get_meta(f"embedding_identity:{alias}") or ""
        except Exception:  # pragma: no cover
            return ""
        if v:
            self._alias_identity_memory[alias] = v
        return v

    def record_embedding_identity(self, alias: str, dep: Deployment) -> None:
        """Kept for callers: the alias identity is established before dispatch (``_alias_identity``),
        so a response can only confirm it. A response from a different identity is impossible because
        such a member is excluded before dispatch."""
        if dep.identity and not self._recorded_embedding_identity(alias):
            self._anchor_embedding_identity(alias, dep.identity)

    def embedding_request_problem(self, body: dict[str, Any], contract, dep: Deployment) -> str | None:  # type: ignore[no-untyped-def]
        """Request options that would change the alias's space are refused, not forwarded."""
        fmt = body.get("encoding_format")
        if fmt not in (None, "float"):
            return f"encoding_format={fmt!r} is not supported by this gateway's embedding contract (only float)"
        dims = body.get("dimensions")
        expected = (contract.dimensions if contract else None) or dep.embedding_dimensions
        if dims is not None and expected and int(dims) != expected:
            return f"dimensions={dims} would change the embedding space of {contract.alias if contract else dep.id} ({expected}-d)"
        return None

    def _research_decision(self, dec: Decision, req: Requirements, cands: list[Candidate], affinity_dep: str | None) -> bool:
        """Record what a request with the research label was ranked on, and decide whether a session pin is
        still a rule for it. Returns True when the pinned deployment must be kept.

        The pin is kept unless all of this holds: the operator turned ``routing.research.override_session_pin``
        on, research is the request's task (not one part of a mixed request), this is a new user turn (no
        tool round trip, no reasoning continuation), and some *other* eligible candidate has usable
        research evidence. Then the ranking decides; the pinned deployment still carries the switching
        bonus, so it is left only for evidence that outweighs that."""
        rc = self.cfg.routing.research
        measured = [c.deployment.id for c in cands if c.research.get("used_for_ranking")]
        dec.research = {
            "intent": dict(req.research),
            "policy": {"min_trials": rc.min_trials, "max_age_days": rc.max_age_days},
            "measured_candidates": measured,
            "unmeasured_candidates": {c.deployment.id: c.research.get("status", "missing") for c in cands if not c.research.get("used_for_ranking")},
            "ranked_on": (
                "measured search execution and citation accuracy (joint score) where a candidate has usable evidence; a labelled prior where it has none"
                if measured else "labelled priors only: no candidate has a usable research measurement"
            ),
            "quality_from": (
                "research evidence alone: no other task label, tool inventory, system prompt or history prior is blended into quality"
                if req.research.get("primary") and req.primary_task == RESEARCH
                else "the usual blend over this request's task labels (research is one part of it)"
            ),
        }
        if not affinity_dep:
            return False
        tool_bound = bool(req.is_tool_result_turn and dec.affinity.get("tool_round_trip"))
        why_kept = (
            "a tool round trip is in progress" if tool_bound or req.is_tool_result_turn
            else "reasoning continuation state is present" if req.needs_continuation
            else "research is only one part of this request" if not req.research.get("primary")
            else "no other eligible deployment has a usable research measurement" if not [d for d in measured if d != affinity_dep]
            else "routing.research.override_session_pin is off (a pinned session stays; turn it on to let measured research evidence move a new research turn)" if not rc.override_session_pin
            else None
        )
        if why_kept:
            dec.research["session_pin"] = f"kept on {affinity_dep}: {why_kept}"
            return True
        dec.research["session_pin"] = (
            f"not forced: a new research turn, and usable research evidence exists for {', '.join(d for d in measured if d != affinity_dep)}; "
            f"{affinity_dep} keeps the switching bonus and the ranking decides"
        )
        dec.affinity["status"] = "pin_not_forced_for_research"
        return False

    def pin_session(self, dec: Decision, caller_id: str, dep_id: str) -> None:
        sess = getattr(dec, "_session", None)
        if sess:
            self.affinity.set(caller_id, sess[0], dep_id, sess[1])

    def _would_count(self, d: Deployment, req: Requirements) -> bool:
        """Whether a live request would ask ``d``'s runtime to count this prompt (the conditions of
        ``_exact_counts``): a tokenizer endpoint exists and the estimate is within +-50% of the limit."""
        if not req.tokens or not (d.enabled and d.healthy and d.role == "generative" and d.context_length):
            return False
        est_total = req.tokens.input_estimate + req.tokens.output_allowance + (req.tokens.reasoning_allowance if d.cap("thinking") == "supported" else 0)
        adapter = self.adapters.get(d.backend_id)
        if adapter is None or not (0.5 * d.context_length <= est_total <= 1.5 * d.context_length):
            return False
        return adapter.tokenize_chat.__func__ is not BaseAdapter.tokenize_chat or adapter.tokenize.__func__ is not BaseAdapter.tokenize  # type: ignore[attr-defined]

    async def _exact_counts(
        self, body: dict[str, Any], req: Requirements, candidates: list[Deployment], labels: dict[str, str] | None = None
    ) -> dict[str, int]:
        """Ask runtimes with a tokenizer endpoint (vLLM /tokenize) for text token counts, only for
        ``candidates`` (already policy-filtered by the caller) whose estimate is within +-50% of the
        context limit. All calls share one wall-clock deadline (routing.token_estimate.exact_count_deadline_s);
        a deployment that is not counted in time keeps its estimate. The result is the tokenizer count
        of the text plus the gateway's template/message/image overhead estimate, so it is labelled
        ``tokenize:<backend>+template-estimate`` rather than exact. Runtimes that can count the whole
        request with their own chat template (vLLM ``/tokenize`` with messages, llama.cpp
        ``/apply-template`` + ``/tokenize``) are asked for that first; their count replaces the text and
        template estimate entirely (only the per-image allowance is added) and is labelled as exact in
        ``labels``."""
        if not req.tokens or not candidates:
            return {}

        text: str | None = None
        out: dict[str, int] = {}
        deadline = time.monotonic() + self.cfg.routing.token_estimate.exact_count_deadline_s
        for d in candidates:
            if not (d.enabled and d.healthy and d.role == "generative" and d.context_length):
                continue
            est_total = req.tokens.input_estimate + req.tokens.output_allowance + (
                req.tokens.reasoning_allowance if d.cap("thinking") == "supported" else 0
            )
            if not (0.5 * d.context_length <= est_total <= 1.5 * d.context_length):
                continue
            adapter = self.adapters.get(d.backend_id)
            if adapter is None:
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if adapter.tokenize_chat.__func__ is not BaseAdapter.tokenize_chat:  # type: ignore[attr-defined]
                try:
                    got = await asyncio.wait_for(adapter.tokenize_chat(d, body), timeout=remaining)
                except Exception:  # noqa: BLE001 - counting is best effort; the estimate stands
                    got = None
                if got and got[0] > 0:
                    out[d.id] = got[0] + req.tokens.images * self.cfg.routing.token_estimate.image_tokens
                    if labels is not None:
                        labels[d.id] = got[1] + (" + image allowance" if req.tokens.images else "")
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
            if adapter.tokenize.__func__ is BaseAdapter.tokenize:  # type: ignore[attr-defined]
                continue
            if text is None:
                text = self._countable_text(body)
            try:
                n = await asyncio.wait_for(adapter.tokenize(d, text), timeout=remaining)
            except Exception:  # noqa: BLE001 - counting is best effort; the estimate stands
                n = None
            if isinstance(n, int) and n > 0:
                # Keep the per-message/template/image overheads on top of the tokenizer's text count.
                overhead = req.tokens.input_estimate - math.ceil(len(text) / self.cfg.routing.token_estimate.chars_per_token)
                out[d.id] = n + max(0, overhead)
        return out

    @staticmethod
    def _countable_text(body: dict[str, Any]) -> str:
        """Everything in the request that reaches the model as text: message content, reasoning
        content, tool calls, tool definitions and the response_format schema."""
        from .tokens import _text_of

        parts: list[str] = []
        for m in body.get("messages") or []:
            if isinstance(m, dict):
                t, _ = _text_of(m.get("content"))
                parts.append(t)
                if isinstance(m.get("reasoning_content"), str):
                    parts.append(m["reasoning_content"])
                if m.get("tool_calls"):
                    parts.append(json.dumps(m["tool_calls"]))
        for t in body.get("tools") or []:
            parts.append(json.dumps(t))
        if isinstance(body.get("response_format"), dict):
            parts.append(json.dumps(body["response_format"]))
        return "\n".join(parts)

    def _classifier_deployment(self) -> tuple[Deployment | None, str]:
        """The classifier receives an excerpt of the user's message, so it must be a local
        deployment unless the operator opted in twice: routing.classifier.allow_remote AND
        security.locality_mode=allow_remote."""
        c = self.cfg.routing.classifier
        d = self.registry.get(f"{c.backend}/{c.model}")
        if d is None:
            return None, "configured classifier deployment not found"
        if d.locality != "local" and not (c.allow_remote and self.cfg.security.locality_mode == "allow_remote"):
            return None, (
                f"classifier deployment {d.id} is not local ({d.locality_evidence[:60]}); message excerpts stay on the host"
                " unless routing.classifier.allow_remote and security.locality_mode=allow_remote are both set"
            )
        if not (d.healthy and d.enabled):
            return None, "configured classifier deployment is disabled or unhealthy"
        if c.mode == "decision" and d.role != "decision":
            return None, (
                f"classifier mode 'decision' needs a decision-model deployment (role=decision); {d.id} has role {d.role}"
            )
        if c.mode == "chat" and d.role != "generative":
            return None, (
                f"classifier mode 'chat' needs a generative deployment; {d.id} has role {d.role}"
                + (" (set routing.classifier.mode: decision for a decision model)" if d.role == "decision" else "")
            )
        return d, ""

    def _load_select(self, dec: Decision, cands: list, req, budget: BudgetConfig, fixed: str | None, t0: float, burst: dict | None = None) -> None:  # type: ignore[no-untyped-def]
        """Estimate the time to answer for every ranked candidate; in ``prefer`` mode move the request to a
        candidate of comparable quality that is estimated to answer sooner; apply a latency budget.

        ``cands`` is the ranking (hard filters, affinity and replica scheduling already applied) and is
        reordered in place when the request is moved. ``fixed`` says why this request must stay on the
        first candidate (pinned session, tool round trip, continuation, explicit deployment, cascade);
        such a request is never moved, whatever its budget says. Only a latency budget with
        ``on_miss: reject`` can end the request here (``latency_budget_unmeetable``) — before any dispatch."""
        load = self.cfg.routing.load
        if budget.active:
            dec.budget = {k: v for k, v in budget.model_dump().items() if v is not None}
        if load.mode == "off" and budget.max_latency_ms is None:
            return
        est = {c.deployment.id: self.latency.estimate(c.deployment, req.primary_task, dec.stream, self.admission) for c in cands}
        for c in cands:
            c.timing = est[c.deployment.id].as_dict()
        if burst is not None and fixed is None and budget.max_latency_ms is not None and budget.on_miss == "reject":
            self._burst_budget_pass(dec, cands, req, budget, t0, est, burst)
        top = cands[0]

        def eta(c) -> float:  # type: ignore[no-untyped-def]
            return est[c.deployment.id].eta_ms

        def describe(c) -> str:  # type: ignore[no-untyped-def]
            e = est[c.deployment.id]
            parts = [f"service ~{ms_up(e.service_ms)} ms ({e.service_source})"]
            if e.wait_ms:
                parts.insert(0, f"queue ~{ms_up(e.wait_ms)} ms ({e.queue})")
            if e.load_ms:
                parts.insert(0, f"model load ~{ms_up(e.load_ms)} ms (not resident)")
            return f"{c.deployment.id} ~{ms_up(e.eta_ms)} ms: " + ", ".join(parts)

        # Candidates a move may target: quality within the configured drop of the ranking's first choice,
        # and resident (a move must not cost a model load or an eviction) unless allow_cold is set.
        band = [c for c in cands if c is top or (c.quality >= top.quality - load.max_quality_drop and (c.deployment.loaded or load.allow_cold))]
        may_move = fixed is None and len(band) > 1 and load.mode in ("observe", "prefer")
        info: dict[str, Any] = {"mode": load.mode, "ranked_first": top.deployment.id, "moved": False}
        if load.mode != "off":
            info["comparable"] = [c.deployment.id for c in band]
            info["max_quality_drop"] = load.max_quality_drop
            if fixed:
                info["fixed"] = fixed
        pick, why = top, ""
        limit = budget.max_latency_ms
        if limit is not None:
            pool = band if may_move and load.mode == "prefer" else [top]
            fits = [c for c in pool if eta(c) <= limit]
            if fits:
                pick = fits[0]  # the best-ranked candidate estimated to meet the budget
                dec.budget["latency"] = "estimated_within_budget"
                if pick is not top:
                    why = f"latency budget {limit} ms — {describe(top)}; {describe(pick)} is the best-ranked candidate of comparable quality estimated to meet it"
            elif budget.on_miss == "reject":
                dec.budget["latency"] = "unmeetable"
                dec.outcome = "latency_budget_unmeetable"
                dec.reasons.append(
                    f"no candidate {'of comparable quality ' if len(pool) > 1 else ''}is estimated to answer within the latency budget of {limit} ms"
                    + (f" (the request stays on {top.deployment.id}: {fixed})" if fixed else "")
                    + ": " + "; ".join(describe(c) for c in pool)
                )
                dec.remedies.append("raise modelsaar.budget.max_latency_ms, use on_miss: best_effort, or retry when the deployment is less busy; estimates are not guarantees")
                dec.candidates = [c.as_dict() for c in cands]
                dec.load = info
                if burst is not None:
                    for c in cands:
                        burst["local"].setdefault(c.deployment.id, {"class": "Q"})
                    dec.burst = self._burst_record(burst, False)
                dec.overhead_ms = (time.monotonic() - t0) * 1000
                self._record(dec)
                raise NoEligibleDeployment(dec)
            else:
                pick = min(pool, key=lambda c: (eta(c), cands.index(c)))
                dec.budget["latency"] = "estimated_over_budget_best_effort"
                if pick is not top:
                    why = f"latency budget {limit} ms cannot be met by estimate; soonest of comparable quality — {describe(pick)} (ranked first: {describe(top)})"
        elif may_move:
            soonest = min(band, key=lambda c: (eta(c), cands.index(c)))
            if soonest is not top and eta(top) - eta(soonest) >= load.min_gain_ms:
                pick = soonest
                why = (
                    f"{describe(top)}; {describe(soonest)} — estimated {eta(top) - eta(soonest):.0f} ms sooner, "
                    f"quality {soonest.quality:.2f} vs {top.quality:.2f} (within max_quality_drop {load.max_quality_drop:g})"
                )
        if pick is not top:
            if load.mode == "prefer":
                cands.insert(0, cands.pop(cands.index(pick)))
                pick.notes.append("load-aware: chosen over the ranking's first candidate (see decision.load)")
                info.update(moved=True, chosen=pick.deployment.id, why=why, quality_given_up=round(top.quality - pick.quality, 3))
            else:
                info["would_move"] = {"to": pick.deployment.id, "why": why}
        if may_move and load.mode == "prefer":
            # Where the request may go if admission refuses it or its wait budget runs out: the other
            # candidates of comparable quality, soonest first. Never set for a request that must stay put.
            info["spill"] = [c.deployment.id for c in sorted(band, key=lambda c: (eta(c), cands.index(c))) if c is not cands[0]]
        dec.load = info

    # ------------------------------------------------------------------ #
    # local_first_burst: the escalation predicate (ADR-002 section 3, WO 4.3)
    #
    # The spend and request caps (WO 4.4: reserve before dispatch, reconcile after) and pre-dispatch redaction
    # (WO 4.5) are implemented. Cloud dispatch uses the existing OpenAI-compatible adapter; host confinement to
    # the burst allow-list, the credential read at dispatch and the response header are the WO 4.6 work. NOT
    # production-usable until the WO 4.6 gates pass; exercised only against loopback fixtures.
    # ------------------------------------------------------------------ #
    def _burst_state(self, req: Requirements, alias, explicit: Deployment | None, res, deps: list[Deployment],  # type: ignore[no-untyped-def]
                     headers: dict[str, str], body: dict[str, Any], caller_id: str) -> dict[str, Any]:
        """The H/O classification of the local candidates the filter excluded, the members of L the
        registry cannot show (each class O), and whether the request may escalate at all."""
        local: dict[str, dict[str, Any]] = {}
        for e in res.exclusions:
            local[e.deployment_id] = {"class": e.burst_class, "blockers": list(e.reasons)}
        if explicit is None:
            registered = {d.id for d in deps}
            backends = {b.id: b for b in self.cfg.backends}
            if alias is not None and alias.deployments:
                for did in alias.deployments:
                    b = backends.get(did.split("/", 1)[0])
                    if did not in registered and (b is None or b.locality != "cloud"):
                        local[did] = {"class": "O", "blockers": ["alias member is not registered (unavailable)"]}
            else:
                for b in self.cfg.backends:
                    if b.locality != "cloud" and not any(d.backend_id == b.id for d in deps):
                        local[f"backend:{b.id}"] = {"class": "O", "blockers": ["no deployment registered for this backend (discovery or health failed)"]}
        continuity = ""
        if req.is_tool_result_turn:
            continuity = "tool_round_trip"
        elif req.needs_continuation:
            continuity = "continuation"
        elif self.cfg.affinity.mode == "session":
            key, _, _ = self.affinity.extract_session(headers, body)
            if key and self.affinity.get(caller_id, key):
                continuity = "session"
        has_o = any(v["class"] == "O" for v in local.values())
        max_out = body.get("max_completion_tokens") or body.get("max_tokens")
        max_out = max_out if type(max_out) is int and max_out >= 1 else None
        return {"local": local, "continuity": continuity, "can_escalate": not continuity and not has_o, "max_out": max_out}

    @staticmethod
    def _burst_record(bstate: dict[str, Any], escalated: bool, reason: str = "", cloud: dict[str, Any] | None = None) -> dict[str, Any]:
        local = bstate["local"]
        if not reason:
            reason = (
                "pinned_continuity" if bstate["continuity"]
                else "local_qualified" if any(v["class"] == "Q" for v in local.values())
                else "local_otherwise_excluded"
            )
        out: dict[str, Any] = {"escalated_to_cloud": escalated, "escalation_reason": reason, "local_classification": dict(local)}
        if bstate["continuity"]:
            out["pin_reason"] = bstate["continuity"]
        if cloud is not None:
            out["cloud"] = cloud
        return out

    def _estimate_measured(self, dep: Deployment, e: Any, task: str) -> bool:
        """ADR-002 rule 3: every part of the estimate rests on measurements."""
        src = e.service_source
        if not (src.startswith(("observed:", "observed-total:", "observed-hold:")) or src == "measured"):
            return False
        if e.wait_ms > 0 and not self.latency.hold(dep, task)[1].startswith("observed:"):
            return False
        return bool(dep.loaded or load_estimate_ms(dep)[1] == "measured")

    def _burst_budget_pass(self, dec: Decision, cands: list, req, budget: BudgetConfig, t0: float, est: dict, burst: dict[str, Any]) -> None:  # type: ignore[no-untyped-def]
        """Classify each eligible local candidate B (measured estimate beyond the remaining latency budget) or
        Q, and re-evaluate in ranking order: the first Q that fits is served. All B: escalation, when allowed."""
        limit = float(budget.max_latency_ms)  # type: ignore[arg-type]
        spent = (time.monotonic() - t0) * 1000
        remaining = limit - spent
        for c in cands:
            e = est[c.deployment.id]
            entry: dict[str, Any] = {"class": "Q"}
            if self._estimate_measured(c.deployment, e, req.primary_task):
                if e.eta_ms > remaining:
                    entry = {"class": "B", "budget": {
                        "limit": "max_latency_ms", "limit_ms": limit, "spent_ms": round(spent, 1), "remaining_ms": round(remaining, 1),
                        "estimate_ms": ms_up(e.eta_ms), "service_source": e.service_source, "kind": "measured_estimate"}}
            elif e.eta_ms > remaining:
                entry["note"] = f"estimate {ms_up(e.eta_ms)} ms ({e.service_source}) is not fully measured, so it is not B"
            burst["local"][c.deployment.id] = entry
        qs = [c for c in cands if burst["local"][c.deployment.id]["class"] == "Q"]
        if not qs:
            if burst["can_escalate"]:
                dec.candidates = [c.as_dict() for c in cands]
                raise _AllLocalOverBudget()
            return
        first = qs[0]
        if first is not cands[0] and est[first.deployment.id].eta_ms <= remaining:
            skipped = [c.deployment.id for c in cands[: cands.index(first)]]
            cands.insert(0, cands.pop(cands.index(first)))
            first.notes.append("burst re-evaluation: the best-ranked local candidate not over the remaining budget")
            dec.reasons.append(
                f"local re-evaluation (local_first_burst): {', '.join(skipped)} cannot answer within the remaining "
                f"{remaining:.0f} ms by measured estimate; {first.deployment.id} can, so the request stays local"
            )

    def _burst_cloud_candidates(self, req: Requirements, alias, explicit: Deployment | None, cloud_deps: list[Deployment],  # type: ignore[no-untyped-def]
                                request_fields: set[str], feasible, max_out: int | None = None,
                                ) -> tuple[list[Candidate], dict[str, Any], dict[str, list[str]], dict[str, list[str]]]:  # type: ignore[no-untyped-def]
        """The qualifying cloud members of the requested alias (ranked), the provenance per cloud candidate,
        and the blockers and remedies of those that do not qualify. An explicit request has no cloud member.
        A member that otherwise qualifies also needs cap headroom for its maximum cost (WO 4.4); this check
        reserves nothing (``_burst_escalate`` reserves atomically)."""
        burst = self.cfg.burst
        if explicit is not None or burst is None:
            return [], {}, {}, {}
        members = [d for d in cloud_deps if not (alias and alias.deployments) or d.id in alias.deployments]
        res = filter_deployments(
            members, req, self.cfg.security.model_copy(update={"locality_mode": "allow_remote"}), alias=alias,
            feasibility=feasible, backend_unsupported_fields=lambda d: self.adapters[d.backend_id].unsupported_fields(),
            request_fields=request_fields,
        )
        blockers = {e.deployment_id: list(e.reasons) for e in res.exclusions}
        remedies = {e.deployment_id: list(e.remedies) for e in res.exclusions}
        prices = {(p.backend, p.model): p for p in burst.prices}
        info: dict[str, Any] = {}
        ok: list[Deployment] = []
        for d in members:
            b = self.adapters[d.backend_id].cfg
            prov = burst.provider_for(b.base_url)
            price = prices.get((d.backend_id, d.model))
            extra: list[str] = []
            if prov is None:
                extra.append("cloud host is not on the burst allow-list")
            if price is None:
                extra.append("burst_price_missing: no burst.prices entry for this deployment")
                remedies.setdefault(d.id, []).append(f"add a burst.prices entry for backend {d.backend_id!r}, model {d.model!r}")
            if extra:
                blockers.setdefault(d.id, []).extend(extra)
            info[d.id] = {
                "provider": prov.name if prov else None,
                "host": urlsplit(b.base_url).netloc,
                "price": {"input_per_million": price.input_per_million, "output_per_million": price.output_per_million} if price else None,
                "blockers": blockers.get(d.id, []),
            }
            if d.id not in blockers and price is not None:
                self._burst_cap_check(d, req, price, max_out, info[d.id], blockers, remedies)
            if d.id not in blockers:
                ok.append(d)
        weights = getattr(self.cfg.routing.profiles, alias.profile if alias else self.cfg.routing.default_profile)
        return rank(ok, req.primary_task, weights, self.cfg.routing, None, tasks=req.tasks), info, blockers, remedies

    def _burst_cap_check(self, d: Deployment, req: Requirements, price, max_out: int | None, entry: dict[str, Any],  # type: ignore[no-untyped-def]
                         blockers: dict[str, list[str]], remedies: dict[str, list[str]]) -> None:
        """ADR-002 section 4: the maximum cost of this request on ``d`` (input estimate plus maximum output, at
        the declared prices) and whether the caps leave room for it and one more request."""
        input_tokens = req.tokens.input_estimate if req.tokens else 0
        if max_out is not None:
            out, source = max_out, "request"
        elif d.max_output_tokens:
            out, source = int(d.max_output_tokens), "deployment max_output_tokens"
        elif d.context_length:
            out, source = max(0, int(d.context_length) - input_tokens), "deployment context_length minus the input estimate"
        else:
            blockers.setdefault(d.id, []).append(
                "burst_cost_unbounded: the request sets no max_tokens and the deployment declares neither max_output_tokens "
                "nor context_length, so its maximum cost cannot be reserved"
            )
            remedies.setdefault(d.id, []).append("set max_tokens on the request, or declare max_output_tokens or context_length for the cloud model")
            return
        micros = cost_micros(price, input_tokens, out)
        entry["reservation"] = {"input_tokens": input_tokens, "max_output_tokens": out, "output_source": source, "cost": units(micros)}
        entry["_micros"] = micros
        if self.burst_ledger is None:
            blockers.setdefault(d.id, []).append(
                "burst_ledger_unavailable: no state store, so the spend and request caps cannot be enforced"
            )
            remedies.setdefault(d.id, []).append("run the gateway with its state database (server.state_db)")
            return
        over, use = self.burst_ledger.check(self.cfg.burst, micros)  # type: ignore[arg-type]
        entry["cap_use"] = use
        if over:
            self._burst_cap_blocked(d.id, over, use, entry, blockers, remedies)

    @staticmethod
    def _burst_cap_blocked(did: str, over: list[str], use: dict[str, dict[str, Any]], entry: dict[str, Any],
                           blockers: dict[str, list[str]], remedies: dict[str, list[str]]) -> None:
        for name in over:
            u = use[name]
            blockers.setdefault(did, []).append(
                f"burst_cap_exhausted: {name} {u['limit']} would be exceeded (used {u['used']}, reserved {u['reserved']}, "
                f"this request {u['requested']}); resets at {u['resets_at']}"
            )
        first = use[over[0]]
        remedies.setdefault(did, []).extend([
            f"wait for the {over[0]} reset at {first['resets_at']} (UTC)",
            f"raise burst.{over[0]} in the configuration",
        ])
        entry["cap"] = {"name": over[0], **first, "exceeded": list(over)}

    def _burst_escalate(self, dec: Decision, req: Requirements, alias, explicit: Deployment | None, cloud_deps: list[Deployment],  # type: ignore[no-untyped-def]
                        request_fields: set[str], feasible, bstate: dict[str, Any], reason: str, t0: float) -> Decision:  # type: ignore[no-untyped-def]
        """Every local candidate is H or B (or there is none): consider the alias's cloud members. Returns the
        routed decision with the chosen member's cost reserved, or raises NoEligibleDeployment naming the local
        and cloud blockers (``burst_cap_exhausted`` when a member qualified except for a cap)."""
        ranked, info, blockers, remedies = self._burst_cloud_candidates(req, alias, explicit, cloud_deps, request_fields, feasible,
                                                                        bstate.get("max_out"))
        chosen = None
        for c in ranked:
            entry = info[c.deployment.id]
            micros = entry.pop("_micros")
            if dec.dry_run:
                entry["reservation"]["state"] = "not made (dry run)"
                chosen = c
                break
            res, over, use = self.burst_ledger.reserve(self.cfg.burst, c.deployment.id, micros)  # type: ignore[union-attr,arg-type]
            entry["cap_use"] = use
            if res is None:
                # Another request took the headroom between the check and the reservation.
                self._burst_cap_blocked(c.deployment.id, over, use, entry, blockers, remedies)
                entry["blockers"] = blockers[c.deployment.id]
                continue
            res.detail["price"] = next(p for p in self.cfg.burst.prices if (p.backend, p.model) == (c.deployment.backend_id, c.deployment.model))  # type: ignore[union-attr]
            entry["reservation"]["state"] = "reserved"
            dec._burst_reservation = res  # type: ignore[attr-defined]
            chosen = c
            break
        for e in info.values():
            e.pop("_micros", None)
        if chosen is not None:
            ranked = [chosen, *(c for c in ranked if c is not chosen)]
            dec.burst = self._burst_record(bstate, True, reason, info)
            dec.candidates = [c.as_dict() for c in ranked]
            dec.chosen = chosen.deployment.id
            dec.evidence = chosen.evidence.split(" (blend")[0]
            dec.failover_allowed = False
            dec.failover_note = "cloud escalation: dispatched once; no failover to another deployment (ADR-002)"
            classes = ", ".join(f"{k}={v['class']}" for k, v in bstate["local"].items()) or "none"
            dec.reasons.append(
                f"escalated to cloud deployment {chosen.deployment.id} ({reason}): no local candidate can serve the request "
                f"(local classification: {classes})"
            )
            dec.outcome = "routed"
            dec.overhead_ms = (time.monotonic() - t0) * 1000
            return dec
        capped = next((e["cap"] for e in info.values() if "cap" in e), None)
        dec.burst = self._burst_record(bstate, False, "burst_cap_exhausted" if capped else "no_qualifying_cloud", info)
        if capped:
            dec.burst["cap_exhausted"] = {"deployment": next(k for k, e in info.items() if "cap" in e), **capped}
        for did, why in blockers.items():
            dec.exclusions[did] = why
            dec.exclusion_remedies[did] = remedies.get(did, [])
        for did, v in bstate["local"].items():
            if v["class"] == "B":
                dec.exclusions[did] = [f"cannot answer within the remaining budget: {v['budget']}"]
        dec.remedies = sorted({*dec.remedies, *(r for rs in remedies.values() for r in rs)})
        dec.outcome = "no_eligible"
        if capped:
            dec.outcome = "burst_cap_exhausted"
            dec.reasons.append(
                f"cloud was considered ({reason}) but the burst cap {capped['name']} ({capped['limit']}) leaves no room "
                f"(used {capped['used']}, reserved {capped['reserved']}, this request {capped['requested']}); it resets at "
                f"{capped['resets_at']}; nothing was dispatched"
            )
        else:
            dec.reasons.append(
                f"cloud was considered ({reason}) but no cloud member of the alias qualifies"
                + ("" if info else " (the alias has no cloud deployment)")
            )
        dec.overhead_ms = (time.monotonic() - t0) * 1000
        self._record(dec)
        raise NoEligibleDeployment(dec)

    def burst_after_wait(self, dec: Decision, dep_id: str, e: AdmissionRejected, over_budget: bool, wait_bound: str,
                         waited_ms: float, tried: list[str]) -> tuple[str, str | None]:
        """Called by the chat dispatch loop when admission to a local candidate failed before anything was sent.
        ADR-002 rule 5: the candidate is B only when its wait actually reached the remaining budget; then the
        remaining local candidates are tried in ranking order, and only when all of them are B (and L has no
        O) is cloud considered. Returns ("local", id), ("cloud", id), ("refuse", None) or ("none", None) for
        today's behaviour."""
        ctx = getattr(dec, "_burst", None)
        if ctx is None or not dec.failover_allowed:
            return "none", None
        timeout = e.status != 429 and "queue timeout" in e.message
        if timeout and (over_budget or wait_bound == "queue_timeout_s"):
            ctx["local"][dep_id] = {"class": "B", "budget": {"limit": "max_wait_ms" if over_budget else "queue_timeout_s",
                                                              "waited_ms": round(waited_ms), "kind": "admission_wait"}}
        else:
            ctx["local"][dep_id] = {"class": "O", "blockers": [e.message]}
            ctx["can_escalate"] = False
            dec.burst = self._burst_record(ctx, False)
            return "none", None
        nxt = next((c["deployment"] for c in dec.candidates if c["deployment"] not in tried), None)
        if nxt is not None:
            dec.burst = self._burst_record(ctx, False)
            dec.reasons.append(f"local re-evaluation (local_first_burst): {dep_id} is B (admission wait reached the budget); trying {nxt}")
            return "local", nxt
        if not ctx["can_escalate"]:
            dec.burst = self._burst_record(ctx, False)
            return "none", None
        reason = "local_hard_and_over_budget" if any(v["class"] == "H" for v in ctx["local"].values()) else "all_local_over_budget"
        try:
            self._burst_escalate(dec, ctx["req"], ctx["alias"], ctx["explicit"], ctx["cloud_deps"], ctx["request_fields"],
                                 ctx["feasible"], ctx, reason, ctx["t0"])
        except NoEligibleDeployment:
            return "refuse", None
        return "cloud", dec.chosen

    def _reasons(self, dec: Decision, chosen, n_eligible: int, n_excluded: int) -> list[str]:
        r = []
        req = dec.requirements
        needs = []
        if req.get("needs_tools"):
            needs.append("tool support")
        if req.get("needs_vision"):
            needs.append("image input")
        if req.get("needs_json_schema"):
            needs.append("strict JSON schema")
        if req.get("needs_continuation"):
            needs.append("reasoning continuation")
        r.append(
            f"task={req.get('primary_task')} ({'ambiguous' if req.get('ambiguous') else 'clear'}); "
            f"required: {', '.join(needs) if needs else 'no special capabilities'}; "
            f"context need ~{(req.get('tokens') or {}).get('total')} tokens"
        )
        if n_excluded:
            r.append(f"{n_excluded} deployment(s) excluded by hard filters; {n_eligible} eligible")
        if n_eligible == 1:
            r.append("single eligible deployment; ranking skipped (minimal overhead)")
        else:
            r.append(
                f"{chosen.deployment.id} ranked first on profile {dec.profile}: quality {chosen.quality:.2f} "
                f"({chosen.evidence}), latency cost {chosen.latency_cost:.2f}, "
                f"{'resident' if chosen.deployment.loaded else 'not resident'}"
            )
        if chosen.evidence == "uncalibrated":
            r.append("evidence level: UNCALIBRATED prior - run `modelsaar eval` to measure this deployment")
        return r

    @staticmethod
    def _role_vision_remedies(d: Deployment) -> list[str]:
        """Per-deployment remedy for an image blocker on a guardrail, OCR or decision route: the eligibility
        filter's remedy for an unsupported capability. An unknown vision value gets none, deliberately: the
        filter's "unknown" remedy points at ``modelsaar probe``, which probes only generative deployments."""
        return [unsupported_remedy("vision")] if d.cap("vision") == "unsupported" else []

    def annotate(self, dec: Decision) -> Decision:
        """Add the policy context an explanation needs, metadata only: the locality mode, and for every
        deployment the decision names (candidates and exclusions) its locality and the value and evidence
        kind (``registry.capability_evidence``) of each capability the request required. Every excluded
        deployment gets an entry in ``exclusion_remedies``, empty when its exclusion carried no remedy.
        Nothing from the request's content is read. Idempotent; called before a decision is recorded and
        for the dry runs that are explained without being recorded."""
        from ..registry import capability_evidence
        from .eligibility import required_capabilities

        dec.locality_mode = self.cfg.security.locality_mode
        needed = required_capabilities(dec.requirements)
        ids = [c.get("deployment") for c in dec.candidates if isinstance(c, dict)] + list(dec.exclusions)
        for dep_id in ids:
            if not isinstance(dep_id, str) or dep_id in dec.deployment_facts:
                continue
            d = self.registry.get(dep_id)
            if d is None:
                dec.deployment_facts[dep_id] = {"locality": "not recorded", "capabilities": {}}
                continue
            caps = {}
            for key in needed:
                cv = d.capabilities.get(key)
                caps[key] = {"value": cv.value, "evidence": capability_evidence(cv)} if cv else {"value": "unknown", "evidence": "unknown"}
            dec.deployment_facts[dep_id] = {"locality": d.locality, "capabilities": caps}
        for dep_id in dec.exclusions:
            dec.exclusion_remedies.setdefault(dep_id, [])
        return dec

    # Burst ledger settlement (WO 4.4). The dispatch path calls burst_settle with the reported usage, or
    # burst_release when provably nothing was sent; any other end leaves the reservation standing (_record).
    def _burst_entry(self, dec: Decision, res: Reservation) -> dict[str, Any]:
        return ((dec.burst.get("cloud") or {}).get(res.deployment) or {}).setdefault("reservation", {})

    def burst_settle(self, dec: Decision, usage: Any) -> None:
        res: Reservation | None = getattr(dec, "_burst_reservation", None)
        if res is None or res.state != "reserved" or self.burst_ledger is None:
            return
        entry = self._burst_entry(dec, res)
        tokens = usage_tokens(usage)
        if tokens is None:
            self.burst_ledger.stand(res)
            entry.update(state="stood", note="usage missing; the reservation stands as spent")
            return
        actual = cost_micros(res.detail["price"], *tokens)
        self.burst_ledger.reconcile(res, actual)
        entry.update(state="reconciled", usage={"prompt_tokens": tokens[0], "completion_tokens": tokens[1]}, reconciled_cost=units(actual))

    def burst_release(self, dec: Decision, why: str) -> None:
        res: Reservation | None = getattr(dec, "_burst_reservation", None)
        if res is None or res.state != "reserved" or self.burst_ledger is None:
            return
        self.burst_ledger.release(res)
        self._burst_entry(dec, res).update(state="released", note=why)

    def _record(self, dec: Decision) -> None:
        res: Reservation | None = getattr(dec, "_burst_reservation", None)
        if res is not None and res.state == "reserved":
            self.burst_settle(dec, None)
        self.annotate(dec)
        if dec.dry_run:
            return  # a dry run leaves no record
        if self.store and self.cfg.observability.decision_log:
            try:
                self.store.save_decision(dec.request_id, dec.as_dict(), self.cfg.observability.retention_days)
            except Exception as e:  # pragma: no cover
                log.warning("decision log write failed: %s", e)

    def record(self, dec: Decision) -> None:
        self._record(dec)
        if self.cfg.learning.enabled and dec.chosen and dec.endpoint in ("chat", "responses", "messages"):
            from ..learning import STRUCTURAL_FAILURES

            if dec.outcome in STRUCTURAL_FAILURES and dec.served_fingerprint:
                task = str(dec.requirements.get("primary_task") or "conversation")
                self.learning.record(dec.request_id, dec.chosen, dec.served_fingerprint, task, False, "structural_failure")

    # ------------------------------------------------------------------ #
    async def route_embeddings(self, body: dict[str, Any], caller_id: str) -> Decision:
        t0 = time.monotonic()
        dec = Decision(config_hash=self.cfg.config_hash, registry_version=self.registry.version, endpoint="embeddings", caller=recorded_caller(caller_id))
        dec.requested_model = str(body.get("model", ""))
        req = Requirements(role="embedding")
        contract = next((c for c in self.cfg.embeddings if c.alias == dec.requested_model), None)
        candidates: list[Deployment] = []
        if contract:
            dec.alias = contract.alias
            for did in contract.deployments:
                d = self.registry.get(did)
                if d:
                    candidates.append(d)
                else:
                    dec.exclusions[did] = ["deployment not discovered"]
                    dec.exclusion_remedies[did] = [EMBED_CONTRACT_REMEDY]
        else:
            _, explicit = self.resolve_model(dec.requested_model)
            if explicit:
                candidates = [explicit]
                dec.explicit = True
        if not candidates and contract:
            dec.outcome = "no_eligible"
            dec.reasons.append(
                f"embedding contract {contract.alias!r} references deployments that are not discovered; "
                "fallback to a different model is refused"
            )
            dec.remedies.append(EMBED_CONTRACT_REMEDY)
            dec.overhead_ms = (time.monotonic() - t0) * 1000
            self._record(dec)
            raise NoEligibleDeployment(dec)
        if not candidates:
            dec.outcome = "unknown_model"
            dec.reasons.append(f"embedding model/alias {dec.requested_model!r} not found")
            dec.remedies.append("declare an embeddings contract in config or use a discovered embedding deployment id")
            dec.overhead_ms = (time.monotonic() - t0) * 1000
            raise NoEligibleDeployment(dec)
        res = filter_deployments(candidates, req, self.cfg.security, feasibility=self.admission.feasibility)
        dec.exclusions.update(res.blockers_summary())
        dec.exclusion_remedies.update({e.deployment_id: list(e.remedies) for e in res.exclusions})
        if contract and contract.dimensions:
            keep = []
            for d in res.eligible:
                if d.embedding_dimensions and d.embedding_dimensions != contract.dimensions:
                    dec.exclusions[d.id] = [
                        f"embedding dimensions {d.embedding_dimensions} differ from contract {contract.dimensions}"
                    ]
                    dec.exclusion_remedies[d.id] = [EMBED_CONTRACT_REMEDY]
                else:
                    keep.append(d)
            res.eligible = keep
        if contract:
            expected, note = self._alias_identity(contract, candidates)
            if note:
                dec.reasons.append(note)
                dec.remedies.append("set embeddings[].identity to the verified identity the index was built with")
            keep = []
            for d in res.eligible:
                why = self._embedding_identity_blocker(contract, d, expected)
                if why:
                    dec.exclusions[d.id] = [why]
                    dec.exclusion_remedies[d.id] = [EMBED_IDENTITY_REMEDY]
                    if "re-index" not in " ".join(dec.remedies):
                        dec.remedies.append(EMBED_IDENTITY_REMEDY)
                else:
                    keep.append(d)
            res.eligible = keep
        if not res.eligible:
            dec.outcome = "no_eligible"
            dec.reasons.append("no deployment satisfies the embedding contract; fallback to an incompatible model is refused")
            dec.remedies.append(EMBED_CONTRACT_REMEDY)
            dec.overhead_ms = (time.monotonic() - t0) * 1000
            self._record(dec)
            raise NoEligibleDeployment(dec)
        # Prefer resident deployment among contract members (all are the same model revision by contract).
        res.eligible.sort(key=lambda d: (not d.loaded, d.id))
        dec.chosen = res.eligible[0].id
        dec.evidence = "contract"
        dec.reasons.append(
            f"embedding contract {'alias ' + contract.alias if contract else 'explicit deployment'}; "
            f"{dec.chosen} selected ({'resident' if res.eligible[0].loaded else 'not resident'})"
        )
        dec.overhead_ms = (time.monotonic() - t0) * 1000
        dec.outcome = "routed"
        return dec

    # ------------------------------------------------------------------ #
    def route_role(self, role: str, endpoint: str, requested: str, chat_body: dict[str, Any], needs_vision: bool, signal: str, caller_id: str = "") -> Decision:
        """Choose a special-purpose deployment (``guardrail`` / ``ocr``) for a pipeline endpoint: an explicit
        deployment id with that role, or ``auto`` -> every deployment of the role that passes the hard
        filters (enabled, healthy, locality, memory feasibility, effective context for ``chat_body``, vision
        when images are sent), resident first, then by id. Chat aliases are not valid here and a chat
        deployment is never substituted: role mismatch is a hard exclusion."""
        t0 = time.monotonic()
        dec = Decision(config_hash=self.cfg.config_hash, registry_version=self.registry.version, endpoint=endpoint, caller=recorded_caller(caller_id))
        dec.requested_model = requested
        req = Requirements(role=role, needs_vision=needs_vision)
        req.tokens = estimate_chat_tokens(chat_body, self.cfg.routing.token_estimate, False)
        req.signals.append(signal)

        def fail(outcome: str, reason: str, remedy: str, record: bool = True) -> NoEligibleDeployment:
            dec.outcome = outcome
            dec.reasons.append(reason)
            dec.remedies.append(remedy)
            dec.requirements = req.as_dict()
            dec.overhead_ms = (time.monotonic() - t0) * 1000
            if record:
                self._record(dec)
            return NoEligibleDeployment(dec)

        if requested == "auto":
            candidates = [d for d in self.registry.all() if d.role == role]
            if not candidates:
                raise fail(
                    "no_eligible",
                    f"no deployment with role {role} is registered",
                    f"install a {role} model the catalogue recognises, or set deployments[].role: {role} for the model that serves this purpose",
                )
        else:
            alias_name, explicit = self.resolve_model(requested)
            if explicit is None:
                raise fail(
                    "unknown_model",
                    f"model {requested!r} is not a known deployment" + (f" (chat aliases are not valid here; use 'auto' or a {role} deployment id)" if alias_name else ""),
                    f"use 'auto' or the id of a deployment with role {role}",
                    record=False,
                )
            candidates = [explicit]
            dec.explicit = True
        res = filter_deployments(candidates, req, self.cfg.security, feasibility=self.admission.feasibility)
        if needs_vision:
            keep = []
            for d in res.eligible:
                if d.cap("vision") == "supported":
                    keep.append(d)
                else:
                    dec.exclusions[d.id] = [f"request carries an image; capability vision is {d.cap('vision')} for this deployment"]
                    dec.exclusion_remedies[d.id] = self._role_vision_remedies(d)
            res.eligible = keep
        dec.exclusions.update(res.blockers_summary())
        dec.exclusion_remedies.update({e.deployment_id: list(e.remedies) for e in res.exclusions})
        dec.remedies.extend(sorted({r for e in res.exclusions for r in e.remedies}))
        dec.requirements = req.as_dict()
        if not res.eligible:
            raise fail("no_eligible", f"no {role} deployment satisfies all hard requirements", f"see blockers; a chat model is never substituted for a {role} model")
        res.eligible.sort(key=lambda d: (not d.loaded, d.id))
        chosen = res.eligible[0]
        dec.chosen = chosen.id
        dec.candidates = [{"deployment": d.id, "loaded": d.loaded} for d in res.eligible]
        dec.evidence = "explicit" if dec.explicit else "deterministic"
        dec.reasons.append(
            f"{role} deployment {'requested explicitly' if dec.explicit else 'selected among ' + str(len(res.eligible)) + ' eligible'}; "
            f"{chosen.id} ({'resident' if chosen.loaded else 'not resident'})"
        )
        dec.overhead_ms = (time.monotonic() - t0) * 1000
        dec.outcome = "routed"
        return dec

    async def route_decisions(self, body: dict[str, Any], caller_id: str, needs_vision: bool = False) -> Decision:
        """Choose the decision model for ``POST /v1/decisions``: an explicit deployment id (or bare model
        name) with ``role == "decision"``, or ``auto`` → every decision-role deployment that passes the
        hard filters (enabled, healthy, locality policy, memory feasibility, vision when images are sent),
        resident ones first, then by id. No quality scoring applies: decision models are not measured by
        the evaluation harness, so the choice is deterministic and fully explained in the record."""
        t0 = time.monotonic()
        dec = Decision(config_hash=self.cfg.config_hash, registry_version=self.registry.version, endpoint="decisions", caller=recorded_caller(caller_id))
        dec.requested_model = str(body.get("model", ""))
        req = Requirements(role="decision", needs_vision=needs_vision)
        nq = len(body.get("questions") or {}) if isinstance(body.get("questions"), dict) else 0
        req.signals.append(f"decisions:{nq} question(s){' + images' if needs_vision else ''}")
        candidates: list[Deployment]
        if dec.requested_model == "auto":
            candidates = [d for d in self.registry.all() if d.role == "decision"]
            if not candidates:
                dec.outcome = "no_eligible"
                dec.reasons.append("no decision-model deployment is discovered (a model whose capabilities list 'decision')")
                dec.remedies.append("pull a decision model (e.g. Ollama nimble, clef or laya) and refresh discovery")
                dec.requirements = req.as_dict()
                dec.overhead_ms = (time.monotonic() - t0) * 1000
                self._record(dec)
                raise NoEligibleDeployment(dec)
        else:
            alias_name, explicit = self.resolve_model(dec.requested_model)
            if explicit is None:
                dec.outcome = "unknown_model"
                dec.reasons.append(
                    f"model {dec.requested_model!r} is not a known deployment"
                    + (" (chat aliases are not valid here; use 'auto' or a decision deployment id)" if alias_name else "")
                )
                dec.remedies.append("use 'auto' or the id of a discovered decision-model deployment (role decision)")
                dec.requirements = req.as_dict()
                dec.overhead_ms = (time.monotonic() - t0) * 1000
                raise NoEligibleDeployment(dec)
            candidates = [explicit]
            dec.explicit = True
        res = filter_deployments(candidates, req, self.cfg.security, feasibility=self.admission.feasibility)
        if needs_vision:
            keep = []
            for d in res.eligible:
                if d.cap("vision") == "supported":
                    keep.append(d)
                else:
                    dec.exclusions[d.id] = [f"request carries images; capability vision is {d.cap('vision')} for this decision model"]
                    dec.exclusion_remedies[d.id] = self._role_vision_remedies(d)
            res.eligible = keep
        dec.exclusions.update(res.blockers_summary())
        dec.exclusion_remedies.update({e.deployment_id: list(e.remedies) for e in res.exclusions})
        dec.remedies.extend(sorted({r for e in res.exclusions for r in e.remedies}))
        dec.requirements = req.as_dict()
        if not res.eligible:
            dec.outcome = "no_eligible"
            dec.reasons.append("no decision-model deployment satisfies all hard requirements")
            dec.overhead_ms = (time.monotonic() - t0) * 1000
            self._record(dec)
            raise NoEligibleDeployment(dec)
        res.eligible.sort(key=lambda d: (not d.loaded, d.id))
        chosen = res.eligible[0]
        dec.chosen = chosen.id
        dec.evidence = "explicit" if dec.explicit else "deterministic"
        dec.reasons.append(
            f"decision model {'requested explicitly' if dec.explicit else 'selected among ' + str(len(res.eligible)) + ' eligible decision deployment(s)'}; "
            f"{chosen.id} ({'resident' if chosen.loaded else 'not resident'})"
        )
        dec.overhead_ms = (time.monotonic() - t0) * 1000
        dec.outcome = "routed"
        return dec
