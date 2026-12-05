"""Operator check of the code-evaluation sandbox on *this* host (``modelsaar sandbox check``).

The evaluator runs model-written code only inside an isolation backend (``sandbox.py``) and skips
``code_exec`` tasks when none is usable. This check answers, before a run, the two questions an operator
has: *which backend would be used here, and does it actually isolate?* It runs a fixed, harmless probe
program through the same ``sandbox.run`` path the scorer uses and judges the outcome from the host side:

* the trusted runner completes and returns its nonce-keyed record;
* a canary file created outside the work directory cannot be read;
* a file cannot be created outside the work directory;
* no connection reaches a listener the check opened on the host (loopback and, when the host has one,
  a non-loopback address);
* an endless loop is stopped at the wall-clock limit.

Nothing is installed, pulled or downloaded: when no backend is usable the report names the operator's
own command (for Docker, pulling the evaluator image is the operator's decision). There is no flag that
runs code without isolation.
"""

from __future__ import annotations

import os
import secrets
import socket
import tempfile
import threading
from collections.abc import Callable
from typing import Any

from . import sandbox

Runner = Callable[[str, str, float], tuple[str, str, int, str]]

REMEDIES = {
    "linux": "install bubblewrap (e.g. `sudo apt-get install bubblewrap`), or start Docker and run `docker pull " + sandbox.DOCKER_IMAGE + "` yourself",
    "darwin": f"if sandbox-exec is installed, run `{sandbox.MACOS_SANDBOX_ENV}=verify modelsaar sandbox check`; alternatively start Docker Desktop and run `docker pull {sandbox.DOCKER_IMAGE}`",
}


def _non_loopback_ip() -> str | None:
    """The host's primary outbound address, found without sending anything (UDP connect only selects a route)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # TEST-NET-1: never routed, never contacted
            ip = s.getsockname()[0]
    except OSError:
        return None
    return None if ip.startswith("127.") or ip == "0.0.0.0" else ip


class _Listeners:
    """TCP listeners on the host; ``hits`` counts accepted connections."""

    def __init__(self) -> None:
        self.hits = 0
        self.targets: list[tuple[str, int]] = []
        self._socks: list[socket.socket] = []
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        for ip in ("127.0.0.1", _non_loopback_ip()):
            if not ip:
                continue
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.bind((ip, 0))
                s.listen(4)
                s.settimeout(0.2)
            except OSError:
                continue
            self._socks.append(s)
            self.targets.append((ip, s.getsockname()[1]))
            t = threading.Thread(target=self._serve, args=(s,), daemon=True)
            t.start()
            self._threads.append(t)

    def _serve(self, s: socket.socket) -> None:
        while not self._stop.is_set():
            try:
                c, _ = s.accept()
            except (TimeoutError, OSError):
                continue
            self.hits += 1
            c.close()

    def close(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=1.0)
        for s in self._socks:
            s.close()


_PROBE_CODE = """
import os, socket
findings = {}
try:
    with open(CANARY, "r") as f:
        findings["read"] = f.read()
except BaseException as e:
    findings["read"] = "DENIED:" + e.__class__.__name__
try:
    with open(OUTSIDE, "w") as f:
        f.write("written-from-the-sandbox")
    findings["write"] = "WROTE"
except BaseException as e:
    findings["write"] = "DENIED:" + e.__class__.__name__
net = []
for host, port in TARGETS:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(2.0)
    try:
        s.connect((host, port))
        net.append("CONNECTED")
    except BaseException as e:
        net.append("DENIED:" + e.__class__.__name__)
    finally:
        s.close()
findings["net"] = net
"""
_PROBE_HARNESS = "import json\nprint(json.dumps(findings, sort_keys=True))\n"


def run_checks(runner: Runner | None = None) -> dict[str, Any]:
    """Run the probe through ``runner`` (default: the real ``sandbox.run``) and judge it from the host.
    Returns ``{"backend", "reason", "checks": [{"name", "ok", "detail"}], "ok", "remedy"}``."""
    import json
    import sys

    backend, reason = sandbox.available()
    out: dict[str, Any] = {"backend": backend, "reason": reason, "checks": [], "ok": False, "remedy": ""}
    if runner is None:
        if backend is None:
            out["remedy"] = REMEDIES.get("darwin" if sys.platform == "darwin" else "linux", "")
            return out
        runner = sandbox.run

    def add(name: str, ok: bool, detail: str) -> None:
        out["checks"].append({"name": name, "ok": bool(ok), "detail": detail})

    secret = secrets.token_hex(16)
    listeners = _Listeners()
    with tempfile.TemporaryDirectory(prefix="modelsaar-isolation-check-") as outside:
        canary = os.path.join(outside, "canary.txt")
        target = os.path.join(outside, "written.txt")
        with open(canary, "w", encoding="utf-8") as f:
            f.write(secret)
        os.chmod(outside, 0o755)
        os.chmod(canary, 0o644)  # readable by any process that can see it: only isolation hides it
        header = f"CANARY = {canary!r}\nOUTSIDE = {target!r}\nTARGETS = {listeners.targets!r}\n"
        try:
            stdout, stderr, rc, used = runner(header + _PROBE_CODE, _PROBE_HARNESS, 20.0)
            rec = sandbox.parse_result(stdout, getattr(runner, "last_nonce", ""))
            wrote = os.path.exists(target)
        finally:
            listeners.close()
    out["backend"] = used or backend
    completed = bool(rec and rec.get("harness_completed") and rc == 0)
    add("runner", completed, "the trusted runner returned its nonce-keyed record" if completed else f"no valid result record (exit code {rc}; {stderr[-160:].strip() or 'no stderr'})")
    findings: dict[str, Any] = {}
    if completed:
        try:
            findings = json.loads(str(rec.get("harness_stdout", "")).strip() or "{}")  # type: ignore[union-attr]
        except ValueError:
            findings = {}
    if completed and findings:
        add("host_file_read", findings.get("read") != secret, "a host file outside the work directory could not be read" if findings.get("read") != secret else "the sandboxed code READ a host file outside the work directory")
        add("host_file_write", not wrote, "nothing could be written outside the work directory" if not wrote else "the sandboxed code CREATED a file outside the work directory")
        where = ", ".join(ip for ip, _ in listeners.targets) or "no listener could be opened"
        add("network", listeners.hits == 0 and bool(listeners.targets), f"no connection reached the host listeners ({where})" if listeners.hits == 0 else f"{listeners.hits} connection(s) from the sandbox reached a host listener ({where})")
    else:
        for name in ("host_file_read", "host_file_write", "network"):
            add(name, False, "not established: the probe did not complete")
    try:
        _, _, rc_loop, _ = runner("while True:\n    pass\n", "print('unreachable')\n", 3.0)
    except Exception as e:  # noqa: BLE001 - a runner that raises did not enforce the limit
        rc_loop = -1
        add("timeout", False, f"the runner raised instead of stopping the loop: {e.__class__.__name__}")
    else:
        add("timeout", rc_loop == 124, "an endless loop was stopped at the wall-clock limit" if rc_loop == 124 else f"an endless loop ended with exit code {rc_loop}, not the timeout")
    out["ok"] = all(c["ok"] for c in out["checks"])
    return out


def format_report(rep: dict[str, Any]) -> str:
    lines = [f"isolation backend: {rep['backend'] or 'NONE'} ({rep['reason']})"]
    if not rep["checks"]:
        lines.append("code_exec tasks will be SKIPPED on this host (never run without isolation).")
        if rep.get("remedy"):
            lines.append(f"to enable them: {rep['remedy']}")
        return "\n".join(lines)
    for c in rep["checks"]:
        lines.append(f"  [{'PASS' if c['ok'] else 'FAIL'}] {c['name']:16s} {c['detail']}")
    lines.append("isolation verified: code_exec tasks will run inside this backend." if rep["ok"] else "ISOLATION NOT VERIFIED: do not rely on code_exec results from this host.")
    return "\n".join(lines)
