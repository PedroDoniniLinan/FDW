{{ config(
    materialized='table',
    tags=['refactored', 'categories', 'main', 'mart', 'rated']
) }}

{%- set time_grain = ['day', 'week', 'month', 'quarter', 'year'] -%}

-- THIS MODEL DOESNOT MATCH THE UPSTREAM
-- PLEASE CHECK NEGATIVE BAALNCES

with

balances as (
    select
        balance_id,
        calendar_date,
        is_end_of_period,
        currency,
        account,
        account_country,
        account_ownership,
        financial_level_1,
        financial_level_2,
        budget_level_1,
        budget_level_2,
        budget_level_3,
        balance
    from {{ ref("fct_blc__balances_enriched_daily") }}
),

transactions as (
    select
        calendar_date,
        currency,
        transaction_type,
        budget_level_1,
        amount
    from {{ ref("fct_trx__transactions_enriched_daily") }}
    where transaction_type = 'Expenses'
    and budget_level_1 not in ('Non-actionable', 'NFT')
),

unioned as (
    {% for t in time_grain %}
    select
        md5(balance_id::text || '{{ t }}')::uuid as grain_id,
        balance_id,
        {%- if t in ['day', 'week', 'month', 'year'] %}
        (date_trunc('{{ t }}', calendar_date)
            + interval '1 {{ t }}' - interval '1 day')::date as calendar_date,{% endif %}
        {%- if t in ['quarter'] %}
        (date_trunc('{{ t }}', calendar_date)
            + interval '3 month' - interval '1 day')::date as calendar_date,{% endif %}
        '{{ t }}' as time_grain,
        currency,
        account,
        account_country,
        account_ownership,
        financial_level_1,
        financial_level_2,
        budget_level_1,
        budget_level_2,
        budget_level_3,
        balance
    from balances
    where is_end_of_period ~* '{{ t }}'
    and balance > 0
    {% if not loop.last %}union all{% endif %}{% endfor %}
),

monthly_expenses as (
    select
        date_trunc('month', calendar_date)::date as month_start,
        currency,
        sum(-amount) as expenses
    from transactions
    group by 1, 2
),

balance_months as (
    select distinct
        currency,
        date_trunc('month', calendar_date)::date as month_start
    from unioned
),

expenses_12m as (
    -- total expenses over the 12 full months before the balance month
    select
        bm.currency,
        bm.month_start,
        coalesce(sum(me.expenses), 0) as total_expenses_12m
    from balance_months as bm
    left join monthly_expenses as me on (
        bm.currency = me.currency
        and bm.month_start - interval '12 months' <= me.month_start
        and bm.month_start > me.month_start
    )
    group by 1, 2
),

latest_expenses_12m as (
    -- 12-month expenses as of the latest balance month of each currency
    select
        e.currency,
        e.total_expenses_12m as total_expenses_12m_latest
    from expenses_12m as e
    where e.month_start = (
        select max(m.month_start) as max_month_start
        from balance_months as m
        where m.currency = e.currency
    )
),

balances_with_ratio as (
    select
        u.grain_id,
        u.balance_id,
        u.calendar_date,
        u.time_grain,
        u.currency,
        u.account,
        u.account_country,
        u.account_ownership,
        u.financial_level_1,
        u.financial_level_2,
        u.budget_level_1,
        u.budget_level_2,
        u.budget_level_3,
        u.balance,
        a.total_expenses_12m,
        l.total_expenses_12m_latest,
        u.balance / nullif(a.total_expenses_12m, 0) as balance_to_expenses_12m,
        u.balance / nullif(l.total_expenses_12m_latest, 0) as balance_to_expenses_12m_latest
    from unioned as u
    left join expenses_12m as a on (
        u.currency = a.currency
        and date_trunc('month', u.calendar_date)::date = a.month_start
    )
    left join latest_expenses_12m as l on u.currency = l.currency
),

final as (
    select
        grain_id,
        balance_id,
        calendar_date,
        time_grain,
        currency,
        account,
        account_country,
        account_ownership,
        financial_level_1,
        financial_level_2,
        budget_level_1,
        budget_level_2,
        budget_level_3,
        balance,
        total_expenses_12m,
        total_expenses_12m_latest,
        balance_to_expenses_12m,
        balance_to_expenses_12m_latest
    from balances_with_ratio
)

select * from final
