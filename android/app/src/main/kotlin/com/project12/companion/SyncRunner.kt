package com.project12.companion

import android.content.Context
import androidx.health.connect.client.HealthConnectClient
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.project12.companion.core.Access
import com.project12.companion.core.SyncEngine
import com.project12.companion.core.SyncOutcome
import java.time.Instant
import java.util.concurrent.TimeUnit

/** One place that turns granted Health Connect permissions into a sync, for the screen and the background worker. */
object SyncRunner {
    fun client(context: Context): HealthConnectClient? =
        if (HealthConnectClient.getSdkStatus(context) == HealthConnectClient.SDK_AVAILABLE) HealthConnectClient.getOrCreate(context) else null

    fun engine(context: Context, client: HealthConnectClient): SyncEngine {
        val source = HealthConnectSource(client)
        return SyncEngine(source, PrefsStore(context), HealthConnectSink(client, source))
    }

    /** Permissions are checked before every sync: the member can revoke any of them at any time. In the background,
     * reading needs Health Connect's separate background permission; without it only writing happens. */
    suspend fun access(client: HealthConnectClient, background: Boolean): Access {
        val granted = client.permissionController.getGrantedPermissions()
        val canRead = !background || BACKGROUND_READ in granted
        return Access(if (canRead) READ_PERMISSION.filterValues { it in granted }.keys else emptySet(), WRITE_WORKOUTS in granted)
    }

    suspend fun run(context: Context, background: Boolean): String {
        val c = client(context) ?: return "Health Connect is not available on this phone."
        val outcome = engine(context, c).sync(access(c, background))
        val text = describe(outcome)
        PrefsStore(context).lastResult = "${Instant.now()}: $text"
        return text
    }

    fun describe(r: SyncOutcome): String = when (r) {
        is SyncOutcome.Done -> buildList {
            add("Sent ${r.read} records: ${r.created} new, ${r.updated} changed, ${r.unchanged} already there" +
                if (r.rejected > 0) ", ${r.rejected} not accepted." else ".")
            if (r.written > 0 || r.removed > 0) add("Health Connect: ${r.written} Project12 workouts added or updated, ${r.removed} removed.")
            if (r.needsPermission.isNotEmpty()) add("Not allowed on this phone yet: ${r.needsPermission.joinToString { LABELS[it] ?: it }}.")
            if (r.readFailed.isNotEmpty()) add("Couldn't read ${r.readFailed.joinToString { LABELS[it] ?: it }} this time; tried again next sync.")
            if (r.writeNeedsPermission) add("Allow Project12 to add workouts in Health Connect to write them.")
            r.writeError?.let { add("Adding workouts failed ($it). It will be retried at the next sync.") }
        }.joinToString("\n")
        SyncOutcome.NotConnected -> "Connect this phone first."
        SyncOutcome.Disconnected -> "The website no longer accepts this phone. Connect it again with a new code."
        is SyncOutcome.Failed -> "Sync failed: ${r.message}"
    }

    fun schedule(context: Context, on: Boolean) {
        val wm = WorkManager.getInstance(context)
        if (!on) { wm.cancelUniqueWork(WORK); return }
        val req = PeriodicWorkRequestBuilder<SyncWorker>(6, TimeUnit.HOURS)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()).build()
        wm.enqueueUniquePeriodicWork(WORK, ExistingPeriodicWorkPolicy.UPDATE, req)
    }

    private const val WORK = "project12-sync"
    val LABELS = mapOf("sleep" to "sleep", "resting_hr" to "resting heart rate", "hrv" to "HRV", "weight" to "weight",
        "steps" to "steps", "heart_rate" to "heart rate", "exercise" to "other workouts")
}

/** Background sync, only when the member turned it on. Failures are retried by the next run, not in a loop. */
class SyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        if (!PrefsStore(applicationContext).backgroundSync) return Result.success()
        SyncRunner.run(applicationContext, background = true)
        return Result.success()
    }
}
