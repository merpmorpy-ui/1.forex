"""Paper account money: cash balance, deposits, automatic top-ups.

cash balance = starting balance + money added + profit and loss of closed positions (in US dollars).
Open positions are not in the cash balance. Equity adds their unrealized profit on top.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, text

# Same conversion as app.currency.usd_factor: pairs starting with USD (USD/JPY, USD/CAD, USD/CHF) are divided by price.
REALIZED_SQL = """SELECT COALESCE(SUM(COALESCE(pnl_usd,
        (exit_price - entry_price) * CASE WHEN side = 'long' THEN 1 ELSE -1 END * quantity
        * CASE WHEN symbol LIKE 'USD/%' THEN 1.0 / exit_price ELSE 1.0 END)), 0)
    FROM simulated_positions WHERE account_id = :account_id AND closed_at IS NOT NULL"""
# pnl_usd is stored when the AI closes a position (it is exact for cross pairs too).
# Older rows have no pnl_usd, so they fall back to the formula, which is exact for pairs that contain USD.


def account_cash(connection: Connection, account_id: int) -> dict[str, float]:
    starting = connection.execute(text("SELECT starting_balance FROM paper_accounts WHERE account_id = :a"), {"a": account_id}).scalar_one()
    deposits = connection.execute(text("SELECT COALESCE(SUM(amount), 0) FROM paper_account_deposits WHERE account_id = :a"), {"a": account_id}).scalar_one()
    realized = connection.execute(text(REALIZED_SQL), {"account_id": account_id}).scalar_one()
    starting, deposits, realized = float(starting), float(deposits), float(realized)
    return {"starting": starting, "deposits": round(deposits, 2), "realized": round(realized, 2),
            "balance": round(starting + deposits + realized, 2)}


def add_deposit(connection: Connection, account_id: int, amount: float, reason: str) -> float:
    """Records money added to the account. Returns the cash balance afterwards."""
    before = account_cash(connection, account_id)["balance"]
    connection.execute(text("""INSERT INTO paper_account_deposits (account_id, amount, reason, balance_before)
        VALUES (:account_id, :amount, :reason, :before)"""),
        {"account_id": account_id, "amount": round(amount, 2), "reason": reason, "before": before})
    return round(before + round(amount, 2), 2)


def ensure_funds(connection: Connection, account_id: int, min_balance: float) -> dict[str, Any]:
    """Called when the AI wants to open a position. Tops the account up first if automatic top-up is on and allowed.

    ok is False when the cash balance is still below min_balance, and the AI then skips the trade.
    """
    balance = account_cash(connection, account_id)["balance"]
    topped_up = 0.0
    setting = connection.execute(text("""SELECT auto_topup_enabled, auto_topup_below, auto_topup_to, auto_topup_limit
        FROM paper_accounts WHERE account_id = :a"""), {"a": account_id}).mappings().one()
    if setting["auto_topup_enabled"] and balance < float(setting["auto_topup_below"]):
        used = int(connection.execute(text("SELECT COUNT(*) FROM paper_account_deposits WHERE account_id = :a AND reason = 'auto'"),
                                      {"a": account_id}).scalar_one())
        if used < int(setting["auto_topup_limit"]):
            topped_up = round(float(setting["auto_topup_to"]) - balance, 2)
            if topped_up > 0:
                balance = add_deposit(connection, account_id, topped_up, "auto")
            else:
                topped_up = 0.0
    return {"balance": balance, "topped_up": topped_up, "ok": balance >= min_balance}
