# FOREX-AI Local Setup (Windows)

This guide sets up the prototype on one Windows machine using PostgreSQL, FastAPI, and the React dashboard. It uses local CSV demo data; OANDA credentials are optional. The app records analysis results and does not place trades.

## Requirements

- Windows 10 or 11
- Python 3.11 or later, with the Python launcher (`py`)
- Node.js LTS, which includes npm
- PostgreSQL 19 (or a compatible supported PostgreSQL version) running locally
- Git, if cloning the repository

During setup, keep three PowerShell windows available: one for the API, one for the dashboard, and one for the scheduler when you want analysis to run.

## 1. Get the project

If you already have the project folder, open PowerShell there. Otherwise, clone the repository and enter its folder:

```powershell
git clone <repository-url> 1.forex
cd 1.forex
```

Replace `<repository-url>` with the repository address you use. Never put passwords or API tokens in the clone URL.

## 2. Create the local PostgreSQL account and database

Make sure the PostgreSQL service is running. Open SQL Shell (`psql`) or run the `psql.exe` installed with PostgreSQL. The README's original machine used this path; update the versioned folder if your installation differs:

```powershell
& "C:\Program Files\PostgreSQL\19\bin\psql.exe" -h 127.0.0.1 -U postgres -d postgres
```

Enter the password chosen during PostgreSQL installation when prompted. At the `postgres=#` prompt, create the app role and database the first time only:

```sql
CREATE ROLE forex_app LOGIN;
\password forex_app
CREATE DATABASE forex_ai OWNER forex_app;
\q
```

The `\password` prompt does not display typed characters. Choose a private password and keep it for the next step. If `forex_app` or `forex_ai` already exists, do not create it again; use the existing role/database or ask the local database administrator for access. Do not delete an existing database as part of setup.

## 3. Configure the backend

From the project root, create the private settings file and open it:

```powershell
if (-not (Test-Path backend\.env)) { Copy-Item backend\.env.example backend\.env }
notepad backend\.env
```

If `backend/.env` already exists, keep it and edit only the settings you need; do not replace it with the example file.

Set `DB_PASSWORD` to the password for `forex_app`. Replace `AUTH_SECRET` with a new random value. Generate one in a second PowerShell command:

```powershell
py -c "import secrets; print(secrets.token_urlsafe(48))"
```

Copy the printed value into `AUTH_SECRET`, save the file, and close Notepad. Do not share or commit `backend/.env`. OANDA settings can remain as their example values unless you later configure the optional practice-data adapter.

The public candle feed described later needs no API key, account, or extra settings. OANDA remains an optional adapter and is not needed for this setup.

## 4. Install and initialize the backend

From the project root:

```powershell
py -3.11 -m venv backend\.venv
cd backend
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m app.apply_schema
cd ..
```

The schema command is safe to rerun: it creates missing tables and indexes, applies the included compatible column update, and inserts starter pairs only when they are absent. It does not erase existing data. Run it again after pulling project updates that change the schema.

If `py -3.11` is unavailable but a supported Python 3.11+ installation is available, use that install's executable to create the virtual environment, then keep using `backend\.venv\Scripts\python.exe` for the remaining commands.

## 5. Create the first administrator

Run this once for a new database:

```powershell
cd backend
.\.venv\Scripts\python.exe -m app.create_admin
cd ..
```

Choose a username and a password of at least 12 characters. Password prompts do not show typed characters. The command stops if an admin already exists, so it will not replace an existing account.

## 6. Install the dashboard packages

```powershell
cd frontend
npm ci
cd ..
```

`npm ci` installs the exact package versions recorded in `frontend/package-lock.json`. Use it for a clean install; do not delete the lockfile.

## 7. Start and stop the app

In the first PowerShell window, from the project root:

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Check `http://127.0.0.1:8000/api/health` and `http://127.0.0.1:8000/api/health/database` in a browser. The first should show the API is running; the second should confirm PostgreSQL access.

Leave the API window open while using the app. To stop the API, focus that window and press `Ctrl+C`.

In a second PowerShell window, from the project root:

```powershell
cd frontend
npm run dev
```

Open the local address printed by Vite (usually `http://127.0.0.1:5173`) and sign in with the administrator account.

Leave the dashboard window open while using the app. To stop Vite, focus that window and press `Ctrl+C`.

In a third PowerShell window, start the scheduler when you want recurring analysis:

```powershell
cd backend
.\.venv\Scripts\python.exe -m app.scheduler
```

Leave the scheduler window open while analysis should run. To stop it, focus that window and press `Ctrl+C`. Start PostgreSQL before the API, dashboard, or scheduler. Stop the scheduler, dashboard, and API with `Ctrl+C` in each matching window when finished. PostgreSQL can stay running; if you want to stop it too, use Windows Services and leave the database files in place.

## 8. Try the local sample workflow

1. Sign in to the dashboard.
2. Use **Import CSV** and select `backend/data/market_candles_template.csv`.
3. Open **Market analysis**, choose a pair/timeframe, and inspect its chart and indicator values.
4. Open **AI instructions** and create an RSI or MACD threshold instruction. Instructions start disabled; enable one to have the scheduler evaluate it on newly available completed candles.
5. Review **Analysis activity** and the market pattern/regime summaries.

The included prices are illustrative demo values, not live data. Existing demo candles will not produce another instruction result unless a newer completed candle is imported.

## Connect public live candle data

The local prototype now has a read-only connector for BiQuote's public forex candle endpoint. It requires no account, API key, or configuration. The connector sends GET requests for enabled pairs, saves completed OHLC candles to PostgreSQL, skips duplicate candles, and never calls any demo-trading endpoints.

From a backend PowerShell window, fetch recent hourly candles:

```powershell
.\.venv\Scripts\python.exe -m app.import_biquote --timeframe H1 --count 100
```

For ongoing one-minute candles, leave this process running in its own window:

```powershell
.\.venv\Scripts\python.exe -m app.import_biquote --timeframe M1 --count 100 --watch --interval-seconds 60
```

The initial pass fetches up to 100 recent candles for each enabled pair. Later polls request the newest two and insert new completed bars; the dashboard refreshes market data every minute. Choose **M1** in the market timeframe menu to view the one-minute feed. Press `Ctrl+C` in the collector window to stop it. If it was stopped long enough to miss bars, run a one-time import with a larger `--count` to fill the gap.

The provider's rolling history is limited (for example, up to 300 M1 bars and 168 H1 bars), so it is suitable for recent dashboard candles rather than a long-term archive. Its documentation says bars are built from midpoint prices and the current open candle is marked separately; this connector waits for closed bars before saving them. The provider describes its FX quotes as indicative broker-feed data, not exchange-official prices. See the [public API documentation](https://biquote.io/docs/) for endpoint, source, and freshness details.

The previously included OANDA importer remains optional and requires OANDA credentials. No OANDA account is needed for the public BiQuote connection.

## Repeat setup after the first install

For normal use, start PostgreSQL, then start the API and dashboard using the commands above. Start the scheduler if recurring analysis is needed. Do not recreate the role/database or admin account. After a project update, install backend requirements if they changed and rerun `app.apply_schema`; use `npm ci` only when the frontend lockfile has changed or when rebuilding a clean frontend install.

## Common setup problems

- **Database connection failed:** confirm PostgreSQL is running, `backend/.env` has the correct database password, and the role/database names match.
- **Database or role already exists:** keep the existing data; skip the create command and use the existing database account.
- **Authentication is not configured:** replace the example `AUTH_SECRET` with a generated random value, then restart FastAPI.
- **Port is already in use:** stop the other local service using port 8000 or 5173, or configure that service to use another port.
- **Python command not found:** install Python 3.11+ and enable the Python launcher, or use the full path to Python when creating `backend/.venv`.
- **Dashboard dependency install fails:** confirm Node.js LTS is installed, then run `npm ci` again from `frontend`.

## Back up and restore local data

PostgreSQL stores users, imported candles, instructions, and analysis results outside the project files. Back up the `forex_ai` database before maintenance or moving to another machine. The backup contains account names and password hashes, so keep it private. The commands below use PostgreSQL's custom archive format and ask for the database password without showing it.

From the project root, make a backup in the Git-ignored local data folder:

```powershell
$pgBin = "C:\Program Files\PostgreSQL\19\bin"
$backupDir = Join-Path (Get-Location) "local-data\backups"
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backupFile = Join-Path $backupDir "forex_ai-$stamp.dump"
& "$pgBin\pg_dump.exe" -h 127.0.0.1 -U forex_app -W -Fc -f $backupFile forex_ai
if ($LASTEXITCODE -ne 0) { throw "Database backup failed; keep using the original database." }
& "$pgBin\pg_restore.exe" --list $backupFile | Select-Object -First 10
```

Update `$pgBin` if PostgreSQL is installed in a different folder. Keep the printed `$backupFile` value in the same PowerShell window for the restore steps. Do not store backups in `sources/` or commit them to Git.

To verify a backup, restore it into a separate, timestamped test database. This leaves `forex_ai` in place. The first command uses the local PostgreSQL administrator account to create only the new test database:

```powershell
$restoreDb = "forex_ai_restore_$stamp"
& "$pgBin\psql.exe" -h 127.0.0.1 -U postgres -W -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE $restoreDb OWNER forex_app;"
if ($LASTEXITCODE -ne 0) { throw "Could not create the separate restore-check database; the original database is unchanged." }
& "$pgBin\pg_restore.exe" -h 127.0.0.1 -U forex_app -W --exit-on-error --no-owner -d $restoreDb $backupFile
if ($LASTEXITCODE -ne 0) { throw "Restore check failed; the original database is unchanged." }
& "$pgBin\psql.exe" -h 127.0.0.1 -U forex_app -W -d $restoreDb -v ON_ERROR_STOP=1 -c "SELECT 'users' AS table_name, COUNT(*) AS row_count FROM users UNION ALL SELECT 'market_data', COUNT(*) FROM market_data UNION ALL SELECT 'ai_instructions', COUNT(*) FROM ai_instructions UNION ALL SELECT 'instruction_logs', COUNT(*) FROM instruction_logs;"
```

Compare the restored table counts with the original database. If they match, the backup contains the main local account, candle, instruction, and activity tables. Keep the verified copy until you finish recovery. For recovery, stop the API and scheduler, set `DB_NAME` in `backend/.env` to the verified restore database name, restart the API, and check both health endpoints before using the dashboard. The original `forex_ai` database remains available if you need to switch back.

After a restore check is complete, you may remove only the temporary database created for that check. Confirm `$restoreDb` still contains the timestamped `forex_ai_restore_...` name before running this command; never substitute `forex_ai`:

```powershell
& "$pgBin\psql.exe" -h 127.0.0.1 -U postgres -W -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE $restoreDb;"
```

Do not use `DROP DATABASE` or `pg_restore --clean` on the original working database as a routine recovery step. If the PostgreSQL administrator password is unavailable, ask the local database administrator to create the separate restore-check database; the app account is not configured as a database administrator.

## Local data and safety

PostgreSQL holds accounts, imported candles, instructions, and analysis activity. Back up the `forex_ai` database before machine cleanup or database maintenance. Do not delete the database to fix ordinary setup errors. Keep `backend/.env` and any database backups private; common backup file endings are ignored by Git. The optional OANDA adapter is read-only and requires practice credentials; the prototype does not submit broker orders.

The backend checks permissions on each protected request: admins manage accounts, admins/researchers manage instructions and import candles, and all signed-in roles can view market data and analysis. Passwords are stored as Argon2 hashes; access tokens expire after 30 minutes and inactive accounts are rejected. Signing out clears the browser session. Keep private settings in ignored `.env` files, and never paste secrets into source files, screenshots, or logs. Frontend Vite settings are sent to the browser, so never put passwords, API tokens, or other secrets in `frontend/.env` or variables prefixed with `VITE_`.
