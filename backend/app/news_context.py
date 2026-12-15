"""What the news says about a pair right now, and whether a big event is about to land. Used by paper_ai.

Only articles published and events known at the decision time are used, so nothing from the future leaks in.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any, Sequence

from sqlalchemy import Connection, text

LOOKBACK_HOURS = 24
SHRINK = 2.0  # adds to the weight total, so one lone article gives a small bias instead of a full one
TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
IMPORTANCE_LEVELS = {"low": ("low", "medium", "high"), "medium": ("medium", "high"), "high": ("high",)}
EMPTY = {"news_bias": None, "news_items": 0, "news_blackout": False, "news_event": None}


def currency_bias(rows: Sequence[tuple[datetime, float]], now: datetime, half_life_hours: float) -> float | None:
    """Recency-weighted average sentiment, pulled toward 0 when there are few articles."""
    weighted = total = 0.0
    for published, sentiment in rows:
        age = max(0.0, (now - published).total_seconds() / 3600)
        weight = 0.5 ** (age / half_life_hours)
        weighted += float(sentiment) * weight
        total += weight
    return weighted / (total + SHRINK) if rows else None


def pair_bias(base: float | None, quote: float | None) -> float | None:
    """Good news for the base currency and bad news for the quote currency both push the pair up."""
    if base is None and quote is None:
        return None
    return max(-1.0, min(1.0, (base or 0.0) - (quote or 0.0)))


def news_features(connection: Connection, symbol: str, candle_time: datetime, timeframe: str) -> dict[str, Any]:
    """Never raises: if the news tables are missing or a query fails, the AI simply runs without news."""
    base, _, quote = symbol.upper().partition("/")
    now = candle_time + timedelta(minutes=TF_MINUTES[timeframe])  # the moment the candle completed
    half_life = float(os.getenv("NEWS_HALF_LIFE_HOURS", "6"))
    before = timedelta(minutes=float(os.getenv("NEWS_BLACKOUT_BEFORE_MINUTES", "30")))
    after = timedelta(minutes=float(os.getenv("NEWS_BLACKOUT_AFTER_MINUTES", "30")))
    levels = list(IMPORTANCE_LEVELS.get(os.getenv("NEWS_BLACKOUT_IMPORTANCE", "high").strip().lower(), ("high",)))
    try:
        with connection.begin_nested():  # a failed query must not poison the surrounding transaction
            rows = connection.execute(text(
                """SELECT n.published_at, a.currency, a.sentiment FROM news_analysis a
                   JOIN economic_news n ON n.news_id = a.news_id
                   WHERE a.currency = ANY(:currencies) AND n.published_at <= :now AND n.published_at > :since"""),
                {"currencies": [base, quote], "now": now, "since": now - timedelta(hours=LOOKBACK_HOURS)}).all()
            event = connection.execute(text(
                """SELECT event_type, currency FROM economic_events
                   WHERE currency = ANY(:currencies) AND importance = ANY(:levels)
                     AND scheduled_at BETWEEN :start AND :end ORDER BY scheduled_at LIMIT 1"""),
                {"currencies": [base, quote], "levels": levels, "start": now - after, "end": now + before}
            ).first()
    except Exception:
        return dict(EMPTY)
    by_currency: dict[str, list[tuple[datetime, float]]] = {base: [], quote: []}
    for published, currency, sentiment in rows:
        by_currency[currency].append((published, float(sentiment)))
    bias = pair_bias(currency_bias(by_currency[base], now, half_life), currency_bias(by_currency[quote], now, half_life))
    return {"news_bias": None if bias is None else round(bias, 4), "news_items": len(rows),
            "news_blackout": event is not None, "news_event": None if event is None else f"{event[1]} {event[0]}"}
