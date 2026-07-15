"""Business profile loader + threshold logic (config/profile.yaml)."""

from __future__ import annotations

import textwrap

from amazon_seller_mcp.shared import profile as profile_mod


def test_default_profile_loads_and_computes():
    p = profile_mod.load_profile()  # ships in config/profile.yaml
    assert p.business_model == "seller_publisher"
    # break-even computed from unit economics:
    # price 20, costs = 6 + 1 + (20*0.15=3) + 1 + 3 = 14 -> margin 6 -> 0.30
    assert p.break_even_acos == 0.30
    # target defaults to 2/3 of break-even
    assert p.target_acos == round(0.30 * 2 / 3, 4)
    assert p.benchmark("acos") == 0.20
    assert p.panel_enabled("sqp") is True


def test_verdict_directions():
    p = profile_mod.load_profile()
    # acos is lower_better: good<=0.20, watch<=0.30
    assert p.verdict("acos", 0.15) == "good"
    assert p.verdict("acos", 0.25) == "watch"
    assert p.verdict("acos", 0.40) == "fix"
    # buy_box_pct is higher_better: good>=0.90, watch>=0.75
    assert p.verdict("buy_box_pct", 0.95) == "good"
    assert p.verdict("buy_box_pct", 0.80) == "watch"
    assert p.verdict("buy_box_pct", 0.50) == "fix"
    assert p.verdict("acos", None) == "unknown"
    assert p.verdict("nonexistent", 0.1) == "unknown"


def test_explicit_overrides(tmp_path):
    yaml_text = textwrap.dedent(
        """
        business_model: reseller
        unit_economics:
          avg_price: 10.0
          cogs_or_royalty: 2.0
        break_even_acos: 0.42
        target_acos: 0.25
        panels_enabled:
          sqp: false
        thresholds:
          acos:
            direction: lower_better
            good: 0.1
            watch: 0.2
        """
    )
    f = tmp_path / "profile.yaml"
    f.write_text(yaml_text)
    p = profile_mod.load_profile(f)
    assert p.break_even_acos == 0.42        # explicit wins over computed
    assert p.target_acos == 0.25
    assert p.panel_enabled("sqp") is False


def test_missing_file_falls_back_to_defaults(tmp_path):
    p = profile_mod.load_profile(tmp_path / "nope.yaml")
    assert p.business_model == "mix"
    assert p.break_even_acos == 0.0  # no unit economics -> 0
