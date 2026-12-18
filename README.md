# Market Lens — Commercial eBay USA Home & Kitchen Analytics SaaS

Market Lens is a full-stack commercial eBay product research and analytics platform built from the ground up for eBay USA sellers and dropshippers, strictly scoped to **eBay USA (`EBAY_US`) → Home & Kitchen** in v1.0 with an extensible architecture for additional marketplaces and categories.

## Core Modules

1. **Product Research** — Live keyword/title search via official eBay Browse API v1, strict Home & Kitchen category validation, competition analysis, demand & opportunity scoring, detailed product modal, private research history, saved products, and CSV / Excel (`.xlsx`) export.
2. **Title Builder** — Analyzes real eBay Home & Kitchen titles (live API and/or supplied competitor titles), removes promotional spam/filler words, extracts high-frequency keywords and phrases, generates multiple SEO-optimized title variations strictly within eBay's **80-character limit**, displays live character count, and supports one-click copying.
3. **Profit Calculator** — Real-time eBay USA 2026 fee calculator with tiered Final Value Fees (`13.6%` non-store up to `$7,500`, `12.7%` Store up to `$2,500`, `2.35%` above), automatic `$0.30`/`$0.40` per-order fees, buyer sales tax fee-base impact, Promoted Listings ad rates, payment processing fees, international fee (`1.65%`), ROI, profit margin %, and exact break-even selling price.
4. **Product Hunter** — Logged-in eBay listing hunter across US / UK / AU / DE / CA marketplaces. Search live listings by keyword or category ID, optionally narrowed to a competitor seller username, with min/max price and new/used filters. Sortable results (image, title linking to eBay, price, shipping, total price, **total sold on this listing**, seller + feedback %, condition), minimum-sold filter, CSV download, a private per-user watchlist with notes, and “Import as draft” which only pre-fills a DRAFT (title/image/price) for manual review in eBay Seller Hub — it never publishes automatically.

### Product Hunter details

- **Official API only, no scraping.** All calls are server-side via the eBay Buy Browse API v1 using OAuth 2.0 client-credentials (`POST https://api.ebay.com/identity/v1/oauth2/token`, scope `https://api.ebay.com/oauth/api_scope`). Tokens are cached until shortly before expiry and refreshed automatically. The browser never calls eBay and never sees the credentials.
- **Search:** `GET https://api.ebay.com/buy/browse/v1/item_summary/search` with `q` *or* `category_ids` (one is required), `limit` up to 200, `offset`, `sort`, and `filter` for `sellers:{username}`, `conditions:{NEW|USED}`, `price:[min..max],priceCurrency:...`, and `buyingOptions`.
- **Sold quantity:** `GET https://api.ebay.com/buy/browse/v1/item/{id}` reads `estimatedAvailabilities[0].estimatedSoldQuantity`. This is the **total sold on this listing (all-time) — NOT last-30-days sales** (the standard Browse API does not expose 30-day sales). When eBay does not expose a value the UI shows `n/a`, never `0`. At most 8 getItem requests run in parallel.
- **Caching:** search responses ~10 minutes, item details ~30 minutes (SQLite/PostgreSQL `api_cache`). Every request sends `X-EBAY-C-MARKETPLACE-ID` for the chosen marketplace (US/UK/AU/DE/CA).
- **Security:** endpoints require login, searches are per-user rate-limited, inputs are validated, and eBay-supplied text is HTML-escaped in the UI.
- **Configuration:** set server-side environment variables only:
  - `EBAY_CLIENT_ID` — your eBay application (AppID) key
  - `EBAY_CLIENT_SECRET` — your eBay CertID secret
  - Get free **Production** keys at [developer.ebay.com](https://developer.ebay.com/) → My Account → Application Keys (create an application, copy the Production AppID/CertID). See `.env.example` for placeholders — never commit real keys.

## Technology Stack

- **Backend**: Python 3.11 + FastAPI + Uvicorn + Pydantic + HTTPX + OpenPyXL
- **Database**: SQLite (WAL mode) for zero-config local execution + production PostgreSQL DDL (`sql/schema_postgresql.sql`)
- **Authentication & Security**: Per-user salted `scrypt` password hashing, HS256 JWT tokens with logout revocation table, strict per-user row-level isolation (`WHERE user_id = ?`)
- **Frontend**: Responsive Dark/Light SaaS SPA (HTML5, CSS3, modular ES6+ JS, zero-dependency Canvas charts) served directly by FastAPI

## Quick Start (Windows)

Double-click `run.bat` (or run `.\run.bat` in PowerShell). It automatically sets up `.venv`, installs dependencies, generates `.env` with a strong `JWT_SECRET_KEY`, starts the server on `http://127.0.0.1:8000`, and opens your browser.

You can also configure your free official eBay API keys directly inside the app under **Settings -> Configure eBay Developer Credentials**.

## Quick Start (Linux / macOS)

```bash
# 1. Create virtual environment & install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Configure environment variables
cp .env.example .env
# Edit .env to set a strong JWT_SECRET_KEY and your official eBay API keys

# 3. Run the application
chmod +x run.sh
./run.sh
# Open http://127.0.0.1:8000 in your browser (Swagger API docs at /docs)
```

## Docker / Production Deployment

```bash
cp .env.example .env
# Set strong JWT_SECRET_KEY, POSTGRES_PASSWORD, EBAY_CLIENT_ID, EBAY_CLIENT_SECRET
docker compose up -d --build
```

Place Nginx, Caddy, or a cloud load balancer with TLS/HTTPS in front of port `8000`, restrict `CORS_ORIGINS` to your production domain, and schedule automated database backups.

## Documentation

- [Official eBay API Research & Setup Guide](docs/EBAY_API_RESEARCH.md)
- [QA & Security Testing Report](docs/TESTING_REPORT.md)
- [Production PostgreSQL Schema](sql/schema_postgresql.sql)
