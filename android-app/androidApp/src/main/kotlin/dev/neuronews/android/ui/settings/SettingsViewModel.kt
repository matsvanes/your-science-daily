package dev.neuronews.android.ui.settings

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dev.neuronews.android.AppContainer
import dev.neuronews.android.ui.common.unsyncedWarning
import dev.neuronews.shared.api.ApiResult
import dev.neuronews.shared.api.userMessage
import dev.neuronews.android.BuildConfig
import dev.neuronews.shared.model.EpisodeSettings
import dev.neuronews.shared.model.KeysStatus
import dev.neuronews.shared.model.LlmProvider
import dev.neuronews.shared.model.SettingLimit
import dev.neuronews.shared.settings.AppSettings
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

sealed interface TestResult {
    data object Idle : TestResult
    data object Running : TestResult
    data class Ok(val message: String) : TestResult
    data class Failed(val message: String) : TestResult
}

/** The episode format as it's being adjusted, before it's saved to the dashboard. */
data class FormatDraft(
    val detailedPapers: Int,
    val briefPapers: Int,
    val targetMinutes: Int,
    /** Voice per narrator role; a role left out rotates daily. */
    val narrators: Map<String, String> = emptyMap(),
    /** An episode every this many days. */
    val everyDays: Int = 1,
    val weekends: Boolean = true,
    val preprintPercent: Int = 100,
) {
    companion object {
        fun of(settings: EpisodeSettings) = FormatDraft(
            settings.detailedPapers,
            settings.briefPapers,
            settings.targetMinutes,
            settings.narrators.filterValues { it.isNotBlank() },
            everyDays = settings.schedule?.everyDays ?: 1,
            weekends = settings.schedule?.weekends ?: true,
            preprintPercent = settings.preprintPercent,
        )
    }
}

data class SettingsUiState(
    val dashboardUrl: String,
    val dashboardPassword: String,
    val githubToken: String,
    val githubRepo: String,
    val saved: AppSettings,
    val dashboardTest: TestResult = TestResult.Idle,
    val githubTest: TestResult = TestResult.Idle,
    /** The episode format as last loaded from / saved to the dashboard - null until loaded. */
    val format: EpisodeSettings? = null,
    val formatDraft: FormatDraft? = null,
    val formatLoading: Boolean = false,
    val formatSaving: Boolean = false,
    val formatError: String? = null,
    /** Keys & models: null until loaded. */
    val keys: KeysStatus? = null,
    val keysLoading: Boolean = false,
    val keysSaving: Boolean = false,
    val keysError: String? = null,
    /** What's typed, by setting name (and "provider") - only what changed is sent. */
    val keysDraft: Map<String, String> = emptyMap(),
) {
    val formatDirty: Boolean get() = format != null && formatDraft != null && formatDraft != FormatDraft.of(format)

    /** The draft's schedule is the saved one, so the dashboard's "next episode" date applies to it. */
    val scheduleSaved: Boolean
        get() = format != null && formatDraft != null && FormatDraft.of(format).let { it.everyDays == formatDraft.everyDays && it.weekends == formatDraft.weekends }

    val form: AppSettings get() = AppSettings(dashboardUrl, dashboardPassword, githubToken, githubRepo)

    val isDirty: Boolean
        get() = AppSettings.normalizeUrl(dashboardUrl) != saved.dashboardUrl ||
            dashboardPassword != saved.dashboardPassword ||
            githubToken.trim() != saved.githubToken ||
            githubRepo.trim().trim('/') != saved.githubRepo

    val isFirstRun: Boolean get() = !saved.isDashboardConfigured
}

class SettingsViewModel(private val container: AppContainer) : ViewModel() {
    private val _state = MutableStateFlow(initialState(container.settings.value))
    val state: StateFlow<SettingsUiState> = _state.asStateFlow()

    private val _messages = Channel<String>(Channel.BUFFERED)
    val messages = _messages.receiveAsFlow()

    fun onDashboardUrl(value: String) = _state.update { it.copy(dashboardUrl = value, dashboardTest = TestResult.Idle) }
    fun onDashboardPassword(value: String) = _state.update { it.copy(dashboardPassword = value, dashboardTest = TestResult.Idle) }
    fun onGithubToken(value: String) = _state.update { it.copy(githubToken = value, githubTest = TestResult.Idle) }
    fun onGithubRepo(value: String) = _state.update { it.copy(githubRepo = value, githubTest = TestResult.Idle) }

    fun testDashboard() {
        val form = _state.value.form
        _state.update { it.copy(dashboardTest = TestResult.Running) }
        viewModelScope.launch {
            val result = when (val response = container.dashboardFor(form).readingList()) {
                is ApiResult.Success -> TestResult.Ok("Connected - ${response.value.items.size} items in your reading list")
                is ApiResult.Failure -> TestResult.Failed(response.error.userMessage)
            }
            _state.update { it.copy(dashboardTest = result) }
        }
    }

    fun testGithub() {
        val form = _state.value.form
        _state.update { it.copy(githubTest = TestResult.Running) }
        viewModelScope.launch {
            val result = when (val response = container.githubFor(form).checkAccess()) {
                is ApiResult.Success -> TestResult.Ok("Token can read ${response.value}")
                is ApiResult.Failure -> TestResult.Failed(response.error.userMessage)
            }
            _state.update { it.copy(githubTest = result) }
        }
    }

    fun save() {
        val dashboardBefore = container.settings.value.dashboard
        container.saveSettings(_state.value.form)
        val saved = container.settings.value
        _state.update {
            it.copy(
                saved = saved,
                dashboardUrl = saved.dashboardUrl,
                githubToken = saved.githubToken,
                githubRepo = saved.githubRepo,
            )
        }
        _messages.trySend("Settings saved")
        if (saved.isDashboardConfigured && (saved.dashboard != dashboardBefore || _state.value.format == null)) loadFormat()
    }

    /** On opening Settings: picks up a change made on the web dashboard, without discarding an unsaved edit here. */
    fun refreshFormat() {
        val state = _state.value
        if (state.saved.isDashboardConfigured && !state.formatDirty && !state.formatSaving && !state.formatLoading) loadFormat()
    }

    fun loadFormat() {
        _state.update { it.copy(formatLoading = true, formatError = null) }
        viewModelScope.launch {
            when (val result = container.dashboard.episodeSettings()) {
                is ApiResult.Success -> _state.update {
                    it.copy(formatLoading = false, format = result.value, formatDraft = FormatDraft.of(result.value))
                }
                is ApiResult.Failure -> _state.update { it.copy(formatLoading = false, formatError = result.error.userMessage) }
            }
        }
    }

    fun adjustFormat(change: (FormatDraft) -> FormatDraft) = _state.update { state ->
        val format = state.format
        val draft = state.formatDraft
        if (format == null || draft == null) return@update state
        val next = change(draft)
        state.copy(
            formatDraft = next.copy(
                detailedPapers = next.detailedPapers.coerceIn(format.limit("detailed_papers", DETAILED_LIMIT)),
                briefPapers = next.briefPapers.coerceIn(format.limit("brief_papers", BRIEF_LIMIT)),
                targetMinutes = next.targetMinutes.coerceIn(format.limit("target_minutes", MINUTES_LIMIT)),
                everyDays = next.everyDays.coerceIn(format.schedule?.limits ?: EVERY_DAYS_LIMIT),
                preprintPercent = next.preprintPercent.coerceIn(format.limit("preprint_percent", PREPRINT_LIMIT)),
            ),
            formatError = null,
        )
    }

    /** [voice] "" = rotate daily. */
    fun setNarrator(role: String, voice: String) = adjustFormat { draft ->
        draft.copy(narrators = (draft.narrators + (role to voice)).filterValues { it.isNotBlank() })
    }

    fun voiceSampleUrl(voice: String): String? = container.dashboard.voiceSampleUrl(voice)

    fun saveFormat() {
        val draft = _state.value.formatDraft ?: return
        // Every role, so one cleared back to "rotate" is cleared on the dashboard too.
        val roles = _state.value.format?.narratorRoles.orEmpty().map { it.id }
        val narrators = roles.associateWith { draft.narrators[it].orEmpty() }
        _state.update { it.copy(formatSaving = true, formatError = null) }
        viewModelScope.launch {
            // Only to a dashboard that knows about schedules.
            val schedule = _state.value.format?.schedule
            val result = container.dashboard.saveEpisodeSettings(
                draft.detailedPapers,
                draft.briefPapers,
                draft.targetMinutes,
                narrators.ifEmpty { null },
                everyDays = draft.everyDays.takeIf { schedule != null },
                weekends = draft.weekends.takeIf { schedule != null },
                // Only to a dashboard that knows about it.
                preprintPercent = draft.preprintPercent.takeIf { _state.value.format?.limits?.containsKey("preprint_percent") == true },
            )
            when (result) {
                is ApiResult.Success -> {
                    val saved = result.value.settings ?: _state.value.format?.copy(
                        detailedPapers = draft.detailedPapers,
                        briefPapers = draft.briefPapers,
                        targetMinutes = draft.targetMinutes,
                        narrators = draft.narrators,
                    )
                    _state.update { it.copy(formatSaving = false, format = saved, formatDraft = saved?.let(FormatDraft::of)) }
                    _messages.trySend(unsyncedWarning(result.value) ?: "Episode format saved - it applies from the next episode")
                }
                is ApiResult.Failure -> _state.update { it.copy(formatSaving = false, formatError = "Not saved: ${result.error.userMessage}") }
            }
        }
    }

    /** On opening Settings: the keys' status may have changed elsewhere (a token
     *  fixed on GitHub, a key saved on the dashboard) - unless edits are in progress. */
    fun refreshKeys() {
        val state = _state.value
        if (state.keysDraft.isEmpty() && !state.keysSaving && !state.keysLoading) loadKeys()
    }

    fun loadKeys() {
        if (!_state.value.saved.isDashboardConfigured) return
        _state.update { it.copy(keysLoading = true, keysError = null) }
        viewModelScope.launch {
            when (val result = container.dashboard.keys()) {
                is ApiResult.Success -> _state.update { it.copy(keysLoading = false, keys = result.value, keysDraft = emptyMap()) }
                is ApiResult.Failure -> _state.update { it.copy(keysLoading = false, keysError = result.error.userMessage) }
            }
        }
    }

    fun editKey(name: String, value: String) = _state.update { it.copy(keysDraft = it.keysDraft + (name to value), keysError = null) }

    /** Switching provider also suggests its model. */
    fun chooseProvider(provider: LlmProvider?) = _state.update {
        it.copy(
            keysDraft = it.keysDraft + mapOf("provider" to (provider?.id ?: CUSTOM_PROVIDER), "OPENAI_MODEL" to (provider?.defaultModel ?: "")),
            keysError = null,
        )
    }

    fun saveKeys() {
        val draft = _state.value.keysDraft
        if (draft.isEmpty()) return
        _state.update { it.copy(keysSaving = true, keysError = null) }
        viewModelScope.launch {
            when (val result = container.dashboard.saveKeys(draft)) {
                is ApiResult.Success -> {
                    _state.update { it.copy(keysSaving = false, keys = result.value.keys ?: it.keys, keysDraft = emptyMap()) }
                    _messages.trySend(result.value.message ?: "Saved")
                }
                is ApiResult.Failure -> _state.update { it.copy(keysSaving = false, keysError = result.error.userMessage) }
            }
        }
    }

    private fun Int.coerceIn(limit: SettingLimit) = coerceIn(limit.min, limit.max)

    private companion object {
        // Used only if an older dashboard doesn't send its limits.
        val DETAILED_LIMIT = SettingLimit(1, 8)
        val BRIEF_LIMIT = SettingLimit(0, 10)
        val MINUTES_LIMIT = SettingLimit(5, 60)
        val EVERY_DAYS_LIMIT = SettingLimit(1, 14)
        val PREPRINT_LIMIT = SettingLimit(0, 100)
        const val CUSTOM_PROVIDER = "custom"

        fun initialState(saved: AppSettings) = SettingsUiState(
            // Pre-fill the build's dashboard (local.properties) on first run - still needs a Save.
            dashboardUrl = saved.dashboardUrl.ifBlank { BuildConfig.SUGGESTED_DASHBOARD_URL },
            dashboardPassword = saved.dashboardPassword,
            githubToken = saved.githubToken,
            githubRepo = saved.githubRepo,
            saved = saved,
        )
    }
}
