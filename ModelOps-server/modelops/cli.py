import argparse
import os
import secrets
import subprocess
import sys
import time

from cryptography.fernet import Fernet

from modelops.config import ROOT


def ui_command(host, port):
    return [
        sys.executable, "-m", "streamlit", "run", str(ROOT / "modelops" / "ui.py"),
        "--server.address", host, "--server.port", str(port),
    ]


def start_services():
    """Run the local control plane together, keeping vLLM under worker management."""
    from modelops.config import Settings
    from modelops.db import Store

    settings = Settings.load()
    Store(settings.data_dir / "modelops.sqlite3")
    children = {}
    try:
        for name, command in (
            ("api", [sys.executable, "-m", "modelops", "api"]),
            ("worker", [sys.executable, "-m", "modelops", "worker"]),
            ("ui", ui_command("127.0.0.1", 8501)),
        ):
            children[name] = subprocess.Popen(command, cwd=ROOT)
        print("Starting ModelOps at http://127.0.0.1:8501 (API :8000). Press Ctrl+C to stop.", flush=True)
        while True:
            for name, child in children.items():
                if child.poll() is not None:
                    raise SystemExit(f"ModelOps {name} exited with code {child.returncode}")
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for child in reversed(children.values()):
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def main():
    parser = argparse.ArgumentParser(description="ModelOps 原生进程服务管理")
    parser.add_argument("command", choices=["init", "start", "api", "worker", "ui"])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    if args.command == "start":
        if args.port or args.host != "127.0.0.1":
            parser.error("Use separate api and ui commands for custom addresses or ports")
        return start_services()
    if args.command == "init":
        target = ROOT / ".env"
        text = (
            f"MODELOPS_ADMIN_TOKEN={secrets.token_urlsafe(32)}\n"
            f"MODELOPS_INFERENCE_TOKEN={secrets.token_urlsafe(32)}\n"
            f"MODELOPS_SECRET_KEY={Fernet.generate_key().decode()}\n"
            f"MODELOPS_DATA_DIR={ROOT.joinpath('data').as_posix()}\n"
            "MODELOPS_API_URL=http://127.0.0.1:8000\n"
            "MODELOPS_VLLM_PYTHON=/opt/vllm/bin/python\n"
        )
        try:
            fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            parser.exit(1, ".env 已存在，未覆盖密钥\n")
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
        print(f"已生成 {target}；请备份 .env，配置推理环境解释器路径。")
        return
    if args.command == "worker":
        from modelops.worker import main as worker_main

        worker_main()
        return
    if args.command == "api":
        import uvicorn

        uvicorn.run("modelops.api:create_app", factory=True, host=args.host, port=args.port or 8000)
        return
    raise SystemExit(subprocess.call(ui_command(args.host, args.port or 8501), cwd=ROOT))
