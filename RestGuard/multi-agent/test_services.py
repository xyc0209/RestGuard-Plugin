import unittest
from unittest.mock import patch
import json
import httpx
import requests
from openai import RateLimitError

import coordinator_agent as coordinator
import policy_agent as policy
import refactor_agent as refactor
from analysis_agent import generate_instruction, load_knowledge_base
from refactor_agent import preserve_api_declaration, align_mapping_with_policy, generate_refactor_instruction, load_knowledge_base as load_refactor_knowledge
from backend_runtime import CrudyRefactorEnvelope


METHOD = '@GetMapping("demo") public int demo() { userService.save(user); return 1; }'
POSITIVE = {"detected": "True", "issue": "GET writes", "impact": "Unsafe GET", "solution": "Use POST"}
NEGATIVE = {"detected": "False", "Reason": "No PRAD"}


class CoordinatorServicesTest(unittest.TestCase):
    def setUp(self):
        self.client = coordinator.app.test_client()

    def test_policy_uses_active_mapping_instead_of_commented_mapping(self):
        method = ('// @GetMapping("/data/{id}")\n'
                  '@GetMapping("getDataById")\n'
                  'public int getDataById(@PathVariable Integer id) { return id; }')
        self.assertEqual(("GET", "getDataById"), policy.extract_http_method_and_url(method))
        envelope = {"Input": {"Code before refactoring": method},
                    "Output": {"policy_ids": [], "fix_intents": []}}
        policy.process_R2_RESOURCE_URI_MODELING(envelope, "R2_RESOURCE_URI_MODELING")
        self.assertEqual("getDataById", envelope["Output"]["fix_intents"][0]["params"]["from"])

    def test_policy_ignores_block_comments_without_damaging_mapping_strings(self):
        method = ('/* @GetMapping("/ignored") */\n'
                  '@PostMapping("/users//active")\npublic int create() { return 1; }')
        self.assertEqual(("POST", "/users//active"), policy.extract_http_method_and_url(method))
        self.assertEqual((None, None), policy.extract_http_method_and_url('// @GetMapping("/old")'))

    def test_policy_does_not_remap_writing_post_api_to_get(self):
        method = '@PostMapping("searchDataNums") public int search() { userService.save(user); return 1; }'
        envelope = {"Input": {"Code before refactoring": method},
                    "Output": {"policy_ids": [], "fix_intents": []}}
        policy.process_R1_METHOD_SEMANTICS(envelope, "GET")
        self.assertEqual("POST", envelope["Output"]["fix_intents"][0]["params"]["to"])
        envelope["Output"] = {"policy_ids": [], "fix_intents": []}
        policy.process_R1_METHOD_SEMANTICS(envelope, "PUT")
        self.assertEqual("POST", envelope["Output"]["fix_intents"][0]["params"]["to"])

    def test_refactor_does_not_make_write_api_get_even_if_policy_approves_it(self):
        before = '@PostMapping("old") public int save() { userService.save(user); return 1; }'
        proposed = before.replace('@PostMapping("old")', '@GetMapping("/new")')
        aligned = align_mapping_with_policy(before, proposed, [
            {"action": "REMAP_HTTP_METHOD", "params": {"from": "POST", "to": "GET"}},
            {"action": "RENAME_URI", "params": {"from": "old", "to": "/new"}}])
        self.assertIn('@PostMapping("/new")', aligned)

    def test_crudy_service_signature_change_triggers_regeneration(self):
        method = '@PostMapping("createUser") public Object createUser(Object user) { return service.add(user); }'
        service_key = 'demo.UserService.add_1234abcd'
        original = 'public int add(Object user) { return mapper.insert(user); }'
        prompt = {"smell_type": "CRUDY Interface", "Instruction": [], "Input": {
            "sources": [{"Code before refactoring": method}],
            "context": {"demo.UserController": method, service_key: original},
            "analysis": {"fix_intents": [{"policy": "R14_LOGIC_PLACEMENT", "action": "JUDGE_LOGIC_FROM_CONTROLLER&SERVICE", "params": {}}]}}}
        invalid = CrudyRefactorEnvelope.model_validate({"Output": {
            "Code after refactoring": method, "Project file changes": [{"class_name": service_key,
                "code_after": 'public Object add(Object user) { return mapper.insert(user); }'}],
            "New classes": []}})
        valid = CrudyRefactorEnvelope.model_validate({"Output": {
            "Code after refactoring": method, "Project file changes": [{"class_name": service_key,
                "code_after": 'public int add(Object user) { int count = mapper.insert(user); return count; }'}],
            "New classes": []}})
        with patch.object(refactor, "invoke_model", side_effect=[invalid, valid]) as model:
            result = json.loads(refactor.query("refactor_detect", json.dumps(prompt)))
        self.assertEqual(2, model.call_count)
        self.assertIn('public int add(Object user)', result["Project file changes"][0]["code_after"])

    def test_crudy_controller_failure_branch_must_survive_service_edit(self):
        method = ('@PostMapping("createUser") public Object createUser(Object user) {'
                  ' if (user == null) { return ResponseDTO.failure(BAD); }'
                  ' return ResponseDTO.success(service.add(user)); }')
        service_key = 'demo.UserService.add_1234abcd'
        original = 'public int add(Object user) { return mapper.insert(user); }'
        prompt = {"smell_type": "CRUDY Interface", "Instruction": [], "Input": {
            "sources": [{"Code before refactoring": method}],
            "context": {"demo.UserController": method, service_key: original},
            "analysis": {"fix_intents": [{"policy": "R14_LOGIC_PLACEMENT", "action": "JUDGE_LOGIC_FROM_CONTROLLER&SERVICE", "params": {}}]}}}
        invalid = CrudyRefactorEnvelope.model_validate({"Output": {
            "Code after refactoring": method.replace(
                'if (user == null) { return ResponseDTO.failure(BAD); }', ''),
            "Project file changes": [], "New classes": []}})
        valid = CrudyRefactorEnvelope.model_validate({"Output": {
            "Code after refactoring": method, "Project file changes": [], "New classes": []}})
        with patch.object(refactor, "invoke_model", side_effect=[invalid, valid]) as model:
            result = json.loads(refactor.query("refactor_detect", json.dumps(prompt)))
        self.assertEqual(2, model.call_count)
        self.assertIn('ResponseDTO.failure(BAD)', result["Code after refactoring"])

    def test_null_policy_method_values_do_not_crash_route_refactoring(self):
        before = '@GetMapping("getDataById") public int getDataById(@PathVariable Integer id) { return id; }'
        proposed = before.replace('"getDataById"', '"/users/{id}"')
        intents = [
            {"action": "REMAP_HTTP_METHOD", "params": {"from": None, "to": None}},
            {"action": "RENAME_URI", "params": {"from": "getDataById", "to": "/users/{id}"}},
        ]
        self.assertEqual(proposed, align_mapping_with_policy(before, proposed, intents))

    def test_prad_analysis_prompt_separates_java_name_from_http_path_and_body(self):
        method = '@GetMapping("/users/count") public int searchDataNumsAndInsertData() { return userService.count(); }'
        prompt = generate_instruction("Poor REST API Design", load_knowledge_base(), method)
        instructions = " ".join(str(item) for item in prompt["Instruction"])
        self.assertIn("Java handler method names may contain action verbs", instructions)
        self.assertIn("must never be the sole reason for detected=True", instructions)
        self.assertIn("inspect only the literal URL path", instructions)
        self.assertIn("Check the actual method body", instructions)
        self.assertEqual(method, prompt["Input"]["Code before refactoring"])

    def test_scan_only_invokes_independent_analysis(self):
        with patch.object(coordinator, "call_analysis_agent", return_value={"Output": NEGATIVE}) as analysis, \
             patch.object(coordinator, "call_policy_agent") as policy, \
             patch.object(coordinator, "call_refactor_agent") as refactor, \
             patch.object(coordinator, "call_assurance_agent") as score:
            result = self.client.post("/scan", json={"smell_type": "Poor REST API Design", "code_snippet": METHOD})
        self.assertEqual(200, result.status_code)
        self.assertEqual("False", result.json["analysis"]["Output"]["detected"])
        analysis.assert_called_once()
        policy.assert_not_called()
        refactor.assert_not_called()
        score.assert_not_called()

    def test_crudy_scan_requires_controller_and_service_context(self):
        incomplete = self.client.post("/scan", json={"smell_type": "CRUDY Interface", "code_snippet": METHOD})
        self.assertEqual(422, incomplete.status_code)
        self.assertEqual("INCOMPLETE_CONTEXT", incomplete.json["status"])
        context = {
            "demo.UserController": "class UserController { " + METHOD + " }",
            "demo.UserService": "interface UserService { int save(Object user); }",
        }
        with patch.object(coordinator, "call_analysis_agent", return_value={"Output": NEGATIVE}) as analysis, \
             patch.object(coordinator, "call_policy_agent") as policy_call:
            result = self.client.post("/scan", json={"smell_type": "CRUDY Interface",
                "code_snippet": METHOD, "context": context})
        self.assertEqual(200, result.status_code)
        analysis.assert_called_once()
        self.assertIn("TARGET CONTROLLER API METHOD", analysis.call_args.args[1])
        self.assertIn("demo.UserService", analysis.call_args.args[1])
        policy_call.assert_not_called()

    def test_crudy_resource_route_scans_only_selected_api_without_service_context(self):
        method = '@GetMapping("data/{id}") public Object getDataById(@PathVariable Integer id) { return userService.getById(id); }'
        self.assertTrue(coordinator.valid_crudy_resource_routes(["/user/data/{id}"]))
        self.assertFalse(coordinator.valid_crudy_resource_routes(["/user/getDataById"]))
        with patch.object(coordinator, "call_analysis_agent", return_value={"Output": {
            "detected": "False", "Reason": "The resource route has no CRUD action verb"}}) as analysis:
            result = self.client.post("/scan", json={"smell_type": "CRUDY Interface",
                "code_snippet": method, "api_only": True, "api_routes": ["/user/data/{id}"]})
        self.assertEqual(200, result.status_code)
        self.assertEqual(method, analysis.call_args.args[1])
        self.assertEqual("False", result.json["analysis"]["Output"]["detected"])

    def test_crudy_action_route_does_not_bypass_service_context(self):
        result = self.client.post("/scan", json={"smell_type": "CRUDY Interface",
            "code_snippet": METHOD, "api_routes": ["/user/getDataById"]})
        self.assertEqual(422, result.status_code)
        self.assertEqual("INCOMPLETE_CONTEXT", result.json["status"])

    def test_crudy_inherited_call_action_route_uses_only_api_method(self):
        method = '@GetMapping("getDataById") public Object getDataById(Integer id) { return userService.getById(id); }'
        positive = {"detected": "True", "issue": "Action route delegates to generic CRUD",
                    "impact": "RPC-like route", "solution": "Use a resource route"}
        with patch.object(coordinator, "call_analysis_agent", return_value={"Output": positive}) as analysis:
            result = self.client.post("/scan", json={"smell_type": "CRUDY Interface",
                "code_snippet": method, "api_only": True, "api_routes": ["/user/getDataById"]})
        self.assertEqual(200, result.status_code)
        self.assertEqual(method, analysis.call_args.args[1])
        self.assertEqual("True", result.json["analysis"]["Output"]["detected"])

    def test_crudy_api_only_refactor_keeps_service_untouched(self):
        method = '@GetMapping("getDataById") public Object getDataById(Integer id) { return userService.getById(id); }'
        proposed = method.replace('"getDataById"', '"/users/{id}"')
        policy_result = {"Output": {"policy_ids": ["R2_RESOURCE_URI_MODELING"],
            "fix_intents": [{"policy": "R2_RESOURCE_URI_MODELING", "action": "RENAME_URI",
                             "params": {"from": "getDataById", "to": "/users/{id}"}}]}}
        refactor_result = {"Output": {"Code after refactoring": proposed,
            "Project file changes": [], "New classes": []}}
        with patch.object(coordinator, "call_policy_agent", return_value=policy_result) as policy_call, \
             patch.object(coordinator, "call_refactor_agent", return_value=refactor_result) as refactor_call, \
             patch.object(coordinator, "analyze_primary", return_value={"Output": NEGATIVE}) as reanalysis, \
             patch.object(coordinator, "call_assurance_agent", return_value=None):
            result = self.client.post("/refactor", json={"smell_type": "CRUDY Interface",
                "api_method_source": method, "analysis": {"Output": POSITIVE},
                "controller_only": True, "context": {}})
        self.assertEqual(200, result.status_code)
        self.assertEqual("completed", result.json["status"])
        self.assertEqual([], result.json["project_file_changes"])
        self.assertEqual(proposed, reanalysis.call_args.args[1])
        self.assertTrue(policy_call.call_args.args[0]["controller_only"])
        self.assertEqual({}, refactor_call.call_args.args[0]["context"])

    def test_refactor_agent_accepts_api_only_without_controller_context(self):
        method = '@GetMapping("getDataById") public Object getDataById(@PathVariable Integer id) { return userService.getById(id); }'
        proposed = method.replace('"getDataById"', '"/users/{id}"')
        instructions = {"smell_type": "CRUDY Interface", "Input": {
            "sources": [{"Code before refactoring": method}], "context": {},
            "controller_only": True, "analysis": {"fix_intents": [
                {"policy": "R2_RESOURCE_URI_MODELING", "action": "RENAME_URI",
                 "params": {"from": "getDataById", "to": "/users/{id}"}}]}}, "Instruction": []}
        model_output = CrudyRefactorEnvelope.model_validate({"Output": {
            "Code after refactoring": proposed, "Project file changes": [], "New classes": []}})
        with patch.object(refactor, "invoke_model", return_value=model_output):
            output = json.loads(refactor.query("refactor_detect", json.dumps(instructions)))
        self.assertEqual(proposed, output["Code after refactoring"])
        self.assertEqual([], output["Project file changes"])

    def test_crudy_refactor_updates_only_reached_service_method_snippet(self):
        method = '@GetMapping("getCount") public int getCount() { return userService.count(); }'
        service_key = "demo.UserService.count_1234abcd"
        service_before = "public int count() { return mapper.count(); }"
        service_after = "public int count() { int count = mapper.count(); return count; }"
        context = {"demo.UserController": method, service_key: service_before}
        policy_result = {"Output": {"policy_ids": ["R14_LOGIC_PLACEMENT"],
            "fix_intents": [{"policy": "R14_LOGIC_PLACEMENT", "action": "JUDGE_LOGIC_FROM_CONTROLLER&SERVICE",
                             "params": {}}]}}
        refactor_result = {"Output": {"Code after refactoring": method,
            "Project file changes": [{"class_name": service_key, "code_after": service_after}],
            "New classes": []}}
        with patch.object(coordinator, "call_policy_agent", return_value=policy_result), \
             patch.object(coordinator, "call_refactor_agent", return_value=refactor_result) as refactor_call, \
             patch.object(coordinator, "analyze_primary", return_value={"Output": NEGATIVE}) as reanalysis, \
             patch.object(coordinator, "call_assurance_agent", return_value=None):
            result = self.client.post("/refactor", json={"smell_type": "CRUDY Interface",
                "api_method_source": method, "analysis": {"Output": POSITIVE}, "context": context})
        self.assertEqual(200, result.status_code)
        self.assertEqual(service_before, refactor_call.call_args.args[0]["context"][service_key])
        self.assertIn(service_after, reanalysis.call_args.args[1])
        self.assertEqual([{"class_name": service_key, "code_before": service_before,
                           "code_after": service_after}], result.json["project_file_changes"])

    def test_crudy_analysis_prompt_names_crudy_not_prad(self):
        prompt = generate_instruction("CRUDY Interface", load_knowledge_base(), METHOD)
        instructions = " ".join(str(item) for item in prompt["Instruction"])
        self.assertIn("How does this target API exhibit CRUDY Interface?", instructions)
        self.assertNotIn("How does this code snippet exhibit Poor REST API Design?", instructions)
        self.assertIn("locate the exact called method body", instructions)
        self.assertIn("conditional QueryWrapper predicates", instructions)

    def test_crudy_refactor_updates_service_context_before_reanalysis_and_score(self):
        service_before = "package demo; public class UserService { int save(Object user) { return 1; } }"
        service_after = "package demo; public class UserService { int save(Object user) { return 2; } }"
        context = {"demo.UserController": "class UserController { " + METHOD + " }",
                   "demo.UserService": service_before}
        policy_result = {"Input": {"Code before refactoring": METHOD}, "Output": {
            **POSITIVE, "policy_ids": ["R14_LOGIC_PLACEMENT"],
            "fix_intents": [{"policy": "R14_LOGIC_PLACEMENT", "action": "JUDGE_LOGIC_FROM_CONTROLLER&SERVICE",
                             "params": {}}]}}
        after_method = METHOD.replace("return 1", "return 2")
        def refactor_call(payload, smell):
            self.assertEqual("CRUDY Interface", smell)
            self.assertEqual(service_before, payload["context"]["demo.UserService"])
            return {"Output": {"Code after refactoring": after_method,
                               "Project file changes": [{"class_name": "demo.UserService", "code_after": service_after}]}}
        def reanalyze(smell, code):
            self.assertEqual("CRUDY Interface", smell)
            self.assertIn(service_after, code)
            self.assertIn(after_method, code)
            return {"Output": NEGATIVE}
        def score(before, after):
            self.assertIn(service_before, before)
            self.assertIn(service_after, after)
            return {}
        with patch.object(coordinator, "call_policy_agent", return_value=policy_result), \
             patch.object(coordinator, "call_refactor_agent", side_effect=refactor_call), \
             patch.object(coordinator, "analyze_primary", side_effect=reanalyze), \
             patch.object(coordinator, "call_assurance_agent", side_effect=score):
            result = self.client.post("/refactor", json={"smell_type": "CRUDY Interface",
                "api_method_source": METHOD, "analysis": {"Output": POSITIVE}, "context": context})
        self.assertEqual(200, result.status_code)
        self.assertEqual("completed", result.json["status"])
        self.assertEqual(service_before, result.json["project_file_changes"][0]["code_before"])
        self.assertEqual(service_after, result.json["project_file_changes"][0]["code_after"])

    def test_interface_declared_service_method_blocks_service_edits(self):
        context = {"demo.UserController": "class UserController { " + METHOD + " }",
                   "demo.UserService": "class UserService { void save(Object user) {} }"}
        policy_result = {"Input": {"Code before refactoring": METHOD},
                         "Output": {**POSITIVE, "policy_ids": ["R14_LOGIC_PLACEMENT"],
                                    "fix_intents": []}}
        proposal = {"Output": {"Code after refactoring": METHOD.replace('"demo"', '"/users"'),
                   "Project file changes": [{"class_name": "demo.UserService",
                                             "code_after": "class UserService { void save(Object user) { log(); } }"}],
                   "New classes": []}}
        with patch.object(coordinator, "call_policy_agent", return_value=policy_result) as policy_call, \
             patch.object(coordinator, "call_refactor_agent", return_value=proposal), \
             patch.object(coordinator, "analyze_primary") as reanalysis:
            result = self.client.post("/refactor", json={"smell_type": "CRUDY Interface",
                "api_method_source": METHOD, "analysis": {"Output": POSITIVE},
                "context": context, "controller_only": True})
        self.assertEqual(502, result.status_code)
        self.assertIn("Controller-only", result.json["error"])
        self.assertTrue(policy_call.call_args.args[0]["controller_only"])
        reanalysis.assert_not_called()

    def test_new_class_is_separate_file_and_in_latest_reanalysis_context(self):
        context = {"demo.UserController": "class UserController { " + METHOD + " }",
                   "demo.UserService": "class UserService { void save(Object user) {} }"}
        after = METHOD.replace("return 1;", "return new UserView().value();")
        new_source = "package demo.dto; public class UserView { public int value() { return 1; } }"
        proposal = {"Output": {"Code after refactoring": after, "Project file changes": [],
                   "New classes": [{"class_name": "demo.dto.UserView", "code_after": new_source}]}}
        policy_result = {"Input": {"Code before refactoring": METHOD},
                         "Output": {**POSITIVE, "policy_ids": [], "fix_intents": []}}
        def reanalyze(smell, code):
            self.assertIn(after, code)
            self.assertIn(new_source, code)
            return {"Output": NEGATIVE}
        with patch.object(coordinator, "call_policy_agent", return_value=policy_result), \
             patch.object(coordinator, "call_refactor_agent", return_value=proposal), \
             patch.object(coordinator, "analyze_primary", side_effect=reanalyze), \
             patch.object(coordinator, "call_assurance_agent", return_value={}):
            result = self.client.post("/refactor", json={"smell_type": "CRUDY Interface",
                "api_method_source": METHOD, "analysis": {"Output": POSITIVE},
                "context": context, "controller_only": True})
        self.assertEqual(200, result.status_code)
        self.assertEqual([], result.json["project_file_changes"])
        self.assertEqual("demo.dto.UserView", result.json["new_files"][0]["class_name"])
        self.assertEqual(new_source, result.json["new_files"][0]["content"])

    def test_new_class_uses_last_iteration_version(self):
        context = {"demo.UserController": "class UserController { " + METHOD + " }",
                   "demo.UserService": "class UserService { void save(Object user) {} }"}
        after = METHOD.replace("return 1;", "return new UserView().value();")
        first = "package demo.dto; public class UserView { public int value() { return 1; } }"
        final = first.replace("return 1;", "return 2;")
        policy_result = {"Input": {"Code before refactoring": METHOD},
                         "Output": {**POSITIVE, "policy_ids": [], "fix_intents": []}}
        proposals = [{"Output": {"Code after refactoring": after, "Project file changes": [],
                      "New classes": [{"class_name": "demo.dto.UserView", "code_after": first}]}},
                     {"Output": {"Code after refactoring": after, "Project file changes": [],
                      "New classes": [{"class_name": "demo.dto.UserView", "code_after": final}]}}]
        seen = []
        def reanalyze(_, code):
            seen.append(code)
            return {"Output": POSITIVE if len(seen) == 1 else NEGATIVE}
        with patch.object(coordinator, "call_policy_agent", return_value=policy_result), \
             patch.object(coordinator, "call_refactor_agent", side_effect=proposals), \
             patch.object(coordinator, "analyze_primary", side_effect=reanalyze), \
             patch.object(coordinator, "call_assurance_agent", return_value={}):
            result = self.client.post("/refactor", json={"smell_type": "CRUDY Interface",
                "api_method_source": METHOD, "analysis": {"Output": POSITIVE}, "context": context})
        self.assertEqual(200, result.status_code)
        self.assertIn(first, seen[0])
        self.assertIn(final, seen[1])
        self.assertEqual(final, result.json["new_files"][0]["content"])

    def test_crudy_refactor_prompt_requests_structured_service_changes(self):
        prompt = generate_refactor_instruction("CRUDY Interface", load_refactor_knowledge(),
            {"Input": {"Code before refactoring": METHOD}, "Output": POSITIVE,
             "context": {"demo.UserService": "class UserService {}"}})
        instruction = " ".join(str(item) for item in prompt["Instruction"])
        self.assertIn("Project file changes", instruction)
        self.assertIn("New classes", instruction)
        self.assertIn("complete replacement method only", instruction)
        self.assertEqual("CRUDY Interface", prompt["smell_type"])
        locked = generate_refactor_instruction("CRUDY Interface", load_refactor_knowledge(),
            {"Input": {"Code before refactoring": METHOD}, "Output": POSITIVE,
             "context": {"demo.UserService": "class UserService {}"}, "controller_only": True})
        self.assertIn("Project file changes MUST be empty", " ".join(str(item) for item in locked["Instruction"]))

    def test_refactor_agent_retries_controller_only_service_edit_once(self):
        prompt = {"Instruction": [], "Input": {"sources": [{"Code before refactoring": METHOD}],
                  "analysis": {"fix_intents": []}, "context": {
                      "demo.UserController": "class UserController { " + METHOD + " }",
                      "demo.UserService": "class UserService {}"},
                  "controller_only": True, "new_class_names": []}, "smell_type": "CRUDY Interface"}
        first = CrudyRefactorEnvelope.model_validate({"Output": {"Code after refactoring": METHOD,
            "Project file changes": [{"class_name": "demo.UserService", "code_after": "class UserService { int x; }"}],
            "New classes": []}})
        corrected = CrudyRefactorEnvelope.model_validate({"Output": {"Code after refactoring": METHOD,
            "Project file changes": [], "New classes": []}})
        with patch.object(refactor, "invoke_model", side_effect=[first, corrected]) as model:
            output = json.loads(refactor.query("refactor_detect", json.dumps(prompt)))
        self.assertEqual(2, model.call_count)
        self.assertEqual([], output["Project file changes"])

    def test_crudy_service_boundary_step_activates_r14(self):
        payload = {"smell_type": "CRUDY Interface", "Input": {"Code before refactoring": METHOD},
                   "Output": {**POSITIVE}, "context": {"demo.UserService": "class UserService {}"}}
        steps = [
            "Introduce a service-level boundary to host domain rules and validation.",
            "Define a domain-oriented boundary by introducing a UserQueryService.",
            "Add domain-relevant behavior to the service.",
        ]
        for step in steps:
            with self.subTest(step=step), \
                 patch.object(policy, "extract_steps_from_solution", return_value=[step]), \
                 patch.object(policy, "extract_method_from_step", return_value=""), \
                 patch.object(policy, "is_step_about_uri_reconstruction", return_value=False), \
                 patch.object(policy, "is_step_about_r3_status_code", return_value=False), \
                 patch.object(policy, "process_r14_business_logic_placement") as r14:
                result = policy.app.test_client().post("/policy", json=payload)
                self.assertEqual(200, result.status_code)
                r14.assert_called_once()
        with patch.object(policy, "extract_steps_from_solution", return_value=[steps[0]]), \
             patch.object(policy, "extract_method_from_step", return_value=""), \
             patch.object(policy, "is_step_about_uri_reconstruction", return_value=False), \
             patch.object(policy, "is_step_about_r3_status_code", return_value=False), \
             patch.object(policy, "process_r14_business_logic_placement") as r14:
            result = policy.app.test_client().post("/policy", json={**payload, "controller_only": True})
        self.assertEqual(200, result.status_code)
        r14.assert_not_called()

    def test_refactor_runs_policy_refactor_reanalysis_score_in_order(self):
        order = []

        def policy(_):
            order.append("policy")
            return {"Input": {"Code before refactoring": METHOD}, "Output": {
                **POSITIVE, "policy_ids": ["R1_METHOD_SEMANTICS"],
                "fix_intents": [{"policy": "R1_METHOD_SEMANTICS", "action": "REMAP_HTTP_METHOD",
                                 "params": {"from": "GET", "to": "POST"}}]}}

        def refactor(_, __):
            order.append("refactor")
            return {"Output": {"Code after refactoring": METHOD.replace("GetMapping", "PostMapping")}}

        def reanalysis(_, __):
            order.append("reanalysis")
            return {"Output": NEGATIVE}

        def score(_, __):
            order.append("score")
            self.assertEqual(METHOD, _)
            self.assertEqual(METHOD.replace("GetMapping", "PostMapping"), __)
            return {"metrics": {"CodeBleu": 1.0}}

        with patch.object(coordinator, "call_policy_agent", side_effect=policy), \
             patch.object(coordinator, "call_refactor_agent", side_effect=refactor), \
             patch.object(coordinator, "analyze_primary", side_effect=reanalysis), \
             patch.object(coordinator, "call_assurance_agent", side_effect=score):
            result = self.client.post("/refactor", json={"smell_type": "Poor REST API Design",
                "api_method_source": METHOD, "analysis": {"Output": POSITIVE}})
        self.assertEqual(200, result.status_code)
        self.assertEqual("completed", result.json["status"])
        self.assertEqual(["policy", "refactor", "reanalysis", "score"], order)

    def test_refactor_passes_related_class_sources_as_separate_context(self):
        related = {"com.yang.model.ResponseDTO": "package com.yang.model; public class ResponseDTO {}",
                   "com.yang.enums.ResponseStatusEnum": "package com.yang.enums; public enum ResponseStatusEnum { INVALID }"}
        captured = []
        policy_result = {"Input": {"Code before refactoring": METHOD},
                         "Output": {**POSITIVE, "policy_ids": [], "fix_intents": []}}
        def refactor_call(payload, smell_type):
            captured.append(payload)
            return {"Output": {"Code after refactoring": METHOD.replace('"demo"', '"/users"')}}
        with patch.object(coordinator, "call_policy_agent", return_value=policy_result), \
             patch.object(coordinator, "call_refactor_agent", side_effect=refactor_call), \
             patch.object(coordinator, "analyze_primary", return_value={"Output": NEGATIVE}), \
             patch.object(coordinator, "call_assurance_agent", return_value={}):
            result = self.client.post("/refactor", json={"smell_type": "Poor REST API Design",
                "api_method_source": METHOD, "analysis": {"Output": POSITIVE}, "context": related})
        self.assertEqual(200, result.status_code)
        self.assertEqual(related, captured[0]["context"])
        self.assertEqual(METHOD, captured[0]["Input"]["Code before refactoring"])

    def test_refactor_prompt_keeps_context_distinct_from_single_method(self):
        related = {"com.yang.model.ResponseDTO": "public class ResponseDTO {}"}
        prompt = generate_refactor_instruction("Poor REST API Design", load_refactor_knowledge(),
            {"Input": {"Code before refactoring": METHOD}, "Output": POSITIVE, "context": related})
        self.assertEqual(METHOD, prompt["Input"]["sources"][0]["Code before refactoring"])
        self.assertEqual(related, prompt["Input"]["context"])
        self.assertTrue(any("read-only" in str(line) for line in prompt["Instruction"]))
        instructions = " ".join(str(line) for line in prompt["Instruction"])
        self.assertIn("project-defined return type", instructions)
        self.assertIn("class source is present in Input.context", instructions)
        self.assertIn("every return branch", instructions)
        self.assertIn("unchanged return type", instructions)
        self.assertIn("ResponseDTO.failure", instructions)
        self.assertIn("Input.context", instructions)

    def test_refactor_rejects_invalid_context_before_agent_calls(self):
        with patch.object(coordinator, "call_policy_agent") as policy_call:
            result = self.client.post("/refactor", json={"smell_type": "Poor REST API Design",
                "api_method_source": METHOD, "analysis": {"Output": POSITIVE},
                "context": {"com.yang.model.ResponseDTO": ["not source"]}})
        self.assertEqual(422, result.status_code)
        policy_call.assert_not_called()

    def test_score_failure_does_not_erase_real_reanalysis_or_proposal(self):
        policy = {"Output": {**POSITIVE, "policy_ids": ["R1_METHOD_SEMANTICS"],
                             "fix_intents": [{"policy": "R1_METHOD_SEMANTICS", "action": "REMAP_HTTP_METHOD",
                                              "params": {"from": "GET", "to": "POST"}}]}}
        after = METHOD.replace("GetMapping", "PostMapping")
        with patch.object(coordinator, "call_policy_agent", return_value=policy), \
             patch.object(coordinator, "call_refactor_agent", return_value={"Output": {"Code after refactoring": after}}), \
             patch.object(coordinator, "analyze_primary", return_value={"Output": NEGATIVE}), \
             patch.object(coordinator, "call_assurance_agent", side_effect=RuntimeError("Assurance Agent unavailable")):
            result = self.client.post("/refactor", json={"smell_type": "Poor REST API Design",
                "api_method_source": METHOD, "analysis": {"Output": POSITIVE}})
        self.assertEqual(200, result.status_code)
        self.assertEqual("completed", result.json["status"])
        self.assertEqual("False", result.json["reanalysis"]["Output"]["detected"])
        self.assertEqual(after, result.json["refactor"]["Output"]["Code after refactoring"])
        self.assertIsNone(result.json["score"])
        self.assertIn("Assurance Agent unavailable", result.json["score_error"])

    def test_reanalysis_failure_is_identified_and_never_reported_as_passed(self):
        policy = {"Output": {**POSITIVE, "policy_ids": [], "fix_intents": []}}
        with patch.object(coordinator, "call_policy_agent", return_value=policy), \
             patch.object(coordinator, "call_refactor_agent", return_value={"Output": {"Code after refactoring": METHOD + " // edited"}}), \
             patch.object(coordinator, "analyze_primary", side_effect=RuntimeError("upstream unavailable")), \
             patch.object(coordinator, "call_assurance_agent") as score:
            result = self.client.post("/refactor", json={"smell_type": "Poor REST API Design",
                "api_method_source": METHOD, "analysis": {"Output": POSITIVE}})
        self.assertEqual(502, result.status_code)
        self.assertEqual("reanalysis", result.json["stage"])
        self.assertIn("upstream unavailable", result.json["error"])
        score.assert_not_called()

    def test_refactor_gateway_rate_limit_is_reported_without_internal_server_error(self):
        response = httpx.Response(429, request=httpx.Request("POST", "https://gateway.example/v1/responses"))
        limited = RateLimitError("temporarily rate limited", response=response, body=None)
        payload = {"smell_type": "Poor REST API Design", "Input": {"Code before refactoring": METHOD},
                   "Output": {**POSITIVE, "policy_ids": [], "fix_intents": []}}
        with patch.object(refactor, "get_model_response", side_effect=limited):
            result = refactor.app.test_client().post("/refactor", json=payload)
        self.assertEqual(503, result.status_code)
        self.assertEqual("LLM_RATE_LIMITED", result.json["code"])

    def test_coordinator_preserves_refactor_stage_and_rate_limit_message(self):
        upstream = requests.Response()
        upstream.status_code = 503
        upstream.headers["Content-Type"] = "application/json"
        upstream._content = json.dumps({"error": "LLM gateway is temporarily rate limited"}).encode()
        error = requests.HTTPError("503", response=upstream)
        policy = {"Output": {**POSITIVE, "policy_ids": [], "fix_intents": []}}
        with patch.object(coordinator, "call_policy_agent", return_value=policy), \
             patch.object(coordinator, "call_refactor_agent", side_effect=error), \
             patch.object(coordinator, "analyze_primary") as analysis:
            result = self.client.post("/refactor", json={"smell_type": "Poor REST API Design",
                "api_method_source": METHOD, "analysis": {"Output": POSITIVE}})
        self.assertEqual(503, result.status_code)
        self.assertEqual("refactor", result.json["stage"])
        self.assertIn("rate limited", result.json["error"])
        analysis.assert_not_called()

    def test_remaining_smell_is_partial_after_bounded_iterations(self):
        counter = [0]
        policy_counter = [0]

        def policy(_):
            policy_counter[0] += 1
            number = policy_counter[0]
            return {"Output": {**POSITIVE, "policy_ids": [f"R{number}"],
                    "fix_intents": [{"policy": f"R{number}", "action": "RENAME_URI",
                                      "params": {"from": f"old{number}", "to": f"new{number}"}}]}}

        def refactor(_, __):
            counter[0] += 1
            return {"Output": {"Code after refactoring": METHOD + f" // iteration {counter[0]}"}}

        with patch.object(coordinator, "call_policy_agent", side_effect=policy), \
             patch.object(coordinator, "call_refactor_agent", side_effect=refactor), \
             patch.object(coordinator, "analyze_primary", return_value={"Output": POSITIVE}), \
             patch.object(coordinator, "call_assurance_agent", return_value={}):
            result = self.client.post("/refactor", json={"smell_type": "Poor REST API Design",
                "api_method_source": METHOD, "analysis": {"Output": POSITIVE}})
        self.assertEqual("partial", result.json["status"])
        self.assertEqual(4, coordinator.MAX_ITERATIONS)
        self.assertEqual(coordinator.MAX_ITERATIONS, len(result.json["iterations"]))
        self.assertEqual(METHOD + " // iteration 4", result.json["refactor"]["Output"]["Code after refactoring"])
        self.assertEqual("GET writes", result.json["remaining_smells"][0]["issue"])
        self.assertEqual(["R1", "R2", "R3", "R4"], result.json["policy"]["policy_ids"])
        self.assertEqual(["R4"], result.json["latest_policy"]["policy_ids"])
        self.assertEqual("old4", result.json["latest_policy"]["fix_intents"][0]["params"]["from"])

    def test_class_input_is_rejected_before_agent_call(self):
        with patch.object(coordinator, "call_analysis_agent") as analysis:
            result = self.client.post("/scan", json={"smell_type": "Poor REST API Design",
                                                       "code_snippet": "class Demo {}"})
        self.assertEqual(422, result.status_code)
        analysis.assert_not_called()

    def test_refactor_preserves_selected_java_method_signature(self):
        before = '@GetMapping("/old") public Integer search(@RequestParam("id") Integer id) { return id; }'
        generated = '@PostMapping("/new") public Integer renamed(@RequestParam("id") Integer id) { return id + 1; }'
        aligned = preserve_api_declaration(before, generated)
        self.assertIn('@PostMapping("/new")', aligned)
        self.assertIn('public Integer search(@RequestParam("id") Integer id)', aligned)
        self.assertIn('return id + 1;', aligned)

    def test_refactor_mapping_is_limited_to_current_policy_intent(self):
        before = '@GetMapping("/old") public int search() { return 1; }'
        proposed = '@PostMapping("/new") public int search() { return 2; }'
        unapproved = align_mapping_with_policy(before, proposed, [
            {"action": "REMAP_HTTP_METHOD", "params": {"from": "GET", "to": "PUT"}}])
        self.assertIn('@GetMapping("/old")', unapproved)
        approved = align_mapping_with_policy(before, proposed, [
            {"action": "REMAP_HTTP_METHOD", "params": {"from": "GET", "to": "POST"}},
            {"action": "RENAME_URI", "params": {"from": "/old", "to": "/new"}}])
        self.assertIn('@PostMapping("/new")', approved)

    def test_policy_post_remap_with_omitted_source_repairs_get_payment_mapping(self):
        before = '@GetMapping(path = "/order/orderPay/{orderId}") public Object payOrder(@PathVariable String orderId) { return service.payOrder(orderId); }'
        proposed = before.replace('/order/orderPay/{orderId}', '/orders/{orderId}/payments')
        aligned = align_mapping_with_policy(before, proposed, [
            {"action": "REMAP_HTTP_METHOD", "params": {"from": None, "to": "POST"}},
            {"action": "RENAME_URI", "params": {"from": None}}])
        self.assertIn('@PostMapping(path = "/orders/{orderId}/payments")', aligned)
        self.assertIn('public Object payOrder(@PathVariable String orderId)', aligned)

    def test_policy_remap_with_wrong_explicit_source_is_not_applied(self):
        before = '@GetMapping("/orders/{id}") public int get(@PathVariable int id) { return id; }'
        aligned = align_mapping_with_policy(before, before, [
            {"action": "REMAP_HTTP_METHOD", "params": {"from": "DELETE", "to": "POST"}}])
        self.assertIn('@GetMapping', aligned)

    def test_authorized_uri_placeholder_updates_query_binding_without_changing_java_type(self):
        before = '@GetMapping("getDataById") public Integer getDataById(@RequestParam(value = "id") Integer id) { return id; }'
        proposed = '@GetMapping("/users/{id}") public Integer getDataById(@PathVariable("id") Integer id) { return id; }'
        restored = preserve_api_declaration(before, proposed)
        self.assertIn('@RequestParam(value = "id")', restored)
        aligned = align_mapping_with_policy(before, restored, [{"action": "RENAME_URI", "params": {
            "from": "getDataById", "to": "/users/{id}"}}])
        self.assertIn('@GetMapping("/users/{id}")', aligned)
        self.assertIn('@org.springframework.web.bind.annotation.PathVariable("id") Integer id', aligned)
        self.assertNotIn('@RequestParam', aligned)
        prompt = generate_refactor_instruction("Poor REST API Design", load_refactor_knowledge(),
            {"Input": {"Code before refactoring": before}, "Output": POSITIVE})
        self.assertTrue(any("URI placeholders with the effective @PathVariable names" in str(item)
                            for item in prompt["Instruction"]))

    def test_unbound_placeholder_without_a_safe_query_binding_is_rejected(self):
        before = '@GetMapping("old") public Integer getDataById(Integer id) { return id; }'
        proposed = '@GetMapping("/users/{id}") public Integer getDataById(Integer id) { return id; }'
        with self.assertRaisesRegex(ValueError, "no matching @PathVariable"):
            align_mapping_with_policy(before, proposed, [{"action": "RENAME_URI", "params": {}}])

    def test_crudy_refactor_retries_unbound_route_placeholder(self):
        method = '@PutMapping("updateUser") public int updateUser(@RequestBody Object user) { return service.update(user); }'
        invalid = CrudyRefactorEnvelope.model_validate({"Output": {
            "Code after refactoring": method.replace('"updateUser"', '"/users/{id}"'),
            "Project file changes": [], "New classes": []}})
        valid = CrudyRefactorEnvelope.model_validate({"Output": {
            "Code after refactoring": method.replace('"updateUser"', '"/users"'),
            "Project file changes": [], "New classes": []}})
        prompt = {"smell_type": "CRUDY Interface", "Instruction": [], "Input": {
            "sources": [{"Code before refactoring": method}], "context": {},
            "controller_only": True, "analysis": {"fix_intents": [
                {"action": "RENAME_URI", "params": {"from": "updateUser"}}]}}}
        with patch.object(refactor, "invoke_model", side_effect=[invalid, valid]) as model:
            result = json.loads(refactor.query("refactor_detect", json.dumps(prompt)))
        self.assertEqual(2, model.call_count)
        self.assertIn('@PutMapping("/users")', result["Code after refactoring"])

    def test_route_binding_check_rejects_orphan_and_wrong_path_variable(self):
        orphan = '@GetMapping("/users") public Object get(@PathVariable("id") Integer id) { return id; }'
        with self.assertRaisesRegex(ValueError, "do not match @PathVariable bindings"):
            align_mapping_with_policy(orphan, orphan, [])
        wrong = '@GetMapping("/users/{id}") public Object get(@PathVariable("other") Integer id) { return id; }'
        with self.assertRaisesRegex(ValueError, "no matching @PathVariable"):
            align_mapping_with_policy(wrong, wrong, [])
        explicit = '@GetMapping("/users/{userId}") public Object get(@PathVariable("userId") Integer id) { return id; }'
        self.assertEqual(explicit, align_mapping_with_policy(explicit, explicit, []))

    def test_route_binding_uses_explicit_request_parameter_name(self):
        before = '@GetMapping("getUser") public Object get(@RequestParam("id") Integer userId) { return userId; }'
        proposed = before.replace('"getUser"', '"/users/{id}"')
        aligned = align_mapping_with_policy(before, proposed, [
            {"action": "RENAME_URI", "params": {"from": "getUser", "to": "/users/{id}"}}])
        self.assertIn('@org.springframework.web.bind.annotation.PathVariable("id") Integer userId', aligned)

    def test_refactor_prompt_requires_bidirectional_uri_parameter_match(self):
        prompt = generate_refactor_instruction("Poor REST API Design", load_refactor_knowledge(),
            {"Input": {"Code before refactoring": '@GetMapping("old") public int get() { return 1; }'},
             "Output": POSITIVE})
        text = " ".join(str(item) for item in prompt["Instruction"])
        self.assertIn("They must match exactly in both directions", text)
        self.assertIn("@RequestBody User", text)


if __name__ == "__main__":
    unittest.main()
