package dev.neuronews.android.ui.readinglist

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dev.neuronews.android.AppContainer
import dev.neuronews.android.ui.common.unsyncedWarning
import dev.neuronews.shared.api.ApiResult
import dev.neuronews.shared.api.userMessage
import dev.neuronews.shared.model.CurationItem
import dev.neuronews.shared.model.MutationResponse
import dev.neuronews.shared.model.ReadingList
import dev.neuronews.shared.model.Urgency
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

data class ReadingListUiState(
    val configured: Boolean = true,
    val items: List<CurationItem> = emptyList(),
    val holidayMode: Boolean = false,
    val loaded: Boolean = false,
    val loading: Boolean = false,
    val refreshing: Boolean = false,
    /** Showing the saved list while a fresh one loads in the background. */
    val updating: Boolean = false,
    /** The list shown is the saved copy, not (yet) fresh from the dashboard. */
    val fromCache: Boolean = false,
    val error: String? = null,
    val filter: Urgency? = null,
    val sort: ReadingSort = ReadingSort.Relevance,
    /** Items with a write in flight. */
    val busyIds: Set<String> = emptySet(),
    val holidayBusy: Boolean = false,
    val selectedId: String? = null,
    /** Outcome of the last edit made in the open sheet - the snackbar is hidden behind it. */
    val sheetMessage: SheetMessage? = null,
    val addDialogOpen: Boolean = false,
    val adding: Boolean = false,
    val addError: String? = null,
) {
    val visibleItems: List<CurationItem>
        get() = sort.sort(filter?.let { f -> items.filter { it.urgencyLevel == f } } ?: items)
    val selected: CurationItem? get() = items.firstOrNull { it.id == selectedId }
    fun count(urgency: Urgency) = items.count { it.urgencyLevel == urgency }
}

/** The reading list's order - as on the dashboard. Ties: most relevant first. */
enum class ReadingSort(val label: String) {
    Relevance("Relevance"),
    Added("Date added"),
    Published("Date published"),
    Rating("Your rating"),
    UrgencyOrder("Urgency");

    fun sort(items: List<CurationItem>): List<CurationItem> {
        val byRelevance = compareByDescending<CurationItem> { it.relevance }.thenByDescending { it.addedAt }
        val order: Comparator<CurationItem> = when (this) {
            Relevance -> byRelevance
            Added -> compareByDescending<CurationItem> { it.addedAt }.then(byRelevance)
            // Unknown dates and unrated papers last.
            Published -> compareByDescending<CurationItem> { it.publishedAt.orEmpty() }.then(byRelevance)
            Rating -> compareByDescending<CurationItem> { it.rating ?: 0.0 }.then(byRelevance)
            UrgencyOrder -> compareBy<CurationItem> { it.urgencyLevel.ordinal }.then(byRelevance)
        }
        return items.sortedWith(order)
    }
}

data class SheetMessage(val itemId: String, val text: String, val isError: Boolean, val aboutFullText: Boolean = false)

class ReadingListViewModel(private val container: AppContainer) : ViewModel() {
    private val _state = MutableStateFlow(ReadingListUiState())
    val state: StateFlow<ReadingListUiState> = _state.asStateFlow()

    private val _messages = Channel<String>(Channel.BUFFERED)
    val messages = _messages.receiveAsFlow()

    private var loadJob: Job? = null

    init {
        // (Re)load whenever the dashboard connection changes - including the
        // first save on the settings screen.
        viewModelScope.launch {
            container.settings.map { it.dashboard }.distinctUntilChanged().collect { connection ->
                if (connection.baseUrl.isBlank()) {
                    loadJob?.cancel()
                    _state.value = ReadingListUiState(configured = false)
                } else {
                    _state.value = ReadingListUiState(sort = savedSort())
                    load()
                }
            }
        }
        // Keep the saved copy current - fresh loads and edits alike.
        viewModelScope.launch {
            _state.filter { it.loaded && !it.fromCache }.map { ReadingList(it.items, it.holidayMode) }.distinctUntilChanged().collect {
                container.cache.saveReadingList(it)
            }
        }
    }

    fun load(userRefresh: Boolean = false) {
        loadJob?.cancel()
        loadJob = viewModelScope.launch {
            if (!_state.value.loaded) {
                container.cache.readingList()?.let { saved ->
                    _state.update { it.copy(items = saved.items, holidayMode = saved.holidayMode, loaded = true, fromCache = true) }
                }
            }
            _state.update {
                it.copy(loading = !it.loaded, refreshing = userRefresh && it.loaded, updating = !userRefresh && it.loaded, error = null)
            }
            when (val result = container.dashboard.readingList()) {
                is ApiResult.Success -> _state.update {
                    it.copy(
                        items = result.value.items,
                        holidayMode = result.value.holidayMode,
                        loaded = true,
                        loading = false,
                        refreshing = false,
                        updating = false,
                        fromCache = false,
                    )
                }
                is ApiResult.Failure -> {
                    val current = _state.value
                    _state.update { it.copy(loading = false, refreshing = false, updating = false, error = if (current.loaded) null else result.error.userMessage) }
                    // With a list already on screen, keep it and just report the failed refresh.
                    if (current.fromCache) _messages.trySend("Showing the saved list - ${result.error.userMessage}")
                    else if (current.loaded) _messages.trySend(result.error.userMessage)
                }
            }
        }
    }

    fun setFilter(filter: Urgency?) = _state.update { it.copy(filter = filter) }

    fun setSort(sort: ReadingSort) {
        _state.update { it.copy(sort = sort) }
        container.uiPrefs.edit().putString(SORT_KEY, sort.name).apply()
    }

    private fun savedSort(): ReadingSort =
        ReadingSort.entries.firstOrNull { it.name == container.uiPrefs.getString(SORT_KEY, null) } ?: ReadingSort.Relevance

    fun select(itemId: String?) = _state.update { it.copy(selectedId = itemId, sheetMessage = null) }

    fun setUrgency(item: CurationItem, urgency: Urgency) {
        if (item.urgencyLevel == urgency) return
        mutate(item, item.copy(urgency = urgency.wireValue)) { container.dashboard.updateItem(item.id, urgency = urgency) }
    }

    fun setRating(item: CurationItem, rating: Int) =
        mutate(item, item.copy(rating = rating.toDouble())) { container.dashboard.updateItem(item.id, rating = rating) }

    fun saveNote(item: CurationItem, note: String) =
        mutate(item, item.copy(note = note.trim())) { container.dashboard.updateItem(item.id, note = note.trim()) }

    fun findFullText(item: CurationItem) {
        _state.update { it.copy(busyIds = it.busyIds + item.id, sheetMessage = null) }
        viewModelScope.launch {
            val message = when (val result = container.dashboard.findFullText(item.id)) {
                is ApiResult.Success -> {
                    result.value.item?.let(::replace)
                    if (result.value.found == true) {
                        SheetMessage(item.id, unsyncedWarning(result.value) ?: "Full text found - this paper can be narrated.", isError = false, aboutFullText = true)
                    } else {
                        SheetMessage(item.id, result.value.message ?: "No openly available full text found.", isError = true, aboutFullText = true)
                    }
                }
                is ApiResult.Failure -> SheetMessage(item.id, "Couldn't check: ${result.error.userMessage}", isError = true, aboutFullText = true)
            }
            val inSheet = _state.value.selectedId == item.id
            if (!inSheet) _messages.trySend(message.text)
            _state.update { it.copy(busyIds = it.busyIds - item.id, sheetMessage = if (inSheet) message else it.sheetMessage) }
        }
    }

    fun remove(item: CurationItem) {
        val index = _state.value.items.indexOfFirst { it.id == item.id }
        _state.update { it.copy(items = it.items.filterNot { entry -> entry.id == item.id }, selectedId = null) }
        viewModelScope.launch {
            when (val result = container.dashboard.removeItem(item.id)) {
                is ApiResult.Success -> {
                    _messages.trySend(unsyncedWarning(result.value) ?: "Removed from your reading list")
                }
                is ApiResult.Failure -> {
                    _state.update { it.copy(items = it.items.toMutableList().apply { add(index.coerceIn(0, size), item) }) }
                    _messages.trySend("Couldn't remove it: ${result.error.userMessage}")
                }
            }
        }
    }

    fun openAddDialog() = _state.update { it.copy(addDialogOpen = true, addError = null) }

    fun closeAddDialog() = _state.update { if (it.adding) it else it.copy(addDialogOpen = false, addError = null) }

    fun add(url: String, urgency: Urgency, note: String) {
        _state.update { it.copy(adding = true, addError = null) }
        viewModelScope.launch {
            when (val result = container.dashboard.addItem(url.trim(), urgency, note.trim(), source = "android-app")) {
                is ApiResult.Success -> {
                    val saved = result.value.item
                    _state.update { state ->
                        state.copy(
                            adding = false,
                            addDialogOpen = false,
                            // The server merges re-added papers into their existing entry.
                            items = if (saved == null) state.items else listOf(saved) + state.items.filterNot { it.id == saved.id },
                        )
                    }
                    _messages.trySend(unsyncedWarning(result.value) ?: "Added: ${saved?.title ?: url}")
                }
                is ApiResult.Failure -> _state.update { it.copy(adding = false, addError = result.error.userMessage) }
            }
        }
    }

    fun setHolidayMode(enabled: Boolean) {
        _state.update { it.copy(holidayBusy = true) }
        viewModelScope.launch {
            when (val result = container.dashboard.setHolidayMode(enabled)) {
                is ApiResult.Success -> {
                    _state.update { it.copy(holidayBusy = false, holidayMode = result.value.holidayMode ?: enabled) }
                    _messages.trySend(
                        unsyncedWarning(result.value)
                            ?: if (enabled) "Holiday mode on - no new episodes until you turn it off" else "Holiday mode off - episodes resume with the next daily run",
                    )
                }
                is ApiResult.Failure -> {
                    _state.update { it.copy(holidayBusy = false) }
                    _messages.trySend(result.error.userMessage)
                }
            }
        }
    }

    /** Applies [optimistic] immediately; rolls back to [original] if the server refuses. */
    private fun mutate(original: CurationItem, optimistic: CurationItem, call: suspend () -> ApiResult<MutationResponse>) {
        replace(optimistic)
        _state.update { it.copy(busyIds = it.busyIds + original.id, sheetMessage = null) }
        viewModelScope.launch {
            val message: SheetMessage? = when (val result = call()) {
                is ApiResult.Success -> {
                    result.value.item?.let(::replace)
                    unsyncedWarning(result.value)?.let { SheetMessage(original.id, it, isError = false) }
                }
                is ApiResult.Failure -> {
                    replace(original)
                    SheetMessage(original.id, "Not saved: ${result.error.userMessage}", isError = true)
                }
            }
            // Shown inside the sheet if it's still open on this item, as a snackbar otherwise.
            val inSheet = message != null && _state.value.selectedId == original.id
            if (message != null && !inSheet) _messages.trySend(message.text)
            _state.update { it.copy(busyIds = it.busyIds - original.id, sheetMessage = if (inSheet) message else it.sheetMessage) }
        }
    }

    private fun replace(item: CurationItem) =
        _state.update { state -> state.copy(items = state.items.map { if (it.id == item.id) item else it }) }

    private companion object {
        const val SORT_KEY = "reading_sort"
    }
}
