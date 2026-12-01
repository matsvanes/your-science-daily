package dev.neuronews.android.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.neuronews.android.playback.PlayerConnection
import dev.neuronews.android.ui.common.formatEpisodeDate
import dev.neuronews.shared.model.formatDuration

/** Always-visible playback strip above the bottom navigation. */
@Composable
fun MiniPlayer(state: PlayerConnection.State, onToggle: () -> Unit, onOpen: () -> Unit) {
    val date = state.episodeDate ?: return
    Surface(color = MaterialTheme.colorScheme.surfaceContainerHigh) {
        Column {
            val fraction = if (state.durationMs > 0) (state.positionMs.toFloat() / state.durationMs).coerceIn(0f, 1f) else 0f
            LinearProgressIndicator(progress = { fraction }, modifier = Modifier.fillMaxWidth().height(2.dp))
            Row(
                modifier = Modifier.fillMaxWidth().clickable(onClick = onOpen).padding(start = 16.dp, end = 4.dp, top = 6.dp, bottom = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(AppIcons.Headphones, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(20.dp))
                Spacer(Modifier.size(12.dp))
                Column(Modifier.weight(1f)) {
                    Text("Episode · ${formatEpisodeDate(date)}", style = MaterialTheme.typography.titleSmall, maxLines = 1)
                    Text(
                        state.error ?: when {
                            state.durationMs > 0 -> "${formatDuration(state.positionMs / 1000)} / ${formatDuration(state.durationMs / 1000)}"
                            state.isLoading -> "Loading…"
                            state.positionMs > 0 -> "Resume at ${formatDuration(state.positionMs / 1000)}"
                            else -> ""
                        },
                        style = MaterialTheme.typography.bodySmall,
                        color = if (state.error != null) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                IconButton(onClick = onToggle) {
                    when {
                        state.isLoading -> CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp)
                        state.isPlaying -> Icon(AppIcons.Pause, contentDescription = "Pause")
                        else -> Icon(Icons.Filled.PlayArrow, contentDescription = "Play")
                    }
                }
            }
        }
    }
}
