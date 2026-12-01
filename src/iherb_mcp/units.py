"""Unit prices for supplements and wellness products (per capsule/tablet/softgel/gummy/serving/100g/100ml).

Only computes a unit price when the pack size is unambiguous; refuses ranges or mixed packs.
"""

from __future__ import annotations

import re
from typing import Any

from .config import CURRENCY_SYMBOLS

_COUNT_RE = re.compile(
    r"(?:^|[,(\s])(\d+(?:\.\d+)?)\s*"
    r"(veggie\s+caps(?:ules)?|veg\s+caps(?:ules)?|capsules?|caps|tablets?|tabs|"
    r"softgels?|gummies|lozenges?|chewables?|packets?|sticks?|sachets?|tea\s+bags?|servings?)\b",
    re.I,
)
_MEASURE_RE = re.compile(
    r"(?:^|[,(\s])(\d+(?:\.\d+)?)\s*(fl\.?\s*oz|ml|milliliters?|l|liters?|litres?|g|grams?|kg|oz|lb|lbs)\b",
    re.I,
)
_AMBIGUOUS_RE = re.compile(r"\d\s*[-~]\s*\d")

_COUNT_UNIT_MAP = {
    "capsule": "capsule",
    "cap": "capsule",
    "tablet": "tablet",
    "tab": "tablet",
    "softgel": "softgel",
    "gumm": "gummy",
    "lozenge": "lozenge",
    "chewable": "chewable",
    "packet": "packet",
    "stick": "packet",
    "sachet": "packet",
    "tea": "bag",
    "serving": "serving",
}


def format_money(cents: int | None, currency: str = "USD") -> dict[str, Any] | None:
    if cents is None:
        return None
    sym = CURRENCY_SYMBOLS.get(currency.upper(), f"{currency.upper()} ")
    amount = cents / 100
    display = f"{sym}{round(amount):,}" if currency.upper() in ("JPY", "KRW") else f"{sym}{amount:,.2f}"
    return {"cents": cents, "currency": currency.upper(), "display": display}


def parse_pack(text: str | None) -> tuple[str, float] | None:
    """Return ``(base_unit, quantity)`` from a product title or pack string, or None when ambiguous."""
    if not text or _AMBIGUOUS_RE.search(text):
        return None

    m = _COUNT_RE.search(text)
    if m:
        qty = float(m.group(1))
        if qty > 0:
            raw_unit = m.group(2).lower()
            for prefix, canonical in _COUNT_UNIT_MAP.items():
                if prefix in raw_unit:
                    return canonical, qty

    m = _MEASURE_RE.search(text)
    if m:
        qty = float(m.group(1))
        unit = re.sub(r"[\s.]+", "", m.group(2).lower())
        if qty <= 0:
            return None
        if unit in ("ml", "milliliter", "milliliters"):
            return "ml", qty
        if unit in ("l", "liter", "liters", "litre", "litres"):
            return "ml", qty * 1000.0
        if unit == "floz":
            return "ml", qty * 29.5735
        if unit in ("g", "gram", "grams"):
            return "g", qty
        if unit == "kg":
            return "g", qty * 1000.0
        if unit == "oz":
            return "g", qty * 28.3495
        if unit in ("lb", "lbs"):
            return "g", qty * 453.592
    return None


def unit_price(cents: int | None, text: str | None, *, currency: str = "USD") -> dict[str, Any] | None:
    """Return ``{cents, currency, display, per}`` for a product price and title/pack, or None."""
    if not cents or cents <= 0:
        return None
    parsed = parse_pack(text)
    if not parsed:
        return None
    base, qty = parsed
    if base in ("ml", "g"):
        per_cents = round(cents * 100.0 / qty)
        per = f"100{base}"
    else:
        per_cents = round(cents / qty)
        per = base
    money = format_money(per_cents, currency)
    if money is None:
        return None
    return {**money, "per": per}
