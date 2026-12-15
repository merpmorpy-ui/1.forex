"""Why is the paper AI not trading?   Run from backend/:   python -m app.diagnose_ai

It checks the database, the settings, the data, and the AI itself, and prints what it finds.
Nothing is written: the dry run is rolled back.

Options:
    --sweep      also replay stored history at several score thresholds (takes a minute or two)
    --bars N     how many recent candles to score per pair and timeframe (default 400)
"""
from __future__ import annotations

import argparse
import os
import traceback
from datetime import datetime, timezone
from typing import Any

THRESHOLDS = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
SWEEP = (1.0, 1.25, 1.5, 1.75, 2.0)
REQUIRED = {
    "paper_ai_settings": ["user_id", "enabled", "timeframes"],
    "paper_accounts": ["account_id", "user_id", "starting_balance", "auto_topup_enabled", "auto_topup_below", "auto_topup_to", "auto_topup_limit"],
    "simulated_positions": ["opened_by", "timeframe", "stop_price", "target_price", "exit_reason"],
    "shared_ai_trade_events": ["account_id", "pair_id", "timeframe", "candle_time", "action", "features", "outcome_pnl"],
    "paper_account_deposits": ["account_id", "amount", "reason"],
    "paper_ai_weight_stats": ["weight_key", "source", "samples", "sum_r"],
}
OPTIONAL = {"economic_news": ["news_id"], "news_analysis": ["news_id", "currency"], "economic_events": ["event_id"]}


def heading(title: str) -> None:
    print(f"\n=== {title} ===")


def report(level: str, message: str) -> None:
    print(f"  [{level}] {message}")


def threshold_counts(bars: list[dict[str, Any]], multipliers: dict[str, float] | None = None) -> dict[str, Any]:
    """How strong are the AI's scores on stored candles, and how often would each threshold have fired?"""
    from app.paper_ai import WEIGHTS, score_setup

    scored = [score_setup(bar["features"], WEIGHTS, multipliers) for bar in bars]
    scores = [item["score"] for item in scored]
    if not scores:
        return {"bars": 0}
    magnitudes = sorted(abs(score) for score in scores)
    mixed = sum(1 for item in scored if any(v > 0 for v in item["components"].values()) and any(v < 0 for v in item["components"].values()))
    days = max(1e-9, (bars[-1]["time"] - bars[0]["time"]) / 86400)
    return {
        "bars": len(scores), "days": round(days, 1), "max_abs": round(magnitudes[-1], 2),
        "p95_abs": round(magnitudes[int(0.95 * (len(magnitudes) - 1))], 2),
        "counts": {t: sum(1 for m in magnitudes if m >= t) for t in THRESHOLDS},
        "signals_disagree_pct": round(100 * mixed / len(scored), 1),
    }


def sweep(bar_sets: dict[tuple[str, str], list[dict[str, Any]]], thresholds: tuple[float, ...] = SWEEP) -> list[dict[str, Any]]:
    """Replays the stored candles once per threshold with everything else unchanged."""
    from app.paper_ai_replay import simulate, summarize

    first = min(bars[0]["time"] for bars in bar_sets.values() if bars)
    last = max(bars[-1]["time"] for bars in bar_sets.values() if bars)
    days = max(1e-9, (last - first) / 86400)
    rows = []
    previous = os.environ.get("PAPER_AI_MIN_SCORE")
    try:
        for threshold in thresholds:
            os.environ["PAPER_AI_MIN_SCORE"] = str(threshold)
            summary = summarize(simulate(bar_sets, first, last + 1))
            rows.append({"threshold": threshold, "per_week": round(summary.get("trades", 0) / days * 7, 1), **summary})
    finally:
        if previous is None:
            os.environ.pop("PAPER_AI_MIN_SCORE", None)
        else:
            os.environ["PAPER_AI_MIN_SCORE"] = previous
    return rows


def _check_schema(connection: Any) -> bool:
    from sqlalchemy import text

    heading("1. Database tables and columns")
    ok = True
    columns: dict[str, set[str]] = {}
    for row in connection.execute(text("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'")):
        columns.setdefault(row[0], set()).add(row[1])
    for table, needed in REQUIRED.items():
        missing = [name for name in needed if name not in columns.get(table, set())]
        if table not in columns:
            report("FAIL", f"table {table} does not exist")
            ok = False
        elif missing:
            report("FAIL", f"{table} is missing columns: {', '.join(missing)}")
            ok = False
        else:
            report("ok", table)
    for table in OPTIONAL:
        if table not in columns:
            report("warn", f"news table {table} does not exist (the AI still runs, without news)")
    if not ok:
        report("FIX", "run python -m app.apply_schema (after appending paper_ai_step_d.sql and paper_ai_step_e.sql to schema.sql).")
        report("WHY", "a missing column makes every AI decision fail. The scheduler only logs 'Paper AI failed' and carries on.")
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sweep", action="store_true")
    parser.add_argument("--bars", type=int, default=400)
    args = parser.parse_args()

    from sqlalchemy import text

    from app.analysis_runner import _timeframes
    from app.database import get_engine
    from app.indicators import calculate_indicators
    from app.paper_ai import HIGHER_TIMEFRAME, WEIGHTS, _config, _load_features, decide, score_setup
    from app.paper_ai_learning import load_multipliers
    from app.paper_ai_replay import build_bars, load_series
    from app.news_context import news_features
    from app.volume_profile import profile_features

    engine = get_engine()
    config = _config()
    with engine.connect() as connection:
        schema_ok = _check_schema(connection)

        heading("2. Settings this process sees")
        analysis_tfs = _timeframes()
        ai_tfs = config["timeframes"]
        report("info", f"ANALYSIS_TIMEFRAMES = {', '.join(analysis_tfs)}   PAPER_AI_TIMEFRAMES = {', '.join(ai_tfs)}")
        usable = [tf for tf in analysis_tfs if tf in ai_tfs]
        if usable:
            report("ok", f"the AI can act on: {', '.join(usable)}")
        else:
            report("FAIL", "no timeframe is both analysed and allowed for the AI, so it can never act. Make the two lists overlap.")
        report("info", f"minimum score to trade = ±{config['min_score']}, max open = {config['max_open']}, minimum cash = ${config['min_balance']:.0f}")

        heading("3. Who has the AI switched on")
        enabled_accounts = 0
        if schema_ok:
            rows = connection.execute(text("""SELECT u.username, s.enabled, s.timeframes, a.account_id
                FROM paper_ai_settings s JOIN users u ON u.user_id = s.user_id
                LEFT JOIN paper_accounts a ON a.user_id = s.user_id ORDER BY s.user_id""")).all()
            if not rows:
                report("FAIL", "nobody has pressed Enable AI. Open Trading simulator and enable it (admin or researcher account).")
            for username, enabled, timeframes, account_id in rows:
                report("ok" if enabled and account_id else "FAIL", f"{username}: enabled={enabled}, timeframes={timeframes}, paper account={'yes' if account_id else 'NO'}")
                enabled_accounts += int(bool(enabled and account_id))
                if enabled and not account_id:
                    report("WHY", f"{username} has the AI switched on but no paper account, so the AI finds nobody to trade for and exits without recording anything.")
                    report("FIX", "install the account fix (patch_account_fix.py), then open Trading simulator once. Or run this as a one-off:")
                    report("SQL", "INSERT INTO paper_accounts (user_id) SELECT user_id FROM paper_ai_settings WHERE enabled ON CONFLICT (user_id) DO NOTHING;")
        pairs = connection.execute(text("SELECT pair_id, symbol FROM currency_pairs WHERE enabled = TRUE ORDER BY symbol")).mappings().all()

        heading("4. Is fresh data arriving")
        now = datetime.now(timezone.utc)
        for pair in pairs:
            for tf in usable:
                newest, regime = connection.execute(text("""SELECT
                    (SELECT MAX(candle_time) FROM market_data WHERE pair_id = :p AND timeframe = :t AND is_final = TRUE),
                    (SELECT MAX(candle_time) FROM market_regimes WHERE pair_id = :p AND timeframe = :t)"""),
                    {"p": pair["pair_id"], "t": tf}).one()
                if newest is None:
                    report("FAIL", f"{pair['symbol']} {tf}: no stored candles")
                    continue
                age = (now - newest).total_seconds() / 3600
                level = "ok" if age < 6 else "warn"
                note = " (the forex market is closed at weekends)" if age >= 6 and now.weekday() >= 5 else ""
                report(level, f"{pair['symbol']} {tf}: newest candle {age:.1f} h old, analysis up to {regime.isoformat() if regime else 'nothing'}{note}")

        heading("5. What the AI has recorded")
        if schema_ok:
            counts = connection.execute(text("""SELECT action, COUNT(*) FROM shared_ai_trade_events GROUP BY action ORDER BY action""")).all()
            total = sum(int(c) for _, c in counts)
            report("info", "decisions recorded: " + (", ".join(f"{a}={c}" for a, c in counts) if counts else "none at all"))
            if total == 0 and enabled_accounts:
                report("FAIL", "AI is enabled but has recorded nothing, not even a hold. So it is failing or skipping before it decides. See section 6.")
            scores = [abs(float(s)) for (s,) in connection.execute(text("SELECT features->>'score' FROM shared_ai_trade_events WHERE action = 'hold' AND features->>'score' IS NOT NULL"))]
            if scores:
                scores.sort()
                report("info", f"{len(scores)} holds recorded. Strongest score seen: {scores[-1]:.2f}. Needed: {config['min_score']}. "
                               f"Holds with |score| >= 1.0: {sum(s >= 1.0 for s in scores)}, >= 1.25: {sum(s >= 1.25 for s in scores)}")
        heading("6. Dry run of the AI on the newest candles (nothing is saved)")
        if schema_ok:
            from app.paper_ai import run_paper_ai

            connection.rollback()  # end the transaction the earlier checks started, so we can open our own
            transaction = connection.begin()
            try:
                for pair in pairs:
                    for tf in usable:
                        series = load_series(connection, pair["symbol"], tf, 1000)
                        if len(series) < 35:
                            report("warn", f"{pair['symbol']} {tf}: only {len(series)} candles stored (needs 35)")
                            continue
                        indicators = calculate_indicators(series)["latest"]
                        candle_time = datetime.fromtimestamp(series[-1]["time"], tz=timezone.utc)
                        try:  # the scoring part, which does not need any account
                            with connection.begin_nested():
                                features = _load_features(connection, int(pair["pair_id"]), tf, candle_time, indicators.get("rsi14"), indicators.get("macd_histogram"))
                                features.update(profile_features(series))
                                features.update(news_features(connection, pair["symbol"], candle_time, tf))
                                scored = score_setup(features, WEIGHTS, load_multipliers(connection))
                            parts = ", ".join(f"{k} {v:+.2f}" for k, v in scored["components"].items()) or "no signals"
                            report("ok", f"{pair['symbol']} {tf}: scores {scored['score']:+.2f} -> {decide(scored['score'], config['min_score']) or 'hold'}  ({parts})")
                        except Exception:
                            report("FAIL", f"{pair['symbol']} {tf}: scoring crashed. This is what the scheduler hides in its log:")
                            print("".join("      " + line for line in traceback.format_exc().splitlines(True)))
                            continue  # keep going: the other timeframes may fail differently, or not at all
                        if not enabled_accounts:
                            continue  # run_paper_ai would exit at once: nobody has an account with the AI on
                        try:
                            with connection.begin_nested():
                                done = run_paper_ai(connection, int(pair["pair_id"]), pair["symbol"], tf, candle_time, series, indicators)
                            report("ok", f"{pair['symbol']} {tf}: full AI run finished without errors ({done} position changes)")
                        except Exception:
                            report("FAIL", f"{pair['symbol']} {tf}: the AI crashed. This is what the scheduler hides in its log:")
                            print("".join("      " + line for line in traceback.format_exc().splitlines(True)))
            finally:
                transaction.rollback()

        heading(f"7. How strong are the scores? (last {args.bars} candles per pair)")
        multipliers = load_multipliers(connection) if schema_ok else {}
        bar_sets: dict[tuple[str, str], list[dict[str, Any]]] = {}
        need = args.bars + 320
        for pair in pairs:
            for tf in usable:
                series = load_series(connection, pair["symbol"], tf, need)
                higher_tf = HIGHER_TIMEFRAME.get(tf)
                higher = load_series(connection, pair["symbol"], higher_tf, need) if higher_tf else None
                if len(series) < 100:
                    continue
                bars = build_bars(series, higher, pair["symbol"], tf)
                bar_sets[(pair["symbol"], tf)] = bars
                info = threshold_counts(bars[-args.bars:], multipliers)
                if not info["bars"]:
                    continue
                fired = ", ".join(f">={t}: {info['counts'][t]}" for t in THRESHOLDS)
                report("info", f"{pair['symbol']} {tf}: {info['bars']} candles ({info['days']} days), strongest {info['max_abs']}, 95th percentile {info['p95_abs']}, signals disagree on {info['signals_disagree_pct']}% | {fired}")
        report("info", f"reading: a threshold of {config['min_score']} would have fired about as often as the '>= {config['min_score']}' count above.")
        if args.sweep and bar_sets:
            heading("8. Replay at different thresholds (everything else unchanged)")
            print("  threshold | trades/week | trades | win rate | avg R  | profit factor | net % (1x exposure)")
            for row in sweep(bar_sets):
                print(f"  {row['threshold']:>9} | {row['per_week']:>11} | {row.get('trades', 0):>6} | {row.get('win_rate', '-'):>8} | {row.get('avg_r', '-'):>6} | {str(row.get('profit_factor', '-')):>13} | {row.get('total_pct', '-')}")
            print("  Do not pick the threshold with the best number: with this few trades it is mostly luck. Lower it only if the average R")
            print("  stays about the same, then judge the result on the walk-forward replay and the untouched test period.")


if __name__ == "__main__":
    main()
