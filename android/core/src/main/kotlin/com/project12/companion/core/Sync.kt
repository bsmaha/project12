package com.project12.companion.core

import java.io.IOException
import java.time.Clock
import java.time.Duration
import java.time.Instant

/** Reads Health Connect. The app implements it with the Health Connect client; tests use fakes. */
fun interface HealthSource {
    /** Records of the given kinds only. A kind the phone has no data for simply returns nothing. */
    fun read(from: Instant, to: Instant, kinds: Set<String>): List<HealthRecord>
}

/** Writes Project12 workouts to Health Connect. Health Connect upserts by clientRecordId and keeps the higher
 * clientRecordVersion, so writing the same version twice never makes a second record. */
interface WorkoutSink {
    fun upsert(workouts: List<OutgoingWorkout>)
    fun delete(clientRecordIds: List<String>)

    /** Remove the workouts this app wrote with exactly these clientRecordIds (one account's), on this phone; never
     * anything else this app or another app wrote. Returns how many were removed. */
    fun removeOwn(clientRecordIds: Collection<String>): Int
}

/** Where the companion keeps its settings (app-private storage on the phone). */
interface Store {
    var serverUrl: String
    var token: String?
    var lastSyncedUntil: Instant?
    var accountId: String?

    /** clientRecordId -> version this phone has written, per account, so two accounts are never mixed. */
    fun written(account: String): Map<String, Long>
    fun saveWritten(account: String, versions: Map<String, Long>)
    fun forgetWritten(account: String)
}

/** What this phone may do right now: Health Connect permissions granted, per category. */
data class Access(val read: Set<String>, val write: Boolean)

sealed interface SyncOutcome {
    data class Done(
        val read: Int, val created: Int, val updated: Int, val unchanged: Int, val rejected: Int,
        val written: Int = 0, val removed: Int = 0,
        /** Chosen on the website but not allowed in Health Connect on this phone: skipped, the rest synced. */
        val needsPermission: Set<String> = emptySet(),
        val writeNeedsPermission: Boolean = false,
        /** Reading worked; writing failed and will be retried at the next sync. */
        val writeError: String? = null,
    ) : SyncOutcome
    data object NotConnected : SyncOutcome
    data object Disconnected : SyncOutcome
    data class Failed(val message: String) : SyncOutcome
}

/**
 * One sync, started by the user, by opening the app, or in the background. Two halves:
 *
 * Read: the categories the member chose on the website AND allowed in Health Connect, from the last successful sync
 * (minus an overlap, so late records are picked up) but never more than [maxDays] back. The server is idempotent, so
 * a retry is safe; the "synced until" mark only moves after every batch was accepted.
 *
 * Write: if the member chose it and allowed it, the website lists every Project12 workout with a stable id and a
 * version; only versions newer than what this phone already wrote for this account are written or deleted. A record
 * the member deleted in Health Connect is therefore not re-created unless the workout changes in Project12 later.
 * A failed write is not remembered, so the next sync retries it.
 */
class SyncEngine(
    private val source: HealthSource,
    private val store: Store,
    private val sink: WorkoutSink? = null,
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
        val p = api(store.serverUrl).pair(code.trim(), deviceName)
        store.token = p.token
        store.accountId = p.accountId // what was written for another account stays that account's
        store.lastSyncedUntil = null
    }

    fun preferences(): Preferences? = store.token?.let { api(store.serverUrl).preferences(it) }

    fun setPreferences(read: Set<String>, writeWorkouts: Boolean): Preferences? =
        store.token?.let { api(store.serverUrl).setPreferences(it, read, writeWorkouts) }

    fun sync(access: Access): SyncOutcome {
        val token = store.token ?: return SyncOutcome.NotConnected
        val (from, to) = window()
        return try {
            val client = api(store.serverUrl)
            val account = store.accountId ?: client.accountId(token).also { store.accountId = it }
            val prefs = client.preferences(token)
            val kinds = prefs.read intersect access.read
            val records = if (kinds.isEmpty()) emptyList() else
                source.read(from, to, kinds).filter { it.kind in kinds }.distinctBy { it.kind to it.id }
            var created = 0; var updated = 0; var unchanged = 0; var rejected = 0
            for (chunk in records.chunked(Payload.MAX_BATCH)) {
                val r = client.upload(token, chunk)
                created += r.created; updated += r.updated; unchanged += r.unchanged; rejected += r.rejected
            }
            store.lastSyncedUntil = to
            var written = 0; var removed = 0; var writeError: String? = null
            val out = sink
            if (prefs.writeWorkouts && access.write && out != null) {
                try {
                    val outbox = client.workouts(token)
                    if (outbox.enabled) {
                        val known = store.written(account).toMutableMap()
                        val todo = outbox.workouts.filter { it.version > (known[it.clientRecordId] ?: 0L) }
                        val (gone, live) = todo.partition { it.deleted }
                        if (live.isNotEmpty()) {
                            out.upsert(live)
                            live.forEach { known[it.clientRecordId] = it.version }
                            store.saveWritten(account, known)
                        }
                        if (gone.isNotEmpty()) {
                            out.delete(gone.map { it.clientRecordId })
                            gone.forEach { known[it.clientRecordId] = it.version }
                            store.saveWritten(account, known)
                        }
                        written = live.size; removed = gone.size
                    }
                } catch (e: Unauthorized) {
                    throw e
                } catch (e: Exception) { // Health Connect or network: keep what was read, retry the writes next time
                    writeError = e.message ?: e.javaClass.simpleName
                }
            }
            SyncOutcome.Done(records.size, created, updated, unchanged, rejected, written, removed,
                needsPermission = prefs.read - access.read,
                writeNeedsPermission = prefs.writeWorkouts && !access.write, writeError = writeError)
        } catch (e: Unauthorized) {
            store.token = null
            SyncOutcome.Disconnected
        } catch (e: IOException) {
            SyncOutcome.Failed(e.message ?: "Network error. Nothing was lost; try again later.")
        }
    }

    /**
     * Remove this account's Project12 workouts from Health Connect on this phone and stop writing new ones: the ids
     * this phone wrote for the account, plus every id the website ever issued to it (so a reinstall loses nothing).
     * Workouts written for another account, and records of other apps, are never touched. Turns writing off on the
     * website too when it can be reached; returns how many records were removed and whether the website was told.
     */
    fun removeProject12Workouts(): Pair<Int, Boolean> {
        val s = sink ?: return 0 to false
        val account = store.accountId ?: return 0 to false
        val token = store.token
        val issued = token?.let { t -> runCatching { api(store.serverUrl).workouts(t).ids }.getOrNull() } ?: emptyList()
        val n = s.removeOwn(store.written(account).keys + issued)
        store.forgetWritten(account)
        val told = token?.let { t -> runCatching { api(store.serverUrl).setPreferences(t, writeWorkouts = false) }.isSuccess } ?: false
        return n to told
    }

    /** Forget the token on this phone; tell the website too when it can be reached. Data on the website stays until
     * the user deletes it there; workouts already in Health Connect stay until removed with removeProject12Workouts. */
    fun disconnect() {
        val token = store.token ?: return
        store.token = null
        store.lastSyncedUntil = null
        runCatching { api(store.serverUrl).disconnect(token) }
    }
}
