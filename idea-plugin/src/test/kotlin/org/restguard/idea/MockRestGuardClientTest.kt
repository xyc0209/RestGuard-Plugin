package org.restguard.idea

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

class MockRestGuardClientTest {
    private fun endpoint(method: String, source: String) = ApiEndpoint(
        "user-service", "com.yang.xingdiancloud.controller.UserController", method,
        "GET", "/user/searchDataNums", "sandbox/UserController.java", 100,
        "$method()", listOf("com.yang.xingdiancloud.service.impl.UserService"), source
    )

    @Test fun pradFixtureBuildsExactEditAndPolicy() {
        val source = "@GetMapping(\"searchDataNums\")\npublic Integer searchDataNumsAndInsertData() {\n userService.save(user);\n return 1;\n}"
        val mock = MockRestGuardClient()
        val finding = mock.find(endpoint("searchDataNumsAndInsertData", source)).single()
        val workflow = mock.executeWorkflow(finding)
        assertEquals(listOf("R1_METHOD_SEMANTICS"), workflow.policy.policyIds)
        assertTrue(workflow.timeline.any { it.label == "Re-analysis" })
        assertTrue(assertNotNull(workflow.plan).changes.single().after.contains("@PostMapping"))
    }

    @Test fun unmatchedApiIsNotDetected() {
        val mock = MockRestGuardClient()
        assertTrue(mock.find(endpoint("healthy", "@GetMapping(\"healthy\") void healthy() {} ")).isEmpty())
    }

    @Test fun crudyFixtureHasNoUnsafeAutomaticEdit() {
        val mock = MockRestGuardClient()
        val finding = mock.find(endpoint("getDataById", "@GetMapping(\"getDataById\") Object getDataById(){ return userService.getById(id); }"))
        assertTrue(finding.isEmpty()) // Endpoint path also must match; no broad positive.
    }

    @Test fun controlledCrudyFixtureProducesControllerAndServiceChanges() {
        val method = "@GetMapping(\"getUser\") public User getUser(@RequestParam(\"id\") Integer id) { return crudyDemoService.getUser(id); }"
        val endpoint = ApiEndpoint("user-service", "demo.CrudyDemoController", "getUser", "GET",
            "/crudy-demo/getUser", "sandbox/CrudyDemoController.java", 0, "getUser(java.lang.Integer)",
            listOf("demo.CrudyDemoService"), method)
        val service = "package demo; public class CrudyDemoService { public User getUser(Integer id) { return userMapper.selectById(id); } }"
        val context = CrudyContext(mapOf("demo.CrudyDemoController" to method, "demo.CrudyDemoService" to service),
            listOf(ContextSource("sandbox/CrudyDemoService.java", MockRestGuardClient.sha256(service))),
            listOf(RelatedServiceMethod("demo.CrudyDemoService", "getUser", "demo.CrudyDemoService",
                "sandbox/CrudyDemoService.java")), emptyList(),
            mapOf("demo.CrudyDemoService" to "sandbox/CrudyDemoService.java"))
        val mock = MockRestGuardClient()
        val finding = mock.find(endpoint, context).single()
        val workflow = mock.executeWorkflow(finding)
        assertEquals(listOf("R2_RESOURCE_URI_MODELING", "R14_LOGIC_PLACEMENT"), workflow.policy.policyIds)
        assertEquals(listOf(EditKind.METHOD, EditKind.MODIFY), assertNotNull(workflow.plan).changes.map { it.kind })
        assertTrue(workflow.plan!!.changes[0].after.contains("PathVariable"))
        assertTrue(workflow.plan!!.changes[1].after.contains("getUserDetails(Integer id)"))
    }
}
