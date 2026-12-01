"""Read-only order history formatter for iHerb's ``GetRecentOrders`` JSON API.

Allowlists only order summary and item-line fields; never reads or exposes shipping addresses, phone numbers, or
payment details. Re-ordering goes line by line through ``iherb_update_cart``.
"""

from __future__ import annotations

from typing import Any

from . import links, parser, units


def format_orders(
    raw: dict[str, Any],
    *,
    limit: int = 20,
    base_url: str = "https://www.iherb.com",
    default_currency: str = "USD",
) -> dict[str, Any]:
    rows = raw.get("result")
    if not isinstance(rows, list):
        rows = []
    orders: list[dict[str, Any]] = []
    for order in rows[:limit]:
        if not isinstance(order, dict):
            continue
        items: list[dict[str, Any]] = []
        for item in order.get("orderItems") or []:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("productId") or "").strip()
            if not pid:
                continue
            qty = parser.parse_int(item.get("quantity")) or 1
            price_cents = parser.parse_price_cents(item.get("listPrice"))
            items.append(
                {
                    "id": pid,
                    "part_number": parser.clean_text(item.get("partNumber"), max_len=60) or None,
                    "title": parser.clean_text(item.get("displayName"), max_len=parser.MAX_TITLE),
                    "quantity": qty,
                    "price": units.format_money(price_cents, default_currency),
                    "image": links.image_url(item.get("productImage")),
                    "url": links.product_url(pid, None, base_url=base_url),
                }
            )
        orders.append(
            {
                "order_number": str(order.get("orderNumber") or ""),
                "order_date": parser.clean_text(order.get("orderDate"), max_len=40) or None,
                "delivery_date": parser.clean_text(order.get("deliveryDate"), max_len=40) or None,
                "estimated_delivery_date": parser.clean_text(order.get("estimatedDeliveryDate"), max_len=40) or None,
                "cancelled_date": parser.clean_text(order.get("cancelledDate"), max_len=40) or None,
                "status": parser.clean_text(order.get("orderDisplayStatus") or order.get("orderStatus"), max_len=80)
                or None,
                "tracking_number": parser.clean_text(order.get("trackingNumber"), max_len=80) or None,
                "items": items,
            }
        )
    return {
        "orders": orders,
        "total_orders": len(rows),
    }
