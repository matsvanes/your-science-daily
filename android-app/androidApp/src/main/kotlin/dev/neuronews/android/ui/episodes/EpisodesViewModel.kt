package dev.neuronews.android.ui.episodes

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dev.neuronews.android.AppContainer
import dev.neuronews.android.ui.common.unsyncedWarning
import dev.neuronews.shared.api.ApiResult
import dev.neuronews.shared.api.userMessage
import dev.neuronews.shared.model.Episode
import dev.neuronews.shared.model.EpisodePaper
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class EpisodesUiState(
    val configured: Boolean = true,
    val episodes: List<Episode> = emptyList(),
    val loaded: Boolean = false,
    val loading: Boolean = false,
    val refreshing: Boolean = false,
    /** Showing the saved list while a fresh one loads in the background. */
    val updating: Boolean = false,
    /** The episodes shown are the saved copy, not (yet) fresh from the dashboard. */
    val fromCache: Boolean = false,
    val error: String? = null,
) {
    fun episode(date: String): Episode? = episodes.firstOrNull { it.date == date }
}

class EpisodesViewModel(private val container: AppContainer) : ViewModel() {
    private val _state = MutableStateFlow(EpisodesUiState())
    val state: StateFlow<EpisodesUiState> = _state.asStateFlow()

    private val _messages = Channel<String>(Channel.BUFFERED)
    val messages = _messages.receiveAsFlow()

    private var loadJob: Job? = null

    init {
        viewModelScope.launch {
            container.settings.map { it.dashboard }.distinctUntilChanged().collect { connection ->
                if (connection.baseUrl.isBlank()) {
                    loadJob?.cancel()
                    _state.value = EpisodesUiState(configured = false)
                } else {
                    _state.value = EpisodesUiState()
                    load()
                }
            }
        }
        // Keep the saved copy current - fresh loads and ratings alike.
        viewModelScope.launch {
            _state.filter { it.loaded && !it.fromCache }.map { it.episodes }.distinctUntilChanged().collect {
                container.cache.saveEpisodes(it)
            }
        }
    }

    fun load(userRefresh: Boolean = false) {
        loadJob?.cancel()
        loadJob = viewModelScope.launch {
            if (!_state.value.loaded) {
                container.cache.episodes()?.let { saved ->
                    _state.update { it.copy(episodes = saved, loaded = true, fromCache = true) }
                }
            }
            _state.update {
                it.copy(loading = !it.loaded, refreshing = userRefresh && it.loaded, updating = !userRefresh && it.loaded, error = null)
            }
            when (val result = container.dashboard.episodes(limit = AppContainer.EPISODE_LIMIT)) {
                is ApiResult.Success -> _state.update {
                    it.copy(episodes = result.value, loaded = true, loading = false, refreshing = false, updating = false, fromCache = false)
                }
                is ApiResult.Failure -> {
                    val current = _state.value
                    _state.update { it.copy(loading = false, refreshing = false, updating = false, error = if (current.loaded) null else result.error.userMessage) }
                    if (current.fromCache) _messages.trySend("Showing the saved list - ${result.error.userMessage}")
                    else if (current.loaded) _messages.trySend(result.error.userMessage)
                }
            }
        }
    }

    fun ratePaper(date: String, paper: EpisodePaper, rating: Int) {
        val previous = paper.rating
        setRating(date, paper.paperKey, rating.toDouble())
        viewModelScope.launch {
            when (val result = container.dashboard.ratePaper(date, paper.paperKey, rating)) {
                is ApiResult.Success -> {
                    _messages.trySend(unsyncedWarning(result.value) ?: "Rated $rating/5")
                }
                is ApiResult.Failure -> {
                    setRating(date, paper.paperKey, previous)
                    _messages.trySend("Rating not saved: ${result.error.userMessage}")
                }
            }
        }
    }

    private fun setRating(date: String, paperKey: String, rating: Double?) = _state.update { state ->
        state.copy(
            episodes = state.episodes.map { episode ->
                if (episode.date != date) episode
                else episode.copy(papers = episode.papers.map { if (it.paperKey == paperKey) it.copy(rating = rating) else it })
            },
        )
    }
}
