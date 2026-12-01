"""HTML, JSON-LD, and ``__NEXT_DATA__`` parsers for iHerb pages.

Synthesizes extraction patterns from ``SeverinAlexB/iherb-cli`` (search DOM, JSON-LD ``priceSpecification``,
supplement facts table, overview sections, review star breakdown) and ``Stajor/iherb-api`` (category ``data-cart-info``
and ``/Catalog/TopSellers/``).

All provider-supplied strings are sanitized (HTML-unescaped, ANSI/control characters stripped, length-bounded)
because merchant and customer text is untrusted data.
"""

from __future__ import annotations

import html as html_mod
import json
import re
from typing import Any

from bs4 import BeautifulSoup, Tag

from . import links, units

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WS_RE = re.compile(r"\s+")
_NUM_RE = re.compile(r"\d[\d,.]*")

MAX_TITLE = 240
MAX_DESCRIPTION = 1600
MAX_SECTION = 1200


def clean_text(raw: Any, *, max_len: int = MAX_SECTION) -> str:
    """Strip HTML entities, ANSI escapes, control characters, and excess whitespace."""
    if raw is None:
        return ""
    text = html_mod.unescape(str(raw))
    text = _ANSI_RE.sub("", text)
    text = _CTRL_RE.sub("", text)
    text = _WS_RE.sub(" ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text


def parse_price_cents(raw: Any) -> int | None:
    """Parse a localized price string or number (``"$23.99"``, ``"23,99 €"``, ``"1,234.56"``) into integer cents."""
    if raw is None:
        return None
    if isinstance(raw, int | float):
        if raw < 0:
            return None
        return round(float(raw) * 100)
    text = str(raw).strip()
    m = _NUM_RE.search(text)
    if not m:
        return None
    cleaned = m.group(0)
    has_dot = "." in cleaned
    has_comma = "," in cleaned
    if has_dot and has_comma:
        if cleaned.rfind(",") > cleaned.rfind("."):
            normalized = cleaned.replace(".", "").replace(",", ".")
        else:
            normalized = cleaned.replace(",", "")
    elif has_comma:
        after = cleaned.rsplit(",", 1)[1]
        normalized = cleaned.replace(",", "") if len(after) == 3 and after.isdigit() else cleaned.replace(",", ".", 1)
    else:
        normalized = cleaned
    try:
        value = float(normalized)
    except ValueError:
        return None
    return round(value * 100) if value >= 0 else None


def parse_int(raw: Any) -> int | None:
    if raw is None:
        return None
    digits = "".join(ch for ch in str(raw) if ch.isdigit())
    return int(digits) if digits else None


def is_not_found_page(html: str) -> bool:
    return "Page Not Found" in html or "<title>404</title>" in html or "404 Not Found" in html


def is_challenge_page(html: str, status_code: int = 200) -> bool:
    """Detect Cloudflare or anti-bot interstitial pages without attempting to solve them."""
    lower = html.lower()
    if status_code in (403, 429, 503) and (
        "just a moment" in lower
        or "challenges.cloudflare.com" in lower
        or "cf-turnstile" in lower
        or "attention required" in lower
    ):
        return True
    return "challenges.cloudflare.com/turnstile" in lower or "<title>just a moment...</title>" in lower


def detect_currency(soup: BeautifulSoup, default: str = "USD") -> str:
    meta = soup.select_one("meta[itemprop='priceCurrency']")
    if isinstance(meta, Tag):
        code = str(meta.get("content") or "").strip().upper()
        if len(code) == 3 and code.isalpha():
            return code
    el = soup.select_one("span.price bdi, div.price bdi, .product-price bdi")
    if el is not None:
        txt = el.get_text(strip=True)
        for prefix, code in (
            ("HK$", "HKD"),
            ("CA$", "CAD"),
            ("C$", "CAD"),
            ("AU$", "AUD"),
            ("A$", "AUD"),
            ("S$", "SGD"),
            ("NT$", "TWD"),
            ("CHF", "CHF"),
            ("€", "EUR"),
            ("£", "GBP"),
            ("¥", "JPY"),
            ("₩", "KRW"),
            ("$", "USD"),
        ):
            if txt.startswith(prefix):
                return code
    return default.upper()


def _extract_id_from_url(url: str) -> str | None:
    for seg in reversed(url.split("/")):
        if seg.isdigit():
            return seg
    return None


def _extract_next_data(soup: BeautifulSoup) -> dict[str, Any] | None:
    script = soup.find("script", id="__NEXT_DATA__")
    if script is None or not script.string:
        return None
    try:
        parsed = json.loads(script.string)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _extract_json_ld_product(soup: BeautifulSoup) -> dict[str, Any] | None:
    for script in soup.select('script[type="application/ld+json"]'):
        text = script.string or script.get_text()
        if not text:
            continue
        try:
            parsed = json.loads(text)
        except ValueError:
            continue
        candidates = parsed if isinstance(parsed, list) else [parsed]
        for item in candidates:
            if isinstance(item, dict) and item.get("@type") == "Product":
                return item
    return None


def _summary_item(
    *,
    product_id: str,
    name: str,
    brand: str,
    price_cents: int | None,
    original_cents: int | None,
    currency: str,
    rating: float | None,
    review_count: int | None,
    in_stock: bool,
    raw_url: str | None,
    image: str | None,
    base_url: str,
) -> dict[str, Any]:
    clean_name = clean_text(name, max_len=MAX_TITLE)
    url = links.product_url(product_id, raw_url, base_url=base_url)
    item: dict[str, Any] = {
        "id": product_id,
        "title": clean_name,
        "brand": clean_text(brand, max_len=100),
        "price": units.format_money(price_cents, currency),
        "original_price": (
            units.format_money(original_cents, currency)
            if original_cents and price_cents and original_cents > price_cents
            else None
        ),
        "price_per_unit": units.unit_price(price_cents, clean_name, currency=currency),
        "rating": round(rating, 2) if rating is not None else None,
        "review_count": review_count,
        "in_stock": in_stock,
        "image": links.image_url(image),
        "url": url,
    }
    return item


# -- Search & Category ------------------------------------------------------------------------


def parse_search_html(
    html: str,
    *,
    query: str,
    base_url: str = "https://www.iherb.com",
    currency: str = "USD",
) -> dict[str, Any]:
    """Parse search results from ``__NEXT_DATA__`` when present, else iHerb search DOM."""
    soup = BeautifulSoup(html, "html.parser")
    detected_currency = detect_currency(soup, default=currency)

    next_data = _extract_next_data(soup)
    if next_data is not None:
        parsed = _parse_search_next_data(next_data, query=query, base_url=base_url, currency=detected_currency)
        if parsed is not None:
            return parsed

    total_results = _extract_total_results(soup)
    products: list[dict[str, Any]] = []
    for card in soup.select("div.product-cell-container"):
        parsed_card = _parse_product_card(card, base_url=base_url, currency=detected_currency)
        if parsed_card is not None:
            products.append(parsed_card)

    # Fallback to Stajor/iherb-api data-cart-info cards (older category templates).
    if not products:
        products = _parse_data_cart_info_cards(soup, base_url=base_url, currency=detected_currency)

    return {
        "query": query,
        "total_results": total_results,
        "products": products,
    }


def _parse_search_next_data(data: dict[str, Any], *, query: str, base_url: str, currency: str) -> dict[str, Any] | None:
    props = (data.get("props") or {}).get("pageProps")
    if not isinstance(props, dict):
        return None
    items = props.get("products") or props.get("searchResults") or props.get("items")
    if not isinstance(items, list) or not items:
        return None
    total = props.get("totalResults") or props.get("totalCount")
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        pid = item.get("id") or item.get("productId")
        title = item.get("title") or item.get("name")
        if not pid or not title:
            continue
        brand_raw = item.get("brandName") or (
            item["brand"].get("name") if isinstance(item.get("brand"), dict) else item.get("brand")
        )
        price_cents = parse_price_cents(item.get("price") or item.get("discountPrice"))
        orig_cents = parse_price_cents(item.get("listPrice") or item.get("retailPrice"))
        cur = str(item.get("currency") or currency).upper()
        rating_val = item.get("rating")
        rating = float(rating_val) if isinstance(rating_val, int | float) else None
        out.append(
            _summary_item(
                product_id=str(pid),
                name=str(title),
                brand=str(brand_raw or ""),
                price_cents=price_cents,
                original_cents=orig_cents,
                currency=cur,
                rating=rating,
                review_count=parse_int(item.get("reviewCount")),
                in_stock=bool(item.get("inStock", True)),
                raw_url=str(item.get("url") or item.get("productUrl") or ""),
                image=str(item.get("image") or item.get("imageUrl") or ""),
                base_url=base_url,
            )
        )
    if not out:
        return None
    return {
        "query": query,
        "total_results": int(total) if isinstance(total, int) else None,
        "products": out,
    }


def _parse_product_card(card: Tag, *, base_url: str, currency: str) -> dict[str, Any] | None:
    link = card.select_one("a.absolute-link.product-link, a.product-link")
    pid = None
    href = None
    if isinstance(link, Tag):
        pid = link.get("data-product-id") or link.get("data-ga-product-id")
        href = str(link.get("href") or "") or None
        if not pid and href:
            pid = _extract_id_from_url(href)
    if not pid:
        return None

    title_el = card.select_one("div.product-title")
    name = ""
    if isinstance(title_el, Tag):
        name = str(title_el.get("content") or "") or title_el.get_text(" ", strip=True)
    if not name and isinstance(link, Tag):
        name = str(link.get("title") or "")
    if not name:
        return None

    brand = str(link.get("data-ga-brand-name") or "") if isinstance(link, Tag) else ""

    price_meta = card.select_one("meta[itemprop='price']")
    price_cents = parse_price_cents(price_meta.get("content")) if isinstance(price_meta, Tag) else None
    if price_cents is None and isinstance(link, Tag):
        price_cents = parse_price_cents(link.get("data-ga-discount-price"))
    if price_cents is None:
        price_el = card.select_one("span.price bdi, .product-price bdi")
        if price_el is not None:
            price_cents = parse_price_cents(price_el.get_text(strip=True))

    olp_el = card.select_one("span.price-olp bdi, span.price-olp")
    orig_cents = parse_price_cents(olp_el.get_text(strip=True)) if olp_el is not None else None

    rating = None
    stars = card.select_one("a.stars")
    if isinstance(stars, Tag) and stars.get("title"):
        try:
            rating = float(str(stars["title"]).split("/")[0].strip())
        except ValueError:
            rating = None

    review_el = card.select_one("a.rating-count span, a.rating-count")
    review_count = parse_int(review_el.get_text(strip=True)) if review_el is not None else None

    prod_div = card.select_one("div.product.ga-product, div.product")
    oos_raw = None
    if isinstance(prod_div, Tag):
        oos_raw = prod_div.get("data-is-out-of-stock")
    if oos_raw is None and isinstance(link, Tag):
        oos_raw = link.get("data-ga-is-out-of-stock")
    in_stock = str(oos_raw or "").lower() != "true"

    img_el = card.select_one("img")
    img_src = None
    if isinstance(img_el, Tag):
        img_src = str(img_el.get("src") or img_el.get("data-src") or "") or None

    return _summary_item(
        product_id=str(pid),
        name=name,
        brand=brand,
        price_cents=price_cents,
        original_cents=orig_cents,
        currency=currency,
        rating=rating,
        review_count=review_count,
        in_stock=in_stock,
        raw_url=href,
        image=img_src,
        base_url=base_url,
    )


def _parse_data_cart_info_cards(soup: BeautifulSoup, *, base_url: str, currency: str) -> list[dict[str, Any]]:
    """Fallback parser for category cards carrying ``button[data-cart-info]`` (from ``Stajor/iherb-api``)."""
    out: list[dict[str, Any]] = []
    for btn in soup.select("button[data-cart-info]"):
        try:
            payload = json.loads(str(btn.get("data-cart-info") or ""))
            info = (payload.get("lineItems") or [None])[0]
        except (ValueError, TypeError, AttributeError):
            continue
        if not isinstance(info, dict) or not info.get("productId"):
            continue
        parent = btn.find_parent("div", class_="product")
        href = None
        if isinstance(parent, Tag):
            anchor = parent.select_one("a[href*='/pr/']")
            if isinstance(anchor, Tag):
                href = str(anchor.get("href") or "") or None
        price_cents = parse_price_cents(info.get("discountPrice") or info.get("listPrice"))
        orig_cents = parse_price_cents(info.get("listPrice"))
        out.append(
            _summary_item(
                product_id=str(info["productId"]),
                name=str(info.get("productName") or ""),
                brand=str(info.get("brandName") or ""),
                price_cents=price_cents,
                original_cents=orig_cents,
                currency=currency,
                rating=None,
                review_count=None,
                in_stock=True,
                raw_url=href,
                image=str(info.get("iURLMedium") or ""),
                base_url=base_url,
            )
        )
    return out


def _extract_total_results(soup: BeautifulSoup) -> int | None:
    el = soup.select_one("span#product-count")
    if isinstance(el, Tag) and el.get("data-count"):
        n = parse_int(el["data-count"])
        if n and n > 0:
            return n
    for sel in ("div.sub-sort-title.display-items", ".display-items"):
        el = soup.select_one(sel)
        if el is not None:
            text = el.get_text(" ", strip=True)
            if "of " in text:
                after = text.split("of ", 1)[1]
                m = re.match(r"\s*([\d,]+)", after)
                if m:
                    n = parse_int(m.group(1))
                    if n and n > 0:
                        return n
    return None


def parse_top_sellers_html(
    html: str, *, base_url: str = "https://www.iherb.com", currency: str = "USD"
) -> list[dict[str, Any]]:
    """Parse ``/Catalog/TopSellers/`` (both modern product cards and legacy ``best-sellers-row``)."""
    soup = BeautifulSoup(html, "html.parser")
    detected_currency = detect_currency(soup, default=currency)
    cards = [
        item
        for card in soup.select("div.product-cell-container")
        if (item := _parse_product_card(card, base_url=base_url, currency=detected_currency)) is not None
    ]
    if cards:
        return cards

    out: list[dict[str, Any]] = []
    for row in soup.select("div.best-sellers-row"):
        anchor = row.select_one("div.description a[href], a[href*='/pr/'], a[href]")
        if not isinstance(anchor, Tag):
            continue
        href = str(anchor.get("href") or "")
        pid = _extract_id_from_url(href)
        if not pid:
            continue
        title_el = row.select_one("span.product-title, [itemprop='name']")
        if title_el is not None:
            name = title_el.get_text(" ", strip=True)
        else:
            spans = row.find_all("span")
            name = spans[1].get_text(" ", strip=True) if len(spans) > 1 else anchor.get_text(" ", strip=True)

        brand = name.split(",", 1)[0].strip() if "," in name else ""

        disc_el = row.select_one("div.price .discount-price, div.price .price-discount")
        list_el = row.select_one("div.price .list-price, div.price .price-olp")
        price_el = row.select_one("div.price")
        disc_cents = parse_price_cents(disc_el.get_text(strip=True)) if disc_el is not None else None
        list_cents = parse_price_cents(list_el.get_text(strip=True)) if list_el is not None else None
        if disc_cents is not None:
            price_cents = disc_cents
            orig_cents = list_cents
        elif list_cents is not None:
            price_cents = list_cents
            orig_cents = None
        elif price_el is not None:
            price_cents = parse_price_cents(price_el.get_text(" ", strip=True))
            orig_cents = None
        else:
            spans = row.find_all("span")
            price_cents = parse_price_cents(spans[3].get_text(strip=True)) if len(spans) > 3 else None
            orig_cents = None

        rating = None
        stars = row.select_one("a.stars")
        if isinstance(stars, Tag) and stars.get("title"):
            try:
                rating = float(str(stars["title"]).split("/")[0].strip())
            except ValueError:
                rating = None

        review_el = row.select_one("a.rating-count span, a.rating-count")
        review_count = parse_int(review_el.get_text(strip=True)) if review_el is not None else None

        img = row.select_one("img")
        img_src = str(img.get("src") or "") if isinstance(img, Tag) else None
        out.append(
            _summary_item(
                product_id=pid,
                name=name,
                brand=brand,
                price_cents=price_cents,
                original_cents=orig_cents,
                currency=detected_currency,
                rating=rating,
                review_count=review_count,
                in_stock=True,
                raw_url=href,
                image=img_src,
                base_url=base_url,
            )
        )
    return out


# -- Public Reviews (UGC JSON) ----------------------------------------------------------------

MAX_REVIEW_CHARS = 300
_STAR_KEYS = (
    ("5", "fiveStar"),
    ("4", "fourStar"),
    ("3", "threeStar"),
    ("2", "twoStar"),
    ("1", "oneStar"),
)


def parse_reviews_payload(
    *,
    product_id: str,
    summary: dict[str, Any] | None,
    reviews: dict[str, Any] | None,
    limit: int = 5,
) -> dict[str, Any]:
    """Build an allowlisted, PII-free review summary and recent comments list."""
    rating_obj = (summary or {}).get("rating") if isinstance(summary, dict) else None
    by_rating: dict[str, int] = {}
    total_count = 0
    weighted_sum = 0
    if isinstance(rating_obj, dict):
        for star_str, key in _STAR_KEYS:
            bucket = rating_obj.get(key)
            cnt = int(bucket.get("count") or 0) if isinstance(bucket, dict) else 0
            by_rating[star_str] = cnt
            total_count += cnt
            weighted_sum += int(star_str) * cnt
    average = round(weighted_sum / total_count, 2) if total_count > 0 else None

    rows: list[dict[str, Any]] = []
    raw_items = (reviews or {}).get("items") if isinstance(reviews, dict) else None
    if isinstance(raw_items, list):
        for item in raw_items:
            if not isinstance(item, dict) or item.get("isDeleted"):
                continue
            raw_rating = item.get("ratingValue")
            stars = round(float(raw_rating) / 10.0, 1) if isinstance(raw_rating, int | float) else None
            if stars is not None and stars.is_integer():
                stars = int(stars)
            posted = str(item.get("postedDate") or "")[:10] or None
            title = clean_text(item.get("reviewTitle"), max_len=140) or None
            comment = clean_text(item.get("reviewText"), max_len=MAX_REVIEW_CHARS)
            rows.append(
                {
                    "rating": stars,
                    "date": posted,
                    "title": title,
                    "comment": comment,
                    "verified_purchase": bool(item.get("verifiedPurchase")),
                    "helpful_yes": int(item.get("helpfulYes") or 0),
                }
            )
            if len(rows) >= limit:
                break

    total_reviews = (
        int(reviews["totalCount"])
        if isinstance(reviews, dict) and isinstance(reviews.get("totalCount"), int)
        else total_count
    )
    return {
        "id": str(product_id),
        "average": average,
        "count": total_count,
        "by_rating": by_rating or {str(n): 0 for n in range(5, 0, -1)},
        "total_reviews": total_reviews,
        "reviews": rows,
    }


# -- Product Detail ---------------------------------------------------------------------------


def parse_product_html(
    html: str,
    *,
    product_id: str,
    base_url: str = "https://www.iherb.com",
    currency: str = "USD",
) -> dict[str, Any] | None:
    """Parse full product detail: JSON-LD primary + DOM enrichment (supplement facts, ingredients, warnings)."""
    if is_not_found_page(html):
        return None
    soup = BeautifulSoup(html, "html.parser")
    detected_currency = detect_currency(soup, default=currency)

    name = ""
    brand = ""
    price_cents: int | None = None
    original_cents: int | None = None
    cur = detected_currency
    rating: float | None = None
    review_count: int | None = None
    in_stock = True
    description: str | None = None
    product_code: str | None = None
    upc: str | None = None
    raw_url: str | None = None
    raw_images: list[str] = []

    ld = _extract_json_ld_product(soup)
    if ld is not None:
        name = clean_text(ld.get("name"), max_len=MAX_TITLE)
        brand_obj = ld.get("brand")
        if isinstance(brand_obj, dict):
            brand = clean_text(brand_obj.get("name"), max_len=100)
        elif isinstance(brand_obj, str):
            brand = clean_text(brand_obj, max_len=100)
        price_cents, original_cents, cur = _prices_from_offers(ld.get("offers"), default_currency=detected_currency)
        in_stock = _stock_from_offers(ld.get("offers"))
        agg = ld.get("aggregateRating")
        if isinstance(agg, dict):
            try:
                if agg.get("ratingValue") is not None:
                    rating = float(agg["ratingValue"])
            except (TypeError, ValueError):
                pass
            review_count = parse_int(agg.get("reviewCount") or agg.get("ratingCount"))
        if ld.get("description"):
            description = clean_text(ld["description"], max_len=MAX_DESCRIPTION)
        if ld.get("sku"):
            product_code = clean_text(ld["sku"], max_len=60)
        if ld.get("gtin12") or ld.get("gtin13") or ld.get("gtin"):
            upc = clean_text(ld.get("gtin12") or ld.get("gtin13") or ld.get("gtin"), max_len=40)
        if isinstance(ld.get("url"), str):
            raw_url = ld["url"]
        img = ld.get("image")
        if isinstance(img, str):
            raw_images.append(img)
        elif isinstance(img, list):
            raw_images.extend(str(u) for u in img if isinstance(u, str))

    # DOM fallback / enrichment
    if not name:
        h1 = soup.select_one("h1#name, h1[itemprop='name'], h1")
        if h1 is not None:
            name = clean_text(h1.get_text(" ", strip=True), max_len=MAX_TITLE)
    if not name:
        return None

    if not brand:
        brand_el = soup.select_one("#brand a span bdi, #brand a[data-testid='product-brand-link'] span bdi, #brand a")
        if brand_el is not None:
            brand = clean_text(brand_el.get_text(" ", strip=True), max_len=100)

    share_input = soup.select_one("input#share-email-model")
    if isinstance(share_input, Tag):
        list_p = parse_price_cents(share_input.get("data-list-price"))
        disc_p = parse_price_cents(share_input.get("data-discount-price"))
        if list_p and disc_p and list_p > disc_p:
            original_cents = original_cents or list_p
            if price_cents is None or price_cents == list_p:
                price_cents = disc_p
        elif price_cents is None:
            price_cents = disc_p or list_p

    if price_cents is None:
        p_el = soup.select_one("#price, .price-inner-text, span.price bdi")
        if p_el is not None:
            price_cents = parse_price_cents(p_el.get_text(strip=True))

    stock_el = soup.select_one("#stock-status .stock-status-content strong, #stock-status")
    if stock_el is not None:
        st_txt = stock_el.get_text(" ", strip=True).lower()
        if "out of stock" in st_txt or "discontinued" in st_txt:
            in_stock = False
        elif "in stock" in st_txt:
            in_stock = True

    if rating is None:
        stars = soup.select_one("a.stars")
        if isinstance(stars, Tag) and stars.get("title"):
            try:
                rating = float(str(stars["title"]).split("/")[0].strip())
            except ValueError:
                pass
    if review_count is None:
        rc = soup.select_one("a.rating-count span, a.rating-count")
        if rc is not None:
            review_count = parse_int(rc.get_text(strip=True))

    specs = _parse_specs_list(soup)
    shipping_weight = specs.get("shipping weight")
    product_code = product_code or specs.get("product code")
    upc = upc or specs.get("upc")

    overview = _parse_overview_sections(soup)
    description = description or overview.get("description")
    ingredients = overview.get("ingredients")
    suggested_use = overview.get("suggested_use")
    warnings = overview.get("warnings")
    supplement_facts = _parse_supplement_facts(soup)
    review_distribution = _parse_review_distribution(soup)
    breadcrumbs = [
        clean_text(a.get_text(" ", strip=True), max_len=80)
        for a in soup.select("#breadCrumbs a, nav[aria-label='breadcrumb'] a")
        if a.get_text(strip=True)
    ]

    for img_el in soup.select("#iherb-product-image, .thumbnail-container img, .product-image img"):
        if isinstance(img_el, Tag):
            src = str(img_el.get("src") or img_el.get("data-large-img") or "")
            if src:
                raw_images.append(src)
    gallery = links.photos(raw_images)

    canonical = links.product_url(product_id, raw_url, base_url=base_url)
    return {
        "id": str(product_id),
        "title": name,
        "brand": brand,
        "price": units.format_money(price_cents, cur),
        "original_price": (
            units.format_money(original_cents, cur)
            if original_cents and price_cents and original_cents > price_cents
            else None
        ),
        "price_per_unit": units.unit_price(price_cents, name, currency=cur),
        "rating": round(rating, 2) if rating is not None else None,
        "review_count": review_count,
        "in_stock": in_stock,
        "product_code": product_code,
        "upc": upc,
        "shipping_weight": shipping_weight,
        "description": description,
        "ingredients": ingredients,
        "suggested_use": suggested_use,
        "warnings": warnings,
        "supplement_facts": supplement_facts,
        "review_distribution": review_distribution,
        "categories": breadcrumbs or None,
        "image": gallery[0] if gallery else None,
        "photos": gallery,
        "url": canonical,
    }


def _prices_from_offers(offers: Any, *, default_currency: str) -> tuple[int | None, int | None, str]:
    if not isinstance(offers, dict):
        return None, None, default_currency
    top_price = parse_price_cents(offers.get("price"))
    top_cur = str(offers.get("priceCurrency") or default_currency).upper()
    if top_price is not None:
        return top_price, None, top_cur
    specs = offers.get("priceSpecification")
    if not isinstance(specs, list):
        return None, None, top_cur
    current: int | None = None
    strikethrough: int | None = None
    cur = top_cur
    for spec in specs:
        if not isinstance(spec, dict):
            continue
        p = parse_price_cents(spec.get("price"))
        scur = str(spec.get("priceCurrency") or "").upper()
        ptype = str(spec.get("priceType") or "")
        if "StrikethroughPrice" in ptype:
            strikethrough = p
        else:
            current = p
            if scur:
                cur = scur
    return current, strikethrough, cur


def _stock_from_offers(offers: Any) -> bool:
    if not isinstance(offers, dict):
        return True
    avail = str(offers.get("availability") or "").lower()
    return not ("outofstock" in avail or "discontinued" in avail)


def _parse_specs_list(soup: BeautifulSoup) -> dict[str, str]:
    out: dict[str, str] = {}
    for li in soup.select("#product-specs-list li"):
        text = clean_text(li.get_text(" ", strip=True), max_len=200)
        if ":" in text:
            label, val = text.split(":", 1)
            val = val.strip()
            if val:
                out[label.strip().lower()] = val
    return out


def _parse_overview_sections(soup: BeautifulSoup) -> dict[str, str]:
    out: dict[str, str] = {}
    ing = soup.select_one(".prodOverviewIngred")
    if ing is not None:
        txt = clean_text(ing.get_text(" ", strip=True), max_len=MAX_SECTION)
        if txt:
            out["ingredients"] = txt
    for h3 in soup.select("#product-overview h3"):
        heading = h3.get_text(" ", strip=True).lower()
        sib = h3.find_next_sibling("div")
        if sib is None:
            continue
        content = clean_text(sib.get_text(" ", strip=True), max_len=MAX_SECTION)
        if not content:
            continue
        if "suggested use" in heading and "suggested_use" not in out:
            out["suggested_use"] = content
        elif "warning" in heading and "warnings" not in out:
            out["warnings"] = content
        elif "other ingredient" in heading and "ingredients" not in out:
            out["ingredients"] = content
        elif "description" in heading and "description" not in out:
            out["description"] = content
    return out


def _parse_supplement_facts(soup: BeautifulSoup) -> dict[str, Any] | None:
    container = soup.select_one(".supplement-facts-container, #supplement-facts-table")
    if container is None:
        return None
    serving_size: str | None = None
    servings_per: str | None = None
    nutrients: list[dict[str, Any]] = []
    for row in container.select("tr"):
        cells = [clean_text(c.get_text(" ", strip=True), max_len=160) for c in row.find_all(["td", "th"])]
        cells = [c for c in cells if c]
        if not cells:
            continue
        joined = " ".join(cells)
        lower = joined.lower()
        if "serving size" in lower and serving_size is None:
            serving_size = joined.split(":", 1)[1].strip() if ":" in joined else joined
            continue
        if "servings per container" in lower and servings_per is None:
            servings_per = joined.split(":", 1)[1].strip() if ":" in joined else joined
            continue
        if lower.startswith("amount per serving") or lower.startswith("supplement facts"):
            continue
        if len(cells) >= 2:
            nutrients.append(
                {
                    "name": cells[0],
                    "amount": cells[1],
                    "daily_value": cells[2] if len(cells) >= 3 else None,
                }
            )
    if not serving_size and not servings_per and not nutrients:
        return None
    return {
        "serving_size": serving_size,
        "servings_per_container": servings_per,
        "nutrients": nutrients[:40],
    }


def _parse_review_distribution(soup: BeautifulSoup) -> dict[str, float | None] | None:
    stars: dict[str, float | None] = {}
    for btn in soup.select("button[data-star-level], [data-star-level]"):
        level = str(btn.get("data-star-level") or "").strip()
        if level not in ("1", "2", "3", "4", "5"):
            continue
        span = btn.select_one(".percent-wrap span, span.block")
        if isinstance(span, Tag):
            style = str(span.get("style") or "")
            m = re.search(r"width\s*:\s*(\d+(?:\.\d+)?)%", style)
            if m:
                stars[level] = float(m.group(1))
    if not stars:
        return None
    return {str(n): stars.get(str(n)) for n in range(5, 0, -1)}


def _catalog_image_url(item: dict[str, Any], *, size: str = "l") -> str | None:
    """Build a verified Cloudinary image URL from catalog API fields (brandCode, partNumber, primaryImageIndex)."""
    brand_code = re.sub(r"[^a-z0-9]", "", str(item.get("brandCode") or "").lower())
    part_slug = re.sub(r"[^a-z0-9]", "", str(item.get("partNumber") or "").lower())
    idx = item.get("primaryImageIndex")
    if not brand_code or not part_slug or idx is None:
        return None
    try:
        idx_int = int(idx)
    except (TypeError, ValueError):
        return None
    if idx_int < 0:
        return None
    url = f"https://cloudinary.images-iherb.com/image/upload/f_auto,q_auto:eco/images/{brand_code}/{part_slug}/{size}/{idx_int}.jpg"
    return links.image_url(url)


def _catalog_item_common(
    item: dict[str, Any], *, base_url: str = "https://www.iherb.com", currency: str = "USD"
) -> dict[str, Any] | None:
    pid_raw = item.get("productId")
    pid = str(pid_raw).strip() if pid_raw is not None else ""
    if not pid.isdigit():
        return None
    title = clean_text(item.get("displayName") or item.get("name") or "", max_len=MAX_TITLE)
    if not title:
        return None
    brand = clean_text(item.get("brandName") or "", max_len=100)
    cur = currency.upper()
    discount_cents = parse_price_cents(item.get("discountPriceValue") or item.get("discountPrice"))
    list_cents = parse_price_cents(item.get("listPrice"))
    price_cents = discount_cents if discount_cents is not None else list_cents
    original_cents = (
        list_cents if (list_cents is not None and price_cents is not None and list_cents > price_cents) else None
    )
    rating_raw = item.get("rating")
    rating = round(float(rating_raw), 2) if isinstance(rating_raw, int | float) and float(rating_raw) > 0 else None
    review_count = parse_int(item.get("ratingCount"))
    in_stock = not bool(item.get("isOutOfStock") or item.get("isDiscontinued") or item.get("isNotAvailable"))
    image = _catalog_image_url(item, size="l")
    url = links.product_url(pid, item.get("url"), base_url=base_url)
    ppu_text = clean_text(item.get("pricePerServing"), max_len=60)
    ppu = None
    if ppu_text:
        ppu_cents = parse_price_cents(ppu_text)
        if ppu_cents is not None:
            unit = ppu_text.rsplit("/", 1)[1].strip() if "/" in ppu_text else "serving"
            ppu = {
                "cents": ppu_cents,
                "currency": cur,
                "unit": unit,
                "display": ppu_text,
            }
    if ppu is None and price_cents is not None:
        ppu = units.price_per_unit(price_cents, title, currency=cur)
    return {
        "id": pid,
        "title": title,
        "brand": brand,
        "price": units.format_money(price_cents, cur),
        "original_price": units.format_money(original_cents, cur) if original_cents is not None else None,
        "price_per_unit": ppu,
        "rating": rating,
        "review_count": review_count,
        "in_stock": in_stock,
        "image": image,
        "url": url,
    }


def parse_catalog_search_json(
    raw: dict[str, Any],
    *,
    base_url: str = "https://www.iherb.com",
    currency: str = "USD",
) -> dict[str, Any]:
    """Parse ``catalog.app.iherb.com`` ``/search/{kw}`` or ``/category/{slug}`` JSON."""
    products: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw.get("products") or []:
        if not isinstance(item, dict):
            continue
        parsed = _catalog_item_common(item, base_url=base_url, currency=currency)
        if parsed is None or parsed["id"] in seen:
            continue
        seen.add(parsed["id"])
        products.append(parsed)
    total = parse_int(raw.get("totalSize"))
    return {
        "total_results": total if total is not None else len(products),
        "products": products,
    }


def parse_catalog_product_json(
    item: dict[str, Any],
    *,
    summary: dict[str, Any] | None = None,
    base_url: str = "https://www.iherb.com",
    currency: str = "USD",
) -> dict[str, Any]:
    """Build a structured product detail dict from ``catalog.app.iherb.com`` JSON plus optional review summary."""
    base = _catalog_item_common(item, base_url=base_url, currency=currency)
    assert base is not None
    image = base.get("image")
    photos = [image] if image else []
    dist: dict[str, float | None] | None = None
    if isinstance(summary, dict) and isinstance(summary.get("rating"), dict):
        rating_map = summary["rating"]
        counts = {
            "5": parse_int((rating_map.get("fiveStar") or {}).get("count")) or 0,
            "4": parse_int((rating_map.get("fourStar") or {}).get("count")) or 0,
            "3": parse_int((rating_map.get("threeStar") or {}).get("count")) or 0,
            "2": parse_int((rating_map.get("twoStar") or {}).get("count")) or 0,
            "1": parse_int((rating_map.get("oneStar") or {}).get("count")) or 0,
        }
        total = sum(counts.values())
        if total > 0:
            dist = {k: round(v * 100.0 / total, 1) for k, v in counts.items()}
    return {
        **base,
        "product_code": clean_text(item.get("partNumber"), max_len=60) or None,
        "potency": clean_text(item.get("potency"), max_len=80) or None,
        "package_quantity": clean_text(item.get("packageQuantity"), max_len=80) or None,
        "product_form": clean_text(item.get("productForm"), max_len=80) or None,
        "promo_message": clean_text(item.get("discountMessage"), max_len=160) or None,
        "recent_activity": clean_text(item.get("recentActivityMessage"), max_len=120) or None,
        "photos": photos,
        "review_distribution": dist,
    }
