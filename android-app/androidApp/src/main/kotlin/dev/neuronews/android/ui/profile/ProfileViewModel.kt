package dev.neuronews.android.ui.profile

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dev.neuronews.android.AppContainer
import dev.neuronews.android.ui.common.unsyncedWarning
import dev.neuronews.shared.api.ApiResult
import dev.neuronews.shared.api.userMessage
import dev.neuronews.shared.model.InterestProfile
import dev.neuronews.shared.model.MutationResponse
import dev.neuronews.shared.model.ProfileCandidate
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What the "add" sheet is searching for: "researcher" | "journal" | "paper". */
data class ProfileFind(
    val kind: String,
    val query: String = "",
    val affiliation: String = "",
    val searching: Boolean = false,
    val candidates: List<ProfileCandidate> = emptyList(),
    val note: String? = null,
    /** A search has finished (so "nothing found" can be told apart from "not searched yet"). */
    val searched: Boolean = false,
)

data class ProfileUiState(
    val configured: Boolean = true,
    val profile: InterestProfile? = null,
    val fromCache: Boolean = false,
    val loading: Boolean = false,
    val error: String? = null,
    /** An edit is on its way to the dashboard. */
    val saving: Boolean = false,
    val find: ProfileFind? = null,
)

class ProfileViewModel(private val container: AppContainer) : ViewModel() {
    private val _state = MutableStateFlow(ProfileUiState())
    val state: StateFlow<ProfileUiState> = _state.asStateFlow()

    private val _messages = Channel<String>(Channel.BUFFERED)
    val messages = _messages.receiveAsFlow()

    private var loadJob: Job? = null
    private var findJob: Job? = null

    init {
        viewModelScope.launch {
            container.settings.map { it.dashboard }.distinctUntilChanged().collect { connection ->
                if (connection.baseUrl.isBlank()) {
                    loadJob?.cancel()
                    _state.value = ProfileUiState(configured = false)
                } else {
                    _state.value = ProfileUiState()
                    load()
                }
            }
        }
    }

    fun load() {
        loadJob?.cancel()
        loadJob = viewModelScope.launch {
            if (_state.value.profile == null) {
                container.cache.interestProfile()?.let { saved -> _state.update { it.copy(profile = saved, fromCache = true) } }
            }
            _state.update { it.copy(loading = true, error = null) }
            when (val result = container.dashboard.interestProfile()) {
                is ApiResult.Success -> {
                    _state.update { it.copy(profile = result.value, fromCache = false, loading = false) }
                    container.cache.saveInterestProfile(result.value)
                }
                is ApiResult.Failure -> {
                    val shown = _state.value.profile != null
                    _state.update { it.copy(loading = false, error = if (shown) null else result.error.userMessage) }
                    if (shown) _messages.trySend("Showing the saved profile - ${result.error.userMessage}")
                }
            }
        }
    }

    fun saveDescription(description: String) = edit { container.dashboard.saveProfileDescription(description) }

    fun addKeyword(keyword: String) {
        if (keyword.isNotBlank()) edit { container.dashboard.addProfileKeyword(keyword) }
    }

    fun removeKeyword(keyword: String) = edit { container.dashboard.removeProfileKeyword(keyword) }

    /** [part]: "core_terms" | "broad_terms" | "off_topic_terms" | "caution_terms". Commas add several. */
    fun addWord(part: String, word: String) {
        if (word.isNotBlank()) edit { container.dashboard.addProfileWord(part, word) }
    }

    fun removeWord(part: String, word: String) = edit { container.dashboard.removeProfileWord(part, word) }

    fun saveField(fieldName: String, screeningNotes: String, openalexFields: List<String>) =
        edit { container.dashboard.saveProfileField(fieldName, screeningNotes, openalexFields) }

    fun fillExample() = edit { container.dashboard.fillProfileExample() }

    /** [part]: "researchers" | "journals" | "papers". */
    fun remove(part: String, key: String) = edit { container.dashboard.removeFromProfile(part, key) }

    fun openFind(kind: String) = _state.update { it.copy(find = ProfileFind(kind)) }

    fun closeFind() {
        findJob?.cancel()
        _state.update { it.copy(find = null) }
    }

    fun updateFind(query: String = _state.value.find?.query.orEmpty(), affiliation: String = _state.value.find?.affiliation.orEmpty()) =
        _state.update { state -> state.copy(find = state.find?.copy(query = query, affiliation = affiliation)) }

    fun search() {
        val find = _state.value.find ?: return
        if (find.query.isBlank()) return
        findJob?.cancel()
        _state.update { it.copy(find = find.copy(searching = true, note = null)) }
        findJob = viewModelScope.launch {
            val result = container.dashboard.findForProfile(find.kind, find.query.trim(), find.affiliation.trim())
            _state.update { state ->
                val current = state.find ?: return@update state
                state.copy(
                    find = when (result) {
                        is ApiResult.Success -> current.copy(
                            searching = false, searched = true, candidates = result.value.candidates, note = result.value.note.ifBlank { null },
                        )
                        is ApiResult.Failure -> current.copy(searching = false, searched = true, candidates = emptyList(), note = result.error.userMessage)
                    },
                )
            }
        }
    }

    fun add(candidate: ProfileCandidate) {
        val dashboard = container.dashboard
        edit(closeFind = true) {
            when {
                candidate.researcher != null -> dashboard.addProfileResearcher(candidate.researcher!!)
                candidate.journal != null -> dashboard.addProfileJournal(candidate.journal!!)
                else -> dashboard.addProfilePaper(candidate.paper!!)
            }
        }
    }

    private fun edit(closeFind: Boolean = false, call: suspend () -> ApiResult<MutationResponse>) {
        _state.update { it.copy(saving = true) }
        viewModelScope.launch {
            when (val result = call()) {
                is ApiResult.Success -> {
                    val profile = result.value.profile
                    _state.update { it.copy(saving = false, profile = profile ?: it.profile, fromCache = false, find = if (closeFind) null else it.find) }
                    profile?.let { container.cache.saveInterestProfile(it) }
                    _messages.trySend(unsyncedWarning(result.value) ?: result.value.message ?: "Saved")
                }
                is ApiResult.Failure -> {
                    _state.update { it.copy(saving = false) }
                    _messages.trySend("Not saved: ${result.error.userMessage}")
                }
            }
        }
    }
}
