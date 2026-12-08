"""Optional PII redaction of text sent to a cloud deployment (ADR-002 section 5, WO 4.5).

It applies **only** to the body of a request that local_first_burst escalated to a ``locality: cloud``
deployment, after escalation is decided and before anything is sent. Local requests are never redacted.

Modes (``burst.pii_redaction``):

* ``off`` (default): nothing is redacted.
* ``builtin``: standard library only, for a small documented set. It makes no claim of complete coverage:
  * ``email``: an address of the form ``local@domain.tld``;
  * ``phone``: an international number written with ``+`` and 7 to 15 digits, or a grouped national number
    such as ``(555) 123-4567`` or ``555-123-4567`` (separators required: bare digit runs are not matched);
  * ``payment_card``: 13 to 19 digits, optionally grouped by single spaces or hyphens, that pass the Luhn check;
  * ``iban``: a country code from the ISO 13616 registry, its two check digits and the rest of the country's
    registered length (optionally grouped by spaces), passing the mod-97 check.
* ``engine``: a pluggable ``RedactionEngine`` loaded on first use from ``modelsaar.pii_engine``, which needs the
  optional ``pii`` extra. Core never imports that module.

What is redacted: message ``content`` strings, ``text`` content parts, ``reasoning_content`` and the
``arguments`` strings of assistant ``tool_calls``. Tool definitions and JSON schemas (``tools``,
``response_format``) pass unchanged. Parts that cannot be redacted (images, audio, video) are never dropped:
with ``require_redaction: true`` they make the dispatch fail with 422; otherwise they are sent as they are and
the record says so. With ``require_redaction: true`` a missing engine, an engine error or ``pii_redaction: off``
is also a 422, so the request is never sent unredacted; without it, a missing or failing engine falls back to
``builtin`` and the record says so.

Only counts per entity type are recorded, never matched text.
"""

from __future__ import annotations

import copy
import importlib
import re
from typing import Any, Protocol

ENTITY_TYPES = ("email", "phone", "payment_card", "iban")
UNREDACTABLE_PARTS = ("image_url", "input_audio", "video_url")
# Placeholders contain no digits, quotes or backslashes: replacing a value inside a JSON string (tool-call
# arguments) keeps it valid JSON, and a later pattern cannot match inside an earlier placeholder.
PLACEHOLDER = {t: f"[REDACTED:{t}]" for t in ENTITY_TYPES}

_EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}(?![\w-])")
_IBAN = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}[0-9]{2}(?: ?[A-Z0-9]){11,30}(?![A-Za-z0-9])")
_CARD = re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])")
_PHONE = re.compile(
    r"(?<![\w+])(?:"
    r"\+\d{1,3}(?:[ .-]?\(?\d{1,4}\)?){2,5}"  # international: +CC then groups
    r"|\(\d{3}\) ?\d{3}[ .-]\d{4}"  # (555) 123-4567
    r"|\d{3}[ .-]\d{3}[ .-]\d{4}"  # 555-123-4567
    r")(?![\w])"
)


def luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def iban_ok(raw: str) -> bool:
    s = raw.replace(" ", "")
    if not 15 <= len(s) <= 34 or not s[:2].isalpha() or not s[2:4].isdigit():
        return False
    moved = s[4:] + s[:4]
    return int("".join(str(int(c, 36)) for c in moved)) % 97 == 1


def _sub(rx: re.Pattern[str], kind: str, text: str, counts: dict[str, int], valid: Any = None) -> str:
    def one(m: re.Match[str]) -> str:
        if valid is not None and not valid(m.group(0)):
            return m.group(0)
        counts[kind] = counts.get(kind, 0) + 1
        return PLACEHOLDER[kind]

    return rx.sub(one, text)


# IBAN length per country (ISO 13616 registry). A country not listed here is not recognised.
IBAN_LENGTHS = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22, "BH": 22, "BR": 29, "BY": 28,
    "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22, "DK": 18, "DO": 28, "EE": 20, "EG": 29, "ES": 24, "FI": 18,
    "FO": 18, "FR": 27, "GB": 22, "GE": 22, "GI": 23, "GL": 18, "GR": 27, "GT": 28, "HR": 21, "HU": 28, "IE": 22,
    "IL": 23, "IQ": 23, "IS": 26, "IT": 27, "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LC": 32, "LI": 21, "LT": 20,
    "LU": 20, "LV": 21, "MC": 27, "MD": 24, "ME": 22, "MK": 19, "MR": 27, "MT": 31, "MU": 30, "NL": 18, "NO": 15,
    "PK": 24, "PL": 28, "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22, "SA": 24, "SC": 31, "SE": 24, "SI": 19,
    "SK": 24, "SM": 27, "ST": 25, "SV": 28, "TL": 23, "TN": 24, "TR": 26, "UA": 29, "VA": 22, "VG": 24, "XK": 20,
}


def _sub_iban(text: str, counts: dict[str, int]) -> str:
    """IBANs: exactly the country's registered length (spaces between characters allowed), ending at a word
    boundary, and passing mod-97. The pattern may run on into a following upper-case word or number group;
    that remainder is kept."""

    def one(m: re.Match[str]) -> str:
        s = m.group(0)
        want = IBAN_LENGTHS.get(s[:2])
        if want is None:
            return s
        seen = end = 0
        while end < len(s) and seen < want:
            seen += s[end] != " "
            end += 1
        if seen != want or (end < len(s) and s[end] != " ") or not iban_ok(s[:end]):
            return s
        counts["iban"] = counts.get("iban", 0) + 1
        return PLACEHOLDER["iban"] + s[end:]

    return _IBAN.sub(one, text)


def _phone_ok(s: str) -> bool:
    n = sum(c.isdigit() for c in s)
    return 7 <= n <= 15


def redact_builtin(text: str) -> tuple[str, dict[str, int]]:
    """Redact the built-in entity set from ``text``. Returns the new text and counts per entity type."""
    counts: dict[str, int] = {}
    text = _sub(_EMAIL, "email", text, counts)
    text = _sub_iban(text, counts)
    text = _sub(_CARD, "payment_card", text, counts, lambda s: luhn_ok(re.sub(r"[ -]", "", s)))
    text = _sub(_PHONE, "phone", text, counts, _phone_ok)
    return text, counts


# --------------------------------------------------------------------------- #
# Pluggable engines (optional extra `pii`)
# --------------------------------------------------------------------------- #
class RedactionEngine(Protocol):
    """A heavier redactor. ``redact`` returns the redacted text and counts per entity type (names are the
    engine's own); it must never return or log the matched values."""

    name: str

    def redact(self, text: str) -> tuple[str, dict[str, int]]: ...


class EngineUnavailable(Exception):
    pass


ENGINE_MODULE = "modelsaar.pii_engine"
_engine: RedactionEngine | None = None


def load_engine() -> RedactionEngine:
    """The engine from ``modelsaar.pii_engine`` (``create()``), loaded once on first use. Raises
    ``EngineUnavailable`` when the module or its dependencies (the ``pii`` extra) cannot be imported."""
    global _engine
    if _engine is None:
        try:
            mod = importlib.import_module(ENGINE_MODULE)
            _engine = mod.create()
        except ImportError:
            raise EngineUnavailable("the pii extra is not installed") from None
        except Exception as e:  # noqa: BLE001 - an engine that cannot start is unavailable, whatever the cause
            raise EngineUnavailable(f"the redaction engine could not start ({type(e).__name__})") from None
    return _engine


def reset_engine() -> None:
    """Forget the loaded engine (tests)."""
    global _engine
    _engine = None


# --------------------------------------------------------------------------- #
# Applying redaction to a chat body
# --------------------------------------------------------------------------- #
class RedactionRefused(Exception):
    """``require_redaction`` is set and the body cannot be sent redacted. ``cause`` is metadata only."""

    def __init__(self, mode: str, cause: str, remedies: list[str]) -> None:
        super().__init__(cause)
        self.mode, self.cause, self.remedies = mode, cause, remedies


def _parts(body: dict[str, Any]) -> dict[str, int]:
    found: dict[str, int] = {}
    for m in body.get("messages") or []:
        content = m.get("content") if isinstance(m, dict) else None
        if isinstance(content, list):
            for p in content:
                t = p.get("type") if isinstance(p, dict) else None
                if t in UNREDACTABLE_PARTS:
                    found[t] = found.get(t, 0) + 1
    return found


def redact_chat_body(body: dict[str, Any], mode: str, require: bool) -> tuple[dict[str, Any], dict[str, Any]]:
    """The body to send to a cloud deployment and the decision-record entry (counts only). Raises
    ``RedactionRefused`` when ``require`` is set and the body cannot be sent redacted. ``body`` is not changed."""
    record: dict[str, Any] = {"mode": mode, "require_redaction": require}
    parts = _parts(body)
    if mode == "off":
        if require:
            raise RedactionRefused(mode, "pii_redaction is off but require_redaction is true",
                                   ["set burst.pii_redaction to builtin (or engine)", "set burst.require_redaction to false"])
        record["applied"] = False
        return body, record
    if parts and require:
        kinds = ", ".join(f"{k} ({n})" for k, n in sorted(parts.items()))
        raise RedactionRefused(mode, f"the request has parts that cannot be redacted: {kinds}",
                               ["remove the image, audio or video parts from the request", "set burst.require_redaction to false"])
    redact = redact_builtin
    if mode == "engine":
        try:
            engine = load_engine()
            redact = engine.redact
            record["engine"] = engine.name
        except EngineUnavailable as e:
            if require:
                raise RedactionRefused(mode, f"engine unavailable: {e}",
                                       ["install the pii extra (pip install 'modelsaar[pii]')", "set burst.pii_redaction to builtin",
                                        "set burst.require_redaction to false"]) from None
            record["fallback"] = f"engine unavailable ({e}); builtin used"
    counts: dict[str, int] = {}
    out = copy.deepcopy(body)

    def apply(text: str) -> str:
        nonlocal redact
        try:
            new, c = redact(text)
        except Exception as e:  # noqa: BLE001 - an engine failure must never send the text unredacted when required
            if require:
                raise RedactionRefused(mode, f"engine error ({type(e).__name__})",
                                       ["set burst.pii_redaction to builtin", "set burst.require_redaction to false"]) from None
            record["fallback"] = f"engine error ({type(e).__name__}); builtin used"
            redact = redact_builtin
            new, c = redact_builtin(text)
        for k, n in c.items():
            counts[k] = counts.get(k, 0) + int(n)
        return new

    for m in out.get("messages") or []:
        if not isinstance(m, dict):
            continue
        if isinstance(m.get("content"), str):
            m["content"] = apply(m["content"])
        elif isinstance(m.get("content"), list):
            for p in m["content"]:
                if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str):
                    p["text"] = apply(p["text"])
        if isinstance(m.get("reasoning_content"), str):
            m["reasoning_content"] = apply(m["reasoning_content"])
        for call in m.get("tool_calls") or []:
            fn = call.get("function") if isinstance(call, dict) else None
            if isinstance(fn, dict) and isinstance(fn.get("arguments"), str):
                fn["arguments"] = apply(fn["arguments"])
    record.update(applied=True, counts=dict(sorted(counts.items())))
    if parts:
        record["unredacted_parts"] = dict(sorted(parts.items()))
    unchanged = [k for k in ("tools", "response_format") if body.get(k)]
    if unchanged:
        record["passed_unchanged"] = unchanged
    return out, record
