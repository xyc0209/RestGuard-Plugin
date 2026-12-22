import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from model_routes import ModelRouteError, check_stage_health, configured_route, invoke_stage_model, stage_route
from backend_runtime import AnalysisEnvelope, RefactorEnvelope, load_local_configuration
from llm_runtime import StructuredClient, assurance_config, generative_config


class ModelRoutesTest(unittest.TestCase):
    def config(self, directory, analysis="sft", refactor="sft"):
        path = Path(directory) / "models.json"
        path.write_text(json.dumps({
            "public_llm": {"api_key": "fixture-key", "base_url": "https://example.invalid/v1",
                           "model": "public-model-x"},
            "analysis": {"provider": analysis, "url": "http://sft.invalid:6006/v1/chat/detect", "model": "Q-D-SFT"},
            "refactor": {"provider": refactor, "url": "http://sft.invalid:6006/v1/chat/refactor", "model": "Q-R-SFT"},
        }), encoding="utf-8")
        return path

    def test_private_configuration_routes_each_sft_and_public_model(self):
        with tempfile.TemporaryDirectory() as directory:
            file = self.config(directory)
            with patch.dict(os.environ, {"RESTGUARD_MODEL_CONFIG_FILE": str(file)}):
                self.assertEqual(("fixture-key", "https://example.invalid/v1", "public-model-x"),
                                 load_local_configuration())
                self.assertEqual("http://sft.invalid:6006/v1/chat/detect", stage_route("analysis").url)
                self.assertEqual("http://sft.invalid:6006/v1/chat/refactor", stage_route("refactor").url)

    def test_assurance_quality_model_uses_separate_credentials_and_model(self):
        with tempfile.TemporaryDirectory() as directory:
            file = self.config(directory)
            config = json.loads(file.read_text(encoding="utf-8"))
            config["assurance_llm"] = {
                "api_key": "", "api_key_env": "RESTGUARD_ASSURANCE_LLM_API_KEY",
                "base_url": "https://quality.invalid/v1", "model": "claude-opus-4-8"}
            file.write_text(json.dumps(config), encoding="utf-8")
            with patch.dict(os.environ, {"RESTGUARD_MODEL_CONFIG_FILE": str(file),
                                      "RESTGUARD_ASSURANCE_LLM_API_KEY": "quality-key"}), \
                 patch("llm_runtime.invoke_model", return_value="scored") as invoke:
                self.assertEqual(("quality-key", "https://quality.invalid/v1", "claude-opus-4-8"),
                                 assurance_config())
                self.assertEqual("public-model-x", load_local_configuration()[2])
                result = StructuredClient(section="assurance_llm").parse(
                    model="claude-opus-4-8", input=[{"role": "user", "content": "score"}],
                    text_format=Mock())
            self.assertEqual("scored", result.output_parsed)
            self.assertEqual("assurance_llm", invoke.call_args.kwargs["section"])

    def test_assurance_model_defaults_to_public_model_for_existing_config(self):
        with tempfile.TemporaryDirectory() as directory:
            file = self.config(directory)
            with patch.dict(os.environ, {"RESTGUARD_MODEL_CONFIG_FILE": str(file)}):
                self.assertEqual(load_local_configuration(), assurance_config())

    def test_user_can_choose_different_policy_and_quality_models(self):
        with tempfile.TemporaryDirectory() as directory:
            file = self.config(directory)
            config = json.loads(file.read_text(encoding="utf-8"))
            config["public_llm"]["model"] = "my-policy-model"
            config["assurance_llm"] = {"api_key": "quality-key",
                "base_url": "https://quality.invalid/v1", "model": "my-quality-model"}
            file.write_text(json.dumps(config), encoding="utf-8")
            with patch.dict(os.environ, {"RESTGUARD_MODEL_CONFIG_FILE": str(file)}), \
                 patch("llm_runtime.invoke_model", return_value="result") as invoke:
                self.assertEqual("my-policy-model", generative_config()[2])
                self.assertEqual("my-quality-model", assurance_config()[2])
                StructuredClient().parse(model="my-policy-model",
                    input=[{"role": "user", "content": "policy"}], text_format=Mock())
                StructuredClient(section="assurance_llm").parse(model="my-quality-model",
                    input=[{"role": "user", "content": "quality"}], text_format=Mock())
            self.assertEqual(["public_llm", "assurance_llm"],
                             [call.kwargs["section"] for call in invoke.call_args_list])

    def test_assurance_service_keeps_quality_response_contract(self):
        import assurance_agent

        with tempfile.TemporaryDirectory() as directory:
            file = self.config(directory)
            with patch.dict(os.environ, {"RESTGUARD_MODEL_CONFIG_FILE": str(file)}), \
                 patch.object(assurance_agent, "score_with_mcp",
                              new=AsyncMock(return_value={"metrics": {"Completeness": 3.5},
                                                          "mcp_transport": "streamable-http"})):
                client = assurance_agent.app.test_client()
                health = client.get("/health")
                result = client.post("/evaluate", json={"Code before refactoring": "before",
                                                       "Code after refactoring": "after"})
            self.assertEqual("assurance", health.json["service"])
            self.assertEqual(200, result.status_code)
            self.assertEqual(3.5, result.json["metrics"]["Completeness"])

    def test_detect_sft_preserves_analysis_schema_and_original_prompt(self):
        with tempfile.TemporaryDirectory() as directory:
            file = self.config(directory)
            response = Mock()
            response.json.return_value = {"response": '```json\n{"Output":{"detected":"False","Reason":"No PRAD"}}\n```'}
            prompt = {"Input": {"Code before refactoring": "@GetMapping int get() { return 1; }"}}
            with patch.dict(os.environ, {"RESTGUARD_MODEL_CONFIG_FILE": str(file)}), \
                 patch("model_routes.requests.post", return_value=response) as post:
                result = invoke_stage_model("analysis", prompt, AnalysisEnvelope, Mock())
            self.assertEqual("False", result.Output.detected)
            self.assertIn(prompt["Input"]["Code before refactoring"], post.call_args.kwargs["json"]["messages"][1]["content"])
            self.assertEqual("http://sft.invalid:6006/v1/chat/detect", post.call_args.args[0])

    def test_refactor_sft_and_public_fallback_use_separate_routes(self):
        with tempfile.TemporaryDirectory() as directory:
            file = self.config(directory, refactor="public_llm")
            expected = RefactorEnvelope.model_validate({"Output": {"Code after refactoring": "@GetMapping int get() { return 2; }"}})
            public = Mock(return_value=expected)
            with patch.dict(os.environ, {"RESTGUARD_MODEL_CONFIG_FILE": str(file)}), \
                 patch("model_routes.requests.post") as post:
                result = invoke_stage_model("refactor", {"Instruction": []}, RefactorEnvelope, public)
            self.assertEqual(expected, result)
            public.assert_called_once()
            post.assert_not_called()

    def test_refactor_sft_validates_method_output(self):
        with tempfile.TemporaryDirectory() as directory:
            file = self.config(directory)
            response = Mock()
            response.json.return_value = {"response": json.dumps({"Output": {
                "Code after refactoring": '@GetMapping("/users/{id}") public int get() { return 1; }'
            }})}
            with patch.dict(os.environ, {"RESTGUARD_MODEL_CONFIG_FILE": str(file)}), \
                 patch("model_routes.requests.post", return_value=response) as post:
                result = invoke_stage_model("refactor", {"Input": {"Code before refactoring": "method"}},
                                            RefactorEnvelope, Mock())
            self.assertIn('/users/{id}', result.Output.code_after_refactoring)
            self.assertEqual("http://sft.invalid:6006/v1/chat/refactor", post.call_args.args[0])

    def test_coordinator_accepts_sft_analysis_and_refactor_with_public_policy(self):
        import coordinator_agent as coordinator

        def health(url, timeout):
            response = Mock()
            component = next((name for name in ("analysis", "policy", "refactor", "assurance")
                              if f":{dict(analysis=5006, policy=5007, refactor=5008, assurance=5009)[name]}"
                              in url), None)
            if component:
                response.json.return_value = {
                    "status": "ready",
                    "provider": "sft" if component in {"analysis", "refactor"} else "public_llm",
                    "model": ("Q-D-SFT" if component == "analysis" else "Q-R-SFT"
                              if component == "refactor" else "public-model-x"),
                }
            else:
                response.text = "success"
            return response

        with tempfile.TemporaryDirectory() as directory:
            file = self.config(directory)
            with patch.dict(os.environ, {"RESTGUARD_MODEL_CONFIG_FILE": str(file)}), \
                 patch.object(coordinator.requests, "get", side_effect=health), \
                 patch.object(coordinator, "probe_mcp", return_value=["add"]), \
                 patch.object(coordinator, "invoke_model", return_value=coordinator.ProbeResult(ok=True)):
                coordinator._probe_cache.update(at=0.0, ok=False, identity="")
                result = coordinator.app.test_client().get("/ready")
            self.assertEqual(200, result.status_code)
            body = result.get_json()
            self.assertEqual("Q-D-SFT", body["components"]["analysis"]["model"])
            self.assertEqual("Q-R-SFT", body["components"]["refactor"]["model"])
            self.assertEqual("public-model-x", body["components"]["policy"]["model"])

    def test_coordinator_probes_separate_assurance_model(self):
        import coordinator_agent as coordinator

        def health(url, timeout):
            response = Mock()
            if ":8085/" in url:
                response.text = "success"
            else:
                model = "claude-opus-4-8" if ":5009/" in url else "public-model-x"
                if ":5006/" in url:
                    model = "Q-D-SFT"
                elif ":5008/" in url:
                    model = "Q-R-SFT"
                response.json.return_value = {"status": "ready", "model": model,
                    "provider": "sft" if model.startswith("Q-") else "public_llm"}
            return response

        with tempfile.TemporaryDirectory() as directory:
            file = self.config(directory)
            config = json.loads(file.read_text(encoding="utf-8"))
            config["assurance_llm"] = {"api_key": "quality-key",
                "base_url": "https://quality.invalid/v1", "model": "claude-opus-4-8"}
            file.write_text(json.dumps(config), encoding="utf-8")
            with patch.dict(os.environ, {"RESTGUARD_MODEL_CONFIG_FILE": str(file)}), \
                 patch.object(coordinator.requests, "get", side_effect=health), \
                 patch.object(coordinator, "probe_mcp", return_value=["add"]), \
                 patch.object(coordinator, "invoke_model",
                              return_value=coordinator.ProbeResult(ok=True)) as probe:
                coordinator._probe_cache.update(at=0.0, ok=False, identity="")
                coordinator._assurance_probe_cache.update(at=0.0, ok=False, identity="")
                result = coordinator.app.test_client().get("/ready")
            self.assertEqual(200, result.status_code)
            self.assertEqual("claude-opus-4-8", result.json["components"]["assurance"]["model"])
            self.assertEqual("claude-opus-4-8", result.json["components"]["assurance_llm"]["model"])
            self.assertEqual(2, probe.call_count)
            self.assertEqual("assurance_llm", probe.call_args.kwargs["section"])

    def test_invalid_sft_result_fails_instead_of_becoming_a_negative_finding(self):
        with tempfile.TemporaryDirectory() as directory:
            file = self.config(directory)
            response = Mock()
            response.json.return_value = {"response": '{"detected":"True","issue":"missing impact"}'}
            with patch.dict(os.environ, {"RESTGUARD_MODEL_CONFIG_FILE": str(file)}), \
                 patch("model_routes.requests.post", return_value=response):
                with self.assertRaises(ModelRouteError):
                    invoke_stage_model("analysis", {}, AnalysisEnvelope, Mock())

    def test_sft_health_checks_original_model_server_scene(self):
        with tempfile.TemporaryDirectory() as directory:
            file = self.config(directory)
            response = Mock()
            response.json.return_value = {"status": "healthy", "available_scenes": ["detect", "refactor"]}
            with patch.dict(os.environ, {"RESTGUARD_MODEL_CONFIG_FILE": str(file)}), \
                 patch("model_routes.requests.get", return_value=response) as get:
                check_stage_health("analysis", stage_route("analysis"))
            get.assert_called_once_with("http://sft.invalid:6006/health", timeout=5)

    def test_modelops_requires_an_authenticated_ready_service_mapping(self):
        settings = {
            "modelops": {"base_url": "http://modelops.invalid:8000/v1", "api_key_env": "TEST_MODELOPS_TOKEN"},
            "analysis": {"provider": "modelops", "model": "QWEN-D-SFT"},
        }
        with patch.dict(os.environ, {"TEST_MODELOPS_TOKEN": ""}):
            with self.assertRaisesRegex(ModelRouteError, "inference token"):
                configured_route("analysis", settings)
        with patch.dict(os.environ, {"TEST_MODELOPS_TOKEN": "fixture-token"}):
            route = configured_route("analysis", settings)
        response = Mock(status_code=200)
        response.json.return_value = {"data": [{"id": "QWEN-R-SFT"}]}
        with patch("model_routes.requests.get", return_value=response) as get:
            with self.assertRaisesRegex(ModelRouteError, "QWEN-D-SFT is not ready"):
                check_stage_health("analysis", route)
            get.assert_called_once_with("http://modelops.invalid:8000/v1/models",
                                        headers={"Authorization": "Bearer fixture-token"},
                                        timeout=4, allow_redirects=False)

    def test_modelops_rejects_a_truncated_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            file = self.config(directory, analysis="modelops")
            settings = json.loads(file.read_text(encoding="utf-8"))
            settings["modelops"] = {"base_url": "http://modelops.invalid/v1", "api_key": "fixture-token"}
            file.write_text(json.dumps(settings), encoding="utf-8")
            response = Mock(status_code=200)
            response.json.return_value = {"model": "Q-D-SFT", "choices": [{
                "message": {"content": '{"Output":{"detected":"False","Reason":"No smell"}}'},
                "finish_reason": "length",
            }]}
            with patch.dict(os.environ, {"RESTGUARD_MODEL_CONFIG_FILE": str(file)}), \
                 patch("model_routes.requests.post", return_value=response):
                with self.assertRaisesRegex(ModelRouteError, "response truncated"):
                    invoke_stage_model("analysis", {}, AnalysisEnvelope, Mock())
