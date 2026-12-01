@file:OptIn(ExperimentalMaterial3Api::class)

package dev.neuronews.android.ui.readinglist

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import dev.neuronews.android.ui.AppIcons
import dev.neuronews.android.ui.common.ColdStartHint
import dev.neuronews.android.ui.common.RatingBar
import dev.neuronews.android.ui.common.metaLine
import dev.neuronews.android.ui.common.rememberSlowFlag
import dev.neuronews.shared.model.CurationItem
import dev.neuronews.shared.model.Urgency
import kotlin.math.roundToInt

@Composable
fun ItemSheet(
    item: CurationItem,
    busy: Boolean,
    message: SheetMessage?,
    onDismiss: () -> Unit,
    onUrgency: (Urgency) -> Unit,
    onRating: (Int) -> Unit,
    onSaveNote: (String) -> Unit,
    onRemove: () -> Unit,
    onFindFullText: () -> Unit,
) {
    val uriHandler = LocalUriHandler.current
    var confirmRemove by remember { mutableStateOf(false) }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            modifier = Modifier
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp)
                .padding(bottom = 32.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Text(item.title, style = MaterialTheme.typography.titleLarge)
            val meta = metaLine(item.authors.joinToString(", ").let { if (item.authors.size > 6) item.authors.take(6).joinToString(", ") + " et al." else it }, item.venue, item.publishedAt)
            if (meta.isNotEmpty()) {
                Text(meta, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            OutlinedButton(onClick = { uriHandler.openUri(item.url) }) {
                Icon(AppIcons.OpenInNew, contentDescription = null, modifier = Modifier.size(18.dp))
                Spacer(Modifier.size(8.dp))
                Text("Open paper")
            }

            Label("Queue")
            SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
                Urgency.entries.forEachIndexed { index, urgency ->
                    SegmentedButton(
                        selected = item.urgencyLevel == urgency,
                        onClick = { onUrgency(urgency) },
                        shape = SegmentedButtonDefaults.itemShape(index, Urgency.entries.size),
                    ) { Text(urgency.label) }
                }
            }

            Row(verticalAlignment = Alignment.CenterVertically) {
                Label("Your rating")
                if (busy) {
                    Spacer(Modifier.size(8.dp))
                    CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp)
                }
            }
            RatingBar(rating = item.rating?.roundToInt(), onRate = onRating)
            message?.takeIf { it.itemId == item.id && !it.aboutFullText }?.let {
                Text(
                    it.text,
                    style = MaterialTheme.typography.bodySmall,
                    color = if (it.isError) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.secondary,
                )
            }

            var note by rememberSaveable(item.id) { mutableStateOf(item.note) }
            OutlinedTextField(
                value = note,
                onValueChange = { note = it },
                label = { Text("Note") },
                minLines = 2,
                modifier = Modifier.fillMaxWidth(),
            )
            if (note.trim() != item.note) {
                TextButton(onClick = { onSaveNote(note) }) { Text("Save note") }
            }

            if (item.abstractText.isNotBlank()) {
                Label("Abstract")
                var expanded by rememberSaveable(item.id) { mutableStateOf(false) }
                Text(
                    item.abstractText,
                    style = MaterialTheme.typography.bodyMedium,
                    maxLines = if (expanded) Int.MAX_VALUE else 6,
                    modifier = Modifier.clickable { expanded = !expanded },
                )
                if (!expanded) {
                    Text(
                        "Show more",
                        style = MaterialTheme.typography.labelLarge,
                        color = MaterialTheme.colorScheme.primary,
                        modifier = Modifier.clickable { expanded = true },
                    )
                }
            }
            Label("Full text")
            Text(
                when {
                    item.hasFullText -> "Available - this paper can be narrated."
                    item.isArxiv -> "Fetched from arXiv automatically when this paper is staged for an episode."
                    else -> "None yet, and papers without it are never narrated. Open-access papers get it automatically " +
                        "when they're staged; for a paywalled one, capture it from your desktop browser with the Firefox extension."
                },
                style = MaterialTheme.typography.bodyMedium,
                color = if (!item.hasFullText && !item.isArxiv && item.urgencyLevel == Urgency.Tomorrow) {
                    MaterialTheme.colorScheme.error
                } else {
                    MaterialTheme.colorScheme.onSurfaceVariant
                },
            )
            if (!item.hasFullText) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    OutlinedButton(onClick = onFindFullText, enabled = !busy) { Text("Find full text") }
                    if (busy) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                }
            }
            message?.takeIf { it.itemId == item.id && it.aboutFullText }?.let {
                Text(
                    it.text,
                    style = MaterialTheme.typography.bodySmall,
                    color = if (it.isError) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.secondary,
                )
            }
            if (item.abstractText.isBlank() && !item.hasFullText) {
                Text(
                    "No abstract found yet - the dashboard's \"Fetch abstract\" can retry.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Text(
                listOfNotNull(item.addedAt.take(10).takeIf { it.isNotBlank() }?.let { "Added $it" }, item.source.takeIf { it.isNotBlank() }?.let { "via $it" })
                    .joinToString(" "),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            TextButton(onClick = { confirmRemove = true }) {
                Text("Remove from reading list", color = MaterialTheme.colorScheme.error)
            }
        }
    }
    if (confirmRemove) {
        AlertDialog(
            onDismissRequest = { confirmRemove = false },
            title = { Text("Remove this paper?") },
            text = { Text(item.title) },
            confirmButton = { TextButton(onClick = { confirmRemove = false; onRemove() }) { Text("Remove") } },
            dismissButton = { TextButton(onClick = { confirmRemove = false }) { Text("Cancel") } },
        )
    }
}

@Composable
private fun Label(text: String) {
    Text(text, style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
}

@Composable
fun AddItemDialog(
    adding: Boolean,
    error: String?,
    onAdd: (url: String, urgency: Urgency, note: String) -> Unit,
    onDismiss: () -> Unit,
) {
    var url by rememberSaveable { mutableStateOf("") }
    var note by rememberSaveable { mutableStateOf("") }
    var urgency by rememberSaveable { mutableStateOf(Urgency.ThisWeek) }
    val slow = rememberSlowFlag(adding)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Add a paper") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                OutlinedTextField(
                    value = url,
                    onValueChange = { url = it },
                    label = { Text("Paper URL") },
                    singleLine = true,
                    enabled = !adding,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                    modifier = Modifier.fillMaxWidth(),
                )
                UrgencyPicker(urgency, enabled = !adding, onChange = { urgency = it })
                OutlinedTextField(
                    value = note,
                    onValueChange = { note = it },
                    label = { Text("Note (optional)") },
                    enabled = !adding,
                    modifier = Modifier.fillMaxWidth(),
                )
                if (adding) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                        Text(if (slow) ColdStartHint else "Saving - fetching the paper's details…", style = MaterialTheme.typography.bodySmall)
                    }
                }
                error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            }
        },
        confirmButton = {
            TextButton(onClick = { onAdd(url, urgency, note) }, enabled = !adding && url.isNotBlank()) { Text("Add") }
        },
        dismissButton = { TextButton(onClick = onDismiss, enabled = !adding) { Text("Cancel") } },
    )
}

@Composable
fun UrgencyPicker(selected: Urgency, enabled: Boolean = true, onChange: (Urgency) -> Unit) {
    SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
        Urgency.entries.forEachIndexed { index, urgency ->
            SegmentedButton(
                selected = selected == urgency,
                onClick = { onChange(urgency) },
                enabled = enabled,
                shape = SegmentedButtonDefaults.itemShape(index, Urgency.entries.size),
            ) { Text(urgency.label) }
        }
    }
}
