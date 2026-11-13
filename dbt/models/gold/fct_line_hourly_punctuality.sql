select
    line_id || '|' || region_scope || '|' || strftime(observation_hour, '%Y-%m-%dT%H:00:00Z') as line_hour_key,
    line_id,
    region_scope,
    observation_hour,
    service_date,
    time_band,
    count(*) as stop_events_count,
    sum(case when is_on_time then 1 else 0 end) as on_time_count,
    sum(case when is_severe_delay then 1 else 0 end) as severe_delay_count,
    sum(case when is_disrupted then 1 else 0 end) as disrupted_count,
    round(100.0 * sum(case when is_on_time then 1 else 0 end) / count(*), 2) as punctuality_pct,
    round(avg(delay_minutes), 2) as avg_delay_minutes,
    round(quantile_cont(arrival_delay_seconds, 0.95), 1) as p95_delay_seconds
from {{ ref('fct_stop_punctuality') }}
group by line_id, region_scope, observation_hour, service_date, time_band
