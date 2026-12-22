import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from modelops.api import create_app
from modelops.config import Settings
from modelops.worker import Worker


@pytest.fixture
def system(tmp_path):
    settings = Settings(tmp_path, "admin-" + "a" * 30, "call-" + "b" * 30, Fernet.generate_key().decode())
    calls = []

    def provider(request):
        import json

        body = json.loads(request.content)
        calls.append((request, body))
        if request.headers.get("Authorization") != "Bearer provider-secret":
            return httpx.Response(401, json={"secret": "must-not-leak"})
        if body["model"] != "upstream-chat":
            return httpx.Response(404)
        if body.get("stream"):
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text='data: {"model":"upstream-chat","choices":[{"delta":{"content":"hello"}}]}\n\ndata: [DONE]\n\n',
            )
        return httpx.Response(
            200,
            json={
                "id": "test",
                "model": body["model"],
                "choices": [{"message": {"role": "assistant", "content": "hello"}, "finish_reason": "stop"}],
            },
        )

    transport = httpx.MockTransport(provider)
    app = create_app(settings, transport)
    worker = Worker(settings, transport)
    with TestClient(app) as client:
        yield settings, client, worker, calls


def admin(settings):
    return {"Authorization": "Bearer " + settings.admin_token}


def caller(settings):
    return {"Authorization": "Bearer " + settings.inference_token}


def register_external(settings, client, **overrides):
    data = {
        "name": "cloud",
        "kind": "external",
        "base_url": "https://provider.example/v1",
        "upstream_model": "upstream-chat",
        "api_key": "provider-secret",
        **overrides,
    }
    r = client.post("/admin/models", json=data, headers=admin(settings))
    assert r.status_code == 201, r.text
    return r.json()


def ready_service(system, name="assistant"):
    settings, client, worker, _ = system
    m = register_external(settings, client)
    r = client.post("/admin/deployments", json={"model_id": m["id"]}, headers=admin(settings))
    assert r.status_code == 202, r.text
    d = r.json()["deployment"]
    assert worker.run_once()
    assert worker.store.get("deployments", d["id"])["state"] == "ready"
    r = client.put("/admin/services/" + name, json={"deployment_id": d["id"]}, headers=admin(settings))
    assert r.status_code == 200, r.text
    return m, d
