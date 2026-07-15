"""Amazon Ads API v3 async reporting -> normalized tables.

Each function requests one report type, maps the returned rows to a table, and
upserts. Report-type ids and column names for Ads v3 shift over time (the build
spec flags this) — keep the COLUMN maps here as the one place to adjust.
"""

from __future__ import annotations

import logging

import psycopg

from .ads_client import AdsClient
from .util import record_run, upsert

log = logging.getLogger("amazon_seller_mcp.ads_reports")


def _num(row: dict, *keys, default=0):
    for k in keys:
        if k in row and row[k] is not None:
            return row[k]
    return default


def ingest_sp_campaigns(conn: psycopg.Connection, ads: AdsClient, start: str, end: str) -> int:
    with record_run(conn, "ads_sp_campaign", (start, end)) as c:
        rows = ads.run_report(
            "spCampaigns", start, end,
            columns=["date", "campaignId", "campaignName", "impressions", "clicks",
                     "cost", "sales7d", "purchases7d"],
            group_by=["campaign"],
        )
        mapped = [{
            "date": r["date"],
            "campaign_id": str(r["campaignId"]),
            "campaign_name": r.get("campaignName"),
            "impressions": _num(r, "impressions"),
            "clicks": _num(r, "clicks"),
            "cost": _num(r, "cost"),
            "sales_7d": _num(r, "sales7d"),
            "purchases_7d": _num(r, "purchases7d"),
        } for r in rows]
        c.add(upsert(conn, "ads_sp_campaign", mapped, ["date", "campaign_id"]))
    return len(rows)


def ingest_sp_targets(conn: psycopg.Connection, ads: AdsClient, start: str, end: str) -> int:
    with record_run(conn, "ads_sp_target", (start, end)) as c:
        rows = ads.run_report(
            "spTargeting", start, end,
            columns=["date", "campaignId", "adGroupId", "targetId", "targeting",
                     "matchType", "impressions", "clicks", "cost", "sales7d", "purchases7d"],
            group_by=["targeting"],
        )
        mapped = [{
            "date": r["date"],
            "campaign_id": str(r["campaignId"]),
            "ad_group_id": str(r.get("adGroupId", "")),
            "target_id": str(r.get("targetId", "")),
            "targeting": r.get("targeting"),
            "match_type": r.get("matchType"),
            "impressions": _num(r, "impressions"),
            "clicks": _num(r, "clicks"),
            "cost": _num(r, "cost"),
            "sales_7d": _num(r, "sales7d"),
            "purchases_7d": _num(r, "purchases7d"),
        } for r in rows]
        c.add(upsert(conn, "ads_sp_target", mapped, ["date", "target_id"]))
    return len(rows)


def ingest_sp_search_terms(conn: psycopg.Connection, ads: AdsClient, start: str, end: str) -> int:
    with record_run(conn, "ads_sp_search_term", (start, end)) as c:
        rows = ads.run_report(
            "spSearchTerm", start, end,
            columns=["date", "campaignId", "adGroupId", "targetId", "keyword", "matchType",
                     "searchTerm", "impressions", "clicks", "cost", "sales7d", "purchases7d"],
            group_by=["searchTerm"],
        )
        mapped = [{
            "date": r["date"],
            "campaign_id": str(r["campaignId"]),
            "ad_group_id": str(r.get("adGroupId", "")),
            "target_id": str(r.get("targetId", "")),
            "keyword_text": r.get("keyword"),
            "match_type": r.get("matchType"),
            "search_term": r.get("searchTerm", ""),
            "impressions": _num(r, "impressions"),
            "clicks": _num(r, "clicks"),
            "cost": _num(r, "cost"),
            "sales_7d": _num(r, "sales7d"),
            "purchases_7d": _num(r, "purchases7d"),
        } for r in rows]
        c.add(upsert(conn, "ads_sp_search_term", mapped,
                     ["date", "campaign_id", "ad_group_id", "target_id", "search_term"]))
    return len(rows)


def ingest_sp_products(conn: psycopg.Connection, ads: AdsClient, start: str, end: str) -> int:
    with record_run(conn, "ads_sp_product", (start, end)) as c:
        rows = ads.run_report(
            "spAdvertisedProduct", start, end,
            columns=["date", "campaignId", "adGroupId", "advertisedSku", "advertisedAsin",
                     "impressions", "clicks", "cost", "sales7d", "purchases7d"],
            group_by=["advertiser"],
        )
        mapped = [{
            "date": r["date"],
            "campaign_id": str(r["campaignId"]),
            "ad_group_id": str(r.get("adGroupId", "")),
            "advertised_sku": r.get("advertisedSku"),
            "advertised_asin": r.get("advertisedAsin", ""),
            "impressions": _num(r, "impressions"),
            "clicks": _num(r, "clicks"),
            "cost": _num(r, "cost"),
            "sales_7d": _num(r, "sales7d"),
            "purchases_7d": _num(r, "purchases7d"),
        } for r in rows]
        c.add(upsert(conn, "ads_sp_product", mapped,
                     ["date", "campaign_id", "ad_group_id", "advertised_asin"]))
    return len(rows)


def _ingest_program_campaigns(conn, ads, start, end, *, table, source, report_type, ad_product):
    with record_run(conn, source, (start, end)) as c:
        rows = ads.run_report(
            report_type, start, end,
            columns=["date", "campaignId", "campaignName", "impressions", "clicks",
                     "cost", "sales", "purchases"],
            group_by=["campaign"], ad_product=ad_product,
        )
        mapped = [{
            "date": r["date"],
            "campaign_id": str(r["campaignId"]),
            "campaign_name": r.get("campaignName"),
            "impressions": _num(r, "impressions"),
            "clicks": _num(r, "clicks"),
            "cost": _num(r, "cost"),
            "sales": _num(r, "sales", "sales14d", "sales1d"),
            "purchases": _num(r, "purchases", "purchases14d"),
        } for r in rows]
        c.add(upsert(conn, table, mapped, ["date", "campaign_id"]))
    return len(rows)


def ingest_sb_campaigns(conn: psycopg.Connection, ads: AdsClient, start: str, end: str) -> int:
    return _ingest_program_campaigns(conn, ads, start, end, table="ads_sb_campaign",
                                     source="ads_sb_campaign", report_type="sbCampaigns",
                                     ad_product="SPONSORED_BRANDS")


def ingest_sd_campaigns(conn: psycopg.Connection, ads: AdsClient, start: str, end: str) -> int:
    return _ingest_program_campaigns(conn, ads, start, end, table="ads_sd_campaign",
                                     source="ads_sd_campaign", report_type="sdCampaigns",
                                     ad_product="SPONSORED_DISPLAY")


def ingest_all_sp(conn: psycopg.Connection, ads: AdsClient, start: str, end: str) -> None:
    ingest_sp_campaigns(conn, ads, start, end)
    ingest_sp_targets(conn, ads, start, end)
    ingest_sp_search_terms(conn, ads, start, end)
    ingest_sp_products(conn, ads, start, end)
