"""Hosted Ads OAuth route (/setup/ads-auth) + state store + config public_url."""

from __future__ import annotations

import urllib.parse

import httpx
from starlette.applications import Starlette
from starlette.routing import Route

from amazon_seller_mcp.mcp import ads_auth
from amazon_seller_mcp.shared import config

ENV = {
    "SPAPI_LWA_CLIENT_ID": "sp-id", "SPAPI_LWA_CLIENT_SECRET": "sp-sec",
    "SPAPI_REFRESH_TOKEN": "sp-rt", "SPAPI_MARKETPLACE_ID": "ATVPDKIKX0DER",
    "SPAPI_REGION": "na",
    "ADS_LWA_CLIENT_ID": "ads-client-id", "ADS_LWA_CLIENT_SECRET": "ads-sec",
    "ADS_REFRESH_TOKEN": "ads-rt", "ADS_PROFILE_ID": "111", "ADS_REGION": "na",
    "DATABASE_URL": "postgresql://u:p@localhost:5432/db",
    "MCP_BEARER_TOKEN": "bearer-token-value-long-enough-123",
    "APP_URL": "https://example.up.railway.app",
}


def _settings():
    return config.load(ENV)


def _app():
    s = _settings()
    app = Starlette(routes=[Route(ads_auth.CALLBACK_PATH, ads_auth.make_ads_auth_route(s),
                                  methods=["GET"])])
    return app


def _client(app, follow_redirects=False):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                             base_url="https://example.up.railway.app",
                             follow_redirects=follow_redirects)


# --- StateStore ------------------------------------------------------------

def test_state_store_single_use():
    store = ads_auth.StateStore()
    s = store.issue()
    assert store.consume(s) is True
    assert store.consume(s) is False       # single-use
    assert store.consume("never-issued") is False
    assert store.consume("") is False


def test_config_public_url_prefers_app_url():
    s = _settings()
    assert s.public_url({}) == "https://example.up.railway.app"
    s2 = config.load({**ENV, "APP_URL": ""})
    assert s2.public_url({"RAILWAY_PUBLIC_DOMAIN": "auto.up.railway.app"}) == \
        "https://auto.up.railway.app"
    assert s2.public_url({}) is None


# --- Route: start branch ---------------------------------------------------

async def test_start_requires_bearer():
    async with _client(_app()) as c:
        r = await c.get("/setup/ads-auth")
    assert r.status_code == 401
    assert "Authorization required" in r.text


async def test_start_with_token_redirects_to_amazon():
    async with _client(_app()) as c:
        r = await c.get("/setup/ads-auth", params={"token": ENV["MCP_BEARER_TOKEN"]})
    assert r.status_code == 302
    loc = r.headers["location"]
    assert loc.startswith("https://www.amazon.com/ap/oa?")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
    assert q["client_id"] == ["ads-client-id"]
    assert q["redirect_uri"] == ["https://example.up.railway.app/setup/ads-auth"]
    assert q["scope"] == ["advertising::campaign_management"]
    assert q["state"]  # a state was issued


# --- Route: callback branch ------------------------------------------------

async def test_callback_rejects_unknown_state():
    async with _client(_app()) as c:
        r = await c.get("/setup/ads-auth", params={"code": "abc", "state": "bogus"})
    assert r.status_code == 400
    assert "Invalid or expired" in r.text


async def test_full_flow_renders_tokens(monkeypatch):
    monkeypatch.setattr(ads_auth, "exchange_authorization_code",
                        lambda **kw: {"refresh_token": "NEW-REFRESH-TOKEN",
                                      "access_token": "ACCESS"})
    monkeypatch.setattr(ads_auth, "fetch_ads_profiles",
                        lambda *a, **k: [{"profileId": 987654321,
                                          "countryCode": "US",
                                          "accountInfo": {"name": "Acme",
                                                          "marketplaceStringId": "ATVPDKIKX0DER"}}])
    app = _app()  # same app instance -> same state store across the two calls
    async with _client(app) as c:
        start = await c.get("/setup/ads-auth", params={"token": ENV["MCP_BEARER_TOKEN"]})
        state = urllib.parse.parse_qs(
            urllib.parse.urlparse(start.headers["location"]).query)["state"][0]
        cb = await c.get("/setup/ads-auth", params={"code": "auth-code", "state": state})
    assert cb.status_code == 200
    assert "ADS_REFRESH_TOKEN=NEW-REFRESH-TOKEN" in cb.text
    assert "ADS_PROFILE_ID=987654321" in cb.text
