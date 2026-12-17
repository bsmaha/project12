package com.project12.companion.core

import java.io.IOException
import java.time.Clock
import java.time.Duration
import java.time.Instant

/** Reads Health Connect. The app implements it with the Health Connect client; tests use fakes. */
fun interface HealthSource {
    fun read(from: Instant, to: Instant): List<HealthRecord>
}

/** Where the companion keeps its settings (app-private storage on the phone). */
interface Store {
    var serverUrl: String
    var token: String?
    var lastSyncedUntil: Instant?
}

sealed interface SyncOutcome {
    data class Done(val read: Int, val created: Int, val updated: Int, val unchanged: Int, val rejected: Int) : SyncOutcome
    data object NotConnected : SyncOutcome
    data object Disconnected : SyncOutcome
    data class Failed(val message: String) : SyncOutcome
}

/**
 * One manual sync, started by the user. Reads from the last successful sync (minus an overlap, so late-arriving
 * records are picked up) but never more than [maxDays] back, which is also Health Connect's default history limit
 * for a newly granted app. Uploads in batches. The server is idempotent, so a retry after a failure is safe; the
 * "synced until" mark only moves after every batch was accepted.
 */
class SyncEngine(
    private val source: HealthSource,
    private val store: Store,
    private val api: (String) -> Project12Api = { Project12Api(it) },
    private val clock: Clock = Clock.systemUTC(),
    private val maxDays: Long = 30,
    private val overlap: Duration = Duration.ofDays(2),
) {
    fun window(now: Instant = clock.instant()): Pair<Instant, Instant> {
        val floor = now.minus(Duration.ofDays(maxDays))
        val from = store.lastSyncedUntil?.minus(overlap)?.let { if (it.isAfter(floor)) it else floor } ?: floor
        return from to now
    }

    fun pair(code: String, deviceName: String) {
        store.token = api(store.serverUrl).pair(code.trim(), deviceName)
        store.lastSyncedUntil = null
    }

    fun sync(): SyncOutcome {
        val token = store.token ?: return SyncOutcome.NotConnected
        val (from, to) = window()
        return try {
            val records = source.read(from, to).distinctBy { it::class to it.id }
            var created = 0; var updated = 0; var unchanged = 0; var rejected = 0
            val client = api(store.serverUrl)
            for (chunk in records.chunked(Payload.MAX_BATCH)) {
                val r = client.upload(token, chunk)
                created += r.created; updated += r.updated; unchanged += r.unchanged; rejected += r.rejected
            }
            store.lastSyncedUntil = to
            SyncOutcome.Done(records.size, created, updated, unchanged, rejected)
        } catch (e: Unauthorized) {
            store.token = null
            SyncOutcome.Disconnected
        } catch (e: IOException) {
            SyncOutcome.Failed(e.message ?: "Network error. Nothing was lost; try again later.")
        }
    }

    /** Forget the token on this phone; tell the website too when it can be reached. Data on the website stays until
     * the user deletes it there. */
    fun disconnect() {
        val token = store.token ?: return
        store.token = null
        store.lastSyncedUntil = null
        runCatching { api(store.serverUrl).disconnect(token) }
    }
}
