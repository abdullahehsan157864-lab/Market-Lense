"""
Market Lens — Real eBay getItem Sold Count & Snapshot Delta Tracker
Computes strictly factual, non-estimated sales metrics from official eBay API data:
- Live Sold Qty (`estimatedSoldQuantity` reported by eBay Browse `getItem` / `getItems`)
- Listing Age (`itemCreationDate` from Browse `getItem` / `getItems`)
- Exact Total Sold Value (`sold_qty * price_usd`)
- Database Snapshot Delta Tracking (`item_sales_snapshots`: real sold delta observed between checks)
Zero prorated or estimated 30-day guesses are ever calculated.
"""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from backend.database import db_session, utc_now_iso


def _parse_dt(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    raw = str(ts).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def compute_listing_velocity(
    ebay_item_id: str,
    price_usd: float,
    total_listing_sold_qty: Optional[int],
    item_creation_date: Optional[str],
    seller_username: Optional[str] = None,
    verified_sales_30d: Optional[int] = None,
    now_dt: Optional[datetime] = None,
    record_snapshot: bool = True,
) -> Dict[str, Any]:
    """Compute real total sales value from eBay getItem sold count and DB snapshot delta (no estimates)."""
    ref = now_dt or datetime.now(timezone.utc)
    now_iso = ref.strftime("%Y-%m-%dT%H:%M:%SZ")

    lifetime_revenue_usd: Optional[float] = None
    listing_age_days: Optional[int] = None
    tracked_delta_qty: Optional[int] = None
    tracked_delta_days: Optional[int] = None

    created_dt = _parse_dt(item_creation_date)
    if created_dt is not None:
        listing_age_days = max(1, int((ref - created_dt).total_seconds() // 86400))

    if total_listing_sold_qty is not None:
        qty_int = max(0, int(total_listing_sold_qty))
        price_val = max(0.0, float(price_usd or 0.0))
        lifetime_revenue_usd = round(qty_int * price_val, 2)

        if ebay_item_id:
            try:
                cutoff_30d = (ref - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
                with db_session() as conn:
                    rows = conn.execute(
                        """
                        SELECT sold_qty, captured_at
                        FROM item_sales_snapshots
                        WHERE ebay_item_id = ? AND captured_at >= ?
                        ORDER BY captured_at ASC
                        """,
                        (ebay_item_id, cutoff_30d),
                    ).fetchall()

                    if rows:
                        earliest = rows[0]
                        earliest_dt = _parse_dt(earliest["captured_at"])
                        latest_dt = _parse_dt(rows[-1]["captured_at"])
                        if earliest_dt is not None and (ref - earliest_dt).total_seconds() >= 60:
                            tracked_delta_qty = max(0, qty_int - int(earliest["sold_qty"]))
                            tracked_delta_days = max(0, int((ref - earliest_dt).total_seconds() // 86400))

                        should_insert = (
                            record_snapshot
                            and latest_dt is not None
                            and ((ref - latest_dt).total_seconds() >= 3600 or int(rows[-1]["sold_qty"]) != qty_int)
                        )
                    else:
                        should_insert = record_snapshot

                    if should_insert:
                        conn.execute(
                            """
                            INSERT INTO item_sales_snapshots
                                (ebay_item_id, seller_username, price_usd, sold_qty, captured_at)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (ebay_item_id, seller_username, price_val, qty_int, now_iso),
                        )
            except Exception:
                pass

    if verified_sales_30d is not None:
        velocity_source = "Verified 30d (eBay Marketplace Insights)"
    elif tracked_delta_qty is not None and tracked_delta_days is not None and tracked_delta_days >= 1:
        velocity_source = f"Observed Delta ({tracked_delta_days}d Snapshot)"
    elif total_listing_sold_qty is not None:
        velocity_source = "eBay Browse getItem (Live Sold Qty)"
    else:
        velocity_source = "eBay Browse Active Catalog"

    return {
        "lifetime_revenue_usd": lifetime_revenue_usd,
        "est_30d_rate": None,
        "est_30d_revenue": None,
        "listing_age_days": listing_age_days,
        "tracked_delta_qty": tracked_delta_qty,
        "tracked_delta_days": tracked_delta_days,
        "velocity_source": velocity_source,
    }


def apply_sales_velocity_to_list(
    items: List[Dict[str, Any]],
    record_snapshot: bool = True,
) -> List[Dict[str, Any]]:
    """Enrich normalized product dicts in-place/copy with real getItem run-rate & snapshot delta fields."""
    out: List[Dict[str, Any]] = []
    for item in items:
        vel = compute_listing_velocity(
            ebay_item_id=str(item.get("ebay_item_id") or ""),
            price_usd=float(item.get("price_usd") or 0.0),
            total_listing_sold_qty=item.get("total_listing_sold_qty"),
            item_creation_date=item.get("item_creation_date"),
            seller_username=item.get("seller_username"),
            verified_sales_30d=item.get("verified_sales_30d"),
            record_snapshot=record_snapshot,
        )
        updated = dict(item)
        updated.update(vel)
        out.append(updated)
    return out
