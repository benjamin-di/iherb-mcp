"""Unit-price and canonical link/CDN allowlist tests."""

from __future__ import annotations

from iherb_mcp import links, units


def test_unit_prices_for_supplements_and_measures() -> None:
    caps = units.unit_price(1200, "Brand, Magnesium, 120 Veggie Capsules", currency="USD")
    assert caps == {"cents": 10, "currency": "USD", "display": "$0.10", "per": "capsule"}

    softgels = units.unit_price(2400, "Brand, Vitamin D3, 240 Softgels", currency="USD")
    assert softgels == {"cents": 10, "currency": "USD", "display": "$0.10", "per": "softgel"}

    powder = units.unit_price(2000, "Brand, Creatine Monohydrate, 500 g", currency="USD")
    assert powder == {"cents": 400, "currency": "USD", "display": "$4.00", "per": "100g"}

    liquid = units.unit_price(1500, "Brand, Liquid Vitamin D, 100 ml", currency="HKD")
    assert liquid == {"cents": 1500, "currency": "HKD", "display": "HK$15.00", "per": "100ml"}

    assert units.unit_price(1500, "Ambiguous 60-90 Capsules") is None
    assert units.unit_price(None, "120 Capsules") is None


def test_canonical_links_and_image_allowlist() -> None:
    assert (
        links.product_url("61864", "/pr/example-vitamin-d3/61864", base_url="https://hk.iherb.com")
        == "https://hk.iherb.com/pr/example-vitamin-d3/61864"
    )
    assert links.product_url("61864", "https://evil.example/pr/61864") == "https://www.iherb.com/pr/p/61864"
    assert links.product_url("not-a-number") is None

    ok_img = "https://cloudinary.images-iherb.com/image/upload/images/exb/exb61864/l/1.jpg"
    assert links.image_url(ok_img) == ok_img
    assert links.image_url("https://evil.example/a.jpg") is None
    assert links.image_url("http://cloudinary.images-iherb.com/a.jpg") is None
    assert links.photos([ok_img, "https://evil.example/x.jpg", ok_img]) == [ok_img]
