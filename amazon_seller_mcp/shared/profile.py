"""Business profile loader (config/profile.yaml).

Single source of truth for account-wide defaults and Good/Watch/Fix thresholds.
metrics.py, the MCP read tools, and the /dashboard page read from here instead of
embedding constants. Per-SKU rows in the `sku_margins` table override the
`break_even_acos` computed here.

Loaded once and cached; call ``get_profile()`` from anywhere.
"""

from __future__ import annotations

import pathlib
import threading
from dataclasses import dataclass, field
from typing import Any, Optional

import yaml

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_PROFILE_PATH = _REPO_ROOT / "config" / "profile.yaml"

_LOCK = threading.Lock()
_CACHE: dict[str, "Profile"] = {}

Verdict = str  # "good" | "watch" | "fix" | "unknown"


@dataclass(frozen=True)
class Profile:
    business_model: str
    category_mix: dict[str, float]
    fulfillment_split: dict[str, float]
    unit_economics: dict[str, float]
    benchmark_set: dict[str, Any]
    thresholds: dict[str, dict[str, Any]]
    panels_enabled: dict[str, bool]
    custom_metrics: list[dict[str, Any]]
    chart_ranges: dict[str, int]
    report_cadence: str
    break_even_acos: float
    target_acos: float
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    # --- Panels ----------------------------------------------------------
    def panel_enabled(self, name: str) -> bool:
        return bool(self.panels_enabled.get(name, True))

    # --- Benchmarks ------------------------------------------------------
    def benchmark(self, metric: str) -> Optional[float]:
        """Your bar — the Books-category benchmark value for a metric."""
        return (self.benchmark_set.get("values") or {}).get(metric)

    def marketplace_benchmark(self, metric: str) -> Optional[float]:
        """Whole-marketplace average for a metric (context only)."""
        return (self.benchmark_set.get("marketplace_avg") or {}).get(metric)

    # --- Good / Watch / Fix ---------------------------------------------
    def acos_scorecard(self, acos_value: Optional[float]) -> Verdict:
        """ACOS judged against break-even/target: Good under target, Watch up to
        break-even, Fix above break-even (per the guide)."""
        if acos_value is None:
            return "unknown"
        if self.break_even_acos <= 0:
            return "unknown"
        if acos_value <= self.target_acos:
            return "good"
        if acos_value <= self.break_even_acos:
            return "watch"
        return "fix"

    def verdict(self, metric: str, value: Optional[float]) -> Verdict:
        """Classify a metric value against its configured thresholds."""
        if value is None:
            return "unknown"
        if metric == "acos":  # judged dynamically against break-even/target
            return self.acos_scorecard(value)
        spec = self.thresholds.get(metric)
        if not spec:
            return "unknown"
        good = spec.get("good")
        watch = spec.get("watch")
        direction = spec.get("direction", "lower_better")
        if good is None or watch is None:
            return "unknown"
        if direction == "higher_better":
            if value >= good:
                return "good"
            if value >= watch:
                return "watch"
            return "fix"
        # lower_better
        if value <= good:
            return "good"
        if value <= watch:
            return "watch"
        return "fix"


def _compute_break_even(unit: dict[str, float]) -> float:
    price = float(unit.get("avg_price", 0) or 0)
    if price <= 0:
        return 0.0
    referral = price * float(unit.get("referral_pct", 0) or 0)
    non_ad_costs = (
        float(unit.get("cogs_or_royalty", 0) or 0)
        + float(unit.get("ship_pack_cost", 0) or 0)
        + referral
        + float(unit.get("closing_fee", 0) or 0)
        + float(unit.get("fba_fee", 0) or 0)
    )
    margin = price - non_ad_costs
    return round(max(margin, 0.0) / price, 4)


def _build(data: dict[str, Any]) -> Profile:
    unit = data.get("unit_economics", {}) or {}
    break_even = data.get("break_even_acos")
    if break_even is None:
        break_even = _compute_break_even(unit)
    else:
        break_even = float(break_even)
    target = data.get("target_acos")
    if target is None:
        target = round(break_even * 0.5, 4)  # guide: aim at ~half of break-even
    else:
        target = float(target)

    return Profile(
        business_model=data.get("business_model", "mix"),
        category_mix=data.get("category_mix", {}) or {},
        fulfillment_split=data.get("fulfillment_split", {}) or {},
        unit_economics=unit,
        benchmark_set=data.get("benchmark_set", {}) or {},
        thresholds=data.get("thresholds", {}) or {},
        panels_enabled=data.get("panels_enabled", {}) or {},
        custom_metrics=data.get("custom_metrics", []) or [],
        chart_ranges=data.get("chart_ranges", {}) or {},
        report_cadence=data.get("report_cadence", "weekly"),
        break_even_acos=break_even,
        target_acos=target,
        raw=data,
    )


def load_profile(path: pathlib.Path | str | None = None) -> Profile:
    """Load a profile from disk (no cache). Falls back to built-in defaults if the
    file is missing, so the app never hard-fails on a missing profile."""
    p = pathlib.Path(path) if path else DEFAULT_PROFILE_PATH
    if not p.exists():
        return _build({})
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return _build(data)


def get_profile(path: pathlib.Path | str | None = None) -> Profile:
    """Cached profile accessor keyed by path."""
    key = str(path or DEFAULT_PROFILE_PATH)
    with _LOCK:
        if key not in _CACHE:
            _CACHE[key] = load_profile(path)
        return _CACHE[key]


def reset_cache() -> None:
    with _LOCK:
        _CACHE.clear()
