-- Market Lens — Production PostgreSQL Schema (v1.0.0)
-- Multi-user commercial SaaS schema with strict user isolation and provenance tracking.

CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY,
    email VARCHAR(254) UNIQUE NOT NULL,
    full_name VARCHAR(120) NOT NULL,
    password_hash TEXT NOT NULL,
    password_salt TEXT NOT NULL,
    subscription_plan VARCHAR(32) NOT NULL DEFAULT 'free_trial',
    subscription_status VARCHAR(32) NOT NULL DEFAULT 'active',
    billing_provider VARCHAR(32),
    billing_customer_id VARCHAR(128),
    theme_preference VARCHAR(16) NOT NULL DEFAULT 'dark',
    fee_settings_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS revoked_tokens (
    jti VARCHAR(64) PRIMARY KEY,
    revoked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS products (
    ebay_item_id VARCHAR(128) PRIMARY KEY,
    legacy_item_id VARCHAR(64),
    marketplace_id VARCHAR(16) NOT NULL DEFAULT 'EBAY_US',
    category_id VARCHAR(32) NOT NULL,
    category_name VARCHAR(128) NOT NULL,
    title TEXT NOT NULL,
    item_web_url TEXT NOT NULL,
    image_url TEXT,
    price_usd NUMERIC(12, 2) NOT NULL,
    shipping_cost_usd NUMERIC(12, 2) DEFAULT 0.00,
    currency VARCHAR(8) NOT NULL DEFAULT 'USD',
    condition VARCHAR(64),
    buying_options VARCHAR(128),
    seller_username VARCHAR(128),
    seller_feedback_score INTEGER,
    seller_feedback_percent NUMERIC(5, 2),
    verified_sales_30d INTEGER,
    sales_data_status VARCHAR(32) NOT NULL DEFAULT 'unavailable',
    sales_data_source TEXT NOT NULL DEFAULT 'none',
    total_listing_sold_qty INTEGER,
    active_listings_count INTEGER,
    competition_level VARCHAR(32),
    demand_level VARCHAR(64),
    opportunity_score NUMERIC(5, 1),
    estimated_monthly_revenue NUMERIC(14, 2),
    estimated_unit_profit NUMERIC(12, 2),
    data_provenance_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_researched_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS research_sessions (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    module VARCHAR(32) NOT NULL,
    query_text TEXT,
    marketplace_id VARCHAR(16) NOT NULL DEFAULT 'EBAY_US',
    category_scope VARCHAR(64) NOT NULL DEFAULT 'Home & Kitchen',
    result_count INTEGER NOT NULL DEFAULT 0,
    data_source TEXT NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'completed',
    error_message TEXT,
    summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    results_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS saved_products (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    ebay_item_id VARCHAR(128) NOT NULL,
    notes TEXT DEFAULT '',
    product_snapshot_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(user_id, ebay_item_id)
);

CREATE TABLE IF NOT EXISTS winning_discovery_runs (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status VARCHAR(32) NOT NULL DEFAULT 'queued',
    progress_percent INTEGER NOT NULL DEFAULT 0,
    progress_message TEXT NOT NULL,
    target_count INTEGER NOT NULL DEFAULT 100,
    qualifying_count INTEGER NOT NULL DEFAULT 0,
    min_verified_sales_30d INTEGER NOT NULL DEFAULT 15,
    verified_sales_available BOOLEAN NOT NULL DEFAULT FALSE,
    data_source TEXT NOT NULL,
    error_message TEXT,
    results_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS winning_discovery_history (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    run_id UUID NOT NULL REFERENCES winning_discovery_runs(id) ON DELETE CASCADE,
    ebay_item_id VARCHAR(128) NOT NULL,
    displayed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(user_id, run_id, ebay_item_id)
);

-- Global permanent Winning Products discovery memory (cross-category, cross-keyword, future sessions)
CREATE TABLE IF NOT EXISTS winning_discovery_seen (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    ebay_item_id VARCHAR(128) NOT NULL,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    source_run_id TEXT DEFAULT '',
    source_category_label TEXT DEFAULT '',
    title_fingerprint TEXT DEFAULT '',
    title TEXT DEFAULT '',
    PRIMARY KEY (user_id, ebay_item_id)
);

CREATE TABLE IF NOT EXISTS api_usage_logs (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    api_name VARCHAR(128) NOT NULL,
    endpoint TEXT NOT NULL,
    http_status INTEGER,
    latency_ms INTEGER,
    cache_hit BOOLEAN NOT NULL DEFAULT FALSE,
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_research_user_created ON research_sessions(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_saved_user_created ON saved_products(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_winning_runs_user ON winning_discovery_runs(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_winning_history_user_item ON winning_discovery_history(user_id, ebay_item_id);
CREATE INDEX IF NOT EXISTS idx_winning_seen_user_item ON winning_discovery_seen(user_id, ebay_item_id);
CREATE INDEX IF NOT EXISTS idx_api_usage_user_date ON api_usage_logs(user_id, created_at DESC);
