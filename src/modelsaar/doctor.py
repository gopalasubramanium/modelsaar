"""`modelsaar doctor`: practical diagnostics with actionable messages."""

from __future__ import annotations

import asyncio
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from .config import Config, read_keys
from .localaddr import port_state
from .routing.router import Router


@dataclass
class Finding:
    level: str  # ok | warn | fail
    area: str
    message: str
    remedy: str = ""


@dataclass
class DoctorReport:
    findings: list[Finding] = field(default_factory=list)

    def add(self, level: str, area: str, message: str, remedy: str = "") -> None:
        self.findings.append(Finding(level, area, message, remedy))

    @property
    def failures(self) -> int:
        return sum(1 for f in self.findings if f.level == "fail")

    def as_dict(self) -> dict[str, Any]:
        return {"findings": [f.__dict__ for f in self.findings], "failures": self.failures}


def _in_container() -> bool:
    return Path("/.dockerenv").exists() or os.environ.get("MODELSAAR_IN_CONTAINER") == "1"


async def run_doctor(cfg: Config | None, cfg_error: str | None, path: Path) -> DoctorReport:
    rep = DoctorReport()
    if cfg is None:
        rep.add("fail", "config", f"cannot load {path}: {cfg_error}", "run `modelsaar init` or fix the YAML")
        return rep
    rep.add("ok", "config", f"loaded {path} (version {cfg.version}, hash {cfg.config_hash})")

    # Keys & file permissions
    for label, p in (("api keys", cfg.resolve(cfg.server.api_keys_file)), ("admin key", cfg.resolve(cfg.server.admin_key_file))):
        if not p.exists() or not read_keys(p):
            rep.add("fail", "auth", f"{label} file missing or empty: {p}", "run `modelsaar keys rotate` or `modelsaar init`")
            continue
        if os.name == "nt":
            # POSIX permission bits say nothing on Windows (every file reads as 0o666). Who can read the
            # file is decided by its ACL, which it inherits from its folder; this check does not inspect ACLs.
            try:
                in_profile = p.resolve().is_relative_to(Path.home().resolve())
            except (OSError, RuntimeError):
                in_profile = False
            if in_profile:
                rep.add("ok", "auth", f"{label} present ({p}); inside your user profile, whose ACL decides who can read it (ACLs are not inspected)")
            else:
                rep.add(
                    "warn", "auth", f"{label} file {p} is outside your user profile; its folder's ACL decides who can read it (ACLs are not inspected)",
                    "keep the ModelSaar home inside your user profile, or restrict the keys folder to your account (icacls)",
                )
            continue
        mode = stat.S_IMODE(p.stat().st_mode)
        if mode & 0o077:
            rep.add("warn", "auth", f"{label} file {p} is readable by other users (mode {oct(mode)})", f"chmod 600 {p}")
        else:
            rep.add("ok", "auth", f"{label} present ({p})")

    # Bind / exposure
    if cfg.server.host not in ("127.0.0.1", "localhost", "::1"):
        rep.add(
            "warn",
            "network",
            f"gateway binds to {cfg.server.host} (LAN exposure enabled: allow_lan={cfg.security.allow_lan})",
            "ensure TLS termination or a trusted private tunnel; keys travel in cleartext over plain HTTP",
        )
    else:
        rep.add("ok", "network", f"gateway binds to loopback {cfg.server.host}:{cfg.server.port}")
    port, port_why = port_state(cfg.server.host, cfg.server.port)
    if port == "listening":
        rep.add(
            "warn",
            "network",
            f"port {cfg.server.port} is already accepting connections (a running gateway or another service)",
            "stop the other service or change server.port",
        )
    elif port == "unknown":
        rep.add("warn", "network", f"could not establish whether port {cfg.server.port} is free ({port_why})", "check what holds the port, or change server.port")
    if cfg.security.log_prompts and not cfg.hosted_tools.enabled:
        # log_prompts only adds hosted-tool call arguments and results to the hosted-tool audit (WO 5.4); it never
        # puts prompt or completion text into decision records, logs or exports.
        rep.add("warn", "privacy", "security.log_prompts is enabled but has no effect while hosted tools are disabled: it only adds hosted tool arguments and results to the hosted-tool audit", "disable unless debugging a hosted tool")
    if cfg.security.locality_mode == "allow_remote":
        rep.add("warn", "privacy", "locality_mode=allow_remote: remote/cloud-forwarded deployments are eligible")
    ht = cfg.hosted_tools
    if ht.enabled:
        names = ht.names()
        rep.add("ok", "hosted tools", f"enabled: {len(names)} catalogue tool(s) ({', '.join(sorted(names)) or 'none'}); the gateway may connect to {', '.join(ht.allowed_hosts) or 'no host'} on behalf of a model")
        if ht.default_tools:
            rep.add("warn", "hosted tools", f"default_tools gives every API key {', '.join(ht.default_tools)}", "prefer per-key hosted_tools.access entries")
        if not ht.default_tools and not ht.access:
            rep.add("warn", "hosted tools", "no key may use any hosted tool (no access entries, no default_tools)", "add hosted_tools.access; `modelsaar tools callers` prints each key's full SHA-256 identity")
        for t in (*ht.http, *ht.mcp):
            for header, env in t.header_env.items():
                if not os.environ.get(env):
                    rep.add("warn", "hosted tools", f"tool {t.name}: environment variable {env} (header {header}) is not set in this environment", "set it where the gateway runs; calls fail with tool_misconfigured until then")
        if any(t.method == "POST" for t in ht.http):
            rep.add("warn", "hosted tools", "POST tools change state on the model's request: " + ", ".join(t.name for t in ht.http if t.method == "POST"), "allow them only for keys that should be able to do that")
        if cfg.security.log_prompts:
            rep.add("warn", "privacy", "hosted tool arguments and results are written to the audit (security.log_prompts)", "disable unless debugging a hosted tool")

    # Backends
    for b in cfg.backends:
        if b.locality == "cloud":
            # A cloud backend (local_first_burst, ADR-002) is contacted only by an escalated dispatch, never by a check.
            rep.add("ok", f"backend:{b.id}", f"cloud backend at {b.base_url}: not contacted (reachable only through burst escalation)")
            continue
        parts = urlsplit(b.base_url)
        host = parts.hostname or ""
        if _in_container() and host in ("127.0.0.1", "localhost"):
            rep.add(
                "fail",
                f"backend:{b.id}",
                f"base_url {b.base_url} points at the container's own loopback; the host's inference server is not reachable there",
                "use http://host.docker.internal:<port> (macOS/Windows; Linux needs --add-host=host.docker.internal:host-gateway)",
            )
        try:
            async with httpx.AsyncClient(timeout=b.connect_timeout_s, follow_redirects=False) as c:
                probe_path = "/api/version" if b.type == "ollama" else "/models"
                r = await c.get(b.base_url + probe_path, headers=_auth_headers(b))
            if r.status_code == 200:
                rep.add("ok", f"backend:{b.id}", f"{b.type} reachable at {b.base_url}")
            elif r.status_code in (401, 403):
                rep.add("fail", f"backend:{b.id}", f"{b.base_url} rejects the gateway's credentials ({r.status_code})", f"set api_key_env for backend {b.id}")
            else:
                rep.add("warn", f"backend:{b.id}", f"{b.base_url}{probe_path} returned {r.status_code}")
        except httpx.HTTPError as e:
            rep.add(
                "fail",
                f"backend:{b.id}",
                f"cannot reach {b.base_url}: {e.__class__.__name__}",
                "start the inference server (e.g. `ollama serve`) or fix base_url; from Docker use host.docker.internal",
            )

    # Deployments (discovery-level checks)
    try:
        from .store import Store

        db = cfg.resolve(cfg.server.state_db)
        router = Router(cfg, Store(db) if db.exists() else None)
        await router.refresh()
    except Exception as e:
        rep.add("fail", "discovery", f"discovery failed: {e}")
        return rep
    deps = router.registry.all()
    if router.store:
        inv = router.store.invalidated_counts()
        if inv["probes"] or inv["measurements"]:
            rep.add(
                "warn",
                "evidence",
                f"{inv['probes']} probe row(s) and {inv['measurements']} measurement row(s) were written under an older "
                f"evidence scheme (current: {inv['scheme']}) and are no longer used for routing",
                "re-run `modelsaar probe --all` and `modelsaar eval --mode live --save-measurements`",
            )
        for d in deps:
            if d.raw_metadata.get("invalidated_probe_fingerprints"):
                rep.add(
                    "warn",
                    f"deployment:{d.id}",
                    f"stored probes exist for earlier fingerprint(s) {d.raw_metadata['invalidated_probe_fingerprints']}; the current "
                    f"fingerprint {d.fingerprint} (endpoint/identity/runtime/template/quant) has none",
                    f"run `modelsaar probe {d.id}`",
                )
    if not deps:
        rep.add("fail", "discovery", "no deployments discovered", "pull a model into your runtime (e.g. `ollama pull <model>`) or declare models in config")
    gen = [d for d in deps if d.role == "generative" and d.healthy and d.enabled]
    local_gen = [d for d in gen if d.locality == "local"]
    burst = cfg.security.locality_mode == "local_first_burst"
    if gen and not local_gen and cfg.security.local_only_routing:
        rep.add(
            "fail",
            "locality",
            "all generative deployments are remote or cloud; none is eligible for ordinary routing under local_first_burst "
            "(a cloud deployment is used only when burst escalation applies)"
            if burst else f"all generative deployments are remote/cloud-forwarded; none is eligible under {cfg.security.locality_mode}",
            "pull a local model" if burst else "pull a local model, or set security.locality_mode: allow_remote deliberately",
        )
    for d in deps:
        if d.locality == "remote" and cfg.security.local_only_routing:
            rep.add(
                "warn", f"deployment:{d.id}",
                "remote deployment discovered; excluded under local_first_burst, and an alias that includes it never escalates to cloud"
                if burst else f"cloud/remote alias discovered; excluded under {cfg.security.locality_mode}",
                "",
            )
        if d.role == "generative":
            unknown = [k for k in ("tools", "vision", "json_schema") if d.cap(k) == "unknown"]
            if unknown:
                rep.add(
                    "warn",
                    f"deployment:{d.id}",
                    f"capabilities unknown: {unknown} (requests needing them will not route here)",
                    f"run `modelsaar probe {d.id}` to verify",
                )
            src = d.raw_metadata.get("num_ctx_source", "")
            if src.startswith("assumed"):
                rep.add(
                    "warn",
                    f"deployment:{d.id}",
                    f"served context length is assumed ({d.context_length}); trained max is {d.raw_metadata.get('trained_context_length')}",
                    "set num_ctx in the Modelfile; or declare the runtime's server default once with backends[].default_context_length "
                    "(mirrors OLLAMA_CONTEXT_LENGTH); or add a deployments[] override with context_length",
                )
            elif src.startswith("remembered"):
                rep.add(
                    "warn",
                    f"deployment:{d.id}",
                    f"served context length {d.context_length} is {src}",
                    "it is re-verified the next time the model is observed loaded; disable backends[].remember_served_context if the runtime's context settings change",
                )
            configured = d.raw_metadata.get("configured_context_length")
            if isinstance(configured, int) and d.context_length and d.context_length < configured:
                rep.add(
                    "fail",
                    f"deployment:{d.id}",
                    f"the runtime serves context {d.context_length} (ollama /api/ps) but the configuration claims {configured} "
                    f"({d.raw_metadata.get('configured_context_source', '')[:80]}): the gateway routes by the served value so nothing is "
                    "truncated, but the declaration is wrong",
                    "lower the declared/override context_length (or the Modelfile num_ctx) to the served value, or raise the context on the runtime",
                )
    # Pool memory budgets: which evidence is in force, and where the static estimates are off.
    for p in cfg.resource_pools:
        if p.memory_gb is None:
            continue
        members = [d for d in deps if d.resource_pool == p.id]
        resident = [d for d in members if d.loaded]
        if p.memory_evidence != "observed":
            rep.add("warn", f"pool:{p.id}", "memory_evidence: estimate — resident models are counted at static (weights-only) estimates, which do not include the context allocation", "set memory_evidence: observed (the default) unless you rely on the 0.2.0 behaviour")
            continue
        total = 0.0
        for d in resident:
            gb, source = d.pool_memory(p.kind, p.memory_evidence)
            total += gb or 0.0
            obs = d.observed_memory_gb(p.kind)
            est = d.memory_gb_estimate
            if obs is not None and est is not None and obs > est * 1.1 and obs - est > 0.25 and not (d.memory_estimate_provenance or "").startswith("operator"):
                rep.add(
                    "warn",
                    f"deployment:{d.id}",
                    f"resident at {obs} GB by the runtime's report (context {d.memory_observation.get('context_length', '?')}) against a static estimate of {est} GB: "
                    "the estimate does not include the context allocation. The observation is used while the model is resident and as its cold figure afterwards",
                    "",
                )
            o = d.memory_observation
            if p.kind == "gpu" and isinstance(o.get("size"), int) and isinstance(o.get("size_vram"), int) and o["size_vram"] < o["size"]:
                rep.add(
                    "warn",
                    f"deployment:{d.id}",
                    f"{round((o['size'] - o['size_vram']) / 1e9, 2)} GB of this model is outside GPU memory (CPU offload); pool {p.id} is kind gpu and counts only the GPU share",
                    "lower the context or use a smaller model if full GPU placement is expected",
                )
        view = router.admission.stats().get(f"pool:{p.id}", {})
        extra = view.get("memory_unattributed") or []
        if extra:
            rep.add(
                "warn",
                f"pool:{p.id}",
                "resident on the runtime but not a registry deployment (still counted against the budget): " + ", ".join(f"{u['backend']}/{u['model']}" for u in extra),
                "they were loaded outside the gateway; `ollama stop <model>` frees the memory",
            )
        if not any(getattr(router.adapters.get(d.backend_id), "reports_resident_memory", False) for d in members):
            rep.add("warn", f"pool:{p.id}", "no backend in this pool reports resident memory; the budget rests on static estimates and declared values", "declare memory_gb_estimate per model for runtimes other than Ollama")
        else:
            rep.add("ok", f"pool:{p.id}", f"memory budget {p.memory_gb} GB ({p.kind}): {len(resident)} resident model(s) counted at {round(total, 2)} GB from the runtime's own report")
    cl = cfg.routing.classifier
    if cl.enabled:
        cd = router.registry.get(f"{cl.backend}/{cl.model}")
        if not cd:
            rep.add("fail", "classifier", f"configured classifier {cl.backend}/{cl.model} not discovered", "fix routing.classifier or disable it")
        elif cd.locality != "local" and cfg.security.local_only_routing:
            rep.add("fail", "classifier", f"classifier deployment is {cd.locality} under {cfg.security.locality_mode}", "choose a local classifier model")
        elif cl.mode == "decision" and cd.role != "decision":
            rep.add("fail", "classifier", f"classifier mode 'decision' but {cd.id} has role {cd.role}", "point routing.classifier.model at a decision model (e.g. Ollama nimble/clef/laya) or use mode: chat")
        elif cl.mode == "chat" and cd.role != "generative":
            rep.add("fail", "classifier", f"classifier mode 'chat' but {cd.id} has role {cd.role}", "set routing.classifier.mode: decision for a decision model or choose a generative model")
        else:
            rep.add("ok", "classifier", f"classifier {cd.id} available (mode {cl.mode})")
    else:
        rep.add("ok", "classifier", "optional classifier disabled (deterministic routing only)")
    for a, _ in cfg.aliases.items():
        if router.alias_contract(a) is None:
            rep.add("warn", f"alias:{a}", "not advertised: no usable deployment satisfies this alias", "")
        else:
            rep.add("ok", f"alias:{a}", f"advertised with {len(router.alias_contract(a)['deployments'])} deployment(s)")
    await router.aclose()
    return rep


def _auth_headers(b) -> dict[str, str]:  # type: ignore[no-untyped-def]
    key = b.api_key or (os.environ.get(b.api_key_env) if b.api_key_env else None)
    return {"Authorization": f"Bearer {key}"} if key else {}


def run_doctor_sync(cfg: Config | None, cfg_error: str | None, path: Path) -> DoctorReport:
    return asyncio.run(run_doctor(cfg, cfg_error, path))
