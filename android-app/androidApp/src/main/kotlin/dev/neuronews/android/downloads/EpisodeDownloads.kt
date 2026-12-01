package dev.neuronews.android.downloads

import android.content.Context
import android.util.Log
import dev.neuronews.android.playback.PlaybackProgress
import dev.neuronews.shared.api.ApiError
import dev.neuronews.shared.api.ApiResult
import dev.neuronews.shared.api.EpisodeAudio
import dev.neuronews.shared.api.GithubApi
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.IOException
import java.time.LocalDate

/**
 * Keeps the newest few episodes you haven't finished on the phone, so they
 * play instantly and offline:
 *
 * - at most [MAX_DOWNLOADS] episodes at a time - after weeks without
 *   listening, only the newest ones are kept, never a growing pile;
 * - an episode at least [DONE_FRACTION] listened and [DONE_AFTER_DAYS]
 *   days old is deleted;
 * - the last episode played is never deleted mid-listen (the player may
 *   still have the file open), only once it's been played to the end.
 *
 * Driven by [EpisodeSyncWorker]; the list of episodes comes from the repo's
 * GitHub releases, so this never waits for the dashboard to wake up.
 */
class EpisodeDownloads(
    context: Context,
    private val github: GithubApi,
    private val progress: PlaybackProgress,
    private val http: OkHttpClient,
    private val githubToken: () -> String,
) {
    private val dir = File(context.filesDir, "episodes").apply { mkdirs() }
    private val mutex = Mutex()
    private val _downloaded = MutableStateFlow(scan())

    /** Dates of the episodes on the phone. */
    val downloaded: StateFlow<Set<String>> = _downloaded.asStateFlow()

    fun file(date: String): File? = File(dir, "$date$EXTENSION").takeIf { it.isFile }

    suspend fun sync(today: LocalDate = LocalDate.now()): ApiResult<Unit> = mutex.withLock {
        withContext(Dispatchers.IO) {
            val episodes = when (val result = github.recentEpisodeAudio(RECENT_RELEASES)) {
                is ApiResult.Failure -> return@withContext if (result.error == ApiError.NotConfigured) ApiResult.Success(Unit) else result
                is ApiResult.Success -> result.value
            }
            val keep = episodes.filterNot { isDone(it.date, today) }.take(MAX_DOWNLOADS)
            val keepDates = keep.map { it.date }.toSet()
            val lastPlayed = progress.lastEpisode()?.date
            dir.listFiles()?.forEach { file ->
                val date = file.name.substringBefore(EXTENSION)
                val inUse = date == lastPlayed && !progress.isFinished(date)
                // A .part is a download cut off earlier (the mutex rules out one in progress).
                if (!file.name.endsWith(EXTENSION) || (date !in keepDates && !inUse)) file.delete()
            }
            var failure: ApiResult.Failure? = null
            for (episode in keep) {
                if (file(episode.date) != null) continue
                try {
                    download(episode)
                } catch (e: IOException) {
                    Log.w(TAG, "Downloading ${episode.date} failed", e)
                    failure = ApiResult.Failure(ApiError.Network(e.message ?: "download failed"))
                }
            }
            _downloaded.value = scan()
            failure ?: ApiResult.Success(Unit)
        }
    }

    private fun isDone(date: String, today: LocalDate): Boolean {
        val day = runCatching { LocalDate.parse(date) }.getOrNull() ?: return false
        return progress.fraction(date) >= DONE_FRACTION && !day.isAfter(today.minusDays(DONE_AFTER_DAYS))
    }

    private fun download(episode: EpisodeAudio) {
        // GitHub answers with a redirect to a signed URL; OkHttp drops the
        // Authorization header on that cross-host hop, as it should.
        val request = Request.Builder()
            .url(episode.asset.apiUrl)
            .header("Authorization", "Bearer ${githubToken().trim()}")
            .header("Accept", "application/octet-stream")
            .build()
        val part = File(dir, "${episode.date}$EXTENSION.part")
        http.newCall(request).execute().use { response ->
            if (!response.isSuccessful) throw IOException("HTTP ${response.code}")
            val body = response.body ?: throw IOException("empty response")
            body.byteStream().use { input -> part.outputStream().use { input.copyTo(it) } }
        }
        if (episode.asset.sizeBytes > 0 && part.length() != episode.asset.sizeBytes) {
            part.delete()
            throw IOException("incomplete download (${part.length()} of ${episode.asset.sizeBytes} bytes)")
        }
        if (!part.renameTo(File(dir, "${episode.date}$EXTENSION"))) throw IOException("couldn't save ${episode.date}")
    }

    private fun scan(): Set<String> =
        dir.listFiles()?.filter { it.name.endsWith(EXTENSION) }?.map { it.name.removeSuffix(EXTENSION) }?.toSet().orEmpty()

    companion object {
        const val MAX_DOWNLOADS = 3
        const val DONE_FRACTION = 0.75f
        const val DONE_AFTER_DAYS = 2L
        private const val RECENT_RELEASES = 10
        private const val EXTENSION = ".mp3"
        private const val TAG = "EpisodeDownloads"
    }
}
