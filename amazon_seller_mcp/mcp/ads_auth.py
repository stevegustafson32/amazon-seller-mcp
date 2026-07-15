"""Hosted Ads OAuth helper: GET /setup/ads-auth (build spec §10.3).

So a non-technical recipient can mint their Ads refresh token from the browser
without running anything locally. Flow:

  1. Recipient visits ``/setup/ads-auth`` with the MCP bearer token (header, or
     ``?token=`` so it works from a browser address bar). We verify it, issue a
     single-use ``state``, and redirect to Amazon's consent page.
  2. Amazon redirects back to ``/setup/ads-auth?code=...&state=...``. That callback
     carries no bearer header — possession of a valid state we just issued is the
     proof the flow started authenticated.
  3. We exchange the code for a refresh token, fetch the advertising profiles, and
     render them for the recipient to paste into Railway.

``scripts/get_ads_token.py`` is the local fallback that does the same via a
localhost callback. Tokens are rendered to the recipient's own browser only and
never logged.
"""

from __future__ import annotations

import hmac
import html
import logging
import secrets
import threading
import time
import urllib.parse

from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

from ..ingestion.ads_client import fetch_ads_profiles
from ..shared.config import ADS_HOSTS, Settings
from ..shared.lwa import LwaError, exchange_authorization_code

log = logging.getLogger("amazon_seller_mcp.ads_auth")

CONSENT_BASE = "https://www.amazon.com/ap/oa"
SCOPE = "advertising::campaign_management"
STATE_TTL_SECONDS = 600
CALLBACK_PATH = "/setup/ads-auth"


class StateStore:
    """Single-use, TTL'd OAuth ``state`` values. In-memory (mcp runs 1 replica)."""

    def __init__(self, ttl: int = STATE_TTL_SECONDS) -> None:
        self._ttl = ttl
        self._d: dict[str, float] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        expired = [s for s, t in self._d.items() if now - t > self._ttl]
        for s in expired:
            self._d.pop(s, None)

    def issue(self) -> str:
        state = secrets.token_urlsafe(24)
        now = time.time()
        with self._lock:
            self._prune(now)
            self._d[state] = now
        return state

    def consume(self, state: str) -> bool:
        if not state:
            return False
        now = time.time()
        with self._lock:
            self._prune(now)
            return self._d.pop(state, None) is not None


def _bearer_from(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.startswith("Bearer "):
        return header[len("Bearer "):]
    return request.query_params.get("token", "")


def _redirect_uri(settings: Settings, request: Request) -> str:
    base = settings.public_url()
    if not base:
        proto = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") \
            or request.url.netloc
        base = f"{proto}://{host}"
    return f"{base.rstrip('/')}{CALLBACK_PATH}"


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    doc = f"""<!doctype html><html><head><meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;max-width:720px;
margin:3rem auto;padding:0 1rem;line-height:1.5;color:#111}}
code,pre{{background:#f4f4f5;border-radius:6px}}code{{padding:.1rem .3rem}}
pre{{padding:1rem;overflow-x:auto;border:1px solid #e4e4e7}}
.ok{{color:#15803d}}.err{{color:#b91c1c}}</style></head><body>{body}</body></html>"""
    return HTMLResponse(doc, status_code=status)


def _need_auth_page() -> HTMLResponse:
    return _page(
        "Authorization required",
        "<h2 class='err'>Authorization required</h2>"
        "<p>Open this page with your MCP bearer token, e.g.:</p>"
        f"<pre>{html.escape(CALLBACK_PATH)}?token=YOUR_MCP_BEARER_TOKEN</pre>"
        "<p>(That is the <code>MCP_BEARER_TOKEN</code> you set in Railway.)</p>",
        status=401,
    )


def _error_page(message: str) -> HTMLResponse:
    return _page(
        "Ads authorization failed",
        f"<h2 class='err'>Ads authorization failed</h2><p>{html.escape(message)}</p>"
        f"<p><a href='{html.escape(CALLBACK_PATH)}'>Start over</a> "
        "(you'll need your bearer token).</p>",
        status=400,
    )


def _success_page(refresh_token: str, profiles: list[dict]) -> HTMLResponse:
    rows = []
    for p in profiles or []:
        acct = p.get("accountInfo", {}) or {}
        rows.append(
            f"<li><code>ADS_PROFILE_ID={html.escape(str(p.get('profileId')))}</code> "
            f"— {html.escape(str(acct.get('name', '?')))} / "
            f"{html.escape(str(p.get('countryCode', '?')))} / "
            f"{html.escape(str(acct.get('marketplaceStringId', '?')))}</li>"
        )
    profiles_html = (
        "<p>Pick the profile that matches your marketplace:</p><ul>" + "".join(rows) + "</ul>"
        if rows else
        "<p class='err'>No advertising profiles found for this account/region — "
        "confirm your Ads console is set up, then start over.</p>"
    )
    return _page(
        "Ads authorization complete",
        "<h2 class='ok'>Success — paste these into Railway</h2>"
        "<p>These are secrets. Copy them into your Railway service variables, then "
        "restart the service.</p>"
        f"<pre>ADS_REFRESH_TOKEN={html.escape(refresh_token)}</pre>"
        + profiles_html,
    )


def make_ads_auth_route(settings: Settings):
    """Build the async Starlette handler for GET /setup/ads-auth."""
    store = StateStore()

    async def handler(request: Request) -> HTMLResponse:
        params = request.query_params

        # --- Callback branch (authorized by a state we issued) ---
        if "error" in params:
            return _error_page(params.get("error_description") or params["error"])
        if "code" in params:
            if not store.consume(params.get("state", "")):
                return _error_page("Invalid or expired authorization state. Please start over.")
            redirect_uri = _redirect_uri(settings, request)
            try:
                tokens = exchange_authorization_code(
                    client_id=settings.ads_lwa_client_id,
                    client_secret=settings.ads_lwa_client_secret,
                    code=params["code"],
                    redirect_uri=redirect_uri,
                )
            except LwaError as exc:
                return _error_page(f"Token exchange failed: {exc}")
            try:
                profiles = fetch_ads_profiles(
                    tokens["access_token"], settings.ads_lwa_client_id,
                    ADS_HOSTS[settings.ads_region],
                )
            except Exception as exc:  # noqa: BLE001 — still show the refresh token
                log.warning("profile fetch failed after Ads auth: %s", exc)
                profiles = []
            log.info("ads oauth completed; rendered refresh token + %d profiles", len(profiles))
            return _success_page(tokens["refresh_token"], profiles)

        # --- Start branch (requires the MCP bearer token) ---
        provided = _bearer_from(request)
        if not provided or not hmac.compare_digest(provided, settings.mcp_bearer_token):
            return _need_auth_page()
        state = store.issue()
        redirect_uri = _redirect_uri(settings, request)
        consent = CONSENT_BASE + "?" + urllib.parse.urlencode({
            "client_id": settings.ads_lwa_client_id,
            "scope": SCOPE,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "state": state,
        })
        return RedirectResponse(consent, status_code=302)

    return handler
