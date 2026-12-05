-- Every period must reconcile: opening_balance + apport + gain = balance (tolerance one cent).
-- The model is long (one row per metric), so pivot back to one row per period first.
with pivoted as (
    select
        time_grain,
        calendar_date,
        currency,
        financial_level_1,
        financial_level_2,
        budget_level_1,
        budget_level_2,
        budget_level_3,
        coalesce(sum(value) filter (where metric = 'opening_balance'), 0) as opening_balance,
        coalesce(sum(value) filter (where metric = 'apport'), 0) as apport,
        coalesce(sum(value) filter (where metric = 'gain'), 0) as gain,
        coalesce(sum(value) filter (where metric = 'balance'), 0) as balance
    from {{ ref("agg_inv__balance_movements_eop") }}
    group by 1, 2, 3, 4, 5, 6, 7, 8
)

select *
from pivoted
where abs(opening_balance + apport + gain - balance) > 0.01
