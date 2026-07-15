-- 010_seed.sql — deterministic fixture data.
-- Loaded by shared.db.load_fixtures() and by the test harness. TRUNCATE first so
-- repeated loads are idempotent. Two products, one week (2025-06-01..07), crafted
-- so every read tool has an unambiguous correct answer.

BEGIN;

TRUNCATE
    orders, listings, inventory_fba, returns, settlements,
    sales_traffic, sqp, market_basket,
    buybox_offers, competitive_price, catalog, sku_margins,
    ads_entities, ads_sp_campaign, ads_sp_target, ads_sp_search_term,
    ads_sp_product, ads_sp_purchased, ads_sb_campaign, ads_sd_campaign,
    pending_bid_changes, ingestion_runs
    RESTART IDENTITY;

-- --- Catalog + margins ------------------------------------------------------
INSERT INTO catalog (asin, title, brand) VALUES
    ('B0AAA11111', 'Widget Pro', 'Acme'),
    ('B0BBB22222', 'Gadget Max', 'Acme');

INSERT INTO listings (sku, asin, item_name, price, quantity, fulfillment, status) VALUES
    ('WIDGET-PRO', 'B0AAA11111', 'Widget Pro', 39.99, 500, 'AFN', 'Active'),
    ('GADGET-MAX', 'B0BBB22222', 'Gadget Max', 24.99, 300, 'AFN', 'Active');

-- margin_pct is the break-even ACOS (fraction).
INSERT INTO sku_margins (sku, asin, unit_cogs, fees, sell_price, margin_pct, notes) VALUES
    ('WIDGET-PRO', 'B0AAA11111', 12.00, 10.00, 39.99, 0.4500, 'healthy margin'),
    ('GADGET-MAX', 'B0BBB22222', 9.00, 7.00, 24.99, 0.3600, 'tighter margin');

-- --- Ads entities (current bids; source of truth for propose/confirm) -------
INSERT INTO ads_entities (entity_type, entity_id, parent_id, program, name, state, bid, match_type, keyword_text) VALUES
    ('campaign', 'C-1', NULL, 'sp', 'SP - Widget Pro - Exact', 'enabled', NULL, NULL, NULL),
    ('campaign', 'C-2', NULL, 'sp', 'SP - Gadget Max - Auto',  'enabled', NULL, NULL, NULL),
    ('keyword',  'KW-1001', 'AG-1', 'sp', NULL, 'enabled', 1.20, 'exact', 'widget pro'),
    ('keyword',  'KW-1002', 'AG-2', 'sp', NULL, 'enabled', 0.90, 'exact', 'gadget max');

-- --- Daily Ads: campaign level ---------------------------------------------
INSERT INTO ads_sp_campaign (date, campaign_id, campaign_name, impressions, clicks, cost, sales_7d, purchases_7d)
SELECT d::date, 'C-1', 'SP - Widget Pro - Exact', 1000, 50, 60.00, 300.00, 10
FROM generate_series('2025-06-01','2025-06-07', interval '1 day') AS g(d);
INSERT INTO ads_sp_campaign (date, campaign_id, campaign_name, impressions, clicks, cost, sales_7d, purchases_7d)
SELECT d::date, 'C-2', 'SP - Gadget Max - Auto', 800, 40, 50.00, 150.00, 6
FROM generate_series('2025-06-01','2025-06-07', interval '1 day') AS g(d);

-- --- Daily Ads: advertised product (for TACOS via v_asin_daily_pnl) --------
INSERT INTO ads_sp_product (date, campaign_id, ad_group_id, advertised_sku, advertised_asin, impressions, clicks, cost, sales_7d, purchases_7d)
SELECT d::date, 'C-1', 'AG-1', 'WIDGET-PRO', 'B0AAA11111', 1000, 50, 60.00, 300.00, 10
FROM generate_series('2025-06-01','2025-06-07', interval '1 day') AS g(d);
INSERT INTO ads_sp_product (date, campaign_id, ad_group_id, advertised_sku, advertised_asin, impressions, clicks, cost, sales_7d, purchases_7d)
SELECT d::date, 'C-2', 'AG-2', 'GADGET-MAX', 'B0BBB22222', 800, 40, 50.00, 150.00, 6
FROM generate_series('2025-06-01','2025-06-07', interval '1 day') AS g(d);

-- --- Daily target/keyword performance --------------------------------------
INSERT INTO ads_sp_target (date, campaign_id, ad_group_id, target_id, targeting, match_type, impressions, clicks, cost, sales_7d, purchases_7d)
SELECT d::date, 'C-1', 'AG-1', 'KW-1001', 'widget pro', 'exact', 900, 45, 54.00, 480.00, 12
FROM generate_series('2025-06-01','2025-06-07', interval '1 day') AS g(d);
INSERT INTO ads_sp_target (date, campaign_id, ad_group_id, target_id, targeting, match_type, impressions, clicks, cost, sales_7d, purchases_7d)
SELECT d::date, 'C-2', 'AG-2', 'KW-1002', 'gadget max', 'exact', 700, 35, 44.00, 120.00, 5
FROM generate_series('2025-06-01','2025-06-07', interval '1 day') AS g(d);

-- --- Search terms -----------------------------------------------------------
-- WASTE: real clicks, real spend, zero purchases.
INSERT INTO ads_sp_search_term (date, campaign_id, ad_group_id, target_id, keyword_text, match_type, search_term, impressions, clicks, cost, sales_7d, purchases_7d)
SELECT d::date, 'C-1', 'AG-1', 'KW-1001', 'widget pro', 'broad', 'cheep widgets', 120, 8, 6.80, 0.00, 0
FROM generate_series('2025-06-01','2025-06-07', interval '1 day') AS g(d);
INSERT INTO ads_sp_search_term (date, campaign_id, ad_group_id, target_id, keyword_text, match_type, search_term, impressions, clicks, cost, sales_7d, purchases_7d)
SELECT d::date, 'C-2', 'AG-2', '', NULL, 'auto', 'gadget knockoff', 90, 5, 4.20, 0.00, 0
FROM generate_series('2025-06-01','2025-06-07', interval '1 day') AS g(d);

-- HARVEST: converts well, not yet an exact keyword.
INSERT INTO ads_sp_search_term (date, campaign_id, ad_group_id, target_id, keyword_text, match_type, search_term, impressions, clicks, cost, sales_7d, purchases_7d)
SELECT d::date, 'C-1', 'AG-1', 'KW-1001', 'widget pro', 'broad', 'widget pro case', 200, 6, 4.60, 80.00, 2
FROM generate_series('2025-06-01','2025-06-07', interval '1 day') AS g(d);
INSERT INTO ads_sp_search_term (date, campaign_id, ad_group_id, target_id, keyword_text, match_type, search_term, impressions, clicks, cost, sales_7d, purchases_7d)
SELECT d::date, 'C-2', 'AG-2', '', NULL, 'auto', 'heavy duty gadget', 180, 5, 3.80, 60.00, 2
FROM generate_series('2025-06-01','2025-06-07', interval '1 day') AS g(d);

-- CANNIBALIZATION: spending on a branded term the ASIN already dominates organically.
INSERT INTO ads_sp_search_term (date, campaign_id, ad_group_id, target_id, keyword_text, match_type, search_term, impressions, clicks, cost, sales_7d, purchases_7d)
SELECT d::date, 'C-1', 'AG-1', 'KW-1001', 'widget pro', 'exact', 'widget pro', 900, 6, 7.20, 68.00, 2
FROM generate_series('2025-06-01','2025-06-07', interval '1 day') AS g(d);

-- --- Data Kiosk: sales & traffic (daily per ASIN) --------------------------
INSERT INTO sales_traffic (asin, date, sku, units_ordered, ordered_product_sales, sessions, page_views, buy_box_pct, unit_session_pct)
SELECT 'B0AAA11111', d::date, 'WIDGET-PRO', 18, 700.00, 300, 420, 95.00, 6.00
FROM generate_series('2025-06-01','2025-06-07', interval '1 day') AS g(d);
INSERT INTO sales_traffic (asin, date, sku, units_ordered, ordered_product_sales, sessions, page_views, buy_box_pct, unit_session_pct)
SELECT 'B0BBB22222', d::date, 'GADGET-MAX', 12, 300.00, 200, 260, 60.00, 6.00
FROM generate_series('2025-06-01','2025-06-07', interval '1 day') AS g(d);

-- --- SQP (weekly) -----------------------------------------------------------
INSERT INTO sqp (asin, search_query, week_start, search_query_volume, impressions, impression_share, clicks, click_share, purchases, purchase_share) VALUES
    ('B0AAA11111', 'widget pro', '2025-06-01', 5000, 4200, 0.4000, 900, 0.6500, 300, 0.7200),
    ('B0AAA11111', 'pro widget', '2025-06-01', 1200,  700, 0.1500, 120, 0.2000,  30, 0.2500),
    ('B0BBB22222', 'gadget max', '2025-06-01', 2200, 1100, 0.2200, 200, 0.3000,  40, 0.3000);

-- --- Market basket (weekly) ------------------------------------------------
INSERT INTO market_basket (asin, purchased_with_asin, week_start, combination_pct) VALUES
    ('B0AAA11111', 'B0BBB22222', '2025-06-01', 0.1800);

-- --- Buy Box offers ---------------------------------------------------------
-- Widget Pro: you win. Gadget Max: competitor wins.
INSERT INTO buybox_offers (asin, captured_at, is_buy_box_winner, seller_id, is_you, landed_price, listing_price, shipping, is_fba) VALUES
    ('B0AAA11111', '2025-06-07 12:00:00+00', TRUE,  'SELLER-YOU',  TRUE,  39.99, 39.99, 0.00, TRUE),
    ('B0AAA11111', '2025-06-07 12:00:00+00', FALSE, 'SELLER-COMP', FALSE, 41.50, 41.50, 0.00, TRUE),
    ('B0BBB22222', '2025-06-07 12:00:00+00', TRUE,  'SELLER-COMP', FALSE, 22.49, 22.49, 0.00, TRUE),
    ('B0BBB22222', '2025-06-07 12:00:00+00', FALSE, 'SELLER-YOU',  TRUE,  24.99, 24.99, 0.00, TRUE);

INSERT INTO competitive_price (asin, captured_at, condition, landed_price, listing_price) VALUES
    ('B0AAA11111', '2025-06-07 12:00:00+00', 'New', 39.99, 39.99),
    ('B0BBB22222', '2025-06-07 12:00:00+00', 'New', 22.49, 22.49);

-- --- Orders (a couple, for completeness) -----------------------------------
INSERT INTO orders (amazon_order_id, order_item_id, purchase_date, sku, asin, quantity, item_price, item_status, marketplace_id) VALUES
    ('111-0000001-0000001', 'OI-1', '2025-06-03', 'WIDGET-PRO', 'B0AAA11111', 1, 39.99, 'Shipped', 'ATVPDKIKX0DER'),
    ('111-0000002-0000002', 'OI-2', '2025-06-04', 'GADGET-MAX', 'B0BBB22222', 2, 49.98, 'Shipped', 'ATVPDKIKX0DER');

INSERT INTO inventory_fba (sku, asin, fnsku, snapshot_date, afn_fulfillable, afn_inbound, afn_reserved) VALUES
    ('WIDGET-PRO', 'B0AAA11111', 'X00WIDGET', '2025-06-07', 480, 100, 20),
    ('GADGET-MAX', 'B0BBB22222', 'X00GADGET', '2025-06-07', 260, 50, 10);

COMMIT;
