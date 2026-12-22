# 🛡️ RestGuard for IntelliJ IDEA

This repository provides **RestGuard for IntelliJ IDEA**. It includes the plugin frontend, a backend supported by collaborating agents, and the optional ModelOps model server.

RestGuard detects **Poor REST API Design (PRAD)** and **CRUDY Interface (CRUDY)** smells in Maven-based Java Spring microservices. Developers can scan a project, microservice, or individual API, then review and apply refactoring proposals, run Maven verification, and revert edits from the IDE.

[简体中文](README.zh-CN.md)

## 🧭 Architecture

![RestGuard architecture showing scope selection and context extraction in IDEA, multi-agent detection and remediation, and developer review and verification.](docs/assets/restguard-overview.png)

## 📁 Repository layout

```text
.
├── idea-plugin/          # IDEA plugin source, Gradle Wrapper, and tests
├── RestGuard/
│   ├── multi-agent/     # Coordinator, agents, MCP server, and model routing
│   └── EvaluateLLM/     # Java evaluation service and Maven build
├── ModelOps-server/      # Optional model deployment, management, and inference gateway
├── releases/            # Ready-to-install IntelliJ IDEA plugin ZIP
├── weights/             # Qwen LoRA adapter ZIPs tracked with Git LFS
├── scripts/             # Backend launcher and Python dependencies
└── docs/                # Model configuration template and README assets
```

## 🧩 Components

| Component | Responsibility |
| --- | --- |
| 🖥️ **IDEA plugin** | Uses Java PSI to locate APIs and collect relevant code. Highlights findings, previews diffs, applies edits to the current project or a sandbox, reverts edits, and runs Maven. |
| ⚙️ **RestGuard backend** | Provides scan, refactor, and readiness endpoints and connects the agents to evaluation tools. |
| 🧭 **Coordinator Agent** | Orchestrates detection and refactoring. Calls Analysis to recheck each candidate and returns the proposed edits and scores. |
| 🔎 **Analysis Agent** | Detects the selected smell in an API and reports the issue, impact, and suggested repair. |
| 📋 **Policy Agent** | Maps the suggested repair to REST policies and structured fix intents. |
| 🛠️ **Refactor Agent** | Generates candidate code from the fix intents and project context. |
| ✅ **Assurance Agent** | Compares code quality before and after refactoring through MCP. The Coordinator calls Analysis for the target smell recheck. |
| 📊 **MCP and EvaluateLLM** | Provide quality scoring, code similarity, complexity, and Java static analysis tools. |
| 🧠 **ModelOps** | Binds fine-tuned models or external Chat Completions APIs to service names for Analysis and Refactor. |

## 🚀 Setup

**Requirements**　IntelliJ IDEA 2025.3 or later · Python 3.12 or later · JDK 21 · Maven 3.6.3 (for the EvaluateLLM backend build)

### 1. Choose a model source

Copy the configuration template from the repository root. [Configuration template](docs/restguard-models.example.json)

```sh
python -c "from shutil import copyfile; copyfile('docs/restguard-models.example.json', 'docs/restguard-models.local.json')"
```

**Option A · Deploy fine-tuned models with ModelOps (default)**

This repository includes the Qwen adapters through Git LFS. Install Git LFS, then run these commands from the root of your clone.

```sh
git lfs install --local
git lfs pull
```

1. Extract [qwen_detect_lora.zip](weights/qwen_detect_lora.zip) and [qwen_refactor_lora.zip](weights/qwen_refactor_lora.zip). Use the `detect/` and `refactor/` directories containing `adapter_config.json` and `adapter_model.safetensors`. The base model is `Qwen/Qwen2.5-Coder-14B-Instruct`.
2. Start ModelOps on a Linux GPU server. Once deployment is ready, bind `QWEN-D-SFT` to `detect` and `QWEN-R-SFT` to `refactor`. ModelOps can also register an external model using its base URL, model ID, and API key, then bind the same service names to its `base` target. [ModelOps setup guide](ModelOps-server/README.md)
3. In `docs/restguard-models.local.json`, set `modelops.base_url` including `/v1`, and supply the inference token as `modelops.api_key` or the `MODELOPS_INFERENCE_TOKEN` environment variable. Keep the default Analysis and Refactor service names.
4. Set `public_llm` for Policy and `assurance_llm` for quality scoring. Supply an HTTPS base URL, model ID, and API key for each. If you omit `assurance_llm`, scoring uses `public_llm`.

Below is a complete example of `docs/restguard-models.local.json`. It assumes ModelOps and the RestGuard backend run on the same machine. If ModelOps runs on another machine, set `modelops.base_url` to an address the RestGuard backend can reach.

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

**Option B · Call a third-party LLM directly**

With both agents configured as below, start the RestGuard backend directly.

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

Set `RESTGUARD_LLM_API_KEY` in the launch environment or enter the key in `public_llm.api_key` in the local configuration. Keep `assurance_llm` to use a separate scoring model. Each agent can also select `modelops`, `public_llm`, or `sft` with its own `url` for an existing SFT service.

### 2. Start the backend

Once the model endpoints are ready, run these commands from the repository root.

```sh
python -m pip install -r scripts/requirements.txt
python scripts/start_restguard.py
```

Check that the [Coordinator readiness endpoint](http://127.0.0.1:5005/ready) returns `ready`. Use `--maven <executable>` if Maven is outside PATH.

### 3. Install the plugin

**Use the prebuilt ZIP.** The repository includes a plugin package ready to install. [Download restguard-idea-1.0.0.zip](releases/restguard-idea-1.0.0.zip)

**Build from source.** With JDK 21, run these commands from the repository root.

```sh
cd idea-plugin
./gradlew test buildPlugin
```

On Windows, use `.\gradlew.bat test buildPlugin`. The build writes the ZIP to `idea-plugin/build/distributions/`.

With either ZIP, select **Settings → Plugins → ⚙ → Install Plugin from Disk** in IntelliJ IDEA, choose the ZIP file, and restart the IDE. Connect the plugin to the RestGuard backend started in step 2.

## 🎯 Usage

1. Open the target Maven project. In **Settings → Tools → RestGuard**, set the Coordinator URL (default `http://127.0.0.1:5005`) and click **Test Connection**.
2. Open **View → Tool Windows → RestGuard**, choose the scope and smell type, and start the scan.
3. Select a finding and click **Analyze & Refactor**. Review the recheck result and the diff in **Preview Changes**, then apply the proposal to your chosen target.
4. View the quality scores and run **Run Compile** and **Run Tests** in **Verification**. Use **Revert Changes** to undo the edits.
