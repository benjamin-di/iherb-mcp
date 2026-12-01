"""Tests for authenticated cart read/write, caps, read-back reconciliation, and recent orders."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from iherb_mcp import cart, orders
from iherb_mcp.config import Settings
from iherb_mcp.connections import ConnectionControl
from iherb_mcp.errors import IherbError
from iherb_mcp.server import build_accounts, build_mcp
from iherb_mcp.site import Transport, _extract_aid


def _fake_cart_server() -> tuple[Any, dict[str, Any]]:
    state: dict[str, Any] = {
        "items": {
            "61864": {
                "productId": 61864,
                "displayName": "Example Brand, Vitamin C, 60 Capsules",
                "brandName": "Example Brand",
                "quantity": 1,
                "maxAvailableQuantity": 5,
                "listPrice": "$10.00",
                "discountedPrice": "$8.00",
                "totalPrice": "$8.00",
                "isAvailable": True,
                "isOutOfStock": False,
                "selected": True,
            }
        },
        "calls": [],
    }

    def render_cart() -> dict[str, Any]:
        lines = list(state["items"].values())
        sub = sum(int(float(i["discountedPrice"].lstrip("$")) * 100) * i["quantity"] for i in lines)
        return {
            "cartId": "cart-uuid-1",
            "cartQuantity": sum(i["quantity"] for i in lines),
            "currencyCode": "USD",
            "adjustedSubTotalRawAmount": sub / 100,
            "orderTotalAmount": sub / 100,
            "shippingTotalDecimal": 0.0,
            "freeShippingGap": "$12.00" if sub < 2000 else None,
            "lineItems": lines,
        }

    def handler(request: httpx.Request) -> httpx.Response:
        state["calls"].append((request.method, request.url.path, dict(request.headers)))
        if request.url.path == "/api/Carts/v2" and request.method == "GET":
            return httpx.Response(200, json=render_cart())
        if request.url.path == "/api/Carts/v2/lineitems" and request.method == "POST":
            body = json.loads(request.content.decode())
            for it in body["lineItems"]:
                pid = str(it["productId"])
                qty = min(int(it["quantity"]), 3)  # simulate stock cap of 3 on new item
                state["items"][pid] = {
                    "productId": int(pid),
                    "displayName": f"Added Item {pid}",
                    "brandName": "Test",
                    "quantity": qty,
                    "maxAvailableQuantity": 3,
                    "listPrice": "$15.00",
                    "discountedPrice": "$15.00",
                    "totalPrice": f"${15 * qty:.2f}",
                    "isAvailable": True,
                    "isOutOfStock": False,
                    "selected": True,
                }
            return httpx.Response(200, json={"ok": True})
        if request.url.path == "/api/Carts/v2/lineitem" and request.method == "PUT":
            body = json.loads(request.content.decode())
            pid = str(body["productId"])
            if pid in state["items"]:
                state["items"][pid]["quantity"] = min(int(body["quantity"]), 5)
            return httpx.Response(200, json={"ok": True})
        if request.url.path == "/api/Carts/v2/lineitems/products" and request.method == "DELETE":
            body = json.loads(request.content.decode())
            for pid_int in body["lineItems"]:
                state["items"].pop(str(pid_int), None)
            return httpx.Response(200, json={"ok": True})
        if request.url.path == "/users/dashboard/api/GetRecentOrders" and request.method == "GET":
            tr = request.url.params.get("orderHistoryTimeRange")
            if tr is not None and tr not in ("1", "2"):
                return httpx.Response(
                    400,
                    json={
                        "type": "https://tools.ietf.org/html/rfc9110#section-15.5.1",
                        "title": "One or more validation errors occurred.",
                        "status": 400,
                        "errors": {"orderHistoryTimeRange": [f"The value '{tr}' is invalid."]},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "result": [
                        {
                            "orderNumber": 9001001,
                            "orderDate": "2026-11-10",
                            "deliveryDate": "2026-11-14",
                            "orderDisplayStatus": "Delivered",
                            "shippingAddress": "MUST NOT APPEAR",
                            "orderItems": [
                                {
                                    "productId": "61864",
                                    "partNumber": "EXB-001",
                                    "displayName": "Example Brand, Vitamin C, 60 Capsules",
                                    "quantity": "2",
                                    "listPrice": "$8.00",
                                    "productImage": "https://cloudinary.images-iherb.com/image/upload/exb/1.jpg",
                                }
                            ],
                        }
                    ],
                    "error": None,
                },
            )
        return httpx.Response(404, text="not found")

    return handler, state


def _factory(handler: Any) -> Any:
    def make(*, shared_state: Any, account_state: Any, session: Any, settings: Settings) -> Transport:
        return Transport(
            shared_state=shared_state,
            account_state=account_state,
            session=session,
            country=settings.country,
            currency=settings.currency,
            language=settings.language,
            min_interval=0.0,
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        )

    return make


def test_extract_aid_and_refuse_clear_entire_cart(tmp_path: Path) -> None:
    assert _extract_aid("sid=1&aid=abc-123&foo=bar") == "abc-123"
    assert _extract_aid("") == ""

    settings = Settings(state_dir=tmp_path)
    accounts = build_accounts(settings, transport_factory=_factory(lambda _r: httpx.Response(200, text="{}")))
    transport = accounts.default.site.transport
    with pytest.raises(IherbError) as exc_info:
        transport.request_json("DELETE", "https://checkout9.iherb.com/api/Carts/v2/lineitems")
    assert exc_info.value.code == "upstream_error"


@pytest.mark.anyio
async def test_cart_and_orders_require_sign_in_and_respect_disconnect(tmp_path: Path) -> None:
    handler, _ = _fake_cart_server()
    settings = Settings(state_dir=tmp_path)
    accounts = build_accounts(settings, transport_factory=_factory(handler))
    mcp = build_mcp(settings, accounts=accounts)

    async with Client(mcp) as client:
        with pytest.raises(ToolError) as exc_info:
            await client.call_tool("iherb_get_cart", {})
        assert json.loads(str(exc_info.value))["error"]["code"] == "not_signed_in"

        # Save session, then disconnect -> connection_disconnected
        accounts.default.session.write(
            user_agent="TestUA",
            cookies=[
                {"name": ".iHerbAuth.Cookies", "value": "tok", "domain": ".iherb.com"},
                {"name": "ihr-session-id1", "value": "aid=cust-42", "domain": ".iherb.com"},
            ],
        )
        ConnectionControl(accounts.person_dir("default")).disconnect()
        with pytest.raises(ToolError) as exc_info2:
            await client.call_tool("iherb_recent_orders", {})
        assert json.loads(str(exc_info2.value))["error"]["code"] == "connection_disconnected"


@pytest.mark.anyio
async def test_cart_read_update_caps_reconcile_and_orders_end_to_end(tmp_path: Path) -> None:
    handler, state = _fake_cart_server()
    settings = Settings(state_dir=tmp_path, country="US", currency="USD")
    accounts = build_accounts(settings, transport_factory=_factory(handler))
    accounts.default.session.write(
        user_agent="TestUA",
        cookies=[
            {"name": ".iHerbAuth.Cookies", "value": "tok", "domain": ".iherb.com"},
            {"name": "ihr-session-id1", "value": "aid=cust-42", "domain": ".iherb.com"},
        ],
    )
    mcp = build_mcp(settings, accounts=accounts)

    async with Client(mcp) as client:
        # 1. Read cart & verify Pref + CustomerId headers
        res = await client.call_tool("iherb_get_cart", {})
        assert not res.is_error
        sc = res.structured_content
        assert sc["checkout_url"] == cart.CHECKOUT_URL
        assert sc["items"][0]["id"] == "61864"
        assert state["calls"][-1][2].get("customerid") == "cust-42"
        assert "pref" in state["calls"][-1][2]

        # 2. Soft cap (> 15 qty) triggers requires_buyer_review without mutating
        cap_res = await client.call_tool(
            "iherb_update_cart",
            {"changes": [{"id": "61864", "quantity": 20}], "confirmed": False},
        )
        assert cap_res.structured_content["status"] == "requires_buyer_review"
        assert len(state["calls"]) == 2  # only GET before, no PUT

        # 3. Update existing (61864 -> 2), add new capped at stock 3 (77777 -> 4 => adjusted), remove later
        upd = await client.call_tool(
            "iherb_update_cart",
            {"changes": [{"id": "61864", "quantity": 2}, {"id": "77777", "quantity": 4}]},
        )
        assert upd.structured_content["status"] == "updated"
        by_id = {o["id"]: o for o in upd.structured_content["outcomes"]}
        assert by_id["61864"]["status"] == "applied" and by_id["61864"]["actual"] == 2
        assert by_id["77777"]["status"] == "adjusted" and by_id["77777"]["actual"] == 3

        # 4. Remove 61864 with quantity=0
        rem = await client.call_tool("iherb_update_cart", {"changes": [{"id": "61864", "quantity": 0}]})
        assert rem.structured_content["outcomes"][0]["status"] == "applied"
        assert all(i["id"] != "61864" for i in rem.structured_content["cart"]["items"])

        # 5. Recent orders: allowlisted, no shippingAddress leaked
        ord_res = await client.call_tool("iherb_recent_orders", {"limit": 5})
        assert not ord_res.is_error
        assert ord_res.structured_content["total_orders"] == 1
        assert ord_res.structured_content["orders"][0]["items"][0]["id"] == "61864"
        assert "MUST NOT APPEAR" not in json.dumps(ord_res.structured_content)


def test_orders_formatter_handles_empty() -> None:
    out = orders.format_orders({"result": None})
    assert out == {"orders": [], "total_orders": 0}


def test_transport_raises_upstream_error_on_http_400(tmp_path: Path) -> None:
    def bad_request(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "type": "https://tools.ietf.org/html/rfc9110#section-15.5.1",
                "title": "One or more validation errors occurred.",
                "status": 400,
                "errors": {"orderHistoryTimeRange": ["The value '6' is invalid."]},
            },
        )

    settings = Settings(state_dir=tmp_path)
    accounts = build_accounts(settings, transport_factory=_factory(bad_request))
    accounts.default.session.write(
        user_agent="TestUA",
        cookies=[{"name": ".iHerbAuth.Cookies", "value": "tok", "domain": ".iherb.com"}],
    )
    with pytest.raises(IherbError) as exc_info:
        accounts.default.recent_orders(limit=5, time_range=2)
    assert exc_info.value.code == "upstream_error"


def test_recent_orders_rejects_invalid_time_range(tmp_path: Path) -> None:
    handler, _ = _fake_cart_server()
    settings = Settings(state_dir=tmp_path)
    accounts = build_accounts(settings, transport_factory=_factory(handler))
    accounts.default.session.write(
        user_agent="TestUA",
        cookies=[{"name": ".iHerbAuth.Cookies", "value": "tok", "domain": ".iherb.com"}],
    )
    with pytest.raises(IherbError) as exc_info:
        accounts.default.recent_orders(limit=5, time_range=6)
    assert exc_info.value.code == "invalid_argument"
