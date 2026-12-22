package org.restguard.idea.ui

import com.intellij.icons.AllIcons
import com.intellij.openapi.Disposable
import com.intellij.openapi.application.ReadAction
import com.intellij.openapi.fileEditor.OpenFileDescriptor
import com.intellij.openapi.fileEditor.FileDocumentManager
import com.intellij.openapi.options.ShowSettingsUtil
import com.intellij.openapi.progress.ProgressIndicator
import com.intellij.openapi.progress.Task
import com.intellij.openapi.project.Project
import com.intellij.openapi.ui.Messages
import com.intellij.openapi.vfs.LocalFileSystem
import com.intellij.codeInsight.daemon.DaemonCodeAnalyzer
import com.intellij.ui.JBColor
import com.intellij.util.ui.JBUI
import com.intellij.util.ui.UIUtil
import org.restguard.idea.*
import java.awt.BorderLayout
import java.awt.Color
import java.awt.Dimension
import java.awt.FlowLayout
import java.awt.Font
import java.awt.event.MouseAdapter
import java.awt.event.MouseEvent
import java.nio.file.Path
import java.nio.file.Files
import java.time.Duration
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import javax.swing.*
import javax.swing.event.DocumentEvent
import javax.swing.event.DocumentListener
import javax.swing.tree.DefaultMutableTreeNode
import javax.swing.tree.DefaultTreeModel
import javax.swing.tree.DefaultTreeCellRenderer
import javax.swing.tree.TreePath
import javax.swing.text.SimpleAttributeSet
import javax.swing.text.StyleConstants

class RestGuardWorkbench(private val project: Project) : Disposable {
    val component = JPanel(BorderLayout())
    internal val state = RestGuardUiState(project.basePath)
    private val pages = JTabbedPane(JTabbedPane.TOP, JTabbedPane.WRAP_TAB_LAYOUT)
    private val mode = JLabel()
    private val settingsButton = JButton("Settings")
    private val globalCancel = JButton("Cancel Task")
    private val overviewTitle = JLabel(project.name)
    private val overviewDescription = JLabel()
    private val overviewMode = JLabel()
    private val overviewCards = ResponsiveCardGrid()
    private val controllersCard = SummaryCard("REST Controllers")
    private val apisCard = SummaryCard("REST APIs")
    private val pradCard = SummaryCard("PRAD Fixtures")
    private val crudyCard = SummaryCard("CRUDY Fixtures")
    private val lastScanStatus = JLabel()
    private val lastScanSummary = JTextArea()
    private val unmatchedSummary = JTextArea()
    private val recentActivity = JPanel()
    private val moduleBreakdown = JPanel()
    private val scopeSelector = JComboBox(arrayOf("Entire Microservice System", "Single Microservice", "Single API"))
    private val smellSelector = JComboBox(arrayOf("Poor REST API Design (PRAD)", "CRUDY Interface (CRUDY)"))
    private val serviceSelector = JComboBox<MicroserviceDescriptor>()
    private val controllerSelector = JComboBox<String>()
    private val apiSelector = JComboBox<ApiEndpoint>()
    private val controllerRow = row(JLabel("Controller"), controllerSelector)
    private val apiRow = row(JLabel("API"), apiSelector)
    private var apiChoices: List<ApiEndpoint> = emptyList()
    private val scopeSummary = JTextArea()
    private val scanButton = JButton("Scan Project", AllIcons.Actions.Find)
    private val sandboxButton = JButton("Create Sandbox")
    private val findingsButton = JButton("View Findings")
    private val cleanScanBanner = JPanel(BorderLayout(0, JBUI.scale(4)))
    private val cleanScanTitle = JLabel()
    private val cleanScanDetail = JTextArea()
    private val findQuery = JTextField(16)
    private val findType = JComboBox(arrayOf("All", "PRAD", "CRUDY"))
    private val findModule = JComboBox(arrayOf("All"))
    private val findStatus = JComboBox(arrayOf("All", "Selected", "Analyzed", "Applied"))
    private val tree = JTree(DefaultMutableTreeNode(project.name))
    private lateinit var findingSplit: JSplitPane
    private val findingDetails = JPanel()
    private val openButton = JButton("Open in Editor")
    private val analyzeButton = JButton("Analyze & Refactor", AllIcons.Actions.Execute)
    private val analysis = JPanel()
    private val refactoringTitle = JLabel()
    private val refactoringMode = JLabel()
    private val timeline = JPanel()
    private val changes = JPanel()
    private val generateButton = JButton("Generate Refactoring", AllIcons.Actions.Execute)
    private val refactorOpenButton = JButton("Open in Editor")
    private val previewButton = JButton("Preview Changes", AllIcons.Actions.Diff)
    private val applyButton = JButton("Apply to Sandbox")
    private val revertButton = JButton("Revert Changes", AllIcons.Actions.Rollback)
    private val toVerifyButton = JButton("Run Verification")
    private val verification = JPanel()
    private val verificationOverall = JLabel()
    private val verificationExplanation = JTextArea()
    private val firstFailure = JTextArea()
    private val openErrorButton = JButton("Open First Error")
    private val compileButton = JButton("Run Compile")
    private val testButton = JButton("Run Tests")
    private val cancelButton = JButton("Cancel")
    private val logQuery = JTextField(16)
    private val logTask = JComboBox(arrayOf("All"))
    private val logLevel = JComboBox(arrayOf("All", "INFO", "WARNING", "ERROR", "OUTPUT"))
    private val logText = JTextPane()
    private val logErrorButton = JButton("Open Build Error")
    @Volatile private var activeIndicator: ProgressIndicator? = null
    private var disposed = false
    private var updatingScopeUi = false

    init {
        component.add(JPanel(BorderLayout()).apply {
            border = JBUI.Borders.empty(6, 10)
            add(mode, BorderLayout.CENTER); add(row(settingsButton, globalCancel), BorderLayout.EAST)
        }, BorderLayout.NORTH)
        pages.addTab("Overview", overviewPage())
        pages.addTab("Findings", findingsPage())
        pages.addTab("Refactoring", refactoringPage())
        pages.addTab("Verification", verificationPage())
        pages.addTab("Logs", logsPage())
        pages.addChangeListener { render() }
        component.add(pages, BorderLayout.CENTER)
        scanButton.addActionListener { scan() }
        smellSelector.addActionListener { if (!updatingScopeUi) changeScope() }
        scopeSelector.addActionListener {
            if (!updatingScopeUi) {
                if (scopeSelector.selectedIndex == 2) loadApiChoices() else changeScope()
            }
        }
        serviceSelector.addActionListener {
            if (!updatingScopeUi) {
                if (scopeSelector.selectedIndex == 2) loadApiChoices()
                else if (scopeSelector.selectedIndex == 1) changeScope()
            }
        }
        controllerSelector.addActionListener { if (!updatingScopeUi) selectController() }
        apiSelector.addActionListener { if (!updatingScopeUi) changeScope() }
        apiSelector.renderer = object : DefaultListCellRenderer() {
            override fun getListCellRendererComponent(list: JList<*>?, value: Any?, index: Int,
                                                      selected: Boolean, focused: Boolean): java.awt.Component {
                val label = super.getListCellRendererComponent(list, value, index, selected, focused) as JLabel
                val api = value as? ApiEndpoint
                label.text = api?.let { "${it.signature} · ${it.httpMethod} ${it.path}" } ?: "Choose an API"
                return label
            }
        }
        sandboxButton.addActionListener { createSandbox() }
        findingsButton.addActionListener { pages.selectedIndex = 1 }
        openButton.addActionListener { openSource() }
        analyzeButton.addActionListener { runWorkflow() }
        generateButton.addActionListener { runWorkflow() }
        refactorOpenButton.addActionListener { openSource() }
        previewButton.addActionListener { preview() }
        applyButton.addActionListener { apply() }
        revertButton.addActionListener { revert() }
        toVerifyButton.addActionListener { pages.selectedIndex = 3 }
        compileButton.addActionListener { verify("compile") }
        testButton.addActionListener { verify("test") }
        openErrorButton.addActionListener { openBuildError() }
        logErrorButton.addActionListener { openBuildError() }
        cancelButton.addActionListener { activeIndicator?.cancel() }
        globalCancel.addActionListener { activeIndicator?.cancel() }
        settingsButton.addActionListener { settings() }
        findQuery.onChange { rebuildTree() }; findType.addActionListener { rebuildTree() }
        findModule.addActionListener { rebuildTree() }; findStatus.addActionListener { rebuildTree() }
        logQuery.onChange { renderLogs() }; logTask.addActionListener { renderLogs() }; logLevel.addActionListener { renderLogs() }
        tree.addTreeSelectionListener {
            val finding = (tree.lastSelectedPathComponent as? DefaultMutableTreeNode)?.userObject as? SmellFinding
            if (finding != null) { state.select(finding); render() }
        }
        tree.addMouseListener(object : MouseAdapter() {
            override fun mouseClicked(e: MouseEvent) { if (e.clickCount == 2) openSource() }
            override fun mousePressed(e: MouseEvent) = popup(e)
            override fun mouseReleased(e: MouseEvent) = popup(e)
            private fun popup(e: MouseEvent) {
                if (!e.isPopupTrigger) return
                tree.getPathForLocation(e.x, e.y)?.let { tree.selectionPath = it }
                JPopupMenu().apply {
                    add(JMenuItem("Open in Editor").apply { addActionListener { openSource() } })
                    add(JMenuItem("Analyze & Refactor").apply { isEnabled = state.selected != null; addActionListener { runWorkflow() } })
                }.show(tree, e.x, e.y)
            }
        })
        render()
        project.getService(RestGuardWorkbenchBridge::class.java).attach(this)
        discoverModules()
    }

    private fun overviewPage(): JComponent {
        overviewTitle.font = overviewTitle.font.deriveFont(Font.BOLD, overviewTitle.font.size2D + JBUI.scale(4))
        overviewDescription.foreground = UIUtil.getContextHelpForeground()
        overviewMode.foreground = UIUtil.getContextHelpForeground()
        overviewCards.apply { add(controllersCard); add(apisCard); add(pradCard); add(crudyCard) }
        recentActivity.layout = BoxLayout(recentActivity, BoxLayout.Y_AXIS)
        val header = JPanel(BorderLayout()).apply {
            isOpaque = false; alignmentX = java.awt.Component.LEFT_ALIGNMENT
            add(overviewTitle, BorderLayout.NORTH)
            add(overviewDescription, BorderLayout.SOUTH)
            add(overviewMode, BorderLayout.EAST)
        }
        val scanHead = JPanel(BorderLayout()).apply {
            isOpaque = false; alignmentX = java.awt.Component.LEFT_ALIGNMENT
            add(SectionHeader("Last Scan"), BorderLayout.WEST); add(lastScanStatus, BorderLayout.EAST)
        }
        listOf(lastScanSummary, unmatchedSummary).forEach {
            it.isEditable = false; it.isOpaque = false; it.lineWrap = true; it.wrapStyleWord = true
            it.font = UIUtil.getLabelFont(); it.columns = 28
        }
        unmatchedSummary.foreground = UIUtil.getContextHelpForeground()
        scopeSummary.apply { isEditable = false; isOpaque = false; lineWrap = true; wrapStyleWord = true
            font = UIUtil.getLabelFont(); columns = 28; foreground = UIUtil.getContextHelpForeground() }
        val actions = row(scanButton, findingsButton).apply { alignmentX = java.awt.Component.LEFT_ALIGNMENT }
        return scroll(WorkbenchPage().apply {
            add(header); add(Box.createVerticalStrut(JBUI.scale(10)))
            add(overviewCards); add(Box.createVerticalStrut(JBUI.scale(8)))
            add(SectionHeader("Scan Scope")); add(row(JLabel("Scope"), scopeSelector))
            add(row(JLabel("Smell Type"), smellSelector))
            add(row(JLabel("Service"), serviceSelector))
            add(controllerRow); add(apiRow); add(scopeSummary)
            add(scanHead); add(lastScanSummary); add(unmatchedSummary)
            add(SectionHeader("Modules in this scan")); add(moduleBreakdown)
            add(Box.createVerticalStrut(JBUI.scale(8))); add(actions)
            add(SectionHeader("Recent Activity")); add(recentActivity)
            add(row(sandboxButton).apply { alignmentX = java.awt.Component.LEFT_ALIGNMENT })
        })
    }

    private fun findingsPage(): JComponent {
        val filters = column().apply {
            add(row(JLabel("Search"), findQuery))
            add(row(JLabel("Type"), findType, JLabel("Module"), findModule))
            add(row(JLabel("Status"), findStatus))
            add(cleanScanBanner)
        }
        cleanScanBanner.apply {
            isOpaque = true; isVisible = false
            border = JBUI.Borders.empty(12, 14)
            alignmentX = java.awt.Component.LEFT_ALIGNMENT
            maximumSize = Dimension(Int.MAX_VALUE, JBUI.scale(100))
            add(cleanScanTitle.apply { font = font.deriveFont(Font.BOLD, font.size2D + JBUI.scale(2)) }, BorderLayout.NORTH)
            add(cleanScanDetail.apply {
                isEditable = false; isOpaque = false; lineWrap = true; wrapStyleWord = true
                font = UIUtil.getLabelFont(); columns = 28
            }, BorderLayout.CENTER)
        }
        tree.isRootVisible = true
        tree.showsRootHandles = true
        tree.cellRenderer = object : DefaultTreeCellRenderer() {
            override fun getTreeCellRendererComponent(tree: JTree, value: Any, selected: Boolean,
                                                      expanded: Boolean, leaf: Boolean, row: Int, hasFocus: Boolean): java.awt.Component {
                val label = super.getTreeCellRendererComponent(tree, value, selected, expanded, leaf, row, hasFocus) as JLabel
                val finding = (value as? DefaultMutableTreeNode)?.userObject as? SmellFinding
                if (finding != null) {
                    label.text = "${finding.type} · ${if (finding.analysis == null) "Mock candidate" else "Real finding"}"
                    label.icon = AllIcons.General.Warning
                    label.toolTipText = "${finding.endpoint.httpMethod} ${finding.endpoint.path} · ${finding.evidence}"
                }
                return label
            }
        }
        val detail = scroll(WorkbenchPage().apply {
            add(SectionHeader("Finding Details")); add(findingDetails)
            add(row(analyzeButton, openButton))
        })
        return JPanel(BorderLayout()).apply {
            add(filters, BorderLayout.NORTH)
            findingSplit = JSplitPane(JSplitPane.VERTICAL_SPLIT, JScrollPane(tree), detail).apply {
                resizeWeight = 0.42; isContinuousLayout = true
            }
            add(findingSplit, BorderLayout.CENTER)
            addComponentListener(object : java.awt.event.ComponentAdapter() {
                override fun componentResized(e: java.awt.event.ComponentEvent) {
                    val next = if (width < JBUI.scale(650)) JSplitPane.VERTICAL_SPLIT else JSplitPane.HORIZONTAL_SPLIT
                    if (findingSplit.orientation != next) { findingSplit.orientation = next; findingSplit.setDividerLocation(0.42) }
                }
            })
        }
    }

    private fun refactoringPage(): JComponent = scroll(WorkbenchPage().apply {
        add(JPanel(BorderLayout()).apply {
            isOpaque = false; alignmentX = java.awt.Component.LEFT_ALIGNMENT
            refactoringTitle.font = refactoringTitle.font.deriveFont(Font.BOLD, refactoringTitle.font.size2D + JBUI.scale(3))
            add(refactoringTitle, BorderLayout.WEST); add(refactoringMode, BorderLayout.EAST)
        })
        add(analysis)
        add(SectionHeader("Policy-Guided Workflow")); add(timeline)
        add(SectionHeader("Proposed Changes")); add(changes)
        add(SectionHeader("Actions"))
        add(row(refactorOpenButton).apply { alignmentX = java.awt.Component.LEFT_ALIGNMENT })
        add(row(generateButton, previewButton).apply { alignmentX = java.awt.Component.LEFT_ALIGNMENT })
        add(row(applyButton, toVerifyButton, revertButton).apply { alignmentX = java.awt.Component.LEFT_ALIGNMENT })
    })

    private fun verificationPage(): JComponent = scroll(WorkbenchPage().apply {
        add(JPanel(BorderLayout()).apply {
            isOpaque = false; alignmentX = java.awt.Component.LEFT_ALIGNMENT
            add(SectionHeader("Verification Summary"), BorderLayout.WEST)
            add(verificationOverall, BorderLayout.EAST)
        })
        add(verification); add(verificationExplanation); add(firstFailure); add(openErrorButton)
        add(SectionHeader("Maven Execution"))
        add(row(compileButton, testButton, cancelButton).apply { alignmentX = java.awt.Component.LEFT_ALIGNMENT })
        add(row(JButton("View Full Log").apply { addActionListener { pages.selectedIndex = 4 } },
            JButton("Maven Settings").apply { addActionListener { settings() } }).apply { alignmentX = java.awt.Component.LEFT_ALIGNMENT })
    })

    private fun logsPage(): JComponent = JPanel(BorderLayout()).apply {
        add(column().apply {
            add(row(JLabel("Search"), logQuery))
            add(row(JLabel("Task"), logTask, JLabel("Level"), logLevel))
            add(row(logErrorButton, JButton("Copy Visible").apply { addActionListener { java.awt.Toolkit.getDefaultToolkit().systemClipboard.setContents(java.awt.datatransfer.StringSelection(logText.text), null) } },
                JButton("Save Visible…").apply { addActionListener { saveLogs() } },
                JButton("Clear Visible").apply { addActionListener { clearVisibleLogs() } }))
        }, BorderLayout.NORTH)
        logText.isEditable = false; logText.font = UIUtil.getLabelFont()
        add(JScrollPane(logText), BorderLayout.CENTER)
    }

    private fun render() {
        if (disposed) return
        val configuredMode = RestGuardSettings.get().state.mode
        if (state.currentMode != configuredMode) {
            state.switchScope(state.currentScope, configuredMode)
            project.getService(FindingRepository::class.java).publish(state.currentScope, configuredMode,
                state.findings.takeIf { state.currentSession?.status == ScanStatus.COMPLETED }.orEmpty())
            DaemonCodeAnalyzer.getInstance(project).restart(this)
        }
        mode.text = "LIVE MODE" +
            "   |   ${project.name} · ${if (state.isSandbox) "Sandbox" else "Current project"}" +
            (state.running?.let { " · $it running" } ?: "")
        globalCancel.isVisible = state.running != null
        val selectedService = serviceSelector.selectedItem as? MicroserviceDescriptor
        scanButton.text = when (scopeSelector.selectedIndex) {
            1 -> "Scan Selected Service"
            2 -> "Scan Selected API"
            else -> "Scan Whole Project"
        }
        scanButton.isEnabled = state.running == null && project.basePath != null &&
            (scopeSelector.selectedIndex == 0 || (selectedService != null &&
                (scopeSelector.selectedIndex == 1 || (apiSelector.selectedItem as? ApiEndpoint)?.module == selectedService.id)))
        scanButton.toolTipText = if (project.basePath == null) "Open a project directory before scanning" else "Scan Java REST endpoints"
        scopeSelector.isEnabled = state.running == null
        smellSelector.isEnabled = state.running == null
        serviceSelector.isEnabled = state.running == null && scopeSelector.selectedIndex != 0
        controllerSelector.isEnabled = state.running == null && scopeSelector.selectedIndex == 2 && apiChoices.isNotEmpty()
        apiSelector.isEnabled = state.running == null && scopeSelector.selectedIndex == 2 && controllerSelector.selectedItem != null
        controllerRow.isVisible = scopeSelector.selectedIndex == 2
        apiRow.isVisible = scopeSelector.selectedIndex == 2
        val selectedApi = apiSelector.selectedItem as? ApiEndpoint
        scopeSummary.text = "Current Scope: ${when (scopeSelector.selectedIndex) {
            0 -> "Whole Project"
            1 -> selectedService?.displayName ?: "Choose a service"
            else -> listOfNotNull(selectedService?.displayName, controllerSelector.selectedItem as? String,
                selectedApi?.signature).joinToString(" / ").ifBlank { "Choose a service, Controller and API" }
        }}" +
            " · ${state.discoveredModules.size} Maven modules · ${state.discoveredModules.count { it.hasJavaSources }} with Java sources" +
            " · Cache: ${state.currentSession?.status ?: "NOT EVALUATED"}"
        sandboxButton.isEnabled = state.running == null && state.appliedWorkflow == null && !state.isSandbox && project.basePath != null
        sandboxButton.toolTipText = if (state.isSandbox) "Active sandbox: ${state.sandboxRoot}" else "Copy the current project and direct edits and Maven to that copy"
        val identity = ProjectIdentity.discover(project.basePath)
        val overview = OverviewSnapshot.from(state)
        pradCard.rename("PRAD Findings")
        crudyCard.rename("CRUDY Findings")
        val cleanScan = CleanScanMessage.from(state)
        overviewTitle.text = project.name
        overviewDescription.text = identity.description + (identity.declaredMavenModules?.let { " · $it Maven modules declared" } ?: "")
        overviewMode.text = "Live Mode"
        val pending = if (overview.evaluated) "" else "Not scanned"
        controllersCard.update(if (overview.evaluated) overview.controllers.toString() else "—", pending)
        apisCard.update(if (overview.evaluated) overview.apis.toString() else "—", pending)
        pradCard.update(overview.prad?.takeIf { overview.evaluated }?.toString() ?: "—")
        crudyCard.update(overview.crudy?.takeIf { overview.evaluated }?.toString() ?: "—")
        val scanError = state.logs.lastOrNull { it.task == "Scan" && it.level == "ERROR" }
        lastScanStatus.text = when {
            state.running == "Scan" -> "Scanning…"
            state.lastScanAttempt == ScanStatus.FAILED -> "Failed"
            state.lastScanAttempt == ScanStatus.CANCELLED -> "Cancelled"
            state.currentSession?.status == ScanStatus.STALE -> "Stale"
            (state.currentSession?.detectionFailed ?: 0) > 0 -> "Partial"
            cleanScan?.healthy == true -> "✅ No ${state.currentSmellType} smell detected"
            state.scannedAt != null -> "Completed"
            else -> "Not run"
        }
        lastScanStatus.foreground = if (cleanScan?.healthy == true)
            JBColor(Color(0x177A38), Color(0x70D990)) else UIUtil.getLabelForeground()
        lastScanSummary.text = if (project.basePath == null) "No project directory is open."
            else if (state.lastScanAttempt == ScanStatus.FAILED) "Scan failed: ${scanError?.message ?: "See Logs"}"
            else if (state.lastScanAttempt == ScanStatus.CANCELLED) "Scan cancelled; previous cached result may be stale."
            else if (state.scannedAt == null) "No project scan yet. Scan Project locates Java REST APIs."
            else "${time(state.scannedAt!!)} · ${state.currentScope} · ${state.currentSmellType} · " +
                "${overview.scannedModules} participating modules · ${overview.controllers} controllers · ${overview.apis} REST Handlers" +
                " · ${state.currentSession?.detectionSucceeded ?: 0} analyzed · ${state.currentSession?.detectionFailed ?: 0} failed · ${state.findings.size} findings"
        if (cleanScan != null) lastScanSummary.text += "\n${cleanScan.title}"
        cleanScanBanner.isVisible = cleanScan != null
        if (cleanScan != null) {
            cleanScanTitle.text = cleanScan.title
            cleanScanDetail.text = cleanScan.detail
            cleanScanBanner.background = if (cleanScan.healthy) JBColor(Color(0xEAF7ED), Color(0x183827))
                else JBColor(Color(0xF3F4F6), Color(0x303236))
            cleanScanTitle.foreground = if (cleanScan.healthy) JBColor(Color(0x177A38), Color(0x70D990))
                else UIUtil.getLabelForeground()
            cleanScanDetail.foreground = UIUtil.getLabelForeground()
        }
        unmatchedSummary.isVisible = false
        unmatchedSummary.text = ""
        moduleBreakdown.removeAll(); moduleBreakdown.layout = BoxLayout(moduleBreakdown, BoxLayout.Y_AXIS)
        if (state.currentSession == null) moduleBreakdown.add(EmptyState("Not evaluated in the selected scope"))
        else state.discoveredModules.filter { state.currentScope == ScanScope.WholeProject ||
            (state.currentScope as? ScanScope.Microservice)?.moduleStableId == it.id ||
            (state.currentScope as? ScanScope.SingleApi)?.moduleStableId == it.id }.forEach { module ->
            val apis = state.endpoints.filter { it.module == module.id }
            moduleBreakdown.add(KeyValueLine("${module.displayName} (${module.id})",
                "${apis.map { it.controller }.distinct().size} Controllers · ${apis.size} Handlers"))
        }
        moduleBreakdown.revalidate(); moduleBreakdown.repaint()
        recentActivity.removeAll()
        if (state.activity.isEmpty()) recentActivity.add(EmptyState("Scan this project to begin."))
        else state.activity.take(3).forEach { recentActivity.add(KeyValueLine("•", it)) }
        recentActivity.revalidate(); recentActivity.repaint()
        findingsButton.isEnabled = state.scannedAt != null
        findingsButton.isVisible = state.scannedAt != null
        renderFindingDetails(); renderRefactoring(); renderVerification(); renderLogs()
        val tasks = listOf("All") + state.logs.map { it.task }.distinct()
        val oldTask = logTask.selectedItem?.toString() ?: "All"
        if ((0 until logTask.itemCount).map { logTask.getItemAt(it) } != tasks) {
            logTask.model = DefaultComboBoxModel(tasks.toTypedArray()); logTask.selectedItem = oldTask.takeIf { it in tasks } ?: "All"
        }
    }

    private fun renderFindingDetails() {
        findingDetails.removeAll(); findingDetails.layout = BoxLayout(findingDetails, BoxLayout.Y_AXIS)
        val f = state.selected
        if (f == null) findingDetails.add(EmptyState("Select a finding; double-click to open its Java method."))
        else {
            findingDetails.add(SectionHeader((if (f.type == SmellType.PRAD) "Poor REST API Design" else "CRUDY Interface") +
                " · Live Analysis"))
            findingDetails.add(KeyValueLine("Location", "${f.endpoint.controller.substringAfterLast('.')}#${f.endpoint.method}()"))
            findingDetails.add(text(f.evidence))
            findingDetails.add(KeyValueLine("Module", f.endpoint.module))
            findingDetails.add(KeyValueLine("HTTP", f.endpoint.httpMethod))
            findingDetails.add(KeyValueLine("URI", f.endpoint.path))
            findingDetails.add(KeyValueLine("Service", f.endpoint.serviceTypes.joinToString().ifBlank { "Not identified" }))
            findingDetails.add(KeyValueLine("Source", "${f.endpoint.filePath}:${f.endpoint.offset}"))
            findingDetails.add(SectionHeader("Analysis"))
            val w = state.workflow?.takeIf { it.finding == f }
            findingDetails.add(KeyValueLine("Issue", w?.analysis?.issue ?: f.analysis?.issue ?: "Not analyzed"))
            findingDetails.add(KeyValueLine("Impact", w?.analysis?.impact ?: f.analysis?.impact ?: "Not analyzed"))
            findingDetails.add(KeyValueLine("Solution", w?.analysis?.solution ?: f.analysis?.solution ?: "Not analyzed"))
            if (f.type == SmellType.CRUDY) {
                findingDetails.add(SectionHeader("Related Service Context"))
                if (f.relatedServices.isEmpty()) findingDetails.add(EmptyState("No resolved Service source is available."))
                f.relatedServices.forEach { service ->
                    findingDetails.add(KeyValueLine("Service method", "${service.serviceClass}#${service.method}"))
                    findingDetails.add(KeyValueLine("Implementation", service.implementationClass ?: "Unresolved"))
                    findingDetails.add(JButton("Open ${service.method} in Service").apply {
                        alignmentX = java.awt.Component.LEFT_ALIGNMENT
                        addActionListener {
                            val virtual = LocalFileSystem.getInstance().refreshAndFindFileByPath(service.sourcePath)
                            if (virtual != null) OpenFileDescriptor(project, virtual).navigate(true)
                        }
                    })
                }
                if (f.analysis == null) findingDetails.add(EmptyState("Analysis details are unavailable; rescan this API."))
            }
        }
        openButton.isEnabled = f != null
        analyzeButton.isEnabled = f != null && state.running == null
        findingDetails.revalidate(); findingDetails.repaint()
    }

    private fun renderRefactoring() {
        val f = state.selected; val w = state.workflow
        refactoringTitle.text = f?.let { if (it.type == SmellType.PRAD) "Poor REST API Design" else "CRUDY Interface" } ?: "Refactoring"
        refactoringMode.text = "Live Mode"
        replace(analysis) {
            if (f == null) add(EmptyState("Choose a finding in Findings to begin."))
            else {
                val snapshot = RefactoringSnapshot.from(f, w)
                add(KeyValueLine("Method", f.endpoint.signature))
                add(SectionHeader("Detected issue"))
                add(text(snapshot.issue).apply { font = font.deriveFont(Font.BOLD) })
                snapshot.evidenceCode?.let { add(JLabel(it).apply {
                    font = Font(Font.MONOSPACED, Font.PLAIN, UIUtil.getLabelFont().size)
                    border = JBUI.Borders.empty(5, 8); toolTipText = "Source evidence: $it"
                }) }
                if (snapshot.beforeMethod != null && snapshot.afterMethod != null) {
                    val comparison = ResponsiveCardGrid().apply {
                        alignmentX = java.awt.Component.LEFT_ALIGNMENT
                        add(SummaryCard("Before", snapshot.beforeMethod))
                        add(SummaryCard("Proposed", snapshot.afterMethod))
                    }
                    add(comparison)
                }
                snapshot.warning?.let { add(text("⚠ $it")) }
                if (w == null) {
                    add(EmptyState("Generate a workflow to view analysis, policy and planned changes."))
                    state.logs.lastOrNull { it.task == "Agent" && it.level == "ERROR" }?.let {
                        add(SectionHeader("Refactoring stopped"))
                        add(text(it.message))
                    }
                } else {
                    add(SectionHeader("Re-analysis"))
                    val recheck = w.timeline.lastOrNull { it.label == "Re-analysis" }
                    if (recheck?.status == "PASSED") {
                        add(JLabel("✅ Smell eliminated").apply {
                            foreground = JBColor(Color(0x177A38), Color(0x70D990))
                            font = font.deriveFont(Font.BOLD)
                        })
                        add(text(recheck.detail))
                    } else if (!w.remediationComplete) {
                        add(JLabel("⚠ Smell remains after ${w.iterationCount} rounds").apply {
                            foreground = JBColor(Color(0xA66A00), Color(0xE4B95B))
                            font = font.deriveFont(Font.BOLD)
                        })
                        w.remainingIssues.forEach { add(text("⚠ $it")) }
                        add(text("This proposal is incomplete. If applied, review and finish the API refactoring manually."))
                    } else {
                        add(text(recheck?.detail ?: "No real re-analysis result available"))
                    }
                    add(SectionHeader("Policy"))
                    if (w.policy.policyIds.isEmpty()) add(EmptyState("No policy result returned"))
                    else w.policy.policyIds.forEach { add(KeyValueLine("Policy ID", it)) }
                    snapshot.policyLines.forEach { add(KeyValueLine("Fix intent", it)) }
                    add(KeyValueLine("Impact", w.analysis.impact))
                    add(KeyValueLine("Solution", w.analysis.solution))
                }
            }
        }
        replace(timeline) {
            if (w == null) {
                if (state.running == "Agent") add(AgentStep(WorkflowStep("Coordinator", "RUNNING", "Waiting for workflow result")))
                else add(EmptyState("Not started"))
            }
            else {
                w.timeline.forEach { add(AgentStep(assuranceMavenStep(state, it))) }
            }
        }
        replace(changes) {
            if (w?.plan == null) add(EmptyState(if (w == null) "No plan generated" else "Read-only result: no safe automatic plan for this finding."))
            else {
                add(text(w.plan.description))
                add(KeyValueLine("Modified Files", w.plan.changes.count { it.kind != EditKind.CREATE }.toString()))
                add(KeyValueLine("New Files", w.plan.changes.count { it.kind == EditKind.CREATE }.toString()))
                w.plan.changes.forEach { add(KeyValueLine(if (it.kind == EditKind.CREATE) "+ New file" else "M Modified file", it.filePath)) }
            }
            add(KeyValueLine("Edit target", state.targetRoot()?.toString() ?: "No project directory"))
            state.appliedWorkflow?.let { add(KeyValueLine("Applied task", "${it.finding.endpoint.controller.substringAfterLast('.')}#${it.finding.endpoint.method}()")) }
        }
        generateButton.isVisible = w == null
        generateButton.isEnabled = f != null && state.running == null
        refactorOpenButton.isEnabled = f != null
        previewButton.isVisible = w?.plan?.changes?.isNotEmpty() == true
        previewButton.isEnabled = w?.plan?.changes?.isNotEmpty() == true && state.running == null
        previewButton.toolTipText = if (previewButton.isEnabled) "Open IntelliJ native Diff viewer" else "Generate a supported plan first"
        applyButton.text = if (state.isSandbox) "Apply to Sandbox" else "Apply to Current Project"
        applyButton.isEnabled = state.canApply()
        applyButton.isVisible = w?.plan?.changes?.isNotEmpty() == true
        applyButton.toolTipText = when {
            state.targetRoot() == null -> "Open a project directory before applying"
            w?.plan?.changes?.isNotEmpty() != true -> "Generate a supported change plan first"
            !state.previewed -> "Preview the change before applying"
            state.appliedWorkflow != null && !state.canApply() ->
                "The previous edit is still tracked. Revert it, or scan the updated API to create a plan based on the current source"
            else -> "Apply the previewed method change to ${state.targetRoot()}"
        }
        revertButton.isEnabled = state.canRevert()
        revertButton.isVisible = state.appliedWorkflow != null
        toVerifyButton.isEnabled = state.appliedWorkflow != null
        toVerifyButton.isVisible = state.appliedWorkflow != null
    }

    private fun renderVerification() {
        val snapshot = VerificationSnapshot.from(state, ::sourceText)
        val mavenPassed = state.compile?.status == "PASSED" && state.test?.status == "PASSED"
        verificationOverall.text = if (mavenPassed) "✅ Maven Passed" else snapshot.overall.label
        verificationOverall.foreground = if (mavenPassed) JBColor(Color(0x177A38), Color(0x70D990)) else UIUtil.getLabelForeground()
        verificationOverall.font = verificationOverall.font.deriveFont(Font.BOLD)
        verificationOverall.icon = when {
            mavenPassed -> AllIcons.Actions.Checked
            else -> when (snapshot.overall) {
            CheckState.FAILED -> AllIcons.General.Error
            CheckState.PARTIAL -> AllIcons.General.Warning
            else -> AllIcons.General.Information
            }
        }
        verificationExplanation.apply {
            text = snapshot.explanation; isEditable = false; isOpaque = false
            lineWrap = true; wrapStyleWord = true; font = UIUtil.getLabelFont(); columns = 28
            border = JBUI.Borders.empty(9, 0)
        }
        firstFailure.apply {
            text = snapshot.firstFailure?.let { "First Maven error: $it" } ?: ""
            isVisible = snapshot.firstFailure != null
            isEditable = false; isOpaque = false; lineWrap = true; wrapStyleWord = true
            font = UIUtil.getLabelFont(); columns = 28
        }
        openErrorButton.isVisible = snapshot.sourceError != null
        openErrorButton.isEnabled = snapshot.sourceError != null
        replace(verification) {
            add(KeyValueLine("Target module", state.appliedWorkflow?.finding?.endpoint?.module ?: state.selected?.endpoint?.module ?: "Select a finding"))
            add(KeyValueLine("Maven project", (state.appliedRoot ?: state.targetRoot())?.toString() ?: "No project directory"))
            add(KeyValueLine("Source edit", if (state.appliedWorkflow != null) "REAL_SOURCE_EDIT applied" else "NOT APPLIED"))
            snapshot.checks.forEach { add(StatusRow(it)) }
            if (state.running?.startsWith("Maven") == true) add(EmptyState("${state.running} running… Cancel is available."))
        }
        val canRun = (state.appliedWorkflow != null || state.selected != null) && state.targetRoot() != null && state.running == null
        compileButton.isEnabled = canRun; testButton.isEnabled = canRun
        compileButton.toolTipText = if (canRun) "Run real Maven clean compile" else "Select a finding in a project"
        testButton.toolTipText = if (canRun) "Run real Maven clean test" else "Select a finding in a project"
        cancelButton.isEnabled = state.running?.startsWith("Maven") == true
        logErrorButton.isEnabled = snapshot.sourceError != null
    }

    internal fun sourceText(path: Path): String? = runCatching {
        ReadAction.compute<String?, RuntimeException> {
            LocalFileSystem.getInstance().findFileByNioFile(path)?.let {
                FileDocumentManager.getInstance().getDocument(it)?.text
            }
        } ?: Files.readString(path)
    }.getOrNull()

    private fun openBuildError() {
        val source = VerificationSnapshot.from(state).sourceError ?: return
        val root = (state.compile ?: state.test)?.directory?.let(Path::of) ?: state.appliedRoot ?: state.targetRoot() ?: return
        val candidate = Path.of(source.file)
        val target = (if (candidate.isAbsolute) candidate else root.resolve(candidate)).toAbsolutePath().normalize()
        if (!target.startsWith(root)) return
        val file = LocalFileSystem.getInstance().refreshAndFindFileByNioFile(target) ?: return
        OpenFileDescriptor(project, file, source.line - 1, 0).navigate(true)
    }

    private fun renderLogs() {
        val entries = state.filteredLogs(logQuery.text, logTask.selectedItem?.toString() ?: "All", logLevel.selectedItem?.toString() ?: "All")
        val document = logText.styledDocument
        document.remove(0, document.length)
        entries.forEach { entry ->
            val header = "[${time(entry.at)}] [${entry.task}] [${entry.level}]\n"
            val style = SimpleAttributeSet()
            val tone = when (entry.level) {
                "ERROR" -> UIManager.getColor("Label.errorForeground") ?: UIUtil.getLabelForeground()
                "WARNING" -> UIManager.getColor("Component.warningFocusColor") ?: UIUtil.getLabelForeground()
                else -> UIUtil.getContextHelpForeground()
            }
            StyleConstants.setForeground(style, tone)
            StyleConstants.setBold(style, entry.level in setOf("ERROR", "WARNING"))
            document.insertString(document.length, header, style)
            document.insertString(document.length, entry.message + "\n\n", null)
        }
        logText.caretPosition = logText.document.length
    }

    private fun rebuildTree() {
        if (disposed) return
        val root = DefaultMutableTreeNode(project.name + if (state.currentSession?.status == ScanStatus.STALE) " · STALE" else "")
        val found = state.filteredFindings(findQuery.text, findType.selectedItem?.toString() ?: "All",
            findModule.selectedItem?.toString() ?: "All", findStatus.selectedItem?.toString() ?: "All")
        found.groupBy { it.endpoint.module }.forEach { (module, byModule) ->
            val moduleNode = DefaultMutableTreeNode(module); root.add(moduleNode)
            byModule.groupBy { it.endpoint.controller }.forEach { (controller, byController) ->
                val controllerNode = DefaultMutableTreeNode(controller.substringAfterLast('.')); moduleNode.add(controllerNode)
                byController.groupBy { it.endpoint.identity }.forEach { (_, byMethod) ->
                    val methodNode = DefaultMutableTreeNode("${byMethod.first().endpoint.signature} · ${byMethod.first().endpoint.httpMethod} ${byMethod.first().endpoint.path}")
                    controllerNode.add(methodNode)
                    byMethod.forEach { methodNode.add(DefaultMutableTreeNode(it)) }
                }
            }
        }
        if (found.isEmpty()) root.add(DefaultMutableTreeNode(when {
            CleanScanMessage.from(state) != null -> "No findings in this completed scan"
            state.currentSession?.status == ScanStatus.STALE -> "Previous scan is stale; scan again for current results"
            state.scannedAt == null -> "Not scanned yet"
            else -> "No findings match filters"
        }))
        tree.model = DefaultTreeModel(root)
        for (i in 0 until tree.rowCount) tree.expandRow(i)
        state.selected?.let { selected ->
            val node = root.depthFirstEnumeration().asSequence().map { it as DefaultMutableTreeNode }.firstOrNull { it.userObject == selected }
            if (node != null) tree.selectionPath = TreePath(node.path)
        }
    }

    private fun openSource() {
        val f = state.selected ?: return
        val pointer = project.getService(FindingRepository::class.java).fresh(f.identity)?.methodPointer?.element
        if (pointer == null) { state.note("Navigation", "WARNING", "Finding is stale or unavailable; rescan before opening"); render(); return }
        val file = LocalFileSystem.getInstance().refreshAndFindFileByPath(f.endpoint.filePath) ?: return
        OpenFileDescriptor(project, file, pointer.nameIdentifier?.textOffset ?: f.endpoint.methodNameOffset).navigate(true)
    }

    private fun changeScope() {
        if (updatingScopeUi) return
        val selectedService = serviceSelector.selectedItem as? MicroserviceDescriptor
        val scope = when (scopeSelector.selectedIndex) {
            0 -> ScanScope.WholeProject
            1 -> selectedService?.let { ScanScope.Microservice(it.id) } ?: return
            else -> selectedService?.let { service ->
                ScanScope.SingleApi(service.id, (apiSelector.selectedItem as? ApiEndpoint)
                    ?.takeIf { it.module == service.id && it.controller == controllerSelector.selectedItem }?.identity)
            } ?: return
        }
        state.switchScope(scope, RestGuardSettings.get().state.mode,
            if (smellSelector.selectedIndex == 1) SmellType.CRUDY else SmellType.PRAD)
        project.getService(FindingRepository::class.java).publish(scope, RestGuardSettings.get().state.mode,
            state.findings.takeIf { state.currentSession?.status == ScanStatus.COMPLETED }.orEmpty())
        DaemonCodeAnalyzer.getInstance(project).restart(this)
        findModule.model = DefaultComboBoxModel((listOf("All") + state.endpoints.map { it.module }.distinct().sorted()).toTypedArray())
        rebuildTree(); render()
    }

    /** PSI-only indexing for the selectors. It must never call the LLM/backend. */
    private fun loadApiChoices() {
        val service = serviceSelector.selectedItem as? MicroserviceDescriptor ?: return
        updatingScopeUi = true
        try {
            apiChoices = emptyList()
            controllerSelector.model = DefaultComboBoxModel()
            apiSelector.model = DefaultComboBoxModel()
        } finally { updatingScopeUi = false }
        changeScope() // A pending SingleApi scope hides cached findings until an API is chosen.
        background("API index", "Index REST APIs in ${service.displayName}") { indicator ->
            indicator.text = "Reading Java PSI methods in ${service.displayName}"
            val choices = ProjectScanner(project).scan(ScanScope.Microservice(service.id), state.discoveredModules)
            SwingUtilities.invokeLater {
                if (!disposed && !indicator.isCanceled && scopeSelector.selectedIndex == 2 &&
                    (serviceSelector.selectedItem as? MicroserviceDescriptor)?.id == service.id) {
                    apiChoices = choices
                    updatingScopeUi = true
                    try {
                        controllerSelector.model = DefaultComboBoxModel(choices.map { it.controller }.distinct().toTypedArray())
                        controllerSelector.selectedIndex = -1
                        apiSelector.model = DefaultComboBoxModel()
                    } finally { updatingScopeUi = false }
                    state.note("API index", "INFO", "${choices.size} REST API methods available in ${service.displayName}; no Analysis request sent")
                    render()
                }
            }
        }
    }

    private fun selectController() {
        val controller = controllerSelector.selectedItem as? String
        updatingScopeUi = true
        try {
            apiSelector.model = DefaultComboBoxModel(apiChoices.filter { it.controller == controller }.toTypedArray())
            apiSelector.selectedIndex = -1
        } finally { updatingScopeUi = false }
        changeScope()
    }

    fun showFinding(id: FindingIdentity, refactoring: Boolean): Boolean {
        if (!state.focusFinding(id)) return false
        updatingScopeUi = true
        try {
            when (val scope = state.currentScope) {
                ScanScope.WholeProject -> scopeSelector.selectedIndex = 0
                is ScanScope.Microservice -> {
                    scopeSelector.selectedIndex = 1
                    serviceSelector.selectedItem = state.discoveredModules.firstOrNull { it.id == scope.moduleStableId }
                }
                is ScanScope.SingleApi -> {
                    scopeSelector.selectedIndex = 2
                    serviceSelector.selectedItem = state.discoveredModules.firstOrNull { it.id == scope.moduleStableId }
                    apiChoices = state.endpoints
                    controllerSelector.model = DefaultComboBoxModel(state.endpoints.map { it.controller }.distinct().toTypedArray())
                    controllerSelector.selectedItem = state.endpoints.firstOrNull { it.identity == scope.api }?.controller
                    apiSelector.model = DefaultComboBoxModel(state.endpoints.filter {
                        it.controller == controllerSelector.selectedItem }.toTypedArray())
                    apiSelector.selectedItem = state.endpoints.firstOrNull { it.identity == scope.api }
                }
            }
        } finally { updatingScopeUi = false }
        rebuildTree(); render(); pages.selectedIndex = if (refactoring) 2 else 1
        return true
    }

    fun sourceChanged(path: Path) {
        if (disposed) return
        state.sourceChanged(path)
        render()
    }

    private fun discoverModules() {
        val root = project.basePath ?: return
        background("Discovery", "Discover Maven modules") { indicator ->
            val outcome = runCatching { MavenModuleDiscovery().discover(Path.of(root)) }
            SwingUtilities.invokeLater {
                if (!disposed && !indicator.isCanceled) outcome.onSuccess { modules ->
                    state.discovered(modules)
                    val selectable = modules.filter(MicroserviceDescriptor::selectable)
                    updatingScopeUi = true
                    try { serviceSelector.model = DefaultComboBoxModel(selectable.toTypedArray()) }
                    finally { updatingScopeUi = false }
                    render()
                }.onFailure { state.note("Discovery", "ERROR", it.message ?: "Module discovery failed"); render() }
            }
        }
    }

    private fun scan() = background("Scan", "RestGuard Java PSI scan") { indicator ->
        project.getService(FindingRepository::class.java).publish(state.currentScope, RestGuardSettings.get().state.mode, emptyList())
        SwingUtilities.invokeLater { if (!disposed) DaemonCodeAnalyzer.getInstance(project).restart(this) }
        indicator.text = "Scanning Java controllers"
        val scope = state.currentScope
        val smellType = state.currentSmellType
        val started = java.time.Instant.now()
        val modules = state.discoveredModules.ifEmpty { MavenModuleDiscovery().discover(Path.of(project.basePath ?: error("Project path unavailable"))) }
        val endpoints = ProjectScanner(project).scan(scope, modules)
        if (indicator.isCanceled) {
            SwingUtilities.invokeLater { if (!disposed) { state.scanInterrupted(ScanStatus.CANCELLED, "Cancelled before publishing results"); DaemonCodeAnalyzer.getInstance(project).restart(this); render() } }
            return@background
        }
        val mode = RestGuardSettings.get().state.mode
        val failures = mutableListOf<String>()
        val client = RealRestGuardClient()
        check(client.health()) { "Live backend is not ready; use Test Connection for details" }
        val found = endpoints.mapIndexedNotNull { index, endpoint ->
            if (indicator.isCanceled) return@background
            indicator.text = "Live $smellType Analysis ${index + 1}/${endpoints.size}: ${endpoint.controller.substringAfterLast('.')}#${endpoint.method}"
            indicator.fraction = (index + 1).toDouble() / endpoints.size.coerceAtLeast(1)
            runCatching {
                val context = if (smellType == SmellType.CRUDY)
                    CrudyContextBuilder(project, Path.of(project.basePath ?: error("Project path unavailable")), ::sourceText)
                        .collect(endpoint) else null
                client.scan(endpoint, smellType, context)
            }.getOrElse { error ->
                failures += "${endpoint.controller}#${endpoint.signature}: ${error.message}"
                null
            }
        }
        if (indicator.isCanceled) {
            SwingUtilities.invokeLater { if (!disposed) { state.scanInterrupted(ScanStatus.CANCELLED, "Cancelled; no partial findings published"); DaemonCodeAnalyzer.getInstance(project).restart(this); render() } }
            return@background
        }
        SwingUtilities.invokeLater {
            if (!disposed && !indicator.isCanceled && state.currentScope == scope &&
                state.currentSmellType == smellType && RestGuardSettings.get().state.mode == mode) {
                project.getService(FindingRepository::class.java).publish(scope, mode, found)
                state.discovered(modules)
                state.scanned(endpoints, found, mode, started, smellType, endpoints.size - failures.size, failures.size)
                failures.forEach { state.note("Scan", "WARNING", it) }
                val modules = listOf("All") + endpoints.map { it.module }.distinct().sorted()
                findModule.model = DefaultComboBoxModel(modules.toTypedArray())
                rebuildTree(); render(); pages.selectedIndex = 0
                DaemonCodeAnalyzer.getInstance(project).restart(this)
            }
        }
    }

    private fun runWorkflow() {
        val finding = state.selected ?: return
        if (project.getService(FindingRepository::class.java).fresh(finding.identity) == null) {
            state.note("Agent", "ERROR", "Finding ${finding.identity} is STALE; rescan before analysis")
            render(); return
        }
        val taskId = "Agent"
        background(taskId, "RestGuard Agent workflow") { indicator ->
            val outcome = runCatching {
                val root = Path.of(project.basePath ?: error("Project path unavailable"))
                val roots = listOf(root.resolve("src/main/java")) +
                    state.discoveredModules.map { it.root.resolve("src/main/java") }
                val context = if (finding.type == SmellType.CRUDY) finding.detectionContext else
                    RelatedClassContext(root, roots, ::sourceText).collect(finding.endpoint)
                val (raw, contextNames) = RealRestGuardClient(projectRoot = root)
                    .executeWorkflow(finding, context) to context.keys
                val warnings = mutableListOf<String>()
                val imported = runCatching { ReadAction.compute<WorkflowResult, RuntimeException> {
                    MethodImportPlanner(project).prepare(raw)
                } }.getOrElse { warnings += "Import planning skipped: ${it.message}"; raw }
                val routed = project.basePath?.let { path -> runCatching {
                    RouteReferencePlanner(project, Path.of(path), ::sourceText).prepare(imported)
                }.getOrElse { warnings += "Route reference planning skipped: ${it.message}"; imported } } ?: imported
                Triple(routed, contextNames, warnings)
            }
            SwingUtilities.invokeLater {
                if (!disposed && !indicator.isCanceled && state.selected == finding) {
                    outcome.onSuccess { (prepared, contextNames, warnings) ->
                        warnings.forEach { state.note("Refactoring", "WARNING", it) }
                        state.workflow(prepared, ::sourceText)
                        if (contextNames.isNotEmpty()) state.note("Agent", "INFO",
                            "Refactor context: ${contextNames.sorted().joinToString()}")
                        project.getService(FindingRepository::class.java).enrich(prepared)
                        DaemonCodeAnalyzer.getInstance(project).restart(this)
                        pages.selectedIndex = 2
                    }
                        .onFailure { state.workflowFailed(finding, it.message ?: "Workflow failed"); pages.selectedIndex = 2 }
                    render()
                }
            }
        }
    }

    private fun preview() {
        val outcome = runCatching {
            state.workflow?.takeIf { it.finding.type == SmellType.CRUDY }?.let {
                require(!state.crudyContextStale(it, ::sourceText)) {
                    "CRUDY Controller–Service context changed; rescan before Preview"
                }
            }
            val changes = targetChanges(state.workflow?.plan?.changes.orEmpty())
            changes.forEach { SafeEdits(project, state.targetRoot()!!).preview(it) }
        }
        outcome.onSuccess { state.previewed() }
            .onFailure { state.note("Refactoring", "ERROR", it.message ?: "Preview failed") }
        render()
    }

    private fun apply() {
        if (!state.canApply()) return
        val root = state.targetRoot() ?: return
        val changes = runCatching { targetChanges(state.workflow?.plan?.changes.orEmpty()) }
            .getOrElse { state.note("Refactoring", "ERROR", it.message ?: "Invalid target"); render(); return }
        val affected = changes.joinToString("\n") { "• " + root.relativize(Path.of(it.filePath)).toString() }
        val method = state.selected?.endpoint?.method ?: "selected method"
        val targetName = if (state.isSandbox) "sandbox copy" else "currently open project"
        val confirmation = "This will modify the $targetName.\nProject: $root\nMethod: $method\nFiles (${changes.size}):\n$affected\n\n" +
            (state.workflow?.takeIf { !it.remediationComplete }?.let {
                "Remaining ${it.finding.type} after ${it.iterationCount} rounds:\n${it.remainingIssues.joinToString("\n") { issue -> "• $issue" }}\n" +
                    "This edit still needs manual adjustment after Apply.\n\n"
            } ?: "") +
            "Project path and method SHA-256 will be checked again before writing. Apply the previewed edit?"
        if (Messages.showYesNoDialog(project, confirmation, "RestGuard · Apply to ${if (state.isSandbox) "Sandbox" else "Current Project"}", null) != Messages.YES) return
        val editor = SafeEdits(project, root)
        val preflight = runCatching {
            state.workflow?.takeIf { it.finding.type == SmellType.CRUDY }?.let {
                require(!state.crudyContextStale(it, ::sourceText)) {
                    "CRUDY Controller–Service context changed; rescan before Apply"
                }
            }
            require(changes.map { it.filePath }.distinct().size == changes.size) { "Plan contains duplicate files" }
            val modifiedText = changes.filter { it.kind != EditKind.CREATE }.joinToString("\n") { it.after }
            changes.filter { it.kind == EditKind.CREATE }.forEach { created ->
                val className = Path.of(created.filePath).fileName.toString().removeSuffix(".java")
                require(Regex("\\b${Regex.escape(className)}\\b").containsMatchIn(modifiedText)) {
                    "New Java class $className is not referenced by modified source"
                }
            }
            changes.forEach(editor::validate)
        }
        if (preflight.isFailure) {
            state.note("Refactoring", "ERROR", "Apply preflight failed: ${preflight.exceptionOrNull()?.message}")
            render(); return
        }
        val done = mutableListOf<FileChange>()
        val outcomes = mutableListOf<String>()
        for (change in changes) {
            val outcome = runCatching { editor.apply(change) }.getOrElse { "Apply failed: ${it.message}" }
            outcomes += outcome
            if (outcome.startsWith("REAL_SOURCE_EDIT applied")) done += change else break
        }
        if (done.size != changes.size) {
            done.asReversed().forEach { change ->
                outcomes += "Rollback: ${runCatching { editor.revert(change) }.getOrElse { "Failed: ${it.message}" }}"
            }
        }
        outcomes.forEach { state.note("Refactoring", if (it.startsWith("REAL_SOURCE_EDIT applied")) "INFO" else "ERROR", it) }
        if (outcomes.all { it.startsWith("REAL_SOURCE_EDIT applied") }) { state.markApplied(); pages.selectedIndex = 3 }
        render()
    }

    private fun revert() {
        if (!state.canRevert()) return
        if (Messages.showYesNoDialog(project, "Revert the exact RestGuard change?", "RestGuard", null) != Messages.YES) return
        val root = state.appliedRoot ?: return
        val outcomes = runCatching {
            val editor = SafeEdits(project, root)
            targetChanges(state.appliedWorkflow?.plan?.changes.orEmpty(), root).also { planned ->
                planned.forEach(editor::validateRevert)
            }.asReversed().map(editor::revert)
        }.getOrElse { listOf("Revert failed: ${it.message}") }
        outcomes.forEach { state.note("Refactoring", if (it.startsWith("REAL_SOURCE_EDIT applied")) "INFO" else "ERROR", it) }
        if (outcomes.all { it.startsWith("REAL_SOURCE_EDIT applied") }) {
            state.reverted()
        }
        render()
    }

    private fun verify(goal: String) {
        val root = state.appliedRoot ?: state.targetRoot() ?: return
        val taskFinding = state.appliedWorkflow?.finding ?: state.selected ?: return
        val module = taskFinding.endpoint.module
        val taskId = "Maven $goal"
        background(taskId, "RestGuard Maven $goal") { indicator ->
            val outcome = runCatching { MavenVerifier().run(root, module, goal, isCancelled = { indicator.isCanceled }) }
            SwingUtilities.invokeLater {
                if (!disposed) {
                    outcome.onSuccess { state.verified(goal, it, taskFinding) }
                        .onFailure { state.note(taskId, "ERROR", it.message ?: "Maven failed") }
                    render()
                }
            }
        }
    }

    private fun createSandbox() {
        val source = project.basePath?.let(Path::of) ?: return
        if (state.isSandbox || state.appliedWorkflow != null) return
        background("Sandbox", "Create RestGuard sandbox") { indicator ->
            val outcome = runCatching { SandboxManager().create(source) }
            SwingUtilities.invokeLater {
                if (!disposed && !indicator.isCanceled) {
                    outcome.onSuccess { state.activateSandbox(it) }
                        .onFailure { state.note("Sandbox", "ERROR", it.message ?: "Sandbox creation failed") }
                    render()
                }
            }
        }
    }

    private fun targetChanges(changes: List<FileChange>, target: Path = state.targetRoot() ?: error("Project path unavailable")): List<FileChange> {
        val source = project.basePath?.let(Path::of) ?: error("Project path unavailable")
        return changes.map { EditTargeting.map(it, source, target) }
    }

    private fun background(id: String, title: String, work: (ProgressIndicator) -> Unit) {
        if (state.running != null) return
        state.setRunning(id); render()
        object : Task.Backgroundable(project, title, true) {
            override fun run(indicator: ProgressIndicator) {
                activeIndicator = indicator
                try { work(indicator) }
                catch (ex: Exception) { SwingUtilities.invokeLater { if (!disposed) {
                    if (id == "Scan") { state.scanInterrupted(ScanStatus.FAILED, ex.message ?: "Scan failed"); DaemonCodeAnalyzer.getInstance(project).restart(this@RestGuardWorkbench) }
                    else state.note(id, "ERROR", ex.message ?: "Task failed")
                    render()
                } } }
                finally { SwingUtilities.invokeLater { if (!disposed) { activeIndicator = null; state.setRunning(null); render() } } }
            }
        }.queue()
    }

    private fun settings() {
        ShowSettingsUtil.getInstance().showSettingsDialog(project, RestGuardConfigurable::class.java)
        render()
    }

    private fun saveLogs() {
        val chooser = JFileChooser().apply { selectedFile = java.io.File("restguard-logs.txt") }
        if (chooser.showSaveDialog(component) == JFileChooser.APPROVE_OPTION) runCatching {
            chooser.selectedFile.writeText(logText.text)
        }.onFailure { state.note("Logs", "ERROR", it.message ?: "Save failed"); render() }
    }
    private fun clearVisibleLogs() {
        val visible = state.filteredLogs(logQuery.text, logTask.selectedItem?.toString() ?: "All", logLevel.selectedItem?.toString() ?: "All").toSet()
        state.logs.removeAll(visible); render()
    }

    override fun dispose() {
        disposed = true; activeIndicator?.cancel()
        project.getService(RestGuardWorkbenchBridge::class.java).detach(this)
    }

    private fun replace(panel: JPanel, fill: JPanel.() -> Unit) {
        panel.removeAll(); panel.layout = BoxLayout(panel, BoxLayout.Y_AXIS); panel.fill(); panel.revalidate(); panel.repaint()
    }
    private fun column() = JPanel().apply { layout = BoxLayout(this, BoxLayout.Y_AXIS); border = JBUI.Borders.empty(8) }
    private fun section(title: String, body: JComponent) = JPanel(BorderLayout(0, JBUI.scale(5))).apply {
        alignmentX = java.awt.Component.LEFT_ALIGNMENT
        border = JBUI.Borders.emptyBottom(12)
        add(JLabel(title).apply { font = font.deriveFont(Font.BOLD) }, BorderLayout.NORTH)
        add(body, BorderLayout.CENTER)
    }
    private fun row(vararg parts: JComponent) = JPanel(FlowLayout(FlowLayout.LEFT, JBUI.scale(6), JBUI.scale(3))).apply {
        alignmentX = java.awt.Component.LEFT_ALIGNMENT; parts.forEach(::add)
    }
    private fun field(label: String, value: String) = column().apply {
        add(JLabel(label).apply { font = font.deriveFont(Font.BOLD) })
        add(text(value)); border = JBUI.Borders.emptyBottom(8)
    }
    private fun text(value: String) = JTextArea(value).apply {
        isEditable = false; isOpaque = false; lineWrap = true; wrapStyleWord = true; columns = 28
        font = UIUtil.getLabelFont()
        border = JBUI.Borders.empty(2, 0); alignmentX = java.awt.Component.LEFT_ALIGNMENT
    }
    private fun scroll(body: JComponent) = JScrollPane(body).apply {
        border = null; horizontalScrollBarPolicy = JScrollPane.HORIZONTAL_SCROLLBAR_NEVER
        verticalScrollBar.unitIncrement = JBUI.scale(16)
    }
    private fun JTextField.onChange(action: () -> Unit) = document.addDocumentListener(object : DocumentListener {
        override fun insertUpdate(e: DocumentEvent) = action()
        override fun removeUpdate(e: DocumentEvent) = action()
        override fun changedUpdate(e: DocumentEvent) = action()
    })
    private fun time(at: java.time.Instant) = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss").withZone(ZoneId.systemDefault()).format(at)
}
