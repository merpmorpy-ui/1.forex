"""P&L currency helpers. Paper accounts are measured in US dollars."""


def usd_factor(symbol: str, price: float) -> float:
    """Multiplier that turns a profit measured in the pair's quote currency into US dollars.

    EUR/USD, GBP/USD, AUD/USD: the quote is already USD, so 1. USD/JPY: the profit is in yen, and one dollar
    buys `price` yen, so divide by the price. Cross pairs (EUR/GBP and similar) would need a separate
    quote/USD rate and are not converted here; none of the default pairs is a cross.
    """
    base, _, quote = symbol.upper().partition("/")
    if quote == "USD":
        return 1.0
    if base == "USD" and price > 0:
        return 1.0 / price
    return 1.0
