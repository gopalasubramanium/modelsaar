"""What routing knows about quality on this installation, and where it is still guessing
(``modelsaar measurements``).

Routing prefers a harness measurement for the request's task, then a measurement for another task, then
the catalogue prior (a hypothesis), then a parameter-count heuristic (``routing/scoring.quality_estimate``).
This report shows, per generative deployment and per task label, which of those applies right now, with the
sample count and the conditions the number was taken under — so a single calibration sample is not read as
a result, and an unmeasured task is not read as measured. It reads the registry and the state DB only; it
runs no inference.
"""

from __future__ import annotations

import time
from typing import Any

from ..config import RoutingConfig
from ..registry import Deployment
from ..routing.requirements import TASKS
from ..routing.research import RESEARCH
from ..routing.scoring import research_evidence

# Below this many scored samples a success rate says very little (the 95 % interval of 1/1 is 0.21..1.0).
THIN_SAMPLES = 5


def _cell(dep: Deployment, task: str, routing: RoutingConfig) -> dict[str, Any]:
    m = dep.measurements.get(task)
    if task == RESEARCH:
        # Only imported search-execution / citation-accuracy counts are evidence for this label
        # (`modelsaar research check` shows the components); nothing else stands in for them.
        ev = research_evidence(dep, routing)
        if ev.usable:
            return {
                "evidence": "measured", "quality": round(float(ev.quality), 3), "samples": ev.counts.trials, "thin": False,  # type: ignore[arg-type,union-attr]
                "age_days": ev.age_days, "split": None, "dataset": (m.conditions or {}).get("protocol", {}).get("dataset") if m else None,
            }  # fmt: skip
        if task in dep.quality_prior or "general" in dep.quality_prior:
            q = dep.quality_prior.get(task, dep.quality_prior.get("general"))
            return {"evidence": "prior", "quality": round(float(q), 3), "samples": 0, "thin": True, "provenance": dep.quality_prior_provenance, "research_status": ev.status}  # type: ignore[arg-type]
        return {"evidence": "heuristic", "quality": None, "samples": 0, "thin": True, "research_status": ev.status}
    if m and m.quality is not None and m.samples > 0:
        learned = str(m.source).startswith("learned")
        return {
            "evidence": "learned" if learned else "measured",
            "quality": round(float(m.quality), 3),
            "samples": int(m.samples),
            "thin": int(m.samples) < THIN_SAMPLES,
            "age_days": round((time.time() - m.measured_at) / 86400, 1) if m.measured_at else None,
            "split": (m.conditions or {}).get("split"),
            "dataset": (m.conditions or {}).get("dataset") or (m.conditions or {}).get("dataset_revision"),
        }
    others = [x for x in dep.measurements.values() if x.quality is not None and x.samples > 0 and not str(x.source).startswith("learned") and x.task != RESEARCH]
    if others:
        return {"evidence": "other-task", "quality": round(sum(float(x.quality) for x in others) / len(others), 3), "samples": 0, "thin": True}  # type: ignore[arg-type]
    if task in dep.quality_prior or "general" in dep.quality_prior:
        q = dep.quality_prior.get(task, dep.quality_prior.get("general"))
        return {"evidence": "prior", "quality": round(float(q), 3), "samples": 0, "thin": True, "provenance": dep.quality_prior_provenance}  # type: ignore[arg-type]
    return {"evidence": "heuristic", "quality": None, "samples": 0, "thin": True}


def coverage(deployments: list[Deployment], routing: RoutingConfig | None = None) -> dict[str, Any]:
    """Per deployment x task evidence, plus totals. Only enabled generative deployments are listed."""
    routing = routing or RoutingConfig()
    rows: dict[str, dict[str, Any]] = {}
    totals = {"cells": 0, "measured": 0, "measured_thin": 0, "learned": 0, "other_task": 0, "prior": 0, "heuristic": 0}
    for d in sorted(deployments, key=lambda x: x.id):
        if d.role != "generative" or not d.enabled:
            continue
        cells = {t: _cell(d, t, routing) for t in TASKS}
        rows[d.id] = {"fingerprint": d.fingerprint, "healthy": d.healthy, "tasks": cells}
        for c in cells.values():
            totals["cells"] += 1
            totals[c["evidence"].replace("-", "_")] += 1
            if c["evidence"] == "measured" and c["thin"]:
                totals["measured_thin"] += 1
    return {"tasks": list(TASKS), "deployments": rows, "totals": totals, "thin_below": THIN_SAMPLES}


def format_coverage(rep: dict[str, Any]) -> str:
    t = rep["totals"]
    lines = [
        "Quality evidence used by routing (per deployment and task label). Nothing here runs a model.",
        f"measured {t['measured']}/{t['cells']} cells ({t['measured_thin']} of them on fewer than {rep['thin_below']} samples), "
        f"learned {t['learned']}, other-task {t['other_task']}, prior {t['prior']}, heuristic {t['heuristic']}",
        "",
    ]
    mark = {"measured": "M", "learned": "L", "other-task": "o", "prior": "p", "heuristic": "-"}
    short = [x[:6] for x in rep["tasks"]]
    lines.append(f"{'deployment':42s} " + " ".join(f"{s:>9s}" for s in short))
    for did, row in rep["deployments"].items():
        cells = []
        for task in rep["tasks"]:
            c = row["tasks"][task]
            if c["evidence"] in ("measured", "learned"):
                cells.append(f"{mark[c['evidence']]}{c['quality']:.2f}/{c['samples']}{'!' if c['thin'] else ''}")
            elif c["quality"] is not None:
                cells.append(f"{mark[c['evidence']]}{c['quality']:.2f}")
            else:
                cells.append(mark[c["evidence"]])
        lines.append(f"{did[:42]:42s} " + " ".join(f"{x:>9s}" for x in cells))
    lines += [
        "",
        f"M = harness measurement (quality/samples; ! = fewer than {rep['thin_below']} samples: too few to rank models)",
        "L = learned from recorded outcomes (opt-in)   o = only another task was measured   p = catalogue prior (a hypothesis)   - = size heuristic",
        "To measure: `modelsaar sandbox check` (so coding tasks are scored), then",
        "`modelsaar eval --mode live --save-measurements` with your own task file for the labels you route.",
        "resear(ch) is measured differently: counts from your own web-research trials, `modelsaar research import` / `check`.",
    ]
    return "\n".join(lines)
