"""`modelsaar` command-line interface."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from pydantic import ValidationError

from . import __version__
from .config import (
    BackendConfig,
    Config,
    ResourcePool,
    config_to_yaml,
    default_config_path,
    generate_key,
    load_config,
    read_keys,
    validation_messages,
    with_trust_loopback,
    write_config_atomic,
    write_key_file,
)
from .localaddr import local_url, port_state


def _out(obj: Any, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(obj, indent=2, default=str))
    else:
        print(obj if isinstance(obj, str) else json.dumps(obj, indent=2, default=str))


def _load(args: argparse.Namespace) -> Config:
    path = Path(args.config) if getattr(args, "config", None) else default_config_path()
    try:
        return load_config(path)
    except FileNotFoundError:
        sys.exit(f"config not found at {path}; run `modelsaar init` first (or pass --config)")
    except ValidationError as e:  # locations and messages only: pydantic's own text quotes the file's values
        sys.exit(f"invalid config {path}: {'; '.join(validation_messages(e))}")
    except Exception as e:
        sys.exit(f"invalid config {path}: {e}")


def _router_with_evidence(cfg: Config):  # type: ignore[no-untyped-def]
    """Router that sees stored probe/measurement evidence when a state DB exists (never creates one)."""
    from .routing.router import Router
    from .store import Store

    db = cfg.resolve(cfg.server.state_db)
    return Router(cfg, Store(db) if db.exists() else None)


def _admin_client(cfg: Config) -> httpx.Client:
    keys = read_keys(cfg.resolve(cfg.server.admin_key_file))
    if not keys:
        sys.exit("admin key file missing; run `modelsaar keys rotate --admin`")
    return httpx.Client(base_url=local_url(cfg), headers={"Authorization": f"Bearer {keys[0]}"}, timeout=30)


def _api_client(cfg: Config) -> httpx.Client:
    keys = read_keys(cfg.resolve(cfg.server.api_keys_file))
    if not keys:
        sys.exit("api key file missing; run `modelsaar keys rotate`")
    return httpx.Client(base_url=local_url(cfg), headers={"Authorization": f"Bearer {keys[0]}"}, timeout=120)


# --------------------------------------------------------------------------- #
def cmd_init(args: argparse.Namespace) -> None:
    path = Path(args.config) if args.config else default_config_path()
    if path.exists() and not args.force:
        sys.exit(f"{path} already exists; use --force to overwrite (keys and state are preserved)")
    endpoint = args.endpoint
    btype = args.type
    if not endpoint:
        # Probe documented loopback defaults only (never scans networks).
        candidates = [("http://127.0.0.1:11434", "ollama"), ("http://127.0.0.1:1234/v1", "openai_compatible"), ("http://127.0.0.1:8080/v1", "openai_compatible"), ("http://127.0.0.1:8000/v1", "openai_compatible")]
        for url, t in candidates:
            try:
                r = httpx.get(url + ("/api/version" if t == "ollama" else "/models"), timeout=1.5)
                if r.status_code == 200:
                    endpoint, btype = url, t
                    print(f"discovered {t} at {url}")
                    break
            except httpx.HTTPError:
                continue
        if not endpoint:
            sys.exit("no inference endpoint found on documented loopback defaults; pass --endpoint URL --type ollama|openai_compatible")
    cfg = Config(
        resource_pools=(ResourcePool(id="local-machine", kind="unified", max_concurrent=args.max_concurrent),),
        backends=(BackendConfig(id=args.backend_id, type=btype, base_url=endpoint, resource_pool="local-machine"),),
    )
    cfg = cfg.model_copy(update={"server": cfg.server.model_copy(update={"port": args.port})})
    cfg = cfg.model_copy(update={"routing": cfg.routing.model_copy(update={"default_profile": args.profile})})
    # The `auto` alias carries its own profile; the advertised default must be what `auto` does.
    aliases = dict(cfg.aliases)
    aliases["auto"] = aliases["auto"].model_copy(update={"profile": args.profile})
    cfg = cfg.model_copy(update={"aliases": aliases, "config_path": str(path)})
    write_config_atomic(cfg, path)
    api_p, adm_p = cfg.resolve(cfg.server.api_keys_file), cfg.resolve(cfg.server.admin_key_file)
    if not read_keys(api_p):
        write_key_file(api_p, [generate_key("msk")])
    if not read_keys(adm_p):
        write_key_file(adm_p, [generate_key("msa")])
    print(f"wrote {path}")
    print(f"API key:   {api_p}")
    print(f"admin key: {adm_p}")
    # One-shot discovery so the user sees what will be routable.
    cfg = load_config(path)

    async def _disc() -> list[dict[str, Any]]:
        r = _router_with_evidence(cfg)
        await r.refresh()
        out = r.registry.snapshot()
        err = r.last_refresh_error
        await r.aclose()
        if err:
            print(f"warning: discovery error: {err}")
        return out

    deps = asyncio.run(_disc())
    print(f"discovered {len(deps)} deployment(s):")
    for d in deps:
        print(f"  {d['id']:40s} role={d['role']:10s} ctx={d['context_length']} tools={d['capabilities']['tools']['value']} vision={d['capabilities']['vision']['value']} locality={d['locality']}")
    print("\nnext steps:")
    print("  modelsaar doctor            # check reachability, context assumptions, unknown capabilities")
    print("  modelsaar probe --all       # verify tools/json/vision/streaming on each model (uses local compute)")
    print("  modelsaar serve             # start the gateway")
    print("  modelsaar client-config open-webui|openclaw|opencode|opencode-v2|hermes|claude-code|cursor|cline")


def cmd_discover(args: argparse.Namespace) -> None:
    cfg = _load(args)

    async def _run() -> dict[str, Any]:
        r = _router_with_evidence(cfg)
        await r.refresh()
        out = {"error": r.last_refresh_error, "deployments": r.registry.snapshot(), "aliases": {a: r.alias_contract(a) for a in cfg.aliases}}
        await r.aclose()
        return out

    res = asyncio.run(_run())
    if args.json:
        _out(res, True)
        return
    if res["error"]:
        print(f"error: {res['error']}")
    for d in res["deployments"]:
        st = d["state"]
        print(
            f"{d['id']:40s} {d['role']:10s} ctx={d['context_length']!s:7s} "
            f"tools={d['capabilities']['tools']['value']:11s} vision={d['capabilities']['vision']['value']:11s} "
            f"json_schema={d['capabilities']['json_schema']['value']:11s} loaded={st['loaded']} healthy={st['healthy']} locality={d['locality']}"
        )
    print("aliases:")
    for a, c in res["aliases"].items():
        print(f"  {a:14s} " + (f"-> {c['deployments']} ctx>={c['context_length_min']} tools={c['tools']} vision={c['vision']}" if c else "(not advertised: no usable deployment)"))


def _gateway_listening(cfg: Config) -> str | None:
    """'gateway' when a ModelSaar gateway answers /healthz on the configured address, 'other' when
    something else holds the port — or when that could not be ruled out — and None only when the port is
    known to be free (an exclusive local bind succeeded, or the connection was definitely refused).

    Offline probing and live evaluation run inference outside a gateway's admission control, so this
    check is conservative: a connection that merely times out is not proof that nobody is there."""
    state, why = port_state(cfg.server.host, cfg.server.port)
    if state == "free":
        return None
    if state == "unknown":
        print(f"note: could not establish that {cfg.server.host}:{cfg.server.port} is free ({why}); treating it as in use", file=sys.stderr)
        return "other"
    try:
        r = httpx.get(f"{local_url(cfg)}/healthz", timeout=2.0)
    except httpx.HTTPError:
        return "other"
    try:
        return "gateway" if r.status_code == 200 and r.json().get("status") == "ok" and "version" in r.json() else "other"
    except ValueError:
        return "other"


def _print_probe_report(rep: dict[str, Any]) -> None:
    for res in rep.get("results", []):
        print(f"  {res['capability']:16s} {res['value']:12s} {res['latency_ms']:7.0f}ms  {res.get('note', '')}")
    for m in rep.get("measurements", []):
        p50, ttft, load = m.get("p50_ms"), m.get("ttft_ms"), m.get("load_ms")
        print(f"  latency           p50={p50 and round(p50)}ms ttft={ttft and round(ttft)}ms load~{load and round(load)}ms (samples={m.get('samples')})")
    for e in rep.get("errors", []):
        print(f"  error: {e}")
    if rep.get("skipped"):
        print(f"  not run (uncertain timeout): {', '.join(rep['skipped'])}")


def cmd_probe(args: argparse.Namespace) -> None:
    """Probes use inference. While a gateway is running they go through POST /admin/probe so the
    gateway's admission (slots, queue, memory budget) coordinates them with live traffic. Direct
    (offline) probing is only allowed when no gateway listens on the configured port, or with
    --allow-concurrent (the operator accepts uncoordinated concurrent inference)."""
    cfg = _load(args)
    listening = _gateway_listening(cfg)
    if listening == "gateway" and not args.offline:
        _probe_via_gateway(cfg, args)
        return
    if listening is not None and not args.allow_concurrent:
        what = "a ModelSaar gateway" if listening == "gateway" else "another process"
        sys.exit(
            f"{what} is listening on {cfg.server.host}:{cfg.server.port}; direct probing would run inference "
            "outside the gateway's admission control. Drop --offline to probe through the gateway, stop it, "
            "or pass --allow-concurrent to accept uncoordinated concurrent inference."
        )
    if listening is None:
        print(f"no gateway at {cfg.server.host}:{cfg.server.port}; probing directly (offline, uncoordinated with any other inference)")
    _probe_offline(cfg, args)


def _probe_via_gateway(cfg: Config, args: argparse.Namespace) -> None:
    reports: list[dict[str, Any]] = []
    with _admin_client(cfg) as c:
        c.timeout = httpx.Timeout(args.timeout * 8 + 60)
        status = c.get("/admin/status")
        if status.status_code != 200:
            sys.exit(f"gateway at {c.base_url} refused the admin key ({status.status_code}); check {cfg.server.admin_key_file}")
        deps = status.json().get("deployments", [])
        targets = [
            d["id"]
            for d in deps
            if d.get("role") == "generative" and (d.get("state") or {}).get("healthy") and (args.all or d["id"] in args.deployment)
        ]
        if cfg.security.local_only_routing:
            targets = [d["id"] for d in deps if d["id"] in targets and d.get("locality") == "local"]
        if not targets:
            print("no matching generative deployments (check `modelsaar discover`)")
        for dep_id in targets:
            print(f"probing {dep_id} via gateway {c.base_url} (admission-coordinated) ...")
            r = c.post("/admin/probe", json={"deployment": dep_id, "which": args.which or None, "timeout": args.timeout})
            if r.status_code != 200:
                print(f"  refused ({r.status_code}): {r.json().get('error', {}).get('message', r.text[:200])}")
                continue
            rep = r.json()
            _print_probe_report(rep)
            reports.append(rep)
    if args.json:
        _out(reports, True)


def _probe_offline(cfg: Config, args: argparse.Namespace) -> None:
    from .probes import run_probes
    from .routing.router import Router
    from .store import Store

    async def _run() -> list[dict[str, Any]]:
        store = Store(cfg.resolve(cfg.server.state_db))
        r = Router(cfg, store)
        await r.refresh()
        targets = [d for d in r.registry.all() if d.role == "generative" and d.healthy and (args.all or d.id in args.deployment)]
        if cfg.security.local_only_routing:
            targets = [d for d in targets if d.locality == "local"]
        if not targets:
            print("no matching generative deployments (check `modelsaar discover`)")
        reports = []
        for d in targets:
            print(f"probing {d.id} (fingerprint {d.fingerprint}) ...")
            # The offline path still respects this process's own admission (pool memory budget, slots).
            reservation = await r.admission.acquire(d, timeout=None)
            try:
                rep = await run_probes(r.adapters[d.backend_id], d, store, args.which or None, timeout=args.timeout, token_cfg=cfg.routing.token_estimate)
            except BaseException:
                await reservation.release()
                raise
            if rep.uncertain:
                # The backend may still be computing: in this offline process the hold only delays the
                # next deployment's probes; the gateway-coordinated path holds the real slot.
                await reservation.mark_uncertain()
                await asyncio.sleep(min(r.admission.cfg.uncertain_hold_s, 5.0))
            else:
                await reservation.release()
            _print_probe_report(rep.as_dict())
            reports.append(rep.as_dict())
        await r.aclose()
        store.close()
        return reports

    reps = asyncio.run(_run())
    if args.json:
        _out(reps, True)


# One line, printed by `serve` when security.trust_loopback is on.
TRUST_LOOPBACK_WARNING = (
    "warning: security.trust_loopback is on: API requests from 127.0.0.1 without a key are accepted as one shared "
    "caller (single-user desktop only, with no local tunnel or reverse proxy); a wrong key is still refused, and "
    "the admin key is always required"
)


def cmd_serve(args: argparse.Namespace) -> None:
    cfg = _load(args)
    if getattr(args, "trust_loopback", False):
        # For this run only: the file is not written and config_hash stays the file's own.
        try:
            cfg = with_trust_loopback(cfg)
        except ValueError as e:  # pydantic's ValidationError is a ValueError
            sys.exit(f"--trust-loopback refused: {'; '.join(validation_messages(e))}")
    import uvicorn

    from .runtime import build, configure_logging

    configure_logging(cfg.observability.log_level)
    app, router, auth, store = build(cfg)
    if not auth.configured:
        sys.exit("API/admin key files are missing; run `modelsaar keys ensure` (or `modelsaar init`)")
    if cfg.security.trust_loopback:
        print(TRUST_LOOPBACK_WARNING)
    url = local_url(cfg)
    print(f"ModelSaar {__version__} on {url}/v1  (config {cfg.config_path}, hash {cfg.config_hash})")
    print(f"API key file:   {cfg.resolve(cfg.server.api_keys_file)}")
    print(f"admin key file: {cfg.resolve(cfg.server.admin_key_file)}")
    print(f"admin console:  {url}/admin/ui   (enter the admin key)")
    # With trust_loopback on, request.client must be the TCP peer: uvicorn's proxy-header rewriting is turned off.
    proxy = {"proxy_headers": False} if cfg.security.trust_loopback else {}
    uvicorn.run(app, host=cfg.server.host, port=cfg.server.port, log_level="warning", **proxy)


def cmd_status(args: argparse.Namespace) -> None:
    cfg = _load(args)
    try:
        with _admin_client(cfg) as c:
            s = c.get("/admin/status").json()
    except httpx.HTTPError as e:
        sys.exit(f"gateway not reachable at {cfg.server.host}:{cfg.server.port}: {e}")
    if args.json:
        _out(s, True)
        return
    print(f"ModelSaar {s['version']} up {s['uptime_s']}s  requests={s['requests_total']} failed={s['requests_failed']} ready={s['ready']}")
    if s.get("last_refresh_error"):
        print(f"refresh error: {s['last_refresh_error']}")
    print("aliases:")
    for a, c in s["aliases"].items():
        print(f"  {a:14s} " + (f"{c['deployments']} ctx>={c['context_length_min']} tools={c['tools']} vision={c['vision']}" if c else "(not advertised)"))
    print("deployments:")
    for d in s["deployments"]:
        st = d["state"]
        print(f"  {d['id']:40s} {d['role']:10s} healthy={st['healthy']} loaded={st['loaded']} ctx={d['context_length']} tools={d['capabilities']['tools']['value']}")
    print(f"admission: {s['admission']}")
    lat = s.get("latency") or {}
    if lat.get("observed"):
        print(f"observed latency (routing.load.mode={lat.get('mode')}; recent requests through this gateway, not a benchmark):")
        for dep_id, o in lat["observed"].items():
            parts = [
                f"{label} ~{o[f'{k}_ms']} ms (n={o[f'{k}_samples']}, newest {o[f'{k}_age_s']} s ago)"
                for k, label in (("total", "answer"), ("ttft", "first byte"), ("hold", "slot held"))
                if o.get(f"{k}_samples")
            ]
            print(f"  {dep_id:40s} " + "  ".join(parts))
    _print_burst(s.get("burst"))


def _print_burst(b: Any) -> None:
    """local_first_burst (WO 4.7): cap use against each limit, as the gateway's ledger reports it now."""
    if not isinstance(b, dict):
        return
    print(f"cloud burst (security.locality_mode=local_first_burst; redaction={b.get('pii_redaction')}"
          f"{', required' if b.get('require_redaction') else ''}):")
    if b.get("note"):
        print(f"  {b['note']}")
    for c in b.get("caps") or []:
        if "used" in c:
            print(f"  {c['cap']:18s} used {c['used']} + reserved {c['reserved']} of limit {c['limit']}  (resets {c['resets_at']})")
        else:
            print(f"  {c['cap']:18s} limit {c['limit']}")


def cmd_lifecycle(args: argparse.Namespace) -> None:
    """Managed lifecycle through the running gateway (admin). Only backends with `lifecycle.managed: true`."""
    cfg = _load(args)
    try:
        with _admin_client(cfg) as c:
            c.timeout = httpx.Timeout(600.0)
            if args.action == "status":
                r = c.get("/admin/lifecycle")
            elif args.action in ("load", "place"):
                body: dict[str, Any] = {"deployment": args.target}
                if args.hold is not None:
                    body["hold_s"] = args.hold
                r = c.post(f"/admin/lifecycle/{args.action}", json=body)
            elif args.action == "unload":
                r = c.post("/admin/lifecycle/unload", json={"deployment": args.target})
            elif args.action == "pull":
                # Opt-in download of an allow-listed model by the backend's runtime (docs/lifecycle.md).
                if not args.target or not args.model:
                    sys.exit("usage: modelsaar lifecycle pull <backend-id> <model:tag> [--wait]")
                r = c.post("/admin/lifecycle/pull", json={"backend": args.target, "model": args.model})
                if r.status_code == 202 and args.wait:
                    shown = ""
                    while True:
                        time.sleep(2.0)
                        job = (c.get("/admin/lifecycle").json()["backends"].get(args.target, {}).get("pull") or {}).get("job") or {}
                        line = f"{job.get('state')}: {job.get('status') or ''} {job.get('bytes_completed', 0) / 1e9:.2f}/{job.get('bytes_total_reported', 0) / 1e9:.2f} GB"
                        if line != shown:
                            print(line, file=sys.stderr)
                            shown = line
                        if job.get("state") not in ("running", "verifying"):
                            _out(job, True)
                            sys.exit(0 if job.get("state") == "ok" else 1)
            elif args.action == "pull-cancel":
                r = c.post("/admin/lifecycle/pull-cancel", json={"backend": args.target})
            else:
                r = c.post("/admin/lifecycle/release", json={"lease": args.target})
    except httpx.HTTPError as e:
        sys.exit(f"gateway not reachable at {cfg.server.host}:{cfg.server.port}: {e} (lifecycle operations go through a running gateway)")
    data = r.json()
    if r.status_code not in (200, 202):
        sys.exit(f"refused ({r.status_code} {data.get('error', {}).get('code')}): {data.get('error', {}).get('message')}")
    if args.json or args.action != "status":
        _out(data, True)
        return
    for bid, b in data["backends"].items():
        print(f"{bid:16s} managed={b['managed']} operations={b['operations']} loaded={b['loaded']} in_flight={b['in_flight']}")
        if b.get("pull"):
            job = b["pull"]["job"]
            print(f"  pull: allowlist={[e['model'] for e in b['pull']['allowlist']]} budget_gb={b['pull']['store_budget_gb']} withheld={sorted(b['pull']['withheld'])}")
            if job:
                print(f"  pull job {job['id']} {job['model']} -> {job['state']} {job['detail'] or job['status']}")
    for le in data["leases"]:
        print(f"lease {le['id']} {le['deployment']} holder={le['holder']} expires_in={le['expires_in_s']}s")
    for h in data["history"][-10:]:
        print(f"  {time.strftime('%H:%M:%S', time.localtime(h['at']))} {h['operation']:6s} {h['deployment']} -> {h['outcome']} {h['detail']}")


def cmd_learn(args: argparse.Namespace) -> None:
    """Opt-in adaptive learning through the running gateway (admin): status, build, activate, rollback, purge."""
    cfg = _load(args)
    try:
        with _admin_client(cfg) as c:
            if args.action == "status":
                r = c.get("/admin/learning")
            else:
                r = c.post(f"/admin/learning/{args.action}", json={"version": args.version} if args.action == "activate" else {})
    except httpx.HTTPError as e:
        sys.exit(f"gateway not reachable at {cfg.server.host}:{cfg.server.port}: {e}")
    data = r.json()
    if r.status_code != 200:
        sys.exit(f"refused ({r.status_code} {data.get('error', {}).get('code')}): {data.get('error', {}).get('message')}")
    _out(data, True)


def cmd_doctor(args: argparse.Namespace) -> None:
    path = Path(args.config) if args.config else default_config_path()
    cfg: Config | None = None
    err: str | None = None
    try:
        cfg = load_config(path)
    except ValidationError as e:  # locations and messages only, as in _load
        err = "; ".join(validation_messages(e))
    except Exception as e:
        err = str(e)
    from .doctor import run_doctor_sync

    rep = run_doctor_sync(cfg, err, path)
    if args.json:
        _out(rep.as_dict(), True)
    else:
        for f in rep.findings:
            mark = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL"}[f.level]
            print(f"[{mark}] {f.area}: {f.message}" + (f"\n       -> {f.remedy}" if f.remedy else ""))
        print(f"\n{rep.failures} failure(s)")
    sys.exit(1 if rep.failures else 0)


def _explain_body(args: argparse.Namespace) -> dict[str, Any]:
    if args.file:
        return json.loads(Path(args.file).read_text(encoding="utf-8"))
    body: dict[str, Any] = {"model": args.model, "messages": [{"role": "user", "content": args.message or "Hello"}]}
    if args.tools:
        body["tools"] = [{"type": "function", "function": {"name": "bash", "description": "Run a shell command", "parameters": {"type": "object", "properties": {"cmd": {"type": "string"}}}}}]
    if args.image:
        body["messages"][0]["content"] = [{"type": "text", "text": args.message or "Describe"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
    if args.json_schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "x", "schema": {"type": "object"}}}
    return body


def cmd_explain(args: argparse.Namespace) -> None:
    cfg = _load(args)
    body = _explain_body(args)
    if args.live:
        with _admin_client(cfg) as c:
            dec = c.post("/admin/explain", json=body).json()
    else:
        from .routing.router import NoEligibleDeployment, Router
        from .store import Store

        async def _run() -> dict[str, Any]:
            store = Store(cfg.resolve(cfg.server.state_db))
            r = Router(cfg, store)
            await r.refresh()
            try:
                d = await r.route_chat(body, {}, "explain")
                d.outcome = "explain_only"
                res = d.as_dict()
            except NoEligibleDeployment as e:
                res = e.decision.as_dict()
            await r.aclose()
            store.close()
            return res

        dec = asyncio.run(_run())
    if args.json:
        _out(dec, True)
        return
    print(f"request {dec['request_id']}: {dec['requested_model']} -> {dec.get('chosen') or 'NO ELIGIBLE DEPLOYMENT'}  (profile {dec['profile']}, {dec['overhead_ms']} ms)")
    req = dec.get("requirements", {})
    print(f"task: {req.get('primary_task')} {req.get('tasks')} ambiguous={req.get('ambiguous')}  tokens~{(req.get('tokens') or {}).get('total')}")
    for r in dec.get("reasons", []):
        print(f"  - {r}")
    if dec.get("classifier"):
        print(f"classifier: {dec['classifier']}")
    if dec.get("candidates"):
        print("candidates:")
        for c in dec["candidates"]:
            print(f"  {c['deployment']:40s} score={c['score']:+.3f} quality={c['quality']:.2f}±{c['uncertainty']:.2f} [{c['evidence']}] latency={c['latency_cost']:.2f} residency={c['residency_cost']:.2f} {c['notes']}")
        from .admin_console import memory_explanation

        chosen_c = next((c for c in dec["candidates"] if c.get("deployment") == dec.get("chosen")), None)
        if chosen_c is not None:
            m = memory_explanation(chosen_c)
            print("memory: " + (m["summary"] if isinstance(m, dict) else f"{m} (record from before residency was recorded)"))
    if dec.get("research"):
        print(f"research: {dec['research']}")
    if dec.get("exclusions"):
        print("excluded:")
        for d, why in dec["exclusions"].items():
            print(f"  {d}: {'; '.join(why)}")
    if dec.get("remedies"):
        print("remedies: " + " | ".join(dec["remedies"]))


def cmd_decisions(args: argparse.Namespace) -> None:
    cfg = _load(args)
    with _admin_client(cfg) as c:
        if args.request_id:
            _out(c.get(f"/admin/decisions/{args.request_id}").json(), True)
        else:
            for d in c.get(f"/admin/decisions?limit={args.limit}").json()["decisions"]:
                # local_first_burst records only (WO 4.7): whether the request escalated to cloud, and why.
                burst = f"  cloud={'yes' if d['escalated_to_cloud'] is True else 'no'}:{d.get('escalation_reason')}" if "escalated_to_cloud" in d else ""
                print(f"{d['request_id']} {d['requested_model']:14s} -> {d.get('chosen')!s:40s} {d.get('outcome'):14s} {d['overhead_ms']:6.1f}ms {(d.get('requirements') or {}).get('primary_task')}{burst}")


def cmd_audit(args: argparse.Namespace) -> None:
    """`modelsaar audit export` (WO 5.2; docs/audit-export.md): the decision log as a hash-chained JSON Lines or
    CSV file plus ``PATH.manifest.json``, read from the state store directly or through GET /admin/audit/export."""
    import hashlib

    from . import audit_export as ax

    cfg = _load(args)
    out = Path(args.out)
    try:
        start, end = ax.parse_range(args.from_, args.to)
        if not args.force and (out.exists() or ax.manifest_path(out).exists()):
            raise ax.AuditExportError(f"{out} or its manifest already exists; pass --force to replace them")
        if args.via == "gateway":
            with _admin_client(cfg) as c:
                r = c.get("/admin/audit/export", params={"from": ax.iso(start), "to": ax.iso(end), "format": args.format})
            if r.status_code != 200:
                try:
                    why = str((r.json().get("error") or {}).get("message") or "")
                except ValueError:
                    why = ""
                sys.exit(f"audit export failed: HTTP {r.status_code}{': ' + why if why else ''}")
            body = r.json()
            data, manifest = body["data"].encode("utf-8"), body["manifest"]
            if hashlib.sha256(data).hexdigest() != manifest["data_file"]["sha256"]:
                sys.exit("audit export failed: the data received does not match the gateway's manifest digest")
            manifest["data_file"]["name"] = out.name
            mpath = ax.write_files(out, data, manifest, force=args.force)
        else:
            db = cfg.resolve(cfg.server.state_db)  # read in one snapshot, paged; never created or written
            manifest, mpath = ax.export_db_to_files(db, start, end, args.format, out, force=args.force, source="store",
                                                    retention_days=cfg.observability.retention_days, notes=ax.store_notes(cfg, db.exists()))
    except ax.AuditExportError as e:
        sys.exit(f"audit export: {e}")
    for w in manifest["warnings"]:
        print(f"warning: {w}", file=sys.stderr)
    print(f"wrote {manifest['count']} record(s) to {out} and the manifest to {mpath}")
    print(f"genesis {manifest['genesis_hash']}  last {manifest['last_hash']}")


def cmd_audit_verify(args: argparse.Namespace) -> None:
    """`modelsaar audit verify PATH` (WO 5.3): exit 0 when the export is intact, 1 naming the first failure."""
    from . import audit_verify as av

    res = av.verify(Path(args.path))
    if args.json:
        print(json.dumps(res.as_dict(), sort_keys=True))
    elif res.ok:
        print(res.line())
    else:
        print(f"audit verify: {res.line()}", file=sys.stderr)
    if not res.ok:
        sys.exit(1)


HEALTH_SERVICE = "modelsaar"


def gateway_identity(base_url: str, timeout: float = 5.0) -> tuple[str, dict[str, Any] | None]:
    """Identify what listens at ``base_url`` WITHOUT sending a key: ``("modelsaar", health)`` when
    GET /healthz returns the ModelSaar health contract (JSON with service=modelsaar); ``("none",
    None)`` when nothing accepts connections; ``("other", None)`` for any other listener (a plain
    200 is not enough — an unrelated service must be treated as a port collision)."""
    try:
        r = httpx.get(base_url.rstrip("/") + "/healthz", timeout=timeout, headers={"Accept": "application/json"})
    except httpx.ConnectError:
        return "none", None
    except httpx.HTTPError:
        return "other", None
    try:
        body = r.json()
    except ValueError:
        return "other", None
    if r.status_code == 200 and isinstance(body, dict) and body.get("service") == HEALTH_SERVICE:
        return "modelsaar", body
    return "other", None


def cmd_test(args: argparse.Namespace) -> None:
    cfg = _load(args)
    base = local_url(cfg)
    kind, health = gateway_identity(base)
    if kind == "none":
        sys.exit(
            f"no gateway is listening at {base} — start it with `modelsaar serve` "
            "(in another terminal, or under launchd/systemd; see examples/) and run `modelsaar test` again"
        )
    if kind == "other":
        sys.exit(
            f"something that is not a ModelSaar gateway is listening at {base} (GET /healthz did not return the "
            "ModelSaar health contract). No key was sent. Port collision: stop that service or set server.port to "
            "a free port in the config and restart `modelsaar serve`."
        )
    print(f"GET /healthz -> modelsaar {health.get('version', '?')}")
    with _api_client(cfg) as c:
        r = c.get("/v1/models")
        if r.status_code == 401:
            sys.exit(f"the gateway at {base} rejected the API key from {cfg.resolve(cfg.server.api_keys_file)}; restart the gateway after `modelsaar keys rotate`")
        print(f"GET /v1/models -> {r.status_code}: {[m['id'] for m in r.json().get('data', [])]}")
        body = {"model": args.model, "messages": [{"role": "user", "content": args.message}], "max_tokens": 64}
        t0 = time.monotonic()
        r = c.post("/v1/chat/completions", json=body)
        ms = (time.monotonic() - t0) * 1000
        dep, rid = r.headers.get("x-modelsaar-deployment"), r.headers.get("x-modelsaar-request-id")
        print(f"POST /v1/chat/completions -> {r.status_code} in {ms:.0f}ms; deployment={dep} request={rid}")
        if r.status_code != 200:
            _out(r.json(), True)
            sys.exit(1)
        if not rid or not dep:
            # A 200 without ModelSaar attribution did not come from this gateway's router.
            sys.exit("the response carries no ModelSaar routing attribution (X-ModelSaar-Request-Id / X-ModelSaar-Deployment); this is not a ModelSaar-routed completion")
        try:
            content = r.json()["choices"][0]["message"].get("content") or ""
        except (KeyError, IndexError, TypeError, ValueError):
            sys.exit("the response is not a chat completion envelope")
        print(f"routed: {args.model!r} -> {dep} (request {rid})")
        print("content:", content[:300])


def cmd_client_config(args: argparse.Namespace) -> None:
    cfg = _load(args)
    from .clientconfig import CLIENTS, AliasInfo, ClientTarget, apply_patch, redact, render

    aliases: list[AliasInfo] = []
    try:
        with _admin_client(cfg) as c:
            s = c.get("/admin/status").json()
        for a, con in s["aliases"].items():
            if con:
                aliases.append(AliasInfo(a, con["context_length_min"] or 4096, con["tools"] == "supported", con["vision"] == "supported", con.get("description", "")))
    except Exception:

        async def _run() -> list[AliasInfo]:
            r = _router_with_evidence(cfg)
            await r.refresh()
            out = []
            for a in cfg.aliases:
                con = r.alias_contract(a)
                if con:
                    out.append(AliasInfo(a, con["context_length_min"] or 4096, con["tools"] == "supported", con["vision"] == "supported", con.get("description", "")))
            await r.aclose()
            return out

        aliases = asyncio.run(_run())
    if not aliases:
        print("warning: no alias currently has a usable deployment; generating config with `auto` placeholders")
    t = ClientTarget(gateway_url=local_url(cfg), aliases=aliases or None, in_docker=args.docker)
    if args.client == "claude-code":
        # WO 3.4: the key is read from the key file now and written only into the settings file; every line
        # printed goes through redact(), so stdout never carries it (--apply and --dry-run included).
        key_file = cfg.resolve(cfg.server.api_keys_file)
        keys = read_keys(key_file)
        t.api_key, t.api_key_file = (keys[0] if keys else None), str(key_file)
    if args.client in ("cursor", "cline"):
        # WO 3.6/3.7: configured in the client's UI. Only the key file's path is shown; the key is not read.
        t.api_key_file = str(cfg.resolve(cfg.server.api_keys_file))
    if args.client not in CLIENTS:
        sys.exit(f"unknown client; choose one of {CLIENTS}")
    print(redact(render(args.client, t), t))
    if args.apply or args.dry_run:
        try:
            res = apply_patch(args.client, t, Path(args.path) if args.path else None, dry_run=not args.apply)
        except ValueError as e:
            sys.exit(redact(str(e), t))
        if not res["changed"]:
            print(f"{res['path']}: already up to date (idempotent)")
        elif res["applied"]:
            print(f"applied to {res['path']}" + (f" (backup: {res['backup']})" if res["backup"] else " (new file)"))
        else:
            print(f"--- proposed content for {res['path']} (not written; add --apply) ---\n{redact(res['after'], t)}")
        if args.client == "claude-code":
            note = key_file_exposure_note(res, os.name == "nt")
            if note:
                print(note)


def key_file_exposure_note(res: dict[str, Any], windows: bool) -> str | None:
    """What ``client-config claude-code`` says about who can read the settings file that holds the API key.

    POSIX: a warning when a group or other permission bit is set. Windows has no such bits (every writable file
    reports 0666) and access follows the folder's ACL, which is not inspected, so it says exactly that, as
    ``modelsaar doctor`` does, instead of claiming the file is readable by other users."""
    holds = "holds" if not res["changed"] else "now holds" if res["applied"] else "would hold"
    if windows:
        return (f"note: {res['path']} {holds} the ModelSaar API key; on Windows its folder's ACL decides who can read it "
                f"(ACLs are not inspected). Keep it inside your user profile, or restrict it to your account with icacls "
                f"(the counterpart of chmod 600)")
    if res["mode"] & 0o077:
        return (f"warning: {res['path']} is readable by other users (mode {res['mode']:04o}) and {holds} "
                f"the ModelSaar API key; its mode was kept as it was. Consider: chmod 600 {res['path']}")
    return None


def cmd_tools(args: argparse.Namespace) -> None:
    """Hosted tools (opt-in; docs/hosted-tools.md): the catalogue, who may use what, registered documents
    and the call audit. Everything except `callers` goes through the running gateway with the admin key."""
    cfg = _load(args)
    if args.action == "callers":
        # The full identity of each API key (SHA-256, 64 hex): what `hosted_tools.access[].caller` must
        # contain. The 12-character audit id is its display prefix and authorizes nothing. No key is printed.
        import hashlib

        keys = read_keys(cfg.resolve(cfg.server.api_keys_file))
        ids = [hashlib.sha256(k.encode()).hexdigest() for k in keys]
        rows = [{"key": i + 1, "key_sha256": d, "audit_id": d[:12], "tools": sorted(cfg.hosted_tools.allowed_for(d))} for i, d in enumerate(ids)]
        if args.json:
            _out(rows, True)
        else:
            for r in rows:
                print(f"API key #{r['key']}: caller {r['key_sha256']}  (audit id {r['audit_id']})  tools: {', '.join(r['tools']) or '(none)'}")
        return
    try:
        with _admin_client(cfg) as c:
            c.timeout = httpx.Timeout(600.0)
            if args.action == "status":
                r = c.get("/admin/hosted-tools")
            elif args.action == "calls":
                r = c.get("/admin/hosted-tools", params={"calls": args.limit})
            elif args.action == "documents":
                if not args.target:
                    sys.exit("usage: modelsaar tools documents <document-set>")
                r = c.get("/admin/hosted-tools/documents", params={"store": args.target})
            elif args.action == "add-document":
                if not args.target or not args.item:
                    sys.exit("usage: modelsaar tools add-document <document-set> <file>   (UTF-8 text; the CLI reads the file and sends its text)")
                path = Path(args.item)
                try:
                    text = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as e:
                    sys.exit(f"cannot read {path} as UTF-8 text: {e}")
                r = c.post("/admin/hosted-tools/documents", json={"store": args.target, "filename": args.name or path.name, "text": text})
            else:  # remove-document
                if not args.target or not args.item:
                    sys.exit("usage: modelsaar tools remove-document <document-set> <file_id>")
                r = c.request("DELETE", "/admin/hosted-tools/documents", json={"store": args.target, "file_id": args.item})
    except httpx.HTTPError as e:
        sys.exit(f"gateway not reachable at {cfg.server.host}:{cfg.server.port}: {e} (hosted-tool administration goes through a running gateway)")
    data = r.json()
    if r.status_code != 200:
        sys.exit(f"refused ({r.status_code} {data.get('error', {}).get('code')}): {data.get('error', {}).get('message')}")
    if args.json or args.action != "status":
        _out(data, True)
        return
    print(f"hosted tools: {'ENABLED' if data['enabled'] else 'disabled'}  limits: {data['limits']}  content in audit: {'yes (security.log_prompts)' if data['log_content'] else 'no'}")
    for name, fs in data["file_search"].items():
        print(f"  file_search {name}: {fs['documents']} document(s), {fs['chunks']} chunk(s), alias {fs['embedding_alias']}")
    for name, t in data["http"].items():
        print(f"  http {name}: {t['method']} on {t['host']}  parameters={t['parameters']}  headers from env={t['headers_from_env']}")
    for name, t in data["mcp"].items():
        print(f"  mcp {name}: {t['host']}  allowed={t['tools']}  sessions={ {k: v['offered'] for k, v in t['sessions'].items()} }")
    for row in data["callers"]:
        print(f"  caller {row['key_sha256']} (audit id {row['audit_id']}): {', '.join(row['tools']) or '(no hosted tools)'}")


def cmd_keys(args: argparse.Namespace) -> None:
    cfg = _load(args)
    api_p, adm_p = cfg.resolve(cfg.server.api_keys_file), cfg.resolve(cfg.server.admin_key_file)
    if args.keys_cmd == "show":
        print(f"API keys ({api_p}): {len(read_keys(api_p))} key(s)")
        print(f"admin keys ({adm_p}): {len(read_keys(adm_p))} key(s)")
        if args.reveal:
            print("api:", *read_keys(api_p))
            print("admin:", *read_keys(adm_p))
    elif args.keys_cmd == "ensure":
        # Idempotent first-run bootstrap: create missing key files, never rotate existing ones,
        # touch nothing but the key files (the config may be a read-only mount).
        for label, p, prefix in (("API key", api_p, "msk"), ("admin key", adm_p, "msa")):
            if read_keys(p):
                print(f"{label}: unchanged ({p})")
            else:
                write_key_file(p, [generate_key(prefix)])
                print(f"{label}: created ({p})")
    elif args.keys_cmd == "rotate":
        if args.admin:
            write_key_file(adm_p, [generate_key("msa")])
            print(f"rotated admin key -> {adm_p}")
        else:
            write_key_file(api_p, [generate_key("msk")])
            print(f"rotated API key -> {api_p} (restart the gateway and update clients)")


def cmd_config(args: argparse.Namespace) -> None:
    path = Path(args.config) if args.config else default_config_path()
    if args.config_cmd == "validate":
        cfg = _load(args)  # a missing or invalid file exits with the reason, without the file's values
        print(f"ok: {path} (version {cfg.version}, {len(cfg.backends)} backend(s))")
    elif args.config_cmd == "show":
        print(config_to_yaml(load_config(path)))
    elif args.config_cmd == "example":
        from .config import example_config

        print(config_to_yaml(example_config()))
    elif args.config_cmd == "migrate":
        import yaml

        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        v = int(raw.get("version", 0))
        from . import CONFIG_VERSION

        if v == CONFIG_VERSION:
            print("config already at the current version; nothing to do")
            return
        sys.exit(f"no migration path from version {v} to {CONFIG_VERSION} in this build")


def cmd_eval(args: argparse.Namespace) -> None:
    from .evaluation.harness import run_eval_cli

    run_eval_cli(args)


def cmd_sandbox(args: argparse.Namespace) -> None:
    """Verify the code-evaluation sandbox on this host. Exit 0 only when a backend exists and every
    isolation check passed; nothing is installed or pulled."""
    from .evaluation.isolation_check import format_report, run_checks

    rep = run_checks()
    print(json.dumps(rep, indent=2) if args.json else format_report(rep))
    sys.exit(0 if rep["ok"] else (2 if rep["backend"] is None else 1))


def cmd_measurements(args: argparse.Namespace) -> None:
    """Show which quality evidence routing uses per deployment and task (no inference)."""
    from .evaluation.coverage import coverage, format_coverage
    from .routing.router import Router
    from .store import Store

    cfg = _load(args)

    async def _run() -> dict:
        db = cfg.resolve(cfg.server.state_db)
        r = Router(cfg, Store(db) if db.exists() else None)
        try:
            await r.refresh()
            return coverage(r.registry.all(), cfg.routing)
        finally:
            await r.aclose()

    rep = asyncio.run(_run())
    print(json.dumps(rep, indent=2) if args.json else format_coverage(rep))


_RESEARCH_TEMPLATE = """\
# Counts from YOUR OWN web-research trials of one deployment. Fill in what you observed; nothing here is
# estimated for you. Import with:  modelsaar research import <this file>
research_measurement: 1
deployment: {deployment}
fingerprint: {fingerprint}        # the model and serving configuration these trials ran on; import refuses if it changed
measured_at: {now}   # when the trials were run (ISO 8601 with a UTC offset)
protocol:                         # labels kept with the numbers; never interpreted
  harness: ""                     # the client and version that ran the trials
  search_tool: ""                 # the tool the model had to call
  dataset: ""                     # which prompts
  checker: ""                     # how claims were checked against the cited sources
# One record per trial (preferred: gives a joint per-trial score).
#   searched:         the model executed a fresh web search in this trial and the tool returned results
#                     (an answer from memory, or a search that was announced but not executed, is false)
#   claims_checked:   claims in the answer that you compared with the source it cited
#   claims_supported: of those, the ones the cited source supports
#   id:               optional label for the trial; a repeated id is refused (no trial is counted twice)
trials:
  - {{id: "", searched: true, claims_checked: 0, claims_supported: 0}}
# Or, instead of `trials`, totals only:
# counts:
#   trials: 0
#   search_executed: 0
#   claims_checked: 0
#   claims_supported: 0
#   joint_successes: 0            # optional: trials that searched AND passed your citation bar
"""


def _research_registry(cfg: Config):  # type: ignore[no-untyped-def]
    """(deployments, store) as routing sees them now: discovery runs, stored evidence is applied."""
    from .routing.router import Router
    from .store import Store

    store = Store(cfg.resolve(cfg.server.state_db))

    async def _run():  # type: ignore[no-untyped-def]
        r = Router(cfg, store)
        try:
            await r.refresh()
            return r.registry.all()
        finally:
            await r.aclose()

    return asyncio.run(_run()), store


def _research_rows(cfg: Config, deps) -> list[dict[str, Any]]:  # type: ignore[no-untyped-def]
    from .routing.scoring import research_evidence

    rows = []
    for d in sorted(deps, key=lambda x: x.id):
        if d.role != "generative" or not d.enabled:
            continue
        ev = research_evidence(d, cfg.routing)
        m = d.measurements.get("research")
        rows.append({"deployment": d.id, "fingerprint": d.fingerprint, "healthy": d.healthy, **ev.as_dict(), "protocol": ((m.conditions or {}).get("protocol") or {}) if m else {}})
    rows.sort(key=lambda r: (not r["used_for_ranking"], -(r.get("joint") or {}).get("score", 0.0) if r["used_for_ranking"] else 0.0, r["deployment"]))
    return rows


def _research_table(cfg: Config, rows: list[dict[str, Any]]) -> str:
    rc = cfg.routing.research
    out = [
        'Research evidence used by routing (task label "research"). Nothing here runs a model.',
        f"policy: used from {rc.min_trials} trials on, while younger than {rc.max_age_days:g} days; both components required; "
        f"intent detection {'on' if rc.detect else 'OFF (routing.research.detect: false)'}",
        "",
        f"{'deployment':40s} {'status':17s} {'joint':>6s}  {'search executed':24s} {'claims supported':26s} {'age':>7s}",
    ]
    for r in rows:
        if "trials" not in r:
            out.append(f"{r['deployment'][:40]:40s} {r['status']:17s} {'-':>6s}  {'-':24s} {'-':26s} {'-':>7s}")
        else:
            se, ca, j = r["search_execution"], r["citation_accuracy"], r["joint"]
            iv = lambda x: "" if not x.get("interval95") else f" [{x['interval95'][0]:.2f},{x['interval95'][1]:.2f}]"  # noqa: E731
            sec = f"{se['executed']}/{se['trials']} {se['rate']:.2f}{iv(se)}"
            cac = f"{ca['supported']}/{ca['checked']}" + (f" {ca['rate']:.2f}{iv(ca)}" if ca["rate"] is not None else " not measured")
            out.append(f"{r['deployment'][:40]:40s} {r['status']:17s} {j['score']:6.3f}  {sec:24s} {cac:26s} {str(r['age_days']) + ' d':>7s}")
            out.append(f"{'':40s} joint method: {j['method']}" + (f", 95% interval {j['interval95'][0]:.2f}..{j['interval95'][1]:.2f}" if j.get("interval95") else ""))
        if not r["used_for_ranking"]:
            out.append(f"{'':40s} not used: {r['why']}")
    used = [r["deployment"] for r in rows if r["used_for_ranking"]]
    out += [
        "",
        (f"ranked on measurements: {', '.join(used)} (highest joint score first). " if used else "no deployment has a usable research measurement: research requests are ranked on labelled priors. ")
        + "Deployments marked not used are ranked on their prior.",
        "joint = the number routing uses. per_trial: mean over trials of supported/checked for a trial that searched (0 otherwise);",
        "pass_count: joint_successes/trials; product_of_rates: search rate x citation accuracy (totals only; assumes independence).",
        "Intervals are 95% (Wilson for counts); claims within one answer are not independent, so the citation interval is optimistic.",
        "See what a request would do:  modelsaar explain -m 'do deep web research on <topic>' --tools",
    ]
    return "\n".join(out)


def cmd_research(args: argparse.Namespace) -> None:
    """Research evidence: a template, import of an operator's own trial counts, and what routing uses."""
    import yaml

    from .routing.research import IMPORT_SOURCE, RESEARCH, InvalidMeasurement, parse_file

    cfg = _load(args)
    if args.action in ("template", "import", "remove") and not args.target:
        sys.exit(f"usage: modelsaar research {args.action} <{'file' if args.action == 'import' else 'deployment'}>")
    if args.action == "import":
        try:
            data = yaml.safe_load(Path(args.target).read_text(encoding="utf-8"))
            parsed = parse_file(data)
        except OSError as e:
            sys.exit(f"cannot read {args.target}: {e}")
        except yaml.YAMLError as e:
            sys.exit(f"{args.target} is not valid YAML or JSON: {e}")
        except InvalidMeasurement as e:
            sys.exit(f"{args.target}: {e}\nnothing was imported")
    deps, store = _research_registry(cfg)
    try:
        by_id = {d.id: d for d in deps}
        if args.action == "check":
            rows = _research_rows(cfg, deps)
            print(json.dumps({"policy": cfg.routing.research.model_dump(), "deployments": rows}, indent=2) if args.json else _research_table(cfg, rows))
            return
        if args.action == "remove":
            n = store.delete_measurements(args.target, RESEARCH, IMPORT_SOURCE)
            print(f"removed {n} imported research measurement(s) for {args.target} (all fingerprints). A running gateway stops using them at its next discovery refresh.")
            return
        dep = by_id.get(args.target if args.action == "template" else parsed.deployment)
        if dep is None:
            sys.exit(f"no deployment {(args.target if args.action == 'template' else parsed.deployment)!r} is discovered right now (see `modelsaar discover`); its backend must be reachable so that the fingerprint can be read")
        if args.action == "template":
            from datetime import datetime

            print(_RESEARCH_TEMPLATE.format(deployment=dep.id, fingerprint=dep.fingerprint, now=datetime.now().astimezone().isoformat(timespec="seconds")), end="")
            return
        if dep.role != "generative":
            sys.exit(f"{dep.id} is a {dep.role} deployment; research measurements apply to generative deployments")
        if parsed.fingerprint != dep.fingerprint:
            sys.exit(
                f"{args.target}: fingerprint {parsed.fingerprint} is not the current fingerprint of {dep.id} ({dep.fingerprint}).\n"
                "The model or its serving configuration changed since the trials, so these counts describe something else.\n"
                "Run the trials again on the current deployment (`modelsaar research template` prints its fingerprint). Nothing was imported."
            )
        from .registry import Measurement
        from .routing.scoring import research_evidence

        row = parsed.measurement()
        dep.measurements[RESEARCH] = Measurement(**row)
        ev = research_evidence(dep, cfg.routing)
        report = {"deployment": dep.id, "fingerprint": dep.fingerprint, "imported": not args.dry_run, **ev.as_dict(), "file_sha256": parsed.digest}
        if not args.dry_run:
            store.save_measurement(dep.id, dep.fingerprint, row)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(_research_table(cfg, [{**report, "protocol": parsed.protocol}]))
            print()
            print(
                "dry run: nothing was written." if args.dry_run
                else f"imported for {dep.id} @ {dep.fingerprint}. A running gateway uses it from its next discovery refresh "
                f"(server.discovery_refresh_s = {cfg.server.discovery_refresh_s:g} s) or after a restart."
            )
    finally:
        store.close()


def cmd_demo(args: argparse.Namespace) -> None:
    """Start a SIMULATED backend plus a gateway so the UX can be tried without models."""
    import tempfile

    from .runtime import GatewayThread, free_port
    from .testing.fakebackend import FakeBackend, FakeModel

    fake = FakeBackend(
        [
            FakeModel("sim-small:1b", ["completion", "tools"], 8192, parameter_size="1.0B", loaded=True, good_at=["conversation", "summarization"]),
            FakeModel("sim-large:27b", ["completion", "tools", "vision", "thinking"], 32768, parameter_size="27B", size_bytes=18_000_000_000, good_at=["coding", "math", "agent", "extraction", "document_vision"]),
            FakeModel("sim-embed:0.6b", ["embedding"], 2048, parameter_size="0.6B"),
        ]
    )
    burl = fake.start()
    tmp = Path(tempfile.mkdtemp(prefix="modelsaar-demo-"))
    api_key, admin_key = generate_key("msk"), generate_key("msa")
    write_key_file(tmp / "keys/api_keys", [api_key])
    write_key_file(tmp / "keys/admin_key", [admin_key])
    cfg = Config(
        resource_pools=(ResourcePool(id="sim", max_concurrent=2),),
        backends=(BackendConfig(id="sim", type="ollama", base_url=burl, resource_pool="sim"),),
    )
    cfg = cfg.model_copy(update={"server": cfg.server.model_copy(update={"port": args.port or free_port()}), "config_path": str(tmp / "config.yaml"), "config_hash": "demo"})
    write_config_atomic(cfg, tmp / "config.yaml")
    gw = GatewayThread(cfg)
    url = gw.start()
    print("*** SIMULATED DEMO: the 'models' are fake backends that echo structure; no real inference happens. ***")
    print(f"gateway:   {url}/v1     config: {tmp / 'config.yaml'}")
    print(f"API key:   {api_key}")
    print(f"admin key: {admin_key}")
    print(f"status UI: {url}/admin/ui")
    print(f"try:  curl -s {url}/v1/chat/completions -H 'Authorization: Bearer {api_key}' -H 'Content-Type: application/json' -d '{{\"model\":\"auto\",\"messages\":[{{\"role\":\"user\",\"content\":\"Write a Python function\"}}]}}'")
    print(f"      MODELSAAR_CONFIG={tmp / 'config.yaml'} modelsaar explain --message 'refactor this python code' --tools")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        gw.stop()
        fake.stop()


def _owned_files(home: Path, cfg: Config | None) -> tuple[list[Path], list[Path]]:
    """Files ModelSaar creates under its home, and the directories it creates for them."""
    api = cfg.resolve(cfg.server.api_keys_file) if cfg else home / "keys/api_keys"
    adm = cfg.resolve(cfg.server.admin_key_file) if cfg else home / "keys/admin_key"
    db = cfg.resolve(cfg.server.state_db) if cfg else home / "state/modelsaar.db"
    files = [home / "config.yaml", home / "config.yaml.tmp", api, api.with_name(api.name + ".tmp"), adm, adm.with_name(adm.name + ".tmp")]
    files += [db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm"), db.with_name(db.name + ".tmp")]
    files += sorted(home.glob("config.yaml.bak*")) if home.exists() else []
    dirs = sorted({api.parent, adm.parent, db.parent} - {home}, key=lambda d: len(d.parts), reverse=True)
    return files, dirs


def cmd_uninstall(args: argparse.Namespace) -> None:
    path = Path(args.config) if args.config else default_config_path()
    home = path.parent
    print("ModelSaar uninstall removes ONLY the gateway's own files:")
    print(f"  {home}  (config.yaml and its backups, its key files, its state database)")
    print("It does NOT remove models from your inference runtime, nor any client configuration,")
    print("nor any other file you placed under that directory.")
    print("Client configs changed with `client-config --apply` have .bak-<timestamp> backups next to them.")
    print("Afterwards remove the package with: pip uninstall modelsaar   (or `uv tool uninstall modelsaar`)")
    if not args.yes:
        ans = input(f"delete ModelSaar's files under {home}? [y/N] ").strip().lower()
        if ans != "y":
            print("aborted")
            return
    if not home.exists():
        print(f"{home} does not exist; nothing to remove")
        return
    cfg: Config | None
    try:
        cfg = load_config(path) if path.exists() else None
    except Exception:
        cfg = None  # unparseable config: fall back to the default layout
    files, dirs = _owned_files(home, cfg)
    # Safety boundaries: never operate through symlinks, never outside home.
    for p in [home, *dirs]:
        if p.is_symlink():
            sys.exit(f"{p} is a symlink; refusing to delete through it. Remove ModelSaar's files manually.")
    for f in files:
        try:
            f.resolve().relative_to(home.resolve())
        except ValueError:
            sys.exit(f"{f} resolves outside {home}; refusing. Remove ModelSaar's files manually.")
    for f in files:
        if f.is_symlink():
            print(f"skipped {f} (symlink)")
            continue
        if f.exists():
            f.unlink()
            print(f"removed {f}")
    for d in [*dirs, home]:
        try:
            d.rmdir()
            print(f"removed {d}")
        except OSError:
            if d.exists():
                left = sorted(os.listdir(d))
                print(f"left in place: {d} (not created by ModelSaar or not empty: {left[:5]}{'...' if len(left) > 5 else ''})")


# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="modelsaar", description="ModelSaar - intelligent routing for local AI models")
    p.add_argument("--config", help="path to config.yaml (default: $MODELSAAR_CONFIG or ~/.modelsaar/config.yaml)")
    p.add_argument("--version", action="version", version=f"modelsaar {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="create config + keys, discover an endpoint")
    s.add_argument("--endpoint", help="backend base URL (e.g. http://127.0.0.1:11434)")
    s.add_argument("--type", choices=["ollama", "openai_compatible"], default="ollama")
    s.add_argument("--backend-id", default="ollama")
    s.add_argument("--port", type=int, default=8484)
    s.add_argument("--profile", choices=["quality", "balanced", "fast"], default="quality")
    s.add_argument("--max-concurrent", type=int, default=1, help="concurrent inferences on the local machine pool")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("discover", help="discover deployments and show states/capabilities")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_discover)

    s = sub.add_parser("probe", help="verify capabilities with live probes (uses local compute)")
    s.add_argument("deployment", nargs="*", help="deployment id(s)")
    s.add_argument("--all", action="store_true")
    from .probes import PROBE_NAMES  # the one list of probes: the CLI offers exactly what run_probes accepts

    s.add_argument("--which", nargs="*", choices=sorted(PROBE_NAMES))
    s.add_argument("--timeout", type=float, default=120.0)
    s.add_argument("--json", action="store_true")
    s.add_argument("--offline", action="store_true", help="probe directly instead of through a running gateway (refused while a gateway listens unless --allow-concurrent)")
    s.add_argument("--allow-concurrent", action="store_true", help="accept uncoordinated inference next to a running gateway/other process")
    s.set_defaults(fn=cmd_probe)

    s = sub.add_parser("serve", help="start the gateway")
    s.add_argument(
        "--trust-loopback", action="store_true",
        help="set security.trust_loopback for this run (not written to the file); refused unless server.host is "
        "exactly 127.0.0.1, security.allow_lan is false and no container marker is present",
    )  # fmt: skip
    s.set_defaults(fn=cmd_serve)

    s = sub.add_parser("status", help="status of a running gateway")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("lifecycle", help="managed model lifecycle on opt-in backends: status, load, unload, release a lease; pull an allow-listed model")
    s.add_argument("action", choices=["status", "load", "place", "unload", "release", "pull", "pull-cancel"])
    s.add_argument("target", nargs="?", help="deployment id (load/place/unload), lease id (release) or backend id (pull, pull-cancel)")
    s.add_argument("model", nargs="?", help="with pull: the exact model name with its tag, from that backend's pull_allowlist")
    s.add_argument("--wait", action="store_true", help="with pull: wait for the download to end and exit non-zero unless it ended ok")
    s.add_argument("--hold", type=float, default=None, help="with load: keep a lease for this many seconds (blocks unload through the gateway)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_lifecycle)

    s = sub.add_parser("judge", help="optional LLM-judge pass over rubric tasks (separate report; never merged into eval scores)")
    s.add_argument("--judge", required=True, help="deployment id of the judge (an explicit id, not an alias)")
    s.add_argument("--candidates", nargs="+", required=True, help="deployment ids whose answers are graded")
    s.add_argument("--tasks", help="task file (default: the built-in fixtures)")
    s.add_argument("--limit", type=int, default=0)
    s.add_argument("--out", help="write the JSON report here")
    s.set_defaults(fn=lambda a: __import__("modelsaar.evaluation.judge", fromlist=["run_judge_cli"]).run_judge_cli(a))

    s = sub.add_parser("learn", help="opt-in adaptive learning: status, build a policy version, activate, rollback, purge")
    s.add_argument("action", choices=["status", "build", "activate", "rollback", "purge"])
    s.add_argument("version", nargs="?", type=int, help="policy version (activate)")
    s.set_defaults(fn=cmd_learn)

    s = sub.add_parser("doctor", help="diagnose configuration, backends, context and capability issues")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_doctor)

    s = sub.add_parser("explain", help="dry-run routing for a request and show the decision")
    s.add_argument("--model", default="auto")
    s.add_argument("--message", "-m")
    s.add_argument("--file", help="JSON file with a full chat completions body")
    s.add_argument("--tools", action="store_true", help="add a sample agent tool")
    s.add_argument("--image", action="store_true", help="add a sample image part")
    s.add_argument("--json-schema", action="store_true", help="request strict JSON schema output")
    s.add_argument("--live", action="store_true", help="ask the running gateway instead of routing offline")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_explain)

    s = sub.add_parser("audit", help="hash-chained audit export of the decision log (docs/audit-export.md)")
    aus = s.add_subparsers(dest="audit_cmd", required=True)
    a = aus.add_parser("export", help="export decisions recorded in [--from, --to) (UTC) as JSON Lines or CSV plus a manifest")
    a.add_argument("--from", dest="from_", required=True, metavar="DATE", help="UTC start, inclusive (ISO 8601; a bare date is 00:00Z)")
    a.add_argument("--to", required=True, metavar="DATE", help="UTC end, exclusive (ISO 8601; a bare date is 00:00Z)")
    a.add_argument("--format", choices=["json", "csv"], default="json")
    a.add_argument("--out", required=True, metavar="PATH", help="data file; the manifest is PATH.manifest.json")
    a.add_argument("--via", choices=["store", "gateway"], default="store",
                   help="store: read the state database directly (default); gateway: GET /admin/audit/export with the admin key")
    a.add_argument("--force", action="store_true", help="replace an existing data file and manifest")
    a.set_defaults(fn=cmd_audit)
    v = aus.add_parser("verify", help="recompute an export's hash chain and check it against PATH.manifest.json (exit 0 = intact)")
    v.add_argument("path", metavar="PATH", help="the data file written by `audit export`; its manifest is PATH.manifest.json")
    v.add_argument("--json", action="store_true", help="print the result as JSON (ok, count, kind, index, detail, ...)")
    v.set_defaults(fn=cmd_audit_verify)

    s = sub.add_parser("decisions", help="recent decisions from a running gateway")
    s.add_argument("request_id", nargs="?")
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(fn=cmd_decisions)

    s = sub.add_parser("test", help="send a test request through a running gateway")
    s.add_argument("--model", default="auto")
    s.add_argument("--message", default="Reply with one word: ready")
    s.set_defaults(fn=cmd_test)

    s = sub.add_parser("client-config", help="generate (and optionally apply) client configuration")
    s.add_argument("client", choices=["open-webui", "openclaw", "opencode", "opencode-v2", "hermes", "claude-code", "cursor", "cline"])
    s.add_argument("--docker", action="store_true", help="client runs in a container (use host.docker.internal)")
    s.add_argument("--path", help="config file to merge into (default: the client's documented location)")
    s.add_argument("--dry-run", action="store_true", help="show the merged file without writing")
    s.add_argument("--apply", action="store_true", help="write the merged file (backup created)")
    s.set_defaults(fn=cmd_client_config)

    s = sub.add_parser("tools", help="hosted tools (opt-in): catalogue status, caller ids, registered documents, call audit")
    s.add_argument("action", choices=["status", "callers", "documents", "add-document", "remove-document", "calls"])
    s.add_argument("target", nargs="?", help="document set (documents, add-document, remove-document)")
    s.add_argument("item", nargs="?", help="a UTF-8 text file (add-document) or a file_id (remove-document)")
    s.add_argument("--name", help="with add-document: the filename to record (default: the file's name)")
    s.add_argument("--limit", type=int, default=50, help="with calls: how many recent calls")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_tools)

    s = sub.add_parser("keys", help="show or rotate keys")
    ks = s.add_subparsers(dest="keys_cmd", required=True)
    k = ks.add_parser("show")
    k.add_argument("--reveal", action="store_true")
    k = ks.add_parser("ensure", help="create missing key files (idempotent; never rotates). Used by the container entrypoint.")
    k = ks.add_parser("rotate")
    k.add_argument("--admin", action="store_true")
    s.set_defaults(fn=cmd_keys)

    s = sub.add_parser("config", help="validate/show/migrate the config")
    cs = s.add_subparsers(dest="config_cmd", required=True)
    for name in ("validate", "show", "example", "migrate"):
        cs.add_parser(name)
    s.set_defaults(fn=cmd_config)

    s = sub.add_parser("eval", help="run the evaluation harness")
    s.add_argument("--mode", choices=["simulated", "live"], default="simulated")
    s.add_argument("--tasks", help="JSONL task file (default: built-in synthetic fixtures)")
    s.add_argument("--suite", choices=["suite2"], help="run a built-in task suite (all six suite2 files); not with --tasks")
    s.add_argument("--out", help="write the JSON report here")
    s.add_argument("--limit", type=int, default=0)
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--save-measurements", action="store_true", help="live mode: store per-deployment quality/latency evidence for routing")
    s.add_argument("--probe", action="store_true", help="live mode: run capability probes on every deployment first")
    s.add_argument(
        "--deployments",
        nargs="*",
        help="live mode: restrict the sweep, baselines and the `auto` alias to these deployment ids (or bare model names when unambiguous)",
    )
    s.add_argument("--checkpoint", help="per-task record file (JSONL) for resumable runs; default <out>.records.jsonl when --out is given")
    s.add_argument("--resume", action="store_true", help="skip tasks already recorded in the checkpoint file")
    s.add_argument("--allow-concurrent", action="store_true", help="live mode: run even if a gateway/other process listens on the configured port")
    s.add_argument("--report-md", metavar="PATH", help="also write a reproducible Markdown report (task ids and scores only; no timings)")
    s.add_argument("--report-html", metavar="PATH", help="also write a reproducible, self-contained HTML report (no scripts or external assets)")
    s.set_defaults(fn=cmd_eval)

    s = sub.add_parser("sandbox", help="verify that model-written code can only run isolated on this host (used by eval code tasks)")
    s.add_argument("action", choices=["check"])
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_sandbox)

    s = sub.add_parser("measurements", help="show which quality evidence routing uses per deployment and task (measured, prior or none)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_measurements)

    s = sub.add_parser("research", help="web-research evidence: import your own trial counts (search execution, citation accuracy) and see what routing uses")
    s.add_argument("action", choices=["template", "import", "check", "remove"])
    s.add_argument("target", nargs="?", help="template/remove: a deployment id; import: the measurement file (YAML or JSON)")
    s.add_argument("--dry-run", action="store_true", help="import: validate and show the computed scores without writing")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_research)

    s = sub.add_parser("demo", help="start a SIMULATED backend + gateway to try the UX without models")
    s.add_argument("--port", type=int, default=0)
    s.set_defaults(fn=cmd_demo)

    s = sub.add_parser("uninstall", help="remove ModelSaar's own files (never models or client configs)")
    s.add_argument("--yes", action="store_true")
    s.set_defaults(fn=cmd_uninstall)
    return p


def _tolerant_output() -> None:
    """Never let printing end a command. Model output and a few of our own marks are not representable in
    every console code page (a Windows console or pipe is typically cp1252 or cp437, and a POSIX locale may
    be plain ASCII); an unencodable character is shown as ``?`` instead of raising UnicodeEncodeError
    half-way through a command that already did its work. The stream's encoding itself is left alone."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if (stream.encoding or "").lower().replace("-", "") != "utf8":
                stream.reconfigure(errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError, OSError):
            pass  # replaced or closed stream (embedding, tests): nothing to adjust


def main(argv: list[str] | None = None) -> None:
    _tolerant_output()
    p = build_parser()
    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":  # pragma: no cover
    main()
