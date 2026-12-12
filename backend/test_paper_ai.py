"""Tests for backend/app/paper_ai.py. Place next to the `app` folder (backend/) and run: python -m pytest test_paper_ai.py"""
import json
from datetime import datetime, timedelta, timezone

from app import paper_ai as ai

T = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)


def feats(patterns=(), rsi=None, shift=None, higher=None):
    return {"patterns": list(patterns), "rsi14": rsi, "regime_shift": shift, "higher_regime": higher}


HAMMER = {"pattern_type": "hammer", "confidence": 0.7, "trend_context": "with_setup"}


def test_single_weak_signal_does_not_trade():
    assert ai.decide(ai.score_setup(feats(rsi=25))["score"], 1.5) is None            # RSI alone = 1.0
    assert ai.decide(ai.score_setup(feats([HAMMER]))["score"], 1.5) is None          # pattern alone = 1.05


def test_confluence_trades_long_and_short():
    long_score = ai.score_setup(feats([HAMMER], rsi=25))["score"]                      # 1.05 + 1.0
    assert long_score == 2.05 and ai.decide(long_score, 1.5) == "long"
    star = {"pattern_type": "shooting_star", "confidence": 0.7, "trend_context": "with_setup"}
    assert ai.decide(ai.score_setup(feats([star], rsi=75))["score"], 1.5) == "short"


def test_context_matters():
    no_setup = {**HAMMER, "trend_context": "no_setup"}
    assert ai.score_setup(feats([no_setup]))["score"] < ai.score_setup(feats([HAMMER]))["score"]


def test_higher_timeframe_confirms_or_weakens_but_never_creates_a_signal():
    base = feats([HAMMER], rsi=25)
    assert ai.score_setup({**base, "higher_regime": "uptrend"})["score"] == 2.55
    assert ai.score_setup({**base, "higher_regime": "downtrend"})["score"] == 1.55
    assert ai.score_setup(feats(higher="uptrend"))["score"] == 0


def test_regime_shift_adds_direction():
    assert ai.score_setup(feats(shift="ranging->uptrend"))["components"] == {"regime_shift": 0.5}
    assert ai.score_setup(feats(shift="ranging->downtrend"))["score"] == -0.5


def test_scan_exit_stop_first_when_both_touched():
    candles = [{"time": 1, "high": 1.10, "low": 1.08}]
    assert ai.scan_exit("long", 1.085, 1.095, candles)[0] == "stop"
    assert ai.scan_exit("long", 1.07, 1.095, candles) == ("target", 1.095, 1)
    assert ai.scan_exit("short", 1.11, 1.075, candles) is None


def test_jpy_spread_uses_two_decimal_pip():
    assert ai._half_spread("USD/JPY", 1.0) == 0.005 and abs(ai._half_spread("EUR/USD", 1.0) - 0.00005) < 1e-12


# ---------- database paths, with a fake connection that answers by SQL fragment ----------
class Res:
    def __init__(self, rows=None, value=None): self.rows, self.value = rows or [], value
    def mappings(self): return self
    def scalars(self): return self
    def all(self): return self.rows
    def one_or_none(self): return self.rows[0] if self.rows else None
    def scalar(self): return self.value
    def scalar_one(self): return self.value
    def first(self): return self.rows[0] if self.rows else None


class Conn:
    def __init__(self, position=None, decided=False, open_count=0, patterns=(), regime=None, higher=None):
        self.position, self.decided, self.open_count = position, decided, open_count
        self.patterns, self.regime, self.higher = list(patterns), regime, higher
        self.writes: list[tuple[str, dict]] = []

    def execute(self, sql, params=None):
        s = str(sql)
        if "FROM paper_accounts" in s: return Res(rows=[1])
        if "SELECT 1 FROM shared_ai_trade_events" in s: return Res(rows=[1] if self.decided else [])
        if "FROM detected_patterns" in s: return Res(rows=self.patterns)
        if "SELECT regime_type, details" in s: return Res(rows=[self.regime] if self.regime else [])
        if "SELECT regime_type FROM market_regimes" in s: return Res(value=self.higher)
        if "FROM simulated_positions" in s and "SELECT position_id" in s: return Res(rows=[self.position] if self.position else [])
        if "SELECT COUNT(*)" in s: return Res(value=self.open_count)
        if "INSERT INTO simulated_positions" in s: self.writes.append(("position", params)); return Res(value=42)
        if "INSERT INTO shared_ai_trade_events" in s: self.writes.append((params["action"], json.loads(params["features"]))); return Res()
        if "UPDATE simulated_positions" in s: self.writes.append(("update_position", params)); return Res()
        if "UPDATE shared_ai_trade_events" in s: self.writes.append(("update_event", params)); return Res()
        raise AssertionError("unexpected SQL: " + s[:80])


def series(n=40, close=1.1000, last_low=None, last_high=None):
    out = [{"time": int((T - timedelta(hours=n - i)).timestamp()), "open": close, "high": close + .001, "low": close - .001, "close": close} for i in range(n)]
    if last_low is not None: out[-1]["low"] = last_low
    if last_high is not None: out[-1]["high"] = last_high
    return out


IND = {"atr14": 0.0100, "rsi14": 25.0}
BUY_SETUP = dict(patterns=[{"pattern_type": "hammer", "confidence": 0.7, "details": {"trend_context": "with_setup"}}])


def run(conn, timeframe="H1", s=None, ind=IND, symbol="EUR/USD"):
    return ai.run_paper_ai(conn, 1, symbol, timeframe, T, s or series(), ind)


def test_opens_a_long_with_stop_target_and_spread():
    conn = Conn(**BUY_SETUP)
    assert run(conn) == 1
    position = dict(conn.writes)["position"]
    assert position["side"] == "long" and position["entry"] == round(1.1 + 0.00005, 6)
    assert round(position["entry"] - position["stop"], 4) == 0.015 and round(position["target"] - position["entry"], 4) == 0.0225
    event = dict(conn.writes)["open_long"]
    assert event["position_id"] == 42 and event["score"] == 2.05 and event["components"]["hammer"] == 1.05


def test_holds_when_score_is_too_low():
    conn = Conn(patterns=[])
    assert run(conn, ind={"atr14": 0.01, "rsi14": 50.0}) == 0
    assert [w[0] for w in conn.writes] == ["hold"]


def test_same_candle_is_not_decided_twice():
    conn = Conn(decided=True, **BUY_SETUP)
    assert run(conn) == 0 and conn.writes == []


def test_ignores_timeframes_that_are_not_configured_and_short_history(monkeypatch):
    assert run(Conn(**BUY_SETUP), timeframe="M5") == 0
    assert run(Conn(**BUY_SETUP), s=series(n=20)) == 0
    assert run(Conn(**BUY_SETUP), ind={"atr14": None, "rsi14": 25.0}) == 0


def test_max_open_blocks_a_new_position():
    conn = Conn(open_count=3, **BUY_SETUP)
    assert run(conn) == 0
    held = dict(conn.writes)["hold"]
    assert held["blocked"] == "max_open" and "position" not in dict(conn.writes)


def open_position(side="long", entry=1.1000, stop=1.0850, target=1.1225, timeframe="H1", bars_ago=3):
    return {"position_id": 7, "side": side, "quantity": 1000, "entry_price": entry, "stop_price": stop,
            "target_price": target, "timeframe": timeframe, "opened_at": T - timedelta(hours=bars_ago)}


def test_stop_closes_the_position_with_a_negative_r_multiple():
    conn = Conn(position=open_position(), patterns=[])
    assert run(conn, s=series(last_low=1.080), ind={"atr14": 0.01, "rsi14": 50.0}) == 1
    closed = dict(conn.writes)["close_long"]
    assert closed["exit_reason"] == "stop" and closed["r_multiple"] < -1.0 and closed["pnl"] < 0


def test_target_closes_with_a_positive_outcome():
    conn = Conn(position=open_position(), patterns=[])
    run(conn, s=series(last_high=1.125), ind={"atr14": 0.01, "rsi14": 50.0})
    closed = dict(conn.writes)["close_long"]
    assert closed["exit_reason"] == "target" and closed["pnl"] > 0 and 0.9 < closed["r_multiple"] < 1.6


def test_time_stop_and_reversal_and_other_timeframe():
    quiet = {"atr14": 0.01, "rsi14": 50.0}
    old = Conn(position=open_position(bars_ago=39), patterns=[])      # more than 48 bars not reachable with 40 candles
    assert run(old, ind=quiet) == 0 and dict(old.writes).get("hold")
    monkey = ai._config
    ai._config = lambda: {**monkey(), "max_bars": 2}
    try:
        timed = Conn(position=open_position(bars_ago=5), patterns=[])
        run(timed, ind=quiet); assert dict(timed.writes)["close_long"]["exit_reason"] == "time"
    finally:
        ai._config = monkey
    star = [{"pattern_type": "shooting_star", "confidence": 0.7, "details": {"trend_context": "with_setup"}}]
    reverse = Conn(position=open_position(bars_ago=2), patterns=star)
    run(reverse, ind={"atr14": 0.01, "rsi14": 75.0}); assert dict(reverse.writes)["close_long"]["exit_reason"] == "reversal"
    other = Conn(position=open_position(timeframe="M15"), patterns=[])
    assert run(other, ind=quiet) == 0 and other.writes == []


def test_stop_is_at_or_beyond_entry_for_shorts():
    star = [{"pattern_type": "shooting_star", "confidence": 0.7, "details": {"trend_context": "with_setup"}}]
    conn = Conn(patterns=star)
    run(conn, ind={"atr14": 0.01, "rsi14": 75.0})
    p = dict(conn.writes)["position"]
    assert p["side"] == "short" and p["stop"] > p["entry"] > p["target"]
