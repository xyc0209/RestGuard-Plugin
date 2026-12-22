package org.restguard.idea

import com.intellij.codeInspection.LocalInspectionTool
import com.intellij.codeInspection.LocalQuickFix
import com.intellij.codeInspection.ProblemDescriptor
import com.intellij.codeInspection.ProblemHighlightType
import com.intellij.codeInspection.ProblemsHolder
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.project.Project
import com.intellij.openapi.wm.ToolWindowManager
import com.intellij.psi.JavaElementVisitor
import com.intellij.psi.PsiElementVisitor
import com.intellij.psi.PsiMethod

class RestGuardSmellInspection : LocalInspectionTool() {
    override fun buildVisitor(holder: ProblemsHolder, isOnTheFly: Boolean): PsiElementVisitor = object : JavaElementVisitor() {
        override fun visitMethod(method: PsiMethod) {
            val name = method.nameIdentifier ?: return
            val records = holder.project.getService(FindingRepository::class.java).forMethod(method)
            if (records.isEmpty()) return
            val fixes = records.flatMap { listOf(OpenFindingFix(it.finding.identity, false),
                OpenFindingFix(it.finding.identity, true)) }
            holder.registerProblem(name, tooltip(records), ProblemHighlightType.GENERIC_ERROR_OR_WARNING,
                *fixes.toTypedArray())
        }
    }

    internal fun tooltip(records: List<FindingRecord>): String = buildString {
        append("<html><b>RestGuard · REST API smell</b><br/>")
        records.forEachIndexed { index, record ->
            if (index > 0) append("<hr/>")
            val finding = record.finding
            val api = finding.endpoint
            append("<b>${finding.type}</b> · ${escape(api.module)} · ${escape(api.controller.substringAfterLast('.'))}#${escape(api.method)}<br/>")
            append("${escape(api.httpMethod)} ${escape(api.path)}<br/>")
            append("<b>Issue:</b> ${escape(record.analysis?.issue ?: finding.evidence)}<br/>")
            append("<b>Evidence:</b> ${escape(finding.evidence)}<br/>")
            record.analysis?.let {
                append("<b>Impact:</b> ${escape(it.impact)}<br/>")
                append("<b>Suggested solution:</b> ${escape(it.solution)}<br/>")
            }
        }
        append("<i>${escape(records.first().source)}. Use Alt+Enter to view or analyze in RestGuard.</i></html>")
    }

    companion object {
        fun escape(value: String): String = value.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace("\"", "&quot;").replace("'", "&#39;")
    }
}

private class OpenFindingFix(private val id: FindingIdentity, private val refactor: Boolean) : LocalQuickFix {
    override fun getFamilyName(): String = "RestGuard"
    override fun getName(): String = if (refactor) "Refactor with RestGuard… (${id.type})" else "View finding in RestGuard (${id.type})"
    override fun startInWriteAction(): Boolean = false
    override fun applyFix(project: Project, descriptor: ProblemDescriptor) {
        val repository = project.getService(FindingRepository::class.java)
        if (repository.fresh(id) == null) return
        ApplicationManager.getApplication().invokeLater {
            if (project.isDisposed || repository.fresh(id) == null) return@invokeLater
            ToolWindowManager.getInstance(project).getToolWindow("RestGuard")?.activate {
                project.getService(RestGuardWorkbenchBridge::class.java).open(id, refactor)
            }
        }
    }
}
