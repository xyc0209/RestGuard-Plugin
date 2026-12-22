"""Local, opt-in IDEA adapter. Scan and refactor are separate HTTP operations.

The original Coordinator's /detect_smell performs remediation during detection;
this adapter retains the Analysis/Refactor Instruction/Input/Output contracts
while keeping the IDE's explicit Scan and Refactor actions separate.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Literal

from flask import Flask, jsonify, request
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI
from pydantic import BaseModel, ConfigDict, Field, model_validator


ROOT = Path(__file__).resolve().parent
MODEL = "gpt-5.2"
DEFAULT_BASE_URL = "https://endpoint.greatrouter.com"
ALLOWED_SMELLS = {"Poor REST API Design", "CRUDY Interface"}
app = Flask(__name__)
_gateway_prefers_chat = False


class ConfigurationError(ValueError):
    pass


class ModelOutputError(ValueError):
    pass


def load_local_configuration(markdown_path: str | None = None, *,
                             section: str = "public_llm") -> tuple[str, str, str]:
    """Never return credentials to HTTP clients or write them to logs."""
    if os.environ.get("RESTGUARD_MODEL_CONFIG_FILE", "").strip():
        from model_routes import model_settings
        config = model_settings()
        # Older private files have one LLM. Keep them usable until an
        # independent quality-scoring model is configured.
        name = section if section in config else "public_llm"
        public = config.get(name)
        if not isinstance(public, dict):
            raise ConfigurationError(f"{name} configuration is required")
        key = str(public.get("api_key") or "").strip()
        if not key and public.get("api_key_env"):
            key = os.environ.get(str(public["api_key_env"]), "").strip()
        base = str(public.get("base_url") or "").strip().rstrip("/")
        model = str(public.get("model") or "").strip()
        if not key or not base or not model:
            raise ConfigurationError(f"{name} requires api_key, base_url and model")
        if not base.startswith("https://"):
            raise ConfigurationError("Public LLM base URL must use HTTPS")
        return key, base + ("" if base.endswith("/v1") else "/v1"), model
    key = ""
    base = os.environ.get("RESTGUARD_LLM_BASE_URL", "").strip()
    model = os.environ.get("RESTGUARD_LLM_MODEL", "").strip()
    path = markdown_path or os.environ.get("RESTGUARD_API_KEY_MD_FILE", "")
    if path:
        file = Path(path)
        if not file.is_file():
            raise ConfigurationError("Configured API_KEY_MD_FILE does not exist")
        content = file.read_text(encoding="utf-8-sig")
        match = re.search(r'(?im)^\s*api_key\s*=\s*[\"\']([^\"\'\r\n]+)[\"\']\s*,?\s*$', content)
        if not match:
            raise ConfigurationError("API_KEY_MD_FILE has no unambiguous api_key assignment")
        key = match.group(1).strip()
        if not base:
            base_match = re.search(r'(?im)^\s*base_url\s*=\s*[\"\'](https://[^\"\'\r\n]+)[\"\']\s*,?\s*$', content)
            if base_match:
                base = base_match.group(1).strip()
        if not model:
            model_match = re.search(r'(?im)^\s*model\s*=\s*["\']([^"\'\r\n]+)["\']\s*,?\s*$', content)
            if model_match:
                model = model_match.group(1).strip()
    if not key:
        key = os.environ.get("RESTGUARD_LLM_API_KEY", "").strip()
    if not key:
        raise ConfigurationError("RESTGUARD_LLM_API_KEY or API_KEY_MD_FILE is required")
    base = (base or DEFAULT_BASE_URL).rstrip("/")
    model = model or MODEL
    if not base.startswith("https://"):
        raise ConfigurationError("LLM base URL must use HTTPS")
    return key, base + ("" if base.endswith("/v1") else "/v1"), model


class AnalysisOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    detected: Literal["True", "False"]
    issue: str | None = None
    impact: str | None = None
    solution: str | None = None
    Reason: str | None = None

    @model_validator(mode="after")
    def complete_result(self):
        if self.detected == "True" and not all((self.issue, self.impact, self.solution)):
            raise ValueError("positive Analysis requires issue, impact and solution")
        if self.detected == "False" and not self.Reason:
            raise ValueError("negative Analysis requires Reason")
        return self


class AnalysisEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    Output: AnalysisOutput


class RefactorOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code_after_refactoring: str = Field(alias="Code after refactoring", min_length=1)


class RefactorEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    Output: RefactorOutput


class CrudyProjectChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    class_name: str
    code_after: str


class CrudyNewClass(BaseModel):
    model_config = ConfigDict(extra="forbid")
    class_name: str
    code_after: str


class CrudyRefactorOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code_after_refactoring: str = Field(alias="Code after refactoring", min_length=1)
    project_file_changes: list[CrudyProjectChange] = Field(alias="Project file changes")
    new_classes: list[CrudyNewClass] = Field(default_factory=list, alias="New classes")


class CrudyRefactorEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    Output: CrudyRefactorOutput


class PolicyDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_http_method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "NONE"]
    reason: str


class PolicyEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    Output: PolicyDecision


def knowledge(smell_type: str) -> dict:
    if smell_type not in ALLOWED_SMELLS:
        raise ValueError("Unsupported smell type")
    records = json.loads((ROOT / "knowledge_base.json").read_text(encoding="utf-8"))
    for record in records:
        for name, details in record.items():
            if name.casefold() == smell_type.casefold():
                return details
    raise ConfigurationError("Knowledge base has no rule for selected smell")


def analysis_prompt(smell_type: str, code: str) -> dict:
    details = knowledge(smell_type)
    return {"Instruction": [
        "You are a software engineering expert with specialized knowledge in microservices architecture, system evolution, and automated refactoring.",
        "Microservice bad smells refer to poor practices or techniques introduced during the design and development of microservices.",
        f"{smell_type} exhibits the following characteristics:",
        {str(i + 1): char for i, char in enumerate(details["characteristics"].values())},
        f"Please analyze the following microservice code snippet and determine if it exhibits the {smell_type} smell.",
        *([
            "PRAD detection boundary: Java handler method names may contain action verbs such as get, search, create, update, delete, or insert. A verb in the Java method name is NOT evidence of Poor REST API Design and must never be the sole reason for detected=True.",
            "Do not infer a write side effect or mixed responsibilities from the Java method name. Check the actual method body and HTTP mapping semantics. For the verb-based URL rule, inspect only the literal URL path in the mapping annotation, not the Java method identifier. If no concrete violation remains, return detected=False with a Reason."
        ] if smell_type == "Poor REST API Design" else []),
        "If present, identify the issue and impact, then propose minimal behavior-preserving refactoring steps.",
        "Return a single JSON object with Output.detected as string True or False; positive: issue, impact, solution; negative: Reason."
    ], "Input": {"Code before refactoring": code}}


def refactor_prompt(smell_type: str, analysis: dict, api_method_source: str) -> dict:
    details = knowledge(smell_type)
    return {"Instruction": [
        "You are a software refactoring expert for REST APIs in Java Spring (Spring Boot/Spring Cloud).",
        "Microservice bad smells refer to poor practices or techniques introduced during the design and development of microservices.",
        details["description"],
        f"A code snippet exhibits the {smell_type} smell if it satisfies at least one of the following rules:",
        details["characteristics"],
        "Please only use the provided Analysis to decide what to change. Do not re-judge whether this smell exists.",
        "Refactor with minimal necessary changes to eliminate the smell while preserving behavior and security logic.",
        "Do not change HTTP method, route, parameter binding, authorization, exception logic or response shape unless the supplied Policy explicitly authorizes that exact change.",
        'Return only {"Output":{"Code after refactoring":"<COMPLETE_API_METHOD_CODE>"}}.',
        "The source and output are exactly one API method, including its mapping and security annotations. Do not return a Controller, package, imports or other methods."
    ], "Input": {"analysis": {**analysis["Output"], **analysis.get("Policy", {})},
                  "sources": [{"Code before refactoring": api_method_source}]}}


def policy_for_prad(analysis: dict, source: str) -> dict:
    """Conservative R1 subset of the original Policy Agent; other rules remain unsupported."""
    output = analysis["Output"]
    policy = {"policy_ids": [], "fix_intents": []}
    old = re.search(r'@(?P<verb>Get|Post|Put|Patch|Delete)Mapping\b', source)
    solution = output.get("solution", "")
    targets = {verb.upper() for verb in re.findall(r'\b(?:to|use|with|into)\s+@?(GET|POST|PUT|PATCH|DELETE)\b',
                                                  solution, flags=re.IGNORECASE)}
    targets.update(name.upper() for name in re.findall(r'@(Get|Post|Put|Patch|Delete)Mapping\b',
                                                       solution, flags=re.IGNORECASE))
    if old:
        targets.discard(old.group("verb").upper())
    if old and len(targets) == 1:
        before = old.group("verb").upper()
        after = next(iter(targets)).upper()
        if before != after:
            policy["policy_ids"].append("R1_METHOD_SEMANTICS")
            policy["fix_intents"].append({"policy": "R1_METHOD_SEMANTICS", "action": "REMAP_HTTP_METHOD",
                                          "params": {"from": before, "to": after}})
    return policy


def policy_for_prad_with_model(analysis: dict, source: str) -> dict:
    policy = policy_for_prad(analysis, source)
    if policy["policy_ids"]:
        return policy
    old = re.search(r'@(?P<verb>Get|Post|Put|Patch|Delete)Mapping\b', source)
    solution = analysis["Output"].get("solution", "")
    mentioned = {verb.upper() for verb in re.findall(r'\b(GET|POST|PUT|PATCH|DELETE)\b', solution,
                                                       flags=re.IGNORECASE)}
    mentioned.update(name.upper() for name in re.findall(r'@(Get|Post|Put|Patch|Delete)Mapping\b',
                                                        solution, flags=re.IGNORECASE))
    if not old or not (mentioned - {old.group("verb").upper()}):
        return policy
    prompt = {"Instruction": [
        "You are the RestGuard PRAD Policy Agent. Interpret only the supplied Analysis solution.",
        "Select a target HTTP method only if the solution explicitly asks to remap the current method.",
        "If the solution is conditional, ambiguous, or merely lists options, choose NONE.",
        "Do not invent a method absent from the solution; preserve route, binding, security and response."],
        "Input": {"solution": solution, "current_mapping": old.group("verb").upper()},
        "Output": {"target_http_method": "GET|POST|PUT|PATCH|DELETE|NONE", "reason": "brief evidence"}}
    decision = invoke_model(prompt, PolicyEnvelope).Output.target_http_method
    if decision == "NONE" or decision == old.group("verb").upper():
        return policy
    if decision not in mentioned:
        raise ModelOutputError("Policy selected an HTTP method absent from Analysis solution")
    return {"policy_ids": ["R1_METHOD_SEMANTICS"], "fix_intents": [
        {"policy": "R1_METHOD_SEMANTICS", "action": "REMAP_HTTP_METHOD",
         "params": {"from": old.group("verb").upper(), "to": decision}}]}


def invoke_model(prompt: dict, schema: type[BaseModel], client=None, *,
                 section: str = "public_llm") -> BaseModel:
    global _gateway_prefers_chat
    if client is None:
        key, base, model = load_local_configuration(section=section)
        client = OpenAI(api_key=key, base_url=base, timeout=90.0, max_retries=0)
    else:
        model = MODEL
    payload = json.dumps(prompt, ensure_ascii=False)
    for attempt in range(3):
        if not _gateway_prefers_chat:
            try:
                response = client.responses.parse(model=model, input=[{"role": "user", "content": payload}], text_format=schema)
                parsed = response.output_parsed
                if parsed is None:
                    raise ModelOutputError("Model returned no structured output")
                return schema.model_validate(parsed)
            except (APIStatusError, APITimeoutError) as exc:
                if isinstance(exc, APIStatusError) and exc.status_code == 429:
                    if attempt == 2:
                        raise
                    time.sleep(3 * (2 ** attempt))
                    continue
                if isinstance(exc, APIStatusError) and exc.status_code not in (400, 404, 422, 502, 503, 504):
                    raise
                # The gateway supports Responses for small probes but has rejected
                # structured work requests; use its JSON Chat interface thereafter.
                _gateway_prefers_chat = True
        try:
            completion = client.with_options(timeout=180.0).chat.completions.create(
                model=model, messages=[
                    {"role": "system", "content": "Return a valid JSON object matching this exact schema. No Markdown. Schema: "
                     + json.dumps(schema.model_json_schema(), ensure_ascii=False)},
                    {"role": "user", "content": payload}],
                response_format={"type": "json_object"})
            content = completion.choices[0].message.content
            if not content:
                raise ModelOutputError("Chat completion returned empty output")
            try:
                return schema.model_validate_json(content)
            except Exception as invalid:
                raise ModelOutputError("Chat completion did not match required schema") from invalid
        except (APIStatusError, APIConnectionError, APITimeoutError) as exc:
            if isinstance(exc, APIStatusError) and exc.status_code not in (429, 502, 503, 504):
                raise
            if attempt == 2:
                raise
            time.sleep(3 * (2 ** attempt))


def scan_one(smell_type: str, code: str, client=None) -> dict:
    if not code or not code.strip():
        raise ValueError("code_snippet is required")
    prompt = analysis_prompt(smell_type, code)
    result = invoke_model(prompt, AnalysisEnvelope, client)
    prompt["Output"] = result.Output.model_dump(exclude_none=True)
    return prompt


@app.get("/health")
def health():
    try:
        _, base, model = load_local_configuration()
        return jsonify({"status": "ready", "model": model, "base_url": base, "protocol": "restguard-phase-xii-v1"})
    except ConfigurationError as exc:
        return jsonify({"status": "configuration_error", "error": str(exc)}), 503


@app.post("/scan")
def scan_endpoint():
    data = request.get_json(silent=True) or {}
    try:
        result = scan_one(data.get("smell_type", ""), data.get("code_snippet", ""))
        return jsonify({"status": "completed", "source": "REAL_BACKEND", "analysis": result})
    except ConfigurationError as exc:
        return jsonify({"status": "unavailable", "error": str(exc)}), 503
    except (ValueError, ModelOutputError) as exc:
        return jsonify({"status": "failed", "error": str(exc)}), 422
    except (APIStatusError, APIConnectionError, APITimeoutError):
        return jsonify({"status": "unavailable", "error": "LLM request failed; inspect backend connectivity and credentials"}), 502


@app.post("/refactor")
def refactor_endpoint():
    data = request.get_json(silent=True) or {}
    try:
        smell = data.get("smell_type", "")
        supplied_analysis = data.get("analysis") or {}
        analysis = AnalysisEnvelope.model_validate({"Output": supplied_analysis.get("Output")})
        if analysis.Output.detected != "True":
            raise ValueError("Cannot refactor a negative Analysis result")
        source = data.get("api_method_source", "")
        if not source.strip():
            raise ValueError("api_method_source is required")
        if re.search(r'\b(?:class|interface|enum)\s+[A-Za-z_][A-Za-z_0-9]*\b', source):
            raise ValueError("Refactor input must be one API method, not a Controller class")
        original = {"Output": analysis.Output.model_dump(exclude_none=True)}
        policy = policy_for_prad_with_model(original, source) if smell == "Poor REST API Design" else {"policy_ids": [], "fix_intents": []}
        original["Policy"] = policy
        prompt = refactor_prompt(smell, original, source)
        result = invoke_model(prompt, RefactorEnvelope)
        proposed = result.Output.code_after_refactoring
        if re.search(r'\b(?:class|interface|enum)\s+[A-Za-z_][A-Za-z_0-9]*\b', proposed):
            raise ModelOutputError("Refactor returned a class instead of one API method")
        prompt["Output"] = result.Output.model_dump(by_alias=True)
        return jsonify({"status": "completed", "source": "REAL_BACKEND", "policy": policy,
                        "refactor": prompt, "new_files": []})
    except ConfigurationError as exc:
        return jsonify({"status": "unavailable", "error": str(exc)}), 503
    except (ValueError, ModelOutputError) as exc:
        return jsonify({"status": "failed", "error": str(exc)}), 422
    except (APIStatusError, APIConnectionError, APITimeoutError):
        return jsonify({"status": "unavailable", "error": "LLM request failed; inspect backend connectivity and credentials"}), 502


if __name__ == "__main__":
    load_local_configuration()
    app.run(host="127.0.0.1", port=int(os.environ.get("RESTGUARD_BACKEND_PORT", "5005")), debug=False)
