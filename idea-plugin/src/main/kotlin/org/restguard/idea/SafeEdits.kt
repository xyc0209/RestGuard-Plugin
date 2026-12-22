package org.restguard.idea

import com.intellij.diff.DiffManager
import com.intellij.diff.DiffContentFactory
import com.intellij.diff.requests.SimpleDiffRequest
import com.intellij.ide.highlighter.JavaFileType
import com.intellij.openapi.command.WriteCommandAction
import com.intellij.openapi.fileEditor.FileDocumentManager
import com.intellij.psi.PsiDocumentManager
import com.intellij.openapi.project.Project
import com.intellij.openapi.vfs.LocalFileSystem
import com.intellij.psi.PsiManager
import com.intellij.psi.PsiMethod
import com.intellij.psi.PsiJavaFile
import com.intellij.psi.PsiFileFactory
import com.intellij.psi.PsiErrorElement
import com.intellij.psi.util.PsiTreeUtil
import java.nio.file.Files
import java.nio.file.Path

class SafeEdits(private val project: Project, private val targetRoot: Path) {
    fun preview(change: FileChange) {
        val factory = DiffContentFactory.getInstance()
        DiffManager.getInstance().showDiff(project, SimpleDiffRequest("RestGuard ${change.kind} · ${Path.of(change.filePath).fileName}",
            factory.create(project, change.before), factory.create(project, change.after),
            if (change.kind == EditKind.CREATE) "Empty · new file" else "Current", "Proposed"))
    }

    fun validate(change: FileChange) {
        val root = targetRoot.toRealPath()
        val target = Path.of(change.filePath).toAbsolutePath().normalize()
        require(target.startsWith(root) && target != root &&
            (change.kind == EditKind.TEXT && target.fileName.toString().substringAfterLast('.', "").lowercase() in RouteText.extensions ||
                change.kind != EditKind.TEXT && target.toString().endsWith(".java"))) { "Invalid project target" }
        var ancestor = target.parent
        while (!Files.exists(ancestor)) ancestor = ancestor.parent ?: error("Missing target ancestor")
        require(ancestor.toRealPath().startsWith(root)) { "Target escapes the selected project" }
        when (change.kind) {
            EditKind.CREATE -> {
                require(Files.notExists(target) && change.before.isEmpty()) { "New file already exists or has unexpected before content" }
                validateJava(change, target)
            }
            EditKind.MODIFY -> {
                require(Files.isRegularFile(target) && target.toRealPath().startsWith(root)) { "Modified file is unavailable" }
                val text = documentText(target)
                require(text == change.before && SourceDigest.sha256(text) == change.expectedSha256) { "File changed after Preview" }
                validateJava(change, target)
            }
            EditKind.TEXT -> {
                require(Files.isRegularFile(target) && target.toRealPath().startsWith(root)) { "Route reference file is unavailable" }
                val text = documentText(target)
                require(text == change.before && SourceDigest.sha256(text) == change.expectedSha256) {
                    "Route reference file changed after Preview"
                }
                require(change.routeRewrites.isNotEmpty() &&
                    (if (change.routeRevert) RouteText.rewrite(change.after, change.routeRewrites) == change.before
                     else RouteText.rewrite(change.before, change.routeRewrites) == change.after)) {
                    "Route reference edit contains unrelated changes"
                }
            }
            EditKind.METHOD -> {
                require(Files.isRegularFile(target) && target.toRealPath().startsWith(root)) { "Method file is unavailable" }
                val psi = PsiManager.getInstance(project).findFile(LocalFileSystem.getInstance().findFileByNioFile(target) ?: error("File unavailable"))
                    ?: error("PSI unavailable")
                val matches = PsiTreeUtil.findChildrenOfType(psi, PsiMethod::class.java).filter { it.text == change.before }
                require(matches.size == 1 && SourceDigest.sha256(matches.single().text) == change.expectedSha256) {
                    "Method changed after Preview or is ambiguous"
                }
                if (change.targetMethod.isNotBlank()) validateMethodProposal(matches.single(), change)
            }
        }
    }

    private fun validateMethodProposal(before: PsiMethod, change: FileChange) {
        val proposal = PsiFileFactory.getInstance(project).createFileFromText("RestGuardSnippet.java",
            JavaFileType.INSTANCE, "class RestGuardSnippet {\n${change.after}\n}") as PsiJavaFile
        require(PsiTreeUtil.findChildOfType(proposal, PsiErrorElement::class.java) == null) { "Proposed API method has Java syntax errors" }
        val methods = proposal.classes.single().methods
        require(methods.size == 1) { "Refactor output must contain exactly one API method" }
        val after = methods.single()
        // The standalone proposal snippet has no source-file imports. Compare the
        // declared type syntax so an imported type does not look like a changed API.
        require(after.name == before.name && after.name == change.targetMethod &&
            after.returnTypeElement?.text == before.returnTypeElement?.text &&
            after.parameterList.parameters.map { it.name to it.typeElement?.text } ==
                before.parameterList.parameters.map { it.name to it.typeElement?.text } &&
            after.throwsList.text == before.throwsList.text) { "API method signature changed" }
        validateParameterAnnotations(before, after, change.allowRouteChange)
        val oldAnnotations = before.modifierList.annotations.map { it.text }
        val newAnnotations = after.modifierList.annotations.map { it.text }
        if (!change.allowHttpMethodChange && !change.allowRouteChange) {
            require(oldAnnotations == newAnnotations) { "API or security annotations changed without Policy authorization" }
        } else {
            fun mapping(items: List<String>) = items.filter { it.matches(Regex("@(Get|Post|Put|Patch|Delete)Mapping.*", RegexOption.DOT_MATCHES_ALL)) }
            val oldMapping = mapping(oldAnnotations); val newMapping = mapping(newAnnotations)
            require(oldMapping.size == 1 && newMapping.size == 1 &&
                (change.allowRouteChange || oldMapping.single().substringAfter('(', "").trimEnd(')') ==
                    newMapping.single().substringAfter('(', "").trimEnd(')')) &&
                newMapping.single().substringAfter('@').substringBefore("Mapping").uppercase() ==
                    (if (change.allowHttpMethodChange) change.approvedHttpMethodAfter else priorHttpMethod(change))) {
                "Proposed HTTP method or route differs from approved R1 Policy"
            }
            require(oldAnnotations.filterNot { it in oldMapping } == newAnnotations.filterNot { it in newMapping }) {
                "Security or other API annotations changed"
            }
        }
    }

    private fun priorHttpMethod(change: FileChange): String =
        Regex("@(Get|Post|Put|Patch|Delete)Mapping").find(change.before)?.groupValues?.get(1)?.uppercase().orEmpty()

    private fun validateJava(change: FileChange, target: Path) {
        require(change.after.isNotBlank()) { "Java file content is empty" }
        val psi = PsiFileFactory.getInstance(project).createFileFromText(target.fileName.toString(), JavaFileType.INSTANCE, change.after) as? PsiJavaFile
            ?: error("Invalid Java file")
        require(PsiTreeUtil.findChildOfType(psi, PsiErrorElement::class.java) == null) { "Java syntax error in proposed file" }
        val name = target.fileName.toString().removeSuffix(".java")
        require(psi.classes.any { it.name == name }) { "Java top-level class name does not match file name" }
        val normalized = target.toString().replace('\\', '/')
        val marker = "/src/main/java/"
        require(normalized.contains(marker)) { "New or modified file must be under src/main/java" }
        val packagePath = normalized.substringAfter(marker).substringBeforeLast('/').replace('/', '.')
        require(psi.packageName == packagePath) { "Java package does not match source path" }
        if (change.kind == EditKind.MODIFY) {
            val before = PsiFileFactory.getInstance(project).createFileFromText(target.fileName.toString(), JavaFileType.INSTANCE, change.before) as PsiJavaFile
            require(before.packageName == psi.packageName && before.classes.map { it.name }.toSet() == psi.classes.map { it.name }.toSet()) {
                "Existing Java package or classes changed"
            }
            fun expected(text: String) = if (change.routeRevert)
                text else RouteText.rewrite(text, change.routeRewrites)
            fun membersMatch(old: String, newer: String) = if (change.routeRevert)
                old == RouteText.rewrite(newer, change.routeRewrites) else expected(old) == newer
            before.classes.zip(psi.classes).forEach { (oldClass, newClass) ->
                require(oldClass.modifierList?.text == newClass.modifierList?.text &&
                    oldClass.fields.map { it.text }.zip(newClass.fields.map { it.text }).let { pairs ->
                        pairs.size == oldClass.fields.size && pairs.size == newClass.fields.size && pairs.all { membersMatch(it.first, it.second) } } &&
                    oldClass.innerClasses.map { it.text }.zip(newClass.innerClasses.map { it.text }).let { pairs ->
                        pairs.size == oldClass.innerClasses.size && pairs.size == newClass.innerClasses.size && pairs.all { membersMatch(it.first, it.second) } } &&
                    oldClass.initializers.map { it.text }.zip(newClass.initializers.map { it.text }).let { pairs ->
                        pairs.size == oldClass.initializers.size && pairs.size == newClass.initializers.size && pairs.all { membersMatch(it.first, it.second) } } &&
                    oldClass.extendsList?.text == newClass.extendsList?.text &&
                    oldClass.implementsList?.text == newClass.implementsList?.text) {
                    "Unrelated Java class structure changed"
                }
            }
            if (change.targetMethod.isNotBlank()) {
                val oldMethods = before.classes.flatMap { it.methods.asList() }
                val newMethods = psi.classes.flatMap { it.methods.asList() }
                val oldTarget = oldMethods.filter { it.name == change.targetMethod }
                val newTarget = newMethods.filter { it.name == change.targetMethod }
                require(oldTarget.size == 1 && newTarget.size == 1) { "Target API method was removed or made ambiguous" }
                require(oldTarget.single().parameterList.parameters.map { it.name to it.type.canonicalText } ==
                    newTarget.single().parameterList.parameters.map { it.name to it.type.canonicalText } &&
                    oldTarget.single().returnType?.canonicalText == newTarget.single().returnType?.canonicalText) {
                    "Target API signature changed"
                }
                validateParameterAnnotations(oldTarget.single(), newTarget.single(), change.allowRouteChange)
                val oldOther = oldMethods.filterNot { it.name == change.targetMethod }.map { it.text }
                val newOther = newMethods.filterNot { it.name == change.targetMethod }.map { it.text }
                require(oldOther.size == newOther.size && oldOther.zip(newOther).all {
                    membersMatch(it.first, it.second) }) { "Unrelated Java methods changed" }
                val oldAnnotations = oldTarget.single().modifierList.annotations.map { it.text }
                val newAnnotations = newTarget.single().modifierList.annotations.map { it.text }
                if (!change.allowHttpMethodChange && !change.allowRouteChange)
                    require(oldAnnotations == newAnnotations) { "API or security annotations changed without Policy authorization" }
                else {
                    fun mappingMethod(items: List<String>) = items.filter { it.matches(Regex("@(Get|Post|Put|Patch|Delete)Mapping.*", RegexOption.DOT_MATCHES_ALL)) }
                        .map { it.substringAfter('@').substringBefore("Mapping").uppercase() }
                    require(mappingMethod(oldAnnotations).size == 1 && mappingMethod(newAnnotations).size == 1 &&
                        mappingMethod(newAnnotations).single() ==
                            (if (change.allowHttpMethodChange) change.approvedHttpMethodAfter else mappingMethod(oldAnnotations).single())) {
                        "HTTP method differs from approved R1 Policy"
                    }
                    fun mappingArguments(items: List<String>) = items.filter { it.matches(Regex("@(Get|Post|Put|Patch|Delete)Mapping.*", RegexOption.DOT_MATCHES_ALL)) }
                        .map { it.substringAfter('(', "").trimEnd(')') }
                    require(change.allowRouteChange || mappingArguments(oldAnnotations) == mappingArguments(newAnnotations)) {
                        "API route or mapping arguments changed"
                    }
                    fun withoutMapping(items: List<String>) = items.filterNot { it.startsWith("@GetMapping") || it.startsWith("@PostMapping") ||
                        it.startsWith("@PutMapping") || it.startsWith("@PatchMapping") || it.startsWith("@DeleteMapping") }
                    require(withoutMapping(oldAnnotations) == withoutMapping(newAnnotations)) { "Security or other API annotations changed" }
                }
            }
        }
    }

    private fun validateParameterAnnotations(before: PsiMethod, after: PsiMethod, allowRouteChange: Boolean) {
        // A route policy may switch an identifier between query and path binding.
        // Other parameter annotations remain protected.
        val bindingNames = setOf("RequestParam", "PathVariable")
        fun names(method: PsiMethod) = method.parameterList.parameters.map { parameter ->
            parameter.annotations.map { annotation ->
                (annotation.nameReferenceElement?.referenceName.orEmpty() to annotation.parameterList.text)
            }
        }
        val old = names(before); val newer = names(after)
        require(old.size == newer.size) { "API method parameter count changed" }
        old.zip(newer).forEach { (previous, proposed) ->
            val oldFixed = if (allowRouteChange) previous.filterNot { it.first in bindingNames } else previous
            val newFixed = if (allowRouteChange) proposed.filterNot { it.first in bindingNames } else proposed
            require(oldFixed == newFixed) { "Parameter annotations changed without Policy authorization" }
        }
    }

    private fun documentText(target: Path): String {
        val virtual = LocalFileSystem.getInstance().findFileByNioFile(target) ?: error("File unavailable")
        return FileDocumentManager.getInstance().getDocument(virtual)?.text ?: Files.readString(target)
    }

    fun apply(change: FileChange): String {
        validate(change)
        if (change.kind == EditKind.CREATE) {
            val target = Path.of(change.filePath)
            Files.createDirectories(target.parent)
            Files.writeString(target, change.after, java.nio.file.StandardOpenOption.CREATE_NEW)
            LocalFileSystem.getInstance().refreshAndFindFileByNioFile(target)
            return "REAL_SOURCE_EDIT applied; created ${target.fileName}"
        }
        if (change.kind == EditKind.TEXT) {
            val virtual = LocalFileSystem.getInstance().findFileByNioFile(Path.of(change.filePath))
                ?: return "Route reference file unavailable"
            val document = FileDocumentManager.getInstance().getDocument(virtual)
                ?: return "Route reference document unavailable"
            WriteCommandAction.runWriteCommandAction(project, "RestGuard Update Route References", null, Runnable {
                document.setText(change.after)
            })
            PsiDocumentManager.getInstance(project).commitDocument(document)
            FileDocumentManager.getInstance().saveDocument(document)
            return "REAL_SOURCE_EDIT applied; route references updated"
        }
        val root = targetRoot.toRealPath()
        val target = Path.of(change.filePath).toRealPath()
        if (!target.startsWith(root) || target == root) return "Rejected: target outside selected project"
        val virtual = LocalFileSystem.getInstance().findFileByNioFile(target) ?: return "File unavailable"
        val document = FileDocumentManager.getInstance().getDocument(virtual) ?: return "Document unavailable"
        val psi = PsiManager.getInstance(project).findFile(virtual) ?: return "PSI unavailable"
        val range = if (change.kind == EditKind.MODIFY || change.kind == EditKind.TEXT) psi.textRange else {
            val matches = PsiTreeUtil.findChildrenOfType(psi, PsiMethod::class.java).filter { it.text == change.before }
            if (matches.size != 1 || SourceDigest.sha256(matches.single().text) != change.expectedSha256)
                return "Rejected: method changed or ambiguous"
            matches.single().textRange
        }
        WriteCommandAction.runWriteCommandAction(project, "RestGuard Apply Mock Refactoring", null, Runnable {
            document.replaceString(range.startOffset, range.endOffset, change.after)
        }, psi)
        PsiDocumentManager.getInstance(project).commitDocument(document)
        FileDocumentManager.getInstance().saveDocument(document)
        return "REAL_SOURCE_EDIT applied; Undo is available in IDEA"
    }

    fun revert(change: FileChange): String {
        if (change.kind == EditKind.CREATE) {
            val root = targetRoot.toRealPath()
            val target = Path.of(change.filePath).toAbsolutePath().normalize()
            require(target.startsWith(root) && Files.isRegularFile(target) && target.toRealPath().startsWith(root)) { "Created file is unavailable" }
            require(SourceDigest.sha256(Files.readString(target)) == SourceDigest.sha256(change.after)) {
                "Created file was modified after Apply; refusing to delete"
            }
            Files.delete(target)
            LocalFileSystem.getInstance().refreshAndFindFileByNioFile(target.parent)
            return "REAL_SOURCE_EDIT applied; created file removed"
        }
        return apply(FileChange(change.filePath, SourceDigest.sha256(change.after), change.after,
            change.before, change.kind, change.targetMethod, change.allowHttpMethodChange,
            if (change.allowHttpMethodChange) priorHttpMethod(change) else "", change.allowRouteChange,
            change.methodAfter, change.methodBefore, change.scoredMethodAfter,
            change.routeRewrites, true))
    }

    fun validateRevert(change: FileChange) {
        if (change.kind == EditKind.CREATE) {
            val target = Path.of(change.filePath).toAbsolutePath().normalize()
            require(target.startsWith(targetRoot.toRealPath()) && Files.isRegularFile(target) &&
                SourceDigest.sha256(Files.readString(target)) == SourceDigest.sha256(change.after)) {
                "Created file changed after Apply; Revert stopped before writing"
            }
        } else validate(FileChange(change.filePath, SourceDigest.sha256(change.after), change.after,
            change.before, change.kind, change.targetMethod, change.allowHttpMethodChange,
            if (change.allowHttpMethodChange) priorHttpMethod(change) else "", change.allowRouteChange,
            change.methodAfter, change.methodBefore, change.scoredMethodAfter,
            change.routeRewrites, true))
    }
}
