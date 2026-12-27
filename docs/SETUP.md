# Setup

This guide takes you from a fresh clone to a working local environment: Python, PostgreSQL in Docker, dbt, and the
pre-commit checks.

Follow the steps in order. Commands are shown for PowerShell (Windows) and bash (macOS/Linux). Use the one for your
system.

## 1. Install the prerequisites

| Tool | Why | Check |
| --- | --- | --- |
| Git | Clone the repo | `git --version` |
| Python 3.10 or newer | Runs dbt, the DAGs, and the linters (CI uses 3.10) | `python --version` |
| Docker Desktop (or Docker Engine + Compose) | Runs the local PostgreSQL database | `docker --version` and `docker compose version` |
| direnv (optional, recommended) | Loads `.env` automatically in the shell | `direnv version` |

Start Docker Desktop and wait until it reports that it is running before going on.

## 2. Clone the repository

```bash
git clone <repo-url> FDW
cd FDW
git checkout master
```

Work from the repository root (`FDW/`) unless a step says otherwise.

## 3. Create the Python virtual environment

The `venv/` folder is git-ignored, so create it at the repo root.

PowerShell:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

bash:

```bash
python3 -m venv venv
source venv/bin/activate
```

Your prompt should now start with `(venv)`. If PowerShell blocks the activation script, run `Set-ExecutionPolicy -Scope
CurrentUser RemoteSigned` once, then try again.

Install the dependencies:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

This installs dbt (`dbt-core` and `dbt-postgres`), `sqlfluff`, `ruff`, `pandas`, and the Google API client.

## 4. Create your `.env` file

Secrets live in a `.env` file at the repo root. It is git-ignored, so it never gets committed. Never paste its values
into chat, issues, or commits.

Create `.env` in the repo root with these keys. Every key is required. Replace each `<...>` placeholder with the value
you choose:

```dotenv
# Local PostgreSQL (used by docker-compose.yml, dbt, and the Python code)
DB_HOST=<host, usually localhost>
DB_PORT=<host port for PostgreSQL, for example 5433>
DB_USER=<database user name you choose>
DB_PASSWORD=<database password you choose>
DB_DATABASE=<main database name you choose>
DB_DATABASE_DEV=<development database name you choose>

# Google Sheets: path to the service account JSON key on your machine
GOOGLE_SERVICE_ACCOUNT_FILE=<full path to the service account key file>
```

Notes on each value. You choose all of them. Nothing is pre-set.

- **`DB_HOST`**: where the database runs. Use `localhost` when Docker runs on your own machine.
- **`DB_PORT`**: the port on your machine that Docker publishes PostgreSQL on. Pick a free port. If you change it, use
  the same value everywhere. Docker, dbt, and the Python code all read this one variable. Run `docker compose up -d`
  after you change it so the container is recreated with the new port.
- **`DB_USER` / `DB_PASSWORD` / `DB_DATABASE`**: Docker uses these to create the local database in step 5, and dbt and
  the Python code use them to connect. Choose a password only you know. They are local development values, not
  production credentials. If you change them after the database volume exists, the old user and password stay in place.
  Run the reset in step 5 to apply the new values.
- **`DB_DATABASE_DEV`**: the name of the development database. Step 5 creates it. Use a name different from
  `DB_DATABASE`, so experiments never touch the main database.
- **`GOOGLE_SERVICE_ACCOUNT_FILE`**: the full path to a service account key file. Get the key from a teammate. The
  service account must have Viewer access to each spreadsheet the code reads. Store the key outside the repo, or in the
  git-ignored `local/` folder. Never commit it.

Keep `.env` in place. The Python code loads it through `python-dotenv`. dbt does not load it by itself, so see step 7.

### Create a Google Cloud service account

Skip this if a teammate gives you a key file. Otherwise create your own. The code only reads the sheets (it requests the
`spreadsheets.readonly` scope), so the account needs no project role.

1. Open the [Google Cloud console](https://console.cloud.google.com/) and select a project, or create one from the
   project picker.
2. Enable the API. Go to **APIs & Services > Library**, search for **Google Sheets API**, and choose **Enable**.
3. Go to **IAM & Admin > Service Accounts** and choose **Create service account**.
4. Enter a name, for example `fdw-sheets-reader`, and choose **Create and continue**. Skip the optional role and access
   steps, then choose **Done**.
5. Open the new account, go to the **Keys** tab, and choose **Add key > Create new key**. Pick **JSON** and choose
   **Create**. The browser downloads the key file. Google does not keep a copy, so you cannot download it again.
6. Move the file outside the repo, or into the git-ignored `local/` folder. Set `GOOGLE_SERVICE_ACCOUNT_FILE` in `.env`
   to its full path.
7. Copy the account's email address. It is in the console, and in the key file as `client_email`. It looks like
   `fdw-sheets-reader@<project-id>.iam.gserviceaccount.com`.
8. Open each spreadsheet listed in `sheets` in `dags/lib/constants.py`. Choose **Share**, paste the email address, set
   the role to **Viewer**, and send. Clear the notify option if it is offered, since the account has no inbox.

To check the key and the sharing, run this from the repo root with the virtual environment active:

```bash
python -c "import sys; sys.path.insert(0, 'dags')
from lib import google_lib
print(google_lib.get_credentials().service_account_email)"
```

It should print the account's email address. It confirms that the key loads. It does not confirm that each sheet is
shared, so a `403` or `404` on the first read means a spreadsheet was not shared with that email.

If the console refuses to create a key, your organization blocks it with the `iam.disableServiceAccountKeyCreation`
policy. Ask the Google Cloud admin for a key, or use a personal project.

If a key leaks, go back to the **Keys** tab, delete it, and create a new one.

## 5. Start the local PostgreSQL database

The `docker-compose.yml` file starts PostgreSQL 16. Your machine's port comes from `DB_PORT` in `.env`. The container
always listens on 5432 internally. The database name, user, and password come from `DB_DATABASE`, `DB_USER`, and
`DB_PASSWORD` in `.env`. None of these four variables has a default, so Compose stops with an error if one is missing
from `.env`.

The one-step reset script creates the containers, applies `init.sql`, and waits until the database is ready.

PowerShell:

```powershell
.\docker-reset.ps1
```

bash:

```bash
chmod +x docker-reset-lnx.bash
./docker-reset-lnx.bash
```

Both scripts run `docker compose down -v` first, which **deletes all local database data**. On a first setup that is
fine. Do not run them later if you want to keep your local data. For a normal restart, use `docker compose up -d`
instead.

`init.sql` runs only when the database volume is created. It creates the `bronze`, `silver`, and `gold` schemas and
their tables.

Confirm the schemas exist:

```bash
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\dn"'
```

You should see `bronze`, `silver`, and `gold` in the output.

### Create the development database

The dev database is a separate database on the same server. Docker creates only `prod`, so create `dev` once:

```bash
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "CREATE DATABASE dev;"'
```

Replace `dev` with the value of `DB_DATABASE_DEV` in your `.env` if you changed it. Then load the schemas into it, again
using your `DB_DATABASE_DEV` value in place of `dev`:

```bash
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d dev -f /docker-entrypoint-initdb.d/init.sql'
```

This is the database you should use for all experiments.

## 6. Install the dbt packages

From the `dbt_` folder:

```bash
cd dbt_
dbt deps --profiles-dir .
cd ..
```

This downloads `dbt_utils` (version 1.4.1, from `packages.yml`) into `dbt_/dbt_packages/`.

## 7. Load `.env` for dbt

`dbt_/profiles.yml` reads its connection settings from environment variables, and dbt does not read `.env` by itself.
Pick one option.

**Option A: direnv (recommended, macOS/Linux, and Windows with direnv installed).** The repo has a root `.envrc` that
loads `.env`, and `dbt_/.envrc` that loads the root file too.

```bash
direnv allow
```

Run it once from the repo root. direnv then loads `.env` each time you enter the folder.

**Option B: load `.env` into the current PowerShell session.**

```powershell
Get-Content .env | Where-Object { $_ -match '^\s*([^#=]+?)\s*=\s*(.*)$' } | ForEach-Object {
    [Environment]::SetEnvironmentVariable($matches[1], $matches[2], 'Process')
}
```

**Option C: load `.env` into the current bash session.**

```bash
set -a; source .env; set +a
```

Options B and C only last for the current terminal session. Run them again in each new terminal.

`profiles.yml` defaults to the `prod` target. Set the target to `dev` for your work so you never write to production:

PowerShell:

```powershell
$env:DBT_TARGET = "dev"
```

bash:

```bash
export DBT_TARGET=dev
```

## 8. Test the database connection

From the `dbt_` folder, with `.env` loaded and `DBT_TARGET=dev`:

```bash
cd dbt_
dbt debug --profiles-dir .
cd ..
```

The last lines should say `All checks passed!`. If they do not, read the message:

- `Env var required but not provided`: a variable from step 4 is missing or `.env` is not loaded (step 7).
- `connection refused`: Docker is not running, the container is not up (`docker compose ps`), or `DB_PORT` in `.env`
  does not match the port the container is published on.
- `password authentication failed`: `DB_USER` or `DB_PASSWORD` in `.env` does not match the user and password the
  database was created with. If you changed them after step 5, run the reset in step 5 again.

## 9. Install the pre-commit hooks

The repo uses pre-commit to lint Markdown, YAML, and SQL before each commit, and to check the dbt models before each
push.

```bash
pip install pre-commit
pre-commit install
```

The hooks run on every commit and push. To run them on every file once:

```bash
pre-commit run --all-files
```

The SQL lint (`sqlfluff`) compiles the dbt models. That means it needs the dbt packages from step 6 and the variables
from step 7 to be set.

## 10. Check the linters and the project

From the repo root:

```bash
ruff check dags
sqlfluff lint dbt_/models/1_staging --dialect postgres
```

If `sqlfluff` reports errors on files you did not touch, the existing code does not pass the lint yet. Report it. Do not
fix unrelated files in your first change.

## 11. Things to know before you run anything

- **`dags/daily_update.py` writes to the production database.** Its `update_source_from_sheets('prod')` step reads the
  live Google Sheets and writes to `prod`. Do not run it during setup. Use the dev database for experiments.
- **Do not commit secrets.** `.env`, `local/`, and any `client_secret_*.json` or service account key are git-ignored. If
  you see one in `git status`, stop and check before you commit.
- **Do not change `init.sql` on an existing database.** It only runs on a new volume. To apply a schema change to your
  local database, run the new SQL by hand or reset the volume with step 5.
- **The database port comes from `DB_PORT`.** `docker-compose.yml` requires it. `profiles.yml` and `postgresql_lib.py`
  read it too, and fall back to 5433 only when it is unset. The CI workflow uses its own 5432 service and is not
  affected.

## 12. Checklist

Tick these off to confirm the setup is complete:

- [ ] `python --version` reports 3.10 or newer
- [ ] `docker compose ps` shows the `db` service running
- [ ] `docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\dn"'` lists `bronze`, `silver`, and
      `gold`
- [ ] The `dev` database exists and has the same schemas
- [ ] `.env` exists at the repo root and is not tracked by git (`git check-ignore .env` prints `.env`)
- [ ] `cd dbt_ && dbt debug --profiles-dir .` ends with `All checks passed!`
- [ ] `pre-commit run --all-files` runs without crashing
