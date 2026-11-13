select
    trim(alert_id) as alert_id,
    trim(provider) as provider,
    trim(line_id) as line_id,
    trim(cast(stop_id as varchar)) as stop_id,
    trim(region_scope) as region_scope,
    trim(cause) as cause,
    trim(severity) as severity,
    cast(active_start_ts as timestamp) as active_start_ts,
    cast(feed_published_ts as timestamp) as feed_published_ts,
    cast(resolved_ts as timestamp) as resolved_ts,
    date_diff('second', cast(active_start_ts as timestamp), cast(feed_published_ts as timestamp)) as detection_latency_seconds,
    date_diff('minute', cast(active_start_ts as timestamp), cast(resolved_ts as timestamp)) as incident_duration_minutes,
    trim(description_text) as description_text
from {{ ref('raw_line_incidents') }}
