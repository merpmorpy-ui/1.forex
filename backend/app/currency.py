"""P&L currency helpers. Paper accounts are measured in US dollars."""
from __future__ import annotations

from typing import Any


def usd_factor(symbol: str, price: float) -> float:
    """Multiplier that turns a profit measured in the pair's quote currency into US dollars, for pairs that
    contain USD. EUR/USD, GBP/USD, AUD/USD: the quote is USD, so 1. USD/JPY, USD/CAD, USD/CHF: the profit is
    in the quote currency and one dollar buys `price` of it, so divide by the price. Cross pairs (EUR/GBP,
    EUR/JPY...) need a live rate: use usd_value() for those."""
    base, _, quote = symbol.upper().partition("/")
    if quote == "USD":
        return 1.0
    if base == "USD" and price > 0:
        return 1.0 / price
    return 1.0


def is_cross(symbol: str) -> bool:
    base, _, quote = symbol.upper().partition("/")
    return "USD" not in (base, quote)


def quote_usd_rate(connection: Any, currency: str) -> float | None:
    """US dollars per one unit of `currency`, from the newest stored candle of {currency}/USD or USD/{currency}."""
    from sqlalchemy import text

    if currency == "USD":
        return 1.0
    for symbol, invert in ((f"{currency}/USD", False), (f"USD/{currency}", True)):
        price = connection.execute(text("""SELECT candle.close FROM market_data AS candle
            JOIN currency_pairs AS pair ON pair.pair_id = candle.pair_id
            WHERE pair.symbol = :symbol AND candle.is_final = TRUE ORDER BY candle.candle_time DESC LIMIT 1"""),
            {"symbol": symbol}).scalar()
        if price:
            return 1.0 / float(price) if invert else float(price)
    return None


def usd_value(connection: Any, symbol: str, pnl_quote: float, price: float) -> float:
    """A profit measured in the pair's quote currency, in US dollars, for any pair including crosses."""
    if not is_cross(symbol):
        return round(pnl_quote * usd_factor(symbol, price), 2)
    quote = symbol.upper().partition("/")[2]
    rate = quote_usd_rate(connection, quote)
    if rate is None:
        raise ValueError(f"No {quote}/USD price is stored, so profit on {symbol} cannot be converted to dollars.")
    return round(pnl_quote * rate, 2)
