"""Closed error taxonomy for iherb-mcp (backed by ``mcp-account-kit``)."""

from __future__ import annotations

from mcp_account_kit.errors import ErrorCatalog, PublicErrorAction, ServiceError

NEXT_STEP: dict[str, str] = {
    "invalid_argument": "Fix the arguments and call again.",
    "not_signed_in": (
        "No iHerb browser session is saved yet. Call iherb_connect and follow its instructions to sign in "
        "through your browser."
    ),
    "connection_disconnected": (
        "Server access to this iHerb connection is disconnected. Call iherb_connect and open its link to reconnect."
    ),
    "session_expired": (
        "iHerb ended the saved session. Call iherb_connect to sign in again, then retry once iherb_status shows "
        "signed_in."
    ),
    "not_connected": (
        "This person does not have access to iHerb on this server. Tell them; the operator decides who has access. "
        "If you are an AI agent, do not change the server's settings."
    ),
    "blocked": (
        "iHerb or Cloudflare pushed back with a challenge or rate limit. Do not retry now; wait until the pause "
        "reported by iherb_status ends, or refresh your browser session via iherb_connect."
    ),
    "budget_exhausted": "Today's iHerb request budget is spent. It resets at 00:00 UTC.",
    "busy": "Another iHerb request is still running. Retry in a few seconds.",
    "upstream_error": "iHerb or the network failed. Retry once in a minute.",
    "schema_changed": (
        "iHerb's page structure changed and this server could not parse it. Tell the operator; other tools may "
        "still work."
    ),
    "internal_error": "iherb-mcp failed unexpectedly. Retry once; if it repeats, tell the operator.",
}

RETRYABLE = frozenset({"busy", "upstream_error", "internal_error"})
SIGN_IN_CODES = frozenset({"not_signed_in", "session_expired", "connection_disconnected"})

ACTION: dict[str, PublicErrorAction] = {
    **{code: "human_account_check" for code in SIGN_IN_CODES | {"not_connected"}},
    **{code: "retry_later" for code in ("blocked", "budget_exhausted", "busy", "upstream_error", "internal_error")},
    "schema_changed": "repair_local_infrastructure",
}

CATALOG = ErrorCatalog(
    next_step=NEXT_STEP,
    retryable=RETRYABLE,
    action={code: ACTION.get(code, "none") for code in NEXT_STEP},
    detail_codes=frozenset({"invalid_argument"}),
)


class IherbError(ServiceError):
    """A classified failure. ``log_detail`` is for logs only and must not carry secrets."""

    def __init__(
        self,
        code: str,
        detail: str | None = None,
        *,
        log_detail: str | None = None,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(
            CATALOG,
            code,
            detail,
            log_detail=log_detail,
            retry_after_seconds=retry_after_seconds,
        )


def invalid(detail: str) -> IherbError:
    return IherbError("invalid_argument", detail)
