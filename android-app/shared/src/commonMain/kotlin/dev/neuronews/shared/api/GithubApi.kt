package dev.neuronews.shared.api

import io.ktor.client.HttpClient
import io.ktor.client.call.body
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.HttpStatusCode
import io.ktor.http.isSuccess
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlin.coroutines.cancellation.CancellationException

data class GithubConnection(val token: String, val repo: String)

/**
 * The episode's audio as a GitHub API asset URL. Fetching it needs
 * `Authorization: Bearer <token>` + `Accept: application/octet-stream`;
 * GitHub then 302s to a short-lived signed URL (supports Range requests, no
 * auth needed) - so a player should always request THIS url and let the
 * redirect happen per request, rather than caching the signed one, which
 * expires within minutes and would break seeking later in an episode.
 */
data class AudioAsset(val apiUrl: String, val sizeBytes: Long)

/** An episode's audio as listed among the repo's releases. */
data class EpisodeAudio(val date: String, val asset: AudioAsset)

@Serializable
internal data class GithubRelease(
    @SerialName("tag_name") val tagName: String = "",
    val assets: List<GithubAsset> = emptyList(),
)

@Serializable
internal data class GithubAsset(
    val name: String = "",
    val url: String = "",
    val size: Long = 0,
    @SerialName("content_type") val contentType: String = "",
)

@Serializable
internal data class GithubRepo(@SerialName("full_name") val fullName: String = "")

class GithubApi(
    private val client: HttpClient,
    private val connection: () -> GithubConnection,
) {
    suspend fun resolveEpisodeAudio(date: String): ApiResult<AudioAsset> {
        val conn = connection()
        if (conn.token.isBlank() || conn.repo.isBlank()) return ApiResult.Failure(ApiError.NotConfigured)
        return call(conn, "repos/${conn.repo}/releases/tags/$EPISODE_TAG_PREFIX$date", notFound = ApiError.NoAudio) { response ->
            val asset = response.body<GithubRelease>().assets.firstOrNull { it.name == AUDIO_ASSET_NAME }
            if (asset == null) ApiResult.Failure(ApiError.NoAudio) else ApiResult.Success(AudioAsset(asset.url, asset.size))
        }
    }

    /** The newest episodes with audio, newest first - straight from GitHub, so no dashboard needed. */
    suspend fun recentEpisodeAudio(count: Int): ApiResult<List<EpisodeAudio>> {
        val conn = connection()
        if (conn.token.isBlank() || conn.repo.isBlank()) return ApiResult.Failure(ApiError.NotConfigured)
        return call(conn, "repos/${conn.repo}/releases?per_page=${count.coerceIn(1, 100)}", notFound = ApiError.GithubNoAccess(conn.repo)) { response ->
            val episodes = response.body<List<GithubRelease>>().mapNotNull { release ->
                val date = release.tagName.removePrefix(EPISODE_TAG_PREFIX).takeIf { release.tagName.startsWith(EPISODE_TAG_PREFIX) }
                val asset = release.assets.firstOrNull { it.name == AUDIO_ASSET_NAME }
                if (date == null || asset == null) null else EpisodeAudio(date, AudioAsset(asset.url, asset.size))
            }
            ApiResult.Success(episodes.sortedByDescending { it.date })
        }
    }

    /** Verifies the token can read the repo - for the settings screen's "Test" button. */
    suspend fun checkAccess(): ApiResult<String> {
        val conn = connection()
        if (conn.token.isBlank() || conn.repo.isBlank()) return ApiResult.Failure(ApiError.NotConfigured)
        return call(conn, "repos/${conn.repo}", notFound = ApiError.GithubNoAccess(conn.repo)) { response ->
            ApiResult.Success(response.body<GithubRepo>().fullName)
        }
    }

    private suspend fun <T> call(
        conn: GithubConnection,
        path: String,
        notFound: ApiError,
        onSuccess: suspend (HttpResponse) -> ApiResult<T>,
    ): ApiResult<T> = try {
        val response = client.get("https://api.github.com/$path") {
            header("Authorization", "Bearer ${conn.token}")
            header("Accept", "application/vnd.github+json")
            header("X-GitHub-Api-Version", "2022-11-28")
        }
        when {
            response.status == HttpStatusCode.Unauthorized -> ApiResult.Failure(ApiError.GithubTokenRejected)
            // A private repo the token can't see looks exactly like a missing
            // one (404) - GitHub deliberately doesn't distinguish them.
            response.status == HttpStatusCode.NotFound -> ApiResult.Failure(notFound)
            response.status == HttpStatusCode.Forbidden -> {
                val body = response.bodyAsText()
                if (body.contains("rate limit", ignoreCase = true)) {
                    ApiResult.Failure(ApiError.Http(403, "GitHub rate limit reached - try again in a while"))
                } else {
                    ApiResult.Failure(ApiError.GithubNoAccess(conn.repo))
                }
            }
            !response.status.isSuccess() -> ApiResult.Failure(ApiError.Http(response.status.value, response.bodyAsText().take(200)))
            else -> onSuccess(response)
        }
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        ApiResult.Failure(ApiError.Network(e.message ?: e::class.simpleName ?: "unknown error"))
    }

    companion object {
        const val AUDIO_ASSET_NAME = "podcast.mp3"
        const val EPISODE_TAG_PREFIX = "episode-"
    }
}
