import csv
import io
import json
import math
from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.database import get_db
from app.analysis_runner import read_scheduler_status
from app.indicators import calculate_indicators
from app.security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    get_current_user,
    hash_password,
    require_data_editor,
    require_admin,
    verify_password,
)

app = FastAPI(title="FOREX-AI API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class UserRole(str, Enum):
    admin = "admin"
    researcher = "researcher"
    viewer = "viewer"


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=80, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=12, max_length=256)
    role: UserRole = UserRole.researcher


class UserUpdate(BaseModel):
    role: UserRole
    is_active: bool


class InstructionCreate(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    description: str = Field(default="", max_length=1000)
    indicator: Literal["rsi14", "macd"]
    operator: Literal["below", "above"]
    threshold: float = Field(allow_inf_nan=False)
    priority: int = Field(default=100, ge=0, le=10000)
    enabled: bool = False


class InstructionUpdate(InstructionCreate):
    pass


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "FOREX-AI API", "version": "0.1.0"}


@app.post("/api/auth/login")
def login(
    body: LoginRequest,
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    user = connection.execute(
        text(
            """SELECT user_id, username, password_hash, role, is_active
               FROM users WHERE username = :username"""
        ),
        {"username": body.username},
    ).mappings().one_or_none()

    # Verify a dummy hash for unknown usernames to reduce timing differences.
    stored_hash = user["password_hash"] if user else DUMMY_PASSWORD_HASH
    password_matches = verify_password(body.password, stored_hash)
    if user is None or not user["is_active"] or not password_matches:
        raise HTTPException(status_code=401, detail="Username or password is incorrect.")

    return {
        "access_token": create_access_token(int(user["user_id"])),
        "token_type": "bearer",
        "username": user["username"],
        "role": user["role"],
    }


@app.get("/api/auth/me")
def who_am_i(
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
) -> dict[str, object]:
    return current_user


@app.get("/api/admin/users")
def list_users(
    _: Annotated[dict[str, object], Depends(require_admin)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, list[dict[str, object]]]:
    rows = connection.execute(
        text("SELECT user_id, username, role, is_active, created_at FROM users ORDER BY username")
    ).mappings()
    return {"users": [dict(row) for row in rows]}


@app.post("/api/admin/users", status_code=201)
def create_user(
    body: UserCreate,
    _: Annotated[dict[str, object], Depends(require_admin)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    try:
        result = connection.execute(
            text(
                """INSERT INTO users (username, password_hash, role)
                   VALUES (:username, :password_hash, :role)
                   RETURNING user_id, username, role, is_active, created_at"""
            ),
            {
                "username": body.username,
                "password_hash": hash_password(body.password),
                "role": body.role.value,
            },
        )
        connection.commit()
    except IntegrityError as exc:
        connection.rollback()
        raise HTTPException(status_code=409, detail="That username is already in use.") from exc
    return dict(result.mappings().one())


@app.patch("/api/admin/users/{user_id}")
def update_user(
    user_id: int,
    body: UserUpdate,
    current_admin: Annotated[dict[str, object], Depends(require_admin)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    if int(current_admin["user_id"]) == user_id and (body.role != UserRole.admin or not body.is_active):
        raise HTTPException(status_code=409, detail="You cannot remove your own administrator access.")

    result = connection.execute(
        text(
            """UPDATE users SET role = :role, is_active = :is_active
               WHERE user_id = :user_id
               RETURNING user_id, username, role, is_active, created_at"""
        ),
        {"user_id": user_id, "role": body.role.value, "is_active": body.is_active},
    )
    user = result.mappings().one_or_none()
    if user is None:
        connection.rollback()
        raise HTTPException(status_code=404, detail="User not found.")
    connection.commit()
    return dict(user)


@app.get("/api/instructions")
def list_instructions(
    _: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, list[dict[str, object]]]:
    rows = connection.execute(
        text("""SELECT instruction_id, name, description, configuration, priority, enabled, created_at, updated_at
               FROM ai_instructions ORDER BY priority, instruction_id""")
    ).mappings()
    return {"instructions": [dict(row) for row in rows]}


@app.get("/api/analysis/status")
def analysis_status(
    _: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    return read_scheduler_status(connection)


@app.get("/api/analysis/activity")
def analysis_activity(
    _: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, list[dict[str, object]]]:
    rows = connection.execute(
        text("""SELECT log.log_id, log.instruction_id,
                      COALESCE(instruction.name, 'Removed instruction') AS instruction_name,
                      log.execution_status, log.output, log.executed_at
               FROM instruction_logs AS log
               LEFT JOIN ai_instructions AS instruction ON instruction.instruction_id = log.instruction_id
               WHERE log.output ? 'symbol' AND log.output ? 'candle_time'
               ORDER BY log.executed_at DESC, log.log_id DESC
               LIMIT :limit"""),
        {"limit": limit},
    ).mappings()
    return {"activity": [dict(row) for row in rows]}


@app.get("/api/analysis/patterns")
def analysis_patterns(
    _: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, list[dict[str, object]]]:
    rows = connection.execute(
        text("""SELECT pattern.pattern_id, pair.symbol, pattern.timeframe, pattern.candle_time,
                      pattern.pattern_type, pattern.direction, pattern.confidence, pattern.details
               FROM detected_patterns AS pattern
               JOIN currency_pairs AS pair ON pair.pair_id = pattern.pair_id
               ORDER BY pattern.candle_time DESC, pattern.pattern_id DESC
               LIMIT :limit"""),
        {"limit": limit},
    ).mappings()
    return {"patterns": [dict(row) for row in rows]}


@app.get("/api/analysis/regimes")
def analysis_regimes(
    _: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, list[dict[str, object]]]:
    rows = connection.execute(
        text("""SELECT DISTINCT ON (regime.pair_id, regime.timeframe)
                      regime.regime_id, pair.symbol, regime.timeframe, regime.candle_time,
                      regime.regime_type, regime.confidence, regime.details
               FROM market_regimes AS regime
               JOIN currency_pairs AS pair ON pair.pair_id = regime.pair_id
               ORDER BY regime.pair_id, regime.timeframe, regime.candle_time DESC""")
    ).mappings()
    return {"regimes": [dict(row) for row in rows]}


@app.post("/api/instructions", status_code=201)
def create_instruction(
    body: InstructionCreate,
    _: Annotated[dict[str, object], Depends(require_data_editor)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    if body.indicator == "rsi14" and not 0 <= body.threshold <= 100:
        raise HTTPException(status_code=422, detail="RSI threshold must be between 0 and 100.")
    if body.indicator == "macd" and abs(body.threshold) > 1000:
        raise HTTPException(status_code=422, detail="MACD threshold is outside the allowed range.")
    configuration = {"indicator": body.indicator, "operator": body.operator, "threshold": body.threshold}
    result = connection.execute(
        text("""INSERT INTO ai_instructions (name, description, configuration, priority, enabled)
               VALUES (:name, :description, CAST(:configuration AS jsonb), :priority, :enabled)
               RETURNING instruction_id, name, description, configuration, priority, enabled, created_at, updated_at"""),
        {"name": body.name, "description": body.description, "configuration": json.dumps(configuration),
         "priority": body.priority, "enabled": body.enabled},
    )
    connection.commit()
    return dict(result.mappings().one())


@app.put("/api/instructions/{instruction_id}")
def update_instruction(
    instruction_id: int,
    body: InstructionUpdate,
    _: Annotated[dict[str, object], Depends(require_data_editor)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    if body.indicator == "rsi14" and not 0 <= body.threshold <= 100:
        raise HTTPException(status_code=422, detail="RSI threshold must be between 0 and 100.")
    if body.indicator == "macd" and abs(body.threshold) > 1000:
        raise HTTPException(status_code=422, detail="MACD threshold is outside the allowed range.")
    result = connection.execute(
        text("""UPDATE ai_instructions SET name = :name, description = :description,
               configuration = CAST(:configuration AS jsonb), priority = :priority,
               enabled = :enabled, updated_at = now()
               WHERE instruction_id = :instruction_id
               RETURNING instruction_id, name, description, configuration, priority, enabled, created_at, updated_at"""),
        {"instruction_id": instruction_id, "name": body.name, "description": body.description,
         "configuration": json.dumps({"indicator": body.indicator, "operator": body.operator, "threshold": body.threshold}),
         "priority": body.priority, "enabled": body.enabled},
    )
    row = result.mappings().one_or_none()
    if row is None:
        connection.rollback()
        raise HTTPException(status_code=404, detail="Instruction not found.")
    connection.commit()
    return dict(row)


@app.get("/api/market/pairs")
def market_pairs(
    connection: Annotated[Connection, Depends(get_db)],
    _: Annotated[dict[str, object], Depends(get_current_user)],
    timeframe: Literal["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"] = "H1",
) -> dict[str, object]:
    rows = connection.execute(
        text(
            """
            WITH ranked_candles AS (
                SELECT pair_id, candle_time, close,
                       ROW_NUMBER() OVER (
                           PARTITION BY pair_id ORDER BY candle_time DESC
                       ) AS candle_rank
                FROM market_data
                WHERE is_final = TRUE AND timeframe = :timeframe
            ),
            latest AS (
                SELECT pair_id, candle_time, close
                FROM ranked_candles WHERE candle_rank = 1
            ),
            previous AS (
                SELECT pair_id, close
                FROM ranked_candles WHERE candle_rank = 2
            ),
            recent_series AS (
                SELECT pair_id, json_agg(close::double precision ORDER BY candle_time) AS closes
                FROM (
                    SELECT pair_id, candle_time, close
                    FROM ranked_candles WHERE candle_rank <= 24
                ) recent
                GROUP BY pair_id
            )
            SELECT pair.symbol, pair.base_currency, pair.quote_currency,
                   :timeframe AS timeframe,
                   latest.close::double precision AS latest_close,
                   previous.close::double precision AS previous_close,
                   CASE WHEN previous.close > 0 THEN
                       ROUND(((latest.close - previous.close) / previous.close * 100)::numeric, 4)::double precision
                   ELSE NULL END AS change_percent,
                   latest.candle_time AS last_updated,
                   COALESCE(recent_series.closes, '[]'::json) AS closes
            FROM currency_pairs pair
            LEFT JOIN latest ON latest.pair_id = pair.pair_id
            LEFT JOIN previous ON previous.pair_id = pair.pair_id
            LEFT JOIN recent_series ON recent_series.pair_id = pair.pair_id
            WHERE pair.enabled = TRUE
            ORDER BY pair.symbol
            """
        ),
        {"timeframe": timeframe},
    ).mappings()
    return {"timeframe": timeframe, "pairs": [dict(row) for row in rows]}


@app.get("/api/market/history/{instrument}")
def market_history(
    instrument: str,
    connection: Annotated[Connection, Depends(get_db)],
    _: Annotated[dict[str, object], Depends(get_current_user)],
    timeframe: Literal["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"] = "H1",
    limit: int = Query(default=500, ge=1, le=2000),
) -> dict[str, object]:
    symbol = instrument.replace("_", "/").upper()
    pair = connection.execute(
        text("SELECT pair_id, symbol FROM currency_pairs WHERE symbol = :symbol AND enabled = TRUE"),
        {"symbol": symbol},
    ).mappings().one_or_none()
    if pair is None:
        raise HTTPException(status_code=404, detail="Currency pair not found.")

    rows = connection.execute(
        text(
            """
            SELECT candle.candle_time, candle.open, candle.high, candle.low, candle.close,
                   source.source_name
            FROM market_data AS candle
            JOIN data_sources AS source ON source.source_id = candle.source_id
            WHERE candle.pair_id = :pair_id
              AND candle.timeframe = :timeframe
              AND candle.is_final = TRUE
              AND candle.source_id = (
                  SELECT candidate.source_id
                  FROM market_data AS candidate
                  WHERE candidate.pair_id = :pair_id
                    AND candidate.timeframe = :timeframe
                    AND candidate.is_final = TRUE
                  GROUP BY candidate.source_id
                  ORDER BY MAX(candidate.candle_time) DESC, candidate.source_id DESC
                  LIMIT 1
              )
            ORDER BY candle.candle_time DESC
            LIMIT :limit
            """
        ),
        {"pair_id": pair["pair_id"], "timeframe": timeframe, "limit": limit},
    ).mappings().all()
    candles = [
        {
            "time": int(row["candle_time"].timestamp()),
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
        }
        for row in reversed(rows)
    ]
    return {
        "symbol": pair["symbol"],
        "timeframe": timeframe,
        "source": rows[0]["source_name"] if rows else None,
        "candles": candles,
    }


@app.get("/api/market/indicators/{instrument}")
def market_indicators(
    instrument: str,
    connection: Annotated[Connection, Depends(get_db)],
    _: Annotated[dict[str, object], Depends(get_current_user)],
    timeframe: Literal["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"] = "H1",
    limit: int = Query(default=1000, ge=1, le=2000),
) -> dict[str, object]:
    symbol = instrument.replace("_", "/").upper()
    pair = connection.execute(
        text("SELECT pair_id, symbol FROM currency_pairs WHERE symbol = :symbol AND enabled = TRUE"),
        {"symbol": symbol},
    ).mappings().one_or_none()
    if pair is None:
        raise HTTPException(status_code=404, detail="Currency pair not found.")

    rows = connection.execute(
        text(
            """
            SELECT candle.candle_time, candle.open, candle.high, candle.low, candle.close,
                   source.source_name
            FROM market_data AS candle
            JOIN data_sources AS source ON source.source_id = candle.source_id
            WHERE candle.pair_id = :pair_id
              AND candle.timeframe = :timeframe
              AND candle.is_final = TRUE
              AND candle.source_id = (
                  SELECT candidate.source_id FROM market_data AS candidate
                  WHERE candidate.pair_id = :pair_id AND candidate.timeframe = :timeframe
                    AND candidate.is_final = TRUE
                  GROUP BY candidate.source_id
                  ORDER BY MAX(candidate.candle_time) DESC, candidate.source_id DESC LIMIT 1
              )
            ORDER BY candle.candle_time DESC LIMIT :limit
            """
        ),
        {"pair_id": pair["pair_id"], "timeframe": timeframe, "limit": limit},
    ).mappings().all()
    candles = [
        {"time": int(row["candle_time"].timestamp()), "open": float(row["open"]),
         "high": float(row["high"]), "low": float(row["low"]), "close": float(row["close"])}
        for row in reversed(rows)
    ]
    calculated = calculate_indicators(candles)
    return {
        "symbol": pair["symbol"], "timeframe": timeframe,
        "source": rows[0]["source_name"] if rows else None,
        "candle_count": len(candles), **calculated,
    }


@app.post("/api/market/import/csv")
async def import_market_csv(
    request: Request,
    connection: Annotated[Connection, Depends(get_db)],
    _: Annotated[dict[str, object], Depends(require_data_editor)],
) -> dict[str, int | str]:
    payload = await request.body()
    if len(payload) > 5_000_000:
        raise HTTPException(status_code=413, detail="CSV file must be 5 MB or smaller.")

    try:
        reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig")))
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="CSV must be saved as UTF-8.") from exc

    required = {"symbol", "timestamp", "timeframe", "open", "high", "low", "close", "is_final"}
    headers = {header.strip().lower() for header in (reader.fieldnames or []) if header}
    if not required.issubset(headers):
        missing = ", ".join(sorted(required - headers))
        raise HTTPException(status_code=422, detail=f"CSV is missing required columns: {missing}")
    if reader.fieldnames is None:
        raise HTTPException(status_code=422, detail="CSV must include a header row.")

    pair_rows = connection.execute(text("SELECT pair_id, symbol FROM currency_pairs WHERE enabled = TRUE")).mappings()
    pair_ids = {row["symbol"].upper(): row["pair_id"] for row in pair_rows}
    source_id = connection.execute(
        text("SELECT source_id FROM data_sources WHERE source_name = 'manual_csv' AND enabled = TRUE")
    ).scalar_one_or_none()
    if source_id is None:
        raise HTTPException(status_code=409, detail="The manual_csv data source is missing. Re-apply the database schema.")

    allowed_timeframes = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"}
    bool_values = {"true": True, "1": True, "yes": True, "false": False, "0": False, "no": False}
    records: list[dict[str, object]] = []
    errors: list[str] = []
    for line_number, raw_row in enumerate(reader, start=2):
        if not raw_row or not any(value and value.strip() for value in raw_row.values()):
            continue
        row = {(key or "").strip().lower(): (value or "").strip() for key, value in raw_row.items()}
        try:
            symbol = row["symbol"].upper()
            if symbol not in pair_ids:
                raise ValueError(f"currency pair {symbol!r} is not enabled in the database")
            timeframe = row["timeframe"].upper()
            if timeframe not in allowed_timeframes:
                raise ValueError(f"unsupported timeframe {timeframe!r}")
            candle_time = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
            if candle_time.tzinfo is None or candle_time.utcoffset() is None:
                raise ValueError("timestamp must include a timezone, for example Z")
            candle_time = candle_time.astimezone(timezone.utc)
            prices = {name: float(row[name]) for name in ("open", "high", "low", "close")}
            if not all(math.isfinite(value) and value > 0 for value in prices.values()):
                raise ValueError("prices must be finite positive numbers")
            if prices["high"] < max(prices["open"], prices["close"]) or prices["low"] > min(prices["open"], prices["close"]) or prices["high"] < prices["low"]:
                raise ValueError("high/low values do not contain the open and close")
            final_text = row["is_final"].lower()
            if final_text not in bool_values:
                raise ValueError("is_final must be true or false")
            records.append({
                "pair_id": pair_ids[symbol], "source_id": source_id,
                "candle_time": candle_time, "timeframe": timeframe,
                **prices, "is_final": bool_values[final_text],
            })
        except (KeyError, ValueError, OverflowError) as exc:
            errors.append(f"Row {line_number}: {exc}")
            if len(errors) >= 10:
                break

    if errors:
        raise HTTPException(status_code=422, detail="; ".join(errors))
    if not records:
        raise HTTPException(status_code=422, detail="CSV has no candle rows to import.")

    result = connection.execute(
        text(
            """INSERT INTO market_data
               (pair_id, source_id, candle_time, timeframe, open, high, low, close, is_final)
               VALUES (:pair_id, :source_id, :candle_time, :timeframe, :open, :high, :low, :close, :is_final)
               ON CONFLICT (pair_id, source_id, timeframe, candle_time) DO NOTHING"""
        ),
        records,
    )
    connection.commit()
    inserted = result.rowcount if result.rowcount is not None else 0
    return {"status": "ok", "inserted": inserted, "skipped_duplicates": len(records) - inserted}


@app.get("/api/health/database")
def database_health(connection: Annotated[Connection, Depends(get_db)]) -> dict[str, str]:
    connection.execute(text("SELECT 1"))
    return {"status": "ok", "database": "connected"}
