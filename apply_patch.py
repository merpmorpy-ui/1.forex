#!/usr/bin/env python3
"""Apply the FOREX-AI analysis patch (suggestions 1, 2, 4, 5, 6).

Run from the repo root:  python apply_patch.py
Every edit must match exactly once, otherwise nothing is written.
Review the result with `git diff`; undo with `git checkout backend/app`.
"""
import sys
from pathlib import Path

MS = Path("backend/app/market_structure.py")
AR = Path("backend/app/analysis_runner.py")


def once(text, old, new, label):
    n = text.count(old)
    if n != 1:
        sys.exit(f"{label}: expected 1 match, found {n}. Nothing was written.")
    return text.replace(old, new)


def between(text, start, end, new, label):
    if text.count(start) != 1:
        sys.exit(f"{label}: start marker found {text.count(start)} times. Nothing was written.")
    s = text.index(start)
    e = text.find(end, s)
    if e < 0:
        sys.exit(f"{label}: end marker not found. Nothing was written.")
    return text[:s] + new + text[e + len(end):]


def add_imports(text, names):
    lines = text.split("\n")
    missing = [f"import {n}" for n in names if f"import {n}" not in lines]
    if not missing:
        return text
    at = next(i for i, l in enumerate(lines)
              if (l.startswith("import ") or l.startswith("from ")) and "__future__" not in l)
    return "\n".join(lines[:at] + missing + lines[at:])


# ---------------------------------------------------------------- market_structure.py
ms = MS.read_text(encoding="utf-8")

ms = once(
    ms,
    "def detect_candle_patterns(candles: Sequence[dict[str, float | int]]) -> list[dict[str, object]]:",
    '''# Pattern -> the trend that must come before it for the textbook reversal setup.
_REVERSAL_SETUPS = {
    "hammer": "downtrend",
    "bullish_engulfing": "downtrend",
    "shooting_star": "uptrend",
    "bearish_engulfing": "uptrend",
}


def detect_candle_patterns(
    candles: Sequence[dict[str, float | int]], prior_regime: str | None = None
) -> list[dict[str, object]]:''',
    "ms: detect_candle_patterns signature",
)

ms = once(
    ms,
    "    return matches\n",
    '''    # Context only: confidence is not changed, so stored scores stay comparable with old rows.
    for match in matches:
        setup = _REVERSAL_SETUPS.get(str(match["pattern_type"]))
        if prior_regime in (None, "insufficient_data"):
            context = "unknown"
        elif setup is None:
            context = "neutral"
        else:
            context = "with_setup" if prior_regime == setup else "no_setup"
        match["details"]["prior_regime"] = prior_regime or "unknown"
        match["details"]["trend_context"] = context
    return matches
''',
    "ms: return matches",
)

ms = once(
    ms,
    "def classify_market_regime(candles: Sequence[dict[str, float | int]]) -> dict[str, object]:",
    "def classify_market_regime(\n"
    "    candles: Sequence[dict[str, float | int]], latest_values: dict[str, object] | None = None\n"
    ") -> dict[str, object]:",
    "ms: classify signature",
)
ms = once(
    ms,
    '    latest = calculate_indicators(candles)["latest"]\n',
    '    latest = latest_values or calculate_indicators(candles)["latest"]\n',
    "ms: reuse indicators",
)

# ---------------------------------------------------------------- analysis_runner.py
ar = AR.read_text(encoding="utf-8")

HELPERS = '''logger = logging.getLogger(__name__)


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


'''

ar = once(ar, "def run_analysis_cycle(", HELPERS + "def run_analysis_cycle(", "ar: helpers")

NEW_LOOP = '''                    times = [row["candle_time"] for row in reversed(candles)]
                    for index in _indexes_to_analyze(active_connection, pair["pair_id"], timeframe, times):
                        saved_regimes, saved_patterns = _analyze_candle(
                            active_connection, pair["pair_id"], timeframe, times[index],
                            times[index - 1] if index else None, series[: index + 1],
                            values if index == len(series) - 1 else None,
                        )
                        regimes_saved += saved_regimes
                        patterns_saved += saved_patterns
'''
ar = between(
    ar,
    "                    regime = classify_market_regime(series)\n",
    "                        patterns_saved += 1\n",
    NEW_LOOP,
    "ar: regime/pattern block",
)

ar = once(
    ar,
    '''                        config = instruction["configuration"]
                        if not isinstance(config, dict):
                            config = json.loads(config)
''',
    "",
    "ar: old config parse",
)
ar = once(
    ar,
    '                        indicator = config.get("indicator")\n',
    '''                        try:
                            config = _parse_instruction_config(instruction["configuration"])
                        except (KeyError, TypeError, ValueError) as exc:
                            _log_instruction_failure(active_connection, instruction, pair["symbol"], timeframe, candle_time, exc)
                            _write_setting(active_connection, checkpoint_name, {"candle_time": candle_time.isoformat()})
                            continue

                        indicator = config.get("indicator")
''',
    "ar: guarded parse",
)
ar = add_imports(ar, ["logging", "math", "os"])

MS.write_text(ms, encoding="utf-8")
AR.write_text(ar, encoding="utf-8")
print("Patched market_structure.py and analysis_runner.py. Review with: git diff")
