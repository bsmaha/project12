package com.project12.companion.core

import java.time.Instant
import java.time.ZoneOffset

/** What the companion reads from Health Connect, reduced to the fields Project12 stores. Nothing else is read. */
sealed interface HealthRecord {
    /** Health Connect's record id (metadata.id): the server deduplicates on it. */
    val id: String

    /** Package of the app that wrote the record to Health Connect (metadata.dataOrigin.packageName). */
    val source: String
    val lastModified: Instant?
}

data class SleepSession(
    override val id: String,
    override val source: String,
    val start: Instant,
    val end: Instant,
    val endOffset: ZoneOffset?,
    override val lastModified: Instant? = null,
) : HealthRecord

data class RestingHeartRate(
    override val id: String,
    override val source: String,
    val time: Instant,
    val offset: ZoneOffset?,
    val bpm: Long,
    override val lastModified: Instant? = null,
) : HealthRecord
