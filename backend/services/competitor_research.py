"""
Market Lens — Competitor Research Engine (Zik Analytics Style)
Analyzes any eBay USA seller store by username:
- Fetches store active listings via official Browse API (`filter=sellers:{username}`)
- Enriches top listings with Browse `getItem` (`estimatedSoldQuantity` lifetime sold & `brand`)
- Fetches verified window sales (7d / 15d / 30d / 90d) from Marketplace Insights (`item_sales/search`)
  when approved/enabled, strictly checking `lastSoldDate` per window (never fabricating revenue)
- Sorts top-selling / highest-performing items to the top and lower-performing items below
"""
import asyncio
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from backend.config import SALES_WINDOWS, get_ebay_runtime_config
from backend.database import utc_now_iso
from backend.services.analytics_engine import enrich_product_list
from backend.services.apify_sold import ApifySoldService, search_third_party_sold_items
from backend.services.category_catalog import resolve_category_label
from backend.services.ebay_client import EbayScopeUnavailableError
from backend.services.ebay_marketplace import EbayMarketplaceService, is_within_days
from backend.services.private_label import annotate_and_filter_private_label
from backend.services.rapidapi_sold import (
    RapidApiSoldService,
    aggregate_sold_records_to_windows,
)
from backend.services.sales_velocity import apply_sales_velocity_to_list


def clean_seller_username(raw_input: str) -> str:
    """Accept plain seller username or pasted ebay.com/usr/<name> or /str/<name> URL."""
    val = (raw_input or "").strip()
    m = re.search(r"ebay\.[^/]+/(?:usr|str)/([^/?#]+)", val, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return val.lstrip("@").strip()


def build_competitor_windows(
    listings: List[Dict[str, Any]],
    insights_records: List[Dict[str, Any]],
    verified_sales_available: bool,
    total_active_listings: int,
    rapid_window_totals: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    Aggregate Zik Analytics style metrics for 7, 15, 30, 60, and 90 day windows.
    Uses Marketplace Insights or RapidAPI sold-history when available; never fabricates numbers.
    """
    now_dt = datetime.now(timezone.utc)
    prices = [float(p.get("price_usd") or 0.0) for p in listings if p.get("price_usd") is not None]
    avg_price = round(sum(prices) / len(prices), 2) if prices else 0.0
    catalog_value = round(sum(prices), 2)
    lifetime_tracked_sold = sum(
        int(p["total_listing_sold_qty"])
        for p in listings
        if p.get("total_listing_sold_qty") is not None
    )
    lifetime_tracked_revenue = round(
        sum(float(p["lifetime_revenue_usd"]) for p in listings if p.get("lifetime_revenue_usd") is not None),
        2,
    )
    tracked_delta_total = sum(
        int(p["tracked_delta_qty"])
        for p in listings
        if p.get("tracked_delta_qty") is not None
    )
    pl_count = sum(1 for p in listings if p.get("is_private_label"))

    # Map itemId -> active price fallback
    price_by_id = {str(p.get("ebay_item_id", "")): float(p.get("price_usd") or 0.0) for p in listings}

    windows: Dict[str, Dict[str, Any]] = {}
    for days in SALES_WINDOWS:
        w_str = str(days)
        sold_units: Optional[int] = None
        sold_listings_count: Optional[int] = None
        revenue_usd: Optional[float] = None
        high_velocity_count = 0
        low_velocity_count = 0

        if rapid_window_totals is not None and w_str in rapid_window_totals:
            rt = rapid_window_totals[w_str]
            sold_units = int(rt.get("sold_items") or 0)
            sold_listings_count = int(rt.get("sold_listings") or 0)
            revenue_usd = float(rt.get("revenue_usd") or 0.0)
            for p in listings:
                w_qty = (p.get("sales_by_window") or {}).get(w_str) or 0
                if int(w_qty) >= 5:
                    high_velocity_count += 1
                else:
                    low_velocity_count += 1
        elif verified_sales_available:
            sold_units = 0
            sold_listings_count = 0
            rev = 0.0
            for rec in insights_records:
                if not is_within_days(rec.get("lastSoldDate"), days, now_dt=now_dt):
                    continue
                qty = int(rec.get("totalSoldQuantity") or 0)
                if qty <= 0:
                    continue
                sold_units += qty
                sold_listings_count += 1
                last_price_obj = rec.get("lastSoldPrice") or {}
                unit_price = float(last_price_obj.get("value") or price_by_id.get(str(rec.get("itemId", "")), avg_price))
                rev += qty * unit_price
                if qty >= 5:
                    high_velocity_count += 1
                else:
                    low_velocity_count += 1
            revenue_usd = round(rev, 2)
        else:
            # Count listings with lifetime sold activity vs 0 tracked sales without faking window velocity
            for p in listings:
                lt = p.get("total_listing_sold_qty")
                if lt is not None and int(lt) > 0:
                    high_velocity_count += 1
                else:
                    low_velocity_count += 1

        windows[w_str] = {
            "window_days": days,
            "active_listings": total_active_listings,
            "fetched_listings": len(listings),
            "catalog_value_usd": catalog_value,
            "average_price_usd": avg_price,
            "verified_sales_available": verified_sales_available,
            "verified_sold_items": sold_units,
            "verified_sold_listings": sold_listings_count,
            "verified_revenue_usd": revenue_usd,
            "estimated_window_sold": None,
            "estimated_window_revenue_usd": None,
            "lifetime_tracked_sold_qty": lifetime_tracked_sold,
            "lifetime_tracked_revenue_usd": lifetime_tracked_revenue,
            "tracked_snapshot_delta_qty": tracked_delta_total,
            "top_performers_count": high_velocity_count,
            "low_performers_count": low_velocity_count,
            "private_label_count": pl_count,
        }
    return windows


async def analyze_competitor_store(
    seller_username: str,
    category_id: Optional[str] = None,
    subcategory_id: Optional[str] = None,
    query: Optional[str] = None,
    window_days: int = 30,
    exclude_private_label: bool = False,
    limit: int = 100,
    fee_settings: Optional[Dict[str, Any]] = None,
    user_id: Optional[str] = None,
    marketplace: Optional[EbayMarketplaceService] = None,
) -> Dict[str, Any]:
    """Fetch and rank a competitor eBay store's listings with top performers first."""
    clean_seller = clean_seller_username(seller_username)
    if not clean_seller:
        raise ValueError("Enter a valid eBay seller username.")

    svc = marketplace or EbayMarketplaceService()
    effective_cat = subcategory_id if (subcategory_id and subcategory_id != "all") else category_id
    if effective_cat and effective_cat.lower() == "all":
        effective_cat = None

    browse_res = await svc.search_browse(
        query=query,
        category_id=effective_cat,
        seller_username=clean_seller,
        limit=min(max(10, limit), 200),
        include_auctions=True,
        user_id=user_id,
    )
    items = browse_res["items"]
    total_active = max(browse_res["total_marketplace_matches"], len(items))
    data_sources = [browse_res["source"]]

    # Enrich store items concurrently with Browse getItems / getItem (real sold qty, brand, age)
    if items:
        has_sold = await svc.enrich_items_details(items, max_items=100, user_id=user_id)
        if has_sold:
            data_sources.append("eBay Browse getItem v1 (Live Sold Qty)")

    # Optionally check Marketplace Insights for 90-day seller sales records (bucketed into 7/15/30/60/90d)
    insights_records: List[Dict[str, Any]] = []
    verified_sales_map_30d: Dict[str, int] = {}
    verified_sales_by_window: Dict[str, Dict[str, int]] = {str(w): {} for w in SALES_WINDOWS}
    last_sold_map: Dict[str, str] = {}
    verified_sales_available = False
    historical_sold_source: Optional[str] = None
    historical_sold_error: Optional[str] = None
    rapid_window_totals: Optional[Dict[str, Dict[str, Any]]] = None

    if get_ebay_runtime_config()["enable_marketplace_insights"]:
        try:
            ins_res = await svc.search_marketplace_insights(
                query=query,
                category_id=effective_cat,
                seller_username=clean_seller,
                days_window=90,
                limit=100,
                user_id=user_id,
            )
            verified_sales_available = True
            historical_sold_source = ins_res["source"]
            data_sources.append(ins_res["source"])
            insights_records = ins_res.get("items", [])
            now_dt = datetime.now(timezone.utc)
            for rec in insights_records:
                sid = str(rec.get("itemId") or "")
                qty = int(rec.get("totalSoldQuantity") or 0)
                lsd = rec.get("lastSoldDate")
                if not sid:
                    continue
                if lsd:
                    last_sold_map[sid] = str(lsd)
                for w in SALES_WINDOWS:
                    if is_within_days(lsd, w, now_dt=now_dt):
                        verified_sales_by_window[str(w)][sid] = qty
            verified_sales_map_30d = verified_sales_by_window["30"]
        except EbayScopeUnavailableError:
            verified_sales_available = False

    apify_svc = ApifySoldService()
    rapid_svc = RapidApiSoldService()
    if not verified_sales_available and (apify_svc.is_configured or rapid_svc.is_configured) and items:
        q_to_use: Optional[str] = query.strip() if (query and query.strip()) else None
        if q_to_use is None and not apify_svc.is_configured and rapid_svc.detect_provider() != "realtime_ebay":
            seed_items = sorted(
                items,
                key=lambda x: int(x.get("total_listing_sold_qty") or 0),
                reverse=True,
            )[:1]
            if seed_items:
                words = [w for w in str(seed_items[0].get("title") or "").split() if len(w) >= 3][:4]
                if words:
                    q_to_use = " ".join(words)

        fb_res = await search_third_party_sold_items(
            query=q_to_use,
            category_id=effective_cat,
            seller_username=clean_seller,
            max_results=100,
            for_winning_run=False,
        )
        sold_records = (fb_res or {}).get("items") or []
        if (fb_res or {}).get("error"):
            historical_sold_error = (fb_res or {})["error"]

        # Backup: if pure seller lookup returned 0 records on Apify (without an explicit credit/API error), check top active item URLs directly
        if not sold_records and not historical_sold_error and apify_svc.is_configured:
            top_urls = [
                str(it.get("item_web_url"))
                for it in sorted(items, key=lambda x: int(x.get("total_listing_sold_qty") or 0), reverse=True)
                if it.get("item_web_url")
            ][:15]
            if top_urls:
                fb_res = await search_third_party_sold_items(
                    query=None,
                    category_id=effective_cat,
                    seller_username=clean_seller,
                    max_results=60,
                    for_winning_run=False,
                    item_urls=top_urls,
                )
                sold_records = (fb_res or {}).get("items") or []
                if (fb_res or {}).get("error"):
                    historical_sold_error = (fb_res or {})["error"]

        if sold_records:
            agg = aggregate_sold_records_to_windows(
                sold_records=sold_records,
                active_listings=items,
                seller_username=clean_seller,
                windows=SALES_WINDOWS,
            )
            # If seller mode returned ended records that did not overlap active catalog, try itemUrls backup once
            if int((agg["window_totals"].get("90") or {}).get("sold_items") or 0) == 0 and apify_svc.is_configured:
                top_urls = [
                    str(it.get("item_web_url"))
                    for it in sorted(items, key=lambda x: int(x.get("total_listing_sold_qty") or 0), reverse=True)
                    if it.get("item_web_url")
                ][:15]
                if top_urls:
                    fb_res2 = await search_third_party_sold_items(
                        query=None,
                        category_id=effective_cat,
                        seller_username=clean_seller,
                        max_results=60,
                        for_winning_run=False,
                        item_urls=top_urls,
                    )
                    if (fb_res2 or {}).get("items"):
                        agg = aggregate_sold_records_to_windows(
                            sold_records=(fb_res2 or {})["items"],
                            active_listings=items,
                            seller_username=clean_seller,
                            windows=SALES_WINDOWS,
                        )
                    elif (fb_res2 or {}).get("error"):
                        historical_sold_error = (fb_res2 or {})["error"]

            verified_sales_available = True
            historical_sold_source = (fb_res or {}).get("source") or "Third-Party eBay Sold API"
            data_sources.append(historical_sold_source)
            rapid_window_totals = agg["window_totals"]
            last_sold_map.update(agg["by_item_last_sold"])
            for eid, win_map in agg["by_item_window"].items():
                for w_str, qty in win_map.items():
                    verified_sales_by_window[w_str][eid] = int(qty)
            verified_sales_map_30d = verified_sales_by_window["30"]

    enriched_out = enrich_product_list(
        items=items,
        total_marketplace_matches=total_active,
        verified_sales_map=verified_sales_map_30d,
        fee_settings=fee_settings,
    )
    enriched_items = enriched_out["products"]

    # Attach per-window verified sales + last_sold_date
    for prod in enriched_items:
        eid = str(prod.get("ebay_item_id") or "")
        prod["last_sold_date"] = last_sold_map.get(eid)
        if historical_sold_source and eid in verified_sales_map_30d:
            prod["sales_data_source"] = historical_sold_source
            prod["sales_data_status"] = f"Live ({historical_sold_source})"
        prod["sales_by_window"] = {
            str(w): (verified_sales_by_window[str(w)].get(eid) if verified_sales_available else None)
            for w in SALES_WINDOWS
        }

    # Private Label annotation & optional exclusion + transparent getItem velocity & snapshot delta
    annotated_items, pl_excluded = annotate_and_filter_private_label(
        enriched_items,
        exclude_private_label=exclude_private_label,
    )
    annotated_items = apply_sales_velocity_to_list(annotated_items, record_snapshot=True)

    # Sort top sellers / top-performing items to the top, lower/0-sale items below
    w_key = str(window_days if window_days in SALES_WINDOWS else 30)
    annotated_items.sort(
        key=lambda p: (
            (p.get("sales_by_window") or {}).get(w_key)
            if (p.get("sales_by_window") or {}).get(w_key) is not None
            else -1,
            p.get("verified_sales_30d") if p.get("verified_sales_30d") is not None else -1,
            p.get("total_listing_sold_qty") if p.get("total_listing_sold_qty") is not None else -1,
            p.get("tracked_delta_qty") if p.get("tracked_delta_qty") is not None else -1,
            float(p.get("opportunity_score") or 0.0),
            float(p.get("price_usd") or 0.0),
        ),
        reverse=True,
    )

    windows = build_competitor_windows(
        listings=annotated_items,
        insights_records=insights_records,
        verified_sales_available=verified_sales_available,
        total_active_listings=total_active,
        rapid_window_totals=rapid_window_totals,
    )

    cat_label = resolve_category_label(category_id, subcategory_id) if (category_id or subcategory_id) else "All Store Categories"
    return {
        "seller_username": clean_seller,
        "category_label": cat_label,
        "selected_window_days": int(w_key),
        "verified_sales_available": verified_sales_available,
        "historical_sold_source": historical_sold_source,
        "historical_sold_error": historical_sold_error,
        "apify_configured": apify_svc.is_configured,
        "rapidapi_configured": rapid_svc.is_configured,
        "private_label_excluded_count": pl_excluded,
        "data_source": " + ".join(data_sources),
        "fetched_at": utc_now_iso(),
        "windows": windows,
        "summary": windows[w_key],
        "products": annotated_items,
    }
