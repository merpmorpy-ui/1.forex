from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

import httpx

BIQUOTE_BASE_URL = "https://biquote.io"
BIQUOTE_INTERVALS = {
    "M1": "1m",
    "M5": "5m",
    "M15": "15m",
    "M30": "30m",
    "H1": "1h",
    "H4": "4h",
    "D1": "1d",
}


class BiquoteApiError(RuntimeError):
    """A safe error from the public biquote market-data API."""


@dataclass(frozen=True)
class MarketCandle:
    timestamp: datetime
    timeframe: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    is_final: bool = True


class BiquoteProvider:
    """Read public midpoint OHLC candles without an account or API key."""

    def __init__(self) -> None:
        self._client = httpx.Client(
            base_url=BIQUOTE_BASE_URL,
            timeout=httpx.Timeout(20.0, connect=10.0),
            headers={"Accept": "application/json"},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "BiquoteProvider":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def fetch_candles(self, symbol: str, timeframe: str, count: int = 100) -> list[MarketCandle]:
        if timeframe not in BIQUOTE_INTERVALS:
            raise ValueError(f"Unsupported biquote timeframe: {timeframe}")
        if not 1 <= count <= 1000:
            raise ValueError("count must be between 1 and 1000")

        instrument = symbol.strip().upper().replace("/", "").replace("_", "")
        if len(instrument) != 6 or not instrument.isalpha():
            raise ValueError(f"Invalid currency-pair symbol: {symbol}")

        try:
            response = self._client.get(
                f"/api/{quote(instrument, safe='')}/ohlc",
                params={"interval": BIQUOTE_INTERVALS[timeframe], "limit": count},
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 404:
                raise BiquoteApiError(f"biquote has no current candle data for {instrument}.") from exc
            if status == 429:
                raise BiquoteApiError("biquote rate-limited the request; wait before retrying.") from exc
            raise BiquoteApiError(f"biquote returned HTTP {status} for {instrument}.") from exc
        except httpx.RequestError as exc:
            raise BiquoteApiError("Could not reach the public biquote market-data API.") from exc
        except ValueError as exc:
            raise BiquoteApiError("biquote returned an unreadable response.") from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("bars"), list):
            raise BiquoteApiError("biquote response did not include a candle list.")

        candles: list[MarketCandle] = []
        for bar in payload["bars"]:
            if not isinstance(bar, dict):
                raise BiquoteApiError("biquote returned a candle with an invalid shape.")
            if bar.get("isOpen") is True:
                continue
            try:
                stamp = datetime.fromisoformat(str(bar["openTime"]).replace("Z", "+00:00"))
                if stamp.tzinfo is None or stamp.utcoffset() is None:
                    raise ValueError("candle time must include a timezone")
                values = {
                    key: Decimal(str(bar[key]))
                    for key in ("open", "high", "low", "close")
                }
                if not all(value.is_finite() and value > 0 for value in values.values()):
                    raise ValueError("candle prices must be finite and positive")
                if (
                    values["high"] < max(values["open"], values["close"])
                    or values["low"] > min(values["open"], values["close"])
                    or values["high"] < values["low"]
                ):
                    raise ValueError("candle high/low do not contain open and close")
                candles.append(
                    MarketCandle(
                        timestamp=stamp.astimezone(timezone.utc),
                        timeframe=timeframe,
                        open=values["open"],
                        high=values["high"],
                        low=values["low"],
                        close=values["close"],
                    )
                )
            except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
                raise BiquoteApiError("biquote returned a candle with invalid time or prices.") from exc
        return candles
