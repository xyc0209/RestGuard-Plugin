"""Independent Assurance Agent for MCP quality scoring.

The Coordinator orchestrates target-smell re-checks through the Analysis Agent.
"""

import asyncio
import json
import os

from fastmcp import Client
from flask import Flask, jsonify, request

from llm_runtime import assurance_config


app = Flask(__name__)
from request_trace import init_trace
init_trace(app, "assurance")
MCP_URL = os.environ.get("RESTGUARD_MCP_URL", "http://127.0.0.1:8086/mcp")
LLM_METRICS = ("Completeness", "Conciseness", "Correctness", "Security", "Readability")


def unpack(result):
    if result.is_error:
        raise RuntimeError("MCP tool reported an error")
    value = getattr(result, "data", None)
    if value is not None:
        return value
    structured = getattr(result, "structured_content", None)
    if structured:
        return structured
    return json.loads(result.content[0].text)


async def score_with_mcp(before, after):
    async with Client(MCP_URL) as client:
        names = {tool.name for tool in await client.list_tools()}
        required = {"evaluate_code", "evaluate_code_with_codebleu",
                    "evaluate_code_with_halstead_mccabe", "evaluate_code_with_linting"}
        if not required.issubset(names):
            raise RuntimeError("Required MCP score tools are missing")
        scores = {}
        for metric in LLM_METRICS:
            result = await client.call_tool("evaluate_code", {
                "original_code": before, "refactored_code": after, "metric": metric})
            scores[metric] = unpack(result)
        scores["CodeBleu"] = unpack(await client.call_tool(
            "evaluate_code_with_codebleu",
            {"original_code": before, "refactored_code": after}))
        scores["Complexity"] = unpack(await client.call_tool(
            "evaluate_code_with_halstead_mccabe",
            {"original_code": before, "refactored_code": after}))
        scores["Linting"] = unpack(await client.call_tool(
            "evaluate_code_with_linting",
            {"original_code": before, "refactored_code": after}))
        if "error" in scores["Linting"] or scores["Linting"].get("original_code_score") is None:
            raise RuntimeError("EvaluateLLM linting API failed")
        return {"metrics": scores, "mcp_transport": "streamable-http"}


@app.get("/health")
def health():
    _, base, model = assurance_config()
    return {"status": "ready", "service": "assurance", "model": model,
            "base_url": base, "mcp_url": MCP_URL}


@app.post("/evaluate")
def evaluate_code():
    data = request.get_json(silent=True) or {}
    before = data.get("Code before refactoring")
    after = data.get("Code after refactoring")
    if not before or not after:
        return jsonify({"error": "Both original and refactored code are required"}), 400
    try:
        return jsonify(asyncio.run(score_with_mcp(before, after)))
    except Exception as exc:
        return jsonify({"error": f"Assurance or MCP tool failed: {type(exc).__name__}: {exc}"}), 502


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5009)

