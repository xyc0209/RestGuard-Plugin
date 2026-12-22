package org.restguard.idea.ui

import org.restguard.idea.*
import java.nio.file.Files
import java.nio.file.Path
import java.time.Instant

data class LogEntry(val at: Instant, val task: String, val level: String, val message: String)

/** The one session shared by all Tool Window pages. No Swing component owns business state. */
class RestGuardUiState(private val projectPath: String?) {
    var currentScope: ScanScope = ScanScope.WholeProject; private set
    var discoveredModules: List<MicroserviceDescriptor> = emptyList(); private set
    private val sessions = mutableMapOf<Triple<ScanScope, String, SmellType>, ScanSession>()
    var currentMode: String = RestGuardSettings.LIVE_MODE; private set
    var currentSmellType: SmellType = SmellType.PRAD; private set
    var lastScanAttempt: ScanStatus? = null; private set
    val currentSession: ScanSession? get() = sessions[Triple(currentScope, currentMode, currentSmellType)]
    var endpoints: List<ApiEndpoint> = emptyList(); private set
    var findings: List<SmellFinding> = emptyList(); private set
    var scannedAt: Instant? = null; private set
    var selected: SmellFinding? = null; private set
    var workflow: WorkflowResult? = null; private set
    var workflowError: String? = null; private set
    var workflowFileVersion: String? = null; private set
    var appliedFileVersion: String? = null; private set
    var revertedTaskId: String? = null; private set
    var previewed = false; private set
    var appliedWorkflow: WorkflowResult? = null; private set
    var appliedRoot: Path? = null; private set
    private val earlierApplied = mutableListOf<Pair<WorkflowResult, Path>>()
    private var canApplyAfterPrevious = false
    var sandboxRoot: Path? = null; private set
    val applied: Boolean get() = appliedWorkflow?.finding == selected
    var running: String? = null; private set
    var compile: MavenResult? = null; private set
    var test: MavenResult? = null; private set
    val logs = mutableListOf<LogEntry>()
    val activity = mutableListOf<String>()

    val isSandbox: Boolean get() = sandboxRoot != null
    fun targetRoot(): Path? = sandboxRoot ?: projectPath?.let { Path.of(it).toAbsolutePath().normalize() }
    /** Resolve the method in the active project copy; no Agent call occurs here. */
    fun workflowSourcePath(result: WorkflowResult): Path? {
        val sourceRoot = projectPath?.let { Path.of(it).toAbsolutePath().normalize() } ?: return null
        val original = Path.of(result.finding.endpoint.filePath).toAbsolutePath().normalize()
        if (!original.startsWith(sourceRoot)) return null
        return (appliedRoot ?: targetRoot())?.resolve(sourceRoot.relativize(original))?.normalize()
    }
    fun activateSandbox(root: Path) {
        check(appliedWorkflow == null && (running == null || running == "Sandbox"))
        sandboxRoot = root.toRealPath()
        previewed = false
        compile = null; test = null
        note("Sandbox", "INFO", "Sandbox active: $sandboxRoot")
    }
    fun discovered(modules: List<MicroserviceDescriptor>) { discoveredModules = modules }
    fun switchScope(scope: ScanScope, mode: String = currentMode, smellType: SmellType = currentSmellType) {
        require(mode == RestGuardSettings.LIVE_MODE) { "Only Live Mode is supported" }
        if (currentScope == scope && currentMode == mode && currentSmellType == smellType) return
        currentScope = scope; currentMode = mode; currentSmellType = smellType
        val cached = currentSession
        endpoints = cached?.endpoints.orEmpty()
        findings = cached?.findings.takeIf { cached?.status == ScanStatus.COMPLETED }.orEmpty()
        scannedAt = cached?.ended
        lastScanAttempt = cached?.status
        select(null)
        note("Scan", "INFO", "Scope changed to $scope; cache ${cached?.status ?: "NOT EVALUATED"}")
    }
    fun focusFinding(id: FindingIdentity): Boolean {
        val current = findings.firstOrNull { it.identity == id }
        if (current != null) { select(current); return true }
        val cached = sessions.entries.firstOrNull { (key, session) ->
            key.second == currentMode && key.third == id.type && session.status == ScanStatus.COMPLETED &&
                session.findings.any { it.identity == id } &&
                key.first is ScanScope.Microservice
        } ?: sessions.entries.firstOrNull { (key, session) -> key.second == currentMode && key.third == id.type &&
            session.status == ScanStatus.COMPLETED && session.findings.any { it.identity == id } }
            ?: return false
        switchScope(cached.key.first, cached.key.second, cached.key.third)
        select(findings.first { it.identity == id })
        return true
    }
    fun markCurrentStale(reason: String) {
        val key = Triple(currentScope, currentMode, currentSmellType)
        sessions[key]?.let { sessions[key] = it.copy(status = ScanStatus.STALE) }
        note("Scan", "INFO", "STALE: $reason")
    }
    fun sourceChanged(path: Path) {
        val changed = path.toAbsolutePath().normalize()
        val affected = sessions.filterValues { session ->
            session.endpoints.any { Path.of(it.identity.sourceFile) == changed } ||
                session.findings.any { finding -> finding.contextSources.any {
                    Path.of(it.path).toAbsolutePath().normalize() == changed } }
        }.keys
        affected.forEach { key -> sessions[key]?.let { sessions[key] = it.copy(status = ScanStatus.STALE) } }
        if (affected.isNotEmpty()) note("Scan", "INFO", "STALE: source changed in $changed; rescan to refresh findings")
    }
    fun scanInterrupted(status: ScanStatus, message: String) {
        require(status == ScanStatus.FAILED || status == ScanStatus.CANCELLED)
        lastScanAttempt = status
        val key = Triple(currentScope, currentMode, currentSmellType)
        sessions[key]?.let { sessions[key] = it.copy(status = ScanStatus.STALE) }
        note("Scan", if (status == ScanStatus.FAILED) "ERROR" else "INFO", "$status · $currentScope · $message")
    }

    fun scanned(apis: List<ApiEndpoint>, matched: List<SmellFinding>, mode: String = currentMode,
                started: Instant = Instant.now(), smellType: SmellType = currentSmellType,
                detectionSucceeded: Int = apis.size, detectionFailed: Int = 0) {
        require(mode == RestGuardSettings.LIVE_MODE) { "Only Live Mode is supported" }
        currentMode = mode; currentSmellType = smellType
        val uniqueApis = apis.distinctBy(ApiEndpoint::identity)
        val uniqueFindings = matched.distinctBy(SmellFinding::identity)
        val ended = Instant.now()
        lastScanAttempt = ScanStatus.COMPLETED
        val version = org.restguard.idea.SourceDigest.sha256(uniqueApis
            .sortedBy { it.identity.toString() }.joinToString("|") { "${it.identity}:${it.sourceVersion}" })
        val key = Triple(currentScope, currentMode, currentSmellType)
        sessions[key] = ScanSession(currentScope, started, ended, ScanStatus.COMPLETED,
            "REAL_PSI_SCAN + REAL_LLM_ANALYSIS",
            uniqueApis, uniqueFindings, version, smellType, detectionSucceeded, detectionFailed)
        sessions.keys.filter { it != key && it.third == smellType && scopesOverlap(it.first, currentScope) }
            .forEach { other -> sessions[other]?.let { sessions[other] = it.copy(status = ScanStatus.STALE) } }
        endpoints = uniqueApis; findings = uniqueFindings; scannedAt = ended
        select(null)
        val resultLabel = "live findings"
        note("Scan", "INFO", "$currentScope · $smellType · ${uniqueApis.size} real handlers; " +
            "$detectionSucceeded succeeded; $detectionFailed failed; ${uniqueFindings.size} $resultLabel; version=$version")
    }
    fun select(finding: SmellFinding?) {
        if (selected == finding) return
        selected = finding; workflow = null; workflowError = null; workflowFileVersion = null; appliedFileVersion = null; previewed = false
        if (appliedWorkflow == null) { compile = null; test = null }
    }
    fun workflow(result: WorkflowResult, readSource: (Path) -> String? = { path ->
        runCatching { Files.readString(path) }.getOrNull()
    }) {
        require(result.finding == selected)
        reconcileAppliedEdit(readSource)
        workflow = result; workflowError = null; previewed = false; revertedTaskId = null
        canApplyAfterPrevious = appliedWorkflow?.let { previous ->
            sameApi(previous.finding.endpoint, result.finding.endpoint) &&
                previous.plan?.changes?.any { old -> result.plan?.changes?.any { next ->
                    old.filePath == next.filePath && old.kind == next.kind &&
                        old.after == next.before
                } == true } == true && appliedChangeMatches(previous, readSource, after = true)
        } ?: false
        workflowFileVersion = workflowSourcePath(result)?.let(readSource)?.let(SourceDigest::sha256)
        appliedFileVersion = null
        if (appliedWorkflow == null) { compile = null; test = null }
        note("Agent", "INFO", "${result.finding.fixtureId}: ${result.timeline.size} steps; ${result.plan?.changes?.size ?: 0} changes")
        (result.scoreRaw ?: result.quality?.rawResponse)?.let { raw ->
            logs += LogEntry(Instant.now(), "Assurance Agent", "OUTPUT",
                "Task ${result.taskId} · before=${SourceDigest.sha256(result.finding.endpoint.source)}" +
                    " · after=${result.plan?.changes?.firstOrNull { it.kind == EditKind.METHOD || it.methodAfter != null }?.let { SourceDigest.sha256(it.scoredMethodAfter ?: it.proposedMethod) }}\n$raw")
        }
        result.qualityError?.let { note("Assurance Agent", "ERROR", "Task ${result.taskId}: $it") }
    }
    fun workflowFailed(finding: SmellFinding, message: String) {
        if (selected != finding) return
        workflow = null; previewed = false; workflowError = message
        workflowFileVersion = null; appliedFileVersion = null
        note("Agent", "ERROR", message)
    }
    fun previewed() { if (workflow?.plan?.changes?.isNotEmpty() == true) { previewed = true; note("Refactoring", "INFO", "Native Diff preview opened") } }
    fun canApply(): Boolean = targetRoot() != null && selected != null && workflow?.finding == selected &&
        workflow?.plan?.changes?.isNotEmpty() == true && previewed &&
        (appliedWorkflow == null || canApplyAfterPrevious && workflow?.taskId != appliedWorkflow?.taskId) && running == null
    fun markApplied() {
        check(canApply())
        if (appliedWorkflow != null && appliedRoot != null) earlierApplied += appliedWorkflow!! to appliedRoot!!
        appliedRoot = targetRoot()
        appliedWorkflow = workflow
        canApplyAfterPrevious = false
        appliedFileVersion = appliedWorkflow?.let(::workflowSourcePath)?.let { path ->
            runCatching { Files.readString(path) }.getOrNull()
        }?.let(SourceDigest::sha256)
        compile = null; test = null
        note("Refactoring", "INFO", "REAL_SOURCE_EDIT applied in $appliedRoot")
    }
    fun canRevert(): Boolean = appliedWorkflow?.plan?.changes?.isNotEmpty() == true && running == null
    fun reverted() {
        revertedTaskId = appliedWorkflow?.taskId
        val previous = earlierApplied.removeLastOrNull()
        appliedWorkflow = previous?.first; appliedRoot = previous?.second
        canApplyAfterPrevious = false; previewed = false; compile = null; test = null
        note("Refactoring", "INFO", "REAL_SOURCE_EDIT reverted")
    }
    private fun sameApi(a: ApiEndpoint, b: ApiEndpoint): Boolean =
        a.filePath == b.filePath && a.controller == b.controller && a.method == b.method && a.signature == b.signature

    fun crudyContextStale(task: WorkflowResult, readSource: (Path) -> String?): Boolean {
        if (task.finding.type != SmellType.CRUDY) return false
        val sourceRoot = projectPath?.let { Path.of(it).toAbsolutePath().normalize() } ?: return true
        val applied = appliedWorkflow?.taskId == task.taskId
        val targetRoot = if (applied) appliedRoot ?: return true else sourceRoot
        if (applied && task.plan?.changes.orEmpty().any { change ->
                change.kind == EditKind.CREATE && run {
                    val original = Path.of(change.filePath).toAbsolutePath().normalize()
                    !original.startsWith(sourceRoot) ||
                        readSource(targetRoot.resolve(sourceRoot.relativize(original)).normalize()) != change.after
                }
            }) return true
        return task.finding.contextSources.any { dependency ->
            val original = Path.of(dependency.path).toAbsolutePath().normalize()
            if (!original.startsWith(sourceRoot)) return@any true
            val target = targetRoot.resolve(sourceRoot.relativize(original)).normalize()
            val current = readSource(target) ?: return@any true
            val change = if (applied) task.plan?.changes?.firstOrNull {
                Path.of(it.filePath).toAbsolutePath().normalize() == original
            } else null
            if (change != null && change.kind == EditKind.MODIFY) current != change.after
            else if (change != null && change.kind == EditKind.METHOD) !current.contains(change.after)
            else SourceDigest.sha256(current) != dependency.sha256
        }
    }

    private fun appliedChangeMatches(task: WorkflowResult, readSource: (Path) -> String?, after: Boolean): Boolean {
        val sourceRoot = projectPath?.let { Path.of(it).toAbsolutePath().normalize() } ?: return false
        val root = appliedRoot ?: return false
        val changes = task.plan?.changes?.takeIf { it.isNotEmpty() } ?: return false
        return changes.all { change ->
            val original = Path.of(change.filePath).toAbsolutePath().normalize()
            if (!original.startsWith(sourceRoot)) return@all false
            val target = root.resolve(sourceRoot.relativize(original)).normalize()
            if (!target.startsWith(root)) return@all false
            val current = readSource(target)
            val expected = if (after) change.after else change.before
            when (change.kind) {
                EditKind.METHOD -> current != null && expected != (if (after) change.before else change.after) &&
                    current.contains(expected) && !current.contains(if (after) change.before else change.after)
                EditKind.MODIFY, EditKind.TEXT -> current == expected
                EditKind.CREATE -> if (after) current == change.after else !Files.exists(target)
            }
        }
    }

    private fun reconcileAppliedEdit(readSource: (Path) -> String?) {
        while (appliedWorkflow?.let { appliedChangeMatches(it, readSource, after = false) } == true) {
            val undone = appliedWorkflow!!
            val previous = earlierApplied.removeLastOrNull()
            appliedWorkflow = previous?.first; appliedRoot = previous?.second
            compile = null; test = null
            note("Refactoring", "INFO", "Previous edit ${undone.taskId} is absent from source; Apply is available after Preview")
        }
    }
    fun setRunning(task: String?) { running = task }
    fun verified(goal: String, result: MavenResult, target: SmellFinding? = appliedWorkflow?.finding ?: selected) {
        if (target != (appliedWorkflow?.finding ?: selected)) {
            note("Maven $goal", "INFO", "Result for ${target?.endpoint?.method ?: "unknown"}: ${result.status}; current selection changed")
            logs += LogEntry(Instant.now(), "Maven $goal", "OUTPUT", result.output)
            return
        }
        if (goal == "compile") compile = result else test = result
        note("Maven $goal", if (result.status in setOf("PASSED", "TESTS_NOT_RUN")) "INFO" else "ERROR",
            "${result.status}; exit=${result.exitCode ?: "n/a"}; ${result.command.joinToString(" ")}")
        logs += LogEntry(Instant.now(), "Maven $goal", "OUTPUT", result.output)
        result.output.lineSequence().filter { it.contains("[ERROR]") || it.contains("[WARNING]") }
            .take(20).forEach { logs += LogEntry(Instant.now(), "Maven $goal",
                if (it.contains("[ERROR]")) "ERROR" else "WARNING", it) }
    }
    fun note(task: String, level: String, message: String) {
        logs += LogEntry(Instant.now(), task, level, message)
        activity.add(0, "$task · $message")
        if (activity.size > 8) activity.removeAt(activity.lastIndex)
    }
    private fun scopesOverlap(old: ScanScope, scanned: ScanScope): Boolean = when (scanned) {
        ScanScope.WholeProject -> true
        is ScanScope.Microservice -> old == ScanScope.WholeProject ||
            (old is ScanScope.SingleApi && old.moduleStableId == scanned.moduleStableId)
        is ScanScope.SingleApi -> old == ScanScope.WholeProject ||
            (old is ScanScope.Microservice && old.moduleStableId == scanned.moduleStableId)
    }
    fun filteredFindings(query: String, type: String, module: String, status: String): List<SmellFinding> =
        findings.filter { finding ->
            (type == "All" || finding.type.name == type) && (module == "All" || finding.endpoint.module == module) &&
                (status == "All" || when (status) {
                    "Selected" -> finding == selected
                    "Analyzed" -> finding == workflow?.finding
                    "Applied" -> finding == selected && applied
                    else -> false
                }) &&
                (query.isBlank() || listOf(finding.type.name, finding.endpoint.module, finding.endpoint.controller,
                    finding.endpoint.method, finding.endpoint.path, finding.evidence).any { it.contains(query, ignoreCase = true) })
        }
    fun filteredLogs(query: String, task: String, level: String): List<LogEntry> = logs.filter {
        (task == "All" || it.task == task) && (level == "All" || it.level == level) &&
            (query.isBlank() || it.message.contains(query, true))
    }
}
