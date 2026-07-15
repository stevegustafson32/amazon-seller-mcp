"""Bookmarkable dashboard: GET /dashboard (build spec addendum 1).

Server-renders a single self-contained HTML page from Postgres, guarded by
MCP_BEARER_TOKEN (header or ?token= so it works from a bookmark). All thresholds,
benchmarks, and panel toggles come from config/profile.yaml. Panels degrade
gracefully when a data source (e.g. Brand-Registry SQP) is empty.

Titled "Honoree's Book Selling Dashboard" per the Reports & Optimization Guide.
"""

from __future__ import annotations

import datetime as dt
import hmac
import html
import logging
from typing import Any, Optional

import psycopg
from starlette.requests import Request
from starlette.responses import HTMLResponse

from ..shared import db
from ..shared.config import Settings
from ..shared.profile import Profile, get_profile
from . import tools

log = logging.getLogger("amazon_seller_mcp.dashboard")

DASHBOARD_PATH = "/dashboard"
TITLE = "Honoree's Book Selling Dashboard"


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------


def _money(v: Optional[float]) -> str:
    if v is None:
        return "—"
    return f"${v:,.2f}"


def _int(v: Optional[float]) -> str:
    return "—" if v is None else f"{int(round(v)):,}"


def _pct(v: Optional[float], digits: int = 1) -> str:
    if v is None:
        return "—"
    return f"{v * 100:.{digits}f}%"


def _f(v: Any) -> float:
    return float(v) if v is not None else 0.0


# ---------------------------------------------------------------------------
# Data gathering
# ---------------------------------------------------------------------------


def _max_date(conn: psycopg.Connection) -> Optional[dt.date]:
    with conn.cursor() as cur:
        cur.execute("SELECT max(date) AS d FROM sales_traffic")
        row = cur.fetchone()
    return row["d"] if row else None


def _window(end: dt.date, days: int) -> tuple[str, str]:
    start = end - dt.timedelta(days=days - 1)
    return start.isoformat(), end.isoformat()


def _kpis(conn: psycopg.Connection, prof: Profile, start: str, end: str) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(SUM(st.ordered_product_sales), 0) AS sales,
                   COALESCE(SUM(st.units_ordered), 0)         AS units,
                   COALESCE(AVG(st.buy_box_pct), 0)           AS buy_box_pct,
                   COALESCE(SUM(st.ordered_product_sales *
                       COALESCE(m.margin_pct, %(be)s)), 0)    AS pre_ad_profit
            FROM sales_traffic st
            LEFT JOIN sku_margins m ON m.asin = st.asin
            WHERE st.date BETWEEN %(start)s AND %(end)s
            """,
            {"start": start, "end": end, "be": prof.break_even_acos},
        )
        s = cur.fetchone()
        cur.execute(
            """
            SELECT COALESCE(SUM(cost), 0) AS ad_cost,
                   COALESCE(SUM(sales_7d), 0) AS ad_sales
            FROM ads_sp_campaign WHERE date BETWEEN %(start)s AND %(end)s
            """,
            {"start": start, "end": end},
        )
        a = cur.fetchone()

    sales = _f(s["sales"])
    ad_cost = _f(a["ad_cost"])
    ad_sales = _f(a["ad_sales"])
    return {
        "sales": sales,
        "units": _f(s["units"]),
        "ad_spend": ad_cost,
        "acos": (ad_cost / ad_sales) if ad_sales else None,
        "tacos": (ad_cost / sales) if sales else None,
        "net_profit": _f(s["pre_ad_profit"]) - ad_cost,
        "buy_box_pct": _f(s["buy_box_pct"]) / 100.0,  # stored as 0-100
    }


def _scorecard(conn: psycopg.Connection, prof: Profile, start: str, end: str) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(SUM(impressions), 0) AS impressions,
                   COALESCE(SUM(clicks), 0)      AS clicks,
                   COALESCE(SUM(cost), 0)        AS cost,
                   COALESCE(SUM(sales_7d), 0)    AS sales,
                   COALESCE(SUM(purchases_7d), 0) AS purchases
            FROM ads_sp_campaign WHERE date BETWEEN %(start)s AND %(end)s
            """,
            {"start": start, "end": end},
        )
        r = cur.fetchone()

    impressions, clicks = _f(r["impressions"]), _f(r["clicks"])
    cost, sales, purchases = _f(r["cost"]), _f(r["sales"]), _f(r["purchases"])
    acos = (cost / sales) if sales else None
    cpc = (cost / clicks) if clicks else None
    ctr = (clicks / impressions) if impressions else None
    cvr = (purchases / clicks) if clicks else None

    def row(metric: str, value: Optional[float], fmt) -> dict[str, Any]:
        return {
            "metric": metric,
            "value": value,
            "value_str": fmt(value),
            "books": prof.benchmark(metric),
            "market": prof.marketplace_benchmark(metric),
            "verdict": prof.verdict(metric, value),
            "fmt": fmt,
        }

    return [
        row("acos", acos, lambda v: _pct(v)),
        row("cpc", cpc, _money),
        row("ctr", ctr, lambda v: _pct(v, 2)),
        row("cvr", cvr, lambda v: _pct(v)),
    ]


def _trends(conn: psycopg.Connection, weeks: int) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH s AS (
                SELECT date_trunc('week', date)::date AS wk,
                       SUM(ordered_product_sales) AS sales
                FROM sales_traffic GROUP BY 1
            ),
            a AS (
                SELECT date_trunc('week', date)::date AS wk, SUM(cost) AS cost
                FROM ads_sp_product GROUP BY 1
            )
            SELECT s.wk, s.sales, COALESCE(a.cost, 0) AS cost,
                   ROUND(COALESCE(a.cost, 0) / NULLIF(s.sales, 0), 4) AS tacos
            FROM s LEFT JOIN a ON a.wk = s.wk
            ORDER BY s.wk DESC
            LIMIT %(weeks)s
            """,
            {"weeks": weeks},
        )
        rows = cur.fetchall()
    out = [
        {"week": r["wk"].isoformat(), "sales": _f(r["sales"]), "tacos": _f(r["tacos"])}
        for r in rows
    ]
    out.reverse()  # ascending in time
    return out


def _top_products(conn: psycopg.Connection, prof: Profile, start: str, end: str,
                  limit: int = 10) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH st AS (
                SELECT asin, SUM(ordered_product_sales) AS sales, SUM(units_ordered) AS units
                FROM sales_traffic WHERE date BETWEEN %(start)s AND %(end)s GROUP BY asin
            ),
            ad AS (
                SELECT advertised_asin AS asin, SUM(cost) AS ad_cost
                FROM ads_sp_product WHERE date BETWEEN %(start)s AND %(end)s GROUP BY advertised_asin
            )
            SELECT st.asin, c.title, m.sku, st.sales, st.units,
                   COALESCE(ad.ad_cost, 0) AS ad_cost,
                   COALESCE(m.margin_pct, %(be)s) AS margin
            FROM st
            LEFT JOIN catalog c ON c.asin = st.asin
            LEFT JOIN sku_margins m ON m.asin = st.asin
            LEFT JOIN ad ON ad.asin = st.asin
            """,
            {"start": start, "end": end, "be": prof.break_even_acos},
        )
        rows = cur.fetchall()
    out = []
    for r in rows:
        sales, ad_cost, margin = _f(r["sales"]), _f(r["ad_cost"]), _f(r["margin"])
        out.append({
            "title": r["title"] or r["asin"],
            "sku": r["sku"] or "",
            "units": _f(r["units"]),
            "sales": sales,
            "ad_cost": ad_cost,
            "profit": round(sales * margin - ad_cost, 2),
        })
    out.sort(key=lambda x: x["profit"], reverse=True)
    return out[:limit]


def _buybox(conn: psycopg.Connection) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT ON (b.asin) b.asin, c.title, b.is_you, b.landed_price
            FROM buybox_offers b
            LEFT JOIN catalog c ON c.asin = b.asin
            WHERE b.is_buy_box_winner = TRUE
            ORDER BY b.asin, b.captured_at DESC
            """
        )
        rows = cur.fetchall()
    won = [r for r in rows if r["is_you"]]
    lost = [
        {"title": r["title"] or r["asin"], "asin": r["asin"], "price": _f(r["landed_price"])}
        for r in rows if not r["is_you"]
    ]
    return {"total": len(rows), "won": len(won), "lost": lost}


def _inventory(conn: psycopg.Connection, start: str, end: str) -> dict[str, Any]:
    days = (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days + 1
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH sold AS (
                SELECT sku, SUM(units_ordered) AS units
                FROM sales_traffic WHERE date BETWEEN %(start)s AND %(end)s GROUP BY sku
            )
            SELECT i.sku, i.asin, i.afn_fulfillable AS on_hand,
                   COALESCE(s.units, 0) AS units
            FROM inventory_fba i
            LEFT JOIN sold s ON s.sku = i.sku
            WHERE i.snapshot_date = (SELECT max(snapshot_date) FROM inventory_fba)
            """,
            {"start": start, "end": end},
        )
        rows = cur.fetchall()

    total_units = sum(_f(r["units"]) for r in rows)
    total_on_hand = sum(_f(r["on_hand"]) for r in rows)
    velocity = total_units / days if days else 0  # units/day
    sell_through = total_units / (total_units + total_on_hand) if (total_units + total_on_hand) else None
    days_of_inventory = (total_on_hand / velocity) if velocity else None
    turns = (velocity * 365 / total_on_hand) if total_on_hand else None
    slow = [
        {"sku": r["sku"], "on_hand": int(_f(r["on_hand"]))}
        for r in rows if _f(r["units"]) == 0 and _f(r["on_hand"]) > 0
    ]
    return {
        "sell_through": sell_through,
        "days_of_inventory": days_of_inventory,
        "turns": turns,
        "slow_movers": slow,
        "aged_note": "aged >90d needs an inbound-date feed; slow movers (0 sales, stock on hand) shown instead",
    }


def gather(conn: psycopg.Connection, prof: Profile,
           range_days: Optional[int] = None) -> dict[str, Any]:
    end = _max_date(conn) or dt.date(2025, 6, 7)
    kpi_days = range_days or prof.chart_ranges.get("kpi_days", 7)
    scorecard_days = 30
    st_days = prof.chart_ranges.get("search_term_days", 14)
    weeks = prof.chart_ranges.get("trend_weeks", 8)

    kpi_start, kpi_end = _window(end, kpi_days)
    sc_start, sc_end = _window(end, scorecard_days)
    st_start, st_end = _window(end, st_days)

    data: dict[str, Any] = {
        "as_of": end.isoformat(),
        "range_days": kpi_days,
        "kpi_window": (kpi_start, kpi_end),
        "kpis": _kpis(conn, prof, kpi_start, kpi_end),
        "scorecard": _scorecard(conn, prof, sc_start, sc_end),
        "trends": _trends(conn, weeks),
        "top_products": _top_products(conn, prof, sc_start, sc_end),
        "buybox": _buybox(conn),
        "inventory": _inventory(conn, sc_start, sc_end),
        "negatives": tools.find_search_term_waste(conn, start=st_start, end=st_end, min_clicks=5),
        "harvest": tools.find_keyword_harvest(conn, start=st_start, end=st_end, prof=prof),
        "cannibalization": tools.find_cannibalization(conn, prof=prof),
    }
    return data


# ---------------------------------------------------------------------------
# HTML rendering
# ---------------------------------------------------------------------------

_CHIP = {
    "good": ("Good", "chip-good"),
    "watch": ("Watch", "chip-watch"),
    "fix": ("Fix", "chip-fix"),
    "unknown": ("—", "chip-none"),
    "disabled": ("Off", "chip-none"),
    "unavailable": ("n/a", "chip-none"),
}


def _chip(verdict: str) -> str:
    label, cls = _CHIP.get(verdict, ("—", "chip-none"))
    return f'<span class="chip {cls}">{label}</span>'


def _card(title: str, body: str, note: str = "") -> str:
    note_html = f'<p class="note">{html.escape(note)}</p>' if note else ""
    return f'<section class="card"><h2>{html.escape(title)}</h2>{body}{note_html}</section>'


def _kpi_tiles(k: dict[str, Any], prof: Profile) -> str:
    tiles = [
        ("7-day sales", _money(k["sales"]), ""),
        ("Units", _int(k["units"]), ""),
        ("Ad spend", _money(k["ad_spend"]), ""),
        ("ACOS", _pct(k["acos"]), _chip(prof.acos_scorecard(k["acos"]))),
        ("TACOS", _pct(k["tacos"]), _chip(prof.verdict("tacos", k["tacos"]))),
        ("Net profit", _money(k["net_profit"]), ""),
        ("Buy Box %", _pct(k["buy_box_pct"]), _chip(prof.verdict("buy_box_pct", k["buy_box_pct"]))),
    ]
    cells = "".join(
        f'<div class="tile"><div class="tile-label">{html.escape(lbl)}</div>'
        f'<div class="tile-value">{val}</div><div class="tile-foot">{chip}</div></div>'
        for lbl, val, chip in tiles
    )
    return f'<div class="kpi-row">{cells}</div>'


def _scorecard_table(rows: list[dict[str, Any]]) -> str:
    body = ""
    for r in rows:
        books = r["fmt"](r["books"]) if r["books"] is not None else "—"
        market = r["fmt"](r["market"]) if r["market"] is not None else "—"
        body += (
            f'<tr><td class="metric">{html.escape(r["metric"].upper())}</td>'
            f'<td class="num strong">{r["value_str"]}</td>'
            f'<td class="num">{books}</td>'
            f'<td class="num muted">{market}</td>'
            f'<td>{_chip(r["verdict"])}</td></tr>'
        )
    return (
        '<table class="grid"><thead><tr><th>Metric</th><th class="num">You</th>'
        '<th class="num">Books ’26</th><th class="num">Market avg</th><th>Status</th>'
        '</tr></thead><tbody>' + body + '</tbody></table>'
    )


def _trend_block(trends: list[dict[str, Any]], key: str, fmt, label: str) -> str:
    if not trends:
        return '<p class="note">No trend data yet.</p>'
    vals = [t[key] for t in trends]
    hi = max(vals) or 1
    bars = ""
    for t in trends:
        h = int(6 + (t[key] / hi) * 74) if hi else 6
        wk = t["week"][5:]  # MM-DD
        bars += (
            f'<div class="bar-col" title="{wk}: {html.escape(fmt(t[key]))}">'
            f'<div class="bar" style="height:{h}px"></div>'
            f'<div class="bar-x">{html.escape(wk)}</div></div>'
        )
    return f'<div class="trend"><div class="trend-label">{html.escape(label)}</div><div class="bars">{bars}</div></div>'


def _top_table(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return '<p class="note">No product data in range.</p>'
    body = ""
    for r in rows:
        body += (
            f'<tr><td>{html.escape(str(r["title"]))}</td>'
            f'<td class="num">{_int(r["units"])}</td>'
            f'<td class="num">{_money(r["sales"])}</td>'
            f'<td class="num">{_money(r["ad_cost"])}</td>'
            f'<td class="num strong">{_money(r["profit"])}</td></tr>'
        )
    return (
        '<table class="grid"><thead><tr><th>Title</th><th class="num">Units</th>'
        '<th class="num">Sales</th><th class="num">Ad cost</th><th class="num">Profit</th>'
        '</tr></thead><tbody>' + body + '</tbody></table>'
    )


def _list_table(result: dict[str, Any], cols: list[tuple[str, str, Any]], empty: str) -> str:
    status = result.get("status")
    if status in ("disabled", "unavailable"):
        return f'<p class="note">{html.escape(result.get("message", empty))}</p>'
    rows = result.get("rows", [])
    if not rows:
        return f'<p class="note">{html.escape(empty)}</p>'
    head = "".join(f'<th class="{c[2]}">{html.escape(c[0])}</th>' for c in cols)
    body = ""
    for r in rows[:12]:
        cells = ""
        for label, key, cls in cols:
            v = r.get(key)
            if cls == "num money":
                cells += f'<td class="num">{_money(_f(v))}</td>'
            elif cls == "num":
                cells += f'<td class="num">{html.escape(str(v))}</td>'
            else:
                cells += f'<td>{html.escape(str(v))}</td>'
        body += f"<tr>{cells}</tr>"
    return f'<table class="grid"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def _buybox_block(bb: dict[str, Any]) -> str:
    head = f'<p class="big">{bb["won"]} / {bb["total"]} titles won</p>'
    if not bb["lost"]:
        return head + '<p class="note">You hold the featured offer on every tracked title.</p>'
    items = "".join(
        f'<li>{html.escape(str(l["title"]))} — winner at {_money(l["price"])}</li>'
        for l in bb["lost"]
    )
    return head + f'<p class="note">Lost titles (check price to lowest same-condition offer):</p><ul class="lost">{items}</ul>'


def _inventory_block(inv: dict[str, Any]) -> str:
    tiles = [
        ("Sell-through", _pct(inv["sell_through"])),
        ("Turns / yr", "—" if inv["turns"] is None else f'{inv["turns"]:.1f}'),
        ("Days of inv.", "—" if inv["days_of_inventory"] is None else f'{inv["days_of_inventory"]:.0f}'),
        ("Slow movers", str(len(inv["slow_movers"]))),
    ]
    cells = "".join(
        f'<div class="tile small"><div class="tile-label">{html.escape(l)}</div>'
        f'<div class="tile-value">{v}</div></div>' for l, v in tiles
    )
    return f'<div class="kpi-row">{cells}</div>'


def render_html(data: dict[str, Any], prof: Profile) -> str:
    k = data["kpis"]
    cards = []
    cards.append(_card("At a glance", _kpi_tiles(k, prof)))
    if prof.panel_enabled("scorecard"):
        cards.append(_card(
            "Benchmark scorecard (30d vs. 2026 Books)",
            _scorecard_table(data["scorecard"]),
            "Your bar is the Books column — beating the marketplace average isn't enough.",
        ))
    if prof.panel_enabled("trends"):
        cards.append(_card(
            "8-week trends",
            _trend_block(data["trends"], "sales", _money, "Weekly sales")
            + _trend_block(data["trends"], "tacos", lambda v: _pct(v), "Weekly TACOS"),
        ))
    if prof.panel_enabled("top_products"):
        cards.append(_card("Top books by profit (30d)", _top_table(data["top_products"])))
    if prof.panel_enabled("search_terms"):
        neg = _list_table(
            data["negatives"],
            [("Search term", "search_term", ""), ("Clicks", "clicks", "num"),
             ("Wasted", "wasted_spend", "num money")],
            "No wasted spend in the last 14 days.",
        )
        har = _list_table(
            data["harvest"],
            [("Search term", "search_term", ""), ("Purchases", "purchases", "num"),
             ("ACOS", "acos", "num")],
            "No harvest candidates in the last 14 days.",
        )
        cards.append(_card("Negative list (14d)", neg))
        cards.append(_card("Harvest list (14d)", har))
    if prof.panel_enabled("buybox"):
        cards.append(_card("Buy Box status", _buybox_block(data["buybox"])))
    if prof.panel_enabled("inventory"):
        cards.append(_card("Inventory health (30d)", _inventory_block(data["inventory"]),
                           data["inventory"]["aged_note"]))
    if prof.panel_enabled("cannibalization"):
        cann = data["cannibalization"]
        if cann.get("status") == "ok":
            cards.append(_card(
                "Cannibalization (paying for organic wins)",
                _list_table(cann,
                            [("Query", "search_query", ""), ("Organic share", "organic_purchase_share", "num"),
                             ("Ad cost", "ad_cost", "num money")],
                            "None found."),
            ))

    body = "\n".join(cards)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(TITLE)}</title>
<style>
  :root {{
    --paper:#faf7f2; --ink:#2b2620; --muted:#8a8072; --line:#e7e0d5;
    --accent:#6b4e2e; --card:#ffffff;
    --good:#2e7d32; --good-bg:#e8f5e9; --watch:#b26a00; --watch-bg:#fff4e5;
    --fix:#b3261e; --fix-bg:#fdecea; --none:#9a9a9a; --none-bg:#f0eee9;
  }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--paper); color:var(--ink);
    font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,serif; }}
  header {{ padding:28px 32px 8px; }}
  header h1 {{ margin:0; font-size:26px; letter-spacing:-.01em; }}
  header .sub {{ color:var(--muted); font-size:14px; margin-top:4px; }}
  main {{ padding:16px 32px 48px; display:grid; gap:18px;
    grid-template-columns:repeat(auto-fit,minmax(340px,1fr)); align-items:start; }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:14px;
    padding:18px 20px; box-shadow:0 1px 2px rgba(60,40,20,.04); }}
  .card h2 {{ margin:0 0 14px; font-size:15px; font-weight:600; color:var(--accent);
    text-transform:uppercase; letter-spacing:.04em; }}
  .kpi-row {{ display:grid; gap:12px; grid-template-columns:repeat(auto-fit,minmax(120px,1fr)); }}
  .tile {{ border:1px solid var(--line); border-radius:10px; padding:12px; background:#fffdf9; }}
  .tile.small {{ padding:10px; }}
  .tile-label {{ font-size:12px; color:var(--muted); }}
  .tile-value {{ font-size:22px; font-weight:650; margin-top:2px; font-variant-numeric:tabular-nums; }}
  .tile-foot {{ margin-top:6px; min-height:18px; }}
  table.grid {{ width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums; }}
  table.grid th, table.grid td {{ text-align:left; padding:7px 8px; border-bottom:1px solid var(--line); font-size:14px; }}
  table.grid th {{ color:var(--muted); font-weight:600; font-size:12px; text-transform:uppercase; letter-spacing:.03em; }}
  .num {{ text-align:right; }}
  .strong {{ font-weight:650; }}
  .muted {{ color:var(--muted); }}
  .metric {{ font-weight:600; }}
  .chip {{ display:inline-block; padding:2px 9px; border-radius:999px; font-size:12px; font-weight:600; }}
  .chip-good {{ color:var(--good); background:var(--good-bg); }}
  .chip-watch {{ color:var(--watch); background:var(--watch-bg); }}
  .chip-fix {{ color:var(--fix); background:var(--fix-bg); }}
  .chip-none {{ color:var(--none); background:var(--none-bg); }}
  .note {{ color:var(--muted); font-size:13px; margin:10px 0 0; }}
  .big {{ font-size:20px; font-weight:650; margin:0 0 4px; }}
  ul.lost {{ margin:6px 0 0; padding-left:18px; }} ul.lost li {{ font-size:14px; margin:2px 0; }}
  .trend {{ margin-bottom:14px; }}
  .trend-label {{ font-size:12px; color:var(--muted); margin-bottom:6px; }}
  .bars {{ display:flex; align-items:flex-end; gap:6px; height:96px; }}
  .bar-col {{ flex:1; display:flex; flex-direction:column; align-items:center; justify-content:flex-end; }}
  .bar {{ width:100%; max-width:26px; background:var(--accent); border-radius:4px 4px 0 0; opacity:.85; }}
  .bar-x {{ font-size:10px; color:var(--muted); margin-top:4px; }}
  footer {{ padding:0 32px 40px; color:var(--muted); font-size:12px; }}
</style></head><body>
<header>
  <h1>{html.escape(TITLE)}</h1>
  <div class="sub">As of {html.escape(data["as_of"])} · {data["range_days"]}-day KPI window ·
    break-even ACOS {_pct(prof.break_even_acos)} · target {_pct(prof.target_acos)}</div>
</header>
<main>
{body}
</main>
<footer>Rendered from your Postgres by the Amazon Seller MCP. Thresholds and panels come from config/profile.yaml.</footer>
</body></html>"""


# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------


def _bearer_from(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.startswith("Bearer "):
        return header[len("Bearer "):]
    return request.query_params.get("token", "")


def _unauthorized() -> HTMLResponse:
    return HTMLResponse(
        f"<!doctype html><meta charset='utf-8'><title>{html.escape(TITLE)}</title>"
        "<body style='font-family:sans-serif;max-width:640px;margin:3rem auto'>"
        "<h2>Authorization required</h2><p>Open this dashboard with your token:</p>"
        f"<pre>{DASHBOARD_PATH}?token=YOUR_MCP_BEARER_TOKEN</pre></body>",
        status_code=401,
    )


def make_dashboard_route(settings: Settings):
    async def handler(request: Request) -> HTMLResponse:
        provided = _bearer_from(request)
        if not provided or not hmac.compare_digest(provided, settings.mcp_bearer_token):
            return _unauthorized()
        range_days: Optional[int] = None
        raw = request.query_params.get("range")
        if raw:
            try:
                range_days = max(1, min(365, int(raw)))
            except ValueError:
                range_days = None
        prof = get_profile()
        try:
            with db.connection(settings.database_url) as conn:
                data = gather(conn, prof, range_days)
        except Exception as exc:  # noqa: BLE001
            log.exception("dashboard render failed")
            return HTMLResponse(
                f"<!doctype html><meta charset='utf-8'><body style='font-family:sans-serif;"
                f"max-width:640px;margin:3rem auto'><h2>{html.escape(TITLE)}</h2>"
                f"<p>Could not build the dashboard: {html.escape(str(exc))}</p>"
                "<p class='note'>If ingestion hasn't run yet, try again once the worker "
                "has loaded data.</p></body>",
                status_code=200,
            )
        return HTMLResponse(render_html(data, prof))

    return handler
