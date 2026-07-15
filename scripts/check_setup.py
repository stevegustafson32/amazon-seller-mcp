#!/usr/bin/env python3
"""Validate every credential and print a green/red checklist.

This is the FIRST thing the DEPLOY_GUIDE tells the recipient to run. It:
  1. checks each env var is present and well-formed (offline),
  2. tries a live LWA token exchange for SP-API and Ads,
  3. tries to connect to Postgres and confirm migrations ran.

Secrets are never printed — only names, pass/fail, and a fix line per failure.

Run:  python scripts/check_setup.py
Exit code is non-zero if anything is red, so it doubles as a CI/preflight gate.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from amazon_seller_mcp.shared import config  # noqa: E402

GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
DIM = "\033[2m"
RESET = "\033[0m"


def _c(color: str, text: str) -> str:
    if not sys.stdout.isatty():
        return text
    return f"{color}{text}{RESET}"


def _ok(msg: str) -> None:
    print(f"  {_c(GREEN, 'PASS')}  {msg}")


def _fail(msg: str, fix: str) -> None:
    print(f"  {_c(RED, 'FAIL')}  {msg}")
    print(f"        {_c(DIM, 'fix:')} {fix}")


def check_env() -> bool:
    print("\nCredentials (presence + format)")
    all_ok = True
    for spec, err in config.check():
        if err is None:
            state = "set" if os.environ.get(spec.name) else "default/optional"
            _ok(f"{spec.name} ({state})")
        else:
            all_ok = False
            _fail(f"{spec.name}: {err}", spec.where_to_get)
    return all_ok


def check_lwa() -> bool:
    print("\nLogin with Amazon (live token exchange)")
    ok = True
    try:
        settings = config.load()
    except config.ConfigError:
        print(f"  {_c(YELLOW, 'SKIP')}  fix the credentials above first")
        return False

    from amazon_seller_mcp.shared.lwa import LwaClient, LwaError

    for label, client in (
        ("SP-API", LwaClient(settings.spapi_lwa_client_id, settings.spapi_lwa_client_secret,
                             settings.spapi_refresh_token)),
        ("Ads-API", LwaClient(settings.ads_lwa_client_id, settings.ads_lwa_client_secret,
                             settings.ads_refresh_token, scope="advertising::campaign_management")),
    ):
        try:
            client.token()
            _ok(f"{label} refresh token exchanges for an access token")
        except LwaError as exc:
            ok = False
            _fail(f"{label} token exchange failed: {exc}",
                  "re-check the client id/secret/refresh token for this API")
        finally:
            client.close()
    return ok


def check_db() -> bool:
    print("\nDatabase")
    try:
        settings = config.load()
    except config.ConfigError:
        print(f"  {_c(YELLOW, 'SKIP')}  fix the credentials above first")
        return False
    from amazon_seller_mcp.shared import db

    try:
        with db.connection(settings.database_url) as conn, conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        _ok("connected to Postgres")
        with db.connection(settings.database_url) as conn, conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.ingestion_runs') AS t")
            if cur.fetchone()["t"]:
                _ok("schema present (migrations have run)")
            else:
                print(f"  {_c(YELLOW, 'INFO')}  schema not created yet — the worker runs "
                      "migrations on its first boot")
        db.close_pool()
        return True
    except Exception as exc:  # noqa: BLE001
        _fail(f"could not connect: {exc}",
              "confirm DATABASE_URL (Railway injects it when the Postgres plugin is attached)")
        return False


def main() -> int:
    print(_c(YELLOW, "Amazon Seller MCP — setup check"))
    env_ok = check_env()
    lwa_ok = check_lwa()
    db_ok = check_db()

    print("\n" + "-" * 48)
    if env_ok and lwa_ok and db_ok:
        print(_c(GREEN, "All checks passed. You're ready to deploy / run the worker."))
        return 0
    print(_c(RED, "Some checks failed. Fix the red lines above, then re-run this script."))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
