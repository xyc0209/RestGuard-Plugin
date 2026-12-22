package org.restguard.idea

import com.intellij.ide.highlighter.JavaFileType
import com.intellij.openapi.application.ReadAction
import com.intellij.openapi.project.Project
import com.intellij.openapi.roots.ProjectFileIndex
import com.intellij.psi.*
import com.intellij.psi.search.FileTypeIndex
import com.intellij.psi.search.GlobalSearchScope
import java.nio.file.Path

/** One ApiEndpoint per Java handler method; mapping variants remain metadata on that handler. */
class ProjectScanner(private val project: Project) {
    fun scan(scope: ScanScope = ScanScope.WholeProject,
             modules: List<MicroserviceDescriptor> = project.basePath?.let { MavenModuleDiscovery().discover(Path.of(it)) }.orEmpty()
    ): List<ApiEndpoint> = ReadAction.compute<List<ApiEndpoint>, RuntimeException> {
        val root = project.basePath?.let { Path.of(it).toAbsolutePath().normalize() }
        val candidates = if (modules.isEmpty() && root != null) listOf(MicroserviceDescriptor(
            root.fileName.toString(), root.fileName.toString(), ".", root, ModuleKind.CANDIDATE, true)) else modules
        val selected = ScanScopeSelector.select(candidates, scope)
        val manager = PsiManager.getInstance(project)
        FileTypeIndex.getFiles(JavaFileType.INSTANCE, GlobalSearchScope.projectScope(project)).asSequence()
            .filter { ProjectFileIndex.getInstance(project).isInSourceContent(it) }
            .mapNotNull { file ->
                val path = Path.of(file.path).toAbsolutePath().normalize()
                val module = ScanScopeSelector.sourceModule(path, selected) ?: return@mapNotNull null
                module to file
            }
            .flatMap { (module, file) ->
                val psi = manager.findFile(file) as? PsiJavaFile ?: return@flatMap emptySequence()
                extract(psi, module.id, file.path).asSequence()
            }.distinctBy(ApiEndpoint::identity)
            .sortedWith(compareBy(ApiEndpoint::module, ApiEndpoint::controller, ApiEndpoint::methodNameOffset)).toList()
            .let { ScanScopeSelector.filterEndpoints(it, scope) }
    }

    fun extract(psi: PsiJavaFile, moduleId: String, filePath: String): List<ApiEndpoint> =
        psi.classes.asSequence().filter(::isController).flatMap { cls ->
            val bases = cls.modifierList?.annotations.orEmpty().filter(::isRequestMapping)
                .flatMap(::mappingPaths).ifEmpty { listOf("") }
            val services = cls.fields.mapNotNull { field -> (field.type as? PsiClassType)?.let { it.resolve()?.qualifiedName ?: it.className } }
                .filter { it.contains("Service") }
            cls.methods.asSequence().mapNotNull { method ->
                val annotations = method.modifierList.annotations.filter(::isMapping)
                if (annotations.isEmpty()) return@mapNotNull null
                val mappings = annotations.flatMap { annotation ->
                    val verbs = mappingVerbs(annotation)
                    val paths = mappingPaths(annotation)
                    bases.flatMap { base -> paths.flatMap { leaf -> verbs.map { EndpointMapping(it, joinPath(base, leaf)) } } }
                }.distinct()
                val primary = mappings.firstOrNull() ?: EndpointMapping("ANY", "/")
                ApiEndpoint(moduleId, cls.qualifiedName ?: cls.name.orEmpty(), method.name,
                    primary.httpMethod, primary.path, filePath, method.textOffset,
                    method.name + "(" + method.parameterList.parameters.joinToString(",") { it.type.canonicalText } + ")",
                    services, method.text, mappings, method.nameIdentifier?.textOffset ?: method.textOffset)
            }
        }.toList()

    private fun isController(cls: PsiClass): Boolean = cls.modifierList?.annotations.orEmpty().any {
        it.qualifiedName in CONTROLLERS || it.nameReferenceElement?.referenceName in setOf("RestController", "Controller")
    }
    private fun isRequestMapping(a: PsiAnnotation): Boolean = a.qualifiedName == REQUEST_MAPPING ||
        a.nameReferenceElement?.referenceName == "RequestMapping"
    private fun isMapping(a: PsiAnnotation): Boolean = a.qualifiedName in MAPPINGS ||
        a.nameReferenceElement?.referenceName in MAPPING_NAMES

    private fun mappingPaths(annotation: PsiAnnotation): List<String> {
        val value = annotation.findDeclaredAttributeValue("path") ?: annotation.findDeclaredAttributeValue("value")
            ?: return listOf("")
        return values(value).map { expression ->
            val constant = JavaPsiFacade.getInstance(project).constantEvaluationHelper.computeConstantExpression(expression)
            when (constant) {
                is String -> constant
                else -> "<unresolved:${expression.text.take(40)}>"
            }
        }.ifEmpty { listOf("") }
    }
    private fun mappingVerbs(annotation: PsiAnnotation): List<String> {
        return when (annotation.nameReferenceElement?.referenceName ?: annotation.qualifiedName?.substringAfterLast('.')) {
            "GetMapping" -> listOf("GET"); "PostMapping" -> listOf("POST")
            "PutMapping" -> listOf("PUT"); "DeleteMapping" -> listOf("DELETE")
            "PatchMapping" -> listOf("PATCH")
            else -> annotation.findDeclaredAttributeValue("method")?.let(::values)?.map {
                (it as? PsiReferenceExpression)?.referenceName ?: "<unresolved:${it.text.take(40)}>"
            }?.ifEmpty { listOf("ANY") } ?: listOf("ANY")
        }
    }
    private fun values(value: PsiAnnotationMemberValue): List<PsiExpression> = when (value) {
        is PsiArrayInitializerMemberValue -> value.initializers.filterIsInstance<PsiExpression>()
        is PsiExpression -> listOf(value)
        else -> emptyList()
    }
    private fun joinPath(base: String, leaf: String): String = "/" + listOf(base, leaf)
        .map { it.trim('/') }.filter(String::isNotBlank).joinToString("/")

    companion object {
        private const val REQUEST_MAPPING = "org.springframework.web.bind.annotation.RequestMapping"
        private val MAPPING_NAMES = setOf("GetMapping", "PostMapping", "PutMapping", "DeleteMapping", "PatchMapping", "RequestMapping")
        private val MAPPINGS = MAPPING_NAMES.map { "org.springframework.web.bind.annotation.$it" }.toSet()
        private val CONTROLLERS = setOf("org.springframework.web.bind.annotation.RestController", "org.springframework.stereotype.Controller")
    }
}
