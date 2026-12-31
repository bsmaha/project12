package com.project12.companion

import android.app.Activity
import android.os.Bundle
import android.widget.ScrollView
import android.widget.TextView

/** Opened from the Health Connect permissions screen ("privacy policy"). Must match the Play Console policy. */
class PermissionsRationaleActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val pad = (24 * resources.displayMetrics.density).toInt()
        setContentView(ScrollView(this).apply {
            fitsSystemWindows = true
            addView(TextView(this@PermissionsRationaleActivity).apply {
                setText(R.string.rationale); textSize = 17f; setPadding(pad, pad, pad, pad)
            })
        })
    }
}
