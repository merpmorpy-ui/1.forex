"""Fetch news, score it, refresh the event calendar. Called by the scheduler; also usable by hand:

    python -m app.news_runner run
    python -m app.news_runner add-event --currency EUR --name "ECB rate decision" --at "2027-01-28 14:15" --tz Europe/Berlin --importance high
    python -m app.news_runner list-events
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.data_sources.macro.fred_calendar import FredCalendarProvider
from app.data_sources.news.finnhub_news import FinnhubNewsProvider
from app.news_sentiment import score_headline
from app.data_sources.news.finnhub_news import FinnhubApiError, FinnhubNewsProvider
logger = logging.getLogger("forex_ai.news")
EVENTS_REFRESH_HOURS = 12


def _source_id(connection: Connection, name: str, source_type: str) -> int:
    connection.execute(text("INSERT INTO data_sources (source_name, source_type) VALUES (:n, :t) "
                            "ON CONFLICT (source_name) DO NOTHING"), {"n": name, "t": source_type})
    return int(connection.execute(text("SELECT source_id FROM data_sources WHERE source_name = :n"), {"n": name}).scalar_one())


NEWS_CATEGORIES = ("forex", "general")  # general = central banks, politics, oil, equities: they move every pair

def fetch_and_store_news(connection: Connection, provider: FinnhubNewsProvider) -> int:
    source_id = _source_id(connection, "finnhub_news", "news_api")
    stored = 0
    for category in NEWS_CATEGORIES:
        try:
            # min_id stays 0: Finnhub ids are shared across categories, so a "newest id" taken from one
            # category would hide unseen articles in the other. ON CONFLICT already skips duplicates.
            items = provider.fetch_market_news(category, 0)
        except FinnhubApiError:
            continue  # one category failing must not stop the other
        for item in items:
            stored += connection.execute(text(
                """INSERT INTO economic_news (source_id, external_id, category, headline, summary, url, published_at)
                   VALUES (:s, :id, :cat, :headline, :summary, :url, :at) ON CONFLICT (source_id, external_id) DO NOTHING"""),
                {"s": source_id, "id": item.external_id, "cat": item.category, "headline": item.headline,
                 "summary": item.summary, "url": item.url, "at": item.published_at}).rowcount
    return stored


def score_unscored_news(connection: Connection, limit: int = 200) -> int:
    rows = connection.execute(text(
        "SELECT news_id, headline FROM economic_news WHERE scored_at IS NULL ORDER BY published_at DESC LIMIT :l"),
        {"l": limit}).all()
    for news_id, headline in rows:
        scores, scorer = score_headline(headline)  # headline only: summaries are longer and mention more currencies
        for currency, sentiment in scores.items():
            connection.execute(text(
                """INSERT INTO news_analysis (news_id, currency, sentiment, scorer) VALUES (:n, :c, :s, :scorer)
                   ON CONFLICT (news_id, currency, scorer) DO NOTHING"""),
                {"n": news_id, "c": currency, "s": sentiment, "scorer": scorer})
        connection.execute(text("UPDATE economic_news SET scored_at = now() WHERE news_id = :n"), {"n": news_id})
    return len(rows)


def upsert_events(connection: Connection, events: list[dict[str, Any]]) -> int:
    for event in events:
        connection.execute(text(
            """INSERT INTO economic_events (currency, event_type, scheduled_at, importance, source, external_key)
               VALUES (:currency, :event_type, :scheduled_at, :importance, :source, :external_key)
               ON CONFLICT (source, external_key) DO UPDATE
               SET scheduled_at = EXCLUDED.scheduled_at, importance = EXCLUDED.importance"""), event)
    return len(events)


def _events_due(connection: Connection, now: datetime) -> bool:
    row = connection.execute(text("SELECT setting_value FROM system_settings WHERE setting_name = 'fred_events_refreshed_at'")).scalar()
    try:
        if isinstance(row, (str, bytes)):  # some drivers hand jsonb back as text
            row = json.loads(row)
        stamp = row.get("at") if isinstance(row, dict) else row
        return not stamp or now - datetime.fromisoformat(str(stamp)) > timedelta(hours=EVENTS_REFRESH_HOURS)
    except (ValueError, TypeError, AttributeError):
        return True  # an unreadable timestamp means refresh now and overwrite it


def run_news_cycle(engine: Any, now: datetime | None = None) -> dict[str, Any]:
    """One pass. Each part runs on its own so a failing provider never stops the others or the analysis."""
    now = now or datetime.now(timezone.utc)
    result: dict[str, Any] = {"news_stored": 0, "news_scored": 0, "events": 0}
    finnhub_key, fred_key = os.getenv("FINNHUB_API_KEY", "").strip(), os.getenv("FRED_API_KEY", "").strip()
    if finnhub_key:
        provider = FinnhubNewsProvider(finnhub_key)
        try:
            with engine.begin() as connection:
                result["news_stored"] = fetch_and_store_news(connection, provider)
        except Exception as exc:
            logger.warning("News fetch failed: %s", exc.__class__.__name__ if not isinstance(exc, RuntimeError) else exc)
        finally:
            provider.close()
    try:
        with engine.begin() as connection:
            result["news_scored"] = score_unscored_news(connection)
    except Exception:
        logger.exception("News scoring failed")
    if fred_key:
        try:
            with engine.begin() as connection:
                due = _events_due(connection, now)
            if due:
                provider = FredCalendarProvider(fred_key)
                try:
                    events = provider.fetch_upcoming(now.date())
                finally:
                    provider.close()
                with engine.begin() as connection:
                    result["events"] = upsert_events(connection, events)
                    connection.execute(text(
                        """INSERT INTO system_settings (setting_name, setting_value)
                           VALUES ('fred_events_refreshed_at', CAST(:v AS jsonb))
                           ON CONFLICT (setting_name) DO UPDATE SET setting_value = EXCLUDED.setting_value, updated_at = now()"""),
                        {"v": '{"at": "' + now.isoformat() + '"}'})
        except Exception as exc:
            logger.warning("Event calendar refresh failed: %s", exc if isinstance(exc, RuntimeError) else exc.__class__.__name__)
    return result


def main() -> None:
    from app.database import get_engine

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run")
    sub.add_parser("list-events")
    add = sub.add_parser("add-event")
    add.add_argument("--currency", required=True)
    add.add_argument("--name", required=True)
    add.add_argument("--at", required=True, help='local time of the event, e.g. "2027-01-27 14:00"')
    add.add_argument("--tz", default="UTC", help="time zone of --at, e.g. America/New_York")
    add.add_argument("--importance", choices=["low", "medium", "high"], default="high")
    args = parser.parse_args()
    engine = get_engine()
    if args.command == "run":
        print(run_news_cycle(engine))
    elif args.command == "add-event":
        when = datetime.fromisoformat(args.at).replace(tzinfo=ZoneInfo(args.tz)).astimezone(timezone.utc)
        with engine.begin() as connection:
            upsert_events(connection, [{"currency": args.currency.upper(), "event_type": args.name, "scheduled_at": when,
                                        "importance": args.importance, "source": "manual",
                                        "external_key": f"manual:{args.currency.upper()}:{args.name}:{when.isoformat()}"}])
        print(f"Added {args.name} at {when.isoformat()}")
    else:
        with engine.connect() as connection:
            for row in connection.execute(text("SELECT scheduled_at, currency, importance, event_type, source FROM economic_events "
                                               "WHERE scheduled_at >= now() ORDER BY scheduled_at LIMIT 40")):
                print(*row)


if __name__ == "__main__":
    main()
