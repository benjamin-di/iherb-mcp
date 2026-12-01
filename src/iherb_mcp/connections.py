"""Hosted My connections UI built on ``signin-window`` (``BrowserAuth`` + ``Relay`` + ``LoginClient``).

Authenticated users sign in through OIDC, launch a private noVNC browser window on ``iherb_login`` via ``Relay``,
and disconnect their saved iHerb session with a durable barrier persisted beside their session file.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from signin_window.client import LoginClient
from signin_window.connections import PageIdentity, badge
from signin_window.connections import page as connection_page
from signin_window.oidc import BrowserAuth, OIDCConfig
from signin_window.relay import AttemptContext, LinkLimited, Relay
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from .build_identity import BUILD
from .config import ConfigError, Settings
from .fsio import atomic_write_json, locked
from .service import Accounts

CONTROL_FILE = "connection.json"


def page_identity() -> PageIdentity:
    return PageIdentity(BUILD.service, BUILD.version, BUILD.source_revision)


def subject_person_id(issuer: str, subject: str) -> str:
    """Stable, filesystem-safe person identifier derived from immutable ``(issuer, subject)``."""
    digest = hashlib.sha256(f"{issuer.rstrip('/')}\0{subject}".encode()).hexdigest()[:24]
    return f"sub-{digest}"


class ConnectionControl:
    """Durable per-person control record (disconnect barrier + revision) stored beside ``session.bin``."""

    def __init__(self, directory: Path) -> None:
        self.path = Path(directory) / CONTROL_FILE
        self._lock_path = self.path.with_name(f".{CONTROL_FILE}.lock")

    def read(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (FileNotFoundError, OSError, ValueError):
            pass
        return {"disconnected": False, "revision": 0, "generation": 0}

    def disconnect(self) -> dict[str, Any]:
        with locked(self._lock_path):
            rec = self.read()
            rec["disconnected"] = True
            rec["revision"] = int(rec.get("revision") or 0) + 1
            rec["disconnected_at"] = time.time()
            atomic_write_json(self.path, rec)
            return rec

    def publish(self, *, expected_revision: int | None, generation: int) -> bool:
        """Clear disconnect barrier and advance revision atomically; returns False if revision is stale."""
        with locked(self._lock_path):
            rec = self.read()
            current_rev = int(rec.get("revision") or 0)
            if expected_revision is not None and current_rev != expected_revision:
                return False
            rec["disconnected"] = False
            rec["revision"] = current_rev + 1
            rec["generation"] = generation
            rec["connected_at"] = time.time()
            atomic_write_json(self.path, rec)
            return True


def configured_auth(settings: Settings, env: dict[str, str] | None = None) -> tuple[BrowserAuth, str | None]:
    source = os.environ if env is None else env
    if not settings.public_url:
        raise ConfigError("IHERB_PUBLIC_URL is required for Connections")
    try:
        claim = None if settings.subject_mode else source.get("IHERB_CONNECTIONS_ACCOUNT_CLAIM", "person_id")
        auth = BrowserAuth(
            OIDCConfig(
                source["IHERB_CONNECTIONS_ISSUER"].rstrip("/"),
                source["IHERB_CONNECTIONS_CLIENT_ID"],
                settings.public_url,
                settings.state_dir / "browser-sessions",
                cookie_name="__Host-iherb-connections",
                required_group=source.get("IHERB_CONNECTIONS_GROUP", "mcp-iherb"),
                claim_names=() if claim is None else (claim,),
            ),
            identity=page_identity(),
            home="/connections/",
        )
        return auth, claim
    except (ValueError, KeyError, OSError):
        raise ConfigError(
            "Configure IHERB_CONNECTIONS_ISSUER and IHERB_CONNECTIONS_CLIENT_ID for browser sign-in"
        ) from None


class Connections:
    """OIDC-guarded Connections page + ``signin-window`` Relay wired to ``Accounts``."""

    def __init__(
        self,
        accounts: Accounts,
        *,
        auth: BrowserAuth | None = None,
        claim: str | None = "person_id",
        client: LoginClient | None = None,
    ) -> None:
        self.accounts = accounts
        self.settings = accounts.settings
        if not self.settings.people_mode or self.settings.session_key is None:
            raise ConfigError("Connections requires people mode and IHERB_SESSION_KEY")
        if not self.settings.public_url or not self.settings.login_url or not self.settings.login_token:
            raise ConfigError("Connections requires IHERB_PUBLIC_URL, IHERB_LOGIN_URL, and IHERB_LOGIN_TOKEN")
        if auth is None:
            auth, claim = configured_auth(self.settings)
        self.auth = auth
        self.claim = claim
        self.prefix = urlsplit(self.settings.public_url).path.rstrip("/")
        self.path = self.prefix + "/connections/"
        self.client = client or LoginClient(self.settings.login_url, self.settings.login_token)
        self.relay = Relay(
            self.client,
            self.settings.public_url + "/connect",
            authorize=self.authorize,
            on_signed_in=self.on_signed_in,
        )

    def _person_id(self, user: Any) -> str:
        if self.settings.subject_mode:
            return subject_person_id(self.auth.config.issuer, str(user.subject))
        claim_val = (user.claims or {}).get(self.claim or "person_id")
        if not claim_val:
            raise ConfigError("OIDC session missing person_id claim")
        return str(claim_val)

    def authorize(self, connection: Any, link: Any, _action: str) -> Any:
        user = self.auth.current(connection)
        if user is None:
            return None
        owner = getattr(getattr(link, "context", None), "owner", "")
        if not owner or owner != self._person_id(user):
            return None
        return user

    def on_signed_in(self, link: Any, session_payload: dict[str, Any]) -> str:
        ctx = getattr(link, "context", None)
        owner = getattr(ctx, "owner", "")
        target_rev = int(getattr(ctx, "target", "0") or 0)
        svc = self.accounts.for_person(owner)
        ctrl = ConnectionControl(self.accounts.person_dir(owner))
        gen = svc.session.write(
            user_agent=str(session_payload.get("user_agent") or ""),
            cookies=list(session_payload.get("cookies") or []),
        )
        if not ctrl.publish(expected_revision=target_rev, generation=gen):
            return "Sign-in finished after a newer change; return to Connections to check status."
        return "iHerb session connected. You can close this tab and return to your assistant."

    def build_app(self) -> Starlette:
        routes: list[Any] = [
            Route("/connections/", self._index, methods=["GET"]),
            Route("/connections/start", self._start, methods=["POST"]),
            Route("/connections/disconnect", self._disconnect, methods=["POST"]),
            *self.auth.routes("/connections"),
            *self.relay.routes("/connect"),
        ]
        return Starlette(routes=routes)

    async def _index(self, request: Request) -> Response:
        user = self.auth.current(request)
        if user is None:
            return RedirectResponse(url="/connections/login", status_code=303)
        person = self._person_id(user)
        svc = self.accounts.for_person(person)
        ctrl = ConnectionControl(self.accounts.person_dir(person)).read()
        signed_in = svc.session.load() is not None and not ctrl.get("disconnected")
        rev = int(ctrl.get("revision") or 0)
        csrf = self.auth.csrf_token(request)
        status_badge = badge("Connected", "ok") if signed_in else badge("Not connected", "muted")
        body = (
            f"<section>{status_badge}"
            f'<form method="post" action="/connections/start">'
            f'<input type="hidden" name="csrf" value="{html.escape(csrf)}">'
            f'<input type="hidden" name="revision" value="{rev}">'
            f'<button type="submit">{"Reconnect iHerb" if signed_in else "Connect iHerb"}</button></form>'
        )
        if signed_in:
            body += (
                f'<form method="post" action="/connections/disconnect">'
                f'<input type="hidden" name="csrf" value="{html.escape(csrf)}">'
                f'<button type="submit">Disconnect</button></form>'
            )
        body += "</section>"
        return HTMLResponse(
            connection_page(
                "iHerb connection",
                body,
                intro="Sign in to iHerb in a private browser window. Nothing is typed or clicked for you.",
                identity=page_identity(),
            )
        )

    async def _start(self, request: Request) -> Response:
        user = self.auth.current(request)
        if user is None:
            return RedirectResponse(url="/connections/login", status_code=303)
        form = parse_qs((await request.body()).decode("utf-8", "replace"))
        if not self.auth.check_csrf(request, (form.get("csrf") or [""])[0]):
            return HTMLResponse("Invalid CSRF token", status_code=403)
        person = self._person_id(user)
        ctrl = ConnectionControl(self.accounts.person_dir(person)).read()
        rev = str(int(ctrl.get("revision") or 0))
        try:
            link = await run_in_threadpool(
                self.relay.create,
                context=AttemptContext(owner=person, requester=person, target=rev),
            )
        except LinkLimited:
            return HTMLResponse("Too many sign-in attempts; wait a few minutes and try again.", status_code=429)
        return RedirectResponse(url=link.url, status_code=303)

    async def _disconnect(self, request: Request) -> Response:
        user = self.auth.current(request)
        if user is None:
            return RedirectResponse(url="/connections/login", status_code=303)
        form = parse_qs((await request.body()).decode("utf-8", "replace"))
        if not self.auth.check_csrf(request, (form.get("csrf") or [""])[0]):
            return HTMLResponse("Invalid CSRF token", status_code=403)
        person = self._person_id(user)
        ctrl = ConnectionControl(self.accounts.person_dir(person))
        ctrl.disconnect()
        self.accounts.for_person(person).session.clear()
        return RedirectResponse(url="/connections/", status_code=303)


class BrowserRoutes:
    """ASGI middleware routing ``/connections/*`` and ``/connect/*`` to ``Connections`` ahead of MCP bearer auth."""

    def __init__(self, app: Any, *, connections: Connections) -> None:
        self.app = app
        self.connections = connections
        self.browser_app = connections.build_app()
        prefix = connections.prefix
        self._prefixes = (
            f"{prefix}/connections",
            f"{prefix}/connect",
        )

    def _matches(self, path: str) -> bool:
        return any(path == p or path.startswith(p + "/") for p in self._prefixes)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") in ("http", "websocket") and self._matches(str(scope.get("path") or "")):
            await self.browser_app(scope, receive, send)
            return
        await self.app(scope, receive, send)
