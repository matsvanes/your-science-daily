@file:OptIn(ExperimentalMaterial3Api::class)

package dev.neuronews.android.ui.episodes

import androidx.compose.foundation.background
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
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.neuronews.android.playback.PlayerConnection
import dev.neuronews.android.ui.AppIcons
import dev.neuronews.android.ui.common.MessagePane
import dev.neuronews.android.ui.common.RatingBar
import dev.neuronews.android.ui.common.formatEpisodeDate
import dev.neuronews.android.ui.common.metaLine
import dev.neuronews.shared.model.Chapter
import dev.neuronews.shared.model.Episode
import dev.neuronews.shared.model.EpisodePaper
import dev.neuronews.shared.model.authorLine
import dev.neuronews.shared.model.formatDuration
import kotlin.math.roundToInt

@Composable
fun EpisodeDetailScreen(
    date: String,
    episode: Episode?,
    playerState: PlayerConnection.State,
    player: PlayerConnection,
    githubConfigured: Boolean,
    onRate: (EpisodePaper, Int) -> Unit,
    onBack: () -> Unit,
    onOpenSettings: () -> Unit,
) {
    val uriHandler = LocalUriHandler.current
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(formatEpisodeDate(date)) },
                navigationIcon = {
                    IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Back") }
                },
            )
        },
        contentWindowInsets = WindowInsets(0),
    ) { padding ->
        if (episode == null) {
            MessagePane("Episode not found", "It may not have loaded yet - go back and refresh.", Modifier.padding(padding))
            return@Scaffold
        }
        val isCurrent = playerState.episodeDate == date
        val audioLoaded = isCurrent && playerState.durationMs > 0 && playerState.error == null
        val currentChapter = if (audioLoaded) currentChapterIndex(episode.chapters, playerState.positionMs) else -1
        LazyColumn(Modifier.padding(padding).fillMaxSize()) {
            item(key = "player") {
                PlayerCard(
                    episode = episode,
                    state = playerState.takeIf { isCurrent },
                    speed = playerState.speed,
                    player = player,
                    githubConfigured = githubConfigured,
                    onOpenSettings = onOpenSettings,
                )
            }
            if (episode.chapters.isNotEmpty()) {
                item(key = "chapters-title") { SectionTitle("Chapters") }
                items(episode.chapters, key = { "chapter-${it.index}-${it.chapterId}" }) { chapter ->
                    ChapterRow(
                        chapter = chapter,
                        isCurrent = episode.chapters.indexOf(chapter) == currentChapter,
                        enabled = githubConfigured,
                        onClick = { player.play(episode.date, episode.title, chapter.startOffsetSeconds * 1000L) },
                    )
                }
            }
            if (episode.papers.isNotEmpty()) {
                item(key = "papers-title") { SectionTitle("Papers - rate what you heard") }
                items(episode.papers, key = { "paper-${it.paperKey}" }) { paper ->
                    PaperRow(paper, onOpen = { uriHandler.openUri(paper.url) }, onRate = { onRate(paper, it) })
                    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                }
            }
            item(key = "bottom-space") { Spacer(Modifier.height(24.dp)) }
        }
    }
}

/** Last chapter whose start is at or before the playhead. */
private fun currentChapterIndex(chapters: List<Chapter>, positionMs: Long): Int =
    chapters.indexOfLast { it.startOffsetSeconds * 1000L <= positionMs }

@Composable
private fun PlayerCard(
    episode: Episode,
    state: PlayerConnection.State?,
    speed: Float,
    player: PlayerConnection,
    githubConfigured: Boolean,
    onOpenSettings: () -> Unit,
) {
    Card(Modifier.fillMaxWidth().padding(16.dp)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(episode.title.ifBlank { "Episode" }, style = MaterialTheme.typography.titleMedium)
            Text("${episode.papers.size} papers", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (!githubConfigured) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Add a GitHub token to play episodes.", style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                    TextButton(onClick = onOpenSettings) { Text("Settings") }
                }
                return@Column
            }

            var dragFraction by remember(episode.date) { mutableStateOf<Float?>(null) }
            val duration = state?.durationMs ?: 0L
            val position = state?.positionMs ?: 0L
            if (state != null && duration > 0) {
                Slider(
                    value = dragFraction ?: (position.toFloat() / duration).coerceIn(0f, 1f),
                    onValueChange = { dragFraction = it },
                    onValueChangeFinished = {
                        dragFraction?.let { player.seekTo((it * duration).toLong()) }
                        dragFraction = null
                    },
                )
                Row {
                    val shown = dragFraction?.let { (it * duration).toLong() } ?: position
                    Text(formatDuration(shown / 1000), style = MaterialTheme.typography.labelMedium)
                    Spacer(Modifier.weight(1f))
                    Text("-" + formatDuration((duration - shown) / 1000), style = MaterialTheme.typography.labelMedium)
                }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly, verticalAlignment = Alignment.CenterVertically) {
                SkipButton(-30, player, enabled = state != null)
                SkipButton(-10, player, enabled = state != null)
                FilledIconButton(
                    onClick = { if (state != null) player.togglePlayPause() else player.play(episode.date, episode.title) },
                    modifier = Modifier.size(64.dp),
                    colors = IconButtonDefaults.filledIconButtonColors(),
                ) {
                    when {
                        state?.isLoading == true -> CircularProgressIndicator(Modifier.size(28.dp), strokeWidth = 3.dp, color = MaterialTheme.colorScheme.onPrimary)
                        state?.isPlaying == true -> Icon(AppIcons.Pause, contentDescription = "Pause", modifier = Modifier.size(36.dp))
                        else -> Icon(Icons.Filled.PlayArrow, contentDescription = "Play", modifier = Modifier.size(36.dp))
                    }
                }
                SkipButton(10, player, enabled = state != null)
                SkipButton(30, player, enabled = state != null)
            }
            SpeedControl(speed, onChange = player::setSpeed)
            state?.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
        }
    }
}

@Composable
private fun SkipButton(seconds: Int, player: PlayerConnection, enabled: Boolean) {
    val label = if (seconds < 0) "\u2212${-seconds}s" else "+${seconds}s"
    val description = if (seconds < 0) "Back ${-seconds} seconds" else "Forward $seconds seconds"
    TextButton(
        onClick = { player.seekBy(seconds * 1000L) },
        enabled = enabled,
        modifier = Modifier.semantics { contentDescription = description },
    ) {
        Text(label, style = MaterialTheme.typography.titleMedium)
    }
}

/** Speed in 5% steps between 75% and 125%, kept as whole percents so steps don't drift. */
@Composable
private fun SpeedControl(speed: Float, onChange: (Float) -> Unit) {
    val percent = (speed * 100).roundToInt()
    val step = (PlayerConnection.SPEED_STEP * 100).roundToInt()
    val min = (PlayerConnection.MIN_SPEED * 100).roundToInt()
    val max = (PlayerConnection.MAX_SPEED * 100).roundToInt()
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = { onChange((percent - step) / 100f) }, enabled = percent > min) {
            Icon(AppIcons.Remove, contentDescription = "Slower")
        }
        TextButton(onClick = { onChange(1f) }, enabled = percent != 100) {
            Text("Speed $percent%", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurface)
        }
        IconButton(onClick = { onChange((percent + step) / 100f) }, enabled = percent < max) {
            Icon(Icons.Filled.Add, contentDescription = "Faster")
        }
    }
}

@Composable
private fun SectionTitle(text: String) {
    Text(
        text,
        style = MaterialTheme.typography.titleSmall,
        fontWeight = FontWeight.SemiBold,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.padding(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 4.dp),
    )
}

@Composable
private fun ChapterRow(chapter: Chapter, isCurrent: Boolean, enabled: Boolean, onClick: () -> Unit) {
    val title = when {
        chapter.chapterId.startsWith("paper-") && chapter.paperTitle.isNotBlank() -> "${chapter.index}. ${chapter.paperTitle}"
        else -> chapter.title.ifBlank { chapter.paperTitle }
    }
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .then(if (isCurrent) Modifier.background(MaterialTheme.colorScheme.primaryContainer) else Modifier)
            .clickable(enabled = enabled, onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            formatDuration(chapter.startOffsetSeconds.toLong()),
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.primary,
            modifier = Modifier.width(56.dp),
        )
        Text(
            title,
            style = MaterialTheme.typography.bodyMedium,
            fontWeight = if (isCurrent) FontWeight.SemiBold else FontWeight.Normal,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun PaperRow(paper: EpisodePaper, onOpen: () -> Unit, onRate: (Int) -> Unit) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(verticalAlignment = Alignment.Top) {
            Text(paper.title, style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
            if (paper.url.isNotBlank()) {
                IconButton(onClick = onOpen, modifier = Modifier.size(32.dp)) {
                    Icon(AppIcons.OpenInNew, contentDescription = "Open paper", modifier = Modifier.size(18.dp))
                }
            }
        }
        val meta = metaLine(authorLine(paper.authors), paper.venue, paper.publishedAt)
        if (meta.isNotEmpty()) Text(meta, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        RatingBar(rating = paper.rating?.roundToInt(), onRate = onRate, starSize = 24)
    }
}
