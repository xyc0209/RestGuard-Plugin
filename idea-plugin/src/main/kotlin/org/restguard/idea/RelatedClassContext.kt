package org.restguard.idea

import java.nio.file.Files
import java.nio.file.Path

/** Source of directly used project classes, kept separate from the single API method input. */
class RelatedClassContext(private val projectRoot: Path, private val sourceRoots: List<Path>,
                          private val readSource: (Path) -> String?) {
    fun collect(endpoint: ApiEndpoint): Map<String, String> {
        val root = projectRoot.toRealPath()
        val controller = Path.of(endpoint.filePath).toRealPath()
        require(controller.startsWith(root)) { "API method is outside the open project" }
        val controllerText = readSource(controller) ?: return emptyMap()
        val candidates = linkedSetOf<String>()
        val identifiers = Regex("\\b[A-Za-z_$][A-Za-z0-9_$]*\\b").findAll(endpoint.source)
            .map { it.value }.toSet()
        Regex("(?m)^\\s*import\\s+(?!static\\b)([A-Za-z_$][\\w$]*(?:\\.[A-Za-z_$][\\w$]*)+)\\s*;")
            .findAll(controllerText).map { it.groupValues[1] }.filter { it.substringAfterLast('.') in identifiers }
            .forEach { candidates += it }
        val packageName = Regex("(?m)^\\s*package\\s+([A-Za-z_$][\\w$]*(?:\\.[A-Za-z_$][\\w$]*)*)\\s*;")
            .find(controllerText)?.groupValues?.get(1)
        if (packageName != null) identifiers.filter { it.firstOrNull()?.isUpperCase() == true }
            .forEach { candidates += "$packageName.$it" }
        endpoint.serviceTypes.filter { type ->
            val name = type.substringAfterLast('.')
            val variable = name.replaceFirstChar { it.lowercase() }
            Regex("\\b${Regex.escape(variable)}\\s*\\.").containsMatchIn(endpoint.source)
        }.forEach { candidates += it }

        val roots = sourceRoots.mapNotNull { runCatching { it.toRealPath() }.getOrNull() }
            .filter { it.startsWith(root) && Files.isDirectory(it) }.distinct()
        val context = linkedMapOf<String, String>()
        var total = 0
        for (name in candidates) {
            if (context.size == 12) break
            val relative = name.replace('.', '/') + ".java"
            val path = roots.asSequence().map { it.resolve(relative).normalize() }
                .firstOrNull { Files.isRegularFile(it) && it.toRealPath().startsWith(root) && it.toRealPath() != controller }
                ?: continue
            val source = readSource(path) ?: continue
            if (source.isBlank() || source.length > 40000 || total + source.length > 120000) continue
            context[name] = source
            total += source.length
        }
        return context
    }
}
