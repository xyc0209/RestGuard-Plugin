import os
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    admin_token: str
    inference_token: str
    secret_key: str
    vllm_python: str = "/opt/vllm/bin/python"
    request_timeout: float = 120

    @classmethod
    def load(cls):
        load_dotenv(ROOT / ".env")
        value = cls(
            data_dir=Path(os.getenv("MODELOPS_DATA_DIR", str(ROOT / "data"))).resolve(),
            admin_token=os.getenv("MODELOPS_ADMIN_TOKEN", ""),
            inference_token=os.getenv("MODELOPS_INFERENCE_TOKEN", ""),
            secret_key=os.getenv("MODELOPS_SECRET_KEY", ""),
            vllm_python=os.getenv("MODELOPS_VLLM_PYTHON", "/opt/vllm/bin/python"),
            request_timeout=float(os.getenv("MODELOPS_REQUEST_TIMEOUT", "120")),
        )
        if min(len(value.admin_token), len(value.inference_token)) < 24:
            raise RuntimeError("请先运行 python -m modelops init，配置两个至少 24 字符的访问令牌")
        if value.admin_token == value.inference_token:
            raise RuntimeError("管理令牌和调用令牌必须不同")
        Fernet(value.secret_key.encode())
        value.data_dir.mkdir(parents=True, exist_ok=True)
        return value
