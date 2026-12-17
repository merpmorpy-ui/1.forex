"""Paper-trading AI, step A: scored decisions with stops, costs and risk limits.

Reads the stored analysis for the newest completed candle (patterns, regime, shifts), adds RSI and a
higher-timeframe check, and opens or closes simulated positions for accounts that switched the AI on.
Paper money only: nothing here talks to a broker.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any
from app.paper_ai_learning import learn_from_closed_trades, load_multipliers, lookup_multiplier
from app.currency import usd_factor, usd_value
from app.volume_profile import profile_features
from sqlalchemy import Connection, text
from app.news_context import news_features
from app.paper_funds import ensure_funds

STRATEGY_VERSION = "scored-v3-news"
HIGHER_TIMEFRAME = {"M1": "M15", "M5": "M15", "M15": "H1", "M30": "H4", "H1": "H4", "H4": "D1"}
TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
BULLISH = frozenset({"hammer", "bullish_engulfing"})
BEARISH = frozenset({"shooting_star", "bearish_engulfing"})
# Step B will learn these. Each is the score added when the signal is present (subtracted for the bearish side).
WEIGHTS = {"pattern_with_setup": 1.5, "pattern_no_setup": 0.6, "rsi_extreme": 1.0, "rsi_lean": 0.4,
           "regime_shift": 0.5, "higher_timeframe": 0.5, "macd": 0.3, "volume_profile": 0.4, "news": 0.3}


def _config() -> dict[str, Any]:
    def number(name: str, default: str) -> float:
        return float(os.getenv(name, default))
    timeframes = [v.strip().upper() for v in os.getenv("PAPER_AI_TIMEFRAMES", "M15,H1,H4").split(",") if v.strip()]
    return {
        "timeframes": timeframes, "min_score": number("PAPER_AI_MIN_SCORE", "1.5"),
        "stop_atr": number("PAPER_AI_STOP_ATR", "1.5"), "target_atr": number("PAPER_AI_TARGET_ATR", "2.25"),
        "max_open": int(number("PAPER_AI_MAX_OPEN", "3")), "max_bars": int(number("PAPER_AI_MAX_BARS", "48")),
        "spread_pips": number("PAPER_AI_SPREAD_PIPS", "1.0"), "quantity": number("PAPER_AI_QUANTITY", "1000"),
        "min_balance": number("PAPER_AI_MIN_BALANCE", "100"),
        "max_pairs": int(number("PAPER_AI_MAX_PAIRS", "4")),
    }


def _half_spread(symbol: str, spread_pips: float) -> float:
    pip = 0.01 if symbol.upper().replace("/", "").endswith("JPY") else 0.0001
    return spread_pips * pip / 2


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    return json.loads(value) if value else {}


def score_setup(features: dict[str, Any], weights: dict[str, float] = WEIGHTS,
                multipliers: dict[str, float] | None = None) -> dict[str, Any]:
    """Signed score: positive is bullish, negative is bearish. `multipliers` are the learned scale factors."""
    multipliers = multipliers or {}
    timeframe, regime = features.get("timeframe"), features.get("regime")
    parts: dict[str, float] = {}
    applied: dict[str, float] = {}

    def put(name: str, value: float) -> None:
        factor = lookup_multiplier(multipliers, name, timeframe, regime)
        parts[name] = parts.get(name, 0.0) + value * factor
        if factor != 1.0:
            applied[name] = factor

    for pattern in features.get("patterns", []):
        name = pattern["pattern_type"]
        sign = 1 if name in BULLISH else -1 if name in BEARISH else 0
        if sign:
            key = "pattern_with_setup" if pattern.get("trend_context") == "with_setup" else "pattern_no_setup"
            put(name, sign * weights[key] * float(pattern["confidence"]))
    rsi = features.get("rsi14")
    if rsi is not None:
        rsi = float(rsi)
        if rsi <= 30:
            put("rsi", weights["rsi_extreme"])
        elif rsi <= 40:
            put("rsi", weights["rsi_lean"])
        elif rsi >= 70:
            put("rsi", -weights["rsi_extreme"])
        elif rsi >= 60:
            put("rsi", -weights["rsi_lean"])
    shift = features.get("regime_shift") or ""
    if shift.endswith("->uptrend"):
        put("regime_shift", weights["regime_shift"])
    elif shift.endswith("->downtrend"):
        put("regime_shift", -weights["regime_shift"])
    if sum(parts.values()):  # the higher timeframe only confirms or weakens a signal that already exists
        higher = features.get("higher_regime")
        if higher == "uptrend":
            put("higher_timeframe", weights["higher_timeframe"])
        elif higher == "downtrend":
            put("higher_timeframe", -weights["higher_timeframe"])
    # Supporting signals come after the higher-timeframe check, so they can never switch it on by themselves.
    vp_position = features.get("vp_position")  # price outside the value area leans back toward it
    if vp_position == "below_value":
        put("volume_profile", weights["volume_profile"])
    elif vp_position == "above_value":
        put("volume_profile", -weights["volume_profile"])
    bias = features.get("news_bias")  # -1..1 for this pair; a small modifier that cannot trigger a trade alone
    if bias:
        put("news", weights["news"] * max(-1.0, min(1.0, float(bias))))
    histogram = features.get("macd_histogram")
    if histogram:
        put("macd", weights["macd"] if histogram > 0 else -weights["macd"])
    return {"score": round(sum(parts.values()), 3), "components": {k: round(v, 3) for k, v in parts.items()},
            "multipliers": {k: round(v, 3) for k, v in applied.items()}}

def decide(score: float, min_score: float) -> str | None:
    return "long" if score >= min_score else "short" if score <= -min_score else None


def scan_exit(side: str, stop: float, target: float, candles: list[dict[str, Any]]) -> tuple[str, float, int] | None:
    """First stop or target touched by the candles after entry. If one candle touches both, the stop counts first."""
    for candle in candles:
        if side == "long":
            if candle["low"] <= stop:
                return "stop", stop, int(candle["time"])
            if candle["high"] >= target:
                return "target", target, int(candle["time"])
        else:
            if candle["high"] >= stop:
                return "stop", stop, int(candle["time"])
            if candle["low"] <= target:
                return "target", target, int(candle["time"])
    return None


def _event(connection: Connection, account_id: int, pair_id: int, timeframe: str, candle_time: datetime,
           action: str, features: dict[str, Any]) -> None:
    connection.execute(
        text("""INSERT INTO shared_ai_trade_events
               (account_id, pair_id, timeframe, candle_time, action, strategy_version, features)
               VALUES (:account_id, :pair_id, :timeframe, :candle_time, :action, :version, CAST(:features AS jsonb))
               ON CONFLICT (account_id, pair_id, timeframe, candle_time, action) DO NOTHING"""),
        {"account_id": account_id, "pair_id": pair_id, "timeframe": timeframe, "candle_time": candle_time,
         "action": action, "version": STRATEGY_VERSION, "features": json.dumps(features)},
    )


def _load_features(connection: Connection, pair_id: int, timeframe: str, candle_time: datetime,
                   rsi14: Any, macd_histogram: Any = None) -> dict[str, Any]:
    patterns = [
        {"pattern_type": row["pattern_type"], "confidence": float(row["confidence"]),
         "trend_context": _as_dict(row["details"]).get("trend_context", "unknown")}
        for row in connection.execute(
            text("""SELECT pattern_type, confidence, details FROM detected_patterns
                   WHERE pair_id = :pair_id AND timeframe = :timeframe AND candle_time = :candle_time"""),
            {"pair_id": pair_id, "timeframe": timeframe, "candle_time": candle_time}).mappings().all()
    ]
    regime = connection.execute(
        text("""SELECT regime_type, details FROM market_regimes
               WHERE pair_id = :pair_id AND timeframe = :timeframe AND candle_time = :candle_time"""),
        {"pair_id": pair_id, "timeframe": timeframe, "candle_time": candle_time}).mappings().one_or_none()
    higher = HIGHER_TIMEFRAME.get(timeframe)
    higher_regime = None
    if higher:  # newest regime of the higher timeframe, ignored if it is older than two of its candles
        higher_regime = connection.execute(
            text("""SELECT regime_type FROM market_regimes
                   WHERE pair_id = :pair_id AND timeframe = :higher AND candle_time <= :candle_time
                     AND candle_time > :candle_time - make_interval(mins => :window)
                   ORDER BY candle_time DESC LIMIT 1"""),
            {"pair_id": pair_id, "higher": higher, "candle_time": candle_time,
             "window": 2 * TF_MINUTES[higher]}).scalar()
    return {"patterns": patterns, "rsi14": None if rsi14 is None else float(rsi14),
            "regime": regime["regime_type"] if regime else None,
            "regime_shift": _as_dict(regime["details"]).get("shift") if regime else None,
            "higher_timeframe": higher, "higher_regime": higher_regime,
            "timeframe": timeframe,
            "macd_histogram": None if macd_histogram is None else float(macd_histogram)}


def _close(connection: Connection, account_id: int, pair_id: int, timeframe: str, candle_time: datetime,
           position: Any, level: float, closed_at: datetime, reason: str, half_spread: float) -> None:
    side, entry = position["side"], float(position["entry_price"])
    direction = 1 if side == "long" else -1
    exit_price = round(level - half_spread if side == "long" else level + half_spread, 6)
    pnl = usd_value(connection, position["symbol"], (exit_price - entry) * direction * float(position["quantity"]), exit_price)
    connection.execute(text("UPDATE simulated_positions SET pnl_usd = :pnl WHERE position_id = :position_id"), {"pnl": pnl, "position_id": position["position_id"]})
    risk = abs(entry - float(position["stop_price"]))
    r_multiple = round((exit_price - entry) * direction / risk, 3) if risk else None
    connection.execute(
        text("""UPDATE simulated_positions SET exit_price = :price, closed_at = :closed_at, exit_reason = :reason
               WHERE position_id = :position_id AND closed_at IS NULL"""),
        {"price": exit_price, "closed_at": closed_at, "reason": reason, "position_id": position["position_id"]})
    outcome = {"exit_reason": reason, "r_multiple": r_multiple, "exit_price": exit_price, "pnl_currency": "USD"}
    connection.execute(
        text("""UPDATE shared_ai_trade_events SET outcome_pnl = :pnl, features = features || CAST(:outcome AS jsonb)
               WHERE account_id = :account_id AND action IN ('open_long', 'open_short')
                 AND (features->>'position_id')::bigint = :position_id"""),
        {"pnl": pnl, "outcome": json.dumps(outcome), "account_id": account_id, "position_id": position["position_id"]})
    _event(connection, account_id, pair_id, timeframe, candle_time, f"close_{side}",
           {**outcome, "pnl": pnl, "position_id": int(position["position_id"])})


def run_paper_ai(connection: Connection, pair_id: int, symbol: str, timeframe: str, candle_time: datetime,
                 series: list[dict[str, Any]], indicators: dict[str, Any]) -> int:
    """Decide once per account for the newest completed candle. Returns how many positions were opened or closed."""
    config = _config()
    atr, close = indicators.get("atr14"), float(series[-1]["close"]) if series else None
    if timeframe not in config["timeframes"] or len(series) < 35 or not atr or close is None:
        return 0
    # Safety net: switching the AI on must always leave the user with a paper account to trade with.
    connection.execute(text("INSERT INTO paper_accounts (user_id) SELECT user_id FROM paper_ai_settings WHERE enabled = TRUE ON CONFLICT (user_id) DO NOTHING"))
    accounts = connection.execute(text("""SELECT account.account_id FROM paper_accounts AS account
        JOIN paper_ai_settings AS setting ON setting.user_id = account.user_id
        WHERE setting.enabled = TRUE ORDER BY account.account_id""")).scalars().all()
    if not accounts:
        return 0
    default_pairs = connection.execute(text("SELECT symbol FROM currency_pairs WHERE enabled = TRUE ORDER BY symbol LIMIT :n"), {"n": int(config["max_pairs"])}).scalars().all()
    wanted = {int(row[0]): float(row[1]) for row in connection.execute(text(
        """SELECT account.account_id, COALESCE(setting.min_score, :default_score) FROM paper_accounts AS account
           JOIN paper_ai_settings AS setting ON setting.user_id = account.user_id
           WHERE setting.enabled AND :timeframe = ANY(string_to_array(setting.timeframes, ','))
             AND ((setting.pairs = '' AND :symbol = ANY(CAST(:defaults AS text[])))
                  OR (setting.pairs <> '' AND :symbol = ANY(string_to_array(setting.pairs, ','))))"""),
        {"timeframe": timeframe, "symbol": symbol, "defaults": list(default_pairs), "default_score": config["min_score"]})}
    accounts = [account for account in accounts if int(account) in wanted]
    if not accounts:
        return 0

    multipliers = load_multipliers(connection)
    features = _load_features(connection, pair_id, timeframe, candle_time, indicators.get("rsi14"),
        indicators.get("macd_histogram"))
    features.update(profile_features(series))
    features.update(news_features(connection, symbol, candle_time, timeframe))
    result = score_setup(features, WEIGHTS, multipliers)
    decision = decide(result["score"], config["min_score"])
    record = {"strategy_version": STRATEGY_VERSION, "score": result["score"], "components": result["components"],
              "decision": decision, "rsi14": features["rsi14"], "atr14": float(atr), "close": close,
              "regime": features["regime"], "regime_shift": features["regime_shift"],
              "higher_timeframe": features["higher_timeframe"], "higher_regime": features["higher_regime"],
              "patterns": features["patterns"],
              "multipliers": result["multipliers"], "macd_histogram": features["macd_histogram"],
              "vp": features["vp"], "vp_position": features["vp_position"],               "news_bias": features["news_bias"], "news_items": features["news_items"],
              "news_blackout": features["news_blackout"], "news_event": features["news_event"],}
    half = _half_spread(symbol, config["spread_pips"])
    actions = 0

    for account_id in (int(a) for a in accounts):
        threshold = wanted[account_id]  # each user picks their own
        decision = decide(result["score"], threshold)
        record["decision"], record["min_score"] = decision, threshold
        if connection.execute(
            text("""SELECT 1 FROM shared_ai_trade_events WHERE account_id = :account_id AND pair_id = :pair_id
                   AND timeframe = :timeframe AND candle_time = :candle_time LIMIT 1"""),
            {"account_id": account_id, "pair_id": pair_id, "timeframe": timeframe, "candle_time": candle_time},
        ).first():
            continue  # this candle was already decided; the scheduler revisits the newest candle every cycle
        position = connection.execute(
            text("""SELECT position_id, symbol, side, quantity, entry_price, stop_price, target_price, opened_at, timeframe
                   FROM simulated_positions
                   WHERE account_id = :account_id AND symbol = :symbol AND closed_at IS NULL
                     AND opened_by = 'ai' AND stop_price IS NOT NULL ORDER BY opened_at DESC LIMIT 1"""),
            {"account_id": account_id, "symbol": symbol}).mappings().one_or_none()

        if position is not None:
            if position["timeframe"] != timeframe:
                continue  # managed by the run for its own timeframe
            later = [c for c in series if c["time"] > position["opened_at"].timestamp()]
            hit = scan_exit(position["side"], float(position["stop_price"]), float(position["target_price"]), later)
            opposite = decision is not None and decision != position["side"]
            if hit:
                reason, level, epoch = hit
                _close(connection, account_id, pair_id, timeframe, candle_time, position, level,
                       datetime.fromtimestamp(epoch, tz=timezone.utc), reason, half)
            elif len(later) >= config["max_bars"] or opposite:
                _close(connection, account_id, pair_id, timeframe, candle_time, position, close, candle_time,
                       "time" if len(later) >= config["max_bars"] else "reversal", half)
            else:
                _event(connection, account_id, pair_id, timeframe, candle_time, "hold", record)
                continue
            actions += 1
            continue

        open_count = connection.execute(
            text("""SELECT COUNT(*) FROM simulated_positions
                   WHERE account_id = :account_id AND closed_at IS NULL AND opened_by = 'ai'"""),
            {"account_id": account_id}).scalar()
        # Only look at the money when the trade would otherwise go ahead. This is also where an automatic top-up happens.
        funds = (ensure_funds(connection, account_id, config["min_balance"])
                 if decision is not None and not features["news_blackout"] and int(open_count) < config["max_open"] else None)
        blocked = ("news_blackout" if features["news_blackout"] else
            "max_open" if int(open_count) >= config["max_open"] else
            "no_funds" if funds is not None and not funds["ok"] else None)
        if decision is None or blocked:
            _event(connection, account_id, pair_id, timeframe, candle_time, "hold",
                   {**record, "blocked": blocked if decision else None})
            continue
        long = decision == "long"
        entry = close + half if long else close - half
        stop = entry - config["stop_atr"] * float(atr) if long else entry + config["stop_atr"] * float(atr)
        target = entry + config["target_atr"] * float(atr) if long else entry - config["target_atr"] * float(atr)
        position_id = connection.execute(
            text("""INSERT INTO simulated_positions
                   (account_id, symbol, side, quantity, entry_price, opened_at, opened_by, timeframe, stop_price, target_price)
                   VALUES (:account_id, :symbol, :side, :quantity, :entry, :opened_at, 'ai', :timeframe, :stop, :target)
                   RETURNING position_id"""),
            {"account_id": account_id, "symbol": symbol, "side": decision, "quantity": config["quantity"],
             "entry": round(entry, 6), "opened_at": candle_time, "timeframe": timeframe,
             "stop": round(stop, 6), "target": round(target, 6)}).scalar_one()
        _event(connection, account_id, pair_id, timeframe, candle_time, f"open_{decision}",
               {**record, "position_id": int(position_id), "entry_price": round(entry, 6),
                "stop_price": round(stop, 6), "target_price": round(target, 6)})
        actions += 1
    if actions:
        learn_from_closed_trades(connection)
    return actions
