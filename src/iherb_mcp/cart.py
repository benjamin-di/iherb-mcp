"""Cart view formatting, cap checks, and read-back reconciliation for iHerb baskets.

Never places orders, submits payment, applies promo codes, or replaces the whole basket. Every cart mutation
uses exact per-product quantities and is reconciled against a fresh read-back from iHerb.
"""

from __future__ import annotations

from typing import Any

from . import links, parser, units

CHECKOUT_URL = "https://checkout9.iherb.com/cart"
MAX_CHANGES_PER_CALL = 25
MAX_LINE_QTY = 15
# Soft spend cap for added items per call (~$200 USD equivalent; HKD ~HK$1,500) unless confirmed=True.
SOFT_ADD_CAP_CENTS: dict[str, int] = {
    "HKD": 150_000,
    "JPY": 3_000_000,
    "KRW": 28_000_000,
    "TWD": 650_000,
}
DEFAULT_SOFT_ADD_CAP_CENTS = 20_000


def soft_add_cap(currency: str) -> int:
    return SOFT_ADD_CAP_CENTS.get(currency.upper(), DEFAULT_SOFT_ADD_CAP_CENTS)


def _extract_raw_lines(raw: dict[str, Any]) -> list[dict[str, Any]]:
    lines = raw.get("lineItems")
    if isinstance(lines, list) and lines:
        return [item for item in lines if isinstance(item, dict)]
    out: list[dict[str, Any]] = []
    for bucket in ("GLOBAL", "EXPRESS"):
        sub = raw.get(bucket)
        if isinstance(sub, dict) and isinstance(sub.get("availableItems"), list):
            out.extend(item for item in sub["availableItems"] if isinstance(item, dict))
    unavail = raw.get("unavailableItems")
    if isinstance(unavail, list):
        out.extend(item for item in unavail if isinstance(item, dict))
    return out


def format_cart(
    raw: dict[str, Any], *, base_url: str = "https://www.iherb.com", default_currency: str = "USD"
) -> dict[str, Any]:
    """Convert iHerb's ``/api/Carts/v2`` JSON into a compact, allowlisted basket view."""
    cur = str(raw.get("currencyCode") or default_currency).upper()
    items: list[dict[str, Any]] = []
    for line in _extract_raw_lines(raw):
        pid = str(line.get("productId") or "").strip()
        if not pid:
            continue
        title = parser.clean_text(line.get("displayName") or line.get("productName") or "", max_len=parser.MAX_TITLE)
        brand = parser.clean_text(line.get("brandName") or "", max_len=100)
        qty = int(line.get("quantity") or 0)
        max_qty_raw = line.get("maxAvailableQuantity") or line.get("maxQuantity")
        max_qty = int(max_qty_raw) if isinstance(max_qty_raw, int) and max_qty_raw > 0 else None
        unit_cents = parser.parse_price_cents(line.get("discountedPrice") or line.get("listPrice"))
        list_cents = parser.parse_price_cents(line.get("listPrice"))
        line_cents = parser.parse_price_cents(line.get("totalPrice"))
        if line_cents is None and unit_cents is not None:
            line_cents = unit_cents * qty
        in_stock = not bool(line.get("isOutOfStock") or line.get("isDiscontinued")) and bool(
            line.get("isAvailable", True)
        )
        items.append(
            {
                "id": pid,
                "title": title,
                "brand": brand,
                "quantity": qty,
                "max_quantity": max_qty,
                "unit_price": units.format_money(unit_cents, cur),
                "list_price": (
                    units.format_money(list_cents, cur)
                    if list_cents and unit_cents and list_cents > unit_cents
                    else None
                ),
                "line_total": units.format_money(line_cents, cur),
                "in_stock": in_stock,
                "selected": bool(line.get("selected", line.get("isSelected", True))),
                "url": links.product_url(pid, line.get("url"), base_url=base_url),
            }
        )

    sub_cents = parser.parse_price_cents(
        raw.get("adjustedSubTotalRawAmount") or raw.get("subTotalRawAmount") or raw.get("subTotal")
    )
    total_cents = parser.parse_price_cents(raw.get("orderTotalAmount") or raw.get("cartTotal"))
    ship_cents = parser.parse_price_cents(raw.get("shippingTotalDecimal") or raw.get("shippingTotal"))
    disc_cents = parser.parse_price_cents(raw.get("totalDiscountRawAmount") or raw.get("totalDiscount"))
    free_gap_cents = parser.parse_price_cents(raw.get("freeShippingGap"))

    notes: list[dict[str, str]] = []
    for err in raw.get("cartErrors") or []:
        msg = parser.clean_text(err.get("message") if isinstance(err, dict) else err, max_len=240)
        if msg:
            notes.append({"code": "cart_error", "text": msg})
    for disc in raw.get("orderDisclaimers") or []:
        msg = parser.clean_text(disc.get("message") if isinstance(disc, dict) else disc, max_len=240)
        if msg:
            notes.append({"code": "disclaimer", "text": msg})
    special = parser.clean_text(raw.get("specialNote"), max_len=240)
    if special:
        notes.append({"code": "note", "text": special})

    return {
        "cart_id": str(raw.get("cartId") or "") or None,
        "currency": cur,
        "item_count": int(raw.get("cartQuantity") or sum(i["quantity"] for i in items)),
        "items": items,
        "subtotal": units.format_money(sub_cents, cur),
        "discounts": units.format_money(disc_cents, cur) if disc_cents else None,
        "shipping": units.format_money(ship_cents, cur),
        "total": units.format_money(total_cents, cur),
        "amount_to_free_delivery": units.format_money(free_gap_cents, cur)
        if free_gap_cents and free_gap_cents > 0
        else None,
        "checkout_url": CHECKOUT_URL,
        "notes": notes or None,
    }


def check_caps(
    changes: list[dict[str, Any]],
    before: dict[str, Any],
    *,
    confirmed: bool,
) -> dict[str, Any] | None:
    """Return a ``requires_buyer_review`` policy response if caps are exceeded without ``confirmed=True``."""
    if confirmed:
        return None
    cur = before.get("currency") or "USD"
    before_by_id = {item["id"]: item for item in before.get("items") or []}
    reasons: list[str] = []
    added_cents = 0
    for ch in changes:
        pid = ch["id"]
        target = ch["quantity"]
        prev = before_by_id.get(pid)
        prev_qty = prev["quantity"] if prev else 0
        if target > prev_qty and target > MAX_LINE_QTY:
            reasons.append(f"product {pid}: requested quantity {target} exceeds soft cap {MAX_LINE_QTY}")
        if target > prev_qty and prev and isinstance(prev.get("unit_price"), dict):
            added_cents += (target - prev_qty) * int(prev["unit_price"]["cents"])

    cap = soft_add_cap(cur)
    if added_cents > cap:
        cap_money = units.format_money(cap, cur)
        add_money = units.format_money(added_cents, cur)
        reasons.append(
            f"added value {add_money['display'] if add_money else added_cents} exceeds soft cap "
            f"{cap_money['display'] if cap_money else cap}"
        )

    if not reasons:
        return None
    return {
        "status": "requires_buyer_review",
        "reasons": reasons,
        "next_step": (
            "Confirm these quantities and totals with the user, then retry iherb_update_cart with confirmed=true."
        ),
        "cart": before,
    }


def reconcile(
    changes: list[dict[str, Any]],
    before: dict[str, Any],
    after: dict[str, Any],
) -> list[dict[str, Any]]:
    """Compare requested exact quantities against the freshly read-back basket."""
    before_by_id = {item["id"]: item for item in before.get("items") or []}
    after_by_id = {item["id"]: item for item in after.get("items") or []}
    outcomes: list[dict[str, Any]] = []
    for ch in changes:
        pid = ch["id"]
        requested = ch["quantity"]
        prev_qty = before_by_id[pid]["quantity"] if pid in before_by_id else 0
        now_item = after_by_id.get(pid)
        actual = now_item["quantity"] if now_item else 0

        if actual == requested:
            outcomes.append(
                {"id": pid, "requested": requested, "previous": prev_qty, "actual": actual, "status": "applied"}
            )
        elif requested > 0 and actual > 0:
            reason = "stock_limit"
            if now_item and now_item.get("max_quantity") and actual == now_item["max_quantity"]:
                reason = "stock_limit"
            outcomes.append(
                {
                    "id": pid,
                    "requested": requested,
                    "previous": prev_qty,
                    "actual": actual,
                    "status": "adjusted",
                    "reason": reason,
                }
            )
        else:
            reason = "out_of_stock" if (now_item and not now_item.get("in_stock")) else "unavailable"
            outcomes.append(
                {
                    "id": pid,
                    "requested": requested,
                    "previous": prev_qty,
                    "actual": actual,
                    "status": "rejected",
                    "reason": reason,
                }
            )
    return outcomes
