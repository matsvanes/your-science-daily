package dev.neuronews.android.settings

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import dev.neuronews.android.BuildConfig
import dev.neuronews.shared.settings.AppSettings
import dev.neuronews.shared.settings.SettingsStore
import java.security.GeneralSecurityException
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Plain SharedPreferences, with the two secrets (dashboard password, GitHub
 * token) AES-GCM encrypted under a key that never leaves the Android
 * Keystore. Jetpack's EncryptedSharedPreferences used to be the go-to for
 * this but is deprecated in favour of using the Keystore directly.
 */
class AndroidSettingsStore(context: Context) : SettingsStore {
    private val prefs = context.getSharedPreferences("neuronews_settings", Context.MODE_PRIVATE)

    override fun load(): AppSettings = AppSettings(
        dashboardUrl = prefs.getString(KEY_URL, "").orEmpty(),
        dashboardPassword = SecretBox.decrypt(prefs.getString(KEY_PASSWORD, null)).orEmpty(),
        githubToken = SecretBox.decrypt(prefs.getString(KEY_TOKEN, null)).orEmpty(),
        githubRepo = prefs.getString(KEY_REPO, null) ?: BuildConfig.DEFAULT_GITHUB_REPO,
    )

    override fun save(settings: AppSettings) {
        prefs.edit()
            .putString(KEY_URL, AppSettings.normalizeUrl(settings.dashboardUrl))
            .putString(KEY_PASSWORD, SecretBox.encrypt(settings.dashboardPassword))
            .putString(KEY_TOKEN, SecretBox.encrypt(settings.githubToken.trim()))
            .putString(KEY_REPO, settings.githubRepo.trim().trim('/').ifEmpty { BuildConfig.DEFAULT_GITHUB_REPO })
            .apply()
    }

    private companion object {
        const val KEY_URL = "dashboard_url"
        const val KEY_PASSWORD = "dashboard_password"
        const val KEY_TOKEN = "github_token"
        const val KEY_REPO = "github_repo"
    }
}

private object SecretBox {
    private const val KEY_ALIAS = "neuronews_settings_key"
    private const val TRANSFORMATION = "AES/GCM/NoPadding"

    fun encrypt(plain: String): String {
        if (plain.isEmpty()) return ""
        val cipher = Cipher.getInstance(TRANSFORMATION)
        // The Keystore generates a fresh random IV per encryption (it refuses
        // caller-supplied IVs by default), so IV reuse can't happen here.
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val ciphertext = cipher.doFinal(plain.toByteArray(Charsets.UTF_8))
        return "${b64(cipher.iv)}:${b64(ciphertext)}"
    }

    /** null when unset or undecryptable (e.g. the key was wiped) - the user just re-enters it. */
    fun decrypt(stored: String?): String? {
        if (stored.isNullOrEmpty()) return null
        return try {
            val (iv, ciphertext) = stored.split(":", limit = 2)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, unb64(iv)))
            String(cipher.doFinal(unb64(ciphertext)), Charsets.UTF_8)
        } catch (e: GeneralSecurityException) {
            null
        } catch (e: IllegalArgumentException) {
            null
        } catch (e: IndexOutOfBoundsException) {
            null
        }
    }

    private fun key(): SecretKey {
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (keyStore.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(
            KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return generator.generateKey()
    }

    private fun b64(bytes: ByteArray) = Base64.encodeToString(bytes, Base64.NO_WRAP)
    private fun unb64(text: String) = Base64.decode(text, Base64.NO_WRAP)
}
