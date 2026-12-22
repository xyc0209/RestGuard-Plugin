from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import httpx

from modelops.db import Conflict, Store
from modelops.runtime import NativeRuntime
from modelops.schemas import DeploymentCreate, ModelCreate
from modelops.worker import Worker


def test_process_title_changes_preserve_identity(system, monkeypatch):
    _, _, worker, _ = system
    runtime = worker.runtime
    process = Mock()
    process.create_time.return_value = 1234.0
    process.is_running.return_value = True
    process.status.return_value = "running"
    process.cmdline.return_value = ["VLLM::APIServer"]
    monkeypatch.setattr("modelops.runtime.psutil.Process", lambda pid: process)
    d = {"id": "owned", "pid": 55, "birth": 1234.0}
    assert runtime.locate(d) is process
    process.cmdline.assert_not_called()


def test_reused_pid_is_rejected(system, monkeypatch):
    _, _, worker, _ = system
    process = Mock()
    process.create_time.return_value = 5678.0
    monkeypatch.setattr("modelops.runtime.psutil.Process", lambda pid: process)
    monkeypatch.setattr("modelops.runtime.psutil.process_iter", lambda attrs: [])
    assert worker.runtime.locate({"id": "owned", "pid": 55, "birth": 1234.0}) is None


def test_reservations_are_atomic_under_concurrent_requests(system):
    settings, _, worker, _ = system
    model = worker.store.add_model(
        ModelCreate(name="m", kind="local", source="org/model").model_dump(exclude={"api_key"}), ""
    )

    def create(port):
        store = Store(settings.data_dir / "modelops.sqlite3")
        try:
            store.create_deployment(model, DeploymentCreate(model_id=model["id"], port=port).model_dump(), "")
            return True
        except Conflict:
            return False

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sum(executor.map(create, [8100, 8101])) == 1


def test_local_verification_checks_base_and_every_adapter(system):
    settings, _, worker, _ = system
    model = worker.store.add_model(
        ModelCreate(
            name="m",
            kind="local",
            source="org/model",
            adapters=[
                {"name": "detect", "path": "/srv/detect"},
                {"name": "refactor", "path": "/srv/refactor"},
            ],
        ).model_dump(exclude={"api_key"}),
        "",
    )
    d, job = worker.store.create_deployment(model, DeploymentCreate(model_id=model["id"]).model_dump(), "")
    seen = []

    def upstream(request):
        import json

        if request.url.path == "/health":
            return httpx.Response(200)
        seen.append(json.loads(request.content)["model"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    runtime = Mock(spec=NativeRuntime)
    runtime.locate.return_value = object()
    w = Worker(settings, transport=httpx.MockTransport(upstream), runtime=runtime)
    assert w.run_once()
    assert seen == ["modelops-" + d["id"], "detect", "refactor"]
    assert w.store.get("jobs", job["id"])["state"] == "succeeded"


def test_local_failure_attempts_cleanup_and_persists_error(system):
    settings, _, worker, _ = system
    model = worker.store.add_model(
        ModelCreate(name="m", kind="local", source="org/model").model_dump(exclude={"api_key"}), ""
    )
    d, job = worker.store.create_deployment(model, DeploymentCreate(model_id=model["id"]).model_dump(), "")
    runtime = Mock(spec=NativeRuntime)
    runtime.start.side_effect = RuntimeError("环境检查失败")
    w = Worker(settings, runtime=runtime)
    assert w.run_once()
    runtime.stop.assert_called_once()
    assert w.store.get("deployments", d["id"])["state"] == "error"
    assert w.store.get("jobs", job["id"])["error"] == "环境检查失败"
