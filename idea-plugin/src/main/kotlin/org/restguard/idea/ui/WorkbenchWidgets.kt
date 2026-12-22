package org.restguard.idea.ui

import com.intellij.icons.AllIcons
import com.intellij.ui.JBColor
import com.intellij.util.ui.JBUI
import com.intellij.util.ui.UIUtil
import org.restguard.idea.WorkflowStep
import java.awt.*
import java.awt.event.ComponentAdapter
import java.awt.event.ComponentEvent
import java.awt.event.ContainerAdapter
import java.awt.event.ContainerEvent
import javax.swing.*

/** Width-tracking page; long text wraps instead of widening the Tool Window. */
class WorkbenchPage : JPanel(), Scrollable {
    init {
        layout = BoxLayout(this, BoxLayout.Y_AXIS)
        border = JBUI.Borders.empty(12)
        addContainerListener(object : ContainerAdapter() {
            override fun componentAdded(e: ContainerEvent) {
                (e.child as? JComponent)?.alignmentX = Component.LEFT_ALIGNMENT
            }
        })
    }
    override fun getPreferredScrollableViewportSize(): Dimension = preferredSize
    override fun getScrollableUnitIncrement(visibleRect: Rectangle, orientation: Int, direction: Int) = JBUI.scale(18)
    override fun getScrollableBlockIncrement(visibleRect: Rectangle, orientation: Int, direction: Int) = visibleRect.height - JBUI.scale(18)
    override fun getScrollableTracksViewportWidth() = true
    override fun getScrollableTracksViewportHeight() = false
}

class ResponsiveCardGrid : JPanel() {
    var columns: Int = 2; private set
    init {
        isOpaque = false
        layout = GridLayout(0, columns, JBUI.scale(8), JBUI.scale(8))
        addComponentListener(object : ComponentAdapter() {
            override fun componentResized(e: ComponentEvent) { updateColumns(width) }
        })
    }
    fun updateColumns(availableWidth: Int) {
        val next = if (availableWidth < JBUI.scale(460)) 1 else 2
        if (next != columns) {
            columns = next
            layout = GridLayout(0, columns, JBUI.scale(8), JBUI.scale(8))
            revalidate(); repaint()
        }
    }
    override fun getMaximumSize(): Dimension = Dimension(Int.MAX_VALUE, preferredSize.height)
}

class SummaryCard(title: String, initialValue: String = "—", initialHint: String = "") : JPanel(BorderLayout(0, JBUI.scale(5))) {
    private val titleLabel = JLabel(title)
    private val value = JLabel(initialValue)
    private val hint = JLabel(initialHint)
    init {
        border = BorderFactory.createCompoundBorder(
            BorderFactory.createLineBorder(UIManager.getColor("Component.borderColor") ?: UIManager.getColor("Separator.foreground") ?: foreground), JBUI.Borders.empty(10, 12))
        add(titleLabel.apply { foreground = UIUtil.getContextHelpForeground() }, BorderLayout.NORTH)
        value.font = value.font.deriveFont(Font.BOLD, value.font.size2D + JBUI.scale(8))
        add(value, BorderLayout.CENTER)
        hint.foreground = UIUtil.getContextHelpForeground()
        add(hint, BorderLayout.SOUTH)
        getAccessibleContext()?.accessibleName = title
    }
    fun update(newValue: String, newHint: String = "") {
        value.text = newValue
        hint.text = newHint
        hint.isVisible = newHint.isNotBlank()
    }
    fun rename(newTitle: String) { titleLabel.text = newTitle; getAccessibleContext()?.accessibleName = newTitle }
}

class SectionHeader(title: String) : JLabel(title) {
    init {
        font = font.deriveFont(Font.BOLD, font.size2D + JBUI.scale(1))
        border = JBUI.Borders.empty(5, 0, 7, 0)
        alignmentX = Component.LEFT_ALIGNMENT
    }
}

class KeyValueLine(label: String, value: String, tooltip: String? = null) : JPanel(BorderLayout(JBUI.scale(8), 0)) {
    init {
        isOpaque = false
        border = JBUI.Borders.empty(3, 0)
        add(JLabel(label).apply { foreground = UIUtil.getContextHelpForeground() }, BorderLayout.WEST)
        add(JLabel(ellipsize(value, 90)).apply { toolTipText = tooltip ?: value }, BorderLayout.CENTER)
        alignmentX = Component.LEFT_ALIGNMENT
    }
    companion object {
        fun ellipsize(value: String, max: Int): String = if (value.length <= max) value else value.take(max / 2) + "…" + value.takeLast(max / 2)
    }
}

class EmptyState(message: String) : JPanel(BorderLayout()) {
    init {
        isOpaque = false
        border = JBUI.Borders.empty(13, 3)
        add(JLabel(message).apply { foreground = UIUtil.getContextHelpForeground() }, BorderLayout.CENTER)
        alignmentX = Component.LEFT_ALIGNMENT
    }
}

private fun statusIcon(status: CheckState): Icon = when (status) {
    CheckState.FAILED -> AllIcons.General.Error
    CheckState.PASSED, CheckState.IMPROVED -> AllIcons.Actions.Checked
    CheckState.PARTIAL, CheckState.TESTS_NOT_RUN, CheckState.STALE -> AllIcons.General.Warning
    else -> AllIcons.General.Information
}

class StatusRow(check: VerificationCheck) : JPanel(BorderLayout(JBUI.scale(8), 0)) {
    init {
        isOpaque = false
        border = JBUI.Borders.empty(6, 0)
        val label = JLabel(check.name, statusIcon(check.state), SwingConstants.LEFT)
        val status = JLabel(check.state.label).apply {
            foreground = if (check.state == CheckState.PASSED || check.state == CheckState.IMPROVED) JBColor(Color(0x177A38), Color(0x70D990))
                else UIUtil.getContextHelpForeground()
            if (check.state == CheckState.PASSED || check.state == CheckState.IMPROVED) font = font.deriveFont(Font.BOLD)
        }
        val description = JLabel(KeyValueLine.ellipsize(check.summary, 130)).apply {
            foreground = UIUtil.getContextHelpForeground(); toolTipText = check.summary
        }
        add(label, BorderLayout.WEST); add(status, BorderLayout.EAST)
        if (check.summary.isNotBlank()) add(description, BorderLayout.SOUTH)
        if (check.details != null) {
            toolTipText = "Click to expand details"
            cursor = Cursor.getPredefinedCursor(Cursor.HAND_CURSOR)
            var expanded = check.historical &&
                check.name in setOf("Target Smell Re-check", "Quality Improvement") ||
                check.name == "Quality Improvement" && check.state == CheckState.IMPROVED
            val details = JTextArea(check.details).apply {
                isEditable = false; isOpaque = false; lineWrap = true; wrapStyleWord = true
                border = JBUI.Borders.empty(6, 24, 3, 0); isVisible = expanded
            }
            add(details, BorderLayout.CENTER)
            val toggle = object : java.awt.event.MouseAdapter() {
                override fun mouseClicked(e: java.awt.event.MouseEvent) { expanded = !expanded; details.isVisible = expanded; revalidate(); repaint() }
            }
            listOf(this, label, status, description).forEach { it.addMouseListener(toggle) }
        }
        alignmentX = Component.LEFT_ALIGNMENT
    }
}

class AgentStep(step: WorkflowStep) : JPanel(BorderLayout(JBUI.scale(8), 0)) {
    init {
        isOpaque = false
        border = JBUI.Borders.empty(6, 0)
        val status = when (step.status.uppercase()) {
            "SIMULATED" -> CheckState.SIMULATED
            "PASSED", "COMPLETED", "MAVEN_PASSED" -> CheckState.PASSED
            "REMAINING" -> CheckState.PARTIAL
            "RUNNING" -> CheckState.RUNNING
            "FAILED", "MAVEN_FAILED" -> CheckState.FAILED
            "UNAVAILABLE" -> CheckState.UNAVAILABLE
            else -> CheckState.NOT_RUN
        }
        val name = JLabel(step.label, statusIcon(status), SwingConstants.LEFT).apply { font = font.deriveFont(Font.BOLD) }
        val stateLabel = JLabel(when {
            step.label == "Assurance" && step.status == "MAVEN_PASSED" -> "✅ Maven Passed"
            step.label == "Assurance" && step.status == "MAVEN_FAILED" -> "❌ Maven Failed"
            step.label == "Re-analysis" && status == CheckState.PASSED -> "✅ Smell eliminated"
            step.label == "Re-analysis" && status == CheckState.PARTIAL -> "⚠ Smell remains"
            step.status == "REAL_BACKEND" -> "LIVE MODE"
            else -> step.status
        }).apply {
            foreground = when {
                step.label == "Assurance" && step.status == "MAVEN_PASSED" -> JBColor(Color(0x177A38), Color(0x70D990))
                step.label == "Assurance" && step.status == "MAVEN_FAILED" -> JBColor(Color(0xC43C3C), Color(0xF07070))
                step.label == "Re-analysis" && status == CheckState.PASSED -> JBColor(Color(0x177A38), Color(0x70D990))
                step.label == "Re-analysis" && status == CheckState.PARTIAL -> JBColor(Color(0xA66A00), Color(0xE4B95B))
                else -> UIUtil.getContextHelpForeground()
            }
            if (step.label == "Assurance" && step.status in setOf("MAVEN_PASSED", "MAVEN_FAILED") ||
                step.label == "Re-analysis" && status in setOf(CheckState.PASSED, CheckState.PARTIAL))
                font = font.deriveFont(Font.BOLD)
        }
        val synopsis = JLabel(KeyValueLine.ellipsize(step.detail, 150)).apply {
            foreground = UIUtil.getContextHelpForeground(); toolTipText = step.detail
        }
        add(name, BorderLayout.WEST); add(stateLabel, BorderLayout.EAST); add(synopsis, BorderLayout.SOUTH)
        if (step.detail.length > 150) {
            val details = JTextArea(step.detail).apply {
                isEditable = false; isOpaque = false; lineWrap = true; wrapStyleWord = true
                font = UIUtil.getLabelFont(); border = JBUI.Borders.empty(5, 24, 0, 0); isVisible = false
            }
            add(details, BorderLayout.CENTER)
            val toggle = object : java.awt.event.MouseAdapter() {
                override fun mouseClicked(e: java.awt.event.MouseEvent) { details.isVisible = !details.isVisible; revalidate(); repaint() }
            }
            listOf(this, name, stateLabel, synopsis).forEach { it.addMouseListener(toggle) }
        }
        alignmentX = Component.LEFT_ALIGNMENT
    }
}
