with station_perf as (
    select
        stop_id,
        count(*) as arrivals_count,
        round(100.0 * sum(case when is_on_time then 1 else 0 end) / count(*), 2) as station_punctuality_pct,
        round(avg(delay_minutes), 2) as station_avg_delay_min
    from {{ ref('fct_stop_punctuality') }}
    group by stop_id
)
select
    s.stop_id,
    s.stop_name,
    s.municipality,
    s.comarca,
    s.region_scope,
    cast(b.metro_lines_count as integer) as metro_lines_count,
    cast(b.fgc_or_tram_links as integer) as fgc_or_tram_links,
    cast(b.bicing_docks_within_300m as integer) as bicing_docks_within_300m,
    cast(b.bus_routes_count as integer) as bus_routes_count,
    cast(b.intermodal_connectivity_score as double) as intermodal_connectivity_score,
    coalesce(sp.arrivals_count, 0) as arrivals_count,
    coalesce(sp.station_punctuality_pct, 100.0) as station_punctuality_pct,
    coalesce(sp.station_avg_delay_min, 0.0) as station_avg_delay_min
from {{ ref('dim_rodalies_stations') }} as s
inner join {{ ref('raw_opendatabcn_intermodal') }} as b
    on s.stop_id = trim(cast(b.stop_id as varchar))
left join station_perf as sp
    on s.stop_id = sp.stop_id
