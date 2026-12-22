import openai
from fastmcp import Client
from flask import Flask, request
import re
import jsonlines
import json
from openai import OpenAI


from pydantic import BaseModel

# Create a Flask application instance
app = Flask(__name__)
from request_trace import init_trace
init_trace(app, "policy")

# Initialize OpenAI client
from llm_runtime import StructuredClient, embedding_client, generative_config
client = StructuredClient()

mcp_api_url = "http://localhost:8086/mcp"

# Create a FastMCP client instance
client_mcp = Client(mcp_api_url)
print('client_mcp initialized')

# Create a tool function to get versions and register it
async def get_versions_from_file(file_path) -> list:
    """Call the MCP tool to retrieve version numbers"""
    try:
        async with client_mcp:  # Use client context manager
            print('Calling client_mcp.call_tool to get versions')
            # Asynchronously call the MCP tool
            response = await client_mcp.call_tool("extract_versions_from_file", {"filepath": file_path})
            print('Versions fetched:', response)
            return response
    except Exception as e:
        print(f"Error calling MCP API: {e}")
        return []


def generate_openai_embedding(text):
    client, model = embedding_client()
    return client.embeddings.create(input=text, model=model).data[0].embedding


def _without_java_comments(source):
    """Mask comments while preserving strings and line positions for annotation matching."""
    result = list(source)
    index = 0
    length = len(source)
    while index < length:
        if source.startswith('"""', index):
            index += 3
            while index < length and not source.startswith('"""', index):
                index += 2 if source[index] == '\\' else 1
            index = min(index + 3, length)
        elif source[index] in ('"', "'"):
            quote = source[index]
            index += 1
            while index < length:
                if source[index] == '\\':
                    index += 2
                elif source[index] == quote:
                    index += 1
                    break
                else:
                    index += 1
        elif source.startswith('//', index):
            while index < length and source[index] not in '\r\n':
                result[index] = ' '
                index += 1
        elif source.startswith('/*', index):
            end = source.find('*/', index + 2)
            stop = length if end < 0 else end + 2
            while index < stop:
                if source[index] not in '\r\n':
                    result[index] = ' '
                index += 1
        else:
            index += 1
    return ''.join(result)


def extract_http_method_and_url(input_code):
    """
    Extract the HTTP request method (e.g., GET, POST, PUT, DELETE, PATCH) and corresponding URL from @Mapping annotations.
    For @RequestMapping, extract the method parameter.
    """
    input_code = _without_java_comments(input_code)
    mapping_patterns = {
        'GET': r'@GetMapping\(\s*(?:value\s*=\s*)?\"([^\"]+)\"\s*\)',  # Handle GET requests
        'POST': r'@PostMapping\(\s*(?:value\s*=\s*)?\"([^\"]+)\"\s*\)',  # Handle POST requests
        'PUT': r'@PutMapping\(\s*(?:value\s*=\s*)?\"([^\"]+)\"\s*\)',  # Handle PUT requests
        'DELETE': r'@DeleteMapping\(\s*(?:value\s*=\s*)?\"([^\"]+)\"\s*\)',  # Handle DELETE requests
        'PATCH': r'@PatchMapping\(\s*(?:value\s*=\s*)?\"([^\"]+)\"\s*\)',  # Handle PATCH requests
        'REQUEST': r'@RequestMapping\(\s*(?:.*value\s*=\s*\"([^\"]+)\".*method\s*=\s*RequestMethod\.(\w+)|.*method\s*=\s*RequestMethod\.(\w+)\s*,\s*value\s*=\s*\"([^\"]+)\")\)'  # Handle @RequestMapping annotation
    }

    for method, pattern in mapping_patterns.items():
        match = re.search(pattern, input_code)
        if match:
            if method == "REQUEST":
                # For @RequestMapping, return method and value
                if match.group(2):  # This group matches the method parameter
                    return match.group(2), match.group(1)  # Return method and value
                else:  # If method and value order differs
                    print("---------")
                    return match.group(3), match.group(4)  # Return method and value
            else:
                return method, match.group(1)  # Return HTTP method and URL

    return None, None  # Return None if no HTTP request method matches


def extract_method_and_url_from_json(data):
    """
    Extract the 'Code before refactoring' field from input JSON data,
    and use `extract_http_method_and_url` to extract the HTTP method and URL.
    """
    try:
        # Extract code from 'Code before refactoring'
        code_before_refactoring = (data.get("Input", [{}])[0] if isinstance(data.get("Input"), list) else data.get("Input", {})).get("Code before refactoring", "")

        # Extract HTTP method and URL
        methods, urls = extract_http_method_and_url(code_before_refactoring)

        return methods, urls

    except json.JSONDecodeError as e:
        # If a decoding error occurs, print the error message and location
        print(f"Error: {e}")
        print(f"Error location: Line {e.lineno}, Column {e.colno}")
        return None, None


def record_exists(index, record_id):
    try:
        # Attempt to fetch the record from the index
        response = index.fetch([record_id])
        return bool(response['vectors'])  # If vectors exist, the record already exists
    except Exception as e:
        print(f"Error checking record existence: {e}")
        return False


# Convert each record's policy and action to an OpenAI embedding vector and insert into Pinecone
def upsert_records_to_pinecone(index, records):
    vectors = []
    for record in records:
        # Check if the record already exists
        if not record_exists(index, record["_id"]):
            # Combine policy and action into a string and generate an embedding vector
            combined_text = f"{record['action']}"
            vector = generate_openai_embedding(combined_text)  # Generate embedding using OpenAI
            vectors.append((
                record["_id"],  # Use the record ID
                vector,         # The vector
                {"policy": record["policy"], "action": record["action"]}  # Store policy and action in metadata
            ))
        else:
            print(f"Record with ID {record['_id']} already exists. Skipping insertion.")

    # Batch insert vectors
    if vectors:
        index.upsert(vectors)
        print("Records inserted.")
    else:
        print("No new records to insert.")

def generate_fix_intent(policy, old_method=None, new_method=None, url=None):
    if policy == "R1_METHOD_SEMANTICS":
        return {
            "policy": "R1_METHOD_SEMANTICS",
            "action": "REMAP_HTTP_METHOD",
            "params": {
                "from": old_method,
                "to": new_method,
                "old_endpoint": url
            }
        }
    elif policy == "R2_RESOURCE_URI_MODELING":
        return {
            "policy": "R2_RESOURCE_URI_MODELING",
            "action": "RENAME_URI",
            "params": {
                "from": url
            }
        }


def extract_method_from_step(query_text):
    # Handle the "convert ... to ..." pattern
    match_convert = re.search(r'convert\s+(\w+)\s+to\s+(\w+)\s', query_text.lower(), re.IGNORECASE)
    if match_convert:
        return match_convert.group(2)  # Extract the target method after "to"

    # Handle the "Replace xxx with xxx method" pattern
    match_replace = re.search(r'replace\s+(\w+)\s+with\s+(\w+)\s+method', query_text.lower(), re.IGNORECASE)
    if match_replace:
        return match_replace.group(2)  # Extract the method after "with"

    # Handle the "Use xxx method instead of xxx" pattern
    match_use = re.search(r'use\s+(\w+)\s+method\s+instead\s+of\s+(\w+)', query_text.lower(), re.IGNORECASE)
    if match_use:
        return match_use.group(1)  # Extract the preferred method before "instead of"

    # If no pattern matches, return the original text
    return query_text

records = [
    {"_id": "GET_1", "policy": "R1_METHOD_SEMANTICS", "action": "retrieve"},
    {"_id": "GET_2", "policy": "R1_METHOD_SEMANTICS", "action": "fetch"},
    {"_id": "GET_3", "policy": "R1_METHOD_SEMANTICS", "action": "list"},
    {"_id": "GET_4", "policy": "R1_METHOD_SEMANTICS", "action": "query"},
    {"_id": "GET_5", "policy": "R1_METHOD_SEMANTICS", "action": "get"},
    {"_id": "GET_6", "policy": "R1_METHOD_SEMANTICS", "action": "retrieve resource"},
    {"_id": "GET_7", "policy": "R1_METHOD_SEMANTICS", "action": "find"},
    {"_id": "GET_8", "policy": "R1_METHOD_SEMANTICS", "action": "search"},
    {"_id": "GET_9", "policy": "R1_METHOD_SEMANTICS", "action": "read"},
    {"_id": "GET_10", "policy": "R1_METHOD_SEMANTICS", "action": "view"},
    {"_id": "GET_11", "policy": "R1_METHOD_SEMANTICS", "action": "access"},
    {"_id": "POST_1", "policy": "R1_METHOD_SEMANTICS", "action": "create"},
    {"_id": "POST_2", "policy": "R1_METHOD_SEMANTICS", "action": "submit"},
    {"_id": "POST_3", "policy": "R1_METHOD_SEMANTICS", "action": "send"},
    {"_id": "POST_4", "policy": "R1_METHOD_SEMANTICS", "action": "new"},
    {"_id": "POST_5", "policy": "R1_METHOD_SEMANTICS", "action": "post"},
    {"_id": "POST_6", "policy": "R1_METHOD_SEMANTICS", "action": "insert"},
    {"_id": "POST_7", "policy": "R1_METHOD_SEMANTICS", "action": "add"},
    {"_id": "POST_8", "policy": "R1_METHOD_SEMANTICS", "action": "create resource"},
    {"_id": "PUT_1", "policy": "R1_METHOD_SEMANTICS", "action": "replace"},
    {"_id": "PUT_2", "policy": "R1_METHOD_SEMANTICS", "action": "update"},
    {"_id": "PUT_3", "policy": "R1_METHOD_SEMANTICS", "action": "full update"},
    {"_id": "PUT_4", "policy": "R1_METHOD_SEMANTICS", "action": "put"},
    {"_id": "PUT_5", "policy": "R1_METHOD_SEMANTICS", "action": "replace resource"},
    {"_id": "PUT_6", "policy": "R1_METHOD_SEMANTICS", "action": "modify"},
    {"_id": "PUT_7", "policy": "R1_METHOD_SEMANTICS", "action": "update resource completely"},
    {"_id": "PUT_8", "policy": "R1_METHOD_SEMANTICS", "action": "overhaul"},
    {"_id": "PATCH_1", "policy": "R1_METHOD_SEMANTICS", "action": "partial update"},
    {"_id": "PATCH_2", "policy": "R1_METHOD_SEMANTICS", "action": "modify"},
    {"_id": "PATCH_3", "policy": "R1_METHOD_SEMANTICS", "action": "patch"},
    {"_id": "PATCH_4", "policy": "R1_METHOD_SEMANTICS", "action": "update partially"},
    {"_id": "PATCH_5", "policy": "R1_METHOD_SEMANTICS", "action": "alter"},
    {"_id": "PATCH_6", "policy": "R1_METHOD_SEMANTICS", "action": "change part of"},
    {"_id": "PATCH_7", "policy": "R1_METHOD_SEMANTICS", "action": "amend"},
    {"_id": "PATCH_8", "policy": "R1_METHOD_SEMANTICS", "action": "adjust"},
    {"_id": "DELETE_1", "policy": "R1_METHOD_SEMANTICS", "action": "remove"},
    {"_id": "DELETE_2", "policy": "R1_METHOD_SEMANTICS", "action": "delete"},
    {"_id": "DELETE_3", "policy": "R1_METHOD_SEMANTICS", "action": "purge"},
    {"_id": "DELETE_4", "policy": "R1_METHOD_SEMANTICS", "action": "destroy"},
    {"_id": "DELETE_5", "policy": "R1_METHOD_SEMANTICS", "action": "erase"},
    {"_id": "DELETE_6", "policy": "R1_METHOD_SEMANTICS", "action": "discard"},
    {"_id": "DELETE_7", "policy": "R1_METHOD_SEMANTICS", "action": "remove resource"},
    {"_id": "DELETE_8", "policy": "R1_METHOD_SEMANTICS", "action": "clear"},
    {"_id": "DELETE_9", "policy": "R1_METHOD_SEMANTICS", "action": "wipe out"}
]


def extract_steps_from_solution(solution_text):
    """
    Extract each step from the step descriptions in the 'solution' field
    and return an array of steps.
    If the text does not contain keywords like 'step' or 'steps',
    call the OpenAI ChatGPT API to let the model split the steps.
    """
    steps = split_steps_using_openai(solution_text)
    print('--------STEPS-----')
    print(steps)
    return steps


class SolutionFormat(BaseModel):
    steps: list[str]

def split_steps_using_openai(solution_text):
    """
    Call the OpenAI ChatGPT API to split the given solution_text into multiple steps.
    """
    prompt = f"Please split the following refactoring solution into individual steps. Return the steps as an array of strings.\n\n{solution_text}"

    try:
        response = client.responses.parse(
            model=generative_config()[2],
            input=[
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            text_format=SolutionFormat,
        )
        steps = response.output_parsed.steps
        return steps
    except Exception as e:
        print(f"Error calling OpenAI API: {e}")
        return []


def process_solution_steps(output_data, json_data, result):
    """
    Process the 'solution' field in `json_data`, extract HTTP methods and URLs,
    and fill the template based on matched policies to generate fix_intent.
    """
    try:
        # Extract HTTP methods and URLs from 'Code before refactoring'
        old_method, url = extract_method_and_url_from_json(json_data)

        # Print the query result and fill templates according to matched policies
        for hit in result['matches']:
            matched_policy = hit['metadata'].get('policy', 'Unknown')  # Get the matched policy
            print(f"Matched Policy: {matched_policy}")  # Print the matched policy
            new_method = hit['id']  # Get the matched HTTP method

            # Fill template according to the matched policy
            fix_intent = generate_fix_intent(matched_policy, old_method, new_method, url)
            output_data['fix_intents'].append(fix_intent)  # Add fix_intent to fix_intents

            # Ensure the matched policy is added to policy_ids
            if matched_policy not in output_data['policy_ids']:
                output_data['policy_ids'].append(matched_policy)
    except Exception as e:
        print(f"Error processing solution steps: {e}")


def process_R1_METHOD_SEMANTICS(json_data, new_method):
    """
    Process the 'solution' field in `json_data`, extract HTTP methods and URLs,
    and fill the template based on the R1 policy to generate fix_intent.
    """
    try:
        # Extract HTTP methods and URLs from 'Code before refactoring'
        old_method, url = extract_method_and_url_from_json(json_data)
        source = (json_data.get("Input", [{}])[0] if isinstance(json_data.get("Input"), list)
                  else json_data.get("Input", {})).get("Code before refactoring", "")
        source = _without_java_comments(source)
        if re.search(
                r'\.\s*(?:save(?:Batch|OrUpdate)?|insert\w*|create\w*|update\w*|delete\w*|remove\w*|persist)\s*\(',
                source, re.I):
            new_method = old_method if old_method and old_method != "GET" else "POST"

        matched_policy = 'R1_METHOD_SEMANTICS'
        # Fill template according to the R1 policy
        fix_intent = generate_fix_intent(matched_policy, old_method, new_method, url)
        json_data['Output']['fix_intents'].append(fix_intent)  # Add fix_intent to fix_intents

        # Ensure R1 policy_id is added to json_data
        if matched_policy not in json_data['Output']['policy_ids']:
            json_data['Output']['policy_ids'].append(matched_policy)
    except Exception as e:
        print(f"Error processing solution steps: {e}")

def process_R2_RESOURCE_URI_MODELING(json_data, matched_policy):
    """
    Process the 'solution' field in `json_data`, extract HTTP methods and URLs,
    and fill the template based on the matched policy to generate fix_intent.
    """
    try:
        # Extract HTTP methods and URLs from 'Code before refactoring'
        old_method, url = extract_method_and_url_from_json(json_data)

        # Fill the template according to the matched policy
        fix_intent = generate_fix_intent(policy='R2_RESOURCE_URI_MODELING', url=url)

        # Ensure policy_ids is updated when a matching policy is found
        if matched_policy not in json_data["Output"]['policy_ids']:
            json_data["Output"]['policy_ids'].append(matched_policy)
            json_data["Output"]['fix_intents'].append(fix_intent)  # Add fix_intent to fix_intents
    except Exception as e:
        print(f"Error processing solution steps: {e}")


def is_step_about_r3_status_code(step):
    """
    Determine whether the current step involves status codes,
    and if so, further check if it corresponds to R3-related status code fixes.
    """
    # Regex to match status codes (e.g., 200, 404, 500)
    error_codes_pattern = r"\b\d{3}\b"  # Match three-digit error codes
    matches = re.findall(error_codes_pattern, step)
    if matches:
        # If status codes are found, further call OpenAI to determine if this is an R3-related fix step
        return True
    return False


class StatusCodeFormat(BaseModel):
    errors: str


def extract_status_code_mapping(step):
    """
    If the step is R3-related, call the OpenAI API to obtain the status code mapping and return it.
    """
    prompt = f"""
    Please analyze the following refactoring step and determine if it involves status codes and error payload mapping. 
    If it does, return the status code mapping in the following JSON format:
    {{
        "errors": {{
            <DYNAMIC_ERROR_TYPE>: <ERROR_CODE>,
            ...
        }}
    }}

    Each error type in the "errors" object should correspond to a specific error condition or classification, and the error code should be the associated HTTP status code. For example, common error types could include "client_errors", "server_errors", "validation_errors", etc., but you should determine the appropriate types based on the step and the context provided.
    **ONLY return the JSON object** without any additional explanation or text. Ensure the JSON is properly formatted.

    Step: {step}
    """

    try:
        response = client.responses.parse(
            model=generative_config()[2],
            input=[{
                "role": "user",
                "content": prompt
            }],
            text_format=StatusCodeFormat,
        )
        event = response.output_parsed
        # Check if event.errors is a valid dictionary string
        errors_value = event.errors

        # If errors_value does not contain "{" or "}", it is not a valid dictionary format; return None
        if not ("{" in errors_value and "}" in errors_value):
            print("Error: 'errors' is not in valid dictionary format.")
            return None
        status_code_mapping = json.loads(event.model_dump_json())
        # result = response.choices[0].message.content.strip()
        # Parse OpenAI's response to ensure it is valid JSON
        print('r3-result')
        print(status_code_mapping)
        return status_code_mapping
    except Exception as e:
        print(f"Error calling OpenAI API: {e}")
        return None

def process_r3_status_code(json_data, step):
    """
    Process steps related to R3 status code fixes,
    generate fix_intent, and add it to the output data.
    """
    try:
        if is_step_about_r3_status_code(step):
            status_mapping = extract_status_code_mapping(step)
            if status_mapping:
                fix_intent = {
                    "policy": "R3_STATUS_CODE",
                    "action": "SET_STATUS_MAPPING",
                    "params": status_mapping
                }

                # Add fix_intent to output_data
                json_data["Output"]['fix_intents'].append(fix_intent)

                # Ensure R3 policy_id is recorded in output_data
                if "R3_STATUS_CODE" not in json_data["Output"]['policy_ids']:
                    json_data["Output"]['policy_ids'].append("R3_STATUS_CODE")

    except Exception as e:
        print(f"Error processing R3 status code step: {e}")


class VersionFormat(BaseModel):
    versioning_consistency: bool


def is_step_about_versioning(step_description):
    """
    Use the OpenAI API to determine whether the step involves versioning consistency.
    """
    prompt = f"Does the following step relate to API versioning consistency?\nStep: {step_description}\nAnswer True or False."

    response = client.responses.parse(
        model=generative_config()[2],
        input=[{
            "role": "user",
            "content": prompt
        }],
        text_format=VersionFormat,
    )
    event = response.output_parsed
    versioning_consistency = event.versioning_consistency
    return versioning_consistency == True


def call_mcp_for_versions(file_path):
    """
    Call the MCP tool to retrieve all version numbers.
    :param file_path: Path to the Java file, used to obtain version numbers
    :return: Returns a list of all version numbers
    """
    # Call the tool
    versions = get_versions_from_file(file_path)
    return versions

async def process_r4_versioning(output_data, json_data, step, filePath):
    """
    Process steps related to R4 version consistency,
    generate fix_intent, and add it to the output data.
    """
    try:
        # if is_step_about_versioning(step):
        old_method, url = extract_method_and_url_from_json(json_data)

        # Use regex to extract the version number (if present)
        version_match = re.search(r"/v(\d+(\.\d+)*)", url)  # Allow multiple sub-versions
        print('version_match')
        print(version_match)
        if version_match:
            current_version = version_match.group(1)
            print(current_version)
            # Call MCP tool to get all version numbers (async call)
            available_versions_result = await get_versions_from_file(filePath)

            # Process CallToolResult type, extract version content
            initial_versions = eval(available_versions_result.content[0].text)  # Convert returned string to list
            # Remove '/v' from each version string
            available_versions = [version.replace('/', '') for version in initial_versions]
            print('----------available_versions---------')
            print(available_versions)
            # If only one version exists and matches the current version, no fix is needed
            if len(available_versions) == 1 and available_versions[0] == f"v{current_version}":
                print("No version conflict. No fix needed.")
                return  # Skip fixing

            # If versions do not match, apply fix
            else:
                # Get the minimum version
                min_version = get_min_version(available_versions)  # Retrieve the minimum version
                if current_version != min_version:
                    fix_intent = {
                        "policy": "R4_VERSIONING",
                        "action": "ENFORCE_VERSION_PREFIX",
                        "params": {
                            "version_prefix": f"/{min_version}"  # Use the minimum version
                        }
                    }

                    # Add fix_intent to output_data
                    output_data['fix_intents'].append(fix_intent)

                    # Ensure R4 policy_id is recorded in output_data
                    if "R4_VERSIONING" not in output_data['policy_ids']:
                        output_data['policy_ids'].append("R4_VERSIONING")

    except Exception as e:
        print(f"Error processing R4 versioning step: {e}")


class Business_Logic_Format(BaseModel):
    has_other_business_logic_in_controller_layer: bool
    has_other_business_logic_in_service_layer: bool




# 处理 R14 业务逻辑落点相关的描述
def judge_logic(prompt):
    try:
        response = client.responses.parse(
            model=generative_config()[2],
            input=[{"role": "user", "content": prompt}],
            text_format=Business_Logic_Format,
        )
        business_logic = response.output_parsed
        return business_logic
    except Exception as e:
        print(f"Error in judge_logic: {e}")
        return ""

def extract_target_service(answer):
    """
    Extract the target service from the answer returned by judge_logic.
    """
    try:
        return answer.split(",")[1].strip()  # Assume the answer is returned in the format 'yes, targetService'
    except Exception as e:
        print(f"Error extracting target service: {e}")
        return ""


def process_r14_business_logic_placement(json_data):
    """
    Process the description related to R14 business logic placement,
    generate fix_intent, and add it to the output data.
    """
    try:
        code_before_refactoring = (json_data["Input"][0] if isinstance(json_data["Input"], list) else json_data["Input"])["Code before refactoring"]
        prompt = f"""
                    Please analyze the following code based on the following criteria:

                    1. In the controller method, besides calling the service layer methods, check if there is any business logic other than checking for null or empty values.
                    If such business logic exists, set "has_other_business_logic_in_controller_layer" to true.
                    If there is no such business logic, set it to false.

                    2. In the service layer method that is called in the controller, besides calling the repository or DAO layer methods, check if there is any business logic other than checking for null or empty values.
                    If such business logic exists, set "has_other_business_logic_in_service_layer" to True.
                    If there is no such business logic, set it to False.
                    If there is no Service implementation class, set "has_other_business_logic_in_service_layer" to False.

                    Please respond with a JSON object in the following format:

                    {{
                    "has_other_business_logic_in_controller_layer": True or False,
                    "has_other_business_logic_in_service_layer": True or False
                    }}

                    Target API: {code_before_refactoring}
                    Related Controller and Service source: {json.dumps(json_data.get('context', {}), ensure_ascii=False)}
                    """
        business_logic = judge_logic(prompt)

        print('---------ANSWER---------')
        fix_intent = {
            "policy": "R14_LOGIC_PLACEMENT",
            "action": "JUDGE_LOGIC_FROM_CONTROLLER&SERVICE",
            "params": {
                "has_other_business_logic_in_controller_layer": business_logic.has_other_business_logic_in_controller_layer,
                "has_other_business_logic_in_service_layer": business_logic.has_other_business_logic_in_service_layer
            }
        }
        json_data["Output"]['fix_intents'].append(fix_intent)
        json_data["Output"]['policy_ids'].append('R14_LOGIC_PLACEMENT')

    except Exception as e:
        print(f"Error processing R14 business logic placement: {e}")
        raise


def get_min_version(available_versions):
    """
    Get the smallest version from a list of versions.
    """
    if not available_versions:
        return None
    min_version = available_versions[0]
    for version in available_versions[1:]:
        min_version = compare_versions(min_version, version)  # Compare versions
    return min_version


def compare_versions(version1, version2):
    """
    Compare two versions and return the smaller one.
    Supports version formats like v1.1.1, v1.2.3.
    """
    print('V1_PARTS')
    v1_parts = [int(part) for part in version1.lstrip('v').split('.')]
    v2_parts = [int(part) for part in version2.lstrip('v').split('.')]
    print('V2_PARTS')
    # 补齐较短的版本号
    while len(v1_parts) < len(v2_parts):
        v1_parts.append(0)
    while len(v2_parts) < len(v1_parts):
        v2_parts.append(0)

    # 比较每个部分
    for p1, p2 in zip(v1_parts, v2_parts):
        if p1 < p2:
            return version1
        elif p1 > p2:
            return version2
    return version1


class URI_Reconstruction(BaseModel):
    verb_to_noun: bool


def is_step_about_uri_reconstruction(step_description):
    prompt = f"Is the following step related to refactoring a URL to remove verbs and use nouns instead?\n{step_description}\nAnswer True or False."

    response = client.responses.parse(
        model=generative_config()[2],
        input=[
            {
                "role": "user",
                "content": prompt
            }
        ],
        text_format=URI_Reconstruction,

    )
    answer = response.output_parsed.verb_to_noun
    return answer == True





@app.route('/policy', methods=['POST'])
def main():
    processed_r1 = False  # Flag to indicate whether R1 has been processed
    processed_r2 = False  # Flag to indicate whether R2 has been processed
    processed_r3 = False  # Flag to indicate whether R3 has been processed
    processed_r4 = False  # Flag to indicate whether R4 has been processed
    processed_r14 = False  # Flag to indicate whether R14 has been processed

    json_data = request.get_json()

    solution_text = json_data["Output"]["solution"]
    steps = extract_steps_from_solution(solution_text)

    json_data["Output"]["policy_ids"] = []  # Initialize policy_ids
    json_data["Output"]["fix_intents"] = []  # Initialize fix_intents

    # Iterate through steps
    for step in steps:
        if processed_r1 and processed_r2 and processed_r3 and processed_r14:
            # Skip remaining steps if R1, R2, R3, and R14 have been processed
            break

        # Check if step meets R1
        if not processed_r1:
            step_r1 = extract_method_from_step(step).upper()
            keywords = ['POST', 'PUT', 'PATCH', 'GET', 'DELETE']
            method = next((word for word in keywords if word in step_r1), None)
            if method:
                # If a matching HTTP method is found and "NOUN" is not present
                if "NOUN" not in step_r1:
                    process_R1_METHOD_SEMANTICS(json_data, method)
                    processed_r1 = True  # Mark R1 as processed

        # Check if step meets R2
        if not processed_r2 and is_step_about_uri_reconstruction(step):
            print('+++++++++++')
            process_R2_RESOURCE_URI_MODELING(json_data, "R2_RESOURCE_URI_MODELING")
            processed_r2 = True  # Mark R2 as processed

        # Check if step meets R3 (status code and error payload reconstruction)
        if not processed_r3 and is_step_about_r3_status_code(step):
            process_r3_status_code(json_data, step)
            processed_r3 = True

        # Check if step meets R4 (versioning consistency) - commented out
        # if not processed_r4:
        #     processed_r4 = True
        #     await process_r4_versioning(output_data, json_data, step, filePath)

        # Check if step meets R14 (business logic placement)
        if not processed_r14 and not json_data.get("controller_only", False) and (re.search(r"\b(?:move|transfer|relocate)\b.*\b(?:logic|service)\b", step, re.I) or
                (json_data.get("smell_type") == "CRUDY Interface" and
                 re.search(r"(?:\bservice(?:-level|-layer)?\b.*\b(?:domain|business|logic|validation|orchestration|boundary|rules|behavior)\b|\b(?:domain|business|logic|validation|orchestration|boundary|rules|behavior)\b.*(?:\bservice(?:-level|-layer)?\b|\b\w+Service\b))", step, re.I))):
            process_r14_business_logic_placement(json_data)
            processed_r14 = True

        if processed_r1 and processed_r2 and processed_r3 and processed_r14:
            # Execute other logic after processing all relevant policies
            print("All policies (R1, R2, R3, R4, and R14) have been processed. Proceed with further steps.")


    # Return the original Analysis envelope enriched with policy decisions.
    return json_data




def save_to_jsonl(output_file_path, data):
    """
    Save the processed data line by line into a new jsonl file.
    """
    with open(output_file_path, 'a', encoding='utf-8') as f:
        writer = jsonlines.Writer(f)
        writer.write(data)

def process_jsonl(input_file_path, output_file_path, progress_file_path="progress.txt"):
    """
    Read each JSON line from the input jsonl file, process it,
    and save it to a new jsonl file.
    Progress is recorded in progress.txt to resume processing after interruptions.
    """
    last_processed_line = 1
    # Open the output jsonl file to save processed data
    # Read the input jsonl file line by line
    with jsonlines.open(input_file_path) as reader:
        for current_line, json_data in enumerate(reader, start=1):
            if current_line < last_processed_line:
                # Skip lines that have already been processed
                continue
            print("--------------current_line:" + str(current_line))

            # Check if the 'solution' field exists; if not, skip further processing
            if "solution" not in json_data.get("Output", {}):
                # If 'solution' is missing, save the JSON directly to the output file
                save_to_jsonl(output_file_path, json_data)
                continue  # Skip current step and continue to next JSON

            processed_r1 = False  # Flag to indicate R1 has been processed
            processed_r2 = False  # Flag to indicate R2 has been processed
            processed_r3 = False  # Flag to indicate R3 has been processed
            processed_r4 = False  # Flag to indicate R4 has been processed
            processed_r14 = False  # Flag to indicate R14 has been processed

            solution_text = json_data["Output"]["solution"]
            steps = extract_steps_from_solution(solution_text)

            # Initialize policy_ids and fix_intents
            json_data["Output"]["policy_ids"] = []
            json_data["Output"]["fix_intents"] = []

            # Iterate through the steps
            for step in steps:
                if processed_r1 and processed_r2 and processed_r3 and processed_r14:
                    # Skip remaining steps if R1, R2, R3, and R14 have already been processed
                    break

                # Check if step meets R1
                if not processed_r1:
                    step_r1 = extract_method_from_step(step).upper()
                    keywords = ['POST', 'PUT', 'PATCH', 'GET', 'DELETE']
                    method = next((word for word in keywords if word in step_r1), None)
                    if method:
                        print(method)
                        # If a matching keyword is found, call process_R1_METHOD_SEMANTICS
                        if "NOUN" not in step_r1:  # Check if 'NOUN' string is not present
                            print("+++++++++")
                            process_R1_METHOD_SEMANTICS(json_data, method)
                            processed_r1 = True  # Mark R1 as processed to skip further R1 handling

                # Check if step meets R2
                if not processed_r2 and is_step_about_uri_reconstruction(step):
                        process_R2_RESOURCE_URI_MODELING(json_data, "R2_RESOURCE_URI_MODELING")
                        processed_r2 = True

                # Check if step meets R3
                if not processed_r3 and is_step_about_r3_status_code(step):
                    process_r3_status_code(json_data, step)
                    processed_r3 = True

                # Check if step meets R14
                if not processed_r14:
                    process_r14_business_logic_placement(json_data)
                    processed_r14 = True

                if processed_r1 and processed_r2 and processed_r3 and processed_r14:
                    print("All policies (R1, R2, R3, and R14) have been processed. Proceed with further steps.")

            # Save the processed results to the new jsonl file
            save_to_jsonl(output_file_path, json_data)

            # Save the current line number to progress.txt
            with open(progress_file_path, 'w') as f:
                f.write(str(current_line))

    print("Finished processing and saving to new jsonl file.")
    return f"Processed and saved to {output_file_path}"

# process_jsonl("./test/detect_crud_generate_Qwen_FF.jsonl", "detect_crud_generate_Qwen_FF_Policy_1.jsonl")




@app.get('/health')
def health():
    _, base, model = generative_config()
    return {'status': 'ready', 'service': 'policy', 'model': model, 'base_url': base}


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5007)
