# Contributing

Thank you for your interest in `iherb-mcp`!

## Development setup

```sh
make bootstrap
make check
```

`make check` runs Ruff lint + format checks, verifies `requirements-runtime.lock` matches `uv.lock`, and executes the
full offline test suite (no test in CI contacts live `iherb.com`).

## Design rules

- Never add checkout, payment, order-placement, address, or profile-mutation endpoints (`tests/test_safety.py` enforces
  this statically).
- Keep all network I/O inside `src/iherb_mcp/site.py` behind the host/path allowlist, pacing, budget, and pushback
  breaker.
- Never solve or bypass Cloudflare or anti-bot challenges in serving code.
- Use synthetic fixtures only; never commit real account data, cookies, or personal records.
- Run `make lock` after editing dependencies in `pyproject.toml`.
