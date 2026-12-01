"""Synchronous service core and multi-user per-person isolation registry.

Each person gets their own ``IherbService`` backed by ``<state_dir>/people/<person_id>/`` (sessions, per-person
budget, error log), while sharing ``shared.json`` for the server's shared egress IP pacing, total budget, and
pushback pause breaker.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

from . import cart, orders, parser
from .config import Settings
from .errors import IherbError, invalid
from .session import LocalSession, SessionError
from .site import SORT_PARAMS, PacingGate, Site, Transport
from .state import StateStore, iso

DEFAULT_PERSON = "default"
_PERSON_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
MAX_QUERIES = 10
MAX_PER_QUERY = 25
MAX_IDS = 10
MAX_SHOWN = 12
MAX_CATEGORY_ITEMS = 48


class IherbService:
    """Synchronous service core for one account/person."""

    def __init__(
        self,
        *,
        settings: Settings,
        person_id: str,
        state: StateStore,
        shared_state: StateStore,
        session: LocalSession,
        site: Site,
    ) -> None:
        self.settings = settings
        self.person_id = person_id
        self.state = state
        self.shared_state = shared_state
        self.session = session
        self.site = site

    def search(
        self,
        queries: list[str],
        *,
        sort: str = "relevance",
        category: str | None = None,
        max_price_cents: int | None = None,
        per_query: int = 8,
    ) -> dict[str, Any]:
        if not queries or len(queries) > MAX_QUERIES:
            raise invalid(f"queries must contain between 1 and {MAX_QUERIES} terms")
        if sort not in SORT_PARAMS:
            raise invalid(f"sort must be one of: {', '.join(SORT_PARAMS)}")
        if not 1 <= per_query <= MAX_PER_QUERY:
            raise invalid(f"per_query must be between 1 and {MAX_PER_QUERY}")
        if max_price_cents is not None and max_price_cents <= 0:
            raise invalid("max_price_cents must be a positive integer")

        results: list[dict[str, Any]] = []
        for raw_q in queries:
            q = raw_q.strip()
            if not q:
                raise invalid("every query must be non-empty")
            raw = self.site.search_catalog(
                q,
                sort=sort,
                category=category,
                page=1,
                page_size=MAX_PER_QUERY if max_price_cents is not None else per_query,
            )
            parsed = parser.parse_catalog_search_json(
                raw, base_url=self.settings.base_url, currency=self.settings.currency
            )
            products = parsed["products"]
            if max_price_cents is not None:
                products = [
                    p
                    for p in products
                    if isinstance(p.get("price"), dict) and p["price"].get("cents", 0) <= max_price_cents
                ]
            results.append(
                {
                    "query": q,
                    "total_results": parsed["total_results"],
                    "products": products[:per_query],
                }
            )
        return {"results": results}

    def get_products(self, ids: list[str]) -> dict[str, Any]:
        if not ids or len(ids) > MAX_IDS:
            raise invalid(f"ids must contain between 1 and {MAX_IDS} numeric product ids")
        seen: set[str] = set()
        products: list[dict[str, Any]] = []
        not_found: list[str] = []
        for raw_id in ids:
            pid = str(raw_id).strip()
            if pid in seen:
                continue
            seen.add(pid)
            item = self.site.product_catalog(pid)
            if item is None:
                not_found.append(pid)
                continue
            try:
                summary = self.site.review_summary(pid)
            except IherbError:
                summary = None
            products.append(
                parser.parse_catalog_product_json(
                    item,
                    summary=summary,
                    base_url=self.settings.base_url,
                    currency=self.settings.currency,
                )
            )
        return {"products": products, "not_found": not_found}

    def category(
        self,
        category: str,
        *,
        sort: str = "best-selling",
        page: int = 1,
        limit: int = 20,
    ) -> dict[str, Any]:
        if sort not in SORT_PARAMS:
            raise invalid(f"sort must be one of: {', '.join(SORT_PARAMS)}")
        if not 1 <= page <= 20:
            raise invalid("page must be between 1 and 20")
        if not 1 <= limit <= MAX_CATEGORY_ITEMS:
            raise invalid(f"limit must be between 1 and {MAX_CATEGORY_ITEMS}")
        raw = self.site.category_catalog(category, sort=sort, page=page, page_size=limit)
        parsed = parser.parse_catalog_search_json(raw, base_url=self.settings.base_url, currency=self.settings.currency)
        return {
            "category": category.strip().lower(),
            "page": page,
            "total_results": parsed["total_results"],
            "products": parsed["products"][:limit],
        }

    def top_sellers(self, *, limit: int = 20) -> dict[str, Any]:
        if not 1 <= limit <= MAX_CATEGORY_ITEMS:
            raise invalid(f"limit must be between 1 and {MAX_CATEGORY_ITEMS}")
        html = self.site.top_sellers_page()
        items = parser.parse_top_sellers_html(html, base_url=self.settings.base_url, currency=self.settings.currency)
        return {"products": items[:limit]}

    def reviews(self, product_id: str, *, limit: int = 5, rating: int | None = None) -> dict[str, Any]:
        pid = str(product_id).strip()
        if not 1 <= limit <= 10:
            raise invalid("limit must be between 1 and 10")
        if rating is not None and not 1 <= rating <= 5:
            raise invalid("rating must be between 1 and 5")
        summary = self.site.review_summary(pid)
        rev = self.site.reviews_list(pid, limit=limit, rating=rating, language=self.settings.language)
        return parser.parse_reviews_payload(product_id=pid, summary=summary, reviews=rev, limit=limit)

    def _require_signed_in(self) -> None:
        if self.session._is_disconnected is not None and self.session._is_disconnected():
            raise IherbError("connection_disconnected")
        if self.session.load() is None:
            raise IherbError("not_signed_in")

    def get_cart(self) -> dict[str, Any]:
        self._require_signed_in()
        raw = self.site.get_cart()
        return cart.format_cart(raw, base_url=self.settings.base_url, default_currency=self.settings.currency)

    def update_cart(self, changes: list[dict[str, Any]], *, confirmed: bool = False) -> dict[str, Any]:
        self._require_signed_in()
        if not changes or len(changes) > cart.MAX_CHANGES_PER_CALL:
            raise invalid(f"changes must contain between 1 and {cart.MAX_CHANGES_PER_CALL} items")
        normalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw_ch in changes:
            pid = str(raw_ch.get("id") or "").strip()
            qty = raw_ch.get("quantity")
            if not pid.isdigit():
                raise invalid(f"product id {pid!r} must be numeric")
            if not isinstance(qty, int) or isinstance(qty, bool) or qty < 0 or qty > 99:
                raise invalid(f"quantity for {pid} must be an integer between 0 and 99")
            if pid in seen:
                raise invalid(f"duplicate product id {pid!r} in changes")
            seen.add(pid)
            normalized.append({"id": pid, "quantity": qty})

        before = cart.format_cart(
            self.site.get_cart(), base_url=self.settings.base_url, default_currency=self.settings.currency
        )
        review = cart.check_caps(normalized, before, confirmed=confirmed)
        if review is not None:
            return review

        before_by_id = {item["id"]: item["quantity"] for item in before["items"]}
        to_add: list[dict[str, int]] = []
        to_update: list[tuple[str, int]] = []
        to_remove: list[str] = []
        for ch in normalized:
            pid, qty = ch["id"], ch["quantity"]
            prev = before_by_id.get(pid, 0)
            if qty == prev:
                continue
            if qty == 0:
                to_remove.append(pid)
            elif prev == 0:
                to_add.append({"productId": int(pid), "quantity": qty})
            else:
                to_update.append((pid, qty))

        if to_add:
            self.site.add_cart_items(to_add)
        for pid, qty in to_update:
            self.site.update_cart_item(pid, qty)
        if to_remove:
            self.site.remove_cart_items(to_remove)

        after = cart.format_cart(
            self.site.get_cart(), base_url=self.settings.base_url, default_currency=self.settings.currency
        )
        outcomes = cart.reconcile(normalized, before, after)
        return {"status": "updated", "outcomes": outcomes, "cart": after}

    def recent_orders(self, *, limit: int = 20, time_range: int = 2) -> dict[str, Any]:
        self._require_signed_in()
        if not 1 <= limit <= 50:
            raise invalid("limit must be between 1 and 50")
        if time_range not in (1, 2):
            raise invalid("time_range must be 1 (last 30 days) or 2 (last 6 months)")
        raw = self.site.recent_orders(time_range=time_range)
        return orders.format_orders(
            raw, limit=limit, base_url=self.settings.base_url, default_currency=self.settings.currency
        )

    def status(self, *, check: bool = False) -> dict[str, Any]:
        session_error: str | None = None
        disconnected = bool(self.session._is_disconnected()) if self.session._is_disconnected is not None else False
        try:
            sess = self.session.load()
        except SessionError:
            sess = None
            session_error = "session_expired"
        snap = self.state.snapshot()
        shared = self.shared_state.snapshot()
        out: dict[str, Any] = {
            "signed_in": sess is not None,
            "disconnected": disconnected,
            "session_generation": sess.generation if sess else None,
            "session_saved_at": iso(sess.saved_at) if sess and sess.saved_at else None,
            "session_error": session_error,
            "region": {
                "country": self.settings.country,
                "currency": self.settings.currency,
                "language": self.settings.language,
                "host": self.settings.host,
            },
            "budget": snap["budget"],
            "shared_budget": shared["budget"],
            "paused_until": shared["paused_until"] or snap["paused_until"],
            "last_error": snap["last_error"],
        }
        if check:
            try:
                html = self.site.top_sellers_page()
                items = parser.parse_top_sellers_html(
                    html, base_url=self.settings.base_url, currency=self.settings.currency
                )
                out["canary"] = {"ok": bool(items), "top_sellers_count": len(items)}
            except IherbError as exc:
                out["canary"] = {"ok": False, "error": exc.code}
        return out

    def connect(self) -> dict[str, Any]:
        if self.settings.public_url:
            return {
                "url": f"{self.settings.public_url}/connections/",
                "expires_at": None,
                "how": "Open this link in your browser to sign in to iHerb.",
            }
        return {
            "url": None,
            "expires_at": None,
            "how": 'Run `uvx --from "iherb-mcp[login]" iherb-mcp login` (or `iherb-mcp login`) on this machine.',
        }


class Accounts:
    """Multi-user registry: creates isolated per-person ``IherbService`` instances on demand."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport_factory: Any | None = None,
    ) -> None:
        self.settings = settings
        self._transport_factory = transport_factory
        self._lock = threading.RLock()
        self.shared_state = StateStore(settings.state_dir, budget=settings.total_daily_budget, name="shared.json")
        self.pacing_gate = PacingGate()
        self._services: dict[str, IherbService] = {}

    def _build(self, person_id: str) -> IherbService:
        if person_id == DEFAULT_PERSON:
            person_dir = self.settings.state_dir
            budget = self.settings.daily_budget
        else:
            people_root = self.settings.state_dir / "people"
            people_root.mkdir(parents=True, exist_ok=True)
            try:
                people_root.chmod(0o700)
            except OSError:
                pass
            person_dir = people_root / person_id
            budget = self.settings.account_daily_budget
        session_file = person_dir / ("session.bin" if self.settings.session_key else "session.json")
        state = StateStore(person_dir, budget=budget)
        from .connections import ConnectionControl

        control = ConnectionControl(person_dir)
        session = LocalSession(
            session_file,
            person_id=person_id,
            session_key=self.settings.session_key,
            is_disconnected=lambda: bool(control.read().get("disconnected")),
        )
        if self._transport_factory is not None:
            transport = self._transport_factory(
                shared_state=self.shared_state,
                account_state=state,
                session=session,
                settings=self.settings,
            )
        else:
            transport = Transport(
                shared_state=self.shared_state,
                account_state=state,
                session=session,
                country=self.settings.country,
                currency=self.settings.currency,
                language=self.settings.language,
                pacing_gate=self.pacing_gate,
            )
        site = Site(transport, base_url=self.settings.base_url)
        return IherbService(
            settings=self.settings,
            person_id=person_id,
            state=state,
            shared_state=self.shared_state,
            session=session,
            site=site,
        )

    @property
    def default(self) -> IherbService:
        return self.for_person(DEFAULT_PERSON)

    def for_person(self, person_id: str) -> IherbService:
        if person_id != DEFAULT_PERSON and not _PERSON_ID_RE.fullmatch(person_id):
            raise IherbError("not_connected", log_detail="invalid person_id")
        with self._lock:
            svc = self._services.get(person_id)
            if svc is None:
                svc = self._build(person_id)
                self._services[person_id] = svc
            return svc

    def person_dir(self, person_id: str) -> Path:
        if person_id == DEFAULT_PERSON:
            return self.settings.state_dir
        return self.settings.state_dir / "people" / person_id
