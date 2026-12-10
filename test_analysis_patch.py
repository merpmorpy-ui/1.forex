import sys, types
try:
    import sqlalchemy  # noqa
except ImportError:  # minimal stand-in so the pure logic can be exercised offline
    m = types.ModuleType("sqlalchemy"); m.Connection = object; m.text = lambda s: s; sys.modules["sqlalchemy"] = m

from datetime import datetime, timezone, timedelta
import pytest
from app import indicators, market_structure as ms, analysis_runner as ar

HAMMER = [{"open": 1.00, "high": 1.001, "low": 0.90, "close": 0.999}]  # long lower wick, tiny body


def hammer_ctx(prior):
    out = ms.detect_candle_patterns(HAMMER, prior)
    return {p["pattern_type"]: p["details"] for p in out}


def test_pattern_context():
    assert hammer_ctx("downtrend")["hammer"]["trend_context"] == "with_setup"
    assert hammer_ctx("uptrend")["hammer"]["trend_context"] == "no_setup"
    assert hammer_ctx(None)["hammer"]["trend_context"] == "unknown"
    assert hammer_ctx("insufficient_data")["hammer"]["prior_regime"] == "insufficient_data"
    doji = ms.detect_candle_patterns([{"open": 1.0, "high": 1.05, "low": 0.95, "close": 1.001}], "uptrend")
    assert doji[0]["details"]["trend_context"] == "neutral"


def test_confidence_unchanged_by_context():
    a = ms.detect_candle_patterns(HAMMER, None)[0]["confidence"]
    b = ms.detect_candle_patterns(HAMMER, "downtrend")[0]["confidence"]
    assert a == b


def test_regime_reuses_indicators(monkeypatch):
    monkeypatch.setattr(ms, "calculate_indicators", lambda c: pytest.fail("recomputed"))
    r = ms.classify_market_regime([{}], {"ema12": 1.3, "ema26": 1.0, "atr14": 0.5})
    assert r["regime_type"] == "uptrend"


@pytest.mark.parametrize("raw", [{"indicator": "rsi14", "operator": "below"},          # no threshold
                                 {"indicator": "rsi14", "operator": "x", "threshold": 1},
                                 {"indicator": "rsi14", "operator": "below", "threshold": "nan"},
                                 {"indicator": "rsi14", "operator": "below", "threshold": "abc"},
                                 {"operator": "below", "threshold": 1}, "[1,2]", "not json"])
def test_bad_config_raises_handled_errors(raw):
    with pytest.raises((KeyError, TypeError, ValueError)):
        ar._parse_instruction_config(raw)


def test_good_config():
    assert ar._parse_instruction_config('{"indicator":"rsi14","operator":"below","threshold":30}')["threshold"] == 30


class Res:
    def __init__(self, v): self.v = v
    def scalar(self): return self.v
    def mappings(self): return self
    def one_or_none(self): return self.v


class Conn:
    def __init__(self, last=None, previous=None): self.last, self.previous, self.writes = last, previous, []
    def execute(self, sql, params=None):
        s = str(sql)
        if "MAX(candle_time)" in s: return Res(self.last)
        if "SELECT candle_time, regime_type" in s: return Res(self.previous)
        self.writes.append((s.split()[2], params)); return Res(None)


T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
TIMES = [T0 + timedelta(hours=i) for i in range(10)]


def test_backfill_indexes(monkeypatch):
    assert ar._indexes_to_analyze(Conn(last=None), 1, "H1", TIMES) == [9]            # first run: newest only
    assert ar._indexes_to_analyze(Conn(last=TIMES[9]), 1, "H1", TIMES) == [9]        # up to date: refresh newest
    assert ar._indexes_to_analyze(Conn(last=TIMES[6]), 1, "H1", TIMES) == [7, 8, 9]  # missed candles
    monkeypatch.setenv("ANALYSIS_BACKFILL_MAX", "2")
    assert ar._indexes_to_analyze(Conn(last=TIMES[6]), 1, "H1", TIMES) == [8, 9]     # capped to most recent


def run(previous, current_stub, prior_time=None):
    indicators.STUB = {"latest": current_stub}
    ms.calculate_indicators = lambda c: indicators.STUB
    conn = Conn(previous=previous)
    ar._analyze_candle(conn, 1, "H1", TIMES[5], prior_time, HAMMER)
    regime_write = next(p for s, p in conn.writes if s == "market_regimes")
    import json
    return json.loads(regime_write["details"]), conn


UP = {"ema12": 1.3, "ema26": 1.0, "atr14": 0.5}


def test_shift_detected():
    d, _ = run({"candle_time": TIMES[4], "regime_type": "ranging"}, UP, TIMES[4])
    assert d["shift"] == "ranging->uptrend" and d["previous_regime"] == "ranging"


def test_no_shift_when_same():
    d, _ = run({"candle_time": TIMES[4], "regime_type": "uptrend"}, UP, TIMES[4])
    assert "shift" not in d and d["previous_regime"] == "uptrend"


def test_first_ever_regime_has_no_shift_fields():
    d, _ = run(None, UP)
    assert "shift" not in d and "previous_regime" not in d


def test_pattern_gets_prior_regime_from_stored_row():
    import json
    _, conn = run({"candle_time": TIMES[4], "regime_type": "downtrend"}, UP, TIMES[4])
    rows = {p["pattern_type"]: json.loads(p["details"]) for s, p in conn.writes if s == "detected_patterns"}
    assert rows["hammer"]["trend_context"] == "with_setup" and rows["doji"]["trend_context"] == "neutral"
