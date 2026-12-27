{{ config(
    materialized='table',
    indexes=[{'columns': ['simulation_set', 'calendar_date'], 'unique': true}],
    tags=['refactored', 'projections']
) }}

{#- One row per simulation set and month: the inputs of the balance recursion in fct_prj__balances_monthly.
    The unique index lets each recursive step look up its month directly instead of scanning every row.
    cash_target is the cash the balance should hold: the expenses of this month and the next 11 months. -#}

{#- DECAY BANDS: how the interest rate falls over time. To change the decay, edit this list only.

    Each simulation set is put in the first band whose min_annual_rate is below its ANNUAL rate
    (the annual rate is rebuilt from the monthly rate, see simulation_set_rates below).
    The last band catches every rate below the previous thresholds.

    For a band, the multiplier applied to the rate is:
      1 before start_year
      then a straight line from 1 down to end_factor, reached at end_year, and kept there after that.
    Effective annual rate in a year = fixed rate x multiplier (approximately, the monthly rate is multiplied).

    Example: 6% in 2071 with the last band = 6% x (1 + (0.58 - 1) x (2071 - 2055) / (2077 - 2055)) = 6% x 0.695 = 4.06%.

    Current bands reproduce the previous behaviour (old monthly thresholds 0.011 and 0.007 = 14.02% and 8.73% a year):
      band 1: annual rate above 14%     -> decay from 2030, falls to 0.23 in 2077
      band 2: annual rate above 8.75%   -> decay from 2045, falls to 0.37 in 2077
      band 3: everything else           -> decay from 2055, falls to 0.58 in 2077
    Keep min_annual_rate in descending order. -#}
{%- set decay_bands = [
    {'min_annual_rate': 0.12, 'start_year': 2046, 'end_year': 2076, 'end_factor': 0.5},
    {'min_annual_rate': 0.06, 'start_year': 2056, 'end_year': 2076, 'end_factor': 0.75},
    {'min_annual_rate': 0.00, 'start_year': 2066, 'end_year': 2076, 'end_factor': 0.95}
] -%}

with

apports as (
    select
        calendar_date,
        simulation_set,
        apport
    from {{ ref('fct_prj__apports_monthly') }}
),

-- monthly expense outflow per simulation set (expenses are stored negative, so flip the sign)
expenses as (
    select
        date_trunc('month', calendar_date)::date as calendar_date,
        simulation_set,
        -sum(amount) as monthly_expenses
    from {{ ref('stg_projections__transactions') }}
    where transaction_type = 'Expenses'
    group by 1, 2
),

-- one decay multiplier per band (decay_1, decay_2, ...), for every month
simulation_months as (
    select
        calendar_date,
        simulation_set
        {%- for band in decay_bands %},
        case
            when extract(year from calendar_date) >= {{ band.start_year }}
                then 1 + ({{ band.end_factor }} - 1)
                    * (least(extract(year from calendar_date), {{ band.end_year }}) - {{ band.start_year }})
                    / {{ band.end_year - band.start_year }}.0
            else 1
        end::double precision as decay_{{ loop.index }}
        {%- endfor %}
    from apports
    group by calendar_date, simulation_set
),

-- monthly rate from the fixed annual rate, then the annual rate rebuilt from that monthly rate (used to pick the band)
simulation_set_rates as (
    select
        simulation_set,
        power(1 + fixed_rate, 1.0 / 12) - 1 as monthly_rate
    from {{ ref('simulation_set_rates') }}
),

simulation_set_annual_rates as (
    select
        simulation_set,
        monthly_rate,
        power(1 + monthly_rate, 12) - 1 as annual_rate
    from simulation_set_rates
),

monthly_inputs as (
    select
        m.calendar_date,
        m.simulation_set,
        r.monthly_rate,
        -- first band whose threshold the annual rate is above; the last band is the fallback
        case
            {%- for band in decay_bands[:-1] %}
            when r.annual_rate > {{ band.min_annual_rate }}
                then r.monthly_rate * m.decay_{{ loop.index }}
            {%- endfor %}
            else r.monthly_rate * m.decay_{{ decay_bands | length }}
        end as adjusted_rate,
        a.apport::double precision as apport,
        greatest(0, -a.apport::double precision) as need,
        greatest(0, a.apport::double precision) as surplus,
        coalesce(e.monthly_expenses, 0)::double precision as monthly_expenses
    from simulation_months as m
    inner join simulation_set_annual_rates as r
        on m.simulation_set = r.simulation_set
    inner join apports as a
        on m.calendar_date = a.calendar_date
        and m.simulation_set = a.simulation_set
    left join expenses as e
        on m.calendar_date = e.calendar_date
        and m.simulation_set = e.simulation_set
),

final as (
    select
        calendar_date,
        simulation_set,
        monthly_rate,
        adjusted_rate,
        apport,
        need,
        surplus,
        sum(monthly_expenses) over (
            partition by simulation_set
            order by calendar_date
            rows between current row and 11 following
        ) as cash_target
    from monthly_inputs
)

select * from final
