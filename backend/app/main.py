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
from app.currency import usd_factor
from app.paper_ai import STRATEGY_VERSION, _config as paper_ai_config
 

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


class PaperAiUpdate(BaseModel):
    enabled: bool | None = None
    timeframes: list[Literal["M15", "M30", "H1", "H4", "D1"]] | None = Field(default=None, max_length=5)


class BacktestRequest(BaseModel):
    symbol: str = Field(pattern=r"^[A-Z]{3}/[A-Z]{3}$")
    timeframe: Literal["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"] = "H1"
    oversold: float = Field(default=30, ge=1, le=49, allow_inf_nan=False)
    overbought: float = Field(default=70, ge=51, le=99, allow_inf_nan=False)
    quantity: float = Field(default=1000, gt=0, le=1_000_000, allow_inf_nan=False)
    spread_pips: float = Field(default=1.0, ge=0, le=100, allow_inf_nan=False)
    slippage_pips: float = Field(default=0.2, ge=0, le=100, allow_inf_nan=False)
    limit: int = Field(default=5000, ge=100, le=20000)


def paper_position_payload(row: object) -> dict[str, object]:
    position = dict(row)
    entry = float(position["entry_price"])
    mark = float(position["mark_price"])
    quantity = float(position["quantity"])
    direction = 1 if position["side"] == "long" else -1
    position["unrealized_pnl"] = round((mark - entry) * quantity * direction * usd_factor(position["symbol"], mark), 2) if position["closed_at"] is None else 0.0
    position["realized_pnl"] = round((float(position["exit_price"]) - entry) * quantity * direction * usd_factor(position["symbol"], float(position["exit_price"])), 2) if position["exit_price"] is not None else None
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


@app.get("/api/simulation/account")
def get_paper_account(
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    user_id = int(current_user["user_id"])
    connection.execute(text("INSERT INTO paper_accounts (user_id) VALUES (:user_id) ON CONFLICT (user_id) DO NOTHING"), {"user_id": user_id})
    account = connection.execute(text("SELECT account_id, starting_balance, created_at FROM paper_accounts WHERE user_id = :user_id"), {"user_id": user_id}).mappings().one()
    rows = connection.execute(text("""SELECT position.position_id, position.symbol, position.side, position.quantity,
                position.entry_price, position.exit_price, position.opened_at, position.closed_at,
                position.opened_by, position.timeframe, position.stop_price, position.target_price, position.exit_reason,
                COALESCE(position.exit_price, latest.close, position.entry_price) AS mark_price
            FROM simulated_positions AS position
            LEFT JOIN LATERAL (
                SELECT candle.close FROM market_data AS candle JOIN currency_pairs AS pair ON pair.pair_id = candle.pair_id
                WHERE pair.symbol = position.symbol AND candle.timeframe = COALESCE(position.timeframe, 'H1') AND candle.is_final = TRUE
                ORDER BY candle.candle_time DESC LIMIT 1
            ) AS latest ON TRUE
            WHERE position.account_id = :account_id ORDER BY position.opened_at DESC LIMIT 200"""), {"account_id": account["account_id"]}).mappings()

    positions = [paper_position_payload(row) for row in rows]
    realized = sum(float(item["realized_pnl"] or 0) for item in positions)
    unrealized = sum(float(item["unrealized_pnl"] or 0) for item in positions if item["closed_at"] is None)
    return {"account": {**dict(account), "starting_balance": float(account["starting_balance"]), "balance": round(float(account["starting_balance"]) + realized, 2), "equity": round(float(account["starting_balance"]) + realized + unrealized, 2), "realized_pnl": round(realized, 2), "unrealized_pnl": round(unrealized, 2)}, "positions": positions}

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
    setting = connection.execute(text("SELECT enabled, timeframes FROM paper_ai_settings WHERE user_id = :user_id"), {"user_id": int(current_user["user_id"])}).mappings().one_or_none()
    available = paper_ai_config()["timeframes"]
    saved = str(setting["timeframes"]).split(",") if setting else available
    pool = connection.execute(text("""SELECT COUNT(*) AS observations,
        COALESCE(AVG(CASE WHEN outcome_pnl > 0 THEN 1.0 ELSE 0.0 END), 0) AS win_rate,
        COALESCE(SUM(outcome_pnl), 0) AS net_pnl FROM shared_ai_trade_events WHERE outcome_pnl IS NOT NULL""")).mappings().one()
    return {"enabled": bool(setting and setting["enabled"]), "timeframes": [tf for tf in available if tf in saved],
            "available_timeframes": available,
            "shared_learning": {"observations": int(pool["observations"]), "win_rate": round(float(pool["win_rate"]) * 100, 2),
                                "net_pnl": round(float(pool["net_pnl"]), 2), "strategy_version": STRATEGY_VERSION}}


@app.put("/api/simulation/ai")
def set_paper_ai(body: PaperAiUpdate, current_user: Annotated[dict[str, object], Depends(require_data_editor)], connection: Annotated[Connection, Depends(get_db)]) -> dict[str, object]:
    if body.enabled is None and body.timeframes is None:
        raise HTTPException(status_code=422, detail="Send enabled, timeframes, or both.")
    available = paper_ai_config()["timeframes"]
    chosen = None
    if body.timeframes is not None:
        chosen = [tf for tf in available if tf in body.timeframes]
        if not chosen or len(chosen) != len(set(body.timeframes)):
            raise HTTPException(status_code=422, detail=f"Choose at least one of: {', '.join(available)}.")
    user_id = int(current_user["user_id"])
    row = connection.execute(text("""INSERT INTO paper_ai_settings (user_id, enabled, timeframes, updated_at)
        VALUES (:user_id, COALESCE(CAST(:enabled AS boolean), FALSE), COALESCE(CAST(:timeframes AS text), :default_timeframes), now())
        ON CONFLICT (user_id) DO UPDATE SET enabled = COALESCE(CAST(:enabled AS boolean), paper_ai_settings.enabled),
            timeframes = COALESCE(CAST(:timeframes AS text), paper_ai_settings.timeframes), updated_at = now()
        RETURNING enabled, timeframes"""),
        {"user_id": user_id, "enabled": body.enabled, "timeframes": ",".join(chosen) if chosen else None,
         "default_timeframes": ",".join(available)}).mappings().one()
    connection.commit()
    return {"enabled": bool(row["enabled"]), "timeframes": [tf for tf in available if tf in str(row["timeframes"]).split(",")]}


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
    _: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, list[dict[str, object]]]:
    # Closed trades of the scored strategies. Accounts that took the same signal count once.
    trades = """WITH trades AS (
        SELECT DISTINCT ON (event.pair_id, event.timeframe, event.candle_time, event.action)
               event.timeframe, event.action, event.features, event.outcome_pnl,
               (event.features->>'r_multiple')::numeric AS r
        FROM shared_ai_trade_events AS event
        WHERE event.action IN ('open_long', 'open_short') AND event.strategy_version LIKE 'scored-%'
          AND event.features->>'r_multiple' IS NOT NULL
        ORDER BY event.pair_id, event.timeframe, event.candle_time, event.action, event.event_id)"""
    stats = """COUNT(*) AS trades, AVG(CASE WHEN r > 0 THEN 1.0 ELSE 0.0 END) AS win_rate,
               AVG(r) AS avg_r, COALESCE(SUM(outcome_pnl), 0) AS net_pnl"""

    def shape(rows: object) -> list[dict[str, object]]:
        return [{"label": row["label"], "trades": int(row["trades"]), "win_rate": round(float(row["win_rate"]) * 100, 1),
                 "avg_r": round(float(row["avg_r"]), 3), "net_pnl": round(float(row["net_pnl"]), 2)} for row in rows]

    by_timeframe = connection.execute(text(f"{trades} SELECT timeframe AS label, {stats} FROM trades GROUP BY timeframe ORDER BY timeframe")).mappings().all()
    by_exit = connection.execute(text(f"{trades} SELECT COALESCE(features->>'exit_reason', 'unknown') AS label, {stats} FROM trades GROUP BY 1 ORDER BY 2 DESC")).mappings().all()
    by_signal = connection.execute(text(f"""{trades}
        SELECT component.key AS label, {stats}
        FROM trades, LATERAL jsonb_each_text(trades.features->'components') AS component(key, value)
        WHERE (component.value::numeric > 0 AND trades.action = 'open_long')
           OR (component.value::numeric < 0 AND trades.action = 'open_short')
        GROUP BY component.key ORDER BY 2 DESC""")).mappings().all()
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
    current_user: Annotated[dict[str, object], Depends(require_data_editor)],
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
    usd = lambda price: usd_factor(body.symbol, price)
    position: str | None = None
    entry = 0.0
    entry_index = 0
    trades: list[dict[str, object]] = []
    equity = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for index, row in enumerate(candles):
        value = rsi[index]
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
        if position == "long":
            marked_equity = equity + (closes[index] - entry) * body.quantity * usd(closes[index])
        elif position == "short":
            marked_equity = equity + (entry - closes[index]) * body.quantity * usd(closes[index])
        else:
            marked_equity = equity
        peak = max(peak, marked_equity)
        max_drawdown = max(max_drawdown, peak - marked_equity)

    if position:
        exit_price = closes[-1] - cost / 2 if position == "long" else closes[-1] + cost / 2
        pnl = ((exit_price - entry) if position == "long" else (entry - exit_price)) * body.quantity * usd(exit_price)
        equity += pnl
        trades.append({"side": position, "entry_time": candles[entry_index]["candle_time"].isoformat(), "exit_time": candles[-1]["candle_time"].isoformat(), "entry_price": round(entry, 8), "exit_price": round(exit_price, 8), "pnl": round(pnl, 2), "forced_close": True})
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
