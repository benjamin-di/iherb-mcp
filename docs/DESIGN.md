# Design record

Why `iherb-mcp` is built this way. [README.md](../README.md) is the user contract; [PERMISSIONS.md](PERMISSIONS.md)
documents multi-user isolation and session handling.

## Prior art (checked 2026-12-01)

Searches run before implementation:
- MCP Registry (`/v0/servers?search=iherb`): 0 servers.
- GitHub (`gh search repos "iherb mcp"`): 0 repositories.
- PyPI (`iherb-mcp`, `iherb-mcp-server`): both available (`404`).
- iHerb official endpoints: `https://hk.iherb.com/api/mcp` (`404`), `https://hk.iherb.com/.well-known/ucp` (`404`).
  iHerb runs a custom e-commerce stack behind Cloudflare, not Shopify, so Shopify Storefront MCP and Global Catalog
  MCP do not cover iHerb.
- Open-source reference inputs reviewed:
  - [`SeverinAlexB/iherb-cli`](https://github.com/SeverinAlexB/iherb-cli) (MIT, Rust): search DOM selectors
    (`div.product-cell-container`, `meta[itemprop='price']`, `span.price-olp`, `span#product-count`), product detail
    extraction (JSON-LD `Product` + `priceSpecification` strikethrough vs current, `#brand`, `input#share-email-model`,
    `#stock-status`, `#product-specs-list`, `#product-overview h3` sections, supplement facts table, review star
    distribution).
  - [`Stajor/iherb-api`](https://github.com/Stajor/iherb-api) (MIT, PHP): preference cookie format (`iher-pref1`),
    category `data-cart-info` fallback, `/Catalog/TopSellers/`.

Decision: **Build our own, publish directly as MIT public source (`benjamin-di/iherb-mcp`)**, following the
`hktvmall-mcp` architecture.

## Tool classification

All v1 tools are **R0 read-only**:

| Tool | Class | Notes |
|---|---|---|
| `iherb_search` | R0 read | Batched search (1..10 queries), paced and budgeted |
| `iherb_get_products` | R0 read | Batch detail fetch (1..10 ids) with supplement facts & warnings |
| `iherb_show_products` | R0 read | MCP Apps visual cards (`ui://iherb/products.html`) + text fallback |
| `iherb_category` | R0 read | Browse `/c/<slug>` |
| `iherb_top_sellers` | R0 read | Read `/Catalog/TopSellers/` |
| `iherb_status` | R0 read | Local state snapshot; optional budgeted canary with `check=true` |
| `iherb_connect` | R0 read | Static login instructions or Connections URL; starts nothing |

## Key decisions

| Decision | Why |
|---|---|
| Plain HTTP (`httpx`) in serving code + human-only `iherb-mcp login` browser window | Serving code never runs browser automation or solves Cloudflare challenges. Humans sign in or clear challenges once in a real browser window; the server reuses the session cookies and User-Agent. |
| Single network module (`site.py`) with host & path allowlists | Structural safety boundary pinned by `tests/test_safety.py`. Off-allowlist redirects are refused. |
| Read-only v1; no checkout/payment/order endpoints anywhere | Mirrors `hktvmall-mcp`'s "user pays on the merchant site" boundary. Authenticated cart edits and order history (Phase 2) will be added only after live authenticated endpoint shapes are captured and pinned with read-back verification. |
| Multi-user per-person state from commit 1 | `Accounts` isolates sessions, budgets, and error state under `people/<person_id>/`, sealed with AES-GCM bound to `person_id`, while sharing `shared.json` for egress IP pacing and pushback pauses. |
| Open Pydantic output schemas (`extra="allow"`) | Additive fields never break clients caching an older tool schema. |
| Integer money `{cents, currency, display}` + supplement unit pricing | Prevents LLM arithmetic errors on bare cents and makes per-capsule/per-serving/per-100g comparisons reliable. |
| MCP Apps product cards with exact CDN CSP | Renders product photos in hosts that support MCP Apps while keeping images strictly on iHerb's official CDNs and providing a self-contained text fallback. |

## Phase 2 roadmap (authenticated cart & order history)

Once iHerb's authenticated cart and order-history endpoints are captured from a signed-in session:
- Add `iherb_get_cart`, `iherb_update_cart` (R1 reversible write with exact-quantity semantics, soft/hard caps,
  `confirmed` guard, and mandatory read-back), and `iherb_recent_orders` (R0 read-only).
- Never add checkout, payment, voucher, address, or order-placement writes.
