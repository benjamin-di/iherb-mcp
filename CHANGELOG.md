# Changelog

All notable changes to this project will be documented in this file.

## [0.1.0] - 2026-12-01

### Added

- Initial public release of `iherb-mcp` modeled on the `hktvmall-mcp` architecture.
- Batched product search (`iherb_search`), full product details with supplement facts, ingredients, warnings, and
  review breakdown (`iherb_get_products`), MCP Apps product card gallery (`iherb_show_products`), category browsing
  (`iherb_category`), top sellers (`iherb_top_sellers`), status (`iherb_status`), and connection guidance
  (`iherb_connect`).
- Multi-user per-person state isolation, optional AES-GCM session sealing, human-only browser sign-in
  (`iherb-mcp login`), host/path allowlists, pacing, UTC daily request budgets, and pushback pause breaker.
- Offline test suite covering safety boundaries, HTML/JSON-LD parsing, unit pricing, session sealing, multi-user
  isolation, and MCP wire protocol.
