package dev.neuronews.shared.settings

import dev.neuronews.shared.api.DashboardConnection
import dev.neuronews.shared.api.GithubConnection

data class AppSettings(
    val dashboardUrl: String = "",
    val dashboardPassword: String = "",
    /** Fine-grained token, Contents: read-only on just the episode repo. */
    val githubToken: String = "",
    val githubRepo: String = "",
) {
    val isDashboardConfigured: Boolean get() = dashboardUrl.isNotBlank()
    val isGithubConfigured: Boolean get() = githubToken.isNotBlank() && githubRepo.isNotBlank()

    val dashboard: DashboardConnection get() = DashboardConnection(normalizeUrl(dashboardUrl), dashboardPassword)
    val github: GithubConnection get() = GithubConnection(githubToken.trim(), githubRepo.trim().trim('/'))

    companion object {
        /** "example.onrender.com/" -> "https://example.onrender.com" */
        fun normalizeUrl(raw: String): String {
            val trimmed = raw.trim().trimEnd('/')
            if (trimmed.isEmpty()) return ""
            return if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) trimmed else "https://$trimmed"
        }
    }
}

/** Platform-specific persistence (Android: Keystore-encrypted secrets). */
interface SettingsStore {
    fun load(): AppSettings
    fun save(settings: AppSettings)
}
