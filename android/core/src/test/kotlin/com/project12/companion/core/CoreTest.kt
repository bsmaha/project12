package com.project12.companion.core

import com.sun.net.httpserver.HttpServer
import org.json.JSONObject
import java.net.InetSocketAddress
import java.time.Clock
import java.time.Duration
import java.time.Instant
import java.time.ZoneOffset
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Mock data only: a fake Project12 server on loopback and an in-memory Health Connect. */
class CoreTest {
    private val now = Instant.parse("2026-12-17T08:00:00Z")
    private val clock = Clock.fixed(now, ZoneOffset.UTC)
    private val requests = mutableListOf<Triple<String, String?, JSONObject>>()
    private var answer: (String) -> Pair<Int, String> = { path ->
        when (path) {
            "/api/v1/devices/pair" -> 201 to """{"token":"p12d_test","device":{"id":1,"name":"t"}}"""
            "/api/v1/health/samples" -> 200 to """{"received":1,"created":1,"updated":0,"unchanged":0,"rejected":[]}"""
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
    }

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
        val engine = SyncEngine({ _, _ -> emptyList() }, store, clock = clock)
        assertEquals(now.minus(Duration.ofDays(30)) to now, engine.window())
        store.lastSyncedUntil = now.minus(Duration.ofDays(1))
        assertEquals(now.minus(Duration.ofDays(3)), engine.window().first)
        store.lastSyncedUntil = now.minus(Duration.ofDays(90))
        assertEquals(now.minus(Duration.ofDays(30)), engine.window().first)
    }

    @Test fun `pairing stores the token and sync sends it with every batch`() {
        val many = List(1200) { rhr("r$it") } + rhr("r0") // a repeated record is sent once
        val engine = SyncEngine({ _, _ -> many }, store, clock = clock)
        assertIs<SyncOutcome.NotConnected>(engine.sync())
        engine.pair(" ABCD-EFGH ", "Test phone")
        assertEquals("ABCD-EFGH", requests[0].third.getString("code"))
        val outcome = engine.sync()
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
        answer = { if (++calls == 2) 503 to """{"error":{"code":"x","message":"Down for maintenance."}}"""
                   else 200 to """{"created":1,"updated":0,"unchanged":0,"rejected":[]}""" }
        val outcome = SyncEngine({ _, _ -> List(600) { rhr("r$it") } }, store, clock = clock).sync()
        assertEquals(SyncOutcome.Failed("Down for maintenance."), outcome)
        assertEquals(now.minus(Duration.ofDays(5)), store.lastSyncedUntil)
        assertEquals("p12d_test", store.token)
    }

    @Test fun `a revoked phone forgets its token`() {
        store.token = "p12d_test"
        answer = { 401 to """{"error":{"code":"unauthenticated","message":"Pair again."}}""" }
        assertIs<SyncOutcome.Disconnected>(SyncEngine({ _, _ -> listOf(rhr("r")) }, store, clock = clock).sync())
        assertNull(store.token)
    }

    @Test fun `disconnect forgets locally even when the website can't be reached`() {
        store.token = "p12d_test"
        store.lastSyncedUntil = now
        server.stop(0)
        SyncEngine({ _, _ -> emptyList() }, store, clock = clock).disconnect()
        assertNull(store.token)
        assertNull(store.lastSyncedUntil)
    }

    @Test fun `plain http is refused except on loopback`() {
        assertFailsWith<IllegalArgumentException> { Project12Api("http://project12.example") }
        Project12Api("https://project12.example")
    }
}
