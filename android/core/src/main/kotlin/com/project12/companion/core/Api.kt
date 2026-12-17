package com.project12.companion.core

import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URI

class Unauthorized : IOException("The website no longer accepts this phone. Connect it again.")

class ApiError(val status: Int, message: String) : IOException(message)

data class UploadResult(val created: Int, val updated: Int, val unchanged: Int, val rejected: Int)

/** Talks to Project12's /api/v1/ companion endpoints. HTTPS only, except a loopback address used by tests. */
open class Project12Api(baseUrl: String, private val timeoutMs: Int = 20_000) {
    private val base = baseUrl.trimEnd('/')

    init {
        val uri = URI(base)
        val loopback = uri.host == "127.0.0.1" || uri.host == "localhost"
        require(uri.scheme == "https" || (uri.scheme == "http" && loopback)) { "The server address must start with https://" }
    }

    open fun pair(code: String, deviceName: String): String {
        val body = JSONObject().put("code", code).put("name", deviceName)
        return call("POST", "/api/v1/devices/pair", null, body).getString("token")
    }

    open fun upload(token: String, records: List<HealthRecord>): UploadResult {
        val r = call("POST", "/api/v1/health/samples", token, Payload.batch(records))
        return UploadResult(r.getInt("created"), r.getInt("updated"), r.getInt("unchanged"), r.getJSONArray("rejected").length())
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
