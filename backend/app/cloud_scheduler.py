"""Runs the collector and analysis inside the API process, for hosting on one free always-on web service.

The local scheduler (python -m app.scheduler) polls every minute and keeps a database connection open.
That would keep a free serverless database awake all month and use up its free compute allowance.
This version wakes every CLOUD_CYCLE_SECONDS (default 900), does all its database work in one short burst,
and then leaves the database alone so it can go to sleep.

Turn it on with RUN_SCHEDULER=1. Run only ONE copy: this, or the local scheduler, not both.
"""
from __future__ import annotations

import logging
import os
import threading
import time

from app.analysis_runner import run_analysis_cycle
from app.data_sources.forex.biquote import BiquoteProvider
from app.database import get_engine
from app.ingest import ingest_latest
from app.news_runner import run_news_cycle

logger = logging.getLogger("forex_ai.cloud_scheduler")


def run_cycle(engine, provider) -> None:
    """One pass: new candles, news, then analysis and the paper AI. A failure in one step never blocks the next."""
    if provider is not None:
        try:
            # catch_up fetches exactly the candles missed since the newest stored one, however long the gap was.
            stored, failed = ingest_latest(engine, provider, catch_up=True)
            logger.info("Ingest: %s new candles, %s failed fetches", stored, failed)
        except Exception:
            logger.exception("Candle ingest failed; analysis continues on stored data")
    try:
        logger.info("News: %s", run_news_cycle(engine))
    except Exception:
        logger.exception("News cycle failed; analysis continues")
    try:
        with engine.connect() as connection:
            try:
                result = run_analysis_cycle(connection)
                connection.commit()
                logger.info("Analysis cycle: %s", result)
            except Exception:
                connection.rollback()
                raise
    except Exception:
        logger.exception("Analysis cycle failed")


def run_loop(stop: threading.Event) -> None:
    interval = max(300, int(os.getenv("CLOUD_CYCLE_SECONDS", "900")))
    first_delay = max(0, int(os.getenv("CLOUD_FIRST_DELAY_SECONDS", "20")))
    ingest_enabled = os.getenv("INGEST_ENABLED", "true").strip().lower() not in ("0", "false", "no")
    logger.info("Cloud scheduler starting (cycle every %ss, first run in %ss)", interval, first_delay)
    if stop.wait(first_delay):  # let the web server finish starting first
        return
    provider = BiquoteProvider() if ingest_enabled else None
    try:
        while not stop.is_set():
            started = time.time()
            try:
                run_cycle(get_engine(), provider)
            except Exception:  # for example the database settings are missing; try again next cycle
                logger.exception("Cloud scheduler cycle failed")
            stop.wait(max(5.0, interval - (time.time() - started)))
    finally:
        if provider is not None:
            provider.close()
        logger.info("Cloud scheduler stopped")
