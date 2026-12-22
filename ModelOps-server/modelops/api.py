import hmac
import json
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import SecretStr
from starlette.background import BackgroundTask

from modelops.config import Settings
from modelops.db import Conflict, NotFound, Store
from modelops.runtime import NativeRuntime, targets
from modelops.schemas import ChatRequest, DeploymentCreate, ModelCreate, Name, ServiceBind, StrictModel
from modelops.security import Vault, public_record
from modelops.upstream import UpstreamError, error_for, headers


class Credentials(StrictModel):
    api_key: SecretStr


def create_app(settings=None, transport=None):
    settings = settings or Settings.load()
    store = Store(settings.data_dir / "modelops.sqlite3")
    vault = Vault(settings.secret_key)
    runtime = NativeRuntime(settings, vault, store)

    @asynccontextmanager
    async def lifespan(app):
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(settings.request_timeout, connect=10),
            transport=transport,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            app.state.http = client
            yield

    app = FastAPI(title="ModelOps", version="0.1.0", lifespan=lifespan)
    app.state.store = store

    def check_token(value, expected):
        if not value or not hmac.compare_digest(value, "Bearer " + expected):
            raise HTTPException(401, "访问令牌无效", headers={"WWW-Authenticate": "Bearer"})

    def admin(authorization: Annotated[str | None, Header()] = None):
        check_token(authorization, settings.admin_token)

    def caller(authorization: Annotated[str | None, Header()] = None):
        check_token(authorization, settings.inference_token)

    @app.exception_handler(Conflict)
    async def conflict_handler(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(NotFound)
    async def missing_handler(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(UpstreamError)
    async def upstream_handler(request, exc):
        return JSONResponse(
            {"error": {"message": exc.message, "type": "upstream_error"}}, status_code=exc.status
        )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request, exc):
        # Pydantic's default error response includes the submitted input (including API keys).
        errors = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/admin/status", dependencies=[Depends(admin)])
    def status():
        heartbeat = store.worker_heartbeat()
        alive = (
            heartbeat is not None
            and (datetime.now(timezone.utc) - datetime.fromisoformat(heartbeat)).total_seconds() < 20
        )
        return {
            "worker_online": alive,
            "worker_heartbeat": heartbeat,
            "runtime": "native",
            "server_id": "local",
        }

    @app.post("/admin/models", status_code=201, dependencies=[Depends(admin)])
    def register(body: ModelCreate):
        data = body.model_dump(exclude={"api_key"}, mode="json")
        secret = vault.seal(body.api_key.get_secret_value()) if body.api_key else ""
        return public_record(store.add_model(data, secret))

    @app.get("/admin/models", dependencies=[Depends(admin)])
    def models():
        return [public_record(m) for m in store.list("models", 10000)]

    @app.patch("/admin/models/{model_id}/credentials", dependencies=[Depends(admin)])
    def rotate_credentials(model_id: str, body: Credentials):
        m = store.get("models", model_id)
        if m["kind"] != "external":
            raise Conflict("仅外部 API 可更新凭据")
        with store.connect(write=True) as db:
            if db.execute(
                """SELECT 1 FROM jobs j JOIN deployments d ON d.id=j.deployment_id
                WHERE d.model_id=? AND j.state IN ('queued','running')""",
                (model_id,),
            ).fetchone():
                raise Conflict("该 API 存在进行中的任务，请稍后更新凭据")
            db.execute(
                "UPDATE models SET secret=? WHERE id=?",
                (vault.seal(body.api_key.get_secret_value()), model_id),
            )
            db.execute(
                "UPDATE deployments SET state='error',error='凭据已更新，请重新验证' WHERE model_id=? AND state='ready'",
                (model_id,),
            )
        return public_record(store.get("models", model_id))

    @app.post("/admin/deployments", status_code=202, dependencies=[Depends(admin)])
    def deploy(body: DeploymentCreate):
        m = store.get("models", body.model_id)
        d, job = store.create_deployment(
            m, body.model_dump(), vault.seal(secrets.token_urlsafe(32)) if m["kind"] == "local" else ""
        )
        return {"deployment": public_record(d), "job": job}

    @app.get("/admin/deployments", dependencies=[Depends(admin)])
    def deployments():
        rows = []
        for d in store.list("deployments", 10000):
            m = store.get("models", d["model_id"])
            rows.append(
                {
                    **public_record(d),
                    "model_name": m["name"],
                    "model_version": m["version"],
                    "kind": m["kind"],
                    "targets": list(targets(d, m)),
                }
            )
        return rows

    @app.post("/admin/deployments/{deployment_id}/{action}", status_code=202, dependencies=[Depends(admin)])
    def deployment_action(deployment_id: str, action: Annotated[str, Path(pattern="^(verify|stop)$")]):
        return store.submit(deployment_id, action)

    @app.get("/admin/deployments/{deployment_id}/logs", dependencies=[Depends(admin)])
    def process_logs(deployment_id: str):
        d = store.get("deployments", deployment_id)
        value = runtime.log_tail(d)
        for secret in (vault.open(d["secret"]), settings.admin_token, settings.inference_token):
            if secret:
                value = value.replace(secret, "[REDACTED]")
        return {"text": value}

    @app.get("/admin/jobs", dependencies=[Depends(admin)])
    def jobs(limit: Annotated[int, Query(ge=1, le=1000)] = 200):
        return store.list("jobs", limit)

    @app.get("/admin/jobs/{job_id}", dependencies=[Depends(admin)])
    def job_details(job_id: str):
        return store.get("jobs", job_id)

    @app.get("/admin/jobs/{job_id}/events", dependencies=[Depends(admin)])
    def events(job_id: str, after: Annotated[int, Query(ge=0)] = 0):
        return store.events(job_id, after)

    @app.put("/admin/services/{name}", dependencies=[Depends(admin)])
    def bind(name: Name, body: ServiceBind):
        d = store.get("deployments", body.deployment_id)
        m = store.get("models", d["model_id"])
        if body.target not in targets(d, m):
            raise HTTPException(422, "目标必须是 base 或已登记的 LoRA 名称")
        store.bind(name, d["id"], body.target)
        return {"name": name, **body.model_dump()}

    @app.delete("/admin/services/{name}", status_code=204, dependencies=[Depends(admin)])
    def unbind(name: Name):
        store.unbind(name)

    @app.get("/admin/services", dependencies=[Depends(admin)])
    def services():
        rows = []
        for s in store.list("services", 10000):
            d = store.get("deployments", s["deployment_id"])
            m = store.get("models", d["model_id"])
            rows.append(
                {
                    **s,
                    "state": d["state"],
                    "model_name": m["name"],
                    "model_version": m["version"],
                    "kind": m["kind"],
                }
            )
        return rows

    @app.get("/v1/models", dependencies=[Depends(caller)])
    def available_services():
        return {
            "object": "list",
            "data": [
                {"id": s["name"], "object": "model", "owned_by": "modelops"}
                for s in services()
                if s["state"] == "ready"
            ],
        }

    async def chat(body: ChatRequest):
        s, d, m = store.resolve(body.model)
        payload = body.model_dump(exclude_none=True, mode="json")
        payload["model"] = targets(d, m)[s["target"]]
        key = vault.open(d["secret"] if m["kind"] == "local" else m["secret"])
        try:
            request = app.state.http.build_request(
                "POST", d["endpoint"] + "/chat/completions", json=payload, headers=headers(key)
            )
            response = await app.state.http.send(request, stream=True)
        except httpx.TimeoutException as exc:
            raise UpstreamError(504, "上游连接超时") from exc
        except httpx.RequestError as exc:
            raise UpstreamError(502, "无法连接上游服务") from exc
        if not 200 <= response.status_code < 300:
            await response.aclose()
            raise error_for(response.status_code)
        if not body.stream:
            try:
                data = json.loads(await response.aread())
                if (
                    not isinstance(data, dict)
                    or not isinstance(data.get("choices"), list)
                    or not data["choices"]
                ):
                    raise ValueError("missing choices")
                data["model"] = body.model
                return JSONResponse(data)
            except httpx.TimeoutException as exc:
                raise UpstreamError(504, "上游推理超时") from exc
            except httpx.RequestError as exc:
                raise UpstreamError(502, "上游连接中断") from exc
            except (ValueError, TypeError) as exc:
                raise UpstreamError(502, "上游返回了无效的 Chat Completions 响应") from exc
            finally:
                await response.aclose()
        if "text/event-stream" not in response.headers.get("content-type", ""):
            await response.aclose()
            raise UpstreamError(502, "上游不支持 SSE 流式响应")

        async def chunks():
            done = False
            try:
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    value = line[5:].strip()
                    if value == "[DONE]":
                        done = True
                        break
                    data = json.loads(value)
                    if "error" in data:
                        raise ValueError("upstream stream error")
                    data["model"] = body.model
                    yield "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"
                if not done:
                    raise ValueError("stream ended before DONE")
            except (httpx.HTTPError, ValueError, TypeError):
                yield 'data: {"error":{"message":"上游流式响应中断或格式无效","type":"upstream_error"}}\n\n'
            finally:
                await response.aclose()
            yield "data: [DONE]\n\n"

        return StreamingResponse(
            chunks(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            background=BackgroundTask(response.aclose),
        )

    app.post("/v1/chat/completions", dependencies=[Depends(caller)])(chat)
    app.post("/admin/test/chat/completions", dependencies=[Depends(admin)])(chat)
    return app
