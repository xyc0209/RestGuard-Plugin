package org.restguard.idea

import com.google.gson.JsonObject
import java.util.Locale

enum class ScoreDirection { HIGHER, LOWER }

data class QualityMetric(val name: String, val before: Double, val after: Double, val direction: ScoreDirection) {
    val improvement: Double get() = if (direction == ScoreDirection.HIGHER) after - before else before - after
    val improved: Boolean get() = improvement > 0.000001
    fun display(): String = "✓ $name  ${format(before)} → ${format(after)}  +${format(improvement)}"

    private fun format(value: Double): String = String.format(Locale.ROOT, "%.2f", value)
}

/** One Coordinator /refactor response already contains the original Assurance Agent's paired evaluation. */
data class QualityAssessment(
    val metrics: List<QualityMetric>, val rawResponse: String,
    val beforeVersion: String, val afterVersion: String
) {
    val improved: List<QualityMetric> get() = metrics.filter(QualityMetric::improved)

    companion object {
        fun fromCoordinator(score: JsonObject, before: String, after: String): QualityAssessment {
            val metrics = score.getAsJsonObject("metrics") ?: error("Assurance Agent response has no metrics")
            val measured = mutableListOf<QualityMetric>()
            fun add(name: String, value: JsonObject?, direction: ScoreDirection,
                    beforeKey: String = "original_code_score", afterKey: String = "refactored_code_score") {
                require(value != null) { "Assurance Agent is missing $name" }
                val original = value.get(beforeKey)?.takeUnless { it.isJsonNull }?.asDouble
                val refactored = value.get(afterKey)?.takeUnless { it.isJsonNull }?.asDouble
                require(original != null && refactored != null && original.isFinite() && refactored.isFinite()) {
                    "Assurance Agent returned invalid $name values"
                }
                val validRange = if (name == "Linting") 0.0..100.0 else 1.0..5.0
                require(original in validRange && refactored in validRange) { "Assurance Agent returned out-of-range $name values" }
                measured += QualityMetric(name, original, refactored, direction)
            }
            listOf("Completeness", "Conciseness", "Correctness", "Security", "Readability")
                .forEach { add(it, metrics.getAsJsonObject(it), ScoreDirection.HIGHER) }
            add("Linting", metrics.getAsJsonObject("Linting"), ScoreDirection.HIGHER)
            val complexity = metrics.getAsJsonObject("Complexity") ?: error("Assurance Agent is missing Complexity")
            val original = complexity.getAsJsonObject("Original") ?: error("Assurance Agent is missing original complexity")
            val refactored = complexity.getAsJsonObject("Refactored") ?: error("Assurance Agent is missing refactored complexity")
            fun complexityMeasure(name: String, originalValue: Double?, refactoredValue: Double?) {
                require(originalValue != null && refactoredValue != null && originalValue.isFinite() && refactoredValue.isFinite()) {
                    "Assurance Agent returned invalid $name values"
                }
                require(originalValue >= 0 && refactoredValue >= 0) { "Assurance Agent returned negative $name values" }
                measured += QualityMetric("Complexity · $name", originalValue, refactoredValue, ScoreDirection.LOWER)
            }
            complexityMeasure("McCabe", original.get("McCabe")?.asDouble, refactored.get("McCabe")?.asDouble)
            val oldHalstead = original.getAsJsonObject("Halstead") ?: error("Assurance Agent is missing original Halstead")
            val newHalstead = refactored.getAsJsonObject("Halstead") ?: error("Assurance Agent is missing refactored Halstead")
            listOf("program_difficulty", "program_effort", "program_volume").forEach { key ->
                complexityMeasure("Halstead ${key.removePrefix("program_")}", oldHalstead.get(key)?.asDouble, newHalstead.get(key)?.asDouble)
            }
            val codeBleu = metrics.getAsJsonObject("CodeBleu")?.get("score")?.asDouble
            require(codeBleu != null && codeBleu in 0.0..100.0) {
                "Assurance Agent returned invalid CodeBLEU"
            }
            // CodeBLEU measures similarity between the pair; it has no separate before/after score.
            return QualityAssessment(measured, score.toString(), SourceDigest.sha256(before), SourceDigest.sha256(after))
        }
    }
}
