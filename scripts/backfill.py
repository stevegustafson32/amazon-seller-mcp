#!/usr/bin/env python3
"""Manually pull the trailing N days (build spec §2, §9).

The worker runs this automatically on first boot, but you can also invoke it
directly to (re-)load history without waiting for the schedule.

Run:  python scripts/backfill.py [DAYS]
      DAYS defaults to BACKFILL_DAYS from the environment (or 30).
"""

from __future__ import annotations

import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from amazon_seller_mcp.ingestion import scheduler  # noqa: E402
from amazon_seller_mcp.shared import config, db  # noqa: E402


def main() -> int:
    settings = config.load()
    logging.basicConfig(level=settings.log_level.upper(),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    days = int(sys.argv[1]) if len(sys.argv) > 1 else settings.backfill_days

    db.run_migrations(settings.database_url)
    scheduler.backfill(settings, days)
    print(f"Backfill complete for trailing {days} days.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
