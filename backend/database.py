"""
Market Lens â€” Database Layer
Supports SQLite (WAL mode, foreign keys enabled) for zero-config local execution,
and PostgreSQL via DATABASE_URL (postgresql://...) for cloud/Docker deployment.
"""
import json
import os
import re
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional, Tuple

from backend.config import BASE_DIR, DATA_DIR, DATABASE_URL, SQLITE_DB_PATH


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_postgres_configured() -> bool:
    url = os.getenv("DATABASE_URL", DATABASE_URL).strip().lower()
    return url.startswith("postgresql://") or url.startswith("postgres://")


def _replace_qmark_with_percent_s(sql: str) -> str:
    """Replace SQLite '?' placeholders with psycopg2 '%s' outside single-quoted literals."""
    out: List[str] = []
    in_quote = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_quote and i + 1 < len(sql) and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_quote = not in_quote
        elif ch == "?" and not in_quote:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _translate_sql_for_postgres(sql: str) -> str:
    trimmed = sql.strip()
    if trimmed.upper().startswith("PRAGMA"):
        return "SELECT 1"

    # Translate INSERT OR IGNORE -> ON CONFLICT DO NOTHING
    if re.search(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+", trimmed, re.IGNORECASE):
        translated = re.sub(
            r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+",
            "INSERT INTO ",
            trimmed,
            count=1,
            flags=re.IGNORECASE,
        ).rstrip(";")
        translated += " ON CONFLICT DO NOTHING"
        return _replace_qmark_with_percent_s(translated)

    # Translate INSERT OR REPLACE INTO products (...) VALUES (...) -> ON CONFLICT (ebay_item_id) DO UPDATE
    m = re.match(
        r"^\s*INSERT\s+OR\s+REPLACE\s+INTO\s+products\s*\(([^)]+)\)\s*VALUES\s*\(([^)]+)\)\s*;?\s*$",
        trimmed,
        re.IGNORECASE | re.DOTALL,
    )
    if m:
        cols = [c.strip() for c in m.group(1).split(",")]
        vals = m.group(2)
        updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != "ebay_item_id")
        translated = (
            f"INSERT INTO products ({', '.join(cols)}) VALUES ({vals}) "
            f"ON CONFLICT (ebay_item_id) DO UPDATE SET {updates}"
        )
        return _replace_qmark_with_percent_s(translated)

    return _replace_qmark_with_percent_s(sql)


class _PostgresConnectionAdapter:
    """Minimal sqlite3.Connection-compatible wrapper around psycopg2."""

    def __init__(self, pg_conn: Any) -> None:
        self._conn = pg_conn

    def execute(self, sql: str, params: Tuple[Any, ...] | List[Any] = ()) -> Any:
        from psycopg2.extras import RealDictCursor

        pg_sql = _translate_sql_for_postgres(sql)
        cur = self._conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(pg_sql, tuple(params) if params else None)
        return cur

    def executemany(self, sql: str, seq_of_params: List[Tuple[Any, ...]]) -> None:
        pg_sql = _translate_sql_for_postgres(sql)
        with self._conn.cursor() as cur:
            cur.executemany(pg_sql, seq_of_params)

    def executescript(self, script: str) -> None:
        with self._conn.cursor() as cur:
            cur.execute(script)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def get_connection(db_path: Optional[str] = None) -> Any:
    if db_path is None and is_postgres_configured():
        import psycopg2

        dsn = os.getenv("DATABASE_URL", DATABASE_URL).strip()
        pg_conn = psycopg2.connect(dsn)
        return _PostgresConnectionAdapter(pg_conn)

    path = db_path or os.getenv("SQLITE_DB_PATH", SQLITE_DB_PATH)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


@contextmanager
def db_session(db_path: Optional[str] = None) -> Generator[Any, None, None]:
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    password_salt TEXT NOT NULL,
    subscription_plan TEXT NOT NULL DEFAULT 'free_trial',
    subscription_status TEXT NOT NULL DEFAULT 'active',
    billing_provider TEXT DEFAULT NULL,
    billing_customer_id TEXT DEFAULT NULL,
    theme_preference TEXT NOT NULL DEFAULT 'dark',
    fee_settings_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS revoked_tokens (
    jti TEXT PRIMARY KEY,
    revoked_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    ebay_item_id TEXT PRIMARY KEY,
    legacy_item_id TEXT,
    marketplace_id TEXT NOT NULL DEFAULT 'EBAY_US',
    category_id TEXT NOT NULL,
    category_name TEXT NOT NULL,
    title TEXT NOT NULL,
    item_web_url TEXT NOT NULL,
    image_url TEXT,
    price_usd REAL NOT NULL,
    shipping_cost_usd REAL DEFAULT 0.0,
    currency TEXT NOT NULL DEFAULT 'USD',
    condition TEXT,
    buying_options TEXT,
    seller_username TEXT,
    seller_feedback_score INTEGER,
    seller_feedback_percent REAL,
    verified_sales_30d INTEGER,
    sales_data_status TEXT NOT NULL DEFAULT 'unavailable',
    sales_data_source TEXT NOT NULL DEFAULT 'none',
    total_listing_sold_qty INTEGER,
    active_listings_count INTEGER,
    competition_level TEXT,
    demand_level TEXT,
    opportunity_score REAL,
    estimated_monthly_revenue REAL,
    estimated_unit_profit REAL,
    data_provenance_json TEXT NOT NULL DEFAULT '{}',
    last_researched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS research_sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    module TEXT NOT NULL,
    query_text TEXT,
    marketplace_id TEXT NOT NULL DEFAULT 'EBAY_US',
    category_scope TEXT NOT NULL DEFAULT 'Home & Kitchen',
    result_count INTEGER NOT NULL DEFAULT 0,
    data_source TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'completed',
    error_message TEXT,
    summary_json TEXT NOT NULL DEFAULT '{}',
    results_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS saved_products (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    ebay_item_id TEXT NOT NULL,
    notes TEXT DEFAULT '',
    product_snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, ebay_item_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS winning_discovery_runs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    progress_percent INTEGER NOT NULL DEFAULT 0,
    progress_message TEXT NOT NULL DEFAULT 'Initializing...',
    target_count INTEGER NOT NULL DEFAULT 100,
    qualifying_count INTEGER NOT NULL DEFAULT 0,
    min_verified_sales_30d INTEGER NOT NULL DEFAULT 15,
    verified_sales_available INTEGER NOT NULL DEFAULT 0,
    data_source TEXT NOT NULL DEFAULT 'eBay Browse API',
    error_message TEXT,
    results_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    completed_at TEXT,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS winning_discovery_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    ebay_item_id TEXT NOT NULL,
    displayed_at TEXT NOT NULL,
    UNIQUE(user_id, run_id, ebay_item_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (run_id) REFERENCES winning_discovery_runs(id) ON DELETE CASCADE
);

-- Global permanent Winning Products discovery memory (cross-category, cross-keyword, future sessions)
CREATE TABLE IF NOT EXISTS winning_discovery_seen (
    user_id TEXT NOT NULL,
    ebay_item_id TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    source_run_id TEXT DEFAULT '',
    source_category_label TEXT DEFAULT '',
    title_fingerprint TEXT DEFAULT '',
    title TEXT DEFAULT '',
    PRIMARY KEY (user_id, ebay_item_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

-- Global permanent Winning Products discovery memory (cross-category, cross-keyword, future sessions)
CREATE TABLE IF NOT EXISTS winning_discovery_seen (
    user_id TEXT NOT NULL,
    ebay_item_id TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    source_run_id TEXT,
    source_category_label TEXT DEFAULT '',
    title_fingerprint TEXT DEFAULT '',
    PRIMARY KEY (user_id, ebay_item_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS api_usage_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    api_name TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    http_status INTEGER,
    latency_ms INTEGER,
    cache_hit INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_cache (
    cache_key TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    source_name TEXT NOT NULL,
    expires_at REAL NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ebay_deletion_logs (
    notification_id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    subject_hash TEXT NOT NULL,
    event_date TEXT,
    publish_date TEXT,
    records_scrubbed INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'processed',
    processed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS item_sales_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ebay_item_id TEXT NOT NULL,
    seller_username TEXT,
    price_usd REAL NOT NULL DEFAULT 0.0,
    sold_qty INTEGER NOT NULL,
    captured_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS saved_suppliers (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    name TEXT NOT NULL,
    website_url TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'Home & Kitchen',
    emails_json TEXT NOT NULL DEFAULT '[]',
    phone TEXT DEFAULT '',
    contact_url TEXT DEFAULT '',
    wholesale_url TEXT DEFAULT '',
    dispatch_speed TEXT DEFAULT 'Verify via outreach',
    blind_shipping TEXT DEFAULT 'Ask in outreach email',
    dropship_friendly TEXT DEFAULT 'Verify wholesale terms',
    shipping_notes TEXT DEFAULT '',
    catalog_formats TEXT DEFAULT 'CSV / XLSX',
    verified_signals_json TEXT NOT NULL DEFAULT '{}',
    notes TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'discovered',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, domain),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS supplier_seen_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'All',
    shown_at TEXT NOT NULL,
    UNIQUE(user_id, domain),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS supplier_catalog_runs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    supplier_name TEXT NOT NULL,
    file_name TEXT NOT NULL,
    total_uploaded_rows INTEGER NOT NULL DEFAULT 0,
    unique_rows_count INTEGER NOT NULL DEFAULT 0,
    ebay_matched_count INTEGER NOT NULL DEFAULT 0,
    profitable_count INTEGER NOT NULL DEFAULT 0,
    low_comp_winners_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'queued',
    progress_percent INTEGER NOT NULL DEFAULT 0,
    progress_message TEXT NOT NULL DEFAULT 'Initializing...',
    error_message TEXT,
    summary_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    completed_at TEXT,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS supplier_catalog_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    row_index INTEGER NOT NULL,
    sku TEXT DEFAULT '',
    title TEXT NOT NULL,
    brand TEXT DEFAULT '',
    upc TEXT DEFAULT '',
    category_name TEXT DEFAULT '',
    supplier_cost REAL NOT NULL DEFAULT 0.0,
    supplier_shipping REAL NOT NULL DEFAULT 0.0,
    landed_cost REAL NOT NULL DEFAULT 0.0,
    ebay_item_id TEXT DEFAULT '',
    ebay_match_title TEXT DEFAULT '',
    ebay_match_url TEXT DEFAULT '',
    ebay_image_url TEXT DEFAULT '',
    ebay_active_listings INTEGER,
    competition_level TEXT DEFAULT 'Pending',
    ebay_lowest_price REAL,
    ebay_median_price REAL,
    ebay_avg_price REAL,
    ebay_sold_qty INTEGER,
    demand_level TEXT DEFAULT 'Pending',
    recommended_list_price REAL,
    breakeven_price REAL,
    estimated_net_profit REAL,
    profit_margin_pct REAL,
    roi_pct REAL,
    opportunity_tier TEXT DEFAULT 'Pending eBay Sync',
    rank_score REAL NOT NULL DEFAULT -1.0,
    analyzed_status TEXT NOT NULL DEFAULT 'pending',
    profit_breakdown_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (run_id) REFERENCES supplier_catalog_runs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_research_user_created ON research_sessions(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_saved_user_created ON saved_products(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_winning_runs_user ON winning_discovery_runs(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_winning_history_user_item ON winning_discovery_history(user_id, ebay_item_id);
CREATE INDEX IF NOT EXISTS idx_winning_seen_user_item ON winning_discovery_seen(user_id, ebay_item_id);
CREATE INDEX IF NOT EXISTS idx_api_usage_user_date ON api_usage_logs(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ebay_deletion_processed ON ebay_deletion_logs(processed_at DESC);
CREATE INDEX IF NOT EXISTS idx_item_snapshots_item_time ON item_sales_snapshots(ebay_item_id, captured_at DESC);
CREATE INDEX IF NOT EXISTS idx_saved_suppliers_user ON saved_suppliers(user_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_supplier_seen_user ON supplier_seen_history(user_id, shown_at DESC);
CREATE INDEX IF NOT EXISTS idx_supplier_runs_user ON supplier_catalog_runs(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_supplier_items_rank ON supplier_catalog_items(run_id, rank_score DESC, row_index ASC);
CREATE INDEX IF NOT EXISTS idx_supplier_items_status ON supplier_catalog_items(run_id, analyzed_status, rank_score DESC);
"""


def init_db(db_path: Optional[str] = None) -> None:
    if db_path is None and is_postgres_configured():
        schema_file = BASE_DIR / "sql" / "schema_postgresql.sql"
        pg_sql = schema_file.read_text(encoding="utf-8") if schema_file.exists() else ""
        pg_extra = """
        CREATE TABLE IF NOT EXISTS api_cache (
            cache_key TEXT PRIMARY KEY,
            payload_json TEXT NOT NULL,
            source_name TEXT NOT NULL,
            expires_at DOUBLE PRECISION NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE TABLE IF NOT EXISTS ebay_deletion_logs (
            notification_id TEXT PRIMARY KEY,
            topic TEXT NOT NULL,
            subject_hash TEXT NOT NULL,
            event_date TEXT,
            publish_date TEXT,
            records_scrubbed INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'processed',
            processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_ebay_deletion_processed ON ebay_deletion_logs(processed_at DESC);
        CREATE TABLE IF NOT EXISTS item_sales_snapshots (
            id SERIAL PRIMARY KEY,
            ebay_item_id TEXT NOT NULL,
            seller_username TEXT,
            price_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            sold_qty INTEGER NOT NULL,
            captured_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_item_snapshots_item_time ON item_sales_snapshots(ebay_item_id, captured_at DESC);
        CREATE TABLE IF NOT EXISTS saved_suppliers (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            domain TEXT NOT NULL,
            name TEXT NOT NULL,
            website_url TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Home & Kitchen',
            emails_json TEXT NOT NULL DEFAULT '[]',
            phone TEXT DEFAULT '',
            contact_url TEXT DEFAULT '',
            wholesale_url TEXT DEFAULT '',
            dispatch_speed TEXT DEFAULT 'Verify via outreach',
            blind_shipping TEXT DEFAULT 'Ask in outreach email',
            dropship_friendly TEXT DEFAULT 'Verify wholesale terms',
            shipping_notes TEXT DEFAULT '',
            catalog_formats TEXT DEFAULT 'CSV / XLSX',
            verified_signals_json TEXT NOT NULL DEFAULT '{}',
            notes TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'discovered',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, domain)
        );
        CREATE TABLE IF NOT EXISTS supplier_seen_history (
            id SERIAL PRIMARY KEY,
            user_id TEXT NOT NULL,
            domain TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'All',
            shown_at TEXT NOT NULL,
            UNIQUE(user_id, domain)
        );
        CREATE TABLE IF NOT EXISTS supplier_catalog_runs (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            supplier_name TEXT NOT NULL,
            file_name TEXT NOT NULL,
            total_uploaded_rows INTEGER NOT NULL DEFAULT 0,
            unique_rows_count INTEGER NOT NULL DEFAULT 0,
            ebay_matched_count INTEGER NOT NULL DEFAULT 0,
            profitable_count INTEGER NOT NULL DEFAULT 0,
            low_comp_winners_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'queued',
            progress_percent INTEGER NOT NULL DEFAULT 0,
            progress_message TEXT NOT NULL DEFAULT 'Initializing...',
            error_message TEXT,
            summary_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            completed_at TEXT
        );
        CREATE TABLE IF NOT EXISTS supplier_catalog_items (
            id SERIAL PRIMARY KEY,
            run_id TEXT NOT NULL,
            row_index INTEGER NOT NULL,
            sku TEXT DEFAULT '',
            title TEXT NOT NULL,
            brand TEXT DEFAULT '',
            upc TEXT DEFAULT '',
            category_name TEXT DEFAULT '',
            supplier_cost DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            supplier_shipping DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            landed_cost DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            ebay_item_id TEXT DEFAULT '',
            ebay_match_title TEXT DEFAULT '',
            ebay_match_url TEXT DEFAULT '',
            ebay_image_url TEXT DEFAULT '',
            ebay_active_listings INTEGER,
            competition_level TEXT DEFAULT 'Pending',
            ebay_lowest_price DOUBLE PRECISION,
            ebay_median_price DOUBLE PRECISION,
            ebay_avg_price DOUBLE PRECISION,
            ebay_sold_qty INTEGER,
            demand_level TEXT DEFAULT 'Pending',
            recommended_list_price DOUBLE PRECISION,
            breakeven_price DOUBLE PRECISION,
            estimated_net_profit DOUBLE PRECISION,
            profit_margin_pct DOUBLE PRECISION,
            roi_pct DOUBLE PRECISION,
            opportunity_tier TEXT DEFAULT 'Pending eBay Sync',
            rank_score DOUBLE PRECISION NOT NULL DEFAULT -1.0,
            analyzed_status TEXT NOT NULL DEFAULT 'pending',
            profit_breakdown_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS idx_saved_suppliers_user ON saved_suppliers(user_id, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_supplier_seen_user ON supplier_seen_history(user_id, shown_at DESC);
        CREATE INDEX IF NOT EXISTS idx_supplier_runs_user ON supplier_catalog_runs(user_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_supplier_items_rank ON supplier_catalog_items(run_id, rank_score DESC, row_index ASC);
        CREATE INDEX IF NOT EXISTS idx_supplier_items_status ON supplier_catalog_items(run_id, analyzed_status, rank_score DESC);
        """
        with db_session(db_path) as conn:
            if pg_sql.strip():
                conn.executescript(pg_sql)
            conn.executescript(pg_extra)
        return

    with db_session(db_path) as conn:
        conn.executescript(SCHEMA_SQL)


def create_database_backup(db_path: Optional[str] = None) -> Dict[str, Any]:
    if db_path is None and is_postgres_configured():
        raise RuntimeError(
            "SQLite file backup is only for local SQLite mode. Use pg_dump for PostgreSQL backups."
        )
    src = Path(db_path or os.getenv("SQLITE_DB_PATH", SQLITE_DB_PATH))
    if not src.exists():
        raise FileNotFoundError("Database file does not exist yet.")
    backup_dir = DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dst = backup_dir / f"market_lens_backup_{ts}.db"
    shutil.copy2(src, dst)
    return {
        "backup_filename": dst.name,
        "backup_size_bytes": dst.stat().st_size,
        "created_at": utc_now_iso(),
    }


def row_to_dict(row: Optional[Any]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    return dict(row)


def rows_to_dicts(rows: List[Any]) -> List[Dict[str, Any]]:
    return [dict(r) for r in rows]

