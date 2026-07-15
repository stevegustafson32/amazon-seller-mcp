"""Campaign / ad group / keyword metadata cache (ads_entities).

Report rows carry ids but not the current *bid*; the write path (propose/confirm)
needs the live bid to compute a diff. This module refreshes entity metadata from
the Ads management endpoints so ads_entities stays current.
"""

from __future__ import annotations

import json
import logging

import psycopg

from .ads_client import AdsClient
from .util import record_run, upsert

log = logging.getLogger("amazon_seller_mcp.ads_entities")


def _list(ads: AdsClient, path: str, content_type: str, key: str) -> list[dict]:
    resp = ads._request(
        "POST", path, content=json.dumps({}),
        extra_headers={"Content-Type": content_type, "Accept": content_type},
    )
    return resp.json().get(key, [])


def ingest_entities(conn: psycopg.Connection, ads: AdsClient) -> int:
    """Refresh campaigns and keywords into ads_entities."""
    with record_run(conn, "ads_entities") as c:
        campaigns = _list(ads, "/sp/campaigns/list",
                          "application/vnd.spCampaign.v3+json", "campaigns")
        keywords = _list(ads, "/sp/keywords/list",
                         "application/vnd.spKeyword.v3+json", "keywords")

        rows = []
        for cp in campaigns:
            rows.append({
                "entity_type": "campaign",
                "entity_id": str(cp["campaignId"]),
                "parent_id": None,
                "program": "sp",
                "name": cp.get("name"),
                "state": cp.get("state"),
                "bid": None,
                "match_type": None,
                "keyword_text": None,
            })
        for kw in keywords:
            rows.append({
                "entity_type": "keyword",
                "entity_id": str(kw["keywordId"]),
                "parent_id": str(kw.get("adGroupId", "")),
                "program": "sp",
                "name": None,
                "state": kw.get("state"),
                "bid": kw.get("bid"),
                "match_type": (kw.get("matchType") or "").lower() or None,
                "keyword_text": kw.get("keywordText"),
            })
        c.add(upsert(conn, "ads_entities", rows, ["entity_type", "entity_id"]))
    return len(rows)
