select
    a.event_id,
    a.trip_id,
    a.line_id,
    a.stop_id,
    s.stop_name,
    s.municipality,
    s.comarca,
    s.region_scope,
    s.weather_station_id,
    a.arrival_delay_seconds,
    a.departure_delay_seconds,
    a.delay_minutes,
    a.schedule_relationship,
    a.is_on_time,
    a.is_severe_delay,
    a.is_disrupted,
    {{ classify_delay_bucket('a.arrival_delay_seconds', 'a.schedule_relationship') }} as delay_bucket,
    {{ classify_time_band('a.event_ts') }} as time_band,
    coalesce(w.precip_mm, 0.0) as precip_mm,
    coalesce(w.wind_gust_kmh, 0.0) as wind_gust_kmh,
    coalesce(w.temp_c, 18.0) as temp_c,
    coalesce(w.is_adverse_weather, false) as is_adverse_weather,
    a.ingest_latency_seconds,
    a.event_ts,
    a.observation_hour,
    cast(a.observation_hour as date) as service_date
from {{ ref('stg_stop_arrivals') }} as a
inner join {{ ref('dim_rodalies_stations') }} as s
    on a.stop_id = s.stop_id
left join {{ ref('stg_weather_hourly') }} as w
    on s.weather_station_id = w.weather_station_id
    and a.observation_hour = w.observation_hour
