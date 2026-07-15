"""Approval-gated write path: propose -> confirm, and every guard around it."""

from __future__ import annotations

from amazon_seller_mcp.mcp import tools
from tests.conftest import requires_db

pytestmark = requires_db


class FakeBidWriter:
    def __init__(self):
        self.calls = []

    def update_keyword_bid(self, keyword_id: str, bid: float):
        self.calls.append((keyword_id, bid))
        return {"keywordId": keyword_id, "code": "SUCCESS"}


def test_propose_returns_diff_and_token(conn):
    res = tools.propose_bid_change(conn, target_id="KW-1001", proposed_bid=1.50,
                                   rationale="raise on strong converter")
    assert res["status"] == "pending"
    assert res["current_bid"] == 1.20
    assert res["proposed_bid"] == 1.50
    assert res["delta"] == 0.30
    assert res["pct_change"] == 0.25
    assert res["token"]


def test_propose_unknown_target_errors(conn):
    res = tools.propose_bid_change(conn, target_id="KW-DOESNOTEXIST", proposed_bid=1.0)
    assert "error" in res


def test_confirm_requires_valid_token_no_write_otherwise(conn):
    writer = FakeBidWriter()
    res = tools.confirm_bid_change(conn, token="not-a-real-token", writer=writer)
    assert "error" in res
    assert writer.calls == []  # nothing written to Amazon


def test_full_round_trip_applies_once(conn):
    writer = FakeBidWriter()
    proposed = tools.propose_bid_change(conn, target_id="KW-1001", proposed_bid=1.50)
    token = proposed["token"]

    applied = tools.confirm_bid_change(conn, token=token, writer=writer)
    assert applied["status"] == "applied"
    assert applied["new_bid"] == 1.50
    assert writer.calls == [("KW-1001", 1.50)]

    # local entity cache reflects the new bid
    with conn.cursor() as cur:
        cur.execute("SELECT bid FROM ads_entities WHERE entity_id = 'KW-1001'")
        assert float(cur.fetchone()["bid"]) == 1.50

    # replay is rejected; no second write
    again = tools.confirm_bid_change(conn, token=token, writer=writer)
    assert "error" in again
    assert len(writer.calls) == 1
