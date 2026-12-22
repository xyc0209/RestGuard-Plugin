import re
import time
import requests
from flask import Flask, request
import json
from openai import RateLimitError


app = Flask(__name__)
from request_trace import init_trace
init_trace(app, "refactor")

from llm_runtime import generative_config
from model_routes import ModelRouteError, stage_route, check_stage_health, invoke_stage_model
from backend_runtime import invoke_model, RefactorEnvelope, CrudyRefactorEnvelope

def load_knowledge_base(file_path='knowledge_base.json'):
    with open(file_path, 'r') as f:
        return json.load(f)

def generate_refactor_instruction(smell_type, knowledge_base, output_data):
    for record in knowledge_base:
        for key, details in record.items():
            if smell_type.lower() == key.lower():
                description = details["description"]
                instruction = {
                    "Instruction": [
                        "You are a software refactoring expert for REST APIs in Java Spring (Spring Boot/Spring Cloud).",
                        "Microservice bad smells refer to poor practices or techniques introduced during the design and development of microservices.",
                        description,
                        f"A code snippet exhibits the {smell_type}  smell if it satisfies at least one of the following rules:",
                        {rule: char for i, (rule, char) in enumerate(details["characteristics"].items())},
                        "Please only use the provided Analysis to decide what to change. Do not re-judge whether this smell exists.",
                        "Refactor with minimal necessary changes to eliminate the smell while preserving behavior and security logic.",
                        "Return only the final JSON object.",
                        "The JSON object must have this schema: { \"Output\": { \"Code after refactoring\": \"<ONE_COMPLETE_API_METHOD_WITH_ANNOTATIONS>\" } }",
                        "The input is exactly one Controller API method. Output exactly one Java API method with its annotations; do not output a Controller, class, package, imports, DTO, helper method, or Markdown.",
                        "Input.context contains read-only source for directly related project classes. Use it to preserve actual DTO, enum and service contracts; never output or edit those classes.",
                        "If the original method declares a project-defined return type whose class source is present in Input.context, use that class as the authority: every return branch must produce a value assignable to the unchanged return type, using only factory methods and enum constants that actually exist in Input.context.",
                        "If that custom return type is a response DTO such as ResponseDTO, keep error and not-found branches as DTO returns (for example ResponseDTO.failure with an existing ResponseStatusEnum constant), not null or a new framework exception. If HTTP-status guidance conflicts, preserve the DTO return contract and let re-analysis report any remaining status issue.",
                        "Keep the original Java method name, modifiers, return type, parameter names/types, and throws clause exactly; changing them can break callers. Only change mapping and binding annotations when Policy permits it.",
                        "Before output, compare the method-level URI placeholders with the effective @PathVariable names (annotation value/name, or Java parameter name). They must match exactly in both directions. If the route adds {id}, bind an existing id parameter with @PathVariable; if the only input is @RequestBody User and no scalar id parameter exists, choose a route without {id}. Never add/remove Java parameters. If a route removes a placeholder, do not leave an orphan @PathVariable.",
                        "If Policy authorizes REMAP_HTTP_METHOD, use its target HTTP method in the mapping annotation even when the URI changes. A state-changing GET operation must not remain @GetMapping after a POST remap. Keep its Java method signature and response contract.",
                        "If the Analysis suggests splitting the endpoint or adding a class, implement only the smallest compile-safe in-place change explicitly authorized by Output.fix_intents. Preserve the route, parameter names/types, return type and body unless an explicit Policy intent authorizes each change.",
                        "Do not output anything else. No explanations, no comments, no metadata.",
                        "If \"detected\" is \"False\", keep the \"Code after refactoring\" unchanged, identical to \"Code before refactoring\"."
                    ],
                    "Input": {
                        "analysis": output_data["Output"],
                        "context": output_data.get("context", {}),
                        "sources": [
                            {
                                "Code before refactoring": (output_data['Input'][0] if isinstance(output_data['Input'], list) else output_data['Input'])['Code before refactoring']
                            }
                        ]
                    }
                }
                if smell_type == "CRUDY Interface":
                    instruction["Instruction"] = [item for item in instruction["Instruction"] if not
                        (isinstance(item, str) and ("ONE_COMPLETE_API_METHOD" in item or
                         "Output exactly one Java API method" in item or
                         "never output or edit those classes" in item or
                         "If the Analysis suggests splitting" in item))]
                    instruction["Instruction"].extend([
                        'Return {"Output":{"Code after refactoring":"<one complete target API method>","Project file changes":[{"class_name":"<existing Service method context key>","code_after":"<complete replacement Service method only>"}],"New classes":[{"class_name":"<new class FQN>","code_after":"<complete Java file>"}]}}. Use empty arrays when none are needed.',
                        "Only the marked target API may change in its Controller. Project file changes may modify only reached Service implementation methods present in Input.context, using the exact context key as class_name. Never return a whole Service class, its interface, or inherited parent code; preserve each method's signature and unrelated members.",
                        "Place each newly needed class in New classes as a complete Java file with its package and public class matching class_name. The target API method may reference it by simple or fully qualified name; never append a class declaration to the API method.",
                        "Use only the called Service method source in Input.context to decide whether a cross-layer change is necessary. If it is, return that complete replacement method only; keep it compile-safe. Never make a mechanical CRUD rename without an Analysis and Policy reason.",
                        "On later iterations Input.context contains the latest candidate Service method snippets, not the original versions. Base all edits on that current context."
                    ])
                    instruction["Instruction"].append(
                        "For every Project file change, preserve the exact existing Service method declaration, including modifiers, return type, name, parameter types/names, and throws clause. The replacement is one method body plus its unchanged declaration; it cannot add class imports. Use existing types or fully qualified names. Keep the Controller API's original return contract: if a Service method returns int or another primitive, wrap its result using the Controller's existing response factory rather than changing the Service return type.")
                    instruction["Instruction"].append(
                        "Preserve every Controller error response branch and its status enum. In particular, do not turn an original ResponseDTO.failure(...) outcome into ResponseDTO.success(0), null, or a framework exception when moving validation or defaults to Service. Move only business transformations that keep the same observable response contract.")
                    if output_data.get("controller_only"):
                        instruction["Instruction"].append(
                            "Controller-only scope: modify only the target API method. Project file changes MUST be empty. Do not edit Service interfaces, implementations, inherited parent methods, or create new classes.")
                    instruction["Input"]["controller_only"] = bool(output_data.get("controller_only"))
                    instruction["Input"]["new_class_names"] = output_data.get("new_class_names", [])
                    instruction["smell_type"] = smell_type
                return instruction

def strip_code_fence(text: str) -> str:
    """
    If the text is enclosed in ```json ... ``` or ``` ... ```, extract the content inside;
    otherwise, return it as is.
    """
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else text


def preserve_api_declaration(before: str, proposed: str) -> str:
    """Keep the selected Java API signature stable; only annotations/body may change."""
    declaration = re.compile(r'\b(?:public|protected|private)\s+[^{};]*?\)\s*(?:throws\s+[^{};]+)?\s*(?=\{)', re.S)
    original = declaration.search(before)
    generated = declaration.search(proposed)
    if not original or not generated:
        raise ValueError("Refactor output is missing a complete Java API declaration")
    if re.sub(r'\s+', '', original.group()) == re.sub(r'\s+', '', generated.group()):
        return proposed
    return proposed[:generated.start()] + original.group() + proposed[generated.end():]


def same_method_declaration(before: str, proposed: str) -> bool:
    declaration = re.compile(r'\b(?:public|protected|private)\s+[^{};]*?\)\s*(?:throws\s+[^{};]+)?\s*(?=\{)', re.S)
    old = declaration.search(before)
    new = declaration.search(proposed)
    return bool(old and new and re.sub(r'\s+', '', old.group()) == re.sub(r'\s+', '', new.group()))


def has_write_call(source: str) -> bool:
    source = re.sub(r'/\*.*?\*/|//[^\r\n]*', ' ', source, flags=re.S)
    return bool(re.search(r'\.\s*(?:save(?:Batch|OrUpdate)?|insert\w*|create\w*|update\w*|delete\w*|remove\w*|persist)\s*\(', source, re.I))


class RouteBindingError(ValueError):
    """A generated URI placeholder and its Java parameter binding disagree."""


def path_variable_bindings(method: str) -> list[str]:
    declaration = re.search(r'\b(?:public|protected|private)\s+[^{};]*?\)\s*(?:throws\s+[^{};]+)?\s*(?=\{)', method, re.S)
    if not declaration:
        raise RouteBindingError("URI binding check requires a complete Java method declaration")
    pattern = re.compile(
        r'@(?:org\.springframework\.web\.bind\.annotation\.)?PathVariable\s*'
        r'(?:\((?P<args>[^)]*)\))?\s+(?:final\s+)?[\w.$<>?\[\]]+\s+(?P<parameter>[A-Za-z_]\w*)')
    bindings = []
    for match in pattern.finditer(declaration.group()):
        explicit = re.search(r'"([A-Za-z_]\w*)"', match.group('args') or '')
        bindings.append(explicit.group(1) if explicit else match.group('parameter'))
    return bindings


def align_mapping_with_policy(before: str, proposed: str, fix_intents: list) -> str:
    """Keep model mapping edits within the current Policy Agent's explicit intents."""
    mapping = re.compile(r'@(?P<verb>Get|Post|Put|Patch|Delete)Mapping\s*\((?P<args>[^)]*)\)', re.S)
    old = mapping.search(before)
    new = mapping.search(proposed)
    if not old or not new:
        raise ValueError("Refactor output is missing a supported HTTP mapping")
    old_verb, new_verb = old.group("verb").upper(), new.group("verb").upper()
    def approved_target(item):
        params = item.get("params") or {}
        source, target = params.get("from"), params.get("to")
        if (item.get("action") != "REMAP_HTTP_METHOD" or
                not isinstance(target, str) or target.upper() not in {"GET", "POST", "PUT", "PATCH", "DELETE"} or
                (source is not None and (not isinstance(source, str) or source.upper() != old_verb))):
            return None
        return target.title()
    targets = {target for item in fix_intents if (target := approved_target(item))}
    approved_route = any(item.get("action") == "RENAME_URI" for item in fix_intents)
    # Some Policy outputs omit `from`; the selected method supplies that value.
    # A single authorized target is authoritative even when the model only edits the URI.
    target = next(iter(targets)) if len(targets) == 1 else None
    verb = target if target and new_verb in {old_verb, target.upper()} else old.group("verb")
    if has_write_call(before):
        verb = old.group("verb") if old_verb != "GET" else "Post"
    args = new.group("args") if new.group("args") == old.group("args") or approved_route else old.group("args")
    # preserve_api_declaration keeps the original Java signature. A route change
    # may require a matching Spring binding annotation without changing type/name.
    result = proposed[:new.start()] + f'@{verb}Mapping({args})' + proposed[new.end():]
    placeholders = re.findall(r'\{([A-Za-z_]\w*)(?::[^}]+)?\}', args)
    for name in placeholders:
        if name in path_variable_bindings(result):
            continue
        declaration = re.search(r'\b(?:public|protected|private)\s+[^{};]*?\)\s*(?:throws\s+[^{};]+)?\s*(?=\{)', result, re.S)
        query_pattern = re.compile(r'(?P<annotation>@(?:org\.springframework\.web\.bind\.annotation\.)?RequestParam\s*(?:\([^)]*\))?)\s+(?:final\s+)?[\w.$<>?\[\]]+\s+(?P<parameter>[A-Za-z_]\w*)')
        def matches_placeholder(match):
            explicit = re.search(r'"([A-Za-z_]\w*)"', match.group('annotation'))
            return (explicit.group(1) if explicit else match.group('parameter')) == name
        query_bound = next((match for match in query_pattern.finditer(declaration.group())
                            if matches_placeholder(match)), None)
        if not approved_route or not query_bound:
            raise RouteBindingError(f'URI placeholder {{{name}}} has no matching @PathVariable parameter')
        annotation = query_bound.group('annotation')
        if 'required = false' in annotation or 'required=false' in annotation:
            raise RouteBindingError(f'Optional query parameter {name} cannot become a required URI placeholder')
        replacement = f'@org.springframework.web.bind.annotation.PathVariable("{name}")'
        start = declaration.start() + query_bound.start('annotation')
        end = declaration.start() + query_bound.end('annotation')
        result = result[:start] + replacement + result[end:]
    bindings = path_variable_bindings(result)
    if len(placeholders) != len(set(placeholders)) or len(bindings) != len(set(bindings)) or set(placeholders) != set(bindings):
        raise RouteBindingError(f'URI placeholders {sorted(set(placeholders))} do not match @PathVariable bindings {sorted(set(bindings))}')
    return result


def get_model_response(req_type, prompt):
    response = query(req_type, json.dumps(prompt))
    answer = strip_code_fence(response).strip()
    answer_data = json.loads(answer)
    prompt["Output"] = answer_data
    return prompt

def query(req_type, prompt):
    if req_type not in {"detect", "refactor_detect"}:
        raise ValueError("Unsupported Refactor request type")
    instructions = json.loads(prompt)
    crudy = instructions.get("smell_type") == "CRUDY Interface"
    def call_model(schema):
        return invoke_stage_model("refactor", instructions, schema, invoke_model)
    result = call_model(CrudyRefactorEnvelope if crudy else RefactorEnvelope)
    if re.search(r'\b(?:class|interface|enum)\s+\w+', result.Output.code_after_refactoring):
        instructions["Instruction"].append("Your previous answer contained a Java class. Correct it: output ONLY the original single API method and its mapping annotation; no class or imports.")
        result = call_model(CrudyRefactorEnvelope if crudy else RefactorEnvelope)
    if re.search(r'\b(?:class|interface|enum)\s+\w+', result.Output.code_after_refactoring):
        raise ValueError("Model returned a class instead of one API method")
    if crudy and instructions["Input"].get("controller_only") and result.Output.project_file_changes:
        instructions["Instruction"].append(
            "Your previous proposal edited Service code. Correct it: Project file changes must be []; change only the target Controller API method.")
        result = call_model(CrudyRefactorEnvelope)
        if re.search(r'\b(?:class|interface|enum)\s+\w+', result.Output.code_after_refactoring):
            raise ValueError("Model returned a class instead of one API method")
    if crudy and result.Output.project_file_changes:
        context = instructions["Input"]["context"]
        def changed_service_declarations():
            return [change.class_name for change in result.Output.project_file_changes
                    if change.class_name in context and not same_method_declaration(
                        context[change.class_name], change.code_after)]
        mismatched = changed_service_declarations()
        if mismatched:
            instructions["Instruction"].append(
                "Your previous Project file changes changed Service method declarations. Regenerate the complete proposal: every Service method must keep its exact original declaration and return type. Put domain checks/defaulting in the Service body, and keep the Controller's existing response DTO factory for the Service's original return value. A method replacement cannot add imports.")
            result = call_model(CrudyRefactorEnvelope)
            if changed_service_declarations():
                raise ValueError("CRUDY Service method signature changed")
    original = instructions["Input"]["sources"][0]["Code before refactoring"]
    if crudy:
        original_failures = len(re.findall(r'\bResponseDTO\s*\.\s*failure\s*\(', original))
        generated_failures = len(re.findall(r'\bResponseDTO\s*\.\s*failure\s*\(',
                                            result.Output.code_after_refactoring))
        if generated_failures < original_failures:
            instructions["Instruction"].append(
                "Your previous Controller proposal removed an original ResponseDTO.failure(...) branch. Regenerate the complete proposal and retain every original error response branch and status. You may move defaulting to Service while keeping Controller validation and response handling.")
            result = call_model(CrudyRefactorEnvelope)
            if len(re.findall(r'\bResponseDTO\s*\.\s*failure\s*\(',
                              result.Output.code_after_refactoring)) < original_failures:
                raise ValueError("CRUDY proposal removed a Controller error response branch")
            if result.Output.project_file_changes and any(
                    change.class_name in instructions["Input"]["context"] and
                    not same_method_declaration(instructions["Input"]["context"][change.class_name],
                                                change.code_after)
                    for change in result.Output.project_file_changes):
                raise ValueError("CRUDY Service method signature changed")
    output = instructions["Input"]["analysis"]
    def align_proposal(candidate):
        return align_mapping_with_policy(original,
            preserve_api_declaration(original, candidate), output.get("fix_intents") or [])
    for attempt in range(3):
        try:
            result.Output.code_after_refactoring = align_proposal(result.Output.code_after_refactoring)
            break
        except RouteBindingError as exc:
            if attempt == 2:
                raise
            instructions["Instruction"].append(
                f"Your previous proposal failed URI/parameter validation: {exc}. Regenerate the complete proposal. Every URI placeholder must have exactly one matching @PathVariable binding, and no @PathVariable may lack a URI placeholder. Convert an existing @RequestParam if appropriate; for @RequestBody-only input, use a route without an unbindable placeholder. Preserve Java parameter and Service method signatures.")
            result = call_model(CrudyRefactorEnvelope if crudy else RefactorEnvelope)
    if crudy:
        context = instructions["Input"]["context"]
        if re.search(r'\b(?:class|interface|enum)\s+\w+', result.Output.code_after_refactoring):
            raise ValueError("Model returned a class instead of one API method")
        if len(re.findall(r'\bResponseDTO\s*\.\s*failure\s*\(',
                          result.Output.code_after_refactoring)) < len(re.findall(
                              r'\bResponseDTO\s*\.\s*failure\s*\(', original)):
            raise ValueError("CRUDY proposal removed a Controller error response branch")
        if any(change.class_name in context and
               not same_method_declaration(context[change.class_name], change.code_after)
               for change in result.Output.project_file_changes):
            raise ValueError("CRUDY Service method signature changed")
        api_only = instructions["Input"].get("controller_only") and not context
        controller_names = [name for name, source in context.items() if original in source and
                            (name.rsplit(".", 1)[-1].endswith("Controller") or "@RestController" in source)]
        if not api_only and len(controller_names) != 1:
            raise ValueError("Target API is not uniquely located in Controller context")
        names = [change.class_name for change in result.Output.project_file_changes]
        if len(names) != len(set(names)) or any(name not in context or (controller_names and name == controller_names[0])
                                                 for name in names):
            raise ValueError("CRUDY project changes must target distinct related context classes")
        if result.Output.project_file_changes and not any(item.get("policy") == "R14_LOGIC_PLACEMENT"
                for item in output.get("fix_intents") or []):
            raise ValueError("CRUDY Service edits require R14 Policy authorization")
        if instructions["Input"].get("controller_only") and result.Output.project_file_changes:
            raise ValueError("Interface-defined Service method permits Controller-only refactoring")
        new_names = [item.class_name for item in result.Output.new_classes]
        if api_only and new_names:
            raise ValueError("API-only refactoring cannot create project classes")
        previous_new = set(instructions["Input"].get("new_class_names") or [])
        if len(new_names) != len(set(new_names)) or any(name in context and name not in previous_new
                for name in new_names):
            raise ValueError("New classes must be distinct from original context classes")
    return result.Output.model_dump_json(by_alias=True)


@app.route('/refactor', methods=['POST'])
def refactor_code():
    data = request.get_json(silent=True) or {}
    smell_type = data.pop("smell_type", None)
    if not smell_type or not data.get("Input") or not data.get("Output"):
        return {"error": "smell_type, Input and Output are required"}, 400
    refactor_prompt = generate_refactor_instruction(smell_type, load_knowledge_base(), data)
    if refactor_prompt is None:
        return {"error": "Unsupported smell type"}, 422
    try:
        answer_data = get_model_response("refactor_detect", refactor_prompt)
    except ModelRouteError as exc:
        return {"error": str(exc), "code": "MODEL_ROUTE_ERROR"}, 502
    except RateLimitError:
        return {"error": "LLM gateway is temporarily rate limited; retry Generate Refactoring later",
                "code": "LLM_RATE_LIMITED"}, 503
    except ValueError as exc:
        return {"error": str(exc), "code": "INVALID_REFACTOR_PROPOSAL"}, 422
    return answer_data


@app.get('/health')
def health():
    try:
        route = stage_route("refactor")
        check_stage_health("refactor", route)
    except ModelRouteError as exc:
        return {"status": "unavailable", "error": str(exc)}, 503
    base = route.url or generative_config()[1]
    return {"status": "ready", "service": "refactor", "provider": route.provider,
            "model": route.model, "base_url": base}


if __name__ == '__main__':
    app.run(host="127.0.0.1", port=5008)
