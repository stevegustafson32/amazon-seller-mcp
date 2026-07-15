"""The seven read tools against seeded fixture data (acceptance checklist §8)."""

from __future__ import annotations

import pytest

from amazon_seller_mcp.mcp import tools
from tests.conftest import requires_db

pytestmark = requires_db


def test_query_ads_performance_campaign(conn):
    res = tools.query_ads_performance(conn, level="campaign")
    assert res["count"] == 2
    top = res["rows"][0]  # ordered by ad_cost desc
    assert top["campaign_id"] == "C-1"
    assert top["ad_cost"] == pytest.approx(420.0)
    assert top["ad_sales"] == pytest.approx(2100.0)
    assert top["acos"] == pytest.approx(0.20)
    assert top["roas"] == pytest.approx(5.0)
    assert top["ctr"] == pytest.approx(0.05)
    assert top["cvr"] == pytest.approx(0.20)


def test_find_search_term_waste(conn):
    res = tools.find_search_term_waste(conn)
    assert res["count"] == 2
    assert res["total_wasted_spend"] == pytest.approx(77.0)
    terms = {r["search_term"] for r in res["rows"]}
    assert terms == {"cheep widgets", "gadget knockoff"}
    assert res["rows"][0]["search_term"] == "cheep widgets"  # highest waste first


def test_find_keyword_harvest(conn):
    res = tools.find_keyword_harvest(conn)
    terms = {r["search_term"] for r in res["rows"]}
    assert terms == {"widget pro case", "heavy duty gadget"}
    assert "widget pro" not in terms  # already an exact keyword, excluded
    assert res["rows"][0]["search_term"] == "widget pro case"  # best converter first


def test_find_cannibalization(conn):
    res = tools.find_cannibalization(conn)
    assert res["status"] == "ok"
    assert res["count"] == 1
    row = res["rows"][0]
    assert row["asin"] == "B0AAA11111"
    assert row["search_query"] == "widget pro"
    assert row["organic_purchase_share"] == pytest.approx(0.72)
    assert row["ad_cost"] == pytest.approx(50.4)
    assert res["defensible_spend_at_risk"] == pytest.approx(50.4)


def test_get_sqp_share(conn):
    res = tools.get_sqp_share(conn)
    assert res["status"] == "ok"
    assert res["count"] == 3
    scoped = tools.get_sqp_share(conn, asin="B0AAA11111")
    assert scoped["count"] == 2


def test_get_buybox_status(conn):
    res = tools.get_buybox_status(conn)
    assert res["count"] == 2
    assert res["asins_you_win"] == 1
    yours = tools.get_buybox_status(conn, asin="B0AAA11111")
    assert yours["rows"][0]["winner_is_you"] is True
    theirs = tools.get_buybox_status(conn, asin="B0BBB22222")
    assert theirs["rows"][0]["winner_is_you"] is False


def test_get_pnl_snapshot(conn):
    res = tools.get_pnl_snapshot(conn)
    assert res["count"] == 2
    by_asin = {r["asin"]: r for r in res["rows"]}
    a = by_asin["B0AAA11111"]
    assert a["total_sales"] == pytest.approx(4900.0)
    assert a["ad_cost"] == pytest.approx(420.0)
    assert a["acos"] == pytest.approx(0.20)
    assert a["tacos"] == pytest.approx(0.0857, abs=1e-4)
    assert a["break_even_acos"] == pytest.approx(0.45)
    assert a["acos_verdict"] == "efficient"
    b = by_asin["B0BBB22222"]
    assert b["acos"] == pytest.approx(0.3333, abs=1e-4)
    assert b["acos_verdict"] == "acceptable"
