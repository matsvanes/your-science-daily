package dev.neuronews.shared.api

import dev.neuronews.shared.model.Episode
import dev.neuronews.shared.model.EpisodeSettings
import dev.neuronews.shared.model.EpisodesResponse
import dev.neuronews.shared.model.FullTextPreview
import dev.neuronews.shared.model.InterestProfile
import dev.neuronews.shared.model.KeysStatus
import dev.neuronews.shared.model.MutationResponse
import dev.neuronews.shared.model.PendingLookup
import dev.neuronews.shared.model.ProfileJournal
import dev.neuronews.shared.model.ProfilePaper
import dev.neuronews.shared.model.ProfileResearcher
import dev.neuronews.shared.model.ProfileSearch
import dev.neuronews.shared.model.ReadingList
import dev.neuronews.shared.model.Urgency
import io.ktor.client.HttpClient
import io.ktor.client.call.NoTransformationFoundException
import io.ktor.client.call.body
import io.ktor.client.network.sockets.ConnectTimeoutException
import io.ktor.client.network.sockets.SocketTimeoutException
import io.ktor.client.plugins.HttpRequestTimeoutException
import io.ktor.client.plugins.timeout
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.forms.FormDataContent
import io.ktor.client.request.forms.submitForm
import io.ktor.client.request.get
import io.ktor.client.request.parameter
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.HttpStatusCode
import io.ktor.http.Parameters
import io.ktor.http.content.ByteArrayContent
import io.ktor.http.encodeURLParameter
import io.ktor.http.isSuccess
import io.ktor.serialization.JsonConvertException
import kotlinx.serialization.SerializationException
import kotlin.coroutines.cancellation.CancellationException

data class DashboardConnection(val baseUrl: String, val password: String)

/**
 * Typed client for the Your Science Daily dashboard (src/neuronews/web.py). Auth is the
 * `?auth=` query param rather than Basic auth: it's what makes the server's
 * write endpoints answer with JSON instead of an HTML-form redirect. Writes
 * are form-encoded, matching the server's parse_qs-based _read_form.
 */
class DashboardApi(
    private val client: HttpClient,
    private val connection: () -> DashboardConnection,
) {
    suspend fun readingList(): ApiResult<ReadingList> = get("api/reading-list")

    suspend fun episodes(limit: Int? = null): ApiResult<List<Episode>> =
        get<EpisodesResponse>("api/episodes", buildMap { if (limit != null) put("limit", limit.toString()) })
            .map { it.episodes }

    /** Fast (no git pull server-side) - is this URL already in the reading list? */
    suspend fun pendingLookup(url: String): ApiResult<PendingLookup> = get("api/pending-lookup", mapOf("url" to url))

    suspend fun addItem(
        url: String,
        urgency: Urgency,
        note: String = "",
        titleHint: String = "",
        source: String = "android-app",
        /** Already in the stored format - e.g. [FullTextPreview.fullText]. */
        fullText: String = "",
    ): ApiResult<MutationResponse> = post(
        "curation/add",
        buildMap {
            put("url", url)
            put("urgency", urgency.wireValue)
            put("note", note)
            put("title_hint", titleHint)
            put("source", source)
            if (fullText.isNotBlank()) put("full_text", fullText)
        },
    )

    /**
     * Reads a paper's PDF and says which reading-list papers it belongs to.
     * Changes nothing server-side - attach with [attachFullText].
     */
    suspend fun previewFullTextFromPdf(pdf: ByteArray): ApiResult<FullTextPreview> =
        previewFullText { setBody(ByteArrayContent(pdf, ContentType.Application.Pdf)) }

    /** Same, for an article's text shared as a selection ("Select all" → Share). */
    suspend fun previewFullTextFromText(text: String): ApiResult<FullTextPreview> =
        previewFullText { setBody(FormDataContent(Parameters.build { append("text", text) })) }

    suspend fun attachFullText(itemId: String, fullText: String): ApiResult<MutationResponse> =
        post("curation/attach-full-text", mapOf("item_id" to itemId, "full_text" to fullText))

    private suspend fun previewFullText(body: HttpRequestBuilder.() -> Unit): ApiResult<FullTextPreview> {
        val conn = connection()
        if (conn.baseUrl.isBlank()) return ApiResult.Failure(ApiError.NotConfigured)
        val result = execute<FullTextPreview> {
            client.post("${conn.baseUrl}/api/full-text/preview") {
                authorize(conn)
                // A large PDF upload on mobile data, read on Render's small CPU.
                timeout {
                    requestTimeoutMillis = 150_000
                    socketTimeoutMillis = 150_000
                }
                body()
            }
        }
        if (result is ApiResult.Success && !result.value.ok) {
            return ApiResult.Failure(ApiError.Rejected(result.value.error ?: "The dashboard couldn't read that."))
        }
        return result
    }

    /** Only the non-null fields are changed; the server keeps the rest as-is. */
    suspend fun updateItem(
        itemId: String,
        urgency: Urgency? = null,
        note: String? = null,
        rating: Int? = null,
    ): ApiResult<MutationResponse> = post(
        "curation/update",
        buildMap {
            put("item_id", itemId)
            if (urgency != null) put("urgency", urgency.wireValue)
            if (note != null) put("note", note)
            if (rating != null) put("rating", rating.toString())
        },
    )

    suspend fun removeItem(itemId: String): ApiResult<MutationResponse> =
        post("curation/remove", mapOf("item_id" to itemId))

    suspend fun setHolidayMode(enabled: Boolean): ApiResult<MutationResponse> =
        post("holiday-mode/toggle", mapOf("enabled" to enabled.toString()))

    /** Tries the automatic route (arXiv, open-access PubMed Central) for one item now. */
    suspend fun findFullText(itemId: String): ApiResult<MutationResponse> =
        post("curation/fetch-full-text", mapOf("item_id" to itemId))

    suspend fun episodeSettings(): ApiResult<EpisodeSettings> = get("api/episode-settings")

    /**
     * The reply's `settings` holds what was saved (out-of-range values are
     * pulled into range). [narrators]: voice per role, "" to rotate daily;
     * null leaves the narrators as they are.
     */
    suspend fun saveEpisodeSettings(
        detailedPapers: Int,
        briefPapers: Int,
        targetMinutes: Int,
        narrators: Map<String, String>? = null,
        everyDays: Int? = null,
        weekends: Boolean? = null,
        preprintPercent: Int? = null,
    ): ApiResult<MutationResponse> = post(
        "episode-settings",
        buildMap {
            put("detailed_papers", detailedPapers.toString())
            put("brief_papers", briefPapers.toString())
            put("target_minutes", targetMinutes.toString())
            narrators?.forEach { (role, voice) -> put("narrator_$role", voice) }
            if (everyDays != null) put("every_days", everyDays.toString())
            if (weekends != null) put("weekends", weekends.toString())
            if (preprintPercent != null) put("preprint_percent", preprintPercent.toString())
        },
    )

    suspend fun keys(): ApiResult<KeysStatus> = get("api/keys")

    /**
     * [values]: setting name -> value, plus "provider". An empty key keeps the
     * saved one. A new LLM key is tried before it's saved; the reply's `keys`
     * is the status afterwards.
     */
    suspend fun saveKeys(values: Map<String, String>): ApiResult<MutationResponse> = post("keys", values)

    suspend fun interestProfile(): ApiResult<InterestProfile> = get("api/profile")

    /** [kind]: "researcher" | "journal" | "paper". Looks things up; saves nothing. */
    suspend fun findForProfile(kind: String, query: String, affiliation: String = ""): ApiResult<ProfileSearch> =
        get("api/profile/find", mapOf("kind" to kind, "q" to query, "affiliation" to affiliation))

    suspend fun saveProfileDescription(description: String): ApiResult<MutationResponse> =
        post("profile/description", mapOf("description" to description))

    suspend fun addProfileKeyword(keyword: String): ApiResult<MutationResponse> = addProfileWord("keywords", keyword)

    suspend fun removeProfileKeyword(keyword: String): ApiResult<MutationResponse> = removeProfileWord("keywords", keyword)

    /** [part]: "keywords" | "core_terms" | "broad_terms" | "off_topic_terms" | "caution_terms". */
    suspend fun addProfileWord(part: String, word: String): ApiResult<MutationResponse> = post("profile/$part/add", mapOf("keyword" to word))

    suspend fun removeProfileWord(part: String, word: String): ApiResult<MutationResponse> = post("profile/$part/remove", mapOf("keyword" to word))

    /** The field's name, the screener's notes and the OpenAlex fields (ids) - saved together. */
    suspend fun saveProfileField(fieldName: String, screeningNotes: String, openalexFields: List<String>): ApiResult<MutationResponse> = post(
        "profile/field",
        mapOf("field_name" to fieldName, "screening_notes" to screeningNotes, "openalex_fields" to openalexFields.joinToString(",")),
    )

    /** Fills the empty field settings from the neuroscience example. */
    suspend fun fillProfileExample(): ApiResult<MutationResponse> = post("profile/example", emptyMap())

    suspend fun addProfileResearcher(researcher: ProfileResearcher): ApiResult<MutationResponse> = post(
        "profile/researchers/add",
        mapOf(
            "name" to researcher.name, "affiliation" to researcher.affiliation, "orcid" to researcher.orcid, "url" to researcher.url,
            "given_names" to researcher.givenNames, "family_name" to researcher.familyName, "openalex_id" to researcher.openalexId,
        ),
    )

    suspend fun addProfileJournal(journal: ProfileJournal): ApiResult<MutationResponse> =
        post("profile/journals/add", mapOf("title" to journal.title, "issns" to journal.issns.joinToString(",")))

    suspend fun addProfilePaper(paper: ProfilePaper): ApiResult<MutationResponse> = post(
        "profile/papers/add",
        mapOf(
            "title" to paper.title, "doi" to paper.doi, "url" to paper.url, "europe_pmc_id" to paper.europePmcId,
            "authors" to paper.authors, "year" to paper.year, "venue" to paper.venue, "openalex_id" to paper.openalexId,
        ),
    )

    /** [part]: "researchers" | "journals" | "papers"; [key] as the profile sent it. */
    suspend fun removeFromProfile(part: String, key: String): ApiResult<MutationResponse> = post("profile/$part/remove", mapOf("key" to key))

    /** A short sample of a narrator voice, playable as-is (auth in the URL). */
    fun voiceSampleUrl(voice: String): String? {
        val conn = connection()
        if (conn.baseUrl.isBlank()) return null
        val auth = if (conn.password.isEmpty()) "" else "?auth=" + conn.password.encodeURLParameter()
        return "${conn.baseUrl}/voice-samples/$voice.mp3$auth"
    }

    /** Rates a paper that aired - feeds ranking via data/feedback.json. */
    suspend fun ratePaper(date: String, paperKey: String, rating: Int): ApiResult<MutationResponse> =
        post("rate", mapOf("date" to date, "paper_key" to paperKey, "rating" to rating.toString()))

    private suspend inline fun <reified T> get(path: String, query: Map<String, String> = emptyMap()): ApiResult<T> {
        val conn = connection()
        if (conn.baseUrl.isBlank()) return ApiResult.Failure(ApiError.NotConfigured)
        return execute {
            client.get("${conn.baseUrl}/$path") {
                query.forEach { (key, value) -> parameter(key, value) }
                authorize(conn)
            }
        }
    }

    private suspend fun post(path: String, form: Map<String, String>): ApiResult<MutationResponse> {
        val conn = connection()
        if (conn.baseUrl.isBlank()) return ApiResult.Failure(ApiError.NotConfigured)
        val result = execute<MutationResponse> {
            client.submitForm(
                url = "${conn.baseUrl}/$path",
                formParameters = Parameters.build { form.forEach { (key, value) -> append(key, value) } },
            ) { authorize(conn) }
        }
        if (result is ApiResult.Success && !result.value.ok) {
            return ApiResult.Failure(
                ApiError.Rejected(
                    result.value.error
                        ?: "The dashboard couldn't apply that change - the item may have been changed or removed elsewhere. Refresh and try again.",
                ),
            )
        }
        return result
    }

    private fun HttpRequestBuilder.authorize(conn: DashboardConnection) {
        // Always sent, even blank: it's also what tells the server to answer with JSON.
        parameter("auth", conn.password)
        // A Render free-tier instance sleeps after 15 idle minutes and takes
        // up to a minute to wake, and reads also run a `git pull` first.
        timeout {
            requestTimeoutMillis = 75_000
            socketTimeoutMillis = 75_000
        }
    }

    private suspend inline fun <reified T> execute(send: () -> HttpResponse): ApiResult<T> = try {
        val response = send()
        when {
            response.status == HttpStatusCode.Unauthorized -> ApiResult.Failure(ApiError.DashboardUnauthorized)
            !response.status.isSuccess() ->
                ApiResult.Failure(ApiError.Http(response.status.value, response.bodyAsText().take(200)))
            else -> ApiResult.Success(response.body<T>())
        }
    } catch (e: HttpRequestTimeoutException) {
        ApiResult.Failure(ApiError.Timeout)
    } catch (e: ConnectTimeoutException) {
        ApiResult.Failure(ApiError.Timeout)
    } catch (e: SocketTimeoutException) {
        ApiResult.Failure(ApiError.Timeout)
    } catch (e: CancellationException) {
        throw e
    } catch (e: JsonConvertException) {
        ApiResult.Failure(ApiError.UnexpectedResponse(e.message ?: "invalid JSON"))
    } catch (e: SerializationException) {
        ApiResult.Failure(ApiError.UnexpectedResponse(e.message ?: "invalid JSON"))
    } catch (e: NoTransformationFoundException) {
        ApiResult.Failure(ApiError.UnexpectedResponse("not a JSON response - is the dashboard URL right?"))
    } catch (e: Exception) {
        ApiResult.Failure(ApiError.Network(e.message ?: e::class.simpleName ?: "unknown error"))
    }
}
