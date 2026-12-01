package dev.neuronews.android.playback

import android.content.Context
import android.net.Uri
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.MimeTypes
import dev.neuronews.android.R
import dev.neuronews.android.downloads.EpisodeDownloads
import dev.neuronews.shared.api.ApiResult
import dev.neuronews.shared.api.GithubApi
import dev.neuronews.shared.api.map

/** Builds the player's item for an episode: the downloaded file if there is one, else a stream from GitHub. */
class EpisodeMedia(
    private val context: Context,
    private val github: GithubApi,
    private val downloads: EpisodeDownloads,
) {
    private val artwork: ByteArray? by lazy {
        runCatching { context.resources.openRawResource(R.raw.cover_art).use { it.readBytes() } }.getOrNull()
    }

    suspend fun item(date: String, title: String): ApiResult<MediaItem> {
        downloads.file(date)?.let { return ApiResult.Success(build(date, title, Uri.fromFile(it).toString())) }
        return github.resolveEpisodeAudio(date).map { build(date, title, it.apiUrl) }
    }

    private fun build(date: String, title: String, uri: String): MediaItem {
        val metadata = MediaMetadata.Builder()
            .setTitle(title)
            .setArtist(title.substringBeforeLast(" - ", "Your Science Daily"))  // Titles are "<podcast> - <date>".
            .apply { artwork?.let { setArtworkData(it, MediaMetadata.PICTURE_TYPE_FRONT_COVER) } }
            .build()
        return MediaItem.Builder()
            .setMediaId(date)
            .setUri(uri)
            .setMimeType(MimeTypes.AUDIO_MPEG)
            .setMediaMetadata(metadata)
            .build()
    }
}
