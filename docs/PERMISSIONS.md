# Permissions and account isolation

`iherb-mcp` is designed for both single-user local use (stdio) and multi-user hosted deployments (streamable HTTP
behind an authenticating gateway).

## Modes

### 1. Local stdio (default)

- Runs as a subprocess of the local MCP client (Claude Code, Claude Desktop, Cursor).
- Stores state under the OS user state directory (or `IHERB_STATE_DIR`).
- No HTTP listener or bearer token is used.

### 2. Streamable HTTP (standalone or gateway-backed)

- Requires `MCP_BEARER_TOKEN` (16+ characters; comma-separated values supported for zero-downtime rotation).
  The server refuses to start over HTTP without one. Only `GET /health` is unauthenticated.
- When `IHERB_TRUSTED_PERSON_HEADER` is set (for example `X-Fleet-Person`), the server operates in **people mode**:
  - `IHERB_SESSION_KEY` (32-byte AES-256 key) is **required** at startup.
  - The caller's identity comes exclusively from the gateway's verified header on bearer-authenticated requests —
    never from a tool argument.
  - Missing or invalid person headers fail closed with `not_connected`.
  - Each person's session (`session.bin`) and budget (`state.json`) live under `<state_dir>/people/<person_id>/`.
  - Sealed sessions use AES-256-GCM with `iherb-mcp:session:<person_id>` as associated authenticated data (AAD), so
    one person's session file cannot be decrypted under another person's identity.
  - Egress pacing, total daily budget, and the Cloudflare/rate-limit pushback pause are shared in `shared.json`
    because all callers share the server's egress IP.

## Safety boundary

- No tool can place an order, submit payment details, edit addresses, or change account settings.
- `iherb-mcp login` opens a real browser window for the human to sign in; nothing in `src/iherb_login/` clicks,
  types, or fills credentials.
