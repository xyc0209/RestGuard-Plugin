package org.restguard.idea

import java.nio.file.Files
import java.nio.file.Path

/** Reads the opened Maven reactor; no demo module names are embedded in discovery. */
class MavenModuleDiscovery {
    fun discover(projectRoot: Path): List<MicroserviceDescriptor> {
        val root = projectRoot.toRealPath()
        val pom = root.resolve("pom.xml")
        if (!Files.isRegularFile(pom)) return emptyList()
        val declared = Regex("<module>\\s*([^<]+?)\\s*</module>").findAll(Files.readString(pom))
            .map { it.groupValues[1].trim() }.distinct().toList()
        val moduleNames = declared.ifEmpty { listOf(".") }
        return moduleNames.mapNotNull { module ->
            val path = root.resolve(module).normalize()
            if (!path.startsWith(root) || !Files.isRegularFile(path.resolve("pom.xml"))) return@mapNotNull null
            val javaRoot = path.resolve("src/main/java")
            val hasJava = Files.isDirectory(javaRoot) && Files.walk(javaRoot).use { stream ->
                stream.anyMatch { Files.isRegularFile(it) && it.fileName.toString().endsWith(".java") }
            }
            val configRoot = path.resolve("src/main/resources")
            val configs = if (Files.isDirectory(configRoot)) Files.walk(configRoot).use { stream ->
                stream.filter { Files.isRegularFile(it) && it.fileName.toString().matches(Regex("application.*\\.(yml|yaml|properties)")) }
                    .map { runCatching { Files.readString(it) }.getOrDefault("") }.toList()
            } else emptyList()
            val configuredName = configs.firstNotNullOfOrNull { content ->
                Regex("(?m)^\\s*spring\\.application\\.name\\s*[:=]\\s*([^#\\s]+)").find(content)?.groupValues?.get(1)
                    ?: Regex("(?m)^\\s*application:\\s*\\n\\s*name:\\s*([^#\\s]+)").find(content)?.groupValues?.get(1)
            }
            val javaEvidence = if (hasJava) Files.walk(javaRoot).use { stream ->
                stream.filter { Files.isRegularFile(it) && it.fileName.toString().endsWith(".java") }
                    .map { runCatching { Files.readString(it) }.getOrDefault("") }
                    .filter { it.contains("@SpringBootApplication") || it.contains("@RestController") || it.contains("@Controller") }
                    .toList()
            } else emptyList()
            val boot = javaEvidence.any { it.contains("@SpringBootApplication") } ||
                configs.any { it.contains("spring.cloud.gateway") || it.contains("spring:\n  cloud:") }
            val controllers = javaEvidence.any { it.contains("@RestController") || it.contains("@Controller") }
            val gateway = module.contains("gateway", true) || configs.any { it.contains("spring.cloud.gateway") }
            val kind = when {
                gateway && (boot || configuredName != null || controllers) -> ModuleKind.INFRASTRUCTURE
                boot || configuredName != null -> ModuleKind.SERVICE
                controllers -> ModuleKind.CANDIDATE
                else -> ModuleKind.LIBRARY
            }
            MicroserviceDescriptor(if (module == ".") root.fileName.toString() else module.replace('\\', '/'),
                configuredName ?: path.fileName.toString(), module, path, kind, hasJava)
        }
    }
}
