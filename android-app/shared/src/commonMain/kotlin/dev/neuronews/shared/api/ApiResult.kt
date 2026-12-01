package dev.neuronews.shared.api

/**
 * Every network call returns this instead of throwing - a Kotlin exception
 * escaping into Swift crashes the app unless explicitly declared, so a
 * sealed result keeps the shared module usable from a future iOS UI.
 */
sealed interface ApiResult<out T> {
    data class Success<T>(val value: T) : ApiResult<T>
    data class Failure(val error: ApiError) : ApiResult<Nothing>
}

inline fun <T, R> ApiResult<T>.map(transform: (T) -> R): ApiResult<R> = when (this) {
    is ApiResult.Success -> ApiResult.Success(transform(value))
    is ApiResult.Failure -> this
}

fun <T> ApiResult<T>.getOrNull(): T? = (this as? ApiResult.Success)?.value

sealed interface ApiError {
    /** No dashboard URL / GitHub token saved yet. */
    data object NotConfigured : ApiError

    /** The dashboard rejected the password (HTTP 401). */
    data object DashboardUnauthorized : ApiError

    /** No response in time - usually a Render free-tier cold start still in progress. */
    data object Timeout : ApiError

    data class Network(val detail: String) : ApiError

    data class Http(val status: Int, val detail: String) : ApiError

    /** The dashboard understood the request but declined it (`ok: false`). */
    data class Rejected(val detail: String) : ApiError

    data class UnexpectedResponse(val detail: String) : ApiError

    /** GitHub rejected the token (401) - an expired fine-grained token lands here. */
    data object GithubTokenRejected : ApiError

    /** The token is valid but can't read the repo (or lacks permission). */
    data class GithubNoAccess(val repo: String) : ApiError

    /** No audio was uploaded for this episode (no episode-<date> release). */
    data object NoAudio : ApiError
}

/** User-facing explanation, shared so an iOS UI would say the same thing. */
val ApiError.userMessage: String
    get() = when (this) {
        ApiError.NotConfigured -> "Not set up yet - add your dashboard details in Settings."
        ApiError.DashboardUnauthorized -> "The dashboard rejected the password. Check it in Settings."
        ApiError.Timeout -> "The dashboard didn't answer in time. If it was asleep (Render's free tier), it's probably awake now - try again."
        is ApiError.Network -> "Couldn't reach the server ($detail)."
        is ApiError.Http -> "The server returned an error ($status)${if (detail.isNotBlank()) ": $detail" else "."}"
        is ApiError.Rejected -> detail
        is ApiError.UnexpectedResponse -> "Unexpected response from the server: $detail"
        ApiError.GithubTokenRejected -> "GitHub rejected your token - it has probably expired. Create a new one and paste it in Settings."
        is ApiError.GithubNoAccess -> "Your GitHub token can't read $repo. Check the token's repository access on GitHub."
        ApiError.NoAudio -> "No audio was uploaded for this episode."
    }
