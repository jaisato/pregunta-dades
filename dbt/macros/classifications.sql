{% macro classify_delay_bucket(delay_sec_col, sched_rel_col) -%}
case
    when {{ sched_rel_col }} = 'CANCELED' or {{ delay_sec_col }} >= 900 then 'SEVERE_INCIDENT'
    when {{ delay_sec_col }} > 360 then 'MAJOR_DELAY'
    when {{ delay_sec_col }} > 180 then 'MINOR_DELAY'
    else 'ON_TIME'
end
{%- endmacro %}

{% macro classify_time_band(ts_col) -%}
case
    when extract('hour' from {{ ts_col }}) between 6 and 9 then 'MORNING_PEAK'
    when extract('hour' from {{ ts_col }}) between 10 and 15 then 'MIDDAY'
    when extract('hour' from {{ ts_col }}) between 16 and 20 then 'EVENING_PEAK'
    else 'OFF_PEAK'
end
{%- endmacro %}
