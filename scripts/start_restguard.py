"""Start the independent RestGuard services with one cross-platform command."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent.parent
AGENT_DIR = ROOT / "RestGuard" / "multi-agent"
EVALUATE_DIR = ROOT / "RestGuard" / "EvaluateLLM"
EVALUATE_JAR = EVALUATE_DIR / "target" / "EvaluateLLM-1.0-SNAPSHOT-exec.jar"
LOG_DIR = ROOT / "workspace" / "restguard-services"
DEFAULT_CONFIG = ROOT / "docs" / "restguard-models.local.json"
SERVICES = (
    ("evaluate", 8085, "http://127.0.0.1:8085/api/v1/evaluation/test", None),
    ("analysis", 5006, "http://127.0.0.1:5006/health", "analysis_agent.py"),
    ("policy", 5007, "http://127.0.0.1:5007/health", "policy_agent.py"),
    ("refactor", 5008, "http://127.0.0.1:5008/health", "refactor_agent.py"),
    ("mcp", 8086, None, "restGuard_mcp_server.py"),
    ("assurance", 5009, "http://127.0.0.1:5009/health", "assurance_agent.py"),
    ("coordinator", 5005, "http://127.0.0.1:5005/health", "coordinator_agent.py"),
)


def port_is_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def check_config(path: Path) -> Path:
    path = path.expanduser().resolve()
    if not path.is_file():
        raise RuntimeError(f"Model configuration not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise RuntimeError("Model configuration must be valid JSON") from exc
    if not isinstance(data, dict) or not isinstance(data.get("public_llm"), dict):
        raise RuntimeError("Model configuration requires public_llm")
    # Check the authenticated service directory before building Java or starting any Agents.
    if any(isinstance(data.get(stage), dict) and data[stage].get("provider") == "modelops"
           for stage in ("analysis", "refactor")):
        sys.path.insert(0, str(AGENT_DIR))
        try:
            from model_routes import check_stage_health, configured_route
        finally:
            sys.path.pop(0)
        for stage in ("analysis", "refactor"):
            try:
                route = configured_route(stage, data)
                if route.provider == "modelops":
                    check_stage_health(stage, route)
            except ValueError as exc:
                raise RuntimeError(f"{stage}: {exc}. Start ModelOps and verify the service names first.") from exc
    return path


def build_evaluate(maven_executable: str | None = None) -> None:
    maven = maven_executable or shutil.which("mvn")
    if not maven:
        raise RuntimeError("Maven executable not found on PATH")
    if maven_executable and not Path(maven_executable).is_file():
        raise RuntimeError(f"Maven executable not found: {maven_executable}")
    print("Building EvaluateLLM...", flush=True)
    subprocess.run(
        [maven, "-f", str(EVALUATE_DIR / "pom.xml"), "-DskipTests", "package"],
        cwd=ROOT, check=True,
    )
    if not EVALUATE_JAR.is_file():
        raise RuntimeError(f"EvaluateLLM executable JAR not found: {EVALUATE_JAR}")


def service_command(script: str | None) -> tuple[list[str], Path]:
    if script is None:
        java = shutil.which("java")
        if not java:
            raise RuntimeError("Java executable not found on PATH")
        if not EVALUATE_JAR.is_file():
            raise RuntimeError("EvaluateLLM JAR is missing; run without --skip-evaluate-build")
        return [java, "-jar", str(EVALUATE_JAR), "--server.address=127.0.0.1"], EVALUATE_DIR
    return [sys.executable, str(AGENT_DIR / script)], AGENT_DIR


def http_ready(url: str, service: str) -> bool:
    try:
        with urlopen(url, timeout=5) as response:
            body = response.read().decode("utf-8")
        if service == "evaluate":
            return body.strip() == "success"
        return json.loads(body).get("status") in {"ready", "connected"}
    except (HTTPError, URLError, TimeoutError, ValueError, OSError):
        return False


def wait_for_service(process: subprocess.Popen, port: int, url: str | None,
                     service: str, timeout: float = 75.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"{service} exited with code {process.returncode}")
        if port_is_open(port) and (url is None or http_ready(url, service)):
            return
        time.sleep(0.5)
    raise RuntimeError(f"{service} did not become ready on port {port}")


def stop_services(processes: list[subprocess.Popen]) -> None:
    for process in reversed(processes):
        if process.poll() is None:
            process.terminate()
    for process in reversed(processes):
        if process.poll() is None:
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start all RestGuard backend services")
    parser.add_argument("--model-config", type=Path, default=DEFAULT_CONFIG,
                        help="Private model JSON; defaults to docs/restguard-models.local.json")
    parser.add_argument("--skip-evaluate-build", action="store_true",
                        help="Use the existing EvaluateLLM executable JAR")
    parser.add_argument("--maven", help="Maven executable when it is not on PATH")
    args = parser.parse_args(argv)
    processes: list[subprocess.Popen] = []
    log_files = []
    try:
        config = check_config(args.model_config)
        occupied = [f"{name}:{port}" for name, port, _, _ in SERVICES if port_is_open(port)]
        if occupied:
            raise RuntimeError("Ports already in use: " + ", ".join(occupied))
        if not args.skip_evaluate_build:
            build_evaluate(args.maven)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        environment = os.environ.copy()
        environment["RESTGUARD_MODEL_CONFIG_FILE"] = str(config)
        for name, port, url, script in SERVICES:
            command, working_dir = service_command(script)
            log_path = LOG_DIR / f"{name}.log"
            log_file = log_path.open("wb")
            log_files.append(log_file)
            process = subprocess.Popen(
                command, cwd=working_dir, env=environment,
                stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            processes.append(process)
            try:
                wait_for_service(process, port, url, name)
            except RuntimeError as exc:
                raise RuntimeError(f"{exc}; see {log_path}") from exc
            print(f"Ready: {name} :{port}", flush=True)
        print("All processes started. Coordinator: http://127.0.0.1:5005/ready", flush=True)
        print(f"Logs: {LOG_DIR} | Press Ctrl+C to stop.", flush=True)
        while True:
            for process, service in zip(processes, SERVICES):
                if process.poll() is not None:
                    raise RuntimeError(f"{service[0]} exited with code {process.returncode}")
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping RestGuard services...", flush=True)
        return 0
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Start failed: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        stop_services(processes)
        for log_file in log_files:
            log_file.close()


if __name__ == "__main__":
    raise SystemExit(main())
