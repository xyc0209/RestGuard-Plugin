package org.restguard.idea

import com.intellij.openapi.application.ReadAction
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.fileEditor.FileDocumentManager
import com.intellij.openapi.components.Service
import com.intellij.openapi.project.Project
import com.intellij.openapi.vfs.LocalFileSystem
import com.intellij.openapi.vfs.VirtualFileManager
import com.intellij.openapi.vfs.newvfs.BulkFileListener
import com.intellij.openapi.vfs.newvfs.events.VFileEvent
import com.intellij.psi.PsiJavaFile
import com.intellij.psi.PsiManager
import com.intellij.psi.PsiMethod
import com.intellij.psi.SmartPointerManager
import com.intellij.psi.SmartPsiElementPointer
import com.intellij.psi.util.PsiTreeUtil
import java.nio.file.Path
import java.nio.file.Files

data class FindingRecord(val finding: SmellFinding, val methodPointer: SmartPsiElementPointer<PsiMethod>?,
                         val analysis: AnalysisResult? = null, val source: String = "LIVE MODE")

/** Per-project immutable snapshots. Inspection reads these; it never starts a scan or a backend request. */
@Service(Service.Level.PROJECT)
class FindingRepository(private val project: Project) {
    @Volatile private var records: Map<FindingIdentity, FindingRecord> = emptyMap()

    init {
        project.messageBus.connect(project).subscribe(VirtualFileManager.VFS_CHANGES, object : BulkFileListener {
            override fun after(events: MutableList<out VFileEvent>) {
                events.mapNotNull { it.file?.path?.takeIf { path -> path.endsWith(".java") } }
                    .map(Path::of).distinct().forEach { changed ->
                        if (records.values.any { record ->
                                Path.of(record.finding.endpoint.identity.sourceFile) == changed.toAbsolutePath().normalize() ||
                                    record.finding.contextSources.any { Path.of(it.path).toAbsolutePath().normalize() == changed.toAbsolutePath().normalize() }
                            }) {
                            invalidateFile(changed)
                            ApplicationManager.getApplication().invokeLater {
                                if (!project.isDisposed) project.getService(RestGuardWorkbenchBridge::class.java).sourceChanged(changed)
                            }
                        }
                    }
            }
        })
    }

    @Synchronized
    fun publish(scope: ScanScope, mode: String, findings: List<SmellFinding>) {
        require(mode == RestGuardSettings.LIVE_MODE) { "Only Live Mode findings are supported" }
        val fresh = ReadAction.compute<Map<FindingIdentity, FindingRecord>, RuntimeException> {
            findings.distinctBy(SmellFinding::identity).associate { finding ->
                val file = LocalFileSystem.getInstance().findFileByPath(finding.endpoint.filePath.replace('\\', '/'))
                val psi = file?.let { PsiManager.getInstance(project).findFile(it) as? PsiJavaFile }
                val method = psi?.let { PsiTreeUtil.findChildrenOfType(it, PsiMethod::class.java)
                    .firstOrNull { candidate -> candidate.textOffset == finding.endpoint.offset &&
                        SourceDigest.sha256(candidate.text) == finding.endpoint.sourceVersion } }
                finding.identity to FindingRecord(finding,
                    method?.let { SmartPointerManager.getInstance(project).createSmartPsiElementPointer(it) },
                    finding.analysis ?: records[finding.identity]?.takeIf { it.finding.endpoint.sourceVersion == finding.endpoint.sourceVersion }?.analysis,
                    "LIVE MODE")
            }
        }
        records = fresh
    }

    fun forMethod(method: PsiMethod): List<FindingRecord> {
        val file = method.containingFile?.virtualFile ?: return emptyList()
        val path = Path.of(file.path).toAbsolutePath().normalize().toString()
        val className = method.containingClass?.qualifiedName ?: return emptyList()
        val signature = method.name + "(" + method.parameterList.parameters.joinToString(",") { it.type.canonicalText } + ")"
        val version = SourceDigest.sha256(method.text)
        return records.values.filter { record ->
            val api = record.finding.endpoint
            api.identity.sourceFile == path && api.controller == className && api.signature == signature &&
                api.sourceVersion == version && contextFresh(record.finding) &&
                    (record.methodPointer?.element?.isEquivalentTo(method) != false)
        }
    }

    fun fresh(id: FindingIdentity): FindingRecord? {
        val record = records[id] ?: return null
        return ReadAction.compute<FindingRecord?, RuntimeException> {
            val method = record.methodPointer?.element ?: return@compute null
            record.takeIf { forMethod(method).any { it.finding.identity == id } }
        }
    }

    @Synchronized fun invalidateFile(path: Path) {
        val normalized = path.toAbsolutePath().normalize()
        records = records.filterValues { record ->
            Path.of(record.finding.endpoint.identity.sourceFile) != normalized &&
                record.finding.contextSources.none { Path.of(it.path).toAbsolutePath().normalize() == normalized }
        }
    }
    private fun contextFresh(finding: SmellFinding): Boolean = finding.contextSources.all { source ->
        runCatching {
            val path = Path.of(source.path)
            val virtual = LocalFileSystem.getInstance().findFileByNioFile(path)
            val text = virtual?.let { FileDocumentManager.getInstance().getDocument(it)?.text } ?: Files.readString(path)
            SourceDigest.sha256(text) == source.sha256
        }.getOrDefault(false)
    }
    @Synchronized fun enrich(workflow: WorkflowResult) {
        val id = workflow.finding.identity
        records[id]?.let { records = records + (id to it.copy(analysis = workflow.analysis)) }
    }
}
