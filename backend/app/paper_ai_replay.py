"""Paper-trading AI, step B: replay stored history through the same decision engine, then learn from it.

The replay is one paper account trading every pair and timeframe together, with the live risk limits.

Run from backend/:  python -m app.paper_ai_replay --symbols EUR/USD,GBP/USD --timeframes H1,H4
Add --save to store the learned stats (only if the walk-forward gate passes), --final-test to look at the test period once.
"""
from __future__ import annotations

import argparse
import json
import random
from bisect import bisect_right
from typing import Any

from sqlalchemy import Connection, text

from app.indicators import calculate_indicators
from app.market_structure import classify_market_regime, detect_candle_patterns
from app.volume_profile import profile_features
from app.paper_ai import HIGHER_TIMEFRAME, TF_MINUTES, WEIGHTS, _config, _half_spread, decide, scan_exit, score_setup
from app.paper_ai_learning import accumulate, load_multipliers, multipliers_from_stats, save_stats

WINDOW = 300  # candles fed to the indicators per bar. The live engine uses up to 1000; the extra history
              # changes EMA/RSI/ATR by about 1e-9 (checked), so 300 gives the same decisions much faster.


def _regimes(series: list[dict[str, Any]], window: int) -> list[tuple[int, str]]:
    """(candle open time, regime) for every candle, each computed only from candles up to itself."""
    return [(int(series[i]["time"]),
             classify_market_regime(series[max(0, i - window + 1): i + 1])["regime_type"])
            for i in range(len(series))]


def _higher_regime(regimes: list[tuple[int, str]], epochs: list[int], t: int, tf: str, higher_tf: str) -> str | None:
    """Newest higher-timeframe regime that was already COMPLETE when this candle closed (no look-ahead)."""
    higher_sec, tf_sec = TF_MINUTES[higher_tf] * 60, TF_MINUTES[tf] * 60
    index = bisect_right(epochs, min(t, t + tf_sec - higher_sec)) - 1
    if index < 0 or epochs[index] <= t - 2 * higher_sec:
        return None
    return regimes[index][1]


def build_bars(series: list[dict[str, Any]], higher: list[dict[str, Any]] | None, symbol: str, timeframe: str,
               window: int = WINDOW) -> list[dict[str, Any]]:
    """Everything the decision needs for each completed candle. It does not depend on the weights, so it is
    computed once and reused by every replay pass."""
    higher_tf = HIGHER_TIMEFRAME.get(timeframe)
    higher_regimes = _regimes(higher, window) if higher and higher_tf else []
    higher_epochs = [t for t, _ in higher_regimes]
    bars: list[dict[str, Any]] = []
    last_valid = previous_bar = None
    for i, candle in enumerate(series):
        win = series[max(0, i - window + 1): i + 1]
        ind = calculate_indicators(win)["latest"]
        regime = classify_market_regime(win, ind)["regime_type"]
        shift = None
        if regime != "insufficient_data":
            if last_valid and last_valid != regime:
                shift = f"{last_valid}->{regime}"
            last_valid = regime
        prior, previous_bar = previous_bar, regime
        atr = ind["atr14"]
        if i < 35 or not atr:
            continue
        t = int(candle["time"])
        features = {
            "patterns": [{"pattern_type": p["pattern_type"], "confidence": p["confidence"],
                          "trend_context": p["details"]["trend_context"]}
                         for p in detect_candle_patterns(win, prior)],
            "rsi14": ind["rsi14"], "regime": regime, "regime_shift": shift, "timeframe": timeframe,
            "macd_histogram": ind["macd_histogram"],
            "higher_regime": _higher_regime(higher_regimes, higher_epochs, t, timeframe, higher_tf)
            if higher_regimes else None,
            **profile_features(win),
        }
        bars.append({"symbol": symbol, "timeframe": timeframe, "i": i, "time": t, "candle": candle,
                     "close": float(candle["close"]), "atr": float(atr), "regime": regime, "features": features})
    return bars


def simulate(bar_sets: dict[tuple[str, str], list[dict[str, Any]]], start: int, end: int,
             multipliers: dict[str, float] | None = None, random_rates: dict[tuple[str, str], float] | None = None,
             seed: int = 1, reversal_exit: bool = True) -> list[dict[str, Any]]:
    """One paper account trading every pair and timeframe together, under the live rules: one position per pair
    (managed by the timeframe that opened it), at most PAPER_AI_MAX_OPEN open positions, ATR stop and target,
    time stop, reversal exit, half-spread on each side. Trades count if they open in [start, end); positions
    still open at the end are dropped.

    random_rates ignores the score: each free bar opens a random side with that chance. It uses the same stops,
    target, time stop, position limits and costs, but has no reversal exit (a random entry has no signal to reverse).
    """
    config, rng = _config(), random.Random(seed)
    events = [(b["time"] + TF_MINUTES[tf] * 60, symbol, TF_MINUTES[tf], b)
              for (symbol, tf), bars in bar_sets.items() for b in bars]
    events.sort(key=lambda e: (e[0], e[1], e[2]))  # candle close time, then pair, then timeframe, like the scheduler
    positions: dict[str, dict[str, Any]] = {}
    trades: list[dict[str, Any]] = []
    for _, symbol, _, bar in events:
        t, tf = bar["time"], bar["timeframe"]
        if t >= end:
            continue
        random_mode = random_rates is not None
        position = positions.get(symbol)
        if position is not None and position["timeframe"] != tf:
            continue  # managed by the run for its own timeframe
        decision, components = None, {}
        if not random_mode:
            scored = score_setup(bar["features"], WEIGHTS, multipliers)
            decision, components = decide(scored["score"], config["min_score"]), scored["components"]
        half = _half_spread(symbol, config["spread_pips"])
        if position is not None:
            hit = scan_exit(position["side"], position["stop"], position["target"], [{**bar["candle"]}])
            held = bar["i"] - position["i"]
            opposite = reversal_exit and decision is not None and decision != position["side"]
            if hit:
                reason, level = hit[0], hit[1]
            elif held >= config["max_bars"] or opposite:
                reason, level = ("time" if held >= config["max_bars"] else "reversal"), bar["close"]
            else:
                continue
            long = position["side"] == "long"
            exit_price = level - half if long else level + half
            direction, entry = (1 if long else -1), position["entry"]
            risk = abs(entry - position["stop"])
            trades.append({
                "side": position["side"], "timeframe": tf, "symbol": symbol, "regime": position["regime"],
                "components": position["components"], "entry_time": position["time"], "exit_time": t,
                "exit_close": t + TF_MINUTES[tf] * 60,
                "r_multiple": round((exit_price - entry) * direction / risk, 3), "exit_reason": reason,
                "pct": round((exit_price - entry) * direction / entry * 100, 4), "bars": held})
            del positions[symbol]
            continue
        if t < start:
            continue
        if random_mode:
            rate = random_rates.get((symbol, tf), 0.0)
            decision = rng.choice(["long", "short"]) if rng.random() < rate else None
        if decision is None or len(positions) >= config["max_open"]:
            continue
        close, atr, long = bar["close"], bar["atr"], decision == "long"
        entry = close + half if long else close - half
        stop = entry - config["stop_atr"] * atr if long else entry + config["stop_atr"] * atr
        target = entry + config["target_atr"] * atr if long else entry - config["target_atr"] * atr
        positions[symbol] = {"side": decision, "entry": entry, "stop": stop, "target": target, "i": bar["i"],
                             "time": t, "timeframe": tf, "regime": bar["regime"], "components": components}
    return trades


MIN_VALIDATION_TRADES = 50   # per variant, pooled over all folds
MIN_BLOCKS = 12              # distinct calendar weeks that must contain trades
MIN_IMPROVEMENT_R = 0.05     # learned weights must beat the defaults by at least this much average R
CONFIDENCE = 0.975           # ...in at least this share of block-bootstrap resamples
MIN_FOLD_TRADES = 10         # a fold with fewer trades of either variant counts as a failed fold
FOLDS_REQUIRED = 0.75        # share of folds in which the learned weights must beat the defaults
BLOCK_SECONDS = 7 * 86400    # trades are resampled a calendar week at a time (they cluster in time and by pair)


def _avg(trades: list[dict[str, Any]]) -> float | None:
    return sum(t["r_multiple"] for t in trades) / len(trades) if trades else None


def passes_gate(folds: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]], resamples: int = 4000,
                seed: int = 7) -> dict[str, Any]:
    """Promotion gate over walk-forward folds; each fold is (learned_trades, default_trades) on unseen data.

    All of these must hold, otherwise the learned weights are not promoted:
      1. enough evidence: MIN_VALIDATION_TRADES per variant and MIN_BLOCKS weeks with trades;
      2. consistency: the learned weights beat the defaults in at least FOLDS_REQUIRED of the folds;
      3. size: the pooled gain is at least MIN_IMPROVEMENT_R of average R per trade;
      4. confidence: the gain holds in at least CONFIDENCE of paired block-bootstrap resamples. Whole weeks
         are drawn together for both variants, so trades that cluster in time are not treated as independent.
    """
    learned = [t for fold in folds for t in fold[0]]
    default = [t for fold in folds for t in fold[1]]
    fold_rows = []
    for fold_learned, fold_default in folds:
        enough = len(fold_learned) >= MIN_FOLD_TRADES and len(fold_default) >= MIN_FOLD_TRADES
        gain = (_avg(fold_learned) - _avg(fold_default)) if enough else None
        fold_rows.append({"learned_trades": len(fold_learned), "default_trades": len(fold_default),
                          "gain_r": None if gain is None else round(gain, 3)})
    folds_won = sum(1 for row in fold_rows if row["gain_r"] is not None and row["gain_r"] > 0)
    blocks: dict[int, list[float]] = {}
    for tag, trades in ((0, learned), (2, default)):
        for t in trades:
            block = blocks.setdefault(int(t["entry_time"]) // BLOCK_SECONDS, [0, 0.0, 0, 0.0])
            block[tag] += 1
            block[tag + 1] += t["r_multiple"]
    result: dict[str, Any] = {
        "folds": fold_rows, "folds_won": folds_won, "folds_needed": round(FOLDS_REQUIRED * len(folds), 2),
        "pooled_gain_r": None, "min_gain_r": MIN_IMPROVEMENT_R, "confidence": None,
        "confidence_needed": CONFIDENCE, "weeks_with_trades": len(blocks), "passed": False}
    if (len(learned) < MIN_VALIDATION_TRADES or len(default) < MIN_VALIDATION_TRADES
            or len(blocks) < MIN_BLOCKS):
        result["reason"] = "not enough validation evidence"
        return result
    result["pooled_gain_r"] = round(_avg(learned) - _avg(default), 3)
    rng = random.Random(seed)
    values = list(blocks.values())
    hits = 0
    for _ in range(resamples):
        draw = rng.choices(values, k=len(values))
        n_l, s_l = sum(b[0] for b in draw), sum(b[1] for b in draw)
        n_d, s_d = sum(b[2] for b in draw), sum(b[3] for b in draw)
        if n_l and n_d and (s_l / n_l - s_d / n_d) >= MIN_IMPROVEMENT_R:
            hits += 1
    result["confidence"] = round(hits / resamples, 3)
    result["passed"] = bool(folds_won >= FOLDS_REQUIRED * len(folds)
                            and result["pooled_gain_r"] >= MIN_IMPROVEMENT_R
                            and result["confidence"] >= CONFIDENCE)
    if not result["passed"]:
        result["reason"] = "gain too small, inconsistent across folds, or not significant"
    return result


def summarize(trades: list[dict[str, Any]]) -> dict[str, Any]:
    if not trades:
        return {"trades": 0}
    rs = [t["r_multiple"] for t in trades]
    gains, losses = sum(r for r in rs if r > 0), -sum(r for r in rs if r < 0)
    equity = peak = drawdown = 0.0
    for trade in sorted(trades, key=lambda t: t["exit_time"]):
        equity += trade["pct"]
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return {"trades": len(trades), "avg_r": round(sum(rs) / len(rs), 3),
            "win_rate": round(sum(r > 0 for r in rs) / len(rs), 3),
            "profit_factor": round(gains / losses, 3) if losses else None,
            "total_pct": round(sum(t["pct"] for t in trades), 3), "max_drawdown_pct": round(drawdown, 3)}


def load_series(connection: Connection, symbol: str, timeframe: str, max_bars: int) -> list[dict[str, Any]]:
    """Final candles from the source with the most history for this pair and timeframe, oldest first."""
    params = {"symbol": symbol, "tf": timeframe}
    source = connection.execute(text(
        """SELECT m.source_id FROM market_data m JOIN currency_pairs p ON p.pair_id = m.pair_id
           WHERE p.symbol = :symbol AND m.timeframe = :tf AND m.is_final = TRUE
           GROUP BY m.source_id ORDER BY COUNT(*) DESC LIMIT 1"""), params).scalar()
    if source is None:
        return []
    rows = connection.execute(text(
        """SELECT m.candle_time, m.open, m.high, m.low, m.close FROM market_data m
           JOIN currency_pairs p ON p.pair_id = m.pair_id
           WHERE p.symbol = :symbol AND m.timeframe = :tf AND m.source_id = :source AND m.is_final = TRUE
           ORDER BY m.candle_time DESC LIMIT :limit"""), {**params, "source": source, "limit": max_bars}).mappings().all()
    return [{"time": int(r["candle_time"].timestamp()), "open": float(r["open"]), "high": float(r["high"]),
             "low": float(r["low"]), "close": float(r["close"])} for r in reversed(rows)]


def run_study(data: dict[tuple[str, str], list[dict[str, Any]]], pairs: list[tuple[str, str]],
              cut_val: int, end: int, final_test: bool, folds: int = 4, window: int = WINDOW) -> dict[str, Any]:
    """Walk-forward study. Everything before cut_val is development data, [cut_val, end) is the untouched test.

    Development data is split into `folds` consecutive validation windows after an initial training half. For each
    window the weights are learned only from trades that had already CLOSED before it started, then compared
    with the default weights on that window. The weights that get saved are fitted on all development data.
    """
    bar_sets = {(s, tf): build_bars(data[(s, tf)], data.get((s, HIGHER_TIMEFRAME.get(tf))), s, tf, window)
                for s, tf in pairs}
    first = min(bars[0]["time"] for bars in bar_sets.values() if bars)
    dev_trades = simulate(bar_sets, first, cut_val)  # default weights; used only to learn from
    edges = [int(first + (cut_val - first) * (0.5 + 0.5 * k / folds)) for k in range(folds + 1)]
    fold_pairs = []
    for k in range(folds):
        known = [t for t in dev_trades if t["exit_close"] <= edges[k]]
        learned_k = multipliers_from_stats(accumulate({}, known))
        fold_pairs.append((simulate(bar_sets, edges[k], edges[k + 1], learned_k),
                           simulate(bar_sets, edges[k], edges[k + 1])))
    gate = passes_gate(fold_pairs)
    stats = accumulate({}, [t for t in dev_trades if t["exit_close"] <= cut_val])
    learned = multipliers_from_stats(stats)
    accepted = gate["passed"]
    result: dict[str, Any] = {
        "development": summarize(dev_trades), "multipliers_learned": len(learned),
        "validation_default": summarize([t for _, d in fold_pairs for t in d]),
        "validation_learned": summarize([t for l, _ in fold_pairs for t in l]),
        "gate": gate, "accepted": accepted, "_stats": stats, "test": None}
    if final_test:
        ai_default = simulate(bar_sets, cut_val, end)
        ai_final = simulate(bar_sets, cut_val, end, learned if accepted else None)
        rates = {}
        for key, bars in bar_sets.items():
            n_bars = sum(1 for b in bars if cut_val <= b["time"] < end) or 1
            rates[key] = len([t for t in ai_final if (t["symbol"], t["timeframe"]) == key]) / n_bars
        buy_hold = {}
        for (symbol, tf) in pairs:
            test_bars = [c for c in data[(symbol, tf)] if cut_val <= c["time"] < end]
            if len(test_bars) > 1:
                buy_hold[f"{symbol} {tf}"] = round((test_bars[-1]["close"] / test_bars[0]["close"] - 1) * 100, 3)
        result["test"] = {"ai_default_weights": summarize(ai_default), "ai_final_weights": summarize(ai_final),
                          "random_entry": summarize(simulate(bar_sets, cut_val, end, None, rates)),
                          "buy_and_hold_pct": buy_hold}
    return result


def main() -> None:
    from app.database import get_engine

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default="", help="comma-separated pairs; empty means every enabled pair")
    parser.add_argument("--timeframes", default="H1,H4")
    parser.add_argument("--max-bars", type=int, default=20000, help="newest N candles per series, to bound run time")
    parser.add_argument("--window", type=int, default=WINDOW, help="candles per indicator calculation")
    parser.add_argument("--test-fraction", type=float, default=0.2, help="newest share of the history kept untouched")
    parser.add_argument("--folds", type=int, default=4, help="walk-forward validation windows")
    parser.add_argument("--save", action="store_true", help="store the learned stats if validation improved")
    parser.add_argument("--allow-repeat-final-test", action="store_true")
    parser.add_argument("--final-test", action="store_true", help="evaluate the untouched test period (do this rarely)")
    args = parser.parse_args()
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    if not symbols:
        with get_engine().connect() as connection:
            symbols = list(connection.execute(text("SELECT symbol FROM currency_pairs WHERE enabled = TRUE ORDER BY symbol")).scalars())
    timeframes = [t.strip().upper() for t in args.timeframes.split(",") if t.strip()]

    engine = get_engine()
    with engine.connect() as connection:
        data: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for symbol in symbols:
            for tf in timeframes:
                for needed in (tf, HIGHER_TIMEFRAME.get(tf)):
                    if needed and (symbol, needed) not in data:
                        data[(symbol, needed)] = load_series(connection, symbol, needed, args.max_bars)
        pairs = [(s, tf) for s in symbols for tf in timeframes if len(data[(s, tf)]) > 200]
        if not pairs:
            raise SystemExit("No stored candles to replay. Import history first.")
        first = min(data[p][0]["time"] for p in pairs)
        last = max(data[p][-1]["time"] for p in pairs)
        cut_val = int(first + (last - first) * (1 - args.test_fraction))
        done_before = connection.execute(text(
            "SELECT COUNT(*) FROM paper_ai_replay_runs WHERE test IS NOT NULL")).scalar()
    if args.final_test and done_before and not args.allow_repeat_final_test:
        raise SystemExit(f"{done_before} final test(s) were already looked at. Looking again and then adjusting "
                         "makes the result optimistic. Add --allow-repeat-final-test only for a new, untouched period.")
    result = run_study(data, pairs, cut_val, last + 1, args.final_test, args.folds, args.window)
    stats = result.pop("_stats")
    print(json.dumps(result, indent=2))
    with engine.begin() as connection:
        connection.execute(text(
            """INSERT INTO paper_ai_replay_runs (params, train, validation, test, accepted, saved)
               VALUES (CAST(:params AS jsonb), CAST(:train AS jsonb), CAST(:validation AS jsonb),
                       CAST(:test AS jsonb), :accepted, :saved)"""),
            {"params": json.dumps(vars(args)), "train": json.dumps(result["development"]),
             "validation": json.dumps({"default": result["validation_default"], "learned": result["validation_learned"],
                                       "gate": result["gate"]}),
             "test": json.dumps(result["test"]) if result["test"] else None,
             "accepted": result["accepted"], "saved": bool(args.save and result["accepted"])})
        if args.save and result["accepted"]:
            save_stats(connection, "replay", stats, replace=True)
            print("Saved. The live AI uses these weights from its next cycle.")
        elif args.save:
            print("Not saved: the learned weights did not beat the defaults on validation.")


if __name__ == "__main__":
    main()
