with comarca_delays as (
    select
        comarca,
        region_scope,
        count(*) as observed_arrivals,
        sum(delay_minutes) as accumulated_delay_minutes,
        round(100.0 * sum(case when is_on_time then 1 else 0 end) / count(*), 2) as comarca_punctuality_pct
    from {{ ref('fct_stop_punctuality') }}
    group by comarca, region_scope
)
select
    trim(d.comarca) as comarca,
    trim(d.region_scope) as region_scope,
    cast(d.population_2026 as bigint) as population_2026,
    cast(d.rfdb_per_capita_eur as double) as rfdb_per_capita_eur,
    cast(d.daily_rail_commuters_est as bigint) as daily_rail_commuters_est,
    coalesce(cd.observed_arrivals, 0) as observed_arrivals,
    round(coalesce(cd.accumulated_delay_minutes, 0.0), 2) as accumulated_delay_minutes,
    coalesce(cd.comarca_punctuality_pct, 100.0) as comarca_punctuality_pct,
    round(
        10000.0 * coalesce(cd.accumulated_delay_minutes, 0.0) / cast(d.population_2026 as double),
        4
    ) as delay_minutes_per_10k_inhabitants,
    cast(i.ine_ridership_index as double) as ine_ridership_index,
    cast(i.yoy_variation_pct as double) as ine_yoy_variation_pct,
    cast(i.monthly_passengers_thousands as double) as ine_monthly_passengers_thousands
from {{ ref('raw_idescat_comarca_demographics') }} as d
left join comarca_delays as cd
    on trim(d.comarca) = cd.comarca
left join {{ ref('raw_ine_ridership_monthly') }} as i
    on trim(d.region_scope) = trim(i.region_scope)
