package dev.neuronews.shared.model

/** The reading list's three queues - wire values match curation.py's URGENCY_ORDER. */
enum class Urgency(val wireValue: String, val label: String) {
    Tomorrow("tomorrow", "Tomorrow"),
    ThisWeek("this_week", "This week"),
    General("general", "General");

    companion object {
        fun fromWire(value: String?): Urgency = entries.firstOrNull { it.wireValue == value } ?: General
    }
}

/** "Smith, J et al." / "Smith, J" / "" - same shape as the web dashboard's _author_line. */
fun authorLine(authors: List<String>): String = when {
    authors.isEmpty() -> ""
    authors.size == 1 -> authors.first()
    else -> "${authors.first()} et al."
}

/** 754 -> "12:34", 3754 -> "1:02:34". */
fun formatDuration(totalSeconds: Long): String {
    val clamped = if (totalSeconds < 0) 0 else totalSeconds
    val hours = clamped / 3600
    val minutes = (clamped % 3600) / 60
    val seconds = clamped % 60
    fun two(n: Long) = n.toString().padStart(2, '0')
    return if (hours > 0) "$hours:${two(minutes)}:${two(seconds)}" else "$minutes:${two(seconds)}"
}
