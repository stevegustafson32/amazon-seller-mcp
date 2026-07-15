"""SP-API Reports API (flat-file) -> normalized tables.

Report type ids per build spec §6. Flat-file column headers vary by marketplace
and can shift; the map functions read columns defensively with .get().
"""

from __future__ import annotations

import logging
from typing import Optional

import psycopg

from .sp_client import SpApiClient
from .util import record_run, upsert

log = logging.getLogger("amazon_seller_mcp.sp_reports")

ORDERS = "GET_FLAT_FILE_ALL_ORDERS_DATA_BY_ORDER_DATE_GENERAL"
LISTINGS = "GET_MERCHANT_LISTINGS_ALL_DATA"
INVENTORY = "GET_FBA_MYI_UNSUPPRESSED_INVENTORY_DATA"
RETURNS = "GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA"
SETTLEMENTS = "GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2"


def _to_int(v, default=0) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _to_num(v, default=0.0) -> float:
    try:
        return float(str(v).replace(",", "").replace("$", ""))
    except (TypeError, ValueError):
        return default


def _date(v: Optional[str]) -> Optional[str]:
    if not v:
        return None
    return v[:10]  # ISO-ish prefix; Amazon returns e.g. 2025-06-03T...


def ingest_orders(conn: psycopg.Connection, sp: SpApiClient, start: str, end: str) -> int:
    with record_run(conn, "orders", (start, end)) as c:
        raw = sp.run_flat_file_report(ORDERS, start, end)
        mapped = [{
            "amazon_order_id": r.get("amazon-order-id", ""),
            "order_item_id": r.get("order-item-id", ""),
            "purchase_date": _date(r.get("purchase-date")),
            "sku": r.get("sku"),
            "asin": r.get("asin"),
            "quantity": _to_int(r.get("quantity")),
            "item_price": _to_num(r.get("item-price")),
            "item_status": r.get("item-status"),
            "marketplace_id": sp.marketplace_id,
        } for r in raw if r.get("amazon-order-id")]
        c.add(upsert(conn, "orders", mapped, ["amazon_order_id", "order_item_id"]))
    return len(mapped)


def ingest_listings(conn: psycopg.Connection, sp: SpApiClient, start: str, end: str) -> int:
    with record_run(conn, "listings") as c:
        raw = sp.run_flat_file_report(LISTINGS, start, end)
        mapped = [{
            "sku": r.get("seller-sku", ""),
            "asin": r.get("asin1") or r.get("asin"),
            "item_name": r.get("item-name"),
            "price": _to_num(r.get("price")),
            "quantity": _to_int(r.get("quantity")),
            "fulfillment": r.get("fulfillment-channel"),
            "status": r.get("status"),
        } for r in raw if r.get("seller-sku")]
        c.add(upsert(conn, "listings", mapped, ["sku"]))
    return len(mapped)


def ingest_inventory(conn: psycopg.Connection, sp: SpApiClient, snapshot_date: str) -> int:
    with record_run(conn, "inventory_fba") as c:
        raw = sp.run_flat_file_report(INVENTORY, snapshot_date, snapshot_date)
        mapped = [{
            "sku": r.get("sku", ""),
            "asin": r.get("asin"),
            "fnsku": r.get("fnsku"),
            "snapshot_date": snapshot_date,
            "afn_fulfillable": _to_int(r.get("afn-fulfillable-quantity")),
            "afn_inbound": _to_int(r.get("afn-inbound-working-quantity")),
            "afn_reserved": _to_int(r.get("afn-reserved-quantity")),
        } for r in raw if r.get("sku")]
        c.add(upsert(conn, "inventory_fba", mapped, ["sku", "snapshot_date"]))
    return len(mapped)
