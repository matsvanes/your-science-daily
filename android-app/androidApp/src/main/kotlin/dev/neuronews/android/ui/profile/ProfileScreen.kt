@file:OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)

package dev.neuronews.android.ui.profile

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.InputChipDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.neuronews.android.ui.common.LoadingPane
import dev.neuronews.android.ui.common.MessagePane
import dev.neuronews.shared.model.InterestProfile
import dev.neuronews.shared.model.ProfileCandidate

@Composable
fun ProfileScreen(state: ProfileUiState, viewModel: ProfileViewModel, onOpenSettings: () -> Unit) {
    Scaffold(
        topBar = { TopAppBar(title = { Text("Research profile") }) },
        contentWindowInsets = WindowInsets(0),
    ) { padding ->
        val modifier = Modifier.padding(padding)
        val profile = state.profile
        when {
            !state.configured -> MessagePane(
                title = "Not connected yet",
                message = "Your profile lives on the dashboard - add its URL and password in Settings.",
                primaryAction = "Open settings" to onOpenSettings,
                modifier = modifier,
            )
            profile == null && state.error != null -> MessagePane(
                title = "Couldn't load your profile",
                message = state.error,
                primaryAction = "Try again" to { viewModel.load() },
                modifier = modifier,
            )
            profile == null -> LoadingPane(modifier = modifier)
            else -> Column(modifier.fillMaxSize()) {
                if (state.saving || state.loading) LinearProgressIndicator(Modifier.fillMaxWidth())
                ProfileContent(profile, enabled = !state.saving, viewModel = viewModel)
            }
        }
    }
    state.find?.let { FindSheet(it, saving = state.saving, viewModel = viewModel) }
}

@Composable
private fun ProfileContent(profile: InterestProfile, enabled: Boolean, viewModel: ProfileViewModel) {
    val uriHandler = LocalUriHandler.current
    LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp)) {
        item {
            Text(
                "What Your Science Daily looks for when it picks papers. Changes apply from the next paper selection." +
                    if (profile.saved) "" else " Not saved yet: these are the defaults.",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        item { Section("In your own words", "What the paper screener is told about your research.") }
        item { DescriptionEditor(profile.description, enabled, viewModel::saveDescription) }

        item { Section("Keywords", "What the arXiv${if (profile.openalex) ", OpenAlex" else ""} and Europe PMC searches look for.") }
        item {
            WordListEditor(profile.keywords, "New keyword", enabled, onAdd = viewModel::addKeyword, onRemove = viewModel::removeKeyword)
        }

        item { Section("Researchers", "Their new papers are fetched and ranked up.") }
        items(profile.researchers, key = { "r-" + it.key }) { researcher ->
            EntryRow(
                title = researcher.name,
                detail = listOf(researcher.affiliation, researcherId(researcher.orcid, researcher.openalexId, "matched by name"))
                    .filter { it.isNotBlank() }.joinToString(" · "),
                enabled = enabled,
                onOpen = researcher.url.takeIf { it.isNotBlank() }?.let { url -> { uriHandler.openUri(url) } },
                onRemove = { viewModel.remove("researchers", researcher.key) },
            )
        }
        item { AddButton("Add a researcher", enabled) { viewModel.openFind("researcher") } }

        item { Section("Journals", "Their new papers matching your keywords are fetched and ranked up.") }
        items(profile.journals, key = { "j-" + it.key }) { journal ->
            EntryRow(
                title = journal.title,
                detail = if (journal.issns.isEmpty()) "" else "ISSN " + journal.issns.joinToString(", "),
                enabled = enabled,
                onOpen = null,
                onRemove = { viewModel.remove("journals", journal.key) },
            )
        }
        item { AddButton("Add a journal", enabled) { viewModel.openFind("journal") } }

        item { Section("Key papers", "Newer papers citing them are fetched and ranked up; the screener sees their titles.") }
        items(profile.papers, key = { "p-" + it.key }) { paper ->
            EntryRow(
                title = paper.title,
                detail = (listOf(paper.authors, paper.venue, paper.year).filter { it.isNotBlank() }.joinToString(" · ") +
                    if (!paper.citationsTracked) " · citations not tracked" else ""),
                enabled = enabled,
                onOpen = paper.url.takeIf { it.isNotBlank() }?.let { url -> { uriHandler.openUri(url) } },
                onRemove = { viewModel.remove("papers", paper.key) },
            )
        }
        item { AddButton("Add a key paper", enabled) { viewModel.openFind("paper") } }

        item {
            Section(
                "Your field",
                "What the first, keyword-based ranking knows about your field besides your keywords, before the LLM " +
                    "screens the shortlist. Set once; rarely needs changing.",
            )
        }
        if (profile.fieldEmpty) {
            item {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        "Nothing here yet. To see what goes in, fill in the example Your Science Daily was built with (MEG/EEG " +
                            "neuroscience) - it only fills what's empty, and you can change all of it.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    OutlinedButton(onClick = viewModel::fillExample, enabled = enabled) { Text("Fill in the neuroscience example") }
                }
            }
        }
        item { FieldEditor(profile, enabled, viewModel::saveField) }
        FIELD_LISTS.forEach { list ->
            item(key = "field-" + list.part) {
                Section(list.title, list.help)
                WordListEditor(
                    profile.words(list.part), list.example, enabled,
                    onAdd = { viewModel.addWord(list.part, it) },
                    onRemove = { viewModel.removeWord(list.part, it) },
                )
            }
        }
        item { Spacer(Modifier.height(24.dp)) }
    }
}

@Composable
private fun Section(title: String, subtitle: String) {
    Column(Modifier.padding(top = 24.dp, bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun DescriptionEditor(saved: String, enabled: Boolean, onSave: (String) -> Unit) {
    var text by rememberSaveable(saved) { mutableStateOf(saved) }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedTextField(value = text, onValueChange = { text = it }, minLines = 3, modifier = Modifier.fillMaxWidth(), enabled = enabled)
        Button(onClick = { onSave(text) }, enabled = enabled && text.trim() != saved.trim()) { Text("Save") }
    }
}

private class FieldList(val part: String, val title: String, val help: String, val example: String)

// As on the dashboard's profile page (profile_web.FIELD_LISTS).
private val FIELD_LISTS = listOf(
    FieldList(
        "core_terms", "Core terms",
        "Words that mark a paper as squarely in your area - methods, techniques, topics. Each one in a title or abstract " +
            "ranks a paper up; a paper with none of these and none of your keywords is ranked well down. Your keywords count too.",
        "e.g. magnetoencephalography",
    ),
    FieldList(
        "broad_terms", "Broader field words",
        "Your field's general words: a small lift on their own, and never learned as a dislike from your ratings.",
        "e.g. brain",
    ),
    FieldList("off_topic_terms", "Off-topic words", "A paper mentioning one is ranked well down - other fields that share your vocabulary.", "e.g. oncology"),
    FieldList(
        "caution_terms", "Usually less relevant",
        "A small step down, unless the paper also has a core term - topics next to yours you rarely want.",
        "e.g. dementia",
    ),
)

/** Field name, notes for the screener and OpenAlex fields - saved together, like on the dashboard. */
@Composable
private fun FieldEditor(profile: InterestProfile, enabled: Boolean, onSave: (String, String, List<String>) -> Unit) {
    var name by rememberSaveable(profile.fieldName) { mutableStateOf(profile.fieldName) }
    var notes by rememberSaveable(profile.screeningNotes) { mutableStateOf(profile.screeningNotes) }
    var fields by remember(profile.openalexFields) { mutableStateOf(profile.openalexFields) }
    val changed = name.trim() != profile.fieldName || notes.trim() != profile.screeningNotes.trim() || fields.toSet() != profile.openalexFields.toSet()
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedTextField(
            value = name, onValueChange = { name = it }, label = { Text("Field, in a word or two") },
            placeholder = { Text("e.g. neuroscience") }, singleLine = true, enabled = enabled, modifier = Modifier.fillMaxWidth(),
            supportingText = { Text("The podcast's description, and the search when you have no keywords.") },
        )
        OutlinedTextField(
            value = notes, onValueChange = { notes = it }, label = { Text("Notes for the screener") }, minLines = 3,
            enabled = enabled, modifier = Modifier.fillMaxWidth(),
            supportingText = {
                Text("Told to the LLM that screens the shortlist: words the search finds in the wrong sense, or kinds of papers to score low. One per line.")
            },
        )
        Text("OpenAlex fields", style = MaterialTheme.typography.titleSmall)
        Text(
            "OpenAlex's preprint search keeps to these. None picked: every field (more off-topic preprints for the ranking to drop).",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            profile.openalexFieldNames.entries.sortedBy { it.value }.forEach { (id, label) ->
                FilterChip(
                    selected = id in fields,
                    onClick = { fields = if (id in fields) fields - id else fields + id },
                    label = { Text(label) },
                    enabled = enabled,
                )
            }
        }
        Button(onClick = { onSave(name.trim(), notes.trim(), fields) }, enabled = enabled && changed) { Text("Save field") }
    }
}

/** Chips with a remove button, and a box to add more (commas add several). */
@Composable
private fun WordListEditor(words: List<String>, placeholder: String, enabled: Boolean, onAdd: (String) -> Unit, onRemove: (String) -> Unit) {
    var newWord by rememberSaveable { mutableStateOf("") }
    val add = {
        onAdd(newWord)
        newWord = ""
    }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            words.forEach { word ->
                InputChip(
                    selected = false,
                    onClick = {},
                    label = { Text(word) },
                    enabled = enabled,
                    trailingIcon = {
                        Icon(
                            Icons.Filled.Close,
                            contentDescription = "Remove $word",
                            modifier = Modifier.size(InputChipDefaults.IconSize).clickable(enabled = enabled) { onRemove(word) },
                        )
                    },
                )
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(
                value = newWord,
                onValueChange = { newWord = it },
                placeholder = { Text(placeholder) },
                singleLine = true,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = { if (newWord.isNotBlank()) add() }),
                modifier = Modifier.weight(1f),
                enabled = enabled,
            )
            FilledTonalButton(onClick = add, enabled = enabled && newWord.isNotBlank()) { Text("Add") }
        }
    }
}

@Composable
private fun EntryRow(title: String, detail: String, enabled: Boolean, onOpen: (() -> Unit)?, onRemove: () -> Unit) {
    Column {
        Row(
            Modifier.fillMaxWidth().then(if (onOpen != null) Modifier.clickable(onClick = onOpen) else Modifier).padding(vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(title, style = MaterialTheme.typography.bodyLarge, maxLines = 2, overflow = TextOverflow.Ellipsis)
                if (detail.isNotBlank()) {
                    Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            IconButton(onClick = onRemove, enabled = enabled) { Icon(Icons.Filled.Close, contentDescription = "Remove $title") }
        }
        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
    }
}

@Composable
private fun AddButton(label: String, enabled: Boolean, onClick: () -> Unit) {
    OutlinedButton(onClick = onClick, enabled = enabled, modifier = Modifier.padding(top = 8.dp)) {
        Icon(Icons.Filled.Add, contentDescription = null, modifier = Modifier.size(18.dp))
        Spacer(Modifier.size(8.dp))
        Text(label)
    }
}

@Composable
private fun FindSheet(find: ProfileFind, saving: Boolean, viewModel: ProfileViewModel) {
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val (title, label) = when (find.kind) {
        "researcher" -> "Add a researcher" to "Name, ORCID iD, or Google Scholar / university page link"
        "journal" -> "Add a journal" to "Journal name"
        else -> "Add a key paper" to "DOI, link, or title"
    }
    ModalBottomSheet(onDismissRequest = viewModel::closeFind, sheetState = sheetState) {
        LazyColumn(
            Modifier.fillMaxWidth().navigationBarsPadding(),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(start = 16.dp, end = 16.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            item { Text(title, style = MaterialTheme.typography.titleLarge) }
            item {
                OutlinedTextField(
                    value = find.query,
                    onValueChange = { viewModel.updateFind(query = it) },
                    label = { Text(label) },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(imeAction = if (find.kind == "researcher") ImeAction.Next else ImeAction.Search),
                    keyboardActions = KeyboardActions(onSearch = { viewModel.search() }),
                    modifier = Modifier.fillMaxWidth(),
                )
            }
            if (find.kind == "researcher") {
                item {
                    OutlinedTextField(
                        value = find.affiliation,
                        onValueChange = { viewModel.updateFind(affiliation = it) },
                        label = { Text("University (optional - tells namesakes apart)") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                        keyboardActions = KeyboardActions(onSearch = { viewModel.search() }),
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
            item {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Button(onClick = viewModel::search, enabled = find.query.isNotBlank() && !find.searching) { Text("Search") }
                    if (find.searching) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                }
            }
            find.note?.let { note ->
                item { Text(note, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            }
            if (find.searched && find.candidates.isEmpty() && find.note == null) {
                item { Text("Nothing found.", style = MaterialTheme.typography.bodyMedium) }
            }
            items(find.candidates) { candidate -> CandidateRow(candidate, enabled = !saving) { viewModel.add(candidate) } }
        }
    }
}

@Composable
private fun CandidateRow(candidate: ProfileCandidate, enabled: Boolean, onAdd: () -> Unit) {
    val (title, details) = describe(candidate)
    Column {
        Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(title, style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.Medium)
                details.forEach { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            }
            TextButton(onClick = onAdd, enabled = enabled) { Text("Add") }
        }
        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
    }
}

private fun researcherId(orcid: String, openalexId: String, otherwise: String): String = when {
    orcid.isNotBlank() -> "ORCID $orcid"
    openalexId.isNotBlank() -> "OpenAlex author"
    else -> otherwise
}

/** Title and detail lines - enough to tell namesakes and similar journals apart. */
private fun describe(candidate: ProfileCandidate): Pair<String, List<String>> {
    candidate.researcher?.let { r ->
        val where = candidate.institutions.takeLast(3).joinToString(", ").ifBlank { r.affiliation }
        val papers = candidate.paperCount?.let { count ->
            "$count papers in ${candidate.countedIn}" + if (candidate.latestPaper.isNotBlank()) ", latest: ${candidate.latestPaper}" else ""
        }
        val id = researcherId(r.orcid, r.openalexId, "No ORCID iD - matched by name and affiliation")
        return r.name to listOfNotNull(where.ifBlank { null }, id, papers)
    }
    candidate.journal?.let { j ->
        return j.title to listOfNotNull(candidate.publisher.ifBlank { null }, j.issns.takeIf { it.isNotEmpty() }?.let { "ISSN " + it.joinToString(", ") })
    }
    val p = candidate.paper!!
    val meta = listOf(p.authors, p.venue, p.year).filter { it.isNotBlank() }.joinToString(" · ")
    return p.title to listOfNotNull(meta.ifBlank { null }, candidate.citedBy?.takeIf { it > 0 }?.let { "Cited $it times" })
}
