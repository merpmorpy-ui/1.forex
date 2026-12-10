import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import quote

import httpx

OANDA_BASE_URLS = {
    "practice": "https://api-fxpractice.oanda.com",
    "live": "https://api-fxtrade.oanda.com",
}
OANDA_GRANULARITY = {
    "M1": "M1",
    "M5": "M5",
    "M15": "M15",
    "M30": "M30",
    "H1": "H1",
    "H4": "H4",
    "D1": "D",
    "W1": "W",
    "MN1": "M",
}


class OandaApiError(RuntimeError):
    """A safe, user-facing OANDA request error without credentials or response bodies."""


@dataclass(frozen=True)
class MarketCandle:
    timestamp: datetime
    timeframe: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    is_final: bool


def get_oanda_environment() -> str:
    environment = os.getenv("OANDA_ENVIRONMENT", "practice").strip().lower()
    if environment not in OANDA_BASE_URLS:
        raise OandaApiError("OANDA_ENVIRONMENT must be either 'practice' or 'live'.")
    return environment


class OandaProvider:
    """Fetch midpoint candles from OANDA's read-only pricing endpoint."""

    def __init__(
        self,
        token: str | None = None,
        account_id: str | None = None,
        environment: str | None = None,
        minimum_interval: float = 1.0,
    ) -> None:
        selected_environment = (environment or get_oanda_environment()).strip().lower()
        if selected_environment not in OANDA_BASE_URLS:
            raise OandaApiError("OANDA_ENVIRONMENT must be either 'practice' or 'live'.")

        access_token = token or os.getenv("OANDA_TOKEN", "").strip()
        if not access_token and selected_environment == "practice":
            access_token = os.getenv("OANDA_PRACTICE_TOKEN", "").strip()
        if not access_token or access_token.startswith("add-your-"):
            raise OandaApiError("Set OANDA_TOKEN in backend/.env before importing OANDA candles.")

        account = account_id or os.getenv("OANDA_ACCOUNT_ID", "").strip()
        if not account and selected_environment == "practice":
            account = os.getenv("OANDA_PRACTICE_ACCOUNT_ID", "").strip()
        if not account or account.startswith("add-your-"):
            raise OandaApiError("Set OANDA_ACCOUNT_ID in backend/.env before importing OANDA candles.")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", account):
            raise OandaApiError("OANDA_ACCOUNT_ID has an unexpected format.")
        self.environment = selected_environment
        self._account_id = account
        self._minimum_interval = max(0.5, minimum_interval)
        self._last_request = 0.0
        self._client = httpx.Client(
            base_url=OANDA_BASE_URLS[selected_environment],
            timeout=httpx.Timeout(20.0, connect=10.0),
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "OandaProvider":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def fetch_candles(self, symbol: str, timeframe: str, count: int = 500) -> list[MarketCandle]:
        if timeframe not in OANDA_GRANULARITY:
            raise ValueError(f"Unsupported timeframe: {timeframe}")
        if not 1 <= count <= 5000:
            raise ValueError("count must be between 1 and 5000")

        parts = symbol.strip().upper().split("/")
        if len(parts) != 2 or any(len(part) != 3 for part in parts):
            raise ValueError(f"Invalid currency-pair symbol: {symbol}")
        instrument = "_".join(parts)
        self._wait_for_request_slot()

        try:
            response = self._client.get(
                f"/v3/accounts/{quote(self._account_id, safe='')}/instruments/{instrument}/candles",
                params={"granularity": OANDA_GRANULARITY[timeframe], "count": count, "price": "M"},
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 401 or status == 403:
                raise OandaApiError("OANDA rejected the token. Check OANDA_ENVIRONMENT and the matching token in backend/.env.") from exc
            if status == 429:
                raise OandaApiError("OANDA rate-limited the request. Wait briefly, then try again.") from exc
            raise OandaApiError(f"OANDA returned HTTP {status} for {instrument}.") from exc
        except httpx.RequestError as exc:
            raise OandaApiError("Could not reach the OANDA practice API.") from exc
        except ValueError as exc:
            raise OandaApiError("OANDA returned an unreadable response.") from exc

        if not isinstance(payload, dict):
            raise OandaApiError("OANDA returned an unreadable response.")
        raw_candles = payload.get("candles")
        if not isinstance(raw_candles, list):
            raise OandaApiError("OANDA response did not include a candle list.")

        candles: list[MarketCandle] = []
        for item in raw_candles:
            midpoint = item.get("mid")
            if not isinstance(midpoint, dict):
                continue
            try:
                stamp = datetime.fromisoformat(item["time"].replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
                candles.append(
                    MarketCandle(
                        timestamp=stamp.astimezone(timezone.utc),
                        timeframe=timeframe,
                        open=Decimal(midpoint["o"]),
                        high=Decimal(midpoint["h"]),
                        low=Decimal(midpoint["l"]),
                        close=Decimal(midpoint["c"]),
                        is_final=bool(item.get("complete", False)),
                    )
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise OandaApiError("OANDA returned a candle with an invalid shape.") from exc
        return candles

    def _wait_for_request_slot(self) -> None:
        elapsed = time.monotonic() - self._last_request
        if elapsed < self._minimum_interval:
            time.sleep(self._minimum_interval - elapsed)
        self._last_request = time.monotonic()


# Backward-compatible name for existing imports that use the original practice adapter.
OandaPracticeProvider = OandaProvider
