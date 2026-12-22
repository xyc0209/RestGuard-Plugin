package org.restguard.idea

import com.intellij.openapi.project.Project
import com.intellij.openapi.project.DumbAware
import com.intellij.openapi.wm.ToolWindow
import com.intellij.openapi.wm.ToolWindowFactory
import com.intellij.ui.content.ContentFactory
import org.restguard.idea.ui.RestGuardWorkbench

class RestGuardToolWindowFactory : ToolWindowFactory, DumbAware {
    override fun createToolWindowContent(project: Project, toolWindow: ToolWindow) {
        val workbench = RestGuardWorkbench(project)
        val content = ContentFactory.getInstance().createContent(workbench.component, "", false)
        content.setDisposer(workbench)
        toolWindow.contentManager.addContent(content)
    }
}
