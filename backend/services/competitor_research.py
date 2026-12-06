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

from backend.config import get_ebay_runtime_config
from backend.database import utc_now_iso
from backend.services.analytics_engine import enrich_product_list
from backend.services.category_catalog import resolve_category_label
from backend.services.ebay_client import EbayScopeUnavailableError
from backend.services.ebay_marketplace import EbayMarketplaceService, is_within_days
from backend.services.private_label import annotate_and_filter_private_label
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
) -> Dict[str, Dict[str, Any]]:
    """
    Aggregate Zik Analytics style metrics for 7, 15, 30, and 90 day windows.
    When Marketplace Insights is unavailable, verified_sold_items & verified_revenue_usd stay None
    (never fabricated), while real Browse active catalog metrics & getItem lifetime qty remain accurate.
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
    has_est_rates = any(p.get("est_30d_rate") is not None for p in listings)
    base_30d_est_sold = sum(float(p.get("est_30d_rate") or 0.0) for p in listings)
    base_30d_est_rev = sum(float(p.get("est_30d_revenue") or 0.0) for p in listings)
    pl_count = sum(1 for p in listings if p.get("is_private_label"))

    # Map itemId -> active price fallback
    price_by_id = {str(p.get("ebay_item_id", "")): float(p.get("price_usd") or 0.0) for p in listings}

    windows: Dict[str, Dict[str, Any]] = {}
    for days in (7, 15, 30, 90):
        sold_units: Optional[int] = None
        sold_listings_count: Optional[int] = None
        revenue_usd: Optional[float] = None
        high_velocity_count = 0
        low_velocity_count = 0

        est_window_sold: Optional[int] = round(base_30d_est_sold * (days / 30.0)) if has_est_rates else None
        est_window_rev: Optional[float] = round(base_30d_est_rev * (days / 30.0), 2) if has_est_rates else None

        if verified_sales_available:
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

        windows[str(days)] = {
            "window_days": days,
            "active_listings": total_active_listings,
            "fetched_listings": len(listings),
            "catalog_value_usd": catalog_value,
            "average_price_usd": avg_price,
            "verified_sales_available": verified_sales_available,
            "verified_sold_items": sold_units,
            "verified_sold_listings": sold_listings_count,
            "verified_revenue_usd": revenue_usd,
            "estimated_window_sold": est_window_sold,
            "estimated_window_revenue_usd": est_window_rev,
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

    # Enrich top store items concurrently with Browse getItem (`estimatedSoldQuantity` & `brand`)
    sem = asyncio.Semaphore(6)

    async def _enrich_detail(it: Dict[str, Any]) -> None:
        async with sem:
            try:
                det = await svc.get_item_detail(it["ebay_item_id"], user_id=user_id)
                if det.get("total_listing_sold_qty") is not None:
                    it["total_listing_sold_qty"] = det["total_listing_sold_qty"]
                if det.get("estimated_remaining_qty") is not None:
                    it["estimated_remaining_qty"] = det["estimated_remaining_qty"]
                if det.get("brand") and not it.get("brand"):
                    it["brand"] = det["brand"]
                if det.get("item_creation_date") and not it.get("item_creation_date"):
                    it["item_creation_date"] = det["item_creation_date"]
            except Exception:
                pass

    if items:
        await asyncio.gather(*[_enrich_detail(it) for it in items[:25]])
        if any(it.get("total_listing_sold_qty") is not None for it in items[:25]):
            data_sources.append("eBay Browse getItem v1 (Lifetime Sold)")

    # Optionally check Marketplace Insights for 90-day seller sales records (bucketed into 7/15/30/90d)
    insights_records: List[Dict[str, Any]] = []
    verified_sales_map_30d: Dict[str, int] = {}
    verified_sales_by_window: Dict[str, Dict[str, int]] = {"7": {}, "15": {}, "30": {}, "90": {}}
    last_sold_map: Dict[str, str] = {}
    verified_sales_available = False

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
                for w in (7, 15, 30, 90):
                    if is_within_days(lsd, w, now_dt=now_dt):
                        verified_sales_by_window[str(w)][sid] = qty
            verified_sales_map_30d = verified_sales_by_window["30"]
        except EbayScopeUnavailableError:
            verified_sales_available = False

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
        prod["sales_by_window"] = {
            w: (verified_sales_by_window[w].get(eid) if verified_sales_available else None)
            for w in ("7", "15", "30", "90")
        }

    # Private Label annotation & optional exclusion + transparent getItem velocity & snapshot delta
    annotated_items, pl_excluded = annotate_and_filter_private_label(
        enriched_items,
        exclude_private_label=exclude_private_label,
    )
    annotated_items = apply_sales_velocity_to_list(annotated_items, record_snapshot=True)

    # Sort top sellers / top-performing items to the top, lower/0-sale items below
    w_key = str(window_days if window_days in (7, 15, 30, 90) else 30)
    annotated_items.sort(
        key=lambda p: (
            (p.get("sales_by_window") or {}).get(w_key)
            if (p.get("sales_by_window") or {}).get(w_key) is not None
            else -1,
            p.get("verified_sales_30d") if p.get("verified_sales_30d") is not None else -1,
            p.get("est_30d_rate") if p.get("est_30d_rate") is not None else -1.0,
            p.get("total_listing_sold_qty") if p.get("total_listing_sold_qty") is not None else -1,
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
    )

    cat_label = resolve_category_label(category_id, subcategory_id) if (category_id or subcategory_id) else "All Store Categories"
    return {
        "seller_username": clean_seller,
        "category_label": cat_label,
        "selected_window_days": int(w_key),
        "verified_sales_available": verified_sales_available,
        "private_label_excluded_count": pl_excluded,
        "data_source": " + ".join(data_sources),
        "fetched_at": utc_now_iso(),
        "windows": windows,
        "summary": windows[w_key],
        "products": annotated_items,
    }
