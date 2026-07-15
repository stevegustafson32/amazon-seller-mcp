"""Pure metric helpers."""

from __future__ import annotations

from amazon_seller_mcp.mcp import metrics


def test_ratios():
    assert metrics.acos(20, 100) == 0.2
    assert metrics.tacos(20, 200) == 0.1
    assert metrics.roas(100, 20) == 5.0
    assert metrics.cvr(3, 30) == 0.1
    assert metrics.ctr(50, 1000) == 0.05


def test_divide_by_zero_is_none():
    assert metrics.acos(20, 0) is None
    assert metrics.roas(100, 0) is None
    assert metrics.ratio(1, None) is None


def test_acos_verdict_bands():
    # break-even 0.45
    assert metrics.acos_verdict(0.20, 0.45) == "efficient"      # <= 0.66*be
    assert metrics.acos_verdict(0.40, 0.45) == "acceptable"     # <= be
    assert metrics.acos_verdict(0.60, 0.45) == "over_break_even"
    assert metrics.acos_verdict(None, 0.45) == "no_sales"
    assert metrics.acos_verdict(0.2, 0) == "unknown_margin"
