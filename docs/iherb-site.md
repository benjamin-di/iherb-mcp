# iHerb web endpoints

Evidence record of the iHerb endpoints used by `iherb-mcp` (verified 2026-12-01 against `hk.iherb.com`,
`catalog.app.iherb.com`, and `checkout9.iherb.com`). No cookies, personal data, or real account records appear here.

## Public catalog & reviews (no sign-in required)

- **Search**: `GET https://<region>.iherb.com/search?kw=<q>&sr=<sort>&cids=<cat>&p=<page>`
  - Returns SSR HTML (`div.product-cell-container`, `meta[itemprop='price']`, `span.price-olp`, `a.stars`,
    `a.rating-count`, `span#product-count`).
- **Product detail**: `GET https://<region>.iherb.com/pr/p/<product_id>` (301 → canonical `/pr/<slug>/<product_id>`)
  - Contains `application/ld+json` (`@type: Product`, `offers.priceSpecification`) + DOM `#product-overview`,
    `#product-specs-list`, `.supplement-facts-container`.
- **Category**: `GET https://<region>.iherb.com/c/<slug>?sr=<sort>&p=<page>`
- **Top sellers**: `GET https://<region>.iherb.com/Catalog/TopSellers/` (`div.best-sellers-row`)
- **Public reviews (anonymous, no session cookies sent)**:
  - Summary & star breakdown: `GET https://<region>.iherb.com/ugc/api/product/<product_id>/review/summary`
  - Recent reviews: `GET https://<region>.iherb.com/ugc/api/review?pid=<product_id>&limit=<n>&sortId=6&lc=<lang>`

## Authenticated account, cart & order history

Requires a real browser session captured by `iherb-mcp login` or the hosted `signin-window` Connections page
(`.iHerbAuth.Cookies`, `ihr-account`, `ihr-cart`, `ihr-session-id1`).

- **Signed-in proof & identity**: `GET https://catalog.app.iherb.com/catalog/currentUser`
  - Returns `{id, hashId, email, welcomeName, rewardsCode, ...}`.
- **Cart headers**:
  - `Pref`: `{"lac":"<lang>","ctc":"<country>","crc":"<currency>","crs":"0","storeid":0}`
  - `CustomerId`: `aid` value from the `ihr-session-id1` cookie
  - `ih-exp-user-id`: value from `ih-exp-user-id` cookie when present
- **Read cart**: `GET https://checkout9.iherb.com/api/Carts/v2?keepSelectState=true`
- **Add to cart**: `POST https://checkout9.iherb.com/api/Carts/v2/lineitems`
  - Body: `{"lineItems":[{"productId":<int>,"quantity":<int>,"storeId":0}],"resourceView":0,"sourceModule":"Cart","keepSelectState":true}`
- **Update quantity (> 0)**: `PUT https://checkout9.iherb.com/api/Carts/v2/lineitem`
  - Body: `{"productId":<int>,"quantity":<int>,"sourceModule":"Cart"}`
- **Remove item(s)**: `DELETE https://checkout9.iherb.com/api/Carts/v2/lineitems/products`
  - Body: `{"lineItems":[<int>],"sourceModule":"Cart"}`
- **Recent orders (read-only JSON)**:
  - `GET https://checkout9.iherb.com/users/dashboard/api/GetRecentOrders?orderHistoryTimeRange=<1|2>` (`x-source: Web`; `1` = last 30 days, `2` = last 6 months; other values return HTTP 400)

## Explicitly excluded (enforced by `tests/test_safety.py`)

- No checkout submission, payment method, promo/voucher, address, profile, or clear-entire-cart endpoints exist in code.
- Users always complete checkout themselves at `https://checkout9.iherb.com/cart`.
