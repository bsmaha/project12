package com.project12.companion.core

import com.sun.net.httpserver.HttpServer
import org.json.JSONArray
import org.json.JSONObject
import java.net.InetSocketAddress
import java.time.Clock
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Mock data only: a fake Project12 server on loopback and an in-memory Health Connect. */
class CoreTest {
    private val now = Instant.parse("2026-12-17T08:00:00Z")

    private class MovableClock(var t: Instant) : Clock() {
        override fun getZone(): ZoneId = ZoneOffset.UTC
        override fun withZone(zone: ZoneId?) = this
        override fun instant() = t
    }
    private val clock = MovableClock(now)

    private val requests = mutableListOf<Triple<String, String?, JSONObject>>()
    /** The website's choices; a POST to preferences changes them, as the real one does. */
    private var prefs = """{"read":["sleep","resting_hr"],"write_workouts":false,"ai":[]}"""
    private var prefsDown = false
    private var outbox = """{"enabled":true,"workouts":[]}"""
    private var account = "acct-a"
    private var rejectIndexes: List<Int> = emptyList()
    private var answer: (String, JSONObject) -> Pair<Int, String> = { path, body ->
        when (path) {
            "/api/v1/devices/pair" -> 201 to """{"token":"p12d_$account","device":{"id":1,"name":"t"},"account":{"id":"$account"}}"""
            "/api/v1/health/samples" -> 200 to """{"received":1,"created":1,"updated":0,"unchanged":0,"rejected":${
                JSONArray(rejectIndexes.map { JSONObject().put("index", it).put("reason", "out of range") })}}"""
            "/api/v1/health/status" -> 200 to """{"account":{"id":"$account"}}"""
            "/api/v1/health/preferences" -> if (prefsDown) 503 to """{"error":{"code":"x","message":"Unreachable."}}""" else {
                if (body.has("write_workouts")) prefs = JSONObject(prefs).put("write_workouts", body.getBoolean("write_workouts")).toString()
                if (body.has("read")) prefs = JSONObject(prefs).put("read", body.getJSONArray("read")).toString()
                200 to prefs
            }
            "/api/v1/health/workouts" -> 200 to outbox
            else -> 200 to """{"disconnected":true}"""
        }
    }
    private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
        executor = Executors.newCachedThreadPool()
        createContext("/") { ex ->
            val body = JSONObject(ex.requestBody.bufferedReader().readText().ifEmpty { "{}" })
            synchronized(requests) { requests += Triple(ex.requestURI.path, ex.requestHeaders.getFirst("Authorization"), body) }
            val (status, text) = answer(ex.requestURI.path, body)
            val bytes = text.toByteArray()
            ex.sendResponseHeaders(status, bytes.size.toLong())
            ex.responseBody.use { it.write(bytes) }
        }
        start()
    }
    private val origin = "http://127.0.0.1:${server.address.port}"
    private fun scope(acct: String) = "$origin|$acct"

    private val store = object : Store {
        override var serverUrl = origin
        override var binding: Binding? = null
        val cursors = mutableMapOf<String, Map<String, Instant>>()
        val versions = mutableMapOf<String, Map<String, Long>>()
        val writeOff = mutableSetOf<String>()
        override fun cursors(scope: String) = cursors[scope] ?: emptyMap()
        override fun saveCursors(scope: String, cursors: Map<String, Instant>) { this.cursors[scope] = cursors.toMap() }
        override fun written(scope: String) = versions[scope] ?: emptyMap()
        override fun saveWritten(scope: String, versions: Map<String, Long>) { this.versions[scope] = versions.toMap() }
        override fun forgetWritten(scope: String) { versions.remove(scope) }
        override fun writeOffPending(scope: String) = scope in writeOff
        override fun setWriteOffPending(scope: String, on: Boolean) { if (on) writeOff += scope else writeOff -= scope }
    }

    private fun bind(acct: String? = "acct-a", token: String = "p12d_test") { store.binding = Binding(origin, token, acct) }

    /** An in-memory Health Connect: clientRecordId -> version, with Health Connect's keep-the-higher-version rule. */
    private inner class FakeHealthConnect : WorkoutSink {
        val records = mutableMapOf<String, Long>()
        val otherApps = mutableSetOf("samsung-run-1")
        var upserts = 0
        var failNext = false
        override fun upsert(workouts: List<OutgoingWorkout>) {
            if (failNext) { failNext = false; throw IllegalStateException("Health Connect is busy") }
            upserts += workouts.size
            workouts.forEach { w -> if (w.version > (records[w.clientRecordId] ?: 0)) records[w.clientRecordId] = w.version }
        }
        override fun delete(clientRecordIds: List<String>) { clientRecordIds.forEach(records::remove) }
        override fun removeOwn(clientRecordIds: Collection<String>): Int =
            clientRecordIds.toSet().count { records.remove(it) != null } // otherApps is never touched
    }

    private val all = Access(Kinds.READ.toSet(), write = true)
    private val none = HealthSource { _, _, _ -> emptyList() }

    private fun w(id: String, v: Long, deleted: Boolean = false) = if (deleted)
        """{"client_record_id":"$id","version":$v,"deleted":true}""" else
        """{"client_record_id":"$id","version":$v,"deleted":false,"start":"2026-12-16T07:00:00-05:00","end":"2026-12-16T07:25:00-05:00","exercise_type":"calisthenics","title":"Project12 · Strength A"}"""

    @AfterTest fun stop() = server.stop(0)

    private fun sleep(id: String, daysAgo: Long = 1) = SleepSession(
        id, "com.example.tracker", now.minus(Duration.ofDays(daysAgo)).minus(Duration.ofHours(7)),
        now.minus(Duration.ofDays(daysAgo)), ZoneOffset.ofHours(2))

    private fun rhr(id: String, bpm: Long = 54) = RestingHeartRate(id, "com.example.tracker", now.minusSeconds(3600), null, bpm)
    private fun hrv(id: String) = HeartRateVariability(id, "com.zepp", now.minusSeconds(3600), null, 48.0)

    /** A source that returns [records] of each asked kind, and remembers where each kind's read started. */
    private inner class Recording(val records: List<HealthRecord>, val failing: Set<String> = emptySet()) : HealthSource {
        val from = mutableMapOf<String, Instant>()
        override fun read(from: Instant, to: Instant, kinds: Set<String>): List<HealthRecord> {
            kinds.forEach { this.from[it] = from }
            if (kinds.any { it in failing }) throw SecurityException("permission revoked")
            return records.filter { it.kind in kinds }
        }
    }

    // ---- basics --------------------------------------------------------------------------------------------------

    @Test fun `payload carries offsets, ids and sources`() {
        val s = Payload.sample(sleep("s1"))
        assertEquals("sleep_session", s.getString("type"))
        assertEquals("2026-12-16T10:00:00+02:00", s.getString("end"))
        assertEquals("com.example.tracker", s.getString("source"))
        val r = Payload.sample(rhr("r1"))
        assertEquals("2026-12-17T07:00:00Z", r.getString("time"))
        assertEquals(54, r.getInt("bpm"))
        assertFailsWith<IllegalArgumentException> { Payload.batch(List(501) { rhr("r$it") }) }
    }

    @Test fun `each category reads the last 30 days at first, then since its own position with overlap`() {
        val engine = SyncEngine(none, store, clock = clock)
        val s = scope("acct-a")
        assertEquals(now.minus(Duration.ofDays(30)), engine.from(s, "sleep"))
        store.saveCursors(s, mapOf("sleep" to now.minus(Duration.ofDays(1)), "hrv" to now.minus(Duration.ofDays(90))))
        assertEquals(now.minus(Duration.ofDays(3)), engine.from(s, "sleep"))
        assertEquals(now.minus(Duration.ofDays(30)), engine.from(s, "hrv"))
        assertEquals(now.minus(Duration.ofDays(30)), engine.from(s, "weight"))
    }

    @Test fun `pairing binds origin, token and account, and sync sends the token with every batch`() {
        val many = List(1200) { rhr("r$it") } + rhr("r0") // a repeated record is sent once
        val engine = SyncEngine(Recording(many), store, clock = clock)
        assertIs<SyncOutcome.NotConnected>(engine.sync(all))
        engine.pair("$origin/", " ABCD-EFGH ", "Test phone")
        assertEquals(Binding(origin, "p12d_acct-a", "acct-a"), store.binding)
        assertEquals("ABCD-EFGH", requests[0].third.getString("code"))
        val outcome = engine.sync(all)
        assertIs<SyncOutcome.Done>(outcome)
        assertEquals(1200, outcome.read)
        val uploads = requests.filter { it.first == "/api/v1/health/samples" }
        assertEquals(listOf(500, 500, 200), uploads.map { it.third.getJSONArray("samples").length() })
        assertTrue(uploads.all { it.second == "Bearer p12d_acct-a" && it.third.getString("schema") == Payload.SCHEMA })
        assertEquals(mapOf("sleep" to now, "resting_hr" to now), store.cursors(scope("acct-a")))
    }

    @Test fun `a failed pairing with another website keeps the old binding and sends nothing there`() {
        bind()
        val engine = SyncEngine(Recording(listOf(rhr("r1"))), store, clock = clock)
        assertFailsWith<Exception> { engine.pair("http://127.0.0.1:1", "ABCD-EFGH", "Phone") } // nothing listens there
        assertEquals(Binding(origin, "p12d_test", "acct-a"), store.binding)
        assertEquals(origin, store.serverUrl)
        assertFailsWith<IllegalArgumentException> { engine.pair("http://evil.example", "ABCD-EFGH", "Phone") }
        assertEquals(Binding(origin, "p12d_test", "acct-a"), store.binding)
        assertIs<SyncOutcome.Done>(engine.sync(all)) // still the old website, with the old token
        assertTrue(requests.all { it.second == null || it.second == "Bearer p12d_test" })
    }

    @Test fun `a failed batch keeps the positions so the retry re-sends everything`() {
        bind()
        val before = mapOf("resting_hr" to now.minus(Duration.ofDays(5)))
        store.saveCursors(scope("acct-a"), before)
        var calls = 0
        val normal = answer
        answer = { path, body -> if (path == "/api/v1/health/samples" && ++calls == 2) 503 to """{"error":{"code":"x","message":"Down for maintenance."}}"""
                   else normal(path, body) }
        val outcome = SyncEngine(Recording(List(600) { rhr("r$it") }), store, clock = clock).sync(all)
        assertEquals(SyncOutcome.Failed("Down for maintenance."), outcome)
        assertEquals(before, store.cursors(scope("acct-a")))
        assertEquals("p12d_test", store.binding?.token)
    }

    @Test fun `a revoked phone forgets its binding`() {
        bind()
        answer = { _, _ -> 401 to """{"error":{"code":"unauthenticated","message":"Pair again."}}""" }
        assertIs<SyncOutcome.Disconnected>(SyncEngine(Recording(listOf(rhr("r"))), store, clock = clock).sync(all))
        assertNull(store.binding)
    }

    @Test fun `disconnect forgets locally even when the website can't be reached`() {
        bind()
        server.stop(0)
        SyncEngine(none, store, clock = clock).disconnect()
        assertNull(store.binding)
    }

    @Test fun `plain http is refused except on loopback`() {
        assertFailsWith<IllegalArgumentException> { Project12Api("http://project12.example") }
        Project12Api("https://project12.example")
    }

    @Test fun `new types carry their units and daily totals carry the date`() {
        val h = Payload.sample(HeartRateVariability("h1", "com.zepp", now, ZoneOffset.ofHours(-5), 48.25))
        assertEquals("hrv_rmssd", h.getString("type")); assertEquals(48.25, h.getDouble("rmssd_ms"))
        assertEquals("2026-12-17T03:00:00-05:00", h.getString("time"))
        assertEquals(84.2, Payload.sample(BodyWeight("w1", "com.sec", now, null, 84.2)).getDouble("kg"))
        val steps = Payload.sample(DailySteps(LocalDate.parse("2026-12-16"), 9120, setOf("b.b", "a.a")))
        assertEquals("2026-12-16", steps.getString("date")); assertEquals(9120, steps.getLong("count"))
        assertEquals("a.a", steps.getJSONArray("origins").getString(0)); assertFalse(steps.has("id"))
        val ex = Payload.sample(ExternalWorkout("e1", "com.zepp", now.minusSeconds(1800), now, null, 56))
        assertEquals(56, ex.getInt("exercise_type"))
    }

    // ---- reading per category ------------------------------------------------------------------------------------

    @Test fun `only categories chosen on the website and allowed on the phone are read`() {
        bind()
        prefs = """{"read":["sleep","hrv","weight"],"write_workouts":false}"""
        val source = Recording(listOf(sleep("s1"), rhr("r1")))
        val outcome = SyncEngine(source, store, clock = clock).sync(Access(setOf("sleep", "resting_hr", "weight"), write = false))
        assertIs<SyncOutcome.Done>(outcome)
        assertEquals(setOf("sleep", "weight"), source.from.keys) // resting HR is allowed on the phone but off on the website
        assertEquals(setOf("hrv"), outcome.needsPermission) // chosen but not allowed: skipped, the rest synced
        val sent = requests.last { it.first == "/api/v1/health/samples" }.third.getJSONArray("samples")
        assertEquals(1, sent.length())
        assertEquals(setOf("sleep", "weight"), store.cursors(scope("acct-a")).keys) // hrv not read: no position yet
    }

    @Test fun `a category turned on later gets its full 30 days, not just the overlap`() {
        bind()
        prefs = """{"read":["sleep"],"write_workouts":false}"""
        SyncEngine(Recording(listOf(sleep("s1"))), store, clock = clock).sync(all)
        clock.t = now.plus(Duration.ofDays(10))
        prefs = """{"read":["sleep","hrv"],"write_workouts":false}"""
        val later = Recording(listOf(sleep("s2"), hrv("h1")))
        SyncEngine(later, store, clock = clock).sync(all)
        assertEquals(now.minus(Duration.ofDays(2)), later.from["sleep"]) // its own position, minus the overlap
        assertEquals(clock.t.minus(Duration.ofDays(30)), later.from["hrv"])
    }

    @Test fun `a write-only sync or a missing permission moves no read position`() {
        bind()
        prefs = """{"read":["sleep","hrv"],"write_workouts":true}"""
        val engine = SyncEngine(Recording(listOf(sleep("s1"), hrv("h1"))), store, FakeHealthConnect(), clock = clock)
        engine.sync(Access(emptySet(), write = true)) // background without read access: writing only
        assertTrue(store.cursors(scope("acct-a")).isEmpty())
        engine.sync(Access(setOf("sleep"), write = true))
        assertEquals(setOf("sleep"), store.cursors(scope("acct-a")).keys)
        clock.t = now.plus(Duration.ofDays(3)) // HRV allowed again three days later
        val regained = Recording(listOf(hrv("h1")))
        SyncEngine(regained, store, clock = clock).sync(all)
        assertEquals(clock.t.minus(Duration.ofDays(30)), regained.from["hrv"])
    }

    @Test fun `a category that fails to read or has a record rejected is read again, and the rest still sync`() {
        bind()
        prefs = """{"read":["sleep","resting_hr","hrv"],"write_workouts":false}"""
        val outcome = SyncEngine(Recording(listOf(sleep("s1"), rhr("r1"), hrv("h1")), failing = setOf("hrv")), store, clock = clock)
            .sync(all) as SyncOutcome.Done
        assertEquals(setOf("hrv"), outcome.readFailed)
        assertEquals(2, outcome.read)
        assertEquals(setOf("sleep", "resting_hr"), store.cursors(scope("acct-a")).keys)
        rejectIndexes = listOf(1) // the order sent is sleep, resting HR, HRV: the resting HR record is refused
        clock.t = now.plus(Duration.ofDays(1))
        SyncEngine(Recording(listOf(sleep("s1"), rhr("r1"), hrv("h1"))), store, clock = clock).sync(all)
        val c = store.cursors(scope("acct-a"))
        assertEquals(clock.t, c["sleep"]); assertEquals(clock.t, c["hrv"]); assertEquals(now, c["resting_hr"])
    }

    // ---- writing workouts ----------------------------------------------------------------------------------------

    @Test fun `workouts are written once per version and deletions follow`() {
        bind()
        prefs = """{"read":[],"write_workouts":true}"""
        val hc = FakeHealthConnect()
        val engine = SyncEngine(none, store, hc, clock = clock)
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)},${w("p12w-b", 1)}]}"""
        assertEquals(2, (engine.sync(all) as SyncOutcome.Done).written)
        assertEquals(0, (engine.sync(all) as SyncOutcome.Done).written) // nothing new: Health Connect isn't touched
        assertEquals(2, hc.upserts)
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 2)},${w("p12w-b", 2, deleted = true)}]}"""
        val r = engine.sync(all) as SyncOutcome.Done
        assertEquals(1 to 1, r.written to r.removed)
        assertEquals(mapOf("p12w-a" to 2L), hc.records)
    }

    @Test fun `a workout deleted in Health Connect is not re-created unless it changes`() {
        bind()
        prefs = """{"read":[],"write_workouts":true}"""
        val hc = FakeHealthConnect()
        val engine = SyncEngine(none, store, hc, clock = clock)
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)}]}"""
        engine.sync(all)
        hc.records.remove("p12w-a") // the member deleted it in Samsung Health
        engine.sync(all)
        assertTrue(hc.records.isEmpty())
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 2)}]}""" // edited in Project12 afterwards
        engine.sync(all)
        assertEquals(mapOf("p12w-a" to 2L), hc.records)
    }

    @Test fun `a failed write keeps what was read and is retried next time`() {
        bind()
        prefs = """{"read":["sleep"],"write_workouts":true}"""
        val hc = FakeHealthConnect().apply { failNext = true }
        val engine = SyncEngine(Recording(listOf(sleep("s1"))), store, hc, clock = clock)
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)}]}"""
        val first = engine.sync(all) as SyncOutcome.Done
        assertEquals("Health Connect is busy", first.writeError)
        assertEquals(mapOf("sleep" to now), store.cursors(scope("acct-a"))) // the read half still counts
        assertTrue(store.written(scope("acct-a")).isEmpty())
        assertEquals(1, (engine.sync(all) as SyncOutcome.Done).written)
    }

    @Test fun `nothing is written without the choice or the permission`() {
        bind()
        val hc = FakeHealthConnect()
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)}]}"""
        prefs = """{"read":[],"write_workouts":false}"""
        SyncEngine(none, store, hc, clock = clock).sync(all)
        prefs = """{"read":[],"write_workouts":true}"""
        val r = SyncEngine(none, store, hc, clock = clock).sync(Access(emptySet(), write = false))
        assertTrue((r as SyncOutcome.Done).writeNeedsPermission)
        assertEquals(0, hc.upserts)
        assertTrue(requests.none { it.first == "/api/v1/health/workouts" })
    }

    @Test fun `two accounts on one phone keep separate written versions`() {
        prefs = """{"read":[],"write_workouts":true}"""
        val hc = FakeHealthConnect()
        val engine = SyncEngine(none, store, hc, clock = clock)
        engine.pair(origin, "CODE-AAAA", "Phone")
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)}]}"""
        engine.sync(all)
        account = "acct-b"
        engine.pair(origin, "CODE-BBBB", "Phone")
        assertEquals("acct-b", store.binding?.accountId)
        outbox = """{"enabled":true,"workouts":[${w("p12w-z", 1)}]}"""
        engine.sync(all)
        assertEquals(mapOf("p12w-a" to 1L), store.written(scope("acct-a")))
        assertEquals(mapOf("p12w-z" to 1L), store.written(scope("acct-b")))
        assertEquals(setOf("p12w-a", "p12w-z"), hc.records.keys) // account A's workout is left alone
    }

    @Test fun `an older pairing learns its account before writing`() {
        bind(acct = null) // paired by the first companion version: no account id stored
        prefs = """{"read":[],"write_workouts":true}"""
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)}]}"""
        SyncEngine(none, store, FakeHealthConnect(), clock = clock).sync(all)
        assertEquals("acct-a", store.binding?.accountId)
        assertEquals(mapOf("p12w-a" to 1L), store.written(scope("acct-a")))
    }

    @Test fun `outgoing workouts parse with their offsets`() {
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 3)},${w("p12w-b", 4, deleted = true)}]}"""
        val o = Project12Api(origin).workouts("p12d_test")
        assertEquals(OffsetDateTime.parse("2026-12-16T07:25:00-05:00"), o.workouts[0].end)
        assertEquals("calisthenics", o.workouts[0].exerciseType)
        assertTrue(o.workouts[1].deleted && o.workouts[1].start == null)
    }

    // ---- removing workouts ---------------------------------------------------------------------------------------

    @Test fun `removing Project12 workouts clears them, forgets versions and turns writing off`() {
        bind()
        prefs = """{"read":[],"write_workouts":true}"""
        val hc = FakeHealthConnect()
        val engine = SyncEngine(none, store, hc, clock = clock)
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)},${w("p12w-b", 1)}],"ids":["p12w-a","p12w-b"]}"""
        engine.sync(all)
        assertEquals(2 to true, engine.removeProject12Workouts())
        assertTrue(hc.records.isEmpty() && store.written(scope("acct-a")).isEmpty())
        assertEquals(setOf("samsung-run-1"), hc.otherApps)
        assertFalse(JSONObject(prefs).getBoolean("write_workouts"))
        assertFalse(store.writeOffPending(scope("acct-a")))
    }

    @Test fun `removing only touches this account's workouts, even after a reinstall`() {
        bind(acct = "acct-b")
        val hc = FakeHealthConnect()
        hc.records += mapOf("p12w-a" to 1L, "p12w-old" to 2L, "p12w-z" to 1L) // a: account A; old, z: account B
        store.saveWritten(scope("acct-a"), mapOf("p12w-a" to 1L))
        store.saveWritten(scope("acct-b"), mapOf("p12w-z" to 1L)) // p12w-old was written before a reinstall
        outbox = """{"enabled":false,"workouts":[],"ids":["p12w-old","p12w-z"]}"""
        val engine = SyncEngine(none, store, hc, clock = clock)
        assertEquals(2 to true, engine.removeProject12Workouts())
        assertEquals(setOf("p12w-a"), hc.records.keys)
        assertEquals(mapOf("p12w-a" to 1L), store.written(scope("acct-a")))
        assertEquals(setOf("samsung-run-1"), hc.otherApps)
    }

    @Test fun `removed offline, workouts are not re-created and the website is told on reconnect`() {
        bind()
        prefs = """{"read":[],"write_workouts":true}"""
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)}],"ids":["p12w-a"]}"""
        val hc = FakeHealthConnect()
        val engine = SyncEngine(none, store, hc, clock = clock)
        engine.sync(all)
        prefsDown = true // the website can't take the change
        assertEquals(1 to false, engine.removeProject12Workouts())
        assertTrue(store.writeOffPending(scope("acct-a")))
        assertIs<SyncOutcome.Failed>(engine.sync(all))
        prefsDown = false // back online; the website still says writing is on
        assertTrue(JSONObject(prefs).getBoolean("write_workouts"))
        val r = engine.sync(all) as SyncOutcome.Done
        assertEquals(0, r.written)
        assertTrue(hc.records.isEmpty())
        assertFalse(JSONObject(prefs).getBoolean("write_workouts")) // told now
        assertFalse(store.writeOffPending(scope("acct-a")))
        engine.sync(all)
        assertTrue(hc.records.isEmpty())
        engine.setPreferences(emptySet(), writeWorkouts = true) // the member turns it on again: written again
        engine.sync(all)
        assertEquals(setOf("p12w-a"), hc.records.keys)
    }

    // ---- one operation at a time ---------------------------------------------------------------------------------

    @Test fun `a sync running when the workouts are removed can't bring them back`() {
        bind()
        prefs = """{"read":["sleep"],"write_workouts":true}"""
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)}],"ids":["p12w-a"]}"""
        val hc = FakeHealthConnect()
        val inside = CountDownLatch(1); val release = CountDownLatch(1)
        val slow = HealthSource { _, _, _ -> inside.countDown(); release.await(5, TimeUnit.SECONDS); emptyList() }
        val pool = Executors.newFixedThreadPool(2)
        val syncing = pool.submit<SyncOutcome> { SyncEngine(slow, store, hc, clock = clock).sync(all) }
        assertTrue(inside.await(5, TimeUnit.SECONDS))
        val removing = pool.submit<Pair<Int, Boolean>> { SyncEngine(none, store, hc, clock = clock).removeProject12Workouts() }
        Thread.sleep(200)
        assertFalse(removing.isDone) // waits for the sync, from another engine instance
        release.countDown()
        syncing.get(5, TimeUnit.SECONDS); removing.get(5, TimeUnit.SECONDS)
        assertTrue(hc.records.isEmpty())
        SyncEngine(none, store, hc, clock = clock).sync(all)
        assertTrue(hc.records.isEmpty())
        pool.shutdown()
    }

    @Test fun `pairing waits for a running sync, which keeps using the binding it started with`() {
        bind(token = "p12d_old")
        prefs = """{"read":["sleep"],"write_workouts":false}"""
        val inside = CountDownLatch(1); val release = CountDownLatch(1)
        val slow = HealthSource { _, _, _ -> inside.countDown(); release.await(5, TimeUnit.SECONDS); listOf(sleep("s1")) }
        val pool = Executors.newFixedThreadPool(2)
        val syncing = pool.submit<SyncOutcome> { SyncEngine(slow, store, clock = clock).sync(all) }
        assertTrue(inside.await(5, TimeUnit.SECONDS))
        account = "acct-b"
        val pairing = pool.submit { SyncEngine(none, store, clock = clock).pair(origin, "CODE-BBBB", "Phone") }
        Thread.sleep(200)
        assertFalse(pairing.isDone)
        assertEquals("p12d_old", store.binding?.token)
        release.countDown()
        assertIs<SyncOutcome.Done>(syncing.get(5, TimeUnit.SECONDS)); pairing.get(5, TimeUnit.SECONDS)
        assertEquals("Bearer p12d_old", requests.last { it.first == "/api/v1/health/samples" }.second)
        assertEquals(Binding(origin, "p12d_acct-b", "acct-b"), store.binding)
        assertEquals(setOf("sleep"), store.cursors(scope("acct-a")).keys) // the old sync's position, under the old account
        assertTrue(store.cursors(scope("acct-b")).isEmpty())
        pool.shutdown()
    }
}
