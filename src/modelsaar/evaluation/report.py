"""Reproducible Markdown and HTML evaluation reports (WO 2.9).

Both renderings come from one value-free model of the JSON report (:func:`report_sections`):

* **Deterministic rendering, not a run guarantee:** the renderers are pure functions of a fixed projection of the
  JSON report (no clock, no randomness, sorted or report-ordered rows), so the same projection gives the same bytes.
  Whether two runs give the same projection is an observation, not something this module enforces: auto's ranking
  includes a latency cost from the measured calibration p50, so run timing could still change auto's choices
  (:data:`AUTO_NOTE`). Left out of the projection, and listed in the report's own "Excluded from this report"
  section: the wall-clock timestamp (``generated_at``), machine-specific paths (the
  checkpoint and the task file; their SHA-256 hashes stay), the deployment fingerprints (they hash the serving
  endpoint, a per-run loopback port in simulated mode), every measured duration (latency percentiles, routing
  overhead), and every baseline chosen by a measured latency (:func:`policy_selection`). All of them stay in the
  JSON report (``--out``); the excluded policies and the latency figures also stay in the text report. Conditions are listed with their hashes.
* **Task ids and scores only:** per-task outcomes are ``1`` (correct), ``0`` (incorrect) or ``skipped``. No prompt,
  completion, expected value, scorer detail or error text is read from the records.
* **Self-contained HTML:** one document with an inline style sheet; no script, no external asset, no link.

The existing text report (:func:`modelsaar.evaluation.harness.render_report`) is unchanged.
"""

from __future__ import annotations

import html
from typing import Any

TITLE = "ModelSaar evaluation report"
LATENCY_NOTE = (
    "This report is rendered deterministically from the run's results, without values known to vary between runs; "
    "it is not a guarantee that every same-seed run gives the same report (see the Routing section on auto). Measured "
    "latencies, routing overhead and the baselines chosen by a measured latency (fixed-fast, rules, and fixed-strong "
    "or the strongest single model on a calibration tie) are left out (see Excluded from this report); they are in "
    "the JSON report (--out) and the text report."
)
AUTO = "auto (live routing)"
STRONGEST = "strongest single model (calibrated)"
FIXED_STRONG = "fixed-strong (calibrated)"
FIXED_FAST = "fixed-fast (calibrated)"
RULES = "rules (gold label, specialist tags)"
AUTO_NOTE = (
    "auto is included. Its per-task choices and outcomes were the same in a sample of seven same-seed (seed 7) "
    "simulated suite 2 runs measured when this report format was built (WO 2.9). Its ranking does include a latency "
    "cost from the measured calibration p50 (a quality-weighted score), so run timing could still change a choice; "
    "nothing here forces auto's choices, and such a run would give a different report."
)
# Conditions shown, in this order; anything else in ``conditions`` is left out of the report body.
CONDITION_KEYS = (
    "max_tokens",
    "temperature",
    "seed",
    "scorer_version",
    "checkpoint_format",
    "routing_config_hash",
    "simulated_config_sha256",
    "config_identity",
    "git_commit",
    "sandbox_backend",
    "tasks_suite",
    "tasks_file_sha256",
    "tasks_file_sha256_method",
    "tasks_run_sha256",
)

Table = tuple[list[str], list[list[str]]]
Section = tuple[str, list[str], list[Table]]  # heading, paragraphs, tables


def _num(v: Any, places: int = 3) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return f"{v:.{places}f}"
    return str(v)


def _ci(ci: Any) -> str:
    if not ci:
        return "n/a"
    return f"[{_num(ci[0])}, {_num(ci[1])}]"


def _outcome(rec: dict[str, Any] | None) -> str:
    if rec is None:
        return "-"
    if rec.get("skipped") or rec.get("ok") is None:
        return "skipped"
    return "1" if rec.get("ok") else "0"


def _unique_top(values: list[float | None]) -> bool:
    """True when the highest value is held by exactly one candidate (so no latency tie-break decided it)."""
    xs = sorted((v or 0.0 for v in values), reverse=True)
    return len(xs) == 1 or (len(xs) > 1 and xs[0] > xs[1])


def policy_selection(rep: dict[str, Any]) -> tuple[list[str], list[tuple[str, str]]]:
    """The policies the report shows, in the JSON report's order, and the excluded ones with the reason.

    The rule, conservative by design: a baseline is shown only when no measured latency can decide which
    deployment it uses.

    * fixed-fast is the deployment with the lowest measured calibration p50, so it can change between runs.
    * rules routes some categories to fixed-fast, so it inherits that.
    * fixed-strong (highest calibration success, ties by lower p50) and the strongest single model (highest
      pooled calibration success, ties by lower p95) are shown only when the top calibration success is held by
      one deployment; on a tie a latency decides them.
    * auto, random and the oracle are shown (see :data:`AUTO_NOTE` for auto)."""
    results = list((rep.get("results") or {}).keys())
    calib = rep.get("calibration") or {}
    excluded: list[tuple[str, str]] = []
    drop: set[str] = set()
    if FIXED_FAST in results:
        drop.add(FIXED_FAST)
        excluded.append((FIXED_FAST, "chosen by the lowest measured calibration p50 latency, which differs between runs"))
    if RULES in results:
        drop.add(RULES)
        excluded.append((RULES, "sends some categories to fixed-fast, which a measured latency chooses"))
    per = calib.get("per_deployment") or {}
    if FIXED_STRONG in results and not _unique_top([v.get("success") for v in per.values()]):
        drop.add(FIXED_STRONG)
        excluded.append((FIXED_STRONG, "the highest calibration success is tied, so the lower measured p50 decides it"))
    cands = (calib.get("strongest_single") or {}).get("candidates") or {}
    if STRONGEST in results and not _unique_top([c.get("pooled_success") for c in cands.values()]):
        drop.add(STRONGEST)
        excluded.append((STRONGEST, "the highest pooled calibration success is tied, so the lower measured p95 decides it"))
    return [n for n in results if n not in drop], excluded


def _policy_records(rep: dict[str, Any], shown: list[str]) -> dict[str, dict[str, dict[str, Any]]]:
    """Per shown policy with one record per task, the record of each test task, rebuilt from the run's records
    (only the outcome fields are read; no text)."""
    test = rep.get("_test_ids") or []
    by: dict[tuple[str, str], dict[str, Any]] = {(r["policy"], r["task"]): r for r in rep.get("records", [])}
    calib = rep.get("calibration") or {}
    strongest = (calib.get("strongest_single") or {}).get("chosen")
    picks = {
        AUTO: "auto",
        STRONGEST: f"test:{strongest}" if strongest else None,
        FIXED_STRONG: f"test:{calib.get('fixed_strong')}" if calib.get("fixed_strong") else None,
    }
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for name, policy in picks.items():
        if policy and name in shown:
            out[name] = {t: by[(policy, t)] for t in test if (policy, t) in by}
    return out


def report_sections(rep: dict[str, Any], tasks: list[dict[str, Any]] | None = None) -> list[Section]:
    """The report as sections of paragraphs and tables: numbers, hashes, ids, labels and policy names only."""
    sections: list[Section] = []
    cond = rep.get("conditions") or {}
    mode = rep.get("mode", "unknown")
    intro = [f"Mode: {mode}."]
    if mode == "simulated":
        intro.append("SIMULATED: fake backends with scripted correctness; this checks the harness and routing mechanics, not model quality.")
    intro.append(LATENCY_NOTE)
    sections.append((TITLE, intro, []))
    if rep.get("error"):
        sections.append(("Error", [str(rep["error"])], []))
        return sections
    shown, excluded = policy_selection(rep)

    rows = [[k, _num(cond.get(k), 3) if not isinstance(cond.get(k), str) else cond[k]] for k in CONDITION_KEYS if k in cond]
    files = cond.get("tasks_files_sha256") or {}
    rows += [[f"task file {name}", sha] for name, sha in sorted(files.items())]
    sections.append(("Conditions", [], [(["condition", "value"], rows)]))

    deps = [[d["id"], str(d.get("family")), str(d.get("parameter_size")), str(d.get("quantization")), _num(d.get("context_length"))]
            for d in rep.get("deployments", [])]  # fmt: skip
    sections.append(("Deployments", [], [(["deployment", "family", "parameters", "quantization", "context"], deps)]))

    calib = rep.get("calibration") or {}
    sel = calib.get("strongest_single") or {}
    paras = [f"Calibration (split calib, {rep.get('n_calib')} tasks; test split {rep.get('n_test')} tasks)."]
    if STRONGEST in shown:
        paras.append(f"Strongest single model: {sel.get('chosen')}. Rule: {sel.get('rule')}.")
    if FIXED_STRONG in shown:
        paras.append(f"fixed-strong: {calib.get('fixed_strong')} (highest calibration success).")
    cand = [[d, _num(c.get("pooled_success")), _num(c.get("successes")), _num(c.get("n_scored"))] for d, c in (sel.get("candidates") or {}).items()]
    sections.append(("Calibration", paras, [(["deployment", "pooled success", "successes", "scored"], cand)]))

    res = [[name, _num(s.get("success")), _ci(s.get("ci95")), _num(s.get("n_scored")), _num(s.get("skipped")),
            _num(s.get("completion_rate")), _num(s.get("capability_violations"))]
           for name, s in (rep.get("results") or {}).items() if name in shown]  # fmt: skip
    sections.append(("Results (test split)", ["Success over scored tasks with a 95% Wilson interval."],
                     [(["policy", "success", "95% CI", "scored", "skipped", "completion", "violations"], res)]))  # fmt: skip

    st = rep.get("statistics") or {}
    if st:
        m = st.get("method") or {}
        paras = [f"Percentile bootstrap, {m.get('resamples')} resamples, seed {m.get('seed')}, confidence {m.get('confidence')}; "
                 "pooled over strata weighted by their share of scored tasks; violation rate with a Wilson interval."]  # fmt: skip
        pooled = []
        strata_rows = []
        for name, ps in (st.get("policies") or {}).items():
            if name not in shown:
                continue
            p, cv = ps["pooled"], ps["capability_violations"]
            weights = ", ".join(f"{k}={_num(v, 4)}" for k, v in p["weights"].items())
            pooled.append([name, _num(p["success"]), _ci(p["ci95"]), _num(p["n_scored"]), weights, _num(cv["rate"]), _ci(cv["ci95"])])
            for stratum, s in ps["per_stratum"].items():
                strata_rows.append([name, stratum, _num(s["success"]), _ci(s["ci95"]), _num(s["n_scored"]), _num(s["skipped"])])
        sections.append(("Statistics", paras, [
            (["policy", "pooled success", "bootstrap CI", "scored", "stratum weights", "violation rate", "violation CI"], pooled),
            (["policy", "stratum", "success", "bootstrap CI", "scored", "skipped"], strata_rows),
        ]))  # fmt: skip

    bc = rep.get("baseline_comparison") or {}
    if bc:
        tu = bc.get("tuning") or {}
        base = bc.get("baselines") or {}
        shown_bases = [b for b in base if f"{b} (calibrated)" in shown]
        paras = [
            f"Baselines chosen on the {bc.get('selected_on')} split, compared on the {bc.get('compared_on')} split: "
            + (", ".join(f"{b} {base[b]}" for b in shown_bases) or "none shown") + ".",
            "Paired bootstrap of auto minus baseline success; a difference is called only when the 95% CI excludes 0.",
            f"Routing weights tuned on the test split: {'yes' if tu.get('routing_weights_tuned_on_test') else 'no'}. "
            f"Config hash before the test split {tu.get('routing_config_hash_before_test')}, after {tu.get('routing_config_hash_after_test')}; "
            f"unchanged: {_num(tu.get('config_unchanged_during_test'))}. Hash method: {tu.get('config_hash_method')}. "
            f"Identity: {tu.get('config_identity')}.",
        ]
        rows = []
        for name, comp in (bc.get("comparisons") or {}).items():
            if not any(name == f"auto vs {b}" for b in shown_bases):
                continue
            p = comp["pooled"]
            rows.append([name, "pooled", _num(p["difference"]), _ci(p["ci95"]), _num(p["n_paired"]), _num(p["excluded"]), p["label"]])
            for stratum, c in comp["per_stratum"].items():
                rows.append([name, stratum, _num(c["difference"]), _ci(c["ci95"]), _num(c["n_paired"]), _num(c["excluded"]), c["label"]])
        sections.append(("Baseline comparison", paras, [(["comparison", "stratum", "difference", "95% CI", "paired", "excluded", "reading"], rows)]))

    ro = rep.get("research_outcomes") or {}
    if ro:
        rows = []
        for name, groups in ro.items():
            if name not in shown:
                continue
            for group, g in groups.items():
                rate = g.get("false_abstention_rate", g.get("correct_abstention_rate"))
                rows.append([name, group, _num(g["tasks"]), _num(g["scored"]), _num(g["correct"]), _num(g["accuracy"]), _ci(g["ci95"]),
                             _num(g["abstained"]), _num(g["abstention_records"]), _num(rate)])  # fmt: skip
        sections.append(("Research outcomes", ["Abstention rate: false abstentions for answerable tasks, correct abstentions for unanswerable ones."],
                         [(["policy", "group", "tasks", "scored", "correct", "accuracy", "95% CI", "abstained", "with flag", "abstention rate"], rows)]))  # fmt: skip

    r = rep.get("routing") or {}
    if AUTO in shown:
        choices: dict[str, int] = {}
        for dep in (r.get("choices") or {}).values():
            key = "none (no deployment chosen)" if dep is None else str(dep)
            choices[key] = choices.get(key, 0) + 1
        sections.append(("Routing", [AUTO_NOTE, f"Task-label accuracy of auto: {_num(r.get('task_label_accuracy'))}.",
                                     "Routing mistakes (auto failed, the oracle succeeded): " + (", ".join(r.get("routing_mistakes") or []) or "none") + "."],
                         [(["deployment", "test tasks routed by auto"], [[d, _num(n)] for d, n in sorted(choices.items())])] if choices else []))  # fmt: skip

    per = _policy_records(rep, shown)
    test_ids = rep.get("_test_ids") or []
    strata = {t["id"]: str(t.get("stratum") or "legacy") for t in (tasks or [])}
    names = list(per)
    rows = [[tid, strata.get(tid, "")] + [_outcome(per[n].get(tid)) for n in names] for tid in test_ids]
    sections.append(("Per-task scores (test split)", ["1 = correct, 0 = incorrect, skipped = not scored (outside every denominator)."],
                     [(["task", "stratum", *names], rows)]))  # fmt: skip

    gone = [[name, why] for name, why in excluded]
    gone += [
        ["generated_at", "wall-clock time of the run"],
        ["p50 and p95 latency, routing overhead", "measured durations that differ between runs"],
        ["checkpoint and task file paths", "machine-specific; the task files are identified by their SHA-256 above"],
        ["deployment fingerprints", "they hash the serving endpoint, which in simulated mode is a loopback port chosen per run; "
                                    "the simulated config SHA-256 above identifies the config with that port normalised"],
    ]
    sections.append(("Excluded from this report", [
        "Left out because they are known to vary between runs or machines. Each is in the JSON report (--out); "
        "the excluded policies and the latency figures are also in the text report.",
    ], [(["item", "why"], gone)]))  # fmt: skip
    return sections


def _prepare(rep: dict[str, Any], tasks: list[dict[str, Any]] | None) -> dict[str, Any]:
    test_ids = [t["id"] for t in (tasks or []) if t.get("split") == "test"]
    if not test_ids:
        seen: list[str] = []
        for r in rep.get("records", []):
            if r.get("policy") == "auto" and r["task"] not in seen:
                seen.append(r["task"])
        test_ids = seen
    return {**rep, "_test_ids": test_ids}


def _md_cell(v: str) -> str:
    return v.replace("|", "\\|").replace("\n", " ")


def render_markdown(rep: dict[str, Any], tasks: list[dict[str, Any]] | None = None) -> str:
    out: list[str] = []
    for i, (heading, paras, tables) in enumerate(report_sections(_prepare(rep, tasks), tasks)):
        out.append(("# " if i == 0 else "## ") + heading)
        out.append("")
        for p in paras:
            out.append(p)
            out.append("")
        for header, rows in tables:
            out.append("| " + " | ".join(_md_cell(h) for h in header) + " |")
            out.append("|" + "|".join("---" for _ in header) + "|")
            for row in rows:
                out.append("| " + " | ".join(_md_cell(c) for c in row) + " |")
            out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem;color:#1b1b1b;max-width:80rem}"
    "table{border-collapse:collapse;margin:0 0 1.5rem}th,td{border:1px solid #c8c8c8;padding:.25rem .5rem;text-align:left}"
    "th{background:#f0f0f0}h1{font-size:1.5rem}h2{font-size:1.2rem;margin-top:2rem}"
)


def render_html(rep: dict[str, Any], tasks: list[dict[str, Any]] | None = None) -> str:
    e = html.escape
    body: list[str] = []
    for i, (heading, paras, tables) in enumerate(report_sections(_prepare(rep, tasks), tasks)):
        body.append(f"<h{1 if i == 0 else 2}>{e(heading)}</h{1 if i == 0 else 2}>")
        body += [f"<p>{e(p)}</p>" for p in paras]
        for header, rows in tables:
            head = "".join(f'<th scope="col">{e(h)}</th>' for h in header)
            rows_html = "".join("<tr>" + "".join(f"<td>{e(c)}</td>" for c in row) + "</tr>" for row in rows)
            body.append(f"<table><thead><tr>{head}</tr></thead><tbody>{rows_html}</tbody></table>")
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="en"><head><meta charset="utf-8"><title>{e(TITLE)}</title><style>{STYLE}</style></head>\n'
        "<body>\n" + "\n".join(body) + "\n</body></html>\n"
    )
