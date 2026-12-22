package org.restguard.idea

import java.nio.file.Path

data class ApiIdentity(val moduleId: String, val sourceFile: String, val qualifiedClass: String, val javaSignature: String)
data class EndpointMapping(val httpMethod: String, val path: String)

data class ApiEndpoint(
    val module: String, val controller: String, val method: String,
    val httpMethod: String, val path: String, val filePath: String,
    val offset: Int, val signature: String, val serviceTypes: List<String>,
    val source: String,
    val mappings: List<EndpointMapping> = listOf(EndpointMapping(httpMethod, path)),
    val methodNameOffset: Int = offset
) {
    val identity: ApiIdentity get() = ApiIdentity(module,
        Path.of(filePath).toAbsolutePath().normalize().toString(), controller, signature)
    val sourceVersion: String get() = SourceDigest.sha256(source)
}

enum class SmellType { PRAD, CRUDY }
data class SmellFinding(val endpoint: ApiEndpoint, val type: SmellType, val evidence: String, val fixtureId: String,
                        val analysis: AnalysisResult? = null, val contextSources: List<ContextSource> = emptyList(),
                        val relatedServices: List<RelatedServiceMethod> = emptyList(),
                        val detectionContext: Map<String, String> = emptyMap(),
                        val contextFiles: Map<String, String> = emptyMap(),
                        val apiOnly: Boolean = false) {
    val identity: FindingIdentity get() = FindingIdentity(endpoint.identity, type, fixtureId)
    override fun toString(): String = "${if (analysis == null) "MOCK" else "REAL"} $type · ${endpoint.module} / ${endpoint.controller.substringAfterLast('.')}#${endpoint.method} · ${endpoint.path}"
}
data class FindingIdentity(val api: ApiIdentity, val type: SmellType, val instanceId: String)
data class AnalysisResult(val detected: Boolean, val issue: String, val impact: String, val solution: String)
data class ContextSource(val path: String, val sha256: String)
data class RelatedServiceMethod(val serviceClass: String, val method: String, val implementationClass: String?,
                                val sourcePath: String, val declaredInInterface: Boolean = false,
                                val contextKey: String = "")
data class FixIntent(val policy: String, val action: String, val from: String, val to: String)
data class PolicyResult(val policyIds: List<String>, val fixIntents: List<FixIntent>)
enum class EditKind { METHOD, MODIFY, CREATE, TEXT }
data class RouteRewrite(val from: String, val to: String)
data class FileChange(val filePath: String, val expectedSha256: String, val before: String, val after: String,
                      val kind: EditKind = EditKind.METHOD, val targetMethod: String = "",
                      val allowHttpMethodChange: Boolean = false, val approvedHttpMethodAfter: String = "",
                      val allowRouteChange: Boolean = false,
                      val methodBefore: String? = null, val methodAfter: String? = null,
                      val scoredMethodAfter: String? = null,
                      val routeRewrites: List<RouteRewrite> = emptyList(), val routeRevert: Boolean = false) {
    val originalMethod: String get() = methodBefore ?: before
    val proposedMethod: String get() = methodAfter ?: after
}
data class RefactoringPlan(val changes: List<FileChange>, val description: String)
data class WorkflowStep(val label: String, val status: String, val detail: String)
data class WorkflowResult(
    val finding: SmellFinding, val analysis: AnalysisResult, val policy: PolicyResult,
    val plan: RefactoringPlan?, val timeline: List<WorkflowStep>,
    val remediationComplete: Boolean = true, val remainingIssues: List<String> = emptyList(),
    val iterationCount: Int = 0,
    val taskId: String = java.util.UUID.randomUUID().toString(),
    val quality: QualityAssessment? = null,
    val qualityError: String? = null,
    val scoreRaw: String? = null,
    val scoreInputBefore: String? = null, val scoreInputAfter: String? = null
)

interface RestGuardClient {
    fun analyze(finding: SmellFinding): AnalysisResult
    fun applyPolicy(finding: SmellFinding, analysis: AnalysisResult): PolicyResult
    fun generateRefactoring(finding: SmellFinding, policy: PolicyResult): RefactoringPlan?
    fun executeWorkflow(finding: SmellFinding): WorkflowResult
}
