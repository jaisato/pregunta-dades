-- Governed CLS-protected financial exposure table.
-- Deliberately omits PII column `ops_duty_manager_email` from analytical marts (GDPR data minimization).
select
    trim(exposure_id) as exposure_id,
    cast(service_date as date) as service_date,
    trim(line_id) as line_id,
    trim(region_scope) as region_scope,
    cast(delay_compensation_eur as double) as delay_compensation_eur,
    cast(bus_replacement_cost_eur as double) as bus_replacement_cost_eur,
    cast(sla_penalty_eur as double) as sla_penalty_eur,
    round(
        cast(delay_compensation_eur as double)
        + cast(bus_replacement_cost_eur as double)
        + cast(sla_penalty_eur as double),
        2
    ) as total_financial_exposure_eur
from {{ ref('raw_ops_finance_exposure') }}
