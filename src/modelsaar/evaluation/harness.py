"""Executable evaluation harness.

Procedure (identical in simulated and live mode):

1. Sweep the *calib* split over every eligible generative deployment -> per-deployment,
   per-category quality and latency. These calibrate the fixed-strong / fixed-fast baselines
   and (optionally) are stored as routing evidence.
2. Sweep the *test* split over every deployment -> per-deployment results and the offline
   per-task oracle (upper bound; NOT available at runtime).
3. Run ``auto`` live through the gateway on the test split (real routing, overhead measured).
4. Derive fixed-strong, fixed-fast, deterministic specialist rules and seeded random from the
   test sweep (same requests, same eligibility checks, temperature 0).

Every request goes through the real HTTP gateway so hard constraints apply equally to all policies.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from typing import Any

import httpx

from . import sandbox
from .scoring import SCORER_VERSION, score
from .stats import (
    DEFAULT_CONFIDENCE,
    DEFAULT_RESAMPLES,
    bootstrap_ci,
    latency_percentiles,
    paired_bootstrap_diff,
    percentile,
    stratified_bootstrap,
    violation_rate,
)

FIXTURES = Path(__file__).parent / "fixtures" / "tasks.jsonl"
MAX_TOKENS = 400
TEMPERATURE = 0


def load_tasks(path: Path | None = None, limit: int = 0) -> list[dict[str, Any]]:
    p = path or FIXTURES
    tasks = [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return tasks[:limit] if limit else tasks


def dataset_revision(tasks: list[dict[str, Any]], path: Path | None = None) -> dict[str, str | None]:
    """sha256 of the task file (when known) and of the canonical JSON of the tasks actually run."""
    p = path or FIXTURES
    file_sha = hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
    canon = "\n".join(json.dumps(t, sort_keys=True, ensure_ascii=False) for t in tasks)
    return {"tasks_file": str(p), "tasks_file_sha256": file_sha, "tasks_run_sha256": hashlib.sha256(canon.encode("utf-8")).hexdigest()}


# Named task suites for ``modelsaar eval --suite``: the files under fixtures/, loaded in this order.
SUITES: dict[str, tuple[str, ...]] = {
    "suite2": tuple(f"suite2-{s}.jsonl" for s in ("general_chat", "strict_json", "coding_with_tools", "vision", "long_context", "research")),
}
SUITE_FILES_SHA256_METHOD = "SHA-256 (full hex) of the suite's task files' bytes concatenated in the listed order"


def load_suite(name: str, limit: int = 0) -> list[dict[str, Any]]:
    """Every task of the named suite, file by file in :data:`SUITES` order; ``limit`` keeps the first tasks."""
    if name not in SUITES:
        raise SystemExit(f"unknown suite {name!r}; known suites: {', '.join(sorted(SUITES))}")
    tasks: list[dict[str, Any]] = []
    for fname in SUITES[name]:
        tasks += load_tasks(FIXTURES.parent / fname)
    return tasks[:limit] if limit else tasks


def suite_revision(name: str, tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """The suite's identity: each task file's SHA-256, one SHA-256 over all of them (``tasks_file_sha256``), and
    the SHA-256 of the canonical JSON of the tasks actually run, as :func:`dataset_revision` computes it."""
    files = {f: (FIXTURES.parent / f).read_bytes() for f in SUITES[name]}
    run = dataset_revision(tasks, FIXTURES.parent / SUITES[name][0])["tasks_run_sha256"]
    return {
        "tasks_suite": name,
        "tasks_files_sha256": {f: hashlib.sha256(b).hexdigest() for f, b in files.items()},
        "tasks_file_sha256": hashlib.sha256(b"".join(files.values())).hexdigest(),
        "tasks_file_sha256_method": SUITE_FILES_SHA256_METHOD,
        "tasks_run_sha256": run,
    }


def _git_commit() -> str | None:
    try:
        p = subprocess.run(["git", "rev-parse", "HEAD"], cwd=Path(__file__).parent, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    return p.stdout.strip() or None


def resolve_selectors(deployments: list[dict[str, Any]], selectors: list[str] | None) -> list[str]:
    """Map user-supplied deployment selectors to canonical deployment ids, once.

    A selector may be a full id (``ollama/qwen3.6:latest``) or a bare model name
    (``qwen3.6:latest``). Unknown or ambiguous selectors raise ``ValueError`` so a typo cannot
    silently shrink the sweep or leave the ``auto`` alias unrestricted.
    """
    out: list[str] = []
    ids = [d["id"] for d in deployments]
    for sel in selectors or []:
        if sel in ids:
            hits = [sel]
        else:
            hits = [d["id"] for d in deployments if d["id"].split("/", 1)[-1] == sel or d.get("model") == sel]
        if not hits:
            raise ValueError(f"unknown deployment selector {sel!r}; discovered deployments: {ids}")
        if len(hits) > 1:
            raise ValueError(f"ambiguous deployment selector {sel!r} matches {hits}; use the full id")
        if hits[0] not in out:
            out.append(hits[0])
    return out


def _request_body(task: dict[str, Any], model: str, simulated: bool) -> dict[str, Any]:
    body: dict[str, Any] = {"model": model, "messages": json.loads(json.dumps(task["messages"])), "temperature": TEMPERATURE, "max_tokens": MAX_TOKENS}
    if task.get("tools"):
        body["tools"] = task["tools"]
    if task.get("response_format"):
        body["response_format"] = task["response_format"]
    if simulated:
        # The fake backend decides correctness from this marker (simulation artefact only).
        marker = f" <!-- eval:{task['category']} -->"
        for m in reversed(body["messages"]):
            if m["role"] == "user":
                if isinstance(m["content"], str):
                    m["content"] += marker
                elif isinstance(m["content"], list):
                    for p in m["content"]:
                        if p.get("type") == "text":
                            p["text"] += marker
                            break
                break
    return body


def _wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


CHECKPOINT_FORMAT = 2  # records carry task_sha256 + conditions_key; format-1 records are never resumed


# Suite 2 tool tasks record value-free scorer details: the tool_call scorer's own detail names the expected
# argument substrings, and a final-turn detail quotes the answer's number; neither is kept (score() is unchanged).
# Suite 2 vision and long_context tasks likewise keep only correct/incorrect: a contains or number detail names
# the expected colour, printed token, count, code or reading, or the answer's number.
_ANSWER_ONLY_STRATA = ("vision", "long_context")
_TOOL_FAILURES = (
    ("tool_calls is not a list", "tool_calls is not a list"),
    ("has no id", "tool call has no id"),
    ("arguments not JSON", "arguments are not JSON"),
    ("arguments are not an object", "arguments are not a JSON object"),
    ("missing required", "a required argument is missing"),
    ("do not conform", "arguments do not conform to the tool's parameter schema"),
    ("do not contain expected", "arguments lack the expected content"),
    ("is not an object", "a tool call is not an object"),
    ("expected tool call", "the expected tool was not called"),
)


def _value_free(task: dict[str, Any]) -> bool:
    return "stratum" in task and bool(task.get("tools"))


def _tool_detail(task: dict[str, Any], ok: bool | None, detail: str) -> str:
    """A tool_call result without argument values or answer text."""
    name = task["expected"].get("name")
    if ok:
        return f"tool call {name}: valid"
    reason = next((text for key, text in _TOOL_FAILURES if key in detail or text in detail), "rejected")
    return f"tool call {name}: {reason}"


def _final_detail(ok: bool | None) -> str:
    return "final answer: correct" if ok else "final answer: incorrect"


def _vision_detail(ok: bool | None) -> str:
    return "answer: correct" if ok else "answer: incorrect"


# Every other scorer detail is reduced to a fixed vocabulary before it is recorded (WO 2.5a, invariant 1): the
# scorers' own details quote expected values, the answer's number, JSON field values, captured program output,
# stderr and runner errors. Records, checkpoints, reports and logs keep only these value-free outcomes.
_KEPT_DETAILS = ("nonempty", "empty", "malformed response")
_BACKEND = re.compile(r"^\[([A-Za-z0-9_.-]{1,40})\]")
_HTTP_DETAIL = re.compile(r"^HTTP (\d{3}): ([A-Za-z0-9_.-]+): ")
UPSTREAM_WITHHELD = "upstream message withheld"


def _json_detail(ok: bool | None, detail: str) -> str:
    if ok:
        return "json: correct"
    if "not JSON" in detail:
        return "json: not JSON"
    if "conform" in detail or "schema mismatch" in detail:
        return "json: schema mismatch"
    return "json: a checked field differs"


def _code_detail(ok: bool | None, detail: str) -> str:
    m = _BACKEND.match(detail)
    backend = f"[{m.group(1)}]" if m else "[sandbox]"
    if ok:
        return f"{backend} passed"
    reasons = []
    code = re.search(r"exit code (-?\d+)", detail)
    if code:
        reasons.append(f"exit code {int(code.group(1))}")
    if "no result record" in detail:
        reasons.append("no result record")
    if ("harness output " in detail and " != expected " in detail) or "output differs" in detail:
        reasons.append("output differs")
    return f"{backend} failed: " + ("; ".join(reasons) if reasons else "runner reported a failure")


def value_free_detail(task: dict[str, Any], ok: bool | None, detail: str) -> str:
    """The detail kept for a scored answer: the outcome only, never an expected value, answer text, field value,
    program output or error text. ``score()`` itself is unchanged; this only decides what is recorded."""
    d = str(detail or "")
    if d.startswith("skipped") or d in _KEPT_DETAILS or d.startswith("unknown scorer"):
        return d  # a sandbox-availability reason or a fixed scorer text: no task or answer content
    kind = task["expected"]["type"]
    if kind == "tool_call":
        return _tool_detail(task, ok, d)
    if kind == "json_schema":
        return _json_detail(ok, d)
    if kind == "code_exec":
        return _code_detail(ok, d)
    return _vision_detail(ok)  # contains, contains_any, number, and any other answer scorer


def _record_detail(task: dict[str, Any], ok: bool | None, detail: str) -> str:
    """Suite 2 tool tasks and the answer-only strata keep their WO 2.3-2.5 strings; everything else is mapped."""
    if _value_free(task) and task["expected"]["type"] == "tool_call":
        return _tool_detail(task, ok, detail)
    if task.get("stratum") in _ANSWER_ONLY_STRATA:
        return _vision_detail(ok)
    return value_free_detail(task, ok, detail)


def _http_detail(status: int, err: dict[str, Any]) -> str:
    """A non-200 answer: status and code, plus the gateway's own message. A backend's relayed error text
    (``upstream_*`` codes) can quote the request, so it is withheld."""
    code = err.get("code")
    message = UPSTREAM_WITHHELD if str(code).startswith("upstream_") else str(err.get("message"))[:160]
    return f"HTTP {status}: {code}: {message}"


def _resumed_detail(task: dict[str, Any], rec: dict[str, Any]) -> str:
    """A checkpoint record reused by --resume may predate WO 2.5a; its detail is mapped the same way before it
    enters this run's records and report (the checkpoint file itself is not rewritten)."""
    d = str(rec.get("detail") or "")
    m = _HTTP_DETAIL.match(d)
    if m:
        return f"HTTP {m.group(1)}: {m.group(2)}: {UPSTREAM_WITHHELD}" if m.group(2).startswith("upstream_") else d
    if d.startswith(("transport:", "turn 1: ")):
        return d  # transport errors carry no task content; two-turn details were value-free from WO 2.3
    return _record_detail(task, rec.get("ok"), d)


# WO 2.6: research tasks answer from passages in the request with a JSON object; an unanswerable task's gold is
# this fixed pair. Each research record carries ``abstained`` (a boolean computed in memory from the reply; no
# reply text is kept), and the report adds ``research_outcomes`` with separate answerable and unanswerable
# denominators.
ABSTENTION = {"answer": "UNANSWERABLE", "source_id": "NONE"}


def _is_research(task: dict[str, Any]) -> bool:
    return task.get("stratum") == "research"


def abstained(response: Any) -> bool:
    """True exactly when the reply's content parses as a JSON object equal to the abstention pair."""
    try:
        content = response["choices"][0]["message"].get("content")
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        return json.loads((content or "").strip()) == ABSTENTION
    except (KeyError, IndexError, TypeError, AttributeError, ValueError):
        return False


def _rate(k: int, n: int) -> float | None:
    return round(k / n, 3) if n else None


def research_outcomes(records_by_task: dict[str, dict[str, Any]], tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """Answerable and unanswerable research tasks, each with its own denominators. ``scored`` counts tasks with a
    record that was not skipped (as in ``summarize``); accuracy is ``correct / scored``. The abstention rates use
    only records that carry ``abstained`` (``abstention_records``): the false-abstention rate over answerable
    tasks, the correct-abstention rate over unanswerable tasks. Counts only; no task or reply text."""
    out: dict[str, Any] = {}
    for group, answerable in (("answerable", True), ("unanswerable", False)):
        members = [t for t in tasks if _is_research(t) and bool(t.get("answerable")) is answerable]
        recs = [records_by_task[t["id"]] for t in members if t["id"] in records_by_task]
        scored = [r for r in recs if not _is_skipped(r)]
        correct = sum(1 for r in scored if r.get("ok") is True)
        flagged = [r for r in recs if isinstance(r.get("abstained"), bool)]
        n_abstained = sum(1 for r in flagged if r["abstained"])
        lo, hi = _wilson(correct, len(scored))
        out[group] = {
            "tasks": len(members),
            "scored": len(scored),
            "skipped": len(recs) - len(scored),
            "correct": correct,
            "accuracy": _rate(correct, len(scored)),
            "ci95": [round(lo, 3), round(hi, 3)],
            "abstention_records": len(flagged),
            "abstained": n_abstained,
            ("false_abstention_rate" if answerable else "correct_abstention_rate"): _rate(n_abstained, len(flagged)),
        }
    return out


def long_context_conditions(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """Report metadata for suite 2 ``long_context`` tasks: per input-size class, the task count, the declared
    input ceiling and the declared output allowances (``budget.max_tokens``). The requests themselves still carry
    ``max_tokens`` = MAX_TOKENS; the declared budgets are recorded, not applied. Empty when no such task runs."""
    classes: dict[str, dict[str, Any]] = {}
    for t in tasks:
        if t.get("stratum") != "long_context":
            continue
        budget = t.get("budget") or {}
        row = classes.setdefault(str(t.get("input_size_class")), {"tasks": 0, "max_input_tokens": [], "max_tokens": []})
        row["tasks"] += 1
        for key, value in (("max_input_tokens", budget.get("max_input_tokens")), ("max_tokens", budget.get("max_tokens", budget.get("max_output_tokens")))):
            if value not in row[key]:
                row[key].append(value)
    if not classes:
        return {}
    for row in classes.values():
        row["max_input_tokens"].sort()
        row["max_tokens"].sort()
    return {"long_context_budgets": {"request_max_tokens": MAX_TOKENS, "budgets_applied": False, "classes": dict(sorted(classes.items()))}}


def task_identity(task: dict[str, Any]) -> str:
    """sha256 of the task content that determines a result: messages, expected (type, values,
    harness, schema), tools, category/split and, for a two-turn task, ``follow_up`` (its tool result
    and final-turn expectation). Ephemeral fields are not part of a task."""
    return hashlib.sha256(json.dumps(task, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def eligible_set_key(fingerprints: dict[str, str], simulated: bool = False) -> str:
    """Canonical identity of the eligible deployment set a routed decision chose from: sorted
    deployment ids with their fingerprints (ids only in simulated mode, whose fingerprints embed a
    per-run loopback port). Adding, removing or re-identifying any alternative changes it."""
    items = sorted((k, "" if simulated else v) for k, v in fingerprints.items())
    return hashlib.sha256(json.dumps(items).encode("utf-8")).hexdigest()[:16]


def conditions_key(policy: str, *, scorer_version: str = SCORER_VERSION, max_tokens: int = MAX_TOKENS, temperature: float = TEMPERATURE,
                   seed: int | None = None, routing_config_hash: str | None = None, eligible_key: str | None = None) -> str:
    """Stable identity of the experiment conditions a record depends on: scorer version, request
    budgets and, for routed policies (``auto`` and other aliases), the gateway's routing configuration
    hash **and the eligible deployment set** (``eligible_set_key``): a routed result depends on the
    alternatives it could have chosen, so a new or re-identified candidate re-runs the task.
    Fixed-deployment sweeps (``sweep:``/``calib:``/``test:``) depend only on their own deployment.
    The seed matters only for the random baseline. Ports, timestamps and paths are deliberately
    excluded so an unchanged run stays resumable."""
    parts: dict[str, Any] = {"format": CHECKPOINT_FORMAT, "scorer": scorer_version, "max_tokens": max_tokens, "temperature": temperature}
    if policy.startswith("random"):
        parts["seed"] = seed
    if not policy.startswith(("sweep:", "calib:", "test:")):
        parts["routing_config_hash"] = routing_config_hash
        parts["eligible_set"] = eligible_key
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()[:24]


class EvalRun:
    """Issues requests, scores them and keeps per-request records.

    Records are sanitized (ids, status, latency, scorer detail; never prompt text). With a
    ``checkpoint`` path every record is appended as one JSON line immediately; with
    ``resume=True`` a record already in that file is reused only when it is bound to the same
    experiment: same ``(policy, task)`` key, same task content (``task_sha256``), same conditions
    (``conditions_key``: scorer version, budgets, routing configuration for routed policies) and,
    for records that name a deployment, that deployment is still eligible in this run with the
    same fingerprint. Anything else — a changed task or scorer, a removed or changed deployment,
    a format-1 (legacy) record — is re-run and counted in ``resume_rejected``.
    """

    def __init__(self, gateway_url: str, api_key: str, admin_key: str, simulated: bool, seed: int = 7, checkpoint: Path | None = None, resume: bool = False) -> None:
        self.c = httpx.Client(base_url=gateway_url, headers={"Authorization": f"Bearer {api_key}"}, timeout=300)
        self.admin = httpx.Client(base_url=gateway_url, headers={"Authorization": f"Bearer {admin_key}"}, timeout=60)
        self.simulated = simulated
        self.seed = seed
        self.rng = random.Random(seed)
        self.records: list[dict[str, Any]] = []
        self.fingerprints: dict[str, str] = {}
        self.routing_config_hash: str | None = None  # set from /admin/status by run_live/run_simulated
        self.checkpoint = Path(checkpoint) if checkpoint else None
        self.resumed = 0
        self.resume_rejected: dict[str, int] = {}
        self._done: dict[tuple[str, str], dict[str, Any]] = {}
        if resume:
            if not self.checkpoint:
                raise ValueError("--resume needs a checkpoint path (--checkpoint PATH or --out)")
            if self.checkpoint.exists():
                for ln in self.checkpoint.read_text(encoding="utf-8").splitlines():
                    if ln.strip():
                        rec = json.loads(ln)
                        self._done[(rec["policy"], rec["task"])] = rec
        if self.checkpoint:
            self.checkpoint.parent.mkdir(parents=True, exist_ok=True)

    def deployments(self) -> list[dict[str, Any]]:
        s = self.admin.get("/admin/status").json()
        return [d for d in s["deployments"] if d["role"] == "generative" and d["state"]["healthy"] and d["enabled"] and d["locality"] == "local"]

    def all_deployments(self) -> list[dict[str, Any]]:
        return list(self.admin.get("/admin/status").json()["deployments"])

    def _finish(self, rec: dict[str, Any]) -> dict[str, Any]:
        self.records.append(rec)
        if self.checkpoint:
            with open(self.checkpoint, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
        return rec

    def _conditions_key(self, policy: str) -> str:
        return conditions_key(policy, seed=self.seed, routing_config_hash=self.routing_config_hash,
                              eligible_key=eligible_set_key(self.fingerprints, self.simulated))

    def _reject(self, reason: str) -> None:
        self.resume_rejected[reason] = self.resume_rejected.get(reason, 0) + 1

    def _resumable(self, task: dict[str, Any] | str, policy: str) -> dict[str, Any] | None:
        """Return the checkpoint record to reuse for ``(policy, task)`` or None (re-run). ``task`` is
        the task dict; a bare task id (legacy callers/tests) can only match on the id and the
        deployment conditions, and a format-2 record then still requires the task hash."""
        task_id = task if isinstance(task, str) else task["id"]
        prev = self._done.get((policy, task_id))
        if not prev:
            return None
        if prev.get("checkpoint_format") != CHECKPOINT_FORMAT or not prev.get("task_sha256"):
            self._reject("legacy_record_format")
            return None
        if not isinstance(task, str) and prev.get("task_sha256") != task_identity(task):
            self._reject("task_changed")
            return None
        if prev.get("conditions_key") != self._conditions_key(policy):
            self._reject("conditions_changed")
            return None
        # A two-turn record names a deployment per turn; each must still qualify (single-turn records have
        # no "turn2" and are checked exactly as before).
        turn2 = prev.get("turn2") if isinstance(prev.get("turn2"), dict) else {}
        for dep, fp in ((prev.get("deployment"), prev.get("fingerprint")), (turn2.get("deployment"), turn2.get("fingerprint"))):
            reason = self._deployment_unusable(dep, fp)
            if reason:
                self._reject(reason)
                return None
        return prev

    def _deployment_unusable(self, dep: str | None, fp: str | None) -> str | None:
        """Why a recorded deployment cannot be resumed in this run, or None."""
        if not dep:
            return None
        if dep not in self.fingerprints:
            return "deployment_not_eligible"
        if self.simulated:
            # The simulated backend is deterministic by construction and is started on a fresh
            # loopback port per run, so its endpoint (part of the fingerprint) differs every time;
            # the deployment must still exist in this run.
            return None
        if fp and self.fingerprints[dep] != fp:
            return "deployment_changed"
        if not fp:
            return "record_without_fingerprint"
        return None

    def run_one(self, task: dict[str, Any], model: str, policy: str, enrich: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        prev = self._resumable(task, policy)
        if prev is not None:
            self.resumed += 1
            rec = dict(prev)
            rec["detail"] = _resumed_detail(task, rec) if isinstance(task, dict) else rec.get("detail")
            rec["resumed"] = True
            if isinstance(task, dict) and _is_research(task) and not isinstance(rec.get("abstained"), bool):
                # A checkpoint written before WO 2.6 (or a corrupt one) has no boolean flag, and the earlier reply
                # cannot be recovered: mark it not abstained in memory only; the checkpoint file is not rewritten.
                rec["abstained"] = False
            self.records.append(rec)  # already in the checkpoint file
            return rec
        body = _request_body(task, model, self.simulated)
        t0 = time.monotonic()
        try:
            r = self.c.post("/v1/chat/completions", json=body)
        except httpx.HTTPError as e:
            rec = {"task": task["id"], "category": task["category"], "split": task["split"], "policy": policy, "model": model, "status": 0, "ok": False, "detail": f"transport: {e}", "latency_ms": (time.monotonic() - t0) * 1000}
            return self._finish(self._bind(rec, task, policy))
        ms = (time.monotonic() - t0) * 1000
        print(f"[eval] {policy:40s} {task['id']:12s} HTTP {r.status_code} {ms/1000:6.1f}s", file=sys.stderr, flush=True)
        rec: dict[str, Any] = {
            "task": task["id"],
            "category": task["category"],
            "split": task["split"],
            "policy": policy,
            "model": model,
            "status": r.status_code,
            "deployment": r.headers.get("x-modelsaar-deployment"),
            "request_id": r.headers.get("x-modelsaar-request-id"),
            "latency_ms": round(ms, 1),
        }
        if rec["deployment"] and rec["deployment"] in self.fingerprints:
            rec["fingerprint"] = self.fingerprints[rec["deployment"]]
        if r.status_code == 200 and isinstance(task.get("follow_up"), dict):
            self._follow_up(task, model, policy, r.json(), rec)
        elif r.status_code == 200:
            ok, detail = score(task, r.json())
            rec["ok"], rec["detail"] = ok, _record_detail(task, ok, detail)
            if _is_research(task):
                rec["abstained"] = abstained(r.json())
            if ok is None:
                rec["skipped"] = True
        else:
            rec["ok"] = False
            try:
                err = r.json().get("error", {})
                rec["detail"] = _http_detail(r.status_code, err)
                rec["violation"] = r.status_code == 422
            except Exception:
                rec["detail"] = f"HTTP {r.status_code}"
        if enrich is not None:
            enrich(rec)
        return self._finish(self._bind(rec, task, policy))

    def _follow_up(self, task: dict[str, Any], model: str, policy: str, resp1: dict[str, Any], rec: dict[str, Any]) -> None:
        """Turn 2 of a two-turn tool task. Turn 1 must be a valid call of the expected tool; the actual call
        (with the id the deployment issued, so the gateway pins the round trip itself) and a ``tool`` message
        carrying the fixture's ``tool_result`` are appended and sent. The task passes only when turn 2 is
        answered (HTTP 200) by the same deployment as turn 1 and the answer scores against
        ``follow_up.expected``. Only ids, status, latency and value-free scorer details are recorded: no prompt,
        tool result, argument value or answer text."""
        ok1, detail1 = score(task, resp1)
        detail1 = _record_detail(task, ok1, detail1)
        if ok1 is not True:
            rec["ok"], rec["detail"], rec["continuity"] = False, f"turn 1: {detail1}", "not_reached"
            return
        msg = resp1["choices"][0]["message"]
        name = task["expected"]["name"]
        call = next(c for c in msg.get("tool_calls") or [] if isinstance(c, dict) and (c.get("function") or {}).get("name") == name and isinstance(c.get("id"), str) and c["id"].strip())
        messages = [
            *json.loads(json.dumps(task["messages"])),
            {"role": "assistant", "content": msg.get("content"), "tool_calls": [json.loads(json.dumps(call))]},
            {"role": "tool", "tool_call_id": call["id"], "content": task["follow_up"]["tool_result"]},
        ]
        body = _request_body({**task, "messages": messages}, model, self.simulated)
        t0 = time.monotonic()
        try:
            r = self.c.post("/v1/chat/completions", json=body)
        except httpx.HTTPError as e:
            rec["turn2"] = {"status": 0, "deployment": None, "request_id": None, "latency_ms": round((time.monotonic() - t0) * 1000, 1)}
            rec["ok"], rec["detail"], rec["continuity"] = False, f"turn 1: {detail1}; turn 2: transport: {e}", "not_answered"
            return
        ms = (time.monotonic() - t0) * 1000
        print(f"[eval] {policy:40s} {task['id']:12s} turn 2 HTTP {r.status_code} {ms/1000:6.1f}s", file=sys.stderr, flush=True)
        dep2 = r.headers.get("x-modelsaar-deployment")
        turn2: dict[str, Any] = {"status": r.status_code, "deployment": dep2, "request_id": r.headers.get("x-modelsaar-request-id"), "latency_ms": round(ms, 1)}
        if dep2 and dep2 in self.fingerprints:
            turn2["fingerprint"] = self.fingerprints[dep2]
        rec["turn2"] = turn2
        if r.status_code != 200:
            try:
                err = r.json().get("error", {})
                why = _http_detail(r.status_code, err)
            except Exception:
                why = f"HTTP {r.status_code}"
            rec["ok"], rec["detail"], rec["continuity"] = False, f"turn 1: {detail1}; turn 2: {why}", "not_answered"
            return
        if dep2 != rec.get("deployment"):
            rec["ok"], rec["continuity"] = False, "moved"
            rec["detail"] = f"turn 1: {detail1}; turn 2 ran on {dep2}, not on the turn-1 deployment {rec.get('deployment')}"
            return
        final = {**task, "expected": task["follow_up"]["expected"]}
        ok2, detail2 = score(final, r.json())
        detail2 = _final_detail(ok2) if _value_free(task) else value_free_detail(final, ok2, detail2)
        rec["ok"], rec["detail"], rec["continuity"] = ok2, f"turn 1: {detail1}; turn 2: {detail2}", "same"
        if ok2 is None:
            rec["skipped"] = True

    def _bind(self, rec: dict[str, Any], task: dict[str, Any], policy: str) -> dict[str, Any]:
        """Attach the experiment identity a later --resume must match."""
        rec["checkpoint_format"] = CHECKPOINT_FORMAT
        rec["task_sha256"] = task_identity(task)
        rec["conditions_key"] = self._conditions_key(policy)
        rec["scorer_version"] = SCORER_VERSION
        if _is_research(task):
            rec.setdefault("abstained", False)  # not a 200 answer, or a transport failure: no abstention
        return rec

    def sweep(self, tasks: list[dict[str, Any]], dep_ids: list[str], policy_prefix: str = "sweep") -> dict[str, dict[str, dict[str, Any]]]:
        """Return results[dep_id][task_id] = record."""
        out: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
        for d in dep_ids:
            for t in tasks:
                out[d][t["id"]] = self.run_one(t, d, f"{policy_prefix}:{d}")
        return out

    def run_auto(self, tasks: list[dict[str, Any]], alias: str = "auto") -> dict[str, dict[str, Any]]:
        def enrich(rec: dict[str, Any]) -> None:
            if rec.get("request_id"):
                try:
                    dec = self.admin.get(f"/admin/decisions/{rec['request_id']}").json()
                    rec["overhead_ms"] = dec.get("overhead_ms")
                    rec["evidence"] = dec.get("evidence")
                    rec["inferred_task"] = (dec.get("requirements") or {}).get("primary_task")
                    rec["classifier"] = dec.get("classifier")
                except Exception:
                    pass

        return {t["id"]: self.run_one(t, alias, "auto", enrich=enrich) for t in tasks}


def _is_skipped(r: dict[str, Any]) -> bool:
    return bool(r.get("skipped")) or r.get("ok") is None


def summarize(records_by_task: dict[str, dict[str, Any]], tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate one policy. ``success`` and its CI are computed over *scored* tasks only
    (``n_scored``); tasks the scorer could not judge are counted in ``skipped`` with the reason,
    so the denominator is always visible."""
    cats: dict[str, list[bool]] = defaultdict(list)
    cat_skipped: dict[str, int] = defaultdict(int)
    lat: list[float] = []
    n_ok = n = n_scored = n_complete = n_viol = n_skipped = 0
    skip_reasons: dict[str, int] = defaultdict(int)
    for t in tasks:
        r = records_by_task.get(t["id"])
        if not r:
            continue
        n += 1
        n_complete += r.get("status") == 200
        n_viol += bool(r.get("violation"))
        if r.get("status") == 200:
            lat.append(r["latency_ms"])
        if _is_skipped(r):
            n_skipped += 1
            cat_skipped[t["category"]] += 1
            skip_reasons[str(r.get("detail") or "skipped")] += 1
            continue
        n_scored += 1
        ok = bool(r.get("ok"))
        n_ok += ok
        cats[t["category"]].append(ok)
    lo, hi = _wilson(n_ok, n_scored)
    per_cat = {}
    for c in sorted(set(cats) | set(cat_skipped)):
        v = cats.get(c, [])
        k = sum(v)
        clo, chi = _wilson(k, len(v))
        per_cat[c] = {"success": round(k / len(v), 3) if v else None, "n": len(v), "skipped": cat_skipped.get(c, 0), "ci95": [round(clo, 3), round(chi, 3)]}
    return {
        "n": n,
        "n_scored": n_scored,
        "skipped": n_skipped,
        "skip_reasons": dict(skip_reasons),
        "success": round(n_ok / n_scored, 3) if n_scored else None,
        "ci95": [round(lo, 3), round(hi, 3)],
        "completion_rate": round(n_complete / n, 3) if n else None,
        "capability_violations": n_viol,
        "p50_ms": round(statistics.median(lat), 1) if lat else None,
        "p95_ms": round(sorted(lat)[max(0, int(len(lat) * 0.95) - 1)], 1) if lat else None,
        "per_category": per_cat,
    }


LEGACY_STRATUM = "legacy"  # tasks.jsonl tasks carry no stratum


def _stratum(task: dict[str, Any]) -> str:
    return str(task.get("stratum") or LEGACY_STRATUM)


def _r(v: float | None, places: int) -> float | None:
    return None if v is None else round(v, places)


def _rl(vs: list[float] | None, places: int) -> list[float] | None:
    return None if vs is None else [round(v, places) for v in vs]


def statistics_method(seed: int) -> dict[str, Any]:
    """The methods behind ``report["statistics"]`` (WO 2.7; :mod:`modelsaar.evaluation.stats`)."""
    return {
        "success_ci": "percentile bootstrap of the mean of 1/0 outcomes over scored tasks",
        "resamples": DEFAULT_RESAMPLES,
        "seed": seed,
        "confidence": DEFAULT_CONFIDENCE,
        "pooled": "stratified bootstrap; strata weighted by their share of scored tasks, weights stated per policy",
        "percentiles": "linear (Hyndman-Fan type 7) over HTTP 200 latencies",
        "violation_ci": "wilson score, z = 1.96, over all recorded requests",
        "existing_numbers": "success, ci95 (Wilson), p50_ms and p95_ms in results are unchanged",
    }


def policy_statistics(records_by_task: dict[str, dict[str, Any]], tasks: list[dict[str, Any]], seed: int) -> dict[str, Any]:
    """WO 2.7 statistics for one policy: per stratum and pooled success with bootstrap intervals, latency
    percentiles and the capability-violation rate. Counts the same records as :func:`summarize` (skipped tasks
    are outside the success denominators); numbers and stratum names only."""
    outcomes: dict[str, list[float]] = {}
    skipped: dict[str, int] = defaultdict(int)
    lat: list[float] = []
    n = n_viol = 0
    for t in tasks:
        r = records_by_task.get(t["id"])
        if not r:
            continue
        stratum = _stratum(t)
        outcomes.setdefault(stratum, [])
        n += 1
        n_viol += bool(r.get("violation"))
        if r.get("status") == 200:
            lat.append(r["latency_ms"])
        if _is_skipped(r):
            skipped[stratum] += 1
            continue
        outcomes[stratum].append(1.0 if r.get("ok") else 0.0)
    per_stratum = {}
    for stratum in sorted(outcomes):
        b = bootstrap_ci(outcomes[stratum], seed=seed)
        per_stratum[stratum] = {"n_scored": b["n"], "skipped": skipped.get(stratum, 0), "success": _r(b["mean"], 3), "ci95": _rl(b["ci95"], 3)}
    pooled = stratified_bootstrap(outcomes, seed=seed)
    lp = latency_percentiles(lat)
    vr = violation_rate(n_viol, n)
    return {
        "per_stratum": per_stratum,
        "pooled": {
            "weighting": pooled["weighting"],
            "weights": {k: round(v, 4) for k, v in pooled["weights"].items()},
            "empty_strata": pooled["empty_strata"],
            "n_scored": sum(len(v) for v in outcomes.values()),
            "success": _r(pooled["mean"], 3),
            "ci95": _rl(pooled["ci95"], 3),
        },
        "latency_ms": {"n": lp["n"], "p50": _r(lp["p50"], 1), "p95": _r(lp["p95"], 1), "method": lp["method"]},
        "capability_violations": {"violations": vr["violations"], "n": vr["n"], "rate": _r(vr["rate"], 3), "ci95": _rl(vr["ci95"], 3), "method": vr["method"]},
    }


# WO 2.8: the strongest single-model baseline, chosen on the calib split only, and auto compared with it (and with
# fixed-fast) on the test split by paired bootstrap, per stratum and pooled.
STRONGEST_POLICY = "strongest single model (calibrated)"
NOT_ESTABLISHED = "not established (CI includes 0)"
NO_PAIRS = "not established (no paired scored tasks)"
AUTO_HIGHER = "auto higher (CI excludes 0)"
BASELINE_HIGHER = "baseline higher (CI excludes 0)"
SELECTION_RULE = (
    "highest pooled calibration success (strata weighted by their share of scored tasks, which equals scored "
    "successes / scored tasks), ties broken by lower calibration p95 latency (linear method), then by deployment id"
)


def strongest_single(cal: dict[str, dict[str, dict[str, Any]]], calib_tasks: list[dict[str, Any]], dep_ids: list[str]) -> dict[str, Any]:
    """Pick the strongest single deployment from calibration records only (the test split is never read).
    A deployment with no scored calibration task ranks last."""
    exact: dict[str, tuple[Fraction | None, float | None]] = {}
    candidates: dict[str, dict[str, Any]] = {}
    for d in dep_ids:
        recs = cal.get(d, {})
        k = n = 0
        lat: list[float] = []
        for t in calib_tasks:
            r = recs.get(t["id"])
            if not r:
                continue
            if r.get("status") == 200:
                lat.append(r["latency_ms"])
            if _is_skipped(r):
                continue
            n += 1
            k += bool(r.get("ok"))
        success = Fraction(k, n) if n else None
        p95 = percentile(lat, 95)
        exact[d] = (success, p95)
        candidates[d] = {"n_scored": n, "successes": k, "pooled_success": None if success is None else round(float(success), 3),
                         "p95_ms": _r(p95, 1)}  # fmt: skip

    def rank(d: str) -> tuple[int, Fraction, float, str]:
        success, p95 = exact[d]
        return (0 if success is not None else 1, -(success or Fraction(0)), p95 if p95 is not None else math.inf, d)

    chosen = min(dep_ids, key=rank) if dep_ids else None
    return {"split": "calib", "rule": SELECTION_RULE, "candidates": candidates, "chosen": chosen}


def comparison_label(ci95: list[float] | None) -> str:
    """A difference is called only when the shown (rounded) interval excludes 0."""
    if ci95 is None:
        return NO_PAIRS
    lo, hi = ci95
    if lo > 0:
        return AUTO_HIGHER
    if hi < 0:
        return BASELINE_HIGHER
    return NOT_ESTABLISHED


def paired_comparison(arm: dict[str, dict[str, Any]], baseline: dict[str, dict[str, Any]], tasks: list[dict[str, Any]], seed: int) -> dict[str, Any]:
    """``arm`` minus ``baseline`` success over the tasks scored in both (1/0 outcomes), per stratum by paired
    bootstrap and pooled by stratified bootstrap of the per-task differences (strata weighted by their share of
    paired tasks). Tasks skipped or missing in either arm are counted, not compared."""
    arm_s: dict[str, dict[str, float]] = {}
    base_s: dict[str, dict[str, float]] = {}
    excluded: dict[str, int] = defaultdict(int)
    for t in tasks:
        a, b = arm.get(t["id"]), baseline.get(t["id"])
        stratum = _stratum(t)
        arm_s.setdefault(stratum, {})
        base_s.setdefault(stratum, {})
        if not a or not b or _is_skipped(a) or _is_skipped(b):
            excluded[stratum] += 1
            continue
        arm_s[stratum][t["id"]] = 1.0 if a.get("ok") else 0.0
        base_s[stratum][t["id"]] = 1.0 if b.get("ok") else 0.0
    per_stratum = {}
    for stratum in sorted(arm_s):
        d = paired_bootstrap_diff(arm_s[stratum], base_s[stratum], seed=seed)
        ci = _rl(d["ci95"], 3)
        per_stratum[stratum] = {"n_paired": d["n"], "excluded": excluded.get(stratum, 0), "difference": _r(d["difference"], 3),
                                "ci95": ci, "label": comparison_label(ci)}  # fmt: skip
    diffs = {s: [arm_s[s][i] - base_s[s][i] for i in sorted(arm_s[s])] for s in sorted(arm_s)}
    pooled = stratified_bootstrap(diffs, seed=seed)
    ci = _rl(pooled["ci95"], 3)
    return {
        "per_stratum": per_stratum,
        "pooled": {
            "n_paired": sum(len(v) for v in diffs.values()),
            "excluded": sum(excluded.values()),
            "weighting": "strata weighted by their share of paired tasks",
            "weights": {k: round(v, 4) for k, v in pooled["weights"].items()},
            "difference": _r(pooled["mean"], 3),
            "ci95": ci,
            "label": comparison_label(ci),
        },
    }


def _config_hash(run: EvalRun) -> str | None:
    try:
        return run.admin.get("/admin/status").json().get("config_hash")
    except Exception:
        return None


def rules_policy(task: dict[str, Any], deps: list[dict[str, Any]], strong: str, fast: str) -> str:
    """Deterministic specialist rules. NOTE: receives the gold category label (an advantage auto lacks)."""
    cat = task["category"]
    by_id = {d["id"]: d for d in deps}
    if cat in ("coding", "agent"):
        tagged = [d["id"] for d in deps if "code" in (d.get("tags") or [])]
        return tagged[0] if tagged else strong
    if cat == "document_vision":
        vis = [d["id"] for d in deps if d["capabilities"]["vision"]["value"] == "supported"]
        return vis[0] if vis else strong
    if cat in ("math", "extraction", "rag"):
        return strong
    return fast if fast in by_id else strong


def probe_all(gw) -> list[dict[str, Any]]:  # type: ignore[no-untyped-def]
    """Verify capabilities of every local generative deployment before evaluating, through the
    gateway's own admission (the same path as ``POST /admin/probe``): one reservation per deployment,
    so probes never exceed the pool/backend limits. After an *uncertain* timeout the reservation is
    held (the backend may still be computing) and the remaining deployments are NOT probed in this
    run; they are reported with ``deferred: true`` so the caller can re-run `modelsaar probe` later.
    The held reservation carries into the evaluation phase: the evaluator's requests go through the
    gateway and wait for or are refused by the same admission."""

    from ..probes import run_probes
    from ..routing.admission import AdmissionRejected

    async def _run() -> list[dict[str, Any]]:
        out = []
        deferred_after: str | None = None
        for d in gw.router.registry.all():
            if not (d.role == "generative" and d.healthy and d.locality == "local"):
                continue
            if deferred_after is not None:
                out.append({"deployment_id": d.id, "fingerprint": d.fingerprint, "results": [], "measurements": [], "errors": [
                    f"not probed: a probe of {deferred_after} timed out and its backend may still be computing; the shared "
                    "reservation is held as uncertain (re-run `modelsaar probe` later)"], "uncertain": False, "skipped": [], "deferred": True})
                continue
            try:
                reservation = await gw.router.admission.acquire(d, timeout=None)
            except AdmissionRejected as e:
                out.append({"deployment_id": d.id, "fingerprint": d.fingerprint, "results": [], "measurements": [], "errors": [f"not probed: admission refused ({e.message})"], "uncertain": False, "skipped": [], "deferred": True})
                continue
            try:
                rep = await run_probes(gw.router.adapters[d.backend_id], d, gw.store, ["streaming", "tools", "json_object", "json_schema", "vision"], timeout=120)
            except BaseException:
                await reservation.release()
                raise
            if rep.uncertain:
                await reservation.mark_uncertain()
                deferred_after = d.id
            else:
                await reservation.release()
            rec = rep.as_dict()
            rec["deferred"] = False
            out.append(rec)
        return out

    return gw.run(_run())


def evaluate(
    run: EvalRun,
    tasks: list[dict[str, Any]],
    save_measurements_store=None,  # type: ignore[no-untyped-def]
    only: list[str] | None = None,
    conditions: dict[str, Any] | None = None,
    evidence_latency_ms: dict[str, tuple[float, float]] | None = None,
) -> dict[str, Any]:
    """``only`` must already hold canonical deployment ids (see :func:`resolve_selectors`).

    ``evidence_latency_ms`` (deployment id -> (p50, p95)) replaces the measured calibration latency in the routing
    evidence saved to ``save_measurements_store``. Only the simulated run passes it: its fake backends answer in a
    few milliseconds, so the wall-clock p50 is scheduler noise that would decide close routes differently on a
    busy machine. A live run leaves it ``None`` and saves what it measured. The report's calibration numbers and
    the fixed-fast pick are always the measured ones."""
    deps = run.deployments()
    if only:
        eligible = {d["id"] for d in deps}
        missing = [i for i in only if i not in eligible]
        if missing:
            raise ValueError(f"selected deployments are not eligible (must be local, healthy, enabled, generative): {missing}")
        deps = [d for d in deps if d["id"] in only]
    dep_ids = [d["id"] for d in deps]
    run.fingerprints = {d["id"]: d["fingerprint"] for d in deps}
    try:
        run.routing_config_hash = run.admin.get("/admin/status").json().get("config_hash")
    except Exception:  # pragma: no cover - status is required anyway above
        run.routing_config_hash = None
    calib = [t for t in tasks if t["split"] == "calib"]
    test = [t for t in tasks if t["split"] == "test"]
    backend, backend_reason = sandbox.available()
    report: dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "mode": "simulated" if run.simulated else "live",
        "deployments": [
            {
                "id": d["id"],
                "family": d["family"],
                "parameter_size": d["parameter_size"],
                "quantization": d["quantization"],
                "runtime": d["backend_type"],
                "runtime_version": d.get("runtime_version"),
                "context_length": d["context_length"],
                "fingerprint": d["fingerprint"],
                "identity": d.get("identity"),
                "endpoint": d.get("endpoint"),
                "tags": d.get("tags"),
                "memory_gb_estimate": d.get("memory_gb_estimate"),
            }
            for d in deps
        ],
        "n_calib": len(calib),
        "n_test": len(test),
        "sandbox": {"backend": backend, "reason": backend_reason, "code_exec_tasks": sum(1 for t in tasks if t["expected"]["type"] == "code_exec")},
        "conditions": {
            "max_tokens": MAX_TOKENS,
            "temperature": TEMPERATURE,
            "seed": run.seed,
            "scorer_version": SCORER_VERSION,
            "checkpoint_format": CHECKPOINT_FORMAT,
            "routing_config_hash": run.routing_config_hash,
            "git_commit": _git_commit(),
            "sandbox_backend": backend,
            "deployment_fingerprints": dict(run.fingerprints),
            **long_context_conditions(tasks),
            **(conditions or {}),
        },
        "checkpoint": str(run.checkpoint) if run.checkpoint else None,
    }
    if not dep_ids:
        report["error"] = "no eligible local generative deployments"
        return report
    # 1. calibration sweep
    cal = run.sweep(calib, dep_ids, "calib")
    cal_summary = {d: summarize(cal[d], calib) for d in dep_ids}
    strong = max(dep_ids, key=lambda d: (cal_summary[d]["success"] or 0.0, -(cal_summary[d]["p50_ms"] or 1e9)))
    fast = min(dep_ids, key=lambda d: (cal_summary[d]["p50_ms"] or 1e9))
    selection = strongest_single(cal, calib, dep_ids)
    strongest = selection["chosen"]
    report["calibration"] = {"per_deployment": cal_summary, "fixed_strong": strong, "fixed_fast": fast, "strongest_single": selection}
    # optional: persist measured evidence for routing (per category + latency)
    if save_measurements_store is not None:
        by_fp = {d["id"]: d["fingerprint"] for d in deps}
        by_id = {d["id"]: d for d in deps}
        for d in dep_ids:
            cond = {
                k: v for k, v in report["conditions"].items() if k != "deployment_fingerprints"
            } | {
                "split": "calib",
                "effective_context": by_id[d].get("context_length"),
                "runtime": f"{by_id[d].get('runtime', '')} {by_id[d].get('runtime_version', '')}".strip(),
                "endpoint": by_id[d].get("endpoint"),
            }
            if evidence_latency_ms is not None:
                p50_ms, p95_ms = evidence_latency_ms[d]
            else:
                p50_ms, p95_ms = cal_summary[d]["p50_ms"], cal_summary[d]["p95_ms"]
            for cat, v in cal_summary[d]["per_category"].items():
                if v["success"] is None:
                    continue  # nothing scored in this category (e.g. code_exec skipped): no evidence
                save_measurements_store.save_measurement(
                    d,
                    by_fp[d],
                    {"task": cat, "quality": v["success"], "samples": v["n"], "p50_ms": p50_ms, "p95_ms": p95_ms, "source": "eval", "conditions": cond},
                )
        try:
            run.admin.post("/admin/refresh")
        except Exception:
            pass
    hash_before_test = _config_hash(run)
    # 2. test sweep (oracle + per-deployment)
    sw = run.sweep(test, dep_ids, "test")
    oracle: dict[str, dict[str, Any]] = {}
    for t in test:
        recs = [sw[d][t["id"]] for d in dep_ids]
        if all(_is_skipped(r) for r in recs):
            oracle[t["id"]] = {"ok": None, "skipped": True, "detail": recs[0].get("detail"), "status": 200, "latency_ms": min(r["latency_ms"] for r in recs)}
        else:
            oracle[t["id"]] = {"ok": any(r["ok"] for r in recs if not _is_skipped(r)), "status": 200, "latency_ms": min(r["latency_ms"] for r in recs)}
    # 3. auto live
    auto = run.run_auto(test, "auto")
    # 4. derived policies
    fixed_strong = {t["id"]: sw[strong][t["id"]] for t in test}
    fixed_fast = {t["id"]: sw[fast][t["id"]] for t in test}
    rules = {t["id"]: sw[rules_policy(t, deps, strong, fast)][t["id"]] for t in test}
    rnd = {t["id"]: sw[run.rng.choice(dep_ids)][t["id"]] for t in test}
    strongest_recs = {t["id"]: sw[strongest][t["id"]] for t in test}
    policies = {
        "auto (live routing)": auto,
        STRONGEST_POLICY: strongest_recs,
        "fixed-strong (calibrated)": fixed_strong,
        "fixed-fast (calibrated)": fixed_fast,
        "rules (gold label, specialist tags)": rules,
        "random (diagnostic)": rnd,
        "oracle (offline upper bound, not available at runtime)": oracle,
    }
    report["results"] = {name: summarize(recs, test) for name, recs in policies.items()}
    if any(_is_research(t) for t in test):
        report["research_outcomes"] = {name: research_outcomes(recs, test) for name, recs in policies.items()}
    report["statistics"] = {
        "method": statistics_method(run.seed),
        "policies": {name: policy_statistics(recs, test, run.seed) for name, recs in policies.items()},
    }
    hash_after_test = _config_hash(run)
    report["baseline_comparison"] = {
        "baselines": {"strongest single model": strongest, "fixed-fast": fast},
        "selected_on": "calib",
        "compared_on": "test",
        "method": "paired bootstrap of auto minus baseline success over tasks scored in both; a difference is called only when the 95% CI excludes 0",
        "comparisons": {
            "auto vs strongest single model": paired_comparison(auto, strongest_recs, test, run.seed),
            "auto vs fixed-fast": paired_comparison(auto, fixed_fast, test, run.seed),
        },
        "tuning": {
            "routing_weights_tuned_on_test": False,
            "statement": "the evaluator changes no routing weight; baselines are chosen on the calib split, the test split "
                         "is only scored, and measurement evidence (when saved) comes from the calib split before the test split runs",  # fmt: skip
            "calibration_evidence_saved": save_measurements_store is not None,
            "config_identity": SIMULATED_CONFIG_IDENTITY if run.simulated else "live: the gateway config file",
            "config_hash_method": SIMULATED_HASH_METHOD if run.simulated else LIVE_HASH_METHOD,
            "routing_config_hash_at_start": run.routing_config_hash,
            "routing_config_hash_before_test": hash_before_test,
            "routing_config_hash_after_test": hash_after_test,
            "config_unchanged_during_test": hash_before_test is not None and hash_before_test == hash_after_test,
        },
    }
    report["per_deployment_test"] = {d: summarize(sw[d], test) for d in dep_ids}
    overheads = [r["overhead_ms"] for r in auto.values() if r.get("overhead_ms") is not None]
    report["routing"] = {
        "overhead_ms_mean": round(statistics.mean(overheads), 2) if overheads else None,
        "overhead_ms_p95": round(sorted(overheads)[max(0, int(len(overheads) * 0.95) - 1)], 2) if overheads else None,
        "choices": {t["id"]: auto[t["id"]].get("deployment") for t in test},
        "evidence_levels": dict(sorted(defaultdict(int, {e: sum(1 for r in auto.values() if r.get("evidence") == e) for e in {r.get("evidence") for r in auto.values()}}).items(), key=lambda kv: str(kv[0]))),
        "task_label_accuracy": round(sum(1 for t in test if auto[t["id"]].get("inferred_task") == t["category"]) / len(test), 3) if test else None,
        "routing_mistakes": [t["id"] for t in test if auto[t["id"]]["ok"] is False and oracle[t["id"]]["ok"] is True],
        "classifier": {"used": sum(1 for r in auto.values() if (r.get("classifier") or {}).get("used")), "timeouts": sum(1 for r in auto.values() if (r.get("classifier") or {}).get("status") == "timeout")},
    }
    report["resumed_records"] = run.resumed
    report["resume_rejected"] = dict(run.resume_rejected)
    report["records"] = run.records
    return report


def _fmt(v: Any, width: int, prec: int, na: str = "n/a") -> str:
    """Right-aligned fixed-point number, or ``na`` when there is nothing to show (e.g. all skipped)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return f"{v:>{width}.{prec}f}"
    return f"{na:>{width}s}"


def render_report(rep: dict[str, Any]) -> str:
    lines = [f"ModelSaar evaluation ({rep['mode']}) - {rep['generated_at']}", ""]
    if rep.get("error"):
        return "\n".join(lines + [f"ERROR: {rep['error']}"])
    lines.append("deployments: " + ", ".join(f"{d['id']} [{d['parameter_size']} {d['quantization']} ctx={d['context_length']}]" for d in rep["deployments"]))
    lines.append(f"calibration: fixed-strong={rep['calibration']['fixed_strong']}  fixed-fast={rep['calibration']['fixed_fast']}  (n_calib={rep['n_calib']}, n_test={rep['n_test']})")
    sb = rep.get("sandbox") or {}
    if sb.get("backend"):
        lines.append(f"sandbox: {sb['backend']} ({sb.get('reason')}); code_exec tasks executed in isolation")
    else:
        lines.append(f"sandbox: NONE - {sb.get('code_exec_tasks', 0)} code_exec task(s) SKIPPED and excluded from every denominator: {sb.get('reason')}")
    cond = rep.get("conditions") or {}
    lines.append(
        f"conditions: max_tokens={cond.get('max_tokens')} temperature={cond.get('temperature')} seed={cond.get('seed')} "
        f"scorer={cond.get('scorer_version')} tasks_sha256={str(cond.get('tasks_file_sha256') or cond.get('tasks_run_sha256') or '')[:12]} git={str(cond.get('git_commit') or 'unknown')[:12]}"
    )
    if rep.get("checkpoint"):
        rej = rep.get("resume_rejected") or {}
        lines.append(f"checkpoint: {rep['checkpoint']} (resumed {rep.get('resumed_records', 0)} record(s)"
                     + (f"; re-run instead of resumed: {', '.join(f'{k}={v}' for k, v in sorted(rej.items()))}" if rej else "") + ")")
    lines.append("")
    lines.append(f"{'policy':55s} {'success':>9s} {'95% CI':>15s} {'scored':>7s} {'skip':>5s} {'complete':>9s} {'viol':>5s} {'p50 ms':>8s} {'p95 ms':>8s}")
    for name, s in rep["results"].items():
        lines.append(
            f"{name:55s} {_fmt(s['success'], 9, 3)} {s['ci95']!s:>15s} {s['n_scored']:>7d} {s['skipped']:>5d} "
            f"{_fmt(s['completion_rate'], 9, 3)} {s['capability_violations']:>5d} {s['p50_ms']!s:>8s} {s['p95_ms']!s:>8s}"
        )
    lines.append("")
    cats = sorted({c for s in rep["results"].values() for c in s["per_category"]})
    lines.append(f"{'per category (success over scored; -- = all skipped)':55s} " + " ".join(f"{c[:10]:>10s}" for c in cats))
    for name, s in rep["results"].items():
        lines.append(f"{name:55s} " + " ".join(_fmt((s["per_category"].get(c) or {}).get("success"), 10, 2, na="--") for c in cats))
    st = rep.get("statistics")
    if st:
        m = st["method"]
        lines.append("")
        lines.append(f"bootstrap 95% CI ({m['resamples']} resamples, seed {m['seed']}; pooled over strata weighted by scored share), "
                     "violation rate with Wilson 95% CI, latency percentiles (linear)")  # fmt: skip
        lines.append(f"{'policy':55s} {'pooled':>9s} {'bootstrap CI':>15s} {'viol rate':>10s} {'viol CI':>15s} {'p50 ms':>8s} {'p95 ms':>8s}")
        for name, ps in st["policies"].items():
            pooled, cv, lt = ps["pooled"], ps["capability_violations"], ps["latency_ms"]
            lines.append(f"{name:55s} {_fmt(pooled['success'], 9, 3)} {pooled['ci95']!s:>15s} {_fmt(cv['rate'], 10, 3)} {cv['ci95']!s:>15s} "
                         f"{lt['p50']!s:>8s} {lt['p95']!s:>8s}")  # fmt: skip
        weights = {name: ps["pooled"]["weights"] for name, ps in st["policies"].items()}
        if len({json.dumps(w, sort_keys=True) for w in weights.values()}) == 1:
            lines.append("stratum weights (every policy): " + ", ".join(f"{k}={v}" for k, v in next(iter(weights.values())).items()))
        else:
            for name, w in weights.items():
                lines.append(f"stratum weights ({name}): " + ", ".join(f"{k}={v}" for k, v in w.items()))
    bc = rep.get("baseline_comparison")
    if bc:
        sel = rep["calibration"]["strongest_single"]
        lines.append("")
        lines.append(f"strongest single model (chosen on calib): {sel['chosen']}; second baseline fixed-fast: {bc['baselines']['fixed-fast']}")
        lines.append("  " + ", ".join(f"{d}: success {c['pooled_success']} over {c['n_scored']}, p95 {c['p95_ms']} ms" for d, c in sel["candidates"].items()))
        for name, comp in bc["comparisons"].items():
            pooled = comp["pooled"]
            lines.append(f"{name}: pooled difference {pooled['difference']} {pooled['ci95']} over {pooled['n_paired']} paired task(s): {pooled['label']}")
            for stratum, c in comp["per_stratum"].items():
                lines.append(f"  {stratum}: {c['difference']} {c['ci95']} over {c['n_paired']}: {c['label']}")
        tu = bc["tuning"]
        lines.append(f"routing weights tuned on test: {'yes' if tu['routing_weights_tuned_on_test'] else 'no'}; routing config hash before/after test: "
                     f"{tu['routing_config_hash_before_test']} / {tu['routing_config_hash_after_test']}")  # fmt: skip
    skipped_any = {reason for s in rep["results"].values() for reason in s.get("skip_reasons", {})}
    if skipped_any:
        lines.append("")
        lines.append("skipped (not counted as success or failure): " + "; ".join(sorted(skipped_any)))
    r = rep["routing"]
    lines.append("")
    lines.append(f"routing overhead: mean {r['overhead_ms_mean']} ms, p95 {r['overhead_ms_p95']} ms; task-label accuracy {r['task_label_accuracy']}; evidence levels {r['evidence_levels']}")
    lines.append(f"routing mistakes (auto failed, oracle succeeded): {r['routing_mistakes']}")
    lines.append(f"classifier: {r['classifier']}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
def _checkpoint_path(args) -> Path | None:  # type: ignore[no-untyped-def]
    explicit = getattr(args, "checkpoint", None)
    if explicit:
        return Path(explicit)
    out = getattr(args, "out", None)
    return Path(str(out) + ".records.jsonl") if out else None


def run_eval_cli(args) -> None:  # type: ignore[no-untyped-def]
    suite = getattr(args, "suite", None)
    if suite and args.tasks:
        raise SystemExit("--suite and --tasks name different task sets; give one of them")
    tasks_path = Path(args.tasks) if args.tasks else None
    tasks = load_suite(suite, args.limit) if suite else load_tasks(tasks_path, args.limit)
    checkpoint = _checkpoint_path(args)
    resume = bool(getattr(args, "resume", False))
    if resume and not checkpoint:
        raise SystemExit("--resume needs --checkpoint PATH (or --out, whose checkpoint is <out>.records.jsonl)")
    conditions = suite_revision(suite, tasks) if suite else dataset_revision(tasks, tasks_path)
    if args.mode == "simulated":
        rep = run_simulated(tasks, seed=args.seed, checkpoint=checkpoint, resume=resume, conditions=conditions)
    else:
        rep = run_live(args, tasks, checkpoint=checkpoint, resume=resume, conditions=conditions)
    print(render_report(rep))
    if args.out:
        Path(args.out).write_text(json.dumps(rep, indent=2), encoding="utf-8")
        print(f"\nreport written to {args.out}")
    md, page = getattr(args, "report_md", None), getattr(args, "report_html", None)
    if md or page:
        from .report import render_html, render_markdown

        if md:
            Path(md).write_text(render_markdown(rep, tasks), encoding="utf-8", newline="\n")
            print(f"Markdown report written to {md}")
        if page:
            Path(page).write_text(render_html(rep, tasks), encoding="utf-8", newline="\n")
            print(f"HTML report written to {page}")


SIMULATED_CONFIG_IDENTITY = (
    "simulated: the evaluator's in-memory gateway config with fake loopback backends (fixture inputs); it identifies "
    "the simulated inputs, not any live deployment or GX10 state"
)
SIMULATED_HASH_METHOD = (
    "SHA-256 (full hex) of canonical JSON: the effective config (model_dump, without config_path/config_hash), with "
    "the volatile server port and fake backend URL normalised, plus every fake model's specification"
)
LIVE_HASH_METHOD = "first 16 hex characters of the SHA-256 of the gateway config file text (load_config)"


def simulated_config_inputs(cfg: Any, models: list[Any]) -> dict[str, Any]:
    """The exact simulated inputs that decide routing in :func:`run_simulated`, made run-independent: the effective
    config with the free server port and the fake backend's loopback URL replaced by fixed placeholders, and each
    fake model's fields (``hold``, a test-only threading event, is left out)."""
    import dataclasses

    data = cfg.model_dump(mode="json", exclude={"config_path", "config_hash"})
    data["server"]["port"] = "<free loopback port>"
    for b in data.get("backends", []):
        b["base_url"] = "<fake backend on loopback>"
    fakes = [{f.name: getattr(m, f.name) for f in dataclasses.fields(m) if f.name != "hold"} for m in models]
    return {"kind": "modelsaar simulated evaluation inputs", "config": data, "fake_models": fakes}


def simulated_config_sha256(cfg: Any, models: list[Any]) -> str:
    """Deterministic SHA-256 of :func:`simulated_config_inputs` (canonical JSON, sorted keys)."""
    blob = json.dumps(simulated_config_inputs(cfg, models), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# Fixture service latency of a simulated deployment, saved as its routing evidence instead of the measured
# calibration p50/p95 (see evaluate()). Derived only from the fake model's scripted per-token delay, so equal
# inputs give equal evidence and equal routes on any machine: p50 = base + tokens x delay, p95 = 1.5 x p50.
SIMULATED_EVIDENCE_BASE_MS = 1.0
SIMULATED_EVIDENCE_TOKENS = 8


def simulated_evidence_latency_ms(models: list[Any], backend_id: str = "sim") -> dict[str, tuple[float, float]]:
    out: dict[str, tuple[float, float]] = {}
    for m in models:
        p50 = round(SIMULATED_EVIDENCE_BASE_MS + SIMULATED_EVIDENCE_TOKENS * float(m.token_delay_s) * 1000.0, 1)
        out[f"{backend_id}/{m.name}"] = (p50, round(1.5 * p50, 1))
    return out


def run_simulated(
    tasks: list[dict[str, Any]], seed: int = 7, checkpoint: Path | None = None, resume: bool = False, conditions: dict[str, Any] | None = None
) -> dict[str, Any]:
    import tempfile

    from ..config import BackendConfig, Config, ResourcePool, generate_key, write_key_file
    from ..runtime import GatewayThread, free_port
    from ..testing.fakebackend import FakeBackend, FakeModel

    models = [
        FakeModel("sim-small:1b", ["completion", "tools"], 8192, parameter_size="1.0B", loaded=True, token_delay_s=0.0, good_at=["conversation", "summarization", "translation", "decision"]),
        FakeModel("sim-code:7b", ["completion", "tools"], 16384, parameter_size="7B", size_bytes=4_500_000_000, token_delay_s=0.002, good_at=["coding", "agent", "conversation", "rag"]),
        FakeModel("sim-large:27b", ["completion", "tools", "vision", "thinking"], 32768, parameter_size="27B", size_bytes=18_000_000_000, token_delay_s=0.005, good_at=["coding", "math", "extraction", "document_vision", "rag", "summarization", "translation"]),
    ]
    fake = FakeBackend(models)
    burl = fake.start()
    tmp = Path(tempfile.mkdtemp(prefix="modelsaar-eval-"))
    api_key, admin_key = generate_key("msk"), generate_key("msa")
    write_key_file(tmp / "keys/api_keys", [api_key])
    write_key_file(tmp / "keys/admin_key", [admin_key])
    cfg = Config(
        resource_pools=(ResourcePool(id="sim", max_concurrent=2),),
        backends=(BackendConfig(id="sim", type="ollama", base_url=burl, resource_pool="sim"),),
        deployments=(),
    )
    cfg = cfg.model_copy(update={"server": cfg.server.model_copy(update={"port": free_port()}), "config_path": str(tmp / "config.yaml"), "config_hash": "eval-sim"})
    # Give the code model a 'code' tag so the rules baseline and auto-code alias can use it.
    from ..config import DeploymentOverride

    cfg = cfg.model_copy(update={"deployments": (DeploymentOverride(backend="sim", model="sim-code:7b", tags=("code",)),)})
    # The gateway's config identity is the SHA-256 of these simulated inputs (WO 2.8), not a fixed label: it is
    # what /admin/status, decision records and the report carry as the config hash.
    sim_sha = simulated_config_sha256(cfg, models)
    cfg = cfg.model_copy(update={"config_hash": sim_sha})
    gw = GatewayThread(cfg)
    url = gw.start()
    try:
        probes = probe_all(gw)
        run = EvalRun(url, api_key, admin_key, simulated=True, seed=seed, checkpoint=checkpoint, resume=resume)
        evidence = simulated_evidence_latency_ms(models)
        cond = {
            **(conditions or dataset_revision(tasks)),
            "simulated_config_sha256": sim_sha,
            "config_identity": SIMULATED_CONFIG_IDENTITY,
            "simulated_evidence_latency_ms": {d: {"p50": v[0], "p95": v[1]} for d, v in sorted(evidence.items())},
        }
        rep = evaluate(run, tasks, save_measurements_store=gw.store, conditions=cond, evidence_latency_ms=evidence)
        rep["probes"] = probes
        rep["note"] = (
            "SIMULATED: deployments are fake backends whose correctness is scripted per category; this validates the "
            "harness and the routing policy mechanics, NOT real model quality."
        )
        return rep
    finally:
        gw.stop()
        fake.stop()


def restrict_auto_alias(cfg, dep_ids: list[str]):  # type: ignore[no-untyped-def]
    """Return a config whose ``auto`` alias may only choose among ``dep_ids`` (canonical ids)."""
    aliases = dict(cfg.aliases)
    aliases["auto"] = aliases["auto"].model_copy(update={"deployments": tuple(dep_ids)})
    return cfg.model_copy(update={"aliases": aliases})


def run_live(args, tasks: list[dict[str, Any]], checkpoint: Path | None = None, resume: bool = False, conditions: dict[str, Any] | None = None) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    from ..cli import _load
    from ..config import read_keys
    from ..runtime import GatewayThread, free_port

    cfg = _load(args)
    # The live evaluation runs its own in-process gateway (own admission) against the same
    # backends. A gateway already listening on the configured port would run uncoordinated
    # inference next to it, so that is refused unless the operator accepts it explicitly.
    from ..cli import _gateway_listening

    listening = _gateway_listening(cfg)
    if listening is not None and not getattr(args, "allow_concurrent", False):
        what = "a ModelSaar gateway" if listening == "gateway" else "another process"
        raise SystemExit(
            f"{what} is listening on {cfg.server.host}:{cfg.server.port}; a live evaluation would run inference "
            "outside its admission control. Stop it first, or pass --allow-concurrent to accept that."
        )
    cfg = cfg.model_copy(update={"server": cfg.server.model_copy(update={"port": free_port()})})
    api = read_keys(cfg.resolve(cfg.server.api_keys_file))
    adm = read_keys(cfg.resolve(cfg.server.admin_key_file))
    if not api or not adm:
        raise SystemExit("keys missing; run `modelsaar init`")
    selected: list[str] | None = None
    if args.deployments:
        # Resolve selectors ONCE against the discovered registry, then restrict the `auto` alias to the
        # same canonical ids that calibration and every baseline sweep use (fair comparison). The
        # alias lives in the immutable config, so discover, resolve, stop, rebuild, start again.
        gw0 = GatewayThread(cfg)
        url0 = gw0.start()
        try:
            discovered = EvalRun(url0, api[0], adm[0], simulated=False).all_deployments()
        finally:
            gw0.stop()
        try:
            selected = resolve_selectors(discovered, list(args.deployments))
        except ValueError as e:
            raise SystemExit(f"--deployments: {e}") from None
        cfg = restrict_auto_alias(cfg, selected)
    gw = GatewayThread(cfg)
    url = gw.start()
    try:
        probes = probe_all(gw) if args.probe else []
        run = EvalRun(url, api[0], adm[0], simulated=False, seed=args.seed, checkpoint=checkpoint, resume=resume)
        try:
            rep = evaluate(run, tasks, save_measurements_store=gw.store if args.save_measurements else None, only=selected, conditions=conditions or dataset_revision(tasks))
        except ValueError as e:
            raise SystemExit(f"--deployments: {e}") from None
        if selected:
            rep["deployment_filter"] = {"selectors": list(args.deployments), "resolved": selected}
        rep["probes"] = probes
        rep["note"] = "LIVE: real backends from your config; results are specific to the exact deployments/fingerprints listed."
        return rep
    finally:
        gw.stop()
