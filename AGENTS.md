# iherb-mcp

Public MCP server for iHerb modeled on the `hktvmall-mcp` architecture.

## Rules

- Run `make check` before landing any change (Ruff lint + format, `requirements-runtime.lock` parity, offline pytest).
- Never contact live `iherb.com` from CI or default tests; keep live probes behind `@pytest.mark.live`.
- Keep all iHerb HTTP I/O inside `src/iherb_mcp/site.py`; `tests/test_safety.py` enforces the network boundary,
  host/path allowlists, forbidden endpoints, and zero browser automation in `src/iherb_login/`.
- Never commit real cookies, account details, or personal records; use synthetic fixtures only.
- Update `requirements-runtime.lock` via `make lock` whenever `pyproject.toml` dependencies change.
