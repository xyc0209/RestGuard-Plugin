"""Native vLLM processes. No shell commands and no dependency on the web process."""

import json
import os
import signal
import socket
import subprocess
import time
from pathlib import Path

import psutil

RUNTIME_MODULE = "vllm.entrypoints.cli.main"


def base_name(deployment):
    return "modelops-" + deployment["id"]


def targets(deployment, model):
    if model["kind"] == "external":
        return {"base": model["config"]["upstream_model"]}
    return {"base": base_name(deployment), **{a["name"]: a["name"] for a in model["config"]["adapters"]}}


def build_command(python, deployment, model):
    cfg, mc = deployment["config"], model["config"]
    command = [
        python,
        "-m",
        RUNTIME_MODULE,
        "serve",
        mc["source"],
        "--host",
        "127.0.0.1",
        "--port",
        str(cfg["port"]),
        "--served-model-name",
        base_name(deployment),
        "--tensor-parallel-size",
        str(len(cfg["gpu_ids"])),
        "--gpu-memory-utilization",
        str(cfg["gpu_memory_utilization"]),
        "--max-model-len",
        str(cfg["max_model_len"]),
        "--dtype",
        cfg["dtype"],
    ]
    if mc.get("revision"):
        command += ["--revision", mc["revision"]]
    if cfg["trust_remote_code"]:
        command += ["--trust-remote-code"]
    if mc["adapters"]:
        command += [
            "--enable-lora",
            "--max-lora-rank",
            str(cfg["max_lora_rank"]),
            "--max-loras",
            str(len(mc["adapters"])),
            "--lora-modules",
        ]
        command += [json.dumps({"name": a["name"], "path": a["path"]}) for a in mc["adapters"]]
    return command


class NativeRuntime:
    def __init__(self, settings, vault, store):
        self.settings, self.vault, self.store = settings, vault, store
        self.root = settings.data_dir / "runtimes"
        self.root.mkdir(exist_ok=True)
        self.children = []

    def paths(self, deployment):
        return self.root / (deployment["id"] + ".json"), self.root / (deployment["id"] + ".log")

    def locate(self, deployment):
        marker = base_name(deployment)
        pid, birth = deployment.get("pid"), deployment.get("birth")
        meta, _ = self.paths(deployment)
        if not pid and meta.exists():
            data = json.loads(meta.read_text())
            pid, birth = data["pid"], data["birth"]
        if pid:
            try:
                p = psutil.Process(pid)
                # vLLM may replace its argv with a process title after startup.
                # PID + OS creation time is the persisted identity; do not require argv to remain intact.
                if abs(p.create_time() - birth) < 0.01 and p.is_running():
                    if p.status() != psutil.STATUS_ZOMBIE:
                        return p
            except (psutil.NoSuchProcess, psutil.AccessDenied, TypeError):
                pass
        # Recover the small window between Popen and persisting process metadata.
        for p in psutil.process_iter(["cmdline", "create_time"]):
            args = p.info["cmdline"] or []
            try:
                matches = marker in args and RUNTIME_MODULE in args
                if not matches and os.name == "posix" and os.getpgid(p.pid) == p.pid:
                    matches = p.environ().get("MODELOPS_DEPLOYMENT_ID") == deployment["id"]
                if matches and p.status() != psutil.STATUS_ZOMBIE:
                    return p
            except (psutil.NoSuchProcess, psutil.AccessDenied, ProcessLookupError):
                continue
        return None

    def preflight(self, deployment, model):
        if os.name != "posix":
            raise RuntimeError("原生 vLLM 部署请在 Linux GPU 服务器执行；当前系统可接入外部 API")
        python = Path(self.settings.vllm_python)
        if not python.is_absolute() or not python.is_file():
            raise RuntimeError("MODELOPS_VLLM_PYTHON 必须指向已安装 vLLM 的 Python 解释器绝对路径")
        result = subprocess.run(
            [str(python), "-c", "import vllm; import torch; assert torch.cuda.is_available()"],
            capture_output=True,
            timeout=60,
        )
        if result.returncode:
            raise RuntimeError("vLLM/CUDA 检查失败，请在推理环境中检查 vllm、PyTorch 和 NVIDIA 驱动")
        mc = model["config"]
        if mc["source_type"] == "local" and not Path(mc["source"]).is_dir():
            raise RuntimeError("模型目录不存在，路径应为服务器上的绝对目录")
        if mc["source_type"] == "local" and not Path(mc["source"]).is_absolute():
            raise RuntimeError("本地模型路径必须为绝对路径")
        for adapter in mc["adapters"]:
            if (
                not Path(adapter["path"]).is_absolute()
                or not (Path(adapter["path"]) / "adapter_config.json").is_file()
            ):
                raise RuntimeError(f"LoRA {adapter['name']} 需要包含 adapter_config.json 的绝对目录")
        gpu = subprocess.run(
            ["nvidia-smi", "--query-gpu=index", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        available = {int(line.strip()) for line in gpu.stdout.splitlines() if line.strip()}
        if not set(deployment["config"]["gpu_ids"]) <= available:
            raise RuntimeError("所选 GPU 编号不存在，请检查 nvidia-smi")
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", deployment["config"]["port"]))
            except OSError as exc:
                raise RuntimeError("推理端口已被其他进程占用，请选择其他端口") from exc

    def start(self, deployment, model):
        existing = self.locate(deployment)
        if existing:
            self.store.update_deployment(deployment["id"], pid=existing.pid, birth=existing.create_time())
            return existing
        self.preflight(deployment, model)
        env = os.environ.copy()
        # The inference process should not inherit the control-plane credentials.
        for key in list(env):
            if key.startswith("MODELOPS_"):
                env.pop(key)
        env["CUDA_VISIBLE_DEVICES"] = ",".join(map(str, deployment["config"]["gpu_ids"]))
        env["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
        env["VLLM_API_KEY"] = self.vault.open(deployment["secret"])
        env["MODELOPS_DEPLOYMENT_ID"] = deployment["id"]
        env["PYTHONUNBUFFERED"] = "1"
        meta, log = self.paths(deployment)
        with log.open("ab", buffering=0) as output:
            child = subprocess.Popen(
                build_command(self.settings.vllm_python, deployment, model),
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                env=env,
                start_new_session=True,
                close_fds=True,
            )
        self.children.append(child)
        p = psutil.Process(child.pid)
        data = {"pid": p.pid, "birth": p.create_time()}
        temp = meta.with_suffix(".tmp")
        temp.write_text(json.dumps(data))
        temp.replace(meta)
        self.store.update_deployment(deployment["id"], **data)
        return p

    def stop(self, deployment):
        p = self.locate(deployment)
        if p:
            # vLLM is a session leader; its GPU workers share the process group.
            if os.name != "posix" or os.getpgid(p.pid) != p.pid:
                raise RuntimeError("进程组身份不符，拒绝停止，请人工检查部署进程")
            group = p.pid
            os.killpg(group, signal.SIGTERM)
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                self.reap()
                try:
                    os.killpg(group, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.25)
            else:
                os.killpg(group, signal.SIGKILL)
        self.store.update_deployment(deployment["id"], pid=None, birth=None)
        meta, _ = self.paths(deployment)
        meta.unlink(missing_ok=True)
        self.reap()

    def reap(self):
        self.children = [p for p in self.children if p.poll() is None]

    def log_tail(self, deployment, max_bytes=16384):
        _, path = self.paths(deployment)
        if not path.exists():
            return "尚无推理进程日志"
        with path.open("rb") as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - max_bytes))
            return stream.read().decode("utf-8", errors="replace")
