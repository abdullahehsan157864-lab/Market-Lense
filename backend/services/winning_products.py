"""
Market Lens â€” 100 Winning Products Automated Discovery Engine
Supports ALL eBay USA (EBAY_US) Categories & Subcategories (with Home & Kitchen as default):
1. User selects Category -> Subcategory (or All Categories) and clicks Search.
2. Rotates through curated sub-niche discovery seeds via official eBay Browse API v1.
3. Checks eBay Marketplace Insights API (if approved/enabled) for >= 15 verified sales strictly
   within the last 30 days (verifying `lastSoldDate` <= 30 days).
4. Enriches top items with Browse `getItem` (`estimatedSoldQuantity` lifetime sold & `brand`) while
   strictly separating lifetime sold from last-30-days verified sales.
5. Filters out Private Label listings when `exclude_private_label=True`.
6. Removes duplicates and excludes ALL previously shown IDs, saved products, and previously seen
   title fingerprints so consecutive runs always discover fresh items.
7. Never fabricates missing 30-day sales or pads fewer than 100 results.
"""
import asyncio
import hashlib
import json
import re
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

from backend.config import SALES_WINDOWS, get_ebay_runtime_config, DEFAULT_MIN_VERIFIED_SALES_30D, DEFAULT_WINNING_TARGET_COUNT
from backend.database import db_session, row_to_dict, rows_to_dicts, utc_now_iso
from backend.services.analytics_engine import enrich_product_list
from backend.services.apify_sold import ApifySoldService, search_third_party_sold_items
from backend.services.category_catalog import get_seeds_for_selection, resolve_category_label
from backend.services.ebay_auth import EbayCredentialsMissingError
from backend.services.ebay_client import EbayAPIClient, EbayAPIError, EbayScopeUnavailableError
from backend.services.ebay_marketplace import EbayMarketplaceService
from backend.services.private_label import annotate_and_filter_private_label
from backend.services.rapidapi_sold import (
    RapidApiSoldService,
    aggregate_sold_records_to_windows,
)
from backend.services.sales_velocity import apply_sales_velocity_to_list

# Kept for backwards compatibility with imports/tests
HOME_KITCHEN_DISCOVERY_SEEDS: List[Tuple[str, str]] = get_seeds_for_selection("11700", None)


def _title_fingerprint(title: str) -> str:
    tokens = re.findall(r"[a-z0-9]+", (title or "").lower())
    core = " ".join(sorted(set(tokens[:8])))
    return hashlib.md5(core.encode("utf-8")).hexdigest()


def ensure_global_seen_table() -> None:
    """Create permanent global Winning Products memory table for older DBs (safe, idempotent)."""
    with db_session() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS winning_discovery_seen (
                user_id TEXT NOT NULL,
                ebay_item_id TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                source_run_id TEXT DEFAULT '',
                source_category_label TEXT DEFAULT '',
                title_fingerprint TEXT DEFAULT '',
                title TEXT DEFAULT '',
                PRIMARY KEY (user_id, ebay_item_id)
            )
        """)


def get_previously_displayed_ids(user_id: str) -> Set[str]:
    """Return ALL item IDs already discovered in Winning Products (global permanent memory) + saved items."""
    ensure_global_seen_table()
    ids: Set[str] = set()
    with db_session() as conn:
        # Backfill global seen table from legacy per-run history (one-time safe merge).
        conn.execute("""
            INSERT OR IGNORE INTO winning_discovery_seen
                (user_id, ebay_item_id, first_seen_at, last_seen_at, source_run_id, source_category_label, title_fingerprint, title)
            SELECT user_id, ebay_item_id, MIN(displayed_at), MAX(displayed_at), MIN(run_id), '', '', ''
            FROM winning_discovery_history
            WHERE user_id = ?
            GROUP BY user_id, ebay_item_id
        """, (user_id,))
        seen_rows = conn.execute(
            "SELECT ebay_item_id FROM winning_discovery_seen WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        hist_rows = conn.execute(
            "SELECT ebay_item_id FROM winning_discovery_history WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        saved_rows = conn.execute(
            "SELECT ebay_item_id FROM saved_products WHERE user_id = ?",
            (user_id,),
        ).fetchall()
    for rows in (seen_rows, hist_rows, saved_rows):
        for r in rows:
            if r["ebay_item_id"]:
                ids.add(str(r["ebay_item_id"]))
    return ids


def get_previously_displayed_fingerprints(user_id: str, max_runs: int = 25) -> Set[str]:
    """Collect title fingerprints from global seen memory, saved products, and recent runs (anti-duplicate)."""
    ensure_global_seen_table()
    fps: Set[str] = set()
    with db_session() as conn:
        seen_rows = conn.execute(
            "SELECT title_fingerprint, title FROM winning_discovery_seen WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        saved_rows = conn.execute(
            "SELECT product_snapshot_json FROM saved_products WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        run_rows = conn.execute(
            """
            SELECT results_json FROM winning_discovery_runs
            WHERE user_id = ? AND status = 'completed'
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (user_id, max_runs),
        ).fetchall()

    for r in seen_rows:
        try:
            fp = (r["title_fingerprint"] or "").strip()
            if fp:
                fps.add(fp)
            elif r["title"]:
                fps.add(_title_fingerprint(r["title"]))
        except Exception:
            pass
    for r in saved_rows:
        try:
            snap = json.loads(r["product_snapshot_json"] or "{}")
            if snap.get("title"):
                fps.add(_title_fingerprint(snap["title"]))
        except Exception:
            pass
    for r in run_rows:
        try:
            items = json.loads(r["results_json"] or "[]")
            for it in items:
                if it.get("title"):
                    fps.add(_title_fingerprint(it["title"]))
        except Exception:
            pass
    return fps


def create_discovery_run(
    user_id: str,
    min_verified_sales_30d: int = DEFAULT_MIN_VERIFIED_SALES_30D,
    target_count: int = DEFAULT_WINNING_TARGET_COUNT,
    category_label: str = "Home & Garden (Home & Kitchen)",
) -> str:
    run_id = str(uuid.uuid4())
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO winning_discovery_runs
                (id, user_id, status, progress_percent, progress_message, target_count,
                 qualifying_count, min_verified_sales_30d, verified_sales_available,
                 data_source, results_json, created_at)
            VALUES (?, ?, 'queued', 0, ?, ?, 0, ?, 0, ?, '[]', ?)
            """,
            (
                run_id,
                user_id,
                f"Queued winning discovery ({category_label})...",
                target_count,
                min_verified_sales_30d,
                f"eBay Official APIs (EBAY_US â€¢ {category_label})",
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


def _clamp_score(value: float) -> float:
    return round(max(0.0, min(100.0, value)), 1)


def _compute_winning_scores(item: Dict[str, Any], verified_sales_available: bool) -> Dict[str, Any]:
    active = int(item.get("active_listings_count") or 0)
    verified_30d = item.get("verified_sales_30d")
    lifetime_sold = item.get("total_listing_sold_qty")
    price = float(item.get("price_usd") or 0.0)
    est_profit = float(item.get("estimated_unit_profit") or 0.0)

    # Competition score: higher = lower competition (better).
    if active <= 0:
        competition_score = 50.0
    elif active <= 10:
        competition_score = 98.0
    elif active <= 25:
        competition_score = 90.0
    elif active <= 60:
        competition_score = 75.0
    elif active <= 120:
        competition_score = 58.0
    elif active <= 250:
        competition_score = 40.0
    elif active <= 500:
        competition_score = 22.0
    else:
        competition_score = 10.0

    # Demand score: verified 30-day sales preferred; lifetime sold is an estimated indicator only.
    demand_source = "Unavailable"
    demand_score = 0.0
    sales_signal = None
    if verified_30d is not None:
        v = max(0, int(verified_30d))
        sales_signal = v
        demand_source = "Verified 30-Day Sales (eBay Marketplace Insights/verified source)"
        if v >= 100:
            demand_score = 99.0
        elif v >= 50:
            demand_score = 92.0
        elif v >= 25:
            demand_score = 82.0
        elif v >= 15:
            demand_score = 72.0
        elif v >= 5:
            demand_score = 45.0
        else:
            demand_score = 18.0
    elif lifetime_sold is not None:
        ls = max(0, int(lifetime_sold))
        sales_signal = ls
        demand_source = "Estimated Indicator (eBay Browse getItem lifetime sold qty; not 30-day verified)"
        if ls >= 500:
            demand_score = 88.0
        elif ls >= 200:
            demand_score = 78.0
        elif ls >= 100:
            demand_score = 68.0
        elif ls >= 50:
            demand_score = 58.0
        elif ls >= 15:
            demand_score = 45.0
        elif ls > 0:
            demand_score = 25.0
        else:
            demand_score = 5.0

    # Sales-to-competition ratio (transparent, uses available sales signal only).
    ratio = None
    if sales_signal is not None and active > 0:
        ratio = round(sales_signal / active, 4)

    # Profit potential score (estimated; uses existing calculated unit profit only).
    margin_pct = (est_profit / price * 100.0) if price > 0 else 0.0
    if est_profit <= 0:
        profit_potential_score = 10.0
        profit_potential_label = "Low"
    elif margin_pct >= 35 and est_profit >= 12:
        profit_potential_score = 92.0
        profit_potential_label = "High"
    elif margin_pct >= 20 and est_profit >= 7:
        profit_potential_score = 74.0
        profit_potential_label = "Good"
    elif margin_pct >= 10 and est_profit >= 3:
        profit_potential_score = 52.0
        profit_potential_label = "Moderate"
    else:
        profit_potential_score = 28.0
        profit_potential_label = "Thin"

    # Composite winning score favors high demand + low competition + profit.
    winning_score = _clamp_score((demand_score * 0.45) + (competition_score * 0.35) + (profit_potential_score * 0.20))
    return {
        "demand_score": _clamp_score(demand_score),
        "demand_score_source": demand_source,
        "competition_score": _clamp_score(competition_score),
        "sales_to_competition_ratio": ratio,
        "profit_potential_score": _clamp_score(profit_potential_score),
        "profit_potential_label": profit_potential_label,
        "winning_score": winning_score,
        "winning_score_breakdown": {
            "demand_45pct": _clamp_score(demand_score),
            "low_competition_35pct": _clamp_score(competition_score),
            "profit_potential_20pct": _clamp_score(profit_potential_score),
        },
        "sales_eligibility": {
            "minimum_verified_sales_30d": None,  # filled by caller
            "verified_sales_30d": verified_30d,
            "verified_sales_available": verified_sales_available,
            "meets_30d_verified_minimum": (verified_30d is not None and verified_30d >= 0),
        },
    }


def annotate_winning_product(item: Dict[str, Any], verified_sales_available: bool, min_verified_sales_30d: int) -> Dict[str, Any]:
    enriched = dict(item)
    scores = _compute_winning_scores(enriched, verified_sales_available=verified_sales_available)
    scores["sales_eligibility"]["minimum_verified_sales_30d"] = int(min_verified_sales_30d)
    scores["sales_eligibility"]["meets_30d_verified_minimum"] = bool(
        verified_sales_available and enriched.get("verified_sales_30d") is not None and int(enriched.get("verified_sales_30d") or 0) >= int(min_verified_sales_30d)
    )
    enriched.update(scores)
    # Human-friendly sales indicator label (never fabricated).
    if enriched.get("verified_sales_30d") is not None:
        enriched["sales_indicator_label"] = f"{int(enriched['verified_sales_30d'])} verified (30d)"
        enriched["sales_indicator_source"] = "Verified 30-day sales"
    elif enriched.get("total_listing_sold_qty") is not None:
        enriched["sales_indicator_label"] = f"{int(enriched['total_listing_sold_qty'])} lifetime sold (30d unverified)"
        enriched["sales_indicator_source"] = "Estimated indicator / lifetime sold (not 30-day verified)"
    else:
        enriched["sales_indicator_label"] = "Unavailable"
        enriched["sales_indicator_source"] = "Unavailable"
    return enriched


def deduplicate_and_filter_products(
    candidates: List[Dict[str, Any]],
    excluded_ids: Set[str],
    min_verified_sales_30d: int,
    verified_sales_available: bool,
    target_count: int = DEFAULT_WINNING_TARGET_COUNT,
    exclude_private_label: bool = True,
    excluded_fingerprints: Optional[Set[str]] = None,
    strict_30d_sales: bool = False,
    require_positive_sales: bool = False,
    min_lifetime_sold: int = 0,
) -> List[Dict[str, Any]]:
    """
    Pure, testable deduplication, history/saved exclusion, private-label exclusion, and 30d ranking pipeline.
    - Removes duplicate ebay_item_id and near-duplicate titles (including across past runs/saved items).
    - Excludes IDs already shown in previous searches OR saved by this user.
    - Excludes Private Label listings when exclude_private_label is True.
    - When verified_sales_available is True, strictly enforces verified_sales_30d >= min_verified_sales_30d.
    - When require_positive_sales is True (and verified_sales_available is False), drops 0-sale listings so
      brand-new 1-day-old unsold items never appear as Winning Products.
    - When strict_30d_sales is True and verified_sales_available is False, returns [] rather than returning unverified items.
    """
    if strict_30d_sales and not verified_sales_available:
        return []

    filtered_pl, _ = annotate_and_filter_private_label(
        candidates,
        exclude_private_label=exclude_private_label,
    )

    # Exclude exact seen/saved IDs globally. Also exclude title fingerprints that match
    # previously discovered/saved products (prevents same product resurfacing under new item IDs).
    # Within-run dedupe also uses fingerprints to avoid duplicate entries in the same result set.
    seen_ids: Set[str] = set()
    seen_fps: Set[str] = set(excluded_fingerprints or set())
    qualified: List[Dict[str, Any]] = []

    for item in filtered_pl:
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
        elif require_positive_sales:
            lt_sold = int(item.get("total_listing_sold_qty") or 0)
            delta_sold = int(item.get("tracked_delta_qty") or 0)
            v_sold = int(item.get("verified_sales_30d") or 0)
            min_floor = max(1, int(min_lifetime_sold or 0))
            if lt_sold < min_floor and delta_sold <= 0 and v_sold <= 0:
                continue

        seen_ids.add(eid)
        seen_fps.add(fp)
        qualified.append(annotate_winning_product(item, verified_sales_available=verified_sales_available, min_verified_sales_30d=min_verified_sales_30d))

    qualified.sort(
        key=lambda p: (
            float(p.get("winning_score") or 0.0),
            float(p.get("demand_score") or 0.0),
            float(p.get("competition_score") or 0.0),
            int(p.get("verified_sales_30d") or -1),
            int(p.get("total_listing_sold_qty") or -1),
            float(p.get("profit_potential_score") or 0.0),
        ),
        reverse=True,
    )
    return qualified[:target_count]


async def execute_winning_products_run(
    run_id: str,
    user_id: str,
    ebay_client: Optional[EbayAPIClient] = None,
    fee_settings: Optional[Dict[str, Any]] = None,
    category_id: Optional[str] = "11700",
    subcategory_id: Optional[str] = None,
    min_verified_sales_30d: int = DEFAULT_MIN_VERIFIED_SALES_30D,
    exclude_private_label: bool = True,
    strict_30d_sales: bool = False,
) -> Dict[str, Any]:
    """Execute automated 100 Winning Products research across the chosen Category & Subcategory."""
    marketplace = EbayMarketplaceService()
    category_label = resolve_category_label(category_id, subcategory_id)
    excluded_ids = get_previously_displayed_ids(user_id)
    excluded_fps = get_previously_displayed_fingerprints(user_id)

    seeds = get_seeds_for_selection(category_id, subcategory_id)
    with db_session() as conn:
        past_runs = conn.execute(
            "SELECT COUNT(*) AS cnt FROM winning_discovery_runs WHERE user_id = ?",
            (user_id,),
        ).fetchone()["cnt"]
    rotation = (past_runs * 5) % max(1, len(seeds))
    rotated = seeds[rotation:] + seeds[:rotation]
    # Round-robin across subcategories so consecutive searches span diverse niches
    by_cat: Dict[str, List[Tuple[str, str]]] = {}
    for s_pair in rotated:
        by_cat.setdefault(s_pair[1], []).append(s_pair)
    ordered_seeds: List[Tuple[str, str]] = []
    while any(by_cat.values()):
        for cid_k in list(by_cat.keys()):
            if by_cat[cid_k]:
                ordered_seeds.append(by_cat[cid_k].pop(0))
    browse_offset = ((max(0, past_runs - 1) // max(1, len(seeds))) * 50) % 150

    _update_run_progress(run_id, "running", 5, f"Connecting to eBay USA APIs ({category_label})...")

    if not marketplace.auth.is_configured:
        err_msg = (
            "Official eBay API credentials are not configured. Set EBAY_CLIENT_ID and EBAY_CLIENT_SECRET "
            "in Render Environment or Settings to run live 100 Winning Products discovery."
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
    last_sold_map: Dict[str, str] = {}
    verified_sales_available = False
    insights_checked = False
    data_sources_used: Set[str] = set()

    insights_enabled = get_ebay_runtime_config()["enable_marketplace_insights"]
    apify_svc = ApifySoldService()
    rapid_svc = RapidApiSoldService()
    rapid_sales_by_window: Dict[str, Dict[str, int]] = {}
    rapid_last_sold: Dict[str, str] = {}
    rapid_source_name: Optional[str] = None
    third_party_error: Optional[str] = None
    total_seeds = len(ordered_seeds)
    try:
        for idx, (seed_query, cat_id) in enumerate(ordered_seeds):
            pct = min(82, 10 + int(((idx + 1) / max(1, total_seeds)) * 68))
            _update_run_progress(
                run_id,
                "running",
                pct,
                f"Scanning {category_label} ({idx + 1}/{total_seeds}): {seed_query}...",
            )

            # 1. Check Marketplace Insights strictly within last 30 days (`lastSoldDate <= 30d`)
            if insights_enabled and (not insights_checked or verified_sales_available):
                insights_checked = True
                try:
                    sold_res = await marketplace.search_marketplace_insights(
                        query=seed_query,
                        category_id=cat_id,
                        days_window=30,
                        limit=50,
                        user_id=user_id,
                    )
                    verified_sales_available = True
                    data_sources_used.add("eBay Marketplace Insights v1_beta (30d Window)")
                    for s_item in sold_res.get("items", []):
                        sid = str(s_item.get("itemId", ""))
                        qty = s_item.get("totalSoldQuantity")
                        if sid and qty is not None:
                            verified_sales_map[sid] = int(qty)
                            if s_item.get("lastSoldDate"):
                                last_sold_map[sid] = str(s_item["lastSoldDate"])
                except EbayScopeUnavailableError:
                    verified_sales_available = False

            if strict_30d_sales and not verified_sales_available and not apify_svc.is_configured and not rapid_svc.is_configured:
                break

            # 2. Fetch active Browse API listings for selected Category/Subcategory
            browse_res = await marketplace.search_browse(
                query=seed_query,
                category_id=cat_id,
                condition="NEW",
                limit=50,
                offset=browse_offset if idx < 4 else 0,
                user_id=user_id,
            )
            data_sources_used.add("eBay Browse API v1")

            # 2B. If Marketplace Insights is disabled, enrich from Apify (or RapidAPI if enabled)
            if not insights_enabled and (apify_svc.is_configured or (rapid_svc.is_configured and rapid_svc.cfg.get("allow_winning_runs"))) and browse_res["items"]:
                r_sold = await search_third_party_sold_items(
                    query=seed_query,
                    category_id=cat_id,
                    max_results=80,
                    for_winning_run=True,
                )
                if (r_sold or {}).get("error"):
                    third_party_error = (r_sold or {})["error"]
                r_items = (r_sold or {}).get("items") or []
                if r_items:
                    agg = aggregate_sold_records_to_windows(
                        sold_records=r_items,
                        active_listings=browse_res["items"],
                        windows=SALES_WINDOWS,
                    )
                    rapid_source_name = (r_sold or {}).get("source") or "Third-Party Sold API"
                    data_sources_used.add(rapid_source_name)
                    for eid, win_map in agg["by_item_window"].items():
                        rapid_sales_by_window[eid] = win_map
                        if int(win_map.get("30") or 0) > 0:
                            verified_sales_map[eid] = int(win_map["30"])
                    rapid_last_sold.update(agg["by_item_last_sold"])
                    if verified_sales_map:
                        verified_sales_available = True

            enriched_batch = enrich_product_list(
                items=browse_res["items"],
                total_marketplace_matches=browse_res["total_marketplace_matches"],
                verified_sales_map=verified_sales_map,
                fee_settings=fee_settings,
            )
            for prod in enriched_batch["products"]:
                eid = prod.get("ebay_item_id")
                if eid in last_sold_map:
                    prod["last_sold_date"] = last_sold_map[eid]
                elif eid in rapid_last_sold:
                    prod["last_sold_date"] = rapid_last_sold[eid]
                if eid in rapid_sales_by_window:
                    prod["sales_by_window"] = rapid_sales_by_window[eid]
                    if rapid_source_name and eid in verified_sales_map:
                        prod["sales_data_source"] = rapid_source_name
                        prod["sales_data_status"] = f"Live ({rapid_source_name})"
            collected.extend(enriched_batch["products"])

            unique_fresh = deduplicate_and_filter_products(
                collected,
                excluded_ids=excluded_ids,
                min_verified_sales_30d=min_verified_sales_30d,
                verified_sales_available=verified_sales_available,
                target_count=180,
                exclude_private_label=exclude_private_label,
                excluded_fingerprints=excluded_fps,
                strict_30d_sales=strict_30d_sales,
            )
            if len(unique_fresh) >= 180 or (idx >= 5 and len(unique_fresh) >= 120):
                break

        # 3. Enrich non-excluded candidate pool with Browse getItems / getItem (`estimatedSoldQuantity` & `brand`)
        pre_ranked: List[Dict[str, Any]] = []
        if collected and not (strict_30d_sales and not verified_sales_available):
            _update_run_progress(
                run_id,
                "running",
                88,
                f"Checking brand/private-label signals & lifetime getItem details for {category_label}...",
            )
            pre_ranked = deduplicate_and_filter_products(
                collected,
                excluded_ids=excluded_ids,
                min_verified_sales_30d=min_verified_sales_30d,
                verified_sales_available=verified_sales_available,
                target_count=160,
                exclude_private_label=exclude_private_label,
                excluded_fingerprints=excluded_fps,
                strict_30d_sales=strict_30d_sales,
            )
            has_sold = await marketplace.enrich_items_details(pre_ranked, max_items=100, user_id=user_id)
            if has_sold:
                data_sources_used.add("eBay Browse getItem v1 (Live Sold Qty)")

            # If fewer than 25 qualifying items found yet and more un-checked candidates remain, enrich next batch
            min_sales_floor = max(1, int(min_verified_sales_30d or 50))
            checked_positive = sum(1 for p in pre_ranked if int(p.get("total_listing_sold_qty") or 0) >= min_sales_floor)
            if checked_positive < 25 and len(pre_ranked) > 100:
                remaining_pool = [p for p in pre_ranked[100:] if p.get("total_listing_sold_qty") is None][:60]
                if remaining_pool:
                    if await marketplace.enrich_items_details(remaining_pool, max_items=60, user_id=user_id):
                        data_sources_used.add("eBay Browse getItem v1 (Live Sold Qty)")

        min_sales_floor = max(1, int(min_verified_sales_30d or 50))
        source_pool = pre_ranked if pre_ranked else collected
        source_pool = apply_sales_velocity_to_list(source_pool, record_snapshot=False)
        final_products = deduplicate_and_filter_products(
            source_pool,
            excluded_ids=excluded_ids,
            min_verified_sales_30d=min_verified_sales_30d,
            verified_sales_available=verified_sales_available,
            target_count=100,
            exclude_private_label=exclude_private_label,
            excluded_fingerprints=excluded_fps,
            strict_30d_sales=strict_30d_sales,
            require_positive_sales=True,
            min_lifetime_sold=min_sales_floor,
        )
        final_products = apply_sales_velocity_to_list(final_products, record_snapshot=True)

        # Record displayed IDs in permanent global memory so future runs (any category/keyword) never re-show them.
        now = utc_now_iso()
        ensure_global_seen_table()
        with db_session() as conn:
            for prod in final_products:
                eid = str(prod.get("ebay_item_id") or "").strip()
                if not eid:
                    continue
                title = str(prod.get("title") or "")
                fp = _title_fingerprint(title)
                conn.execute(
                    """
                    INSERT OR IGNORE INTO winning_discovery_history (user_id, run_id, ebay_item_id, displayed_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (user_id, run_id, eid, now),
                )
                conn.execute(
                    """
                    INSERT INTO winning_discovery_seen
                        (user_id, ebay_item_id, first_seen_at, last_seen_at, source_run_id, source_category_label, title_fingerprint, title)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, ebay_item_id) DO UPDATE SET
                        last_seen_at = excluded.last_seen_at,
                        source_run_id = excluded.source_run_id,
                        source_category_label = CASE
                            WHEN winning_discovery_seen.source_category_label = '' THEN excluded.source_category_label
                            ELSE winning_discovery_seen.source_category_label
                        END,
                        title_fingerprint = CASE
                            WHEN winning_discovery_seen.title_fingerprint = '' THEN excluded.title_fingerprint
                            ELSE winning_discovery_seen.title_fingerprint
                        END,
                        title = CASE
                            WHEN winning_discovery_seen.title = '' THEN excluded.title
                            ELSE winning_discovery_seen.title
                        END
                    """,
                    (user_id, eid, now, now, run_id, category_label, fp, title[:300]),
                )

        source_str = " + ".join(sorted(data_sources_used)) or "eBay Browse API v1"
        pl_label = "Private Label excluded" if exclude_private_label else "All brands included"
        if strict_30d_sales and not verified_sales_available:
            if third_party_error:
                note_msg = (
                    f"Strict 30-day >= {min_verified_sales_30d} sales mode could not fetch sold dates because the third-party API returned an error: {third_party_error}. "
                    "0 unverified items were returned."
                )
            else:
                note_msg = (
                    f"Strict 30-day >= {min_verified_sales_30d} sales mode is enabled, and no active listings matched >= {min_verified_sales_30d} verified 30d sales "
                    "(eBay Marketplace Insights API requires partner approval; Apify/RapidAPI returned no qualifying 30d matches)."
                )
        elif verified_sales_available:
            note_msg = (
                f"Discovered {len(final_products)} fresh {category_label} products with >= {min_verified_sales_30d} "
                f"verified sales in the last 30 days ({pl_label})."
            )
        else:
            err_suffix = f" (Third-party sold API notice: {third_party_error})" if third_party_error else ""
            note_msg = (
                f"Filtered to {len(final_products)} proven {category_label} products with >= {min_sales_floor} real live eBay getItem sales ({pl_label}; excluded <{min_sales_floor}-sale listings and saved/seen items).{err_suffix}"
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


