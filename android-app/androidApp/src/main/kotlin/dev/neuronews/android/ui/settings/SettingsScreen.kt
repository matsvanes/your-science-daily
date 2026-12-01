@file:OptIn(ExperimentalMaterial3Api::class)

package dev.neuronews.android.ui.settings

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import android.media.AudioAttributes
import android.media.MediaPlayer
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import dev.neuronews.android.downloads.EpisodeDownloads
import dev.neuronews.android.ui.AppIcons
import dev.neuronews.android.ui.common.ColdStartHint
import dev.neuronews.android.ui.common.formatEpisodeDate
import dev.neuronews.android.ui.common.rememberSlowFlag
import dev.neuronews.shared.model.EpisodeEstimate
import dev.neuronews.shared.model.LlmProvider
import dev.neuronews.shared.model.NarratorRole
import dev.neuronews.shared.model.VoiceOption
import java.time.LocalDate
import java.time.ZoneOffset

private const val NEW_TOKEN_URL = "https://github.com/settings/personal-access-tokens/new"

@Composable
fun SettingsScreen(
    state: SettingsUiState,
    viewModel: SettingsViewModel,
    onFirstSave: () -> Unit,
) {
    val uriHandler = LocalUriHandler.current
    LaunchedEffect(Unit) {
        viewModel.refreshFormat()
        viewModel.refreshKeys()
    }
    Scaffold(
        topBar = { TopAppBar(title = { Text("Settings") }) },
        contentWindowInsets = WindowInsets(0),
    ) { padding ->
        Column(
            modifier = Modifier
                .padding(padding)
                .fillMaxSize()
                .imePadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            if (state.isFirstRun) {
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.primaryContainer)) {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text("Welcome to Your Science Daily", style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.onPrimaryContainer)
                        Text(
                            "Connect the app to your dashboard to see and curate your reading list. " +
                                "Add a GitHub token as well to listen to episodes.",
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onPrimaryContainer,
                        )
                    }
                }
            }

            SectionTitle("Dashboard", "The same dashboard the web page and Firefox extension use.")
            OutlinedTextField(
                value = state.dashboardUrl,
                onValueChange = viewModel::onDashboardUrl,
                label = { Text("Dashboard URL") },
                singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                modifier = Modifier.fillMaxWidth(),
            )
            SecretField(
                value = state.dashboardPassword,
                onValueChange = viewModel::onDashboardPassword,
                label = "Dashboard password",
                supportingText = "NEURONEWS_DASHBOARD_PASSWORD on Render. Leave empty if none is set.",
            )
            TestRow(state.dashboardTest, onTest = viewModel::testDashboard, enabled = state.dashboardUrl.isNotBlank())

            HorizontalDivider(Modifier.padding(vertical = 6.dp))

            SectionTitle(
                "Episode audio",
                "Episodes are private files in your GitHub repo. A read-only access token lets the app play them. " +
                    "The newest ${EpisodeDownloads.MAX_DOWNLOADS} you haven't finished are downloaded automatically; " +
                    "one you've mostly heard is removed ${EpisodeDownloads.DONE_AFTER_DAYS} days after it came out.",
            )
            SecretField(
                value = state.githubToken,
                onValueChange = viewModel::onGithubToken,
                label = "GitHub token",
                supportingText = "Fine-grained token - Repository access: only ${state.githubRepo.ifBlank { "your repo" }}; " +
                    "Permissions: Contents → Read-only. GitHub makes these expire (at most a year).",
            )
            TextButton(onClick = { uriHandler.openUri(NEW_TOKEN_URL) }) {
                Icon(AppIcons.OpenInNew, contentDescription = null, modifier = Modifier.size(18.dp))
                Spacer(Modifier.size(8.dp))
                Text("Create a token on GitHub")
            }
            OutlinedTextField(
                value = state.githubRepo,
                onValueChange = viewModel::onGithubRepo,
                label = { Text("Repository") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            TestRow(state.githubTest, onTest = viewModel::testGithub, enabled = state.githubToken.isNotBlank())

            Spacer(Modifier.height(4.dp))
            Button(
                onClick = {
                    val firstRun = state.isFirstRun
                    viewModel.save()
                    if (firstRun && state.dashboardUrl.isNotBlank()) onFirstSave()
                },
                enabled = state.isDirty || state.isFirstRun,
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text(if (state.isDirty || state.isFirstRun) "Save" else "Saved")
            }
            Text(
                "Stored only on this phone - the password and token are encrypted with a key held in the Android Keystore.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            HorizontalDivider(Modifier.padding(vertical = 6.dp))
            EpisodeFormatSection(state, viewModel)
            HorizontalDivider(Modifier.padding(vertical = 6.dp))
            KeysSection(state, viewModel)
            Spacer(Modifier.height(16.dp))
            Text(
                "Your Science Daily ${appVersion()}",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(Modifier.height(24.dp))
        }
    }
}

@Composable
private fun appVersion(): String {
    val context = LocalContext.current
    return remember {
        runCatching {
            @Suppress("DEPRECATION")
            context.packageManager.getPackageInfo(context.packageName, 0).versionName
        }.getOrNull().orEmpty()
    }
}

@Composable
private fun EpisodeFormatSection(state: SettingsUiState, viewModel: SettingsViewModel) {
    SectionTitle(
        "Episode format",
        "Kept on the dashboard, so it applies wherever you change it. Takes effect from the next episode.",
    )
    val format = state.format
    val draft = state.formatDraft
    when {
        !state.saved.isDashboardConfigured -> Text(
            "Connect to your dashboard above to change it.",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        state.formatLoading && format == null -> {
            val slow = rememberSlowFlag(true)
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                Text(if (slow) ColdStartHint else "Loading…", style = MaterialTheme.typography.bodySmall)
            }
        }
        format == null || draft == null -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(
                state.formatError ?: "Couldn't load it.",
                color = MaterialTheme.colorScheme.error,
                style = MaterialTheme.typography.bodyMedium,
                modifier = Modifier.weight(1f),
            )
            OutlinedButton(onClick = viewModel::loadFormat) { Text("Retry") }
        }
        else -> {
            val enabled = !state.formatSaving
            Stepper("In-depth papers", draft.detailedPapers.toString(), enabled,
                onMinus = { viewModel.adjustFormat { it.copy(detailedPapers = it.detailedPapers - 1) } },
                onPlus = { viewModel.adjustFormat { it.copy(detailedPapers = it.detailedPapers + 1) } })
            Stepper("Quick mentions", draft.briefPapers.toString(), enabled,
                onMinus = { viewModel.adjustFormat { it.copy(briefPapers = it.briefPapers - 1) } },
                onPlus = { viewModel.adjustFormat { it.copy(briefPapers = it.briefPapers + 1) } })
            Stepper("Target length", "${draft.targetMinutes} min", enabled,
                onMinus = { viewModel.adjustFormat { it.copy(targetMinutes = it.targetMinutes - 5) } },
                onPlus = { viewModel.adjustFormat { it.copy(targetMinutes = it.targetMinutes + 5) } })
            if (format.limits.containsKey("preprint_percent")) {
                Stepper("Preprints, at most about", "${draft.preprintPercent}%", enabled,
                    onMinus = { viewModel.adjustFormat { it.copy(preprintPercent = it.preprintPercent - 10) } },
                    onPlus = { viewModel.adjustFormat { it.copy(preprintPercent = it.preprintPercent + 10) } })
            }
            val estimate = EpisodeEstimate.of(draft.detailedPapers, draft.briefPapers, draft.targetMinutes, format.speakingWpm)
            val overrun = if (estimate.estimatedMinutes > draft.targetMinutes) {
                " That many papers don't fit in ${draft.targetMinutes} minutes - expect about ${estimate.estimatedMinutes}."
            } else {
                ""
            }
            Text(
                "About ${estimate.minutesPerDetailedPaper} minutes per in-depth paper.$overrun " +
                    "Only papers with full text are included, so on a thin day an episode runs shorter. " +
                    "The preprint share is a soft limit: a clearly more relevant preprint still gets in, and preprints fill in when published papers run out.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (format.schedule != null) ScheduleControls(state, draft, enabled, viewModel)
            if (format.narratorRoles.isNotEmpty()) {
                Text("Narrators", style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 8.dp))
                val player = rememberSamplePlayer()
                format.narratorRoles.forEach { role ->
                    NarratorPicker(
                        role = role,
                        voices = format.voices,
                        selected = draft.narrators[role.id].orEmpty(),
                        enabled = enabled,
                        player = player,
                        sampleUrl = viewModel::voiceSampleUrl,
                        onSelect = { viewModel.setNarrator(role.id, it) },
                    )
                }
                Text(
                    "\"Rotate daily\" picks from British voices. Use ▶ to hear a voice before saving.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            state.formatError?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Button(onClick = viewModel::saveFormat, enabled = state.formatDirty && enabled) {
                    Text(if (state.formatDirty || state.formatSaving) "Save format" else "Saved")
                }
                if (state.formatSaving) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
            }
        }
    }
}

@Composable
private fun KeysSection(state: SettingsUiState, viewModel: SettingsViewModel) {
    val uriHandler = LocalUriHandler.current
    val keys = state.keys
    SectionTitle(
        "Keys and models",
        "The LLM, OpenAlex and voice keys the daily runs use. Saved as encrypted GitHub Actions secrets of " +
            "${keys?.repo?.ifBlank { null } ?: "your repository"} - they can't be read back, here or anywhere.",
    )
    when {
        !state.saved.isDashboardConfigured -> Text(
            "Connect to your dashboard above to change them.",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        keys == null && state.keysLoading -> CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
        keys == null -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(state.keysError ?: "Couldn't load them.", color = MaterialTheme.colorScheme.error, modifier = Modifier.weight(1f))
            OutlinedButton(onClick = viewModel::loadKeys) { Text("Retry") }
        }
        else -> {
            val enabled = keys.problem.isBlank() && !state.keysSaving
            if (keys.problem.isNotBlank()) {
                Text(keys.problem, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
                // After fixing the token on GitHub: no need to leave and come back.
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    OutlinedButton(onClick = viewModel::loadKeys, enabled = !state.keysLoading) { Text("Check again") }
                    if (state.keysLoading) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                }
            }
            val providerId = state.keysDraft["provider"] ?: keys.provider
            val provider = keys.providers.firstOrNull { it.id == providerId }
            keys.groups.forEach { group ->
                Text(group.label, style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 8.dp))
                if (group.id == "llm") {
                    ProviderPicker(keys.providers, provider, enabled, viewModel::chooseProvider)
                    provider?.let { p ->
                        Text(p.note, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Row {
                            TextButton(onClick = { uriHandler.openUri(p.keyUrl) }) { Text("Get a key") }
                            TextButton(onClick = { uriHandler.openUri(p.modelsUrl) }) { Text("Models") }
                        }
                    }
                }
                keys.settings.filter { it.group == group.id }.forEach { setting ->
                    // The API address only matters for "Other"; a listed provider sets it.
                    if (setting.name == "OPENAI_BASE_URL" && provider != null) return@forEach
                    val typed = state.keysDraft[setting.name]
                    if (setting.secret) {
                        val status = if (setting.isSet) "Set ${setting.updatedAt.take(10)} - leave empty to keep it. " else "Not set. "
                        SecretField(
                            value = typed.orEmpty(),
                            onValueChange = { viewModel.editKey(setting.name, it) },
                            label = setting.label,
                            supportingText = status + setting.help,
                        )
                    } else {
                        OutlinedTextField(
                            value = typed ?: setting.value,
                            onValueChange = { viewModel.editKey(setting.name, it) },
                            label = { Text(setting.label) },
                            singleLine = true,
                            enabled = enabled,
                            supportingText = { Text(setting.help) },
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }
            }
            state.keysError?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Button(onClick = viewModel::saveKeys, enabled = enabled && state.keysDraft.isNotEmpty()) {
                    Text(if (state.keysDraft.isNotEmpty() || state.keysSaving) "Save keys" else "Saved")
                }
                if (state.keysSaving) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
            }
            Text(
                "A new LLM key is tried on the model before it's saved.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun ProviderPicker(providers: List<LlmProvider>, selected: LlmProvider?, enabled: Boolean, onSelect: (LlmProvider?) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    ExposedDropdownMenuBox(expanded = expanded, onExpandedChange = { if (enabled) expanded = it }) {
        OutlinedTextField(
            value = selected?.label ?: "Other (OpenAI-compatible)",
            onValueChange = {},
            readOnly = true,
            enabled = enabled,
            label = { Text("Provider") },
            trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(expanded = expanded) },
            singleLine = true,
            modifier = Modifier.menuAnchor(MenuAnchorType.PrimaryNotEditable).fillMaxWidth(),
        )
        ExposedDropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
            providers.forEach { provider ->
                DropdownMenuItem(text = { Text(provider.label) }, onClick = { onSelect(provider); expanded = false })
            }
            DropdownMenuItem(text = { Text("Other (OpenAI-compatible)") }, onClick = { onSelect(null); expanded = false })
        }
    }
}

@Composable
private fun ScheduleControls(state: SettingsUiState, draft: FormatDraft, enabled: Boolean, viewModel: SettingsViewModel) {
    Text("How often", style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 8.dp))
    Stepper("An episode every", if (draft.everyDays == 1) "day" else "${draft.everyDays} days", enabled,
        onMinus = { viewModel.adjustFormat { it.copy(everyDays = it.everyDays - 1) } },
        onPlus = { viewModel.adjustFormat { it.copy(everyDays = it.everyDays + 1) } })
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text("Include weekends", style = MaterialTheme.typography.bodyLarge, modifier = Modifier.weight(1f))
        Switch(
            checked = draft.weekends,
            onCheckedChange = { checked -> viewModel.adjustFormat { it.copy(weekends = checked) } },
            enabled = enabled,
        )
    }
    val next = state.format?.nextEpisodeDate
    Text(
        when {
            !state.scheduleSaved -> "Counted from the last episode. Save to see when the next one is due."
            next != null -> "Counted from the last episode. Next one: ${nextEpisodeLabel(next)}."
            else -> "Counted from the last episode."
        },
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

/** "today", "tomorrow" or "Thu 29 Oct" - episodes come out early in the (UTC) morning. */
private fun nextEpisodeLabel(date: String, today: LocalDate = LocalDate.now(ZoneOffset.UTC)): String = when (date) {
    today.toString() -> "today"
    today.plusDays(1).toString() -> "tomorrow"
    else -> formatEpisodeDate(date, today)
}

@Composable
private fun NarratorPicker(
    role: NarratorRole,
    voices: List<VoiceOption>,
    selected: String,
    enabled: Boolean,
    player: SamplePlayer,
    sampleUrl: (String) -> String?,
    onSelect: (String) -> Unit,
) {
    var expanded by remember { mutableStateOf(false) }
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        ExposedDropdownMenuBox(
            expanded = expanded,
            onExpandedChange = { if (enabled) expanded = it },
            modifier = Modifier.weight(1f),
        ) {
            OutlinedTextField(
                value = voices.firstOrNull { it.id == selected }?.label ?: "Rotate daily",
                onValueChange = {},
                readOnly = true,
                enabled = enabled,
                label = { Text(role.label) },
                trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(expanded = expanded) },
                singleLine = true,
                modifier = Modifier.menuAnchor(MenuAnchorType.PrimaryNotEditable).fillMaxWidth(),
            )
            ExposedDropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
                DropdownMenuItem(text = { Text("Rotate daily") }, onClick = { onSelect(""); expanded = false })
                voices.forEach { voice ->
                    DropdownMenuItem(text = { Text(voice.label) }, onClick = { onSelect(voice.id); expanded = false })
                }
            }
        }
        val canPlay = voices.firstOrNull { it.id == selected }?.sample == true
        IconButton(onClick = { sampleUrl(selected)?.let { player.toggle(selected, it) } }, enabled = canPlay) {
            if (player.playing == selected && canPlay) {
                Icon(AppIcons.Pause, contentDescription = "Stop sample")
            } else {
                Icon(Icons.Filled.PlayArrow, contentDescription = "Play a sample of this voice")
            }
        }
    }
}

/** Plays one voice sample at a time, straight from the dashboard. */
class SamplePlayer {
    private var player: MediaPlayer? = null
    var playing by mutableStateOf<String?>(null)
        private set

    fun toggle(voice: String, url: String) {
        val wasPlaying = playing
        stop()
        if (wasPlaying == voice) return
        playing = voice
        player = MediaPlayer().apply {
            setAudioAttributes(
                AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build(),
            )
            setOnPreparedListener { it.start() }
            setOnCompletionListener { stop() }
            setOnErrorListener { _, _, _ -> stop(); true }
            runCatching { setDataSource(url); prepareAsync() }.onFailure { stop() }
        }
    }

    fun stop() {
        player?.release()
        player = null
        playing = null
    }
}

@Composable
private fun rememberSamplePlayer(): SamplePlayer {
    val player = remember { SamplePlayer() }
    DisposableEffect(player) { onDispose { player.stop() } }
    return player
}

@Composable
private fun Stepper(label: String, value: String, enabled: Boolean, onMinus: () -> Unit, onPlus: () -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.weight(1f))
        FilledTonalIconButton(onClick = onMinus, enabled = enabled) {
            Icon(AppIcons.Remove, contentDescription = "Decrease $label")
        }
        Text(
            value,
            style = MaterialTheme.typography.titleMedium,
            textAlign = TextAlign.Center,
            modifier = Modifier.widthIn(min = 64.dp),
        )
        FilledTonalIconButton(onClick = onPlus, enabled = enabled) {
            Icon(Icons.Filled.Add, contentDescription = "Increase $label")
        }
    }
}

@Composable
private fun SectionTitle(title: String, subtitle: String) {
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        Text(subtitle, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun SecretField(value: String, onValueChange: (String) -> Unit, label: String, supportingText: String) {
    var visible by rememberSaveable { mutableStateOf(false) }
    OutlinedTextField(
        value = value,
        onValueChange = onValueChange,
        label = { Text(label) },
        singleLine = true,
        visualTransformation = if (visible) VisualTransformation.None else PasswordVisualTransformation(),
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
        trailingIcon = {
            IconButton(onClick = { visible = !visible }) {
                Icon(if (visible) AppIcons.VisibilityOff else AppIcons.Visibility, contentDescription = if (visible) "Hide" else "Show")
            }
        },
        supportingText = { Text(supportingText) },
        modifier = Modifier.fillMaxWidth(),
    )
}

@Composable
private fun TestRow(result: TestResult, onTest: () -> Unit, enabled: Boolean) {
    val slow = rememberSlowFlag(result == TestResult.Running)
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        OutlinedButton(onClick = onTest, enabled = enabled && result != TestResult.Running) { Text("Test") }
        when (result) {
            TestResult.Idle -> Unit
            TestResult.Running -> {
                CircularProgressIndicator(modifier = Modifier.size(20.dp), strokeWidth = 2.dp)
                if (slow) Text(ColdStartHint, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            is TestResult.Ok -> Text("✓ ${result.message}", color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.bodyMedium)
            is TestResult.Failed -> Text("✗ ${result.message}", color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
        }
    }
}
