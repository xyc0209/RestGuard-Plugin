"""Explicit fake provider for development; does not load any model or require a GPU."""

import json
import time
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse

app = FastAPI(title="ModelOps mock provider (no real inference)")


@app.get("/v1/models")
def models():
    return {"object": "list", "data": [{"id": "mock-chat", "object": "model"}]}


@app.post("/v1/chat/completions")
def chat(body: dict):
    if body.get("model") != "mock-chat":
        raise HTTPException(404, "Only mock-chat is available")
    text = "[模拟响应] 已收到：" + str(body["messages"][-1]["content"])
    base = {"id": "chatcmpl-" + uuid.uuid4().hex, "model": "mock-chat", "created": int(time.time())}
    if body.get("stream"):

        def chunks():
            for word in text:
                data = {
                    **base,
                    "object": "chat.completion.chunk",
                    "choices": [{"index": 0, "delta": {"content": word}, "finish_reason": None}],
                }
                yield "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"
            yield (
                "data: "
                + json.dumps(
                    {
                        **base,
                        "object": "chat.completion.chunk",
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    }
                )
                + "\n\n"
            )
            yield "data: [DONE]\n\n"

        return StreamingResponse(chunks(), media_type="text/event-stream")
    return {
        **base,
        "object": "chat.completion",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": len(text), "total_tokens": len(text) + 1},
    }
