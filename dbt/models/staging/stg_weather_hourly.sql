select
    trim(cast(weather_station_id as varchar)) as weather_station_id,
    cast(observation_hour as timestamp) as observation_hour,
    cast(precip_mm as double) as precip_mm,
    cast(wind_gust_kmh as double) as wind_gust_kmh,
    cast(temp_c as double) as temp_c,
    (cast(precip_mm as double) >= 10.0 or cast(wind_gust_kmh as double) >= 55.0) as is_adverse_weather
from {{ ref('raw_weather_hourly') }}
