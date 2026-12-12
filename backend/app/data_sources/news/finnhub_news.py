"""Market news from Finnhub (free tier: 60 calls/minute; the market-news endpoint takes a category such as forex).

News text is untrusted data. It is cleaned and length-limited here, stored as plain text, and only ever scored.
It is never used as an instruction and never executed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx

FINNHUB_BASE_URL = "https://finnhub.io/api/v1"
MAX_HEADLINE, MAX_SUMMARY = 300, 1000
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class FinnhubApiError(RuntimeError):
    """A safe error: it never contains the request URL or the API key."""


@dataclass(frozen=True)
class NewsItem:
    external_id: str
    headline: str
    summary: str
    url: str
    published_at: datetime
    category: str


def _clean(value: Any, limit: int) -> str:
    return _CONTROL.sub(" ", str(value or "")).strip()[:limit]


def parse_market_news(payload: Any) -> list[NewsItem]:
    if not isinstance(payload, list):
        raise FinnhubApiError("Finnhub returned an unexpected news response.")
    items: list[NewsItem] = []
    for row in payload:
        if not isinstance(row, dict):
            continue
        try:
            identifier = str(int(row["id"]))
            published = datetime.fromtimestamp(int(row["datetime"]), tz=timezone.utc)
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
        headline = _clean(row.get("headline"), MAX_HEADLINE)
        if not headline:
            continue
        url = str(row.get("url") or "")[:500]
        items.append(NewsItem(identifier, headline, _clean(row.get("summary"), MAX_SUMMARY),
                              url if url.startswith(("http://", "https://")) else "", published,
                              _clean(row.get("category"), 32)))
    return items


class FinnhubNewsProvider:
    def __init__(self, api_key: str) -> None:
        # The key travels in a header, not in the URL, so it cannot leak through logged URLs or error messages.
        self._client = httpx.Client(base_url=FINNHUB_BASE_URL, timeout=httpx.Timeout(20.0, connect=10.0),
                                    headers={"Accept": "application/json", "X-Finnhub-Token": api_key})

    def close(self) -> None:
        self._client.close()

    def fetch_market_news(self, category: str = "forex", min_id: int = 0) -> list[NewsItem]:
        try:
            response = self._client.get("/news", params={"category": category, "minId": min_id})
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 429:
                raise FinnhubApiError("Finnhub rate-limited the request; wait before retrying.") from exc
            if status in (401, 403):
                raise FinnhubApiError("Finnhub rejected the API key or the endpoint is not in the free plan.") from exc
            raise FinnhubApiError(f"Finnhub returned HTTP {status}.") from exc
        except httpx.RequestError as exc:
            raise FinnhubApiError("Could not reach Finnhub.") from exc
        except ValueError as exc:
            raise FinnhubApiError("Finnhub returned an unreadable response.") from exc
        return parse_market_news(payload)
