import json
import re
import math


def halstead_complexity_java(code):
    operators = {'+', '-', '*', '/', '=', '==', '!=', '<', '>', '<=', '>=', '&&', '||', '!', '%', '->'}
    operands = {'int', 'float', 'boolean', 'char', 'string', 'long', 'double', 'class', 'public', 'private',
                'protected', 'static', 'void', 'return'}

    code = re.sub(r'//.*|/\*.*?\*/', '', code, flags=re.DOTALL)  # Remove comments
    code = re.sub(r'\s+', ' ', code).strip()  # Remove redundant whitespace

    operator_count = 0
    operand_count = 0
    unique_operators = set()
    unique_operands = set()

    for operator in operators:
        operator_count += len(re.findall(r'\b' + re.escape(operator) + r'\b', code))
        unique_operators.update(re.findall(r'\b' + re.escape(operator) + r'\b', code))

    for operand in operands:
        operand_count += len(re.findall(r'\b' + re.escape(operand) + r'\b', code))
        unique_operands.update(re.findall(r'\b' + re.escape(operand) + r'\b', code))

    N1 = operator_count
    N2 = operand_count
    n1 = len(unique_operators)
    n2 = len(unique_operands)

    program_length = N1 + N2

    # Check whether (n1 + n2) is greater than zero before computing log2
    if n1 + n2 > 0:
        program_volume = program_length * math.log2(n1 + n2)
    else:
        program_volume = 0  # If (n1 + n2) is zero, set volume to 0 (or adjust as needed)

    # Handle the case where n2 is zero to avoid division-by-zero errors
    if n2 > 0:
        program_difficulty = (n1 / 2) * (N2 / n2)
    else:
        program_difficulty = 0  # If n2 is zero, set difficulty to 0 (or adjust as needed)

    program_effort = program_difficulty * program_volume

    return {
        'program_length': program_length,
        'program_volume': program_volume,
        'program_difficulty': program_difficulty,
        'program_effort': program_effort
    }

# McCabe Cyclomatic Complexity for Java
def mccabe_complexity_java(code):
    decision_keywords = ['if', 'for', 'while', 'case', 'catch', '&&', '||']

    decision_count = 0
    for keyword in decision_keywords:
        decision_count += len(re.findall(r'\b' + re.escape(keyword) + r'\b', code))

    mccabe = decision_count + 1
    return mccabe


def calculate_complexity_changes(original_code, refactored_code):
    # Calculate Halstead Complexity for original and refactored code
    original_halstead = halstead_complexity_java(original_code)
    refactored_halstead = halstead_complexity_java(refactored_code)

    # Calculate McCabe Complexity for original and refactored code
    original_mccabe = mccabe_complexity_java(original_code)
    refactored_mccabe = mccabe_complexity_java(refactored_code)

    # Calculate the ratio (refactored / original) for each complexity metric
    volume_ratio = refactored_halstead['program_volume'] / original_halstead['program_volume'] if original_halstead['program_volume'] != 0 else 1
    difficulty_ratio = refactored_halstead['program_difficulty'] / original_halstead['program_difficulty'] if original_halstead['program_difficulty'] != 0 else 1
    effort_ratio = refactored_halstead['program_effort'] / original_halstead['program_effort'] if original_halstead['program_effort'] != 0 else 1

    # McCabe complexity ratio (refactored / original), prevent division by zero
    cyclomatic_ratio = refactored_mccabe / original_mccabe if original_mccabe != 0 else 1

    # Calculate the normalized scores (1 - ratio) for each complexity change
    # If refactored value is smaller, it means the code is improved, and we get a higher score
    normalized_scores = {
        'volume_change': max(0, min(1, 1 - volume_ratio)),
        'difficulty_change': max(0, min(1, 1 - difficulty_ratio)),
        'effort_change': max(0, min(1, 1 - effort_ratio)),
        'cyclomatic_change': max(0, min(1, 1 - cyclomatic_ratio))
    }
    # Define changes array indicating if the metric increased or decreased
    # Calculate Halstead complexity changes
    volume_change = refactored_halstead['program_volume'] - original_halstead['program_volume']
    difficulty_change = refactored_halstead['program_difficulty'] - original_halstead['program_difficulty']
    effort_change = refactored_halstead['program_effort'] - original_halstead['program_effort']

    # Calculate McCabe complexity changes
    cyclomatic_change = refactored_mccabe - original_mccabe

    # Define changes array indicating if the metric increased or decreased
    changes = [
        "-" if volume_change < 0 else "+",  # Volume change
        "-" if difficulty_change < 0 else "+",  # Difficulty change
        "-" if effort_change < 0 else "+",  # Effort change
        "-" if cyclomatic_change < 0 else "+"  # Cyclomatic change
    ]
    # Return the result in a normalized format
    result = {
        "Original": {
            "Halstead": original_halstead,
            "McCabe": original_mccabe
        },
        "Refactored": {
            "Halstead": refactored_halstead,
            "McCabe": refactored_mccabe
        },
        "Changes": {
            "volume_change": normalized_scores['volume_change'],
            "difficulty_change": normalized_scores['difficulty_change'],
            "effort_change": normalized_scores['effort_change'],
            "cyclomatic_change": normalized_scores['cyclomatic_change']
        },
        "Changes_list":changes
    }

    return result



if __name__ == "__main__":
    # Example Java code snippets (Java code is text here)

    original_code_java = """
    @GetMapping("pets/visits")
    public Visits read(@RequestParam("petId") List<Integer> petIds) {
        final List<Visit> byPetIdIn = visitRepository.findByPetIdIn(petIds);
        return new Visits(byPetIdIn);
    }
    """

    refactored_code_java = """
    @GetMapping("pets/visits")
    public ResponseEntity<?> read(
        @RequestParam(name = "petId", required = false) List<@Min(1) Integer> petIds) {

           if (petIds == null) {
            return ResponseEntity
                .badRequest()
                .body(new ErrorResponse("MISSING_PARAM", "petId parameter is required"));
        }

            if (petIds.isEmpty()) {
            return ResponseEntity
                .badRequest()
                .body(new ErrorResponse("EMPTY_PARAM", "At least one petId must be provided"));
        }

            List<Visit> visits = visitRepository.findByPetIdIn(petIds);
        return ResponseEntity.ok(new Visits(visits));
    }
    """

    # Calculate the complexity change and print the result
    complexity_change_result = calculate_complexity_changes(original_code_java, refactored_code_java)
    print(json.dumps(complexity_change_result, indent=4))
