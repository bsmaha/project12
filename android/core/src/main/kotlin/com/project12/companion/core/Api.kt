package com.project12.companion.core

import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URI
import java.time.OffsetDateTime

class Unauthorized : IOException("The website no longer accepts this phone. Connect it again.")

class ApiError(val status: Int, message: String) : IOException(message)

data class UploadResult(val created: Int, val updated: Int, val unchanged: Int, val rejectedIndexes: List<Int> = emptyList()) {
    val rejected get() = rejectedIndexes.size
}

data class Pairing(val token: String, val accountId: String)

/** What to write, plus every clientRecordId issued to this account ([ids]; also sent when writing is off). */
data class Outbox(val enabled: Boolean, val workouts: List<OutgoingWorkout>, val ids: List<String> = emptyList())

/** Talks to Project12's /api/v1/ companion endpoints. HTTPS only, except a loopback address used by tests. */
open class Project12Api(baseUrl: String, private val timeoutMs: Int = 20_000) {
    private val base = baseUrl.trimEnd('/')

    init {
        val uri = URI(base)
        val loopback = uri.host == "127.0.0.1" || uri.host == "localhost"
        require(uri.scheme == "https" || (uri.scheme == "http" && loopback)) { "The server address must start with https://" }
    }

    open fun pair(code: String, deviceName: String): Pairing {
        val body = JSONObject().put("code", code).put("name", deviceName)
        val r = call("POST", "/api/v1/devices/pair", null, body)
        return Pairing(r.getString("token"), r.getJSONObject("account").getString("id"))
    }

    /** The account this token belongs to (opaque), for phones paired before the pairing answer carried it. */
    open fun accountId(token: String): String =
        call("GET", "/api/v1/health/status", token, null).getJSONObject("account").getString("id")

    open fun preferences(token: String): Preferences = prefs(call("GET", "/api/v1/health/preferences", token, null))

    open fun setPreferences(token: String, read: Set<String>? = null, writeWorkouts: Boolean? = null): Preferences {
        val body = JSONObject()
        read?.let { body.put("read", JSONArray(Kinds.READ.filter(it::contains))) }
        writeWorkouts?.let { body.put("write_workouts", it) }
        return prefs(call("POST", "/api/v1/health/preferences", token, body))
    }

    open fun workouts(token: String): Outbox {
        val r = call("GET", "/api/v1/health/workouts", token, null)
        val list = r.getJSONArray("workouts")
        return Outbox(r.getBoolean("enabled"), (0 until list.length()).map { i ->
            val w = list.getJSONObject(i)
            val deleted = w.getBoolean("deleted")
            OutgoingWorkout(
                w.getString("client_record_id"), w.getLong("version"), deleted,
                if (deleted) null else OffsetDateTime.parse(w.getString("start")),
                if (deleted) null else OffsetDateTime.parse(w.getString("end")),
                if (deleted) null else w.getString("exercise_type"),
                if (deleted) null else w.getString("title"),
            )
        }, r.optJSONArray("ids")?.let { a -> (0 until a.length()).map(a::getString) } ?: emptyList())
    }

    private fun prefs(o: JSONObject): Preferences {
        val read = o.getJSONArray("read")
        return Preferences((0 until read.length()).map(read::getString).toSet(), o.getBoolean("write_workouts"))
    }

    open fun upload(token: String, records: List<HealthRecord>): UploadResult {
        val r = call("POST", "/api/v1/health/samples", token, Payload.batch(records))
        val rej = r.getJSONArray("rejected")
        return UploadResult(r.getInt("created"), r.getInt("updated"), r.getInt("unchanged"),
            (0 until rej.length()).map { rej.getJSONObject(it).optInt("index", -1) })
    }

    open fun disconnect(token: String) {
        call("POST", "/api/v1/devices/disconnect", token, JSONObject())
    }

    private fun call(method: String, path: String, token: String?, body: JSONObject?): JSONObject {
        val c = URI(base + path).toURL().openConnection() as HttpURLConnection
        try {
            c.requestMethod = method
            c.connectTimeout = timeoutMs
            c.readTimeout = timeoutMs
            c.instanceFollowRedirects = false // never resend a token to wherever a redirect points
            c.setRequestProperty("Accept", "application/json")
            token?.let { c.setRequestProperty("Authorization", "Bearer $it") }
            if (body != null) {
                c.doOutput = true
                c.setRequestProperty("Content-Type", "application/json")
                c.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            val status = c.responseCode
            val text = (if (status < 400) c.inputStream else c.errorStream)?.bufferedReader()?.use { it.readText() } ?: ""
            if (status == 401) throw Unauthorized()
            if (status !in 200..299) {
                val msg = runCatching { JSONObject(text).getJSONObject("error").getString("message") }.getOrNull()
                throw ApiError(status, msg ?: "The website answered $status.")
            }
            return JSONObject(text)
        } finally {
            c.disconnect()
        }
    }
}
