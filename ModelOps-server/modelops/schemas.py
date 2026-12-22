from typing import Annotated, Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

Name = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Adapter(StrictModel):
    name: Name
    path: str = Field(min_length=1, max_length=1024)


class ModelCreate(StrictModel):
    name: Name
    version: str = Field(default="v1", min_length=1, max_length=64)
    kind: Literal["local", "external"]
    description: str = Field(default="", max_length=2000)
    source: str | None = Field(default=None, min_length=1, max_length=1024)
    source_type: Literal["huggingface", "local"] = "huggingface"
    revision: str | None = Field(default=None, max_length=128)
    adapters: list[Adapter] = Field(default_factory=list, max_length=16)
    base_url: str | None = None
    upstream_model: str | None = Field(default=None, min_length=1, max_length=256)
    api_key: SecretStr | None = None

    @field_validator("base_url")
    @classmethod
    def validate_url(cls, value):
        if value is None:
            return value
        p = urlsplit(value)
        if p.scheme not in {"http", "https"} or not p.hostname or p.username or p.password:
            raise ValueError("Base URL 必须是无内嵌凭据的 HTTP(S) 地址")
        if p.query or p.fragment:
            raise ValueError("Base URL 不允许 query 或 fragment")
        # HTTPX appends /chat/completions to this prefix. Keep any provider-specific prefix.
        return urlunsplit((p.scheme, p.netloc, p.path.rstrip("/"), "", ""))

    @model_validator(mode="after")
    def check_kind(self):
        if self.kind == "local" and (not self.source or self.source.startswith("-")):
            raise ValueError("本地部署需要模型路径或 Hugging Face 仓库 ID")
        if self.kind == "external" and (not self.base_url or not self.upstream_model):
            raise ValueError("外部 API 需要 base_url（含 /v1 等前缀）和 upstream_model")
        if self.kind == "external" and (self.source or self.adapters or self.revision):
            raise ValueError("外部 API 不使用本地模型配置")
        names = [x.name for x in self.adapters]
        if len(set(names)) != len(names) or "base" in names:
            raise ValueError("LoRA 名称不能重复或使用保留名称 base")
        return self


class DeploymentCreate(StrictModel):
    model_id: str
    port: int = Field(default=8100, ge=1024, le=65535)
    gpu_ids: list[int] = Field(default_factory=lambda: [0], min_length=1, max_length=16)
    gpu_memory_utilization: float = Field(default=0.85, gt=0.05, le=0.98)
    max_model_len: int = Field(default=4096, ge=128, le=1048576)
    dtype: Literal["auto", "half", "bfloat16", "float"] = "auto"
    max_lora_rank: Literal[8, 16, 32, 64, 128, 256, 320, 512] = 64
    startup_timeout: int = Field(default=900, ge=10, le=7200)
    trust_remote_code: bool = False

    @field_validator("gpu_ids")
    @classmethod
    def gpu_unique(cls, value):
        if len(set(value)) != len(value) or any(x < 0 for x in value):
            raise ValueError("GPU 编号必须非负且不能重复")
        return value


class ServiceBind(StrictModel):
    deployment_id: str
    target: str = Field(default="base", min_length=1, max_length=64)


class Message(StrictModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | list[dict] | None = None
    name: str | None = None
    tool_call_id: str | None = None
    tool_calls: list[dict] | None = None


class ChatRequest(StrictModel):
    model: Name
    messages: list[Message] = Field(min_length=1, max_length=256)
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    max_tokens: int | None = Field(default=None, ge=1, le=131072)
    stream: bool = False
    stop: str | list[str] | None = None
    tools: list[dict] | None = None
    tool_choice: str | dict | None = None
    response_format: dict | None = None
    seed: int | None = None
    stream_options: dict | None = None
