package com.project12.companion

import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.Record
import androidx.health.connect.client.records.RestingHeartRateRecord
import androidx.health.connect.client.records.SleepSessionRecord
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import com.project12.companion.core.HealthRecord
import com.project12.companion.core.HealthSource
import com.project12.companion.core.RestingHeartRate
import com.project12.companion.core.SleepSession
import kotlinx.coroutines.runBlocking
import java.time.Instant
import kotlin.reflect.KClass

val PERMISSIONS = setOf(
    HealthPermission.getReadPermission(SleepSessionRecord::class),
    HealthPermission.getReadPermission(RestingHeartRateRecord::class),
)

/** Reads the two record types in a time range, following every page. Call off the main thread. */
class HealthConnectSource(private val client: HealthConnectClient) : HealthSource {
    override fun read(from: Instant, to: Instant): List<HealthRecord> = runBlocking {
        val range = TimeRangeFilter.between(from, to)
        all(SleepSessionRecord::class, range).map {
            SleepSession(it.metadata.id, it.metadata.dataOrigin.packageName, it.startTime, it.endTime, it.endZoneOffset,
                it.metadata.lastModifiedTime)
        } + all(RestingHeartRateRecord::class, range).map {
            RestingHeartRate(it.metadata.id, it.metadata.dataOrigin.packageName, it.time, it.zoneOffset,
                it.beatsPerMinute, it.metadata.lastModifiedTime)
        }
    }

    private suspend fun <T : Record> all(type: KClass<T>, range: TimeRangeFilter): List<T> {
        val out = mutableListOf<T>()
        var page: String? = null
        do {
            val r = client.readRecords(ReadRecordsRequest(type, range, pageToken = page))
            out += r.records
            page = r.pageToken
        } while (!page.isNullOrEmpty()) // pageToken can be "" rather than null on the last page
        return out
    }
}
