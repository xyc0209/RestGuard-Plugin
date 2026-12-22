package org.restguard.idea

import com.google.gson.Gson
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.intellij.openapi.application.ApplicationManager
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.time.Duration
import java.nio.file.Path

/** Explicit Scan and Refactor calls to the independent Coordinator. Never called by inspections. */
class RealRestGuardClient(private val baseUrl: String = RestGuardSettings.get().state.backendUrl,
                          private val projectRoot: Path? = null) : RestGuardClient {
    private val gson = Gson()
    private val http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build()

    data class Readiness(val status: String, val detail: String)

    fun readiness(): Readiness {
        val request = HttpRequest.newBuilder(uri("/ready")).timeout(Duration.ofSeconds(120)).GET().build()
        val response = http.send(request, HttpResponse.BodyHandlers.ofString())
        val json = JsonParser.parseString(response.body()).asJsonObject
        if (json.string("protocol") != "restguard-phase-xiii-v1")
            return Readiness("unavailable", "Coordinator protocol mismatch")
        val components = json.getAsJsonObject("components")
        val failures = components?.entrySet()?.filter { it.value.asJsonObject.string("status") != "ready" }
            ?.joinToString("; ") { (name, value) -> "$name: ${value.asJsonObject.string("error")}" }.orEmpty()
        return if (response.statusCode() in 200..299 && json.string("status") == "ready" && failures.isEmpty())
            Readiness("ready", "All Agents and MCP tools passed")
        else Readiness("partial", failures.ifBlank { "Coordinator is not fully ready" })
    }

    fun health(): Boolean = readiness().status == "ready"

    fun scan(endpoint: ApiEndpoint, type: SmellType = SmellType.PRAD,
             crudyContext: CrudyContext? = null): SmellFinding? {
        if (type == SmellType.CRUDY) require(crudyContext?.complete == true) {
            "INCOMPLETE_CONTEXT: ${crudyContext?.unresolved?.joinToString("; ") ?: "Controller–Service context missing"}"
        }
        val request = mutableMapOf<String, Any>("smell_type" to smellName(type), "code_snippet" to endpoint.source)
        if (type == SmellType.CRUDY) {
            if (crudyContext!!.apiOnly) {
                request["api_only"] = true
                request["api_routes"] = endpoint.mappings.map { it.path }
            } else request["context"] = crudyContext.sources
        }
        val result = post("/scan", request)
        require(result.string("status") == "completed" && result.string("source") == "REAL_BACKEND") { "Invalid scan response" }
        val output = result.objectAt("analysis").objectAt("Output")
        val detected = output.string("detected")
        require(detected == "True" || detected == "False") { "Analysis missing detected status" }
        if (detected == "False") {
            require(output.string("Reason").isNotBlank()) { "Negative Analysis missing Reason" }
            return null
        }
        val issue = output.string("issue")
        val impact = output.string("impact")
        val solution = output.string("solution")
        require(issue.isNotBlank() && impact.isNotBlank() && solution.isNotBlank()) { "Positive Analysis is incomplete" }
        val analysis = AnalysisResult(true, issue, impact, solution)
        return SmellFinding(endpoint, type, issue, "REAL_${type}_${endpoint.sourceVersion.take(16)}", analysis,
            crudyContext?.versions.orEmpty(), crudyContext?.services.orEmpty(), crudyContext?.sources.orEmpty(),
            crudyContext?.files.orEmpty(), crudyContext?.apiOnly == true)
    }

    override fun analyze(finding: SmellFinding): AnalysisResult =
        finding.analysis ?: error("Real finding has no completed Scan analysis")

    override fun applyPolicy(finding: SmellFinding, analysis: AnalysisResult): PolicyResult =
        error("Policy runs only in the explicit backend refactor operation")

    override fun generateRefactoring(finding: SmellFinding, policy: PolicyResult): RefactoringPlan? =
        error("Refactor runs only in the explicit backend refactor operation")

    override fun executeWorkflow(finding: SmellFinding): WorkflowResult = executeWorkflow(finding, emptyMap())

    fun executeWorkflow(finding: SmellFinding, context: Map<String, String>): WorkflowResult {
        val analysis = analyze(finding)
        require(analysis.detected) { "Only a positive finding can be refactored" }
        val usedContext = if (finding.type == SmellType.CRUDY) finding.detectionContext else context
        if (finding.type == SmellType.CRUDY && !finding.apiOnly) require(usedContext.size > 1 && finding.contextFiles.isNotEmpty()) {
            "CRUDY Controller–Service context is incomplete; rescan"
        }
        val sourceFile = Path.of(finding.endpoint.filePath).toAbsolutePath().normalize()
        val root = projectRoot?.toRealPath()
        if (root != null) require(sourceFile.toRealPath().startsWith(root)) { "Finding source is outside selected project" }
        val before = finding.endpoint.source
        val relativePath = root?.relativize(sourceFile)?.toString()?.replace('\\', '/').orEmpty()
        val body = mapOf("smell_type" to smellName(finding.type),
            "analysis" to mapOf("Output" to mapOf("detected" to "True", "issue" to analysis.issue,
                "impact" to analysis.impact, "solution" to analysis.solution)),
            "api_method_source" to before, "context" to usedContext,
            "controller_only" to (finding.type == SmellType.CRUDY &&
                (finding.apiOnly || finding.relatedServices.any(RelatedServiceMethod::declaredInInterface))))
        val result = post("/refactor", body)
        val status = result.string("status")
        require(status in setOf("completed", "partial") && result.string("source") == "REAL_BACKEND") {
            "Refactoring failed: $status. ${result.string("error")}" 
        }
        val reanalysis = result.getAsJsonObject("reanalysis")?.getAsJsonObject("Output")
        if (status == "completed") require(reanalysis?.string("detected") == "False") {
            "Completed refactoring is missing negative re-analysis"
        }
        val remaining = if (status == "partial") {
            require(reanalysis?.string("detected") == "True") { "Partial result is missing positive re-analysis" }
            val issues = result.getAsJsonArray("remaining_smells")?.mapNotNull { item ->
                item.asJsonObject.string("issue").takeIf { it.isNotBlank() }
            }.orEmpty().ifEmpty { listOf(reanalysis.string("issue")) }
            require(issues.all { it.isNotBlank() }) { "Partial result is missing remaining issues" }
            issues
        } else emptyList()
        val iterationCount = result.getAsJsonArray("iterations")?.size() ?: 0
        require(iterationCount <= 3) { "Coordinator exceeded the bounded remediation loop" }
        val aggregatePolicy = result.objectAt("policy")
        val latestPolicy = result.getAsJsonObject("latest_policy") ?: aggregatePolicy
        fun parseIntents(policyObject: JsonObject): List<FixIntent> = policyObject.getAsJsonArray("fix_intents")?.map { item ->
            val value = item.asJsonObject
            val params = value.objectAt("params")
            FixIntent(value.string("policy"), value.string("action"), params.string("from"), params.string("to"))
        }.orEmpty()
        val allPolicyIds = aggregatePolicy.getAsJsonArray("policy_ids")?.map { it.asString }.orEmpty()
        val allIntents = parseIntents(aggregatePolicy)
        val policyIds = latestPolicy.getAsJsonArray("policy_ids")?.map { it.asString }.orEmpty()
        val intents = parseIntents(latestPolicy)
        val policy = PolicyResult(policyIds, intents)
        val after = result.objectAt("refactor").objectAt("Output").string("Code after refactoring")
        require(after.isNotBlank()) { "Refactor returned no API method" }
        val projectChanges = result.getAsJsonArray("project_file_changes")?.map { it.asJsonObject }.orEmpty()
        if (finding.type == SmellType.CRUDY &&
            (finding.apiOnly || finding.relatedServices.any(RelatedServiceMethod::declaredInInterface)))
            require(projectChanges.isEmpty()) { "Controller-only refactoring cannot modify Service files" }
        require(after != finding.endpoint.source || projectChanges.isNotEmpty()) { "Refactor returned no valid change" }
        val contextAfter = LinkedHashMap(usedContext)
        val changedFiles = mutableListOf<FileChange>()
        for (item in projectChanges) {
            require(finding.type == SmellType.CRUDY && root != null) { "Unexpected project file edit" }
            val name = item.string("class_name")
            val source = usedContext[name] ?: error("Refactor returned unrelated class $name")
            require(item.string("code_before") == source) { "Service source version differs from Scan" }
            val destination = item.string("code_after")
            val path = finding.contextFiles[name]?.let(Path::of)?.toRealPath()
                ?: error("Service source path unavailable: $name")
            require(path.startsWith(root) && path != sourceFile && path.toString().endsWith(".java")) {
                "Service change is outside selected project Java sources"
            }
            require(changedFiles.none { it.filePath == path.toString() && it.before == source }) {
                "Duplicate Service method change"
            }
            contextAfter[name] = destination
            val method = finding.relatedServices.singleOrNull { it.contextKey == name }
            changedFiles += if (method == null) FileChange(path.toString(), SourceDigest.sha256(source), source,
                destination, EditKind.MODIFY) else FileChange(path.toString(), SourceDigest.sha256(source), source,
                destination, EditKind.METHOD, method.method)
        }
        if (finding.type == SmellType.CRUDY && !finding.apiOnly) {
            val controllerNames = usedContext.filter { (name, source) ->
                source.contains(before) && (name.substringAfterLast('.').endsWith("Controller") ||
                    source.contains("@RestController"))
            }.keys
            require(controllerNames.size == 1) { "Target API is not uniquely located in Controller context" }
            val controllerName = controllerNames.single()
            val excerpt = usedContext.getValue(controllerName)
            require(excerpt.contains(before)) { "Controller context no longer matches target API" }
            contextAfter[controllerName] = excerpt.replaceFirst(before, after)
        }
        val scoreBefore = if (finding.type == SmellType.CRUDY) crudyScoreInput(before, usedContext) else before
        val scoreAfter = if (finding.type == SmellType.CRUDY) crudyScoreInput(after, contextAfter) else after
        val scorePayload = result.get("score")?.takeUnless { it.isJsonNull }?.asJsonObject
        val parsedQuality = scorePayload?.let { runCatching { QualityAssessment.fromCoordinator(it, scoreBefore, scoreAfter) } }
        val quality = parsedQuality?.getOrNull()
        val qualityError = parsedQuality?.exceptionOrNull()?.message
            ?: result.string("score_error").takeIf { it.isNotBlank() }
            ?: if (scorePayload == null) "Coordinator did not return a Assurance Agent evaluation" else null
        val proposedMethod = Regex("@(Get|Post|Put|Patch|Delete)Mapping").find(after)?.groupValues?.get(1)?.uppercase().orEmpty()
        val approvedMethod = allIntents.firstOrNull { it.action == "REMAP_HTTP_METHOD" &&
            (it.from.isBlank() || it.from.equals(finding.endpoint.httpMethod, ignoreCase = true)) &&
            it.to.equals(proposedMethod, ignoreCase = true) }?.to.orEmpty()
        val policyAllowsMethodChange = proposedMethod != finding.endpoint.httpMethod &&
            allPolicyIds.contains("R1_METHOD_SEMANTICS") && approvedMethod.isNotBlank()
        // A model may quote a nearby commented mapping as "from". R2's explicit
        // RENAME_URI action authorizes a route edit for this one API; SafeEdits still
        // rejects HTTP-method and unrelated annotation changes during Apply.
        val policyAllowsRouteChange = allPolicyIds.contains("R2_RESOURCE_URI_MODELING") &&
            allIntents.any { it.policy == "R2_RESOURCE_URI_MODELING" && it.action == "RENAME_URI" }
        val changes = mutableListOf(FileChange(finding.endpoint.filePath, SourceDigest.sha256(before), before,
            after, EditKind.METHOD, finding.endpoint.method, policyAllowsMethodChange, approvedMethod,
            policyAllowsRouteChange))
        changes += changedFiles
        val newFiles = result.getAsJsonArray("new_files")
        if (finding.apiOnly) require(newFiles == null || newFiles.size() == 0) {
            "API-only refactoring cannot create project classes"
        }
        if (newFiles != null && newFiles.size() > 0) {
            require(root != null) { "New files require a project root" }
            val modulePrefix = relativePath.substringBefore("src/main/java/")
            for (entry in newFiles) {
                val proposed = entry.asJsonObject
                val newClass = proposed.string("class_name")
                val path = if (newClass.isNotBlank()) {
                    require(newClass.matches(Regex("[A-Za-z_$][A-Za-z0-9_$]*(?:\\.[A-Za-z_$][A-Za-z0-9_$]*)+"))) {
                        "Invalid new class name"
                    }
                    val ownerPackage = finding.endpoint.controller.substringBeforeLast('.')
                    val projectPackage = ownerPackage.removeSuffix(".controller")
                    require(newClass.startsWith("$projectPackage.") &&
                        newClass != finding.endpoint.controller) { "New class is outside the Controller module package" }
                    Path.of(modulePrefix).resolve("src/main/java")
                        .resolve(newClass.replace('.', '/') + ".java")
                } else Path.of(proposed.string("path"))
                require(!path.isAbsolute && !path.toString().contains(':')) { "Invalid new file path" }
                val normalized = root.resolve(path).normalize()
                require(normalized.startsWith(root) && root.relativize(normalized).toString().replace('\\', '/').startsWith(modulePrefix + "src/main/java/")) {
                    "New file is outside the selected module Java source root"
                }
                require(normalized.toString().endsWith(".java")) { "New file is not Java" }
                val content = proposed.string("content")
                require(content.isNotBlank()) { "New file content is empty" }
                changes += FileChange(normalized.toString(), "", "", content, EditKind.CREATE)
            }
        }
        val behaviorWarning = if (before.contains("userService.save(") && !after.contains("userService.save("))
            "The proposal removes userService.save; verify the business behavior and callers manually. " else ""
        val plan = RefactoringPlan(changes,
            "Real independent Agents proposal: one API method edit, ${changedFiles.size} related Service file edits, " +
                "${changes.count { it.kind == EditKind.CREATE }} new files. " +
                behaviorWarning +
                if (remaining.isEmpty()) "Review all Diffs and API compatibility before Apply."
                else "After $iterationCount rounds, ${finding.type} remains. Review the remaining issues below; applying this proposal requires manual follow-up.")
        return WorkflowResult(finding, analysis, policy, plan,
            listOf(WorkflowStep("Analysis", "REAL_BACKEND", analysis.issue),
                WorkflowStep("Policy", "REAL_BACKEND", policyIds.joinToString().ifBlank { "No supported rule selected" }),
                WorkflowStep("Refactor", "REAL_BACKEND", "Structured model output validated"),
                WorkflowStep("Re-analysis", if (remaining.isEmpty()) "PASSED" else "REMAINING",
                    if (remaining.isEmpty()) "Smell eliminated after $iterationCount round(s): ${finding.type} not detected"
                    else "Smell remains after $iterationCount round(s): ${remaining.joinToString("; ")}"),
                WorkflowStep("Assurance", "NOT RUN", "Maven verification requires Apply")),
            remaining.isEmpty(), remaining, iterationCount,
            quality = if (newFiles == null || newFiles.size() == 0) quality else null,
            qualityError = if (newFiles == null || newFiles.size() == 0) qualityError else
                "Generated classes changed the evaluated code scope; quality scores are not directly comparable",
            scoreRaw = scorePayload?.toString(), scoreInputBefore = scoreBefore, scoreInputAfter = scoreAfter)
    }

    private fun crudyScoreInput(method: String, context: Map<String, String>): String =
        (listOf("TARGET CONTROLLER API METHOD (judge this API only):\n$method") +
            context.map { (name, source) -> "RELATED PROJECT SOURCE [$name]:\n$source" }).joinToString("\n\n")

    private fun smellName(type: SmellType) = if (type == SmellType.PRAD) "Poor REST API Design" else "CRUDY Interface"

    private fun get(path: String): JsonObject {
        val request = HttpRequest.newBuilder(uri(path)).timeout(Duration.ofSeconds(10)).GET().build()
        return send(request)
    }

    private fun post(path: String, body: Any): JsonObject {
        val configured = ApplicationManager.getApplication()?.getService(RestGuardSettings::class.java)?.state
        val timeout = if (path == "/scan") configured?.analysisTimeoutSeconds ?: 180
            else configured?.refactorTimeoutSeconds ?: 900
        val request = HttpRequest.newBuilder(uri(path)).timeout(Duration.ofSeconds(timeout.toLong().coerceAtLeast(1)))
            .header("Content-Type", "application/json; charset=utf-8")
            .POST(HttpRequest.BodyPublishers.ofString(gson.toJson(body))).build()
        return send(request)
    }

    private fun uri(path: String): URI {
        val base = URI.create(baseUrl.trimEnd('/'))
        require(base.scheme in setOf("http", "https") && base.host != null) { "Invalid backend URL" }
        require(base.host in setOf("127.0.0.1", "localhost", "::1")) { "Coordinator must be local" }
        return URI.create(baseUrl.trimEnd('/') + path)
    }

    private fun send(request: HttpRequest): JsonObject {
        val response = http.send(request, HttpResponse.BodyHandlers.ofString())
        val body = JsonParser.parseString(response.body()).asJsonObject
        require(response.statusCode() in 200..299) {
            "RestGuard Coordinator HTTP ${response.statusCode()}" +
                body.string("stage").takeIf { it.isNotBlank() }?.let { " (stage=$it)" }.orEmpty() +
                ": ${body.string("error").take(300)}"
        }
        return body
    }

    private fun JsonObject.objectAt(name: String): JsonObject = getAsJsonObject(name) ?: error("Missing $name")
    private fun JsonObject.string(name: String): String = get(name)?.takeUnless { it.isJsonNull }?.asString.orEmpty()
}
