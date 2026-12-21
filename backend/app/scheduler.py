import logging
import os
import time

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.analysis_runner import run_analysis_cycle
from app.data_sources.forex.biquote import BiquoteProvider
from app.database import get_engine
from app.ingest import ingest_latest
from app.news_runner import run_news_cycle

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("forex_ai.scheduler")
LOCK_NAME = "forex_ai_completed_candle_analysis"


def main() -> None:
    interval = max(15, int(os.getenv("ANALYSIS_INTERVAL_SECONDS", "60")))
    engine = get_engine()
    ingest_enabled = os.getenv("INGEST_ENABLED", "true").strip().lower() not in ("0", "false", "no")
    provider = BiquoteProvider() if ingest_enabled else None
    last_ingest: float | None = None
    logger.info("Starting PostgreSQL-backed analysis scheduler (interval=%ss)", interval)

    with engine.connect() as connection:
        locked = connection.execute(
            text("SELECT pg_try_advisory_lock(hashtext(:lock_name))"), {"lock_name": LOCK_NAME}
        ).scalar_one()
        if not locked:
            logger.error("Another scheduler instance already holds the database lock.")
            raise SystemExit(2)
        connection.commit()  # End SQLAlchemy's implicit transaction; the advisory lock is session-scoped.

        try:
            news_interval = max(60, int(os.getenv("NEWS_POLL_SECONDS", "300")))
            last_news: float | None = None
            while True:
                if last_news is None or time.time() - last_news >= news_interval:
                    try:
                        logger.info("News: %s", run_news_cycle(engine))
                    except Exception:
                        logger.exception("News cycle failed; analysis continues")
                    last_news = time.time()
                if provider is not None:
                    try:
                        # Catch up on the first pass and after the PC slept; otherwise fetch just the newest candles.
                        catch_up = last_ingest is None or time.time() - last_ingest > interval * 5
                        stored, failed = ingest_latest(engine, provider, catch_up=catch_up)
                        last_ingest = time.time()
                        logger.info("Ingest: %s new candles, %s failed fetches", stored, failed)
                    except Exception:
                        logger.exception("Candle ingest failed; analysis continues on stored data")
                
                try:
                    result = run_analysis_cycle(connection)
                    connection.commit()
                    logger.info("Analysis cycle: %s", result)
                except SQLAlchemyError:
                    connection.rollback()
                    logger.exception("Database error during analysis cycle")
                except Exception:
                    connection.rollback()
                    logger.exception("Unexpected error during analysis cycle")
                time.sleep(interval)
        finally:
            if provider is not None:
                provider.close()
            connection.execute(
                text("SELECT pg_advisory_unlock(hashtext(:lock_name))"), {"lock_name": LOCK_NAME}
            )


if __name__ == "__main__":
    main()
