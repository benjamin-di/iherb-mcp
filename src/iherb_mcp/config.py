"""Configuration from environment variables."""

from __future__ import annotations

import base64
import binascii
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

COUNTRY_SUBDOMAINS: dict[str, str] = {
    "US": "www",
    "HK": "hk",
    "GB": "uk",
    "UK": "uk",
    "DE": "de",
    "FR": "fr",
    "JP": "jp",
    "KR": "kr",
    "AU": "au",
    "CA": "ca",
    "SG": "sg",
    "TW": "tw",
    "CN": "cn",
    "EU": "eu",
}

CURRENCY_SYMBOLS: dict[str, str] = {
    "USD": "$",
    "HKD": "HK$",
    "EUR": "€",
    "GBP": "£",
    "JPY": "¥",
    "KRW": "₩",
    "CAD": "CA$",
    "AUD": "A$",
    "SGD": "S$",
    "CHF": "CHF ",
    "TWD": "NT$",
    "CNY": "¥",
}


class ConfigError(Exception):
    """Bad or missing configuration; raised at startup only."""


def default_state_dir() -> Path:
    from platformdirs import user_state_dir

    return Path(user_state_dir("iherb-mcp", appauthor=False))


def parse_key(raw: str) -> bytes:
    """Decode a 32-byte AES-256 key from standard or urlsafe base64 (or 64 hex chars)."""
    text = raw.strip()
    if re.fullmatch(r"[0-9a-fA-F]{64}", text):
        return bytes.fromhex(text)
    try:
        padded = text + "=" * (-len(text) % 4)
        key = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, binascii.Error) as exc:
        raise ValueError("IHERB_SESSION_KEY must be 32 bytes in base64 or 64 hex characters") from exc
    if len(key) != 32:
        raise ValueError("IHERB_SESSION_KEY must decode to exactly 32 bytes")
    return key


@dataclass(frozen=True)
class Settings:
    state_dir: Path
    country: str = "US"
    currency: str = "USD"
    language: str = "en-US"
    daily_budget: int = 1000
    account_daily_budget: int = 400
    total_daily_budget: int = 2000
    session_key: bytes | None = field(default=None, repr=False)
    login_url: str | None = None
    login_token: str | None = field(default=None, repr=False)
    public_url: str | None = None
    trusted_person_header: str | None = None
    trusted_issuer_header: str | None = None
    trusted_subject_header: str | None = None
    trusted_issuers: tuple[str, ...] = ()

    @property
    def subject_mode(self) -> bool:
        return self.trusted_issuer_header is not None and self.trusted_subject_header is not None

    @property
    def people_mode(self) -> bool:
        return self.trusted_person_header is not None or self.subject_mode

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Z]{2}", self.country):
            raise ConfigError("IHERB_COUNTRY must be a 2-letter ISO country code (e.g. US, HK, DE)")
        if not re.fullmatch(r"[A-Z]{3}", self.currency):
            raise ConfigError("IHERB_CURRENCY must be a 3-letter ISO currency code (e.g. USD, HKD, EUR)")
        if not re.fullmatch(r"[a-z]{2}(?:-[A-Z]{2})?", self.language):
            raise ConfigError("IHERB_LANGUAGE must look like en-US, zh-HK, de-DE")
        if self.login_url and (not self.login_token or len(self.login_token) < 32 or not self.session_key):
            raise ConfigError("IHERB_LOGIN_URL needs IHERB_LOGIN_TOKEN (32+ characters) and IHERB_SESSION_KEY")
        if (self.trusted_issuer_header is None) != (self.trusted_subject_header is None):
            raise ConfigError("IHERB_TRUSTED_ISSUER_HEADER and IHERB_TRUSTED_SUBJECT_HEADER go together")
        if self.trusted_person_header is not None and self.subject_mode:
            raise ConfigError(
                "Choose either IHERB_TRUSTED_PERSON_HEADER or "
                "IHERB_TRUSTED_ISSUER_HEADER/IHERB_TRUSTED_SUBJECT_HEADER, not both"
            )
        for name, value in (
            ("IHERB_TRUSTED_PERSON_HEADER", self.trusted_person_header),
            ("IHERB_TRUSTED_ISSUER_HEADER", self.trusted_issuer_header),
            ("IHERB_TRUSTED_SUBJECT_HEADER", self.trusted_subject_header),
        ):
            if value is not None and not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]{0,63}", value):
                raise ConfigError(f"{name} must be a valid HTTP header name")
        if self.subject_mode and self.trusted_issuer_header == self.trusted_subject_header:
            raise ConfigError("IHERB_TRUSTED_ISSUER_HEADER and IHERB_TRUSTED_SUBJECT_HEADER must differ")
        if self.people_mode and self.session_key is None:
            raise ConfigError("People mode requires IHERB_SESSION_KEY")

    @property
    def host(self) -> str:
        sub = COUNTRY_SUBDOMAINS.get(self.country, "www")
        return f"{sub}.iherb.com"

    @property
    def base_url(self) -> str:
        return f"https://{self.host}"

    @property
    def session_path(self) -> Path:
        return self.state_dir / ("session.bin" if self.session_key else "session.json")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        state_dir = (env.get("IHERB_STATE_DIR") or "").strip()
        country = (env.get("IHERB_COUNTRY") or "US").strip().upper()
        currency = (env.get("IHERB_CURRENCY") or "USD").strip().upper()
        language = (env.get("IHERB_LANGUAGE") or "en-US").strip()
        raw_key = (env.get("IHERB_SESSION_KEY") or "").strip()
        session_key: bytes | None = None
        if raw_key:
            try:
                session_key = parse_key(raw_key)
            except ValueError as exc:
                raise ConfigError(str(exc)) from None
        header = (env.get("IHERB_TRUSTED_PERSON_HEADER") or "").strip().lower() or None
        public_url = (env.get("IHERB_PUBLIC_URL") or "").strip().rstrip("/") or None
        return cls(
            state_dir=Path(state_dir).expanduser() if state_dir else default_state_dir(),
            country=country,
            currency=currency,
            language=language,
            daily_budget=_int(env, "IHERB_DAILY_BUDGET", 1000, 0, 100_000),
            account_daily_budget=_int(env, "IHERB_ACCOUNT_DAILY_BUDGET", 400, 0, 100_000),
            total_daily_budget=_int(env, "IHERB_TOTAL_DAILY_BUDGET", 2000, 0, 1_000_000),
            session_key=session_key,
            login_url=_internal_url(env),
            login_token=(env.get("IHERB_LOGIN_TOKEN") or "").strip() or None,
            public_url=public_url,
            trusted_person_header=header,
            trusted_issuer_header=(env.get("IHERB_TRUSTED_ISSUER_HEADER") or "").strip().lower() or None,
            trusted_subject_header=(env.get("IHERB_TRUSTED_SUBJECT_HEADER") or "").strip().lower() or None,
            trusted_issuers=_issuers(env),
        )


def _issuers(env: Mapping[str, str]) -> tuple[str, ...]:
    raw = (env.get("IHERB_TRUSTED_ISSUERS") or "").strip()
    if not raw:
        return ()
    return tuple(part.strip().rstrip("/") for part in raw.split(",") if part.strip())


def _internal_url(env: Mapping[str, str], name: str = "IHERB_LOGIN_URL") -> str | None:
    """The hosted login service runs beside this server: plain http on the private network, host and port only."""
    raw = (env.get(name) or "").strip().rstrip("/")
    if not raw:
        return None
    if not re.fullmatch(r"http://[a-z0-9][a-z0-9.-]{0,62}:[0-9]{2,5}", raw):
        raise ConfigError(f"{name} must name a private HTTP host and port")
    return raw


def _int(env: Mapping[str, str], name: str, default: int, minimum: int, maximum: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer") from None
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}")
    return value
