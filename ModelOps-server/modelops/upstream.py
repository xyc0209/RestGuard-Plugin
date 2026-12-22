import httpx


class UpstreamError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message
        super().__init__(message)


def headers(key):
    return {"Authorization": "Bearer " + key} if key else {}


def error_for(status):
    if status in {401, 403}:
        return UpstreamError(502, "上游拒绝鉴权，请检查 API Key 与模型权限")
    if status == 429:
        return UpstreamError(429, "上游限流或额度不足，请稍后重试")
    return UpstreamError(502, f"上游请求失败（HTTP {status}），请检查模型名称和协议兼容性")


def smoke(client, endpoint, key, model):
    try:
        response = client.post(
            endpoint + "/chat/completions",
            headers=headers(key),
            json={
                "model": model,
                "messages": [{"role": "user", "content": "Hi"}],
                "max_tokens": 1,
                "stream": False,
            },
        )
        if response.is_error:
            raise error_for(response.status_code)
        data = response.json()
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("choices"), list)
            or not data["choices"]
            or not isinstance(data["choices"][0], dict)
            or not isinstance(data["choices"][0].get("message"), dict)
        ):
            raise UpstreamError(502, "上游返回的响应不符合 Chat Completions 协议")
    except httpx.TimeoutException as exc:
        raise UpstreamError(504, "上游推理超时") from exc
    except httpx.RequestError as exc:
        raise UpstreamError(502, "无法连接上游服务，请检查地址和网络") from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise UpstreamError(502, "上游返回了无效的 JSON 响应") from exc
