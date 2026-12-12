import logging
import math
import json
import os
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Connection, text

from app.paper_ai import run_paper_ai
from app.database import get_engine
from app.indicators import calculate_indicators
from app.market_structure import classify_market_regime, detect_candle_patterns


def _timeframes() -> list[str]:
    allowed = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"}
    requested = [value.strip().upper() for value in os.getenv("ANALYSIS_TIMEFRAMES", "H1").split(",")]
    return list(dict.fromkeys(value for value in requested if value in allowed)) or ["H1"]


def _write_setting(connection: Connection, name: str, value: dict[str, Any]) -> None:
    connection.execute(
        text("""INSERT INTO system_settings (setting_name, setting_value, updated_at)
               VALUES (:name, CAST(:value AS jsonb), now())
               ON CONFLICT (setting_name) DO UPDATE
               SET setting_value = EXCLUDED.setting_value, updated_at = now()"""),
        {"name": name, "value": json.dumps(value)},
    )


def _get_setting(connection: Connection, name: str) -> dict[str, Any] | None:
    value = connection.execute(
        text("SELECT setting_value FROM system_settings WHERE setting_name = :name"), {"name": name}
    ).scalar_one_or_none()
    if value is None:
        return None
    return value if isinstance(value, dict) else json.loads(value)


def _run_paper_ai(connection: Connection, pair_id: int, symbol: str, timeframe: str,
                  candle_time: datetime, series: list[dict[str, float | int]],
                  indicators: dict[str, Any]) -> int:
    if timeframe != "H1" or len(series) < 35:
        return 0
    rsi = indicators.get("rsi14")
    close = float(series[-1]["close"])
    if rsi is None:
        return 0
    accounts = connection.execute(text("""SELECT account.account_id FROM paper_accounts AS account
        JOIN paper_ai_settings AS setting ON setting.user_id = account.user_id
        WHERE setting.enabled = TRUE ORDER BY account.account_id""")).scalars().all()
    open_positions = connection.execute(text("""SELECT position_id, account_id, side, quantity, entry_price
        FROM simulated_positions WHERE symbol = :symbol AND closed_at IS NULL"""), {"symbol": symbol}).mappings().all()
    position_by_account = {int(row["account_id"]): row for row in open_positions}
    pooled = connection.execute(text("""SELECT COUNT(*) AS observations,
        COALESCE(AVG(CASE WHEN outcome_pnl > 0 THEN 1.0 ELSE 0.0 END), 0) AS win_rate,
        COALESCE(SUM(outcome_pnl), 0) AS net_pnl
        FROM shared_ai_trade_events WHERE pair_id = :pair_id AND timeframe = :timeframe
          AND outcome_pnl IS NOT NULL"""), {"pair_id": pair_id, "timeframe": timeframe}).mappings().one()
    # Pool outcomes are exposed in every decision record; strategy thresholds remain fixed until
    # a separately validated promotion process is implemented.
    version = "rsi14-fixed-v1"
    actions = 0
    for account_id in accounts:
        position = position_by_account.get(int(account_id))
        action = "hold"
        event_features = {"rsi14": float(rsi), "close": close,
                          "shared_observations": int(pooled["observations"]),
                          "shared_win_rate": float(pooled["win_rate"]),
                          "shared_net_pnl": float(pooled["net_pnl"]), "strategy_version": version}
        if position:
            should_close = (position["side"] == "long" and float(rsi) >= 55) or (position["side"] == "short" and float(rsi) <= 45)
            if should_close:
                result = connection.execute(text("""UPDATE simulated_positions SET exit_price = :price, closed_at = :closed_at
                    WHERE position_id = :position_id AND closed_at IS NULL
                    RETURNING (CASE WHEN side = 'long' THEN :price - entry_price ELSE entry_price - :price END) * quantity AS pnl"""),
                    {"price": close, "closed_at": candle_time, "position_id": position["position_id"]}).mappings().one()
                connection.execute(text("UPDATE shared_ai_trade_events SET outcome_pnl = :pnl WHERE account_id = :account_id AND pair_id = :pair_id AND action IN ('open_long', 'open_short') AND outcome_pnl IS NULL AND candle_time < :candle_time"""), {"pnl": result["pnl"], "account_id": account_id, "pair_id": pair_id, "candle_time": candle_time})
                action = "close_long" if position["side"] == "long" else "close_short"
        elif float(rsi) <= 30 or float(rsi) >= 70:
            side = "long" if float(rsi) <= 30 else "short"
            action = "open_long" if side == "long" else "open_short"
            connection.execute(text("""INSERT INTO simulated_positions (account_id, symbol, side, quantity, entry_price, opened_at)
                VALUES (:account_id, :symbol, :side, 1000, :price, :opened_at)"""),
                {"account_id": account_id, "symbol": symbol, "side": side, "price": close, "opened_at": candle_time})
        connection.execute(text("""INSERT INTO shared_ai_trade_events
            (account_id, pair_id, timeframe, candle_time, action, strategy_version, features)
            VALUES (:account_id, :pair_id, :timeframe, :candle_time, :action, :version, CAST(:features AS jsonb))
            ON CONFLICT (account_id, pair_id, timeframe, candle_time, action) DO NOTHING"""),
            {"account_id": account_id, "pair_id": pair_id, "timeframe": timeframe,
             "candle_time": candle_time, "action": action, "version": version,
             "features": json.dumps(event_features)})
        actions += int(action != "hold")
    return actions


logger = logging.getLogger(__name__)


def _backfill_limit() -> int:
    return max(1, int(os.getenv("ANALYSIS_BACKFILL_MAX", "200")))


def _parse_instruction_config(raw: Any) -> dict[str, Any]:
    """Validate one instruction's stored configuration; raises KeyError/TypeError/ValueError."""
    config = raw if isinstance(raw, dict) else json.loads(raw)
    if not isinstance(config, dict):
        raise ValueError("configuration must be an object")
    if not isinstance(config.get("indicator"), str):
        raise ValueError("indicator is required")
    if config.get("operator") not in ("above", "below"):
        raise ValueError("operator must be 'above' or 'below'")
    if not math.isfinite(float(config["threshold"])):
        raise ValueError("threshold must be a finite number")
    return config


def _log_instruction_failure(
    connection: Connection, instruction: Any, symbol: str, timeframe: str, candle_time: datetime, exc: Exception
) -> None:
    logger.warning("Instruction %s has an invalid configuration: %s", instruction["instruction_id"], exc)
    output = {
        "symbol": symbol, "timeframe": timeframe, "candle_time": candle_time.isoformat(),
        "indicator": None, "value": None, "operator": None, "threshold": None, "matched": False,
        "message": f"Invalid instruction configuration: {exc}",
    }
    connection.execute(
        text("""INSERT INTO instruction_logs (instruction_id, execution_status, output, executed_at)
               VALUES (:instruction_id, 'failed', CAST(:output AS jsonb), now())"""),
        {"instruction_id": instruction["instruction_id"], "output": json.dumps(output)},
    )


def _indexes_to_analyze(connection: Connection, pair_id: int, timeframe: str, times: list[datetime]) -> list[int]:
    """Newest candle plus completed candles missed since the last stored regime (most recent N only)."""
    last = connection.execute(
        text("SELECT MAX(candle_time) FROM market_regimes WHERE pair_id = :pair_id AND timeframe = :timeframe"),
        {"pair_id": pair_id, "timeframe": timeframe},
    ).scalar()
    missed = [i for i, t in enumerate(times) if last is not None and t > last]
    # shortcut: a gap longer than the cap leaves its oldest candles unanalysed; raise ANALYSIS_BACKFILL_MAX to cover it.
    return missed[-_backfill_limit():] or [len(times) - 1]


def _analyze_candle(
    connection: Connection, pair_id: int, timeframe: str, candle_time: datetime,
    prior_time: datetime | None, window: list[dict[str, Any]], latest_values: dict[str, Any] | None = None,
) -> tuple[int, int]:
    """Store the regime (with shift info) and candle patterns for one completed candle.

    `window` ends at this candle, so nothing after it can leak in. Returns (regimes, patterns) saved.
    """
    regime = classify_market_regime(window, latest_values)
    previous = connection.execute(
        text("""SELECT candle_time, regime_type FROM market_regimes
               WHERE pair_id = :pair_id AND timeframe = :timeframe AND candle_time < :candle_time
                 AND regime_type <> 'insufficient_data'
               ORDER BY candle_time DESC LIMIT 1"""),
        {"pair_id": pair_id, "timeframe": timeframe, "candle_time": candle_time},
    ).mappings().one_or_none()

    details = dict(regime["details"])
    if previous is not None and regime["regime_type"] != "insufficient_data":
        details["previous_regime"] = previous["regime_type"]
        # shortcut: no hysteresis, so a regime hovering at the 0.25 ATR boundary can flip often.
        if previous["regime_type"] != regime["regime_type"]:
            details["shift"] = f"{previous['regime_type']}->{regime['regime_type']}"
    connection.execute(
        text("""INSERT INTO market_regimes
               (pair_id, timeframe, candle_time, regime_type, confidence, details, classified_at)
               VALUES (:pair_id, :timeframe, :candle_time, :regime_type, :confidence,
                       CAST(:details AS jsonb), now())
               ON CONFLICT (pair_id, timeframe, candle_time) DO UPDATE
               SET regime_type = EXCLUDED.regime_type, confidence = EXCLUDED.confidence,
                   details = EXCLUDED.details, classified_at = now()"""),
        {"pair_id": pair_id, "timeframe": timeframe, "candle_time": candle_time,
         "regime_type": regime["regime_type"], "confidence": regime["confidence"],
         "details": json.dumps(details)},
    )

    # Trend that came before this candle: the stored regime if it is the previous candle's, else compute it.
    if previous is not None and previous["candle_time"] == prior_time:
        prior_regime = previous["regime_type"]
    elif len(window) > 1:
        prior_regime = classify_market_regime(window[:-1])["regime_type"]
    else:
        prior_regime = None

    patterns = detect_candle_patterns(window, prior_regime)
    for pattern in patterns:
        connection.execute(
            text("""INSERT INTO detected_patterns
                   (pair_id, timeframe, candle_time, pattern_type, direction, confidence, details, detected_at)
                   VALUES (:pair_id, :timeframe, :candle_time, :pattern_type, :direction,
                           :confidence, CAST(:details AS jsonb), now())
                   ON CONFLICT (pair_id, timeframe, candle_time, pattern_type) DO UPDATE
                   SET direction = EXCLUDED.direction, confidence = EXCLUDED.confidence,
                       details = EXCLUDED.details, detected_at = now()"""),
            {"pair_id": pair_id, "timeframe": timeframe, "candle_time": candle_time,
             "pattern_type": pattern["pattern_type"], "direction": pattern["direction"],
             "confidence": pattern["confidence"], "details": json.dumps(pattern["details"])},
        )
    return 1, len(patterns)


def run_analysis_cycle(connection: Connection | None = None) -> dict[str, int | str]:
    """Evaluate enabled threshold instructions once for each new completed candle."""
    own_connection = connection is None
    active_connection = connection or get_engine().connect()
    evaluated = 0
    matched = 0
    skipped = 0
    patterns_saved = 0
    regimes_saved = 0
    ai_actions = 0
    try:
        with active_connection.begin():
            instructions = active_connection.execute(
                text("""SELECT instruction_id, name, configuration, priority
                       FROM ai_instructions WHERE enabled = TRUE
                       ORDER BY priority, instruction_id""")
            ).mappings().all()
            pairs = active_connection.execute(
                text("SELECT pair_id, symbol FROM currency_pairs WHERE enabled = TRUE ORDER BY symbol")
            ).mappings().all()

            for pair in pairs:
                for timeframe in _timeframes():
                    latest = active_connection.execute(
                        text("""SELECT source_id, MAX(candle_time) AS candle_time
                               FROM market_data
                               WHERE pair_id = :pair_id AND timeframe = :timeframe AND is_final = TRUE
                               GROUP BY source_id
                               ORDER BY MAX(candle_time) DESC, source_id DESC LIMIT 1"""),
                        {"pair_id": pair["pair_id"], "timeframe": timeframe},
                    ).mappings().one_or_none()
                    if latest is None:
                        continue

                    candles = active_connection.execute(
                        text("""SELECT candle_time, open, high, low, close
                               FROM market_data
                               WHERE pair_id = :pair_id AND timeframe = :timeframe
                                 AND source_id = :source_id AND is_final = TRUE
                               ORDER BY candle_time DESC LIMIT 1000"""),
                        {"pair_id": pair["pair_id"], "timeframe": timeframe, "source_id": latest["source_id"]},
                    ).mappings().all()
                    series = [
                        {"time": int(row["candle_time"].timestamp()), "open": float(row["open"]),
                         "high": float(row["high"]),
                         "low": float(row["low"]), "close": float(row["close"])}
                        for row in reversed(candles)
                    ]
                    values = calculate_indicators(series)["latest"]
                    times = [row["candle_time"] for row in reversed(candles)]
                    for index in _indexes_to_analyze(active_connection, pair["pair_id"], timeframe, times):
                        saved_regimes, saved_patterns = _analyze_candle(
                            active_connection, pair["pair_id"], timeframe, times[index],
                            times[index - 1] if index else None, series[: index + 1],
                            values if index == len(series) - 1 else None,
                        )
                        regimes_saved += saved_regimes
                        patterns_saved += saved_patterns
                    try:
                        with active_connection.begin_nested():
                            ai_actions += run_paper_ai(
                                active_connection, int(pair["pair_id"]), str(pair["symbol"]), timeframe,
                                latest["candle_time"], series, values,
                            )
                    except Exception:
                        logger.exception("Paper AI failed for %s %s; analysis continues", pair["symbol"], timeframe)

                    for instruction in instructions:
                        checkpoint_name = (
                            f"analysis.last.{instruction['instruction_id']}.{pair['pair_id']}.{timeframe}"
                        )
                        checkpoint = _get_setting(active_connection, checkpoint_name)
                        candle_time = latest["candle_time"]
                        if checkpoint and checkpoint.get("candle_time") == candle_time.isoformat():
                            continue

                        try:
                            config = _parse_instruction_config(instruction["configuration"])
                        except (KeyError, TypeError, ValueError) as exc:
                            _log_instruction_failure(active_connection, instruction, pair["symbol"], timeframe, candle_time, exc)
                            _write_setting(active_connection, checkpoint_name, {"candle_time": candle_time.isoformat()})
                            continue

                        indicator = config.get("indicator")
                        indicator_value = values.get(indicator) if isinstance(values, dict) else None
                        threshold = float(config["threshold"])
                        operator = config.get("operator")
                        ready = indicator_value is not None
                        is_match = bool(
                            ready and (
                                (operator == "below" and indicator_value < threshold)
                                or (operator == "above" and indicator_value > threshold)
                            )
                        )
                        status = "succeeded" if ready else "skipped"
                        output = {
                            "symbol": pair["symbol"], "timeframe": timeframe,
                            "candle_time": candle_time.isoformat(), "indicator": indicator,
                            "value": indicator_value, "operator": operator,
                            "threshold": threshold, "matched": is_match,
                            "message": "Condition matched" if is_match else "Condition did not match" if ready else "Not enough completed candles",
                        }
                        active_connection.execute(
                            text("""INSERT INTO instruction_logs
                                   (instruction_id, execution_status, output, executed_at)
                                   VALUES (:instruction_id, :status, CAST(:output AS jsonb), now())"""),
                            {"instruction_id": instruction["instruction_id"], "status": status,
                             "output": json.dumps(output)},
                        )
                        _write_setting(active_connection, checkpoint_name, {"candle_time": candle_time.isoformat()})
                        if ready:
                            evaluated += 1
                            matched += int(is_match)
                        else:
                            skipped += 1

            summary = {
                "status": "running", "last_run_at": datetime.now(timezone.utc).isoformat(),
                "evaluated": evaluated, "matched": matched, "skipped": skipped,
                "patterns_saved": patterns_saved, "regimes_saved": regimes_saved,
                "timeframes": _timeframes(),
            }
            _write_setting(active_connection, "analysis.scheduler_status", summary)
        return {"status": "ok", "evaluated": evaluated, "matched": matched, "skipped": skipped,
                "patterns_saved": patterns_saved, "regimes_saved": regimes_saved, "ai_actions": ai_actions}
    finally:
        if own_connection:
            active_connection.close()


def read_scheduler_status(connection: Connection) -> dict[str, Any]:
    status = _get_setting(connection, "analysis.scheduler_status")
    if status is None:
        return {"status": "not_started", "last_run_at": None, "timeframes": _timeframes()}
    last_run = status.get("last_run_at")
    if last_run:
        last_run_at = datetime.fromisoformat(last_run)
        if (datetime.now(timezone.utc) - last_run_at).total_seconds() > 180:
            status = {**status, "status": "stale"}
    return status
