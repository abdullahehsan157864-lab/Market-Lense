# Market Lens — QA, Security & Verification Report

## Automated Test Suite Results (`tests/test_market_lens.py`)

All automated backend, math, security, isolation, and export tests executed and passed cleanly against the live FastAPI ASGI application:

| Test Case | Scope Verified | Status |
| :--- | :--- | :--- |
| `test_01_health_and_frontend_served` | `/api/health` scope (`EBAY_US` / `Home & Kitchen`) & `/` SPA HTML delivery | **PASSED** |
| `test_02_auth_and_user_data_isolation` | Registration, scrypt password hashing, JWT login, private saved products/history isolation between User A and User B (404 cross-access), immediate JWT logout revocation (401) | **PASSED** |
| `test_03_strict_home_kitchen_category_filter` | Accepts official `EBAY_US` Kitchen/Home categories (`20625`, `20628`); rejects Automotive (`6000`), Pet Supplies (`1281`), and Consumer Electronics (`293`) | **PASSED** |
| `test_04_profit_calculator_accuracy` | Exact 2026 eBay USA fee math (`13.6%` FVF, `$0.40` > `$10` and `$0.30` <= `$10` per-order fee, `12.7%` Store discount, net profit, margin %, ROI %, and analytical break-even solver verified to `$0.00` net profit) | **PASSED** |
| `test_05_title_builder_80_char_and_spam_removal` | Strips spam/filler (`WOW`, `HOT`, `FREE`, `SHIPPING`), extracts research keywords, guarantees all generated titles `<= 80` characters with accurate character counts | **PASSED** |
| `test_06_winning_products_dedup_and_strict_criteria` | Deduplicates identical `ebay_item_id` and near-duplicate titles, excludes previously seen product IDs, enforces `>= 15` verified 30d sales when available, and returns exact count (`2`) without padding fake items to 100 | **PASSED** |
| `test_07_unconfigured_ebay_api_returns_honest_error` | Returns HTTP `503` (`EBAY_CREDENTIALS_MISSING`) when credentials are unset; analytics engine keeps `verified_sales_30d = None` and `demand_level = "Unavailable"` | **PASSED** |
| `test_08_csv_and_xlsx_exports` | Generates valid UTF-8 CSV and styled OpenPyXL `.xlsx` workbooks with explicit `Unavailable` markers for missing sales data | **PASSED** |

## Feature Readiness Matrix

- **Implemented & Tested Immediately (No External Keys Needed)**:
  - Multi-user authentication, scrypt password security, JWT logout revocation, strict user isolation
  - Real-time eBay USA 2026 Profit Calculator with Canvas cost-breakdown chart
  - Title Builder (80-character enforcement, spam removal, competitor title analysis, one-click copy)
  - Saved Products, Research History, CSV & Excel (`.xlsx`) exports, Dark/Light themes, Subscription Tiers & Quota enforcement, SQLite WAL database & One-Click Backup
- **Implemented & Tested (Awaiting Your Official eBay API Credentials in `.env`)**:
  - Live Product Research via official eBay Browse API v1 (`EBAY_US` Home & Kitchen)
  - Live automated 100 Winning Products discovery via Browse API v1
  - Live Commerce Taxonomy API v1 category tree verification
- **Implemented & Ready (Awaiting eBay Limited Release Approval)**:
  - Verified 30-day historical sales filtering (`>= 15` sales in 30 days) via official eBay Buy Marketplace Insights API v1_beta (`EBAY_ENABLE_MARKETPLACE_INSIGHTS=true`)

## Future Development Recommendations

1. Integrate Stripe or Paddle webhooks into `users.billing_provider` and `users.billing_customer_id` for live subscription billing.
2. Add Redis + Celery/RQ workers for high-concurrency background `100 Winning Products` jobs at scale.
3. Add a PostgreSQL adapter (`psycopg2` / `asyncpg`) toggle in `backend/database.py` using the provided `sql/schema_postgresql.sql` DDL.
4. Expand category packs beyond Home & Kitchen via modular marketplace vertical configs in `backend/config.py`.
