# 🧠 ModelOps Server

ModelOps 为 RestGuard 提供统一的模型服务入口。它可在 Linux GPU 服务器上部署基座模型与多个 LoRA 适配器，也可接入兼容 OpenAI Chat Completions 的第三方 API。部署验证通过后，通过稳定的服务名调用模型。

[English](README.md) · [RestGuard 中文文档](../README.zh-CN.md)

## 🧩 组件

| 组件 | 职责 |
| --- | --- |
| 🖥️ **Streamlit 界面** | 登记模型和外部 API，提交部署，绑定服务名，查看日志和测试调用。 |
| 🔌 **FastAPI** | 提供管理接口、模型目录、普通推理与 SSE 流式推理。 |
| ⚙️ **Worker** | 消费 SQLite 中的持久化任务，管理 vLLM 进程并验证本地模型或外部端点。 |

核心代码位于 `modelops/`，systemd 模板位于 `deploy/systemd/`，可复用的测试与模拟供应商位于 `tests/`、`scripts/` 和 `examples/`。

## 🚀 安装与启动

管理服务需要 **Python 3.11 或更新版本**。部署本地模型需要 Linux、NVIDIA GPU 和单独的 vLLM 环境。外部 API 模式可在无 GPU 的环境运行。

在 RestGuard 仓库根目录执行。首次安装时运行 `init` 以生成私有 `.env`。

```sh
cd ModelOps-server
python -m pip install -e .
python -m modelops init
```

本地推理使用独立的 Python 环境。按服务器的驱动和 CUDA 配置安装 vLLM，然后将 `.env` 中的 `MODELOPS_VLLM_PYTHON` 指向该环境的 Python 绝对路径。 [vLLM 安装说明](https://docs.vllm.ai/en/stable/getting_started/quickstart/)

```sh
python -m modelops start
```

访问管理界面 `http://127.0.0.1:8501`，使用 `.env` 中的 `MODELOPS_ADMIN_TOKEN` 登录。网关默认位于 `http://127.0.0.1:8000/v1`，调用方使用 `MODELOPS_INFERENCE_TOKEN`。跨主机访问时，可以通过 SSH 转发或 HTTPS 反向代理连接。

## 🔗 部署并绑定模型

1. 在 **模型与 API** 选择 **登记本地模型** 或 **接入外部 API**。本地模型填写服务器上的路径或 Hugging Face 仓库 ID，并为每个 LoRA 填写包含 `adapter_config.json` 的目录。外部 API 填写完整 Base URL（如 `https://provider.example/v1`）、上游模型 ID 和 API Key。
2. 在 **部署管理** 提交部署。使用本地模型时选择 GPU 和上下文长度。验证会调用一次外部模型，或分别请求本地基座及每个 LoRA。
3. 在 **服务名称** 选择状态为 **可用** 的部署并绑定服务名。本地部署可以选择基座或 LoRA，外部 API 选择 `base`。

RestGuard 默认将 `QWEN-D-SFT` 绑定到 `detect`，将 `QWEN-R-SFT` 绑定到 `refactor`。两个服务名也可各自绑定到外部 API。权重来源和 RestGuard 配置见 [RestGuard 中文文档](../README.zh-CN.md)。

## 💬 调用示例

`GET /v1/models` 返回可用服务名。向 `POST /v1/chat/completions` 发送请求时，`model` 填写绑定的服务名。下面示例使用 OpenAI Python 客户端。

```python
import os

from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8000/v1",
    api_key=os.environ["MODELOPS_INFERENCE_TOKEN"],
)
result = client.chat.completions.create(
    model="QWEN-D-SFT",
    messages=[{"role": "user", "content": "Review this Spring API for REST design smells."}],
)
print(result.choices[0].message.content)
```

## 🔧 运行维护

- 可分别运行 `python -m modelops api`、`python -m modelops worker`、`python -m modelops ui`。Linux 常驻服务可使用 [systemd 模板](deploy/systemd/)。
- 先在管理界面停止模型部署以释放 GPU，再用 **Ctrl+C** 停止 ModelOps。在迁移环境时一起备份 `.env` 与 SQLite 数据库，以便读取已保存的外部 API 凭据。
