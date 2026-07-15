"""Test fixtures. Requires a Postgres reachable via TEST_DATABASE_URL (or
DATABASE_URL). Migrations run once per session; seed fixtures reload before each
DB test so every test starts from the same known state.
"""

from __future__ import annotations

import os

import pytest

from amazon_seller_mcp.shared import db

DSN = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")

requires_db = pytest.mark.skipif(DSN is None, reason="no TEST_DATABASE_URL/DATABASE_URL set")


@pytest.fixture(scope="session", autouse=True)
def _schema():
    if DSN is None:
        yield
        return
    db.run_migrations(DSN)
    yield
    db.close_pool()


@pytest.fixture
def conn():
    """A pooled connection against a freshly-seeded database."""
    if DSN is None:
        pytest.skip("no database configured")
    db.load_fixtures(DSN)
    with db.connection(DSN) as c:
        yield c
