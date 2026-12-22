# 🧠 ModelOps Server

ModelOps provides a unified inference gateway for RestGuard. It deploys base models and multiple LoRA adapters on a Linux GPU server, or connects to third-party APIs that support OpenAI Chat Completions. Once a deployment has been verified, clients can call it by a stable service name.

[简体中文](README.zh-CN.md) · [RestGuard documentation](../README.md)

## 🧩 Components

| Component | Responsibility |
| --- | --- |
| 🖥️ **Streamlit dashboard** | Registers models and external APIs, submits deployments, binds service names, displays logs, and tests inference. |
| 🔌 **FastAPI** | Serves the management endpoints, model directory, and regular or SSE streaming inference. |
| ⚙️ **Worker** | Processes persistent jobs in SQLite, manages vLLM processes, and verifies local models or external endpoints. |

`modelops/` contains the server code. `deploy/systemd/` provides service templates. `tests/`, `scripts/`, and `examples/` contain reusable tests and a mock provider.

## 🚀 Install and start

The management services require **Python 3.11 or later**. Local deployment requires Linux, an NVIDIA GPU, and a separate vLLM environment. External APIs can be used on systems without a GPU.

Run these commands from the RestGuard repository root. Run `init` on first setup to generate a private `.env` file.

```sh
cd ModelOps-server
python -m pip install -e .
python -m modelops init
```

For local inference, install vLLM in a separate Python environment suited to the server's driver and CUDA setup. Set `MODELOPS_VLLM_PYTHON` in `.env` to that environment's absolute Python path. [vLLM setup guide](https://docs.vllm.ai/en/stable/getting_started/quickstart/)

```sh
python -m modelops start
```

Open the dashboard at `http://127.0.0.1:8501` and sign in with `MODELOPS_ADMIN_TOKEN` from `.env`. The gateway defaults to `http://127.0.0.1:8000/v1` and uses `MODELOPS_INFERENCE_TOKEN` for client requests. Use SSH forwarding or an HTTPS reverse proxy for access from another machine.

## 🔗 Deploy and bind a model

1. In **Models and APIs** (模型与 API), register a local model or an external API. For a local model, enter a server path or Hugging Face repository ID and a directory containing `adapter_config.json` for each LoRA. For an external API, enter its base URL (for example, `https://provider.example/v1`), upstream model ID, and API key.
2. In **Deployments** (部署管理), submit the deployment. Select a GPU and context length for a local model. Verification calls the external model or each local target, including the base model.
3. In **Service Names** (服务名称), select a ready deployment and bind a service name. Choose a base model or a LoRA for a local deployment, or `base` for an external API.

RestGuard defaults to `QWEN-D-SFT` for the `detect` adapter and `QWEN-R-SFT` for the `refactor` adapter. Either service name can also point to an external API. See the main guide for model weights and RestGuard configuration. [RestGuard documentation](../README.md)

## 💬 Call the gateway

`GET /v1/models` lists ready service names. Set `model` in `POST /v1/chat/completions` to the bound service name. This example uses the OpenAI Python client.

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

## 🔧 Operations

- Run `python -m modelops api`, `python -m modelops worker`, and `python -m modelops ui` separately if needed. Use the [systemd templates](deploy/systemd/) to run them as Linux services.
- Stop model deployments in the dashboard to release GPU resources, then press **Ctrl+C** to stop ModelOps. When migrating an installation, back up `.env` with the SQLite database so stored external API credentials can be read.
