"""Hosted My connections UI built on ``signin-window`` (``BrowserAuth`` + ``Relay`` + ``LoginClient``).

Authenticated users sign in through OIDC, launch a private noVNC browser window on ``iherb_login`` via ``Relay``,
and disconnect their saved iHerb session with a durable barrier persisted beside their session file.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from signin_window.client import LoginClient
from signin_window.connections import PageIdentity, badge
from signin_window.connections import page as connection_page
from signin_window.oidc import BrowserAuth, OIDCConfig
from signin_window.page import NO_RETRY, PageText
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
            home="/",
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
            text=PageText(
                service="iHerb",
                title="Connect your iHerb account",
                reconnect=True,
                auto_start=True,
                return_url=self.prefix + "/",
                notice="Use your password or email code — device passkeys aren't available in this remote window.",
                intro_html="Sign in to your own iHerb account.",
                no_retry=(*NO_RETRY, "stale_change"),
                identity=page_identity(),
            ).with_outcomes(
                stale_change=(
                    "<h1>Connection changed</h1>"
                    "<p>Sign-in finished after a newer change. Return to Connections to check status.</p>"
                ),
            ),
        )

    def _person_id(self, identity: dict[str, Any]) -> str:
        if self.settings.subject_mode:
            sub = identity.get("subject") or identity.get("sub")
            if not sub:
                raise ConfigError("OIDC session missing subject")
            return subject_person_id(self.auth.config.issuer, str(sub))
        claims = identity.get("claims") if isinstance(identity.get("claims"), dict) else {}
        claim_val = claims.get(self.claim or "person_id")
        if not claim_val:
            raise ConfigError("OIDC session missing person_id claim")
        return str(claim_val)

    def authorize(self, connection: Any, link: Any, _action: str) -> bool:
        identity = self.auth.identity(connection)
        if identity is None:
            return False
        owner = getattr(getattr(link, "context", None), "owner", "")
        return bool(owner and owner == self._person_id(identity))

    def on_signed_in(self, link: Any, session_payload: dict[str, Any]) -> str:
        ctx = getattr(link, "context", None)
        owner = getattr(ctx, "owner", "")
        try:
            target_rev = int(getattr(ctx, "target", "0") or 0)
            svc = self.accounts.for_person(owner)
            ctrl = ConnectionControl(self.accounts.person_dir(owner))
            gen = svc.session.write(
                user_agent=str(session_payload.get("user_agent") or ""),
                cookies=list(session_payload.get("cookies") or []),
            )
            if not ctrl.publish(expected_revision=target_rev, generation=gen):
                return "stale_change"
            return "connected"
        except (KeyError, TypeError, ValueError, OSError):
            return "failed"

    def build_app(self) -> Any:
        routes: list[Any] = [
            Route("/", self._index, methods=["GET", "HEAD"]),
            Route("/connections", self._redirect_home, methods=["GET", "HEAD"]),
            Route("/connections/", self._redirect_home, methods=["GET", "HEAD"]),
            Route("/connections/start", self._start, methods=["POST"]),
            Route("/connections/disconnect", self._disconnect, methods=["POST"]),
            *self.auth.routes(),
            *self.relay.routes("/connect"),
        ]
        app: Any = Starlette(routes=routes)
        wrap = getattr(self.auth, "middleware", None)
        return wrap(app) if callable(wrap) else app

    async def _redirect_home(self, _request: Request) -> Response:
        return RedirectResponse(url=self.prefix + "/", status_code=308, headers={"Cache-Control": "no-store"})

    async def _index(self, request: Request) -> Response:
        identity = self.auth.identity(request)
        if identity is None:
            return self.auth.entry(request)
        person = self._person_id(identity)
        svc = self.accounts.for_person(person)
        ctrl = ConnectionControl(self.accounts.person_dir(person)).read()
        signed_in = svc.session.load() is not None and not ctrl.get("disconnected")
        rev = int(ctrl.get("revision") or 0)
        status_badge = badge("Connected", "ok") if signed_in else badge("Not connected", "neutral")
        body = (
            f'<article><div class="card-head"><h2>iHerb account</h2>{status_badge}</div>'
            f'<div class="actions">'
            f'<form method="post" action="/connections/start">'
            f'<input type="hidden" name="revision" value="{rev}">'
            f'<button type="submit">{"Reconnect iHerb" if signed_in else "Connect iHerb"}</button></form>'
        )
        if signed_in:
            body += (
                '<form method="post" action="/connections/disconnect">'
                '<button type="submit" class="secondary">Disconnect</button></form>'
            )
        body += (
            '<form method="post" action="/connections/logout">'
            '<button type="submit" class="secondary">Sign out</button></form>'
            "</div></article>"
        )
        suite = self.auth.suite(request)
        return HTMLResponse(
            connection_page(
                "iHerb",
                body,
                intro="Sign in to iHerb in a private browser window. Nothing is typed or clicked for you.",
                login_url=self.path + "login",
                suite=suite,
                identity=page_identity(),
            ),
            headers={"Cache-Control": "no-store"},
        )

    async def _start(self, request: Request) -> Response:
        identity = self.auth.identity(request)
        if identity is None or not self.auth.origin_ok(request):
            return self.auth.refused(request)
        person = self._person_id(identity)
        ctrl = ConnectionControl(self.accounts.person_dir(person)).read()
        rev = str(int(ctrl.get("revision") or 0))
        try:
            link = await run_in_threadpool(
                self.relay.create,
                person,
                label="iHerb",
                context=AttemptContext(owner=person, requester=person, target=rev),
            )
        except LinkLimited:
            return HTMLResponse("Too many sign-in attempts; wait a few minutes and try again.", status_code=429)
        return RedirectResponse(url=link.url, status_code=303, headers={"Cache-Control": "no-store"})

    async def _disconnect(self, request: Request) -> Response:
        identity = self.auth.identity(request)
        if identity is None or not self.auth.origin_ok(request):
            return self.auth.refused(request)
        person = self._person_id(identity)
        ctrl = ConnectionControl(self.accounts.person_dir(person))
        ctrl.disconnect()
        self.accounts.for_person(person).session.clear()
        return RedirectResponse(url=self.prefix + "/", status_code=303, headers={"Cache-Control": "no-store"})


class BrowserRoutes:
    """ASGI middleware routing ``/``, ``/connections/*``, and ``/connect/*`` ahead of MCP bearer auth."""

    def __init__(self, app: Any, *, connections: Connections) -> None:
        self.app = app
        self.connections = connections
        self.browser_app = connections.build_app()
        prefix = connections.prefix
        self._home = prefix + "/"
        self._prefixes = (
            f"{prefix}/connections",
            f"{prefix}/connect",
        )

    def _matches(self, path: str) -> bool:
        if path == self._home:
            return True
        return any(path == p or path.startswith(p + "/") for p in self._prefixes)

    async def _run_lifespan(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        """Run the relay for as long as the host runs: it follows open sign-in windows without their page, and
        closes them on shutdown, before the server hears that it may exit."""
        async with contextlib.AsyncExitStack() as running:
            await running.enter_async_context(self.connections.relay.lifespan())

            async def forward(message: dict[str, Any]) -> None:
                if message["type"].startswith("lifespan.shutdown."):
                    await running.aclose()
                await send(message)

            await self.app(scope, receive, forward)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "lifespan":
            await self._run_lifespan(scope, receive, send)
            return
        if scope.get("type") in ("http", "websocket") and self._matches(str(scope.get("path") or "")):
            await self.browser_app(scope, receive, send)
            return
        await self.app(scope, receive, send)
