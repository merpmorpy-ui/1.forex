"""Read-only assistant: answers preset questions from the database. No language model."""
import json
import re
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from app.database import get_db
from app.paper_funds import account_cash
from app.security import get_current_user

router = APIRouter()

GLOSSARY = {
    "rsi": "RSI (Relative Strength Index) runs from 0 to 100 and measures how strong recent gains are against recent losses. Below 30 is often called oversold, above 70 overbought.",
    "macd": "MACD compares a fast and a slow moving average to show whether momentum is building or fading.",
    "atr": "ATR (Average True Range) measures how much price typically moves per candle. FOREX-AI uses it to place stops and targets.",
    "regime": "A regime is the market's current behaviour: uptrend, downtrend or ranging.",
    "pip": "A pip is the usual smallest price step: 0.0001 for most pairs, 0.01 for yen pairs.",
    "spread": "The spread is the gap between the buy and sell price. It is a cost on every trade.",
}

HELP = ("I can answer these:\n"
        "- Why did the AI hold EUR/USD?\n- What is the current regime?\n- Any recent patterns?\n"
        "- Any news or events?\n- How is my paper account doing?\n- What does RSI mean? (also " +
        ", ".join(term for term in GLOSSARY if term != "rsi") + ")")


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=200)


def intent(question: str) -> tuple[str, str]:
    """Returns (topic, glossary term). Order matters: the first match wins."""
    q = question.lower()
    if re.search(r"what (is|are) (a|an)\b|what does|meaning|define|^what is (rsi|macd|atr|spread)\b", q):
        for term in GLOSSARY:
            if re.search(rf"\b{term}s?\b", q):
                return "glossary", term
    for topic, words in (
        ("account", r"account|balance|equity|profit|loss|position"),
        ("news", r"news|events?|headlines?"),
        ("patterns", r"patterns?|doji|hammer|engulfing|shooting star"),
        ("regime", r"regime|trend(ing)?|uptrend|downtrend|ranging"),
        ("decision", r"why|decision|decide[ds]?|hold|buy|sell|trade[ds]?"),
    ):
        if re.search(rf"\b({words})\b", q):
            return topic, ""
    return "help", ""


def _when(value) -> str:
    return f"{value:%b %d %H:%M %Z}".strip()


def _find_pair(connection: Connection, question: str) -> str | None:
    flat = question.upper().replace("/", "").replace(" ", "")
    symbols = connection.execute(text("SELECT symbol FROM currency_pairs ORDER BY symbol")).scalars()
    return next((symbol for symbol in symbols if symbol.replace("/", "") in flat), None)


def _decision(connection: Connection, user_id: int, pair: str | None) -> str:
    row = connection.execute(text("""SELECT pair.symbol, event.timeframe, event.candle_time, event.action, event.features
        FROM shared_ai_trade_events AS event
        JOIN currency_pairs AS pair ON pair.pair_id = event.pair_id
        JOIN paper_accounts AS account ON account.account_id = event.account_id
        WHERE account.user_id = :user_id AND (CAST(:pair AS text) IS NULL OR pair.symbol = :pair)
        ORDER BY event.candle_time DESC, event.event_id DESC LIMIT 1"""),
        {"user_id": user_id, "pair": pair}).mappings().one_or_none()
    if row is None:
        return f"The AI has no recorded decision for you{f' on {pair}' if pair else ''} yet. Check that it is switched on in the Trading simulator."
    features = row["features"] if isinstance(row["features"], dict) else json.loads(row["features"] or "{}")
    lines = [f"Latest: {row['action'].replace('_', ' ')} on {row['symbol']} {row['timeframe']} (candle {_when(row['candle_time'])})."]
    if features.get("score") is not None:
        lines.append(f"Score: {features['score']} (positive is bullish, negative is bearish).")
    parts = [f"{name.replace('_', ' ')} {float(value):+.2f}" for name, value in (features.get("components") or {}).items() if value]
    if parts:
        lines.append("Signals: " + ", ".join(parts) + ".")
    if features.get("regime"):
        lines.append(f"Regime: {str(features['regime']).replace('_', ' ')}.")
    if features.get("blocked"):
        lines.append(f"Blocked by: {str(features['blocked']).replace('_', ' ')}.")
    if features.get("exit_reason"):
        lines.append(f"Exit reason: {str(features['exit_reason']).replace('_', ' ')}.")
    return "\n".join(lines)


def _regime(connection: Connection, pair: str | None) -> str:
    rows = connection.execute(text("""SELECT DISTINCT ON (pair.symbol, regime.timeframe)
            pair.symbol, regime.timeframe, regime.regime_type, regime.candle_time
        FROM market_regimes AS regime JOIN currency_pairs AS pair ON pair.pair_id = regime.pair_id
        WHERE pair.enabled AND (CAST(:pair AS text) IS NULL OR pair.symbol = :pair)
        ORDER BY pair.symbol, regime.timeframe, regime.candle_time DESC"""), {"pair": pair}).mappings().all()
    if not rows:
        return "No regimes are stored yet. Keep the scheduler running."
    return "\n".join(f"{r['symbol']} {r['timeframe']}: {r['regime_type'].replace('_', ' ')} ({_when(r['candle_time'])})" for r in rows[:24])


def _patterns(connection: Connection, pair: str | None) -> str:
    rows = connection.execute(text("""SELECT pair.symbol, p.timeframe, p.pattern_type, p.direction, p.candle_time
        FROM detected_patterns AS p JOIN currency_pairs AS pair ON pair.pair_id = p.pair_id
        WHERE (CAST(:pair AS text) IS NULL OR pair.symbol = :pair)
        ORDER BY p.candle_time DESC, p.pattern_id DESC LIMIT 6"""), {"pair": pair}).mappings().all()
    if not rows:
        return "No candle patterns are stored yet."
    return "\n".join(f"{r['symbol']} {r['timeframe']}: {r['pattern_type'].replace('_', ' ')}, {r['direction']} ({_when(r['candle_time'])})" for r in rows)


def _news(connection: Connection, pair: str | None) -> str:
    currencies = pair.split("/") if pair else None
    events = connection.execute(text("""SELECT currency, event_type, scheduled_at, importance FROM economic_events
        WHERE scheduled_at >= now() AND (CAST(:c AS text[]) IS NULL OR currency = ANY(CAST(:c AS text[])))
        ORDER BY scheduled_at LIMIT 5"""), {"c": currencies}).mappings().all()
    headlines = connection.execute(text("""SELECT headline, published_at FROM economic_news AS n
        WHERE CAST(:c AS text[]) IS NULL OR EXISTS (SELECT 1 FROM news_analysis AS a
            WHERE a.news_id = n.news_id AND a.currency = ANY(CAST(:c AS text[])))
        ORDER BY published_at DESC LIMIT 5"""), {"c": currencies}).mappings().all()
    lines = ["Upcoming events:"] + ([f"- {e['currency']} {e['event_type']}, {e['importance']} ({_when(e['scheduled_at'])})" for e in events] or ["- none stored"])
    lines += ["Latest headlines:"] + ([f"- {h['headline']} ({_when(h['published_at'])})" for h in headlines] or ["- none stored"])
    return "\n".join(lines)


def _account(connection: Connection, user_id: int) -> str:
    account_id = connection.execute(text("SELECT account_id FROM paper_accounts WHERE user_id = :u"), {"u": user_id}).scalar_one_or_none()
    if account_id is None:
        return "You have no paper account yet. Open the Trading simulator once to create it."
    cash = account_cash(connection, int(account_id))
    open_count = connection.execute(text("SELECT COUNT(*) FROM simulated_positions WHERE account_id = :a AND closed_at IS NULL"), {"a": account_id}).scalar_one()
    return (f"Cash balance: ${cash['balance']:,.2f}\nClosed-trade profit/loss: ${cash['realized']:,.2f}\n"
            f"Open positions: {open_count} (their unrealized result is on the Trading simulator page).")


@router.post("/api/chat")
def chat(
    body: Question,
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, str]:
    topic, term = intent(body.question)
    user_id = int(current_user["user_id"])
    pair = _find_pair(connection, body.question) if topic in ("decision", "regime", "patterns", "news") else None
    if topic == "glossary":
        answer = GLOSSARY[term]
    elif topic == "decision":
        answer = _decision(connection, user_id, pair)
    elif topic == "regime":
        answer = _regime(connection, pair)
    elif topic == "patterns":
        answer = _patterns(connection, pair)
    elif topic == "news":
        answer = _news(connection, pair)
    elif topic == "account":
        answer = _account(connection, user_id)
    else:
        answer = HELP
    return {"answer": answer}
