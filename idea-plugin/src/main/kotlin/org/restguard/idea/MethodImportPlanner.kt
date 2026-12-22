package org.restguard.idea

import com.intellij.ide.highlighter.JavaFileType
import com.intellij.openapi.fileEditor.FileDocumentManager
import com.intellij.openapi.project.Project
import com.intellij.openapi.vfs.LocalFileSystem
import com.intellij.psi.JavaPsiFacade
import com.intellij.psi.PsiClass
import com.intellij.psi.PsiFileFactory
import com.intellij.psi.PsiJavaCodeReferenceElement
import com.intellij.psi.PsiJavaFile
import com.intellij.psi.PsiManager
import com.intellij.psi.PsiMethod
import com.intellij.psi.PsiDocumentManager
import com.intellij.psi.search.GlobalSearchScope
import com.intellij.psi.util.PsiTreeUtil
import java.nio.file.Path

/** Turns resolvable class names anywhere in a proposed method into a previewable Controller edit. */
class MethodImportPlanner(private val project: Project) {
    fun prepare(result: WorkflowResult): WorkflowResult {
        val plan = result.plan ?: return result
        val methodChange = plan.changes.singleOrNull { it.kind == EditKind.METHOD } ?: return result
        val sourceFile = LocalFileSystem.getInstance().findFileByNioFile(Path.of(methodChange.filePath)) ?: return result
        val file = PsiManager.getInstance(project).findFile(sourceFile) as? PsiJavaFile ?: return result
        val document = FileDocumentManager.getInstance().getDocument(sourceFile) ?: return result
        if (!PsiDocumentManager.getInstance(project).isCommitted(document)) return result
        val source = document.text
        val methods = PsiTreeUtil.findChildrenOfType(file, PsiMethod::class.java)
        // Whole-file validation cannot distinguish overloaded methods by name.
        if (methods.count { it.name == methodChange.targetMethod } != 1) return result
        val method = methods
            .singleOrNull { it.name == methodChange.targetMethod && it.text == methodChange.before } ?: return result
        if (source.substring(method.textRange.startOffset, method.textRange.endOffset) != methodChange.before) return result

        val prefix = "class RestGuardSnippet {\n"
        val proposal = PsiFileFactory.getInstance(project).createFileFromText(
            "RestGuardSnippet.java", JavaFileType.INSTANCE, "$prefix${methodChange.after}\n}") as PsiJavaFile
        val proposedMethod = proposal.classes.singleOrNull()?.methods?.singleOrNull() ?: return result
        val finder = JavaPsiFacade.getInstance(project)
        val scope = GlobalSearchScope.allScope(project)
        val createdClasses = plan.changes.filter { it.kind == EditKind.CREATE }.mapNotNull { change ->
            val generated = PsiFileFactory.getInstance(project).createFileFromText(
                Path.of(change.filePath).fileName.toString(), JavaFileType.INSTANCE, change.after) as? PsiJavaFile
            generated?.classes?.singleOrNull()?.let { cls ->
                cls.qualifiedName?.let { it to cls.name.orEmpty() }
            }
        }.toMap()
        val candidate = Regex("(?:[a-z_][A-Za-z0-9_]*\\.)+[A-Z][A-Za-z0-9_]*(?:\\.[A-Z][a-z][A-Za-z0-9_]*)*")
        val references = PsiTreeUtil.findChildrenOfType(proposedMethod, PsiJavaCodeReferenceElement::class.java)
        val replacements = mutableListOf<Pair<IntRange, String>>()
        val imports = linkedSetOf<String>()
        for (match in candidate.findAll(methodChange.after)) {
            val fqn = match.value
            val reference = references.firstOrNull {
                it.text.startsWith(fqn) && (it.text.length == fqn.length || it.text[fqn.length] == '<') &&
                    it.textRange.startOffset - prefix.length == match.range.first
            } ?: continue
            val createdSimple = createdClasses[fqn]
            val resolved = reference.resolve() as? PsiClass ?: finder.findClass(fqn, scope)
            if (createdSimple == null && resolved?.qualifiedName != fqn) continue
            val simple = createdSimple ?: resolved?.name ?: continue
            if (hasNameConflict(file, simple, fqn, finder, scope) ||
                imports.any { it.substringAfterLast('.') == simple && it != fqn }) continue
            replacements += match.range to simple
            if (!fqn.startsWith("java.lang.") && !fqn.startsWith(file.packageName + ".") &&
                file.importList?.importStatements?.none { it.qualifiedName == fqn } != false) imports += fqn
        }
        for ((fqn, simple) in createdClasses) {
            if (references.none { it.text == simple } ||
                hasNameConflict(file, simple, fqn, finder, scope) ||
                imports.any { it.substringAfterLast('.') == simple && it != fqn }) continue
            if (!fqn.startsWith(file.packageName + ".") &&
                file.importList?.importStatements?.none { it.qualifiedName == fqn } != false) imports += fqn
        }
        if (replacements.isEmpty() && imports.isEmpty()) return result
        var shortened = methodChange.after
        for ((range, simple) in replacements.asReversed()) {
            shortened = shortened.replaceRange(range, simple)
        }
        var complete = source.replaceRange(method.textRange.startOffset, method.textRange.endOffset, shortened)
        if (imports.isNotEmpty()) {
            val newline = if (source.contains("\r\n")) "\r\n" else "\n"
            val existing = file.importList?.allImportStatements.orEmpty()
            val position = existing.lastOrNull()?.textRange?.endOffset
                ?: file.packageStatement?.textRange?.endOffset ?: 0
            val block = imports.sorted().joinToString(newline) { "import $it;" }
            val inserted = when {
                existing.isNotEmpty() -> newline + block
                file.packageStatement != null -> newline + newline + block
                else -> block + newline + newline
            }
            complete = complete.substring(0, position) + inserted + complete.substring(position)
        }
        val updated = methodChange.copy(expectedSha256 = SourceDigest.sha256(source),
            before = source, after = complete, kind = EditKind.MODIFY,
            methodBefore = methodChange.before, methodAfter = shortened,
            scoredMethodAfter = methodChange.after)
        val newPlan = plan.copy(changes = plan.changes.map { if (it === methodChange) updated else it },
            description = plan.description + " · Imports and the API method are previewed together")
        return result.copy(plan = newPlan)
    }

    private fun hasNameConflict(file: PsiJavaFile, simple: String, fqn: String, finder: JavaPsiFacade,
                                scope: GlobalSearchScope): Boolean {
        if (PsiTreeUtil.findChildrenOfType(file, PsiClass::class.java).any { it.name == simple }) return true
        val imports = file.importList
        if (imports?.importStatements.orEmpty().any {
                !it.isOnDemand && it.qualifiedName?.substringAfterLast('.') == simple && it.qualifiedName != fqn
            }) return true
        if (imports?.importStaticStatements.orEmpty().any { it.importReference?.referenceName == simple }) return true
        val packages = imports?.importStatements.orEmpty().filter { it.isOnDemand }
            .mapNotNull { it.qualifiedName } + listOf(file.packageName, "java.lang")
        if (packages.any { it.isNotBlank() && finder.findClass("$it.$simple", scope)?.qualifiedName != null &&
                    finder.findClass("$it.$simple", scope)?.qualifiedName != fqn }) return true
        return PsiTreeUtil.findChildrenOfType(file, PsiJavaCodeReferenceElement::class.java).any {
            it.text == simple && (it.resolve() as? PsiClass)?.qualifiedName != fqn
        }
    }
}
