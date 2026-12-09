# FOREX-AI: Technical Architecture and Implementation Blueprint (Revision 2)

**Adaptive Hybrid Intelligence System for Forex Market Analysis and Algorithmic Trading Simulation**

Web application · Hybrid rule-based + ML · Independent background operation · Validated adaptive learning · Free software and free-tier APIs only · No Docker

---

## 0. Revision notes

Applied to the original document:

| # | Change |
|---|--------|
| 1 | `simulated_trades` replaced by `simulated_trade_events` (open / partial_close / close). Position P&L is computed from events. |
| 2 | `market_data` gains `is_final` and a uniqueness constraint. Analysis reads only `is_final = true`. |
| 3 | `model_predictions` no longer references assessments. Assessments reference predictions through `assessment_inputs`. |
| 4 | Controller implemented with Celery chains and chords (no extra orchestrator). |
| 5 | WebSocket bridge defined: workers publish to Redis pub/sub, FastAPI forwards to browsers. |
| 6 | Build order corrected: pipeline and Celery skeleton first; basic indicators moved into Phase 2 so Version 0.1 matches the roadmap. |
| 7 | "Scenario accepted" defined as a rule (Section 6D). |
| 8 | Leftover formatting removed (tracking parameters, broken lines, checklist widget, unrelated product link). |
| 9 | Docker removed. Native local setup added (Section 11). |
| 10 | Data providers replaced by a free-tier plan with verified limits (Section 4). |

---

## 1. Final technical specifications

| Component | Decision |
|-----------|----------|
| Application | Web-based |
| Market data | Historical (bulk files) and live/recent (free APIs) |
| AI architecture | Hybrid: rule-based + machine learning |
| AI operation | Independent background analysis |
| Learning | Adaptive, validated model updates |
| Simulation | Virtual trading and historical backtesting |
| Database | PostgreSQL |
| Backend | Python + FastAPI |
| Frontend | React + TypeScript |
| Background processing | Celery + Redis-compatible broker |
| ML | scikit-learn + XGBoost |
| News NLP | FinBERT (CPU) via Hugging Face Transformers |
| Charting | TradingView Lightweight Charts |
| Runtime | Native local install, Python venv (no Docker) |

Two operating environments communicate through the FastAPI backend and the shared database:

- **Background Intelligence:** collect data, analyze patterns, monitor news, execute instructions, evaluate models, update approved models. Keeps running with no dashboard open.
- **Web Application:** dashboard, AI reports, instruction management, simulator, backtesting, model monitoring.

## 2. Architectural principles

1. Data collection is separate from analysis. If news is unavailable, technical analysis still runs.
2. Engines operate independently but share a common data structure.
3. The simulation engine never executes real transactions.
4. The adaptive engine never replaces a production model without validation.

## 3. Technology integrations (all free and open source)

**Frontend:** React, TypeScript, Tailwind CSS, TradingView Lightweight Charts, Recharts, Axios, React Router.

**Backend:** Python, FastAPI (authentication, market data, analysis, instructions, simulation, model monitoring, database access).

**Database:** PostgreSQL. Plain tables with timestamp indexes; TimescaleDB is optional later.

**Background processing:** Celery workers with Celery Beat for schedules. Redis (or a Redis-compatible server, see Section 11) is the broker and pub/sub channel.

**ML and NLP:** scikit-learn, XGBoost, Hugging Face Transformers. Use `ProsusAI/finbert` as the initial sentiment model and validate it on forex-relevant headlines before trusting it. It runs on CPU but is a large download and slow on weak machines; see the fallback in Section 11.

## 4. Market data strategy (free tier)

Limits below were checked on 4 December 2026 against provider pages and secondary sources. Free tiers change often, so re-verify before relying on them.

### 4.1 Verified findings

| Provider | Free-tier limits found | Fit for FOREX-AI |
|----------|------------------------|------------------|
| **Twelve Data** | 8 API credits/min, 800/day. Official pricing page lists forex *market data* and forex technical indicators as **not included** on Basic (reference data only). One third-party source claims forex is included. | **Conflicting. Test one `EUR/USD` call with a free key before planning around it.** |
| **Alpha Vantage** | 25 requests/day, 5/min. Free daily history reportedly capped to the latest 100 points on compact output; real-time US stock data is premium-only. Educational/open-source projects can apply for higher limits. | Usable for daily FX and small top-ups. Not enough for a multi-pair M15/H1 loop. |
| **OANDA fxTrade Practice** | Free API with a demo account; history from 2005; granularity from 5 seconds to monthly; real-time and streaming prices. A source lists a request rate limit and 20 streaming connections, so check current docs. | **Best candidate for live and recent candles.** Confirm you can open a practice account from the Philippines (not verified). |
| **Finnhub** | 60 calls/min; about one year of history on news. Free tier does **not** include candle endpoints (reports of "no access" errors; a library README says historical candles need a paid plan). Personal, non-professional use. | **News only.** Do not use for candles. |
| **FRED** | Free key, 120 requests/min, no paid tiers. Macro series, not an event calendar. Some series carry source copyright. | Good for macro indicators. |

### 4.2 Recommended free combination

| Need | Source | Note |
|------|--------|------|
| Bulk historical candles | Dukascopy or HistData downloads (manual CSV import) | Not verified in this search. Read each site's terms for academic use. |
| Live / recent candles | OANDA practice API | Primary. |
| Backup candles | Alpha Vantage (daily) and Twelve Data (if forex test succeeds) | Respect daily caps with caching. |
| News | Finnhub general/forex market news | Check which categories your free key returns. |
| Macro | FRED | Cache results; they change slowly. |
| Economic calendar | No reliable free API found | Use FRED release dates, or a manually maintained events table. |

Avoid unofficial scrapers such as `yfinance` for anything you must document or defend.

### 4.3 Request budget rules

- Work from completed M15/H1 candles, not tick loops.
- Cache every response in PostgreSQL; never refetch stored candles.
- Add a per-provider rate limiter in each adapter (for example a token bucket set below the published limit).
- Fall back to the next provider when a quota error occurs, and log it.

### 4.4 Adapter layout

```
data_sources/
├── forex/
│   ├── base_provider.py
│   ├── oanda_practice.py
│   ├── alpha_vantage.py
│   ├── twelve_data.py
│   └── csv_importer.py        # Dukascopy / HistData files
├── news/
│   ├── base_news.py
│   └── finnhub_news.py
├── macro/
│   └── fred_provider.py
└── economic_calendar/
    └── calendar_provider.py
```

Every adapter returns this internal format:

```json
{
  "symbol": "EUR/USD",
  "timestamp": "2026-12-04T12:00:00Z",
  "timeframe": "H1",
  "open": 1.1650, "high": 1.1660, "low": 1.1640, "close": 1.1655,
  "source": "provider_name",
  "is_final": true
}
```

Values are illustrative. Store timestamps in UTC, keep the source, and set `is_final = false` for still-forming candles (for OANDA, the `complete` flag maps to this).

## 5. Database architecture

Six logical groups: Market Data, Intelligence, Instructions, Machine Learning, Simulation, Administration.

### Market data

| Table | Primary fields |
|-------|----------------|
| `currency_pairs` | pair_id, symbol, base_currency, quote_currency |
| `data_sources` | source_id, source_name, source_type |
| `market_data` | data_id, pair_id, source_id, timestamp, timeframe, open, high, low, close, **is_final**, **UNIQUE (pair_id, source_id, timeframe, timestamp)** |
| `economic_news` | news_id, source_id, headline, content, published_at |
| `economic_events` | event_id, currency, event_type, scheduled_at, importance |

### Intelligence

| Table | Primary fields |
|-------|----------------|
| `technical_analysis` | analysis_id, pair_id, timestamp, indicator_values |
| `detected_patterns` | pattern_id, pair_id, pattern_type, status |
| `market_regimes` | regime_id, pair_id, regime_type, confidence |
| `news_analysis` | analysis_id, news_id, currency, sentiment, category |
| `market_assessments` | assessment_id, pair_id, timestamp, result, explanation |
| `assessment_inputs` | assessment_id, input_type (indicator / pattern / regime / news / instruction / prediction), input_ref_id |

### Instructions

| Table | Primary fields |
|-------|----------------|
| `ai_instructions` | instruction_id, name, configuration, priority, enabled |
| `instruction_logs` | log_id, instruction_id, execution_status, output, executed_at |

### Machine learning

| Table | Primary fields |
|-------|----------------|
| `ml_models` | model_id, model_name, algorithm, current_version |
| `model_versions` | version_id, model_id, version_number, artifact_path, status |
| `model_predictions` | prediction_id, version_id, pair_id, timestamp, output *(no assessment_id)* |
| `model_evaluations` | evaluation_id, version_id, evaluation_metrics |
| `model_updates` | update_id, old_version_id, candidate_version_id, status |

### Simulation

| Table | Primary fields |
|-------|----------------|
| `simulation_accounts` | account_id, user_id, virtual_balance |
| `simulated_positions` | position_id, account_id, pair_id, direction, status, source_assessment_id |
| `simulated_trade_events` | event_id, position_id, event_type (open / partial_close / close), price, quantity, cost, timestamp |
| `backtest_runs` | run_id, model_version_id, start_date, end_date, metrics |

### Administration

| Table | Primary fields |
|-------|----------------|
| `users` | user_id, username, password_hash, role |
| `audit_logs` | log_id, user_id, action, timestamp |
| `system_settings` | setting_id, setting_name, setting_value |

### Design rules

1. Separate model versions from model definitions; keep old versions after promotion.
2. Never overwrite historical assessments when a model is updated.
3. Every prediction links to the version that produced it. Assessments link to predictions via `assessment_inputs`, so the flow is predictions first, assessment second.
4. Positions are the hypothetical holding; trade events record open, partial close and close. Realized and unrealized P&L are computed from events.

## 6. Independent AI operating mechanism

### A. Autonomous Intelligence Controller

A deterministic workflow built from Celery chains and chords, with ML and NLP models doing specialized steps. No large language model controls the workflow.

### B. Operating cycle

| Stage | Operation | Trigger |
|-------|-----------|---------|
| 1 | Collect new market data | Scheduled / new data |
| 2 | Validate incoming data | Data arrival |
| 3 | Update technical indicators | Validated final candle |
| 4 | Detect patterns | Updated market data |
| 5 | Detect regime changes | Updated features |
| 6 | Analyze relevant news | New article / event |
| 7 | Execute instructions | Stages 3-6 complete |
| 8 | Run ML inference | Features ready |
| 9 | Combine results | All required outputs ready |
| 10 | Generate assessment | Decision completed |
| 11 | Update simulation | Scenario accepted (see D) |
| 12 | Record performance | Outcome observable |

**Implementation:** stages 1-2 form a chain. Stages 3-6 run as a parallel group. A chord callback runs stages 7-10 once the group finishes. If the news branch fails or times out, the callback proceeds with a "news unavailable" flag so technical analysis still produces an assessment.

### C. Scheduling

| Category | Example | Execution |
|----------|---------|-----------|
| Frequent | Market monitoring | On completed M15/H1 candles |
| Periodic | Historical comparison, model evaluation | Celery Beat intervals |
| Event-driven | News processing, shift alerts | When new information arrives |

### D. Scenario-accepted rule

An assessment becomes a simulated position only if (1) the matching instruction's conditions pass, and (2) a risk check passes (maximum open positions, maximum exposure per pair, available virtual balance). Otherwise the assessment is stored without a position.

### E. Real-time dashboard bridge

Celery workers cannot push to browsers. After saving a result, a worker publishes an event to a Redis pub/sub channel. FastAPI subscribes and forwards it to connected WebSocket clients.

### F. Activity monitoring

The status page shows controller state, active pairs, enabled instructions, available models, pending tasks and a recent-activity log, all read from `instruction_logs` and Celery task state.

## 7. Adaptive learning lifecycle

| Status | Meaning |
|--------|---------|
| Training | Model is being developed |
| Candidate | Ready for validation |
| Validated | Passed evaluation criteria |
| Production | Currently used |
| Rejected | Failed validation |
| Archived | Retained for research |

The registry stores algorithm, version, training dataset reference, feature configuration, training period, validation metrics, evaluation date and deployment status.

Promotion requires more than higher accuracy: evaluate across market regimes, include transaction costs, and review simulation performance. Use chronological splits for training, validation and final test, and do not repeatedly tune against the same final test period.

## 8. Backend API structure

| Group | Example endpoint | Purpose |
|-------|------------------|---------|
| Auth | `POST /api/auth/login` | Login |
| Market | `GET /api/market/pairs` | Currency pairs |
| Market | `GET /api/market/{pair}/history` | Historical prices |
| Analysis | `GET /api/analysis/latest` | Latest assessments |
| Patterns | `GET /api/patterns` | Detected patterns |
| News | `GET /api/news` | Economic news |
| Instructions | `GET/POST /api/instructions`, `PUT /api/instructions/{id}` | Manage instructions |
| Simulation | `POST /api/simulation/run`, `GET /api/simulation/trades` | Run and view simulations |
| Backtesting | `POST /api/backtesting/run` | Start backtest |
| Models | `GET /api/models`, `GET /api/models/evaluations` | Versions and evaluations |
| Adaptive | `GET /api/adaptive/status` | Learning status |
| System | `GET /api/system/status` | Background process status |
| Realtime | `WS /ws/updates` | Pushed assessments and status |

## 9. Web application structure

Eleven pages: Overview, Market Analysis, Pattern Recognition, Market Intelligence, Economic News, AI Analysis, AI Instructions, Trading Simulator, Backtesting, Adaptive Learning, Reports.

The Overview shows monitored pairs, latest assessments, regime indicators, important events, recent news classifications, the AI activity log, simulation performance and adaptive-learning status. Keep it focused; detailed charts belong on the specialized pages.

## 10. Security and reliability

| Area | Implementation |
|------|----------------|
| Authentication | JWT |
| Passwords | Argon2 or bcrypt |
| Authorization | Role-based access control |
| API security | Input validation, rate limiting |
| Credentials | Environment variables (`.env`, never committed to Git) |
| Database | Parameterized queries, restricted DB roles |
| External data | Source validation and timestamps |
| AI instructions | Predefined types and validated parameters only |
| Model updates | Approval and validation process |
| Audit trail | Administrative activity logging |
| Backups | Scheduled `pg_dump` |

News and other retrieved text is untrusted data. It must never change system instructions or execute code.

## 11. Development environment (no Docker)

Run everything natively on one machine.

| Need | Free option |
|------|-------------|
| Editor | Visual Studio Code |
| Backend | Python 3.11+ with `venv` |
| Frontend | Node.js LTS + npm |
| Database | PostgreSQL native installer |
| Broker / pub-sub | Redis. On Windows there is no official Redis build; options are **Memurai Developer edition** (check its current license terms) or Redis inside **WSL2** (needs more RAM). On Linux/macOS install Redis directly. |
| Version control | Git and GitHub |

Notes:

- Celery does not officially support Windows. If your team uses Windows, start workers with `celery -A app worker -P solo` (or `-P threads`) and run Celery Beat as a separate process.
- Start each service in its own terminal (PostgreSQL, Redis, FastAPI via `uvicorn`, Celery worker, Celery Beat, `npm run dev`). A small `start_all` script can launch them.
- Keep the database, backend and workers logically separate even on one machine.

**Low-resource fallback (applied for the Windows prototype):** a separate PostgreSQL-backed Python scheduler polls for new completed candles every minute, uses a PostgreSQL advisory lock to prevent duplicate scheduler instances, and stores results in `instruction_logs`. This avoids requiring Redis or an unsupported-on-Windows Celery worker for local development. Celery + Redis remains the planned option for a later distributed deployment. If FinBERT is too slow, start with a lexicon sentiment baseline (for example VADER) and add FinBERT later.

Deployment later: run locally for the capstone. Free cloud tiers (Neon or Supabase for Postgres, Upstash for Redis) tend to sleep or limit storage, which conflicts with an always-on worker.

## 12. Development roadmap (reordered)

1. **Phase 1, Foundation:** PostgreSQL schema, FastAPI skeleton, authentication and roles, Celery + broker skeleton with one scheduled test task, minimal React dashboard. *Deliverable:* web app with database connectivity and a working background task.
2. **Phase 2, Market data and basic indicators:** historical CSV importer, OANDA practice adapter, validation, `is_final` handling, interactive charts, core indicators (SMA, EMA, RSI, MACD, ATR). *Deliverable:* functional Forex data dashboard with stored indicators.
3. **Phase 3, Analytical intelligence:** pattern recognition, regime detection, market shift detection, stored results. *Deliverable:* automated market analysis engine.
4. **Phase 4, News and instruction intelligence:** Finnhub news, sentiment classification, instruction repository and execution, hybrid decision logic (chord callback). *Deliverable:* integrated hybrid engine.
5. **Phase 5, Simulation and backtesting:** virtual accounts, positions and trade events, cost assumptions, scenario-accepted rule, backtesting without future-data leakage, performance reports. *Deliverable:* trading research simulator.
6. **Phase 6, Adaptive learning:** performance monitoring, drift detection, retraining, chronological validation, versioning, controlled deployment. *Deliverable:* adaptive ML system.
7. **Phase 7, Testing and evaluation:** functional, integration and security testing, model evaluation, usability review, documentation.

## 13. Suggested team division

| Member | Responsibility |
|--------|----------------|
| Developer 1 | Frontend and dashboard |
| Developer 2 | Backend and database |
| Developer 3 | Market data and technical algorithms |
| Developer 4 | Machine learning and NLP |
| Developer 5 | Simulation, adaptive learning, integration, testing |

With fewer members, combine roles by programming experience.

## 14. Acceptance criteria

| Requirement | Expected result |
|-------------|-----------------|
| Market data collection | Retrieves and stores valid historical and live data without duplicates |
| Technical analysis | Indicators match reference calculations |
| Pattern recognition | Identifies predefined patterns on test cases |
| Regime detection | Classifies defined market conditions |
| News intelligence | Categorizes relevant news |
| Instruction engine | Executes enabled instructions and logs outputs |
| Hybrid intelligence | Combines rule-based and ML results |
| Independent operation | Scheduled analysis runs without user prompts |
| Simulation | Records positions and trade events accurately |
| Backtesting | No future-data leakage |
| Adaptive learning | Candidates validated before promotion |
| Reporting | Explains assessments and keeps history |

Set measurable performance targets from your own experiments rather than promising a trading accuracy in advance.

## 15. Version 0.1 milestone

Build the **market data pipeline and instruction engine** first.

Checklist (matches Phases 1-2):

- [x] React dashboard shell and navigation
- [x] FastAPI backend connected to PostgreSQL
- [x] Market data schema with `is_final` and uniqueness constraint
- [x] Historical CSV importer (dashboard upload; no candle file has been imported yet)
- [x] OANDA practice adapter with rate limiting (code ready; first live import needs a practice token)
- [x] Authentication and roles (admin, researcher, viewer)
- [x] Interactive candlestick charts (completed candles loaded from PostgreSQL)
- [x] Core technical indicators (SMA 20/50, EMA 12/26, RSI 14, MACD 12/26/9, ATR 14)
- [x] Basic instruction repository (create, list, prioritize, enable/disable predefined RSI/MACD conditions)
- [x] Recurring analysis scheduler (PostgreSQL-backed Windows prototype; evaluates enabled instructions once per new completed candle)
- [x] Autonomous analysis activity log (latest instruction checks shown in the dashboard and refreshed every 30 seconds)
- [x] Initial candlestick pattern detection and market-regime baseline (stored per pair/timeframe and shown in the dashboard)
- [ ] Market shift detection

Checklist updated 6 December 2026 in this working copy. The synced source under `sources/` remains unchanged. The OANDA adapter needs a practice token and account ID in `backend/.env` before its first live import. Core indicators are displayed on the chart. Enabled RSI/MACD rules, candlestick pattern heuristics, and a baseline EMA/ATR regime classification are processed on completed candles and shown in dashboard feeds. The next roadmap item is market shift detection.

**Guiding principle:** FOREX-AI is data-driven, instruction-controlled, independently operated and evidence-based in its learning. Success is measured by reliability, explainability, reproducibility and performance of its analytical processes, not by promises of profitable trades.
