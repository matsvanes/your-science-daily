package dev.neuronews.android.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import dev.neuronews.shared.model.Urgency

// Same palette as the web dashboard (web.py _dashboard_styles): teal accent,
// amber second accent, warm paper background.
private val LightColors = lightColorScheme(
    primary = Color(0xFF0F766E),
    onPrimary = Color.White,
    primaryContainer = Color(0xFFD5EFEB),
    onPrimaryContainer = Color(0xFF0F4A44),
    secondary = Color(0xFFB45309),
    onSecondary = Color.White,
    secondaryContainer = Color(0xFFFDE7D3),
    onSecondaryContainer = Color(0xFF7C3D09),
    background = Color(0xFFF8F4EC),
    onBackground = Color(0xFF102027),
    surface = Color(0xFFFFFAF2),
    onSurface = Color(0xFF102027),
    surfaceVariant = Color(0xFFEFE7DA),
    onSurfaceVariant = Color(0xFF5D6A72),
    surfaceContainer = Color(0xFFF4EDE1),
    surfaceContainerHigh = Color(0xFFEFE7DA),
    surfaceContainerLow = Color(0xFFFFFAF2),
    outline = Color(0xFFBFB3A3),
    outlineVariant = Color(0xFFD9CEC0),
    error = Color(0xFFB42828),
)

private val DarkColors = darkColorScheme(
    primary = Color(0xFF5EEAD4),
    onPrimary = Color(0xFF00382F),
    primaryContainer = Color(0xFF0E3B37),
    onPrimaryContainer = Color(0xFF99F6E4),
    secondary = Color(0xFFFBBF24),
    onSecondary = Color(0xFF3F2400),
    secondaryContainer = Color(0xFF4A2A10),
    onSecondaryContainer = Color(0xFFFBD38D),
    background = Color(0xFF0F1A1C),
    onBackground = Color(0xFFE6EEF0),
    surface = Color(0xFF142224),
    onSurface = Color(0xFFE6EEF0),
    surfaceVariant = Color(0xFF1F3033),
    onSurfaceVariant = Color(0xFFA9B8BC),
    surfaceContainer = Color(0xFF182A2C),
    surfaceContainerHigh = Color(0xFF1F3033),
    surfaceContainerLow = Color(0xFF142224),
    outline = Color(0xFF4F6468),
    outlineVariant = Color(0xFF2E4144),
)

@Immutable
data class BadgeColors(val container: Color, val content: Color)

@Immutable
data class UrgencyColors(val tomorrow: BadgeColors, val thisWeek: BadgeColors, val general: BadgeColors) {
    fun forUrgency(urgency: Urgency) = when (urgency) {
        Urgency.Tomorrow -> tomorrow
        Urgency.ThisWeek -> thisWeek
        Urgency.General -> general
    }
}

private val LightUrgency = UrgencyColors(
    tomorrow = BadgeColors(Color(0xFFFDE7D3), Color(0xFF7C3D09)),
    thisWeek = BadgeColors(Color(0xFFD5EFEB), Color(0xFF0F4A44)),
    general = BadgeColors(Color(0xFFEFE7DA), Color(0xFF5D6A72)),
)

private val DarkUrgency = UrgencyColors(
    tomorrow = BadgeColors(Color(0xFF4A2A10), Color(0xFFFBD38D)),
    thisWeek = BadgeColors(Color(0xFF0E3B37), Color(0xFF99F6E4)),
    general = BadgeColors(Color(0xFF1F3033), Color(0xFFA9B8BC)),
)

val LocalUrgencyColors = staticCompositionLocalOf { LightUrgency }

@Composable
fun NeuroNewsTheme(dark: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = if (dark) DarkColors else LightColors) {
        androidx.compose.runtime.CompositionLocalProvider(
            LocalUrgencyColors provides if (dark) DarkUrgency else LightUrgency,
            content = content,
        )
    }
}
