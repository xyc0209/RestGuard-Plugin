import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from openai import RateLimitError

from backend_runtime import (AnalysisEnvelope, ConfigurationError, ModelOutputError,
                               analysis_prompt, invoke_model, load_local_configuration,
                               scan_one, policy_for_prad, policy_for_prad_with_model,
                               RefactorEnvelope, PolicyEnvelope)
from backend_runtime import app


class FakeResponses:
    def __init__(self, output):
        self.output = output
        self.calls = 0

    def parse(self, **kwargs):
        self.calls += 1
        assert kwargs["model"] == "gpt-5.2"
        return type("Response", (), {"output_parsed": self.output})()


class FakeClient:
    def __init__(self, output):
        self.responses = FakeResponses(output)


class PhaseXiiBackendTest(unittest.TestCase):
    def test_prad_prompt_does_not_use_java_method_name_as_detection_evidence(self):
        prompt = analysis_prompt("Poor REST API Design", '@GetMapping("/users/count") int insertName() { return 1; }')
        instructions = " ".join(str(item) for item in prompt["Instruction"])
        self.assertIn("A verb in the Java method name is NOT evidence", instructions)
        self.assertIn("inspect only the literal URL path", instructions)
        self.assertNotIn("PRAD detection boundary", " ".join(
            str(item) for item in analysis_prompt("CRUDY Interface", "code")["Instruction"]))

    def test_key_file_reads_without_logging_or_code_literal(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.md"
            path.write_text('api_key="fixture-secret",\nbase_url="https://example.invalid"\n', encoding="utf-8")
            with patch.dict(os.environ, {"RESTGUARD_LLM_API_KEY": "fallback-secret", "RESTGUARD_LLM_BASE_URL": ""}):
                key, base, model = load_local_configuration(str(path))
        self.assertEqual("fixture-secret", key)
        self.assertEqual("https://example.invalid/v1", base)
        self.assertEqual("gpt-5.2", model)

    def test_missing_key_fails_closed(self):
        with patch.dict(os.environ, {"RESTGUARD_LLM_API_KEY": "", "RESTGUARD_API_KEY_MD_FILE": ""}):
            with self.assertRaises(ConfigurationError):
                load_local_configuration()

    def test_analysis_keeps_original_contract_and_positive_schema(self):
        fake = FakeClient(AnalysisEnvelope.model_validate({"Output": {"detected": "True",
            "issue": "write side effect", "impact": "unsafe GET", "solution": "preserve contract"}}))
        result = scan_one("Poor REST API Design", "@GetMapping void x() {}", fake)
        self.assertEqual("True", result["Output"]["detected"])
        self.assertIn("Instruction", result)
        self.assertIn("Code before refactoring", result["Input"])
        self.assertEqual(1, fake.responses.calls)

    def test_negative_analysis_returns_reason_without_refactor_and_next_method_can_scan(self):
        negative = AnalysisEnvelope.model_validate({"Output": {"detected": "False",
            "Reason": "No PRAD in this API method"}})
        positive = AnalysisEnvelope.model_validate({"Output": {"detected": "True",
            "issue": "GET writes data", "impact": "unsafe GET", "solution": "Use POST"}})
        with patch("backend_runtime.invoke_model", side_effect=[negative, positive]) as invoke:
            with app.test_client() as client:
                first = client.post("/scan", json={"smell_type": "Poor REST API Design",
                    "code_snippet": "@GetMapping void readOnlyApi() { service.find(); }"})
                second = client.post("/scan", json={"smell_type": "Poor REST API Design",
                    "code_snippet": "@GetMapping void writingApi() { service.save(); }"})
                blocked_refactor = client.post("/refactor", json={"smell_type": "Poor REST API Design",
                    "analysis": {"Output": {"detected": "False", "Reason": "No PRAD in this API method"}},
                    "api_method_source": "@GetMapping void readOnlyApi() { service.find(); }"})
        self.assertEqual(200, first.status_code)
        self.assertEqual("False", first.get_json()["analysis"]["Output"]["detected"])
        self.assertEqual("No PRAD in this API method", first.get_json()["analysis"]["Output"]["Reason"])
        self.assertNotIn("refactor", first.get_json())
        self.assertEqual(200, second.status_code)
        self.assertEqual("True", second.get_json()["analysis"]["Output"]["detected"])
        self.assertEqual(422, blocked_refactor.status_code)
        self.assertEqual(2, invoke.call_count)

    def test_incomplete_positive_is_error_not_negative(self):
        with self.assertRaises(ValueError):
            AnalysisEnvelope.model_validate({"Output": {"detected": "True", "issue": "missing impact"}})

    def test_no_output_is_error_not_negative(self):
        with self.assertRaises(ModelOutputError):
            invoke_model(analysis_prompt("Poor REST API Design", "source"), AnalysisEnvelope, FakeClient(None))

    def test_temporary_rate_limit_retries_without_fabricating_a_result(self):
        positive = AnalysisEnvelope.model_validate({"Output": {"detected": "True",
            "issue": "GET writes", "impact": "unsafe method", "solution": "Use POST"}})
        fake = FakeClient(positive)
        original_parse = fake.responses.parse
        limited = RateLimitError("temporary rate limit", response=httpx.Response(
            429, request=httpx.Request("POST", "https://example.invalid/responses")), body={})
        calls = 0

        def parse(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise limited
            return original_parse(**kwargs)

        fake.responses.parse = parse
        with patch("backend_runtime.time.sleep") as pause:
            result = invoke_model({"Instruction": ["Analyze one method"]}, AnalysisEnvelope, fake)
        self.assertEqual("True", result.Output.detected)
        self.assertEqual(2, calls)
        pause.assert_called_once_with(3)

    def test_policy_r1_requires_unambiguous_solution_and_actual_mapping(self):
        analysis = {"Output": {"solution": "Use POST for this write operation"}}
        policy = policy_for_prad(analysis, '@GetMapping("/demo") void save() {}')
        self.assertEqual(["R1_METHOD_SEMANTICS"], policy["policy_ids"])
        self.assertEqual("POST", policy["fix_intents"][0]["params"]["to"])
        self.assertEqual(["R1_METHOD_SEMANTICS"], policy_for_prad(
            {"Output": {"solution": "Replace @GetMapping with @PostMapping"}},
            '@GetMapping("/demo") void save() {}')["policy_ids"])
        self.assertFalse(policy_for_prad({"Output": {"solution": "Review the behavior"}},
                                         '@GetMapping("/demo") void save() {}')["fix_intents"])

    def test_refactor_output_is_exactly_one_api_method(self):
        payload = {"Output": {"Code after refactoring": "@GetMapping void demo() {}"}}
        self.assertIn("demo()", RefactorEnvelope.model_validate(payload).Output.code_after_refactoring)
        with self.assertRaises(ValueError):
            RefactorEnvelope.model_validate({"Output": {"Code after refactoring": "partial", "New files": []}})

    def test_refactor_accepts_full_original_analysis_envelope(self):
        full_analysis = {"Instruction": ["original"], "Input": {"Code before refactoring": "source"},
                         "Output": {"detected": "True", "issue": "write", "impact": "unsafe", "solution": "Use POST"}}
        model_result = RefactorEnvelope.model_validate({"Output": {
            "Code after refactoring": "@PostMapping void save() {}"}})
        with patch("backend_runtime.invoke_model", return_value=model_result):
            with app.test_client() as client:
                response = client.post("/refactor", json={"smell_type": "Poor REST API Design",
                    "analysis": full_analysis, "api_method_source": "@GetMapping void save() {}",
                    "method_source": "@GetMapping void save() {}"})
        self.assertEqual(200, response.status_code)
        self.assertEqual(["R1_METHOD_SEMANTICS"], response.get_json()["policy"]["policy_ids"])
        with app.test_client() as client:
            rejected = client.post("/refactor", json={"smell_type": "Poor REST API Design",
                "analysis": full_analysis, "api_method_source": "class WholeController {}"})
        self.assertEqual(422, rejected.status_code)

    def test_policy_model_fallback_is_explicit_and_constrained_to_solution(self):
        analysis = {"Output": {"solution": "Use an HTTP POST request for this write operation"}}
        decision = PolicyEnvelope.model_validate({"Output": {"target_http_method": "POST", "reason": "explicit POST"}})
        with patch("backend_runtime.invoke_model", return_value=decision) as model:
            policy = policy_for_prad_with_model(analysis, '@GetMapping("/demo") void save() {}')
        self.assertEqual(["R1_METHOD_SEMANTICS"], policy["policy_ids"])
        self.assertEqual(1, model.call_count)
        invalid = PolicyEnvelope.model_validate({"Output": {"target_http_method": "DELETE", "reason": "invented"}})
        with patch("backend_runtime.invoke_model", return_value=invalid):
            with self.assertRaises(ModelOutputError):
                policy_for_prad_with_model(analysis, '@GetMapping("/demo") void save() {}')


if __name__ == "__main__":
    unittest.main()
