"""Profile wired into the read tools: break-even fallback + panel gating."""

from __future__ import annotations

import textwrap

import pytest

from amazon_seller_mcp.mcp import tools
from amazon_seller_mcp.shared import profile as profile_mod
from tests.conftest import requires_db

pytestmark = requires_db


def test_pnl_falls_back_to_profile_break_even(conn):
    # Remove the SKU-level margin for Gadget Max so the profile default applies.
    with conn.cursor() as cur:
        cur.execute("DELETE FROM sku_margins WHERE asin = 'B0BBB22222'")
    conn.commit()

    prof = profile_mod.load_profile()  # default: break_even_acos ~0.478
    res = tools.get_pnl_snapshot(conn, prof=prof)
    by_asin = {r["asin"]: r for r in res["rows"]}

    # Widget Pro keeps its own SKU margin (0.45).
    assert by_asin["B0AAA11111"]["break_even_acos"] == pytest.approx(0.45)
    # Gadget Max now uses the profile default (~0.478).
    assert by_asin["B0BBB22222"]["break_even_acos"] == pytest.approx(0.478, abs=0.001)
    # Its ACOS 0.333 sits between 0.66*BE and BE -> acceptable against the default.
    assert by_asin["B0BBB22222"]["acos_verdict"] == "acceptable"
    # Scorecard field is present.
    assert by_asin["B0AAA11111"]["acos_scorecard"] in {"good", "watch", "fix"}


def test_harvest_defaults_to_profile_target_acos(conn):
    prof = profile_mod.load_profile()  # target_acos 0.20
    res = tools.find_keyword_harvest(conn, prof=prof)
    # Both seeded harvest terms convert well under 0.20 ACOS.
    terms = {r["search_term"] for r in res["rows"]}
    assert terms == {"widget pro case", "heavy duty gadget"}


def test_panels_disabled_gates_sqp_and_cannibalization(conn, tmp_path):
    f = tmp_path / "profile.yaml"
    f.write_text(textwrap.dedent(
        """
        panels_enabled:
          sqp: false
          cannibalization: false
        """
    ))
    prof = profile_mod.load_profile(f)

    sqp = tools.get_sqp_share(conn, prof=prof)
    assert sqp["status"] == "disabled"
    assert "profile.yaml" in sqp["message"]

    cann = tools.find_cannibalization(conn, prof=prof)
    assert cann["status"] == "disabled"
