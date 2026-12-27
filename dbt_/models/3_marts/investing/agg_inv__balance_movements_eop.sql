{{ config(
    tags=['refactored', 'main', 'rated']
) }}

{%- set time_grain = ['day', 'week', 'month', 'quarter', 'year'] -%}

-- Period roll-up of agg_inv__yield_daily: per time grain (day to year, plus total), currency and
-- financial/budget levels. Per period it computes four metrics: opening_balance, apport (external
-- flows, residual), gain (price changes and income that is not work or other-sources) and balance
-- (period-end). Output is long: one row per metric, so opening_balance + apport + gain = balance.
-- Negative and zero balances are kept, so the identity holds.

with

daily_movements as (
    select
        calendar_date,
        currency,
        budget_level_1,
        budget_level_2,
        budget_level_3,
        balance,
        prev_balance,
        interest,
        flow
    from {{ ref("agg_inv__yield_daily") }}
),

calendar as (
    select
        calendar_date,
        is_end_of_period
    from {{ ref("int_com__calendar_daily") }}
),

levels as (
    select distinct
        financial_level_1,
        financial_level_2,
        budget_level_1,
        budget_level_2,
        budget_level_3
    from {{ ref("dim_trx__categories") }}
    where transaction_type = 'Income'
),

daily as (
    select
        m.calendar_date,
        c.is_end_of_period,
        m.currency,
        l.financial_level_1,
        l.financial_level_2,
        m.budget_level_1,
        m.budget_level_2,
        m.budget_level_3,
        m.balance,
        m.prev_balance,
        m.interest,
        m.flow
    from daily_movements as m
    inner join calendar as c
        on m.calendar_date = c.calendar_date
    inner join levels as l
        on m.budget_level_1 = l.budget_level_1
        and m.budget_level_2 = l.budget_level_2
        and m.budget_level_3 = l.budget_level_3
),

bounds as (
    select
        min(calendar_date) as first_date,
        max(calendar_date) as last_date
    from daily
),

unioned as (
    {% for t in time_grain %}
    {%- set period_interval = '3 month' if t == 'quarter' else '1 ' ~ t -%}
    select
        '{{ t }}' as time_grain,
        (
            date_trunc('{{ t }}', calendar_date)
            + interval '{{ period_interval }}'
            - interval '1 day'
        )::date as calendar_date,
        currency,
        financial_level_1,
        financial_level_2,
        budget_level_1,
        budget_level_2,
        budget_level_3,
        coalesce(
            max(prev_balance) filter (where calendar_date = date_trunc('{{ t }}', calendar_date)::date),
            0
        ) as opening_balance,
        sum(flow) as apport,
        sum(interest) as gain,
        max(balance) filter (where is_end_of_period ~* '{{ t }}') as balance
    from daily
    group by 2, 3, 4, 5, 6, 7, 8
    union all
    {% endfor %}
    -- total: the whole history. Opening is the balance before the first day, balance is the last day.
    select
        'total' as time_grain,
        b.last_date as calendar_date,
        d.currency,
        d.financial_level_1,
        d.financial_level_2,
        d.budget_level_1,
        d.budget_level_2,
        d.budget_level_3,
        coalesce(
            max(d.prev_balance) filter (where d.calendar_date = b.first_date),
            0
        ) as opening_balance,
        sum(d.flow) as apport,
        sum(d.interest) as gain,
        max(d.balance) filter (where d.calendar_date = b.last_date) as balance
    from daily as d
    cross join bounds as b
    group by
        b.first_date,
        b.last_date,
        d.currency,
        d.financial_level_1,
        d.financial_level_2,
        d.budget_level_1,
        d.budget_level_2,
        d.budget_level_3
),

keyed as (
    select
        concat_ws(
            '|',
            time_grain,
            calendar_date::text,
            currency,
            coalesce(financial_level_1, ''),
            coalesce(financial_level_2, ''),
            coalesce(budget_level_1, ''),
            coalesce(budget_level_2, ''),
            coalesce(budget_level_3, '')
        ) as period_key,
        time_grain,
        calendar_date,
        currency,
        financial_level_1,
        financial_level_2,
        budget_level_1,
        budget_level_2,
        budget_level_3,
        opening_balance,
        apport,
        gain::double precision as gain,
        balance
    from unioned
),

melted as (
    select
        md5(concat_ws('|', k.period_key, m.metric))::uuid as grain_id,
        k.time_grain,
        k.calendar_date,
        k.currency,
        k.financial_level_1,
        k.financial_level_2,
        k.budget_level_1,
        k.budget_level_2,
        k.budget_level_3,
        m.metric,
        m.value
    from keyed as k
    cross join lateral (
        values
            ('0_opening_balance', k.opening_balance),
            ('1_apport', k.apport),
            ('2_gain', k.gain),
            ('3_balance', k.balance)
    ) as m (metric, value)
    where k.balance is not null
        and (k.balance != 0 or k.opening_balance != 0 or k.apport != 0 or k.gain != 0)
),

final as (
    select
        grain_id,
        calendar_date,
        time_grain,
        currency,
        financial_level_1,
        financial_level_2,
        budget_level_1,
        budget_level_2,
        budget_level_3,
        metric,
        value
    from melted
)

select * from final
