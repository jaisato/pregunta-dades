select
    trim(line_id) as line_id,
    trim(gtfs_route_id) as gtfs_route_id,
    trim(line_name) as line_name,
    trim(route_color_hex) as route_color_hex,
    trim(primary_region_scope) as region_scope
from {{ ref('raw_rodalies_lines') }}
