"""Offline parser tests using synthetic iHerb HTML, JSON-LD, and __NEXT_DATA__ fixtures."""

from __future__ import annotations

import json

from iherb_mcp import parser

SEARCH_DOM_HTML = """
<!doctype html>
<html>
<head><meta itemprop="priceCurrency" content="HKD"></head>
<body>
  <span id="product-count" data-count="1,245"></span>
  <div class="product-cell-container">
    <div class="product ga-product" data-is-out-of-stock="false">
      <a class="absolute-link product-link"
         href="https://hk.iherb.com/pr/example-brand-vitamin-d3-5000-iu-240-softgels/61864"
         data-product-id="61864"
         data-ga-brand-name="Example Brand"
         data-ga-discount-price="98.50"
         title="Example Brand, Vitamin D3, 5,000 IU, 240 Softgels">
      </a>
      <img src="https://cloudinary.images-iherb.com/image/upload/f_auto,q_auto:eco/images/exb/exb61864/l/1.jpg" />
      <div class="product-title" content="Example Brand, Vitamin D3, 5,000 IU, 240 Softgels\x1b[31m"></div>
      <meta itemprop="price" content="98.50" />
      <span class="price-olp"><bdi>HK$120.00</bdi></span>
      <a class="stars" title="4.8/5"></a>
      <a class="rating-count"><span>12,345</span></a>
    </div>
  </div>
  <div class="product-cell-container">
    <div class="product ga-product" data-is-out-of-stock="true">
      <a class="product-link" href="/pr/other-brand-magnesium-120-capsules/99001" data-ga-brand-name="Other Brand"></a>
      <div class="product-title"><bdi>Other Brand, Magnesium Glycinate, 120 Capsules</bdi></div>
      <span class="price"><bdi>HK$145.00</bdi></span>
    </div>
  </div>
</body>
</html>
"""

PRODUCT_DETAIL_HTML = """
<!doctype html>
<html>
<head>
  <meta itemprop="priceCurrency" content="USD">
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "Product",
    "name": "Example Brand, Vitamin D3, 125 mcg (5,000 IU), 240 Softgels",
    "brand": {"@type": "Brand", "name": "Example Brand"},
    "sku": "EXB-61864",
    "gtin12": "012345678901",
    "url": "https://www.iherb.com/pr/example-brand-vitamin-d3-240-softgels/61864",
    "image": [
      "https://cloudinary.images-iherb.com/image/upload/images/exb/exb61864/l/1.jpg",
      "https://untrusted.example.test/evil.jpg"
    ],
    "offers": {
      "@type": "Offer",
      "availability": "https://schema.org/InStock",
      "priceSpecification": [
        {"@type": "UnitPriceSpecification", "price": "12.50", "priceCurrency": "USD"},
        {"@type": "UnitPriceSpecification", "price": "15.99", "priceCurrency": "USD", "priceType": "https://schema.org/StrikethroughPrice"}
      ]
    },
    "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.8", "reviewCount": "4567"}
  }
  </script>
</head>
<body>
  <nav id="breadCrumbs"><a href="/c/supplements">Supplements</a><a href="/c/vitamin-d">Vitamin D</a></nav>
  <div id="stock-status"><div class="stock-status-content"><strong>In Stock</strong></div></div>
  <ul id="product-specs-list">
    <li>Shipping Weight: 0.25 lbs</li>
    <li>Product Code: EXB-61864</li>
    <li>UPC: 012345678901</li>
  </ul>
  <div id="product-overview">
    <h3>Description</h3>
    <div>Supports bone and immune health.</div>
    <h3>Suggested use</h3>
    <div>Take 1 softgel daily with a meal.</div>
    <h3>Other ingredients</h3>
    <div class="prodOverviewIngred">Extra virgin olive oil, softgel capsule.</div>
    <h3>Warnings</h3>
    <div>For adults only. Consult physician if pregnant/nursing.</div>
  </div>
  <div class="supplement-facts-container">
    <table>
      <tr><th colspan="3">Supplement Facts</th></tr>
      <tr><td colspan="3">Serving Size: 1 Softgel</td></tr>
      <tr><td colspan="3">Servings Per Container: 240</td></tr>
      <tr><th>Amount Per Serving</th><th></th><th>%Daily Value</th></tr>
      <tr><td>Vitamin D3 (as Cholecalciferol)</td><td>125 mcg (5,000 IU)</td><td>625%</td></tr>
    </table>
  </div>
  <div class="review-bars">
    <button data-star-level="5"><div class="percent-wrap"><span class="block" style="width: 84%;"></span></div></button>
    <button data-star-level="4"><div class="percent-wrap"><span class="block" style="width: 11%;"></span></div></button>
    <button data-star-level="3"><div class="percent-wrap"><span class="block" style="width: 3%;"></span></div></button>
    <button data-star-level="2"><div class="percent-wrap"><span class="block" style="width: 1%;"></span></div></button>
    <button data-star-level="1"><div class="percent-wrap"><span class="block" style="width: 1%;"></span></div></button>
  </div>
</body>
</html>
"""


def test_parse_search_dom_and_sanitization() -> None:
    res = parser.parse_search_html(SEARCH_DOM_HTML, query="vitamin d3", base_url="https://hk.iherb.com", currency="HKD")
    assert res["total_results"] == 1245
    assert len(res["products"]) == 2
    first = res["products"][0]
    assert first["id"] == "61864"
    assert "\x1b" not in first["title"]
    assert first["brand"] == "Example Brand"
    assert first["price"] == {"cents": 9850, "currency": "HKD", "display": "HK$98.50"}
    assert first["original_price"] == {"cents": 12000, "currency": "HKD", "display": "HK$120.00"}
    assert first["price_per_unit"]["per"] == "softgel"
    assert first["rating"] == 4.8
    assert first["review_count"] == 12345
    assert first["in_stock"] is True
    assert first["url"] == "https://hk.iherb.com/pr/example-brand-vitamin-d3-5000-iu-240-softgels/61864"
    assert res["products"][1]["in_stock"] is False


def test_parse_search_next_data() -> None:
    payload = {
        "props": {
            "pageProps": {
                "totalResults": 42,
                "products": [
                    {
                        "id": 1001,
                        "title": "Test Brand, Zinc Picolinate, 60 Capsules",
                        "brandName": "Test Brand",
                        "price": 9.99,
                        "listPrice": 12.99,
                        "currency": "USD",
                        "rating": 4.7,
                        "reviewCount": 321,
                        "inStock": True,
                        "url": "/pr/test-brand-zinc-60-capsules/1001",
                    }
                ],
            }
        }
    }
    blob = json.dumps(payload)
    html = f'<html><body><script id="__NEXT_DATA__" type="application/json">{blob}</script></body></html>'
    res = parser.parse_search_html(html, query="zinc", base_url="https://www.iherb.com", currency="USD")
    assert res["total_results"] == 42
    assert len(res["products"]) == 1
    assert res["products"][0]["id"] == "1001"
    assert res["products"][0]["price"]["cents"] == 999
    assert res["products"][0]["original_price"]["cents"] == 1299


def test_parse_category_data_cart_info_fallback() -> None:
    cart_info = json.dumps(
        {
            "lineItems": [
                {
                    "productId": 77712,
                    "productName": "Legacy Brand, Vitamin C, 100 Tablets",
                    "iURLMedium": "https://s3.images-iherb.com/leg/leg77712/m/1.jpg",
                    "listPrice": "$14.00",
                    "discountPrice": "$11.20",
                }
            ]
        }
    )
    html = f"""
    <div class="products">
      <div class="product">
        <a href="/pr/legacy-brand-vitamin-c/77712">Legacy</a>
        <button data-cart-info='{cart_info}'></button>
      </div>
    </div>
    """
    res = parser.parse_search_html(html, query="vitamin-c", base_url="https://www.iherb.com", currency="USD")
    assert len(res["products"]) == 1
    assert res["products"][0]["id"] == "77712"
    assert res["products"][0]["price"]["cents"] == 1120
    assert res["products"][0]["original_price"]["cents"] == 1400


def test_parse_top_sellers_legacy_rows() -> None:
    html = """
    <div class="best-sellers-row">
      <a href="https://www.iherb.com/pr/top-omega/55123">
        <img src="https://s3.images-iherb.com/top/top55123/m/1.jpg" />
      </a>
      <span>#1</span>
      <span>Top Brand, Omega-3, 180 Softgels</span>
      <span>ignored</span>
      <span>$19.95</span>
    </div>
    """
    items = parser.parse_top_sellers_html(html)
    assert len(items) == 1
    assert items[0]["id"] == "55123"
    assert items[0]["price"]["cents"] == 1995


def test_parse_product_detail_full() -> None:
    detail = parser.parse_product_html(PRODUCT_DETAIL_HTML, product_id="61864")
    assert detail is not None
    assert detail["id"] == "61864"
    assert detail["brand"] == "Example Brand"
    assert detail["price"] == {"cents": 1250, "currency": "USD", "display": "$12.50"}
    assert detail["original_price"] == {"cents": 1599, "currency": "USD", "display": "$15.99"}
    assert detail["in_stock"] is True
    assert detail["product_code"] == "EXB-61864"
    assert detail["upc"] == "012345678901"
    assert detail["shipping_weight"] == "0.25 lbs"
    assert "bone and immune" in detail["description"]
    assert "1 softgel daily" in detail["suggested_use"]
    assert "olive oil" in detail["ingredients"]
    assert "adults only" in detail["warnings"]
    assert detail["supplement_facts"]["serving_size"] == "1 Softgel"
    assert detail["supplement_facts"]["servings_per_container"] == "240"
    assert detail["supplement_facts"]["nutrients"][0]["name"] == "Vitamin D3 (as Cholecalciferol)"
    assert detail["review_distribution"] == {"5": 84.0, "4": 11.0, "3": 3.0, "2": 1.0, "1": 1.0}
    assert detail["categories"] == ["Supplements", "Vitamin D"]
    # Untrusted image host filtered out
    assert detail["photos"] == ["https://cloudinary.images-iherb.com/image/upload/images/exb/exb61864/l/1.jpg"]


def test_not_found_and_challenge_detection() -> None:
    assert parser.parse_product_html("<title>404</title>Page Not Found", product_id="99999") is None
    assert parser.is_challenge_page("<title>Just a moment...</title>", 403) is True
    assert parser.is_challenge_page("<html><body>Normal page</body></html>", 200) is False


def test_price_parser_locales() -> None:
    assert parser.parse_price_cents("$23.99") == 2399
    assert parser.parse_price_cents("23,99 €") == 2399
    assert parser.parse_price_cents("1,234.56") == 123456
    assert parser.parse_price_cents("1.234,56") == 123456
    assert parser.parse_price_cents("HK$1,000") == 100000
