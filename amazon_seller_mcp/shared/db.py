"""Postgres connection pool + a tiny migration/fixture runner.

One pool per process. The worker and the MCP web service each open their own
against the same ``DATABASE_URL``. Everything is psycopg 3.
"""

from __future__ import annotations

import logging
import pathlib
from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

log = logging.getLogger("amazon_seller_mcp.db")

_POOL: ConnectionPool | None = None

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = _REPO_ROOT / "db" / "migrations"
VIEWS_FILE = _REPO_ROOT / "db" / "views.sql"
FIXTURES_DIR = _REPO_ROOT / "db" / "fixtures"


def get_pool(database_url: str) -> ConnectionPool:
    global _POOL
    if _POOL is None:
        _POOL = ConnectionPool(
            conninfo=database_url,
            min_size=1,
            max_size=8,
            kwargs={"row_factory": dict_row},
            open=True,
        )
    return _POOL


def close_pool() -> None:
    global _POOL
    if _POOL is not None:
        _POOL.close()
        _POOL = None


@contextmanager
def connection(database_url: str) -> Iterator[psycopg.Connection]:
    """Borrow a pooled connection. Commits on clean exit, rolls back on error."""
    pool = get_pool(database_url)
    with pool.connection() as conn:
        yield conn


def _apply_sql_file(conn: psycopg.Connection, path: pathlib.Path) -> None:
    sql = path.read_text(encoding="utf-8")
    if not sql.strip():
        return
    with conn.cursor() as cur:
        cur.execute(sql)


def run_migrations(database_url: str) -> list[str]:
    """Apply every db/migrations/*.sql then db/views.sql. Idempotent by design.

    Migrations must be written with IF NOT EXISTS / CREATE OR REPLACE so re-runs
    on every worker boot are safe. Returns the list of files applied.
    """
    applied: list[str] = []
    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    with connection(database_url) as conn:
        for path in files:
            log.info("applying migration %s", path.name)
            _apply_sql_file(conn, path)
            applied.append(path.name)
        if VIEWS_FILE.exists():
            log.info("applying views %s", VIEWS_FILE.name)
            _apply_sql_file(conn, VIEWS_FILE)
            applied.append(VIEWS_FILE.name)
        conn.commit()
    return applied


def load_fixtures(database_url: str) -> list[str]:
    """Load db/fixtures/*.sql — deterministic seed data for tests and demos.

    This is what lets all seven read tools return correct results *before any
    real Amazon credentials exist* (acceptance checklist item).
    """
    loaded: list[str] = []
    files = sorted(FIXTURES_DIR.glob("*.sql"))
    with connection(database_url) as conn:
        for path in files:
            log.info("loading fixture %s", path.name)
            _apply_sql_file(conn, path)
            loaded.append(path.name)
        conn.commit()
    return loaded
