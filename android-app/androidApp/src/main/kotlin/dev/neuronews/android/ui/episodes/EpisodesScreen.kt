@file:OptIn(ExperimentalMaterial3Api::class)

package dev.neuronews.android.ui.episodes

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.neuronews.android.playback.PlayerConnection
import dev.neuronews.android.ui.AppIcons
import dev.neuronews.android.ui.common.LoadingPane
import dev.neuronews.android.ui.common.MessagePane
import dev.neuronews.android.ui.common.formatEpisodeDate
import dev.neuronews.shared.model.Episode

@Composable
fun EpisodesScreen(
    state: EpisodesUiState,
    viewModel: EpisodesViewModel,
    playerState: PlayerConnection.State,
    progress: Map<String, Float>,
    downloaded: Set<String>,
    githubConfigured: Boolean,
    onOpenEpisode: (String) -> Unit,
    onPlay: (Episode) -> Unit,
    onOpenSettings: () -> Unit,
) {
    Scaffold(
        topBar = { TopAppBar(title = { Text("Episodes") }) },
        contentWindowInsets = WindowInsets(0),
    ) { padding ->
        val modifier = Modifier.padding(padding)
        when {
            !state.configured -> MessagePane(
                title = "Not connected yet",
                message = "Add your dashboard's URL and password in Settings to see your episodes.",
                primaryAction = "Open settings" to onOpenSettings,
                modifier = modifier,
            )
            !state.loaded && state.error != null -> MessagePane(
                title = "Couldn't load episodes",
                message = state.error,
                primaryAction = "Try again" to { viewModel.load() },
                modifier = modifier,
            )
            !state.loaded -> LoadingPane(modifier = modifier)
            else -> PullToRefreshBox(
                isRefreshing = state.refreshing,
                onRefresh = { viewModel.load(userRefresh = true) },
                modifier = modifier.fillMaxSize(),
            ) {
                LazyColumn(Modifier.fillMaxSize()) {
                    if (!githubConfigured) {
                        item(key = "no-token") {
                            Card(
                                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer),
                                modifier = Modifier.fillMaxWidth().padding(16.dp),
                            ) {
                                Row(Modifier.padding(start = 16.dp, end = 8.dp, top = 8.dp, bottom = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                                    Text(
                                        "Add a GitHub token in Settings to play episodes.",
                                        style = MaterialTheme.typography.bodyMedium,
                                        color = MaterialTheme.colorScheme.onSecondaryContainer,
                                        modifier = Modifier.weight(1f),
                                    )
                                    TextButton(onClick = onOpenSettings) { Text("Settings") }
                                }
                            }
                        }
                    }
                    if (state.episodes.isEmpty()) {
                        item(key = "empty") {
                            Text("No episodes yet.", modifier = Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                    items(state.episodes, key = { it.date }) { episode ->
                        val isCurrent = playerState.episodeDate == episode.date
                        EpisodeRow(
                            episode = episode,
                            progress = progress[episode.date],
                            downloaded = episode.date in downloaded,
                            isCurrent = isCurrent,
                            isPlaying = isCurrent && playerState.isPlaying,
                            isLoading = isCurrent && playerState.isLoading,
                            canPlay = githubConfigured,
                            onOpen = { onOpenEpisode(episode.date) },
                            onPlay = { onPlay(episode) },
                        )
                        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                    }
                    item(key = "bottom-space") { Spacer(Modifier.height(16.dp)) }
                }
                if (state.updating) LinearProgressIndicator(Modifier.fillMaxWidth())
            }
        }
    }
}

@Composable
private fun EpisodeRow(
    episode: Episode,
    progress: Float?,
    downloaded: Boolean,
    isCurrent: Boolean,
    isPlaying: Boolean,
    isLoading: Boolean,
    canPlay: Boolean,
    onOpen: () -> Unit,
    onPlay: () -> Unit,
) {
    Row(
        modifier = Modifier.fillMaxWidth().clickable(onClick = onOpen).padding(start = 16.dp, end = 12.dp, top = 12.dp, bottom = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(
                formatEpisodeDate(episode.date),
                style = MaterialTheme.typography.titleMedium,
                color = if (isCurrent) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface,
            )
            val titles = episode.papers.take(2).joinToString(" · ") { it.title }
            Text(
                "${episode.papers.size} papers" + if (titles.isNotEmpty()) " - $titles" else "",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            when {
                progress == null -> Unit
                progress >= 0.97f -> Text("Played", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary)
                progress > 0.01f -> LinearProgressIndicator(
                    progress = { progress },
                    modifier = Modifier.fillMaxWidth(0.6f).padding(top = 4.dp),
                )
            }
            if (downloaded) {
                Text("Downloaded", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        if (canPlay) {
            Spacer(Modifier.size(8.dp))
            FilledTonalIconButton(onClick = onPlay) {
                when {
                    isLoading -> CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                    isPlaying -> Icon(AppIcons.Pause, contentDescription = "Pause")
                    else -> Icon(Icons.Filled.PlayArrow, contentDescription = "Play")
                }
            }
        }
    }
}
