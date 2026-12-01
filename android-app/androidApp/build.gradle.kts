import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
}

fun localProperty(name: String): String {
    val file = rootProject.file("local.properties")
    if (!file.exists()) return ""
    return Properties().apply { file.inputStream().use { load(it) } }.getProperty(name, "").trim()
}

android {
    namespace = "dev.neuronews.android"
    compileSdk = 34

    defaultConfig {
        applicationId = "dev.neuronews.android"
        minSdk = 26
        targetSdk = 34
        // Bump both with every APK handed out, so the phone shows which one
        // it has (bottom of Settings).
        versionCode = 11
        versionName = "0.11"
        // Pre-filled on first run. Set your own in local.properties (not in
        // git): neuronews.githubRepo=you/your-science-daily and
        // neuronews.dashboardUrl=https://your-dashboard.onrender.com
        buildConfigField("String", "DEFAULT_GITHUB_REPO", "\"${localProperty("neuronews.githubRepo")}\"")
        buildConfigField("String", "SUGGESTED_DASHBOARD_URL", "\"${localProperty("neuronews.dashboardUrl")}\"")
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // A personal, sideloaded app: signed with this machine's debug key
            // (~/.android/debug.keystore), so `assembleRelease` gives an APK
            // that installs as-is - and updates in place over any earlier
            // build from this machine, debug or release. A different key would
            // mean uninstalling first (losing the app's saved settings). Use a
            // dedicated release key before ever distributing it to others.
            signingConfig = signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_21
        targetCompatibility = JavaVersion.VERSION_21
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }
}

// Must match android.compileOptions above - see the matching comment in
// shared/build.gradle.kts for why (Kotlin otherwise defaults to whatever
// JDK Android Studio itself runs on, which then conflicts with a
// differently pinned Java target).
kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_21)
    }
}

dependencies {
    implementation(project(":shared"))

    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.ui.tooling.preview)
    debugImplementation(libs.compose.ui.tooling)
    implementation(libs.compose.material3)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.navigation.compose)
    implementation(libs.kotlinx.coroutines.core)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.androidx.work.runtime)

    implementation(libs.media3.exoplayer)
    implementation(libs.media3.session)
    implementation(libs.media3.datasource.okhttp)
}
