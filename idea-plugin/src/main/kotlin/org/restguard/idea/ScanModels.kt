package org.restguard.idea

import java.nio.file.Path
import java.time.Instant

sealed interface ScanScope {
    data object WholeProject : ScanScope
    data class Microservice(val moduleStableId: String) : ScanScope
    /** A null API means the user is still choosing a Controller and method; Scan stays disabled. */
    data class SingleApi(val moduleStableId: String, val api: ApiIdentity? = null) : ScanScope
}

enum class ModuleKind { SERVICE, INFRASTRUCTURE, CANDIDATE, LIBRARY }

data class MicroserviceDescriptor(
    val id: String, val displayName: String, val mavenModule: String,
    val root: Path, val kind: ModuleKind, val hasJavaSources: Boolean
) {
    val selectable: Boolean get() = hasJavaSources && kind != ModuleKind.LIBRARY
    override fun toString(): String = "$displayName · $mavenModule · ${kind.name.lowercase().replaceFirstChar(Char::uppercase)}"
}

enum class ScanStatus { RUNNING, COMPLETED, FAILED, CANCELLED, STALE }
data class ScanSession(
    val scope: ScanScope, val started: Instant, val ended: Instant?, val status: ScanStatus,
    val source: String, val endpoints: List<ApiEndpoint>, val findings: List<SmellFinding>,
    val sourceVersion: String, val smellType: SmellType = SmellType.PRAD,
    val detectionSucceeded: Int = endpoints.size, val detectionFailed: Int = 0
) {
    val controllerCount: Int get() = endpoints.map { it.identity.moduleId to it.identity.qualifiedClass }.distinct().size
    val apiCount: Int get() = endpoints.map(ApiEndpoint::identity).distinct().size
}
