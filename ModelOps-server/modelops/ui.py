"""Streamlit is an HTTP client only. No DB access or deployment subprocesses here."""

import os

import httpx
import streamlit as st
from dotenv import load_dotenv

from modelops.config import ROOT

load_dotenv(ROOT / ".env")
st.set_page_config(page_title="ModelOps · 模型服务台", page_icon="◈", layout="wide")
st.markdown(
    """<style>
  .block-container {max-width:1200px;padding-top:2.4rem}
  h1 {font-weight:650;letter-spacing:-.03em}
  h2,h3 {letter-spacing:-.02em}
  [data-testid="stSidebar"] {border-right:1px solid #dce5ef}
  [data-testid="stMetricValue"] {color:#2563a6;font-size:1.7rem}
  button:focus-visible,input:focus-visible {outline:2px solid #2563a6!important}
</style>""",
    unsafe_allow_html=True,
)

STATE = {
    "queued": "排队中",
    "deploying": "部署中",
    "ready": "可用",
    "error": "异常",
    "stopping": "停止中",
    "stopped": "已停止",
    "running": "执行中",
    "succeeded": "成功",
    "failed": "失败",
}


class APIError(Exception):
    pass


def request(method, path, data=None):
    try:
        r = httpx.request(
            method,
            st.session_state.backend_url.rstrip("/") + path,
            json=data,
            headers={"Authorization": "Bearer " + st.session_state.auth_token},
            timeout=150,
            follow_redirects=False,
            trust_env=False,
        )
    except httpx.TimeoutException as exc:
        raise APIError("请求超时，请检查后端或上游服务") from exc
    except httpx.RequestError as exc:
        raise APIError("无法连接管理后端，请检查地址并启动 API") from exc
    if r.is_error:
        try:
            value = r.json()
            detail = value.get("detail") or value.get("error", {}).get("message") or "请求失败"
        except ValueError:
            detail = "后端返回了无效响应"
        if isinstance(detail, list):
            detail = "；".join(f"{'.'.join(map(str, d['loc']))}: {d['msg']}" for d in detail)
        raise APIError(f"{detail}（{r.status_code}）")
    return r.json() if r.content else None


def submit(method, path, data=None):
    try:
        result = request(method, path, data)
        st.success(
            "操作已保存"
            if not isinstance(result, dict) or "job" not in result
            else "部署任务已提交，可在任务记录查看进度"
        )
        return result
    except APIError as exc:
        st.error(str(exc))
        return None


def refresh():
    if st.button("刷新状态", key="refresh"):
        st.rerun()


def service_rows(services):
    return [
        {
            "服务名称": s["name"],
            "状态": STATE.get(s["state"], s["state"]),
            "模型": s["model_name"],
            "版本": s["model_version"],
            "调用目标": s["target"],
            "来源": "本地模型" if s["kind"] == "local" else "外部 API",
        }
        for s in services
    ]


def overview():
    st.title("模型服务台")
    st.write("登记模型或 API，完成部署验证，再用统一名称调用。")
    status = request("GET", "/admin/status")
    if not status["worker_online"]:
        st.warning("任务执行器未连接。请在服务器运行 python -m modelops worker；已提交任务会保留在队列中。")
    else:
        st.success("任务执行器在线")
    services = request("GET", "/admin/services")
    models = request("GET", "/admin/models")
    jobs = request("GET", "/admin/jobs")
    cols = st.columns(3)
    cols[0].metric("可调用服务", sum(s["state"] == "ready" for s in services))
    cols[1].metric("已登记版本", len(models))
    cols[2].metric("待完成任务", sum(j["state"] in {"queued", "running"} for j in jobs))
    st.subheader("统一服务目录")
    if services:
        st.dataframe(service_rows(services), hide_index=True, use_container_width=True)
    else:
        st.info("还没有服务。先在“模型与 API”登记一个模型，再到“部署管理”执行部署验证。")
    st.caption("本地服务状态由执行器检查进程存活；外部 API 的状态表示最近一次验证结果。")
    refresh()


def registry():
    st.title("模型与 API")
    st.write("每次登记保存一个独立版本，已部署的版本配置保持固定。")
    local, external, credentials = st.tabs(["登记本地模型", "接入外部 API", "更新 API Key"])
    with local:
        with st.form("local_model", clear_on_submit=False):
            col1, col2 = st.columns([2, 1])
            name = col1.text_input("模型名称", placeholder="qwen-coder")
            version = col2.text_input("版本", value="v1", key="local_version")
            source_type = st.selectbox("模型来源", ["服务器本地目录", "Hugging Face 仓库"])
            source = st.text_input("模型路径或仓库 ID", placeholder="/srv/models/Qwen2.5-Coder-7B-Instruct")
            revision = st.text_input(
                "权重 revision（可选）", help="Hugging Face 可填写提交哈希以固定权重版本"
            )
            description = st.text_area("说明", key="local_description", height=80)
            adapters_text = st.text_area(
                "LoRA 适配器（可选，每行 名称=服务器绝对目录）",
                placeholder="detect=/srv/adapters/detect\nrefactor=/srv/adapters/refactor",
            )
            save = st.form_submit_button("登记本地模型", type="primary")
        if save:
            try:
                adapters = []
                for line in adapters_text.splitlines():
                    if line.strip():
                        alias, path = line.split("=", 1)
                        adapters.append({"name": alias.strip(), "path": path.strip()})
                submit(
                    "POST",
                    "/admin/models",
                    {
                        "name": name,
                        "version": version,
                        "kind": "local",
                        "source": source,
                        "source_type": "local" if source_type == "服务器本地目录" else "huggingface",
                        "revision": revision or None,
                        "description": description,
                        "adapters": adapters,
                    },
                )
            except ValueError:
                st.error("每个 LoRA 请填写为 名称=/服务器/绝对目录")
    with external:
        with st.form("external_model"):
            c1, c2 = st.columns([2, 1])
            name = c1.text_input("API 名称", placeholder="cloud-chat")
            version = c2.text_input("版本", value="v1", key="external_version")
            url = st.text_input(
                "Base URL",
                placeholder="https://api.example.com/v1",
                help="包含服务商的完整 API 前缀，不包含 /chat/completions",
            )
            upstream = st.text_input("上游模型名称", placeholder="provider-model-id")
            api_key = st.text_input("API Key", type="password", help="允许留空以接入无需密钥的内网服务")
            description = st.text_area("说明", key="external_description", height=80)
            save = st.form_submit_button("登记外部 API", type="primary")
        if save:
            submit(
                "POST",
                "/admin/models",
                {
                    "name": name,
                    "version": version,
                    "kind": "external",
                    "base_url": url,
                    "upstream_model": upstream,
                    "api_key": api_key,
                    "description": description,
                },
            )
    models = request("GET", "/admin/models")
    with credentials:
        providers = {f"{m['name']} / {m['version']}": m for m in models if m["kind"] == "external"}
        if providers:
            selected = st.selectbox("外部 API", list(providers))
            with st.form("rotate"):
                new_key = st.text_input("新 API Key", type="password")
                save = st.form_submit_button("更新凭据")
            if save:
                submit(
                    "PATCH", f"/admin/models/{providers[selected]['id']}/credentials", {"api_key": new_key}
                )
                st.info("更新后请到部署管理重新验证，该 API 的原服务映射会保留。")
        else:
            st.info("登记外部 API 后可在此更新凭据。")
    st.subheader("已登记版本")
    if models:
        st.dataframe(
            [
                {
                    "模型名称": m["name"],
                    "版本": m["version"],
                    "类型": m["kind"],
                    "模型来源": m["config"].get("source") or m["config"].get("base_url"),
                    "已配置密钥": m["has_api_key"],
                    "登记时间": m["created_at"],
                }
                for m in models
            ],
            hide_index=True,
            use_container_width=True,
        )
    else:
        st.caption("登记一个本地模型或兼容 OpenAI Chat Completions 的 API 开始使用。")


def deployment_label(d):
    return f"{d['model_name']} / {d['model_version']} · {d['id'][:8]} · {STATE[d['state']]}"


def deployments():
    st.title("部署管理")
    st.write("部署任务在服务器独立执行，提交后可以离开页面。")
    models = request("GET", "/admin/models")
    if models:
        with st.expander("创建部署 / 验证外部 API", expanded=True):
            options = {f"{m['name']} / {m['version']} ({m['kind']})": m for m in models}
            selected = st.selectbox("选择已登记版本", list(options))
            model = options[selected]
            with st.form("deploy"):
                cfg = {"model_id": model["id"]}
                if model["kind"] == "local":
                    c1, c2, c3 = st.columns(3)
                    port = c1.number_input("推理端口", 1024, 65535, 8100)
                    gpu_text = c2.text_input(
                        "GPU 编号", value="0", help="多卡以逗号分隔，如 0,1；将使用张量并行"
                    )
                    memory = c3.number_input("显存使用比例", 0.06, 0.98, 0.85, 0.01)
                    c1, c2, c3 = st.columns(3)
                    length = c1.number_input("上下文长度", 128, 1048576, 4096, 128)
                    timeout = c2.number_input("启动超时（秒）", 10, 7200, 900)
                    dtype = c3.selectbox("计算精度", ["auto", "half", "bfloat16", "float"])
                    rank = st.selectbox("LoRA 最大 rank", [8, 16, 32, 64, 128, 256, 320, 512], index=3)
                    trust = st.checkbox(
                        "允许执行模型仓库代码",
                        value=False,
                        help="仅在模型加载确实需要且代码已经审查时启用 trust_remote_code",
                    )
                else:
                    st.info("将使用登记的 URL 和凭据执行一次实际推理验证，可能产生少量 API 费用。")
                save = st.form_submit_button("提交部署验证", type="primary")
            if save:
                try:
                    if model["kind"] == "local":
                        cfg.update(
                            port=port,
                            gpu_ids=[int(x.strip()) for x in gpu_text.split(",")],
                            gpu_memory_utilization=memory,
                            max_model_len=length,
                            startup_timeout=timeout,
                            dtype=dtype,
                            max_lora_rank=rank,
                            trust_remote_code=trust,
                        )
                    submit("POST", "/admin/deployments", cfg)
                except ValueError:
                    st.error("GPU 编号应为以逗号分隔的非负整数")
    else:
        st.info("请先登记一个模型或外部 API。")
    items = request("GET", "/admin/deployments")
    st.subheader("部署记录")
    if items:
        options = {deployment_label(d): d for d in items}
        selected = st.selectbox("选择部署", list(options))
        d = options[selected]
        st.write(
            f"状态：**{STATE[d['state']]}**　　端口：{d['config']['port']}　　进程 PID：{d.get('pid') or '—'}"
        )
        if d["error"]:
            st.error(d["error"])
        c1, c2, _ = st.columns([1, 1, 3])
        if c1.button("重新验证", disabled=d["state"] not in {"ready", "error"}):
            submit("POST", f"/admin/deployments/{d['id']}/verify")
        if c2.button("停止部署", disabled=d["state"] == "stopped"):
            submit("POST", f"/admin/deployments/{d['id']}/stop")
        if d["kind"] == "local":
            with st.expander("推理进程日志（末尾 16 KB）"):
                st.code(request("GET", f"/admin/deployments/{d['id']}/logs")["text"], language="text")
    refresh()


def services():
    st.title("服务名称")
    st.write("业务只需记住服务名称。切换部署或 LoRA 时，在此更新映射。")
    items = request("GET", "/admin/services")
    if items:
        st.dataframe(service_rows(items), hide_index=True, use_container_width=True)
    ready = [d for d in request("GET", "/admin/deployments") if d["state"] == "ready"]
    if ready:
        options = {deployment_label(d): d for d in ready}
        selected = st.selectbox("验证通过的部署", list(options))
        d = options[selected]
        with st.form("bind"):
            name = st.text_input(
                "统一服务名称",
                placeholder="code-detect",
                help="允许字母、数字、连字符、下划线和点，最多 64 字符",
            )
            target = st.selectbox("调用目标", d["targets"])
            save = st.form_submit_button("保存服务映射", type="primary")
        if save:
            submit("PUT", f"/admin/services/{name}", {"deployment_id": d["id"], "target": target})
    else:
        st.info("还没有验证通过的部署，请先完成部署验证。")
    if items:
        with st.expander("移除服务映射"):
            selected = st.selectbox("选择服务", [s["name"] for s in items])
            if st.button("移除映射"):
                submit("DELETE", f"/admin/services/{selected}")
    st.subheader("调用示例")
    name = items[0]["name"] if items else "code-detect"
    st.code(
        'from openai import OpenAI\n\nclient = OpenAI(\n    base_url="http://127.0.0.1:8000/v1",\n'
        '    api_key="<MODELOPS_INFERENCE_TOKEN>",\n)\nresponse = client.chat.completions.create(\n'
        f'    model="{name}",\n    messages=[{{"role": "user", "content": "你好"}}],\n)\n'
        "print(response.choices[0].message.content)",
        language="python",
    )


def jobs():
    st.title("任务记录")
    st.write("队列与执行结果保存在服务器，刷新页面不会重置任务。")
    items = request("GET", "/admin/jobs")
    if not items:
        st.info("提交部署、验证或停止操作后，任务会显示在这里。")
    else:
        st.dataframe(
            [
                {
                    "任务 ID": j["id"][:8],
                    "操作": j["action"],
                    "状态": STATE[j["state"]],
                    "最新步骤": j["step"],
                    "提交时间": j["created_at"],
                }
                for j in items
            ],
            hide_index=True,
            use_container_width=True,
        )
        options = {f"{j['id'][:8]} / {j['action']} / {STATE[j['state']]}": j for j in items}
        selected = st.selectbox("查看任务步骤", list(options))
        job = options[selected]
        for event in request("GET", f"/admin/jobs/{job['id']}/events"):
            st.text(f"{event['created_at']}   {event['message']}")
        if job["error"]:
            st.error(job["error"])
    refresh()


def playground():
    st.title("在线测试")
    st.write("选择统一服务名称，验证实际调用结果。")
    services = [s for s in request("GET", "/admin/services") if s["state"] == "ready"]
    if not services:
        st.info("请先绑定一个验证通过的服务名称。")
        return
    selected = st.selectbox("调用服务", [s["name"] for s in services])
    with st.form("test"):
        system = st.text_area("系统提示词", value="你是一位有帮助的助手。", height=80)
        prompt = st.text_area("用户消息", placeholder="输入要测试的问题", height=160)
        c1, c2 = st.columns(2)
        temperature = c1.slider("Temperature", 0.0, 2.0, 0.7, 0.1)
        max_tokens = c2.number_input("最大输出 token", 1, 131072, 512)
        save = st.form_submit_button("发送测试", type="primary")
    if save:
        if not prompt.strip():
            st.error("请输入用户消息")
            return
        with st.spinner("等待模型响应…"):
            result = submit(
                "POST",
                "/admin/test/chat/completions",
                {
                    "model": selected,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                },
            )
        if result:
            st.session_state.test_result = result
    if result := st.session_state.get("test_result"):
        st.subheader(f"响应 · {result['model']}")
        st.write(
            result["choices"][0]["message"].get("content") or "模型返回了工具调用或空文本，展开原始响应查看。"
        )
        with st.expander("原始响应与用量"):
            st.json(result)


with st.sidebar:
    st.title("◈ ModelOps")
    st.caption("单机模型服务管理")
    if not st.session_state.get("connected"):
        with st.form("connect"):
            st.text_input(
                "管理后端地址", value=os.getenv("MODELOPS_API_URL", "http://127.0.0.1:8000"), key="api_url"
            )
            st.text_input("管理令牌", type="password", key="token")
            connect = st.form_submit_button("连接管理后端", type="primary")
        if connect:
            try:
                # Widget keys are removed when the login form is hidden on the next page.
                # Keep authenticated connection state in keys independent of those widgets.
                st.session_state.backend_url = st.session_state.api_url
                st.session_state.auth_token = st.session_state.token
                request("GET", "/admin/status")
                st.session_state.connected = True
                st.rerun()
            except APIError as exc:
                st.error(str(exc))
    else:
        st.caption(st.session_state.backend_url)
        if st.button("退出管理"):
            st.session_state.clear()
            st.rerun()
    st.divider()
    st.caption("一个服务名，连接基座、LoRA 或外部 API。")

if not st.session_state.get("connected"):
    st.title("让模型成为可调用的服务")
    st.write("从左侧连接管理后端。管理令牌位于服务器的 .env 文件中。")
    st.markdown(
        "1. **登记** 本地模型、LoRA 或外部 API\n2. **验证** 部署并执行真实推理检查\n3. **调用** 为业务绑定一个稳定的服务名称"
    )
else:
    page = st.navigation(
        [
            st.Page(overview, title="服务总览"),
            st.Page(registry, title="模型与 API"),
            st.Page(deployments, title="部署管理"),
            st.Page(services, title="服务名称"),
            st.Page(jobs, title="任务记录"),
            st.Page(playground, title="在线测试"),
        ]
    )
    try:
        page.run()
    except APIError as exc:
        st.error(str(exc))
