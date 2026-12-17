package com.project12.companion

import android.content.Context
import com.project12.companion.core.Store
import org.json.JSONObject
import java.time.Instant

/** App-private preferences (not backed up: allowBackup=false). */
class PrefsStore(context: Context) : Store {
    private val p = context.getSharedPreferences("project12", Context.MODE_PRIVATE)

    override var serverUrl: String
        get() = p.getString("server", DEFAULT_SERVER) ?: DEFAULT_SERVER
        set(v) = p.edit().putString("server", v.trim()).apply()
    override var token: String?
        get() = p.getString("token", null)
        set(v) = p.edit().putString("token", v).apply()
    override var lastSyncedUntil: Instant?
        get() = p.getString("synced_until", null)?.let(Instant::parse)
        set(v) = p.edit().putString("synced_until", v?.toString()).apply()
    override var accountId: String?
        get() = p.getString("account", null)
        set(v) = p.edit().putString("account", v).apply()

    override fun written(account: String): Map<String, Long> {
        val o = JSONObject(p.getString("written_$account", "{}") ?: "{}")
        return o.keys().asSequence().associateWith { o.getLong(it) }
    }

    override fun saveWritten(account: String, versions: Map<String, Long>) {
        p.edit().putString("written_$account", JSONObject(versions).toString()).commit()
    }

    override fun allWrittenIds(): Set<String> =
        p.all.keys.filter { it.startsWith("written_") }.flatMap { written(it.removePrefix("written_")).keys }.toSet()

    override fun forgetAllWritten() {
        val e = p.edit()
        p.all.keys.filter { it.startsWith("written_") }.forEach(e::remove)
        e.commit()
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

    companion object { const val DEFAULT_SERVER = "https://project12.hashcp.com" }
}
