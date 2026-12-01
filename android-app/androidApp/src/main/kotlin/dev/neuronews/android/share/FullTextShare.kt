package dev.neuronews.android.share

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.selectable
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dev.neuronews.android.AppContainer
import dev.neuronews.android.ui.common.ColdStartHint
import dev.neuronews.android.ui.common.UrgencyBadge
import dev.neuronews.android.ui.common.rememberSlowFlag
import dev.neuronews.android.ui.common.unsyncedWarning
import dev.neuronews.android.ui.readinglist.UrgencyPicker
import dev.neuronews.shared.api.ApiResult
import dev.neuronews.shared.api.userMessage
import dev.neuronews.shared.model.CurationItem
import dev.neuronews.shared.model.FullTextPreview
import dev.neuronews.shared.model.Urgency
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** A paper's full text shared to Your Science Daily: its PDF, or the article's text selected in the browser. */
sealed interface FullTextSource {
    /** Reads the shared file - on a background thread, it can be tens of MB. */
    class Pdf(val read: suspend () -> ByteArray) : FullTextSource
    class Text(val text: String) : FullTextSource
}

data class Candidate(val item: CurationItem, val how: String)

data class FullTextShareState(
    val configured: Boolean,
    val isPdf: Boolean,
    val reading: Boolean = true,
    val readError: String? = null,
    val preview: FullTextPreview? = null,
    /** Server matches, plus whatever was picked by hand. */
    val candidates: List<Candidate> = emptyList(),
    val selectedId: String? = null,
    val picking: Boolean = false,
    val pickerItems: List<CurationItem>? = null,
    val pickerError: String? = null,
    val query: String = "",
    /** Queue for "add as a new paper". */
    val urgency: Urgency = Urgency.ThisWeek,
    val saving: Boolean = false,
    val saveError: String? = null,
    /** Set once done - shown as a toast as the dialog closes. */
    val doneMessage: String? = null,
) {
    val selected: Candidate? get() = candidates.firstOrNull { it.item.id == selectedId }
    val visiblePickerItems: List<CurationItem>
        get() = pickerItems.orEmpty().filter { query.isBlank() || it.title.contains(query.trim(), ignoreCase = true) }
}

class FullTextShareViewModel(private val container: AppContainer, private val source: FullTextSource) : ViewModel() {
    private val _state = MutableStateFlow(
        FullTextShareState(configured = container.settings.value.isDashboardConfigured, isPdf = source is FullTextSource.Pdf),
    )
    val state: StateFlow<FullTextShareState> = _state.asStateFlow()

    init {
        if (_state.value.configured) read()
    }

    fun read() {
        _state.update { it.copy(reading = true, readError = null) }
        viewModelScope.launch {
            val result = when (source) {
                is FullTextSource.Pdf -> {
                    val bytes = runCatching { source.read() }.getOrElse { error ->
                        _state.update { it.copy(reading = false, readError = "Couldn't open the shared file: ${error.message ?: error::class.simpleName}") }
                        return@launch
                    }
                    container.dashboard.previewFullTextFromPdf(bytes)
                }
                is FullTextSource.Text -> container.dashboard.previewFullTextFromText(source.text)
            }
            when (result) {
                is ApiResult.Success -> {
                    val candidates = result.value.matches.map { Candidate(it.item, it.how) }
                    _state.update {
                        it.copy(reading = false, preview = result.value, candidates = candidates, selectedId = candidates.firstOrNull()?.item?.id)
                    }
                }
                is ApiResult.Failure -> _state.update { it.copy(reading = false, readError = result.error.userMessage) }
            }
        }
    }

    fun select(itemId: String) = _state.update { it.copy(selectedId = itemId, saveError = null) }

    fun setUrgency(urgency: Urgency) = _state.update { it.copy(urgency = urgency) }

    fun setQuery(query: String) = _state.update { it.copy(query = query) }

    fun openPicker() {
        _state.update { it.copy(picking = true, query = "", pickerError = null) }
        if (_state.value.pickerItems != null) return
        viewModelScope.launch {
            when (val result = container.dashboard.readingList()) {
                is ApiResult.Success -> _state.update { state ->
                    state.copy(pickerItems = result.value.items.sortedWith(compareBy({ it.urgencyLevel.ordinal }, { it.title.lowercase() })))
                }
                is ApiResult.Failure -> _state.update { it.copy(pickerError = result.error.userMessage) }
            }
        }
    }

    fun closePicker() = _state.update { it.copy(picking = false) }

    fun pick(item: CurationItem) = _state.update { state ->
        val candidates = if (state.candidates.any { it.item.id == item.id }) state.candidates else state.candidates + Candidate(item, "chosen")
        state.copy(picking = false, candidates = candidates, selectedId = item.id, saveError = null)
    }

    fun attach() {
        val state = _state.value
        val target = state.selected ?: return
        val preview = state.preview ?: return
        _state.update { it.copy(saving = true, saveError = null) }
        viewModelScope.launch {
            when (val result = container.dashboard.attachFullText(target.item.id, preview.fullText)) {
                is ApiResult.Success -> _state.update {
                    it.copy(saving = false, doneMessage = unsyncedWarning(result.value) ?: "Full text attached: ${target.item.title}")
                }
                is ApiResult.Failure -> _state.update { it.copy(saving = false, saveError = result.error.userMessage) }
            }
        }
    }

    /** Not in the reading list yet: add it, by its DOI, with the full text. */
    fun addAsNew() {
        val state = _state.value
        val preview = state.preview ?: return
        val doi = preview.doi ?: return
        _state.update { it.copy(saving = true, saveError = null) }
        viewModelScope.launch {
            val result = container.dashboard.addItem(
                url = "https://doi.org/$doi",
                urgency = state.urgency,
                titleHint = preview.title.orEmpty(),
                source = "android-share",
                fullText = preview.fullText,
            )
            when (result) {
                is ApiResult.Success -> {
                    val saved = result.value.item
                    _state.update {
                        it.copy(
                            saving = false,
                            doneMessage = unsyncedWarning(result.value)
                                ?: "Saved to Your Science Daily (${(saved?.urgencyLevel ?: state.urgency).label}) with its full text: ${saved?.title ?: doi}",
                        )
                    }
                }
                is ApiResult.Failure -> _state.update { it.copy(saving = false, saveError = result.error.userMessage) }
            }
        }
    }
}

@Composable
fun FullTextShareDialog(state: FullTextShareState, viewModel: FullTextShareViewModel, onClose: () -> Unit, onOpenApp: () -> Unit) {
    val preview = state.preview
    when {
        !state.configured -> AlertDialog(
            onDismissRequest = onClose,
            title = { Text("Set up Your Science Daily first") },
            text = { Text("Open the app and add your dashboard details - then sharing papers here will work.") },
            confirmButton = { TextButton(onClick = onOpenApp) { Text("Open Your Science Daily") } },
            dismissButton = { TextButton(onClick = onClose) { Text("Cancel") } },
        )
        state.reading -> {
            val slow = rememberSlowFlag(true)
            AlertDialog(
                onDismissRequest = onClose,
                title = { Text("Add full text") },
                text = {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                        Text(
                            if (slow) ColdStartHint else if (state.isPdf) "Reading the PDF…" else "Reading the article text…",
                            style = MaterialTheme.typography.bodyMedium,
                        )
                    }
                },
                confirmButton = {},
                dismissButton = { TextButton(onClick = onClose) { Text("Cancel") } },
            )
        }
        state.readError != null || preview == null -> AlertDialog(
            onDismissRequest = onClose,
            title = { Text("Couldn't add the full text") },
            text = { Text(state.readError ?: "Something went wrong.") },
            confirmButton = { TextButton(onClick = viewModel::read) { Text("Retry") } },
            dismissButton = { TextButton(onClick = onClose) { Text("Close") } },
        )
        state.picking -> PickerDialog(state, viewModel)
        else -> ReviewDialog(state, preview, viewModel, onClose)
    }
}

@Composable
private fun ReviewDialog(state: FullTextShareState, preview: FullTextPreview, viewModel: FullTextShareViewModel, onClose: () -> Unit) {
    val slow = rememberSlowFlag(state.saving)
    val canAddNew = state.candidates.isEmpty() && preview.doi != null
    AlertDialog(
        onDismissRequest = { if (!state.saving) onClose() },
        title = { Text("Add full text") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                val words = "~${"%,d".format(preview.chars / 6)} words"
                Text(
                    if (preview.pages != null) "PDF, ${preview.pages} pages, $words" else "Article text, $words",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                when {
                    state.candidates.isNotEmpty() -> {
                        Text("This is the full text of:", style = MaterialTheme.typography.bodyMedium)
                        state.candidates.forEach { candidate ->
                            CandidateRow(candidate, selected = candidate.item.id == state.selectedId, enabled = !state.saving) {
                                viewModel.select(candidate.item.id)
                            }
                        }
                        TextButton(onClick = viewModel::openPicker, enabled = !state.saving) { Text("A different paper…") }
                    }
                    canAddNew -> {
                        Text("This paper isn't in your reading list yet.", style = MaterialTheme.typography.bodyMedium)
                        preview.title?.let { Text(it, style = MaterialTheme.typography.titleSmall, maxLines = 3, overflow = TextOverflow.Ellipsis) }
                        Text("DOI ${preview.doi}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Text("Add it, with its full text, to:", style = MaterialTheme.typography.bodyMedium)
                        UrgencyPicker(state.urgency, enabled = !state.saving, onChange = viewModel::setUrgency)
                        TextButton(onClick = viewModel::openPicker, enabled = !state.saving) { Text("It's already in my list…") }
                    }
                    else -> Text(
                        "Couldn't tell which paper this is - it has no DOI and no title from your reading list. " +
                            "Choose the paper it belongs to.",
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
                if (state.saving) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                        Text(if (slow) ColdStartHint else "Saving…", style = MaterialTheme.typography.bodySmall)
                    }
                }
                state.saveError?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            }
        },
        confirmButton = {
            when {
                state.candidates.isNotEmpty() -> TextButton(onClick = viewModel::attach, enabled = !state.saving && state.selected != null) { Text("Attach") }
                canAddNew -> TextButton(onClick = viewModel::addAsNew, enabled = !state.saving) { Text("Add") }
                else -> TextButton(onClick = viewModel::openPicker) { Text("Choose paper") }
            }
        },
        dismissButton = { TextButton(onClick = onClose, enabled = !state.saving) { Text("Cancel") } },
    )
}

@Composable
private fun CandidateRow(candidate: Candidate, selected: Boolean, enabled: Boolean, onSelect: () -> Unit) {
    Row(
        verticalAlignment = Alignment.Top,
        modifier = Modifier
            .fillMaxWidth()
            .selectable(selected = selected, enabled = enabled, role = Role.RadioButton, onClick = onSelect),
    ) {
        RadioButton(selected = selected, onClick = null, enabled = enabled, modifier = Modifier.padding(top = 2.dp, end = 8.dp))
        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(candidate.item.title, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Medium, maxLines = 3, overflow = TextOverflow.Ellipsis)
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                UrgencyBadge(candidate.item.urgencyLevel)
                val how = when (candidate.how) {
                    "doi" -> "same DOI"
                    "title" -> "title found in the text"
                    else -> "chosen by you"
                }
                Text(how, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (candidate.item.hasFullText) {
                    Text("replaces its full text", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.secondary)
                }
            }
        }
    }
}

@Composable
private fun PickerDialog(state: FullTextShareState, viewModel: FullTextShareViewModel) {
    AlertDialog(
        onDismissRequest = viewModel::closePicker,
        title = { Text("Which paper is it?") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = state.query,
                    onValueChange = viewModel::setQuery,
                    label = { Text("Search your reading list") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                when {
                    state.pickerError != null -> Text(state.pickerError, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                    state.pickerItems == null -> {
                        val slow = rememberSlowFlag(true)
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                            Text(if (slow) ColdStartHint else "Loading your reading list…", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    else -> LazyColumn(Modifier.heightIn(max = 360.dp)) {
                        items(state.visiblePickerItems, key = { it.id }) { item ->
                            Column(
                                Modifier
                                    .fillMaxWidth()
                                    .clickable { viewModel.pick(item) }
                                    .padding(vertical = 10.dp),
                                verticalArrangement = Arrangement.spacedBy(4.dp),
                            ) {
                                UrgencyBadge(item.urgencyLevel)
                                Text(item.title, style = MaterialTheme.typography.bodyMedium, maxLines = 3, overflow = TextOverflow.Ellipsis)
                            }
                            HorizontalDivider()
                        }
                    }
                }
            }
        },
        confirmButton = {},
        dismissButton = { TextButton(onClick = viewModel::closePicker) { Text("Back") } },
    )
}
