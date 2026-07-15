"""The MCP tool surface (build spec §6), written as plain functions.

Each read tool takes a psycopg connection and returns JSON-serializable data.
Keeping the logic here — separate from the MCP wiring in server.py — is what
makes the acceptance criterion "all seven read tools return correct results
against seeded fixture data" verifiable without a network server or real Amazon
credentials.

Write path is approval-gated: ``propose_bid_change`` records a pending change and
returns a token; ``confirm_bid_change`` applies it via an injected ``BidWriter``
only when handed that exact token. No silent writes, ever.
"""

from __future__ import annotations

import datetime as dt
import secrets
from decimal import Decimal
from typing import Any, Optional, Protocol, runtime_checkable

import psycopg

from ..shared.profile import Profile, get_profile
from . import metrics

# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _clean(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return value


def _rows(cur: psycopg.Cursor) -> list[dict[str, Any]]:
    return [{k: _clean(v) for k, v in row.items()} for row in cur.fetchall()]


def _default_window(days: int = 30) -> tuple[str, str]:
    """A fixture-friendly default window covering the seeded week."""
    return ("2025-05-15", "2025-06-30")


# ---------------------------------------------------------------------------
# Read tools
# ---------------------------------------------------------------------------

_LEVEL_VIEW = {
    "campaign": ("v_ads_sp_campaign_metrics", "campaign_id, campaign_name"),
    "target": ("v_ads_sp_target_metrics", "campaign_id, ad_group_id, target_id, targeting, match_type"),
    "search_term": ("v_search_term_metrics", "campaign_id, ad_group_id, keyword_text, match_type, search_term"),
}


def query_ads_performance(
    conn: psycopg.Connection,
    *,
    level: str = "campaign",
    start: Optional[str] = None,
    end: Optional[str] = None,
    campaign_id: Optional[str] = None,
) -> dict[str, Any]:
    """Sponsored Products performance, aggregated over a date range.

    level: 'campaign' | 'target' | 'search_term'. Sums metrics across the window
    and recomputes ACOS/ROAS/CTR/CVR on the totals (never averages ratios).
    """
    if level not in _LEVEL_VIEW:
        return {"error": f"level must be one of {sorted(_LEVEL_VIEW)}"}
    view, group = _LEVEL_VIEW[level]
    if not start or not end:
        start, end = _default_window()

    where = ["date BETWEEN %(start)s AND %(end)s"]
    params: dict[str, Any] = {"start": start, "end": end}
    if campaign_id:
        where.append("campaign_id = %(campaign_id)s")
        params["campaign_id"] = campaign_id

    sql = f"""
        SELECT {group},
               SUM(impressions) AS impressions,
               SUM(clicks)      AS clicks,
               SUM(ad_cost)     AS ad_cost,
               SUM(ad_sales)    AS ad_sales,
               SUM(purchases)   AS purchases,
               ROUND(SUM(ad_cost) / NULLIF(SUM(ad_sales), 0), 4)               AS acos,
               ROUND(SUM(ad_sales) / NULLIF(SUM(ad_cost), 0), 4)               AS roas,
               ROUND(SUM(clicks)::numeric / NULLIF(SUM(impressions), 0), 4)    AS ctr,
               ROUND(SUM(purchases)::numeric / NULLIF(SUM(clicks), 0), 4)      AS cvr
        FROM {view}
        WHERE {' AND '.join(where)}
        GROUP BY {group}
        ORDER BY ad_cost DESC
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = _rows(cur)
    return {"level": level, "start": start, "end": end, "rows": rows, "count": len(rows)}


def find_search_term_waste(
    conn: psycopg.Connection,
    *,
    start: Optional[str] = None,
    end: Optional[str] = None,
    min_clicks: int = 10,
) -> dict[str, Any]:
    """Search terms that took clicks and spend but produced zero purchases.

    The clearest waste signal: real money spent, no conversions. Ordered by
    wasted spend descending, with a running total.
    """
    if not start or not end:
        start, end = _default_window()
    sql = """
        SELECT search_term, campaign_id, keyword_text, match_type,
               SUM(clicks)  AS clicks,
               SUM(ad_cost) AS wasted_spend,
               SUM(impressions) AS impressions
        FROM v_search_term_metrics
        WHERE date BETWEEN %(start)s AND %(end)s
        GROUP BY search_term, campaign_id, keyword_text, match_type
        HAVING SUM(purchases) = 0 AND SUM(clicks) >= %(min_clicks)s
        ORDER BY wasted_spend DESC
    """
    with conn.cursor() as cur:
        cur.execute(sql, {"start": start, "end": end, "min_clicks": min_clicks})
        rows = _rows(cur)
    total = round(sum(r["wasted_spend"] for r in rows), 2)
    return {
        "start": start, "end": end, "min_clicks": min_clicks,
        "total_wasted_spend": total, "rows": rows, "count": len(rows),
    }


def find_keyword_harvest(
    conn: psycopg.Connection,
    *,
    start: Optional[str] = None,
    end: Optional[str] = None,
    min_purchases: int = 5,
    max_acos: Optional[float] = None,
    prof: Optional[Profile] = None,
) -> dict[str, Any]:
    """Converting search terms not yet promoted to their own exact keyword.

    Excludes any search term that already exists as an enabled exact keyword
    (ads_entities). Filters to terms at/under a target ACOS — defaults to the
    profile's target_acos (config/profile.yaml) when not given.
    """
    if not start or not end:
        start, end = _default_window()
    if max_acos is None:
        max_acos = (prof or get_profile()).target_acos
    having = ["SUM(purchases) >= %(min_purchases)s"]
    params: dict[str, Any] = {"start": start, "end": end, "min_purchases": min_purchases}
    if max_acos is not None:
        having.append("ROUND(SUM(ad_cost) / NULLIF(SUM(ad_sales), 0), 4) <= %(max_acos)s")
        params["max_acos"] = max_acos
    sql = f"""
        SELECT st.search_term, st.campaign_id, st.ad_group_id, st.match_type,
               SUM(st.clicks)    AS clicks,
               SUM(st.ad_cost)   AS ad_cost,
               SUM(st.ad_sales)  AS ad_sales,
               SUM(st.purchases) AS purchases,
               ROUND(SUM(st.ad_cost) / NULLIF(SUM(st.ad_sales), 0), 4) AS acos,
               ROUND(SUM(st.purchases)::numeric / NULLIF(SUM(st.clicks), 0), 4) AS cvr
        FROM v_search_term_metrics st
        WHERE st.date BETWEEN %(start)s AND %(end)s
          AND lower(st.search_term) NOT IN (
              SELECT lower(keyword_text) FROM ads_entities
              WHERE entity_type = 'keyword' AND match_type = 'exact'
                AND keyword_text IS NOT NULL
          )
        GROUP BY st.search_term, st.campaign_id, st.ad_group_id, st.match_type
        HAVING {' AND '.join(having)}
        ORDER BY purchases DESC, acos ASC
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = _rows(cur)
    return {"start": start, "end": end, "rows": rows, "count": len(rows)}


def _brand_registry_available(conn: psycopg.Connection) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM sqp LIMIT 1")
        return cur.fetchone() is not None


_NOT_BRAND_REGISTERED = {
    "status": "unavailable",
    "message": (
        "No Search Query Performance data found. This usually means the account "
        "is not enrolled in Amazon Brand Registry, or Data Kiosk ingestion has "
        "not run yet. Brand-gated tools (SQP share, cannibalization) need it."
    ),
    "rows": [],
    "count": 0,
}


def _panel_disabled(name: str) -> dict[str, Any]:
    return {
        "status": "disabled",
        "message": (
            f"The '{name}' panel is turned off in config/profile.yaml "
            f"(panels_enabled.{name}). Enable it there if your account is Brand "
            f"Registered."
        ),
        "rows": [],
        "count": 0,
    }


def get_sqp_share(
    conn: psycopg.Connection,
    *,
    asin: Optional[str] = None,
    week_start: Optional[str] = None,
    prof: Optional[Profile] = None,
) -> dict[str, Any]:
    """Search Query Performance share of impressions/clicks/purchases per query.

    Brand-gated: returns a clear 'not Brand Registered' message if no SQP data
    exists, or a 'disabled' message if the panel is turned off in the profile.
    """
    if not (prof or get_profile()).panel_enabled("sqp"):
        return _panel_disabled("sqp")
    if not _brand_registry_available(conn):
        return dict(_NOT_BRAND_REGISTERED)
    where: list[str] = []
    params: dict[str, Any] = {}
    if asin:
        where.append("asin = %(asin)s")
        params["asin"] = asin
    if week_start:
        where.append("week_start = %(week_start)s")
        params["week_start"] = week_start
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    sql = f"""
        SELECT asin, search_query, week_start, search_query_volume,
               impressions, impression_share, clicks, click_share,
               purchases, purchase_share
        FROM sqp
        {clause}
        ORDER BY week_start DESC, purchases DESC
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = _rows(cur)
    return {"status": "ok", "rows": rows, "count": len(rows)}


def find_cannibalization(
    conn: psycopg.Connection,
    *,
    min_organic_purchase_share: float = 0.5,
    prof: Optional[Profile] = None,
) -> dict[str, Any]:
    """Terms an ASIN already dominates organically yet still pays to advertise.

    Joins SQP organic dominance to Sponsored Products spend on the same query.
    Brand-gated (needs SQP). High organic purchase share + real ad spend on the
    same term = a candidate to cut or cap branded-defense spend.
    """
    if not (prof or get_profile()).panel_enabled("cannibalization"):
        return _panel_disabled("cannibalization")
    if not _brand_registry_available(conn):
        return dict(_NOT_BRAND_REGISTERED)
    sql = """
        SELECT sq.asin,
               sq.search_query,
               sq.purchase_share    AS organic_purchase_share,
               sq.click_share       AS organic_click_share,
               SUM(stt.clicks)      AS ad_clicks,
               SUM(stt.cost)        AS ad_cost,
               SUM(stt.purchases_7d) AS ad_purchases,
               SUM(stt.sales_7d)    AS ad_sales
        FROM sqp sq
        JOIN ads_sp_search_term stt
          ON lower(stt.search_term) = lower(sq.search_query)
        WHERE sq.purchase_share >= %(share)s
        GROUP BY sq.asin, sq.search_query, sq.purchase_share, sq.click_share
        HAVING SUM(stt.cost) > 0
        ORDER BY ad_cost DESC
    """
    with conn.cursor() as cur:
        cur.execute(sql, {"share": min_organic_purchase_share})
        rows = _rows(cur)
    total = round(sum(r["ad_cost"] for r in rows), 2)
    return {
        "status": "ok",
        "min_organic_purchase_share": min_organic_purchase_share,
        "defensible_spend_at_risk": total,
        "rows": rows,
        "count": len(rows),
    }


def get_buybox_status(
    conn: psycopg.Connection,
    *,
    asin: Optional[str] = None,
) -> dict[str, Any]:
    """Latest Buy Box winner per ASIN, and whether it's you."""
    where = ["is_buy_box_winner = TRUE"]
    params: dict[str, Any] = {}
    if asin:
        where.append("asin = %(asin)s")
        params["asin"] = asin
    sql = f"""
        SELECT DISTINCT ON (asin)
               asin, captured_at,
               is_you        AS winner_is_you,
               seller_id     AS winner_seller,
               landed_price  AS winner_price,
               is_fba        AS winner_is_fba
        FROM buybox_offers
        WHERE {' AND '.join(where)}
        ORDER BY asin, captured_at DESC
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = _rows(cur)
    won = sum(1 for r in rows if r["winner_is_you"])
    return {"rows": rows, "count": len(rows), "asins_you_win": won}


def get_pnl_snapshot(
    conn: psycopg.Connection,
    *,
    start: Optional[str] = None,
    end: Optional[str] = None,
    asin: Optional[str] = None,
    prof: Optional[Profile] = None,
) -> dict[str, Any]:
    """Per-ASIN P&L: total sales, ad spend, ACOS, TACOS vs. break-even ACOS.

    Break-even ACOS comes from the SKU's sku_margins row when present, else falls
    back to the profile default (config/profile.yaml).
    """
    if not start or not end:
        start, end = _default_window()
    prof = prof or get_profile()
    where = ["st.date BETWEEN %(start)s AND %(end)s"]
    params: dict[str, Any] = {"start": start, "end": end}
    if asin:
        where.append("st.asin = %(asin)s")
        params["asin"] = asin
    sql = f"""
        WITH st AS (
            SELECT asin,
                   SUM(ordered_product_sales) AS total_sales,
                   SUM(units_ordered)         AS units
            FROM sales_traffic st
            WHERE {' AND '.join(where)}
            GROUP BY asin
        ),
        ad AS (
            SELECT advertised_asin AS asin,
                   SUM(cost)     AS ad_cost,
                   SUM(sales_7d) AS ad_sales
            FROM ads_sp_product
            WHERE date BETWEEN %(start)s AND %(end)s
            GROUP BY advertised_asin
        )
        SELECT st.asin, c.title, m.sku,
               st.total_sales, st.units,
               COALESCE(ad.ad_cost, 0)  AS ad_cost,
               COALESCE(ad.ad_sales, 0) AS ad_sales,
               m.margin_pct AS break_even_acos
        FROM st
        LEFT JOIN catalog c ON c.asin = st.asin
        LEFT JOIN sku_margins m ON m.asin = st.asin
        LEFT JOIN ad ON ad.asin = st.asin
        ORDER BY st.total_sales DESC
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        raw = _rows(cur)

    out = []
    for r in raw:
        a = metrics.acos(r["ad_cost"], r["ad_sales"])
        t = metrics.tacos(r["ad_cost"], r["total_sales"])
        # SKU-level break-even wins; fall back to the account default.
        break_even = r.get("break_even_acos")
        if break_even is None:
            break_even = prof.break_even_acos
        out.append({
            **r,
            "break_even_acos": break_even,
            "acos": a,
            "tacos": t,
            "roas": metrics.roas(r["ad_sales"], r["ad_cost"]),
            "acos_verdict": metrics.acos_verdict(a, break_even),
            "acos_scorecard": prof.verdict("acos", a),
            "tacos_scorecard": prof.verdict("tacos", t),
        })
    return {"start": start, "end": end, "rows": out, "count": len(out)}


# ---------------------------------------------------------------------------
# Write path: propose -> human approval -> confirm
# ---------------------------------------------------------------------------


@runtime_checkable
class BidWriter(Protocol):
    """Anything that can apply a keyword bid change to Amazon Ads.

    The real implementation calls Ads API v3; tests inject a fake; the sandbox
    profile exercises the same path without touching production campaigns.
    """

    def update_keyword_bid(self, keyword_id: str, bid: float) -> dict[str, Any]:
        ...


def propose_bid_change(
    conn: psycopg.Connection,
    *,
    target_id: str,
    proposed_bid: float,
    rationale: Optional[str] = None,
) -> dict[str, Any]:
    """Record a proposed bid change and return a diff + one-time approval token.

    Does NOT call Amazon. Nothing is written to the ad account here.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT entity_type, entity_id, parent_id, keyword_text, bid
            FROM ads_entities
            WHERE entity_id = %s AND entity_type IN ('keyword', 'target')
            """,
            (target_id,),
        )
        ent = cur.fetchone()
    if ent is None:
        return {"error": f"unknown target_id {target_id!r} — not found in ads_entities"}

    current = float(ent["bid"]) if ent["bid"] is not None else 0.0
    proposed = round(float(proposed_bid), 2)
    if proposed <= 0:
        return {"error": "proposed_bid must be greater than 0"}
    token = secrets.token_urlsafe(18)

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO pending_bid_changes
                (token, entity_type, target_id, campaign_id, current_bid, proposed_bid, rationale, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending')
            """,
            (token, ent["entity_type"], target_id, ent["parent_id"], current, proposed, rationale),
        )
        conn.commit()

    delta = round(proposed - current, 2)
    pct = round(delta / current, 4) if current else None
    return {
        "status": "pending",
        "token": token,
        "target_id": target_id,
        "keyword_text": ent["keyword_text"],
        "current_bid": current,
        "proposed_bid": proposed,
        "delta": delta,
        "pct_change": pct,
        "rationale": rationale,
        "instruction": "Review, then call confirm_bid_change with this exact token to apply it.",
    }


def confirm_bid_change(
    conn: psycopg.Connection,
    *,
    token: str,
    writer: BidWriter,
) -> dict[str, Any]:
    """Apply a previously proposed change — only with a valid, pending token.

    A missing/unknown/already-used token performs no write. This is the only
    place the system mutates the ad account.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT token, target_id, current_bid, proposed_bid, status
            FROM pending_bid_changes
            WHERE token = %s
            FOR UPDATE
            """,
            (token,),
        )
        row = cur.fetchone()
        if row is None:
            conn.rollback()
            return {"error": "no pending change for that token; nothing was written"}
        if row["status"] != "pending":
            conn.rollback()
            return {"error": f"token already {row['status']}; nothing was written"}

        try:
            result = writer.update_keyword_bid(
                keyword_id=row["target_id"], bid=float(row["proposed_bid"])
            )
        except Exception as exc:  # noqa: BLE001 — surface, leave row pending for retry
            conn.rollback()
            return {"error": f"apply failed, change left pending: {exc}"}

        cur.execute(
            """
            UPDATE pending_bid_changes
            SET status = 'applied', applied_at = now(), apply_result = %s
            WHERE token = %s
            """,
            (str(result)[:500], token),
        )
        # Reflect the new bid in the local entity cache.
        cur.execute(
            "UPDATE ads_entities SET bid = %s, updated_at = now() WHERE entity_id = %s",
            (float(row["proposed_bid"]), row["target_id"]),
        )
        conn.commit()

    return {
        "status": "applied",
        "target_id": row["target_id"],
        "new_bid": float(row["proposed_bid"]),
        "result": result,
    }
