"""Adds sign-up, per-user AI threshold and pair choice, cross pairs, and the security hardening to main.py and paper_ai.py.
Run from the project root (the folder that contains backend and frontend):   python patch_accounts_backend.py
Every change is checked first. If a piece of code is not where it should be, nothing is written and the script says which.
Already-applied changes are skipped, so it is safe to run twice. A backup (.bak) is kept next to each file.
"""
import re
import sys
from pathlib import Path

def load(path):
    p = Path(path)
    if not p.exists():
        sys.exit(f"Cannot find {path}. Run this from the project root.")
    return p, p.read_text(encoding="utf-8")

def apply(text, label, old, new, marker, problems, regex=False):
    if marker in text:
        print(f"  skip   {label} (already applied)")
        return text
    found = len(re.findall(old, text)) if regex else text.count(old)
    if found != 1:
        problems.append(f"{label}: expected to find the original code once, found {found}")
        return text
    print(f"  apply  {label}")
    return re.sub(old, lambda _m: new, text, count=1) if regex else text.replace(old, new, 1)

def finish(path, original, text, problems):
    if problems:
        print("\nNOTHING WAS WRITTEN to " + str(path) + ". Fix these first:")
        for item in problems:
            print("  - " + item)
        return False
    if text != original:
        backup = Path(str(path) + ".bak")
        if not backup.exists():
            backup.write_text(original, encoding="utf-8")
        Path(path).write_text(text, encoding="utf-8")
        print(f"Saved {path} (backup: {backup.name})")
    else:
        print(f"{path} already up to date")
    return True

def commit(items):
    """Writes every file or none of them, so main.py and paper_ai.py never end up out of step."""
    bad = [(str(path), problems) for path, _o, _t, problems in items if problems]
    if bad:
        print("\nNOTHING WAS WRITTEN. Fix these first:")
        for name, problems in bad:
            for item in problems:
                print(f"  - {name}: {item}")
        return False
    for path, original, text, _p in items:
        if text != original:
            backup = Path(str(path) + ".bak")
            if not backup.exists():
                backup.write_text(original, encoding="utf-8")
            Path(path).write_text(text, encoding="utf-8")
            print(f"Saved {path} (backup: {backup.name})")
        else:
            print(f"{path} already up to date")
    return True


BLOCKS = {'paper_ai_update': 'class PaperAiUpdate(BaseModel):\n    enabled: bool | None = None\n    timeframes: list[Literal["M15", "M30", "H1", "H4", "D1"]] | None = Field(default=None, max_length=5)\n    min_score: float | None = Field(default=None, ge=0.5, le=3.0, allow_inf_nan=False)\n    pairs: list[str] | None = Field(default=None, max_length=12)\n\n\n', 'position_payload': 'def paper_position_payload(row: object, rates: dict[str, float | None] | None = None) -> dict[str, object]:\n    position = dict(row)\n    entry = float(position["entry_price"])\n    mark = float(position["mark_price"])\n    quantity = float(position["quantity"])\n    direction = 1 if position["side"] == "long" else -1\n    symbol = str(position["symbol"])\n    if is_cross(symbol):  # profit is in the quote currency, so it needs that currency\'s dollar rate\n        rate = (rates or {}).get(symbol.partition("/")[2])\n        convert = (lambda price: rate) if rate else (lambda price: 0.0)  # no rate stored: show 0 rather than a wrong number\n    else:\n        convert = lambda price: usd_factor(symbol, price)\n    position["unrealized_pnl"] = round((mark - entry) * quantity * direction * convert(mark), 2) if position["closed_at"] is None else 0.0\n    if position["exit_price"] is None:\n        position["realized_pnl"] = None\n    elif position.get("pnl_usd") is not None:  # stored in dollars when the position closed\n        position["realized_pnl"] = round(float(position["pnl_usd"]), 2)\n    else:\n        position["realized_pnl"] = round((float(position["exit_price"]) - entry) * quantity * direction * usd_factor(symbol, float(position["exit_price"])), 2)\n    position.pop("pnl_usd", None)\n    return position\n\n\n', 'ai_endpoints': '@app.get("/api/simulation/ai")\ndef get_paper_ai(current_user: Annotated[dict[str, object], Depends(get_current_user)], connection: Annotated[Connection, Depends(get_db)]) -> dict[str, object]:\n    config = paper_ai_config()\n    user_id = int(current_user["user_id"])\n    setting = connection.execute(text("SELECT enabled, timeframes, min_score, pairs FROM paper_ai_settings WHERE user_id = :user_id"), {"user_id": user_id}).mappings().one_or_none()\n    available = config["timeframes"]\n    saved = str(setting["timeframes"]).split(",") if setting else available\n    watched = list(connection.execute(text("SELECT symbol FROM currency_pairs WHERE enabled = TRUE ORDER BY symbol")).scalars())\n    max_pairs = int(config["max_pairs"])\n    custom = bool(setting and setting["pairs"])\n    chosen = [symbol for symbol in str(setting["pairs"]).split(",") if symbol in watched] if custom else watched[:max_pairs]\n    pool = connection.execute(text("""SELECT COUNT(*) AS observations,\n        COALESCE(AVG(CASE WHEN outcome_pnl > 0 THEN 1.0 ELSE 0.0 END), 0) AS win_rate\n        FROM shared_ai_trade_events WHERE outcome_pnl IS NOT NULL""")).mappings().one()\n    own = connection.execute(text("""SELECT COALESCE(SUM(event.outcome_pnl), 0) FROM shared_ai_trade_events AS event\n        JOIN paper_accounts AS account ON account.account_id = event.account_id\n        WHERE account.user_id = :user_id AND event.outcome_pnl IS NOT NULL"""), {"user_id": user_id}).scalar_one()\n    return {"enabled": bool(setting and setting["enabled"]), "timeframes": [tf for tf in available if tf in saved],\n            "available_timeframes": available,\n            "min_score": float(setting["min_score"]) if setting and setting["min_score"] is not None else float(config["min_score"]),\n            "default_min_score": float(config["min_score"]), "pairs": chosen, "pairs_custom": custom,\n            "max_pairs": max_pairs, "watched_pairs": watched,\n            # Only anonymous totals are pooled across users. The money shown is this user\'s own.\n            "shared_learning": {"observations": int(pool["observations"]), "win_rate": round(float(pool["win_rate"]) * 100, 2),\n                                "net_pnl": round(float(own), 2), "strategy_version": STRATEGY_VERSION}}\n\n\n@app.put("/api/simulation/ai")\ndef set_paper_ai(body: PaperAiUpdate, current_user: Annotated[dict[str, object], Depends(get_current_user)], connection: Annotated[Connection, Depends(get_db)]) -> dict[str, object]:\n    if body.enabled is None and body.timeframes is None and body.min_score is None and body.pairs is None:\n        raise HTTPException(status_code=422, detail="Send at least one setting to change.")\n    config = paper_ai_config()\n    available = config["timeframes"]\n    chosen = None\n    if body.timeframes is not None:\n        chosen = [tf for tf in available if tf in body.timeframes]\n        if not chosen or len(chosen) != len(set(body.timeframes)):\n            raise HTTPException(status_code=422, detail=f"Choose at least one of: {\', \'.join(available)}.")\n    chosen_pairs = None\n    if body.pairs is not None:\n        watched = set(connection.execute(text("SELECT symbol FROM currency_pairs WHERE enabled = TRUE")).scalars())\n        wanted = list(dict.fromkeys(symbol.strip().upper() for symbol in body.pairs))\n        not_watched = [symbol for symbol in wanted if symbol not in watched]\n        if not_watched:\n            raise HTTPException(status_code=422, detail=f"These pairs are not watched yet: {\', \'.join(not_watched)}. An administrator can add them in Settings.")\n        if not 1 <= len(wanted) <= int(config["max_pairs"]):\n            raise HTTPException(status_code=422, detail=f"Choose between 1 and {int(config[\'max_pairs\'])} pairs so the AI stays focused.")\n        chosen_pairs = ",".join(sorted(wanted))\n    score = None if body.min_score is None else round(round(body.min_score * 20) / 20, 2)  # steps of 0.05\n    user_id = int(current_user["user_id"])\n    connection.execute(text("INSERT INTO paper_accounts (user_id) VALUES (:user_id) ON CONFLICT (user_id) DO NOTHING"), {"user_id": user_id})\n    row = connection.execute(text("""INSERT INTO paper_ai_settings (user_id, enabled, timeframes, min_score, pairs, updated_at)\n        VALUES (:user_id, COALESCE(CAST(:enabled AS boolean), FALSE), COALESCE(CAST(:timeframes AS text), :default_timeframes),\n                CAST(:min_score AS numeric), COALESCE(CAST(:pairs AS text), \'\'), now())\n        ON CONFLICT (user_id) DO UPDATE SET enabled = COALESCE(CAST(:enabled AS boolean), paper_ai_settings.enabled),\n            timeframes = COALESCE(CAST(:timeframes AS text), paper_ai_settings.timeframes),\n            min_score = COALESCE(CAST(:min_score AS numeric), paper_ai_settings.min_score),\n            pairs = COALESCE(CAST(:pairs AS text), paper_ai_settings.pairs), updated_at = now()\n        RETURNING enabled, timeframes, min_score, pairs"""),\n        {"user_id": user_id, "enabled": body.enabled, "timeframes": ",".join(chosen) if chosen else None,\n         "default_timeframes": ",".join(available), "min_score": score, "pairs": chosen_pairs}).mappings().one()\n    connection.commit()\n    return {"enabled": bool(row["enabled"]), "timeframes": [tf for tf in available if tf in str(row["timeframes"]).split(",")],\n            "min_score": float(row["min_score"]) if row["min_score"] is not None else float(config["min_score"]),\n            "pairs": [symbol for symbol in str(row["pairs"]).split(",") if symbol]}\n\n\n', 'performance': '@app.get("/api/simulation/ai/performance")\ndef get_ai_performance(\n    current_user: Annotated[dict[str, object], Depends(get_current_user)],\n    connection: Annotated[Connection, Depends(get_db)],\n) -> dict[str, list[dict[str, object]]]:\n    # Only this user\'s own closed trades of the scored strategies. Other users\' results are never shown.\n    trades = """WITH trades AS (\n        SELECT event.timeframe, event.action, event.features, event.outcome_pnl,\n               (event.features->>\'r_multiple\')::numeric AS r\n        FROM shared_ai_trade_events AS event\n        JOIN paper_accounts AS account ON account.account_id = event.account_id\n        WHERE account.user_id = :user_id AND event.action IN (\'open_long\', \'open_short\')\n          AND event.strategy_version LIKE \'scored-%\' AND event.features->>\'r_multiple\' IS NOT NULL)"""\n    stats = """COUNT(*) AS trades, AVG(CASE WHEN r > 0 THEN 1.0 ELSE 0.0 END) AS win_rate,\n               AVG(r) AS avg_r, COALESCE(SUM(outcome_pnl), 0) AS net_pnl"""\n    params = {"user_id": int(current_user["user_id"])}\n\n    def shape(rows: object) -> list[dict[str, object]]:\n        return [{"label": row["label"], "trades": int(row["trades"]), "win_rate": round(float(row["win_rate"]) * 100, 1),\n                 "avg_r": round(float(row["avg_r"]), 3), "net_pnl": round(float(row["net_pnl"]), 2)} for row in rows]\n\n    by_timeframe = connection.execute(text(f"{trades} SELECT timeframe AS label, {stats} FROM trades GROUP BY timeframe ORDER BY timeframe"), params).mappings().all()\n    by_exit = connection.execute(text(f"{trades} SELECT COALESCE(features->>\'exit_reason\', \'unknown\') AS label, {stats} FROM trades GROUP BY 1 ORDER BY 2 DESC"), params).mappings().all()\n    by_signal = connection.execute(text(f"""{trades}\n        SELECT component.key AS label, {stats}\n        FROM trades, LATERAL jsonb_each_text(trades.features->\'components\') AS component(key, value)\n        WHERE (component.value::numeric > 0 AND trades.action = \'open_long\')\n           OR (component.value::numeric < 0 AND trades.action = \'open_short\')\n        GROUP BY component.key ORDER BY 2 DESC"""), params).mappings().all()\n    return {"by_timeframe": shape(by_timeframe), "by_signal": shape(by_signal), "by_exit": shape(by_exit)}\n\n\n', 'catalog_put': '@app.put("/api/market/catalog/{instrument}")\ndef set_catalog_pair(\n    instrument: str,\n    body: PairToggle,\n    _: Annotated[dict[str, object], Depends(require_admin)],\n    connection: Annotated[Connection, Depends(get_db)],\n) -> dict[str, object]:\n    symbol = instrument.replace("_", "/").upper()\n    if symbol not in BY_SYMBOL:\n        raise HTTPException(status_code=404, detail="That pair is not in the supported list.")\n    if body.enabled:\n        needed = BY_SYMBOL[symbol].get("requires")\n        if needed and not connection.execute(text("SELECT 1 FROM currency_pairs WHERE symbol = :symbol AND enabled = TRUE"), {"symbol": needed}).first():\n            raise HTTPException(status_code=409, detail=f"Watch {needed} first. It is needed to show {symbol} profit in dollars.")\n        try:  # only enable a pair the data provider can actually supply\n            with BiquoteProvider() as provider:\n                provider.fetch_candles(symbol, "H1", 2)\n        except BiquoteApiError as exc:\n            raise HTTPException(status_code=422, detail=f"{symbol} cannot be added right now: {exc}") from exc\n        base, quote = split_symbol(symbol)\n        connection.execute(text("""INSERT INTO currency_pairs (symbol, base_currency, quote_currency, enabled)\n            VALUES (:symbol, :base, :quote, TRUE) ON CONFLICT (symbol) DO UPDATE SET enabled = TRUE"""),\n            {"symbol": symbol, "base": base, "quote": quote})\n    else:\n        dependents = [item["symbol"] for item in CATALOG if item.get("requires") == symbol]\n        if dependents:\n            active = connection.execute(text("SELECT symbol FROM currency_pairs WHERE enabled = TRUE AND symbol = ANY(CAST(:dependents AS text[]))"), {"dependents": dependents}).scalars().all()\n            if active:\n                raise HTTPException(status_code=409, detail=f"{\', \'.join(active)} needs {symbol} to show profit in dollars. Stop watching it first.")\n        open_positions = connection.execute(text("SELECT COUNT(*) FROM simulated_positions WHERE symbol = :symbol AND closed_at IS NULL"), {"symbol": symbol}).scalar_one()\n        if int(open_positions):\n            raise HTTPException(status_code=409, detail=f"{symbol} has open paper positions. Let them close first.")\n        connection.execute(text("SELECT 1 FROM currency_pairs WHERE enabled = TRUE FOR UPDATE"))  # a second admin request waits here, then sees the first one\'s result\n        others = connection.execute(text("SELECT COUNT(*) FROM currency_pairs WHERE enabled = TRUE AND symbol <> :symbol"), {"symbol": symbol}).scalar_one()\n        if not int(others):\n            raise HTTPException(status_code=409, detail="Keep at least one pair watched.")\n        connection.execute(text("UPDATE currency_pairs SET enabled = FALSE WHERE symbol = :symbol"), {"symbol": symbol})\n    connection.commit()\n    return {"symbol": symbol, "enabled": body.enabled}\n'}

def block(text, label, pattern, new, marker, problems):
    """Replaces the whole top-level definition that matches `pattern` (up to the next top-level definition)."""
    if marker in text:
        print(f"  skip   {label} (already applied)")
        return text
    found = list(re.finditer(pattern, text, re.M | re.S))
    if len(found) != 1:
        problems.append(f"{label}: expected to find the original code once, found {len(found)}")
        return text
    print(f"  apply  {label}")
    return text[:found[0].start()] + new + text[found[0].end():]

def in_function(text, label, name, old, new, marker, problems):
    """Replaces `old` with `new` only inside the function called `name`."""
    start = text.find(f"def {name}(")
    if start < 0:
        problems.append(f"{label}: function {name} not found")
        return text
    nxt = [i for i in (text.find("\n@app", start + 1), text.find("\ndef ", start + 1)) if i > 0]
    end = min(nxt) if nxt else len(text)
    chunk = text[start:end]
    if marker in chunk:
        print(f"  skip   {label} (already applied)")
        return text
    if chunk.count(old) != 1:
        problems.append(f"{label}: expected one match inside {name}, found {chunk.count(old)}")
        return text
    print(f"  apply  {label}")
    return text[:start] + chunk.replace(old, new, 1) + text[end:]

NEXT_TOP = r"(?=^(?:class |@app|def |app\.|install_|[A-Za-z_]+ = ))"
results = []
path, original = load("backend/app/main.py")
text, problems = original, []
def a(label, old, new, marker, regex=False):
    global text
    text = apply(text, label, old, new, marker, problems, regex)

# ---- imports and app setup
a("currency import", "from app.currency import usd_factor", "from app.currency import is_cross, quote_usd_rate, usd_factor", "from app.currency import is_cross, quote_usd_rate, usd_factor")
a("security imports", "from app.currency import is_cross, quote_usd_rate, usd_factor",
  "from app.currency import is_cross, quote_usd_rate, usd_factor\nfrom app.auth_routes import admin_router, router as auth_router\nfrom app.web_security import api_docs_settings, install as install_web_security",
  "from app.auth_routes import admin_router")
docs_line = re.search(r"^app = FastAPI\(([^\n]*)\)$", text, re.M)
if "api_docs_settings()" in text:
    print("  skip   API docs off in production (already applied)")
elif docs_line is None:
    problems.append("API docs off in production: could not find the app = FastAPI(...) line")
else:
    print("  apply  API docs off in production")
    text = text[:docs_line.start()] + "app = FastAPI(" + docs_line.group(1) + ", **api_docs_settings())" + text[docs_line.end():]
a("CORS methods", r'allow_methods=\["\*"\]', 'allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"]', 'allow_methods=["GET", "POST"', regex=True)
a("CORS headers", r'allow_headers=\["\*"\]', 'allow_headers=["Authorization", "Content-Type"]', 'allow_headers=["Authorization"', regex=True)
a("hardening and auth routes", "class LoginRequest(BaseModel):",
  "install_web_security(app)\napp.include_router(auth_router)\napp.include_router(admin_router)\n\n\nclass LoginRequest(BaseModel):", "install_web_security(app)")
text = block(text, "old sign-in endpoint removed", r'^@app\.post\("/api/auth/login"\)\n.*?(?=^@app\.get\("/api/auth/me"\))', "",
             "@app.get(\"/api/auth/me\")\ndef __never__", problems) if '@app.post("/api/auth/login")' in text else text
# ---- per-user AI settings, pairs, positions, performance, catalog
text = block(text, "AI settings model", r"^class PaperAiUpdate\(BaseModel\):\n.*?" + NEXT_TOP, BLOCKS["paper_ai_update"], "min_score: float | None = Field", problems)
text = block(text, "position dollars (including crosses)", r"^def paper_position_payload\(row: object[^\n]*\n.*?" + NEXT_TOP, BLOCKS["position_payload"], "rates: dict[str, float | None] | None = None", problems)
a("position dollar column", "position.opened_by, position.timeframe, position.stop_price, position.target_price, position.exit_reason,",
  "position.opened_by, position.timeframe, position.stop_price, position.target_price, position.exit_reason, position.pnl_usd,", "position.exit_reason, position.pnl_usd,")
a("conversion rates for open crosses", "positions = [paper_position_payload(row) for row in rows]",
  "rows = list(rows)\n    rates = {quote: quote_usd_rate(connection, quote) for quote in {split_symbol(row[\"symbol\"])[1] for row in rows if row[\"closed_at\"] is None and is_cross(row[\"symbol\"])}}\n    positions = [paper_position_payload(row, rates) for row in rows]",
  "positions = [paper_position_payload(row, rates) for row in rows]")
text = block(text, "AI settings endpoints", r'^@app\.get\("/api/simulation/ai"\)\n.*?(?=^@app\.get\("/api/simulation/ai/decisions"\))', BLOCKS["ai_endpoints"], "pairs_custom", problems)
text = block(text, "performance shows only your own trades", r'^@app\.get\("/api/simulation/ai/performance"\)\n.*?(?=^@app)', BLOCKS["performance"], "Only this user's own closed trades", problems)
text = block(text, "pair list with conversion dependencies", r'^@app\.put\("/api/market/catalog/\{instrument\}"\)\n.*?(?=^@app|\Z)', BLOCKS["catalog_put"], "needed = BY_SYMBOL[symbol].get(\"requires\")", problems)
# ---- who may do what
for func in ("run_backtest", "deposit_paper_funds", "set_auto_topup"):
    text = in_function(text, f"{func} open to every signed-in user", func, "Depends(require_data_editor)", "Depends(get_current_user)", "Depends(get_current_user)", problems)
text = in_function(text, "server settings for administrators only", "system_sources", "Depends(get_current_user)", "Depends(require_admin)", "Depends(require_admin)", problems)
a("database health for administrators only", r"def database_health\(connection:", "def database_health(_: Annotated[dict[str, object], Depends(require_admin)], connection:", "def database_health(_: Annotated", regex=True)
a("backtest on cross pairs", "usd = lambda price: usd_factor(body.symbol, price)",
  "cross_rate = quote_usd_rate(connection, split_symbol(body.symbol)[1]) if is_cross(body.symbol) else None\n    if is_cross(body.symbol) and cross_rate is None:\n        raise HTTPException(status_code=422, detail=\"Watch the pair that converts this currency to dollars first.\")\n    usd = lambda price: cross_rate if cross_rate is not None else usd_factor(body.symbol, price)",
  "cross_rate = quote_usd_rate")
# the assessments page uses this user's own threshold
text = in_function(text, "assessments use your threshold (signature)", "get_assessments", "_: Annotated[dict[str, object], Depends(get_current_user)],", "current_user: Annotated[dict[str, object], Depends(get_current_user)],", "current_user: Annotated", problems)
text = in_function(text, "assessments use your threshold (value)", "get_assessments", "config = paper_ai_config()",
  "config = paper_ai_config()\n    threshold = float(connection.execute(text(\"SELECT COALESCE((SELECT min_score FROM paper_ai_settings WHERE user_id = :user_id), :default)\"), {\"user_id\": int(current_user[\"user_id\"]), \"default\": config[\"min_score\"]}).scalar_one())", "threshold = float(", problems)
text = in_function(text, "assessments decision", "get_assessments", 'decide(result["score"], config["min_score"])', 'decide(result["score"], threshold)', 'decide(result["score"], threshold)', problems)
text = in_function(text, "assessments minimum", "get_assessments", '"min_score": config["min_score"],', '"min_score": threshold,', '"min_score": threshold,', problems)
results.append((path, original, text, problems))

# ---------------------------------------------------------------- paper_ai.py
print("paper_ai.py")
path2, original2 = load("backend/app/paper_ai.py")
text, problems = original2, []
a("dollar conversion import", "from app.currency import usd_factor", "from app.currency import usd_factor, usd_value", "usd_value")
a("pair limit setting", '"min_balance": number("PAPER_AI_MIN_BALANCE", "100"),',
  '"min_balance": number("PAPER_AI_MIN_BALANCE", "100"),\n        "max_pairs": int(number("PAPER_AI_MAX_PAIRS", "4")),', '"max_pairs": int(number')
a("each user's pairs and threshold",
  r'(?s)    wanted = \{int\(value\) for value in connection\.execute\(text\(.*?if int\(account\) in wanted\]\n',
  '''    default_pairs = connection.execute(text("SELECT symbol FROM currency_pairs WHERE enabled = TRUE ORDER BY symbol LIMIT :n"), {"n": int(config["max_pairs"])}).scalars().all()
    wanted = {int(row[0]): float(row[1]) for row in connection.execute(text(
        """SELECT account.account_id, COALESCE(setting.min_score, :default_score) FROM paper_accounts AS account
           JOIN paper_ai_settings AS setting ON setting.user_id = account.user_id
           WHERE setting.enabled AND :timeframe = ANY(string_to_array(setting.timeframes, ','))
             AND ((setting.pairs = '' AND :symbol = ANY(CAST(:defaults AS text[])))
                  OR (setting.pairs <> '' AND :symbol = ANY(string_to_array(setting.pairs, ','))))"""),
        {"timeframe": timeframe, "symbol": symbol, "defaults": list(default_pairs), "default_score": config["min_score"]})}
    accounts = [account for account in accounts if int(account) in wanted]
''', "default_pairs = connection.execute", regex=True)
a("threshold per account", "for account_id in (int(a) for a in accounts):\n",
  "for account_id in (int(a) for a in accounts):\n        threshold = wanted[account_id]  # each user picks their own\n        decision = decide(result[\"score\"], threshold)\n        record[\"decision\"], record[\"min_score\"] = decision, threshold\n",
  "threshold = wanted[account_id]")
a("dollar profit for every pair", r'pnl = round\(\(exit_price - entry\) \* direction \* float\(position\["quantity"\]\)\s*\* usd_factor\(position\["symbol"\], exit_price\), 2\)',
  '''pnl = usd_value(connection, position["symbol"], (exit_price - entry) * direction * float(position["quantity"]), exit_price)
    connection.execute(text("UPDATE simulated_positions SET pnl_usd = :pnl WHERE position_id = :position_id"), {"pnl": pnl, "position_id": position["position_id"]})''',
  "SET pnl_usd = :pnl", regex=True)
results.append((path2, original2, text, problems))
sys.exit(0 if commit(results) else 1)
