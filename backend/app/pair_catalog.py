"""Pairs the Watched pairs list offers. Every pair contains USD, so profit converts to dollars exactly.

Share of global FX turnover is from the BIS Triennial Survey for April 2025, published 30 September 2025
(the BIS publishes it every three years, so there is no newer ranking). The top 10 pairs all include USD.
Crosses such as EUR/GBP or EUR/JPY are left out on purpose: their profit would need a live quote-to-USD rate.
"""
from __future__ import annotations

CATALOG: list[dict[str, str]] = [
    {"symbol": "EUR/USD", "note": "Most traded pair in the world, about 21% of global turnover"},
    {"symbol": "USD/JPY", "note": "About 14% of turnover, driven by yen interest-rate and safe-haven flows"},
    {"symbol": "GBP/USD", "note": "About 8% of turnover, often called cable"},
    {"symbol": "USD/CAD", "note": "About 5% of turnover, moves with oil prices"},
    {"symbol": "AUD/USD", "note": "About 5% of turnover, tied to commodities and China"},
    {"symbol": "USD/CHF", "note": "About 5% of turnover and rising, the franc is a safe-haven currency"},
    {"symbol": "NZD/USD", "note": "A common major but a small share of turnover, so spreads can be wider"},
]
BY_SYMBOL = {item["symbol"]: item for item in CATALOG}


def split(symbol: str) -> tuple[str, str]:
    base, _, quote = symbol.partition("/")
    return base, quote
