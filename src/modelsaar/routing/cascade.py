"""Cascades: try the lower-overhead deployment first, escalate on a *structural* failure.

Opt-in per alias (``aliases.<name>.cascade.enabled``). Every stage is drawn from the deployments that
passed the same hard filters for this request, so a cascade can never weaken a requirement. Because the
gateway never switches models after a response is committed, a cascade exists only for **non-streaming**
requests (the first answer is complete before anything is sent to the client) and never inside a tool
round trip, a reasoning continuation or a pinned session.

Escalation triggers are deterministic checks of the answer's structure — truncated by the output limit,
empty, not the JSON that was requested, no tool call although one was required. They are not a quality
judgement: a fluent wrong answer is accepted, and no model's self-reported confidence is consulted.
The last stage's answer is returned as it is, even if it also fails a check; nothing is repaired.
"""

from __future__ import annotations

import json
from typing import Any

TRIGGERS = ("length", "empty", "invalid_json", "missing_tool_call")
_JSON_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}


def acceptance_problem(request: dict[str, Any], response: dict[str, Any], triggers: tuple[str, ...]) -> str | None:
    """Return the trigger (with a short reason) that this answer hits, or None when it is accepted."""
    choice = (response.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    content = msg.get("content")
    text = content if isinstance(content, str) else ""
    calls = msg.get("tool_calls") or []
    if "length" in triggers and choice.get("finish_reason") == "length":
        return "length: the answer was cut off by the output limit"
    if "empty" in triggers and not text.strip() and not calls:
        return "empty: no content and no tool call"
    tc = request.get("tool_choice")
    if "missing_tool_call" in triggers and (tc == "required" or isinstance(tc, dict)) and not calls:
        return "missing_tool_call: a tool call was required and none was returned"
    rf = request.get("response_format") if isinstance(request.get("response_format"), dict) else {}
    if "invalid_json" in triggers and rf.get("type") in ("json_object", "json_schema") and not calls:
        try:
            doc = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return "invalid_json: the content is not valid JSON"
        schema = (rf.get("json_schema") or {}).get("schema") if rf.get("type") == "json_schema" else {"type": "object"}
        if isinstance(schema, dict):
            want = _JSON_TYPES.get(str(schema.get("type")))
            if want and (not isinstance(doc, want) or (want is not bool and isinstance(doc, bool))):
                return f"invalid_json: top-level value is not of type {schema.get('type')}"
            if isinstance(doc, dict):
                missing = [k for k in schema.get("required") or [] if k not in doc]
                if missing:
                    return f"invalid_json: required keys missing: {missing[:5]}"
    return None
