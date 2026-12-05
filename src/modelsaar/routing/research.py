"""Measured evidence for web-research requests: did the model execute a fresh search, and were its
cited claims supported?

A request the user states as research ("do deep web research on …", "… with sources") is only served
well by a deployment that (a) actually calls the search tool instead of answering from memory and
(b) reports what the sources say. Neither follows from a model's size, its name, or how well it writes
code, so for the ``research`` task label routing uses exactly one kind of evidence: counts from real
trials that an operator ran and imported, bound to the deployment's fingerprint.

Nothing in this module produces a measurement. It validates counts that were given to it, computes the
scores from them with the arithmetic documented below, and says plainly when there is nothing usable
(missing, another fingerprint, stale, too few trials, one component not measured). A deployment without
usable evidence is ranked on its labelled prior like any unmeasured task — never on a number made up
here, and never on its measured quality at some other task.

Scores (all in 0..1), from the counts of one import:

* ``search_execution`` = trials in which a fresh web search was executed / trials
* ``citation_accuracy`` = checked claims that the cited source supported / checked claims (pooled)
* ``joint`` — the number used for ranking — by the best data given:
    - ``per_trial``: mean over trials of ``supported/checked`` for a trial that searched and had at least
      one checked claim, and 0 for any other trial. A good citation record cannot hide answers given
      without searching, and the reverse.
    - ``pass_count``: ``joint_successes / trials``, where the operator counted the trials that searched
      *and* passed their own citation bar.
    - ``product_of_rates``: ``search_execution * citation_accuracy``, when only totals are known. Treats
      the two as independent across trials; labelled as such.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

RESEARCH = "research"
# measurements.source of operator-imported counts. Only rows with this source and a ``research`` block in
# their conditions are research evidence; an eval-harness or learned row for the same label is not.
IMPORT_SOURCE = "import"
FILE_VERSION = 1
MAX_TRIALS = 100_000
MAX_CLAIMS = 10_000_000
_PROTOCOL_KEYS = ("harness", "search_tool", "dataset", "checker", "notes")
_FUTURE_SKEW_S = 24 * 3600.0


class InvalidMeasurement(ValueError):
    """The file or stored row does not describe a valid research measurement. The message names the field."""


def _count(v: Any, name: str, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise InvalidMeasurement(f"{name} must be a whole number (got {v!r})")
    if not 0 <= v <= hi:
        raise InvalidMeasurement(f"{name} must be between 0 and {hi} (got {v})")
    return v


def wilson(k: float, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """95 % Wilson score interval for ``k`` successes in ``n`` independent trials; None when n == 0.

    ``k`` may be fractional: for a mean of per-trial scores that each lie in 0..1 (``k`` = their sum) the
    interval is conservative, because no such score varies more than a 0/1 outcome with the same mean. It
    never collapses to a point: five perfect trials give 0.57..1.00, not 1.00..1.00."""
    if n <= 0:
        return None
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


@dataclass
class Counts:
    trials: int
    search_executed: int
    claims_checked: int
    claims_supported: int
    joint: float
    joint_method: str  # per_trial | pass_count | product_of_rates
    joint_successes: int | None = None

    @property
    def search_execution(self) -> float:
        return self.search_executed / self.trials

    @property
    def citation_accuracy(self) -> float | None:
        return self.claims_supported / self.claims_checked if self.claims_checked else None

    def stored(self) -> dict[str, Any]:
        """The block kept in ``measurements.conditions["research"]``: the counts as given plus the joint
        score computed from them at import (recomputable from the counts for the two total-based methods)."""
        d: dict[str, Any] = {
            "trials": self.trials, "search_executed": self.search_executed, "claims_checked": self.claims_checked,
            "claims_supported": self.claims_supported, "joint": round(self.joint, 6), "joint_method": self.joint_method,
        }  # fmt: skip
        if self.joint_successes is not None:
            d["joint_successes"] = self.joint_successes
        return d


def _from_trials(rows: Any) -> Counts:
    if not isinstance(rows, list) or not rows:
        raise InvalidMeasurement("trials must be a non-empty list of per-trial records")
    if len(rows) > MAX_TRIALS:
        raise InvalidMeasurement(f"trials has {len(rows)} records; at most {MAX_TRIALS}")
    searched = checked = supported = 0
    scores: list[float] = []
    seen: dict[str, int] = {}
    for i, r in enumerate(rows, 1):
        if not isinstance(r, dict):
            raise InvalidMeasurement(f"trials[{i}] must be an object")
        extra = set(r) - {"id", "searched", "claims_checked", "claims_supported"}
        if extra:
            raise InvalidMeasurement(f"trials[{i}] has unknown key(s) {sorted(extra)}")
        tid = r.get("id")
        if tid is not None and tid != "":
            if isinstance(tid, bool) or not isinstance(tid, (str, int)) or len(str(tid)) > 200:
                raise InvalidMeasurement(f"trials[{i}].id must be a short text or number label")
            key = str(tid).strip()
            if key in seen:
                raise InvalidMeasurement(f"trials[{i}].id {key!r} repeats trials[{seen[key]}].id: the same trial would be counted twice")
            if key:
                seen[key] = i
        if not isinstance(r.get("searched"), bool):
            raise InvalidMeasurement(f"trials[{i}].searched must be true or false")
        c = _count(r.get("claims_checked"), f"trials[{i}].claims_checked", MAX_CLAIMS)
        s = _count(r.get("claims_supported"), f"trials[{i}].claims_supported", MAX_CLAIMS)
        if s > c:
            raise InvalidMeasurement(f"trials[{i}]: claims_supported ({s}) exceeds claims_checked ({c})")
        searched += r["searched"]
        checked += c
        supported += s
        scores.append(s / c if r["searched"] and c else 0.0)
    n = len(scores)
    return Counts(n, searched, checked, supported, sum(scores) / n, "per_trial")


def _from_totals(c: Any) -> Counts:
    if not isinstance(c, dict):
        raise InvalidMeasurement("counts must be an object")
    extra = set(c) - {"trials", "search_executed", "claims_checked", "claims_supported", "joint_successes"}
    if extra:
        raise InvalidMeasurement(f"counts has unknown key(s) {sorted(extra)}")
    for k in ("trials", "search_executed", "claims_checked", "claims_supported"):
        if k not in c:
            raise InvalidMeasurement(f"counts.{k} is required")
    n = _count(c["trials"], "counts.trials", MAX_TRIALS)
    if n < 1:
        raise InvalidMeasurement("counts.trials must be at least 1")
    k = _count(c["search_executed"], "counts.search_executed", MAX_TRIALS)
    checked = _count(c["claims_checked"], "counts.claims_checked", MAX_CLAIMS)
    supported = _count(c["claims_supported"], "counts.claims_supported", MAX_CLAIMS)
    if k > n:
        raise InvalidMeasurement(f"counts.search_executed ({k}) exceeds counts.trials ({n})")
    if supported > checked:
        raise InvalidMeasurement(f"counts.claims_supported ({supported}) exceeds counts.claims_checked ({checked})")
    if c.get("joint_successes") is not None:
        j = _count(c["joint_successes"], "counts.joint_successes", MAX_TRIALS)
        if j > k:
            raise InvalidMeasurement(f"counts.joint_successes ({j}) exceeds counts.search_executed ({k}): a joint success is a trial that searched")
        return Counts(n, k, checked, supported, j / n, "pass_count", joint_successes=j)
    return Counts(n, k, checked, supported, (k / n) * (supported / checked) if checked else 0.0, "product_of_rates")


def counts_from_stored(block: Any) -> Counts:
    """Re-validate a stored ``conditions["research"]`` block. A row someone edited by hand, or one written
    by another version, is refused here instead of being ranked on."""
    if not isinstance(block, dict):
        raise InvalidMeasurement("no research block")
    method = block.get("joint_method")
    totals = {k: block.get(k) for k in ("trials", "search_executed", "claims_checked", "claims_supported")}
    if method == "pass_count":
        totals["joint_successes"] = block.get("joint_successes")
    c = _from_totals(totals)
    if method == "per_trial":
        j = block.get("joint")
        if isinstance(j, bool) or not isinstance(j, (int, float)) or not math.isfinite(j) or not 0.0 <= j <= 1.0:
            raise InvalidMeasurement("stored joint score is not a number in 0..1")
        if j > c.search_execution + 1e-9:
            raise InvalidMeasurement("stored per-trial joint score exceeds the search-execution rate")
        return Counts(c.trials, c.search_executed, c.claims_checked, c.claims_supported, float(j), "per_trial")
    if method not in ("pass_count", "product_of_rates"):
        raise InvalidMeasurement(f"unknown joint_method {method!r}")
    return c


@dataclass
class ParsedFile:
    deployment: str
    fingerprint: str
    measured_at: float
    counts: Counts
    protocol: dict[str, str] = field(default_factory=dict)
    digest: str = ""

    def measurement(self) -> dict[str, Any]:
        """The row for ``Store.save_measurement`` (existing ``measurements`` table; task ``research``)."""
        return {
            "task": RESEARCH, "quality": self.counts.joint, "samples": self.counts.trials, "source": IMPORT_SOURCE,
            "measured_at": self.measured_at,
            "conditions": {"research": self.counts.stored(), "protocol": self.protocol, "file_sha256": self.digest, "imported_at": round(time.time())},
        }  # fmt: skip


def parse_file(data: Any, now: float | None = None) -> ParsedFile:
    """Validate a research measurement file (already parsed from YAML or JSON). Strict: unknown keys, wrong
    types and impossible counts are refused with the field's name; nothing is guessed or defaulted."""
    if not isinstance(data, dict):
        raise InvalidMeasurement("the file must contain one mapping")
    extra = set(data) - {"research_measurement", "deployment", "fingerprint", "measured_at", "protocol", "trials", "counts"}
    if extra:
        raise InvalidMeasurement(f"unknown key(s) {sorted(extra)}")
    if data.get("research_measurement") != FILE_VERSION or isinstance(data.get("research_measurement"), bool):
        raise InvalidMeasurement(f"research_measurement must be {FILE_VERSION} (the file format version)")
    dep, fp = data.get("deployment"), data.get("fingerprint")
    if not isinstance(dep, str) or "/" not in dep or len(dep) > 300:
        raise InvalidMeasurement("deployment must be a deployment id such as backend/model (see `modelsaar discover`)")
    if not isinstance(fp, str) or not fp.strip() or len(fp) > 200:
        raise InvalidMeasurement("fingerprint is required: copy it from `modelsaar research template <deployment>`")
    when = data.get("measured_at")
    if isinstance(when, datetime):
        dt = when
    elif isinstance(when, str):
        try:
            dt = datetime.fromisoformat(when.strip().replace("Z", "+00:00"))
        except ValueError:
            raise InvalidMeasurement("measured_at must be an ISO 8601 date and time with a UTC offset, e.g. 2026-12-05T10:30:00+08:00") from None
    else:
        raise InvalidMeasurement("measured_at is required: when the trials were run (ISO 8601 with a UTC offset)")
    if dt.tzinfo is None:
        raise InvalidMeasurement("measured_at needs a UTC offset (e.g. +08:00 or Z), so that its age is not a guess")
    measured_at = dt.timestamp()
    now = time.time() if now is None else now
    if measured_at > now + _FUTURE_SKEW_S:
        raise InvalidMeasurement("measured_at is in the future")
    if ("trials" in data) == ("counts" in data):
        raise InvalidMeasurement("give exactly one of `trials` (per-trial records, preferred) or `counts` (totals)")
    counts = _from_trials(data["trials"]) if "trials" in data else _from_totals(data["counts"])
    protocol: dict[str, str] = {}
    raw = data.get("protocol") or {}
    if not isinstance(raw, dict):
        raise InvalidMeasurement("protocol must be a mapping of short text labels")
    for k, v in raw.items():
        if k not in _PROTOCOL_KEYS:
            raise InvalidMeasurement(f"protocol.{k} is not a known label (use {', '.join(_PROTOCOL_KEYS)})")
        if not isinstance(v, str) or len(v) > 500:
            raise InvalidMeasurement(f"protocol.{k} must be text of at most 500 characters")
        protocol[k] = v
    digest = hashlib.sha256(json.dumps(data, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()
    return ParsedFile(dep, fp.strip(), measured_at, counts, protocol, digest)


@dataclass
class Evidence:
    """What routing may conclude about one deployment's research ability right now."""

    status: str  # usable | missing | other_fingerprint | stale | thin | incomplete | invalid
    why: str
    counts: Counts | None = None
    age_days: float | None = None

    @property
    def usable(self) -> bool:
        return self.status == "usable"

    @property
    def quality(self) -> float | None:
        return self.counts.joint if self.usable and self.counts else None

    @property
    def uncertainty(self) -> float:
        """Same convention as every measured task: 1/sqrt(samples), capped at 0.5."""
        return min(0.5, 1.0 / math.sqrt(self.counts.trials)) if self.counts and self.counts.trials else 0.5

    def as_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"status": self.status, "used_for_ranking": self.usable, "why": self.why}
        c = self.counts
        if c is None:
            return d
        iv = lambda k, n: None if wilson(k, n) is None else [round(x, 3) for x in wilson(k, n)]  # type: ignore[union-attr]  # noqa: E731
        d.update({
            "trials": c.trials,
            "search_execution": {"rate": round(c.search_execution, 3), "executed": c.search_executed, "trials": c.trials, "interval95": iv(c.search_executed, c.trials)},
            "citation_accuracy": {
                "rate": None if c.citation_accuracy is None else round(c.citation_accuracy, 3), "supported": c.claims_supported, "checked": c.claims_checked,
                "interval95": iv(c.claims_supported, c.claims_checked),
            },
            "joint": {"score": round(c.joint, 3), "method": c.joint_method},
            "age_days": self.age_days,
        })  # fmt: skip
        # An interval for the joint score only where one can be stated honestly: a pass count is a
        # proportion; a mean of per-trial scores in 0..1 is bounded by the proportion interval at that mean.
        # A product of two pooled rates gets none — read the two component intervals instead.
        if c.joint_method == "pass_count":
            d["joint"].update({"successes": c.joint_successes, "interval95": iv(c.joint_successes or 0, c.trials)})
        elif c.joint_method == "per_trial":
            d["joint"].update({"interval95": iv(c.joint * c.trials, c.trials), "interval_note": "Wilson at the mean; conservative for per-trial scores in 0..1"})
        return d


def assess(measurement: Any, other_fingerprints: int, min_trials: int, max_age_days: float, now: float | None = None) -> Evidence:
    """Decide whether a deployment's stored ``research`` measurement (``registry.Measurement`` or None) may
    be used for ranking. Every reason for "no" is a status of its own, with a sentence an operator can act on."""
    m = measurement
    block = (m.conditions or {}).get("research") if m is not None else None
    if m is None or str(m.source) != IMPORT_SOURCE or block is None:
        if other_fingerprints:
            return Evidence(
                "other_fingerprint",
                "a research measurement exists for another fingerprint of this deployment: the model or its serving configuration changed since the trials; measure again",
            )
        return Evidence("missing", "no search-execution and citation-accuracy measurement was imported for this deployment's current fingerprint")
    try:
        c = counts_from_stored(block)
    except InvalidMeasurement as e:
        return Evidence("invalid", f"the stored measurement is not valid ({e}); import it again")
    now = time.time() if now is None else now
    if not m.measured_at or not math.isfinite(float(m.measured_at)):
        return Evidence("invalid", "the stored measurement has no measurement date; import it again", c)
    age = (now - float(m.measured_at)) / 86400.0
    if age < -_FUTURE_SKEW_S / 86400.0:
        return Evidence("invalid", "the stored measurement is dated in the future; import it again", c, round(age, 1))
    age_days = round(max(0.0, age), 1)
    if c.claims_checked == 0:
        return Evidence("incomplete", "citation accuracy was not measured (no checked claims): both components are required", c, age_days)
    if c.trials < min_trials:
        return Evidence("thin", f"{c.trials} trial(s) is fewer than routing.research.min_trials={min_trials}: too few to rank on", c, age_days)
    if age > max_age_days:
        return Evidence("stale", f"measured {age_days} days ago, older than routing.research.max_age_days={max_age_days:g}: measure again", c, age_days)
    return Evidence("usable", f"{c.trials} trials, measured {age_days} days ago, bound to the current fingerprint", c, age_days)
