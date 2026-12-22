"""Real multi-process integration: queued deployment completes while the API is down."""

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
from cryptography.fernet import Fernet

from modelops.db import Store

ROOT = Path(__file__).resolve().parent.parent


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for(fn, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            result = fn()
            if result:
                return result
        except (httpx.RequestError, OSError):
            pass
        time.sleep(0.2)
    raise RuntimeError("Timed out waiting for process integration")


def main():
    data = ROOT / "data" / ("smoke-" + secrets.token_hex(4))
    data.mkdir(parents=True)
    admin_token, call_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    env = {
        **os.environ,
        "MODELOPS_DATA_DIR": str(data),
        "MODELOPS_ADMIN_TOKEN": admin_token,
        "MODELOPS_INFERENCE_TOKEN": call_token,
        "MODELOPS_SECRET_KEY": Fernet.generate_key().decode(),
    }
    api_port, provider_port = free_port(), free_port()
    processes, logs = [], []

    def start(label, *args):
        log = (data / (label + ".log")).open("ab")
        logs.append(log)
        p = subprocess.Popen(
            [sys.executable, *args],
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        processes.append(p)
        return p

    def stop(p):
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(5)

    try:
        base = f"http://127.0.0.1:{api_port}"
        with httpx.Client(
            timeout=5, trust_env=False, headers={"Authorization": "Bearer " + admin_token}
        ) as client:
            start("provider", "-m", "uvicorn", "examples.mock_provider:app", "--port", str(provider_port))
            api = start("api", "-m", "modelops", "api", "--port", str(api_port))
            wait_for(lambda: client.get(base + "/healthz").status_code == 200)
            wait_for(lambda: client.get(f"http://127.0.0.1:{provider_port}/v1/models").status_code == 200)
            response = client.post(
                base + "/admin/models",
                json={
                    "name": "mock",
                    "kind": "external",
                    "base_url": f"http://127.0.0.1:{provider_port}/v1",
                    "upstream_model": "mock-chat",
                },
            )
            response.raise_for_status()
            model = response.json()
            response = client.post(base + "/admin/deployments", json={"model_id": model["id"]})
            response.raise_for_status()
            task = response.json()
            stop(api)
            start("worker", "-m", "modelops", "worker")
            store = Store(data / "modelops.sqlite3")
            wait_for(lambda: store.get("jobs", task["job"]["id"])["state"] in {"succeeded", "failed"})
            assert store.get("jobs", task["job"]["id"])["state"] == "succeeded"
            start("api-restarted", "-m", "modelops", "api", "--port", str(api_port))
            wait_for(lambda: client.get(base + "/healthz").status_code == 200)
            response = client.put(
                base + "/admin/services/demo-chat", json={"deployment_id": task["deployment"]["id"]}
            )
            response.raise_for_status()
            request = {"model": "demo-chat", "messages": [{"role": "user", "content": "hello"}]}
            response = client.post(
                base + "/v1/chat/completions", json=request, headers={"Authorization": "Bearer " + call_token}
            )
            response.raise_for_status()
            assert response.json()["model"] == "demo-chat"
            response = client.post(
                base + "/v1/chat/completions",
                json={**request, "stream": True},
                headers={"Authorization": "Bearer " + call_token},
            )
            response.raise_for_status()
            assert "[DONE]" in response.text
            assert "mock-chat" not in response.text
            print(
                json.dumps(
                    {
                        "result": "passed",
                        "api_offline_during_deployment": True,
                        "nonstream_and_stream": True,
                        "logs": str(data),
                    },
                    ensure_ascii=False,
                )
            )
    finally:
        for p in reversed(processes):
            if p.poll() is None:
                stop(p)
        for log in logs:
            log.close()


if __name__ == "__main__":
    main()
