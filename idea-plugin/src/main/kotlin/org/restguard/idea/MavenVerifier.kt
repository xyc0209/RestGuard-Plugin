package org.restguard.idea

import java.nio.file.Files
import java.nio.file.Path
import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction
import java.nio.charset.Charset
import java.time.Instant
import java.util.concurrent.TimeUnit

data class MavenResult(val command: List<String>, val directory: String, val started: Instant,
                       val ended: Instant, val exitCode: Int?, val status: String, val output: String,
                       val javaHome: String? = null, val outputCharset: String = "AUTO")

class MavenVerifier {
    fun run(projectRoot: Path, module: String, goal: String, timeoutMinutes: Long = 10,
            settings: RestGuardSettings.Data = RestGuardSettings.get().state,
            isCancelled: () -> Boolean = { false }): MavenResult {
        require(goal == "compile" || goal == "test")
        require(module == "." || module.matches(Regex("[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*"))) {
            "Select exactly one Maven service module"
        }
        val root = projectRoot.toRealPath()
        require(Files.isRegularFile(root.resolve("pom.xml")))
        require(Files.isRegularFile(root.resolve(module).resolve("pom.xml"))) {
            "Selected API service module is unavailable: $module"
        }
        val executable = MavenExecutableResolver.resolve(root, settings.mavenExecutable, settings.useWrapper)
        val command = mutableListOf(executable?.toString() ?: settings.mavenExecutable, "-pl", module)
        if (settings.mavenProfiles.isNotBlank()) {
            require(settings.mavenProfiles.matches(Regex("[A-Za-z0-9_,.-]+"))) { "Invalid Maven profiles" }
            command += "-P${settings.mavenProfiles}"
        }
        // A clean build prevents stale target/classes from turning a changed source into a false pass.
        command += "clean"
        command += goal
        val started = Instant.now()
        val javaHome = Path.of(System.getProperty("java.home"))
        if (executable == null) return MavenResult(command, root.toString(), started, Instant.now(), null,
            "UNAVAILABLE", "Maven executable not found. Set an absolute mvn.cmd path in Settings > Tools > RestGuard > Maven executable.",
            javaHome.toString(), settings.mavenOutputCharset)
        return try {
            val builder = ProcessBuilder(command).directory(root.toFile()).redirectErrorStream(true)
            if (Files.isRegularFile(javaHome.resolve("bin").resolve(if (System.getProperty("os.name").startsWith("Windows")) "java.exe" else "java"))) {
                builder.environment()["JAVA_HOME"] = javaHome.toString()
                builder.environment()["PATH"] = javaHome.resolve("bin").toString() + java.io.File.pathSeparator +
                    (builder.environment()["PATH"] ?: builder.environment()["Path"] ?: "")
            }
            val process = builder.start()
            val outputBytes = java.io.ByteArrayOutputStream()
            val reader = Thread { process.inputStream.use { it.copyTo(outputBytes) } }
            reader.isDaemon = true; reader.start()
            val deadline = System.nanoTime() + TimeUnit.MINUTES.toNanos(timeoutMinutes)
            var finished = false
            while (!finished && !isCancelled() && System.nanoTime() < deadline) {
                finished = process.waitFor(200, TimeUnit.MILLISECONDS)
            }
            val cancelled = isCancelled()
            if (!finished) {
                process.descendants().forEach { it.destroyForcibly() }
                process.destroyForcibly()
            }
            reader.join(5000)
            val (output, actualCharset) = decodeOutput(outputBytes.toByteArray(), settings.mavenOutputCharset)
            val exit = if (finished) process.exitValue() else null
            val status = classify(goal, finished, cancelled, exit, output)
            MavenResult(command, root.toString(), started, Instant.now(), exit, status, output,
                javaHome.toString(), actualCharset)
        } catch (ex: Exception) {
            MavenResult(command, root.toString(), started, Instant.now(), null, "UNAVAILABLE", ex.message.orEmpty(),
                javaHome.toString(), settings.mavenOutputCharset)
        }
    }
    companion object {
        fun decodeOutput(bytes: ByteArray, setting: String): Pair<String, String> {
            val chosen = when (setting) {
                "UTF-8", "GBK" -> setting
                "SYSTEM" -> Charset.defaultCharset().name()
                else -> "AUTO"
            }
            if (chosen != "AUTO") return String(bytes, Charset.forName(chosen)) to chosen
            val utf8 = Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT)
            return try { utf8.decode(ByteBuffer.wrap(bytes)).toString() to "UTF-8" }
            catch (_: CharacterCodingException) {
                val fallback = if (System.getProperty("os.name").startsWith("Windows")) "GBK" else Charset.defaultCharset().name()
                String(bytes, Charset.forName(fallback)) to fallback
            }
        }
        fun classify(goal: String, finished: Boolean, cancelled: Boolean, exit: Int?, output: String): String = when {
            cancelled -> "CANCELLED"
            !finished -> "TIMEOUT"
            exit != 0 -> "FAILED"
            else -> "PASSED"
        }
        fun testsNotRun(output: String): Boolean = !Regex("Tests run: [1-9]").containsMatchIn(output) &&
            (output.contains("Tests are skipped.") || output.contains("No tests to run.") || output.contains("Tests run: 0"))
        fun testsExecuted(output: String): Boolean = Regex("Tests run: [1-9]").containsMatchIn(output)
    }
}
