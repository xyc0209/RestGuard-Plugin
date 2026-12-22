import json
import time
import requests
from fastmcp import FastMCP
from pydantic import BaseModel
from llm_runtime import StructuredClient, assurance_config
from base.codebleu import evaluate_code_with_bleu_multi
from base.complexity import calculate_complexity_changes
class CodeProbabilities(BaseModel):
    original_code_probabilities: dict[str, float]
    refactored_code_probabilities: dict[str, float]

# Create a FastMCP instance
mcp = FastMCP(name="VersionExtractor")

client = StructuredClient(section="assurance_llm")

api_url = "http://localhost:8085/api/v1/evaluation/linting-score"


@mcp.tool()
def add(a: int, b: int) -> int:
    """Add two numbers"""
    print('-------add----------')
    return a + b


@mcp.tool()
def multiply(a: int, b: int) -> int:
    """Multiply two numbers"""
    print('-------Multiply----------')
    return a * b


# Define a tool function to call a local API for extracting version numbers
@mcp.tool()
def extract_versions_from_file(filepath: str):
    """
    Call a local API to extract API version numbers from a Java file.
    The returned versions are provided as a list of strings.

    :param filepath: Path to the Java file
    :return: A list of API version strings
    """
    # Local API endpoint
    api_url = "http://localhost:8085/api/v1/evaluation/versions"

    # Send a GET request with the file path as a parameter
    try:
        # Pass request parameters via URL
        print('Passing parameters via URL')
        response = requests.get(api_url, params={"filePath": filepath})
        print('Request completed')
        print(response)

        # Check the response status
        if response.status_code == 200:
            # Convert the returned Set<String> (Java collection) to a Python list
            version_set = response.json()  # Assume the API returns a set-like structure (list)
            print(version_set)
            return list(version_set)  # Convert to Python list
        else:
            return {"error": f"Failed to get versions. Status code: {response.status_code}"}

    except requests.exceptions.RequestException as e:
        return {"error": f"Request failed: {e}"}


def load_knowledge_base(file_path='knowledge_base.json'):
    with open(file_path, 'r') as f:
        return json.load(f)


# 生成Prompt和CoT
def generate_prompt_before(original_code, refactored_code, metric, smell_type, knowledge_base):
    if metric == "Completeness":
        prompt = f"""
        You are tasked with evaluating the completeness of original code and refactored code. The refactored code should preserve the original functionality. Please ensure that no functionality has been lost during refactoring.
        Original Code:
        {original_code}

        Refactored Code:
        {refactored_code}
        Evaluation Steps:
        1. Read the original code and the refactored code carefully.
        2. Check if the original functionality has been preserved in the refactored version.
        3. Provide a score (1-5) and a probability for each score based on the completeness of the original code and refactored code.
        Expected output format: 
        {{
            "original_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }},
            "refactored_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }}
        }}
        """
    elif metric == "Conciseness":
        prompt = f"""
        You are tasked with evaluating the conciseness of refactored code. The refactored code should eliminate redundancy while maintaining logical clarity.
        Original Code:
        {original_code}

        Refactored Code:
        {refactored_code}
        Evaluation Steps:
        1. Read through the code carefully.
        2. Check if there is any redundancy or unnecessary repetition.
        3. Ensure that the logic remains clear while the code is shortened.
        4. Provide a score (1-5) and a probability for each score based on the conciseness of the original code and refactored code.
        Expected output format: 
        {{
            "original_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }},
            "refactored_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }}
        }}
        """
    elif metric == "Correctness":
        prompt = f"""
        You are tasked with evaluating the correctness of refactored code. The refactored code should strictly adhere to technical specifications and domain constraints, with no syntax errors.
        Original Code:
        {original_code}

        Refactored Code:
        {refactored_code}
        Evaluation Steps:
        1. Check for any syntax errors in the refactored code.
        2. Ensure that the code strictly adheres to the technical specifications.
        3. Provide a score (1-5) and a probability for each score based on the correctness of the original code and refactored code.
        Expected output format: 
        {{
            "original_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }},
            "refactored_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }}
        }}
        """
    elif metric == "Security":
        prompt = f"""
        You are tasked with evaluating the security of refactored code. The code should address all identified security issues and eliminate potential security risks.
        Original Code:
        {original_code}

        Refactored Code:
        {refactored_code}
        Evaluation Steps:
        1. Review the code for any security flaws.
        2. Ensure that all identified vulnerabilities have been addressed.
        3. Provide a score (1-5) and a probability for each score based on the security of the original code and refactored code.
        Expected output format: 
        {{
            "original_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }},
            "refactored_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }}
        }}
        """
    elif metric == "Readability":
        prompt = f"""
        You are tasked with evaluating the readability of refactored code. The code should be easy to understand, with clear structure, meaningful naming, and minimal complexity.
        Original Code:
        {original_code}

        Refactored Code:
        {refactored_code}
        Evaluation Steps:
        1. Check if the code structure is clear and easy to follow.
        2. Ensure that meaningful and consistent naming conventions are used.
        3. Avoid overly complex expressions.
        4. Provide a score (1-5) and a probability for each score based on the readability of the original code and refactored code.
        Expected output format: 
        {{
            "original_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }},
            "refactored_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }}
        }}
        """
    else:
        prompt = f"Unknown evaluation metric: {metric}"

    return prompt


def generate_prompt(original_code, refactored_code, metric, smell_type, knowledge_base):
    # 查找 smell_type 在 knowledge_base 中对应的条目
    smell_info = next((item.get(smell_type) for item in knowledge_base if smell_type in item), None)

    if not smell_info:
        raise ValueError(f"Smell type '{smell_type}' not found in the knowledge base.")

    # 从 smell_info 中获取 description 和 characteristics
    description = smell_info.get("description", "")
    characteristics = smell_info.get("characteristics", {})

    # 生成与 metric 相关的 prompt
    if metric == "Completeness":
        prompt = f"""
        You are tasked with evaluating the completeness of original code and refactored code. 
        The refactored code should preserve the original functionality and eliminate poor practices related to {smell_type}. 
        Specifically, the refactored code is expected to address the following characteristics of {smell_type}:
        {', '.join([f"{key}. {value}" for key, value in characteristics.items()])}

        Original Code:
        {original_code}

        Refactored Code:
        {refactored_code}
        
        Given that the refactored code may have already solved these issues, please evaluate the {metric} of the original and refactored code based on the following steps:
        
        Evaluation Steps:
        1. Read the original code and the refactored code carefully.
        2. Ensure that all functionality from the original code has been preserved in the refactored version.
        3. Check if the refactored code follows the principles and addresses the {smell_type} smell.
        4. Provide a score (1-5) and a probability for each score based on the completeness of the original code and refactored code.

        Expected output format: 
        {{
            "original_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }},
            "refactored_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }}
        }}
        """
    elif metric == "Conciseness":
        prompt = f"""
        You are tasked with evaluating the conciseness of original code and refactored code. The refactored code should eliminate redundancy while maintaining logical clarity. 
        The refactored code should also eliminate unnecessary or redundant code related to {smell_type}, such as repeated checks or improper use of HTTP methods.
        Specifically, the refactored code is expected to address the following characteristics of {smell_type}:
        {', '.join([f"{key}. {value}" for key, value in characteristics.items()])}

        Original Code:
        {original_code}

        Refactored Code:
        {refactored_code}
        
        Given that the refactored code may have already solved these issues, please evaluate the {metric} of the original and refactored code based on the following steps:
        
        Evaluation Steps:
        1. Read through the code carefully.
        2. Check if there is any redundancy or unnecessary repetition.
        3. Ensure that the logic remains clear while the code is shortened.
        4. Provide a score (1-5) and a probability for each score based on the conciseness of the original code and refactored code.

        Expected output format: 
        {{
            "original_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }},
            "refactored_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }}
        }}
        """
    elif metric == "Correctness":
        prompt = f"""
        You are tasked with evaluating the correctness of original code and refactored code. 
        The refactored code should strictly adhere to technical specifications and domain constraints, with no syntax errors and should also eliminate poor design decisions related to {smell_type}.
        Specifically, the refactored code is expected to address the following characteristics of {smell_type}:
        {', '.join([f"{key}. {value}" for key, value in characteristics.items()])}

        Original Code:
        {original_code}

        Refactored Code:
        {refactored_code}
        
        Given that the refactored code may have already solved these issues, please evaluate the {metric} of the original and refactored code based on the following steps:
        
        Evaluation Steps:
        1. Check for any syntax errors in the original code and refactored code.
        2. Ensure that the code strictly adheres to the technical specifications.
        3. Check if the refactored code now follows RESTful API design and eliminates the poor practices associated with {smell_type}.
        4. Provide a score (1-5) and a probability for each score based on the correctness of the original code and refactored code.

        Expected output format: 
        {{
            "original_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }},
            "refactored_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }}
        }}
        """
    elif metric == "Security":
        prompt = f"""
        You are tasked with evaluating the security of original code and refactored code. 
        The refactored code should address all identified security issues and eliminate potential security risks, including issues introduced by {smell_type}.
        Specifically, the refactored code is expected to address the following characteristics of {smell_type}:
        {', '.join([f"{key}. {value}" for key, value in characteristics.items()])}

        Original Code:
        {original_code}

        Refactored Code:
        {refactored_code}
        
        Given that the refactored code may have already solved these issues, please evaluate the {metric} of the original and refactored code based on the following steps:
        
        Evaluation Steps:
        1. Review the code for any security flaws.
        2. Ensure that all identified vulnerabilities have been addressed and that any issues introduced by {smell_type} have been resolved.
        3. Provide a score (1-5) and a probability for each score based on the security of the original code and refactored code.

        Expected output format: 
        {{
            "original_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }},
            "refactored_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }}
        }}
        """
    elif metric == "Readability":
        prompt = f"""
        You are tasked with evaluating the readability of original code and refactored code.
         The refactored code should be easy to understand, with clear structure, meaningful naming, and minimal complexity, and should eliminate confusion caused by {smell_type}.

        Specifically, the refactored code is expected to address the following characteristics of {smell_type}:
        {', '.join([f"{key}. {value}" for key, value in characteristics.items()])}

        Original Code:
        {original_code}

        Refactored Code:
        {refactored_code}
        
        Given that the refactored code may have already solved these issues, please evaluate the {metric} of the original and refactored code based on the following steps:
        
        Evaluation Steps:
        1. Check if the code structure is clear and easy to follow.
        2. Ensure that meaningful and consistent naming conventions are used.
        3. Avoid overly complex expressions and ensure that the refactored code eliminates any unclear or poor design elements.
        4. Provide a score (1-5) and a probability for each score based on the readability of the original code and refactored code.

        Expected output format: 
        {{
            "original_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }},
            "refactored_code_probabilities": {{ "1": <probability>, "2": <probability>, "3": <probability>, "4": <probability>, "5": <probability> }}
        }}
        """
    else:
        prompt = f"Unknown evaluation metric: {metric}"

    return prompt

def query(prompt):
    from backend_runtime import invoke_model
    class TextResponse(BaseModel):
        text: str
    return invoke_model({"Instruction": [prompt]}, TextResponse).text

def calculate_weighted_score(probabilities):
    return sum(probabilities[str(i)] * i for i in range(1, 6))

@mcp.tool()
def evaluate_code(original_code: str, refactored_code: str, metric: str):
    """
    Evaluate the refactored code based on the configured assurance model.

    :param code: The refactored code to be evaluated.
    :param metric: The evaluation metric (e.g., Completeness, Conciseness, etc.)
    :return: A dictionary containing the score and probability for each score.
    """
    knowledge_base = load_knowledge_base()  # 加载知识库
    # 生成Prompt
    prompt = generate_prompt(original_code, refactored_code, metric, "Poor REST API Design", knowledge_base)
    response = client.responses.parse(
        model=assurance_config()[2],
        input=[{"role": "user", "content": prompt}],
        text_format=CodeProbabilities,
    )

    # Get the probabilities from the LLM's response
    event = response.output_parsed
    score_probabilities = json.loads(event.model_dump_json())
    print(f"Parsed probabilities: {score_probabilities}")

    # 提取原始代码和重构代码的概率
    original_code_probabilities = score_probabilities.get("original_code_probabilities", {})
    refactored_code_probabilities = score_probabilities.get("refactored_code_probabilities", {})

    original_code_weighted_score = calculate_weighted_score(original_code_probabilities)
    refactored_code_weighted_score = calculate_weighted_score(refactored_code_probabilities)

    # 打印加权得分
    print(f"Original Code Weighted Score: {original_code_weighted_score}")
    print(f"Refactored Code Weighted Score: {refactored_code_weighted_score}")

    return {
        "metric": metric,
        "original_code_score": original_code_weighted_score,
        "refactored_code_score": refactored_code_weighted_score,
        "original_code_probabilities": original_code_probabilities,
        "refactored_code_probabilities": refactored_code_probabilities,
    }




@mcp.tool()
def evaluate_code_with_codebleu(original_code: str, refactored_code: str):
    """
    Evaluate the quality of code refactoring by computing the CodeBLEU score between the original and refactored code.

    :param original_code: The original code that is being compared.
    :param refactored_code: The refactored version of the original code to be evaluated.
    :return: A dictionary containing the CodeBLEU score of the refactored code relative to the original code.
    """

    # 计算 CodeBLEU
    bleu_score = evaluate_code_with_bleu_multi(original_code, refactored_code)
    print(f"CodeBLEU Score: {bleu_score}")
    return {
                "metric": "codeBLEU",
                "score": bleu_score,
                "probabilities": None
            }

@mcp.tool()
def evaluate_code_with_halstead_mccabe(original_code: str, refactored_code: str):
    """
        Calculate the Halstead and McCabe complexity of the original and refactored code, and return the computed results.

        :param original_code: The original code (before refactoring).
        :param refactored_code: The refactored version of the original code.
        :return: A dictionary containing the Halstead and McCabe complexity results.
    """
    complexity_change_result = calculate_complexity_changes(original_code, refactored_code)
    return complexity_change_result

@mcp.tool()
def evaluate_code_with_linting(original_code: str, refactored_code: str):
    """
    Call the local API to get the Linting Style score for a Java code snippet.
    The result is a JSON object containing the score.

    :param codeSnippet: The Java code snippet to be checked
    :return: A JSON object containing the Linting score
    """
    # Local API URL
    payload = {"originalCode": original_code, "refactoredCode":refactored_code}
    # Send POST request with the code snippet
    try:
        # The code snippet is passed as the request body
        print('Sending request to the API to calculate the Linting Style score')
        response = requests.post(api_url, json=payload, timeout=30)
        print('Request completed')

        # Check the response status
        if response.status_code == 200:
            # Get the Linting score from the response
            score = response.json()  # Assuming the API returns a JSON object containing the score
            print(score)
            # Extract scores from the response
            original_score = score.get("originalScore")
            refactored_score = score.get("refactoredScore")
            # Return a JSON object with the scores and probabilities (currently None)
            return {
                "metric": "Linting",
                "original_code_score": original_score,  # The Linting score for the original code
                "refactored_code_score": refactored_score,  # The Linting score for the refactored code
                "original_code_probabilities": None,  # Currently no probability information
                "refactored_code_probabilities": None  # Currently no probability information
            }
        else:
            # If the request fails, return an error message
            return {"error": f"Failed to get Linting score. Status code: {response.status_code}"}

    except requests.exceptions.RequestException as e:
        # Handle request exceptions
        return {"error": f"Request failed: {e}"}
if __name__ == "__main__":
    # 启动 FastMCP 服务
    mcp.run(
        transport="http",
        host="127.0.0.1",
        port=8086,
        log_level="info"
    )
