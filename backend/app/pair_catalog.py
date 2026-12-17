"""Pairs the Watched pairs list offers.

Majors (all contain USD): share of global FX turnover is from the BIS Triennial Survey for April 2025, published
30 September 2025. The BIS publishes it every three years, so there is no newer ranking.
Crosses (no USD): popular with traders. Their profit is converted to dollars with the live rate of the pair
named in `requires`, so that pair has to be watched too.
"""
from __future__ import annotations

# the pair whose price converts a profit in this currency into dollars
CONVERSION_PAIR = {"JPY": "USD/JPY", "GBP": "GBP/USD", "CHF": "USD/CHF", "AUD": "AUD/USD",
                   "CAD": "USD/CAD", "NZD": "NZD/USD", "EUR": "EUR/USD"}

MAJORS: list[dict[str, str]] = [
    {"symbol": "EUR/USD", "group": "Major", "note": "Most traded pair in the world, about 21% of global turnover"},
    {"symbol": "USD/JPY", "group": "Major", "note": "About 14% of turnover, driven by yen interest-rate and safe-haven flows"},
    {"symbol": "GBP/USD", "group": "Major", "note": "About 8% of turnover, often called cable"},
    {"symbol": "USD/CAD", "group": "Major", "note": "About 5% of turnover, moves with oil prices"},
    {"symbol": "AUD/USD", "group": "Major", "note": "About 5% of turnover, tied to commodities and China"},
    {"symbol": "USD/CHF", "group": "Major", "note": "About 5% of turnover and rising, the franc is a safe-haven currency"},
    {"symbol": "NZD/USD", "group": "Major", "note": "A common major but a small share of turnover, so spreads can be wider"},
]
CROSSES: list[dict[str, str]] = [
    {"symbol": "EUR/GBP", "group": "Cross", "note": "Euro against sterling, usually calmer than the dollar pairs"},
    {"symbol": "EUR/JPY", "group": "Cross", "note": "A popular yen cross, moves with global risk appetite"},
    {"symbol": "GBP/JPY", "group": "Cross", "note": "Volatile, often with large daily ranges"},
    {"symbol": "EUR/CHF", "group": "Cross", "note": "Franc cross, tends to move in a narrow range"},
    {"symbol": "AUD/JPY", "group": "Cross", "note": "A classic risk-sentiment pair"},
    {"symbol": "EUR/AUD", "group": "Cross", "note": "Euro against the Australian dollar"},
]


def split(symbol: str) -> tuple[str, str]:
    base, _, quote = symbol.partition("/")
    return base, quote


def required_pair(symbol: str) -> str | None:
    """The pair that must be watched so profit on `symbol` can be shown in dollars (None for pairs with USD)."""
    base, quote = split(symbol)
    if "USD" in (base, quote):
        return None
    return CONVERSION_PAIR.get(quote)


CATALOG: list[dict[str, str]] = [
    {**item, **({"requires": required_pair(item["symbol"])} if required_pair(item["symbol"]) else {})}
    for item in MAJORS + CROSSES
]
BY_SYMBOL = {item["symbol"]: item for item in CATALOG}
