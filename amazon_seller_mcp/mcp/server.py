"""Remote MCP server over Streamable HTTP, guarded by a bearer token.

The recipient's Claude/Cowork connects to this over the internet at the Railway
public URL. Every request must carry ``Authorization: Bearer <MCP_BEARER_TOKEN>``.
The server only reads Postgres, except the single approval-gated write path
(propose -> confirm) which reaches Amazon Ads.

Run:  python -m amazon_seller_mcp.mcp.server
"""

from __future__ import annotations

import hmac
import logging
import os
from typing import Any, Optional

from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

from ..shared import config, db
from ..shared.config import Settings
from . import tools

log = logging.getLogger("amazon_seller_mcp.server")


# ---------------------------------------------------------------------------
# Bearer auth as pure ASGI middleware.
# BaseHTTPMiddleware buffers responses and breaks Streamable HTTP; a pure ASGI
# wrapper only inspects the request and otherwise passes through untouched.
# ---------------------------------------------------------------------------
class BearerAuthMiddleware:
    def __init__(self, app, *, token: str, exempt_paths: set[str] | None = None) -> None:
        self.app = app
        self.expected = f"Bearer {token}"
        self.exempt = exempt_paths or set()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path", "") in self.exempt:
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        provided = headers.get(b"authorization", b"").decode("latin-1")
        if not hmac.compare_digest(provided, self.expected):
            resp = JSONResponse(
                {"error": "unauthorized: missing or invalid bearer token"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            return await resp(scope, receive, send)
        return await self.app(scope, receive, send)


async def _health(_request):
    return PlainTextResponse("ok")


def _build_bid_writer(settings: Settings) -> tools.BidWriter:
    """Construct the real Ads API bid writer (imported lazily to keep import light)."""
    from ..ingestion.ads_client import AdsClient

    return AdsClient.from_settings(settings)


def build_mcp(settings: Settings):
    """Create the FastMCP instance and register every tool."""
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("amazon-seller-mcp")
    dsn = settings.database_url
    _writer_holder: dict[str, Optional[tools.BidWriter]] = {"writer": None}

    def _writer() -> tools.BidWriter:
        if _writer_holder["writer"] is None:
            _writer_holder["writer"] = _build_bid_writer(settings)
        return _writer_holder["writer"]

    # --- Read tools -------------------------------------------------------
    @mcp.tool()
    def query_ads_performance(
        level: str = "campaign",
        start: Optional[str] = None,
        end: Optional[str] = None,
        campaign_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Sponsored Products performance (ACOS/ROAS/CTR/CVR) aggregated over a date
        range. level = campaign | target | search_term."""
        with db.connection(dsn) as conn:
            return tools.query_ads_performance(
                conn, level=level, start=start, end=end, campaign_id=campaign_id
            )

    @mcp.tool()
    def find_search_term_waste(
        start: Optional[str] = None, end: Optional[str] = None, min_clicks: int = 10
    ) -> dict[str, Any]:
        """Search terms that spent clicks but produced zero purchases — pure waste,
        ranked by wasted spend."""
        with db.connection(dsn) as conn:
            return tools.find_search_term_waste(conn, start=start, end=end, min_clicks=min_clicks)

    @mcp.tool()
    def find_keyword_harvest(
        start: Optional[str] = None,
        end: Optional[str] = None,
        min_purchases: int = 5,
        max_acos: Optional[float] = None,
    ) -> dict[str, Any]:
        """Converting search terms not yet promoted to their own exact keyword —
        harvest candidates."""
        with db.connection(dsn) as conn:
            return tools.find_keyword_harvest(
                conn, start=start, end=end, min_purchases=min_purchases, max_acos=max_acos
            )

    @mcp.tool()
    def find_cannibalization(min_organic_purchase_share: float = 0.5) -> dict[str, Any]:
        """Terms an ASIN already wins organically yet still pays to advertise
        (branded-defense overspend). Needs Brand Registry / SQP data."""
        with db.connection(dsn) as conn:
            return tools.find_cannibalization(
                conn, min_organic_purchase_share=min_organic_purchase_share
            )

    @mcp.tool()
    def get_sqp_share(
        asin: Optional[str] = None, week_start: Optional[str] = None
    ) -> dict[str, Any]:
        """Search Query Performance share (impressions/clicks/purchases) per query.
        Needs Brand Registry."""
        with db.connection(dsn) as conn:
            return tools.get_sqp_share(conn, asin=asin, week_start=week_start)

    @mcp.tool()
    def get_buybox_status(asin: Optional[str] = None) -> dict[str, Any]:
        """Latest Buy Box winner per ASIN and whether it's you."""
        with db.connection(dsn) as conn:
            return tools.get_buybox_status(conn, asin=asin)

    @mcp.tool()
    def get_pnl_snapshot(
        start: Optional[str] = None, end: Optional[str] = None, asin: Optional[str] = None
    ) -> dict[str, Any]:
        """Per-ASIN P&L: total sales, ad spend, ACOS, TACOS vs. break-even ACOS."""
        with db.connection(dsn) as conn:
            return tools.get_pnl_snapshot(conn, start=start, end=end, asin=asin)

    # --- Write path (approval-gated) -------------------------------------
    @mcp.tool()
    def propose_bid_change(
        target_id: str, proposed_bid: float, rationale: Optional[str] = None
    ) -> dict[str, Any]:
        """Propose a keyword bid change. Returns a diff and a one-time token.
        Writes nothing to Amazon — you must confirm."""
        with db.connection(dsn) as conn:
            return tools.propose_bid_change(
                conn, target_id=target_id, proposed_bid=proposed_bid, rationale=rationale
            )

    @mcp.tool()
    def confirm_bid_change(token: str) -> dict[str, Any]:
        """Apply a proposed bid change via Amazon Ads — only with a valid pending
        token from propose_bid_change."""
        with db.connection(dsn) as conn:
            return tools.confirm_bid_change(conn, token=token, writer=_writer())

    return mcp


def create_app(settings: Settings):
    """Build the ASGI app: FastMCP streamable-http + bearer auth + /healthz +
    the hosted Ads OAuth helper at /setup/ads-auth + the /dashboard page."""
    from .ads_auth import CALLBACK_PATH, make_ads_auth_route
    from .dashboard import DASHBOARD_PATH, make_dashboard_route

    mcp = build_mcp(settings)
    app = mcp.streamable_http_app()
    app.router.routes.append(Route("/healthz", _health))
    app.router.routes.append(Route(CALLBACK_PATH, make_ads_auth_route(settings), methods=["GET"]))
    app.router.routes.append(Route(DASHBOARD_PATH, make_dashboard_route(settings), methods=["GET"]))
    app.add_middleware(
        BearerAuthMiddleware,
        token=settings.mcp_bearer_token,
        # These routes enforce their own auth (bearer via header OR ?token= so they
        # work from a browser/bookmark; the Ads callback carries an issued state).
        exempt_paths={"/healthz", CALLBACK_PATH, DASHBOARD_PATH},
    )
    return app


def main() -> None:
    settings = config.load()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    import uvicorn

    app = create_app(settings)
    port = int(os.environ.get("PORT", "8000"))
    log.info("starting MCP web service on 0.0.0.0:%s (path /mcp)", port)
    uvicorn.run(app, host="0.0.0.0", port=port, log_level=settings.log_level)


if __name__ == "__main__":
    main()
