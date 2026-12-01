package dev.neuronews.android.playback

import android.app.PendingIntent
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import androidx.annotation.OptIn
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.ResolvingDataSource
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.session.CommandButton
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import androidx.media3.session.SessionCommand
import androidx.media3.session.SessionResult
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import com.google.common.util.concurrent.SettableFuture
import dev.neuronews.android.MainActivity
import dev.neuronews.android.appContainer
import dev.neuronews.shared.api.ApiResult
import dev.neuronews.shared.api.userMessage
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/**
 * Hosts the player so audio keeps going with the screen off / app in the
 * background, and gives the system its lock-screen + notification controls.
 * It also saves how far you got ([PlaybackProgress]) - here rather than in
 * the UI, which isn't running when you pause from the lock screen.
 *
 * Downloaded episodes play from their file (see EpisodeDownloads).
 * Episode audio is requested via its GitHub API asset URL. GitHub answers
 * with a 302 to a short-lived signed URL, which OkHttp follows - dropping the
 * Authorization header on the cross-host hop, as it should; the signed URL
 * needs no auth and supports Range requests (confirmed against the real
 * repo). Every request, including each seek, goes back through the API URL,
 * so an expired signed URL can never break seeking late in an episode.
 */
@OptIn(UnstableApi::class)
class PlaybackService : MediaSessionService() {
    private var mediaSession: MediaSession? = null
    private val scope = MainScope()
    private val handler = Handler(Looper.getMainLooper())
    private val periodicSave = object : Runnable {
        override fun run() {
            saveProgress()
            handler.postDelayed(this, SAVE_INTERVAL_MS)
        }
    }

    override fun onCreate() {
        super.onCreate()
        val settings = appContainer.settings
        // Files for downloaded episodes, OkHttp for streams.
        val sources = DefaultDataSource.Factory(this, OkHttpDataSource.Factory(appContainer.okHttp))
        val withGithubAuth = ResolvingDataSource.Factory(sources) { spec ->
            // Only ever attach the token to GitHub's own API host.
            if (spec.uri.host == GITHUB_API_HOST) {
                spec.withAdditionalHeaders(
                    mapOf(
                        "Authorization" to "Bearer ${settings.value.githubToken.trim()}",
                        "Accept" to "application/octet-stream",
                    ),
                )
            } else {
                spec
            }
        }
        val player = ExoPlayer.Builder(this)
            .setMediaSourceFactory(DefaultMediaSourceFactory(this).setDataSourceFactory(withGithubAuth))
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(C.USAGE_MEDIA)
                    .setContentType(C.AUDIO_CONTENT_TYPE_SPEECH)
                    .build(),
                /* handleAudioFocus = */ true,
            )
            .setHandleAudioBecomingNoisy(true) // pause when headphones are unplugged
            .setWakeMode(C.WAKE_MODE_NETWORK) // keep streaming with the screen off
            // What headset/car "seek" buttons do (the on-screen skips are the custom ones below).
            .setSeekBackIncrementMs(10_000L)
            .setSeekForwardIncrementMs(30_000L)
            .build()
        player.setPlaybackSpeed(appContainer.progress.speed)
        player.addListener(object : Player.Listener {
            override fun onEvents(player: Player, events: Player.Events) {
                if (events.containsAny(
                        Player.EVENT_IS_PLAYING_CHANGED,
                        Player.EVENT_POSITION_DISCONTINUITY,
                        Player.EVENT_PLAYBACK_STATE_CHANGED,
                        Player.EVENT_MEDIA_ITEM_TRANSITION,
                    )
                ) {
                    saveProgress(player)
                }
                if (events.contains(Player.EVENT_IS_PLAYING_CHANGED)) {
                    handler.removeCallbacks(periodicSave)
                    if (player.isPlaying) handler.postDelayed(periodicSave, SAVE_INTERVAL_MS)
                }
            }
        })
        val openApp = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        mediaSession = MediaSession.Builder(this, player)
            .setSessionActivity(openApp)
            .setCallback(SessionCallback())
            .setCustomLayout(SKIPS.map { it.button() })
            .build()
    }

    /**
     * A podcast episode is a single item, so "previous/next track" in the
     * lock-screen and notification controls are useless. Without them, the
     * system puts the first two custom skip buttons (-10/+10s) in those
     * slots instead; the ±30s ones follow in the expanded controls.
     */
    private inner class SessionCallback : MediaSession.Callback {
        override fun onConnect(session: MediaSession, controller: MediaSession.ControllerInfo): MediaSession.ConnectionResult {
            val sessionCommands = MediaSession.ConnectionResult.DEFAULT_SESSION_COMMANDS.buildUpon()
                .apply { SKIPS.forEach { add(it.command) } }
                .build()
            val playerCommands = MediaSession.ConnectionResult.DEFAULT_PLAYER_COMMANDS.buildUpon()
                .remove(Player.COMMAND_SEEK_TO_PREVIOUS)
                .remove(Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM)
                .remove(Player.COMMAND_SEEK_TO_NEXT)
                .remove(Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM)
                .build()
            return MediaSession.ConnectionResult.accept(sessionCommands, playerCommands)
        }

        override fun onCustomCommand(
            session: MediaSession,
            controller: MediaSession.ControllerInfo,
            customCommand: SessionCommand,
            args: Bundle,
        ): ListenableFuture<SessionResult> {
            SKIPS.firstOrNull { it.command.customAction == customCommand.customAction }
                ?.let { skipBy(session.player, it.deltaMs) }
            return Futures.immediateFuture(SessionResult(SessionResult.RESULT_SUCCESS))
        }

        /**
         * "Play" from headphones, a car or the system's media card after the
         * app's process was gone: carry on with the last episode, where you
         * left off.
         */
        override fun onPlaybackResumption(
            mediaSession: MediaSession,
            controller: MediaSession.ControllerInfo,
        ): ListenableFuture<MediaSession.MediaItemsWithStartPosition> {
            val progress = appContainer.progress
            val last = progress.lastEpisode() ?: return Futures.immediateFailedFuture(IllegalStateException("Nothing played yet"))
            val result = SettableFuture.create<MediaSession.MediaItemsWithStartPosition>()
            scope.launch {
                when (val item = appContainer.media.item(last.date, last.title)) {
                    is ApiResult.Success -> result.set(
                        MediaSession.MediaItemsWithStartPosition(listOf(item.value), 0, progress.resumePosition(last.date)),
                    )
                    is ApiResult.Failure -> result.setException(IllegalStateException(item.error.userMessage))
                }
            }
            return result
        }
    }

    private fun saveProgress(player: Player? = mediaSession?.player) {
        val item = player?.currentMediaItem ?: return
        val duration = player.duration.takeIf { it != C.TIME_UNSET } ?: 0
        appContainer.progress.save(item.mediaId, item.mediaMetadata.title?.toString().orEmpty(), player.currentPosition, duration)
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaSession? = mediaSession

    override fun onTaskRemoved(rootIntent: Intent?) {
        saveProgress()
        val player = mediaSession?.player
        if (player == null || !player.playWhenReady || player.mediaItemCount == 0 ||
            player.playbackState == Player.STATE_ENDED
        ) {
            stopSelf()
        }
    }

    override fun onDestroy() {
        saveProgress()
        handler.removeCallbacks(periodicSave)
        scope.cancel()
        mediaSession?.run {
            player.release()
            release()
        }
        mediaSession = null
        super.onDestroy()
    }

    companion object {
        const val GITHUB_API_HOST = "api.github.com"
        private const val SAVE_INTERVAL_MS = 5_000L

        /** Lock-screen/notification skips; the first two take the prev/next slots. */
        private val SKIPS = listOf(
            Skip(-10_000L, CommandButton.ICON_SKIP_BACK_10, "Back 10 seconds"),
            Skip(10_000L, CommandButton.ICON_SKIP_FORWARD_10, "Forward 10 seconds"),
            Skip(-30_000L, CommandButton.ICON_SKIP_BACK_30, "Back 30 seconds"),
            Skip(30_000L, CommandButton.ICON_SKIP_FORWARD_30, "Forward 30 seconds"),
        )

        /** Seeks by [deltaMs], clamped to the episode. */
        fun skipBy(player: Player, deltaMs: Long) {
            val duration = player.duration.takeIf { it != C.TIME_UNSET && it > 0 } ?: Long.MAX_VALUE
            player.seekTo((player.currentPosition + deltaMs).coerceIn(0, duration))
        }
    }

    private class Skip(val deltaMs: Long, private val icon: Int, private val label: String) {
        val command = SessionCommand("dev.neuronews.SKIP_${deltaMs / 1000}", Bundle.EMPTY)

        fun button(): CommandButton = CommandButton.Builder(icon)
            .setDisplayName(label)
            .setSessionCommand(command)
            .build()
    }
}
