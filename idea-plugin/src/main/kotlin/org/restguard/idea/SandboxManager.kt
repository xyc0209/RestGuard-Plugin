package org.restguard.idea

import java.nio.file.FileVisitResult
import java.nio.file.Files
import java.nio.file.Path
import java.nio.file.SimpleFileVisitor
import java.nio.file.attribute.BasicFileAttributes

class SandboxManager(private val workspace: Path =
    Path.of(System.getProperty("user.home"), ".restguard", "sandboxes")) {

    fun create(source: Path): Path {
        val original = source.toRealPath()
        require(Files.isRegularFile(original.resolve("pom.xml"))) { "Open a Maven project before creating a sandbox" }
        val baseName = original.fileName.toString().replace(Regex("[^A-Za-z0-9._-]"), "_")
        val destination = generateSequence(1) { it + 1 }.map { workspace.resolve("$baseName-restguard-sandbox-$it") }
            .first { !Files.exists(it) }.toAbsolutePath().normalize()
        require(!destination.startsWith(original)) { "Sandbox must be outside the source project" }
        require(destination.startsWith(workspace.toAbsolutePath().normalize()))
        Files.createDirectories(destination)
        Files.walkFileTree(original, object : SimpleFileVisitor<Path>() {
            override fun preVisitDirectory(dir: Path, attrs: BasicFileAttributes): FileVisitResult {
                if (Files.isSymbolicLink(dir)) return FileVisitResult.SKIP_SUBTREE
                if (dir != original && dir.fileName.toString() in setOf(".git", ".idea", ".gradle", "build", "target")) return FileVisitResult.SKIP_SUBTREE
                Files.createDirectories(destination.resolve(original.relativize(dir)))
                return FileVisitResult.CONTINUE
            }
            override fun visitFile(file: Path, attrs: BasicFileAttributes): FileVisitResult {
                if (!Files.isSymbolicLink(file) && attrs.isRegularFile)
                    Files.copy(file, destination.resolve(original.relativize(file)))
                return FileVisitResult.CONTINUE
            }
        })
        return destination
    }
}
