"""One durable queue consumer per server. Run separately from FastAPI and Streamlit."""

import logging
import os
import threading
import time
from contextlib import contextmanager

import httpx

from modelops.config import Settings
from modelops.db import Store
from modelops.runtime import NativeRuntime, targets
from modelops.security import Vault
from modelops.upstream import smoke

log = logging.getLogger(__name__)


@contextmanager
def worker_lock(path):
    # OS releases the lock even after SIGKILL; no stale PID lock to delete manually.
    with path.open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("此数据目录已有 worker 运行") from exc
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


class Worker:
    def __init__(self, settings, transport=None, runtime=None):
        self.settings = settings
        self.store = Store(settings.data_dir / "modelops.sqlite3")
        self.vault = Vault(settings.secret_key)
        self.runtime = runtime or NativeRuntime(settings, self.vault, self.store)
        self.transport = transport

    def verify(self, deployment, model, wait=False):
        deadline = time.monotonic() + (deployment["config"]["startup_timeout"] if wait else 0)
        with httpx.Client(
            timeout=self.settings.request_timeout, transport=self.transport, trust_env=False
        ) as client:
            if model["kind"] == "local":
                while True:
                    self.runtime.reap()
                    if not self.runtime.locate(self.store.get("deployments", deployment["id"])):
                        raise RuntimeError("vLLM 进程已退出，请查看推理日志")
                    try:
                        r = client.get(deployment["endpoint"].removesuffix("/v1") + "/health", timeout=5)
                        if r.status_code == 200:
                            break
                    except httpx.RequestError:
                        pass
                    if time.monotonic() >= deadline:
                        raise RuntimeError("等待 vLLM 就绪超时，请查看日志并调整加载参数或启动超时")
                    time.sleep(2)
            key = self.vault.open(deployment["secret"] if model["kind"] == "local" else model["secret"])
            # Validate every declared target before exposing any service mapping.
            for upstream_model in targets(deployment, model).values():
                smoke(client, deployment["endpoint"], key, upstream_model)

    def run_once(self):
        job = self.store.claim()
        if not job:
            return False
        d = self.store.get("deployments", job["deployment_id"])
        m = self.store.get("models", d["model_id"])
        try:
            if job["action"] == "stop":
                self.store.log(job["id"], "正在停止部署")
                self.store.update_deployment(d["id"], state="stopping", error=None)
                if m["kind"] == "local":
                    self.runtime.stop(d)
                self.store.update_deployment(d["id"], state="stopped")
                self.store.log(job["id"], "部署已停止；服务名称保留，调用将返回不可用")
            else:
                self.store.update_deployment(d["id"], state="deploying", error=None)
                if job["action"] == "deploy" and m["kind"] == "local":
                    self.store.log(job["id"], "检查环境并启动或接续 vLLM 进程")
                    self.runtime.start(d, m)
                self.store.log(job["id"], "检查服务就绪并执行实际推理验证")
                self.verify(d, m, wait=job["action"] == "deploy")
                self.store.update_deployment(d["id"], state="ready")
                self.store.log(job["id"], "验证通过，可以绑定统一服务名称")
            self.store.finish(job["id"])
        except Exception as exc:
            # Never persist provider response bodies, request headers or subprocess stderr here.
            message = (
                str(exc)
                if isinstance(exc, RuntimeError) or hasattr(exc, "message")
                else f"执行失败（{type(exc).__name__}），请检查环境和推理日志"
            )
            if job["action"] == "deploy" and m["kind"] == "local":
                try:
                    self.runtime.stop(self.store.get("deployments", d["id"]))
                except Exception:
                    message += "；清理进程失败，请执行停止操作"
            self.store.update_deployment(d["id"], state="error", error=message)
            self.store.log(job["id"], message)
            self.store.finish(job["id"], message)
        return True

    def reconcile(self):
        self.runtime.reap()
        for d in self.store.list("deployments", 10000):
            if d["state"] == "ready" and self.store.get("models", d["model_id"])["kind"] == "local":
                if not self.runtime.locate(d):
                    self.store.update_deployment(
                        d["id"], state="error", error="推理进程已退出，请查看日志后重新部署"
                    )

    def serve(self):
        with worker_lock(self.settings.data_dir / "worker.lock"):
            self.store.recover()
            stopping = threading.Event()

            def pulse():
                while not stopping.is_set():
                    try:
                        self.store.heartbeat()
                    except Exception:
                        log.exception("Worker heartbeat failed")
                    stopping.wait(5)

            thread = threading.Thread(target=pulse, daemon=True)
            thread.start()
            log.info("Worker started; data directory: %s", self.settings.data_dir)
            try:
                while True:
                    self.reconcile()
                    if not self.run_once():
                        time.sleep(1)
            except KeyboardInterrupt:
                pass
            finally:
                stopping.set()
                thread.join(timeout=6)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    Worker(Settings.load()).serve()


if __name__ == "__main__":
    main()
