# 🛡️ RestGuard for IntelliJ IDEA

本仓库提供面向 IntelliJ IDEA 的 **RestGuard 插件**。仓库包含插件前端、由多个 Agent 协作的后端，以及可选的 ModelOps 模型服务。

RestGuard 面向使用 Maven 构建的 Java Spring 微服务，支持按项目、微服务或单个 API 检测 **Poor REST API Design（PRAD）** 和 **CRUDY Interface（CRUDY）**。开发者可以在 IDE 中审阅重构方案、应用修改、运行 Maven 验证，并在需要时撤销修改。

[English](README.md)

## 🧭 框架

![RestGuard 框架图。左侧为 IDEA 中的范围选择与上下文提取，中间为多 Agent 检测与重构，右侧为 Diff 审阅、应用和 Maven 验证。](docs/assets/restguard-overview.png)

## 📁 目录结构

```text
.
├── idea-plugin/          # IDEA 插件源码、Gradle Wrapper 与测试
├── RestGuard/
│   ├── multi-agent/     # Coordinator、各 Agent、MCP 服务及模型路由
│   └── EvaluateLLM/     # Java 评估服务与 Maven 构建配置
├── ModelOps-server/      # 可选的模型部署、管理和推理网关
├── releases/            # 可直接安装的 IntelliJ IDEA 插件 ZIP
├── weights/             # 由 Git LFS 管理的 Qwen LoRA 适配器 ZIP
├── scripts/             # 后端启动脚本和 Python 依赖
└── docs/                # 模型配置模板和 README 图片
```

## 🧩 组件职责

| 组件 | 职责 |
| --- | --- |
| 🖥️ **IDEA 插件** | 通过 Java PSI 定位 API 并提取相关代码。在编辑器标记检出项，支持查看 Diff、应用到当前项目或 Sandbox、撤销修改和运行 Maven。 |
| ⚙️ **RestGuard 后端** | 提供扫描、重构和就绪检查接口，编排独立 Agent 与评估工具。 |
| 🧭 **Coordinator Agent** | 接收插件请求，组织检测和重构。每轮候选生成后调用 Analysis 复检，并汇总修改与评分。 |
| 🔎 **Analysis Agent** | 根据选定的异味类型检测 API，返回问题、影响和修复建议。 |
| 📋 **Policy Agent** | 将修复建议映射为 REST 规则和结构化修复意图。 |
| 🛠️ **Refactor Agent** | 根据修复意图和项目上下文生成候选代码。 |
| ✅ **Assurance Agent** | 通过 MCP 比较重构前后的代码质量。目标异味复检由 Coordinator 调用 Analysis 执行。 |
| 📊 **MCP 与 EvaluateLLM** | 提供质量属性评分、代码相似度、复杂度及 Java 静态检查工具。 |
| 🧠 **ModelOps** | 将微调模型或第三方 Chat Completions API 绑定为 Analysis 和 Refactor 可调用的服务。 |

## 🚀 安装与启动

**环境要求**　IntelliJ IDEA 2025.3 或更新版本 · Python 3.12 或更新版本 · JDK 21 · Maven 3.6.3（构建后端 EvaluateLLM）

### 1. 选择模型来源

从仓库根目录复制配置模板。 [配置模板](docs/restguard-models.example.json)

```sh
python -c "from shutil import copyfile; copyfile('docs/restguard-models.example.json', 'docs/restguard-models.local.json')"
```

**方式 A · 在 ModelOps 中部署微调模型（默认）**

本仓库通过 Git LFS 提供 Qwen 适配器。安装 Git LFS 后，在克隆的仓库根目录执行。

```sh
git lfs install --local
git lfs pull
```

1. 解压 [qwen_detect_lora.zip](weights/qwen_detect_lora.zip) 和 [qwen_refactor_lora.zip](weights/qwen_refactor_lora.zip)。使用包含 `adapter_config.json` 和 `adapter_model.safetensors` 的 `detect/` 和 `refactor/` 目录，基座模型为 `Qwen/Qwen2.5-Coder-14B-Instruct`。
2. 在 Linux GPU 服务器上启动 ModelOps。部署通过后，将 `QWEN-D-SFT` 绑定到 `detect`，将 `QWEN-R-SFT` 绑定到 `refactor`。也可以登记第三方模型的 Base URL、模型 ID 和 API Key，再将相同的服务名绑定到其 `base` 目标。 [ModelOps 部署指南](ModelOps-server/README.zh-CN.md)
3. 在 `docs/restguard-models.local.json` 中填写 `modelops.base_url`（含 `/v1`）和调用令牌。令牌可填在 `modelops.api_key`，也可通过 `MODELOPS_INFERENCE_TOKEN` 环境变量传入。Analysis 和 Refactor 保留默认的服务名。
4. 为 Policy 配置 `public_llm`，为质量评分配置 `assurance_llm`。分别填写 HTTPS Base URL、模型 ID 和 API Key。移除 `assurance_llm` 时，评分也使用 `public_llm`。

下面是 `docs/restguard-models.local.json` 的完整示例。示例假设 ModelOps 与 RestGuard 后端运行在同一台机器上。若 ModelOps 部署在另一台机器，请将 `modelops.base_url` 改为 RestGuard 后端可访问的地址。

```json
{
  "modelops": {
    "base_url": "http://127.0.0.1:8000/v1",
    "api_key": "",
    "api_key_env": "MODELOPS_INFERENCE_TOKEN"
  },
  "public_llm": {
    "api_key": "",
    "api_key_env": "RESTGUARD_LLM_API_KEY",
    "base_url": "https://YOUR_OPENAI_COMPATIBLE_GATEWAY/v1",
    "model": "gpt-5.2"
  },
  "assurance_llm": {
    "api_key": "",
    "api_key_env": "RESTGUARD_ASSURANCE_LLM_API_KEY",
    "base_url": "https://YOUR_OPENAI_COMPATIBLE_GATEWAY/v1",
    "model": "claude-opus-4-8"
  },
  "analysis": {
    "provider": "modelops",
    "model": "QWEN-D-SFT"
  },
  "refactor": {
    "provider": "modelops",
    "model": "QWEN-R-SFT"
  }
}
```

**方式 B · 直接调用第三方 LLM**

两个 Agent 都使用下列配置时，可直接启动 RestGuard 后端。

```json
{
  "public_llm": {
    "base_url": "https://YOUR_OPENAI_COMPATIBLE_GATEWAY/v1",
    "model": "YOUR_MODEL_ID",
    "api_key_env": "RESTGUARD_LLM_API_KEY"
  },
  "analysis": { "provider": "public_llm" },
  "refactor": { "provider": "public_llm" }
}
```

在启动终端设置 `RESTGUARD_LLM_API_KEY`，或在本地配置的 `public_llm.api_key` 中填写密钥。模板中的 `assurance_llm` 可用于独立评分模型。两个 Agent 也可以分别选择 `modelops`、`public_llm`，或通过 `sft` 与各自的 `url` 使用已有 SFT 服务。

### 2. 启动后端

模型端点就绪后，在仓库根目录执行。

```sh
python -m pip install -r scripts/requirements.txt
python scripts/start_restguard.py
```

访问 [Coordinator 就绪接口](http://127.0.0.1:5005/ready)，确认状态为 `ready`。Maven 未加入 PATH 时，可传入 `--maven <Maven可执行文件>`。

### 3. 安装插件

**直接使用预编译 ZIP。** 仓库已提供可安装的插件包。[下载 restguard-idea-1.0.0.zip](releases/restguard-idea-1.0.0.zip)

**从源码构建。** 使用 JDK 21，在仓库根目录执行。

```sh
cd idea-plugin
./gradlew test buildPlugin
```

Windows 使用 `.\gradlew.bat test buildPlugin`。生成的 ZIP 位于 `idea-plugin/build/distributions/`。

两种 ZIP 的安装步骤相同。在 IntelliJ IDEA 中选择 **Settings → Plugins → ⚙ → Install Plugin from Disk**，选中 ZIP 并重启 IDE。安装后连接第 2 步启动的 RestGuard 后端。

## 🎯 使用流程

1. 打开待测 Maven 项目。在 **Settings → Tools → RestGuard** 设置 Coordinator URL（默认 `http://127.0.0.1:5005`），点击 **Test Connection**。
2. 打开 **View → Tool Windows → RestGuard**，选择扫描范围和异味类型，然后点击扫描按钮。
3. 在 **Findings** 选择检出项并点击 **Analyze & Refactor**。在 **Refactoring** 查看复检结果，通过 **Preview Changes** 审阅 Diff，再选择应用目标。
4. 在 **Verification** 查看质量评分，运行 **Run Compile** 和 **Run Tests**。需要撤销时点击 **Revert Changes**。
