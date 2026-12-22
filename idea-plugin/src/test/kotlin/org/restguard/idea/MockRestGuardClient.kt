package org.restguard.idea

import java.security.MessageDigest

class MockRestGuardClient : RestGuardClient {
    fun find(endpoint: ApiEndpoint, context: CrudyContext? = null): List<SmellFinding> = buildList {
        if (endpoint.controller.endsWith("UserController") && endpoint.method == "searchDataNumsAndInsertData" &&
            endpoint.httpMethod == "GET" && endpoint.path.endsWith("searchDataNums") && endpoint.source.contains("userService.save(user)"))
            add(SmellFinding(endpoint, SmellType.PRAD, "GET endpoint writes User through userService.save", "PMC_PRAD_1"))
        if (endpoint.controller.endsWith("UserController") && endpoint.method == "getDataById" &&
            endpoint.path.endsWith("getDataById") && endpoint.source.contains("userService.getById(id)") && endpoint.serviceTypes.any { it.endsWith("UserService") })
            add(SmellFinding(endpoint, SmellType.CRUDY, "Controller delegates getById directly to UserService; MOCK candidate, service body not semantically verified", "PMC_CRUDY_1"))
        if (endpoint.controller.endsWith("CrudyDemoController") && endpoint.method == "getUser" &&
            endpoint.path.endsWith("getUser") && context?.complete == true &&
            context.sources.values.any { it.contains("return userMapper.selectById(id);") })
            add(SmellFinding(endpoint, SmellType.CRUDY,
                "CRUD verb endpoint delegates directly to a one-operation Service method", "PMC_CRUDY_2",
                contextSources = context.versions, relatedServices = context.services,
                detectionContext = context.sources, contextFiles = context.files))
    }
    override fun analyze(finding: SmellFinding): AnalysisResult = when (finding.fixtureId) {
        "PMC_PRAD_1" -> AnalysisResult(true, finding.evidence, "GET request has a write side effect", "Change GET mapping to POST; keep route and response for this controlled demo")
        "PMC_CRUDY_1" -> AnalysisResult(true, finding.evidence, "Fine-grained CRUD endpoint", "Review Controller and Service boundary; no automatic semantic repair available")
        "PMC_CRUDY_2" -> AnalysisResult(true, finding.evidence, "Operation-oriented endpoint with an anemic Service method",
            "Use a resource URI and put identifier validation in the reached Service")
        else -> AnalysisResult(false, "NOT_EVALUATED", "", "")
    }
    override fun applyPolicy(finding: SmellFinding, analysis: AnalysisResult): PolicyResult =
        if (finding.fixtureId == "PMC_PRAD_1" && analysis.detected)
            PolicyResult(listOf("R1_METHOD_SEMANTICS"), listOf(FixIntent("R1_METHOD_SEMANTICS", "REMAP_HTTP_METHOD", "GET", "POST")))
        else if (finding.fixtureId == "PMC_CRUDY_2" && analysis.detected)
            PolicyResult(listOf("R2_RESOURCE_URI_MODELING", "R14_LOGIC_PLACEMENT"), listOf(
                FixIntent("R2_RESOURCE_URI_MODELING", "RENAME_URI", "getUser", "/users/{id}"),
                FixIntent("R14_LOGIC_PLACEMENT", "JUDGE_LOGIC_FROM_CONTROLLER&SERVICE", "", "")))
        else PolicyResult(emptyList(), emptyList())

    override fun generateRefactoring(finding: SmellFinding, policy: PolicyResult): RefactoringPlan? {
        if (finding.fixtureId == "PMC_CRUDY_2" &&
            policy.policyIds.containsAll(listOf("R2_RESOURCE_URI_MODELING", "R14_LOGIC_PLACEMENT"))) {
            val before = finding.endpoint.source
            if (!before.contains("@GetMapping(\"getUser\")") ||
                !before.contains("@RequestParam(\"id\")") ||
                !before.contains("crudyDemoService.getUser(id)")) return null
            val serviceName = finding.detectionContext.keys.singleOrNull { it.endsWith(".CrudyDemoService") } ?: return null
            val serviceBefore = finding.detectionContext.getValue(serviceName)
            val servicePath = finding.contextFiles[serviceName] ?: return null
            if (!serviceBefore.contains("public User getUser(Integer id)") ||
                serviceBefore.contains("getUserDetails(Integer id)")) return null
            val after = before.replaceFirst("@GetMapping(\"getUser\")", "@GetMapping(\"/users/{id}\")")
                .replaceFirst("@RequestParam(\"id\")", "@org.springframework.web.bind.annotation.PathVariable(\"id\")")
                .replaceFirst("crudyDemoService.getUser(id)", "crudyDemoService.getUserDetails(id)")
            val insertion = """

    public User getUserDetails(Integer id) {
        if (id == null || id <= 0) {
            return null;
        }
        return userMapper.selectById(id);
    }
""".trimEnd()
            val closing = serviceBefore.lastIndexOf('}')
            if (closing < 0) return null
            val serviceAfter = serviceBefore.substring(0, closing) + insertion + "\n}" + serviceBefore.substring(closing + 1)
            return RefactoringPlan(listOf(
                FileChange(finding.endpoint.filePath, sha256(before), before, after, EditKind.METHOD,
                    finding.endpoint.method, allowRouteChange = true),
                FileChange(servicePath, sha256(serviceBefore), serviceBefore, serviceAfter, EditKind.MODIFY)),
                "Deterministic CRUDY demo: resource route and reached Service implementation; verify callers and behavior")
        }
        if (finding.fixtureId != "PMC_PRAD_1" || "R1_METHOD_SEMANTICS" !in policy.policyIds) return null
        val before = finding.endpoint.source
        val marker = "@GetMapping(\"searchDataNums\")"
        if (before.count { it == '@' } < 1 || before.split(marker).size != 2) return null
        val after = before.replaceFirst(marker, "@PostMapping(\"searchDataNums\")")
        return RefactoringPlan(listOf(FileChange(finding.endpoint.filePath, sha256(before), before, after,
            EditKind.METHOD, finding.endpoint.method, true, "POST")),
            "MOCK fixture: replace only the matched method annotation; HTTP clients may need updating")
    }
    override fun executeWorkflow(finding: SmellFinding): WorkflowResult {
        val analysis = analyze(finding)
        val policy = applyPolicy(finding, analysis)
        val plan = generateRefactoring(finding, policy)
        val timeline = mutableListOf(
            WorkflowStep("Analysis", "SIMULATED", analysis.issue),
            WorkflowStep("Policy", "SIMULATED", policy.policyIds.joinToString()),
            WorkflowStep("Refactor", if (plan == null) "UNSUPPORTED" else "SIMULATED", plan?.description ?: "Manual review required"),
            WorkflowStep("Re-analysis", "SIMULATED", if (plan == null) "NOT EVALUATED" else "Fixture annotation no longer matches after planned edit")
        )
        if (finding.type == SmellType.CRUDY) timeline += WorkflowStep("PRAD secondary check", "SIMULATED", "No refactoring plan; secondary check not run")
        timeline += WorkflowStep("Assurance", "NOT RUN", "Maven compile and test must run after a real source edit")
        return WorkflowResult(finding, analysis, policy, plan, timeline)
    }
    companion object {
        fun sha256(value: String): String = MessageDigest.getInstance("SHA-256")
            .digest(value.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
    }
}
