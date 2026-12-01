package dev.neuronews.shared.model

import kotlin.math.max
import kotlin.math.roundToInt

/**
 * What an episode format works out to, updated live while the format is
 * being adjusted. Mirrors segment_word_budgets in src/neuronews/summarize.py
 * (the budgets the script writer actually gets) - keep the two in step; the
 * tests pin a few of the server's own numbers.
 */
data class EpisodeEstimate(val minutesPerDetailedPaper: Double, val estimatedMinutes: Int) {
    companion object {
        private const val LEAD_IN_WORDS = 25
        private const val INTRO_WORDS = 35
        private const val OUTRO_WORDS = 25
        private const val BRIEF_WORDS = 70
        private const val MIN_DETAILED_WORDS = 220
        private const val SILENCE_GAP_SECONDS = 0.9

        fun of(detailedPapers: Int, briefPapers: Int, targetMinutes: Int, speakingWpm: Int): EpisodeEstimate {
            val wpm = max(speakingWpm, 60)
            val targetTotal = max(targetMinutes, 1) * wpm
            val briefEach = if (briefPapers > 0) BRIEF_WORDS else 0
            val pauseWords = ((detailedPapers + briefPapers + 2) * SILENCE_GAP_SECONDS * wpm / 60).toInt()
            val fixed = INTRO_WORDS + OUTRO_WORDS + LEAD_IN_WORDS * (detailedPapers + briefPapers) + briefEach * briefPapers + pauseWords
            val remaining = max(targetTotal - fixed, detailedPapers * MIN_DETAILED_WORDS)
            val weights = (0 until detailedPapers).map { 1.0 - 0.3 * it / max(detailedPapers - 1, 1) }
            val weightSum = weights.sum().takeIf { it > 0 } ?: 1.0
            val detailed = weights.map { max((remaining * it / weightSum).toInt(), MIN_DETAILED_WORDS) }
            val perPaperWords = if (detailed.isEmpty()) 0.0 else detailed.average() + LEAD_IN_WORDS
            return EpisodeEstimate(
                minutesPerDetailedPaper = (perPaperWords / wpm * 10).roundToInt() / 10.0,
                estimatedMinutes = ((fixed + detailed.sum()).toDouble() / wpm).roundToInt(),
            )
        }
    }
}
