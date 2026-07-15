-- views.sql — the metric layer. CREATE OR REPLACE so it re-applies idempotently
-- after migrations. Formulas (build spec §6):
--   ACOS = ad_cost / ad_sales     TACOS = ad_cost / total_sales
--   ROAS = ad_sales / ad_cost     CVR   = purchases / clicks
--   CTR  = clicks / impressions   break_even_acos = margin_pct (per SKU)
-- All ratios guard divide-by-zero with NULLIF.

-- Daily Sponsored Products campaign performance with derived ad metrics.
CREATE OR REPLACE VIEW v_ads_sp_campaign_metrics AS
SELECT
    date,
    campaign_id,
    campaign_name,
    impressions,
    clicks,
    cost                                   AS ad_cost,
    sales_7d                               AS ad_sales,
    purchases_7d                           AS purchases,
    ROUND(cost / NULLIF(sales_7d, 0), 4)   AS acos,
    ROUND(sales_7d / NULLIF(cost, 0), 4)   AS roas,
    ROUND(clicks::numeric / NULLIF(impressions, 0), 4) AS ctr,
    ROUND(purchases_7d::numeric / NULLIF(clicks, 0), 4) AS cvr
FROM ads_sp_campaign;

-- Daily target/keyword performance with efficiency ratios.
CREATE OR REPLACE VIEW v_ads_sp_target_metrics AS
SELECT
    date,
    campaign_id,
    ad_group_id,
    target_id,
    targeting,
    match_type,
    impressions,
    clicks,
    cost                                   AS ad_cost,
    sales_7d                               AS ad_sales,
    purchases_7d                           AS purchases,
    ROUND(cost / NULLIF(sales_7d, 0), 4)   AS acos,
    ROUND(clicks::numeric / NULLIF(impressions, 0), 4) AS ctr,
    ROUND(purchases_7d::numeric / NULLIF(clicks, 0), 4) AS cvr
FROM ads_sp_target;

-- Search-term level performance (the raw material for waste + harvest tools).
CREATE OR REPLACE VIEW v_search_term_metrics AS
SELECT
    date,
    campaign_id,
    ad_group_id,
    keyword_text,
    match_type,
    search_term,
    impressions,
    clicks,
    cost                                   AS ad_cost,
    sales_7d                               AS ad_sales,
    purchases_7d                           AS purchases,
    ROUND(cost / NULLIF(sales_7d, 0), 4)   AS acos,
    ROUND(purchases_7d::numeric / NULLIF(clicks, 0), 4) AS cvr
FROM ads_sp_search_term;

-- Per-ASIN daily total sales (organic + ad) joined to ad spend, for TACOS.
CREATE OR REPLACE VIEW v_asin_daily_pnl AS
WITH ad AS (
    SELECT date, advertised_asin AS asin,
           SUM(cost) AS ad_cost, SUM(sales_7d) AS ad_sales
    FROM ads_sp_product
    GROUP BY date, advertised_asin
)
SELECT
    st.date,
    st.asin,
    st.sku,
    st.ordered_product_sales               AS total_sales,
    st.units_ordered,
    COALESCE(ad.ad_cost, 0)                 AS ad_cost,
    COALESCE(ad.ad_sales, 0)                AS ad_sales,
    ROUND(COALESCE(ad.ad_cost, 0) / NULLIF(st.ordered_product_sales, 0), 4) AS tacos,
    ROUND(COALESCE(ad.ad_cost, 0) / NULLIF(ad.ad_sales, 0), 4)              AS acos
FROM sales_traffic st
LEFT JOIN ad ON ad.date = st.date AND ad.asin = st.asin;

-- Break-even ACOS per SKU (== margin_pct) alongside its ASIN, for P&L snapshots.
CREATE OR REPLACE VIEW v_sku_breakeven AS
SELECT
    sku,
    asin,
    sell_price,
    unit_cogs,
    fees,
    margin_pct                             AS break_even_acos
FROM sku_margins;

-- Latest Buy Box status per ASIN (most recent capture wins).
CREATE OR REPLACE VIEW v_buybox_latest AS
SELECT DISTINCT ON (asin)
    asin,
    captured_at,
    is_buy_box_winner,
    is_you,
    seller_id,
    landed_price,
    listing_price,
    is_fba
FROM buybox_offers
ORDER BY asin, captured_at DESC, is_buy_box_winner DESC;
