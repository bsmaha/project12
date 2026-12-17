package com.project12.companion.core

import java.time.Instant
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneOffset

/** The categories a member can choose, in the website's order. */
object Kinds {
    const val SLEEP = "sleep"
    const val RESTING_HR = "resting_hr"
    const val HRV = "hrv"
    const val WEIGHT = "weight"
    const val STEPS = "steps"
    const val HEART_RATE = "heart_rate"
    const val EXERCISE = "exercise"
    val READ = listOf(SLEEP, RESTING_HR, HRV, WEIGHT, STEPS, HEART_RATE, EXERCISE)
}

/** What the companion reads from Health Connect, reduced to the fields Project12 stores. Nothing else is read. */
sealed interface HealthRecord {
    /** Health Connect's record id (metadata.id), or a per-day key for daily totals: the server deduplicates on it. */
    val id: String

    /** Package of the app that wrote the record (metadata.dataOrigin.packageName), or "health_connect" for totals. */
    val source: String
    val lastModified: Instant?
    val kind: String
}

data class SleepSession(
    override val id: String,
    override val source: String,
    val start: Instant,
    val end: Instant,
    val endOffset: ZoneOffset?,
    override val lastModified: Instant? = null,
) : HealthRecord { override val kind get() = Kinds.SLEEP }

data class RestingHeartRate(
    override val id: String,
    override val source: String,
    val time: Instant,
    val offset: ZoneOffset?,
    val bpm: Long,
    override val lastModified: Instant? = null,
) : HealthRecord { override val kind get() = Kinds.RESTING_HR }

/** Health Connect's HeartRateVariabilityRmssdRecord: RMSSD in milliseconds, the only HRV measure it stores. */
data class HeartRateVariability(
    override val id: String,
    override val source: String,
    val time: Instant,
    val offset: ZoneOffset?,
    val rmssdMs: Double,
    override val lastModified: Instant? = null,
) : HealthRecord { override val kind get() = Kinds.HRV }

data class BodyWeight(
    override val id: String,
    override val source: String,
    val time: Instant,
    val offset: ZoneOffset?,
    val kg: Double,
    override val lastModified: Instant? = null,
) : HealthRecord { override val kind get() = Kinds.WEIGHT }

/** A workout another app recorded: type, start and end only (no route, title or notes). */
data class ExternalWorkout(
    override val id: String,
    override val source: String,
    val start: Instant,
    val end: Instant,
    val offset: ZoneOffset?,
    val exerciseType: Int,
    override val lastModified: Instant? = null,
) : HealthRecord { override val kind get() = Kinds.EXERCISE }

/** Health Connect's own daily total across apps (it removes overlaps), for one local day of the phone. */
data class DailySteps(val date: LocalDate, val count: Long, val origins: Set<String>) : HealthRecord {
    override val id get() = "daily-steps-$date"
    override val source get() = "health_connect"
    override val lastModified: Instant? get() = null
    override val kind get() = Kinds.STEPS
}

data class DailyHeartRate(val date: LocalDate, val avg: Long, val min: Long, val max: Long, val origins: Set<String>) : HealthRecord {
    override val id get() = "daily-heart_rate-$date"
    override val source get() = "health_connect"
    override val lastModified: Instant? get() = null
    override val kind get() = Kinds.HEART_RATE
}

/** A Project12 workout to write to Health Connect, as the website lists it. */
data class OutgoingWorkout(
    val clientRecordId: String,
    val version: Long,
    val deleted: Boolean,
    val start: OffsetDateTime? = null,
    val end: OffsetDateTime? = null,
    /** "calisthenics" or "stretching". */
    val exerciseType: String? = null,
    val title: String? = null,
)

data class Preferences(val read: Set<String>, val writeWorkouts: Boolean)
