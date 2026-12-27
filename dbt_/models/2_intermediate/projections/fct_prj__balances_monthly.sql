{{ config(materialized='view', tags=['refactored', 'projections']) }}

{#- Capital-gains tax on sold investments. Fixed rate, paid only on the gain share of what is sold. -#}
{%- set capital_gains_rate = 0.28 -%}
{#- Cash held at the start, taken out of the opening balance (moved from investments to cash). -#}
{%- set starting_cash = 20000 -%}

with recursive

starting_balances as (
    select
        '2023-12-01'::date as calendar_date,
        sum(balance) as balance
    from {{ ref('fct_blc__balances_daily') }}
    where calendar_date = '2023-12-31'::date
        and currency = 'EUR'
        and account <> 'Nubank C'
    group by calendar_date
),

-- Cash and invested balances, per month (inputs in int_prj__balance_inputs):
--   cash     = cash buffer. Earns the same interest as the investments, is never sold, and carries no tax.
--              Surplus fills it up to cash_target (the next 12 months of expenses). A need draws it down to 0.
--   invested = investments. Interest accrues, and sales trigger the capital-gains tax.
--   gain     = unrealised gain on the invested balance, carried month to month
--   share    = gain share of the invested balance, from the previous month end (0 when the balance is 0)
--   cash_pre = cash after interest and surplus, before any need is covered
--   from_cash = need covered by cash
--   sold     = remaining need grossed up for the tax on the sale: sold x (1 - rate x share) = remaining need,
--              capped at the invested balance after interest
--   tax      = rate x share x sold
--   invest_in = cash above cash_target goes to the investments (cost basis, not a gain)
-- The intermediate values are computed once in lateral subqueries (c, f, s, k, v) and reused by name.
monthly_balance (
    calendar_date,
    simulation_set,
    monthly_rate,
    adjusted_rate,
    apport,
    prev_balance,
    interest,
    sold,
    tax,
    gain,
    invested,
    cash
) as (
    select
        i.calendar_date,
        i.simulation_set,
        i.monthly_rate,
        i.monthly_rate as adjusted_rate,
        i.apport,
        s.balance::double precision as prev_balance,
        0::double precision as interest,
        0::double precision as sold,
        0::double precision as tax,
        0::double precision as gain,
        (s.balance::double precision + i.apport - {{ starting_cash }}) as invested,
        {{ starting_cash }}::double precision as cash
    from {{ ref('int_prj__balance_inputs') }} as i
    inner join starting_balances as s
        on i.calendar_date = s.calendar_date

    union all

    select
        i.calendar_date,
        i.simulation_set,
        i.monthly_rate,
        i.adjusted_rate,
        i.apport,
        (p.invested + p.cash) as prev_balance,
        (p.invested + p.cash) * i.adjusted_rate as interest,
        sl.sold,
        {{ capital_gains_rate }} * c.share * sl.sold as tax,
        -- unrealised gain left after the sale (the sold share of the gain is realised pro rata)
        case
            when p.invested * (1 + i.adjusted_rate) > 0
                then (p.gain + p.invested * i.adjusted_rate)
                    * (1 - sl.sold / (p.invested * (1 + i.adjusted_rate)))
            else 0
        end as gain,
        -- invested balance after interest, sale and cash moved into investments
        p.invested * (1 + i.adjusted_rate) - sl.sold + v.invest_in as invested,
        -- cash after interest, need and the part moved into investments
        k.cash_post - v.invest_in as cash
    from monthly_balance as p
    inner join {{ ref('int_prj__balance_inputs') }} as i
        on p.simulation_set = i.simulation_set
        and (date_trunc('month', p.calendar_date) + interval '1 month')::date = i.calendar_date
    cross join lateral (
        values (
            case when p.invested > 0 then least(1, greatest(0, p.gain / p.invested)) else 0 end,
            p.cash * (1 + i.adjusted_rate) + i.surplus
        )
    ) as c (share, cash_pre)
    cross join lateral (
        values (least(c.cash_pre, i.need))
    ) as f (from_cash)
    cross join lateral (
        values (
            least(
                p.invested * (1 + i.adjusted_rate),
                (i.need - f.from_cash) / (1 - {{ capital_gains_rate }} * c.share)
            )
        )
    ) as sl (sold)
    cross join lateral (
        values (c.cash_pre - f.from_cash)
    ) as k (cash_post)
    cross join lateral (
        values (greatest(0, k.cash_post - i.cash_target))
    ) as v (invest_in)
),

final as (
    select
        calendar_date,
        simulation_set,
        monthly_rate,
        adjusted_rate,
        apport,
        prev_balance,
        interest,
        sold,
        tax,
        cash,
        invested,
        invested + cash as balance
    from monthly_balance
)

select * from final
