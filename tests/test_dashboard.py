"""Dashboard route: renders from fixture data, requires the bearer token."""

from __future__ import annotations

import httpx
from starlette.applications import Starlette
from starlette.routing import Route

from amazon_seller_mcp.mcp import dashboard
from amazon_seller_mcp.shared import config
from amazon_seller_mcp.shared import profile as profile_mod
from tests.conftest import DSN, requires_db

pytestmark = requires_db

TOKEN = "dashboard-bearer-token-long-enough-123"


def _settings():
    env = {
        "SPAPI_LWA_CLIENT_ID": "x", "SPAPI_LWA_CLIENT_SECRET": "x", "SPAPI_REFRESH_TOKEN": "x",
        "SPAPI_MARKETPLACE_ID": "ATVPDKIKX0DER", "SPAPI_REGION": "na",
        "ADS_LWA_CLIENT_ID": "x", "ADS_LWA_CLIENT_SECRET": "x", "ADS_REFRESH_TOKEN": "x",
        "ADS_PROFILE_ID": "1", "ADS_REGION": "na",
        "DATABASE_URL": DSN or "postgresql://u:p@localhost/db",
        "MCP_BEARER_TOKEN": TOKEN,
    }
    return config.load(env)


def _app():
    s = _settings()
    return Starlette(routes=[
        Route(dashboard.DASHBOARD_PATH, dashboard.make_dashboard_route(s), methods=["GET"]),
    ])


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_dashboard_requires_bearer(conn):
    async with _client(_app()) as c:
        r = await c.get("/dashboard")
    assert r.status_code == 401
    assert "Authorization required" in r.text


async def test_dashboard_renders_from_fixtures(conn):
    async with _client(_app()) as c:
        r = await c.get("/dashboard", params={"token": TOKEN})
    assert r.status_code == 200
    t = r.text
    assert "Honoree&#x27;s Book Selling Dashboard" in t or "Honoree's Book Selling Dashboard" in t
    for section in [
        "At a glance", "7-day sales", "Benchmark scorecard", "8-week trends",
        "Top books by profit", "Buy Box status", "Inventory health",
        "Negative list", "Harvest list",
    ]:
        assert section in t, f"missing section: {section}"
    # 7-day sales KPI = 4900 + 2100 = 7000
    assert "$7,000.00" in t


def test_gather_kpis_from_fixtures(conn):
    prof = profile_mod.load_profile()
    data = dashboard.gather(conn, prof)
    k = data["kpis"]
    assert k["sales"] == 7000          # 700*7 + 300*7
    assert k["units"] == 210           # 18*7 + 12*7
    assert k["ad_spend"] == 770        # 60*7 + 50*7 (campaign level)
    assert k["acos"] is not None
    # trends include the pre-window history (multiple weeks).
    assert len(data["trends"]) >= 3
    # scorecard has the four benchmark rows.
    metrics = {row["metric"] for row in data["scorecard"]}
    assert metrics == {"acos", "cpc", "ctr", "cvr"}
