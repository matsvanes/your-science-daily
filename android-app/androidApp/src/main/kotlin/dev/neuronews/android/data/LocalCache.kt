package dev.neuronews.android.data

import android.content.Context
import dev.neuronews.shared.model.Episode
import dev.neuronews.shared.model.InterestProfile
import dev.neuronews.shared.model.ReadingList
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.KSerializer
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json
import java.io.File

/**
 * The last episode list, reading list and interest profile the dashboard sent, kept on the
 * phone so the app shows them at once - the dashboard (Render's free tier)
 * takes up to a minute to wake after it's been idle. Kept per dashboard
 * URL, so pointing the app at another dashboard never shows the old one's.
 */
class LocalCache(context: Context, private val dashboardUrl: () -> String) {
    private val dir = File(context.filesDir, "cache").apply { mkdirs() }
    private val json = Json { ignoreUnknownKeys = true }
    private val episodeList = ListSerializer(Episode.serializer())

    suspend fun episodes(): List<Episode>? = read("episodes", episodeList)

    suspend fun saveEpisodes(episodes: List<Episode>) = write("episodes", episodeList, episodes)

    suspend fun readingList(): ReadingList? = read("reading-list", ReadingList.serializer())

    suspend fun saveReadingList(list: ReadingList) = write("reading-list", ReadingList.serializer(), list)

    suspend fun interestProfile(): InterestProfile? = read("interest-profile", InterestProfile.serializer())

    suspend fun saveInterestProfile(profile: InterestProfile) = write("interest-profile", InterestProfile.serializer(), profile)

    private suspend fun <T> read(name: String, serializer: KSerializer<T>): T? = withContext(Dispatchers.IO) {
        val file = file(name)
        if (!file.isFile) null else runCatching { json.decodeFromString(serializer, file.readText()) }.getOrNull()
    }

    private suspend fun <T> write(name: String, serializer: KSerializer<T>, value: T) = withContext(Dispatchers.IO) {
        val file = file(name)
        val temp = File(dir, "${file.name}.tmp")
        temp.writeText(json.encodeToString(serializer, value))
        if (!temp.renameTo(file)) temp.delete()
    }

    private fun file(name: String) = File(dir, "$name-${dashboardUrl().trim().trimEnd('/').hashCode().toUInt().toString(16)}.json")
}
