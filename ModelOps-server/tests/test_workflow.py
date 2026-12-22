import json

import httpx
import pytest
from conftest import admin, caller, ready_service, register_external
from fastapi.testclient import TestClient

from modelops.api import create_app
from modelops.db import Store
from modelops.runtime import build_command, targets
from modelops.schemas import DeploymentCreate, ModelCreate
from modelops.worker import Worker, worker_lock


def test_register_verify_bind_chat_stream_and_stop(system):
    settings, client, worker, calls = system
    m, d = ready_service(system)
    assert m["has_api_key"] and "secret" not in m and "api_key" not in m["config"]
    assert "provider-secret" not in worker.store.get("models", m["id"])["secret"]
    request = {"model": "assistant", "messages": [{"role": "user", "content": "hello"}]}
    response = client.post("/v1/chat/completions", json=request, headers=caller(settings))
    assert response.status_code == 200, response.text
    assert response.json()["model"] == "assistant"
    assert calls[-1][1]["model"] == "upstream-chat"
    assert calls[-1][0].url.path == "/v1/chat/completions"
    response = client.post("/v1/chat/completions", json={**request, "stream": True}, headers=caller(settings))
    assert response.status_code == 200
    assert '"model": "assistant"' in response.text
    assert "upstream-chat" not in response.text
    assert response.text.endswith("data: [DONE]\n\n")
    assert client.get("/v1/models", headers=caller(settings)).json()["data"][0]["id"] == "assistant"
    assert client.post(f"/admin/deployments/{d['id']}/stop", headers=admin(settings)).status_code == 202
    worker.run_once()
    assert client.post("/v1/chat/completions", json=request, headers=caller(settings)).status_code == 409
    assert client.get("/v1/models", headers=caller(settings)).json()["data"] == []


def test_authentication_roles_and_validation_redaction(system):
    settings, client, _, _ = system
    assert client.get("/healthz").status_code == 200
    assert client.get("/admin/models").status_code == 401
    assert client.get("/admin/models", headers=caller(settings)).status_code == 401
    assert client.get("/v1/models", headers=admin(settings)).status_code == 401
    response = client.post(
        "/admin/models",
        headers=admin(settings),
        json={
            "name": "bad name",
            "kind": "external",
            "base_url": "https://user:password@example.com/v1",
            "api_key": "very-secret-key",
        },
    )
    assert response.status_code == 422
    assert "very-secret-key" not in response.text
    assert "password@example" not in response.text


def test_failed_verification_cannot_bind_and_masks_provider_error(system):
    settings, client, worker, _ = system
    m = register_external(settings, client, api_key="wrong")
    d = client.post("/admin/deployments", json={"model_id": m["id"]}, headers=admin(settings)).json()[
        "deployment"
    ]
    assert (
        client.put(
            "/admin/services/foo", json={"deployment_id": d["id"]}, headers=admin(settings)
        ).status_code
        == 409
    )
    worker.run_once()
    deployment = worker.store.get("deployments", d["id"])
    assert deployment["state"] == "error"
    assert "鉴权" in deployment["error"]
    assert "must-not-leak" not in deployment["error"]
    assert (
        client.put(
            "/admin/services/foo", json={"deployment_id": d["id"]}, headers=admin(settings)
        ).status_code
        == 409
    )


def test_credentials_rotation_requires_revalidation(system):
    settings, client, worker, _ = system
    m, d = ready_service(system)
    r = client.patch(
        f"/admin/models/{m['id']}/credentials", json={"api_key": "provider-secret"}, headers=admin(settings)
    )
    assert r.status_code == 200
    assert worker.store.get("deployments", d["id"])["state"] == "error"
    assert client.post(f"/admin/deployments/{d['id']}/verify", headers=admin(settings)).status_code == 202
    worker.run_once()
    assert worker.store.get("deployments", d["id"])["state"] == "ready"


def test_task_survives_api_and_worker_recreation(system):
    settings, client, worker, _ = system
    m = register_external(settings, client)
    r = client.post("/admin/deployments", json={"model_id": m["id"]}, headers=admin(settings)).json()
    claimed = worker.store.claim()
    assert claimed["state"] == "running"
    restarted = Worker(settings, worker.transport)
    with worker_lock(settings.data_dir / "worker.lock"):
        restarted.store.recover()
        assert restarted.run_once()
    assert restarted.store.get("jobs", r["job"]["id"])["state"] == "succeeded"
    with TestClient(create_app(settings)) as new_client:
        assert new_client.get("/admin/deployments", headers=admin(settings)).json()[0]["state"] == "ready"
    assert len(restarted.store.events(claimed["id"])) >= 2


def test_double_submission_and_atomic_gpu_port_reservations(system):
    settings, client, worker, _ = system
    m = ModelCreate(name="local", kind="local", source="Qwen/Qwen2.5-Coder-7B-Instruct").model_dump(
        exclude={"api_key"}
    )
    model = worker.store.add_model(m, "")
    a = {"model_id": model["id"], "port": 8100, "gpu_ids": [0]}
    first = client.post("/admin/deployments", json=a, headers=admin(settings))
    assert first.status_code == 202
    d = first.json()["deployment"]
    assert (
        client.post("/admin/deployments", json={**a, "port": 8101}, headers=admin(settings)).status_code
        == 409
    )
    assert (
        client.post("/admin/deployments", json={**a, "gpu_ids": [1]}, headers=admin(settings)).status_code
        == 409
    )
    assert (
        client.post(
            "/admin/deployments", json={**a, "port": 8101, "gpu_ids": [1]}, headers=admin(settings)
        ).status_code
        == 202
    )
    assert client.post(f"/admin/deployments/{d['id']}/stop", headers=admin(settings)).status_code == 409
    with worker.store.connect(write=True) as db:
        db.execute("UPDATE jobs SET state='failed'")
        db.execute("UPDATE deployments SET state='stopped'")
    assert client.post("/admin/deployments", json=a, headers=admin(settings)).status_code == 202


def test_binding_targets_version_uniqueness_and_unbind(system):
    settings, client, worker, _ = system
    _, d = ready_service(system)
    assert (
        client.post(
            "/admin/models",
            json={"name": "cloud", "kind": "external", "base_url": "http://a/v1", "upstream_model": "m"},
            headers=admin(settings),
        ).status_code
        == 409
    )
    assert (
        client.put(
            "/admin/services/name",
            json={"deployment_id": d["id"], "target": "unknown"},
            headers=admin(settings),
        ).status_code
        == 422
    )
    assert client.delete("/admin/services/assistant", headers=admin(settings)).status_code == 204
    assert client.get("/v1/models", headers=caller(settings)).json()["data"] == []


def test_worker_exclusive_lock(system):
    settings, *_ = system
    with worker_lock(settings.data_dir / "worker.lock"):
        with pytest.raises(RuntimeError, match="已有 worker"):
            with worker_lock(settings.data_dir / "worker.lock"):
                pass


def test_native_command_is_argument_list_and_maps_lora():
    model = {
        "kind": "local",
        "config": ModelCreate(
            name="coder",
            kind="local",
            source="/srv/model with spaces",
            source_type="local",
            adapters=[{"name": "detect", "path": "/srv/adapter with spaces"}],
        ).model_dump(exclude={"api_key"}),
    }
    d = {"id": "abc123", "config": DeploymentCreate(model_id="m", gpu_ids=[0, 1]).model_dump()}
    command = build_command("/opt/vllm/bin/python", d, model)
    assert command[:4] == ["/opt/vllm/bin/python", "-m", "vllm.entrypoints.cli.main", "serve"]
    assert command[4] == "/srv/model with spaces"
    assert command[command.index("--tensor-parallel-size") + 1] == "2"
    assert "--trust-remote-code" not in command
    assert json.loads(command[-1])["path"] == "/srv/adapter with spaces"
    assert targets(d, model) == {"base": "modelops-abc123", "detect": "detect"}


@pytest.mark.parametrize(
    "mode,expected", [("timeout", 504), ("limit", 429), ("malformed", 502), ("bad_sse", 502)]
)
def test_upstream_failures_are_sanitized(system, mode, expected):
    settings, client, _, _ = system
    ready_service(system)

    def broken(req):
        if mode == "timeout":
            raise httpx.ReadTimeout("private-upstream-details")
        if mode == "limit":
            return httpx.Response(429, text="private-upstream-details")
        if mode == "malformed":
            return httpx.Response(200, text="invalid-json")
        return httpx.Response(200, json={"unexpected": "not SSE"})

    with httpx.Client():
        # Replace the transport on the existing async client without making network calls.
        client.app.state.http._transport = httpx.MockTransport(broken)
        response = client.post(
            "/v1/chat/completions",
            json={
                "model": "assistant",
                "stream": mode == "bad_sse",
                "messages": [{"role": "user", "content": "x"}],
            },
            headers=caller(settings),
        )
    assert response.status_code == expected, response.text
    assert "private-upstream-details" not in response.text


def test_sqlite_persistence_uses_new_connections(system):
    settings, client, worker, _ = system
    m = register_external(settings, client)
    store = Store(settings.data_dir / "modelops.sqlite3")
    assert store.get("models", m["id"])["name"] == "cloud"
    assert "provider-secret" not in (settings.data_dir / "modelops.sqlite3").read_bytes().decode(
        errors="ignore"
    )
