@file:OptIn(ExperimentalMaterial3Api::class)

package dev.neuronews.android.ui.readinglist

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.Star
import androidx.compose.material3.AlertDialog
import androidx.compose.foundation.layout.Box
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.neuronews.android.ui.AppIcons
import dev.neuronews.android.ui.common.LoadingPane
import dev.neuronews.android.ui.common.MessagePane
import dev.neuronews.android.ui.common.UrgencyBadge
import dev.neuronews.android.ui.common.metaLine
import dev.neuronews.shared.model.CurationItem
import dev.neuronews.shared.model.Urgency
import dev.neuronews.shared.model.authorLine
import java.net.URI

@Composable
fun ReadingListScreen(
    state: ReadingListUiState,
    viewModel: ReadingListViewModel,
    onOpenSettings: () -> Unit,
) {
    var confirmHoliday by remember { mutableStateOf(false) }
    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text("Reading list")
                        if (state.loaded) {
                            Text(
                                "${state.items.size} papers",
                                style = MaterialTheme.typography.labelMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                },
                actions = {
                    if (state.loaded) {
                        OverflowMenu(
                            holidayMode = state.holidayMode,
                            onToggleHoliday = { if (state.holidayMode) viewModel.setHolidayMode(false) else confirmHoliday = true },
                            onRefresh = { viewModel.load(userRefresh = true) },
                        )
                    }
                },
            )
        },
        floatingActionButton = {
            if (state.loaded) {
                FloatingActionButton(onClick = viewModel::openAddDialog) {
                    Icon(Icons.Filled.Add, contentDescription = "Add a paper")
                }
            }
        },
        contentWindowInsets = WindowInsets(0),
    ) { padding ->
        val modifier = Modifier.padding(padding)
        when {
            !state.configured -> MessagePane(
                title = "Not connected yet",
                message = "Add your dashboard's URL and password in Settings to see your reading list.",
                primaryAction = "Open settings" to onOpenSettings,
                modifier = modifier,
            )
            !state.loaded && state.error != null -> MessagePane(
                title = "Couldn't load your reading list",
                message = state.error,
                primaryAction = "Try again" to { viewModel.load() },
                secondaryAction = "Settings" to onOpenSettings,
                modifier = modifier,
            )
            !state.loaded -> LoadingPane(modifier = modifier)
            else -> Column(modifier.fillMaxSize()) {
                // Outside the list on purpose: inserted as a first list item, it
                // lands above the visible rows (the list keeps them anchored) and
                // never comes into view.
                if (state.holidayMode) {
                    HolidayBanner(busy = state.holidayBusy, onResume = { viewModel.setHolidayMode(false) })
                }
                PullToRefreshBox(
                    isRefreshing = state.refreshing,
                    onRefresh = { viewModel.load(userRefresh = true) },
                    modifier = Modifier.weight(1f).fillMaxWidth(),
                ) {
                    LazyColumn(Modifier.fillMaxSize()) {
                        item(key = "filters") { FilterRow(state, viewModel::setFilter, viewModel::setSort) }
                        items(state.visibleItems, key = { it.id }) { item ->
                            ItemRow(item, busy = item.id in state.busyIds, onClick = { viewModel.select(item.id) })
                            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                        }
                        if (state.visibleItems.isEmpty()) {
                            item(key = "empty") {
                                Text(
                                    if (state.filter == null) "Your reading list is empty - share a paper link to Your Science Daily from any app, or tap +."
                                    else "Nothing queued for \"${state.filter.label}\".",
                                    modifier = Modifier.padding(24.dp),
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                        }
                        item(key = "fab-space") { Spacer(Modifier.height(88.dp)) }
                    }
                    if (state.updating) LinearProgressIndicator(Modifier.fillMaxWidth())
                }
            }
        }
    }

    state.selected?.let { item ->
        ItemSheet(
            item = item,
            busy = item.id in state.busyIds,
            message = state.sheetMessage,
            onDismiss = { viewModel.select(null) },
            onUrgency = { viewModel.setUrgency(item, it) },
            onRating = { viewModel.setRating(item, it) },
            onSaveNote = { viewModel.saveNote(item, it) },
            onRemove = { viewModel.remove(item) },
            onFindFullText = { viewModel.findFullText(item) },
        )
    }
    if (state.addDialogOpen) {
        AddItemDialog(
            adding = state.adding,
            error = state.addError,
            onAdd = viewModel::add,
            onDismiss = viewModel::closeAddDialog,
        )
    }
    if (confirmHoliday) {
        AlertDialog(
            onDismissRequest = { confirmHoliday = false },
            title = { Text("Pause new episodes?") },
            text = { Text("While holiday mode is on, the daily run skips generating episodes and the afternoon run stops staging papers. Turn it off any time.") },
            confirmButton = {
                TextButton(onClick = { confirmHoliday = false; viewModel.setHolidayMode(true) }) { Text("Turn on") }
            },
            dismissButton = { TextButton(onClick = { confirmHoliday = false }) { Text("Cancel") } },
        )
    }
}

@Composable
private fun OverflowMenu(holidayMode: Boolean, onToggleHoliday: () -> Unit, onRefresh: () -> Unit) {
    var open by remember { mutableStateOf(false) }
    IconButton(onClick = { open = true }) { Icon(Icons.Filled.MoreVert, contentDescription = "More options") }
    DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
        DropdownMenuItem(text = { Text("Refresh") }, onClick = { open = false; onRefresh() })
        DropdownMenuItem(
            text = { Text(if (holidayMode) "Turn off holiday mode" else "Holiday mode…") },
            onClick = { open = false; onToggleHoliday() },
        )
    }
}

@Composable
private fun HolidayBanner(busy: Boolean, onResume: () -> Unit) {
    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer),
        modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
    ) {
        Row(Modifier.padding(start = 16.dp, end = 8.dp, top = 8.dp, bottom = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(
                "Holiday mode is on - no new episodes are being made.",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSecondaryContainer,
                modifier = Modifier.weight(1f),
            )
            if (busy) {
                CircularProgressIndicator(Modifier.size(20.dp).padding(2.dp), strokeWidth = 2.dp)
            } else {
                TextButton(onClick = onResume) { Text("Resume") }
            }
        }
    }
}

@Composable
private fun FilterRow(state: ReadingListUiState, onFilter: (Urgency?) -> Unit, onSort: (ReadingSort) -> Unit) {
    var sortMenu by remember { mutableStateOf(false) }
    Row(
        modifier = Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Box {
            AssistChip(onClick = { sortMenu = true }, label = { Text("${state.sort.label} ▾") })
            DropdownMenu(expanded = sortMenu, onDismissRequest = { sortMenu = false }) {
                ReadingSort.entries.forEach { sort ->
                    DropdownMenuItem(
                        text = { Text(sort.label) },
                        onClick = { sortMenu = false; onSort(sort) },
                        trailingIcon = if (sort == state.sort) ({ Text("✓") }) else null,
                    )
                }
            }
        }
        FilterChip(selected = state.filter == null, onClick = { onFilter(null) }, label = { Text("All ${state.items.size}") })
        for (urgency in Urgency.entries) {
            FilterChip(
                selected = state.filter == urgency,
                onClick = { onFilter(if (state.filter == urgency) null else urgency) },
                label = { Text("${urgency.label} ${state.count(urgency)}") },
            )
        }
    }
}

@Composable
private fun ItemRow(item: CurationItem, busy: Boolean, onClick: () -> Unit) {
    Column(
        modifier = Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            UrgencyBadge(item.urgencyLevel)
            if (item.hasFullText) {
                Icon(AppIcons.Article, contentDescription = "Full text available", tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(16.dp))
            } else if (item.urgencyLevel == Urgency.Tomorrow && !item.isArxiv) {
                Text("No full text - won't air", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.error)
            }
            Spacer(Modifier.weight(1f))
            item.rating?.let { rating ->
                Icon(Icons.Filled.Star, contentDescription = null, tint = MaterialTheme.colorScheme.secondary, modifier = Modifier.size(16.dp))
                Text(rating.toInt().toString(), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (busy) CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp)
        }
        Text(item.title, style = MaterialTheme.typography.titleSmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
        val meta = metaLine(authorLine(item.authors), item.venue, item.publishedAt).ifEmpty { hostOf(item.url) }
        if (meta.isNotEmpty()) {
            Text(meta, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        if (item.note.isNotBlank()) {
            Row {
                Spacer(Modifier.width(2.dp))
                Text(
                    "“${item.note}”",
                    style = MaterialTheme.typography.bodySmall,
                    fontStyle = FontStyle.Italic,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

internal fun hostOf(url: String): String = runCatching { URI(url).host?.removePrefix("www.") }.getOrNull().orEmpty()
