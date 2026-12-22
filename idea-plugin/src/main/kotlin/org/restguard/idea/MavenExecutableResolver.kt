package org.restguard.idea

import java.io.File
import java.nio.file.Files
import java.nio.file.Path

/** Resolves an executable path before ProcessBuilder, including Windows IDEs with a sparse PATH. */
object MavenExecutableResolver {
    fun resolve(projectRoot: Path, configured: String, useWrapper: Boolean,
                environment: Map<String, String> = System.getenv()): Path? {
        val wrapper = projectRoot.resolve(if (isWindows()) "mvnw.cmd" else "mvnw")
        if (useWrapper && Files.isRegularFile(wrapper)) return wrapper.toAbsolutePath().normalize()

        val requested = configured.trim().ifBlank { "mvn" }
        if (requested.contains('/') || requested.contains('\\')) {
            val explicit = Path.of(requested).toAbsolutePath().normalize()
            return explicit.takeIf(Files::isRegularFile)
        }

        val names = if (isWindows()) {
            if (requested.endsWith(".cmd", true) || requested.endsWith(".bat", true) || requested.endsWith(".exe", true))
                listOf(requested)
            else listOf("$requested.cmd", "$requested.bat", "$requested.exe")
        } else listOf(requested)
        val pathEntries = (environment["PATH"] ?: environment["Path"] ?: "")
            .split(File.pathSeparator).map { it.trim().trim('"') }.filter(String::isNotBlank)
        for (entry in pathEntries) for (name in names) {
            val candidate = runCatching { Path.of(entry).resolve(name) }.getOrNull()
            if (candidate != null && Files.isRegularFile(candidate)) return candidate.toAbsolutePath().normalize()
        }

        for (homeVar in listOf("MAVEN_HOME", "M2_HOME")) {
            val home = environment[homeVar]?.takeIf(String::isNotBlank) ?: continue
            val candidate = Path.of(home, "bin", if (isWindows()) "mvn.cmd" else "mvn")
            if (Files.isRegularFile(candidate)) return candidate.toAbsolutePath().normalize()
        }

        return null
    }

    private fun isWindows() = System.getProperty("os.name").startsWith("Windows", ignoreCase = true)
}
