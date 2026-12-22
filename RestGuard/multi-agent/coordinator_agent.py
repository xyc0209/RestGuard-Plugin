from flask import Flask, request, jsonify, g, has_request_context
import numpy as np
import asyncio
import time
import hashlib
from fastmcp import Client
from pydantic import BaseModel
from llm_runtime import assurance_config, embedding_client, generative_config
from backend_runtime import AnalysisEnvelope, RefactorEnvelope, CrudyRefactorEnvelope, invoke_model
import json
from copy import deepcopy
from pinecone import Pinecone, ServerlessSpec
import requests
import re
import os

app = Flask(__name__)
from request_trace import init_trace
init_trace(app, "coordinator")


ANALYSIS_AGENT_URL = "http://127.0.0.1:5006/analyze"
POLICY_AGENT_URL = "http://127.0.0.1:5007/policy"
REFACTOR_AGENT_URL = "http://127.0.0.1:5008/refactor"
ASSURANCE_AGENT_URL = "http://127.0.0.1:5009/evaluate"
# One initial refactoring followed by at most K=3 additional remediation rounds.
MAX_ITERATIONS = 1 + 3
MCP_URL = "http://127.0.0.1:8086/mcp"
_probe_cache = {"at": 0.0, "ok": False, "error": "", "identity": ""}
_assurance_probe_cache = {"at": 0.0, "ok": False, "identity": ""}


class ProbeResult(BaseModel):
    ok: bool


async def probe_mcp():
    async with Client(MCP_URL) as client:
        names = {tool.name for tool in await client.list_tools()}
        needed = {"add", "evaluate_code", "evaluate_code_with_codebleu",
                  "evaluate_code_with_halstead_mccabe", "evaluate_code_with_linting"}
        if not needed.issubset(names):
            raise RuntimeError("MCP score tools missing: " + ", ".join(sorted(needed - names)))
        result = await client.call_tool("add", {"a": 2, "b": 3})
        if result.is_error:
            raise RuntimeError("MCP add tool failed")
        return sorted(names)


@app.get("/ready")
def ready():
    components = {}
    try:
        public_key, public_base, public_model = generative_config()
        quality_model = assurance_config()[2]
    except Exception:
        public_key, public_base, public_model, quality_model = "", "", "", ""
    for name, url in {
        "analysis": ANALYSIS_AGENT_URL, "policy": POLICY_AGENT_URL,
        "refactor": REFACTOR_AGENT_URL, "assurance": ASSURANCE_AGENT_URL,
    }.items():
        try:
            response = requests.get(url.rsplit("/", 1)[0] + "/health", timeout=5)
            response.raise_for_status()
            health = response.json()
            provider = health.get("provider", "public_llm")
            expected_model = quality_model if name == "assurance" else public_model
            if health.get("status") != "ready" or (provider == "public_llm" and
                    expected_model and health.get("model") != expected_model):
                raise RuntimeError("Service not ready or model mismatch")
            components[name] = {"status": "ready", "port": url.split(":")[2].split("/")[0],
                                "provider": provider, "model": health.get("model")}
        except Exception as exc:
            components[name] = {"status": "unavailable", "error": str(exc)}
    try:
        response = requests.get("http://127.0.0.1:8085/api/v1/evaluation/test", timeout=5)
        response.raise_for_status()
        if response.text.strip() != "success":
            raise RuntimeError("EvaluateLLM health response mismatch")
        components["evaluate"] = {"status": "ready", "port": "8085"}
    except Exception as exc:
        components["evaluate"] = {"status": "unavailable", "error": str(exc)}
    try:
        names = asyncio.run(probe_mcp())
        components["mcp"] = {"status": "ready", "transport": "streamable-http",
                             "tools": names}
    except Exception as exc:
        components["mcp"] = {"status": "unavailable", "error": str(exc)}
    try:
        key, base, model = generative_config()
        identity = hashlib.sha256((key + "\0" + base + "\0" + model).encode()).hexdigest()
        if (time.monotonic() - _probe_cache["at"] > 300 or not _probe_cache["ok"] or
                _probe_cache["identity"] != identity):
            result = invoke_model({"Instruction": ["Return JSON {\\\"ok\\\":true} to confirm the model is reachable."]},
                                  ProbeResult)
            if not result.ok:
                raise RuntimeError("Model probe returned false")
            _probe_cache.update(at=time.monotonic(), ok=True, error="", identity=identity)
        components["llm"] = {"status": "ready", "model": model, "base_url": base}
    except Exception as exc:
        _probe_cache.update(ok=False, error=type(exc).__name__)
        components["llm"] = {"status": "unavailable", "error": type(exc).__name__}
    try:
        key, base, model = assurance_config()
        if (key, base, model) == (public_key, public_base, public_model):
            if components["llm"]["status"] != "ready":
                raise RuntimeError("Public LLM probe failed")
        else:
            identity = hashlib.sha256((key + "\0" + base + "\0" + model).encode()).hexdigest()
            if (time.monotonic() - _assurance_probe_cache["at"] > 300 or
                    not _assurance_probe_cache["ok"] or
                    _assurance_probe_cache["identity"] != identity):
                result = invoke_model({"Instruction": ["Return JSON {\\\"ok\\\":true} to confirm the model is reachable."]},
                                      ProbeResult, section="assurance_llm")
                if not result.ok:
                    raise RuntimeError("Assurance model probe returned false")
                _assurance_probe_cache.update(at=time.monotonic(), ok=True, identity=identity)
        components["assurance_llm"] = {"status": "ready", "model": model, "base_url": base}
    except Exception as exc:
        _assurance_probe_cache.update(ok=False)
        components["assurance_llm"] = {"status": "unavailable", "error": type(exc).__name__}
    all_ready = all(item["status"] == "ready" for item in components.values())
    return jsonify({"status": "ready" if all_ready else "partial",
                    "protocol": "restguard-phase-xiii-v1", "model": public_model or None,
                    "components": components}), 200 if all_ready else 503


@app.get("/health")
def health():
    return jsonify({"status": "connected", "protocol": "restguard-phase-xiii-v1"})


@app.post("/scan")
def scan_one_api():
    data = request.get_json(silent=True) or {}
    smell_type = data.get("smell_type")
    code = data.get("code_snippet")
    context = data.get("context", {})
    if smell_type not in {"Poor REST API Design", "CRUDY Interface"} or not isinstance(code, str) or not code.strip():
        return jsonify({"error": "One API method and supported smell_type are required"}), 400
    if re.search(r"\b(?:class|interface|enum)\s+\w+", code):
        return jsonify({"error": "Scan input must be one API method"}), 422
    api_only = smell_type == "CRUDY Interface" and data.get("api_only") is True and \
        valid_crudy_routes(data.get("api_routes")) and context == {}
    if smell_type == "CRUDY Interface" and not api_only and not valid_crudy_context(context):
        return jsonify({"status": "INCOMPLETE_CONTEXT", "error": "CRUDY requires the selected API and reached Service method snippets"}), 422
    try:
        analysis = analyze_primary(smell_type,
            code if api_only else crudy_detection_code(code, context) if smell_type == "CRUDY Interface" else code)
        AnalysisEnvelope.model_validate({"Output": analysis["Output"]})
        if api_only and valid_crudy_resource_routes(data.get("api_routes")) and analysis["Output"].get("detected") != "False":
            return jsonify({"status": "failed", "error": "Analysis contradicted the required action-style URL criterion"}), 502
        return jsonify({"status": "completed", "source": "REAL_BACKEND",
                        "analysis": analysis})
    except Exception as exc:
        return jsonify({"status": "failed", "error": f"{type(exc).__name__}: {exc}"}), 502


def valid_crudy_context(context):
    return isinstance(context, dict) and 1 < len(context) <= 12 and all(
        isinstance(name, str) and re.fullmatch(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*", name) and
        isinstance(source, str) and source.strip() and len(source) <= 40000
        for name, source in context.items()
    ) and sum(len(source) for source in context.values()) <= 120000


def valid_crudy_routes(routes):
    return isinstance(routes, list) and bool(routes) and all(
        isinstance(route, str) and route and len(route) <= 1024 and "<unresolved" not in route.lower()
        for route in routes
    )


def valid_crudy_resource_routes(routes):
    """A resource route cannot meet CRUDY's required action-style URL criterion."""
    actions = ("create", "add", "insert", "get", "fetch", "query",
               "update", "modify", "edit", "delete", "remove")
    return valid_crudy_routes(routes) and all(
        not any(segment.strip("{}").lower().startswith(actions)
                for segment in re.split(r"[/_-]", route) if segment)
        for route in routes
    )


def crudy_detection_code(api_method, context):
    """Preserve the original one-API identity while supplying its reached project classes."""
    parts = ["TARGET CONTROLLER API METHOD (judge this API only):\n" + api_method]
    parts.extend(f"RELATED PROJECT SOURCE [{name}]:\n{source}" for name, source in context.items())
    return "\n\n".join(parts)


def controller_context_name(api_method, context):
    matches = [name for name, source in context.items() if api_method in source and
               (name.rsplit(".", 1)[-1].endswith("Controller") or "@RestController" in source)]
    if len(matches) != 1:
        raise ValueError("CRUDY target API is not uniquely located in Controller context")
    return matches[0]


@app.post("/refactor")
def refactor_one_api():
    data = request.get_json(silent=True) or {}
    smell_type = data.get("smell_type")
    code = data.get("api_method_source")
    supplied = data.get("analysis") or {}
    context = data.get("context", {})
    controller_only = data.get("controller_only", False)
    if smell_type not in {"Poor REST API Design", "CRUDY Interface"} or not isinstance(code, str) or not code.strip():
        return jsonify({"error": "A positive supported API method is required"}), 400
    crudy = smell_type == "CRUDY Interface"
    if not isinstance(controller_only, bool):
        return jsonify({"error": "controller_only must be boolean"}), 422
    api_only = crudy and controller_only and context == {}
    if crudy and not api_only and not valid_crudy_context(context):
        return jsonify({"status": "INCOMPLETE_CONTEXT", "error": "CRUDY requires the selected API and reached Service method snippets"}), 422
    if crudy and not api_only:
        try:
            controller_name = controller_context_name(code, context)
        except ValueError as exc:
            return jsonify({"status": "INCOMPLETE_CONTEXT", "error": str(exc)}), 422
    if not isinstance(context, dict) or len(context) > 12 or any(
        not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*", name) or
        not isinstance(source, str) or not source.strip() or len(source) > 40000
        for name, source in context.items()
    ) or sum(len(source) for source in context.values()) > 120000:
        return jsonify({"error": "context must contain at most 12 bounded Java class sources"}), 422
    if re.search(r"\b(?:class|interface|enum)\s+\w+", code):
        return jsonify({"error": "Refactor input must be one API method"}), 422
    try:
        analysis = AnalysisEnvelope.model_validate({"Output": supplied.get("Output")})
        if analysis.Output.detected != "True":
            return jsonify({"error": "Analysis did not detect a smell"}), 422
        current = code
        initial_context = dict(context)
        current_context = dict(context)
        current_analysis = {"Output": analysis.Output.model_dump(exclude_none=True)}
        timeline = []
        all_intents = []
        all_policy_ids = []
        policy = proposal = reanalysis = None
        for iteration in range(MAX_ITERATIONS):
            payload = {"Input": {"Code before refactoring": current},
                       "Output": current_analysis["Output"], "context": current_context,
                       "smell_type": smell_type, "controller_only": controller_only if crudy else False}
            policy = call_policy_agent(payload)
            intents = policy.get("Output", {})
            if not isinstance(intents.get("policy_ids"), list) or not isinstance(intents.get("fix_intents"), list):
                raise ValueError("Policy output does not match the original schema")
            policy["context"] = current_context
            policy["controller_only"] = controller_only if crudy else False
            policy["new_class_names"] = [name for name in current_context if name not in initial_context] if crudy else []
            all_intents.extend(intents["fix_intents"])
            all_policy_ids.extend(item for item in intents["policy_ids"] if item not in all_policy_ids)
            try:
                proposal = call_refactor_agent(policy, smell_type)
            except requests.HTTPError as exc:
                upstream = exc.response
                detail = "Refactor Agent request failed"
                if upstream is not None:
                    try:
                        body = upstream.json()
                        if isinstance(body, dict):
                            detail = body.get("error") or detail
                    except ValueError:
                        pass
                return jsonify({"status": "failed", "stage": "refactor", "error": detail}), \
                    (503 if upstream is not None and upstream.status_code == 503 else 502)
            refactor_output = (CrudyRefactorEnvelope if crudy else RefactorEnvelope).model_validate(
                {"Output": proposal["Output"]})
            after = refactor_output.Output.code_after_refactoring
            if re.search(r"\b(?:class|interface|enum)\s+\w+", after):
                raise ValueError("Refactor returned a class instead of one API method")
            next_context = dict(current_context)
            if crudy:
                if controller_only and refactor_output.Output.project_file_changes:
                    raise ValueError("Controller-only refactoring cannot modify Service files")
                if api_only and refactor_output.Output.new_classes:
                    raise ValueError("API-only refactoring cannot create project classes")
                if not api_only:
                    if current not in current_context[controller_name]:
                        raise ValueError("Current API method is missing from Controller context")
                    next_context[controller_name] = current_context[controller_name].replace(current, after, 1)
                for change in refactor_output.Output.project_file_changes:
                    if change.class_name not in current_context or change.class_name == controller_name:
                        raise ValueError("Refactor returned a class outside reached Service context")
                    prior = current_context[change.class_name]
                    if len(change.code_after) > 40000:
                        raise ValueError("Refactor returned an oversized Service change")
                    if re.search(r"\b(?:class|interface)\s+\w+", prior):
                        if not re.search(r"\b(?:class|interface)\s+" + re.escape(change.class_name.rsplit(".", 1)[-1]) + r"\b", change.code_after):
                            raise ValueError("Refactor returned an invalid Service file")
                    else:
                        method_name = re.sub(r"_[0-9a-f]{8}$", "", change.class_name.rsplit(".", 1)[-1])
                        if re.search(r"\b(?:class|interface|enum)\s+\w+", change.code_after) or not re.search(
                                r"\b" + re.escape(method_name) + r"\s*\(", change.code_after):
                            raise ValueError("Refactor must return only the called Service method")
                    next_context[change.class_name] = change.code_after
                for created in refactor_output.Output.new_classes:
                    name = created.class_name
                    if name in initial_context or not re.fullmatch(
                        r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+", name):
                        raise ValueError("New class name is duplicate or invalid")
                    package, simple = name.rsplit(".", 1)
                    if not simple[0].isupper() or len(created.code_after) > 40000 or not re.search(
                        r"\bpackage\s+" + re.escape(package) + r"\s*;", created.code_after) or not re.search(
                        r"\bpublic\s+(?:final\s+)?class\s+" + re.escape(simple) + r"\b", created.code_after):
                        raise ValueError("New Java class package or declaration does not match class_name")
                    if not re.search(r"\b" + re.escape(simple) + r"\b", after):
                        raise ValueError("New Java class is not referenced by the target API")
                    next_context[name] = created.code_after
                if len(next_context) > 12:
                    raise ValueError("Refactored context exceeds class limit")
                if sum(map(len, next_context.values())) > 120000:
                    raise ValueError("Refactored context exceeds analysis limit")
            # Assurance-stage target-smell re-check: the Coordinator invokes
            # the Analysis Agent on the refactored API after each round.
            try:
                reanalysis = analyze_primary(smell_type,
                    after if api_only else crudy_detection_code(after, next_context) if crudy else after)
            except Exception as exc:
                return jsonify({"status": "failed", "stage": "reanalysis",
                                "error": f"{type(exc).__name__}: {exc}"}), 502
            AnalysisEnvelope.model_validate({"Output": reanalysis["Output"]})
            timeline.append({"iteration": iteration + 1, "detected": reanalysis["Output"]["detected"],
                             "policy_ids": intents["policy_ids"]})
            if reanalysis["Output"]["detected"] == "False" or (after == current and next_context == current_context):
                current = after
                current_context = next_context
                break
            current = after
            current_context = next_context
            current_analysis = reanalysis
        # The independent Assurance Agent provides quality scores through MCP.
        # Scoring is evidence for Verification, not a prerequisite for delivering
        # the validated proposal and its Analysis Agent re-check result.
        try:
            score = call_assurance_agent(
                crudy_detection_code(code, initial_context) if crudy and not api_only else code,
                crudy_detection_code(current, current_context) if crudy and not api_only else current)
            score_error = None
        except Exception as exc:
            score = None
            score_error = f"{type(exc).__name__}: {exc}"
        removed = reanalysis["Output"]["detected"] == "False"
        remaining_smells = [] if removed else [{
            "smell_type": smell_type,
            "issue": reanalysis["Output"].get("issue", ""),
            "impact": reanalysis["Output"].get("impact", ""),
            "solution": reanalysis["Output"].get("solution", ""),
        }]
        return jsonify({"status": "completed" if removed else "partial", "source": "REAL_BACKEND",
                        "policy": {"policy_ids": all_policy_ids,
                                   "fix_intents": all_intents},
                        "latest_policy": {"policy_ids": policy["Output"]["policy_ids"],
                                          "fix_intents": policy["Output"]["fix_intents"]},
                        "refactor": proposal, "reanalysis": reanalysis,
                        "iterations": timeline, "score": score, "score_error": score_error,
                        "project_file_changes": [
                            {"class_name": name, "code_before": initial_context[name], "code_after": source}
                            for name, source in current_context.items()
                            if name != controller_name and name in initial_context and source != initial_context[name]
                        ] if crudy else [],
                        "new_files": [{"class_name": name, "content": source}
                                      for name, source in current_context.items()
                                      if name not in initial_context] if crudy else [],
                        "remaining_smells": remaining_smells})
    except Exception as exc:
        return jsonify({"status": "failed", "error": f"{type(exc).__name__}: {exc}"}), 502

def extract_smell_type_from_query(query):
    match = re.search(r"exhibit\s+([a-zA-Z0-9\s]+)\s+smell", query, re.IGNORECASE)
    if match:
        initial_type = match.group(1).strip()
        return extract_smell_type(initial_type)
    return None


def generate_openai_embedding(text):
    client, model = embedding_client()
    values = client.embeddings.create(input=text, model=model).data[0].embedding
    return (np.asarray(values) / np.linalg.norm(values)).tolist()

def query_pinecone_for_smell_type(smell_type, index):
    query_vector = generate_openai_embedding(smell_type)  # Generate the embedding vector for the query

    # Query the Pinecone index to get the most relevant smell type
    result = index.query(
        vector=query_vector,      # Query vector
        top_k=1,                  # Retrieve the top 1 match
        include_metadata=True     # Include metadata
    )
    print('--result---')
    print(result)
    # Return the metadata of the most relevant smell type
    if result['matches']:
        return result['matches'][0]['metadata']['smell_type_name']
    return None
def upsert_smell_types_to_pinecone(index, knowledge_base):
    vectors = []
    for record in knowledge_base:
        for smell_type, details in record.items():
            print(smell_type)
            # Vectorize the smell type name
            vector = generate_openai_embedding(smell_type)

            # Add to the Pinecone vector database
            vectors.append((
                smell_type,  # Use the smell type name as the ID
                vector,      # The vector
                {"smell_type_name": smell_type}  # Metadata
            ))

    # Batch upsert the vector data
    index.upsert(vectors)
    print("Smell types upserted to Pinecone.")

def load_knowledge_base(file_path='knowledge_base.json'):
    with open(file_path, 'r') as f:
        return json.load(f)
def extract_smell_type(smell_type):

    index_name = "mbs-types"
    pinecone_key = os.getenv("RESTGUARD_PINECONE_API_KEY", "")
    if not pinecone_key:
        raise RuntimeError("RESTGUARD_PINECONE_API_KEY is required for automatic smell type lookup")
    pinecone = Pinecone(api_key=pinecone_key)
    # Check if the index already exists; create it if it does not
    if not pinecone.has_index(index_name):
        pinecone.create_index(
            name=index_name,
            vector_type="dense",  # Use dense vectors
            dimension=1536,  # Vector dimensionality
            metric="cosine",  # Use cosine similarity
            spec=ServerlessSpec(
                cloud="aws",  # Use AWS cloud service
                region="us-east-1"  # Set AWS region to us-east-1
            ),
            deletion_protection="disabled",  # Disable deletion protection
            tags={
                "environment": "development"  # Add environment tag
            }
        )

    # Get the index object
    index = pinecone.Index(index_name)
    knowledge_base = load_knowledge_base()  # 加载知识库
    upsert_smell_types_to_pinecone(index, knowledge_base)
    target_type = query_pinecone_for_smell_type(smell_type, index)
    # get response

    return target_type  # Return the processed JSON string


def extract_code_from_query(query):
    match = re.search(r"code:\s*(.*)", query, re.DOTALL)
    if match:
        return match.group(1).strip()
    return None


def is_detected(analysis_payload):
    return analysis_payload.get("Output", {}).get("detected", "False") == "True"


def extract_refactored_code(refactor_payload, fallback_code):
    return refactor_payload.get("Output", {}).get("Code after refactoring", fallback_code)


def bind_full_code_to_analysis_payload(analysis_payload, full_code):
    """
    Ensure PolicyAgent / RefactorAgent always see the full current code,
    even if AnalysisAgent is called on a narrower scope.
    """
    payload = deepcopy(analysis_payload)

    if "Input" not in payload or payload["Input"] is None:
        payload["Input"] = [{"Code before refactoring": full_code}]
        return payload

    if isinstance(payload["Input"], dict):
        payload["Input"]["Code before refactoring"] = full_code
    elif isinstance(payload["Input"], list):
        updated = False
        for item in payload["Input"]:
            if isinstance(item, dict) and "Code before refactoring" in item:
                item["Code before refactoring"] = full_code
                updated = True
        if not updated:
            payload["Input"].append({"Code before refactoring": full_code})
    else:
        payload["Input"] = [{"Code before refactoring": full_code}]

    return payload


def build_scope(smell_type, full_code):
    """
    Primary-loop scope construction.

    Based on your actual dataset organization:
    - PRAD samples are usually already method-level API snippets
    - CRUDY Interface samples usually contain Controller + Service together

    So for the primary loop, both smell types use the original snippet directly.
    """
    return full_code


def extract_controller_scope(code):
    """
    Used ONLY for the secondary Poor REST API Design check after CRUDY Interface remediation.

    Strategy:
    1. If controller annotations exist, extract the controller class block.
    2. Otherwise, if mapping-level method annotations exist, extract from the
       first mapping-related annotation onward.
    3. If no reliable controller scope can be isolated, fall back to full code.
    """
    if not code:
        return code

    # Case 1: extract controller class by annotation + brace matching
    controller_anno = re.search(r"@RestController|@Controller", code)
    if controller_anno:
        start = controller_anno.start()
        class_match = re.search(r"\bclass\b", code[start:])
        if class_match:
            class_pos = start + class_match.start()
            brace_start = code.find("{", class_pos)
            if brace_start != -1:
                depth = 0
                for i in range(brace_start, len(code)):
                    if code[i] == "{":
                        depth += 1
                    elif code[i] == "}":
                        depth -= 1
                        if depth == 0:
                            return code[start:i + 1].strip()

    # Case 2: method-level API snippet (Poor REST API Design-like)
    mapping_pattern = (
        r"(@GetMapping|@PostMapping|@PutMapping|@DeleteMapping|@PatchMapping"
        r"|@RequestMapping|@ApiOperation|@Operation)[\s\S]*"
    )
    method_match = re.search(mapping_pattern, code)
    if method_match:
        return method_match.group(0).strip()

    return code


def call_analysis_agent(smell_type, code_snippet):
    response = requests.post(
        ANALYSIS_AGENT_URL,
        json={"smell_type": smell_type, "code_snippet": code_snippet},
        headers={"X-Request-ID": g.restguard_request_id} if has_request_context() else {},
        timeout=600
    )
    response.raise_for_status()
    return response.json()


def call_policy_agent(analysis_payload):
    response = requests.post(
        POLICY_AGENT_URL,
        json=analysis_payload,
        headers={"X-Request-ID": g.restguard_request_id} if has_request_context() else {},
        timeout=600
    )
    response.raise_for_status()
    return response.json()


def call_refactor_agent(policy_payload, smell_type):
    payload = deepcopy(policy_payload)
    payload["smell_type"] = smell_type

    response = requests.post(
        REFACTOR_AGENT_URL,
        json=payload,
        headers={"X-Request-ID": g.restguard_request_id} if has_request_context() else {},
        timeout=600
    )
    response.raise_for_status()
    return response.json()


def call_assurance_agent(code_before, code_after):
    response = requests.post(
        ASSURANCE_AGENT_URL,
        json={
            "Code before refactoring": code_before,
            "Code after refactoring": code_after
        },
        headers={"X-Request-ID": g.restguard_request_id} if has_request_context() else {},
        timeout=600
    )
    response.raise_for_status()
    return response.json()


def analyze_primary(smell_type, full_code):
    """
    Primary detection and the Coordinator-orchestrated Assurance-stage re-check.
    The Analysis Agent performs both detections over HTTP.
    Uses the original snippet directly for both Poor REST API Design and CRUDY Interface.
    """
    scoped_code = build_scope(smell_type, full_code)
    analysis_payload = call_analysis_agent(smell_type, scoped_code)
    return bind_full_code_to_analysis_payload(analysis_payload, full_code)


def analyze_secondary_prad(full_code):
    """
    Secondary PRAD detection after CRUDY Interface remediation.
    Only here do we isolate controller-related code.
    """
    controller_scope = extract_controller_scope(full_code)
    analysis_payload = call_analysis_agent("Poor REST API Design", controller_scope)
    return bind_full_code_to_analysis_payload(analysis_payload, full_code)


def run_remediation_loop(smell_type, initial_code, analysis_fn=None, max_iterations=MAX_ITERATIONS):
    """
    Implements the main loop in Algorithm 2:
      Analysis -> Policy -> Refactor -> Re-analysis

    Stop conditions used here:
      - detected == False
      - iterations >= K
    """
    if analysis_fn is None:
        analysis_fn = lambda code: analyze_primary(smell_type, code)

    current_code = initial_code
    current_analysis = analysis_fn(current_code)
    iterations = 0

    if not is_detected(current_analysis):
        return {
            "code": current_code,
            "analysis": current_analysis,
            "removed": True,
            "iterations": 0
        }

    while iterations < max_iterations and is_detected(current_analysis):
        policy_payload = call_policy_agent(current_analysis)
        refactor_payload = call_refactor_agent(policy_payload, smell_type)

        current_code = extract_refactored_code(refactor_payload, current_code)
        current_analysis = analysis_fn(current_code)
        iterations += 1

        if not is_detected(current_analysis):
            break

    return {
        "code": current_code,
        "analysis": current_analysis,
        "removed": not is_detected(current_analysis),
        "iterations": iterations
    }


@app.route('/detect_smell', methods=['POST'])
def detect_smell():
    try:
        data = request.get_json() or {}
        query = data.get('query', "")
        smell_type = extract_smell_type_from_query(query)
        code_snippet = extract_code_from_query(query)

        if not smell_type or not code_snippet:
            return jsonify({"error": "Smell type or code snippet is missing."}), 400

        # -----------------------------
        # Primary remediation loop
        # -----------------------------
        primary_result = run_remediation_loop(smell_type, code_snippet, max_iterations=MAX_ITERATIONS)

        # No smell detected in the initial analysis
        if primary_result["iterations"] == 0 and not is_detected(primary_result["analysis"]):
            final_json = {
                "status": "no_refactor",
                "smell_type": smell_type,
                "Code before refactoring": code_snippet,
                "Code after refactoring": code_snippet,
                "Primary analysis": primary_result["analysis"].get("Output", {}),
                "Primary iterations": 0
            }
            return jsonify(final_json)

        current_code = primary_result["code"]
        primary_removed = primary_result["removed"]

        # -----------------------------
        # Secondary smell handling:
        # CRUDY Interface -> Poor REST API Design
        # -----------------------------
        secondary_result = None
        if smell_type == "CRUDY Interface" and primary_removed:
            secondary_result = run_remediation_loop(
                "Poor REST API Design",
                current_code,
                analysis_fn=analyze_secondary_prad,
                max_iterations=MAX_ITERATIONS
            )
            current_code = secondary_result["code"]

        # -----------------------------
        # Final score
        # -----------------------------
        score_data = call_assurance_agent(code_snippet, current_code)

        status = "completed"
        if not primary_removed:
            status = "partial_primary_remediation"
        elif secondary_result is not None and not secondary_result["removed"]:
            status = "partial_secondary_remediation"

        final_json = {
            "status": status,
            "smell_type": smell_type,
            "Code before refactoring": code_snippet,
            "Code after refactoring": current_code,
            "Primary analysis": primary_result["analysis"].get("Output", {}),
            "Primary iterations": primary_result["iterations"],
            "Metric Changes": score_data
        }

        if secondary_result is not None:
            final_json["Secondary smell type"] = "Poor REST API Design"
            final_json["Secondary analysis"] = secondary_result["analysis"].get("Output", {})
            final_json["Secondary iterations"] = secondary_result["iterations"]

        return jsonify(final_json)

    except requests.RequestException as e:
        return jsonify({"error": f"Downstream agent request failed: {str(e)}"}), 502
    except Exception as e:
        return jsonify({"error": str(e)}), 500


if __name__ == '__main__':
    app.run(port=5005)
