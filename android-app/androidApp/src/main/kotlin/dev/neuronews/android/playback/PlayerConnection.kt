package dev.neuronews.android.playback

import android.content.ComponentName
import android.content.Context
import androidx.core.content.ContextCompat
import androidx.media3.common.C
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.session.MediaController
import androidx.media3.session.SessionToken
import com.google.common.util.concurrent.ListenableFuture
import dev.neuronews.shared.api.ApiError
import dev.neuronews.shared.api.ApiResult
import dev.neuronews.shared.api.userMessage
import kotlinx.coroutines.Job
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * The UI's handle on [PlaybackService]: a MediaController plus the state the
 * screens render. How far you got in each episode is saved by the service
 * itself ([PlaybackProgress]), so it's kept even when this isn't connected.
 *
 * Call [connect] when the UI becomes visible and [release] when it stops;
 * playback itself continues in the service either way.
 */
class PlayerConnection(
    private val context: Context,
    private val media: EpisodeMedia,
    private val saved: PlaybackProgress,
) {
    data class State(
        val episodeDate: String? = null,
        val title: String = "",
        val isPlaying: Boolean = false,
        /** Resolving the audio URL or buffering. */
        val isLoading: Boolean = false,
        val positionMs: Long = 0,
        val durationMs: Long = 0,
        val error: String? = null,
        /** Playback speed, 1 = normal. */
        val speed: Float = 1f,
    )

    private val _state = MutableStateFlow(State(speed = saved.speed))
    val state: StateFlow<State> = _state.asStateFlow()

    /** Episode date -> fraction listened (0..1). */
    val progress: StateFlow<Map<String, Float>> = saved.fractions

    private val scope = MainScope()
    private var controllerFuture: ListenableFuture<MediaController>? = null
    private var controller: MediaController? = null
    private var onConnected: ((MediaController) -> Unit)? = null
    private var tickJob: Job? = null
    private var resolveJob: Job? = null

    private val listener = object : Player.Listener {
        override fun onEvents(player: Player, events: Player.Events) {
            publish()
            if (events.contains(Player.EVENT_IS_PLAYING_CHANGED)) {
                if (player.isPlaying) startTicking() else stopTicking()
            }
        }
    }

    fun connect() {
        if (controllerFuture != null) return
        val token = SessionToken(context, ComponentName(context, PlaybackService::class.java))
        val future = MediaController.Builder(context, token).buildAsync()
        controllerFuture = future
        future.addListener({
            val connected = runCatching { future.get() }.getOrNull()
            if (connected == null) {
                controllerFuture = null
                return@addListener
            }
            controller = connected
            connected.addListener(listener)
            // The service applies the saved speed when it starts; this covers
            // one still running from before a change made while disconnected.
            connected.setPlaybackSpeed(_state.value.speed)
            if (connected.currentMediaItem == null) restoreLastEpisode() else publish()
            if (connected.isPlaying) startTicking()
            onConnected?.invoke(connected)
            onConnected = null
        }, ContextCompat.getMainExecutor(context))
    }

    fun release() {
        stopTicking()
        controller?.removeListener(listener)
        controllerFuture?.let { MediaController.releaseFuture(it) }
        controllerFuture = null
        controller = null
    }

    /** Starts (or resumes, or seeks within) an episode. */
    fun play(date: String, title: String, startAtMs: Long? = null) {
        val current = controller
        if (current != null && current.currentMediaItem?.mediaId == date) {
            if (startAtMs != null) current.seekTo(startAtMs)
            if (current.playbackState == Player.STATE_IDLE) current.prepare()
            current.play()
            return
        }
        resolveJob?.cancel()
        _state.value = State(episodeDate = date, title = title, isLoading = true, speed = _state.value.speed)
        resolveJob = scope.launch {
            when (val result = media.item(date, title)) {
                is ApiResult.Failure -> _state.update { it.copy(isLoading = false, error = result.error.userMessage) }
                is ApiResult.Success -> withController { player ->
                    player.setMediaItem(result.value, startAtMs ?: saved.resumePosition(date))
                    player.prepare()
                    player.play()
                }
            }
        }
    }

    fun togglePlayPause() {
        val player = controller ?: return withController { togglePlayPause() }
        val current = _state.value
        when {
            // Nothing loaded (fresh start), or the UI shows an episode whose
            // audio failed to load while an older one is still in the player:
            // (re)try the episode the UI shows rather than resuming the old one.
            player.currentMediaItem == null || (current.episodeDate != null && current.episodeDate != player.currentMediaItem?.mediaId) ->
                current.episodeDate?.let { play(it, current.title, current.positionMs.takeIf { pos -> pos > 0 }) }
            player.isPlaying -> player.pause()
            else -> {
                if (player.playbackState == Player.STATE_ENDED) player.seekTo(0)
                if (player.playbackState == Player.STATE_IDLE) player.prepare()
                player.play()
            }
        }
    }

    fun seekTo(positionMs: Long) {
        val player = controller
        if (player?.currentMediaItem == null) {
            _state.update { it.copy(positionMs = positionMs) }
            return
        }
        player.seekTo(positionMs)
        publish()
    }

    /** Skips [deltaMs] back (negative) or forward, within the episode. */
    fun seekBy(deltaMs: Long) {
        val player = controller
        if (player?.currentMediaItem == null) {
            val current = _state.value
            val end = current.durationMs.takeIf { it > 0 } ?: Long.MAX_VALUE
            seekTo((current.positionMs + deltaMs).coerceIn(0, end))
            return
        }
        PlaybackService.skipBy(player, deltaMs)
        publish()
    }

    /** Sets and remembers the playback speed (pitch is kept). */
    fun setSpeed(speed: Float) {
        saved.speed = speed
        val clamped = saved.speed
        _state.update { it.copy(speed = clamped) }
        controller?.setPlaybackSpeed(clamped)
    }

    private fun withController(action: (MediaController) -> Unit) {
        val player = controller
        if (player != null) action(player) else {
            onConnected = action
            connect()
        }
    }

    private fun publish() {
        val player = controller ?: return
        val item = player.currentMediaItem ?: return
        val duration = player.duration.takeIf { it != C.TIME_UNSET && it > 0 }
        _state.update {
            State(
                episodeDate = item.mediaId,
                title = item.mediaMetadata.title?.toString() ?: it.title,
                isPlaying = player.isPlaying,
                isLoading = player.playbackState == Player.STATE_BUFFERING,
                positionMs = player.currentPosition,
                durationMs = duration ?: it.durationMs,
                error = player.playerError?.let(::describe),
                speed = it.speed,
            )
        }
    }

    private fun startTicking() {
        if (tickJob?.isActive == true) return
        tickJob = scope.launch {
            while (isActive) {
                publish()
                delay(500)
            }
        }
    }

    private fun stopTicking() {
        tickJob?.cancel()
        tickJob = null
    }

    /** After a process restart the service is gone; show the last episode, ready to resume. */
    private fun restoreLastEpisode() {
        val last = saved.lastEpisode() ?: return
        if (saved.isFinished(last.date)) return
        _state.value = State(
            episodeDate = last.date,
            title = last.title,
            positionMs = saved.resumePosition(last.date),
            durationMs = saved.duration(last.date),
            speed = _state.value.speed,
        )
    }

    private fun describe(error: PlaybackException): String {
        val messages = generateSequence<Throwable>(error) { it.cause }.mapNotNull { it.message }.toList()
        val httpStatus = messages.firstNotNullOfOrNull { Regex("Response code: (\\d+)").find(it)?.groupValues?.get(1) }
        return when {
            httpStatus == "401" -> ApiError.GithubTokenRejected.userMessage
            httpStatus != null -> "Couldn't fetch the audio (HTTP $httpStatus)."
            error.errorCode == PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_FAILED ||
                error.errorCode == PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_TIMEOUT ->
                "Network problem while streaming - check your connection and press play again."
            else -> "Playback failed (${error.errorCodeName})."
        }
    }

    companion object {
        const val MIN_SPEED = PlaybackProgress.MIN_SPEED
        const val MAX_SPEED = PlaybackProgress.MAX_SPEED
        const val SPEED_STEP = PlaybackProgress.SPEED_STEP
    }
}
