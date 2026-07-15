-- 001_init.sql — core schema for the Amazon Seller MCP (single-tenant).
-- Idempotent: every statement is CREATE ... IF NOT EXISTS so the worker can run
-- this on every boot. Natural keys are Amazon ids + a date; ingestion upserts
-- ON CONFLICT.

-- ---------------------------------------------------------------------------
-- Operational: one row per ingestion attempt, per source.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ingestion_runs (
    id            BIGINT      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source        TEXT        NOT NULL,          -- e.g. 'ads_sp_search_term'
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ,
    status        TEXT        NOT NULL DEFAULT 'running',  -- running|ok|error
    rows_written  INTEGER     NOT NULL DEFAULT 0,
    window_start  DATE,
    window_end    DATE,
    error         TEXT
);
CREATE INDEX IF NOT EXISTS ix_ingestion_runs_source ON ingestion_runs (source, started_at DESC);

-- ---------------------------------------------------------------------------
-- SP-API Reports
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS orders (
    amazon_order_id   TEXT        NOT NULL,
    order_item_id     TEXT        NOT NULL DEFAULT '',
    purchase_date     DATE        NOT NULL,
    sku               TEXT,
    asin              TEXT,
    quantity          INTEGER     NOT NULL DEFAULT 0,
    item_price        NUMERIC(14,2) NOT NULL DEFAULT 0,
    item_status       TEXT,
    marketplace_id    TEXT,
    PRIMARY KEY (amazon_order_id, order_item_id)
);
CREATE INDEX IF NOT EXISTS ix_orders_date ON orders (purchase_date);
CREATE INDEX IF NOT EXISTS ix_orders_asin ON orders (asin);

CREATE TABLE IF NOT EXISTS listings (
    sku               TEXT        PRIMARY KEY,
    asin              TEXT,
    item_name         TEXT,
    price             NUMERIC(14,2),
    quantity          INTEGER,
    fulfillment       TEXT,                       -- AFN | MFN
    status            TEXT,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS inventory_fba (
    sku               TEXT        NOT NULL,
    asin              TEXT,
    fnsku             TEXT,
    snapshot_date     DATE        NOT NULL,
    afn_fulfillable   INTEGER     NOT NULL DEFAULT 0,
    afn_inbound       INTEGER     NOT NULL DEFAULT 0,
    afn_reserved      INTEGER     NOT NULL DEFAULT 0,
    PRIMARY KEY (sku, snapshot_date)
);

CREATE TABLE IF NOT EXISTS returns (
    order_id          TEXT        NOT NULL,
    return_date       DATE        NOT NULL,
    sku               TEXT,
    asin              TEXT,
    quantity          INTEGER     NOT NULL DEFAULT 0,
    reason            TEXT,
    PRIMARY KEY (order_id, sku, return_date)
);

CREATE TABLE IF NOT EXISTS settlements (
    settlement_id     TEXT        NOT NULL,
    posted_date       DATE        NOT NULL,
    order_id          TEXT        NOT NULL DEFAULT '',
    sku               TEXT,
    amount_type       TEXT,                       -- ItemPrice|Fee|Promotion|...
    amount_description TEXT,
    amount            NUMERIC(14,2) NOT NULL DEFAULT 0,
    PRIMARY KEY (settlement_id, order_id, amount_type, amount_description)
);
CREATE INDEX IF NOT EXISTS ix_settlements_date ON settlements (posted_date);

-- ---------------------------------------------------------------------------
-- Data Kiosk (GraphQL): sales/traffic + search query performance
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sales_traffic (
    asin              TEXT        NOT NULL,
    date              DATE        NOT NULL,
    sku               TEXT,
    units_ordered     INTEGER     NOT NULL DEFAULT 0,
    ordered_product_sales NUMERIC(14,2) NOT NULL DEFAULT 0,
    sessions          INTEGER     NOT NULL DEFAULT 0,
    page_views        INTEGER     NOT NULL DEFAULT 0,
    buy_box_pct       NUMERIC(6,2) NOT NULL DEFAULT 0,
    unit_session_pct  NUMERIC(6,2) NOT NULL DEFAULT 0,
    PRIMARY KEY (asin, date)
);
CREATE INDEX IF NOT EXISTS ix_sales_traffic_date ON sales_traffic (date);

CREATE TABLE IF NOT EXISTS sqp (
    asin              TEXT        NOT NULL,
    search_query      TEXT        NOT NULL,
    week_start        DATE        NOT NULL,
    search_query_volume INTEGER   NOT NULL DEFAULT 0,
    impressions       INTEGER     NOT NULL DEFAULT 0,
    impression_share  NUMERIC(6,4) NOT NULL DEFAULT 0,
    clicks            INTEGER     NOT NULL DEFAULT 0,
    click_share       NUMERIC(6,4) NOT NULL DEFAULT 0,
    purchases         INTEGER     NOT NULL DEFAULT 0,
    purchase_share    NUMERIC(6,4) NOT NULL DEFAULT 0,
    PRIMARY KEY (asin, search_query, week_start)
);

-- ---------------------------------------------------------------------------
-- Brand Analytics (legacy Reports)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS market_basket (
    asin              TEXT        NOT NULL,
    purchased_with_asin TEXT      NOT NULL,
    week_start        DATE        NOT NULL,
    combination_pct   NUMERIC(6,4) NOT NULL DEFAULT 0,
    PRIMARY KEY (asin, purchased_with_asin, week_start)
);

-- ---------------------------------------------------------------------------
-- SP-API sync pricing
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS buybox_offers (
    asin              TEXT        NOT NULL,
    captured_at       TIMESTAMPTZ NOT NULL,
    is_buy_box_winner BOOLEAN     NOT NULL DEFAULT FALSE,
    seller_id         TEXT,
    is_you            BOOLEAN     NOT NULL DEFAULT FALSE,
    landed_price      NUMERIC(14,2),
    listing_price     NUMERIC(14,2),
    shipping          NUMERIC(14,2) NOT NULL DEFAULT 0,
    is_fba            BOOLEAN,
    PRIMARY KEY (asin, captured_at, seller_id)
);
CREATE INDEX IF NOT EXISTS ix_buybox_asin ON buybox_offers (asin, captured_at DESC);

CREATE TABLE IF NOT EXISTS competitive_price (
    asin              TEXT        NOT NULL,
    captured_at       TIMESTAMPTZ NOT NULL,
    condition         TEXT        NOT NULL DEFAULT 'New',
    landed_price      NUMERIC(14,2),
    listing_price     NUMERIC(14,2),
    PRIMARY KEY (asin, captured_at, condition)
);

CREATE TABLE IF NOT EXISTS catalog (
    asin              TEXT        PRIMARY KEY,
    title             TEXT,
    brand             TEXT,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- Hand-maintained SKU economics (the recipient edits this table directly).
-- margin_pct is expressed as a fraction (0.32 = 32%); it is the break-even ACOS.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sku_margins (
    sku               TEXT        PRIMARY KEY,
    asin              TEXT,
    unit_cogs         NUMERIC(14,2) NOT NULL DEFAULT 0,
    fees              NUMERIC(14,2) NOT NULL DEFAULT 0,
    sell_price        NUMERIC(14,2) NOT NULL DEFAULT 0,
    margin_pct        NUMERIC(6,4) NOT NULL DEFAULT 0,
    notes             TEXT
);

-- ---------------------------------------------------------------------------
-- Ads API v3
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ads_entities (
    entity_type       TEXT        NOT NULL,       -- campaign|adGroup|keyword|target|ad
    entity_id         TEXT        NOT NULL,
    parent_id         TEXT,
    program           TEXT        NOT NULL DEFAULT 'sp', -- sp|sb|sd
    name              TEXT,
    state             TEXT,
    bid               NUMERIC(14,2),
    match_type        TEXT,
    keyword_text      TEXT,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (entity_type, entity_id)
);

CREATE TABLE IF NOT EXISTS ads_sp_campaign (
    date              DATE        NOT NULL,
    campaign_id       TEXT        NOT NULL,
    campaign_name     TEXT,
    impressions       INTEGER     NOT NULL DEFAULT 0,
    clicks            INTEGER     NOT NULL DEFAULT 0,
    cost              NUMERIC(14,2) NOT NULL DEFAULT 0,
    sales_7d          NUMERIC(14,2) NOT NULL DEFAULT 0,
    purchases_7d      INTEGER     NOT NULL DEFAULT 0,
    PRIMARY KEY (date, campaign_id)
);
CREATE INDEX IF NOT EXISTS ix_ads_sp_campaign_date ON ads_sp_campaign (date);

CREATE TABLE IF NOT EXISTS ads_sp_target (
    date              DATE        NOT NULL,
    campaign_id       TEXT        NOT NULL,
    ad_group_id       TEXT        NOT NULL,
    target_id         TEXT        NOT NULL,
    targeting         TEXT,                        -- keyword text or product target
    match_type        TEXT,
    impressions       INTEGER     NOT NULL DEFAULT 0,
    clicks            INTEGER     NOT NULL DEFAULT 0,
    cost              NUMERIC(14,2) NOT NULL DEFAULT 0,
    sales_7d          NUMERIC(14,2) NOT NULL DEFAULT 0,
    purchases_7d      INTEGER     NOT NULL DEFAULT 0,
    PRIMARY KEY (date, target_id)
);
CREATE INDEX IF NOT EXISTS ix_ads_sp_target_date ON ads_sp_target (date);

CREATE TABLE IF NOT EXISTS ads_sp_search_term (
    date              DATE        NOT NULL,
    campaign_id       TEXT        NOT NULL,
    ad_group_id       TEXT        NOT NULL,
    target_id         TEXT        NOT NULL DEFAULT '',
    keyword_text      TEXT,
    match_type        TEXT,
    search_term       TEXT        NOT NULL,
    impressions       INTEGER     NOT NULL DEFAULT 0,
    clicks            INTEGER     NOT NULL DEFAULT 0,
    cost              NUMERIC(14,2) NOT NULL DEFAULT 0,
    sales_7d          NUMERIC(14,2) NOT NULL DEFAULT 0,
    purchases_7d      INTEGER     NOT NULL DEFAULT 0,
    PRIMARY KEY (date, campaign_id, ad_group_id, target_id, search_term)
);
CREATE INDEX IF NOT EXISTS ix_ads_sp_search_term_date ON ads_sp_search_term (date);
CREATE INDEX IF NOT EXISTS ix_ads_sp_search_term_term ON ads_sp_search_term (search_term);

CREATE TABLE IF NOT EXISTS ads_sp_product (
    date              DATE        NOT NULL,
    campaign_id       TEXT        NOT NULL,
    ad_group_id       TEXT        NOT NULL,
    advertised_sku    TEXT,
    advertised_asin   TEXT        NOT NULL,
    impressions       INTEGER     NOT NULL DEFAULT 0,
    clicks            INTEGER     NOT NULL DEFAULT 0,
    cost              NUMERIC(14,2) NOT NULL DEFAULT 0,
    sales_7d          NUMERIC(14,2) NOT NULL DEFAULT 0,
    purchases_7d      INTEGER     NOT NULL DEFAULT 0,
    PRIMARY KEY (date, campaign_id, ad_group_id, advertised_asin)
);

CREATE TABLE IF NOT EXISTS ads_sp_purchased (
    date              DATE        NOT NULL,
    campaign_id       TEXT        NOT NULL,
    advertised_asin   TEXT        NOT NULL,
    purchased_asin    TEXT        NOT NULL,
    sales_7d          NUMERIC(14,2) NOT NULL DEFAULT 0,
    purchases_7d      INTEGER     NOT NULL DEFAULT 0,
    PRIMARY KEY (date, campaign_id, advertised_asin, purchased_asin)
);

CREATE TABLE IF NOT EXISTS ads_sb_campaign (
    date              DATE        NOT NULL,
    campaign_id       TEXT        NOT NULL,
    campaign_name     TEXT,
    impressions       INTEGER     NOT NULL DEFAULT 0,
    clicks            INTEGER     NOT NULL DEFAULT 0,
    cost              NUMERIC(14,2) NOT NULL DEFAULT 0,
    sales             NUMERIC(14,2) NOT NULL DEFAULT 0,
    purchases         INTEGER     NOT NULL DEFAULT 0,
    PRIMARY KEY (date, campaign_id)
);

CREATE TABLE IF NOT EXISTS ads_sd_campaign (
    date              DATE        NOT NULL,
    campaign_id       TEXT        NOT NULL,
    campaign_name     TEXT,
    impressions       INTEGER     NOT NULL DEFAULT 0,
    clicks            INTEGER     NOT NULL DEFAULT 0,
    cost              NUMERIC(14,2) NOT NULL DEFAULT 0,
    sales             NUMERIC(14,2) NOT NULL DEFAULT 0,
    purchases         INTEGER     NOT NULL DEFAULT 0,
    PRIMARY KEY (date, campaign_id)
);

-- ---------------------------------------------------------------------------
-- Approval-gated write path: propose_bid_change stores here; confirm consumes.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pending_bid_changes (
    token             TEXT        PRIMARY KEY,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    entity_type       TEXT        NOT NULL DEFAULT 'keyword',
    target_id         TEXT        NOT NULL,
    campaign_id       TEXT,
    current_bid       NUMERIC(14,2) NOT NULL,
    proposed_bid      NUMERIC(14,2) NOT NULL,
    rationale         TEXT,
    status            TEXT        NOT NULL DEFAULT 'pending', -- pending|applied|cancelled
    applied_at        TIMESTAMPTZ,
    apply_result      TEXT
);
CREATE INDEX IF NOT EXISTS ix_pending_bid_status ON pending_bid_changes (status, created_at DESC);
