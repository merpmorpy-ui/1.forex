"""Volume profile of the last candles: where price spent its time (or volume), and where it sits now.

Forex has no central volume. The profile is weighted by tick volume when every candle in the window carries a
"volume" value; otherwise each candle counts once, spread over its high-low range (time at price). The stored
candles do not have volume yet, so today this is a time-at-price profile.
"""
from __future__ import annotations

from typing import Any, Sequence


def profile_levels(candles: Sequence[dict[str, Any]], lookback: int = 100, bins: int = 40,
                   value_area: float = 0.70) -> dict[str, Any] | None:
    window = list(candles)[-lookback:]
    if len(window) < 20:
        return None
    low = min(float(c["low"]) for c in window)
    high = max(float(c["high"]) for c in window)
    if high <= low:
        return None
    step = (high - low) / bins
    use_volume = all(c.get("volume") for c in window)
    weights = [0.0] * bins
    for candle in window:
        c_low, c_high = float(candle["low"]), float(candle["high"])
        weight = float(candle["volume"]) if use_volume else 1.0
        first = min(bins - 1, int((c_low - low) / step))
        last = min(bins - 1, int((c_high - low) / step))
        span = c_high - c_low
        if span <= 0 or first == last:
            weights[first] += weight
            continue
        for index in range(first, last + 1):
            bin_low = low + index * step
            overlap = min(bin_low + step, c_high) - max(bin_low, c_low)
            if overlap > 0:
                weights[index] += weight * overlap / span
    total = sum(weights)
    poc = max(range(bins), key=weights.__getitem__)
    lower = upper = poc
    covered = weights[poc]
    while covered < value_area * total and (lower > 0 or upper < bins - 1):
        below = weights[lower - 1] if lower > 0 else -1.0
        above = weights[upper + 1] if upper < bins - 1 else -1.0
        if above >= below:
            upper += 1
            covered += weights[upper]
        else:
            lower -= 1
            covered += weights[lower]
    return {"poc": round(low + (poc + 0.5) * step, 6), "val": round(low + lower * step, 6),
            "vah": round(low + (upper + 1) * step, 6), "weighted_by": "tick_volume" if use_volume else "time_at_price"}


def profile_features(candles: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Profile levels plus where the newest close sits: below_value, inside or above_value."""
    levels = profile_levels(candles)
    if levels is None:
        return {"vp": None, "vp_position": None}
    close = float(candles[-1]["close"])
    position = "below_value" if close < levels["val"] else "above_value" if close > levels["vah"] else "inside"
    return {"vp": levels, "vp_position": position}
