package com.project12.companion

import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.lifecycle.lifecycleScope
import com.project12.companion.core.SyncEngine
import com.project12.companion.core.SyncOutcome
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** One plain screen: connect with a code from the website, allow access, sync now, disconnect. Nothing runs in the
 * background and nothing syncs unless the user taps Sync. */
class MainActivity : ComponentActivity() {
    private lateinit var store: PrefsStore
    private lateinit var status: TextView
    private var client: HealthConnectClient? = null

    private val askPermissions = registerForActivityResult(PermissionController.createRequestPermissionResultContract()) {
        refresh(if (it.containsAll(PERMISSIONS)) "Access allowed." else "Access not allowed. Nothing will be read.")
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        store = PrefsStore(this)
        val pad = (20 * resources.displayMetrics.density).toInt()
        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(pad, pad, pad, pad) }
        status = TextView(this).apply { textSize = 17f }
        val server = EditText(this).apply { setText(store.serverUrl); hint = "Website address"; inputType = InputType.TYPE_TEXT_VARIATION_URI }
        val code = EditText(this).apply { hint = "Code from Your data → Sleep and heart rate"; inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS }
        fun button(label: String, action: () -> Unit) = Button(this).apply { text = label; setOnClickListener { action() } }
        col.addView(status)
        col.addView(server)
        col.addView(code)
        col.addView(button("Connect this phone") { work("Connecting…") {
            store.serverUrl = server.text.toString()
            engine().pair(code.text.toString(), Build.MODEL ?: "Android phone"); "Connected. Now allow access."
        } })
        col.addView(button("Allow access to sleep and resting heart rate") { askPermissions.launch(PERMISSIONS) })
        col.addView(button("Sync now") { sync() })
        col.addView(button("Disconnect this phone") { work("Disconnecting…") {
            engine().disconnect(); "Disconnected. Data already sent stays on the website until you delete it there."
        } })
        setContentView(ScrollView(this).apply { addView(col) })
        refresh(null)
    }

    private fun engine(): SyncEngine {
        val c = client ?: error("Health Connect is not available on this phone.")
        return SyncEngine(HealthConnectSource(c), store)
    }

    private fun refresh(message: String?) {
        val sdk = HealthConnectClient.getSdkStatus(this)
        client = if (sdk == HealthConnectClient.SDK_AVAILABLE) HealthConnectClient.getOrCreate(this) else null
        val hc = when (sdk) {
            HealthConnectClient.SDK_AVAILABLE -> "Health Connect is available."
            HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED -> "Update Health Connect from the Play Store first."
            else -> "Health Connect is not available on this phone."
        }
        val linked = if (store.token != null) "This phone is connected to ${store.serverUrl}." else "Not connected."
        status.text = listOfNotNull(message, hc, linked, store.lastSyncedUntil?.let { "Last sync: $it" }).joinToString("\n")
    }

    private fun sync() = lifecycleScope.launch {
        val c = client ?: return@launch refresh("Health Connect is not available on this phone.")
        // Permissions can be revoked at any time in Health Connect: check before every read.
        if (!c.permissionController.getGrantedPermissions().containsAll(PERMISSIONS)) {
            return@launch refresh("Allow access first. Nothing was read.")
        }
        work("Syncing…") {
            when (val r = engine().sync()) {
                is SyncOutcome.Done -> "Synced ${r.read} records: ${r.created} new, ${r.updated} changed, ${r.unchanged} already there" +
                    if (r.rejected > 0) ", ${r.rejected} not accepted." else "."
                SyncOutcome.NotConnected -> "Connect this phone first."
                SyncOutcome.Disconnected -> "The website no longer accepts this phone. Connect it again with a new code."
                is SyncOutcome.Failed -> "Sync failed: ${r.message}"
            }
        }
    }

    private fun work(busy: String, job: () -> String) {
        status.text = busy
        lifecycleScope.launch {
            val msg = withContext(Dispatchers.IO) { runCatching(job).getOrElse { it.message ?: "Something went wrong." } }
            refresh(msg)
        }
    }
}
