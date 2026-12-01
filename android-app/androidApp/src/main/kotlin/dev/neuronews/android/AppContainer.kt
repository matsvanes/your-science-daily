package dev.neuronews.android

import android.app.Application
import android.content.Context
import dev.neuronews.android.data.LocalCache
import dev.neuronews.android.downloads.EpisodeDownloads
import dev.neuronews.android.downloads.EpisodeSyncWorker
import dev.neuronews.android.playback.EpisodeMedia
import dev.neuronews.android.playback.PlaybackProgress
import dev.neuronews.android.playback.PlayerConnection
import dev.neuronews.android.settings.AndroidSettingsStore
import dev.neuronews.shared.api.ApiResult
import dev.neuronews.shared.api.DashboardApi
import dev.neuronews.shared.api.GithubApi
import dev.neuronews.shared.api.createHttpClient
import dev.neuronews.shared.settings.AppSettings
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import okhttp3.OkHttpClient

class NeuroNewsApplication : Application() {
    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)
        EpisodeSyncWorker.schedule(this)
    }
}

val Context.appContainer: AppContainer
    get() = (applicationContext as NeuroNewsApplication).container

/** App-wide singletons. Small enough that a DI framework would be overkill. */
class AppContainer(context: Context) {
    private val settingsStore = AndroidSettingsStore(context)
    private val _settings = MutableStateFlow(settingsStore.load())
    val settings: StateFlow<AppSettings> = _settings.asStateFlow()

    val httpClient = createHttpClient()

    /** For audio: streaming (PlaybackService) and downloads. */
    val okHttp = OkHttpClient()

    // Both read the settings on every call, so edits apply immediately.
    val dashboard = DashboardApi(httpClient) { _settings.value.dashboard }
    val github = GithubApi(httpClient) { _settings.value.github }

    val cache = LocalCache(context) { _settings.value.dashboard.baseUrl }
    /** Small screen choices kept between launches (the reading list's order). */
    val uiPrefs = context.getSharedPreferences("neuronews_ui", Context.MODE_PRIVATE)
    val progress = PlaybackProgress(context)
    val downloads = EpisodeDownloads(context, github, progress, okHttp) { _settings.value.githubToken }
    val media = EpisodeMedia(context.applicationContext, github, downloads)
    val player = PlayerConnection(context.applicationContext, media, progress)

    /** Refreshes the saved episode list from the dashboard - waking it up if need be. */
    suspend fun refreshSavedEpisodes() {
        if (_settings.value.dashboard.baseUrl.isBlank()) return
        val result = dashboard.episodes(limit = EPISODE_LIMIT)
        if (result is ApiResult.Success) cache.saveEpisodes(result.value)
    }

    fun saveSettings(settings: AppSettings) {
        settingsStore.save(settings)
        _settings.value = settingsStore.load()
    }

    /** A client for not-yet-saved settings - the settings screen's "Test" buttons. */
    fun dashboardFor(settings: AppSettings) = DashboardApi(httpClient) { settings.dashboard }
    fun githubFor(settings: AppSettings) = GithubApi(httpClient) { settings.github }

    companion object {
        // Two months of dailies - the server gzips this to well under 100KB.
        const val EPISODE_LIMIT = 60
    }
}
