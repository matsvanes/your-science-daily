package dev.neuronews.shared.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// Field names mirror the Python dashboard's JSON exactly (web.py /
// curation.py) - keep them in sync when either side changes. Everything has
// a default so an older/newer server missing a field never breaks parsing.

@Serializable
data class CurationItem(
    val id: String,
    val title: String,
    val url: String,
    val urgency: String = Urgency.General.wireValue,
    val note: String = "",
    val source: String = "",
    @SerialName("paper_identifier") val paperIdentifier: String? = null,
    @SerialName("paper_title") val paperTitle: String? = null,
    @SerialName("added_at") val addedAt: String = "",
    val rating: Double? = null,
    @SerialName("abstract") val abstractText: String = "",
    val authors: List<String> = emptyList(),
    val venue: String? = null,
    @SerialName("published_at") val publishedAt: String? = null,
    val doi: String? = null,
    @SerialName("has_full_text") val hasFullText: Boolean = false,
    /** How well it matches your interests, as the dashboard ranks the reading list (higher first). */
    val relevance: Double = 0.0,
) {
    val urgencyLevel: Urgency get() = Urgency.fromWire(urgency)

    /** arXiv papers get their full text automatically when staged. */
    val isArxiv: Boolean get() = "arxiv.org/" in url.lowercase() || paperIdentifier?.contains("arxiv.org/") == true
}

@Serializable
data class ReadingList(
    val items: List<CurationItem> = emptyList(),
    @SerialName("holiday_mode") val holidayMode: Boolean = false,
)

@Serializable
data class Chapter(
    @SerialName("chapter_id") val chapterId: String = "",
    val index: Int = 0,
    val title: String = "",
    @SerialName("start_offset_seconds") val startOffsetSeconds: Int = 0,
    @SerialName("paper_identifier") val paperIdentifier: String? = null,
    @SerialName("paper_title") val paperTitle: String = "",
    @SerialName("paper_url") val paperUrl: String = "",
)

@Serializable
data class EpisodePaper(
    /** Server-computed feedback key - send back verbatim when rating. */
    @SerialName("paper_key") val paperKey: String,
    val title: String = "",
    val url: String = "",
    val authors: List<String> = emptyList(),
    val venue: String? = null,
    @SerialName("published_at") val publishedAt: String? = null,
    val rating: Double? = null,
)

@Serializable
data class Episode(
    /** YYYY-MM-DD - also the GitHub Release tag suffix (episode-<date>). */
    val date: String,
    val title: String = "",
    @SerialName("pub_date") val pubDate: String = "",
    val guid: String = "",
    val chapters: List<Chapter> = emptyList(),
    val papers: List<EpisodePaper> = emptyList(),
)

@Serializable
internal data class EpisodesResponse(val episodes: List<Episode> = emptyList())

@Serializable
data class PendingLookup(
    val match: Boolean = false,
    @SerialName("item_id") val itemId: String? = null,
    val title: String? = null,
    val urgency: String? = null,
    @SerialName("has_full_text") val hasFullText: Boolean = false,
)

/** A reading-list paper a captured full text belongs to, and how that was decided ("doi" | "title"). */
@Serializable
data class FullTextMatch(val item: CurationItem, val how: String = "")

/** /api/full-text/preview: a shared PDF or page text, read but not yet attached. */
@Serializable
data class FullTextPreview(
    val ok: Boolean = false,
    val error: String? = null,
    /** "pdf" | "text" */
    val kind: String = "",
    val pages: Int? = null,
    val chars: Int = 0,
    val doi: String? = null,
    val title: String? = null,
    val matches: List<FullTextMatch> = emptyList(),
    /** Condensed to the stored format - send back as-is to attach. */
    @SerialName("full_text") val fullText: String = "",
)

@Serializable
data class SettingLimit(val min: Int = 0, val max: Int = 0)

/** How many papers an episode covers and how long it runs (data/episode_settings.json). */
@Serializable
data class EpisodeSettings(
    @SerialName("detailed_papers") val detailedPapers: Int = 4,
    @SerialName("brief_papers") val briefPapers: Int = 6,
    @SerialName("target_minutes") val targetMinutes: Int = 30,
    /** At most about this share of an episode's papers are preprints (100 = no limit). */
    @SerialName("preprint_percent") val preprintPercent: Int = 100,
    /** Keyed by the field's wire name ("detailed_papers", ...). */
    val limits: Map<String, SettingLimit> = emptyMap(),
    @SerialName("speaking_wpm") val speakingWpm: Int = 130,
    @SerialName("minutes_per_detailed_paper") val minutesPerDetailedPaper: Double? = null,
    @SerialName("estimated_minutes") val estimatedMinutes: Int? = null,
    /** Voice id per role ("host", "voice_a", "voice_b"); a role left out rotates daily. */
    val narrators: Map<String, String> = emptyMap(),
    @SerialName("narrator_roles") val narratorRoles: List<NarratorRole> = emptyList(),
    val voices: List<VoiceOption> = emptyList(),
    /** Null from a dashboard that predates schedules. */
    val schedule: EpisodeSchedule? = null,
    /** e.g. "every 2 days, weekdays only" - for the saved schedule. */
    @SerialName("schedule_description") val scheduleDescription: String = "",
    /** YYYY-MM-DD (UTC, like the episodes) - when the next episode is due. */
    @SerialName("next_episode_date") val nextEpisodeDate: String? = null,
) {
    fun limit(field: String, fallback: SettingLimit): SettingLimit = limits[field] ?: fallback
}

/** How often episodes come out: every [everyDays] days, optionally weekdays only. */
@Serializable
data class EpisodeSchedule(
    @SerialName("every_days") val everyDays: Int = 1,
    val weekends: Boolean = true,
    val limits: SettingLimit = SettingLimit(1, 14),
)

@Serializable
data class NarratorRole(val id: String, val label: String = "")

@Serializable
data class VoiceOption(val id: String, val label: String = "", val sample: Boolean = false)

/**
 * The dashboard's reply to any write. `ok` = the change was applied on the
 * server; `synced` = it was also committed + pushed to GitHub. A change that
 * isn't synced only lives in the server's working copy (lost on a Render
 * restart, invisible to the GitHub Actions pipeline) - worth telling the user.
 */
@Serializable
data class MutationResponse(
    val ok: Boolean = false,
    val synced: Boolean = false,
    @SerialName("sync_detail") val syncDetail: String = "",
    val error: String? = null,
    val item: CurationItem? = null,
    @SerialName("holiday_mode") val holidayMode: Boolean? = null,
    @SerialName("paper_key") val paperKey: String? = null,
    val rating: Double? = null,
    val settings: EpisodeSettings? = null,
    /** Find full text: whether any was found (the reply is still ok=true when not). */
    val found: Boolean? = null,
    val message: String? = null,
    val profile: InterestProfile? = null,
    val keys: KeysStatus? = null,
)

/** The API keys and models the daily GitHub Actions runs use (/api/keys) - never the keys themselves. */
@Serializable
data class KeysStatus(
    /** "owner/name" of the repository whose Actions secrets these are. */
    val repo: String = "",
    /** Why keys can't be changed from here (no password, token lacks permission...), or "". */
    val problem: String = "",
    val providers: List<LlmProvider> = emptyList(),
    /** The provider id the saved API address belongs to, or "custom". */
    val provider: String = "",
    val groups: List<KeyGroup> = emptyList(),
    val settings: List<KeySetting> = emptyList(),
)

@Serializable
data class LlmProvider(
    val id: String = "",
    val label: String = "",
    @SerialName("base_url") val baseUrl: String = "",
    @SerialName("default_model") val defaultModel: String = "",
    @SerialName("key_url") val keyUrl: String = "",
    @SerialName("models_url") val modelsUrl: String = "",
    val note: String = "",
)

@Serializable
data class KeyGroup(val id: String = "", val label: String = "")

@Serializable
data class KeySetting(
    /** The secret's / variable's name, e.g. "OPENAI_API_KEY" - also the form field. */
    val name: String = "",
    val label: String = "",
    /** A key: write-only, [value] always empty. */
    val secret: Boolean = false,
    val group: String = "",
    val help: String = "",
    @SerialName("is_set") val isSet: Boolean = false,
    /** Secrets: when last changed (ISO). */
    @SerialName("updated_at") val updatedAt: String = "",
    /** Variables only. */
    val value: String = "",
)

/** Your research interest profile (data/interest_profile.json) - what paper selection looks for. */
@Serializable
data class InterestProfile(
    val description: String = "",
    @SerialName("default_description") val defaultDescription: String = "",
    val keywords: List<String> = emptyList(),
    val researchers: List<ProfileResearcher> = emptyList(),
    val journals: List<ProfileJournal> = emptyList(),
    val papers: List<ProfilePaper> = emptyList(),
    /** False while the defaults stand in (nothing saved yet). */
    val saved: Boolean = false,
    /** Whether the dashboard searches OpenAlex too (it has an OpenAlex key). */
    val openalex: Boolean = false,
    // Your field: what the keyword-based ranking knows besides your keywords.
    @SerialName("field_name") val fieldName: String = "",
    @SerialName("core_terms") val coreTerms: List<String> = emptyList(),
    @SerialName("broad_terms") val broadTerms: List<String> = emptyList(),
    @SerialName("off_topic_terms") val offTopicTerms: List<String> = emptyList(),
    @SerialName("caution_terms") val cautionTerms: List<String> = emptyList(),
    /** Told to the LLM that screens the shortlist. */
    @SerialName("screening_notes") val screeningNotes: String = "",
    /** OpenAlex field ids ("28") the preprint search keeps to; empty = all. */
    @SerialName("openalex_fields") val openalexFields: List<String> = emptyList(),
    /** Every OpenAlex field: id -> name. */
    @SerialName("openalex_field_names") val openalexFieldNames: Map<String, String> = emptyMap(),
) {
    /** The word list called [part] ("keywords", "core_terms", ...). */
    fun words(part: String): List<String> = when (part) {
        "keywords" -> keywords
        "core_terms" -> coreTerms
        "broad_terms" -> broadTerms
        "off_topic_terms" -> offTopicTerms
        "caution_terms" -> cautionTerms
        else -> emptyList()
    }

    /** Nothing about the field filled in yet. */
    val fieldEmpty: Boolean
        get() = fieldName.isBlank() && screeningNotes.isBlank() && openalexFields.isEmpty() &&
            coreTerms.isEmpty() && broadTerms.isEmpty() && offTopicTerms.isEmpty() && cautionTerms.isEmpty()
}

@Serializable
data class ProfileResearcher(
    val name: String = "",
    val affiliation: String = "",
    /** Bare ORCID iD; empty = matched by name + affiliation. */
    val orcid: String = "",
    val url: String = "",
    @SerialName("given_names") val givenNames: String = "",
    @SerialName("family_name") val familyName: String = "",
    /** OpenAlex author ID ("A5044106193"), when OpenAlex knows them. */
    @SerialName("openalex_id") val openalexId: String = "",
    /** What to send back to remove it. */
    val key: String = "",
)

@Serializable
data class ProfileJournal(
    val title: String = "",
    val issns: List<String> = emptyList(),
    val key: String = "",
)

@Serializable
data class ProfilePaper(
    val title: String = "",
    val doi: String = "",
    val url: String = "",
    /** "MED:30061566" - empty when Europe PMC doesn't have it. */
    @SerialName("europe_pmc_id") val europePmcId: String = "",
    val authors: String = "",
    val year: String = "",
    val venue: String = "",
    /** OpenAlex work ID ("W2950721622"). With neither ID, citations aren't tracked. */
    @SerialName("openalex_id") val openalexId: String = "",
    val key: String = "",
) {
    val citationsTracked: Boolean get() = europePmcId.isNotBlank() || openalexId.isNotBlank()
}

/** One search result for the profile's "add" boxes - exactly one of researcher/journal/paper is set. */
@Serializable
data class ProfileCandidate(
    val researcher: ProfileResearcher? = null,
    val journal: ProfileJournal? = null,
    val paper: ProfilePaper? = null,
    /** Researcher: where they've worked, per ORCID. */
    val institutions: List<String> = emptyList(),
    /** Researcher: papers in [countedIn]; journal: papers registered with Crossref. */
    @SerialName("paper_count") val paperCount: Int? = null,
    /** Researcher: "Europe PMC" or "OpenAlex". */
    @SerialName("counted_in") val countedIn: String = "Europe PMC",
    @SerialName("latest_paper") val latestPaper: String = "",
    val publisher: String = "",
    @SerialName("cited_by") val citedBy: Int? = null,
)

@Serializable
data class ProfileSearch(
    val kind: String = "",
    val candidates: List<ProfileCandidate> = emptyList(),
    /** What went wrong or what to try instead, when nothing useful turned up. */
    val note: String = "",
)
