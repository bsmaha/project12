package com.project12.companion.core

import java.io.IOException
import java.time.Clock
import java.time.Duration
import java.time.Instant
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

/** Reads Health Connect. The app implements it with the Health Connect client; tests use fakes. */
fun interface HealthSource {
    /** Records of the given kinds only. A kind the phone has no data for returns nothing; a kind that can't be read
     * (permission revoked, Health Connect error) throws. The engine reads one kind per call. */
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

/**
 * The website this phone is paired with: its origin, the bearer token it issued and the account the token belongs
 * to. Saved and replaced only as a whole, and only after pairing succeeded, so a token is never sent anywhere but
 * the origin that issued it. [accountId] is null only for phones paired by the first companion version.
 */
data class Binding(val origin: String, val token: String, val accountId: String?) {
    /** Key for everything this phone keeps per account on a website: sync positions, written versions, write-off. */
    val scope: String get() = "$origin|${accountId ?: "?"}"
}

/** Where the companion keeps its settings (app-private storage on the phone). Each write is durable when it returns. */
interface Store {
    /** The address last typed into the app; only used to pair. Calls always go to [binding]'s origin. */
    var serverUrl: String
    var binding: Binding?

    /** Per category: everything up to this instant was read and accepted by the website. */
    fun cursors(scope: String): Map<String, Instant>
    fun saveCursors(scope: String, cursors: Map<String, Instant>)

    /** clientRecordId -> version this phone has written for one account on one website. */
    fun written(scope: String): Map<String, Long>
    fun saveWritten(scope: String, versions: Map<String, Long>)
    fun forgetWritten(scope: String)

    /** Set when Project12 workouts were removed on this phone but the website hasn't confirmed writing is off yet:
     * nothing is written while it is set, and each sync tells the website again. */
    fun writeOffPending(scope: String): Boolean
    fun setWriteOffPending(scope: String, on: Boolean)
}

/** What this phone may do right now: Health Connect permissions granted, per category. */
data class Access(val read: Set<String>, val write: Boolean)

sealed interface SyncOutcome {
    data class Done(
        val read: Int, val created: Int, val updated: Int, val unchanged: Int, val rejected: Int,
        val written: Int = 0, val removed: Int = 0,
        /** Chosen on the website but not allowed in Health Connect on this phone: skipped, the rest synced. */
        val needsPermission: Set<String> = emptySet(),
        /** Allowed, but reading them failed this time; retried next sync from where they were. */
        val readFailed: Set<String> = emptySet(),
        val writeNeedsPermission: Boolean = false,
        /** Reading worked; writing failed and will be retried at the next sync. */
        val writeError: String? = null,
    ) : SyncOutcome
    data object NotConnected : SyncOutcome
    data object Disconnected : SyncOutcome
    data class Failed(val message: String) : SyncOutcome
}

/**
 * Pairing, preferences, syncs (foreground and background), removal and disconnect each run alone: one lock for the
 * whole process, whichever engine instance runs them, so a stale operation never sees or changes a newer binding.
 */
object Operations {
    val lock = ReentrantLock()
}

/**
 * The companion's operations. Each one takes one [Binding] snapshot and uses only it; anything it saves afterwards is
 * saved only if that binding is still the current one.
 *
 * Read: the categories the member chose on the website AND allowed in Health Connect, each from its own position
 * (minus an overlap, so late records are picked up), never more than [maxDays] back. A category's position moves only
 * when it was read and every record of it was accepted, so a category turned on or allowed later gets its full
 * [maxDays], and a failed read or a rejected record is tried again. The server is idempotent, so re-sending is safe.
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
    private fun <T> exclusive(block: () -> T): T = Operations.lock.withLock(block)

    /** Save [next] only if [expected] is still the binding (always true under the lock; kept as a guard). */
    private fun swap(expected: Binding, next: Binding?): Boolean =
        (store.binding == expected).also { if (it) store.binding = next }

    private fun current(b: Binding) = store.binding == b

    /** Where reading [kind] starts this time. */
    fun from(scope: String, kind: String, now: Instant = clock.instant()): Instant {
        val floor = now.minus(Duration.ofDays(maxDays))
        val c = store.cursors(scope)[kind]?.minus(overlap) ?: return floor
        return if (c.isAfter(floor)) c else floor
    }

    /** Pair with a one-time code. The old binding stays in place unless this succeeds. */
    fun pair(origin: String, code: String, deviceName: String) = exclusive {
        val base = origin.trim().trimEnd('/')
        val p = api(base).pair(code.trim(), deviceName) // throws: nothing changed
        store.binding = Binding(base, p.token, p.accountId)
        store.serverUrl = base
    }

    /** The website's choices, or null when not paired. */
    fun preferences(): Preferences? = exclusive {
        val b = store.binding ?: return@exclusive null
        api(b.origin).preferences(b.token)
    }

    /** Save choices on the website. Turning writing on here is the explicit re-enable after a removal. */
    fun setPreferences(read: Set<String>, writeWorkouts: Boolean): Preferences? = exclusive {
        val b = store.binding ?: return@exclusive null
        val p = api(b.origin).setPreferences(b.token, read, writeWorkouts)
        // Either the website now has writing off (what a pending removal waited for), or the member turned it on again.
        if (current(b) && b.accountId != null && p.writeWorkouts == writeWorkouts) store.setWriteOffPending(b.scope, false)
        p
    }

    /** True while a removal on this phone waits for the website to confirm writing is off. */
    fun writeOffPending(): Boolean = exclusive {
        store.binding?.let { b -> b.accountId != null && store.writeOffPending(b.scope) } ?: false
    }

    fun sync(access: Access): SyncOutcome = exclusive { syncLocked(access) }

    private fun syncLocked(access: Access): SyncOutcome {
        val start = store.binding ?: return SyncOutcome.NotConnected
        var b = start
        return try {
            val client = api(b.origin)
            if (b.accountId == null) {
                val learned = b.copy(accountId = client.accountId(b.token))
                if (!swap(b, learned)) return SyncOutcome.NotConnected
                b = learned
            }
            val scope = b.scope
            var prefs = client.preferences(b.token)
            if (store.writeOffPending(scope)) { // a removal the website hasn't heard about yet
                if (prefs.writeWorkouts) prefs = client.setPreferences(b.token, writeWorkouts = false)
                if (!prefs.writeWorkouts && current(b)) store.setWriteOffPending(scope, false)
            }

            // Read, one category at a time.
            val now = clock.instant()
            val kinds = Kinds.READ.filter { it in prefs.read && it in access.read }
            val records = mutableListOf<HealthRecord>()
            val readOk = mutableSetOf<String>()
            val readFailed = mutableSetOf<String>()
            for (k in kinds) {
                try {
                    records += source.read(from(scope, k, now), now, setOf(k)).filter { it.kind == k }.distinctBy { it.id }
                    readOk += k
                } catch (e: Exception) {
                    if (e is InterruptedException) throw e
                    readFailed += k
                }
            }
            var created = 0; var updated = 0; var unchanged = 0; var rejected = 0
            val rejectedKinds = mutableSetOf<String>()
            for (chunk in records.chunked(Payload.MAX_BATCH)) {
                val r = client.upload(b.token, chunk)
                created += r.created; updated += r.updated; unchanged += r.unchanged; rejected += r.rejected
                r.rejectedIndexes.mapNotNullTo(rejectedKinds) { chunk.getOrNull(it)?.kind }
            }
            if (current(b)) store.saveCursors(scope, store.cursors(scope) + (readOk - rejectedKinds).associateWith { now })

            // Write.
            var written = 0; var removed = 0; var writeError: String? = null
            val out = sink
            if (prefs.writeWorkouts && access.write && out != null && !store.writeOffPending(scope)) {
                try {
                    val outbox = client.workouts(b.token)
                    if (outbox.enabled && current(b)) {
                        val known = store.written(scope).toMutableMap()
                        val todo = outbox.workouts.filter { it.version > (known[it.clientRecordId] ?: 0L) }
                        val (gone, live) = todo.partition { it.deleted }
                        if (live.isNotEmpty()) {
                            out.upsert(live)
                            live.forEach { known[it.clientRecordId] = it.version }
                            store.saveWritten(scope, known)
                        }
                        if (gone.isNotEmpty()) {
                            out.delete(gone.map { it.clientRecordId })
                            gone.forEach { known[it.clientRecordId] = it.version }
                            store.saveWritten(scope, known)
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
                needsPermission = prefs.read - access.read, readFailed = readFailed,
                writeNeedsPermission = prefs.writeWorkouts && !access.write && !store.writeOffPending(scope),
                writeError = writeError)
        } catch (e: Unauthorized) {
            swap(b, null)
            SyncOutcome.Disconnected
        } catch (e: IOException) {
            SyncOutcome.Failed(e.message ?: "Network error. Nothing was lost; try again later.")
        }
    }

    /**
     * Remove this account's Project12 workouts from Health Connect on this phone and stop writing them. Writing is
     * stopped on this phone first and stays stopped until the website confirms it is off, or until the member turns
     * it on again; so a lost connection never brings the workouts back. Removes the ids this phone wrote for the
     * account plus every id the website ever issued to it (so a reinstall loses nothing). Workouts written for
     * another account, and records of other apps, are never touched. Returns how many records were removed and
     * whether the website was told.
     */
    fun removeProject12Workouts(): Pair<Int, Boolean> = exclusive {
        val s = sink ?: return@exclusive 0 to false
        val b = store.binding ?: return@exclusive 0 to false
        val scope = b.accountId?.let { b.scope } ?: return@exclusive 0 to false // nothing was ever written for it
        store.setWriteOffPending(scope, true)
        val client = api(b.origin)
        val issued = runCatching { client.workouts(b.token).ids }.getOrDefault(emptyList())
        val n = s.removeOwn(store.written(scope).keys + issued)
        store.forgetWritten(scope)
        val told = runCatching { !client.setPreferences(b.token, writeWorkouts = false).writeWorkouts }.getOrDefault(false)
        if (told && current(b)) store.setWriteOffPending(scope, false)
        n to told
    }

    /** Forget the binding on this phone; tell the website too when it can be reached. Data on the website stays until
     * the member deletes it there; workouts already in Health Connect stay until removed with removeProject12Workouts. */
    fun disconnect() = exclusive {
        val b = store.binding ?: return@exclusive
        swap(b, null)
        runCatching { api(b.origin).disconnect(b.token) }
    }
}
