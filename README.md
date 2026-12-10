# FOREX-AI

Starter implementation for the FOREX-AI market analysis and trading simulation project.

## Start locally

For a clean Windows setup, PostgreSQL initialization, first admin account, and start commands, follow [the local setup guide](docs/LOCAL_SETUP_WINDOWS.md).

The short version: start PostgreSQL, then run the API from `backend` and the dashboard from `frontend` in separate PowerShell windows. Start the scheduler in a third window when recurring analysis is needed. The dashboard usually opens at http://127.0.0.1:5173; the API health check is http://127.0.0.1:8000/api/health.

The current version includes a PostgreSQL-backed dashboard, login with admin, researcher, and viewer roles, market candle import and charts, core indicators, rule storage, and a recurring analysis scheduler with a results feed. Demo candle prices are illustrative. It does not place trades or provide financial advice. OANDA credentials and distributed background processing remain optional setup for later.

## PostgreSQL foundation

The app uses PostgreSQL for accounts, market candles, instructions, and analysis results. Follow the [local setup guide](docs/LOCAL_SETUP_WINDOWS.md) to create the local role/database, configure `backend/.env`, and apply the schema. The schema can be reapplied with `python -m app.apply_schema` from the `backend` folder; it preserves existing rows and applies compatible updates. Check `http://127.0.0.1:8000/api/health/database` to confirm the API can connect. Candle rows are uniquely keyed by pair, source, timeframe, and timestamp; analysis uses completed candles only (`is_final = TRUE`).

## Import market candles

Admins and researchers can use **Import CSV** in the dashboard. Use the header format in `backend/data/market_candles_template.csv`:

```csv
symbol,timestamp,timeframe,open,high,low,close,is_final
EUR/USD,2026-12-04T10:00:00Z,H1,1.16500,1.16600,1.16400,1.16550,true
```

The template file contains a few clearly illustrative demo rows so it can be imported immediately; those prices are not live market data. Replace them with real historical candles for research. Timestamps must include a timezone, pair symbols must already exist in `currency_pairs`, and the timeframe must be one of the values in the template/API. Duplicate candles are skipped. The dashboard shows an H1 mini-chart after at least two completed H1 candles are imported for a pair. The import endpoint accepts files up to 5 MB and rejects invalid rows instead of partially importing them.

## Public live candle data (no account)

The project includes a read-only connector to BiQuote's public forex candle API. It requires no signup or API key, reads OHLC candles for enabled pairs, and stores completed bars in PostgreSQL. The importer calls only public GET endpoints and never calls demo-trading routes.

From the `backend` folder, fetch recent hourly candles:

```powershell
.\.venv\Scripts\python.exe -m app.import_biquote --timeframe H1 --count 100
```

For ongoing one-minute candles, keep this command running in its own terminal:

```powershell
.\.venv\Scripts\python.exe -m app.import_biquote --timeframe M1 --count 100 --watch --interval-seconds 60
```

The first pass imports up to 100 recent bars for each enabled pair; later polls fetch the newest two. The dashboard refreshes candle data every minute; choose **M1** in the timeframe picker to view minute bars. If the collector misses a longer period, rerun the one-time import with a larger `--count` to fill the gap.

This feed provides recent candles, not a long-term archive. Its documentation says the rolling history is limited (up to 300 M1 bars and 168 H1 bars) and the FX quotes are indicative broker-feed prices, not exchange-official rates. See the [BiQuote API documentation](https://biquote.io/docs/) for its public read endpoints, source details, and candle formats.

## Optional OANDA candle data

The OANDA adapter can use either the Practice REST API or fxTrade REST API. It fetches midpoint candles through the instrument-candles GET endpoint, stores OANDA's `complete` flag as `is_final`, and makes no order calls. OANDA documents the [practice and fxTrade API hosts](https://developer.oanda.com/rest-live-v20/development-guide/) and the [instrument candle endpoint](https://developer.oanda.com/rest-live-v20/pricing-ep/).

Set `OANDA_ENVIRONMENT=practice` (the default), `OANDA_TOKEN`, and `OANDA_ACCOUNT_ID` in the private `backend/.env`. To use a live fxTrade account, change the environment to `live` and use credentials for that environment. Existing practice-only variables remain supported for practice mode. OANDA personal access tokens are password-like secrets; follow its [authentication instructions](https://developer.oanda.com/rest-live-v20/authentication/) and keep tokens private.

From the `backend` folder, import a historical batch:

```powershell
.\.venv\Scripts\python.exe -m app.import_oanda --timeframe H1 --count 500
```

For ongoing updates, poll recent candles every minute:

```powershell
.\.venv\Scripts\python.exe -m app.import_oanda --timeframe M1 --count 500 --watch --interval-seconds 60
```

Polling uses the last two candles after its initial backfill; run a one-time import again after a long outage to fill gaps. It is candle polling, not a tick stream. Forming candles are stored as non-final and appear in charts/analysis after completion. If OANDA access is unavailable, use **Import CSV**.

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
