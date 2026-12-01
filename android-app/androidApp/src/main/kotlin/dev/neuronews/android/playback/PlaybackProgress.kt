package dev.neuronews.android.playback

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

/**
 * How far into each episode you got, the last episode played, and the
 * playback speed. Written by [PlaybackService] - which runs whether or not
 * the app's screen is open, so a pause from the lock screen or headphones
 * is remembered too - and read by the UI and the downloader.
 */
class PlaybackProgress(context: Context) {
    data class LastEpisode(val date: String, val title: String)

    // Same file and keys as before this class existed, so saved positions carry over.
    private val prefs = context.getSharedPreferences("neuronews_playback", Context.MODE_PRIVATE)
    private val _fractions = MutableStateFlow(loadFractions())

    /** Episode date -> fraction listened (0..1). */
    val fractions: StateFlow<Map<String, Float>> = _fractions.asStateFlow()

    fun save(date: String, title: String, positionMs: Long, durationMs: Long) {
        val editor = prefs.edit()
            .putString(KEY_LAST_DATE, date)
            .putLong("pos_$date", positionMs.coerceAtLeast(0))
        if (title.isNotBlank()) editor.putString(KEY_LAST_TITLE, title)
        if (durationMs > 0) {
            editor.putLong("dur_$date", durationMs)
            _fractions.update { it + (date to (positionMs.toFloat() / durationMs).coerceIn(0f, 1f)) }
        }
        editor.apply()
    }

    fun fraction(date: String): Float = _fractions.value[date] ?: 0f

    fun duration(date: String): Long = prefs.getLong("dur_$date", 0)

    fun position(date: String): Long = prefs.getLong("pos_$date", 0)

    /** Where to start an episode: where you left off, unless you'd basically finished it. */
    fun resumePosition(date: String): Long = if (isFinished(date)) 0 else position(date)

    fun isFinished(date: String): Boolean = fraction(date) >= FINISHED_FRACTION

    fun lastEpisode(): LastEpisode? =
        prefs.getString(KEY_LAST_DATE, null)?.let { LastEpisode(it, prefs.getString(KEY_LAST_TITLE, null).orEmpty()) }

    var speed: Float
        get() = prefs.getFloat(KEY_SPEED, 1f).coerceIn(MIN_SPEED, MAX_SPEED)
        set(value) = prefs.edit().putFloat(KEY_SPEED, value.coerceIn(MIN_SPEED, MAX_SPEED)).apply()

    private fun loadFractions(): Map<String, Float> = prefs.all.keys
        .filter { it.startsWith("pos_") }
        .mapNotNull { key ->
            val date = key.removePrefix("pos_")
            val duration = prefs.getLong("dur_$date", 0)
            if (duration > 0) date to (prefs.getLong(key, 0).toFloat() / duration).coerceIn(0f, 1f) else null
        }
        .toMap()

    companion object {
        private const val KEY_LAST_DATE = "last_date"
        private const val KEY_LAST_TITLE = "last_title"
        private const val KEY_SPEED = "speed"
        const val FINISHED_FRACTION = 0.97f
        const val MIN_SPEED = 0.75f
        const val MAX_SPEED = 1.25f
        const val SPEED_STEP = 0.05f
    }
}
