package org.restguard.idea

import java.nio.file.Path

/** Maps a plan from the scanned project to the active edit target. */
object EditTargeting {
    fun map(change: FileChange, sourceRoot: Path, targetRoot: Path): FileChange {
        val source = sourceRoot.toRealPath()
        val target = targetRoot.toRealPath()
        val planned = Path.of(change.filePath).toAbsolutePath().normalize()
        require(planned.startsWith(source) && planned != source) { "Planned file is outside the scanned project" }
        val destination = target.resolve(source.relativize(planned)).normalize()
        require(destination.startsWith(target) && destination != target) { "Target file is outside the selected project" }
        var ancestor = destination.parent
        while (!java.nio.file.Files.exists(ancestor)) ancestor = ancestor.parent ?: error("Target has no existing ancestor")
        require(ancestor.toRealPath().startsWith(target)) { "Target parent escapes project through a link" }
        if (change.kind != EditKind.CREATE) require(java.nio.file.Files.isRegularFile(destination)) { "Target file is missing" }
        return change.copy(filePath = destination.toString())
    }
}
