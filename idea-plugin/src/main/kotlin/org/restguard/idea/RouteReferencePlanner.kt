package org.restguard.idea

import com.intellij.ide.highlighter.JavaFileType
import com.intellij.openapi.application.ReadAction
import com.intellij.openapi.fileEditor.FileDocumentManager
import com.intellij.openapi.project.Project
import com.intellij.psi.PsiFileFactory
import com.intellij.psi.PsiJavaFile
import com.intellij.psi.PsiMethod
import com.intellij.psi.util.PsiTreeUtil
import java.nio.file.FileVisitResult
import java.nio.file.Files
import java.nio.file.Path
import java.nio.file.SimpleFileVisitor
import java.nio.file.attribute.BasicFileAttributes

/** Exact, reviewable route references. Generated files and historical test output are excluded. */
object RouteText {
    val extensions = setOf("java", "kt", "groovy", "xml", "yaml", "yml", "properties",
        "js", "jsx", "ts", "tsx", "json", "html", "md", "sh", "ps1")
    private val pathVariable = Regex("/\\{([A-Za-z_][A-Za-z0-9_]*)}$")

    fun rewrite(source: String, routes: List<RouteRewrite>): String = routes.fold(source) { text, route ->
        if (!route.from.startsWith('/') || !route.to.startsWith('/') || route.from == route.to) return@fold text
        val variable = pathVariable.find(route.to)?.groupValues?.get(1)
        val destinationPrefix = if (variable == null) null else route.to.removeSuffix("{$variable}")
        val output = StringBuilder(text.length)
        var cursor = 0
        while (cursor < text.length) {
            val start = text.indexOf(route.from, cursor)
            if (start < 0) { output.append(text, cursor, text.length); break }
            output.append(text, cursor, start)
            val end = start + route.from.length
            val next = text.getOrNull(end)
            if (next != null && (next.isLetterOrDigit() || next == '_' || next == '-' || next == '.' || next == '/')) {
                output.append(route.from); cursor = end; continue
            }
            val query = variable?.let { "?$it=" }
            if (query != null && text.startsWith(query, end) && destinationPrefix != null &&
                !hasAdditionalQueryParameter(text, end + query.length)) {
                output.append(destinationPrefix)
                cursor = end + query.length
            } else if (variable != null && next == '?') {
                // A different or multi-parameter query needs a human migration.
                output.append(route.from); cursor = end
            } else {
                output.append(route.to); cursor = end
            }
        }
        output.toString()
    }

    private fun hasAdditionalQueryParameter(text: String, valueStart: Int): Boolean {
        val end = (valueStart until text.length).firstOrNull { text[it] == '"' || text[it] == '\'' ||
            text[it] == '`' || text[it] == '\n' } ?: text.length
        return text.substring(valueStart, end).contains('&')
    }
}

class RouteReferencePlanner(private val project: Project, private val root: Path,
                            private val readSource: (Path) -> String?) {
    private data class Derived(val source: String, val proposedSource: String,
                               val routes: List<RouteRewrite>, val warning: String? = null)

    fun prepare(result: WorkflowResult): WorkflowResult {
        val plan = result.plan ?: return result
        val original = plan.changes.firstOrNull { it.targetMethod == result.finding.endpoint.method &&
            it.kind in setOf(EditKind.METHOD, EditKind.MODIFY) } ?: return result
        val controller = Path.of(original.filePath).toAbsolutePath().normalize()
        if (!controller.startsWith(root.toAbsolutePath().normalize())) return result
        val derived = ReadAction.compute<Derived?, RuntimeException> {
            val source = readSource(controller) ?: return@compute null
            val previous = PsiFileFactory.getInstance(project).createFileFromText(
                controller.fileName.toString(), JavaFileType.INSTANCE, source) as PsiJavaFile
            val proposedSource = if (original.kind == EditKind.MODIFY) {
                if (original.before != source) return@compute null
                original.after
            } else {
                val method = PsiTreeUtil.findChildrenOfType(previous, PsiMethod::class.java)
                    .singleOrNull { it.name == original.targetMethod && it.text == original.before } ?: return@compute null
                source.replaceRange(method.textRange.startOffset, method.textRange.endOffset, original.after)
            }
            val proposed = PsiFileFactory.getInstance(project).createFileFromText(
                controller.fileName.toString(), JavaFileType.INSTANCE, proposedSource) as PsiJavaFile
            val scanner = ProjectScanner(project)
            fun endpoint(file: PsiJavaFile) = scanner.extract(file, result.finding.endpoint.module, original.filePath)
                .singleOrNull { it.method == result.finding.endpoint.method &&
                    it.controller == result.finding.endpoint.controller }
            val oldMappings = endpoint(previous)?.mappings ?: return@compute null
            val newEndpoint = endpoint(proposed) ?: return@compute null
            if (oldMappings.size != newEndpoint.mappings.size) return@compute Derived(source, proposedSource,
                emptyList(), "mapping variants changed")
            Derived(source, proposedSource, oldMappings.zip(newEndpoint.mappings).mapNotNull { (old, new) ->
                if (old.path != new.path && !old.path.contains("<unresolved") && !new.path.contains("<unresolved"))
                    RouteRewrite(old.path, new.path) else null
            }.distinct())
        } ?: return result
        if (derived.warning != null) return result.copy(plan = plan.copy(description = plan.description +
            " · Route references need manual review: ${derived.warning}"))
        val (source, proposedSource, routes) = derived
        if (routes.isEmpty()) return result

        val updated = plan.changes.map { change ->
            if (change !== original) {
                val rewritten = RouteText.rewrite(change.after, routes)
                if (rewritten == change.after) change else change.copy(after = rewritten)
            } else {
                val routed = RouteText.rewrite(proposedSource, routes)
                if (routed == proposedSource) change else change.copy(
                    expectedSha256 = SourceDigest.sha256(source), before = source, after = routed,
                    kind = EditKind.MODIFY, methodBefore = original.originalMethod,
                    methodAfter = RouteText.rewrite(original.proposedMethod, routes),
                    scoredMethodAfter = original.scoredMethodAfter ?: original.proposedMethod,
                    routeRewrites = routes)
            }
        }.toMutableList()
        val plannedPaths = updated.map { Path.of(it.filePath).toAbsolutePath().normalize() }.toSet()
        val rootPath = root.toRealPath()
        fun includeReference(file: Path) {
            val normalized = file.toAbsolutePath().normalize()
            if (normalized in plannedPaths || updated.any { Path.of(it.filePath).toAbsolutePath().normalize() == normalized }) return
            val before = readSource(file) ?: return
            val after = RouteText.rewrite(before, routes)
            if (after != before) updated += FileChange(file.toString(), SourceDigest.sha256(before),
                before, after, EditKind.TEXT, routeRewrites = routes)
        }
        Files.walkFileTree(rootPath, object : SimpleFileVisitor<Path>() {
            override fun preVisitDirectory(dir: Path, attrs: BasicFileAttributes): FileVisitResult =
                if (dir != rootPath && dir.fileName.toString() in setOf(".git", ".idea", ".gradle", "target",
                        "build", "node_modules", "results", "dist", "coverage")) FileVisitResult.SKIP_SUBTREE
                else FileVisitResult.CONTINUE

            override fun visitFile(file: Path, attrs: BasicFileAttributes): FileVisitResult {
                if (!attrs.isRegularFile || attrs.size() > 2_000_000L ||
                    file.fileName.toString().substringAfterLast('.', "").lowercase() !in RouteText.extensions ||
                    file.toAbsolutePath().normalize() in plannedPaths) return FileVisitResult.CONTINUE
                val disk = runCatching { Files.readString(file) }.getOrNull() ?: return FileVisitResult.CONTINUE
                if (routes.none { disk.contains(it.from) }) return FileVisitResult.CONTINUE
                includeReference(file)
                return FileVisitResult.CONTINUE
            }
        })
        // A newly typed route may exist only in an open IDEA document, not on disk yet.
        val unsaved = ReadAction.compute<List<Path>, RuntimeException> {
            FileDocumentManager.getInstance().unsavedDocuments.mapNotNull { document ->
                FileDocumentManager.getInstance().getFile(document)?.let { Path.of(it.path) }
            }
        }
        unsaved.filter { file ->
            file.toAbsolutePath().normalize().startsWith(rootPath) &&
                file.fileName.toString().substringAfterLast('.', "").lowercase() in RouteText.extensions &&
                rootPath.relativize(file.toAbsolutePath().normalize()).none { segment ->
                    segment.toString() in setOf(".git", ".idea", ".gradle", "target", "build", "node_modules",
                        "results", "dist", "coverage") }
        }.forEach(::includeReference)
        val otherFiles = updated.count { Path.of(it.filePath).toAbsolutePath().normalize() != controller }
        return result.copy(plan = plan.copy(changes = updated,
            description = plan.description + " · Route ${routes.joinToString { "${it.from} → ${it.to}" }}; " +
                "$otherFiles project reference file(s) included in Preview/Apply/Revert"))
    }
}
