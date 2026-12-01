package dev.neuronews.android

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import dev.neuronews.android.downloads.EpisodeSyncWorker
import dev.neuronews.android.ui.NeuroNewsApp
import dev.neuronews.android.ui.theme.NeuroNewsTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        val container = appContainer
        setContent {
            NeuroNewsTheme {
                NeuroNewsApp(container)
            }
        }
    }

    // The MediaController only needs to exist while the UI is visible;
    // playback itself carries on in PlaybackService either way.
    override fun onStart() {
        super.onStart()
        appContainer.player.connect()
        EpisodeSyncWorker.runNow(this)
    }

    override fun onStop() {
        appContainer.player.release()
        super.onStop()
    }
}
