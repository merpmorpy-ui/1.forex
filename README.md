# FOREX-AI

Starter implementation for the FOREX-AI market analysis and trading simulation project.

## Start locally

You need Python 3.11+ and Node.js LTS installed.

1. In a terminal, install and start the API:

   ```powershell
   cd backend
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   uvicorn app.main:app --reload
   ```

2. In a second terminal, install and start the dashboard:

   ```powershell
   cd frontend
   npm install
   npm run dev
   ```

3. Open the local URL printed by Vite (usually http://localhost:5173). The API health check is at http://127.0.0.1:8000/api/health.

The current version includes a PostgreSQL-backed dashboard, login with admin, researcher, and viewer roles, market candle import and charts, core indicators, rule storage, and a recurring analysis scheduler with a results feed. Demo candle prices are illustrative. It does not place trades or provide financial advice. OANDA credentials and distributed background processing remain optional setup for later.

## PostgreSQL foundation

PostgreSQL 19 is installed locally at `C:\Program Files\PostgreSQL\19`. Its server is available at `127.0.0.1:5432`. In a PowerShell window, open SQL Shell with:

```powershell
& "C:\Program Files\PostgreSQL\19\bin\psql.exe" -h 127.0.0.1 -U postgres -d postgres
```

At the password prompt, type the password you chose during PostgreSQL setup and press Enter. The terminal intentionally shows no characters while you type. At the `postgres=#` prompt, create a separate account for the app and a database it owns:

```sql
CREATE ROLE forex_app LOGIN;
\password forex_app
CREATE DATABASE forex_ai OWNER forex_app;
\q
```

The `\password` command prompts for the new app password without displaying it. Apply the schema as that app account:

```powershell
& "C:\Program Files\PostgreSQL\19\bin\psql.exe" -h 127.0.0.1 -U forex_app -d forex_ai -f "backend\app\db\schema.sql"
```

Then create a private backend settings file and enter the app password there:

```powershell
Copy-Item backend\.env.example backend\.env
notepad backend\.env
```

The backend reads these settings to build its PostgreSQL connection. Password characters are safely escaped by SQLAlchemy's URL builder, and `backend/.env` is ignored by Git. The PostgreSQL URL format is `postgresql+psycopg://...`; Psycopg's Windows-friendly binary package is included in the backend requirements. See the [SQLAlchemy PostgreSQL guide](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html) and [Psycopg installation guide](https://www.psycopg.org/psycopg3/docs/basic/install.html).

Install the backend requirements, start FastAPI, then check `http://127.0.0.1:8000/api/health/database`. The authenticated market-pairs endpoint at `http://127.0.0.1:8000/api/market/pairs?timeframe=H1` returns the latest close, change, and recent series for enabled pairs from PostgreSQL. The dashboard requests this endpoint using the signed-in session. If no H1 candles have been imported, it shows the pair with a clear “waiting for candles” state. Candles are uniquely keyed by pair, source, timeframe, and timestamp; analysis queries should use only rows where `is_final = TRUE`.

## Import market candles

Admins and researchers can use **Import CSV** in the dashboard. Use the header format in `backend/data/market_candles_template.csv`:

```csv
symbol,timestamp,timeframe,open,high,low,close,is_final
EUR/USD,2026-12-04T10:00:00Z,H1,1.16500,1.16600,1.16400,1.16550,true
```

The template file contains a few clearly illustrative demo rows so it can be imported immediately; those prices are not live market data. Replace them with real historical candles for research. Timestamps must include a timezone, pair symbols must already exist in `currency_pairs`, and the timeframe must be one of the values in the template/API. Duplicate candles are skipped. The dashboard shows an H1 mini-chart after at least two completed H1 candles are imported for a pair. The import endpoint accepts files up to 5 MB and rejects invalid rows instead of partially importing them.

## OANDA practice data adapter

The read-only OANDA adapter requests midpoint candles from the fxTrade Practice API and stores OANDA's `complete` flag in `is_final`. It uses a one-request-per-second limit and does not call any order or trading endpoints. OANDA's documentation specifies the practice API host and bearer-token authentication; the candle endpoint uses the account-specific instrument path ([development guide](https://developer.oanda.com/rest-live-v20/development-guide/), [candlestick endpoint](https://developer.oanda.com/rest-live-v20/pricing-ep/)).

If you already have eligible practice API credentials, add `OANDA_PRACTICE_TOKEN` and `OANDA_PRACTICE_ACCOUNT_ID` to your private `backend/.env` file; keep both private. Then, from the `backend` folder, import recent H1 candles:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m app.import_oanda --timeframe H1 --count 500
```

The adapter only reads candle data. If you don't have practice API access, use **Import CSV** in the dashboard instead.

The interactive chart uses completed candles already stored in PostgreSQL. Choose a pair and timeframe in the dashboard; drag to pan, scroll to zoom, and use the crosshair to inspect values. It stays empty until candles are imported. Charting is provided by [TradingView Lightweight Charts](https://tradingview.github.io/lightweight-charts/).

The chart also calculates SMA (20 and 50), EMA (12 and 26), RSI (14), MACD (12/26/9), and ATR (14) from completed candles. SMA 20 and EMA 26 appear as chart overlays; the indicator panel shows their latest values and the current RSI, MACD, and ATR. Values remain blank until enough candle history is available. These are research indicators, not trading recommendations.

## Instruction repository

Open **AI instructions** in the left navigation to create and manage predefined RSI 14 or MACD threshold conditions. Admins and researchers can create, enable, or disable instructions; viewers can review them. New instructions are saved disabled. Once enabled, the recurring analysis scheduler evaluates each condition against new completed candles. A match is recorded for review and does not place trades.

## Recurring analysis scheduler

The Windows setup uses a small PostgreSQL-backed scheduler process so it can run without Redis. From a separate PowerShell window, start it with:

```powershell
cd backend
.\.venv\Scripts\python.exe -m app.scheduler
```

Leave that window open while analysis should run. The scheduler checks every 60 seconds for new completed H1 candles and evaluates enabled RSI/MACD instructions once per candle. It writes outcomes to `instruction_logs`; it does not place trades. Set `ANALYSIS_TIMEFRAMES` and `ANALYSIS_INTERVAL_SECONDS` in `backend/.env` to adjust its scope. The dashboard’s System readiness card shows the latest scheduler check. Celery and Redis remain options for a later deployment that needs distributed workers.

The dashboard’s **Analysis activity** feed shows the latest instruction checks, including pair, timeframe, indicator value, whether the condition matched, and the check time. It refreshes every 30 seconds and reads saved results from PostgreSQL.

## Candle patterns and market regimes

The scheduler also stores simple candle-geometry detections (doji, hammer, shooting star, bullish engulfing, and bearish engulfing) and a baseline market-regime label for each pair/timeframe. Regimes use EMA 12 versus EMA 26, scaled by ATR 14; an EMA gap under 0.25 ATR is labeled ranging. The dashboard shows recent patterns and the latest regime for each pair/timeframe, including the rule score and input details. These transparent heuristics describe stored candles; they are not forecasts or trading signals.

If the database was set up before these tables were added, apply the idempotent schema update from the `backend` folder:

```powershell
.\.venv\Scripts\python.exe -m app.apply_schema
```

Restart the API and analysis scheduler after applying schema changes.

## Login and roles

After copying `backend/.env.example` to `backend/.env`, add a private signing key. Generate one in PowerShell with:

```powershell
cd backend
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
```

Copy the generated value into the `AUTH_SECRET` line in `backend/.env`. Keep it private. Re-apply `backend/app/db/schema.sql` once so existing databases get the `users.is_active` column. Then create the first administrator (the password prompts do not show typed characters):

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m app.create_admin
```

The account-creation command asks for a username and a password of at least 12 characters. Restart FastAPI and open the dashboard to sign in. Admins can create and update accounts through `/api/admin/users`; the built-in API docs at `http://127.0.0.1:8000/docs` let an administrator sign in and use those endpoints. User roles are `admin`, `researcher`, and `viewer`. Admin-only actions return 403 to the other roles. Access tokens expire after 30 minutes. FastAPI's JWT and Argon2 password-hashing approach follows its [security tutorial](https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/).
