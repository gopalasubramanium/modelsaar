"""Opt-in adaptive learning from outcomes — versioned, holdout-gated, local, reversible.

Off by default (``learning.enabled: false``): nothing is recorded and ranking is unchanged. When enabled,
the gateway keeps **outcome metadata only** — request id, deployment id and fingerprint, task label, one
boolean, a source tag, a timestamp — in its own state database. No prompt, answer, tool argument or
caller identity is stored, and nothing is ever sent anywhere.

What counts as an outcome:

* ``feedback`` — an explicit verdict from the client (``POST /v1/feedback``) for a request it made.
* ``structural_failure`` — the gateway observed a reliability failure (bad envelope, truncated or failed
  stream, timeout). A successful HTTP response is **not** recorded as a success: completing a response
  is not task success.

Outcomes never change routing by themselves. An administrator *builds* a policy version (a snapshot of
per-(deployment, task) success estimates from the training split), which is scored on a holdout split
against what the router uses today; only a version that predicts the holdout outcomes better can be
*activated*, and ``rollback`` returns to the simpler router at once. Estimates are bound to the deployment
fingerprint, so a changed model invalidates them. There is no exploration: the gateway never sends a
request to a deployment in order to learn about it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import TYPE_CHECKING, Any

from .config import LearningConfig
from .registry import Deployment, Measurement
from .store import Store

if TYPE_CHECKING:
    from .routing.router import Router

_SCHEMA = """
CREATE TABLE IF NOT EXISTS outcomes (
  request_id TEXT PRIMARY KEY, deployment_id TEXT NOT NULL, fingerprint TEXT NOT NULL, task TEXT NOT NULL,
  success INTEGER NOT NULL, source TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS learned_policies (
  version INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, status TEXT NOT NULL,
  report TEXT NOT NULL, cells TEXT NOT NULL);
"""
STRUCTURAL_FAILURES = frozenset(
    {"upstream_bad_response", "stream_truncated_after_commit", "stream_invalid_after_commit", "stream_failed_after_commit", "stream_timeout_after_commit"}
)
_PRIOR_STRENGTH = 4.0


class LearningError(Exception):
    def __init__(self, message: str, status: int = 409, code: str = "learning_refused") -> None:
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def feedback_binding(caller: str, request_id: str) -> str:
    """A caller proof scoped to a single decision, so stored proofs cannot link different requests."""
    return hmac.new(caller.encode(), request_id.encode(), hashlib.sha256).hexdigest()


def _holdout(request_id: str, fraction: float) -> bool:
    return int(hashlib.sha256(request_id.encode()).hexdigest()[:8], 16) % 10_000 < fraction * 10_000


class Learning:
    def __init__(self, store: Store | None, cfg: LearningConfig) -> None:
        self.store, self.cfg = store, cfg
        self._active: tuple[int, dict[str, Any]] | None = None
        if store is not None:
            with store._lock:
                store._conn.executescript(_SCHEMA)
                store._conn.commit()
            self._load_active()

    # ------------------------------------------------------------------ storage helpers
    def _q(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self.store._lock:  # type: ignore[union-attr]
            cur = self.store._conn.execute(sql, args)  # type: ignore[union-attr]
            rows = cur.fetchall()
            self.store._conn.commit()  # type: ignore[union-attr]
            return rows

    def _load_active(self) -> None:
        rows = self._q("SELECT version, cells FROM learned_policies WHERE status='active' ORDER BY version DESC LIMIT 1")
        self._active = (rows[0][0], json.loads(rows[0][1])) if rows else None

    def _need(self) -> None:
        if self.store is None:
            raise LearningError("learning needs the state database (server.state_db)", 409, "learning_unavailable")
        if not self.cfg.enabled:
            raise LearningError("learning is disabled (learning.enabled: false); nothing is recorded and no policy can be built", 409, "learning_disabled")

    # ------------------------------------------------------------------ recording
    def record(self, request_id: str, deployment_id: str, fingerprint: str, task: str, success: bool, source: str) -> None:
        if self.store is None or not self.cfg.enabled:
            return
        now = time.time()
        self._q(
            "INSERT OR REPLACE INTO outcomes VALUES (?,?,?,?,?,?,?)",
            (request_id, deployment_id, fingerprint, task or "conversation", 1 if success else 0, source, now),
        )
        self._q("DELETE FROM outcomes WHERE created_at < ?", (now - self.cfg.retention_days * 86400,))

    def feedback(self, router: Router, request_id: str, success: bool, caller: str) -> dict[str, Any]:
        self._need()
        dec = self.store.get_decision(request_id)  # type: ignore[union-attr]
        if (
            not dec or dec.get("endpoint") not in ("chat", "responses", "messages") or dec.get("outcome") != "ok"
            or not dec.get("chosen") or not dec.get("served_fingerprint")
            or not hmac.compare_digest(dec.get("feedback_binding", ""), feedback_binding(caller, request_id))
        ):
            raise LearningError(
                f"request {request_id!r} is not a completed chat request in the decision log (retention {router.cfg.observability.retention_days} days); "
                "feedback is accepted only for requests the gateway answered",
                404,
                "unknown_request",
            )
        task = str((dec.get("requirements") or {}).get("primary_task") or "conversation")
        self.record(request_id, dec["chosen"], dec["served_fingerprint"], task, success, "feedback")
        return {"recorded": True, "request_id": request_id, "deployment": dec["chosen"], "task": task, "success": bool(success)}

    # ------------------------------------------------------------------ policies
    def build(self, router: Router) -> dict[str, Any]:
        """Snapshot per-(deployment, task) success estimates from the training split and score them on the
        holdout split against the router's current estimate (Brier score; lower is better)."""
        self._need()
        from .routing.scoring import quality_estimate

        fps = {d.id: d for d in router.registry.all()}
        rows = [r for r in self._q("SELECT request_id, deployment_id, fingerprint, task, success FROM outcomes") if r[1] in fps and fps[r[1]].fingerprint == r[2]]
        train = [r for r in rows if not _holdout(r[0], self.cfg.holdout_fraction)]
        hold = [r for r in rows if _holdout(r[0], self.cfg.holdout_fraction)]

        def baseline(dep_id: str, task: str) -> float:
            d = fps[dep_id]
            kept = d.measurements
            d.measurements = {k: v for k, v in kept.items() if not str(v.source).startswith("learned")}
            try:
                return float(quality_estimate(d, task, router.cfg.routing)[0])
            finally:
                d.measurements = kept

        agg: dict[tuple[str, str], list[int]] = {}
        for _, dep_id, _, task, ok in train:
            n = agg.setdefault((dep_id, task), [0, 0])
            n[0] += 1
            n[1] += ok
        cells = []
        for (dep_id, task), (n, s) in sorted(agg.items()):
            if n < self.cfg.min_samples:
                continue
            prior = baseline(dep_id, task)
            cells.append({"deployment": dep_id, "fingerprint": fps[dep_id].fingerprint, "task": task, "samples": n, "successes": s, "estimate": round((s + prior * _PRIOR_STRENGTH) / (n + _PRIOR_STRENGTH), 4), "baseline": round(prior, 4)})
        est = {(c["deployment"], c["task"]): c for c in cells}
        scored = [(est[(r[1], r[3])], r[4]) for r in hold if (r[1], r[3]) in est]
        report: dict[str, Any] = {
            "outcomes_usable": len(rows), "train": len(train), "holdout": len(hold), "holdout_scored": len(scored), "cells": len(cells),
            "min_samples": self.cfg.min_samples, "holdout_fraction": self.cfg.holdout_fraction,
            "sources": dict(self._q("SELECT source, COUNT(*) FROM outcomes GROUP BY source")),
        }  # fmt: skip
        if not cells:
            report["verdict"] = "insufficient_data"
        elif len(scored) < self.cfg.min_holdout:
            report["verdict"] = "insufficient_holdout"
        else:
            bl = sum((c["estimate"] - y) ** 2 for c, y in scored) / len(scored)
            bb = sum((c["baseline"] - y) ** 2 for c, y in scored) / len(scored)
            report.update(brier_learned=round(bl, 4), brier_baseline=round(bb, 4), verdict="better" if bl < bb - self.cfg.min_improvement else "not_better")
        self._q("INSERT INTO learned_policies (created_at, status, report, cells) VALUES (?,?,?,?)", (time.time(), "built", json.dumps(report), json.dumps(cells)))
        version = self._q("SELECT MAX(version) FROM learned_policies")[0][0]
        return {"version": version, "status": "built", "report": report, "cells": cells}

    def activate(self, version: int) -> dict[str, Any]:
        self._need()
        rows = self._q("SELECT status, report FROM learned_policies WHERE version=?", (version,))
        if not rows:
            raise LearningError(f"policy version {version} does not exist", 404, "unknown_policy")
        report = json.loads(rows[0][1])
        if report.get("verdict") != "better":
            raise LearningError(
                f"policy v{version} did not beat the current estimates on the holdout split (verdict: {report.get('verdict')}); "
                "the simpler router stays. There is no override",
                409,
                "holdout_not_passed",
            )
        self._q("UPDATE learned_policies SET status='superseded' WHERE status='active'")
        self._q("UPDATE learned_policies SET status='active' WHERE version=?", (version,))
        self._load_active()
        return {"active": version, "report": report}

    def rollback(self) -> dict[str, Any]:
        if self.store is None:
            raise LearningError("learning needs the state database", 409, "learning_unavailable")
        was = self._active[0] if self._active else None
        self._q("UPDATE learned_policies SET status='rolled_back' WHERE status='active'")
        self._active = None
        return {"rolled_back": was, "active": None}

    def purge(self) -> dict[str, Any]:
        if self.store is None:
            raise LearningError("learning needs the state database", 409, "learning_unavailable")
        n = self._q("SELECT COUNT(*) FROM outcomes")[0][0]
        self._q("DELETE FROM outcomes")
        self._q("DELETE FROM learned_policies")
        self._active = None
        return {"outcomes_deleted": n, "policies_deleted": True, "active": None}

    def status(self) -> dict[str, Any]:
        out: dict[str, Any] = {"enabled": self.cfg.enabled, "active_version": self._active[0] if self._active else None}
        if self.store is not None:
            out["outcomes"] = dict(self._q("SELECT source, COUNT(*) FROM outcomes GROUP BY source"))
            out["policies"] = [{"version": v, "status": s, "created_at": c, "report": json.loads(r)} for v, s, c, r in self._q("SELECT version, status, created_at, report FROM learned_policies ORDER BY version DESC LIMIT 20")]
        return out

    # ------------------------------------------------------------------ use in ranking
    def apply(self, dep: Deployment) -> None:
        """Attach the active policy's estimates to a deployment as labelled evidence (``learned:v<N>``).
        A harness measurement for the same task always wins; a different fingerprint never matches."""
        if not self._active or not self.cfg.enabled:
            return
        version, cells = self._active
        for c in cells:
            if c["deployment"] != dep.id or c["fingerprint"] != dep.fingerprint:
                continue
            cur = dep.measurements.get(c["task"])
            if cur is not None and cur.quality is not None and cur.samples > 0 and not str(cur.source).startswith("learned"):
                continue
            dep.measurements[c["task"]] = Measurement(
                task=c["task"], quality=c["estimate"], samples=c["samples"], source=f"learned:v{version}",
                p50_ms=cur.p50_ms if cur else None, p95_ms=cur.p95_ms if cur else None, ttft_ms=cur.ttft_ms if cur else None, load_ms=cur.load_ms if cur else None,
                conditions={"basis": "passive outcomes (client feedback + structural failures)", "policy_version": version},
            )  # fmt: skip
