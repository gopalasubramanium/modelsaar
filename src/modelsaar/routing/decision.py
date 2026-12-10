"""Concise, inspectable routing decision records (metadata only, never prompts)."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from ..security import current_audit_caller_hash


@dataclass
class Decision:
    request_id: str = field(default_factory=lambda: "req_" + uuid.uuid4().hex[:16])
    created_at: float = field(default_factory=time.time)
    config_hash: str = ""
    registry_version: int = 0
    requested_model: str = ""
    alias: str | None = None
    explicit: bool = False
    profile: str = "quality"
    requirements: dict[str, Any] = field(default_factory=dict)
    exclusions: dict[str, list[str]] = field(default_factory=dict)
    remedies: list[str] = field(default_factory=list)
    candidates: list[dict[str, Any]] = field(default_factory=list)
    chosen: str | None = None
    served_fingerprint: str = ""
    feedback_binding: str = ""
    # "loopback-trusted" for a request served without an API key under security.trust_loopback (WO 1.9);
    # empty, and absent from the record, for a keyed request and in records written before this field existed.
    caller: str = ""
    # Audit pseudonym of a keyed caller (WO 5.2; security.audit_caller_hash), taken from the request's
    # authentication when the decision is created. Empty, and absent from the record, for a loopback-trusted or
    # unauthenticated request and in records written before WO 5.2 (never back-filled).
    caller_hash: str = field(default_factory=current_audit_caller_hash)
    evidence: str = ""
    classifier: dict[str, Any] = field(default_factory=dict)
    affinity: dict[str, Any] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    overhead_ms: float = 0.0
    outcome: str = "pending"  # pending | ok | upstream_error | no_eligible | admission_rejected | ...
    outcome_detail: str = ""
    failover: list[dict[str, Any]] = field(default_factory=list)
    # Pre-commit failover is only allowed when nothing ties the request to one deployment
    # (no tool round trip, no reasoning continuation, no pinned session).
    failover_allowed: bool = True
    failover_note: str = ""
    # What ties the request to one deployment, when something does: "tool_round_trip", "continuation" or
    # "session". Empty when nothing does, and in records written before this field existed.
    pin_reason: str = ""
    # Policy context for explanations, metadata only (recorded since WO 1.6; absent from older records):
    # the locality mode in force; the remedies of each excluded deployment, verbatim, from the eligibility
    # filter or from the route that built the blocker by hand (embedding contract members, dimensions and
    # identity; images on guardrail, OCR and decision routes). Every excluded deployment has a key; an
    # empty list means its exclusion has no deployment-specific remedy, not that none was recorded.
    # ``remedies`` above stays the de-duplicated list the 422 body carries. And, for every deployment
    # named in ``candidates`` or ``exclusions``, its locality and the value and evidence kind of each
    # capability the request required (``routing.eligibility.required_capabilities``).
    locality_mode: str = ""
    exclusion_remedies: dict[str, list[str]] = field(default_factory=dict)
    deployment_facts: dict[str, dict[str, Any]] = field(default_factory=dict)
    translation_notes: list[str] = field(default_factory=list)
    requirements_note: str = ""
    # Client-compatibility fields the gateway consumed (session_id, cache_prompt) and what became of them.
    compat: dict[str, str] = field(default_factory=dict)
    stream: bool = False
    endpoint: str = "chat"
    # Cascade plan and trace (aliases.<name>.cascade): {"stages": [...], "trace": [{deployment, accepted, reason}]}
    # or {"not_applied": reason}. Empty when the alias has no cascade.
    cascade: dict[str, Any] = field(default_factory=dict)
    # Replica scheduling across hosts (routing.replica_scheduling): {"replicas": [ids by occupancy], "occupancy": {...}}.
    scheduling: dict[str, Any] = field(default_factory=dict)
    # Deployments unloaded to make room for this request (opt-in lifecycle.auto_evict). Empty otherwise.
    evictions: list[str] = field(default_factory=list)
    # Latency- and load-aware selection (routing.load): the mode, the ranking's own first choice, the
    # candidates of comparable quality with their estimates, whether the request was moved and why.
    load: dict[str, Any] = field(default_factory=dict)
    # The time budget in force (alias and/or request) and what it did. Empty when there is none.
    budget: dict[str, Any] = field(default_factory=dict)
    # What actually happened: admission wait and service time of the dispatch that answered.
    timing: dict[str, Any] = field(default_factory=dict)
    # For a request with the research label: the intent found in the current user message, the policy in
    # force, and what the ranking rested on (each candidate's own evidence is in candidates[].research).
    research: dict[str, Any] = field(default_factory=dict)
    # Structural facts about the answer that was returned (server._response_meta): how it ended and how
    # many structured tool calls it contains. Metadata only. Empty when nothing was answered, and for
    # records written before this field existed.
    response: dict[str, Any] = field(default_factory=dict)
    # Set only by a dry run (Router.route_chat(dry=True)): nothing was dispatched or recorded, and which
    # steps of a live request were skipped because they would send request content somewhere.
    dry_run: dict[str, Any] = field(default_factory=dict)
    # security.locality_mode: local_first_burst only (ADR-002 section 6; WO 4.3). The keys `escalated_to_cloud`,
    # `escalation_reason`, `local_classification` (per local candidate: class H/B/O/Q with its blockers or budget
    # numbers) and `cloud` (per cloud candidate: provider, host, price entry, blockers). Metadata only, no
    # prompt or completion text. Empty, and absent from the record, in every other mode.
    burst: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "created_at": self.created_at,
            "config_hash": self.config_hash,
            "registry_version": self.registry_version,
            "endpoint": self.endpoint,
            "requested_model": self.requested_model,
            "alias": self.alias,
            "explicit": self.explicit,
            "profile": self.profile,
            "stream": self.stream,
            "requirements": self.requirements,
            "exclusions": self.exclusions,
            "remedies": self.remedies,
            "candidates": self.candidates,
            "chosen": self.chosen,
            **({"served_fingerprint": self.served_fingerprint, "feedback_binding": self.feedback_binding} if self.feedback_binding else {}),
            **({"caller": self.caller} if self.caller else {}),
            **({"caller_hash": self.caller_hash} if self.caller_hash else {}),
            "evidence": self.evidence,
            "classifier": self.classifier,
            "affinity": self.affinity,
            "reasons": self.reasons,
            "overhead_ms": round(self.overhead_ms, 2),
            "outcome": self.outcome,
            "outcome_detail": self.outcome_detail,
            "failover": self.failover,
            "failover_allowed": self.failover_allowed,
            "failover_note": self.failover_note,
            "pin_reason": self.pin_reason,
            "locality_mode": self.locality_mode,
            "exclusion_remedies": self.exclusion_remedies,
            "deployment_facts": self.deployment_facts,
            "translation_notes": self.translation_notes,
            "requirements_note": self.requirements_note,
            "compat": self.compat,
            "cascade": self.cascade,
            "scheduling": self.scheduling,
            "evictions": self.evictions,
            "load": self.load,
            "budget": self.budget,
            "timing": self.timing,
            **({"research": self.research} if self.research else {}),
            **({"response": self.response} if self.response else {}),
            **({"dry_run": self.dry_run} if self.dry_run else {}),
            **self.burst,
        }

    def summary_line(self) -> str:
        return f"{self.request_id} {self.requested_model} -> {self.chosen or 'NONE'} ({self.evidence}; {self.overhead_ms:.1f}ms)"
