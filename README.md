# Market Lens — Commercial eBay USA Home & Kitchen Analytics SaaS

Market Lens is a full-stack commercial eBay product research and analytics platform built from the ground up for eBay USA sellers and dropshippers, strictly scoped to **eBay USA (`EBAY_US`) → Home & Kitchen** in v1.0 with an extensible architecture for additional marketplaces and categories.

## Core Modules

1. **Product Research** — Live keyword/title search via official eBay Browse API v1, strict Home & Kitchen category validation, competition analysis, demand & opportunity scoring, detailed product modal, private research history, saved products, and CSV / Excel (`.xlsx`) export.
2. **Title Builder** — Analyzes real eBay Home & Kitchen titles (live API and/or supplied competitor titles), removes promotional spam/filler words, extracts high-frequency keywords and phrases, generates multiple SEO-optimized title variations strictly within eBay's **80-character limit**, displays live character count, and supports one-click copying.
3. **Profit Calculator** — Real-time eBay USA 2026 fee calculator with tiered Final Value Fees (`13.6%` non-store up to `$7,500`, `12.7%` Store up to `$2,500`, `2.35%` above), automatic `$0.30`/`$0.40` per-order fees, buyer sales tax fee-base impact, Promoted Listings ad rates, payment processing fees, international fee (`1.65%`), ROI, profit margin %, and exact break-even selling price.
4. **100 Winning Products** — One-click automated discovery engine (zero manual keywords or filters). Rotates across 20 curated Home & Kitchen sub-niches, deduplicates by item ID and normalized title fingerprint, excludes previously displayed products per user, targets ≥15 verified sales in 30 days when Marketplace Insights API is approved, honestly labels unavailable sales data without fabrication, and renders a paginated 4-column card grid with freshness timestamps.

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
