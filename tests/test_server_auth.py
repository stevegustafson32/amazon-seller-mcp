"""Bearer-auth middleware rejects unauthenticated requests and passes valid ones.

No database or MCP SDK needed — the middleware is exercised over a dummy ASGI app
via httpx's async ASGI transport.
"""

from __future__ import annotations

import httpx
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from amazon_seller_mcp.mcp.server import BearerAuthMiddleware

TOKEN = "s3cret-bearer-token-value-1234567890"


def _app():
    async def root(_req):
        return PlainTextResponse("secret data")

    async def health(_req):
        return PlainTextResponse("ok")

    app = Starlette(routes=[Route("/mcp", root), Route("/healthz", health)])
    app.add_middleware(BearerAuthMiddleware, token=TOKEN, exempt_paths={"/healthz"})
    return app


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=_app()), base_url="http://test")


async def test_missing_token_rejected():
    async with _client() as c:
        r = await c.get("/mcp")
    assert r.status_code == 401


async def test_wrong_token_rejected():
    async with _client() as c:
        r = await c.get("/mcp", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401


async def test_valid_token_passes():
    async with _client() as c:
        r = await c.get("/mcp", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert r.text == "secret data"


async def test_health_is_exempt():
    async with _client() as c:
        r = await c.get("/healthz")
    assert r.status_code == 200
