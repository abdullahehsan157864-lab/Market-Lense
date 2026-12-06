"""
Market Lens — 100 Winning Products Automated Discovery Engine
Strictly scoped to: eBay USA (EBAY_US) -> Home & Kitchen ONLY.

Behavior:
1. User clicks a single "Search" button — zero keywords, categories, or manual filters required.
2. Rotates through a curated multi-subniche Home & Kitchen discovery matrix using official eBay APIs.
3. Checks eBay Marketplace Insights API (if approved/enabled) for verified >=15 sales in last 30 days.
4. If Marketplace Insights API is unavailable, uses official eBay Browse API active listings and
   honestly marks 30-day verified sales as Unavailable (NEVER fabricates 15+ sales!).
5. Removes duplicates (by ebay_item_id and normalized title fingerprint).
6. Excludes previously shown product IDs from the user's winning_discovery_history so consecutive
   searches surface fresh products.
7. If fewer than 100 qualifying products are found, returns the exact number found — NEVER pads
   with fake products.
"""
import hashlib
import json
import re
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

from backend.config import get_ebay_runtime_config
from backend.database import db_session, row_to_dict, rows_to_dicts, utc_now_iso
from backend.services.analytics_engine import enrich_product_list
from backend.services.ebay_auth import EbayCredentialsMissingError
from backend.services.ebay_client import EbayAPIClient, EbayAPIError, EbayScopeUnavailableError

# Automated Home & Kitchen sub-niche seed matrix (official EBAY_US Home & Kitchen category IDs)
HOME_KITCHEN_DISCOVERY_SEEDS: List[Tuple[str, str]] = [
    ("stainless steel kitchen organizer", "43510"),
    ("air fryer silicone liners", "20667"),
    ("cast iron skillet cookware", "20628"),
    ("glass food storage containers", "43510"),
    ("espresso coffee grinder", "20670"),
    ("nonstick baking sheet set", "25464"),
    ("bamboo drawer organizer kitchen", "43510"),
    ("electric kettle gooseneck", "20667"),
    ("chef knife set stainless", "20648"),
    ("insulated tumbler stainless steel", "20650"),
    ("microfiber bed sheet set", "20444"),
    ("bathroom shower caddy organizer", "26677"),
    ("under sink kitchen organizer", "43502"),
    ("garlic press vegetable chopper", "20635"),
    ("ceramic dinnerware set", "20637"),
    ("silicone cooking utensils set", "20635"),
    ("led under cabinet kitchen light", "20697"),
    ("memory foam bath mat", "26677"),
    ("spice rack organizer countertop", "43510"),
    ("cordless stick vacuum cleaner", "115993"),
]


def _title_fingerprint(title: str) -> str:
    tokens = re.findall(r"[a-z0-9]+", title.lower())
    core = " ".join(sorted(set(tokens[:8])))
    return hashlib.md5(core.encode("utf-8")).hexdigest()


def get_previously_displayed_ids(user_id: str, limit: int = 1000) -> Set[str]:
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT ebay_item_id FROM winning_discovery_history
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()
    return {r["ebay_item_id"] for r in rows}


def create_discovery_run(user_id: str, min_verified_sales_30d: int = 15, target_count: int = 100) -> str:
    run_id = str(uuid.uuid4())
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO winning_discovery_runs
                (id, user_id, status, progress_percent, progress_message, target_count,
                 qualifying_count, min_verified_sales_30d, verified_sales_available,
                 data_source, results_json, created_at)
            VALUES (?, ?, 'queued', 0, 'Queued automated Home & Kitchen discovery...', ?, 0, ?, 0, ?, '[]', ?)
            """,
            (
                run_id,
                user_id,
                target_count,
                min_verified_sales_30d,
                "eBay Official APIs (EBAY_US Home & Kitchen)",
                utc_now_iso(),
            ),
        )
    return run_id


def _update_run_progress(
    run_id: str,
    status: str,
    progress_percent: int,
    message: str,
    **extra_fields: Any,
) -> None:
    fields = {"status": status, "progress_percent": progress_percent, "progress_message": message}
    fields.update(extra_fields)
    assignments = ", ".join(f"{k} = ?" for k in fields.keys())
    values = list(fields.values()) + [run_id]
    with db_session() as conn:
        conn.execute(f"UPDATE winning_discovery_runs SET {assignments} WHERE id = ?", values)


def deduplicate_and_filter_products(
    candidates: List[Dict[str, Any]],
    excluded_ids: Set[str],
    min_verified_sales_30d: int,
    verified_sales_available: bool,
    target_count: int = 100,
) -> List[Dict[str, Any]]:
    """
    Pure, testable deduplication, history-exclusion, qualification, and ranking pipeline.
    - Removes duplicate ebay_item_id and near-duplicate titles.
    - Excludes IDs already shown in previous searches for this user.
    - When verified_sales_available is True, strictly enforces verified_sales_30d >= min_verified_sales_30d.
    - Never invents missing sales or pads fewer than target_count results.
    """
    seen_ids: Set[str] = set()
    seen_fps: Set[str] = set()
    qualified: List[Dict[str, Any]] = []

    for item in candidates:
        eid = str(item.get("ebay_item_id", "")).strip()
        if not eid or eid in excluded_ids or eid in seen_ids:
            continue
        fp = _title_fingerprint(item.get("title", ""))
        if fp in seen_fps:
            continue

        if verified_sales_available:
            v_sales = item.get("verified_sales_30d")
            if v_sales is None or int(v_sales) < min_verified_sales_30d:
                continue

        seen_ids.add(eid)
        seen_fps.add(fp)
        qualified.append(item)

    qualified.sort(
        key=lambda p: (
            p.get("verified_sales_30d") if p.get("verified_sales_30d") is not None else -1,
            float(p.get("opportunity_score") or 0.0),
            float(p.get("seller_feedback_percent") or 0.0),
        ),
        reverse=True,
    )
    return qualified[:target_count]


async def execute_winning_products_run(
    run_id: str,
    user_id: str,
    ebay_client: Optional[EbayAPIClient] = None,
    fee_settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Execute the automated 100 Winning Products research job against official eBay APIs."""
    client = ebay_client or EbayAPIClient()
    excluded_ids = get_previously_displayed_ids(user_id)

    # Rotate seed order based on number of past runs so consecutive runs explore different sub-niches first
    with db_session() as conn:
        past_runs = conn.execute(
            "SELECT COUNT(*) AS cnt FROM winning_discovery_runs WHERE user_id = ?",
            (user_id,),
        ).fetchone()["cnt"]
    rotation = (past_runs * 3) % len(HOME_KITCHEN_DISCOVERY_SEEDS)
    ordered_seeds = HOME_KITCHEN_DISCOVERY_SEEDS[rotation:] + HOME_KITCHEN_DISCOVERY_SEEDS[:rotation]

    _update_run_progress(run_id, "running", 5, "Connecting to official eBay USA Home & Kitchen APIs...")

    if not client.auth.is_configured:
        err_msg = (
            "Official eBay API credentials are not configured. Set EBAY_CLIENT_ID and EBAY_CLIENT_SECRET "
            "in your .env file to run live automated 100 Winning Products discovery. Market Lens never "
            "displays fabricated or static sample products as live search results."
        )
        _update_run_progress(
            run_id,
            "failed",
            100,
            "Awaiting official eBay API credentials.",
            error_message=err_msg,
            completed_at=utc_now_iso(),
        )
        return get_discovery_run(run_id, user_id)

    collected: List[Dict[str, Any]] = []
    verified_sales_map: Dict[str, int] = {}
    verified_sales_available = False
    insights_checked = False
    data_sources_used: Set[str] = set()

    insights_enabled = get_ebay_runtime_config()["enable_marketplace_insights"]
    total_seeds = len(ordered_seeds)
    try:
        for idx, (seed_query, cat_id) in enumerate(ordered_seeds):
            pct = min(90, 10 + int(((idx + 1) / total_seeds) * 75))
            _update_run_progress(
                run_id,
                "running",
                pct,
                f"Researching eBay USA Home & Kitchen sub-niche {idx + 1}/{total_seeds}: {seed_query}...",
            )

            # 1. Try Marketplace Insights API once/per-seed if enabled for verified 30-day sales
            if insights_enabled and (not insights_checked or verified_sales_available):
                insights_checked = True
                try:
                    sold_res = await client.search_verified_sold_items(
                        query=seed_query, category_id=cat_id, limit=50, user_id=user_id
                    )
                    verified_sales_available = True
                    data_sources_used.add("eBay Marketplace Insights API v1_beta")
                    for s_item in sold_res.get("items", []):
                        sid = str(s_item.get("itemId", ""))
                        qty = s_item.get("totalSoldQuantity")
                        if sid and qty is not None:
                            verified_sales_map[sid] = int(qty)
                except EbayScopeUnavailableError:
                    verified_sales_available = False

            # 2. Fetch active listings from official eBay Browse API v1
            browse_res = await client.search_active_home_kitchen(
                query=seed_query,
                category_id=cat_id,
                condition="NEW",
                limit=25,
                user_id=user_id,
            )
            data_sources_used.add("eBay Browse API v1")
            enriched_batch = enrich_product_list(
                items=browse_res["items"],
                total_marketplace_matches=browse_res["total_marketplace_matches"],
                verified_sales_map=verified_sales_map,
                fee_settings=fee_settings,
            )
            collected.extend(enriched_batch["products"])

            # Early stop once we have plenty of fresh candidates
            unique_fresh = deduplicate_and_filter_products(
                collected,
                excluded_ids=excluded_ids,
                min_verified_sales_30d=15,
                verified_sales_available=verified_sales_available,
                target_count=100,
            )
            if len(unique_fresh) >= 100:
                break

        final_products = deduplicate_and_filter_products(
            collected,
            excluded_ids=excluded_ids,
            min_verified_sales_30d=15,
            verified_sales_available=verified_sales_available,
            target_count=100,
        )

        # Record displayed IDs in user's discovery history to prevent repetition across consecutive searches
        now = utc_now_iso()
        with db_session() as conn:
            for prod in final_products:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO winning_discovery_history (user_id, run_id, ebay_item_id, displayed_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (user_id, run_id, prod["ebay_item_id"], now),
                )

        source_str = " + ".join(sorted(data_sources_used)) or "eBay Browse API v1"
        note_msg = (
            f"Discovered {len(final_products)} qualifying Home & Kitchen products with verified 30-day sales."
            if verified_sales_available
            else (
                f"Discovered {len(final_products)} fresh Home & Kitchen products via eBay Browse API. "
                "30-day verified sales are marked Unavailable (requires Marketplace Insights API approval)."
            )
        )

        _update_run_progress(
            run_id,
            "completed",
            100,
            note_msg,
            qualifying_count=len(final_products),
            verified_sales_available=1 if verified_sales_available else 0,
            data_source=source_str,
            results_json=json.dumps(final_products),
            completed_at=now,
        )
    except (EbayCredentialsMissingError, EbayAPIError) as exc:
        _update_run_progress(
            run_id,
            "failed",
            100,
            f"eBay API error: {exc}",
            error_message=str(exc),
            completed_at=utc_now_iso(),
        )
    except Exception as exc:
        _update_run_progress(
            run_id,
            "failed",
            100,
            f"Unexpected discovery error: {exc}",
            error_message=str(exc),
            completed_at=utc_now_iso(),
        )

    return get_discovery_run(run_id, user_id)


def get_discovery_run(run_id: str, user_id: str) -> Optional[Dict[str, Any]]:
    with db_session() as conn:
        row = row_to_dict(
            conn.execute(
                "SELECT * FROM winning_discovery_runs WHERE id = ? AND user_id = ?",
                (run_id, user_id),
            ).fetchone()
        )
    if not row:
        return None
    row["results"] = json.loads(row.pop("results_json", "[]"))
    row["verified_sales_available"] = bool(row["verified_sales_available"])
    return row


def list_discovery_runs(user_id: str, limit: int = 20) -> List[Dict[str, Any]]:
    with db_session() as conn:
        rows = rows_to_dicts(
            conn.execute(
                """
                SELECT id, status, progress_percent, progress_message, target_count,
                       qualifying_count, min_verified_sales_30d, verified_sales_available,
                       data_source, error_message, created_at, completed_at
                FROM winning_discovery_runs
                WHERE user_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        )
    for r in rows:
        r["verified_sales_available"] = bool(r["verified_sales_available"])
    return rows
