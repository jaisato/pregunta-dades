select
    trim(cast(s.stop_id as varchar)) as stop_id,
    trim(s.stop_name) as stop_name,
    trim(s.municipality) as municipality,
    trim(s.comarca) as comarca,
    trim(s.region_scope) as region_scope,
    trim(cast(s.weather_station_id as varchar)) as weather_station_id,
    coalesce(b.intermodal_connectivity_score, 50.0) as intermodal_connectivity_score
from {{ ref('raw_rodalies_stations') }} as s
left join {{ ref('raw_opendatabcn_intermodal') }} as b
    on trim(cast(s.stop_id as varchar)) = trim(cast(b.stop_id as varchar))
