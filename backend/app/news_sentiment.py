"""Score a headline for the currency it is about. The text is only read, never obeyed or executed.

Scale: -1 (bad for the currency) to +1 (good for the currency). A headline that names more than one of the
tracked currencies ("euro slides as dollar jumps") is skipped, because one score cannot be both.
This lexicon is a small starting point, not a trained model. NEWS_SCORER=vader adds VADER if it is installed;
NEWS_SCORER=finbert uses the FinBERT model (large download, untested here). The AI treats the result as a small
modifier and the learner decides how much it deserves.
"""
from __future__ import annotations

import math
import os
import re
from typing import Any

CURRENCY_PATTERNS = {
    "USD": r"(?<!australian )(?<!canadian )(?<!new zealand )(?<!aussie )(?<!kiwi )\bdollar\b|\bgreenback\b|\bfed\b|\bfomc\b|"
           r"\bfederal reserve\b|\bnonfarm\b|\bpayrolls\b|\btreasury yields?\b",
    "EUR": r"\beuro\b|\becb\b|\beurozone\b|\beuro zone\b|\beuropean central bank\b",
    "GBP": r"\bsterling\b|\bpound\b|\bboe\b|\bbank of england\b|\bgilts?\b",
    "JPY": r"\byen\b|\bboj\b|\bbank of japan\b",
    "AUD": r"\baustralian dollar\b|\baussie\b|\brba\b|\breserve bank of australia\b",
    "CAD": r"\bcanadian dollar\b|\bloonie\b|\bboc\b|\bbank of canada\b",
    "CHF": r"\bswiss franc\b|\bfranc\b|\bsnb\b|\bswiss national bank\b",
    "NZD": r"\bnew zealand dollar\b|\bkiwi\b|\brbnz\b|\breserve bank of new zealand\b",
}
_COMPILED = {code: re.compile(pattern) for code, pattern in CURRENCY_PATTERNS.items()}

# Valence from the point of view of the currency's strength, on VADER's rough -4..+4 scale.
LEXICON = {
    "hawkish": 2.5, "rate hike": 2.0, "rate hikes": 2.0, "raises rates": 2.0, "raised rates": 2.0,
    "hikes rates": 2.0, "stronger": 1.5, "strengthens": 1.8, "surges": 1.8, "jumps": 1.5, "rallies": 1.5,
    "rally": 1.5, "rebounds": 1.2, "climbs": 1.2, "gains": 1.2, "beats": 1.2, "upbeat": 1.2, "robust": 1.2,
    "strong": 1.2, "rises": 1.0, "tops": 1.0, "higher": 0.6,
    "dovish": -2.5, "rate cut": -2.0, "rate cuts": -2.0, "cuts rates": -2.0, "cut rates": -2.0,
    "recession": -2.0, "plunges": -2.0, "weakens": -1.8, "slumps": -1.8, "tumbles": -1.8, "weaker": -1.5,
    "slides": -1.5, "contracts": -1.5, "falls": -1.2, "drops": -1.2, "misses": -1.2, "downbeat": -1.2,
    "weak": -1.2, "declines": -1.0, "slows": -1.0, "lower": -0.6,
}
_TERMS = sorted(LEXICON, key=len, reverse=True)  # longest first so "rate hike" wins over "rate"
_TERM_RE = re.compile(r"\b(" + "|".join(re.escape(term) for term in _TERMS) + r")\b")
_vader: Any = None
_finbert: Any = None


def currencies_in(text: str) -> set[str]:
    lowered = text.lower()
    return {code for code, pattern in _COMPILED.items() if pattern.search(lowered)}


def lexicon_score(text: str) -> float:
    total = sum(LEXICON[match] for match in _TERM_RE.findall(text.lower()))
    return total / math.sqrt(total * total + 15)  # VADER's normalisation: keeps the result inside (-1, 1)


def _vader_score(text: str) -> float | None:
    global _vader
    try:
        if _vader is None:
            from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
            _vader = SentimentIntensityAnalyzer()
        return float(_vader.polarity_scores(text)["compound"])
    except Exception:
        return None


def _finbert_score(text: str) -> float | None:
    global _finbert
    try:
        if _finbert is None:
            from transformers import pipeline
            _finbert = pipeline("text-classification", model="ProsusAI/finbert", top_k=None)
        scores = {row["label"].lower(): row["score"] for row in _finbert([text[:512]])[0]}
        return float(scores.get("positive", 0.0) - scores.get("negative", 0.0))
    except Exception:
        return None


def score_headline(text: str) -> tuple[dict[str, float], str]:
    """Returns ({currency: score}, scorer name). Empty when no currency, or more than one, is named."""
    mentioned = currencies_in(text)
    if len(mentioned) != 1:
        return {}, "lexicon"
    score, name = lexicon_score(text), "lexicon"
    choice = os.getenv("NEWS_SCORER", "vader").strip().lower()
    extra = _finbert_score(text) if choice == "finbert" else _vader_score(text) if choice == "vader" else None
    if extra is not None:
        score, name = (score + extra) / 2, choice
    return {mentioned.pop(): round(max(-1.0, min(1.0, score)), 4)}, name
