"""Paper-trading AI, step B: learn which signals work, from the R-multiples of closed trades.

Each closed trade credits the signals that pointed the same way as the trade (pattern, rsi, regime shift,
higher timeframe, volume profile, macd). Credit is kept per signal, timeframe and market regime, for example
"hammer|H1|downtrend". A key only moves its weight once it has MIN_SAMPLES trades, and small samples are shrunk
toward the default.
Weights are multipliers on the default weights in paper_ai.WEIGHTS. They can scale a signal between 0x and 2x,
they never flip its direction.
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import Connection, text

MIN_SAMPLES = 30          # a key does not change a weight until it has this many closed trades
PRIOR_SAMPLES = 50        # shrinkage: n / (n + 50) of the observed edge is used
LEARNING_RATE = 1.0       # multiplier = 1 + rate * shrunk edge, where the edge is measured in R
MULTIPLIER_RANGE = (0.0, 2.0)
ALL_KEY = "__all__"       # every closed trade; its average R is the baseline each signal is compared with


def weight_key(component: str, timeframe: str | None, regime: str | None) -> str:
    return f"{component}|{timeframe or 'unknown'}|{regime or 'unknown'}"


def lookup_multiplier(multipliers: dict[str, float], component: str, timeframe: str | None,
                      regime: str | None) -> float:
    """Learned multiplier for this signal, timeframe and regime; 1.0 (the default weight) when there is none."""
    return multipliers.get(weight_key(component, timeframe, regime), 1.0)


def accumulate(stats: dict[str, list[float]], trades: list[dict[str, Any]]) -> dict[str, list[float]]:
    """stats maps key -> [trade count, sum of R]. A trade credits only signals that agreed with its side."""
    for trade in trades:
        if trade.get("r_multiple") is None:
            continue
        r = float(trade["r_multiple"])
        sign = 1 if trade["side"] == "long" else -1
        keys = [ALL_KEY]
        for name, value in (trade.get("components") or {}).items():
            if value * sign > 0:
                keys.append(weight_key(name, trade["timeframe"], trade.get("regime")))
        for key in keys:
            entry = stats.setdefault(key, [0, 0.0])
            entry[0] += 1
            entry[1] += r
    return stats


def multipliers_from_stats(stats: dict[str, list[float]]) -> dict[str, float]:
    total = stats.get(ALL_KEY)
    if not total or total[0] == 0:
        return {}
    baseline = total[1] / total[0]
    low, high = MULTIPLIER_RANGE
    result: dict[str, float] = {}
    for key, (count, sum_r) in stats.items():
        if key == ALL_KEY or count < MIN_SAMPLES:
            continue
        edge = (count / (count + PRIOR_SAMPLES)) * (sum_r / count - baseline)
        result[key] = round(min(high, max(low, 1 + LEARNING_RATE * edge)), 4)
    return result


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    return json.loads(value) if value else {}


def load_stats(connection: Connection) -> dict[str, list[float]]:
    rows = connection.execute(text(
        """SELECT weight_key, SUM(samples) AS samples, SUM(sum_r) AS sum_r
           FROM paper_ai_weight_stats GROUP BY weight_key""")).mappings().all()
    return {row["weight_key"]: [int(row["samples"]), float(row["sum_r"])] for row in rows}


def load_multipliers(connection: Connection) -> dict[str, float]:
    return multipliers_from_stats(load_stats(connection))


def save_stats(connection: Connection, source: str, stats: dict[str, list[float]], replace: bool = False) -> None:
    if replace:
        connection.execute(text("DELETE FROM paper_ai_weight_stats WHERE source = :source"), {"source": source})
    for key, (count, sum_r) in stats.items():
        connection.execute(text(
            """INSERT INTO paper_ai_weight_stats (weight_key, source, samples, sum_r)
               VALUES (:key, :source, :samples, :sum_r)
               ON CONFLICT (weight_key, source) DO UPDATE
               SET samples = paper_ai_weight_stats.samples + EXCLUDED.samples,
                   sum_r = paper_ai_weight_stats.sum_r + EXCLUDED.sum_r, updated_at = now()"""),
            {"key": key, "source": source, "samples": int(count), "sum_r": float(sum_r)})


def learn_from_closed_trades(connection: Connection) -> int:
    """Add closed live trades that were not learned yet. Returns how many distinct trades were learned."""
    rows = connection.execute(text(
        """SELECT event_id, pair_id, timeframe, candle_time, action, features FROM shared_ai_trade_events
           WHERE action IN ('open_long', 'open_short') AND features->>'r_multiple' IS NOT NULL
             AND COALESCE(features->>'learned', 'false') <> 'true' ORDER BY event_id""")).mappings().all()
    if not rows:
        return 0
    trades: dict[tuple, dict[str, Any]] = {}
    for row in rows:  # accounts that switched the AI on make identical trades; count each decision once
        features = _as_dict(row["features"])
        key = (row["pair_id"], row["timeframe"], row["candle_time"], row["action"])
        trades.setdefault(key, {
            "side": "long" if row["action"] == "open_long" else "short", "timeframe": row["timeframe"],
            "regime": features.get("regime"), "components": features.get("components", {}),
            "r_multiple": features.get("r_multiple")})
    save_stats(connection, "live", accumulate({}, list(trades.values())))
    connection.execute(
        text("""UPDATE shared_ai_trade_events SET features = features || CAST(:flag AS jsonb)
               WHERE event_id = ANY(:ids)"""),
        {"flag": json.dumps({"learned": True}), "ids": [int(row["event_id"]) for row in rows]})
    return len(trades)
