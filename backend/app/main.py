import csv
import io
import json
import math
import os
import threading
from contextlib import asynccontextmanager
from app.ingest import backfill_pair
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
from .web_security import normalize_username, password_problems
from app.currency import is_cross, quote_usd_rate, usd_factor
from app.auth_routes import admin_router, router as auth_router
from app.chat import router as chat_router
from app.web_security import api_docs_settings, install as install_web_security
from app.paper_ai import STRATEGY_VERSION, _config as paper_ai_config
from app.news_context import news_features
from app.paper_ai import WEIGHTS, _load_features, decide, score_setup
from app.paper_ai_learning import ALL_KEY, MIN_SAMPLES, load_stats, multipliers_from_stats
from app.volume_profile import profile_features
from app.data_sources.forex.biquote import BiquoteApiError, BiquoteProvider
from app.pair_catalog import BY_SYMBOL, CATALOG, split as split_symbol
from app.paper_funds import account_cash, add_deposit
from datetime import datetime, timedelta, timezone


@asynccontextmanager
async def lifespan(_: FastAPI):
    # RUN_SCHEDULER=1 runs the collector and analysis inside this process (for one free always-on web service).
    # Leave it unset on your own computer and keep using python -m app.scheduler.
    stop = threading.Event()
    worker = None
    if os.getenv("RUN_SCHEDULER", "").strip().lower() in ("1", "true", "yes"):
        from app.cloud_scheduler import run_loop

        worker = threading.Thread(target=run_loop, args=(stop,), name="forex-ai-scheduler", daemon=True)
        worker.start()
    yield
    stop.set()


app = FastAPI(title="FOREX-AI API", version="0.1.0", lifespan=lifespan, **api_docs_settings())

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if origin.strip()],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


install_web_security(app)
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(chat_router)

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


class PaperAiUpdate(BaseModel):
    enabled: bool | None = None
    timeframes: list[Literal["M15", "M30", "H1", "H4", "D1"]] | None = Field(default=None, max_length=5)
    min_score: float | None = Field(default=None, ge=0.5, le=3.0, allow_inf_nan=False)
    pairs: list[str] | None = Field(default=None, max_length=12)


class EventCreate(BaseModel):
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    name: str = Field(min_length=3, max_length=120)
    scheduled_at: datetime
    importance: Literal["low", "medium", "high"] = "high"

class PairToggle(BaseModel):
    enabled: bool


class DepositRequest(BaseModel):
    amount: float = Field(gt=0, le=1_000_000, allow_inf_nan=False)


class AutoTopupRequest(BaseModel):
    enabled: bool
    below: float = Field(gt=0, le=1_000_000, allow_inf_nan=False)
    to: float = Field(gt=0, le=1_000_000, allow_inf_nan=False)
    limit: int = Field(ge=0, le=100)

class BacktestRequest(BaseModel):
    symbol: str = Field(pattern=r"^[A-Z]{3}/[A-Z]{3}$")
    timeframe: Literal["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"] = "H1"
    oversold: float = Field(default=30, ge=1, le=49, allow_inf_nan=False)
    overbought: float = Field(default=70, ge=51, le=99, allow_inf_nan=False)
    quantity: float = Field(default=1000, gt=0, le=1_000_000, allow_inf_nan=False)
    spread_pips: float = Field(default=1.0, ge=0, le=100, allow_inf_nan=False)
    slippage_pips: float = Field(default=0.2, ge=0, le=100, allow_inf_nan=False)
    limit: int = Field(default=5000, ge=100, le=20000)


def paper_position_payload(row: object, rates: dict[str, float | None] | None = None) -> dict[str, object]:
    position = dict(row)
    entry = float(position["entry_price"])
    mark = float(position["mark_price"])
    quantity = float(position["quantity"])
    direction = 1 if position["side"] == "long" else -1
    symbol = str(position["symbol"])
    if is_cross(symbol):  # profit is in the quote currency, so it needs that currency's dollar rate
        rate = (rates or {}).get(symbol.partition("/")[2])
        convert = (lambda price: rate) if rate else (lambda price: 0.0)  # no rate stored: show 0 rather than a wrong number
    else:
        convert = lambda price: usd_factor(symbol, price)
    position["unrealized_pnl"] = round((mark - entry) * quantity * direction * convert(mark), 2) if position["closed_at"] is None else 0.0
    if position["exit_price"] is None:
        position["realized_pnl"] = None
    elif position.get("pnl_usd") is not None:  # stored in dollars when the position closed
        position["realized_pnl"] = round(float(position["pnl_usd"]), 2)
    else:
        position["realized_pnl"] = round((float(position["exit_price"]) - entry) * quantity * direction * usd_factor(symbol, float(position["exit_price"])), 2)
    position.pop("pnl_usd", None)
    return position


def calculate_rsi(closes: list[float], period: int = 14) -> list[float | None]:
    values: list[float | None] = [None] * len(closes)
    if len(closes) <= period:
        return values
    gains = [max(closes[i] - closes[i - 1], 0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0) for i in range(1, len(closes))]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    values[period] = 100.0 if avg_loss == 0 and avg_gain > 0 else 50.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    for index in range(period + 1, len(closes)):
        avg_gain = (avg_gain * (period - 1) + gains[index - 1]) / period
        avg_loss = (avg_loss * (period - 1) + losses[index - 1]) / period
        values[index] = 100.0 if avg_loss == 0 and avg_gain > 0 else 50.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    return values


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "FOREX-AI API", "version": "0.1.0"}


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
    username = normalize_username(body.username)
    problems = password_problems(body.password, username)
    if problems:
        raise HTTPException(status_code=422, detail=" ".join(problems))
    try:
        result = connection.execute(
            text(
                """INSERT INTO users (username, password_hash, role)
                   VALUES (:username, :password_hash, :role)
                   RETURNING user_id, username, role, is_active, created_at"""
            ),
            {
                "username": username,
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

@app.get("/api/analysis/assessments")
def get_assessments(
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    """The AI's current view of every pair and timeframe, built with the same code the paper trader uses.
    Nothing is traded or stored here."""
    config = paper_ai_config()
    threshold = float(connection.execute(text("SELECT COALESCE((SELECT min_score FROM paper_ai_settings WHERE user_id = :user_id), :default)"), {"user_id": int(current_user["user_id"]), "default": config["min_score"]}).scalar_one())
    stats = load_stats(connection)
    multipliers = multipliers_from_stats(stats)
    pairs = connection.execute(text("SELECT pair_id, symbol FROM currency_pairs WHERE enabled = TRUE ORDER BY symbol")).mappings().all()
    assessments: list[dict[str, object]] = []
    for pair in pairs:
        for timeframe in config["timeframes"]:
            rows = connection.execute(text("""SELECT candle.candle_time, candle.open, candle.high, candle.low, candle.close
                FROM market_data AS candle
                WHERE candle.pair_id = :pair_id AND candle.timeframe = :timeframe AND candle.is_final = TRUE
                  AND candle.source_id = (
                      SELECT candidate.source_id FROM market_data AS candidate
                      WHERE candidate.pair_id = :pair_id AND candidate.timeframe = :timeframe AND candidate.is_final = TRUE
                      GROUP BY candidate.source_id ORDER BY MAX(candidate.candle_time) DESC, candidate.source_id DESC LIMIT 1)
                ORDER BY candle.candle_time DESC LIMIT 300"""),
                {"pair_id": pair["pair_id"], "timeframe": timeframe}).mappings().all()
            if len(rows) < 35:
                continue
            series = [{"time": int(row["candle_time"].timestamp()), "open": float(row["open"]), "high": float(row["high"]),
                       "low": float(row["low"]), "close": float(row["close"])} for row in reversed(rows)]
            latest = calculate_indicators(series)["latest"]
            candle_time = rows[0]["candle_time"]
            features = _load_features(connection, int(pair["pair_id"]), timeframe, candle_time, latest["rsi14"], latest["macd_histogram"])
            features.update(profile_features(series))
            features.update(news_features(connection, pair["symbol"], candle_time, timeframe))
            result = score_setup(features, WEIGHTS, multipliers)
            assessments.append({
                "symbol": pair["symbol"], "timeframe": timeframe, "candle_time": candle_time, "close": series[-1]["close"],
                "score": result["score"], "decision": decide(result["score"], threshold),
                "min_score": threshold, "components": result["components"], "multipliers": result["multipliers"],
                "regime": features["regime"], "regime_shift": features["regime_shift"], "higher_regime": features["higher_regime"],
                "higher_timeframe": features["higher_timeframe"], "patterns": features["patterns"], "rsi14": features["rsi14"],
                "vp": features["vp"], "vp_position": features["vp_position"], "news_bias": features["news_bias"],
                "news_items": features["news_items"], "news_blackout": features["news_blackout"], "news_event": features["news_event"],
            })
    learned = sorted(
        ({"key": key, "multiplier": value, "samples": int(stats[key][0]), "avg_r": round(stats[key][1] / stats[key][0], 3)}
         for key, value in multipliers.items()), key=lambda item: abs(float(item["multiplier"]) - 1), reverse=True)[:25]
    tracking = sorted(({"key": key, "samples": int(values[0])} for key, values in stats.items()
                       if key != ALL_KEY and key not in multipliers), key=lambda item: item["samples"], reverse=True)[:10]
    runs = connection.execute(text("""SELECT run_id, created_at, accepted, saved, validation->'gate' AS gate, test IS NOT NULL AS has_test
        FROM paper_ai_replay_runs ORDER BY run_id DESC LIMIT 5""")).mappings().all()
    return {"assessments": assessments, "strategy_version": STRATEGY_VERSION, "min_samples": MIN_SAMPLES,
            "closed_trades_learned": int(stats.get(ALL_KEY, [0])[0]), "learned": learned, "tracking": tracking,
            "replay_runs": [dict(row) for row in runs]}


@app.get("/api/news/overview")
def news_overview(
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    now = datetime.now(timezone.utc)
    symbols = connection.execute(text("SELECT symbol FROM currency_pairs WHERE enabled = TRUE ORDER BY symbol")).scalars().all()
    # news_features treats candle_time + timeframe as "the moment the candle closed", so this asks "as of now".
    pair_news = [{"symbol": symbol, **news_features(connection, symbol, now - timedelta(hours=1), "H1")} for symbol in symbols]
    status = connection.execute(text("""SELECT COUNT(*) FILTER (WHERE published_at > now() - interval '24 hours') AS last_24h,
        MAX(published_at) AS newest, COUNT(*) FILTER (WHERE scored_at IS NULL) AS unscored FROM economic_news""")).mappings().one()
    headlines = connection.execute(text("""SELECT news.news_id, news.headline, news.url, news.category, news.published_at,
            COALESCE(json_agg(json_build_object('currency', score.currency, 'sentiment', score.sentiment))
                     FILTER (WHERE score.analysis_id IS NOT NULL), '[]'::json) AS scores
        FROM economic_news AS news LEFT JOIN news_analysis AS score ON score.news_id = news.news_id
        GROUP BY news.news_id ORDER BY news.published_at DESC LIMIT 200""")).mappings().all()
    events = connection.execute(text("""SELECT event_id, currency, event_type, scheduled_at, importance, source
        FROM economic_events WHERE scheduled_at >= now() - interval '1 day' ORDER BY scheduled_at LIMIT 40""")).mappings().all()
    blocked = connection.execute(text("""SELECT pair.symbol, event.timeframe, event.candle_time,
            event.features->>'news_event' AS news_event, event.features->>'decision' AS decision
        FROM shared_ai_trade_events AS event
        JOIN currency_pairs AS pair ON pair.pair_id = event.pair_id
        JOIN paper_accounts AS account ON account.account_id = event.account_id
        WHERE account.user_id = :user_id AND event.features->>'blocked' = 'news_blackout'
        ORDER BY event.candle_time DESC LIMIT 15"""), {"user_id": int(current_user["user_id"])}).mappings().all()
    return {"pairs": pair_news, "status": {"articles_24h": int(status["last_24h"]), "newest": status["newest"], "unscored": int(status["unscored"])},
            "headlines": [dict(row) for row in headlines], "events": [dict(row) for row in events], "blocked": [dict(row) for row in blocked]}


@app.post("/api/news/events", status_code=201)
def create_news_event(
    body: EventCreate,
    _: Annotated[dict[str, object], Depends(require_data_editor)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    if body.scheduled_at.tzinfo is None:
        raise HTTPException(status_code=422, detail="scheduled_at must include a time zone.")
    when = body.scheduled_at.astimezone(timezone.utc)
    row = connection.execute(text("""INSERT INTO economic_events (currency, event_type, scheduled_at, importance, source, external_key)
        VALUES (:currency, :name, :at, :importance, 'manual', :key)
        ON CONFLICT (source, external_key) DO UPDATE SET importance = EXCLUDED.importance
        RETURNING event_id, currency, event_type, scheduled_at, importance, source"""),
        {"currency": body.currency, "name": body.name.strip(), "at": when, "importance": body.importance,
         "key": f"manual:{body.currency}:{body.name.strip()}:{when.isoformat()}"}).mappings().one()
    connection.commit()
    return dict(row)


@app.delete("/api/news/events/{event_id}")
def delete_news_event(
    event_id: int,
    _: Annotated[dict[str, object], Depends(require_data_editor)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, int]:
    deleted = connection.execute(text("DELETE FROM economic_events WHERE event_id = :id AND source = 'manual' RETURNING event_id"),
                                 {"id": event_id}).scalar_one_or_none()
    if deleted is None:
        raise HTTPException(status_code=404, detail="Only manually added events can be deleted.")
    connection.commit()
    return {"deleted": int(deleted)}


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


@app.get("/api/simulation/account")
def get_paper_account(
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    user_id = int(current_user["user_id"])
    connection.execute(text("INSERT INTO paper_accounts (user_id) VALUES (:user_id) ON CONFLICT (user_id) DO NOTHING"), {"user_id": user_id})
    connection.commit()  # keep the account that was just created: without this it is rolled back when the request ends
    account = connection.execute(text("SELECT account_id, starting_balance, created_at FROM paper_accounts WHERE user_id = :user_id"), {"user_id": user_id}).mappings().one()
    rows = connection.execute(text("""SELECT position.position_id, position.symbol, position.side, position.quantity,
                position.entry_price, position.exit_price, position.opened_at, position.closed_at,
                position.opened_by, position.timeframe, position.stop_price, position.target_price, position.exit_reason, position.pnl_usd,
                COALESCE(position.exit_price, latest.close, position.entry_price) AS mark_price
            FROM simulated_positions AS position
            LEFT JOIN LATERAL (
                SELECT candle.close FROM market_data AS candle JOIN currency_pairs AS pair ON pair.pair_id = candle.pair_id
                WHERE pair.symbol = position.symbol AND candle.timeframe = COALESCE(position.timeframe, 'H1') AND candle.is_final = TRUE
                ORDER BY candle.candle_time DESC LIMIT 1
            ) AS latest ON TRUE
            WHERE position.account_id = :account_id ORDER BY (position.closed_at IS NULL) DESC, position.opened_at DESC LIMIT 200"""), {"account_id": account["account_id"]}).mappings()

    rows = list(rows)
    rates = {quote: quote_usd_rate(connection, quote) for quote in {split_symbol(row["symbol"])[1] for row in rows if row["closed_at"] is None and is_cross(row["symbol"])}}
    positions = [paper_position_payload(row, rates) for row in rows]
    unrealized = sum(float(item["unrealized_pnl"] or 0) for item in positions if item["closed_at"] is None)
    account_id = int(account["account_id"])
    cash = account_cash(connection, account_id)  # counts every closed position, not just the 200 shown
    equity = round(cash["balance"] + unrealized, 2)
    topup = connection.execute(text("""SELECT auto_topup_enabled AS enabled, auto_topup_below AS below,
            auto_topup_to AS target, auto_topup_limit AS max_uses,
            (SELECT COUNT(*) FROM paper_account_deposits WHERE account_id = paper_accounts.account_id AND reason = 'auto') AS used
        FROM paper_accounts WHERE account_id = :account_id"""), {"account_id": account_id}).mappings().one()
    deposits = connection.execute(text("""SELECT deposit_id, amount, reason, balance_before, created_at
        FROM paper_account_deposits WHERE account_id = :account_id ORDER BY created_at DESC, deposit_id DESC LIMIT 10"""),
        {"account_id": account_id}).mappings().all()
    return {
        "account": {
            "account_id": account_id, "created_at": account["created_at"], "starting_balance": cash["starting"],
            "deposited": cash["deposits"], "balance": cash["balance"], "equity": equity,
            "realized_pnl": cash["realized"], "unrealized_pnl": round(unrealized, 2),
            "net_result": round(equity - cash["starting"] - cash["deposits"], 2),
            "min_balance": paper_ai_config()["min_balance"],
            "auto_topup": {"enabled": bool(topup["enabled"]), "below": float(topup["below"]), "to": float(topup["target"]),
                           "limit": int(topup["max_uses"]), "used": int(topup["used"])},
        },
        "positions": positions,
        "deposits": [{**dict(row), "amount": float(row["amount"]), "balance_before": float(row["balance_before"])} for row in deposits],
    }

def ai_decision_payload(row: object) -> dict[str, object]:
    data = dict(row)
    features = data["features"] if isinstance(data["features"], dict) else json.loads(data["features"] or "{}")
    pnl = float(data["outcome_pnl"]) if data["outcome_pnl"] is not None else features.get("pnl")
    return {
        "event_id": data["event_id"], "symbol": data["symbol"], "timeframe": data["timeframe"],
        "candle_time": data["candle_time"], "action": data["action"], "strategy_version": data["strategy_version"],
        "score": features.get("score"), "decision": features.get("decision"),
        "components": features.get("components") or {}, "blocked": features.get("blocked"),
        "regime": features.get("regime"), "exit_reason": features.get("exit_reason"),
        "r_multiple": features.get("r_multiple"), "pnl": pnl,
        "news_bias": features.get("news_bias"), "news_event": features.get("news_event"),
    }


@app.get("/api/simulation/ai")
def get_paper_ai(current_user: Annotated[dict[str, object], Depends(get_current_user)], connection: Annotated[Connection, Depends(get_db)]) -> dict[str, object]:
    config = paper_ai_config()
    user_id = int(current_user["user_id"])
    setting = connection.execute(text("SELECT enabled, timeframes, min_score, pairs FROM paper_ai_settings WHERE user_id = :user_id"), {"user_id": user_id}).mappings().one_or_none()
    available = config["timeframes"]
    saved = str(setting["timeframes"]).split(",") if setting else available
    watched = list(connection.execute(text("SELECT symbol FROM currency_pairs WHERE enabled = TRUE ORDER BY symbol")).scalars())
    max_pairs = int(config["max_pairs"])
    custom = bool(setting and setting["pairs"])
    chosen = [symbol for symbol in str(setting["pairs"]).split(",") if symbol in watched] if custom else watched[:max_pairs]
    pool = connection.execute(text("""SELECT COUNT(*) AS observations,
        COALESCE(AVG(CASE WHEN outcome_pnl > 0 THEN 1.0 ELSE 0.0 END), 0) AS win_rate
        FROM shared_ai_trade_events WHERE outcome_pnl IS NOT NULL""")).mappings().one()
    own = connection.execute(text("""SELECT COALESCE(SUM(event.outcome_pnl), 0) FROM shared_ai_trade_events AS event
        JOIN paper_accounts AS account ON account.account_id = event.account_id
        WHERE account.user_id = :user_id AND event.outcome_pnl IS NOT NULL"""), {"user_id": user_id}).scalar_one()
    return {"enabled": bool(setting and setting["enabled"]), "timeframes": [tf for tf in available if tf in saved],
            "available_timeframes": available,
            "min_score": float(setting["min_score"]) if setting and setting["min_score"] is not None else float(config["min_score"]),
            "default_min_score": float(config["min_score"]), "pairs": chosen, "pairs_custom": custom,
            "max_pairs": max_pairs, "watched_pairs": watched,
            # Only anonymous totals are pooled across users. The money shown is this user's own.
            "shared_learning": {"observations": int(pool["observations"]), "win_rate": round(float(pool["win_rate"]) * 100, 2),
                                "net_pnl": round(float(own), 2), "strategy_version": STRATEGY_VERSION}}


@app.put("/api/simulation/ai")
def set_paper_ai(body: PaperAiUpdate, current_user: Annotated[dict[str, object], Depends(get_current_user)], connection: Annotated[Connection, Depends(get_db)]) -> dict[str, object]:
    if body.enabled is None and body.timeframes is None and body.min_score is None and body.pairs is None:
        raise HTTPException(status_code=422, detail="Send at least one setting to change.")
    config = paper_ai_config()
    available = config["timeframes"]
    chosen = None
    if body.timeframes is not None:
        chosen = [tf for tf in available if tf in body.timeframes]
        if not chosen or len(chosen) != len(set(body.timeframes)):
            raise HTTPException(status_code=422, detail=f"Choose at least one of: {', '.join(available)}.")
    chosen_pairs = None
    if body.pairs is not None:
        watched = set(connection.execute(text("SELECT symbol FROM currency_pairs WHERE enabled = TRUE")).scalars())
        wanted = list(dict.fromkeys(symbol.strip().upper() for symbol in body.pairs))
        not_watched = [symbol for symbol in wanted if symbol not in watched]
        if not_watched:
            raise HTTPException(status_code=422, detail=f"These pairs are not watched yet: {', '.join(not_watched)}. An administrator can add them in Settings.")
        if not 1 <= len(wanted) <= int(config["max_pairs"]):
            raise HTTPException(status_code=422, detail=f"Choose between 1 and {int(config['max_pairs'])} pairs so the AI stays focused.")
        chosen_pairs = ",".join(sorted(wanted))
    score = None if body.min_score is None else round(round(body.min_score * 20) / 20, 2)  # steps of 0.05
    user_id = int(current_user["user_id"])
    connection.execute(text("INSERT INTO paper_accounts (user_id) VALUES (:user_id) ON CONFLICT (user_id) DO NOTHING"), {"user_id": user_id})
    row = connection.execute(text("""INSERT INTO paper_ai_settings (user_id, enabled, timeframes, min_score, pairs, updated_at)
        VALUES (:user_id, COALESCE(CAST(:enabled AS boolean), FALSE), COALESCE(CAST(:timeframes AS text), :default_timeframes),
                CAST(:min_score AS numeric), COALESCE(CAST(:pairs AS text), ''), now())
        ON CONFLICT (user_id) DO UPDATE SET enabled = COALESCE(CAST(:enabled AS boolean), paper_ai_settings.enabled),
            timeframes = COALESCE(CAST(:timeframes AS text), paper_ai_settings.timeframes),
            min_score = COALESCE(CAST(:min_score AS numeric), paper_ai_settings.min_score),
            pairs = COALESCE(CAST(:pairs AS text), paper_ai_settings.pairs), updated_at = now()
        RETURNING enabled, timeframes, min_score, pairs"""),
        {"user_id": user_id, "enabled": body.enabled, "timeframes": ",".join(chosen) if chosen else None,
         "default_timeframes": ",".join(available), "min_score": score, "pairs": chosen_pairs}).mappings().one()
    connection.commit()
    return {"enabled": bool(row["enabled"]), "timeframes": [tf for tf in available if tf in str(row["timeframes"]).split(",")],
            "min_score": float(row["min_score"]) if row["min_score"] is not None else float(config["min_score"]),
            "pairs": [symbol for symbol in str(row["pairs"]).split(",") if symbol]}


@app.get("/api/simulation/ai/decisions")
def get_ai_decisions(
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
    limit: int = Query(default=60, ge=1, le=200),
    include_hold: bool = True,
) -> dict[str, list[dict[str, object]]]:
    rows = connection.execute(text("""SELECT event.event_id, pair.symbol, event.timeframe, event.candle_time, event.action,
               event.strategy_version, event.features, event.outcome_pnl
        FROM shared_ai_trade_events AS event
        JOIN currency_pairs AS pair ON pair.pair_id = event.pair_id
        JOIN paper_accounts AS account ON account.account_id = event.account_id
        WHERE account.user_id = :user_id AND (:include_hold OR event.action <> 'hold')
        ORDER BY event.candle_time DESC, event.event_id DESC LIMIT :limit"""),
        {"user_id": int(current_user["user_id"]), "include_hold": include_hold, "limit": limit}).mappings()
    return {"decisions": [ai_decision_payload(row) for row in rows]}


@app.get("/api/simulation/ai/performance")
def get_ai_performance(
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, list[dict[str, object]]]:
    # Only this user's own closed trades of the scored strategies. Other users' results are never shown.
    trades = """WITH trades AS (
        SELECT event.timeframe, event.action, event.features, event.outcome_pnl,
               (event.features->>'r_multiple')::numeric AS r
        FROM shared_ai_trade_events AS event
        JOIN paper_accounts AS account ON account.account_id = event.account_id
        WHERE account.user_id = :user_id AND event.action IN ('open_long', 'open_short')
          AND event.strategy_version LIKE 'scored-%' AND event.features->>'r_multiple' IS NOT NULL)"""
    stats = """COUNT(*) AS trades, AVG(CASE WHEN r > 0 THEN 1.0 ELSE 0.0 END) AS win_rate,
               AVG(r) AS avg_r, COALESCE(SUM(outcome_pnl), 0) AS net_pnl"""
    params = {"user_id": int(current_user["user_id"])}

    def shape(rows: object) -> list[dict[str, object]]:
        return [{"label": row["label"], "trades": int(row["trades"]), "win_rate": round(float(row["win_rate"]) * 100, 1),
                 "avg_r": round(float(row["avg_r"]), 3), "net_pnl": round(float(row["net_pnl"]), 2)} for row in rows]

    by_timeframe = connection.execute(text(f"{trades} SELECT timeframe AS label, {stats} FROM trades GROUP BY timeframe ORDER BY timeframe"), params).mappings().all()
    by_exit = connection.execute(text(f"{trades} SELECT COALESCE(features->>'exit_reason', 'unknown') AS label, {stats} FROM trades GROUP BY 1 ORDER BY 2 DESC"), params).mappings().all()
    by_signal = connection.execute(text(f"""{trades}
        SELECT component.key AS label, {stats}
        FROM trades, LATERAL jsonb_each_text(trades.features->'components') AS component(key, value)
        WHERE (component.value::numeric > 0 AND trades.action = 'open_long')
           OR (component.value::numeric < 0 AND trades.action = 'open_short')
        GROUP BY component.key ORDER BY 2 DESC"""), params).mappings().all()
    return {"by_timeframe": shape(by_timeframe), "by_signal": shape(by_signal), "by_exit": shape(by_exit)}


@app.get("/api/simulation/backtests")
def list_backtests(
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    rows = connection.execute(text("SELECT backtest_id, symbol, timeframe, strategy, parameters, results, created_at FROM backtest_runs WHERE user_id = :user_id ORDER BY created_at DESC LIMIT 30"), {"user_id": int(current_user["user_id"])}).mappings()
    return {"backtests": [dict(row) for row in rows]}


@app.post("/api/simulation/backtests", status_code=201)
def run_backtest(
    body: BacktestRequest,
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    candles = connection.execute(text("""SELECT candle.candle_time, candle.open, candle.high, candle.low, candle.close
        FROM market_data AS candle JOIN currency_pairs AS pair ON pair.pair_id = candle.pair_id
        WHERE pair.symbol = :symbol AND candle.timeframe = :timeframe AND candle.is_final = TRUE
        ORDER BY candle.candle_time DESC LIMIT :limit"""), {"symbol": body.symbol, "timeframe": body.timeframe, "limit": body.limit}).mappings().all()
    candles = list(reversed(candles))
    if len(candles) < 15:
        raise HTTPException(status_code=422, detail="At least 15 completed candles are required for RSI backtesting.")
    closes = [float(row["close"]) for row in candles]
    rsi = calculate_rsi(closes)
    pip = 0.01 if body.symbol.endswith("JPY") else 0.0001
    cost = (body.spread_pips + body.slippage_pips) * pip
    cross_rate = quote_usd_rate(connection, split_symbol(body.symbol)[1]) if is_cross(body.symbol) else None
    if is_cross(body.symbol) and cross_rate is None:
        raise HTTPException(status_code=422, detail="Watch the pair that converts this currency to dollars first.")
    usd = lambda price: cross_rate if cross_rate is not None else usd_factor(body.symbol, price)
    position: str | None = None
    entry = 0.0
    entry_index = 0
    trades: list[dict[str, object]] = []
    equity = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for index, row in enumerate(candles):
        value = rsi[index]
        if position == "long":
            marked_equity = equity + (closes[index] - entry) * body.quantity * usd(closes[index])
        elif position == "short":
            marked_equity = equity + (entry - closes[index]) * body.quantity * usd(closes[index])
        else:
            marked_equity = equity
        peak = max(peak, marked_equity)
        max_drawdown = max(max_drawdown, peak - marked_equity)
        if value is not None and position is None and value <= body.oversold:
            if index + 1 >= len(candles):
                continue
            position, entry, entry_index = "long", closes[index + 1] + cost / 2, index + 1
        elif value is not None and position == "long" and value >= body.overbought:
            exit_index = min(index + 1, len(candles) - 1)
            exit_price = closes[exit_index] - cost / 2
            pnl = (exit_price - entry) * body.quantity * usd(exit_price)
            equity += pnl
            trades.append({"side": "long", "entry_time": candles[entry_index]["candle_time"].isoformat(), "exit_time": candles[exit_index]["candle_time"].isoformat(), "entry_price": round(entry, 8), "exit_price": round(exit_price, 8), "pnl": round(pnl, 2)})
            position = None
        elif value is not None and position is None and value >= body.overbought:
            if index + 1 >= len(candles):
                continue
            position, entry, entry_index = "short", closes[index + 1] - cost / 2, index + 1
        elif value is not None and position == "short" and value <= body.oversold:
            exit_index = min(index + 1, len(candles) - 1)
            exit_price = closes[exit_index] + cost / 2
            pnl = (entry - exit_price) * body.quantity * usd(exit_price)
            equity += pnl
            trades.append({"side": "short", "entry_time": candles[entry_index]["candle_time"].isoformat(), "exit_time": candles[exit_index]["candle_time"].isoformat(), "entry_price": round(entry, 8), "exit_price": round(exit_price, 8), "pnl": round(pnl, 2)})
            position = None


    if position:
        exit_price = closes[-1] - cost / 2 if position == "long" else closes[-1] + cost / 2
        pnl = ((exit_price - entry) if position == "long" else (entry - exit_price)) * body.quantity * usd(exit_price)
        equity += pnl
        trades.append({"side": position, "entry_time": candles[entry_index]["candle_time"].isoformat(), "exit_time": candles[-1]["candle_time"].isoformat(), "entry_price": round(entry, 8), "exit_price": round(exit_price, 8), "pnl": round(pnl, 2), "forced_close": True})
    max_drawdown = max(max_drawdown, peak - equity)
    wins = sum(1 for trade in trades if float(trade["pnl"]) > 0)
    parameters = {"oversold": body.oversold, "overbought": body.overbought, "quantity": body.quantity, "spread_pips": body.spread_pips, "slippage_pips": body.slippage_pips, "candles": len(candles)}
    results = {"trade_count": len(trades), "win_rate": round(wins / len(trades) * 100, 2) if trades else 0, "net_pnl": round(equity, 2), "max_drawdown": round(max_drawdown, 2), "trades": trades}
    saved = connection.execute(text("""INSERT INTO backtest_runs (user_id, symbol, timeframe, strategy, parameters, results)
        VALUES (:user_id, :symbol, :timeframe, 'rsi_mean_reversion', CAST(:parameters AS jsonb), CAST(:results AS jsonb))
        RETURNING backtest_id, symbol, timeframe, strategy, parameters, results, created_at"""),
        {"user_id": int(current_user["user_id"]), "symbol": body.symbol, "timeframe": body.timeframe, "parameters": json.dumps(parameters), "results": json.dumps(results)}).mappings().one()
    connection.commit()
    return dict(saved)


@app.get("/api/market/pairs")
def market_pairs(
    connection: Annotated[Connection, Depends(get_db)],
    _: Annotated[dict[str, object], Depends(get_current_user)],
    timeframe: Literal["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"] = "H1",
    days: int | None = Query(default=None, ge=1, le=30),
) -> dict[str, object]:
    # Compare with the previous candle, or with the last close before the chosen period.
    previous_sql = "SELECT pair_id, close FROM ranked_candles WHERE candle_rank = 2"
    if days:
        previous_sql = """
            SELECT DISTINCT ON (c.pair_id) c.pair_id, c.close
            FROM ranked_candles c JOIN latest l ON l.pair_id = c.pair_id
            WHERE c.candle_time < date_trunc('day', l.candle_time, 'UTC')
                                  - make_interval(days => :days - 1)
            ORDER BY c.pair_id, c.candle_time DESC
        """
    rows = connection.execute(
        text(
            f"""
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
                {previous_sql}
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
        {"timeframe": timeframe, "days": days},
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
def database_health(_: Annotated[dict[str, object], Depends(require_admin)], connection: Annotated[Connection, Depends(get_db)]) -> dict[str, str]:
    connection.execute(text("SELECT 1"))
    return {"status": "ok", "database": "connected"}

@app.get("/api/system/sources")
def system_sources(
    _: Annotated[dict[str, object], Depends(require_admin)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    def configured(*names: str) -> bool:
        for name in names:
            value = os.getenv(name, "").strip()
            if value and not value.lower().startswith(("add-your", "replace-with")):
                return True
        return False

    sources = connection.execute(text("""SELECT source.source_name, source.source_type, source.enabled,
            COUNT(candle.candle_time) AS candles, MAX(candle.candle_time) AS newest,
            COALESCE(array_remove(array_agg(DISTINCT candle.timeframe), NULL), ARRAY[]::text[]) AS timeframes
        FROM data_sources AS source
        LEFT JOIN market_data AS candle ON candle.source_id = source.source_id AND candle.is_final = TRUE
        GROUP BY source.source_id ORDER BY source.source_name""")).mappings().all()
    return {
        "sources": [dict(row) for row in sources],
        "keys": [
            {"name": "OANDA practice account", "configured": configured("OANDA_TOKEN", "OANDA_PRACTICE_TOKEN") and configured("OANDA_ACCOUNT_ID", "OANDA_PRACTICE_ACCOUNT_ID"),
             "enables": "Live and recent candles. Candles only: no orders are ever sent.", "variables": "OANDA_TOKEN, OANDA_ACCOUNT_ID"},
            {"name": "Finnhub", "configured": configured("FINNHUB_API_KEY"), "enables": "Forex news headlines for the news lean.", "variables": "FINNHUB_API_KEY"},
            {"name": "FRED", "configured": configured("FRED_API_KEY"), "enables": "Dates of US data releases for the news blackout.", "variables": "FRED_API_KEY"},
        ],
        "paper_ai": paper_ai_config(),
        "news": {
            "scorer": os.getenv("NEWS_SCORER", "vader"), "poll_seconds": int(float(os.getenv("NEWS_POLL_SECONDS", "300"))),
            "half_life_hours": float(os.getenv("NEWS_HALF_LIFE_HOURS", "6")), "blackout_importance": os.getenv("NEWS_BLACKOUT_IMPORTANCE", "high"),
            "blackout_before_minutes": float(os.getenv("NEWS_BLACKOUT_BEFORE_MINUTES", "30")),
            "blackout_after_minutes": float(os.getenv("NEWS_BLACKOUT_AFTER_MINUTES", "30")),
        },
    }


@app.post("/api/simulation/deposit", status_code=201)
def deposit_paper_funds(
    body: DepositRequest,
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, float]:
    user_id = int(current_user["user_id"])
    connection.execute(text("INSERT INTO paper_accounts (user_id) VALUES (:user_id) ON CONFLICT (user_id) DO NOTHING"), {"user_id": user_id})
    account_id = connection.execute(text("SELECT account_id FROM paper_accounts WHERE user_id = :user_id"), {"user_id": user_id}).scalar_one()
    balance = add_deposit(connection, int(account_id), body.amount, "manual")
    connection.commit()
    return {"balance": balance}


@app.put("/api/simulation/account/auto-topup")
def set_auto_topup(
    body: AutoTopupRequest,
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    minimum = float(paper_ai_config()["min_balance"])
    if body.to <= body.below:
        raise HTTPException(status_code=422, detail="The refill amount must be higher than the level that triggers it.")
    if body.to < minimum:
        raise HTTPException(status_code=422, detail=f"The refill amount must be at least ${minimum:.0f}, the balance the AI needs to trade.")
    user_id = int(current_user["user_id"])
    connection.execute(text("INSERT INTO paper_accounts (user_id) VALUES (:user_id) ON CONFLICT (user_id) DO NOTHING"), {"user_id": user_id})
    connection.execute(text("""UPDATE paper_accounts SET auto_topup_enabled = :enabled, auto_topup_below = :below,
            auto_topup_to = :target, auto_topup_limit = :max_uses WHERE user_id = :user_id"""),
        {"enabled": body.enabled, "below": body.below, "target": body.to, "max_uses": body.limit, "user_id": user_id})
    connection.commit()
    return {"enabled": body.enabled, "below": body.below, "to": body.to, "limit": body.limit}


@app.get("/api/market/catalog")
def market_catalog(
    _: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    state = {row["symbol"]: bool(row["enabled"]) for row in connection.execute(text("SELECT symbol, enabled FROM currency_pairs")).mappings()}
    return {
        "pairs": [{**item, "added": item["symbol"] in state, "enabled": state.get(item["symbol"], False)} for item in CATALOG],
        "other_enabled": sorted(symbol for symbol, enabled in state.items() if enabled and symbol not in BY_SYMBOL),
    }


@app.put("/api/market/catalog/{instrument}")
def set_catalog_pair(
    instrument: str,
    body: PairToggle,
    _: Annotated[dict[str, object], Depends(require_admin)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    symbol = instrument.replace("_", "/").upper()
    if symbol not in BY_SYMBOL:
        raise HTTPException(status_code=404, detail="That pair is not in the supported list.")
    if body.enabled:
        needed = BY_SYMBOL[symbol].get("requires")
        if needed and not connection.execute(text("SELECT 1 FROM currency_pairs WHERE symbol = :symbol AND enabled = TRUE"), {"symbol": needed}).first():
            raise HTTPException(status_code=409, detail=f"Watch {needed} first. It is needed to show {symbol} profit in dollars.")
        try:  # only enable a pair the data provider can actually supply
            provider = BiquoteProvider()
            provider.fetch_candles(symbol, "H1", 2)
        except BiquoteApiError as exc:
            raise HTTPException(status_code=422, detail=f"{symbol} cannot be added right now: {exc}") from exc
        base, quote = split_symbol(symbol)
        connection.execute(text("""INSERT INTO currency_pairs (symbol, base_currency, quote_currency, enabled)
            VALUES (:symbol, :base, :quote, TRUE) ON CONFLICT (symbol) DO UPDATE SET enabled = TRUE"""),
            {"symbol": symbol, "base": base, "quote": quote})
        try:
            backfill_pair(connection, provider, symbol)  # candles are there before the dashboard refreshes
        finally:
            provider.close()
    else:
        dependents = [item["symbol"] for item in CATALOG if item.get("requires") == symbol]
        if dependents:
            active = connection.execute(text("SELECT symbol FROM currency_pairs WHERE enabled = TRUE AND symbol = ANY(CAST(:dependents AS text[]))"), {"dependents": dependents}).scalars().all()
            if active:
                raise HTTPException(status_code=409, detail=f"{', '.join(active)} needs {symbol} to show profit in dollars. Stop watching it first.")
        open_positions = connection.execute(text("SELECT COUNT(*) FROM simulated_positions WHERE symbol = :symbol AND closed_at IS NULL"), {"symbol": symbol}).scalar_one()
        if int(open_positions):
            raise HTTPException(status_code=409, detail=f"{symbol} has open paper positions. Let them close first.")
        connection.execute(text("SELECT 1 FROM currency_pairs WHERE enabled = TRUE FOR UPDATE"))  # a second admin request waits here, then sees the first one's result
        others = connection.execute(text("SELECT COUNT(*) FROM currency_pairs WHERE enabled = TRUE AND symbol <> :symbol"), {"symbol": symbol}).scalar_one()
        if not int(others):
            raise HTTPException(status_code=409, detail="Keep at least one pair watched.")
        connection.execute(text("UPDATE currency_pairs SET enabled = FALSE WHERE symbol = :symbol"), {"symbol": symbol})
    connection.commit()
    return {"symbol": symbol, "enabled": body.enabled}
