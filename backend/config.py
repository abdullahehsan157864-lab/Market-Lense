"""
Market Lens â€” Application Configuration
All secrets and API credentials are loaded strictly from environment variables (and optional .env).
"""
import os
from pathlib import Path
from typing import Any, Dict, Set

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
# Load .env without overriding explicitly provided OS/test environment variables
load_dotenv(BASE_DIR / ".env", override=False)

DATA_DIR = Path(os.getenv("MARKET_LENS_DATA_DIR", str(BASE_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)

# Application Metadata
APP_NAME = "Market Lens"
APP_VERSION = "1.0.0"
APP_ENV = os.getenv("APP_ENV", "development")

# Database Configuration (SQLite default for zero-config local; PostgreSQL via DATABASE_URL)
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DATA_DIR / 'market_lens.db'}")
SQLITE_DB_PATH = os.getenv("SQLITE_DB_PATH", str(DATA_DIR / "market_lens.db"))

# Security & Authentication
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "CHANGE_ME_IN_PRODUCTION_USE_32_PLUS_BYTES_RANDOM_HEX")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "1440"))  # 24 hours
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000").split(",")
    if origin.strip()
]

# Official eBay API Configuration (NEVER hardcode real credentials)
EBAY_ENV = os.getenv("EBAY_ENV", "production").lower()  # "production" or "sandbox"
EBAY_CLIENT_ID = os.getenv("EBAY_CLIENT_ID", "").strip()
EBAY_CLIENT_SECRET = os.getenv("EBAY_CLIENT_SECRET", "").strip()
EBAY_MARKETPLACE_ID = "EBAY_US"
EBAY_CATEGORY_TREE_ID = "0"  # Official eBay USA category tree ID
EBAY_ENABLE_MARKETPLACE_INSIGHTS = os.getenv("EBAY_ENABLE_MARKETPLACE_INSIGHTS", "false").lower() == "true"
EBAY_VERIFICATION_TOKEN = os.getenv("EBAY_VERIFICATION_TOKEN", "").strip()
EBAY_NOTIFICATION_ENDPOINT = os.getenv("EBAY_NOTIFICATION_ENDPOINT", "").strip()

# Optional RapidAPI eBay Sold History Integration (7 / 15 / 30 / 60 / 90 day real sold dates)
RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY", "").strip()
RAPIDAPI_EBAY_HOST = os.getenv("RAPIDAPI_EBAY_HOST", "ebay-average-selling-price.p.rapidapi.com").strip()
RAPIDAPI_EBAY_PROVIDER = os.getenv("RAPIDAPI_EBAY_PROVIDER", "auto").strip().lower()
RAPIDAPI_EBAY_COOKIE = os.getenv("RAPIDAPI_EBAY_COOKIE", "").strip()
RAPIDAPI_MONTHLY_LIMIT = int(os.getenv("RAPIDAPI_MONTHLY_LIMIT", "18"))
RAPIDAPI_ALLOW_WINNING_RUNS = os.getenv("RAPIDAPI_ALLOW_WINNING_RUNS", "false").strip().lower() == "true"

# Optional Apify eBay Sold History Integration ($5/mo Free Credit, No Card Required)
APIFY_TOKEN = os.getenv("APIFY_TOKEN", "").strip()
APIFY_EBAY_ACTOR_ID = os.getenv("APIFY_EBAY_ACTOR_ID", "caffein.dev~ebay-sold-listings").strip()

SALES_WINDOWS = (7, 15, 30, 60, 90)
DEFAULT_MIN_VERIFIED_SALES_30D = 15
DEFAULT_WINNING_TARGET_COUNT = 100
DEFAULT_RESEARCH_CATEGORY_SCOPE = "Home & Kitchen"


def get_apify_config() -> Dict[str, str]:
    """Return current Apify runtime config (respects runtime os.environ updates)."""
    return {
        "token": os.getenv("APIFY_TOKEN", APIFY_TOKEN).strip(),
        "actor_id": os.getenv("APIFY_EBAY_ACTOR_ID", APIFY_EBAY_ACTOR_ID).strip() or "caffein.dev~ebay-sold-listings",
    }


def reload_apify_env(
    token: str,
    actor_id: str = "caffein.dev~ebay-sold-listings",
) -> None:
    """Update Apify globals & os.environ for tests or runtime config."""
    global APIFY_TOKEN, APIFY_EBAY_ACTOR_ID
    APIFY_TOKEN = token.strip()
    APIFY_EBAY_ACTOR_ID = (actor_id or "caffein.dev~ebay-sold-listings").strip()
    os.environ["APIFY_TOKEN"] = APIFY_TOKEN
    os.environ["APIFY_EBAY_ACTOR_ID"] = APIFY_EBAY_ACTOR_ID


def get_rapidapi_config() -> Dict[str, Any]:
    """Return current RapidAPI runtime config (respects runtime os.environ updates)."""
    try:
        limit_val = int(os.getenv("RAPIDAPI_MONTHLY_LIMIT", str(RAPIDAPI_MONTHLY_LIMIT)))
    except ValueError:
        limit_val = 18
    return {
        "api_key": os.getenv("RAPIDAPI_KEY", RAPIDAPI_KEY).strip(),
        "host": os.getenv("RAPIDAPI_EBAY_HOST", RAPIDAPI_EBAY_HOST).strip() or "ebay-average-selling-price.p.rapidapi.com",
        "provider": os.getenv("RAPIDAPI_EBAY_PROVIDER", RAPIDAPI_EBAY_PROVIDER).strip().lower() or "auto",
        "cookie": os.getenv("RAPIDAPI_EBAY_COOKIE", RAPIDAPI_EBAY_COOKIE).strip(),
        "monthly_limit": max(0, limit_val),
        "allow_winning_runs": (
            os.getenv("RAPIDAPI_ALLOW_WINNING_RUNS", str(RAPIDAPI_ALLOW_WINNING_RUNS)).strip().lower() == "true"
        ),
    }


def reload_rapidapi_env(
    api_key: str,
    host: str = "ebay-average-selling-price.p.rapidapi.com",
    provider: str = "auto",
    cookie: str = "",
    monthly_limit: int = 18,
    allow_winning_runs: bool = False,
) -> None:
    """Update RapidAPI globals & os.environ for tests or runtime config."""
    global RAPIDAPI_KEY, RAPIDAPI_EBAY_HOST, RAPIDAPI_EBAY_PROVIDER, RAPIDAPI_EBAY_COOKIE
    global RAPIDAPI_MONTHLY_LIMIT, RAPIDAPI_ALLOW_WINNING_RUNS
    RAPIDAPI_KEY = api_key.strip()
    RAPIDAPI_EBAY_HOST = (host or "ebay-average-selling-price.p.rapidapi.com").strip()
    RAPIDAPI_EBAY_PROVIDER = (provider or "auto").strip().lower()
    RAPIDAPI_EBAY_COOKIE = cookie.strip()
    RAPIDAPI_MONTHLY_LIMIT = max(0, int(monthly_limit))
    RAPIDAPI_ALLOW_WINNING_RUNS = bool(allow_winning_runs)
    os.environ["RAPIDAPI_KEY"] = RAPIDAPI_KEY
    os.environ["RAPIDAPI_EBAY_HOST"] = RAPIDAPI_EBAY_HOST
    os.environ["RAPIDAPI_EBAY_PROVIDER"] = RAPIDAPI_EBAY_PROVIDER
    os.environ["RAPIDAPI_EBAY_COOKIE"] = RAPIDAPI_EBAY_COOKIE
    os.environ["RAPIDAPI_MONTHLY_LIMIT"] = str(RAPIDAPI_MONTHLY_LIMIT)
    os.environ["RAPIDAPI_ALLOW_WINNING_RUNS"] = "true" if RAPIDAPI_ALLOW_WINNING_RUNS else "false"


def get_ebay_runtime_config() -> Dict[str, Any]:
    """Return current eBay runtime config (respects runtime os.environ updates)."""
    env = os.getenv("EBAY_ENV", EBAY_ENV).strip().lower()
    if env not in ("production", "sandbox"):
        env = "production"
    return {
        "env": env,
        "client_id": os.getenv("EBAY_CLIENT_ID", EBAY_CLIENT_ID).strip(),
        "client_secret": os.getenv("EBAY_CLIENT_SECRET", EBAY_CLIENT_SECRET).strip(),
        "enable_marketplace_insights": (
            os.getenv("EBAY_ENABLE_MARKETPLACE_INSIGHTS", str(EBAY_ENABLE_MARKETPLACE_INSIGHTS)).strip().lower()
            == "true"
        ),
        "verification_token": os.getenv("EBAY_VERIFICATION_TOKEN", EBAY_VERIFICATION_TOKEN).strip(),
        "notification_endpoint": os.getenv("EBAY_NOTIFICATION_ENDPOINT", EBAY_NOTIFICATION_ENDPOINT).strip(),
    }


def reload_ebay_env(
    ebay_env: str,
    client_id: str,
    client_secret: str,
    enable_marketplace_insights: bool = False,
) -> None:
    """Update process environment and module globals after saving eBay credentials."""
    global EBAY_ENV, EBAY_CLIENT_ID, EBAY_CLIENT_SECRET, EBAY_ENABLE_MARKETPLACE_INSIGHTS
    clean_env = ebay_env.strip().lower()
    if clean_env not in ("production", "sandbox"):
        clean_env = "production"
    EBAY_ENV = clean_env
    EBAY_CLIENT_ID = client_id.strip()
    EBAY_CLIENT_SECRET = client_secret.strip()
    EBAY_ENABLE_MARKETPLACE_INSIGHTS = bool(enable_marketplace_insights)
    os.environ["EBAY_ENV"] = EBAY_ENV
    os.environ["EBAY_CLIENT_ID"] = EBAY_CLIENT_ID
    os.environ["EBAY_CLIENT_SECRET"] = EBAY_CLIENT_SECRET
    os.environ["EBAY_ENABLE_MARKETPLACE_INSIGHTS"] = "true" if EBAY_ENABLE_MARKETPLACE_INSIGHTS else "false"


def reload_ebay_notification_env(
    verification_token: str,
    notification_endpoint: str = "",
) -> None:
    """Update process environment and module globals for eBay Account Deletion notifications."""
    global EBAY_VERIFICATION_TOKEN, EBAY_NOTIFICATION_ENDPOINT
    EBAY_VERIFICATION_TOKEN = verification_token.strip()
    EBAY_NOTIFICATION_ENDPOINT = notification_endpoint.strip()
    os.environ["EBAY_VERIFICATION_TOKEN"] = EBAY_VERIFICATION_TOKEN
    os.environ["EBAY_NOTIFICATION_ENDPOINT"] = EBAY_NOTIFICATION_ENDPOINT


EBAY_ENDPOINTS = {
    "production": {
        "oauth_token": "https://api.ebay.com/identity/v1/oauth2/token",
        "browse_search": "https://api.ebay.com/buy/browse/v1/item_summary/search",
        "browse_item": "https://api.ebay.com/buy/browse/v1/item",
        "marketplace_insights_search": "https://api.ebay.com/buy/marketplace_insights/v1_beta/item_sales/search",
        "taxonomy_tree": "https://api.ebay.com/commerce/taxonomy/v1/category_tree",
        "notification_public_key": "https://api.ebay.com/commerce/notification/v1/public_key",
    },
    "sandbox": {
        "oauth_token": "https://api.sandbox.ebay.com/identity/v1/oauth2/token",
        "browse_search": "https://api.sandbox.ebay.com/buy/browse/v1/item_summary/search",
        "browse_item": "https://api.sandbox.ebay.com/buy/browse/v1/item",
        "marketplace_insights_search": "https://api.sandbox.ebay.com/buy/marketplace_insights/v1_beta/item_sales/search",
        "taxonomy_tree": "https://api.sandbox.ebay.com/commerce/taxonomy/v1/category_tree",
        "notification_public_key": "https://api.sandbox.ebay.com/commerce/notification/v1/public_key",
    },
}

# Rate Limit & Caching Settings
EBAY_MAX_RETRIES = int(os.getenv("EBAY_MAX_RETRIES", "3"))
EBAY_TIMEOUT_SECONDS = float(os.getenv("EBAY_TIMEOUT_SECONDS", "15.0"))
API_CACHE_TTL_SECONDS = int(os.getenv("API_CACHE_TTL_SECONDS", "900"))  # 15 minutes

# Strict Marketplace & Category Scope (v1: eBay USA -> Home & Kitchen ONLY)
# Official eBay USA (Category Tree 0) Home & Garden / Kitchen, Dining & Bar category IDs.
# Architecture supports adding new marketplace/category packs in future versions.
SUPPORTED_MARKETPLACES = {
    "EBAY_US": {
        "name": "eBay USA",
        "currency": "USD",
        "category_tree_id": "0",
        "active_vertical": "home_and_kitchen",
    }
}

HOME_AND_KITCHEN_CATEGORIES: Dict[str, str] = {
    "11700": "Home & Garden",
    "20625": "Kitchen, Dining & Bar",
    "20667": "Small Kitchen Appliances",
    "20628": "Cookware",
    "25464": "Bakeware",
    "43510": "Kitchen Storage & Organization",
    "20635": "Kitchen Tools & Gadgets",
    "20637": "Dinnerware & Serveware",
    "20648": "Flatware, Knives & Cutlery",
    "20650": "Glassware & Drinkware",
    "20687": "Bar Tools & Accessories",
    "177009": "Baking Accs. & Cake Decorating",
    "20670": "Coffee, Tea & Espresso Makers",
    "20697": "Lamps, Lighting & Ceiling Fans",
    "20444": "Bedding",
    "26677": "Bath",
    "10033": "Home DÃ©cor",
    "299": "Household Supplies & Cleaning",
    "43502": "Home Organization",
    "115993": "Vacuum Cleaners & Floor Care",
    "13870": "Storage & Organization",
    "20618": "Major Appliances (Kitchen)",
    "3197": "Furniture (Home & Kitchen)",
    "159912": "Rugs & Carpets",
    "45510": "Window Treatments & Hardware",
}

ALLOWED_CATEGORY_IDS: Set[str] = set(HOME_AND_KITCHEN_CATEGORIES.keys())

# Explicitly blocked unrelated top-level category keywords/IDs to guarantee zero bleed-over
EXCLUDED_CATEGORY_KEYWORDS = {
    "automotive", "motors", "car ", "truck ", "motorcycle", "vehicle",
    "pet supplies", "dog ", "cat ", "aquarium",
    "sporting goods", "sports", "fitness", "cycling", "hunting", "fishing", "golf",
    "clothing", "shoes", "accessories", "apparel", "handbag", "jewelry", "watches",
    "consumer electronics", "cell phones", "computers", "video games", "cameras",
    "health & beauty", "makeup", "skincare", "vitamins", "fragrances",
    "business & industrial", "office supplies", "office products", "printers",
    "toys & hobbies", "collectibles", "coins", "stamps", "books", "movies", "music",
}

# Configurable eBay USA 2026 Fee Schedule (Home & Garden / Kitchen, Dining & Bar)
# Source: eBay.com Selling Fees (2025/2026)
DEFAULT_EBAY_FEE_CONFIG: Dict[str, Any] = {
    "marketplace": "EBAY_US",
    "category": "Home & Kitchen (Home & Garden / Kitchen, Dining & Bar)",
    "no_store_fvf_percent": 13.6,          # 13.6% up to $7,500
    "store_fvf_percent": 12.7,             # 12.7% up to $2,500 (Basic/Premium/Anchor/Enterprise Store)
    "high_tier_fvf_percent": 2.35,         # 2.35% on portion above threshold
    "no_store_threshold_usd": 7500.0,
    "store_threshold_usd": 2500.0,
    "per_order_fee_under_10": 0.30,        # $0.30 for orders <= $10.00
    "per_order_fee_over_10": 0.40,         # $0.40 for orders > $10.00
    "international_fee_percent": 1.65,     # Optional international buyer fee
    "default_payment_processing_percent": 0.0,  # Included in eBay Managed Payments; user-configurable
    "default_sales_tax_percent": 0.0,      # Optional buyer sales tax included in FVF base
    "ebay_title_max_length": 80,
}

# Commercial SaaS Subscription Plans (No fake payment processing; provider-agnostic ready)
SUBSCRIPTION_PLANS: Dict[str, Dict[str, Any]] = {
    "free_trial": {
        "code": "free_trial",
        "name": "Free Trial",
        "price_monthly_usd": 0.0,
        "daily_product_searches": 15,
        "daily_winning_runs": 2,
        "daily_title_analyses": 20,
        "max_saved_products": 50,
        "export_enabled": True,
        "features": [
            "eBay USA Home & Kitchen Product Research",
            "Up to 15 product searches/day",
            "2 automated 100 Winning Products runs/day",
            "Title Builder & Real-Time Profit Calculator",
            "CSV & Excel export",
        ],
    },
    "starter": {
        "code": "starter",
        "name": "Starter",
        "price_monthly_usd": 29.0,
        "daily_product_searches": 100,
        "daily_winning_runs": 10,
        "daily_title_analyses": 150,
        "max_saved_products": 500,
        "export_enabled": True,
        "features": [
            "Up to 100 product searches/day",
            "10 automated 100 Winning Products runs/day",
            "Unlimited Profit Calculator & fee presets",
            "500 saved products & full research history",
            "Priority CSV & Excel exports",
        ],
    },
    "professional": {
        "code": "professional",
        "name": "Professional",
        "price_monthly_usd": 69.0,
        "daily_product_searches": 500,
        "daily_winning_runs": 50,
        "daily_title_analyses": 1000,
        "max_saved_products": 5000,
        "export_enabled": True,
        "features": [
            "Up to 500 product searches/day",
            "50 automated 100 Winning Products runs/day",
            "Advanced competition & opportunity analytics",
            "5,000 saved products & history retention",
            "API usage telemetry & priority support",
        ],
    },
    "business": {
        "code": "business",
        "name": "Business",
        "price_monthly_usd": 149.0,
        "daily_product_searches": 2500,
        "daily_winning_runs": 250,
        "daily_title_analyses": 5000,
        "max_saved_products": 50000,
        "export_enabled": True,
        "features": [
            "Up to 2,500 product searches/day",
            "250 automated 100 Winning Products runs/day",
            "Commercial high-volume research capacity",
            "50,000 saved products & team-ready architecture",
            "Dedicated database backup & export tools",
        ],
    },
}

