"""Brand-Registry graceful degradation + idempotent migrations."""

from __future__ import annotations

import os

from amazon_seller_mcp.mcp import tools
from amazon_seller_mcp.shared import db
from tests.conftest import DSN, requires_db

pytestmark = requires_db


def test_sqp_tools_degrade_when_not_brand_registered(conn):
    # Simulate a non-Brand-Registered account: no SQP data.
    with conn.cursor() as cur:
        cur.execute("TRUNCATE sqp")
    conn.commit()

    sqp = tools.get_sqp_share(conn)
    assert sqp["status"] == "unavailable"
    assert "Brand Registry" in sqp["message"]

    cann = tools.find_cannibalization(conn)
    assert cann["status"] == "unavailable"
    assert "Brand Registry" in cann["message"]


def test_migrations_are_idempotent():
    # Running twice must not raise (CREATE IF NOT EXISTS / CREATE OR REPLACE).
    first = db.run_migrations(DSN)
    second = db.run_migrations(DSN)
    assert "001_init.sql" in first
    assert "views.sql" in first
    assert second == first
