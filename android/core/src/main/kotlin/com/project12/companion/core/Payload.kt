package com.project12.companion.core

import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter

/** The `project12.health.v1` upload body (see docs/API.md). Times always carry a UTC offset. */
object Payload {
    const val SCHEMA = "project12.health.v1"
    const val MAX_BATCH = 500

    private fun at(t: Instant, offset: ZoneOffset?): String =
        DateTimeFormatter.ISO_OFFSET_DATE_TIME.format(t.atOffset(offset ?: ZoneOffset.UTC))

    fun sample(r: HealthRecord): JSONObject {
        val o = JSONObject()
        when (r) {
            is SleepSession -> o.put("type", "sleep_session").put("start", at(r.start, r.endOffset)).put("end", at(r.end, r.endOffset))
            is RestingHeartRate -> o.put("type", "resting_heart_rate").put("time", at(r.time, r.offset)).put("bpm", r.bpm)
            is HeartRateVariability -> o.put("type", "hrv_rmssd").put("time", at(r.time, r.offset)).put("rmssd_ms", r.rmssdMs)
            is BodyWeight -> o.put("type", "weight").put("time", at(r.time, r.offset)).put("kg", r.kg)
            is ExternalWorkout -> o.put("type", "exercise_session").put("start", at(r.start, r.offset))
                .put("end", at(r.end, r.offset)).put("exercise_type", r.exerciseType)
            is DailySteps -> return JSONObject().put("type", "daily_steps").put("date", r.date.toString())
                .put("count", r.count).put("origins", JSONArray(r.origins.sorted()))
            is DailyHeartRate -> return JSONObject().put("type", "daily_heart_rate").put("date", r.date.toString())
                .put("avg", r.avg).put("min", r.min).put("max", r.max).put("origins", JSONArray(r.origins.sorted()))
        }
        o.put("id", r.id).put("source", r.source)
        r.lastModified?.let { o.put("last_modified", at(it, ZoneOffset.UTC)) }
        return o
    }

    fun batch(records: List<HealthRecord>): JSONObject {
        require(records.size <= MAX_BATCH) { "at most $MAX_BATCH samples per request" }
        return JSONObject().put("schema", SCHEMA).put("samples", JSONArray(records.map(::sample)))
    }
}
