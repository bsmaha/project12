package com.project12.companion

import android.content.Context
import com.project12.companion.core.Binding
import com.project12.companion.core.Store
import org.json.JSONObject
import java.time.Instant

/** App-private preferences (not backed up: allowBackup=false). Every write that matters is a synchronous commit(). */
class PrefsStore(context: Context) : Store {
    private val p = context.getSharedPreferences("project12", Context.MODE_PRIVATE)

    init { migrate() }

    override var serverUrl: String
        get() = p.getString("server", DEFAULT_SERVER) ?: DEFAULT_SERVER
        set(v) { p.edit().putString("server", v.trim()).commit() }

    /** Origin, token and account in one value, so they are only ever replaced together. */
    override var binding: Binding?
        get() = p.getString("binding", null)?.let { s ->
            val o = JSONObject(s)
            Binding(o.getString("origin"), o.getString("token"), if (o.isNull("account")) null else o.getString("account"))
        }
        set(v) {
            val e = p.edit()
            if (v == null) e.remove("binding") else e.putString("binding",
                JSONObject().put("origin", v.origin).put("token", v.token).put("account", v.accountId ?: JSONObject.NULL).toString())
            e.commit()
        }

    override fun cursors(scope: String): Map<String, Instant> {
        val o = JSONObject(p.getString("cursors|$scope", "{}") ?: "{}")
        return o.keys().asSequence().associateWith { Instant.parse(o.getString(it)) }
    }

    override fun saveCursors(scope: String, cursors: Map<String, Instant>) {
        p.edit().putString("cursors|$scope", JSONObject(cursors.mapValues { it.value.toString() }).toString()).commit()
    }

    override fun written(scope: String): Map<String, Long> {
        val o = JSONObject(p.getString("written|$scope", "{}") ?: "{}")
        return o.keys().asSequence().associateWith { o.getLong(it) }
    }

    override fun saveWritten(scope: String, versions: Map<String, Long>) {
        p.edit().putString("written|$scope", JSONObject(versions).toString()).commit()
    }

    override fun forgetWritten(scope: String) {
        p.edit().remove("written|$scope").commit()
    }

    override fun writeOffPending(scope: String) = p.getBoolean("write_off|$scope", false)

    override fun setWriteOffPending(scope: String, on: Boolean) {
        p.edit().putBoolean("write_off|$scope", on).commit()
    }

    var syncOnOpen: Boolean
        get() = p.getBoolean("sync_on_open", true)
        set(v) = p.edit().putBoolean("sync_on_open", v).apply()
    var backgroundSync: Boolean
        get() = p.getBoolean("background_sync", false)
        set(v) = p.edit().putBoolean("background_sync", v).apply()
    var lastResult: String?
        get() = p.getString("last_result", null)
        set(v) = p.edit().putString("last_result", v).apply()

    /** Settings of 0.1.0/0.2.0 (separate token, server, account and one global sync mark): turned into one binding
     * once. The written versions move to the binding's scope; the sync mark is dropped, so the next sync re-reads the
     * last 30 days per category (the website ignores what it already has). */
    private fun migrate() = synchronized(LOCK) {
        val token = p.getString("token", null)
        val e = p.edit()
        if (token != null && !p.contains("binding")) {
            val b = Binding((p.getString("server", FIRST_SERVER) ?: FIRST_SERVER).trimEnd('/'), token, p.getString("account", null))
            e.putString("binding", JSONObject().put("origin", b.origin).put("token", b.token)
                .put("account", b.accountId ?: JSONObject.NULL).toString())
            b.accountId?.let { a -> p.getString("written_$a", null)?.let { e.putString("written|${b.scope}", it) } }
        }
        listOf("token", "account", "synced_until").forEach(e::remove)
        p.all.keys.filter { it.startsWith("written_") }.forEach(e::remove)
        e.commit()
    }

    companion object {
        const val DEFAULT_SERVER = "https://p12.fit"
        /** The default of the versions [migrate] reads: a phone that never typed an address got its token from here. */
        const val FIRST_SERVER = "https://project12.hashcp.com"
        private val LOCK = Any()
    }
}
