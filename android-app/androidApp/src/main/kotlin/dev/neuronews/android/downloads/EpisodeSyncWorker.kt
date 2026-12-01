package dev.neuronews.android.downloads

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import dev.neuronews.android.appContainer
import dev.neuronews.shared.api.ApiResult
import java.util.concurrent.TimeUnit

/**
 * Runs every few hours in the background (and whenever the app opens):
 * downloads new episodes, deletes finished ones, and - on the periodic
 * runs - refreshes the saved episode list, so opening the app shows
 * today's episode without waiting for the dashboard to wake up.
 */
class EpisodeSyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val container = applicationContext.appContainer
        if (inputData.getBoolean(KEY_REFRESH_LIST, false)) container.refreshSavedEpisodes()
        return when (container.downloads.sync()) {
            is ApiResult.Success -> Result.success()
            is ApiResult.Failure -> if (runAttemptCount < MAX_RETRIES) Result.retry() else Result.failure()
        }
    }

    companion object {
        private const val KEY_REFRESH_LIST = "refresh_list"
        private const val MAX_RETRIES = 3
        private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

        /** The background schedule - safe to call on every start (keeps an existing one). */
        fun schedule(context: Context) {
            val request = PeriodicWorkRequestBuilder<EpisodeSyncWorker>(4, TimeUnit.HOURS)
                .setConstraints(online)
                .setInputData(workDataOf(KEY_REFRESH_LIST to true))
                .build()
            WorkManager.getInstance(context).enqueueUniquePeriodicWork("episode-sync", ExistingPeriodicWorkPolicy.KEEP, request)
        }

        /** A sync right now, e.g. when the app opens (the app refreshes the list itself then). */
        fun runNow(context: Context) {
            val request = OneTimeWorkRequestBuilder<EpisodeSyncWorker>().setConstraints(online).build()
            WorkManager.getInstance(context).enqueueUniqueWork("episode-sync-now", ExistingWorkPolicy.KEEP, request)
        }
    }
}
