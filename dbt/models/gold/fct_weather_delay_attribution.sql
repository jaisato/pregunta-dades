with baseline as (
    select
        line_id,
        region_scope,
        avg(case when not is_adverse_weather then delay_minutes end) as calm_avg_delay_min
    from {{ ref('fct_stop_punctuality') }}
    group by line_id, region_scope
),
attrib as (
    select
        f.line_id,
        f.region_scope,
        count(*) as total_observations,
        sum(f.delay_minutes) as total_delay_minutes,
        sum(
            case
                when f.is_adverse_weather
                then greatest(0.0, f.delay_minutes - coalesce(b.calm_avg_delay_min, 0.0))
                else 0.0
            end
        ) as weather_attributed_delay_minutes,
        max(f.precip_mm) as max_precip_mm,
        max(f.wind_gust_kmh) as max_wind_gust_kmh
    from {{ ref('fct_stop_punctuality') }} as f
    left join baseline as b
        on f.line_id = b.line_id
        and f.region_scope = b.region_scope
    group by f.line_id, f.region_scope
)
select
    line_id || '|' || region_scope as line_region_key,
    line_id,
    region_scope,
    total_observations,
    round(total_delay_minutes, 2) as total_delay_minutes,
    round(weather_attributed_delay_minutes, 2) as weather_attributed_delay_minutes,
    round(
        case
            when total_delay_minutes > 0
            then least(100.0, 100.0 * weather_attributed_delay_minutes / total_delay_minutes)
            else 0.0
        end,
        2
    ) as weather_explained_share_pct,
    round(max_precip_mm, 1) as max_precip_mm,
    round(max_wind_gust_kmh, 1) as max_wind_gust_kmh
from attrib
