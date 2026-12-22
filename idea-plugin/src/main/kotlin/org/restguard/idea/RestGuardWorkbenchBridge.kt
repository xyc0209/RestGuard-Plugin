package org.restguard.idea

import com.intellij.openapi.components.Service
import org.restguard.idea.ui.RestGuardWorkbench
import java.lang.ref.WeakReference
import java.nio.file.Path

@Service(Service.Level.PROJECT)
class RestGuardWorkbenchBridge {
    private var current: WeakReference<RestGuardWorkbench>? = null
    fun attach(workbench: RestGuardWorkbench) { current = WeakReference(workbench) }
    fun detach(workbench: RestGuardWorkbench) { if (current?.get() === workbench) current = null }
    fun open(id: FindingIdentity, refactoring: Boolean): Boolean = current?.get()?.showFinding(id, refactoring) == true
    fun sourceChanged(path: Path) { current?.get()?.sourceChanged(path) }
}
