package org.restguard.idea

import com.intellij.openapi.options.Configurable
import com.intellij.openapi.options.ConfigurationException
import com.intellij.util.ui.JBUI
import java.awt.BorderLayout
import java.awt.GridBagConstraints
import java.awt.GridBagLayout
import java.nio.file.Files
import java.nio.file.Path
import javax.swing.*

class RestGuardConfigurable : Configurable {
    private val mode = JLabel("LIVE MODE")
    private val backend = JTextField()
    private val connection = JLabel()
    private val testConnection = JButton("Test Connection")
    private val analysisTimeout = JSpinner(SpinnerNumberModel(180, 1, 1200, 1))
    private val refactorTimeout = JSpinner(SpinnerNumberModel(900, 1, 1200, 1))
    private val maven = JTextField()
    private val mavenCharset = JComboBox(arrayOf("AUTO", "UTF-8", "GBK", "SYSTEM"))
    private val profiles = JTextField()
    private val wrapper = JCheckBox("Prefer project Maven wrapper")
    private val sandbox = JCheckBox("Require isolated sandbox for source edits")
    private val preview = JCheckBox("Require native Diff preview")
    private val automatic = JCheckBox("Automatic verification after apply")
    private val iterations = JSpinner(SpinnerNumberModel(3, 1, 10, 1))
    private val tabs = JTabbedPane()
    private var baseline: List<Any?> = emptyList()

    init {
        tabs.addTab("General", topAligned(form().apply {
            addRow("Execution mode", mode)
            addRow("RestGuard Coordinator URL", backend)
            addRow("Connection status", JPanel(BorderLayout(4, 0)).apply {
                add(connection, BorderLayout.CENTER); add(testConnection, BorderLayout.EAST)
            })
            addRow("", JLabel("Live mode calls the independent Coordinator; Scan starts Analysis."))
        }))
        tabs.addTab("Connectivity", topAligned(form().apply {
            addRow("Analysis timeout (s)", analysisTimeout)
            addRow("Refactor timeout (s)", refactorTimeout)
            addRow("", JLabel("Agent URLs, model and credentials are configured on the Coordinator host."))
        }))
        tabs.addTab("Build & Verification", topAligned(form().apply {
            addRow("Maven executable", JPanel(BorderLayout(4, 0)).apply {
                add(maven, BorderLayout.CENTER)
                add(JButton("Browse…").apply { addActionListener { browseMaven() } }, BorderLayout.EAST)
            })
            addRow("Wrapper", wrapper); addRow("Maven profiles", profiles)
            addRow("Maven output charset", mavenCharset)
            addRow("", JLabel("AUTO tries UTF-8 first, then GBK on Windows."))
            addRow("JAVA_HOME", JLabel("IDEA runtime JDK (set automatically for Maven)"))
            addRow("Build commands", JLabel("clean compile / clean test; selected API service only"))
        }))
        tabs.addTab("Refactoring & Safety", topAligned(form().apply {
            addRow("Sandbox", sandbox); addRow("Diff", preview)
            addRow("Automatic verification", automatic); addRow("Maximum iterations", iterations)
            addRow("Apply confirmation", JLabel("Always required before modifying source"))
        }))
        testConnection.addActionListener { checkConnection() }
    }

    override fun getDisplayName() = "RestGuard"
    override fun createComponent(): JComponent = JPanel(BorderLayout()).apply { add(tabs, BorderLayout.CENTER); reset() }
    override fun isModified(): Boolean = snapshot() != baseline

    override fun apply() {
        val valid = runCatching { val uri = java.net.URI(backend.text.trim()); uri.scheme in setOf("http", "https") && uri.host != null }.getOrDefault(false)
        if (!valid) throw ConfigurationException("Enter an HTTP(S) Backend URL with a host.", "RestGuard")
        val path = maven.text.trim()
        if (path.isNotEmpty() && path != "mvn" && path != "mvn.cmd" && !Files.isRegularFile(Path.of(path)))
            throw ConfigurationException("Maven executable does not exist. Use Browse to select mvn.cmd or leave 'mvn' for automatic discovery.", "RestGuard")
        RestGuardSettings.get().state.apply {
            mode = RestGuardSettings.LIVE_MODE
            backendUrl = backend.text.trim()
            analysisTimeoutSeconds = this@RestGuardConfigurable.analysisTimeout.value as Int
            refactorTimeoutSeconds = this@RestGuardConfigurable.refactorTimeout.value as Int
            mavenExecutable = path; useWrapper = wrapper.isSelected; mavenProfiles = profiles.text.trim()
            mavenOutputCharset = mavenCharset.selectedItem as String
            useSandbox = sandbox.isSelected; requireDiffPreview = preview.isSelected
            enableAutomaticVerification = automatic.isSelected; maxIterations = iterations.value as Int
        }
        baseline = snapshot()
    }

    override fun reset() {
        RestGuardSettings.get().state.let {
            backend.text = it.backendUrl
            analysisTimeout.value = it.analysisTimeoutSeconds; refactorTimeout.value = it.refactorTimeoutSeconds
            maven.text = it.mavenExecutable; wrapper.isSelected = it.useWrapper; profiles.text = it.mavenProfiles
            mavenCharset.selectedItem = it.mavenOutputCharset
            sandbox.isSelected = it.useSandbox; preview.isSelected = it.requireDiffPreview
            automatic.isSelected = it.enableAutomaticVerification; iterations.value = it.maxIterations
        }
        connection.text = "Coordinator · click Test Connection for full readiness"
        testConnection.isEnabled = true
        baseline = snapshot()
    }

    override fun disposeUIResources() = Unit

    private fun checkConnection() {
        val uri = runCatching { java.net.URI(backend.text.trim()) }.getOrNull()
        if (uri?.host == null || uri.scheme !in setOf("http", "https")) {
            connection.text = "Invalid HTTP(S) URL"; return
        }
        connection.text = "Checking Agents, MCP tools and model…"; testConnection.isEnabled = false
        object : SwingWorker<RealRestGuardClient.Readiness, Unit>() {
            override fun doInBackground(): RealRestGuardClient.Readiness =
                runCatching { RealRestGuardClient(backend.text.trim()).readiness() }
                    .getOrElse { RealRestGuardClient.Readiness("unavailable", it.message.orEmpty()) }
            override fun done() {
                val result = runCatching { get() }.getOrElse { RealRestGuardClient.Readiness("unavailable", it.message.orEmpty()) }
                connection.text = when (result.status) {
                    "ready" -> "✅ RestGuard Ready · ${result.detail}"
                    "partial" -> "⚠ Partially Ready · ${result.detail}"
                    else -> "Unavailable · ${result.detail}"
                }
                connection.foreground = when (result.status) {
                    "ready" -> java.awt.Color(0x2E, 0xA0, 0x44)
                    "partial" -> java.awt.Color(0xB0, 0x7A, 0x00)
                    else -> java.awt.Color(0xC7, 0x3D, 0x3D)
                }
                testConnection.isEnabled = true
            }
        }.execute()
    }
    private fun browseMaven() {
        val chooser = JFileChooser().apply { dialogTitle = "Select Maven executable"; fileSelectionMode = JFileChooser.FILES_ONLY }
        if (chooser.showOpenDialog(tabs) == JFileChooser.APPROVE_OPTION) maven.text = chooser.selectedFile.absolutePath
    }
    private fun snapshot() = listOf(backend.text, analysisTimeout.value,
        refactorTimeout.value, maven.text, wrapper.isSelected, profiles.text, mavenCharset.selectedItem,
        sandbox.isSelected, preview.isSelected, automatic.isSelected, iterations.value)

    private fun topAligned(panel: JPanel): JComponent = JPanel(BorderLayout()).apply { add(panel, BorderLayout.NORTH) }

    private class form : JPanel(GridBagLayout()) {
        private var row = 0
        init { border = JBUI.Borders.empty(12) }
        fun addRow(label: String, field: JComponent) {
            val left = GridBagConstraints().apply { gridx = 0; gridy = row; anchor = GridBagConstraints.NORTHWEST; insets = JBUI.insets(4, 0, 4, 12) }
            val right = GridBagConstraints().apply { gridx = 1; gridy = row; weightx = 1.0; fill = GridBagConstraints.HORIZONTAL; insets = JBUI.insets(4, 0) }
            add(JLabel(label), left); add(field, right); row++
        }
    }
}
