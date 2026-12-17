package com.project12.companion.core

import com.sun.net.httpserver.HttpServer
import org.json.JSONObject
import java.net.InetSocketAddress
import java.time.Clock
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneOffset
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertFailsWith
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Mock data only: a fake Project12 server on loopback and an in-memory Health Connect. */
class CoreTest {
    private val now = Instant.parse("2026-12-17T08:00:00Z")
    private val clock = Clock.fixed(now, ZoneOffset.UTC)
    private val requests = mutableListOf<Triple<String, String?, JSONObject>>()
    private var prefs = """{"read":["sleep","resting_hr"],"write_workouts":false,"ai":[]}"""
    private var outbox = """{"enabled":true,"workouts":[]}"""
    private var account = "acct-a"
    private var answer: (String) -> Pair<Int, String> = { path ->
        when (path) {
            "/api/v1/devices/pair" -> 201 to """{"token":"p12d_test","device":{"id":1,"name":"t"},"account":{"id":"$account"}}"""
            "/api/v1/health/samples" -> 200 to """{"received":1,"created":1,"updated":0,"unchanged":0,"rejected":[]}"""
            "/api/v1/health/status" -> 200 to """{"account":{"id":"$account"}}"""
            "/api/v1/health/preferences" -> 200 to prefs
            "/api/v1/health/workouts" -> 200 to outbox
            else -> 200 to """{"disconnected":true}"""
        }
    }
    private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
        createContext("/") { ex ->
            val body = ex.requestBody.bufferedReader().readText()
            requests += Triple(ex.requestURI.path, ex.requestHeaders.getFirst("Authorization"), JSONObject(body.ifEmpty { "{}" }))
            val (status, text) = answer(ex.requestURI.path)
            val bytes = text.toByteArray()
            ex.sendResponseHeaders(status, bytes.size.toLong())
            ex.responseBody.use { it.write(bytes) }
        }
        start()
    }
    private val store = object : Store {
        override var serverUrl = "http://127.0.0.1:${server.address.port}"
        override var token: String? = null
        override var lastSyncedUntil: Instant? = null
        override var accountId: String? = null
        val versions = mutableMapOf<String, Map<String, Long>>()
        override fun written(account: String) = versions[account] ?: emptyMap()
        override fun saveWritten(account: String, versions: Map<String, Long>) { this.versions[account] = versions.toMap() }
        override fun forgetWritten(account: String) { versions.remove(account) }
    }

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

    private fun w(id: String, v: Long, deleted: Boolean = false) = if (deleted)
        """{"client_record_id":"$id","version":$v,"deleted":true}""" else
        """{"client_record_id":"$id","version":$v,"deleted":false,"start":"2026-12-16T07:00:00-05:00","end":"2026-12-16T07:25:00-05:00","exercise_type":"calisthenics","title":"Project12 · Strength A"}"""

    @AfterTest fun stop() = server.stop(0)

    private fun sleep(id: String, daysAgo: Long = 1) = SleepSession(
        id, "com.example.tracker", now.minus(Duration.ofDays(daysAgo)).minus(Duration.ofHours(7)),
        now.minus(Duration.ofDays(daysAgo)), ZoneOffset.ofHours(2))

    private fun rhr(id: String, bpm: Long = 54) = RestingHeartRate(id, "com.example.tracker", now.minusSeconds(3600), null, bpm)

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

    @Test fun `window is the last 30 days at first, then since the last sync with overlap`() {
        val engine = SyncEngine({ _, _, _ -> emptyList() }, store, clock = clock)
        assertEquals(now.minus(Duration.ofDays(30)) to now, engine.window())
        store.lastSyncedUntil = now.minus(Duration.ofDays(1))
        assertEquals(now.minus(Duration.ofDays(3)), engine.window().first)
        store.lastSyncedUntil = now.minus(Duration.ofDays(90))
        assertEquals(now.minus(Duration.ofDays(30)), engine.window().first)
    }

    @Test fun `pairing stores the token and sync sends it with every batch`() {
        val many = List(1200) { rhr("r$it") } + rhr("r0") // a repeated record is sent once
        val engine = SyncEngine({ _, _, _ -> many }, store, clock = clock)
        assertIs<SyncOutcome.NotConnected>(engine.sync(all))
        engine.pair(" ABCD-EFGH ", "Test phone")
        assertEquals("ABCD-EFGH", requests[0].third.getString("code"))
        val outcome = engine.sync(all)
        assertIs<SyncOutcome.Done>(outcome)
        assertEquals(1200, outcome.read)
        val uploads = requests.filter { it.first == "/api/v1/health/samples" }
        assertEquals(listOf(500, 500, 200), uploads.map { it.third.getJSONArray("samples").length() })
        assertTrue(uploads.all { it.second == "Bearer p12d_test" && it.third.getString("schema") == Payload.SCHEMA })
        assertEquals(now, store.lastSyncedUntil)
    }

    @Test fun `a failed batch keeps the sync mark so the retry re-sends everything`() {
        store.token = "p12d_test"
        store.lastSyncedUntil = now.minus(Duration.ofDays(5))
        var calls = 0
        store.accountId = "acct-a"
        val normal = answer
        answer = { path -> if (path == "/api/v1/health/samples" && ++calls == 2) 503 to """{"error":{"code":"x","message":"Down for maintenance."}}"""
                   else normal(path) }
        val outcome = SyncEngine({ _, _, _ -> List(600) { rhr("r$it") } }, store, clock = clock).sync(all)
        assertEquals(SyncOutcome.Failed("Down for maintenance."), outcome)
        assertEquals(now.minus(Duration.ofDays(5)), store.lastSyncedUntil)
        assertEquals("p12d_test", store.token)
    }

    @Test fun `a revoked phone forgets its token`() {
        store.token = "p12d_test"
        answer = { 401 to """{"error":{"code":"unauthenticated","message":"Pair again."}}""" }
        assertIs<SyncOutcome.Disconnected>(SyncEngine({ _, _, _ -> listOf(rhr("r")) }, store, clock = clock).sync(all))
        assertNull(store.token)
    }

    @Test fun `disconnect forgets locally even when the website can't be reached`() {
        store.token = "p12d_test"
        store.lastSyncedUntil = now
        server.stop(0)
        SyncEngine({ _, _, _ -> emptyList() }, store, clock = clock).disconnect()
        assertNull(store.token)
        assertNull(store.lastSyncedUntil)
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

    @Test fun `only categories chosen on the website and allowed on the phone are read`() {
        store.token = "p12d_test"; store.accountId = "acct-a"
        prefs = """{"read":["sleep","hrv","weight"],"write_workouts":false}"""
        var asked: Set<String> = emptySet()
        val source = HealthSource { _, _, kinds -> asked = kinds; listOf(sleep("s1"), rhr("r1")) }
        val outcome = SyncEngine(source, store, clock = clock).sync(Access(setOf("sleep", "resting_hr", "weight"), write = false))
        assertIs<SyncOutcome.Done>(outcome)
        assertEquals(setOf("sleep", "weight"), asked) // resting HR is allowed on the phone but off on the website
        assertEquals(setOf("hrv"), outcome.needsPermission) // chosen but not allowed: skipped, the rest synced
        val sent = requests.last { it.first == "/api/v1/health/samples" }.third.getJSONArray("samples")
        assertEquals(1, sent.length()) // the stray resting HR record is filtered out too
    }

    @Test fun `workouts are written once per version and deletions follow`() {
        store.token = "p12d_test"; store.accountId = "acct-a"
        prefs = """{"read":[],"write_workouts":true}"""
        val hc = FakeHealthConnect()
        val engine = SyncEngine({ _, _, _ -> emptyList() }, store, hc, clock = clock)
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
        store.token = "p12d_test"; store.accountId = "acct-a"
        prefs = """{"read":[],"write_workouts":true}"""
        val hc = FakeHealthConnect()
        val engine = SyncEngine({ _, _, _ -> emptyList() }, store, hc, clock = clock)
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
        store.token = "p12d_test"; store.accountId = "acct-a"
        prefs = """{"read":["sleep"],"write_workouts":true}"""
        val hc = FakeHealthConnect().apply { failNext = true }
        val engine = SyncEngine({ _, _, _ -> listOf(sleep("s1")) }, store, hc, clock = clock)
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)}]}"""
        val first = engine.sync(all) as SyncOutcome.Done
        assertEquals("Health Connect is busy", first.writeError)
        assertEquals(now, store.lastSyncedUntil) // the read half still counts
        assertTrue(store.written("acct-a").isEmpty())
        assertEquals(1, (engine.sync(all) as SyncOutcome.Done).written)
    }

    @Test fun `nothing is written without the choice or the permission`() {
        store.token = "p12d_test"; store.accountId = "acct-a"
        val hc = FakeHealthConnect()
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)}]}"""
        prefs = """{"read":[],"write_workouts":false}"""
        SyncEngine({ _, _, _ -> emptyList() }, store, hc, clock = clock).sync(all)
        prefs = """{"read":[],"write_workouts":true}"""
        val r = SyncEngine({ _, _, _ -> emptyList() }, store, hc, clock = clock).sync(Access(emptySet(), write = false))
        assertTrue((r as SyncOutcome.Done).writeNeedsPermission)
        assertEquals(0, hc.upserts)
        assertTrue(requests.none { it.first == "/api/v1/health/workouts" })
    }

    @Test fun `two accounts on one phone keep separate written versions`() {
        prefs = """{"read":[],"write_workouts":true}"""
        val hc = FakeHealthConnect()
        val engine = SyncEngine({ _, _, _ -> emptyList() }, store, hc, clock = clock)
        engine.pair("CODE-AAAA", "Phone")
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)}]}"""
        engine.sync(all)
        account = "acct-b"
        engine.pair("CODE-BBBB", "Phone")
        assertEquals("acct-b", store.accountId)
        outbox = """{"enabled":true,"workouts":[${w("p12w-z", 1)}]}"""
        engine.sync(all)
        assertEquals(mapOf("p12w-a" to 1L), store.written("acct-a"))
        assertEquals(mapOf("p12w-z" to 1L), store.written("acct-b"))
        assertEquals(setOf("p12w-a", "p12w-z"), hc.records.keys) // account A's workout is left alone
    }

    @Test fun `an older pairing learns its account before writing`() {
        store.token = "p12d_test" // paired by the first companion version: no account id stored
        prefs = """{"read":[],"write_workouts":true}"""
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)}]}"""
        SyncEngine({ _, _, _ -> emptyList() }, store, FakeHealthConnect(), clock = clock).sync(all)
        assertEquals("acct-a", store.accountId)
        assertEquals(mapOf("p12w-a" to 1L), store.written("acct-a"))
    }

    @Test fun `removing Project12 workouts clears them, forgets versions and turns writing off`() {
        store.token = "p12d_test"; store.accountId = "acct-a"
        prefs = """{"read":[],"write_workouts":true}"""
        val hc = FakeHealthConnect()
        val engine = SyncEngine({ _, _, _ -> emptyList() }, store, hc, clock = clock)
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 1)},${w("p12w-b", 1)}],"ids":["p12w-a","p12w-b"]}"""
        engine.sync(all)
        assertEquals(2 to true, engine.removeProject12Workouts())
        assertTrue(hc.records.isEmpty() && store.written("acct-a").isEmpty())
        assertEquals(setOf("samsung-run-1"), hc.otherApps)
        val told = requests.last { it.first == "/api/v1/health/preferences" }.third
        assertEquals(false, told.getBoolean("write_workouts"))
    }

    @Test fun `outgoing workouts parse with their offsets`() {
        outbox = """{"enabled":true,"workouts":[${w("p12w-a", 3)},${w("p12w-b", 4, deleted = true)}]}"""
        val o = Project12Api(store.serverUrl).workouts("p12d_test")
        assertEquals(OffsetDateTime.parse("2026-12-16T07:25:00-05:00"), o.workouts[0].end)
        assertEquals("calisthenics", o.workouts[0].exerciseType)
        assertTrue(o.workouts[1].deleted && o.workouts[1].start == null)
    }

    @Test fun `removing only touches this account's workouts, even after a reinstall`() {
        store.token = "p12d_test"; store.accountId = "acct-b"
        val hc = FakeHealthConnect()
        hc.records += mapOf("p12w-a" to 1L, "p12w-old" to 2L, "p12w-z" to 1L) // a: account A; old, z: account B
        store.saveWritten("acct-a", mapOf("p12w-a" to 1L))
        store.saveWritten("acct-b", mapOf("p12w-z" to 1L)) // p12w-old was written before a reinstall: only the website knows it
        outbox = """{"enabled":false,"workouts":[],"ids":["p12w-old","p12w-z"]}"""
        val engine = SyncEngine({ _, _, _ -> emptyList() }, store, hc, clock = clock)
        assertEquals(2 to true, engine.removeProject12Workouts())
        assertEquals(setOf("p12w-a"), hc.records.keys)
        assertEquals(mapOf("p12w-a" to 1L), store.written("acct-a"))
        assertEquals(setOf("samsung-run-1"), hc.otherApps)
    }
}
