"""Route Analysis and Refactor to ModelOps, the legacy SFT API or a public LLM.

The private JSON file is shared by independently started Agents. Credentials are
never returned from health endpoints or included in routing errors.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import requests


class ModelRouteError(ValueError):
    pass


@dataclass(frozen=True)
class ModelRoute:
    provider: str
    model: str
    url: str = ""
    token: str = field(default="", repr=False)


def model_settings() -> dict | None:
    path = os.environ.get("RESTGUARD_MODEL_CONFIG_FILE", "").strip()
    if not path:
        return None
    file = Path(path)
    if not file.is_file():
        raise ModelRouteError("RESTGUARD_MODEL_CONFIG_FILE does not exist")
    try:
        data = json.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ModelRouteError("Model configuration must be valid JSON") from exc
    if not isinstance(data, dict):
        raise ModelRouteError("Model configuration must be a JSON object")
    return data


def stage_route(stage: str) -> ModelRoute:
    return configured_route(stage, model_settings() or {})


def configured_route(stage: str, settings: dict) -> ModelRoute:
    if stage not in {"analysis", "refactor"}:
        raise ValueError("Only Analysis and Refactor support SFT routing")
    route = settings.get(stage, {})
    if not isinstance(route, dict):
        raise ModelRouteError(f"{stage} route must be a JSON object")
    provider = str(route.get("provider") or "public_llm").strip()
    if provider == "public_llm":
        public = settings.get("public_llm", {})
        model = str(public.get("model") or "").strip() if isinstance(public, dict) else ""
        return ModelRoute(provider, model or os.environ.get("RESTGUARD_LLM_MODEL", "").strip() or "gpt-5.2")
    if provider == "modelops":
        config = settings.get("modelops")
        if not isinstance(config, dict):
            raise ModelRouteError("Missing modelops configuration")
        url = str(config.get("base_url") or "").strip().rstrip("/")
        parts = urlsplit(url)
        if (parts.scheme not in {"http", "https"} or not parts.hostname
                or parts.username is not None or parts.password is not None or parts.query
                or parts.fragment or not parts.path.endswith("/v1")):
            raise ModelRouteError("modelops.base_url must be an HTTP(S) API prefix ending in /v1")
        token = str(config.get("api_key") or "").strip() or os.environ.get(
            str(config.get("api_key_env") or "MODELOPS_INFERENCE_TOKEN"), "").strip()
        if not token or not token.isascii() or not token.isprintable():
            raise ModelRouteError("Configure the ModelOps inference token in modelops.api_key or its environment variable")
        model = str(route.get("model") or "").strip()
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", model):
            raise ModelRouteError(f"{stage}.model must be a valid ModelOps service name")
        return ModelRoute(provider, model, url, token)
    if provider != "sft":
        raise ModelRouteError(f"{stage} provider must be modelops, public_llm or sft")
    url = str(route.get("url") or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise ModelRouteError(f"{stage} SFT URL must be HTTP(S) with a host and no embedded credentials")
    model = str(route.get("model") or ("Q-D-SFT" if stage == "analysis" else "Q-R-SFT")).strip()
    return ModelRoute(provider, model, url)


def _modelops_request(route: ModelRoute, payload: dict | None = None) -> dict:
    headers = {"Authorization": "Bearer " + route.token}
    try:
        if payload is None:
            response = requests.get(route.url + "/models", headers=headers, timeout=4, allow_redirects=False)
        else:
            response = requests.post(route.url + "/chat/completions", headers=headers,
                                     json=payload, timeout=180, allow_redirects=False)
        if response.status_code != 200:
            detail = "check the inference token" if response.status_code in (401, 403) else "check deployment and service mapping"
            raise ModelRouteError(f"ModelOps {route.model} HTTP {response.status_code}: {detail}")
        body = response.json()
    except requests.RequestException as exc:
        raise ModelRouteError(f"Cannot reach ModelOps for {route.model} or parse its response") from exc
    if not isinstance(body, dict):
        raise ModelRouteError("Invalid ModelOps response")
    return body


def check_stage_health(stage: str, route: ModelRoute) -> None:
    if route.provider == "modelops":
        services = _modelops_request(route).get("data")
        if not isinstance(services, list) or not any(
            isinstance(item, dict) and item.get("id") == route.model for item in services
        ):
            raise ModelRouteError(f"ModelOps service {route.model} is not ready or not bound")
        return
    if route.provider != "sft":
        return
    parts = urlsplit(route.url)
    response = requests.get(f"{parts.scheme}://{parts.netloc}/health", timeout=5)
    response.raise_for_status()
    data = response.json()
    if data.get("status") not in {"healthy", "ready"}:
        raise ModelRouteError(f"{stage} SFT service is not healthy")
    scenes = data.get("available_scenes")
    expected = "detect" if stage == "analysis" else "refactor"
    if isinstance(scenes, list) and expected not in scenes:
        raise ModelRouteError(f"{stage} SFT scene is unavailable")


def invoke_stage_model(stage: str, prompt: dict, schema, public_invoke):
    route = stage_route(stage)
    if route.provider == "public_llm":
        return public_invoke(prompt, schema)
    messages = [
        {"role": "system", "content": "Return one JSON object matching this schema. No Markdown: "
            + json.dumps(schema.model_json_schema(), ensure_ascii=False)},
        {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
    ]
    if route.provider == "modelops":
        body = _modelops_request(route, {"model": route.model, "messages": messages, "stream": False})
        if body.get("model") != route.model:
            raise ModelRouteError("Unexpected ModelOps service name in response")
        try:
            choice = body["choices"][0]
            raw = choice["message"]["content"]
        except (IndexError, KeyError, TypeError) as exc:
            raise ModelRouteError("Malformed ModelOps Chat Completions response") from exc
        if choice.get("finish_reason") == "length":
            raise ModelRouteError("ModelOps response truncated; check model context length")
    else:
        response = requests.post(route.url, json={"messages": messages}, timeout=180)
        response.raise_for_status()
        body = response.json()
        raw = body.get("response") if isinstance(body, dict) else None
    if not isinstance(raw, str) or not raw.strip():
        raise ModelRouteError(f"{route.provider} response has no generated text")
    answer = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", answer, re.DOTALL | re.IGNORECASE)
    if fenced:
        answer = fenced.group(1)
    try:
        parsed = json.loads(answer)
        if isinstance(parsed, dict) and "Output" not in parsed:
            parsed = {"Output": parsed}
        return schema.model_validate(parsed)
    except (TypeError, ValueError) as exc:
        raise ModelRouteError(f"{route.provider} output does not match the required Agent JSON schema") from exc
