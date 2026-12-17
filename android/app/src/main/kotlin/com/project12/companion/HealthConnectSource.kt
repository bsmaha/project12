package com.project12.companion

import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.HeartRateRecord
import androidx.health.connect.client.records.HeartRateVariabilityRmssdRecord
import androidx.health.connect.client.records.Record
import androidx.health.connect.client.records.RestingHeartRateRecord
import androidx.health.connect.client.records.SleepSessionRecord
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.records.WeightRecord
import androidx.health.connect.client.records.metadata.DataOrigin
import androidx.health.connect.client.records.metadata.Device
import androidx.health.connect.client.records.metadata.Metadata
import androidx.health.connect.client.request.AggregateGroupByPeriodRequest
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import com.project12.companion.core.BodyWeight
import com.project12.companion.core.DailyHeartRate
import com.project12.companion.core.DailySteps
import com.project12.companion.core.ExternalWorkout
import com.project12.companion.core.HealthRecord
import com.project12.companion.core.HealthSource
import com.project12.companion.core.HeartRateVariability
import com.project12.companion.core.Kinds
import com.project12.companion.core.OutgoingWorkout
import com.project12.companion.core.RestingHeartRate
import com.project12.companion.core.SleepSession
import com.project12.companion.core.WorkoutSink
import kotlinx.coroutines.runBlocking
import java.time.Instant
import java.time.Period
import java.time.ZoneId
import kotlin.reflect.KClass

const val OWN_PACKAGE = "com.project12.companion"

/** The Health Connect read permission behind each category the member can choose. Nothing else is requested. */
val READ_PERMISSION = mapOf(
    Kinds.SLEEP to HealthPermission.getReadPermission(SleepSessionRecord::class),
    Kinds.RESTING_HR to HealthPermission.getReadPermission(RestingHeartRateRecord::class),
    Kinds.HRV to HealthPermission.getReadPermission(HeartRateVariabilityRmssdRecord::class),
    Kinds.WEIGHT to HealthPermission.getReadPermission(WeightRecord::class),
    Kinds.STEPS to HealthPermission.getReadPermission(StepsRecord::class),
    Kinds.HEART_RATE to HealthPermission.getReadPermission(HeartRateRecord::class),
    Kinds.EXERCISE to HealthPermission.getReadPermission(ExerciseSessionRecord::class),
)
val WRITE_WORKOUTS = HealthPermission.getWritePermission(ExerciseSessionRecord::class)
const val BACKGROUND_READ = HealthPermission.PERMISSION_READ_HEALTH_DATA_IN_BACKGROUND

/** Reads the chosen categories in a time range, following every page. Call off the main thread. Steps and heart rate
 * are Health Connect's own daily aggregates (it removes overlaps between apps), never raw samples. */
class HealthConnectSource(private val client: HealthConnectClient, private val zone: ZoneId = ZoneId.systemDefault()) : HealthSource {
    override fun read(from: Instant, to: Instant, kinds: Set<String>): List<HealthRecord> = runBlocking {
        val range = TimeRangeFilter.between(from, to)
        val out = mutableListOf<HealthRecord>()
        if (Kinds.SLEEP in kinds) out += all(SleepSessionRecord::class, range).map {
            SleepSession(it.metadata.id, it.metadata.dataOrigin.packageName, it.startTime, it.endTime, it.endZoneOffset, it.metadata.lastModifiedTime)
        }
        if (Kinds.RESTING_HR in kinds) out += all(RestingHeartRateRecord::class, range).map {
            RestingHeartRate(it.metadata.id, it.metadata.dataOrigin.packageName, it.time, it.zoneOffset, it.beatsPerMinute, it.metadata.lastModifiedTime)
        }
        if (Kinds.HRV in kinds) out += all(HeartRateVariabilityRmssdRecord::class, range).map {
            HeartRateVariability(it.metadata.id, it.metadata.dataOrigin.packageName, it.time, it.zoneOffset, it.heartRateVariabilityMillis, it.metadata.lastModifiedTime)
        }
        if (Kinds.WEIGHT in kinds) out += all(WeightRecord::class, range).map {
            BodyWeight(it.metadata.id, it.metadata.dataOrigin.packageName, it.time, it.zoneOffset, it.weight.inKilograms, it.metadata.lastModifiedTime)
        }
        if (Kinds.EXERCISE in kinds) out += all(ExerciseSessionRecord::class, range)
            .filter { it.metadata.dataOrigin.packageName != OWN_PACKAGE } // never our own workouts back
            .map { ExternalWorkout(it.metadata.id, it.metadata.dataOrigin.packageName, it.startTime, it.endTime, it.startZoneOffset, it.exerciseType, it.metadata.lastModifiedTime) }
        if (Kinds.STEPS in kinds || Kinds.HEART_RATE in kinds) {
            // Whole local days on the phone's clock, so a day's total is replaced, not added to, on the next sync.
            val days = TimeRangeFilter.between(from.atZone(zone).toLocalDate().atStartOfDay(), to.atZone(zone).toLocalDateTime())
            val metrics = buildSet {
                if (Kinds.STEPS in kinds) add(StepsRecord.COUNT_TOTAL)
                if (Kinds.HEART_RATE in kinds) { add(HeartRateRecord.BPM_AVG); add(HeartRateRecord.BPM_MIN); add(HeartRateRecord.BPM_MAX) }
            }
            for (g in client.aggregateGroupByPeriod(AggregateGroupByPeriodRequest(metrics, days, Period.ofDays(1)))) {
                val date = g.startTime.toLocalDate()
                val origins = g.result.dataOrigins.map { it.packageName }.toSet()
                g.result[StepsRecord.COUNT_TOTAL]?.let { out += DailySteps(date, it, origins) }
                val avg = g.result[HeartRateRecord.BPM_AVG]
                val min = g.result[HeartRateRecord.BPM_MIN]
                val max = g.result[HeartRateRecord.BPM_MAX]
                if (avg != null && min != null && max != null) out += DailyHeartRate(date, avg, min, max, origins)
            }
        }
        out
    }

    private suspend fun <T : Record> all(type: KClass<T>, range: TimeRangeFilter, origins: Set<DataOrigin> = emptySet()): List<T> {
        val out = mutableListOf<T>()
        var page: String? = null
        do {
            val r = client.readRecords(ReadRecordsRequest(type, range, dataOriginFilter = origins, pageToken = page))
            out += r.records
            page = r.pageToken
        } while (!page.isNullOrEmpty()) // pageToken can be "" rather than null on the last page
        return out
    }

    /** clientRecordIds of the exercise records this app wrote in a time range; used only to count what removal finds. */
    suspend fun ownWorkoutClientIds(from: Instant, to: Instant): Set<String> =
        all(ExerciseSessionRecord::class, TimeRangeFilter.between(from, to), setOf(DataOrigin(OWN_PACKAGE)))
            .filter { it.metadata.dataOrigin.packageName == OWN_PACKAGE }.mapNotNull { it.metadata.clientRecordId }.toSet()
}

/** Writes Project12 workouts as Health Connect exercise sessions: real start and end, type and title only. */
class HealthConnectSink(private val client: HealthConnectClient, private val source: HealthConnectSource) : WorkoutSink {
    override fun upsert(workouts: List<OutgoingWorkout>) = runBlocking {
        val records = workouts.map { w ->
            ExerciseSessionRecord(
                startTime = w.start!!.toInstant(), startZoneOffset = w.start!!.offset,
                endTime = w.end!!.toInstant(), endZoneOffset = w.end!!.offset,
                // Same clientRecordId + a higher version = Health Connect updates the record instead of adding one.
                metadata = Metadata.activelyRecorded(Device(type = Device.TYPE_UNKNOWN), w.clientRecordId, w.version),
                exerciseType = if (w.exerciseType == "stretching") ExerciseSessionRecord.EXERCISE_TYPE_STRETCHING
                               else ExerciseSessionRecord.EXERCISE_TYPE_CALISTHENICS,
                title = w.title,
            )
        }
        for (chunk in records.chunked(100)) client.insertRecords(chunk)
    }

    override fun delete(clientRecordIds: List<String>) = runBlocking {
        // By client id: only records this app wrote can match.
        client.deleteRecords(ExerciseSessionRecord::class, emptyList(), clientRecordIds)
    }

    override fun removeOwn(clientRecordIds: Collection<String>): Int = runBlocking {
        if (clientRecordIds.isEmpty()) return@runBlocking 0
        // Delete by clientRecordId only: Health Connect deletes just this app's records with those ids, so another
        // account's workouts (other ids) and other apps' records are never touched. Never by time range.
        val now = Instant.now()
        val present = runCatching { source.ownWorkoutClientIds(now.minusSeconds(3L * 366 * 86400), now.plusSeconds(86400)) }.getOrNull()
        val ids = clientRecordIds.toSet().let { all -> present?.let { p -> all.filter(p::contains) } ?: all.toList() }
        ids.chunked(100).forEach { client.deleteRecords(ExerciseSessionRecord::class, emptyList(), it) }
        ids.size
    }
}
