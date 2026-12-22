package org.restguard.idea

import com.intellij.openapi.application.ReadAction
import com.intellij.openapi.project.Project
import com.intellij.openapi.vfs.LocalFileSystem
import com.intellij.psi.PsiClass
import com.intellij.psi.PsiClassType
import com.intellij.psi.PsiField
import com.intellij.psi.PsiJavaFile
import com.intellij.psi.PsiManager
import com.intellij.psi.PsiMethod
import com.intellij.psi.PsiMethodCallExpression
import com.intellij.psi.search.GlobalSearchScope
import com.intellij.psi.search.searches.ClassInheritorsSearch
import com.intellij.psi.util.PsiTreeUtil
import java.nio.file.Path

/** One selected API plus only the Service declarations reached from its method calls. */
data class CrudyContext(val sources: Map<String, String>, val versions: List<ContextSource>,
                        val services: List<RelatedServiceMethod>, val unresolved: List<String>,
                        val files: Map<String, String> = emptyMap(),
                        val routeRulesOutSmell: Boolean = false,
                        val apiOnly: Boolean = false) {
    val complete: Boolean get() = unresolved.isEmpty() &&
        (services.isNotEmpty() || apiOnly)
}

/** Conservative URL check: an uncertain action-like segment still requires the Service body. */
internal fun hasCrudActionInRoute(path: String): Boolean {
    if (path.contains("<unresolved", ignoreCase = true)) return true
    val actions = listOf("create", "add", "insert", "get", "fetch", "query",
        "update", "modify", "edit", "delete", "remove")
    return path.split('/', '-', '_').any { segment ->
        val value = segment.trim('{', '}').lowercase()
        actions.any(value::startsWith)
    }
}

internal fun isInterfaceDeclared(method: PsiMethod, receiverClass: PsiClass): Boolean =
    method.findSuperMethods().any { it.containingClass?.isInterface == true } ||
        (receiverClass.isInterface && receiverClass.findMethodsByName(method.name, false).any { candidate ->
            candidate.parameterList.parametersCount == method.parameterList.parametersCount
        })

class CrudyContextBuilder(private val project: Project, private val root: Path,
                          private val readSource: (Path) -> String?) {
    fun collect(endpoint: ApiEndpoint): CrudyContext = ReadAction.compute<CrudyContext, RuntimeException> {
        val base = root.toRealPath()
        val filePath = Path.of(endpoint.filePath).toRealPath()
        require(filePath.startsWith(base)) { "API is outside the selected project" }
        val virtual = LocalFileSystem.getInstance().findFileByNioFile(filePath)
            ?: return@compute CrudyContext(emptyMap(), emptyList(), emptyList(), listOf("Controller file unavailable"))
        val psi = PsiManager.getInstance(project).findFile(virtual) as? PsiJavaFile
            ?: return@compute CrudyContext(emptyMap(), emptyList(), emptyList(), listOf("Controller PSI unavailable"))
        val controller = psi.classes.singleOrNull { it.qualifiedName == endpoint.controller }
            ?: return@compute CrudyContext(emptyMap(), emptyList(), emptyList(), listOf("Controller class changed"))
        val method = controller.methods.singleOrNull { it.name == endpoint.method && it.text == endpoint.source }
            ?: return@compute CrudyContext(emptyMap(), emptyList(), emptyList(), listOf("Selected API method changed"))
        val source = readSource(filePath) ?: return@compute CrudyContext(emptyMap(), emptyList(), emptyList(),
            listOf("Controller source cannot be read"))
        val versions = linkedMapOf(filePath.toString() to SourceDigest.sha256(source))
        val sources = linkedMapOf<String, String>()
        val files = linkedMapOf(controller.qualifiedName.orEmpty() to filePath.toString())
        val related = mutableListOf<RelatedServiceMethod>()
        val unresolved = mutableListOf<String>()
        val routeRulesOutSmell = endpoint.mappings.isNotEmpty() &&
            endpoint.mappings.all { !hasCrudActionInRoute(it.path) }
        // CRUDY requires an action-style route. For a resource route, the selected
        // method alone is sufficient evidence; inherited framework code is not sent.
        if (routeRulesOutSmell) return@compute CrudyContext(emptyMap(),
            versions.map { ContextSource(it.key, it.value) }, emptyList(), emptyList(),
            emptyMap(), true, true)
        val controllerName = controller.qualifiedName ?: endpoint.controller
        if (method.text.length > 40000) unresolved += "Selected API exceeds 40000 characters"
        else sources[controllerName] = method.text

        val calls = PsiTreeUtil.findChildrenOfType(method, PsiMethodCallExpression::class.java)
        for (call in calls) {
            val receiver = call.methodExpression.qualifierExpression?.reference?.resolve() as? PsiField ?: continue
            val serviceType = receiver.type as? PsiClassType ?: continue
            val service = serviceType.resolve() ?: continue
            if (!service.name.orEmpty().contains("Service", ignoreCase = true) &&
                !service.modifierList?.annotations.orEmpty().any { it.qualifiedName?.endsWith(".Service") == true }) continue
            val called = call.methodExpression.referenceName.orEmpty()
            val declared = call.resolveMethod()
            val implementations = if (service.isInterface) ClassInheritorsSearch.search(service,
                GlobalSearchScope.projectScope(project), true).findAll().filter { !it.isInterface && !it.hasModifierProperty("abstract") }
                else listOf(service)
            for (implementation in implementations) {
                val methodMatch = implementation.findMethodsByName(called, true).firstOrNull { candidate ->
                    candidate.parameterList.parametersCount == call.argumentList.expressions.size &&
                        (declared == null || candidate == declared ||
                            candidate.findSuperMethods().any { it == declared } ||
                            candidate.parameterList.parameters.map { it.type.canonicalText } ==
                                declared.parameterList.parameters.map { it.type.canonicalText }) &&
                        candidate.body != null && candidate.containingClass?.qualifiedName == implementation.qualifiedName
                }
                if (methodMatch == null) continue // Parent-class methods are outside this refactoring scope.
                val implementationFile = implementation.containingFile as? PsiJavaFile ?: continue
                val implementationName = implementation.qualifiedName ?: continue
                val implementationPath = implementationFile.virtualFile?.let { Path.of(it.path).toRealPath() } ?: continue
                if (!implementationPath.startsWith(base) || methodMatch.text.length > 40000) continue
                val implementationSource = readSource(implementationPath) ?: continue
                if (!implementationSource.contains(methodMatch.text)) continue
                val methodKey = "$implementationName.${methodMatch.name}_${SourceDigest.sha256(methodMatch.text).take(8)}"
                sources[methodKey] = methodMatch.text
                files[methodKey] = implementationPath.toString()
                versions[implementationPath.toString()] = SourceDigest.sha256(implementationSource)
                val interfaceDeclared = isInterfaceDeclared(methodMatch, service)
                related += RelatedServiceMethod(service.qualifiedName.orEmpty(), called,
                    implementationName, implementationPath.toString(),
                    interfaceDeclared, methodKey)
            }
        }
        if (related.isEmpty()) return@compute CrudyContext(emptyMap(),
            versions.map { ContextSource(it.key, it.value) }, emptyList(), emptyList(),
            emptyMap(), false, true)
        if (sources.size > 12 || sources.values.sumOf(String::length) > 120000)
            unresolved += "Controller–Service context exceeds backend limits"
        CrudyContext(sources, versions.map { ContextSource(it.key, it.value) }, related.distinct(),
            unresolved.distinct(), files, routeRulesOutSmell)
    }

}
