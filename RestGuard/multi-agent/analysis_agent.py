import time
import numpy as np
import requests
from flask import Flask, request
import json
import openai
import re
from openai import OpenAI
from pinecone import Pinecone, ServerlessSpec

app = Flask(__name__)
from request_trace import init_trace
init_trace(app, "analysis")

from llm_runtime import embedding_client, generative_config
from model_routes import ModelRouteError, stage_route, check_stage_health, invoke_stage_model
from backend_runtime import invoke_model, AnalysisEnvelope, RefactorEnvelope
# Load the knowledge base (stores descriptions and characteristics of smell types)
def load_knowledge_base(file_path='knowledge_base.json'):
    with open(file_path, 'r') as f:
        return json.load(f)

# Generate embedding vector
def generate_openai_embedding(text):
    client, model = embedding_client()
    response = client.embeddings.create(input=text, model=model)
    embedding = np.asarray(response.data[0].embedding, dtype=float)
    return (embedding / np.linalg.norm(embedding)).tolist()


def upsert_smell_types_to_pinecone(index, knowledge_base):
    vectors = []
    for record in knowledge_base:
        for smell_type, details in record.items():
            print(smell_type)
            print(details)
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

def analyze_code_for_smell(smell_type, code_snippet, knowledge_base):
    if not smell_type:
        return "No smell type found in the query."
    instruction = generate_instruction(smell_type, knowledge_base, code_snippet)
    if instruction:
        return instruction

    return f"Failed to generate instruction for {smell_type}."

# Generate the prompt for smell detection
def generate_instruction(smell_type, knowledge_base, code_snippet):
    for record in knowledge_base:
        for key, details in record.items():
            if smell_type.lower() == key.lower():
                instruction = {
                    "Instruction": [
                        "You are a software engineering expert with specialized knowledge in microservices architecture, system evolution, and automated refactoring.",
                        "Microservice bad smells refer to poor practices or techniques introduced during the design and development of microservices.",
                        f"{smell_type} exhibits the following characteristics:",
                        {str(i+1): char for i, char in enumerate(details["characteristics"].values())},
                        f"Please analyze the following microservice code snippet and determine if it exhibits the {smell_type} smell.",
                        *([
                            "PRAD detection boundary: Java handler method names may contain action verbs such as get, search, create, update, delete, or insert. A verb in the Java method name is NOT evidence of Poor REST API Design and must never be the sole reason for detected=True.",
                            "Do not infer a write side effect or mixed responsibilities from the Java method name. Check the actual method body and HTTP mapping semantics. For the verb-based URL rule, inspect only the literal URL path in the mapping annotation, not the Java method identifier. If no concrete violation remains, return detected=False with a Reason."
                        ] if key.casefold() == "poor rest api design" else []),
                        *([ 
                            "CRUDY scope: judge only the API marked TARGET CONTROLLER API METHOD. Related Controller and Service sources are evidence, not additional target APIs.",
                            "A Java method name containing get, save, update or delete is not CRUDY evidence. Inspect the literal endpoint URL and the target API body; use related Service source only when it is supplied.",
                            "If the target URL has no explicit CRUD action verb, return detected=False for CRUDY because this required criterion is absent.",
                            "When only the target API method is supplied, decide detected=True or False from its URL and actual call/body. Direct delegation to a generic inherited CRUD operation (such as getById, save, updateById or removeById) can establish a thin CRUD operation; do not invent a parent-class method body or answer 'insufficient evidence'.",
                            "When related Service source is supplied, locate the exact called method body and require that it contains only one direct repository/DAO operation with no conditional query construction, branching, orchestration, or domain logic. If that method builds conditional QueryWrapper predicates or has other substantive logic, return detected=False even if the URL has a CRUD verb. Do not judge this rule from the Controller alone."
                        ] if key.casefold() == "crudy interface" else []),
                        "If present, analyze it according to the following thought chain and propose a reasonable refactoring solution:",
                        {
                            "1": f"Identify the smell: How does this target API exhibit {smell_type}? In what ways does it violate best practices in microservices architecture?",
                            "2": "Analyze the impact: What negative effects does this smell have on the system? (e.g., maintainability, scalability, coupling, performance, etc.)",
                            "3": "Determine the optimal refactoring solution: Eliminate the smell with minimal cost while ensuring functional integrity."
                        },
                        "OUTPUT FORMAT CONSTRAINTS:",
                        "1) Return a SINGLE JSON object only. The JSON must be pretty-printed with newlines and indentation (2 spaces).",
                        "2) Field names must match exactly. Content must be in English.",
                        "3) For each API, output either:",
                        "   a) If refactoring is needed: {\"Output\":{\"detected\":\"True\",\"issue\":\"...\",\"impact\":\"...\",\"solution\":\"...\"}}",
                        "   b) If refactoring is NOT needed: {\"Output\":{\"detected\":\"False\",\"Reason\":\"...\"}}",
                        "4) The 'solution' field must contains high-level refactoring steps. Each step should be concise, imperative, and without redundant explanation."
                    ],
                    "Input":
                        {
                            f"Code before refactoring": code_snippet
                        }
                }
                return instruction
    return None

# Use Pinecone to query the most relevant smell type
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

def get_model_response(req_type, prompt):
    response = query(req_type, json.dumps(prompt))
    answer = strip_code_fence(response).strip()
    answer_data = json.loads(answer)
    prompt["Output"] = answer_data
    return prompt

def query(req_type, prompt):
    if req_type not in {"detect", "refactor_detect"}:
        raise ValueError("Unsupported Analysis request type")
    result = invoke_stage_model("analysis", json.loads(prompt), AnalysisEnvelope, invoke_model)
    return result.Output.model_dump_json(exclude_none=True)


def strip_code_fence(text: str) -> str:
    """
    If the text is enclosed in ```json ... ``` or ``` ... ```, extract the content inside;
    otherwise, return it as is.
    """
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else text


@app.get("/health")
def health():
    try:
        route = stage_route("analysis")
        check_stage_health("analysis", route)
    except ModelRouteError as exc:
        return {"status": "unavailable", "error": str(exc)}, 503
    base = route.url or generative_config()[1]
    return {"status": "ready", "service": "analysis", "provider": route.provider,
            "model": route.model, "base_url": base}


@app.post("/analyze")
def analyze_code():
    data = request.get_json(silent=True) or {}
    smell_type = data.get("smell_type")
    code_snippet = data.get("code_snippet")
    if not smell_type or not code_snippet:
        return {"error": "smell_type and code_snippet are required"}, 400
    prompt = generate_instruction(smell_type, load_knowledge_base(), code_snippet)
    if prompt is None:
        return {"error": "Unsupported smell type"}, 422
    try:
        return get_model_response("detect", prompt)
    except ModelRouteError as exc:
        return {"error": str(exc)}, 502


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5006)
