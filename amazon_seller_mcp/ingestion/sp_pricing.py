"""SP-API Product Pricing (synchronous): Buy Box + competitive price.

These endpoints answer per-ASIN in real time (no async report). Cadence is
2-6x/day (build spec §6). Captures are append-only snapshots keyed by capture time.
"""

from __future__ import annotations

import datetime as dt
import logging

import psycopg

from .sp_client import SpApiClient
from .util import record_run, upsert

log = logging.getLogger("amazon_seller_mcp.pricing")


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def ingest_buybox(conn: psycopg.Connection, sp: SpApiClient, asins: list[str]) -> int:
    captured_at = _now_iso()
    with record_run(conn, "buybox_offers") as c:
        rows = []
        for asin in asins:
            payload = sp.get_item_offers(asin)
            offers = (payload.get("payload") or {}).get("Offers", []) or []
            for o in offers:
                price = o.get("ListingPrice", {}) or {}
                landed = o.get("Shipping", {}) or {}
                rows.append({
                    "asin": asin,
                    "captured_at": captured_at,
                    "is_buy_box_winner": bool(o.get("IsBuyBoxWinner", False)),
                    "seller_id": o.get("SellerId"),
                    "is_you": bool(o.get("MyOffer", False)),
                    "landed_price": (price.get("Amount") or 0) + (landed.get("Amount") or 0),
                    "listing_price": price.get("Amount"),
                    "shipping": landed.get("Amount", 0) or 0,
                    "is_fba": (o.get("IsFulfilledByAmazon", False)),
                })
        # unique per (asin, captured_at, seller_id)
        seen = set()
        deduped = []
        for r in rows:
            key = (r["asin"], r["captured_at"], r["seller_id"])
            if key in seen:
                continue
            seen.add(key)
            deduped.append(r)
        c.add(upsert(conn, "buybox_offers", deduped, ["asin", "captured_at", "seller_id"]))
    return len(rows)


def ingest_competitive_price(conn: psycopg.Connection, sp: SpApiClient, asins: list[str]) -> int:
    captured_at = _now_iso()
    with record_run(conn, "competitive_price") as c:
        payload = sp.get_competitive_pricing(asins)
        items = payload.get("payload", []) or []
        rows = []
        for item in items:
            asin = item.get("ASIN") or (item.get("Product", {}).get("Identifiers", {})
                                        .get("MarketplaceASIN", {}).get("ASIN"))
            comp = (item.get("Product", {}).get("CompetitivePricing", {})
                    .get("CompetitivePrices", [])) or []
            for cp in comp:
                price = cp.get("Price", {}).get("ListingPrice", {}) or {}
                rows.append({
                    "asin": asin,
                    "captured_at": captured_at,
                    "condition": cp.get("condition", "New"),
                    "landed_price": price.get("Amount"),
                    "listing_price": price.get("Amount"),
                })
        c.add(upsert(conn, "competitive_price", rows, ["asin", "captured_at", "condition"]))
    return len(rows)
