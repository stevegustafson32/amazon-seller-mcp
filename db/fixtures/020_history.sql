-- 020_history.sql — extra weekly history so the dashboard's 8-week trends have
-- something to draw. Dates are strictly BEFORE the read tools' default window
-- (2025-05-15 .. 2025-06-30), so none of the tool tests are affected. Does NOT
-- truncate; layers on top of 010_seed.sql (different dates, same PKs).

-- Widget Pro daily sales, five weeks 2025-04-07 .. 2025-05-11 (rising trend).
INSERT INTO sales_traffic (asin, date, sku, units_ordered, ordered_product_sales, sessions, page_views, buy_box_pct, unit_session_pct)
SELECT 'B0AAA11111', d::date, 'WIDGET-PRO',
       12 + ((d::date - DATE '2025-04-07') / 7),
       ROUND(480 + (d::date - DATE '2025-04-07') * 6.0, 2),
       280, 390, 94.00, 6.00
FROM generate_series(DATE '2025-04-07', DATE '2025-05-11', interval '1 day') AS g(d)
ON CONFLICT (asin, date) DO NOTHING;

-- Matching advertised-product spend for the same weeks (ad cost rising slightly),
-- so the weekly TACOS line has real numerators.
INSERT INTO ads_sp_product (date, campaign_id, ad_group_id, advertised_sku, advertised_asin, impressions, clicks, cost, sales_7d, purchases_7d)
SELECT d::date, 'C-1', 'AG-1', 'WIDGET-PRO', 'B0AAA11111',
       1000, 50,
       ROUND(38 + (d::date - DATE '2025-04-07') * 0.6, 2),
       ROUND(240 + (d::date - DATE '2025-04-07') * 3.0, 2),
       9
FROM generate_series(DATE '2025-04-07', DATE '2025-05-11', interval '1 day') AS g(d)
ON CONFLICT (date, campaign_id, ad_group_id, advertised_asin) DO NOTHING;
