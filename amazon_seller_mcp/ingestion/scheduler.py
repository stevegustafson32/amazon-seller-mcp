"""Worker entrypoint: migrate on boot, backfill once, then run the cadence.

Run:  python -m amazon_seller_mcp.ingestion.scheduler

Cadence (build spec §6):
  - Ads reports          daily  (re-pull trailing 3 days for attribution)
  - Data Kiosk sales     daily  (re-pull trailing 7)
  - SQP + market basket  weekly
  - Buy Box              every 6 hours
Every pull logs to ingestion_runs.
"""

from __future__ import annotations

import datetime as dt
import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from ..shared import config, db
from ..shared.config import Settings
from . import ads_reports, sp_datakiosk, sp_pricing, sp_reports
from .ads_client import AdsClient
from .ads_entities import ingest_entities
from .sp_client import SpApiClient

log = logging.getLogger("amazon_seller_mcp.scheduler")


def _safe(label: str, fn) -> None:
    """Run a secondary ingestion; log and swallow failures so it never breaks the
    core SP pull (e.g. account has no Sponsored Brands, or no settlement yet)."""
    try:
        fn()
    except Exception:  # noqa: BLE001
        log.warning("secondary source %s failed (continuing)", label, exc_info=True)


def _today() -> dt.date:
    return dt.datetime.now(dt.timezone.utc).date()


def _window(days_back: int, through_days_ago: int = 1) -> tuple[str, str]:
    end = _today() - dt.timedelta(days=through_days_ago)
    start = end - dt.timedelta(days=days_back)
    return start.isoformat(), end.isoformat()


def active_asins(dsn: str) -> list[str]:
    with db.connection(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT DISTINCT asin FROM listings WHERE asin IS NOT NULL")
        return [r["asin"] for r in cur.fetchall()]


def _needs_backfill(dsn: str) -> bool:
    with db.connection(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM ingestion_runs WHERE status = 'ok'")
        return cur.fetchone()["n"] == 0


def run_daily(settings: Settings) -> None:
    dsn = settings.database_url
    ads = AdsClient.from_settings(settings)
    sp = SpApiClient.from_settings(settings)
    try:
        with db.connection(dsn) as conn:
            ingest_entities(conn, ads)
        a_start, a_end = _window(3)
        with db.connection(dsn) as conn:
            ads_reports.ingest_all_sp(conn, ads, a_start, a_end)
            _safe("ads_sb", lambda: ads_reports.ingest_sb_campaigns(conn, ads, a_start, a_end))
            _safe("ads_sd", lambda: ads_reports.ingest_sd_campaigns(conn, ads, a_start, a_end))
        s_start, s_end = _window(7)
        with db.connection(dsn) as conn:
            sp_datakiosk.ingest_sales_traffic(conn, sp, s_start, s_end)
            _safe("returns", lambda: sp_reports.ingest_returns(conn, sp, s_start, s_end))
        # Core SP report tables. listings must populate for the Buy Box poll to
        # know which ASINs to check.
        today = _today().isoformat()
        with db.connection(dsn) as conn:
            _safe("listings", lambda: sp_reports.ingest_listings(conn, sp, s_start, s_end))
            _safe("inventory", lambda: sp_reports.ingest_inventory(conn, sp, today))
            _safe("orders", lambda: sp_reports.ingest_orders(conn, sp, s_start, s_end))
    finally:
        ads.close()
        sp.close()


def run_weekly(settings: Settings) -> None:
    dsn = settings.database_url
    sp = SpApiClient.from_settings(settings)
    try:
        start, end = _window(7)
        with db.connection(dsn) as conn:
            # Brand-gated: a non-Brand-Registered account has no SQP; don't let
            # that error the weekly job.
            _safe("sqp", lambda: sp_datakiosk.ingest_sqp(conn, sp, start, end))
        # Settlements arrive on Amazon's schedule; pull a wider window best-effort.
        st_start, st_end = _window(14)
        with db.connection(dsn) as conn:
            _safe("settlements", lambda: sp_reports.ingest_settlements(conn, sp, st_start, st_end))
    finally:
        sp.close()


def run_buybox(settings: Settings) -> None:
    dsn = settings.database_url
    sp = SpApiClient.from_settings(settings)
    try:
        asins = active_asins(dsn)
        if not asins:
            log.info("no active ASINs yet; skipping buy box poll")
            return
        with db.connection(dsn) as conn:
            sp_pricing.ingest_buybox(conn, sp, asins)
            sp_pricing.ingest_competitive_price(conn, sp, asins)
    finally:
        sp.close()


def backfill(settings: Settings, days: int) -> None:
    dsn = settings.database_url
    ads = AdsClient.from_settings(settings)
    sp = SpApiClient.from_settings(settings)
    log.info("backfilling trailing %s days", days)
    try:
        start, end = _window(days)
        with db.connection(dsn) as conn:
            ingest_entities(conn, ads)
            ads_reports.ingest_all_sp(conn, ads, start, end)
            _safe("ads_sb", lambda: ads_reports.ingest_sb_campaigns(conn, ads, start, end))
            _safe("ads_sd", lambda: ads_reports.ingest_sd_campaigns(conn, ads, start, end))
            sp_datakiosk.ingest_sales_traffic(conn, sp, start, end)
            _safe("sqp", lambda: sp_datakiosk.ingest_sqp(conn, sp, start, end))
            # listings first so the Buy Box poll has ASINs right after backfill.
            _safe("listings", lambda: sp_reports.ingest_listings(conn, sp, start, end))
            _safe("orders", lambda: sp_reports.ingest_orders(conn, sp, start, end))
    finally:
        ads.close()
        sp.close()


def main() -> None:
    settings = config.load()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    log.info("worker booting: running migrations")
    applied = db.run_migrations(settings.database_url)
    log.info("migrations applied: %s", ", ".join(applied))

    if _needs_backfill(settings.database_url):
        try:
            backfill(settings, settings.backfill_days)
        except Exception:  # noqa: BLE001 — don't let a backfill hiccup block the schedule
            log.exception("initial backfill failed; the schedule will still run")

    scheduler = BlockingScheduler(timezone="UTC")
    scheduler.add_job(lambda: run_daily(settings), CronTrigger(hour=6, minute=0),
                      id="daily", max_instances=1)
    scheduler.add_job(lambda: run_weekly(settings), CronTrigger(day_of_week="mon", hour=7),
                      id="weekly", max_instances=1)
    scheduler.add_job(lambda: run_buybox(settings), CronTrigger(hour="*/6"),
                      id="buybox", max_instances=1)
    log.info("scheduler starting (daily 06:00Z, weekly Mon 07:00Z, buybox every 6h)")
    scheduler.start()


if __name__ == "__main__":
    main()
