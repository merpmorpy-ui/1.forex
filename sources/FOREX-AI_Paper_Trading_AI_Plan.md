# FOREX-AI: Paper-Trading AI Plan

Written 2026-12-11. Repo: `merpmorpy-ui/1.forex`. Paper money only, no real transactions.

## Goal

An automated AI that trades **simulated money**, uses **candlestick patterns, market regime, indicators and (later) news** across **several timeframes**, and **learns from its trades**. The learning is measured honestly, not promised.

## Where it stood before step A

| Finding | Detail |
|---|---|
| Opens trades on one rare signal | H1 only, and only when RSI14 is at or below 30, or at or above 70, on 4 pairs. |
| Ignores everything else | No candlestick patterns, no regime, no other timeframes, no news. |
| Does not learn | Pooled win rate is recorded in each decision's features but never changes a decision (`rsi14-fixed-v1`). |
| No risk controls | No stop-loss, fixed size of 1000, no spread cost, no limit on open positions. |
| Off by default | `paper_ai_settings.enabled` defaults to FALSE. It trades only for users who switched it on. |
| No news code | Nothing in the repo fetches or scores news. |
| Manual trading exists | `open_paper_position` and `close_paper_position` endpoints plus the manual trade form. |

## Corrections to the original idea

1. **Do not delete `simulated_positions`.** The AI stores its trades there. Remove only the manual open/close form and the two endpoints, and keep the positions list read-only.
2. **"Success goes up" cannot be promised.** Forex is noisy and the AI makes few live trades. Learn from replayed history, test on data it never trained on, and report the result either way.
3. **News guides, it does not trigger.** Use it as a filter. News text is untrusted data and must never change instructions or run code.
4. **P&L for JPY pairs is overstated.** The simulator computes P&L in the quote currency without converting it, so USD/JPY results are inflated by roughly the exchange rate. Learning must use **R-multiples** (profit divided by initial risk), which have no currency unit. The account P&L display still needs a separate fix, with permission.

## Build order

### A. Make it trade (started 2026-12-11)

- Replace the fixed RSI rule with a **scored decision** combining:
  - candlestick pattern, with its `trend_context` (`with_setup` counts more than `no_setup`)
  - regime shift (`ranging->uptrend` and similar)
  - RSI extremes
  - a higher-timeframe regime check (M15 looks at H1, H1 at H4, H4 at D1, M30 at H4)
- Trade only when the absolute score reaches a minimum (default 1.5).
- Risk controls: ATR-based stop-loss and take-profit, half-spread cost on each side, a maximum number of open positions, one AI position per pair per account.
- Exits: stop, target, time stop (default 48 bars), or an opposite signal.
- Every decision is stored in `shared_ai_trade_events.features` with its score, components and reasons, including `hold` decisions.
- AI errors must never block the analysis cycle (savepoint plus try/except at the call site).
- Settings (environment variables in `backend/.env`):

| Variable | Default | Meaning |
|---|---|---|
| `PAPER_AI_TIMEFRAMES` | `M15,H1,H4` | Timeframes the AI trades. Must also be in `ANALYSIS_TIMEFRAMES`. |
| `PAPER_AI_MIN_SCORE` | `1.5` | Minimum absolute score to open a position. |
| `PAPER_AI_STOP_ATR` | `1.5` | Stop distance in ATR14 multiples. |
| `PAPER_AI_TARGET_ATR` | `2.25` | Target distance in ATR14 multiples. |
| `PAPER_AI_MAX_OPEN` | `3` | Maximum open AI positions per account. |
| `PAPER_AI_MAX_BARS` | `48` | Close a position after this many bars. |
| `PAPER_AI_SPREAD_PIPS` | `1.0` | Assumed spread, split across entry and exit. |
| `PAPER_AI_QUANTITY` | `1000` | Units per trade. |

### B. Make it learn

- Label each trade's outcome (R-multiple, exit reason).
- Keep **adaptive weights** per pattern, timeframe and regime, updated after closed trades. Require a minimum sample size before a weight moves, and shrink small samples toward the default.
- Bootstrap by **replaying stored history** with the same decision engine, so it does not start from zero. Use chronological train / validation / test splits and never tune on the final test period.
- Optional later: train an XGBoost model on the replayed setups. Register versions (Candidate, Validated, Production) and promote a version only if it beats the current one on unseen data after costs. This follows Revision 2, section 7.
- Add MACD as a learnable signal here, so the learner decides whether it helps.

### C. Add news

- Fetch news (Finnhub free tier covers news only; confirm its current limits), score sentiment per currency (VADER first, FinBERT if the PC can run it).
- Use the score as a filter or small score modifier, not as a trigger.
- There is no reliable free economic-calendar API. Use FRED release dates or a manual events table.

### D. Simulator tab

- Remove the manual trade form and the two manual endpoints.
- Show the AI's decisions with reasons, performance by pattern and timeframe, the open positions with stop and target, and a timeframe setting.
- Show the strategy version (`get_paper_ai` currently hard-codes `rsi14-fixed-v1`).

## How success is measured

Compare against a **random-entry baseline** and **buy-and-hold** on a test period the AI never trained on. Report average R per trade after costs, profit factor, win rate and maximum drawdown. If there is no edge, that is still a valid, defensible result for the capstone.

## Status

- [x] Plan written
- [ ] A. Make it trade (code delivered; needs the steps below to be applied and tested)
- [ ] B. Make it learn
- [ ] C. Add news
- [ ] D. Simulator tab cleanup

## Applying step A

1. Run `paper_ai_step_a.sql` against the `forex_ai` database, and append it to `backend/app/db/schema.sql`.
2. Copy `paper_ai.py` to `backend/app/paper_ai.py`.
3. Run `python apply_paper_ai_patch.py` from the repo root.
4. In `backend/.env`, set `ANALYSIS_TIMEFRAMES=M15,H1,H4,D1`. Analysis must run on every timeframe the AI trades, and D1 supplies the higher-timeframe check for H4.
5. Restart the scheduler, then switch the AI on in the Trading simulator tab.
