"""Login with Amazon (LWA) token exchange for both SP-API and Ads API.

Both APIs authenticate the same way: a long-lived refresh token is exchanged for
a short-lived access token at ``https://api.amazon.com/auth/o2/token``. Access
tokens live ~1 hour; we cache each one for 55 minutes and refresh lazily.

Tokens are never logged.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

import httpx

from .config import LWA_TOKEN_URL

log = logging.getLogger("amazon_seller_mcp.lwa")

_SKEW_SECONDS = 300  # refresh 5 min before real expiry


@dataclass
class _CachedToken:
    value: str
    expires_at: float


class LwaClient:
    """Thread-safe LWA access-token provider for one set of credentials.

    Construct one per API (SP-API, Ads). ``token()`` returns a valid access
    token, refreshing transparently when the cached one is near expiry.
    """

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        *,
        scope: str | None = None,
        http: httpx.Client | None = None,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._refresh_token = refresh_token
        self._scope = scope
        self._http = http or httpx.Client(timeout=30.0)
        self._owns_http = http is None
        self._lock = threading.Lock()
        self._cached: _CachedToken | None = None

    def token(self) -> str:
        now = time.time()
        with self._lock:
            if self._cached and self._cached.expires_at - _SKEW_SECONDS > now:
                return self._cached.value
            self._cached = self._refresh()
            return self._cached.value

    def force_refresh(self) -> str:
        """Discard the cached token and mint a fresh one.

        Called by the API clients when a call comes back 401/403 — the cached
        access token may have been revoked or invalidated before its clock
        expiry (build spec §10.3: retry on 401/403 once).
        """
        with self._lock:
            self._cached = self._refresh()
            return self._cached.value

    def _refresh(self) -> _CachedToken:
        data = {
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
        }
        if self._scope:
            data["scope"] = self._scope
        resp = self._http.post(LWA_TOKEN_URL, data=data)
        if resp.status_code != 200:
            # Do not include the body verbatim if it might echo secrets; LWA error
            # bodies are safe (error + description) but we keep it terse.
            raise LwaError(
                f"LWA token exchange failed ({resp.status_code}): "
                f"{resp.json().get('error_description', resp.text[:200])}"
            )
        payload = resp.json()
        expires_in = int(payload.get("expires_in", 3600))
        log.debug("refreshed LWA access token (expires_in=%ss)", expires_in)
        return _CachedToken(
            value=payload["access_token"],
            expires_at=time.time() + expires_in,
        )

    def close(self) -> None:
        if self._owns_http:
            self._http.close()


class LwaError(RuntimeError):
    pass


def exchange_authorization_code(
    *,
    client_id: str,
    client_secret: str,
    code: str,
    redirect_uri: str,
    http: httpx.Client | None = None,
) -> dict:
    """Exchange an OAuth authorization code for tokens (used by get_ads_token.py).

    Returns the raw token payload including ``refresh_token``.
    """
    client = http or httpx.Client(timeout=30.0)
    try:
        resp = client.post(
            LWA_TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "client_secret": client_secret,
            },
        )
        if resp.status_code != 200:
            raise LwaError(
                f"Authorization-code exchange failed ({resp.status_code}): "
                f"{resp.json().get('error_description', resp.text[:200])}"
            )
        return resp.json()
    finally:
        if http is None:
            client.close()
