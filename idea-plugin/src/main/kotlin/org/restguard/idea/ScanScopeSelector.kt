package org.restguard.idea

import java.nio.file.Path

object ScanScopeSelector {
    fun select(modules: List<MicroserviceDescriptor>, scope: ScanScope): List<MicroserviceDescriptor> = when (scope) {
        ScanScope.WholeProject -> modules
        is ScanScope.Microservice -> modules.filter { it.id == scope.moduleStableId }
            .also { require(it.size == 1) { "Selected service is unavailable" } }
        is ScanScope.SingleApi -> modules.filter { it.id == scope.moduleStableId }
            .also { require(it.size == 1) { "Selected service is unavailable" } }
    }
    fun filterEndpoints(endpoints: List<ApiEndpoint>, scope: ScanScope): List<ApiEndpoint> = when (scope) {
        is ScanScope.SingleApi -> {
            val api = requireNotNull(scope.api) { "Select one API before scanning" }
            require(api.moduleId == scope.moduleStableId) { "Selected API does not belong to the selected service" }
            endpoints.filter { it.identity == api }.also {
                require(it.size == 1) { "Selected API is unavailable or changed; choose it again" }
            }
        }
        else -> endpoints
    }
    fun sourceModule(file: Path, selected: List<MicroserviceDescriptor>): MicroserviceDescriptor? =
        selected.firstOrNull { file.toAbsolutePath().normalize().startsWith(it.root.resolve("src/main/java")) }
}
