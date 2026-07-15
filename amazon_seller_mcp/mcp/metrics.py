"""Pure metric helpers (build spec §6).

The heavy lifting lives in db/views.sql. These functions are the thin,
unit-testable Python layer used by tools that need to *classify* a number
(healthy vs. over break-even) rather than just report it.

    ACOS = ad_cost / ad_sales     TACOS = ad_cost / total_sales
    ROAS = ad_sales / ad_cost     CVR   = purchases / clicks
    CTR  = clicks / impressions   break_even_acos = margin_pct
"""

from __future__ import annotations

from decimal import Decimal
from typing import Optional

from ..shared.profile import Profile, get_profile

Number = float | int | Decimal


def _f(x: Optional[Number]) -> float:
    return float(x) if x is not None else 0.0


def ratio(numerator: Optional[Number], denominator: Optional[Number]) -> Optional[float]:
    """Safe ratio: returns None when the denominator is zero/None."""
    d = _f(denominator)
    if d == 0.0:
        return None
    return round(_f(numerator) / d, 4)


def acos(ad_cost: Number, ad_sales: Number) -> Optional[float]:
    return ratio(ad_cost, ad_sales)


def tacos(ad_cost: Number, total_sales: Number) -> Optional[float]:
    return ratio(ad_cost, total_sales)


def roas(ad_sales: Number, ad_cost: Number) -> Optional[float]:
    return ratio(ad_sales, ad_cost)


def cvr(purchases: Number, clicks: Number) -> Optional[float]:
    return ratio(purchases, clicks)


def ctr(clicks: Number, impressions: Number) -> Optional[float]:
    return ratio(clicks, impressions)


def acos_verdict(acos_value: Optional[float], break_even_acos: Optional[Number]) -> str:
    """Classify ad efficiency against the SKU's break-even ACOS (== margin_pct)."""
    if acos_value is None:
        return "no_sales"
    be = _f(break_even_acos)
    if be == 0.0:
        return "unknown_margin"
    if acos_value <= be * 0.66:
        return "efficient"
    if acos_value <= be:
        return "acceptable"
    return "over_break_even"


# --- Profile-driven entry points (read config/profile.yaml) ----------------


def scorecard(metric: str, value: Optional[Number], prof: Optional[Profile] = None) -> str:
    """Good / Watch / Fix for a metric, using the profile's thresholds."""
    v = float(value) if value is not None else None
    return (prof or get_profile()).verdict(metric, v)


def default_break_even(prof: Optional[Profile] = None) -> float:
    """Account-wide break-even ACOS from the profile (fallback when a SKU has no
    sku_margins row)."""
    return (prof or get_profile()).break_even_acos


def target_acos(prof: Optional[Profile] = None) -> float:
    return (prof or get_profile()).target_acos
