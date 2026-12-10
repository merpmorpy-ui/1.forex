from collections.abc import Sequence

from app.indicators import calculate_indicators


# Pattern -> the trend that must come before it for the textbook reversal setup.
_REVERSAL_SETUPS = {
    "hammer": "downtrend",
    "bullish_engulfing": "downtrend",
    "shooting_star": "uptrend",
    "bearish_engulfing": "uptrend",
}


def detect_candle_patterns(
    candles: Sequence[dict[str, float | int]], prior_regime: str | None = None
) -> list[dict[str, object]]:
    """Return transparent geometry-based patterns on the newest completed candle."""
    if not candles:
        return []

    current = candles[-1]
    open_price = float(current["open"])
    close = float(current["close"])
    high = float(current["high"])
    low = float(current["low"])
    candle_range = high - low
    if candle_range <= 0:
        return []

    body = abs(close - open_price)
    upper_wick = high - max(open_price, close)
    lower_wick = min(open_price, close) - low
    body_fraction = body / candle_range
    matches: list[dict[str, object]] = []

    def add(pattern_type: str, direction: str, confidence: float, **details: float) -> None:
        matches.append({
            "pattern_type": pattern_type,
            "direction": direction,
            "confidence": round(max(0.0, min(confidence, 0.99)), 4),
            "details": {
                "body_fraction": round(body_fraction, 4),
                "upper_wick_fraction": round(upper_wick / candle_range, 4),
                "lower_wick_fraction": round(lower_wick / candle_range, 4),
                **{key: round(value, 4) for key, value in details.items()},
            },
        })

    if body_fraction <= 0.10:
        add("doji", "neutral", 0.65 + (0.10 - body_fraction) * 2)

    if body_fraction <= 0.35 and lower_wick >= body * 2 and upper_wick <= max(body, candle_range * 0.10):
        add("hammer", "bullish", 0.65 + min(lower_wick / candle_range, 0.3))

    if body_fraction <= 0.35 and upper_wick >= body * 2 and lower_wick <= max(body, candle_range * 0.10):
        add("shooting_star", "bearish", 0.65 + min(upper_wick / candle_range, 0.3))

    if len(candles) >= 2:
        previous = candles[-2]
        previous_open = float(previous["open"])
        previous_close = float(previous["close"])
        current_bullish = close > open_price
        previous_bearish = previous_close < previous_open
        current_bearish = close < open_price
        previous_bullish = previous_close > previous_open
        engulfs_previous = min(open_price, close) <= min(previous_open, previous_close) and max(open_price, close) >= max(previous_open, previous_close)
        previous_body = abs(previous_close - previous_open)
        if current_bullish and previous_bearish and engulfs_previous and body >= previous_body:
            add("bullish_engulfing", "bullish", 0.70 + min((body / max(previous_body, 1e-12) - 1) * 0.1, 0.25))
        elif current_bearish and previous_bullish and engulfs_previous and body >= previous_body:
            add("bearish_engulfing", "bearish", 0.70 + min((body / max(previous_body, 1e-12) - 1) * 0.1, 0.25))

    # Context only: confidence is not changed, so stored scores stay comparable with old rows.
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


def classify_market_regime(
    candles: Sequence[dict[str, float | int]], latest_values: dict[str, object] | None = None
) -> dict[str, object]:
    """Classify direction from EMA separation scaled by ATR; this is a simple baseline."""
    latest = latest_values or calculate_indicators(candles)["latest"]
    ema12 = latest["ema12"]
    ema26 = latest["ema26"]
    atr14 = latest["atr14"]
    if ema12 is None or ema26 is None or atr14 is None:
        return {
            "regime_type": "insufficient_data",
            "confidence": 0.0,
            "details": {"bars_available": len(candles), "bars_required": 26},
        }

    distance = abs(float(ema12) - float(ema26))
    strength = distance / float(atr14) if float(atr14) > 0 else 0.0
    if strength < 0.25:
        regime = "ranging"
        confidence = max(0.50, 0.90 - strength * 1.2)
    else:
        regime = "uptrend" if float(ema12) > float(ema26) else "downtrend"
        confidence = min(0.95, 0.50 + min(strength, 2.25) * 0.20)

    return {
        "regime_type": regime,
        "confidence": round(confidence, 4),
        "details": {
            "ema12": round(float(ema12), 8),
            "ema26": round(float(ema26), 8),
            "atr14": round(float(atr14), 8),
            "ema_distance_atr": round(strength, 4),
            "rule": "EMA12/EMA26 direction; separation below 0.25 ATR is ranging",
        },
    }
