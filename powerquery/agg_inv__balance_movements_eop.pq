let
    Source = PostgreSQL.Database(
        "localhost:5433",
        "prod",
        [
            Query = "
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
                    value::double precision as value
                from gold.agg_inv__balance_movements_eop
            "
        ]
    )
in
    Source
