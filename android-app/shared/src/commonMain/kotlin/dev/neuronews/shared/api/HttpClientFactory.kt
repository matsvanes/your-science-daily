package dev.neuronews.shared.api

import io.ktor.client.HttpClient
import io.ktor.client.HttpClientConfig
import io.ktor.client.plugins.HttpTimeout
import io.ktor.client.plugins.contentnegotiation.ContentNegotiation
import io.ktor.serialization.kotlinx.json.json
import kotlinx.serialization.json.Json

// Android provides an OkHttp-backed client, iOS a Darwin-backed one - see the
// androidMain/iosMain `actual` implementations. This is the one seam that
// has to be platform-specific; everything else in `shared` is pure
// commonMain Kotlin, usable unchanged by a future iOS UI.
expect fun createHttpClient(): HttpClient

internal val NeuroNewsJson = Json {
    // The Python dashboard will keep evolving independently of this app - an
    // unrelated new field in a response must never break parsing.
    ignoreUnknownKeys = true
}

/** Shared by the platform clients and by tests (MockEngine). */
fun HttpClientConfig<*>.installNeuroNewsDefaults() {
    // Status codes are inspected explicitly (401 means something specific
    // for both the dashboard and GitHub), so don't throw on non-2xx.
    expectSuccess = false
    install(ContentNegotiation) { json(NeuroNewsJson) }
    // Installed (not just configured per-request) so per-call overrides -
    // e.g. the dashboard's allowance for a Render cold start - take effect.
    install(HttpTimeout) {
        requestTimeoutMillis = 20_000
        connectTimeoutMillis = 20_000
        socketTimeoutMillis = 20_000
    }
}
