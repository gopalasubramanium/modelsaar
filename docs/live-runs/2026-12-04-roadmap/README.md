# 2026-12-04/05 — roadmap/v0.2 checks through real entry points (SIMULATED models)

Cloud build container, Linux x86_64, CPython 3.13.18; starlette 1.10.0, uvicorn 0.55.0, httpx 0.29.0,
pydantic 2.14.4; `openai` 3.63.0, `anthropic` 2.17.0. Every model here is the repository's scripted fake
backend: these records show that the shipped commands, endpoints and wire formats work end to end, **not**
model quality and not behaviour on real hardware. No GX10, no production service, no credentials involved.

| file | what ran | result |
|---|---|---|
| `protocol-sdk-check.txt` | `python scripts/protocol_sdk_check.py` — installed `modelsaar serve`; `/v1/responses` through the official `openai` SDK and `/v1/messages` through the official `anthropic` SDK (plain, streaming, tool round trip, one refusal each) | 9/9 PASS |
| `entrypoints-check.txt` | `python scripts/roadmap_entrypoints_check.py` — `init`, `config validate`, `serve`; `/v1/guardrails`, `/v1/ocr`, cascade alias, `lifecycle load/unload/status`, `/v1/feedback`, `learn build/activate/purge`, `judge`, `doctor` | 18/18 PASS (re-run after the second pass: + stateful store, vote quorum refusal, layout-unavailable) |
| `install-check.txt` | `scripts/install-check.sh` — clean wheel build and install into a fresh venv (`modelsaar 0.2.0`), loopback default, 0600 keys, one routed request, scheme-1 state DB opened by this build | PASS |
| `container-note.txt` | `docker info` | no Docker daemon in this container: `scripts/compose-smoke.sh` and the image build are **NOT RUN** here (CI job `container` runs them) |

Also run at the same revision: `pytest` (401 collected; 6 sandbox tests skipped here for lack of
bubblewrap/Docker, as in earlier container runs), `ruff check src tests`, `modelsaar eval --mode simulated
--limit 12`, `python site/build.py` + `python site/check_site.py` (32 pages, test count 401 consistent).

In the simulated judge run the judge's agreement with the exact scorers is low (0.2) and the report says
"do not use these verdicts" — expected: the scripted judge does not understand the tasks. It demonstrates
the reliability gate, nothing else.
