"""Upcoming US data release dates from FRED. FRED gives dates only, not times and not currencies other than USD.

The release times below are the usual ones (US Eastern) and are only used to place the blackout window; if a
release is ever at a different time, add or correct it in the economic_events table by hand.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

FRED_BASE_URL = "https://api.stlouisfed.org/fred"
EASTERN = ZoneInfo("America/New_York")
# release_id: (event name, importance, usual release time in US Eastern)
# 10, 46 and 50 are confirmed in FRED's own documentation; the others come from a third-party list of FRED
# release ids. FOMC (release 101) is left out on purpose: FRED returns a phantom row for every day of it.
RELEASES: dict[int, tuple[str, str, time]] = {
    10: ("US CPI", "high", time(8, 30)),
    50: ("US Employment Situation (nonfarm payrolls)", "high", time(8, 30)),
    53: ("US GDP", "high", time(8, 30)),
    9: ("US retail sales", "high", time(8, 30)),
    46: ("US PPI", "medium", time(8, 30)),
    54: ("US personal income and outlays (PCE)", "medium", time(8, 30)),
    180: ("US jobless claims", "medium", time(8, 30)),
    192: ("US JOLTS job openings", "medium", time(10, 0)),
    13: ("US industrial production", "medium", time(9, 15)),
}


class FredApiError(RuntimeError):
    """A safe error: it never contains the request URL, which carries the API key."""


def parse_release_dates(payload: Any, release_id: int, today: date, days_ahead: int) -> list[dict[str, Any]]:
    name, importance, at = RELEASES[release_id]
    if not isinstance(payload, dict) or not isinstance(payload.get("release_dates"), list):
        raise FredApiError("FRED returned an unexpected release-date response.")
    last_day = today + timedelta(days=days_ahead)
    events = []
    for row in payload["release_dates"]:
        try:
            day = date.fromisoformat(str(row["date"]))
        except (KeyError, TypeError, ValueError):
            continue
        if not today <= day <= last_day:
            continue
        scheduled = datetime.combine(day, at, tzinfo=EASTERN).astimezone(timezone.utc)
        events.append({"currency": "USD", "event_type": name, "scheduled_at": scheduled,
                       "importance": importance, "source": "fred", "external_key": f"fred:{release_id}:{day}"})
    return events


class FredCalendarProvider:
    def __init__(self, api_key: str) -> None:
        self._api_key = api_key
        self._client = httpx.Client(base_url=FRED_BASE_URL, timeout=httpx.Timeout(20.0, connect=10.0))

    def close(self) -> None:
        self._client.close()

    def fetch_upcoming(self, today: date, days_ahead: int = 45) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for release_id in RELEASES:
            try:
                response = self._client.get("/release/dates", params={
                    "release_id": release_id, "api_key": self._api_key, "file_type": "json",
                    "include_release_dates_with_no_data": "true", "sort_order": "desc", "limit": 15})
                response.raise_for_status()
                payload = response.json()
            except httpx.HTTPStatusError as exc:
                raise FredApiError(f"FRED returned HTTP {exc.response.status_code}.") from exc
            except httpx.RequestError as exc:
                raise FredApiError("Could not reach FRED.") from exc
            except ValueError as exc:
                raise FredApiError("FRED returned an unreadable response.") from exc
            events += parse_release_dates(payload, release_id, today, days_ahead)
        return events
