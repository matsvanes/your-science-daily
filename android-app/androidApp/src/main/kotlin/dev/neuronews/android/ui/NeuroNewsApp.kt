package dev.neuronews.android.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material.icons.filled.Person
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.NavHostController
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import dev.neuronews.android.AppContainer
import dev.neuronews.android.ui.episodes.EpisodeDetailScreen
import dev.neuronews.android.ui.episodes.EpisodesScreen
import dev.neuronews.android.ui.episodes.EpisodesViewModel
import dev.neuronews.android.ui.profile.ProfileScreen
import dev.neuronews.android.ui.profile.ProfileViewModel
import dev.neuronews.android.ui.readinglist.ReadingListScreen
import dev.neuronews.android.ui.readinglist.ReadingListViewModel
import dev.neuronews.android.ui.settings.SettingsScreen
import dev.neuronews.android.ui.settings.SettingsViewModel
import kotlinx.coroutines.flow.merge

private object Routes {
    const val READING = "reading"
    const val EPISODES = "episodes"
    const val EPISODE = "episode/{date}"
    const val PROFILE = "profile"
    const val SETTINGS = "settings"
    fun episode(date: String) = "episode/$date"
}

private data class Tab(val route: String, val label: String, val icon: ImageVector)

private val Tabs = listOf(
    Tab(Routes.READING, "Reading list", Icons.AutoMirrored.Filled.List),
    Tab(Routes.EPISODES, "Episodes", AppIcons.Headphones),
    Tab(Routes.PROFILE, "Profile", Icons.Filled.Person),
    Tab(Routes.SETTINGS, "Settings", Icons.Filled.Settings),
)

@Composable
fun NeuroNewsApp(container: AppContainer) {
    val navController = rememberNavController()
    val settings by container.settings.collectAsStateWithLifecycle()
    val playerState by container.player.state.collectAsStateWithLifecycle()
    val progress by container.player.progress.collectAsStateWithLifecycle()
    val downloaded by container.downloads.downloaded.collectAsStateWithLifecycle()

    // Activity-scoped (created outside the NavHost), so each tab keeps its
    // loaded data when you switch between them.
    val readingVm: ReadingListViewModel = viewModel(factory = viewModelFactory { initializer { ReadingListViewModel(container) } })
    val episodesVm: EpisodesViewModel = viewModel(factory = viewModelFactory { initializer { EpisodesViewModel(container) } })
    val settingsVm: SettingsViewModel = viewModel(factory = viewModelFactory { initializer { SettingsViewModel(container) } })
    val profileVm: ProfileViewModel = viewModel(factory = viewModelFactory { initializer { ProfileViewModel(container) } })

    val snackbar = remember { SnackbarHostState() }
    LaunchedEffect(Unit) {
        merge(readingVm.messages, episodesVm.messages, settingsVm.messages, profileVm.messages).collect { snackbar.showSnackbar(it) }
    }

    // First run (nothing saved yet) starts on Settings.
    val startRoute = remember { if (settings.isDashboardConfigured) Routes.READING else Routes.SETTINGS }
    val backStackEntry by navController.currentBackStackEntryAsState()
    val currentRoute = backStackEntry?.destination?.route
    val openEpisodeDate = backStackEntry?.arguments?.getString("date")?.takeIf { currentRoute == Routes.EPISODE }

    Scaffold(
        snackbarHost = { SnackbarHost(snackbar) },
        bottomBar = {
            Column {
                // The detail screen for the playing episode has full controls already.
                if (playerState.episodeDate != null && openEpisodeDate != playerState.episodeDate) {
                    MiniPlayer(
                        state = playerState,
                        onToggle = container.player::togglePlayPause,
                        onOpen = { playerState.episodeDate?.let { navController.navigate(Routes.episode(it)) } },
                    )
                }
                NavigationBar {
                    for (tab in Tabs) {
                        val selected = currentRoute == tab.route ||
                            (tab.route == Routes.EPISODES && currentRoute == Routes.EPISODE)
                        NavigationBarItem(
                            selected = selected,
                            onClick = { navController.navigateToTab(tab.route) },
                            icon = { Icon(tab.icon, contentDescription = null) },
                            label = { Text(tab.label) },
                        )
                    }
                }
            }
        },
        contentWindowInsets = WindowInsets(0),
    ) { padding ->
        NavHost(
            navController = navController,
            startDestination = startRoute,
            modifier = Modifier.padding(padding).consumeWindowInsets(padding),
        ) {
            composable(Routes.READING) {
                val state by readingVm.state.collectAsStateWithLifecycle()
                ReadingListScreen(state, readingVm, onOpenSettings = { navController.navigateToTab(Routes.SETTINGS) })
            }
            composable(Routes.EPISODES) {
                val state by episodesVm.state.collectAsStateWithLifecycle()
                EpisodesScreen(
                    state = state,
                    viewModel = episodesVm,
                    playerState = playerState,
                    progress = progress,
                    downloaded = downloaded,
                    githubConfigured = settings.isGithubConfigured,
                    onOpenEpisode = { navController.navigate(Routes.episode(it)) },
                    onPlay = { episode ->
                        if (playerState.episodeDate == episode.date) container.player.togglePlayPause()
                        else container.player.play(episode.date, episode.title)
                    },
                    onOpenSettings = { navController.navigateToTab(Routes.SETTINGS) },
                )
            }
            composable(Routes.EPISODE) { entry ->
                val date = entry.arguments?.getString("date").orEmpty()
                val state by episodesVm.state.collectAsStateWithLifecycle()
                EpisodeDetailScreen(
                    date = date,
                    episode = state.episode(date),
                    playerState = playerState,
                    player = container.player,
                    githubConfigured = settings.isGithubConfigured,
                    onRate = { paper, rating -> episodesVm.ratePaper(date, paper, rating) },
                    onBack = { navController.popBackStack() },
                    onOpenSettings = { navController.navigateToTab(Routes.SETTINGS) },
                )
            }
            composable(Routes.PROFILE) {
                val state by profileVm.state.collectAsStateWithLifecycle()
                ProfileScreen(state, profileVm, onOpenSettings = { navController.navigateToTab(Routes.SETTINGS) })
            }
            composable(Routes.SETTINGS) {
                val state by settingsVm.state.collectAsStateWithLifecycle()
                SettingsScreen(
                    state = state,
                    viewModel = settingsVm,
                    onFirstSave = { navController.navigateToTab(Routes.READING) },
                )
            }
        }
    }
}

private fun NavHostController.navigateToTab(route: String) {
    navigate(route) {
        popUpTo(graph.findStartDestination().id) { saveState = true }
        launchSingleTop = true
        restoreState = true
    }
}
