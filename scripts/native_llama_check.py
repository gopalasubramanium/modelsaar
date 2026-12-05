"""Check a wheel against a real CPU llama.cpp runtime on a disposable native OS runner."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

from modelsaar.config import load_config
from modelsaar.runtime import GatewayThread, free_port


def check_digest(path: Path, expected: str) -> None:
    with path.open("rb") as data:
        digest = hashlib.file_digest(data, "sha256").hexdigest()
    if digest != expected:
        raise ValueError(f"Checksum mismatch for {path.name}")


def exercise(backend: str, work: Path) -> None:
    cfg = work / "config.yaml"
    commands = [sys.executable, "-m", "modelsaar.cli", "--config", str(cfg)]
    subprocess.run([*commands, "init", "--type", "openai_compatible", "--endpoint", backend + "/v1", "--port", str(free_port())], check=True, stdout=subprocess.DEVNULL)
    gateway = GatewayThread(load_config(cfg))
    url = gateway.start()
    try:
        headers = {"Authorization": "Bearer " + (work / "keys" / "api_keys").read_text().splitlines()[0]}
        body = {"model": "auto", "messages": [{"role": "user", "content": "Name a color in one word."}], "max_tokens": 20, "temperature": 0}
        with httpx.Client(base_url=url, timeout=45, trust_env=False) as client:
            assert client.post("/v1/chat/completions", json=body).status_code == 401
            for stream in (False, True):
                response = client.post("/v1/chat/completions", json={**body, "stream": stream}, headers=headers)
                response.raise_for_status()
                chosen = response.headers["X-ModelSaar-Deployment"]
                assert chosen.endswith("/smol-local"), chosen
                if stream:
                    events = [line[6:] for line in response.iter_lines() if line.startswith("data: ")]
                    assert events[-1] == "[DONE]"
                    chunks = [json.loads(event) for event in events[:-1]]
                    answer = "".join(c["delta"].get("content") or "" for chunk in chunks for c in chunk["choices"])
                else:
                    data = response.json()
                    assert data["usage"]["completion_tokens"] > 0
                    answer = data["choices"][0]["message"]["content"]
                assert answer.strip(), "Expected model-generated text"
                print(f"stream={stream}: {chosen}, {response.status_code}, {len(answer)} generated characters", flush=True)
    finally:
        gateway.stop()


def main() -> None:
    archive, runtime_sha, weights = sys.argv[1:]
    model = Path(weights).resolve()
    check_digest(Path(archive), runtime_sha)
    check_digest(model, "5a1395716f7913741cc51d98581b9b1228d80987a9f7d3664106742eb06bba83")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        shutil.unpack_archive(archive, work / "runtime")
        exe = next((work / "runtime").rglob("llama-server.exe" if os.name == "nt" else "llama-server"))
        port = free_port()
        backend = f"http://127.0.0.1:{port}"
        process = subprocess.Popen([str(exe), "-m", str(model), "--alias", "smol-local", "--host", "127.0.0.1", "--port", str(port), "-ngl", "0", "-t", "2", "-c", "2048", "-np", "1"], cwd=exe.parent)
        try:
            with httpx.Client(timeout=2, trust_env=False) as client:
                for _ in range(120):
                    if process.poll() is not None:
                        raise RuntimeError(f"llama.cpp exited with status {process.returncode}")
                    try:
                        if client.get(backend + "/health").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.25)
                else:
                    raise RuntimeError("llama.cpp did not become ready")
            exercise(backend, work)
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()
