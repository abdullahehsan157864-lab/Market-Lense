"""
Market Lens — Product Analytics, Competition, Demand & Opportunity Scoring Engine
Strictly enforces data integrity:
- Distinguishes Live Verified, Historical Verified, Calculated Estimate, and Unavailable metrics.
- NEVER invents or fabricates 30-day sold counts.
"""
import re
import statistics
from typing import Any, Dict, List, Optional

from backend.services.profit_calculator import calculate_ebay_profit


def classify_competition(active_listings: int) -> str:
    if active_listings <= 25:
        return "Low"
    if active_listings <= 120:
        return "Medium"
    if active_listings <= 500:
        return "High"
    return "Very High"


def classify_demand(verified_sales_30d: Optional[int], total_listing_sold_qty: Optional[int]) -> Dict[str, str]:
    if verified_sales_30d is not None:
        if verified_sales_30d >= 40:
            level = "Very High"
        elif verified_sales_30d >= 15:
            level = "High"
        elif verified_sales_30d >= 5:
            level = "Moderate"
        else:
            level = "Low"
        return {
            "level": level,
            "provenance": "Historical Verified (eBay Marketplace Insights API)",
        }

    if total_listing_sold_qty is not None:
        if total_listing_sold_qty >= 100:
            level = "Strong (Lifetime Listing Sales)"
        elif total_listing_sold_qty >= 25:
            level = "Moderate (Lifetime Listing Sales)"
        else:
            level = "Early (Lifetime Listing Sales)"
        return {
            "level": level,
            "provenance": "Live Verified Lifetime Qty (eBay Browse API getItem — not a 30-day window)",
        }

    return {
        "level": "Unavailable",
        "provenance": "Unavailable (Requires Marketplace Insights API Approval)",
    }


def compute_opportunity_score(
    price_usd: float,
    active_listings: int,
    verified_sales_30d: Optional[int],
    seller_feedback_percent: Optional[float],
    total_listing_sold_qty: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Transparent 0-100 Opportunity Score based strictly on verified inputs.
    Components:
    - Price sweet-spot (Home & Kitchen eBay dropshipping/resale target: $18-$120): up to 25 pts
    - Competition inverse factor (lower active listing saturation scores higher): up to 30 pts
    - Verified demand factor (when verified_sales_30d or lifetime sold qty exists): up to 35 pts
      (If unavailable, score is explicitly marked partial and capped accordingly)
    - Listing quality / seller credibility signal: up to 10 pts
    """
    # 1. Price sweet-spot (0-25)
    if 20.0 <= price_usd <= 95.0:
        price_pts = 25.0
    elif 12.0 <= price_usd < 20.0 or 95.0 < price_usd <= 180.0:
        price_pts = 18.0
    elif price_usd > 180.0:
        price_pts = 12.0
    else:
        price_pts = 8.0

    # 2. Competition factor (0-30)
    if active_listings <= 20:
        comp_pts = 30.0
    elif active_listings <= 60:
        comp_pts = 24.0
    elif active_listings <= 150:
        comp_pts = 18.0
    elif active_listings <= 400:
        comp_pts = 12.0
    else:
        comp_pts = 6.0

    # 3. Demand factor (0-35)
    demand_verified = False
    if verified_sales_30d is not None:
        demand_verified = True
        if verified_sales_30d >= 50:
            demand_pts = 35.0
        elif verified_sales_30d >= 25:
            demand_pts = 29.0
        elif verified_sales_30d >= 15:
            demand_pts = 24.0
        elif verified_sales_30d >= 5:
            demand_pts = 14.0
        else:
            demand_pts = 5.0
    elif total_listing_sold_qty is not None:
        demand_pts = min(28.0, 6.0 + (total_listing_sold_qty / 5.0))
    else:
        demand_pts = 0.0  # Never fabricate demand points

    # 4. Seller reliability benchmark (0-10)
    if seller_feedback_percent is not None:
        seller_pts = 10.0 if seller_feedback_percent >= 98.0 else (6.0 if seller_feedback_percent >= 95.0 else 3.0)
    else:
        seller_pts = 5.0

    total = round(price_pts + comp_pts + demand_pts + seller_pts, 1)
    max_possible = 100.0 if demand_verified else (93.0 if total_listing_sold_qty is not None else 65.0)
    normalized = round(min(100.0, (total / max_possible) * 100.0), 1) if max_possible > 0 else 0.0

    return {
        "score": normalized,
        "raw_score": total,
        "max_possible_with_available_data": max_possible,
        "is_partial_without_30d_sales": not demand_verified,
        "provenance": "Calculated Estimate (derived from verified listing & available sales signals)",
        "breakdown": {
            "price_sweet_spot": price_pts,
            "competition_score": comp_pts,
            "demand_score": round(demand_pts, 1),
            "seller_benchmark": seller_pts,
        },
    }


def enrich_product_list(
    items: List[Dict[str, Any]],
    total_marketplace_matches: int,
    verified_sales_map: Optional[Dict[str, int]] = None,
    fee_settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Enrich normalized eBay listings with competition, demand, opportunity score,
    and transparent unit profit estimate (assuming a configurable default sourcing cost ratio
    clearly labeled as Calculated Estimate — never presented as verified profit).
    """
    verified_sales_map = verified_sales_map or {}
    fvf_pct = float((fee_settings or {}).get("ebay_fvf_percent", 13.6))
    enriched: List[Dict[str, Any]] = []
    prices: List[float] = []

    for item in items:
        item_copy = dict(item)
        eid = item_copy["ebay_item_id"]
        price = float(item_copy.get("price_usd", 0.0))
        if price > 0:
            prices.append(price)

        # Verified map may be keyed by raw Insights itemId or legacy numeric id; try both.
        v_sales = verified_sales_map.get(eid, item_copy.get("verified_sales_30d"))
        if v_sales is None and verified_sales_map:
            legacy_key = re.sub(r"\D", "", str(eid).split("|")[-1])
            if legacy_key:
                v_sales = verified_sales_map.get(legacy_key)
        if v_sales is not None:
            item_copy["verified_sales_30d"] = int(v_sales)
            item_copy["sales_data_status"] = "verified"
            item_copy["sales_data_source"] = "Historical Verified (eBay Marketplace Insights API)"
            item_copy.setdefault("data_provenance", {})["verified_sales_30d"] = (
                "Historical Verified (eBay Marketplace Insights API)"
            )

        active_count = max(total_marketplace_matches, len(items))
        comp_level = classify_competition(active_count)
        demand_info = classify_demand(item_copy.get("verified_sales_30d"), item_copy.get("total_listing_sold_qty"))
        opp = compute_opportunity_score(
            price_usd=price,
            active_listings=active_count,
            verified_sales_30d=item_copy.get("verified_sales_30d"),
            seller_feedback_percent=item_copy.get("seller_feedback_percent"),
            total_listing_sold_qty=item_copy.get("total_listing_sold_qty"),
        )

        # Total sales value: verified 30d sales x price when verified; else observed lifetime sold qty x price from eBay getItem.
        est_rev: Optional[float] = None
        revenue_provenance = "Unavailable (No verified 30-day sales and no live sold quantity)"
        if item_copy.get("verified_sales_30d") is not None and price > 0:
            est_rev = round(price * int(item_copy["verified_sales_30d"]), 2)
            revenue_provenance = "Calculated from verified 30-day sales count x current price (verified period)"
        elif item_copy.get("total_listing_sold_qty") is not None and price > 0:
            est_rev = round(price * int(item_copy["total_listing_sold_qty"]), 2)
            revenue_provenance = "Calculated from live eBay listing sold quantity (getItem) x current price (lifetime observed, not 30-day)"

        # Reference net proceeds after eBay fees (supplier cost = 0 until user enters supplier cost in Profit Calculator)
        profit_preview = calculate_ebay_profit(
            selling_price=max(price, 0.01),
            supplier_cost=round(price * 0.45, 2),  # 45% illustrative sourcing benchmark, explicitly labeled!
            shipping_cost=float(item_copy.get("shipping_cost_usd", 0.0)),
            ebay_fvf_percent=fvf_pct,
        )

        item_copy["active_listings_count"] = active_count
        item_copy["competition_level"] = comp_level
        item_copy["demand_level"] = demand_info["level"]
        item_copy["demand_provenance"] = demand_info["provenance"]
        item_copy["opportunity_score"] = opp["score"]
        item_copy["opportunity_details"] = opp
        item_copy["estimated_monthly_revenue"] = est_rev
        item_copy["estimated_monthly_revenue_provenance"] = revenue_provenance
        item_copy["total_sales_value_usd"] = est_rev
        item_copy["total_sales_value_provenance"] = revenue_provenance
        item_copy["estimated_unit_profit"] = profit_preview["estimated_net_profit"]
        item_copy["estimated_unit_profit_provenance"] = (
            "Calculated Estimate (assumes 45% supplier cost benchmark & 13.6% eBay FVF; refine in Profit Calculator)"
        )
        enriched.append(item_copy)

    avg_price = round(statistics.mean(prices), 2) if prices else 0.0
    median_price = round(statistics.median(prices), 2) if prices else 0.0
    min_price = round(min(prices), 2) if prices else 0.0
    max_price = round(max(prices), 2) if prices else 0.0
    verified_sales_values = [p["verified_sales_30d"] for p in enriched if p.get("verified_sales_30d") is not None]

    summary = {
        "total_active_listings": total_marketplace_matches,
        "analyzed_listings": len(enriched),
        "average_price_usd": avg_price,
        "median_price_usd": median_price,
        "min_price_usd": min_price,
        "max_price_usd": max_price,
        "competition_level": classify_competition(total_marketplace_matches),
        "verified_sales_available": len(verified_sales_values) > 0,
        "total_verified_30d_sales": sum(verified_sales_values) if verified_sales_values else None,
        "average_opportunity_score": (
            round(statistics.mean(p["opportunity_score"] for p in enriched), 1) if enriched else 0.0
        ),
    }

    return {"products": enriched, "summary": summary}
