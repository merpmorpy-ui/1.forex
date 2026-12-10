# FOREX-AI Local Prototype Success Checklist

This checklist focuses on getting the current prototype installed and running reliably on a developer's local machine. It does not include the larger cloud, news, machine-learning, or trade-execution roadmap. Check an item after it has been completed and verified.

## 1. Local prerequisites

- [ ] Confirm the machine has a supported Python version, Node.js LTS, Git, and PostgreSQL installed.
- [ ] Document the required PostgreSQL version and verify the database service starts after reboot.
- [ ] Provide clear setup instructions for Windows, including the expected terminal and project folder.
- [ ] Confirm the machine has enough disk space for the database, Python environment, Node packages, and imported candle files.

## 2. First-time setup

- [ ] Create the Python virtual environment and install `backend/requirements.txt` successfully.
- [ ] Install frontend packages with `npm install` without relying on globally installed packages.
- [ ] Create the local PostgreSQL role and database using the documented steps.
- [ ] Apply `backend/app/db/schema.sql` and verify it can be safely applied again to update an existing local database.
- [ ] Create `backend/.env` from the example and configure the database URL and a private random `AUTH_SECRET`.
- [x] Confirm `.env`, passwords, tokens, database dumps, and local user data are excluded from Git.
- [ ] Create the first admin account using the documented command.
- [ ] Add a short troubleshooting section for common Python, npm, PostgreSQL, and port errors.

## 3. Start and stop the application

- [x] Start FastAPI locally and confirm `/api/health` responds.
- [x] Confirm `/api/health/database` reports a successful PostgreSQL connection.
- [x] Start the Vite dashboard and confirm it opens on the expected local address.
- [x] Start the PostgreSQL-backed analysis scheduler in its own terminal when scheduled analysis is needed.
- [x] Document the order to start services and how to stop each one cleanly.
- [ ] Show readable dashboard status when the API or database is stopped, then recover when it restarts.
- [ ] Detect a port already in use and explain how to resolve it.

## 4. Local account and permissions

- [ ] Sign in with the created admin account and confirm invalid passwords are rejected.
- [ ] Verify access tokens expire as expected and users can sign out cleanly.
- [x] Confirm admin, researcher, and viewer permissions work from the interface and API.
- [ ] Provide a documented recovery procedure if the local admin account is lost.

## 5. Candle data workflow

- [x] Connect the public no-signup feed, import recent candles, and confirm the dashboard API serves them with the correct source and timeframe.
- [ ] Import the supplied illustrative CSV file and clearly identify its data as demo data.
- [ ] Import a user CSV with the documented headers and timezone-aware timestamps.
- [ ] Confirm invalid symbols, malformed timestamps, impossible OHLC rows, and unsupported timeframes produce clear errors.
- [ ] Confirm duplicate candles are skipped without duplicating records.
- [ ] Confirm the dashboard shows the available pairs and an empty state when no candles exist.
- [ ] Confirm only completed candles appear in analysis and the chart labels their source and timeframe.
- [ ] Document how to clear or reset demo data without deleting the user's database accidentally.

## 6. Dashboard and analysis workflow

- [ ] Choose a pair and timeframe and load stored candles into the chart.
- [ ] Verify chart pan, zoom, crosshair, and resize behavior on a typical laptop display.
- [ ] Confirm SMA, EMA, RSI, MACD, and ATR display only when enough candles are available.
- [ ] Create an RSI or MACD instruction, enable it, and confirm the saved rule appears after refresh.
- [ ] Run the scheduler against completed candles and verify activity results are stored and shown.
- [ ] Confirm a candle is processed once and restarting the scheduler does not duplicate its result.
- [ ] Verify patterns and market-regime labels update from stored completed candles and are clearly described as simple heuristics.
- [ ] Confirm the dashboard's status and activity refresh work without requiring a page reload.

## 7. Local data safety and recovery

- [x] Document where PostgreSQL stores the local project data and how to create a backup.
- [ ] Restore a backup into a test database and confirm candles, instructions, users, and activity are intact.
- [ ] Explain which local files may be safely regenerated, such as virtual environments and frontend build output.
- [ ] Keep database reset instructions separate from normal startup instructions and make destructive steps obvious.
- [ ] Confirm application logs are readable and do not include passwords, tokens, or full database connection strings.

## 8. Minimum verification before calling the prototype ready

- [ ] Follow the setup instructions from a clean clone or clean local copy.
- [ ] Start PostgreSQL, API, dashboard, and scheduler using only the documented steps.
- [ ] Import sample candles, inspect a chart, calculate indicators, create a rule, and see an analysis result.
- [ ] Restart the API and scheduler and confirm stored data and user-created instructions remain available.
- [ ] Stop PostgreSQL temporarily and confirm the app reports the problem clearly and recovers after restart.
- [ ] Verify no real brokerage order is sent; this prototype only reads/imports data and records analysis results.
- [ ] Record the supported operating system, dependency versions, setup date, and any known local limitations.

## Suggested order

1. Make first-time setup and database initialization repeatable.
2. Make the API, dashboard, and scheduler start/stop steps clear.
3. Verify account roles and local configuration safety.
4. Walk through CSV import, charts, indicators, instructions, and scheduler results.
5. Add backup/restore and recovery instructions.
6. Perform the clean-machine checklist and fix any setup gaps found.

**The prototype is locally successful when someone can set it up, run the complete sample workflow, stop and restart its services, and keep their local data without needing cloud services or undocumented steps.**
