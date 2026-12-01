package dev.neuronews.android.share

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.size
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import dev.neuronews.android.AppContainer
import dev.neuronews.android.MainActivity
import dev.neuronews.android.appContainer
import dev.neuronews.android.ui.common.ColdStartHint
import dev.neuronews.android.ui.common.rememberSlowFlag
import dev.neuronews.android.ui.common.unsyncedWarning
import dev.neuronews.android.ui.readinglist.UrgencyPicker
import dev.neuronews.android.ui.theme.NeuroNewsTheme
import dev.neuronews.shared.api.ApiResult
import dev.neuronews.shared.api.userMessage
import dev.neuronews.shared.model.Urgency
import java.io.ByteArrayOutputStream
import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * "Save to Your Science Daily" in any app's share sheet - the phone equivalent of the
 * Firefox extension. A small dialog over the sharing app. A shared link is
 * saved to the reading list (pick the queue, optionally add a note). A
 * shared PDF, or an article's text shared as a selection, is the paper's
 * full text: attached to the reading-list paper it belongs to.
 */
class ShareReceiverActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val content = SharedContent.from(intent)
        val container = appContainer
        val openApp = {
            startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            finish()
        }
        setContent {
            NeuroNewsTheme {
                when (content) {
                    is SharedContent.Link -> {
                        val viewModel: ShareViewModel = viewModel(factory = viewModelFactory { initializer { ShareViewModel(container, content.link) } })
                        val state by viewModel.state.collectAsStateWithLifecycle()
                        FinishWith(state.savedMessage)
                        ShareDialog(state = state, viewModel = viewModel, onClose = ::finish, onOpenApp = openApp)
                    }
                    is SharedContent.FullText -> {
                        val source = when (content) {
                            is SharedContent.Pdf -> FullTextSource.Pdf { withContext(Dispatchers.IO) { readShared(content.uri) } }
                            is SharedContent.SelectedText -> FullTextSource.Text(content.text)
                        }
                        val viewModel: FullTextShareViewModel = viewModel(factory = viewModelFactory { initializer { FullTextShareViewModel(container, source) } })
                        val state by viewModel.state.collectAsStateWithLifecycle()
                        FinishWith(state.doneMessage)
                        FullTextShareDialog(state = state, viewModel = viewModel, onClose = ::finish, onOpenApp = openApp)
                    }
                }
            }
        }
    }

    @Composable
    private fun FinishWith(message: String?) {
        LaunchedEffect(message) {
            message?.let {
                Toast.makeText(this@ShareReceiverActivity, it, Toast.LENGTH_LONG).show()
                finish()
            }
        }
    }

    private fun readShared(uri: Uri): ByteArray {
        val input = contentResolver.openInputStream(uri) ?: throw IOException("the file isn't available")
        return input.use { stream ->
            val out = ByteArrayOutputStream()
            val buffer = ByteArray(64 * 1024)
            var total = 0L
            while (true) {
                val read = stream.read(buffer)
                if (read < 0) break
                total += read
                if (total > MAX_PDF_BYTES) throw IOException("it's larger than 40 MB")
                out.write(buffer, 0, read)
            }
            out.toByteArray()
        }
    }

    private companion object {
        const val MAX_PDF_BYTES = 40_000_000L
    }
}

/** What was shared: a link to save, or a paper's full text to attach. */
sealed interface SharedContent {
    data class Link(val link: SharedLink) : SharedContent

    sealed interface FullText : SharedContent

    data class Pdf(val uri: Uri) : FullText

    /** An article's text, shared as a selection ("Select all" → Share). */
    data class SelectedText(val text: String) : FullText

    companion object {
        /** Shorter than this, shared text is a link (plus maybe a title), not an article. */
        private const val ARTICLE_MIN_CHARS = 1500

        fun from(intent: Intent): SharedContent {
            if (intent.type?.startsWith("application/pdf") == true) {
                streamUri(intent)?.let { return Pdf(it) }
            }
            val text = intent.getStringExtra(Intent.EXTRA_TEXT).orEmpty()
            if (text.length >= ARTICLE_MIN_CHARS) return SelectedText(text)
            return Link(SharedLink.from(intent))
        }

        private fun streamUri(intent: Intent): Uri? {
            val extra = if (Build.VERSION.SDK_INT >= 33) {
                intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
            } else {
                @Suppress("DEPRECATION")
                intent.getParcelableExtra(Intent.EXTRA_STREAM)
            }
            return extra ?: intent.clipData?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.uri
        }
    }
}

/** What the sharing app handed over: a URL somewhere in the text, maybe a page title. */
data class SharedLink(val url: String?, val titleHint: String) {
    companion object {
        private val UrlPattern = Regex("""https?://\S+""")

        fun from(intent: Intent): SharedLink {
            val text = intent.getStringExtra(Intent.EXTRA_TEXT).orEmpty()
            val subject = (intent.getStringExtra(Intent.EXTRA_SUBJECT) ?: intent.getStringExtra(Intent.EXTRA_TITLE)).orEmpty()
            val url = UrlPattern.find(text)?.value?.trimEnd('.', ',', ')', ']', '"', '\'', '>')
            // Browsers put the page title in EXTRA_SUBJECT; other apps often
            // share "Some title https://..." as one string.
            val hint = subject.ifBlank { url?.let { text.replace(it, "") } ?: "" }
                .trim().trim('-', '–', '—', ':', '|').trim()
            return SharedLink(url, hint.take(300))
        }
    }
}

data class ShareUiState(
    val link: SharedLink,
    val configured: Boolean,
    val urgency: Urgency = Urgency.ThisWeek,
    val note: String = "",
    val saving: Boolean = false,
    val error: String? = null,
    /** Set when the URL is already in the reading list. */
    val existingUrgency: Urgency? = null,
    /** Non-null once saved - shown as a toast as the dialog closes. */
    val savedMessage: String? = null,
)

class ShareViewModel(private val container: AppContainer, link: SharedLink) : ViewModel() {
    private val _state = MutableStateFlow(ShareUiState(link = link, configured = container.settings.value.isDashboardConfigured))
    val state: StateFlow<ShareUiState> = _state.asStateFlow()

    init {
        val url = link.url
        if (url != null && _state.value.configured) {
            // Cheap check (no git pull server-side) - only informational, so
            // it never blocks saving.
            viewModelScope.launch {
                val lookup = container.dashboard.pendingLookup(url)
                if (lookup is ApiResult.Success && lookup.value.match) {
                    _state.update { it.copy(existingUrgency = Urgency.fromWire(lookup.value.urgency)) }
                }
            }
        }
    }

    fun setUrgency(urgency: Urgency) = _state.update { it.copy(urgency = urgency) }

    fun setNote(note: String) = _state.update { it.copy(note = note) }

    fun save() {
        val current = _state.value
        val url = current.link.url ?: return
        _state.update { it.copy(saving = true, error = null) }
        viewModelScope.launch {
            when (val result = container.dashboard.addItem(url, current.urgency, current.note.trim(), current.link.titleHint, source = "android-share")) {
                is ApiResult.Success -> {
                    val saved = result.value.item
                    val queue = saved?.urgencyLevel ?: current.urgency
                    _state.update {
                        it.copy(
                            saving = false,
                            savedMessage = unsyncedWarning(result.value)
                                ?: "Saved to Your Science Daily (${queue.label}): ${saved?.title ?: url}",
                        )
                    }
                }
                is ApiResult.Failure -> _state.update { it.copy(saving = false, error = result.error.userMessage) }
            }
        }
    }
}

@Composable
private fun ShareDialog(state: ShareUiState, viewModel: ShareViewModel, onClose: () -> Unit, onOpenApp: () -> Unit) {
    val slow = rememberSlowFlag(state.saving)
    when {
        !state.configured -> AlertDialog(
            onDismissRequest = onClose,
            title = { Text("Set up Your Science Daily first") },
            text = { Text("Open the app and add your dashboard details - then sharing papers here will work.") },
            confirmButton = { TextButton(onClick = onOpenApp) { Text("Open Your Science Daily") } },
            dismissButton = { TextButton(onClick = onClose) { Text("Cancel") } },
        )
        state.link.url == null -> AlertDialog(
            onDismissRequest = onClose,
            title = { Text("No link found") },
            text = { Text("Your Science Daily saves papers by their link, but what was shared didn't contain one.") },
            confirmButton = { TextButton(onClick = onClose) { Text("Close") } },
        )
        else -> AlertDialog(
            onDismissRequest = { if (!state.saving) onClose() },
            title = { Text("Save to reading list") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    if (state.link.titleHint.isNotBlank()) {
                        Text(state.link.titleHint, style = MaterialTheme.typography.titleSmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
                    }
                    Text(state.link.url, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    state.existingUrgency?.let {
                        Text(
                            "Already in your reading list (${it.label}). Saving can move it to a more urgent queue, never a less urgent one.",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.secondary,
                        )
                    }
                    UrgencyPicker(state.urgency, enabled = !state.saving, onChange = viewModel::setUrgency)
                    OutlinedTextField(
                        value = state.note,
                        onValueChange = viewModel::setNote,
                        label = { Text("Note (optional)") },
                        enabled = !state.saving,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    if (state.saving) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                            Text(if (slow) ColdStartHint else "Saving - fetching the paper's details…", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    state.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
                }
            },
            confirmButton = {
                TextButton(onClick = viewModel::save, enabled = !state.saving) { Text(if (state.error != null) "Retry" else "Save") }
            },
            dismissButton = { TextButton(onClick = onClose, enabled = !state.saving) { Text("Cancel") } },
        )
    }
}
