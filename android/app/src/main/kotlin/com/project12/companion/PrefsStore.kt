package com.project12.companion

import android.content.Context
import com.project12.companion.core.Store
import java.time.Instant

/** App-private preferences (not backed up: allowBackup=false). PoC: the token is not yet in the Android Keystore. */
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

    companion object { const val DEFAULT_SERVER = "https://project12.hashcp.com" }
}
