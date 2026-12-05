"""Installed-wheel end-to-end check on the native OS (Linux, macOS, Windows).

What a user does, from a built wheel and nothing else: create a virtual environment, install the wheel,
`modelsaar init`, `modelsaar discover`, `modelsaar serve`, an authenticated chat request, a streamed one,
and a clean stop. With ``--upgrade-from VERSION`` the same home directory is first created and used by
that released version from PyPI and then upgraded in place to the wheel: the configuration, the keys and
the state database written by the old version must keep working.

The inference endpoint is the package's own fixture backend (SIMULATED models) started from the same
virtual environment: this checks installation, entry points, file handling, process lifecycle and the
HTTP surface on this operating system — not a real runtime and not model behaviour.

This script uses the standard library only (it runs before anything is installed).

    python scripts/wheel_e2e.py --wheel dist/modelsaar-X.Y.Z-py3-none-any.whl [--upgrade-from 0.3.0]

One line per check; exit status 1 if any check failed.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

WINDOWS = os.name == "nt"
RESULTS: list[tuple[bool, str]] = []

FAKE_BACKEND = r'''
import sys, time
from modelsaar.testing.fakebackend import FakeBackend, FakeModel

fake = FakeBackend([
    FakeModel("small:1b", ["completion", "tools"], 8192, parameter_size="1.0B", loaded=True, good_at=["conversation", "math"]),
    FakeModel("big:27b", ["completion", "tools", "vision"], 32768, parameter_size="27B", good_at=["conversation", "math", "rag", "summarization"]),
])
fake.start(port=int(sys.argv[1]) if len(sys.argv) > 1 else 0)
print(f"PORT {fake.port}", flush=True)
while True:
    time.sleep(3600)
'''


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((bool(ok), name))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{(' — ' + detail) if detail and not ok else ''}", flush=True)
    return bool(ok)


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def port_open(port: int) -> bool:
    s = socket.socket()
    s.settimeout(0.5)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def http(method: str, url: str, body: dict | None = None, key: str | None = None, timeout: float = 30.0) -> tuple[int, bytes, dict]:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    # No proxy from the environment: the gateway is on loopback.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


class Proc:
    """A long-running child that can be asked to stop the way a user would (Ctrl+C / Ctrl+Break)."""

    def __init__(self, argv: list[str], env: dict[str, str], cwd: Path, log: Path) -> None:
        self.log = log
        self._fh = open(log, "wb")
        kw: dict = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {}
        self.p = subprocess.Popen(argv, env=env, cwd=str(cwd), stdout=self._fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kw)

    def stop(self, timeout: float = 20.0) -> int | None:
        """Interrupt, wait, and only then kill. Returns the exit status of a clean stop, None if it had to be killed."""
        if self.p.poll() is None:
            try:
                self.p.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT)  # type: ignore[attr-defined]
            except (OSError, ValueError):
                pass
        try:
            code: int | None = self.p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait(timeout=10)
            code = None
        self._fh.close()
        return code

    def output(self) -> str:
        if not self._fh.closed:
            self._fh.flush()
        return self.log.read_text(encoding="utf-8", errors="replace")


def run(argv: list[str], env: dict[str, str], cwd: Path, timeout: float = 300.0) -> subprocess.CompletedProcess:
    return subprocess.run(argv, env=env, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)


def wait_for(fn, timeout: float = 40.0, every: float = 0.2):  # type: ignore[no-untyped-def]
    end = time.time() + timeout
    while time.time() < end:
        try:
            out = fn()
            if out:
                return out
        except Exception:  # noqa: BLE001 - polling
            pass
        time.sleep(every)
    return None


def start_fake(vpy: Path, work: Path, env: dict[str, str], port: int = 0) -> tuple[Proc, int]:
    script = work / "fake_backend.py"
    script.write_text(FAKE_BACKEND, encoding="utf-8")
    proc = Proc([str(vpy), str(script), str(port)], env, work, work / f"fake-{int(time.time() * 1000)}.log")
    line = wait_for(lambda: next((ln for ln in proc.output().splitlines() if ln.startswith("PORT ")), None), 40)
    if not line:
        raise RuntimeError("fixture backend did not start:\n" + proc.output()[-2000:])
    return proc, int(line.split()[1])


def console_checks(label: str, exe: Path, home: Path, work: Path, env: dict[str, str], base: str, api_key: str, rid: str | None) -> None:
    """The admin console as installed: static page and assets from the wheel, the admin key required, and
    one allowlisted setting previewed, written to config.yaml (backup beside it) and undone — the file
    replacement and its permissions are the operating system's own."""
    lower = lambda h: {k.lower(): v for k, v in h.items()}  # noqa: E731
    status, raw, hdrs = http("GET", base + "/admin/ui")
    csp = lower(hdrs).get("content-security-policy", "")
    check(f"{label}: /admin/ui serves the console page with a strict policy", status == 200 and b"console.js" in raw and "script-src 'self'" in csp and "default-src 'none'" in csp, f"{status} {csp}")
    for asset, ctype in (("console.js", "text/javascript"), ("console.css", "text/css")):
        status, raw, hdrs = http("GET", f"{base}/admin/ui/{asset}")
        check(f"{label}: /admin/ui/{asset} is in the wheel", status == 200 and len(raw) > 1000 and lower(hdrs).get("content-type", "").startswith(ctype), f"{status} {len(raw)} bytes")
    admin = (home / "keys" / "admin_key").read_text(encoding="utf-8").split()[0]
    status, _, _ = http("GET", base + "/admin/console/dashboard", key=api_key)
    check(f"{label}: the console's data needs the admin key (an API key is refused)", status == 403, str(status))
    status, raw, _ = http("GET", base + "/admin/console/dashboard", key=admin)
    dash = json.loads(raw or b"{}")
    check(f"{label}: console dashboard", status == 200 and dash.get("health", {}).get("status") == "ok" and dash.get("gateway", {}).get("revision", {}).get("version"), raw[:300].decode("utf-8", "replace"))
    status, raw, _ = http("GET", f"{base}/admin/console/requests/{rid}", key=admin)
    check(f"{label}: console explains the request just made", status == 200 and bool(json.loads(raw or b"{}").get("why")), raw[:300].decode("utf-8", "replace"))
    status, raw, _ = http("GET", base + "/admin/console/settings", key=admin)
    view = json.loads(raw or b"{}")
    check(f"{label}: console settings can be applied here", status == 200 and view.get("can_apply") is True, str(view.get("blockers")))
    before = (home / "config.yaml").read_text(encoding="utf-8")
    current = next((e["value"] for e in view.get("editable", []) if e["key"] == "routing.load.mode"), None)
    change = {"routing.load.mode": "prefer" if current != "prefer" else "observe"}
    status, raw, _ = http("POST", base + "/admin/console/settings/preview", {"changes": change, "sample": {"model": "auto", "messages": [{"role": "user", "content": "hello"}]}}, key=admin)
    prev = json.loads(raw or b"{}")
    check(f"{label}: console settings preview (with a sample) writes nothing", status == 200 and prev.get("can_apply") is True and prev.get("sample", {}).get("available") is True and (home / "config.yaml").read_text(encoding="utf-8") == before, raw[:400].decode("utf-8", "replace"))
    status, raw, _ = http("POST", base + "/admin/console/settings/apply", {"changes": change, "base_hash": prev.get("base_hash"), "confirm": True}, key=admin)
    applied = json.loads(raw or b"{}")
    backup = home / str(applied.get("backup") or "missing")
    check(f"{label}: console settings apply rewrites config.yaml and keeps a backup", status == 200 and backup.is_file() and backup.read_text(encoding="utf-8") == before and (home / "config.yaml").read_text(encoding="utf-8") != before, raw[:400].decode("utf-8", "replace"))
    r = run([str(exe), "config", "validate"], env, work)
    check(f"{label}: the configuration the console wrote validates", r.returncode == 0, r.stdout[-600:] + r.stderr[-600:])
    status, raw, _ = http("POST", base + "/admin/console/settings/undo", {"base_hash": applied.get("config_hash"), "confirm": True}, key=admin)
    status2, raw2, _ = http("GET", base + "/admin/console/settings", key=admin)
    after = next((e["value"] for e in json.loads(raw2 or b"{}").get("editable", []) if e["key"] == "routing.load.mode"), None)
    check(f"{label}: console settings undo", status == 200 and after == current, raw[:400].decode("utf-8", "replace"))
    status, _, _ = http("POST", base + "/v1/chat/completions", {"model": "auto", "messages": [{"role": "user", "content": "still there?"}]}, key=api_key)
    check(f"{label}: chat still works after the settings round trip", status == 200, str(status))


def exercise(label: str, exe: Path, vpy: Path, home: Path, work: Path, env: dict[str, str], gw_port: int, fake_port: int, first_run: bool, old_key: str | None = None, console: bool = False) -> str | None:
    """init (first run only) -> discover -> serve -> auth, chat, stream, admin CLI -> stop. Returns the API key.
    ``console``: also the admin console of the wheel under test (not of an older release): its page and
    assets are in the wheel, and a setting can be previewed, applied to config.yaml and undone on this OS."""
    base = f"http://127.0.0.1:{gw_port}"
    if first_run:
        r = run([str(exe), "init", "--endpoint", f"http://127.0.0.1:{fake_port}", "--type", "ollama", "--port", str(gw_port)], env, work)
        check(f"{label}: modelsaar init", r.returncode == 0 and (home / "config.yaml").is_file(), r.stdout[-600:] + r.stderr[-600:])
    r = run([str(exe), "config", "validate"], env, work)
    check(f"{label}: modelsaar config validate", r.returncode == 0, r.stdout[-600:] + r.stderr[-600:])
    r = run([str(exe), "discover"], env, work)
    check(f"{label}: modelsaar discover lists the endpoint's models", r.returncode == 0 and "small:1b" in r.stdout and "big:27b" in r.stdout, r.stdout[-800:] + r.stderr[-800:])
    keys_file = home / "keys" / "api_keys"
    keys = [ln.strip() for ln in keys_file.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")] if keys_file.is_file() else []
    if not check(f"{label}: API key file present", bool(keys), str(keys_file)):
        return None
    key = keys[0]
    if old_key is not None:
        check(f"{label}: the API key written before the upgrade is unchanged", key == old_key)
    if not WINDOWS:
        mode = keys_file.stat().st_mode & 0o777
        check(f"{label}: key file is private to the user (mode {oct(mode)})", mode & 0o077 == 0)
    if old_key is not None or first_run and label == "fresh install":
        # The build under test (the released version before it is not held to this build's fixes: 0.3.0
        # warns about key-file permissions on Windows, where POSIX modes say nothing).
        r = run([str(exe), "doctor"], env, work)
        check(f"{label}: modelsaar doctor reports no failure and no false key-permission warning", r.returncode == 0 and "readable by other users" not in r.stdout, r.stdout[-1500:] + r.stderr[-600:])

    serve = Proc([str(exe), "serve"], env, work, work / f"serve-{label.replace(' ', '-')}.log")
    try:
        up = wait_for(lambda: http("GET", base + "/healthz", timeout=2)[0] == 200, 60)
        if not check(f"{label}: modelsaar serve answers /healthz", bool(up), serve.output()[-2000:]):
            return key
        chat = {"model": "auto", "messages": [{"role": "user", "content": "Say hello."}], "max_tokens": 32}
        status, _, _ = http("POST", base + "/v1/chat/completions", chat)
        check(f"{label}: a request without a key is refused (401)", status == 401, str(status))
        status, _, _ = http("POST", base + "/v1/chat/completions", chat, key="msk_" + "0" * 40)
        check(f"{label}: a request with a wrong key is refused (401)", status == 401, str(status))
        status, raw, hdrs = http("POST", base + "/v1/chat/completions", chat, key=key)
        body = json.loads(raw or b"{}")
        text = ((body.get("choices") or [{}])[0].get("message") or {}).get("content")
        rid = {k.lower(): v for k, v in hdrs.items()}.get("x-modelsaar-request-id")
        check(f"{label}: authenticated chat completion", status == 200 and isinstance(text, str) and text != "" and bool(rid), raw[:400].decode("utf-8", "replace"))
        status, raw, hdrs = http("POST", base + "/v1/chat/completions", {**chat, "stream": True}, key=key)
        lines = [ln[6:] for ln in raw.decode("utf-8", "replace").splitlines() if ln.startswith("data: ")]
        chunks = [json.loads(ln) for ln in lines if ln != "[DONE]"]
        streamed = "".join((c.get("choices") or [{}])[0].get("delta", {}).get("content") or "" for c in chunks if c.get("choices"))
        ctype = {k.lower(): v for k, v in hdrs.items()}.get("content-type", "")
        check(f"{label}: streamed chat completion (SSE, content, [DONE])", status == 200 and "text/event-stream" in ctype and streamed != "" and lines[-1:] == ["[DONE]"], raw[:400].decode("utf-8", "replace"))
        status, raw, _ = http("GET", base + "/v1/models", key=key)
        ids = [m.get("id") for m in json.loads(raw or b"{}").get("data", [])]
        check(f"{label}: /v1/models lists the alias and the deployments", status == 200 and "auto" in ids and any("small:1b" in str(i) for i in ids), str(ids)[:300])
        r = run([str(exe), "status"], env, work)
        check(f"{label}: modelsaar status (admin key file)", r.returncode == 0 and "ModelSaar" in r.stdout, r.stdout[-600:] + r.stderr[-600:])
        r = run([str(exe), "decisions", rid or "missing"], env, work)
        seen = r.returncode == 0 and bool(rid) and rid in r.stdout
        check(f"{label}: modelsaar decisions shows the request", seen, r.stdout[-600:] + r.stderr[-600:])
        r = run([str(exe), "test"], env, work)
        check(f"{label}: modelsaar test", r.returncode == 0, r.stdout[-600:] + r.stderr[-600:])
        if console:
            console_checks(label, exe, home, work, env, base, key, rid)
    finally:
        code = serve.stop()
        gone = wait_for(lambda: not port_open(gw_port), 15)
        # A user's Ctrl+C: POSIX exits 0. On Windows the console event ends the process with a non-zero
        # status by design (STATUS_CONTROL_C_EXIT) when uvicorn re-raises it; what matters is that it stopped
        # by itself, released the port and left its files closed.
        check(f"{label}: serve stops on interrupt without being killed", code is not None and (WINDOWS or code == 0), f"exit status {code}\n{serve.output()[-1500:]}")
        check(f"{label}: the port is released after the stop", bool(gone))
        if "Traceback" in serve.output():
            check(f"{label}: no traceback in the server log", False, serve.output()[-3000:])
    return key


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--wheel", required=True, help="path to the built wheel under test")
    ap.add_argument("--upgrade-from", help="a released version on PyPI to install first and upgrade from, e.g. 0.3.0")
    ap.add_argument("--keep", action="store_true", help="keep the working directory")
    args = ap.parse_args()
    wheel = Path(args.wheel).resolve()
    if not wheel.is_file():
        print(f"no such wheel: {wheel}")
        return 2
    want = wheel.name.split("-")[1]
    print(f"wheel_e2e: {wheel.name} on {platform.system()} {platform.release()} {platform.machine()}, Python {platform.python_version()}", flush=True)

    # A directory name with a space and a non-ASCII letter: both are ordinary in user profiles.
    work = Path(tempfile.mkdtemp(prefix="modelsaar e2e é "))
    home = work / "modelsaar home"
    venv = work / "venv"
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("MODELSAAR_CONFIG", "PYTHONPATH", "PYTHONHOME")}
    env.update({"MODELSAAR_HOME": str(home), "PYTHONUTF8": "1", "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"})
    ok_dir = True
    try:
        r = run([sys.executable, "-m", "venv", str(venv)], env, work)
        vpy = venv / ("Scripts/python.exe" if WINDOWS else "bin/python")
        exe = venv / ("Scripts/modelsaar.exe" if WINDOWS else "bin/modelsaar")
        if not check("virtual environment created", r.returncode == 0 and vpy.is_file(), r.stderr[-800:]):
            return 1
        pip = [str(vpy), "-m", "pip", "install", "--disable-pip-version-check", "-q"]
        gw_port = free_port()
        old_key = None
        if args.upgrade_from:
            r = run([*pip, f"modelsaar=={args.upgrade_from}"], env, work, timeout=900)
            if not check(f"released modelsaar {args.upgrade_from} installed from PyPI", r.returncode == 0, r.stderr[-1500:]):
                return 1
            r = run([str(exe), "--version"], env, work)
            check(f"old entry point reports {args.upgrade_from}", r.stdout.strip() == f"modelsaar {args.upgrade_from}", r.stdout + r.stderr)
            fake, fake_port = start_fake(vpy, work, env)
            try:
                old_key = exercise(f"released {args.upgrade_from}", exe, vpy, home, work, env, gw_port, fake_port, first_run=True)
            finally:
                fake.stop()
            wait_for(lambda: not port_open(fake_port), 10)
            before = sorted(p.name for p in home.iterdir())
            # The wheel may carry the same version number as the release it follows (an unreleased build):
            # replace the package itself unconditionally, then let pip resolve any new dependency.
            r = run([*pip, "--upgrade", "--force-reinstall", "--no-deps", str(wheel)], env, work, timeout=900)
            r2 = run([*pip, str(wheel)], env, work, timeout=900) if r.returncode == 0 else r
            if not check(f"upgraded in place to {wheel.name}", r.returncode == 0 and r2.returncode == 0, r.stderr[-1500:] + r2.stderr[-1500:]):
                return 1
            label = "upgraded build"
        else:
            r = run([*pip, str(wheel)], env, work, timeout=900)
            if not check(f"wheel installed into a fresh environment ({wheel.name})", r.returncode == 0, r.stderr[-1500:]):
                return 1
            fake_port = 0
            before = []
            label = "fresh install"
        r = run([str(exe), "--version"], env, work)
        check(f"installed entry point reports {want}", r.stdout.strip() == f"modelsaar {want}", r.stdout + r.stderr)
        r = run([str(vpy), "-c", "import modelsaar, pathlib; p = pathlib.Path(modelsaar.__file__).resolve(); print(p); raise SystemExit(0 if 'site-packages' in p.parts else 1)"], env, work)
        check("the package is imported from the environment, not from a source tree", r.returncode == 0, r.stdout + r.stderr)
        fake, fake_port = start_fake(vpy, work, env, fake_port)
        try:
            exercise(label, exe, vpy, home, work, env, gw_port, fake_port, first_run=not args.upgrade_from, old_key=old_key, console=True)
            if args.upgrade_from:
                after = sorted(p.name for p in home.iterdir())
                check("the upgrade kept every file of the home directory", all(n in after for n in before), f"{before} -> {after}")
        finally:
            fake.stop()
        r = run([str(exe), "uninstall", "--help"], env, work)
        check("modelsaar uninstall is available", r.returncode == 0)
    finally:
        if not args.keep:
            # On Windows this fails if any process still holds a file of the home directory open.
            for _ in range(20):
                try:
                    shutil.rmtree(work)
                    break
                except OSError:
                    time.sleep(0.5)
            ok_dir = not work.exists()
    check("every file could be removed afterwards (nothing left open)", ok_dir or args.keep)
    failed = [n for ok, n in RESULTS if not ok]
    print(f"wheel_e2e: {len(RESULTS) - len(failed)} passed, {len(failed)} failed" + (": " + "; ".join(failed) if failed else ""), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
