select
    trim(event_id) as event_id,
    trim(trip_id) as trip_id,
    trim(line_id) as line_id,
    trim(cast(stop_id as varchar)) as stop_id,
    cast(arrival_delay_seconds as integer) as arrival_delay_seconds,
    cast(departure_delay_seconds as integer) as departure_delay_seconds,
    round(cast(arrival_delay_seconds as double) / 60.0, 2) as delay_minutes,
    trim(schedule_relationship) as schedule_relationship,
    (trim(schedule_relationship) != 'CANCELED' and cast(arrival_delay_seconds as integer) <= 180) as is_on_time,
    (trim(schedule_relationship) = 'CANCELED' or cast(arrival_delay_seconds as integer) >= 900) as is_severe_delay,
    (trim(schedule_relationship) = 'CANCELED') as is_disrupted,
    cast(ingest_latency_seconds as double) as ingest_latency_seconds,
    cast(event_ts as timestamp) as event_ts,
    cast(observation_hour as timestamp) as observation_hour
from {{ ref('raw_stop_arrivals') }}
