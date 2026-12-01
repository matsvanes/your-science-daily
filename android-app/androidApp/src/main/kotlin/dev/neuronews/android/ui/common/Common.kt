package dev.neuronews.android.ui.common

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Star
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.neuronews.android.ui.AppIcons
import dev.neuronews.android.ui.theme.LocalUrgencyColors
import dev.neuronews.shared.model.MutationResponse
import dev.neuronews.shared.model.Urgency
import kotlinx.coroutines.delay
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

/** True once [loading] has lasted a few seconds - time to explain the wait. */
@Composable
fun rememberSlowFlag(loading: Boolean): Boolean {
    var slow by remember { mutableStateOf(false) }
    LaunchedEffect(loading) {
        slow = false
        if (loading) {
            delay(4_000)
            slow = true
        }
    }
    return slow
}

@Composable
fun LoadingPane(loading: Boolean = true, modifier: Modifier = Modifier) {
    val slow = rememberSlowFlag(loading)
    Column(
        modifier = modifier.fillMaxSize().padding(32.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        CircularProgressIndicator()
        if (slow) {
            Spacer(Modifier.height(16.dp))
            Text(ColdStartHint, textAlign = TextAlign.Center, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

const val ColdStartHint = "Waking up the dashboard - after a quiet spell Render's free tier can take up to a minute."

@Composable
fun MessagePane(
    title: String,
    message: String,
    modifier: Modifier = Modifier,
    primaryAction: Pair<String, () -> Unit>? = null,
    secondaryAction: Pair<String, () -> Unit>? = null,
) {
    Column(
        modifier = modifier.fillMaxSize().padding(32.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(title, style = MaterialTheme.typography.titleMedium, textAlign = TextAlign.Center)
        Spacer(Modifier.height(8.dp))
        Text(message, style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.height(20.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            secondaryAction?.let { (label, action) -> OutlinedButton(onClick = action) { Text(label) } }
            primaryAction?.let { (label, action) -> Button(onClick = action) { Text(label) } }
        }
    }
}

@Composable
fun UrgencyBadge(urgency: Urgency, modifier: Modifier = Modifier) {
    val colors = LocalUrgencyColors.current.forUrgency(urgency)
    Text(
        text = urgency.label.uppercase(),
        modifier = modifier
            .background(colors.container, RoundedCornerShape(50))
            .padding(horizontal = 8.dp, vertical = 2.dp),
        color = colors.content,
        fontSize = 11.sp,
        fontWeight = FontWeight.SemiBold,
        letterSpacing = 0.6.sp,
    )
}

/** Five tappable stars; [rating] null = unrated. */
@Composable
fun RatingBar(rating: Int?, onRate: (Int) -> Unit, enabled: Boolean = true, starSize: Int = 32) {
    Row {
        for (value in 1..5) {
            val filled = rating != null && value <= rating
            IconButton(onClick = { onRate(value) }, enabled = enabled, modifier = Modifier.size((starSize + 8).dp)) {
                Icon(
                    imageVector = if (filled) Icons.Filled.Star else AppIcons.StarOutline,
                    contentDescription = "Rate $value of 5",
                    tint = if (filled) MaterialTheme.colorScheme.secondary else MaterialTheme.colorScheme.outline,
                    modifier = Modifier.size(starSize.dp),
                )
            }
        }
    }
}

private val EpisodeDateFormat = DateTimeFormatter.ofPattern("EEE d MMM", Locale.UK)

/** "2026-09-29" -> "Today" / "Yesterday" / "Mon 28 Sep". */
fun formatEpisodeDate(date: String, today: LocalDate = LocalDate.now()): String {
    val parsed = runCatching { LocalDate.parse(date) }.getOrNull() ?: return date
    return when (parsed) {
        today -> "Today"
        today.minusDays(1) -> "Yesterday"
        else -> parsed.format(EpisodeDateFormat) + if (parsed.year != today.year) " ${parsed.year}" else ""
    }
}

/**
 * The dashboard applied the change but couldn't push it to GitHub - it then
 * only exists in Render's ephemeral working copy, so say so.
 */
fun unsyncedWarning(response: MutationResponse): String? =
    if (response.synced) {
        null
    } else {
        "Saved on the dashboard but not synced to GitHub (${response.syncDetail.trimEnd('.')}) - the episode pipeline won't see it until it is."
    }

/** "Smith, J et al. · Nat Commun · 2026" - skipping whatever's missing. */
fun metaLine(authors: String, venue: String?, publishedAt: String?): String =
    listOfNotNull(
        authors.takeIf { it.isNotBlank() },
        venue?.takeIf { it.isNotBlank() },
        publishedAt?.take(4)?.takeIf { it.length == 4 && it.all(Char::isDigit) },
    ).joinToString(" · ")
