"""Data Kiosk (GraphQL) ingestion: sales & traffic, and search query performance.

Data Kiosk runs GraphQL queries asynchronously and returns JSONL. Schemas evolve;
keep the query strings here as the single place to adjust. SQP is Brand-gated —
if the account is not Brand Registered the query returns no rows and the
brand-gated MCP tools degrade gracefully.
"""

from __future__ import annotations

import logging

import psycopg

from .sp_client import SpApiClient
from .util import record_run, upsert

log = logging.getLogger("amazon_seller_mcp.datakiosk")


def _sales_traffic_query(start: str, end: str) -> str:
    return f"""
    query SalesAndTraffic {{
      analytics_salesAndTraffic_2024_04_24 {{
        salesAndTrafficByAsin(
          startDate: "{start}"
          endDate: "{end}"
          aggregateBy: CHILD
        ) {{
          startDate
          childAsin
          sales {{ orderedProductSales {{ amount }} unitsOrdered }}
          traffic {{ sessions pageViews buyBoxPercentage unitSessionPercentage }}
        }}
      }}
    }}
    """


def ingest_sales_traffic(conn: psycopg.Connection, sp: SpApiClient, start: str, end: str) -> int:
    with record_run(conn, "sales_traffic", (start, end)) as c:
        rows = sp.run_kiosk_query(_sales_traffic_query(start, end))
        mapped = []
        for r in rows:
            node = r.get("salesAndTrafficByAsin", r)
            sales = node.get("sales", {}) or {}
            traffic = node.get("traffic", {}) or {}
            ops = (sales.get("orderedProductSales") or {}).get("amount", 0)
            mapped.append({
                "asin": node.get("childAsin", ""),
                "date": node.get("startDate"),
                "sku": None,
                "units_ordered": sales.get("unitsOrdered", 0) or 0,
                "ordered_product_sales": ops or 0,
                "sessions": traffic.get("sessions", 0) or 0,
                "page_views": traffic.get("pageViews", 0) or 0,
                "buy_box_pct": traffic.get("buyBoxPercentage", 0) or 0,
                "unit_session_pct": traffic.get("unitSessionPercentage", 0) or 0,
            })
        mapped = [m for m in mapped if m["asin"] and m["date"]]
        c.add(upsert(conn, "sales_traffic", mapped, ["asin", "date"]))
    return len(mapped)


def _sqp_query(start: str, end: str) -> str:
    return f"""
    query SearchQueryPerformance {{
      analytics_searchQueryPerformance_2024_04_24 {{
        searchQueryPerformanceByAsin(
          startDate: "{start}"
          endDate: "{end}"
        ) {{
          startDate
          asin
          searchQuery
          searchQueryVolume
          impressionData {{ totalCount asinCount }}
          clickData {{ totalCount asinCount }}
          purchaseData {{ totalCount asinCount }}
        }}
      }}
    }}
    """


def ingest_sqp(conn: psycopg.Connection, sp: SpApiClient, start: str, end: str) -> int:
    """Search Query Performance. Brand-gated: empty result if not Brand Registered."""
    with record_run(conn, "sqp", (start, end)) as c:
        rows = sp.run_kiosk_query(_sqp_query(start, end))
        mapped = []
        for r in rows:
            node = r.get("searchQueryPerformanceByAsin", r)
            imp = node.get("impressionData", {}) or {}
            clk = node.get("clickData", {}) or {}
            pur = node.get("purchaseData", {}) or {}

            def share(part):
                total = part.get("totalCount") or 0
                asin = part.get("asinCount") or 0
                return round(asin / total, 4) if total else 0

            mapped.append({
                "asin": node.get("asin", ""),
                "search_query": node.get("searchQuery", ""),
                "week_start": node.get("startDate"),
                "search_query_volume": node.get("searchQueryVolume", 0) or 0,
                "impressions": imp.get("asinCount", 0) or 0,
                "impression_share": share(imp),
                "clicks": clk.get("asinCount", 0) or 0,
                "click_share": share(clk),
                "purchases": pur.get("asinCount", 0) or 0,
                "purchase_share": share(pur),
            })
        mapped = [m for m in mapped if m["asin"] and m["search_query"] and m["week_start"]]
        c.add(upsert(conn, "sqp", mapped, ["asin", "search_query", "week_start"]))
    return len(mapped)
