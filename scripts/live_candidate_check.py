"""Bounded live check of a candidate gateway on REAL models: one small request per client-facing protocol.

Run on the host of an isolated candidate installation (its own MODELSAAR_HOME and port; never production):

    python scripts/live_candidate_check.py                      # reads $MODELSAAR_HOME/config.yaml and keys
    python scripts/live_candidate_check.py --model ollama/qwen3.8:latest

Sends at most seven inferences with small output budgets: chat, streamed chat, a follow-up turn that replays
``reasoning_content`` (the Odysseus shape; reported, not required), ``/v1/responses`` and ``/v1/messages`` over
plain HTTP, and — only if the ``openai`` / ``anthropic`` packages are installed — the same two through the
official SDKs. Prints one line per check with the deployment that answered and the request id; never prints a
key. Exit code 1 if a required check fails. This is a compatibility smoke test, not an evaluation."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

from modelsaar import __version__
from modelsaar.config import default_config_path, load_config, read_keys


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--model", default="auto")
    ap.add_argument("--max-tokens", type=int, default=512)
    a = ap.parse_args()
    cfg = load_config(Path(a.config) if a.config else default_config_path())
    base = f"http://{cfg.server.host}:{cfg.server.port}"
    key = read_keys(cfg.resolve(cfg.server.api_keys_file))[0]
    c = httpx.Client(base_url=base, headers={"Authorization": f"Bearer {key}"}, timeout=600)
    hz = httpx.get(base + "/healthz", timeout=10).json()
    print(f"candidate {base}: service={hz.get('service')} version={hz.get('version')} (client package {__version__}); model={a.model}; max_tokens={a.max_tokens}")
    ok = True

    def line(name: str, passed: bool, r: httpx.Response | None = None, detail: str = "", required: bool = True) -> None:
        nonlocal ok
        ok = ok and (passed or not required)
        tag = "PASS" if passed else ("FAIL" if required else "INFO")
        meta = f" [{r.headers.get('x-modelsaar-deployment', '-')} {r.headers.get('x-modelsaar-request-id', '-')} http={r.status_code}]" if r is not None else ""
        print(f"[{tag}] {name}{meta}{(' — ' + detail) if detail else ''}")

    q = [{"role": "user", "content": "Reply with the single word: ready"}]
    r = c.post("/v1/chat/completions", json={"model": a.model, "messages": q, "max_tokens": a.max_tokens})
    text = (r.json().get("choices", [{}])[0].get("message", {}).get("content") or "") if r.status_code == 200 else r.text[:160]
    line("chat completions", r.status_code == 200 and bool(text.strip()), r, repr(text[:60]))
    dep = r.headers.get("x-modelsaar-deployment") or a.model
    with c.stream("POST", "/v1/chat/completions", json={"model": dep, "messages": q, "max_tokens": a.max_tokens, "stream": True}) as s:
        raw = b"".join(s.iter_bytes()).decode("utf-8", "replace")
        line("chat completions (stream)", s.status_code == 200 and raw.rstrip().endswith("data: [DONE]") and '"error"' not in raw.split("data: [DONE]")[0][-400:], s, f"{raw.count('data: ')} frames")
    hist = [{"role": "user", "content": "What is 3 + 4? Answer with the number."}, {"role": "assistant", "content": "7", "reasoning_content": "3 + 4 = 7."}, {"role": "user", "content": "Add 1 to that. Answer with the number."}]
    r = c.post("/v1/chat/completions", json={"model": dep, "messages": hist, "max_tokens": a.max_tokens})
    why = "" if r.status_code == 200 else (r.json().get("error", {}).get("message", "")[:150] if r.headers.get("content-type", "").startswith("application/json") else r.text[:150])
    line("follow-up turn replaying reasoning_content (needs the continuation capability: probe or override)", r.status_code == 200, r, why or repr((r.json()["choices"][0]["message"].get("content") or "")[:40]), required=False)
    r = c.post("/v1/responses", json={"model": dep, "input": "Reply with the single word: ready", "max_output_tokens": a.max_tokens})
    out = "".join(p.get("text", "") for o in r.json().get("output", []) if o.get("type") == "message" for p in o.get("content", [])) if r.status_code == 200 else r.text[:160]
    line("POST /v1/responses", r.status_code == 200 and r.json().get("status") in ("completed", "incomplete") and r.json().get("store") is False, r, f"status={r.json().get('status') if r.status_code == 200 else '-'} {out[:40]!r}")
    r = httpx.post(base + "/v1/messages", headers={"x-api-key": key, "anthropic-version": "2023-06-01"}, json={"model": dep, "max_tokens": a.max_tokens, "messages": q}, timeout=600)
    blocks = [b.get("type") for b in r.json().get("content", [])] if r.status_code == 200 else []
    line("POST /v1/messages", r.status_code == 200 and r.json().get("type") == "message", r, f"blocks={blocks} stop={r.json().get('stop_reason') if r.status_code == 200 else '-'}")
    try:
        import openai

        o = openai.OpenAI(base_url=base + "/v1", api_key=key, max_retries=0, timeout=600).responses.create(model=dep, input="Reply with the single word: ready", max_output_tokens=a.max_tokens)
        line(f"openai SDK {openai.__version__} responses.create", o.status in ("completed", "incomplete"), None, repr(o.output_text[:40]))
    except ImportError:
        line("openai SDK", False, None, "package not installed; skipped", required=False)
    try:
        import anthropic

        m = anthropic.Anthropic(base_url=base, api_key=key, max_retries=0, timeout=600).messages.create(model=dep, max_tokens=a.max_tokens, messages=q)
        line(f"anthropic SDK {anthropic.__version__} messages.create", m.type == "message", None, f"blocks={[b.type for b in m.content]}")
    except ImportError:
        line("anthropic SDK", False, None, "package not installed; skipped", required=False)
    r = c.post("/v1/responses", json={"model": dep, "input": "x", "previous_response_id": "resp_none"})
    line("stateful request refused while the response store is off", r.status_code == 400 and json.loads(r.text)["error"]["code"] == "unsupported_stateful_feature", r)
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
