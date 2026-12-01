package dev.neuronews.shared.api

import io.ktor.client.HttpClient
import io.ktor.client.engine.darwin.Darwin

// Not wired to any UI yet (no iOS app exists) - this exists to prove the
// `expect`/`actual` boundary is real and the shared module genuinely
// compiles for an iOS target, ahead of ever building an iOS app on top of it.
actual fun createHttpClient(): HttpClient = HttpClient(Darwin) {
    installNeuroNewsDefaults()
}
