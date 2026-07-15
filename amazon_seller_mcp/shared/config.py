"""Environment configuration for the Amazon Seller MCP.

Everything the deployment needs comes from environment variables (Railway injects
them). This module is the single source of truth: it loads them, validates them,
and — via ``describe_credentials`` — powers ``scripts/check_setup.py`` so a
non-technical recipient gets a green/red checklist before anything tries to boot.

Nothing here ever logs a secret value. ``check_setup`` prints a boolean/red-flag
report; the raw values stay in the process only.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable


class Region(str, Enum):
    NA = "na"
    EU = "eu"
    FE = "fe"


# SP-API endpoints per region (the "sellingpartnerapi" hosts).
SPAPI_HOSTS = {
    Region.NA: "https://sellingpartnerapi-na.amazon.com",
    Region.EU: "https://sellingpartnerapi-eu.amazon.com",
    Region.FE: "https://sellingpartnerapi-fe.amazon.com",
}

# Amazon Ads API v3 base URLs per region.
ADS_HOSTS = {
    Region.NA: "https://advertising-api.amazon.com",
    Region.EU: "https://advertising-api-eu.amazon.com",
    Region.FE: "https://advertising-api-fe.amazon.com",
}

# LWA token endpoint is global for both APIs.
LWA_TOKEN_URL = "https://api.amazon.com/auth/o2/token"

# A short, curated marketplace list so the DEPLOY_GUIDE can reference real IDs.
MARKETPLACES = {
    "ATVPDKIKX0DER": "US (amazon.com)",
    "A2EUQ1WTGCTBG2": "CA (amazon.ca)",
    "A1AM78C64UM0Y8": "MX (amazon.com.mx)",
    "A1F83G8C2ARO7P": "UK (amazon.co.uk)",
    "A1PA6795UKMFR9": "DE (amazon.de)",
    "A13V1IB3VIYZZH": "FR (amazon.fr)",
    "APJ6JRA9NG5V4": "IT (amazon.it)",
    "A1RKKUPIHCS9HS": "ES (amazon.es)",
    "A1VC38T7YXB528": "JP (amazon.co.jp)",
}


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or malformed."""


@dataclass(frozen=True)
class CredentialSpec:
    """One environment variable, described well enough for a checklist UI."""

    name: str
    group: str
    required: bool
    where_to_get: str
    secret: bool = True
    validate: Callable[[str], str | None] | None = None  # returns error text or None


def _validate_region(value: str) -> str | None:
    try:
        Region(value.lower())
    except ValueError:
        return f"must be one of na|eu|fe (got {value!r})"
    return None


def _validate_marketplace(value: str) -> str | None:
    if value not in MARKETPLACES:
        return f"unknown marketplace id {value!r}; see DEPLOY_GUIDE for valid ids"
    return None


def _validate_int(min_v: int, max_v: int) -> Callable[[str], str | None]:
    def _v(value: str) -> str | None:
        try:
            n = int(value)
        except ValueError:
            return f"must be an integer (got {value!r})"
        if not (min_v <= n <= max_v):
            return f"must be between {min_v} and {max_v} (got {n})"
        return None

    return _v


def _validate_bearer(value: str) -> str | None:
    if len(value) < 24:
        return "should be a long random string (>= 24 chars) — treat it like a password"
    return None


# The canonical, ordered list of every credential. Section 3 of the build spec.
CREDENTIALS: list[CredentialSpec] = [
    # --- SP-API ---
    CredentialSpec(
        "SPAPI_LWA_CLIENT_ID", "SP-API", True,
        "Amazon Developer Console → your app → LWA credentials (Client ID).",
    ),
    CredentialSpec(
        "SPAPI_LWA_CLIENT_SECRET", "SP-API", True,
        "Amazon Developer Console → your app → LWA credentials (Client Secret).",
    ),
    CredentialSpec(
        "SPAPI_REFRESH_TOKEN", "SP-API", True,
        "Seller Central → Manage Your Apps → your private app → Authorize → copy refresh token.",
    ),
    CredentialSpec(
        "SPAPI_MARKETPLACE_ID", "SP-API", True,
        "Your marketplace id (US = ATVPDKIKX0DER). See DEPLOY_GUIDE for others.",
        secret=False, validate=_validate_marketplace,
    ),
    CredentialSpec(
        "SPAPI_REGION", "SP-API", True,
        "na | eu | fe — the region of your marketplace.",
        secret=False, validate=_validate_region,
    ),
    # --- Ads API ---
    CredentialSpec(
        "ADS_LWA_CLIENT_ID", "Ads-API", True,
        "developer.amazon.com → Login with Amazon → your Security Profile → Client ID.",
    ),
    CredentialSpec(
        "ADS_LWA_CLIENT_SECRET", "Ads-API", True,
        "developer.amazon.com → your Security Profile → Client Secret.",
    ),
    CredentialSpec(
        "ADS_REFRESH_TOKEN", "Ads-API", True,
        "Run scripts/get_ads_token.py once — it prints this for you.",
    ),
    CredentialSpec(
        "ADS_PROFILE_ID", "Ads-API", True,
        "Printed by scripts/get_ads_token.py (your advertising profile id).",
        secret=False,
    ),
    CredentialSpec(
        "ADS_REGION", "Ads-API", True,
        "na | eu | fe — the region of your Ads account.",
        secret=False, validate=_validate_region,
    ),
    # --- Database ---
    CredentialSpec(
        "DATABASE_URL", "Database", True,
        "Railway injects this automatically when you add the Postgres plugin.",
    ),
    # --- MCP auth ---
    CredentialSpec(
        "MCP_BEARER_TOKEN", "MCP", True,
        "Any long random string you invent. Your Claude connector sends it as a bearer token.",
        validate=_validate_bearer,
    ),
    # --- Behavior ---
    CredentialSpec(
        "BACKFILL_DAYS", "Behavior", False,
        "How many trailing days to pull on first boot (default 30).",
        secret=False, validate=_validate_int(1, 365),
    ),
    CredentialSpec(
        "LOG_LEVEL", "Behavior", False,
        "debug | info | warning | error (default info).",
        secret=False,
    ),
    CredentialSpec(
        "APP_URL", "Behavior", False,
        "Public https URL of the MCP service (e.g. https://you.up.railway.app). "
        "Used to build the Ads /setup/ads-auth redirect. Auto-detected from "
        "RAILWAY_PUBLIC_DOMAIN when unset.",
        secret=False,
    ),
]


@dataclass(frozen=True)
class Settings:
    # SP-API
    spapi_lwa_client_id: str
    spapi_lwa_client_secret: str
    spapi_refresh_token: str
    spapi_marketplace_id: str
    spapi_region: Region
    # Ads
    ads_lwa_client_id: str
    ads_lwa_client_secret: str
    ads_refresh_token: str
    ads_profile_id: str
    ads_region: Region
    # DB
    database_url: str
    # MCP
    mcp_bearer_token: str
    # Behavior
    backfill_days: int = 30
    log_level: str = "info"
    app_url: str = ""

    @property
    def spapi_host(self) -> str:
        return SPAPI_HOSTS[self.spapi_region]

    @property
    def ads_host(self) -> str:
        return ADS_HOSTS[self.ads_region]

    def public_url(self, environ: dict[str, str] | None = None) -> str | None:
        """Best-effort public base URL for building OAuth redirect URIs.

        APP_URL wins; otherwise fall back to Railway's injected public domain.
        Returns None if neither is available (the route then derives it from the
        incoming request).
        """
        src = environ if environ is not None else os.environ
        if self.app_url:
            return self.app_url.rstrip("/")
        domain = (src.get("RAILWAY_PUBLIC_DOMAIN") or "").strip()
        if domain:
            return f"https://{domain}".rstrip("/")
        return None


def _env(name: str) -> str | None:
    v = os.environ.get(name)
    if v is not None:
        v = v.strip()
    return v or None


def check(environ: dict[str, str] | None = None) -> list[tuple[CredentialSpec, str | None]]:
    """Validate every credential.

    Returns a list of (spec, error_or_None). Used by check_setup.py to render a
    green/red checklist and by load() to fail loud. Never returns secret values.
    """
    src = environ if environ is not None else os.environ
    results: list[tuple[CredentialSpec, str | None]] = []
    for spec in CREDENTIALS:
        raw = src.get(spec.name)
        raw = raw.strip() if isinstance(raw, str) else raw
        if not raw:
            err = None if not spec.required else "missing"
            results.append((spec, err))
            continue
        err = spec.validate(raw) if spec.validate else None
        results.append((spec, err))
    return results


def load(environ: dict[str, str] | None = None) -> Settings:
    """Load and validate settings, or raise ConfigError listing every problem.

    Fails loud with a single aggregated message so the worker/web service never
    boots half-configured.
    """
    src = environ if environ is not None else os.environ
    problems = [
        f"  - {spec.name}: {err}"
        for spec, err in check(src)
        if err is not None
    ]
    if problems:
        raise ConfigError(
            "Configuration is incomplete. Run scripts/check_setup.py for details.\n"
            + "\n".join(problems)
        )

    def g(name: str, default: str | None = None) -> str:
        v = src.get(name)
        v = v.strip() if isinstance(v, str) else v
        return v if v else (default or "")

    return Settings(
        spapi_lwa_client_id=g("SPAPI_LWA_CLIENT_ID"),
        spapi_lwa_client_secret=g("SPAPI_LWA_CLIENT_SECRET"),
        spapi_refresh_token=g("SPAPI_REFRESH_TOKEN"),
        spapi_marketplace_id=g("SPAPI_MARKETPLACE_ID"),
        spapi_region=Region(g("SPAPI_REGION", "na").lower()),
        ads_lwa_client_id=g("ADS_LWA_CLIENT_ID"),
        ads_lwa_client_secret=g("ADS_LWA_CLIENT_SECRET"),
        ads_refresh_token=g("ADS_REFRESH_TOKEN"),
        ads_profile_id=g("ADS_PROFILE_ID"),
        ads_region=Region(g("ADS_REGION", "na").lower()),
        database_url=g("DATABASE_URL"),
        mcp_bearer_token=g("MCP_BEARER_TOKEN"),
        backfill_days=int(g("BACKFILL_DAYS", "30")),
        log_level=g("LOG_LEVEL", "info").lower(),
        app_url=g("APP_URL", ""),
    )
