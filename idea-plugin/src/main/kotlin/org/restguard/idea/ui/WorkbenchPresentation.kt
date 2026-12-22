package org.restguard.idea.ui

import org.restguard.idea.*
import java.nio.file.Files
import java.nio.file.Path
import java.time.Duration

data class ProjectIdentity(val description: String, val declaredMavenModules: Int?) {
    companion object {
        fun discover(root: String?): ProjectIdentity {
            val pom = root?.let { runCatching { Path.of(it).resolve("pom.xml") }.getOrNull() }
            if (pom == null || !Files.isRegularFile(pom)) return ProjectIdentity("Maven project not detected", null)
            val source = runCatching { Files.readString(pom) }.getOrDefault("")
            val count = Regex("<module>\\s*[^<]+\\s*</module>").findAll(source).count()
            return ProjectIdentity(if (source.contains("spring-cloud", true)) "Spring Cloud · Maven project" else "Maven project", count)
        }
    }
}

data class OverviewSnapshot(
    val controllers: Int, val apis: Int, val scannedModules: Int,
    val prad: Int?, val crudy: Int?, val evaluated: Boolean
) {
    companion object {
        fun from(state: RestGuardUiState): OverviewSnapshot = OverviewSnapshot(
            state.endpoints.map { it.identity.moduleId to it.identity.qualifiedClass }.distinct().size,
            state.endpoints.map(ApiEndpoint::identity).distinct().size,
            state.endpoints.map { it.module }.distinct().size,
            if (state.currentSession?.status == ScanStatus.COMPLETED && state.currentSmellType == SmellType.PRAD)
                state.findings.count { it.type == SmellType.PRAD } else null,
            if (state.currentSession?.status == ScanStatus.COMPLETED && state.currentSmellType == SmellType.CRUDY)
                state.findings.count { it.type == SmellType.CRUDY } else null,
            state.currentSession?.status == ScanStatus.COMPLETED
        )
    }
}

/** A clean result is shown only for a completed scan in the currently selected scope. */
data class CleanScanMessage(val title: String, val detail: String, val healthy: Boolean) {
    companion object {
        fun from(state: RestGuardUiState): CleanScanMessage? {
            val session = state.currentSession ?: return null
            if (session.status != ScanStatus.COMPLETED || session.detectionFailed != 0 ||
                state.endpoints.isEmpty() || state.findings.isNotEmpty()) return null
            val single = state.currentScope is ScanScope.SingleApi && state.endpoints.size == 1
            val smell = if (state.currentSmellType == SmellType.PRAD) "PRAD" else "CRUDY"
            val method = state.endpoints.singleOrNull()?.let { "${it.controller.substringAfterLast('.')}#${it.signature}" }
            return if (single) CleanScanMessage("✅ Selected API healthy for $smell",
                "Live Analysis found no $smell smell in $method.", true)
            else CleanScanMessage("✅ No $smell findings in this scan",
                "Live Analysis completed for ${state.endpoints.size} REST APIs.", true)
        }
    }
}

/** The workflow's Assurance row reports Maven verification for the displayed applied task. */
internal fun assuranceMavenStep(state: RestGuardUiState, step: WorkflowStep): WorkflowStep {
    if (step.label != "Assurance") return step
    val applied = state.appliedWorkflow
    if (applied == null || applied.taskId != state.workflow?.taskId) {
        return step.copy(status = "NOT RUN", detail = "Maven verification requires Apply.")
    }
    val results = listOf(state.compile, state.test)
    val passed = results.all { it?.status == "PASSED" && it?.exitCode == 0 }
    val failed = results.any { it != null &&
        (it.status in setOf("FAILED", "TIMEOUT") || it.exitCode != null && it.exitCode != 0) }
    return when {
        passed -> step.copy(status = "MAVEN_PASSED",
            detail = "Maven verification passed after refactoring.")
        failed -> step.copy(status = "MAVEN_FAILED",
            detail = "Maven verification failed after refactoring; see Verification.")
        else -> step.copy(status = "NOT RUN",
            detail = "Run Maven compile and test after applying the refactoring.")
    }
}

data class RefactoringSnapshot(
    val title: String, val issue: String, val evidenceCode: String?,
    val beforeMethod: String?, val afterMethod: String?, val warning: String?,
    val policyLines: List<String>
) {
    companion object {
        fun from(finding: SmellFinding, workflow: WorkflowResult?): RefactoringSnapshot {
            val remap = workflow?.policy?.fixIntents?.firstOrNull { it.action == "REMAP_HTTP_METHOD" }
            val mentionedCall = Regex("[A-Za-z_][A-Za-z0-9_]*Service\\.[A-Za-z_][A-Za-z0-9_]*")
                .find(finding.evidence)?.value
            val code = mentionedCall?.let { Regex(Regex.escape(it) + "\\([^;\\n]*?\\)").find(finding.endpoint.source)?.value }
            val lines = workflow?.policy?.fixIntents.orEmpty().map {
                val action = "${it.policy} · ${it.action}"
                if (it.from.isNotBlank() && it.to.isNotBlank()) "$action · ${it.from} → ${it.to}" else action
            }
            val plan = workflow?.plan
            val methodChange = plan?.changes?.firstOrNull { it.kind == EditKind.METHOD || it.methodAfter != null }
            val mapping = Regex("@(Get|Post|Put|Patch|Delete)Mapping\\s*\\(\\s*(?:value\\s*=\\s*)?\"([^\"]*)\"")
            val oldMapping = mapping.find(methodChange?.originalMethod ?: finding.endpoint.source)
            val newMapping = methodChange?.proposedMethod?.let(mapping::find)
            val beforeVerb = if (methodChange != null) oldMapping?.groupValues?.get(1)?.uppercase() else remap?.from
            val afterVerb = if (methodChange != null) newMapping?.groupValues?.get(1)?.uppercase() else remap?.to
            val warning = when {
                plan == null -> null
                beforeVerb != null && afterVerb != null && beforeVerb != afterVerb ->
                    "HTTP clients may need to change request method; behavior consistency has not been verified."
                oldMapping != null && newMapping != null && oldMapping.groupValues[2] != newMapping.groupValues[2] ->
                    "HTTP route changed; clients may need updating. Behavior consistency has not been verified."
                else -> "Behavior consistency has not been verified."
            }
            return RefactoringSnapshot(
                if (finding.type == SmellType.PRAD) "Poor REST API Design" else "CRUDY Interface",
                workflow?.analysis?.issue ?: finding.evidence,
                code,
                beforeVerb,
                afterVerb,
                warning,
                lines
            )
        }
    }
}

enum class CheckState(val label: String) {
    PASSED("✅ Passed"), PARTIAL("Partial"), FAILED("Failed"), NOT_RUN("Not run"),
    TESTS_NOT_RUN("Tests not run"), UNAVAILABLE("Unavailable"), SIMULATED("Simulated"),
    RUNNING("Running"), CANCELLED("Cancelled"), IMPROVED("✅ Improved"),
    NO_IMPROVEMENT("No improvement"), STALE("Stale"), SKIPPED("Skipped")
}

data class VerificationCheck(val name: String, val state: CheckState, val summary: String, val details: String? = null,
                             val historical: Boolean = false)
data class SourceError(val file: String, val line: Int)
data class VerificationSnapshot(
    val overall: CheckState, val explanation: String, val checks: List<VerificationCheck>,
    val firstFailure: String?, val sourceError: SourceError?
) {
    companion object {
        fun from(state: RestGuardUiState, readSource: (Path) -> String? = { path ->
            runCatching { Files.readString(path) }.getOrNull()
        }): VerificationSnapshot {
            val compile = state.compile; val test = state.test
            val task = state.appliedWorkflow ?: state.workflow?.takeIf { it.finding == state.selected }
            val methodChange = task?.plan?.changes?.firstOrNull { it.kind == EditKind.METHOD || it.methodAfter != null }
            val score = task?.quality
            val sourcePath = task?.let(state::workflowSourcePath)
            val currentText = sourcePath?.let(readSource)
            val currentFileVersion = currentText?.let(SourceDigest::sha256)
            val expectedFileVersion = if (state.appliedWorkflow?.taskId == task?.taskId)
                state.appliedFileVersion else state.workflowFileVersion
            val expected = if (state.appliedWorkflow?.taskId == task?.taskId) methodChange?.proposedMethod else methodChange?.originalMethod
            val taskStale = task != null && (state.revertedTaskId == task.taskId ||
                state.crudyContextStale(task, readSource) ||
                (task.finding.analysis != null && (methodChange == null || sourcePath == null ||
                    expected == null || currentText?.contains(expected) != true ||
                    expectedFileVersion == null || currentFileVersion != expectedFileVersion)))
            val scoreStale = taskStale || (score != null && methodChange != null &&
                (score.beforeVersion != SourceDigest.sha256(task.scoreInputBefore ?: methodChange.originalMethod) ||
                    score.afterVersion != SourceDigest.sha256(task.scoreInputAfter ?:
                        (methodChange.scoredMethodAfter ?: methodChange.proposedMethod))))
            fun mavenCheck(name: String, result: MavenResult?, goal: String): VerificationCheck {
                if (result == null) return VerificationCheck(name, CheckState.NOT_RUN, "Run Maven $goal to collect real evidence")
                val mapped = when (result.status) {
                    "PASSED" -> CheckState.PASSED
                    "FAILED", "TIMEOUT" -> CheckState.FAILED
                    "UNAVAILABLE" -> CheckState.UNAVAILABLE
                    "CANCELLED" -> CheckState.CANCELLED
                    else -> CheckState.NOT_RUN
                }
                val summary = when (mapped) {
                    CheckState.PASSED -> "Maven clean $goal · exit ${result.exitCode}" +
                        if (goal == "test") " · All tests passed" else ""
                    CheckState.FAILED -> "Maven clean $goal failed · exit ${result.exitCode ?: "n/a"}"
                    CheckState.UNAVAILABLE -> "Maven executable unavailable; open Settings"
                    else -> "Maven clean $goal · ${result.status.lowercase()}"
                }
                val testExecutionNote = if (goal == "test" && mapped == CheckState.PASSED) when {
                    MavenVerifier.testsNotRun(result.output) -> "\nTests skipped or no tests ran"
                    !MavenVerifier.testsExecuted(result.output) -> "\nTest execution count not confirmed"
                    else -> ""
                } else ""
                return VerificationCheck(name, mapped, summary,
                    "${result.command.joinToString(" ")}\nWorking directory: ${result.directory}\n" +
                        "JAVA_HOME: ${result.javaHome ?: "Not recorded"}\nOutput charset: ${result.outputCharset}\n" +
                        "Exit: ${result.exitCode ?: "n/a"} · ${Duration.between(result.started, result.ended).seconds}s" +
                        testExecutionNote)
            }
            val recheck = task?.timeline?.lastOrNull { it.label == "Re-analysis" }
            val recheckCheck = when {
                task == null || recheck == null -> if (state.workflowError?.contains("stage=reanalysis") == true)
                    VerificationCheck("Target Smell Re-check", CheckState.UNAVAILABLE, state.workflowError!!)
                else VerificationCheck("Target Smell Re-check", CheckState.NOT_RUN, "No post-refactoring analysis result")
                taskStale && task.finding.type == SmellType.CRUDY ->
                    VerificationCheck("Target Smell Re-check", CheckState.STALE,
                        "Controller or Service source changed; rescan this API")
                taskStale -> VerificationCheck("Target Smell Re-check", when {
                    recheck.status == "PASSED" && task.remediationComplete -> CheckState.PASSED
                    recheck.status == "REMAINING" && !task.remediationComplete -> CheckState.FAILED
                    recheck.status == "SIMULATED" -> CheckState.SIMULATED
                    else -> CheckState.UNAVAILABLE
                },
                    "Recorded result: ${when (recheck.status) {
                        "PASSED" -> "Smell eliminated"
                        "REMAINING" -> "Smell remains"
                        else -> recheck.status
                    }}",
                    "Last re-analysis for this task:\n${recheck.detail}",
                    historical = true)
                recheck.status == "PASSED" && task.remediationComplete ->
                    VerificationCheck("Target Smell Re-check", CheckState.PASSED, recheck.detail)
                recheck.status == "REMAINING" && !task.remediationComplete ->
                    VerificationCheck("Target Smell Re-check", CheckState.FAILED, recheck.detail)
                recheck.status == "SIMULATED" ->
                    VerificationCheck("Target Smell Re-check", CheckState.SIMULATED, recheck.detail)
                recheck.status == "FAILED" || recheck.status == "UNAVAILABLE" ->
                    VerificationCheck("Target Smell Re-check", CheckState.UNAVAILABLE, recheck.detail)
                else -> VerificationCheck("Target Smell Re-check", CheckState.UNAVAILABLE, "Re-analysis evidence is incomplete")
            }
            val qualityCheck = when {
                task == null -> VerificationCheck("Quality Improvement", CheckState.UNAVAILABLE, "Assurance Agent has not run")
                score == null -> VerificationCheck("Quality Improvement", CheckState.UNAVAILABLE,
                    task.qualityError ?: "Assurance Agent result unavailable")
                scoreStale && task.finding.type == SmellType.CRUDY ->
                    VerificationCheck("Quality Improvement", CheckState.STALE,
                        "Controller or Service source changed; score applies to an earlier version")
                scoreStale -> VerificationCheck("Quality Improvement",
                    if (score.improved.isEmpty()) CheckState.NO_IMPROVEMENT else CheckState.IMPROVED,
                    if (score.improved.isEmpty()) "Recorded result: No improvement"
                    else "Recorded result: ${score.improved.size} quality attributes improved",
                    if (score.improved.isEmpty()) "No quality improvement detected in the recorded comparison"
                    else score.improved.joinToString("\n", transform = QualityMetric::display),
                    historical = true)
                score.improved.isEmpty() -> VerificationCheck("Quality Improvement", CheckState.NO_IMPROVEMENT,
                    "No quality improvement detected")
                else -> VerificationCheck("Quality Improvement", CheckState.IMPROVED,
                    "${score.improved.size} quality attributes improved",
                    score.improved.joinToString("\n", transform = QualityMetric::display))
            }
            val checks = listOf(
                mavenCheck("Compilation", compile, "compile"),
                mavenCheck("Maven Test", test, "test"),
                recheckCheck,
                qualityCheck,
                VerificationCheck("Other Smell Check",
                    if (task?.finding?.type == SmellType.CRUDY) CheckState.SKIPPED else CheckState.PASSED, "")
            )
            val overall = when {
                checks.take(2).any { it.state == CheckState.FAILED } -> CheckState.FAILED
                state.appliedWorkflow == null || checks.take(2).none { it.state == CheckState.PASSED } -> CheckState.NOT_RUN
                checks.take(2).all { it.state == CheckState.PASSED } && recheckCheck.state == CheckState.PASSED -> CheckState.PASSED
                else -> CheckState.PARTIAL
            }
            val explanation = when (overall) {
                CheckState.FAILED -> "Build verification failed. Inspect the first error and full Maven log."
                CheckState.NOT_RUN -> if (state.appliedWorkflow == null) "No source edit is associated with this verification session." else "Run Maven compile and tests after the source edit."
                else -> if (checks[0].state == CheckState.PASSED && checks[1].state == CheckState.PASSED)
                    "Maven compile and test commands succeeded. Check the Maven Test detail for skipped tests; quality scores do not prove behavior equivalence."
                else "Compilation alone does not establish test correctness or behavioral equivalence."
            }
            val failedResult = listOfNotNull(compile, test).firstOrNull { it.status in setOf("FAILED", "TIMEOUT") }
            val failure = failedResult?.output?.lineSequence()?.firstOrNull { it.contains("[ERROR]") && !it.trim().endsWith("[ERROR]") }
                ?.trim()?.take(400)
            val sourceError = failedResult?.output?.let { output ->
                Regex("((?:[A-Za-z]:[\\\\/]|/)[^\\r\\n]*?\\.java):\\[(\\d+),\\d+]")
                    .find(output)?.let { SourceError(it.groupValues[1], it.groupValues[2].toInt()) }
            }
            return VerificationSnapshot(overall, explanation, checks, failure, sourceError)
        }
    }
}
