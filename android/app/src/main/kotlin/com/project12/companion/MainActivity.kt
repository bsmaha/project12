package com.project12.companion

import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.HealthConnectFeatures
import androidx.health.connect.client.PermissionController
import androidx.lifecycle.lifecycleScope
import com.project12.companion.core.Kinds
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** One plain screen: connect, choose what to exchange, allow access, sync (now, on open, or in the background),
 * remove Project12 workouts from Health Connect, disconnect. */
class MainActivity : ComponentActivity() {
    private lateinit var store: PrefsStore
    private lateinit var status: TextView
    private var client: HealthConnectClient? = null
    private val readBoxes = mutableMapOf<String, CheckBox>()
    private lateinit var writeBox: CheckBox
    private lateinit var openBox: CheckBox
    private lateinit var backgroundBox: CheckBox

    private val askPermissions = registerForActivityResult(PermissionController.createRequestPermissionResultContract()) {
        refresh("Access updated. Anything not allowed is skipped; the rest still syncs.")
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        store = PrefsStore(this)
        val pad = (20 * resources.displayMetrics.density).toInt()
        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(pad, pad, pad, pad) }
        fun label(text: String) = TextView(this).apply { this.text = text; textSize = 17f; setPadding(0, pad / 2, 0, 0) }
        fun button(text: String, action: () -> Unit) = Button(this).apply { this.text = text; setOnClickListener { action() } }
        status = TextView(this).apply { textSize = 17f }
        val server = EditText(this).apply { setText(store.serverUrl); hint = "Website address"; inputType = InputType.TYPE_TEXT_VARIATION_URI }
        val code = EditText(this).apply { hint = "Code from Profile → Health Connect"; inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS }
        col.addView(status)
        col.addView(server)
        col.addView(code)
        col.addView(button("Connect this phone") { work("Connecting…") {
            // Saved only if pairing works; until then the phone stays bound to its current website.
            SyncRunner.engine(this, hc()).pair(server.text.toString(), code.text.toString(), Build.MODEL ?: "Android phone")
            loadChoices(); "Connected. Choose what to exchange, then allow access."
        } })
        col.addView(label("Copy to Project12"))
        for (k in Kinds.READ) readBoxes[k] = CheckBox(this).apply { text = SyncRunner.LABELS[k]!!.replaceFirstChar(Char::uppercase); col.addView(this) }
        col.addView(label("Add to Health Connect"))
        writeBox = CheckBox(this).apply { text = "My Project12 workouts (time and type only)"; col.addView(this) }
        col.addView(button("Save choices and allow access") { saveAndAsk() })
        col.addView(label("When to sync"))
        openBox = CheckBox(this).apply { text = "When I open this app"; isChecked = store.syncOnOpen
            setOnCheckedChangeListener { _, on -> store.syncOnOpen = on }; col.addView(this) }
        backgroundBox = CheckBox(this).apply { text = "In the background, every few hours"; isChecked = store.backgroundSync
            setOnCheckedChangeListener { _, on -> background(on) }; col.addView(this) }
        col.addView(button("Sync now") { sync() })
        col.addView(button("Remove Project12 workouts from Health Connect") { work("Removing…") {
            val (n, told) = SyncRunner.engine(this, hc()).removeProject12Workouts()
            withContext(Dispatchers.Main) { writeBox.isChecked = false }
            "Removed $n Project12 workouts from Health Connect. Adding workouts is now off" +
                if (told) "." else " on this phone. The website couldn't be reached; it is told at the next sync, and " +
                    "nothing is added again until you turn it back on."
        } })
        col.addView(button("Disconnect this phone") { work("Disconnecting…") {
            SyncRunner.engine(this, hc()).disconnect()
            "Disconnected. Data already sent stays on the website until you delete it there. Workouts already in " +
                "Health Connect stay until you remove them with the button above."
        } })
        // Android 15 and later draw an app under the status and navigation bars: keep every line and button clear of them.
        setContentView(ScrollView(this).apply { fitsSystemWindows = true; addView(col) })
        refresh(null)
        if (store.binding != null) work("Loading…") { loadChoices(); null }
    }

    override fun onStart() {
        super.onStart()
        if (store.syncOnOpen && store.binding != null && client != null) sync()
    }

    private fun hc(): HealthConnectClient = client ?: error("Health Connect is not available on this phone.")

    private fun chosenRead() = readBoxes.filterValues { it.isChecked }.keys

    /** Ask the website what is chosen, and show it. Runs off the main thread. */
    private suspend fun loadChoices() {
        val engine = SyncRunner.engine(this, hc())
        val p = engine.preferences() ?: return
        val writeOff = engine.writeOffPending() // removed on this phone: off until turned on again here
        withContext(Dispatchers.Main) {
            readBoxes.forEach { (k, box) -> box.isChecked = k in p.read }
            writeBox.isChecked = p.writeWorkouts && !writeOff
        }
    }

    private fun saveAndAsk() = lifecycleScope.launch {
        val read = chosenRead()
        val write = writeBox.isChecked
        val saved = withContext(Dispatchers.IO) { runCatching { SyncRunner.engine(this@MainActivity, hc()).setPreferences(read, write) } }
        if (saved.isFailure) return@launch refresh("Couldn't save: ${saved.exceptionOrNull()?.message}")
        val wanted = read.mapNotNull(READ_PERMISSION::get).toMutableSet()
        if (write) wanted += WRITE_WORKOUTS
        if (store.backgroundSync) wanted += BACKGROUND_READ
        val granted = hc().permissionController.getGrantedPermissions()
        if (wanted.isEmpty() || granted.containsAll(wanted)) refresh("Saved.") else askPermissions.launch(wanted)
    }

    private fun background(on: Boolean) = lifecycleScope.launch {
        val c = client ?: return@launch
        val supported = c.features.getFeatureStatus(HealthConnectFeatures.FEATURE_READ_HEALTH_DATA_IN_BACKGROUND) ==
            HealthConnectFeatures.FEATURE_STATUS_AVAILABLE
        store.backgroundSync = on
        SyncRunner.schedule(this@MainActivity, on)
        when {
            !on -> refresh("Background sync is off.")
            !supported -> refresh("Background sync is on for adding workouts. This Health Connect version can't read in the background, so reading happens when you open the app.")
            BACKGROUND_READ !in c.permissionController.getGrantedPermissions() -> askPermissions.launch(setOf(BACKGROUND_READ))
            else -> refresh("Background sync is on.")
        }
    }

    private fun refresh(message: String?) {
        val sdk = HealthConnectClient.getSdkStatus(this)
        client = if (sdk == HealthConnectClient.SDK_AVAILABLE) HealthConnectClient.getOrCreate(this) else null
        val hc = when (sdk) {
            HealthConnectClient.SDK_AVAILABLE -> null
            HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED -> "Update Health Connect from the Play Store first."
            else -> "Health Connect is not available on this phone."
        }
        val linked = store.binding?.let { "Connected to ${it.origin}." } ?: "Not connected."
        status.text = listOfNotNull(message, hc, linked, store.lastResult?.let { "Last sync $it" }).joinToString("\n")
    }

    private fun sync() {
        if (client == null) return refresh("Health Connect is not available on this phone.")
        work("Syncing…") { SyncRunner.run(this, background = false) }
    }

    private fun work(busy: String, job: suspend () -> String?) {
        status.text = busy
        lifecycleScope.launch {
            val msg = withContext(Dispatchers.IO) { runCatching { job() }.getOrElse { it.message ?: "Something went wrong." } }
            refresh(msg)
        }
    }
}
