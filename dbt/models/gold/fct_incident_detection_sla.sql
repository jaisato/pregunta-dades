select
    alert_id,
    provider,
    line_id,
    stop_id,
    region_scope,
    cause,
    severity,
    active_start_ts,
    feed_published_ts,
    resolved_ts,
    cast(active_start_ts as date) as service_date,
    round(cast(detection_latency_seconds as double) / 60.0, 2) as detection_latency_minutes,
    cast(incident_duration_minutes as double) as incident_duration_minutes,
    (detection_latency_seconds <= 300) as within_5min_detection_sla,
    (severity = 'SEVERE') as is_severe_incident,
    description_text
from {{ ref('stg_line_incidents') }}
