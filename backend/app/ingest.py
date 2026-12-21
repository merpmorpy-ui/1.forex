"""Pull the newest completed candles from biquote into market_data.

Same source, table and duplicate rule as `python -m app.import_biquote`, but callable from the scheduler.
Covers every timeframe the dashboard offers, backfills history on first run, and polls each timeframe
only as often as it can produce a new candle.
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.analysis_runner import _timeframes as analysis_timeframes
from app.data_sources.forex.biquote import BIQUOTE_INTERVALS, BiquoteApiError, BiquoteProvider

logger = logging.getLogger("forex_ai.ingest")
SOURCE_NAME = "biquote_public"
TIMEFRAME_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440, "W1": 10080, "MN1": 43200}
DASHBOARD_TIMEFRAMES = "M1,M5,M15,M30,H1,H4,D1"  # the options in the dashboard's timeframe selector
_warned: set[str] = set()
_last_fetch: dict[tuple[str, str], float] = {}


def ingest_timeframes() -> list[str]:
    """INGEST_TIMEFRAMES (default: the dashboard's timeframes) plus everything in ANALYSIS_TIMEFRAMES."""
    configured = [v.strip().upper() for v in os.getenv("INGEST_TIMEFRAMES", DASHBOARD_TIMEFRAMES).split(",") if v.strip()]
    wanted = list(dict.fromkeys([*configured, *analysis_timeframes()]))
    usable = [t for t in wanted if t in BIQUOTE_INTERVALS and t in TIMEFRAME_MINUTES]
    for timeframe in wanted:
        if timeframe not in usable and timeframe not in _warned:
            _warned.add(timeframe)
            logger.warning("biquote does not provide %s candles; it will not be ingested.", timeframe)
    return usable


def _poll_seconds(timeframe: str) -> float:
    """How often to ask for a timeframe: as often as it can change, but at most every 5 minutes."""
    return min(TIMEFRAME_MINUTES[timeframe], 5) * 60.0


def ingest_latest(engine: Engine, provider: BiquoteProvider, catch_up: bool = False) -> tuple[int, int]:
    """One pass over every enabled pair and timeframe that is due. Returns (new rows stored, failed fetches).

    A pair/timeframe that has not been fetched yet in this process, or has not been fetched for a long time
    (first start, PC asleep, repeated errors), fetches enough candles to cover the gap since the newest stored
    one, up to biquote's limit of 1000. Otherwise it fetches the latest 2.
    """
    initial = min(1000, max(2, int(os.getenv("INGEST_INITIAL_COUNT", "500"))))
    with engine.begin() as connection:
        connection.execute(
            text("""INSERT INTO data_sources (source_name, source_type) VALUES (:name, 'forex_api')
                   ON CONFLICT (source_name) DO NOTHING"""), {"name": SOURCE_NAME})
        source_id = connection.execute(
            text("SELECT source_id FROM data_sources WHERE source_name = :name"), {"name": SOURCE_NAME}).scalar_one()
        pairs = connection.execute(
            text("SELECT pair_id, symbol FROM currency_pairs WHERE enabled = TRUE ORDER BY symbol")).mappings().all()

    stored = failures = 0
    for timeframe in ingest_timeframes():
        poll = _poll_seconds(timeframe)
        for pair in pairs:
            key = (pair["symbol"], timeframe)
            now = time.time()
            last = _last_fetch.get(key)
            if last is not None and now - last < poll * 0.8:
                continue  # not due yet; a new candle cannot have closed
            count = 2
            if catch_up or last is None or now - last > poll * 5:
                with engine.connect() as connection:
                    newest = connection.execute(
                        text("""SELECT MAX(candle_time) FROM market_data
                               WHERE pair_id = :pair_id AND source_id = :source_id AND timeframe = :timeframe"""),
                        {"pair_id": pair["pair_id"], "source_id": source_id, "timeframe": timeframe}).scalar()
                if newest is None:
                    count = initial
                else:
                    missed = (datetime.now(timezone.utc) - newest).total_seconds() / 60 / TIMEFRAME_MINUTES[timeframe]
                    count = min(1000, max(2, int(missed) + 2))
            try:
                candles = provider.fetch_candles(pair["symbol"], timeframe, count)
            except BiquoteApiError as exc:
                logger.warning("%s %s: %s", pair["symbol"], timeframe, exc)
                failures += 1
                continue
            _last_fetch[key] = now
            records = [
                {"pair_id": pair["pair_id"], "source_id": source_id, "candle_time": c.timestamp,
                 "timeframe": c.timeframe, "open": c.open, "high": c.high, "low": c.low,
                 "close": c.close, "is_final": c.is_final}
                for c in candles
            ]
            if records:
                with engine.begin() as connection:
                    result = connection.execute(
                        text("""INSERT INTO market_data
                               (pair_id, source_id, candle_time, timeframe, open, high, low, close, is_final)
                               VALUES (:pair_id, :source_id, :candle_time, :timeframe, :open, :high, :low, :close, :is_final)
                               ON CONFLICT (pair_id, source_id, timeframe, candle_time) DO NOTHING"""), records)
                stored += result.rowcount or 0
            time.sleep(0.2)  # be polite to the public API
    return stored, failures

def backfill_pair(connection, provider: BiquoteProvider, symbol: str) -> int:
    """Load history for one pair on every ingest timeframe right now (used when a pair becomes watched)."""
    initial = min(1000, max(2, int(os.getenv("INGEST_INITIAL_COUNT", "500"))))
    connection.execute(
        text("""INSERT INTO data_sources (source_name, source_type) VALUES (:name, 'forex_api')
               ON CONFLICT (source_name) DO NOTHING"""), {"name": SOURCE_NAME})
    source_id = connection.execute(
        text("SELECT source_id FROM data_sources WHERE source_name = :name"), {"name": SOURCE_NAME}).scalar_one()
    pair_id = connection.execute(
        text("SELECT pair_id FROM currency_pairs WHERE symbol = :symbol"), {"symbol": symbol}).scalar_one()
    stored = 0
    for timeframe in ingest_timeframes():
        try:
            candles = provider.fetch_candles(symbol, timeframe, initial)
        except BiquoteApiError as exc:
            logger.warning("%s %s backfill: %s", symbol, timeframe, exc)
            continue
        records = [{"pair_id": pair_id, "source_id": source_id, "candle_time": c.timestamp,
                    "timeframe": c.timeframe, "open": c.open, "high": c.high, "low": c.low,
                    "close": c.close, "is_final": c.is_final} for c in candles]
        if records:
            result = connection.execute(
                text("""INSERT INTO market_data
                       (pair_id, source_id, candle_time, timeframe, open, high, low, close, is_final)
                       VALUES (:pair_id, :source_id, :candle_time, :timeframe, :open, :high, :low, :close, :is_final)
                       ON CONFLICT (pair_id, source_id, timeframe, candle_time) DO NOTHING"""), records)
            stored += result.rowcount or 0
        time.sleep(0.2)
    return stored