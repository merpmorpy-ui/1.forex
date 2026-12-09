from collections.abc import Sequence


def _sma(values: Sequence[float], period: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    for index in range(period - 1, len(values)):
        result[index] = sum(values[index - period + 1:index + 1]) / period
    return result


def _ema(values: Sequence[float], period: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    if len(values) < period:
        return result
    result[period - 1] = sum(values[:period]) / period
    multiplier = 2 / (period + 1)
    for index in range(period, len(values)):
        previous = result[index - 1]
        assert previous is not None
        result[index] = (values[index] - previous) * multiplier + previous
    return result


def _wilder(values: Sequence[float], period: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    if len(values) < period:
        return result
    result[period - 1] = sum(values[:period]) / period
    for index in range(period, len(values)):
        previous = result[index - 1]
        assert previous is not None
        result[index] = (previous * (period - 1) + values[index]) / period
    return result


def calculate_indicators(candles: Sequence[dict[str, float | int]]) -> dict[str, object]:
    closes = [float(candle["close"]) for candle in candles]
    highs = [float(candle["high"]) for candle in candles]
    lows = [float(candle["low"]) for candle in candles]

    sma20 = _sma(closes, 20)
    sma50 = _sma(closes, 50)
    ema12 = _ema(closes, 12)
    ema26 = _ema(closes, 26)

    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, len(closes))]
    avg_gain = _wilder(gains, 14)
    avg_loss = _wilder(losses, 14)
    rsi: list[float | None] = [None] * len(closes)
    for index in range(14, len(closes)):
        gain, loss = avg_gain[index - 1], avg_loss[index - 1]
        if gain is not None and loss is not None:
            rsi[index] = 50.0 if gain == 0 and loss == 0 else 100.0 if loss == 0 else 100 - (100 / (1 + gain / loss))

    true_ranges: list[float] = []
    for index, high in enumerate(highs):
        if index == 0:
            true_ranges.append(high - lows[index])
        else:
            true_ranges.append(max(high - lows[index], abs(high - closes[index - 1]), abs(lows[index] - closes[index - 1])))
    atr = _wilder(true_ranges, 14)

    macd_line: list[float | None] = [
        fast - slow if fast is not None and slow is not None else None
        for fast, slow in zip(ema12, ema26)
    ]
    macd_values = [value for value in macd_line if value is not None]
    macd_signal_tail = _ema(macd_values, 9)
    macd_signal: list[float | None] = [None] * len(closes)
    macd_histogram: list[float | None] = [None] * len(closes)
    offset = len(closes) - len(macd_values)
    for index, signal in enumerate(macd_signal_tail):
        target = offset + index
        macd_signal[target] = signal
        line = macd_line[target]
        if line is not None and signal is not None:
            macd_histogram[target] = line - signal

    latest = {
        "sma20": sma20[-1] if sma20 else None,
        "sma50": sma50[-1] if sma50 else None,
        "ema12": ema12[-1] if ema12 else None,
        "ema26": ema26[-1] if ema26 else None,
        "rsi14": rsi[-1] if rsi else None,
        "macd": macd_line[-1] if macd_line else None,
        "macd_signal": macd_signal[-1] if macd_signal else None,
        "macd_histogram": macd_histogram[-1] if macd_histogram else None,
        "atr14": atr[-1] if atr else None,
    }
    return {
        "latest": latest,
        "series": {
            "sma20": [{"time": int(candles[i]["time"]), "value": value} for i, value in enumerate(sma20) if value is not None],
            "ema26": [{"time": int(candles[i]["time"]), "value": value} for i, value in enumerate(ema26) if value is not None],
        },
    }
