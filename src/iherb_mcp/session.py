"""Per-person session storage with optional AES-GCM sealing and strict cookie validation.

Cookies are accepted only for ``iherb.com`` and its subdomains. When ``session_key`` is configured, sessions are
encrypted at rest with AES-256-GCM using the person identifier as associated authenticated data (AAD), preventing
cross-person file swaps.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .fsio import atomic_write_bytes, atomic_write_json, file_key, locked, read_private

MAX_SESSION_BYTES = 512 * 1024
SEAL_MAGIC = b"IHBS1"
DEFAULT_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


class SessionError(Exception):
    """Saved session is unreadable, invalid, or tampered."""


@dataclass(frozen=True)
class SessionData:
    generation: int
    user_agent: str
    cookies: list[dict[str, Any]]
    saved_at: float
    account_hint: str | None = None


def preference_cookies(country: str, currency: str, language: str, *, limit: int = 48) -> dict[str, str]:
    """Build iHerb's region/currency preference cookies (``iher-pref1`` and ``ih-preference``)."""
    return {
        "iher-pref1": f"lan={language}&sccode={country}&scurcode={currency}&storeid=0&noitmes={limit}",
        "ih-preference": f"country={country}&currency={currency}&language={language}&store=0",
    }


def validate_cookies(cookies: Any) -> list[dict[str, Any]]:
    """Accept only iHerb cookies with well-formed fields."""
    if not isinstance(cookies, list):
        raise SessionError("cookies must be a list")
    out: list[dict[str, Any]] = []
    for raw in cookies:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        value = str(raw.get("value") or "")
        domain = str(raw.get("domain") or "").strip().lower()
        if not name or not domain:
            continue
        bare = domain.lstrip(".")
        if bare != "iherb.com" and not bare.endswith(".iherb.com"):
            continue
        expires = raw.get("expires")
        out.append(
            {
                "name": name,
                "value": value,
                "domain": domain,
                "path": str(raw.get("path") or "/"),
                "secure": bool(raw.get("secure", True)),
                "expires": int(expires) if isinstance(expires, int | float) and expires > 0 else None,
            }
        )
    return out


class LocalSession:
    def __init__(
        self,
        path: Path,
        *,
        person_id: str = "default",
        session_key: bytes | None = None,
        is_disconnected: Callable[[], bool] | None = None,
    ) -> None:
        self.path = Path(path)
        self.person_id = person_id
        self._key = session_key
        self._is_disconnected = is_disconnected
        self._lock = threading.RLock()
        self._lock_path = self.path.with_name(f".{self.path.name}.lock")
        self._file_key: tuple[int, int, int] | None = None
        self._cached: SessionData | None = None

    def _aad(self) -> bytes:
        return f"iherb-mcp:session:{self.person_id}".encode()

    def _decode(self, raw: bytes) -> dict[str, Any]:
        if self._key is not None:
            if not raw.startswith(SEAL_MAGIC) or len(raw) < len(SEAL_MAGIC) + 12 + 16:
                raise SessionError("sealed session has invalid format")
            nonce = raw[len(SEAL_MAGIC) : len(SEAL_MAGIC) + 12]
            ciphertext = raw[len(SEAL_MAGIC) + 12 :]
            try:
                plaintext = AESGCM(self._key).decrypt(nonce, ciphertext, self._aad())
            except Exception as exc:
                raise SessionError("sealed session decryption failed") from exc
            data = json.loads(plaintext.decode("utf-8"))
        else:
            data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise SessionError("session payload must be an object")
        return data

    def _encode(self, payload: dict[str, Any]) -> bytes:
        plaintext = (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
        if self._key is None:
            return plaintext
        nonce = os.urandom(12)
        ciphertext = AESGCM(self._key).encrypt(nonce, plaintext, self._aad())
        return SEAL_MAGIC + nonce + ciphertext

    def load(self) -> SessionData | None:
        with self._lock:
            if self._is_disconnected is not None and self._is_disconnected():
                self._file_key = None
                self._cached = None
                return None
            fk = file_key(self.path)
            if fk is None:
                self._file_key = None
                self._cached = None
                return None
            if fk == self._file_key and self._cached is not None:
                return self._cached
            try:
                raw = read_private(self.path, MAX_SESSION_BYTES)
            except FileNotFoundError:
                self._file_key = None
                self._cached = None
                return None
            except OSError as exc:
                raise SessionError(f"session unreadable: {type(exc).__name__}") from exc
            if len(raw) > MAX_SESSION_BYTES:
                raise SessionError("session file exceeds maximum size")
            data = self._decode(raw)
            cookies = validate_cookies(data.get("cookies", []))
            ua = str(data.get("user_agent") or DEFAULT_UA).strip() or DEFAULT_UA
            gen = int(data.get("generation") or 1)
            saved_at = float(data.get("saved_at") or 0.0)
            hint = str(data["account_hint"]) if data.get("account_hint") else None
            self._cached = SessionData(
                generation=gen,
                user_agent=ua,
                cookies=cookies,
                saved_at=saved_at,
                account_hint=hint,
            )
            self._file_key = fk
            return self._cached

    def write(
        self,
        *,
        user_agent: str,
        cookies: list[dict[str, Any]],
        account_hint: str | None = None,
    ) -> int:
        valid = validate_cookies(cookies)
        if not valid:
            raise SessionError("no valid iHerb cookies to save")
        with self._lock, locked(self._lock_path):
            existing = None
            try:
                existing = self.load()
            except SessionError:
                existing = None
            gen = (existing.generation + 1) if existing else 1
            payload: dict[str, Any] = {
                "generation": gen,
                "user_agent": (user_agent or DEFAULT_UA).strip(),
                "cookies": valid,
                "saved_at": time.time(),
            }
            if account_hint:
                payload["account_hint"] = account_hint
            if self._key is not None:
                atomic_write_bytes(self.path, self._encode(payload))
            else:
                atomic_write_json(self.path, payload)
            self._file_key = file_key(self.path)
            self._cached = SessionData(
                generation=gen,
                user_agent=payload["user_agent"],
                cookies=valid,
                saved_at=payload["saved_at"],
                account_hint=account_hint,
            )
            return gen

    def clear(self) -> bool:
        with self._lock, locked(self._lock_path):
            existed = self.path.exists()
            self.path.unlink(missing_ok=True)
            self._file_key = None
            self._cached = None
            return existed

    def cookie_dict(self) -> dict[str, str]:
        data = self.load()
        if data is None:
            return {}
        now = time.time()
        return {c["name"]: c["value"] for c in data.cookies if c.get("expires") is None or c["expires"] > now}
