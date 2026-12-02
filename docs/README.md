# FDW: using the database

FDW is a personal finance data warehouse. Google Sheets feed a local PostgreSQL database. dbt turns the raw rows into
reporting tables. A Power BI dashboard reads those tables.

```text
Google Sheets -> bronze (raw) -> dbt -> silver (views) / gold (tables) -> Power BI
```

## What is in the database

One PostgreSQL 16 server runs in Docker. It holds two databases:

| Database | Name comes from | Use |
| --- | --- | --- |
| Main (`prod`) | `DB_DATABASE` in `.env` | The data the dashboard reads. |
| Dev | `DB_DATABASE_DEV` in `.env` | Experiments. Use it for anything you are unsure about. |

Each database has three schemas:

| Schema | Content | Built by |
| --- | --- | --- |
| `bronze` | Raw rows copied from the Google Sheets (balances, exchanges, income and expenses, prices, transfers). | `dags/daily_update.py` |
| `silver` | Staging and intermediate dbt models, kept as views. | dbt |
| `gold` | The marts (`dbt_/models/3_marts/`), kept as tables. This is what reporting reads. | dbt |

The gold marts are grouped by subject: balances, investing, projections, and transactions. Their names start with `fct_`
(facts) or `agg_` (aggregates), then a subject prefix, for example `agg_trx__transactions_enriched_daily`.

## Set it up

Follow [SETUP.md](SETUP.md) from a fresh clone. In short:

1. Install Git, Python 3.10 or newer, and Docker Desktop.
2. Create the virtual environment and run `pip install -r requirements.txt`.
3. Create `.env` with the `DB_*` values and `GOOGLE_SERVICE_ACCOUNT_FILE`.
4. Run `docker-reset.ps1` (Windows) or `docker-reset-lnx.bash` (macOS/Linux). This creates the database and the three
   schemas. It also deletes any local data, so use it for a first setup only.
5. Create the dev database, run `dbt deps`, load `.env`, and check the link with `dbt debug`.

## Start and stop the database

From the repo root, with Docker running:

```bash
docker compose up -d      # start (keeps your data)
docker compose ps         # check that the db service is running
docker compose stop       # stop (keeps your data)
```

Do not use `docker compose down -v` or the reset scripts to restart. They delete the data.

## Connect to it

Use the values from your `.env`.

- **From a terminal:** `docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'`
- **From a SQL client or Power BI:** host `localhost`, the port in `DB_PORT`, and the user, password, and database from
  `.env`.

Useful first queries:

```sql
\dn                                   -- list schemas
\dt gold.*                            -- list the reporting tables
select * from gold.agg_trx__transactions_enriched_daily limit 20;
```

## Refresh the data

The refresh is `dags/daily_update.py`. It runs these steps in order:

1. Read the Google Sheets and replace the `bronze` tables (`update_source_from_sheets`).
2. Build the holdings reconciliation models with dbt, then check that balances match (`validate_balances`).
3. Only if the check passes: generate the balance projections, then run `dbt seed` and `dbt run` for every model.

**Warning:** the script writes to the main (`prod`) database. Do not run it during setup or testing.

To rebuild models by hand, load `.env`, set `DBT_TARGET`, and run dbt from the `dbt_` folder:

```bash
cd dbt_
dbt run --profiles-dir .                                        # all models
dbt run --profiles-dir . --select agg_trx__transactions_enriched_daily+   # one model and what depends on it
```

`DBT_TARGET` defaults to `prod`. Set it to `dev` to work safely:

```powershell
$env:DBT_TARGET = "dev"
```

## The Power BI dashboard

The dashboard reads the `gold` tables over a PostgreSQL connection. It is saved in `.pbix` files in the repo root. The
`.pbix` files are git-ignored, so they are not versioned and each copy lives only on the machine that has it.

How it connects:

- Each Power BI source is a Power Query (M) step that calls `PostgreSQL.Database("localhost:5433", "prod", [Query =
  "..."])` with a `select` over one gold table.
- The server is `localhost:5433` and the database is `prod`. If your `DB_PORT` or `DB_DATABASE` is different, change the
  server and database in each query.
- Numeric columns are cast to `double precision` in the query, because Power BI does not read Postgres `numeric` well.
- Power BI asks you to sign in the first time. Use the `DB_USER` and `DB_PASSWORD` from `.env`. No credentials are
  stored in the queries.

To add a new gold model to the dashboard, run the `/model-to-powerquery <model>` skill. It writes the M query to
`powerquery/<model>.pq`. In Power BI, choose **Transform data**, create a blank query, open **Advanced Editor**, and
paste the query.

To see new data in the dashboard:

1. Make sure Docker and the database are running.
2. Run the daily update, or the dbt models you changed, against `prod`.
3. In Power BI, choose **Refresh**.

### Not documented yet

The repo does not say these things, so they are left out on purpose:

- Which `.pbix` file is the current dashboard. The root holds `Master dashboard.pbix`, `Master dashboard New.pbix`, and
  `Master dashboard (DEPRECATED).pbix`.
- The dashboard's pages and visuals, and which gold model feeds each one.
- Whether the dashboard refreshes on a schedule or only by hand.

Add them here once confirmed.

## Rules to keep

- Treat `prod` as read-only unless you are running the daily update on purpose.
- Never commit `.env`, `local/`, or any service account or client secret file.
- Do not edit `init.sql` to change an existing database. It only runs when the volume is created.
