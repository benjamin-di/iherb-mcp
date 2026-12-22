# Changelog

All notable changes to this project will be documented in this file.

## [0.1.15] - 2026-12-23

### Fixed

- Trying a sign-in again while another one is open no longer uses up the link: it keeps working once the other sign-in has ended.

### Upgrade

- Action required: None.
- Rollback: compatible with the previous version.

## [0.1.14] - 2026-12-22

### Fixed

- The login service cancels a sign-in window that nobody has followed for two minutes, so a crash no longer blocks the next sign-in until the time limit. It comes with mcp-account-kit 0.4.

### Upgrade

- Action required: None.
- Rollback: compatible with the previous version.

## [0.1.13] - 2026-12-22

### Fixed

- Keep a finished iHerb sign-in when the page was closed: the server now runs the sign-in relay for its whole life and closes open sign-in windows on shutdown. Before, only an open page noticed that the sign-in had finished.
- Move to signin-window 1.0: a sign-in is no longer lost when a reply is lost, or blocked when the server restarts during it.

### Upgrade

- Action required: None.
- Rollback: compatible with the previous version.

## [0.1.12] - 2026-12-12

### Fixed

- Open the application directly through ordinary single sign-on and keep it signed out after local logout until the user starts sign-in again.

### Upgrade

- Action required: None.
- Rollback: compatible with 0.1.11. Restore the preceding application and its locked dependencies together.

## [0.1.11] - 2026-12-02

### Fixed

- Use a 44-character `MCP_BEARER_TOKEN` in the release server-image smoke test to match `mcp-account-kit`'s 32-character minimum bearer length.

## [0.1.10] - 2026-12-02

### Changed

- Adopted `mcp-account-kit==0.1.0` for shared bearer auth, atomic file I/O, build identity, structured JSONL logging, error catalog, rate-limit/budget state, encrypted session storage, and login-service runtime.
- Rebased `Dockerfile.login` onto pinned `ghcr.io/benjamin-di/mcp-login-base` to share the locked-down Chrome, noVNC, and `browser-node` base layers.

## [0.1.9] - 2026-12-02

### Fixed

- Use valid `orderHistoryTimeRange` enum values (`1` = last 30 days, `2` = last 6 months, default `2`) in
  `iherb_recent_orders` instead of `6` (which iHerb's `GetRecentOrders` API rejected with HTTP 400).
- Raise `IherbError("upstream_error")` in `Transport._fetch` on non-404 HTTP 4xx responses instead of silently
  returning empty results.

## [0.1.8] - 2026-12-02

### Fixed

- Switch `iherb_search`, `iherb_category`, `iherb_get_products`, and `iherb_show_products` from Cloudflare-challenged
  HTML scraping (`/search`, `/c/`, `/pr/p/`) to iHerb's first-party `catalog.app.iherb.com` JSON APIs
  (`POST /search/{query}`, `POST /category/{slug}`, `POST /search/{product_id}` + `ugc/api` review summary) with
  regional `Pref` headers and Cloudinary CDN image URLs.

### Added

- Fleet verification framework: skip-reason ledger (`tests/conftest.py`), schema-1 `surface.json` snapshot and 100%
  coverage ratchet (`scripts/surface.py`, `tests/test_surface_coverage.py`), and comprehensive Streamable HTTP +
  Connections wire E2E suite (`tests/test_e2e_wire.py`).

## [0.1.7] - 2026-12-01

### Fixed

- Return valid `signin-window` `PageText.outcomes` state keys (`"connected"`, `"stale_change"`, `"failed"`) from
  `Connections.on_signed_in()` so completed sign-ins display the success screen instead of falling back to `"failed"`
  (`"We could not confirm the connection"`).
- Configure `PageText` for iHerb (`service="iHerb"`, `title="Connect your iHerb account"`, `auto_start=True`,
  `reconnect=True`, `return_url="/"`, and build `identity`) on the `Relay`.

## [0.1.6] - 2026-12-01

### Fixed

- Pass required `key` (`person`) and `label="iHerb"` to `Relay.create(...)` in `POST /connections/start`, and test
  the real `Relay.create` + `GET /connect/<id>` viewer path end-to-end without mocking `Relay.create`.

## [0.1.5] - 2026-12-01

### Fixed

- Wrap `Connections.build_app()` with `BrowserAuth.middleware(...)` so `/connections/login` and `/connections/callback`
  have `request.scope["session"]` populated.

## [0.1.4] - 2026-12-01

### Fixed

- Sync `iherb_mcp.__version__` with `pyproject.toml` so embedded container build identity matches the release tag.

## [0.1.3] - 2026-12-01

### Fixed

- Skip POSIX-only `BrowserAuth` session-store test on Windows (`signin_window.oidc.BrowserStore` requires POSIX permissions).

## [0.1.2] - 2026-12-01

### Fixed

- Guard POSIX `0700` mode assertion in `tests/test_connections_ui.py` for Windows portability.

## [0.1.1] - 2026-12-01

### Fixed

- Fix hosted Connections UI (`BrowserAuth.identity()`, `origin_ok()`, `refused()`, and `suite()` calls) to match
  `signin-window>=0.17.1`, serve the Connections home page at `/` (redirecting `/connections` and `/connections/` to `/`),
  and create `<state_dir>/people` with mode `0700`.

## [0.1.0] - 2026-12-01

### Added

- Initial public release of `iherb-mcp` modeled on the `hktvmall-mcp` architecture:
  - **Catalog & discovery:** batched product search (`iherb_search`), full product details with supplement facts,
    ingredients, suggested use, warnings, and rating breakdown (`iherb_get_products`), MCP Apps product card gallery
    (`iherb_show_products`), category browsing (`iherb_category`), top sellers (`iherb_top_sellers`), and anonymous
    PII-stripped public reviews (`iherb_reviews`).
  - **Authenticated shopping:** cart read (`iherb_get_cart`), exact-quantity cart edits with soft caps
    (`requires_buyer_review`), mandatory read-back reconciliation, and clear-cart refusal (`iherb_update_cart`; never
    places or pays for orders), plus read-only order history (`iherb_recent_orders`).
  - **Sign-in & multi-user isolation:** `signin-window` browser login (`iherb-mcp login` + hosted `iherb-mcp-login`
    service + OIDC `Connections` UI mounted via `BrowserRoutes`), `catalog.app.iherb.com/catalog/currentUser` sign-in
    proof, durable `ConnectionControl` disconnect barriers, AES-256-GCM AAD-bound session sealing, and
    `(issuer, subject)` gateway header support.
  - **Safety & operations:** single allowlisted network module (`site.py`), shared egress `PacingGate`, 8 MiB
    response cap, UTC daily budgets, Cloudflare/429 pushback pause breaker, embedded build identity, multi-arch GHCR
    release workflow with read-only-root container smoke tests, and PyPI trusted publishing workflow.
