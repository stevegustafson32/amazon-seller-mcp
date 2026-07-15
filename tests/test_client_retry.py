"""API clients refresh the token and retry once on 401/403 (build spec §10.3)."""

from __future__ import annotations

import httpx

from amazon_seller_mcp.ingestion.ads_client import AdsClient
from amazon_seller_mcp.ingestion.ratelimit import TokenBucket


class FakeLwa:
    def __init__(self):
        self.refreshes = 0

    def token(self):
        return "access-token"

    def force_refresh(self):
        self.refreshes += 1
        return "fresh-token"


def _client(handler) -> tuple[AdsClient, FakeLwa]:
    lwa = FakeLwa()
    http = httpx.Client(transport=httpx.MockTransport(handler))
    ads = AdsClient(lwa=lwa, client_id="cid", profile_id="pid",
                    base_url="https://ads.test", http=http,
                    limiter=TokenBucket(rate=1000, burst=1000))
    return ads, lwa


def test_401_triggers_refresh_and_retry_succeeds():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(401, text="expired")
        return httpx.Response(200, json={"ok": True})

    ads, lwa = _client(handler)
    resp = ads._request("GET", "/v2/profiles")
    assert resp.status_code == 200
    assert calls["n"] == 2          # retried once
    assert lwa.refreshes == 1       # forced a token refresh


def test_persistent_403_eventually_raises():
    def handler(request):
        return httpx.Response(403, text="forbidden")

    ads, lwa = _client(handler)
    try:
        ads._request("GET", "/v2/profiles")
        raised = False
    except Exception:
        raised = True
    assert raised
    assert lwa.refreshes == 1       # refreshed once, retried once, then gave up
