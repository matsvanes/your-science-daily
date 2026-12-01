package dev.neuronews.shared

import dev.neuronews.shared.api.ApiError
import dev.neuronews.shared.api.ApiResult
import dev.neuronews.shared.api.AudioAsset
import dev.neuronews.shared.api.DashboardApi
import dev.neuronews.shared.api.DashboardConnection
import dev.neuronews.shared.api.GithubApi
import dev.neuronews.shared.api.GithubConnection
import dev.neuronews.shared.api.installNeuroNewsDefaults
import dev.neuronews.shared.model.EpisodeEstimate
import dev.neuronews.shared.model.EpisodeSchedule
import dev.neuronews.shared.model.SettingLimit
import dev.neuronews.shared.model.Urgency
import dev.neuronews.shared.model.formatDuration
import dev.neuronews.shared.settings.AppSettings
import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.MockRequestHandleScope
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.client.request.HttpResponseData
import io.ktor.client.request.forms.FormDataContent
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ApiClientTest {
    private val requests = mutableListOf<HttpRequestData>()

    private fun client(handler: MockRequestHandleScope.(HttpRequestData) -> HttpResponseData) =
        HttpClient(MockEngine { request -> requests += request; handler(request) }) { installNeuroNewsDefaults() }

    private fun MockRequestHandleScope.json(body: String, status: HttpStatusCode = HttpStatusCode.OK) =
        respond(body, status, headersOf(HttpHeaders.ContentType, "application/json; charset=utf-8"))

    private fun dashboard(password: String = "pw", handler: MockRequestHandleScope.(HttpRequestData) -> HttpResponseData) =
        DashboardApi(client(handler)) { DashboardConnection("https://dash.example", password) }

    @Test
    fun readingListParsesServerShapeAndIgnoresUnknownFields() = runTest {
        val api = dashboard {
            json(
                """{"items": [{"id": "a1", "title": "Paper", "url": "https://x", "urgency": "this_week",
                   "abstract": "An abstract", "authors": ["Smith, J", "Doe, A"], "rating": 4.0,
                   "has_full_text": true, "some_future_field": 1}], "holiday_mode": true}""",
            )
        }
        val result = assertIs<ApiResult.Success<*>>(api.readingList()).value as dev.neuronews.shared.model.ReadingList
        assertTrue(result.holidayMode)
        val item = result.items.single()
        assertEquals(Urgency.ThisWeek, item.urgencyLevel)
        assertEquals("An abstract", item.abstractText)
        assertEquals(4.0, item.rating)
        assertTrue(item.hasFullText)
        assertEquals("pw", requests.single().url.parameters["auth"])
        assertEquals("/api/reading-list", requests.single().url.encodedPath)
    }

    @Test
    fun unauthorizedMapsToDashboardUnauthorized() = runTest {
        val api = dashboard { respond("Authentication required.", HttpStatusCode.Unauthorized) }
        assertEquals(ApiResult.Failure(ApiError.DashboardUnauthorized), api.readingList())
    }

    @Test
    fun blankUrlFailsWithoutMakingARequest() = runTest {
        val api = DashboardApi(client { error("must not be called") }) { DashboardConnection("", "") }
        assertEquals(ApiResult.Failure(ApiError.NotConfigured), api.readingList())
        assertTrue(requests.isEmpty())
    }

    @Test
    fun noPasswordStillSendsABlankAuthParam() = runTest {
        // The server answers writes with JSON only when ?auth= is present.
        val api = dashboard(password = "") { json("""{"items": []}""") }
        api.readingList()
        assertEquals("", requests.single().url.parameters["auth"])
    }

    @Test
    fun updateSendsOnlyTheChangedFieldsFormEncoded() = runTest {
        val api = dashboard { json("""{"ok": true, "synced": true, "sync_detail": "Synced to GitHub."}""") }
        val result = api.updateItem("a1", rating = 5)
        assertIs<ApiResult.Success<*>>(result)
        val form = (requests.single().body as FormDataContent).formData
        assertEquals("a1", form["item_id"])
        assertEquals("5", form["rating"])
        // Absent fields mean "keep as-is" server-side - sending an empty note would erase it.
        assertNull(form["note"])
        assertNull(form["urgency"])
    }

    @Test
    fun okFalseBecomesRejectedWithTheServersMessage() = runTest {
        val api = dashboard { json("""{"ok": false, "error": "Missing paper_key or rating."}""") }
        assertEquals(
            ApiResult.Failure(ApiError.Rejected("Missing paper_key or rating.")),
            api.ratePaper("2026-09-29", "", 4),
        )
    }

    @Test
    fun addItemReturnsTheSavedItemAndUnsyncedStatus() = runTest {
        val api = dashboard {
            json(
                """{"ok": true, "synced": false, "sync_detail": "push rejected",
                   "item": {"id": "n1", "title": "Blog", "url": "https://b", "urgency": "tomorrow"}}""",
            )
        }
        val response = (api.addItem("https://b", Urgency.Tomorrow, titleHint = "Blog") as ApiResult.Success).value
        assertEquals("Blog", response.item?.title)
        assertEquals(false, response.synced)
        val form = (requests.single().body as FormDataContent).formData
        assertEquals("tomorrow", form["urgency"])
        assertEquals("Blog", form["title_hint"])
    }

    @Test
    fun episodesParseWithPapersAndChaptersAndPassLimit() = runTest {
        val api = dashboard {
            json(
                """{"episodes": [{"date": "2026-09-29", "title": "NeuroNews Daily - 2026-09-29",
                   "pub_date": "2026-09-29T04:30:00+00:00", "guid": "g", "shownotes_html": "<ol></ol>",
                   "chapters": [{"chapter_id": "paper-1", "index": 1, "title": "Paper 1", "start_offset_seconds": 12,
                                 "paper_identifier": null, "paper_title": "T", "paper_url": "https://p"}],
                   "papers": [{"paper_key": "http://arxiv.org/abs/1", "title": "T", "rating": null}]}]}""",
            )
        }
        val episode = (api.episodes(limit = 30) as ApiResult.Success).value.single()
        assertEquals(12, episode.chapters.single().startOffsetSeconds)
        assertEquals("http://arxiv.org/abs/1", episode.papers.single().paperKey)
        assertNull(episode.papers.single().rating)
        assertEquals("30", requests.single().url.parameters["limit"])
    }

    @Test
    fun githubResolvesTheMp3AssetWithBearerAuth() = runTest {
        val api = GithubApi(client {
            json("""{"tag_name": "episode-2026-09-29", "assets": [{"name": "other.txt", "url": "u0"},
                    {"name": "podcast.mp3", "url": "https://api.github.com/repos/o/r/releases/assets/9", "size": 123}]}""")
        }) { GithubConnection("tok", "o/r") }
        val asset = (api.resolveEpisodeAudio("2026-09-29") as ApiResult.Success).value
        assertEquals("https://api.github.com/repos/o/r/releases/assets/9", asset.apiUrl)
        assertEquals(123, asset.sizeBytes)
        assertEquals("Bearer tok", requests.single().headers["Authorization"])
        assertEquals("/repos/o/r/releases/tags/episode-2026-09-29", requests.single().url.encodedPath)
    }

    @Test
    fun githubListsRecentEpisodesNewestFirst() = runTest {
        val api = GithubApi(client {
            json("""[{"tag_name": "episode-2026-10-21", "assets": [{"name": "podcast.mp3", "url": "a21", "size": 5}]},
                     {"tag_name": "v1.0", "assets": [{"name": "podcast.mp3", "url": "x"}]},
                     {"tag_name": "episode-2026-10-20", "assets": []},
                     {"tag_name": "episode-2026-10-22", "assets": [{"name": "podcast.mp3", "url": "a22", "size": 7}]}]""")
        }) { GithubConnection("tok", "o/r") }
        val episodes = (api.recentEpisodeAudio(10) as ApiResult.Success).value
        assertEquals(listOf("2026-10-22", "2026-10-21"), episodes.map { it.date })
        assertEquals(AudioAsset("a22", 7), episodes.first().asset)
        assertEquals("10", requests.single().url.parameters["per_page"])
    }

    @Test
    fun githubMissingReleaseIsNoAudioAndBadTokenIsRejected() = runTest {
        val missing = GithubApi(client { respond("", HttpStatusCode.NotFound) }) { GithubConnection("tok", "o/r") }
        assertEquals(ApiResult.Failure(ApiError.NoAudio), missing.resolveEpisodeAudio("2026-01-01"))
        val expired = GithubApi(client { respond("", HttpStatusCode.Unauthorized) }) { GithubConnection("tok", "o/r") }
        assertEquals(ApiResult.Failure(ApiError.GithubTokenRejected), expired.resolveEpisodeAudio("2026-01-01"))
        val repoCheck = GithubApi(client { respond("", HttpStatusCode.NotFound) }) { GithubConnection("tok", "o/r") }
        assertEquals(ApiResult.Failure(ApiError.GithubNoAccess("o/r")), repoCheck.checkAccess())
    }

    @Test
    fun episodeSettingsReadAndSave() = runTest {
        val api = dashboard { request ->
            if (request.url.encodedPath == "/api/episode-settings") {
                json("""{"detailed_papers": 4, "brief_papers": 6, "target_minutes": 30, "speaking_wpm": 130,
                        "limits": {"detailed_papers": {"min": 1, "max": 8}}, "minutes_per_detailed_paper": 6.2, "estimated_minutes": 30,
                        "schedule": {"every_days": 2, "weekends": false, "limits": {"min": 1, "max": 14}},
                        "schedule_description": "every 2 days, weekdays only", "next_episode_date": "2026-10-28"}""")
            } else {
                json("""{"ok": true, "synced": true, "sync_detail": "",
                        "settings": {"detailed_papers": 3, "brief_papers": 0, "target_minutes": 20}}""")
            }
        }
        val loaded = (api.episodeSettings() as ApiResult.Success).value
        assertEquals(6, loaded.briefPapers)
        assertEquals(8, loaded.limit("detailed_papers", SettingLimit(0, 0)).max)
        assertEquals(10, loaded.limit("brief_papers", SettingLimit(0, 10)).max)
        assertEquals(EpisodeSchedule(2, false, SettingLimit(1, 14)), loaded.schedule)
        assertEquals("2026-10-28", loaded.nextEpisodeDate)

        val saved = (api.saveEpisodeSettings(3, 0, 20, narrators = mapOf("host" to "af_heart", "voice_b" to ""), everyDays = 3, weekends = true) as ApiResult.Success).value
        assertEquals(20, saved.settings?.targetMinutes)
        assertEquals("https://dash.example/voice-samples/af_heart.mp3?auth=pw", api.voiceSampleUrl("af_heart"))
        val post = requests.last()
        assertEquals("/episode-settings", post.url.encodedPath)
        assertEquals("pw", post.url.parameters["auth"])
        val form = (post.body as FormDataContent).formData
        assertEquals(listOf("3", "0", "20"), listOf(form["detailed_papers"], form["brief_papers"], form["target_minutes"]))
        assertEquals(listOf("af_heart", ""), listOf(form["narrator_host"], form["narrator_voice_b"]))
        assertNull(form["narrator_voice_a"])
        assertEquals(listOf("3", "true"), listOf(form["every_days"], form["weekends"]))
        assertNull(form["preprint_percent"])
        assertEquals(100, loaded.preprintPercent)

        api.saveEpisodeSettings(3, 0, 20, preprintPercent = 20)
        assertEquals("20", (requests.last().body as FormDataContent).formData["preprint_percent"])
    }

    @Test
    fun keysReadAndSave() = runTest {
        val status = """{"repo": "someone/podcast", "problem": "", "provider": "openrouter",
            "providers": [{"id": "openrouter", "label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "default_model": "a/b:free"}],
            "groups": [{"id": "llm", "label": "LLM"}],
            "settings": [{"name": "OPENAI_API_KEY", "label": "API key", "secret": true, "group": "llm", "is_set": true, "updated_at": "2026-08-19T10:00:00Z", "value": ""},
                         {"name": "OPENAI_MODEL", "label": "Model", "secret": false, "group": "llm", "is_set": true, "value": "a/b:free"}]}"""
        val api = dashboard { request ->
            if (request.url.encodedPath == "/api/keys") json(status)
            else json("""{"ok": true, "message": "Saved API key.", "keys": $status}""")
        }
        val keys = (api.keys() as ApiResult.Success).value
        assertEquals("someone/podcast", keys.repo)
        assertTrue(keys.settings.first().secret && keys.settings.first().isSet)
        assertEquals("a/b:free", keys.settings.last().value)
        val saved = (api.saveKeys(mapOf("provider" to "openrouter", "OPENAI_API_KEY" to "sk-new")) as ApiResult.Success).value
        assertEquals("Saved API key.", saved.message)
        assertEquals("openrouter", saved.keys?.provider)
        assertEquals("/keys", requests.last().url.encodedPath)
        assertEquals("sk-new", (requests.last().body as FormDataContent).formData["OPENAI_API_KEY"])
    }

    @Test
    fun interestProfileReadFindAndEdit() = runTest {
        val api = dashboard { request ->
            when (request.url.encodedPath) {
                "/api/profile" -> json("""{"description": "Brain states.", "keywords": ["meg"], "saved": true,
                    "researchers": [{"name": "Mark Woolrich", "orcid": "0000-0001-8460-8854", "key": "0000-0001-8460-8854"}],
                    "journals": [{"title": "NeuroImage", "issns": ["1053-8119"], "key": "1053-8119"}],
                    "papers": [{"title": "Key", "europe_pmc_id": "MED:1", "key": "med:1"}]}""")
                "/api/profile/find" -> json("""{"kind": "researcher", "note": "",
                    "candidates": [{"researcher": {"name": "Mark Woolrich", "orcid": "0000-0001-8460-8854", "openalex_id": "A5"},
                                    "institutions": ["University of Oxford"], "paper_count": 248, "latest_paper": "Latest (2026)",
                                    "counted_in": "OpenAlex"}]}""")
                else -> json("""{"ok": true, "synced": true, "message": "Added Mark Woolrich.", "profile": {"keywords": ["meg"]}}""")
            }
        }
        val profile = (api.interestProfile() as ApiResult.Success).value
        assertEquals("0000-0001-8460-8854", profile.researchers.single().key)
        assertEquals("MED:1", profile.papers.single().europePmcId)
        val found = (api.findForProfile("researcher", "Mark Woolrich", "Oxford") as ApiResult.Success).value
        assertEquals(248, found.candidates.single().paperCount)
        assertEquals("OpenAlex", found.candidates.single().countedIn)
        assertTrue(profile.papers.single().citationsTracked)
        assertEquals("Oxford", requests.last().url.parameters["affiliation"])
        val added = (api.addProfileResearcher(found.candidates.single().researcher!!) as ApiResult.Success).value
        assertEquals(listOf("meg"), added.profile?.keywords)
        val form = (requests.last().body as FormDataContent).formData
        assertEquals("/profile/researchers/add", requests.last().url.encodedPath)
        assertEquals("0000-0001-8460-8854", form["orcid"])
        assertEquals("A5", form["openalex_id"])
        api.removeFromProfile("journals", "1053-8119")
        assertEquals("/profile/journals/remove", requests.last().url.encodedPath)
    }

    @Test
    fun fieldSettingsReadAndEdit() = runTest {
        val api = dashboard { request ->
            when (request.url.encodedPath) {
                "/api/profile" -> json("""{"field_name": "ecology", "core_terms": ["camera trap"], "broad_terms": ["habitat"],
                    "off_topic_terms": ["oncology"], "caution_terms": ["zoo"], "screening_notes": "- not marine",
                    "openalex_fields": ["11"], "openalex_field_names": {"11": "Agricultural and Biological Sciences", "28": "Neuroscience"}}""")
                else -> json("""{"ok": true, "synced": true, "message": "Field saved."}""")
            }
        }
        val profile = (api.interestProfile() as ApiResult.Success).value
        assertEquals("ecology", profile.fieldName)
        assertEquals(listOf("camera trap"), profile.words("core_terms"))
        assertEquals(listOf("zoo"), profile.cautionTerms)
        assertEquals("Neuroscience", profile.openalexFieldNames["28"])
        assertTrue(!profile.fieldEmpty)
        api.saveProfileField("ecology", "- not marine", listOf("11", "23"))
        val form = (requests.last().body as FormDataContent).formData
        assertEquals("/profile/field", requests.last().url.encodedPath)
        assertEquals("11,23", form["openalex_fields"])
        api.addProfileWord("off_topic_terms", "fisheries")
        assertEquals("/profile/off_topic_terms/add", requests.last().url.encodedPath)
        assertEquals("fisheries", (requests.last().body as FormDataContent).formData["keyword"])
        api.fillProfileExample()
        assertEquals("/profile/example", requests.last().url.encodedPath)
    }

    @Test
    fun findFullTextFoundNotFoundAndGone() = runTest {
        val replies = ArrayDeque(
            listOf(
                """{"ok": true, "found": true, "message": "Full text found and saved.", "synced": true,
                    "item": {"id": "a1", "title": "P", "url": "u", "has_full_text": true}}""",
                """{"ok": true, "found": false, "message": "No openly available full text found."}""",
                """{"ok": false, "found": false, "error": "That item is no longer in the reading list."}""",
            ),
        )
        val api = dashboard { json(replies.removeFirst()) }
        val found = (api.findFullText("a1") as ApiResult.Success).value
        assertEquals(true, found.found)
        assertTrue(found.item!!.hasFullText)
        assertEquals("a1", (requests.single().body as FormDataContent).formData["item_id"])
        val notFound = (api.findFullText("a1") as ApiResult.Success).value
        assertEquals(false, notFound.found)
        assertEquals("No openly available full text found.", notFound.message)
        val gone = assertIs<ApiResult.Failure>(api.findFullText("a1"))
        assertEquals(ApiError.Rejected("That item is no longer in the reading list."), gone.error)
    }

    @Test
    fun fullTextPreviewFromPdfAndTextThenAttach() = runTest {
        val replies = ArrayDeque(
            listOf(
                """{"ok": true, "kind": "pdf", "pages": 12, "chars": 48000, "doi": "10.1038/x", "title": "Laminar MEG",
                    "matches": [{"item": {"id": "a1", "title": "Laminar MEG", "url": "u", "urgency": "tomorrow"}, "how": "doi"}],
                    "full_text": "## Results\n\nFound."}""",
                """{"ok": false, "error": "That's too little text for a full paper."}""",
                """{"ok": true, "synced": true, "item": {"id": "a1", "title": "Laminar MEG", "url": "u", "has_full_text": true}}""",
            ),
        )
        val api = dashboard { json(replies.removeFirst()) }
        val pdf = byteArrayOf(0x25, 0x50, 0x44, 0x46)
        val preview = (api.previewFullTextFromPdf(pdf) as ApiResult.Success).value
        assertEquals(12, preview.pages)
        assertEquals("doi", preview.matches.single().how)
        assertEquals(Urgency.Tomorrow, preview.matches.single().item.urgencyLevel)
        val upload = requests.last()
        assertEquals("/api/full-text/preview", upload.url.encodedPath)
        assertEquals("pw", upload.url.parameters["auth"])
        assertEquals("application/pdf", upload.body.contentType.toString())

        val tooShort = assertIs<ApiResult.Failure>(api.previewFullTextFromText("Just an abstract"))
        assertEquals(ApiError.Rejected("That's too little text for a full paper."), tooShort.error)
        assertEquals("Just an abstract", (requests.last().body as FormDataContent).formData["text"])

        val attached = (api.attachFullText("a1", preview.fullText) as ApiResult.Success).value
        assertTrue(attached.item!!.hasFullText)
        val form = (requests.last().body as FormDataContent).formData
        assertEquals("/curation/attach-full-text", requests.last().url.encodedPath)
        assertEquals(listOf("a1", "## Results\n\nFound."), listOf(form["item_id"], form["full_text"]))
    }

    @Test
    fun addingWithFullTextSendsItOnlyWhenThere() = runTest {
        val api = dashboard { json("""{"ok": true, "synced": true}""") }
        api.addItem("https://doi.org/10.1/x", Urgency.ThisWeek, fullText = "## Results\n\nFound.")
        assertEquals("## Results\n\nFound.", (requests.last().body as FormDataContent).formData["full_text"])
        api.addItem("https://example.org", Urgency.ThisWeek)
        assertNull((requests.last().body as FormDataContent).formData["full_text"])
    }

    @Test
    fun episodeEstimateMatchesTheServer() {
        // (detailed, brief, minutes, wpm) -> the dashboard's own numbers.
        val server = mapOf(
            listOf(4, 6, 30, 130) to (6.2 to 30),
            listOf(8, 10, 10, 130) to (2.0 to 24),
            listOf(2, 4, 15, 130) to (5.8 to 15),
            listOf(1, 0, 5, 130) to (4.5 to 5),
            listOf(3, 0, 20, 130) to (6.5 to 20),
            listOf(5, 3, 45, 140) to (8.5 to 45),
        )
        for ((input, expected) in server) {
            val (detailed, brief, minutes, wpm) = input
            val estimate = EpisodeEstimate.of(detailed, brief, minutes, wpm)
            assertEquals(expected, estimate.minutesPerDetailedPaper to estimate.estimatedMinutes, "for $input")
        }
    }

    @Test
    fun urlNormalizationAndDurationFormatting() {
        assertEquals("https://x.onrender.com", AppSettings.normalizeUrl(" x.onrender.com/ "))
        assertEquals("http://10.0.2.2:8899", AppSettings.normalizeUrl("http://10.0.2.2:8899"))
        assertEquals("", AppSettings.normalizeUrl("  "))
        assertEquals("0:07", formatDuration(7))
        assertEquals("12:34", formatDuration(754))
        assertEquals("1:02:34", formatDuration(3754))
    }
}
