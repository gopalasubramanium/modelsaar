#!/usr/bin/env python3
"""Read-only live check of the memory figures ModelSaar takes from Ollama (GET /api/ps, /api/tags, /api/version).

It loads nothing, unloads nothing and sends no prompt. For every model that is resident right now it
prints the weights-file size, the gateway's static estimate (x1.15), the runtime's `size` and `size_vram`,
and the served context — the figures behind `resource_pools[].memory_evidence: observed`. Compare the
`size` column with what the machine reports (`nvidia-smi`, `tegrastats`, Activity Monitor) to confirm on
your hardware that `size` tracks real usage; run it at two context settings to see the context share.

    python scripts/ps_memory_check.py [http://127.0.0.1:11434] [--json]

Stdlib only; exit 0 when Ollama answered, 2 otherwise.
"""

from __future__ import annotations

import json
import sys
import urllib.request


def get(base: str, path: str) -> dict:
    with urllib.request.urlopen(base.rstrip("/") + path, timeout=10) as r:  # noqa: S310 - operator-given local URL
        return json.loads(r.read().decode("utf-8"))


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    base = args[0] if args else "http://127.0.0.1:11434"
    if not base.startswith(("http://", "https://")):
        print("the endpoint must be an http(s) URL", file=sys.stderr)
        return 2
    try:
        version = get(base, "/api/version").get("version", "")
        tags = {m.get("name"): m for m in get(base, "/api/tags").get("models", [])}
        ps = get(base, "/api/ps").get("models", [])
    except Exception as e:  # noqa: BLE001 - a diagnostic script reports any failure the same way
        print(f"cannot read {base}: {e.__class__.__name__}: {e}", file=sys.stderr)
        return 2
    rows = []
    for m in ps:
        name = m.get("name") or m.get("model")
        weights = (tags.get(name) or {}).get("size")
        size, vram = m.get("size"), m.get("size_vram")
        rows.append({
            "model": name,
            "weights_file_gb": round(weights / 1e9, 2) if isinstance(weights, int) else None,
            "static_estimate_gb": round(weights / 1e9 * 1.15, 2) if isinstance(weights, int) else None,
            "ps_size_gb": round(size / 1e9, 2) if isinstance(size, int) else None,
            "ps_size_vram_gb": round(vram / 1e9, 2) if isinstance(vram, int) else None,
            "outside_gpu_gb": round((size - vram) / 1e9, 2) if isinstance(size, int) and isinstance(vram, int) else None,
            "context_length": m.get("context_length"),
            "size_over_estimate": round(size / (weights * 1.15), 2) if isinstance(size, int) and isinstance(weights, int) and weights else None,
            "in_registry_listing": name in tags,
        })
    out = {"endpoint": base, "ollama_version": version, "resident": rows, "note": "read-only: nothing was loaded, unloaded or prompted"}
    if "--json" in sys.argv:
        print(json.dumps(out, indent=2))
        return 0
    print(f"Ollama {version} at {base}: {len(rows)} resident model(s). Nothing was loaded, unloaded or prompted.")
    cols = ["model", "weights_file_gb", "static_estimate_gb", "ps_size_gb", "ps_size_vram_gb", "outside_gpu_gb", "context_length", "size_over_estimate"]
    print(" | ".join(cols))
    for r in rows:
        print(" | ".join(str(r[c]) for c in cols))
    if not rows:
        print("(no model is resident; load one with your normal client and run this again — this script will not)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
