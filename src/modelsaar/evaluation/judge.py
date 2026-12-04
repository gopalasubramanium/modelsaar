"""Optional LLM-judge pass — separate from the evaluation harness, never merged into its scores.

``modelsaar judge`` asks one local deployment (the *judge*) to grade other deployments' answers on tasks
the deterministic scorers cannot grade beyond "non-empty" (conversation, free-form writing), and reports:

* **identity** of the judge: deployment id, fingerprint, model, quantization, runtime and version, and the
  rubric revision (``JUDGE_REVISION``);
* **bias disclosures**: whether the judge also graded its own answers (self-preference), plus the
  standing caveats (verbosity/style preference, sensitivity to rubric wording, no access to ground truth);
* **cost**: judge calls, tokens and wall time — the judge is inference like any other;
* **the judge's own reliability on this task set**: its agreement with the deterministic scorers on tasks
  that *do* have executable/exact scoring. Below ``MIN_AGREEMENT`` the report says the verdicts should
  not be used.

The harness (`harness.py`, `scoring.py`) is not modified and its reports never contain judge verdicts.
The judge is addressed by its explicit deployment id, never through ``auto``; it sees the task prompt and
the candidate's answer, which stay on the hosts the operator already allowed for those deployments.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import httpx

from .harness import MAX_TOKENS, _request_body, _wilson, dataset_revision, load_tasks
from .scoring import SCORER_VERSION, score

JUDGE_REVISION = "2026.12.05-1"
MIN_AGREEMENT = 0.8
RUBRIC_TYPES = frozenset({"nonempty"})  # tasks whose deterministic scorer says nothing about quality
_VERDICT = re.compile(r"^\s*VERDICT:\s*(PASS|FAIL)\s*$", re.MULTILINE)
RUBRIC = (
    "You are grading an answer. Read the task and the answer. The answer passes only if it does what the task "
    "asks, is correct as far as the task allows checking, and is in the language the task calls for. "
    "Do not reward length or style. Reply with exactly one line: VERDICT: PASS or VERDICT: FAIL"
)
BIAS_NOTES = [
    "An LLM judge is not ground truth: it can prefer fluent, long or stylistically familiar answers.",
    "A judge grading its own model family tends to favour it (self-preference); see judge_is_candidate.",
    "Verdicts depend on the rubric wording (JUDGE_REVISION) and on the judge's own sampling settings.",
    "The judge's agreement with deterministic scorers is measured on different tasks than the ones it grades alone.",
]


def _task_text(task: dict[str, Any]) -> str:
    out = []
    for m in task["messages"]:
        c = m.get("content")
        if isinstance(c, list):
            c = " ".join(p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text")
        out.append(f"[{m['role']}] {c}")
    return "\n".join(out)


def judge_body(judge: str, task: dict[str, Any], answer: str) -> dict[str, Any]:
    prompt = f"{RUBRIC}\n\n### Task\n{_task_text(task)}\n\n### Answer\n{answer}\n\n### Your verdict"
    return {"model": judge, "messages": [{"role": "user", "content": prompt}], "temperature": 0, "max_tokens": 1024}


def parse_verdict(text: str) -> bool | None:
    found = _VERDICT.findall(re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL))
    return (found[0] == "PASS") if len(found) == 1 else None


def run_judge(
    gateway_url: str, api_key: str, admin_key: str, judge: str, candidates: list[str], tasks: list[dict[str, Any]],
    simulated: bool = False, calibration_per_category: int = 2,
) -> dict[str, Any]:  # fmt: skip
    api = httpx.Client(base_url=gateway_url, headers={"Authorization": f"Bearer {api_key}"}, timeout=900)
    admin = httpx.Client(base_url=gateway_url, headers={"Authorization": f"Bearer {admin_key}"}, timeout=30)
    deps = {d["id"]: d for d in admin.get("/admin/status").json()["deployments"]}
    for d in [judge, *candidates]:
        if d not in deps or deps[d]["role"] != "generative":
            raise SystemExit(f"{d!r} is not a generative deployment id of this gateway (aliases such as 'auto' are not accepted for a judge run)")
    rubric = [t for t in tasks if t["expected"]["type"] in RUBRIC_TYPES and not t.get("tools")]
    seen: dict[str, int] = {}
    calib = []
    for t in tasks:
        if t["expected"]["type"] in RUBRIC_TYPES or t["expected"]["type"] in ("code_exec", "tool_call") or t.get("tools"):
            continue  # calibration needs text answers with exact/number/schema scoring
        if seen.get(t["category"], 0) < calibration_per_category:
            seen[t["category"]] = seen.get(t["category"], 0) + 1
            calib.append(t)
    cost = {"judge_calls": 0, "judge_prompt_tokens": 0, "judge_completion_tokens": 0, "judge_ms": 0.0, "candidate_calls": 0, "unparseable": 0}
    records: list[dict[str, Any]] = []

    def ask_judge(task: dict[str, Any], answer: str) -> bool | None:
        t0 = time.monotonic()
        r = api.post("/v1/chat/completions", json=judge_body(judge, task, answer))
        cost["judge_calls"] += 1
        cost["judge_ms"] += (time.monotonic() - t0) * 1000
        if r.status_code != 200:
            cost["unparseable"] += 1
            return None
        u = r.json().get("usage") or {}
        cost["judge_prompt_tokens"] += int(u.get("prompt_tokens") or 0)
        cost["judge_completion_tokens"] += int(u.get("completion_tokens") or 0)
        v = parse_verdict(str(r.json()["choices"][0]["message"].get("content") or ""))
        if v is None:
            cost["unparseable"] += 1
        return v

    for cand in candidates:
        for kind, subset in (("rubric", rubric), ("calibration", calib)):
            for task in subset:
                r = api.post("/v1/chat/completions", json=_request_body(task, cand, simulated))
                cost["candidate_calls"] += 1
                rec: dict[str, Any] = {"task": task["id"], "category": task["category"], "candidate": cand, "set": kind, "http": r.status_code}
                if r.status_code == 200:
                    det, _ = score(task, r.json())
                    answer = str(r.json()["choices"][0]["message"].get("content") or "")
                    rec["deterministic"] = det
                    rec["judge"] = ask_judge(task, answer) if answer.strip() else False
                records.append(rec)

    def rate(rows: list[dict[str, Any]]) -> dict[str, Any]:
        judged = [x for x in rows if x.get("judge") is not None]
        k = sum(1 for x in judged if x["judge"])
        lo, hi = _wilson(k, len(judged)) if judged else (0.0, 0.0)
        return {"judged": len(judged), "passed": k, "pass_rate": round(k / len(judged), 3) if judged else None, "ci95": [round(lo, 3), round(hi, 3)]}

    cal = [x for x in records if x["set"] == "calibration" and x.get("judge") is not None and x.get("deterministic") is not None]
    agree = sum(1 for x in cal if x["judge"] == x["deterministic"])
    agreement = round(agree / len(cal), 3) if cal else None
    jd = deps[judge]
    return {
        "kind": "llm_judge_report",
        "note": "Separate from `modelsaar eval`: judge verdicts are not task-success measurements and are never merged into evaluation reports or routing evidence.",
        "judge": {
            "deployment": judge, "fingerprint": jd.get("fingerprint"), "model": jd.get("model"), "quantization": jd.get("quantization"),
            "runtime": (jd.get("fingerprint_inputs") or {}).get("runtime"), "identity": (jd.get("fingerprint_inputs") or {}).get("identity"),
            "rubric_revision": JUDGE_REVISION, "rubric": RUBRIC,
            "temperature": 0,
        },  # fmt: skip
        "conditions": {"simulated": simulated, "scorer_version": SCORER_VERSION, "candidate_max_tokens": MAX_TOKENS, "tasks_rubric": len(rubric), "tasks_calibration": len(calib), "created_at": time.time()},
        "bias": {"judge_is_candidate": judge in candidates, "notes": BIAS_NOTES},
        "cost": {**cost, "judge_ms": round(cost["judge_ms"])},
        "judge_reliability": {
            "agreement_with_deterministic_scorers": agreement, "calibration_pairs": len(cal), "min_agreement": MIN_AGREEMENT,
            "usable": bool(cal) and agreement is not None and agreement >= MIN_AGREEMENT,
            "reading": "usable only as a rough signal" if cal and agreement is not None and agreement >= MIN_AGREEMENT else "do not use these verdicts: the judge disagrees with exact scoring too often on this task set (or no calibration pairs exist)",
        },  # fmt: skip
        "candidates": {c: {"rubric_tasks": rate([x for x in records if x["candidate"] == c and x["set"] == "rubric"]), "self_judged": c == judge} for c in candidates},
        "records": records,
    }


def run_judge_cli(args) -> None:  # type: ignore[no-untyped-def]
    from ..config import default_config_path, load_config, read_keys

    cfg = load_config(Path(args.config) if getattr(args, "config", None) else default_config_path())
    tasks_path = Path(args.tasks) if args.tasks else None
    tasks = load_tasks(tasks_path, args.limit)
    rep = run_judge(
        f"http://{cfg.server.host}:{cfg.server.port}", read_keys(cfg.resolve(cfg.server.api_keys_file))[0], read_keys(cfg.resolve(cfg.server.admin_key_file))[0],
        args.judge, args.candidates, tasks,
    )  # fmt: skip
    rep["conditions"].update(dataset_revision(tasks, tasks_path))
    rel = rep["judge_reliability"]
    print(f"judge {rep['judge']['deployment']} (rubric {JUDGE_REVISION}); self-judging: {rep['bias']['judge_is_candidate']}")
    print(f"agreement with deterministic scorers: {rel['agreement_with_deterministic_scorers']} on {rel['calibration_pairs']} pairs -> {rel['reading']}")
    for c, v in rep["candidates"].items():
        r = v["rubric_tasks"]
        print(f"  {c:40s} judge pass {r['passed']}/{r['judged']} ci95={r['ci95']}{'  (self-judged)' if v['self_judged'] else ''}")
    print(f"cost: {rep['cost']}")
    if args.out:
        Path(args.out).write_text(json.dumps(rep, indent=2), encoding="utf-8")
        print(f"report written to {args.out}")
