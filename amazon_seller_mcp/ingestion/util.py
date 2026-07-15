"""Small ingestion helpers: generic upsert + ingestion_runs bookkeeping."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Iterable

import psycopg
from psycopg import sql

log = logging.getLogger("amazon_seller_mcp.ingest")


def upsert(conn: psycopg.Connection, table: str, rows: list[dict[str, Any]],
           conflict: list[str]) -> int:
    """Insert rows, updating non-key columns ON CONFLICT. Returns rows written.

    Natural key = ``conflict`` columns (Amazon ids + date). All rows must share
    the same column set.
    """
    if not rows:
        return 0
    cols = list(rows[0].keys())
    update_cols = [c for c in cols if c not in conflict]
    insert = sql.SQL("INSERT INTO {tbl} ({cols}) VALUES ({ph})").format(
        tbl=sql.Identifier(table),
        cols=sql.SQL(", ").join(map(sql.Identifier, cols)),
        ph=sql.SQL(", ").join(sql.Placeholder() * len(cols)),
    )
    if update_cols:
        conflict_clause = sql.SQL(" ON CONFLICT ({keys}) DO UPDATE SET {sets}").format(
            keys=sql.SQL(", ").join(map(sql.Identifier, conflict)),
            sets=sql.SQL(", ").join(
                sql.SQL("{c} = EXCLUDED.{c}").format(c=sql.Identifier(c)) for c in update_cols
            ),
        )
    else:
        conflict_clause = sql.SQL(" ON CONFLICT ({keys}) DO NOTHING").format(
            keys=sql.SQL(", ").join(map(sql.Identifier, conflict)),
        )
    stmt = insert + conflict_clause
    with conn.cursor() as cur:
        cur.executemany(stmt, [[r[c] for c in cols] for r in rows])
    conn.commit()
    return len(rows)


class _Counter:
    def __init__(self) -> None:
        self.rows = 0

    def add(self, n: int) -> None:
        self.rows += n


@contextmanager
def record_run(conn: psycopg.Connection, source: str,
               window: tuple[str, str] | None = None):
    """Log one ingestion_runs row: running -> ok/error, with rows_written."""
    ws, we = (window or (None, None))
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO ingestion_runs (source, status, window_start, window_end) "
            "VALUES (%s, 'running', %s, %s) RETURNING id",
            (source, ws, we),
        )
        run_id = cur.fetchone()["id"]
    conn.commit()
    counter = _Counter()
    try:
        yield counter
    except Exception as exc:  # noqa: BLE001
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE ingestion_runs SET status='error', finished_at=now(), error=%s, "
                "rows_written=%s WHERE id=%s",
                (str(exc)[:500], counter.rows, run_id),
            )
        conn.commit()
        log.exception("ingestion source %s failed", source)
        raise
    else:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE ingestion_runs SET status='ok', finished_at=now(), rows_written=%s WHERE id=%s",
                (counter.rows, run_id),
            )
        conn.commit()
        log.info("ingestion source %s ok (%s rows)", source, counter.rows)
