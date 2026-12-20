import os
from functools import lru_cache
from pathlib import Path
from typing import Iterator
import logging

from dotenv import load_dotenv
from fastapi import HTTPException
from sqlalchemy import Connection, URL, create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import Engine

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
logger = logging.getLogger("forex_ai.db")

@lru_cache(maxsize=8)
def _engine_for(
    username: str,
    password: str,
    host: str,
    port: int,
    database: str,
    sslmode: str = "",
) -> Engine:
    url = URL.create(
        "postgresql+psycopg",
        username=username,
        password=password,
        host=host,
        port=port,
        database=database,
        query={"sslmode": sslmode} if sslmode else {},
    )
    # pre_ping replaces connections a serverless database closed while it slept. The long connect
    # timeout covers the moment the database is waking up.
    return create_engine(url, pool_pre_ping=True, pool_recycle=240, connect_args={"connect_timeout": 30})


def get_engine() -> Engine:
    required = ("DB_USER", "DB_PASSWORD", "DB_NAME")
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise HTTPException(
            status_code=503,
            detail="Database is not configured. Copy backend/.env.example to backend/.env and fill in its local settings.",
        )

    try:
        port = int(os.getenv("DB_PORT", "5432"))
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="DB_PORT must be a number.") from exc

    return _engine_for(
        username=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=port,
        database=os.environ["DB_NAME"],
        sslmode=os.getenv("DB_SSLMODE", "").strip(),
    )


def get_db() -> Iterator[Connection]:
    try:
        with get_engine().connect() as connection:
            yield connection
    except SQLAlchemyError as exc:
        cause = str(getattr(exc, "orig", exc)).strip().splitlines()
        logger.error("Database error: %s", cause[0][:300] if cause else exc.__class__.__name__)
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL is unavailable. Check backend/.env, the database service, and that the schema has been applied.",
        ) from exc
