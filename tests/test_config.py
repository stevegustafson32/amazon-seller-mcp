"""Config validation: presence, format, fail-loud, and no secret leakage."""

from __future__ import annotations

import pytest

from amazon_seller_mcp.shared import config

COMPLETE = {
    "SPAPI_LWA_CLIENT_ID": "amzn1.application-oa2-client.aaa",
    "SPAPI_LWA_CLIENT_SECRET": "secret-sp",
    "SPAPI_REFRESH_TOKEN": "Atzr|refresh-sp",
    "SPAPI_MARKETPLACE_ID": "ATVPDKIKX0DER",
    "SPAPI_REGION": "na",
    "ADS_LWA_CLIENT_ID": "amzn1.application-oa2-client.bbb",
    "ADS_LWA_CLIENT_SECRET": "secret-ads",
    "ADS_REFRESH_TOKEN": "Atzr|refresh-ads",
    "ADS_PROFILE_ID": "123456789",
    "ADS_REGION": "na",
    "DATABASE_URL": "postgresql://u:p@localhost:5432/db",
    "MCP_BEARER_TOKEN": "a-very-long-random-bearer-token-value",
}


def test_complete_config_loads():
    s = config.load(COMPLETE)
    assert s.spapi_marketplace_id == "ATVPDKIKX0DER"
    assert s.ads_host.startswith("https://advertising-api")
    assert s.spapi_host.startswith("https://sellingpartnerapi")
    assert s.backfill_days == 30


def test_missing_required_fields_fail_loud():
    env = dict(COMPLETE)
    del env["SPAPI_REFRESH_TOKEN"]
    del env["MCP_BEARER_TOKEN"]
    with pytest.raises(config.ConfigError) as exc:
        config.load(env)
    msg = str(exc.value)
    assert "SPAPI_REFRESH_TOKEN" in msg
    assert "MCP_BEARER_TOKEN" in msg


def test_bad_marketplace_and_region_flagged():
    env = dict(COMPLETE, SPAPI_MARKETPLACE_ID="NOPE", ADS_REGION="mars")
    errs = {spec.name: err for spec, err in config.check(env)}
    assert errs["SPAPI_MARKETPLACE_ID"] is not None
    assert errs["ADS_REGION"] is not None


def test_short_bearer_token_flagged():
    env = dict(COMPLETE, MCP_BEARER_TOKEN="short")
    errs = {spec.name: err for spec, err in config.check(env)}
    assert errs["MCP_BEARER_TOKEN"] is not None


def test_check_never_returns_secret_values():
    # check() returns (spec, error) — specs carry names/help, never live secret
    # values. (Non-secret specs like the public marketplace id may appear in help.)
    for spec, _err in config.check(COMPLETE):
        if spec.secret:
            assert COMPLETE.get(spec.name, "") not in (spec.where_to_get or "")
