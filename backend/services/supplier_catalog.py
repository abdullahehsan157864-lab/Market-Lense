"""
Market Lens — Supplier Catalog Analyzer (Up to 100,000 SKUs) & Live eBay US Matcher
Supports:
1. Streaming ingestion of CSV, Excel (.xlsx via read_only=True), or pasted text catalogs
   up to 100,000 rows using chunked batch inserts for low memory & sub-5s loading.
2. Live matching against official eBay Browse API v1 + getItems/getItem sold demand:
   - Competing active listings count -> Low / Medium / High Competition
   - Live competing eBay market prices (lowest, median, average)
   - Live getItem sold quantity -> Demand strength
3. Optimal eBay List Price recommendation + automatic 2026 eBay Profit & Break-Even math.
4. Priority ranking putting Profitable + Low Competition + High Demand products AT THE TOP
   and High Competition / Unprofitable products AT THE BOTTOM.
"""
import asyncio
import csv
import io
import json
import re
import statistics
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from backend.database import db_session, row_to_dict, rows_to_dicts, utc_now_iso
from backend.services.analytics_engine import classify_competition
from backend.services.ebay_auth import EbayCredentialsMissingError
from backend.services.ebay_marketplace import EbayMarketplaceService
from backend.services.profit_calculator import calculate_ebay_profit

MAX_CATALOG_ROWS = 100_000
CHUNK_SIZE = 2000

_HEADER_ALIASES = {
    "title": ("title", "product_name", "product name", "item_name", "item name", "name", "description", "item title", "product"),
    "supplier_cost": (
        "supplier_cost",
        "supplier cost",
        "cost",
        "wholesale_price",
        "wholesale price",
        "wholesale",
        "unit_cost",
        "unit cost",
        "unit_price",
        "unit price",
        "your_cost",
        "dealer_cost",
        "price",
    ),
    "supplier_shipping": ("supplier_shipping", "shipping", "shipping_cost", "shipping cost", "freight", "ship_cost"),
    "sku": ("sku", "item_number", "item number", "item_no", "mpn", "model", "part_number", "part #", "id"),
    "upc": ("upc", "ean", "gtin", "barcode", "upc_code", "upc code"),
    "brand": ("brand", "manufacturer", "vendor", "maker"),
    "category_name": ("category", "category_name", "department", "niche"),
}

CATALOG_EXPORT_COLUMNS = [
    ("rank_score", "Rank Score"),
    ("opportunity_tier", "Opportunity Tier"),
    ("sku", "SKU"),
    ("title", "Supplier Product Title"),
    ("brand", "Brand"),
    ("upc", "UPC/GTIN"),
    ("supplier_cost", "Supplier Cost (USD)"),
    ("supplier_shipping", "Supplier Ship (USD)"),
    ("landed_cost", "Landed Cost (USD)"),
    ("recommended_list_price", "Recommended eBay Price (USD)"),
    ("breakeven_price", "Break-Even Price (USD)"),
    ("estimated_net_profit", "Est. Net Profit (USD)"),
    ("profit_margin_pct", "Profit Margin (%)"),
    ("roi_pct", "ROI (%)"),
    ("ebay_active_listings", "eBay Active Competitors"),
    ("competition_level", "Competition Level"),
    ("ebay_sold_qty", "Live Sold Qty (eBay getItem)"),
    ("demand_level", "Demand Level"),
    ("ebay_lowest_price", "eBay Lowest Price (USD)"),
    ("ebay_median_price", "eBay Median Price (USD)"),
    ("ebay_avg_price", "eBay Average Price (USD)"),
    ("ebay_match_url", "Top eBay Competing Link"),
    ("analyzed_status", "Sync Status"),
]


def _parse_money(raw: Any, default: float = 0.0) -> float:
    if raw is None:
        return default
    if isinstance(raw, (int, float)):
        return round(max(0.0, float(raw)), 2)
    s = re.sub(r"[^0-9.\-]", "", str(raw).strip())
    if not s or s in ("-", "."):
        return default
    try:
        return round(max(0.0, float(s)), 2)
    except ValueError:
        return default


def _map_header_indexes(headers: List[Any]) -> Dict[str, int]:
    norm_headers = [re.sub(r"\s+", " ", str(h or "").strip().lower()) for h in headers]
    mapping: Dict[str, int] = {}
    for canonical, aliases in _HEADER_ALIASES.items():
        for alias in aliases:
            for idx, h in enumerate(norm_headers):
                if h == alias and canonical not in mapping:
                    mapping[canonical] = idx
                    break
            if canonical in mapping:
                break
        if canonical not in mapping:
            for alias in aliases:
                for idx, h in enumerate(norm_headers):
                    if alias in h and canonical not in mapping:
                        mapping[canonical] = idx
                        break
                if canonical in mapping:
                    break
    return mapping


def _build_profit_kwargs(fee_settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    fs = fee_settings or {}
    return {
        "buyer_paid_shipping": 0.0,
        "ebay_fvf_percent": float(fs.get("ebay_fvf_percent") or 13.6),
        "per_order_fee": fs.get("per_order_fee"),
        "payment_processing_percent": float(fs.get("payment_processing_percent") or 0.0),
        "advertising_percent": float(fs.get("advertising_percent") or 0.0),
        "additional_expenses": float(fs.get("additional_expenses") or 0.0),
        "buyer_sales_tax_percent": float(fs.get("buyer_sales_tax_percent") or 0.0),
        "international_fee_enabled": bool(fs.get("international_fee_enabled")),
        "store_subscriber": bool(fs.get("store_subscriber")),
    }


def _iter_csv_rows(file_bytes: bytes) -> Iterable[List[Any]]:
    text = file_bytes.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    delimiter = "\t" if ("\t" in sample and sample.count("\t") > sample.count(",")) else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    for row in reader:
        if any(str(cell or "").strip() for cell in row):
            yield row


def _iter_xlsx_rows(file_bytes: bytes) -> Iterable[List[Any]]:
    wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    try:
        ws = wb.active
        for row in ws.iter_rows(values_only=True):
            if row and any(str(cell or "").strip() for cell in row):
                yield list(row)
    finally:
        wb.close()


def _parse_catalog_stream(
    file_bytes: Optional[bytes],
    file_name: str,
    pasted_text: Optional[str],
    fee_settings: Optional[Dict[str, Any]] = None,
) -> Tuple[int, List[Tuple[Any, ...]]]:
    """
    Stream-parse CSV, XLSX, or pasted lines into DB-ready tuples capped at MAX_CATALOG_ROWS (100,000).
    Returns (total_raw_rows_seen, parsed_tuples).
    """
    if file_bytes:
        low_name = (file_name or "").lower()
        if low_name.endswith(".xlsx") or low_name.endswith(".xlsm"):
            row_iter = _iter_xlsx_rows(file_bytes)
        else:
            row_iter = _iter_csv_rows(file_bytes)
    elif pasted_text and pasted_text.strip():
        row_iter = _iter_csv_rows(pasted_text.strip().encode("utf-8"))
    else:
        raise ValueError("Upload a CSV/Excel (.xlsx) supplier catalog or paste catalog rows first.")

    rows_iter = iter(row_iter)
    try:
        first_row = next(rows_iter)
    except StopIteration:
        raise ValueError("Uploaded catalog appears to be empty.")

    col_map = _map_header_indexes(first_row)
    has_header = "title" in col_map and "supplier_cost" in col_map
    pending_first_data: Optional[List[Any]] = None
    if not has_header:
        # Support headerless 2-3 column quick paste: Title, Cost, [Shipping], [SKU]
        pending_first_data = first_row
        col_map = {"title": 0, "supplier_cost": 1}
        if len(first_row) >= 3:
            col_map["supplier_shipping"] = 2
        if len(first_row) >= 4:
            col_map["sku"] = 3

    p_kwargs = _build_profit_kwargs(fee_settings)
    # Precompute break-even factor linearly: for P = landed_cost + expenses, break-even via helper once per item is very fast,
    # and we compute exact breakeven_price at ingestion using a cached linear ratio when per_order_fee <= 0.40!
    sample_calc = calculate_ebay_profit(selling_price=50.0, supplier_cost=20.0, shipping_cost=0.0, **p_kwargs)
    fvf_eff = float(sample_calc["inputs"]["effective_fvf_percent"]) / 100.0
    tax_mult = 1.0 + (p_kwargs["buyer_sales_tax_percent"] / 100.0)
    intl_rate = 0.0165 if p_kwargs["international_fee_enabled"] else 0.0
    ad_rate = p_kwargs["advertising_percent"] / 100.0
    pay_rate = p_kwargs["payment_processing_percent"] / 100.0
    var_ratio = tax_mult * (fvf_eff + intl_rate + ad_rate) + pay_rate
    fixed_order = float(p_kwargs["per_order_fee"]) if p_kwargs["per_order_fee"] is not None else 0.40
    fixed_extra = fixed_order + p_kwargs["additional_expenses"]
    denom = max(0.05, 1.0 - var_ratio)

    def _fast_breakeven(landed: float) -> float:
        be = (landed + fixed_extra) / denom
        if p_kwargs["per_order_fee"] is None and be <= 10.0:
            be = (landed + 0.30 + p_kwargs["additional_expenses"]) / denom
        return round(max(0.0, be), 2)

    parsed_rows: List[Tuple[Any, ...]] = []
    total_seen = 0

    def _consume(raw_row: List[Any]) -> None:
        nonlocal total_seen
        if len(parsed_rows) >= MAX_CATALOG_ROWS:
            return
        total_seen += 1
        t_idx = col_map.get("title", 0)
        c_idx = col_map.get("supplier_cost", 1)
        title = str(raw_row[t_idx] if t_idx < len(raw_row) else "").strip()
        if not title:
            return
        cost_raw = raw_row[c_idx] if c_idx < len(raw_row) else None
        cost = _parse_money(cost_raw, default=-1.0)
        if cost < 0:
            return
        ship_idx = col_map.get("supplier_shipping")
        ship = _parse_money(raw_row[ship_idx], default=0.0) if (ship_idx is not None and ship_idx < len(raw_row)) else 0.0
        sku_idx = col_map.get("sku")
        sku = str(raw_row[sku_idx] if (sku_idx is not None and sku_idx < len(raw_row)) else "").strip()[:80]
        upc_idx = col_map.get("upc")
        upc = re.sub(r"[^0-9A-Za-z]", "", str(raw_row[upc_idx] if (upc_idx is not None and upc_idx < len(raw_row)) else ""))[:40]
        brand_idx = col_map.get("brand")
        brand = str(raw_row[brand_idx] if (brand_idx is not None and brand_idx < len(raw_row)) else "").strip()[:80]
        cat_idx = col_map.get("category_name")
        cat = str(raw_row[cat_idx] if (cat_idx is not None and cat_idx < len(raw_row)) else "Home & Kitchen").strip()[:80] or "Home & Kitchen"

        landed = round(cost + ship, 2)
        be_price = _fast_breakeven(landed)
        parsed_rows.append(
            (
                len(parsed_rows) + 1,
                sku,
                title[:240],
                brand,
                upc,
                cat,
                cost,
                ship,
                landed,
                be_price,
            )
        )

    if pending_first_data is not None:
        _consume(pending_first_data)
    for row in rows_iter:
        if len(parsed_rows) >= MAX_CATALOG_ROWS:
            total_seen += 1
            continue
        _consume(row)

    if not parsed_rows:
        raise ValueError(
            "No valid rows parsed. Ensure your catalog has 'Title' and numeric 'Cost' (Wholesale Price) columns."
        )
    return total_seen, parsed_rows


def _update_catalog_run(run_id: str, **fields: Any) -> None:
    if not fields:
        return
    assign = ", ".join(f"{k} = ?" for k in fields.keys())
    vals = list(fields.values()) + [run_id]
    with db_session() as conn:
        conn.execute(f"UPDATE supplier_catalog_runs SET {assign} WHERE id = ?", vals)


def create_and_ingest_catalog_run(
    user_id: str,
    supplier_name: str,
    file_name: str,
    file_bytes: Optional[bytes] = None,
    pasted_text: Optional[str] = None,
    fee_settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Stream-ingest up to 100,000 catalog rows into SQLite/Postgres using chunked transactions."""
    total_seen, parsed_rows = _parse_catalog_stream(file_bytes, file_name, pasted_text, fee_settings=fee_settings)
    run_id = str(uuid.uuid4())
    now = utc_now_iso()
    clean_sup = (supplier_name or "US Wholesale Supplier").strip()[:120]
    clean_file = (file_name or "pasted_catalog.csv").strip()[:120]

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO supplier_catalog_runs
                (id, user_id, supplier_name, file_name, total_uploaded_rows, unique_rows_count,
                 ebay_matched_count, profitable_count, low_comp_winners_count, status,
                 progress_percent, progress_message, summary_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, 0, 0, 'queued', 15, ?, ?, ?)
            """,
            (
                run_id,
                user_id,
                clean_sup,
                clean_file,
                total_seen,
                len(parsed_rows),
                f"Loaded {len(parsed_rows):,} SKUs cleanly. Preparing live eBay market matching...",
                json.dumps({"capped_at_100k": total_seen > MAX_CATALOG_ROWS}),
                now,
            ),
        )
        insert_sql = """
            INSERT INTO supplier_catalog_items
                (run_id, row_index, sku, title, brand, upc, category_name,
                 supplier_cost, supplier_shipping, landed_cost, breakeven_price,
                 competition_level, demand_level, opportunity_tier, rank_score, analyzed_status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', 'Pending', 'Pending eBay Sync', -1.0, 'pending')
        """
        for start in range(0, len(parsed_rows), CHUNK_SIZE):
            batch = [(run_id,) + r for r in parsed_rows[start : start + CHUNK_SIZE]]
            conn.executemany(insert_sql, batch)

    return {
        "run_id": run_id,
        "supplier_name": clean_sup,
        "file_name": clean_file,
        "total_uploaded_rows": total_seen,
        "unique_rows_count": len(parsed_rows),
        "status": "queued",
    }


def _clean_search_query(title: str, brand: str = "", upc: str = "") -> str:
    if upc and len(upc) >= 8 and upc.isdigit():
        return upc
    cleaned = re.sub(r"[^a-zA-Z0-9\s]", " ", title or "")
    words = [w for w in cleaned.split() if len(w) >= 2]
    # Keep first 6 meaningful keywords so eBay Browse matches accurately without over-constraining
    return " ".join(words[:6])


def _score_supplier_opportunity(
    active_count: int,
    sold_qty: Optional[int],
    net_profit: float,
    margin_pct: float,
    roi_pct: float,
) -> Tuple[str, float]:
    """
    Score strictly prioritizing:
    1) Profitable + Low Competition (<=25 active) + High eBay Demand -> Top Winner (80-100)
    2) Profitable + Medium Competition -> Strong Opportunity (55-79)
    3) High Competition (>120 active) -> pushed down (25-54)
    4) Unprofitable / Zero Profit -> pushed to the bottom (0-24)
    """
    comp_level = classify_competition(active_count)
    sold_val = int(sold_qty or 0)

    if net_profit <= 0.0:
        # Unprofitable items always sort below profitable opportunities
        penalty = max(0.0, 20.0 + net_profit)
        return "Unprofitable", round(min(20.0, penalty), 2)

    if comp_level == "Low":
        comp_pts = 42.0
    elif comp_level == "Medium":
        comp_pts = 26.0
    elif comp_level == "High":
        comp_pts = 10.0
    else:
        comp_pts = 3.0

    # Demand points (0-28)
    if sold_val >= 50:
        demand_pts = 28.0
    elif sold_val >= 15:
        demand_pts = 22.0
    elif sold_val >= 3:
        demand_pts = 14.0
    elif sold_val > 0:
        demand_pts = 8.0
    else:
        demand_pts = 3.0

    # Profit / ROI points (0-30)
    profit_pts = min(18.0, net_profit * 1.2) + min(12.0, max(0.0, margin_pct) * 0.4)
    total_score = round(min(100.0, max(21.0, comp_pts + demand_pts + profit_pts)), 2)

    if comp_level == "Low" and net_profit >= 2.0 and margin_pct >= 10.0 and sold_val >= 5:
        tier = "Top Winner (Low Comp + High Demand)"
    elif comp_level in ("Low", "Medium") and net_profit >= 2.0 and margin_pct >= 8.0:
        tier = "Strong Opportunity"
    elif comp_level in ("High", "Very High"):
        tier = "High Competition"
    else:
        tier = "Low Margin"
    return tier, total_score


async def sync_catalog_batch_with_ebay(
    run_id: str,
    user_id: str,
    analyze_limit: int = 30,
    fee_settings: Optional[Dict[str, Any]] = None,
    marketplace: Optional[EbayMarketplaceService] = None,
) -> Dict[str, Any]:
    """
    Match the next `analyze_limit` pending catalog rows against live official eBay Browse + getItem,
    computing Recommended Listing Price, Break-Even, Net Profit, ROI, Competition, and Demand.
    """
    svc = marketplace or EbayMarketplaceService()
    if not svc.auth.is_configured:
        _update_catalog_run(
            run_id,
            status="failed",
            progress_percent=100,
            progress_message="Official eBay API credentials required for live matching.",
            error_message="Set EBAY_CLIENT_ID and EBAY_CLIENT_SECRET in Render Environment or Settings.",
            completed_at=utc_now_iso(),
        )
        return get_catalog_run_summary(run_id, user_id)

    with db_session() as conn:
        pending_rows = rows_to_dicts(
            conn.execute(
                """
                SELECT * FROM supplier_catalog_items
                WHERE run_id = ? AND analyzed_status = 'pending'
                ORDER BY row_index ASC
                LIMIT ?
                """,
                (run_id, max(1, min(int(analyze_limit), 250))),
            ).fetchall()
        )

    if not pending_rows:
        _refresh_run_totals(run_id)
        _update_catalog_run(
            run_id,
            status="completed",
            progress_percent=100,
            progress_message="All pending catalog rows have been synced with live eBay market data.",
            completed_at=utc_now_iso(),
        )
        return get_catalog_run_summary(run_id, user_id)

    _update_catalog_run(
        run_id,
        status="running",
        progress_percent=30,
        progress_message=f"Matching {len(pending_rows)} supplier SKUs against live eBay USA API...",
    )

    p_kwargs = _build_profit_kwargs(fee_settings)
    sem = asyncio.Semaphore(6)
    first_fatal_err: Optional[str] = None

    async def _evaluate_item(row: Dict[str, Any]) -> Dict[str, Any]:
        nonlocal first_fatal_err
        async with sem:
            q_str = _clean_search_query(row["title"], row.get("brand", ""), row.get("upc", ""))
            if not q_str:
                return {"id": row["id"], "analyzed_status": "no_match", "opportunity_tier": "No eBay Match", "rank_score": -1.0}
            try:
                res = await svc.search_browse(
                    query=q_str,
                    condition="NEW",
                    limit=20,
                    user_id=user_id,
                )
            except EbayCredentialsMissingError as exc:
                first_fatal_err = str(exc)
                return {"id": row["id"], "analyzed_status": "error"}
            except Exception as exc:
                return {"id": row["id"], "analyzed_status": "no_match", "opportunity_tier": "No eBay Match", "rank_score": -1.0, "err": str(exc)}

            matches = res.get("items") or []
            active_count = int(res.get("total_marketplace_matches") or len(matches))
            if not matches:
                return {
                    "id": row["id"],
                    "analyzed_status": "no_match",
                    "ebay_active_listings": 0,
                    "competition_level": "Low",
                    "demand_level": "No eBay Listings",
                    "opportunity_tier": "No eBay Match",
                    "rank_score": -1.0,
                }

            # Enrich top 5 matched eBay listings concurrently to inspect real getItem sold demand
            top_matches = matches[:5]
            try:
                await svc.enrich_items_details(top_matches, max_items=5, user_id=user_id)
            except Exception:
                pass

            prices = sorted(float(m.get("price_usd") or 0.0) for m in matches if float(m.get("price_usd") or 0.0) > 0)
            lowest_p = round(prices[0], 2) if prices else 0.0
            median_p = round(statistics.median(prices), 2) if prices else 0.0
            avg_p = round(sum(prices) / len(prices), 2) if prices else 0.0

            # Pick the highest-demand competing match on eBay as benchmark
            top_by_sold = sorted(
                top_matches,
                key=lambda m: (int(m.get("total_listing_sold_qty") or 0), float(m.get("price_usd") or 0.0)),
                reverse=True,
            )
            best_match = top_by_sold[0]
            ebay_sold_qty = best_match.get("total_listing_sold_qty")
            sold_num = int(ebay_sold_qty or 0)

            # Recommended competitive eBay listing price derived strictly from live market prices
            # Positioned slightly below market median/avg to win Buy-Box velocity without fabricating prices
            if median_p > 0:
                competitive_target = round(max(lowest_p, min(median_p, avg_p * 0.98) * 0.98), 2)
            else:
                competitive_target = lowest_p
            if competitive_target <= 0:
                competitive_target = round(float(best_match.get("price_usd") or 0.0), 2)

            profit_res = calculate_ebay_profit(
                selling_price=max(0.01, competitive_target),
                supplier_cost=float(row["supplier_cost"] or 0.0),
                shipping_cost=float(row["supplier_shipping"] or 0.0),
                **p_kwargs,
            )
            net_profit = round(float(profit_res["estimated_net_profit"]), 2)
            margin_pct = round(float(profit_res["profit_margin_percent"]), 1)
            roi_pct = round(float(profit_res["roi_percent"]), 1)
            breakeven = round(float(profit_res["breakeven_selling_price"]), 2)

            comp_level = classify_competition(active_count)
            if ebay_sold_qty is None:
                demand_label = "No Sold Data"
            elif sold_num >= 50:
                demand_label = f"High ({sold_num} sold)"
            elif sold_num >= 10:
                demand_label = f"Moderate ({sold_num} sold)"
            elif sold_num > 0:
                demand_label = f"Early ({sold_num} sold)"
            else:
                demand_label = "0 Sold"

            tier, score = _score_supplier_opportunity(
                active_count=active_count,
                sold_qty=ebay_sold_qty,
                net_profit=net_profit,
                margin_pct=margin_pct,
                roi_pct=roi_pct,
            )

            return {
                "id": row["id"],
                "ebay_item_id": best_match.get("ebay_item_id") or "",
                "ebay_match_title": best_match.get("title") or "",
                "ebay_match_url": best_match.get("item_web_url") or "",
                "ebay_image_url": best_match.get("image_url") or "",
                "ebay_active_listings": active_count,
                "competition_level": comp_level,
                "ebay_lowest_price": lowest_p,
                "ebay_median_price": median_p,
                "ebay_avg_price": avg_p,
                "ebay_sold_qty": ebay_sold_qty,
                "demand_level": demand_label,
                "recommended_list_price": competitive_target,
                "breakeven_price": breakeven,
                "estimated_net_profit": net_profit,
                "profit_margin_pct": margin_pct,
                "roi_pct": roi_pct,
                "opportunity_tier": tier,
                "rank_score": score,
                "analyzed_status": "matched" if net_profit > 0 else "unprofitable",
                "profit_breakdown_json": json.dumps(profit_res),
            }

    eval_results = await asyncio.gather(*[_evaluate_item(r) for r in pending_rows])

    if first_fatal_err:
        _update_catalog_run(
            run_id,
            status="failed",
            progress_percent=100,
            progress_message="eBay credentials missing or invalid.",
            error_message=first_fatal_err,
            completed_at=utc_now_iso(),
        )
        return get_catalog_run_summary(run_id, user_id)

    with db_session() as conn:
        for upd in eval_results:
            row_id = upd.pop("id")
            upd.pop("err", None)
            if not upd:
                continue
            cols = ", ".join(f"{k} = ?" for k in upd.keys())
            vals = list(upd.values()) + [row_id]
            conn.execute(f"UPDATE supplier_catalog_items SET {cols} WHERE id = ?", vals)

    stats = _refresh_run_totals(run_id)
    pending_left = stats["pending_count"]
    msg = (
        f"Synced {stats['ebay_matched_count']:,} of {stats['unique_rows_count']:,} SKUs with live eBay USA data: "
        f"{stats['profitable_count']:,} profitable, {stats['low_comp_winners_count']:,} Low-Competition winners ranked at top."
    )
    if pending_left > 0:
        msg += f" ({pending_left:,} more SKUs ready for 'Analyze Next Batch'.)"

    _update_catalog_run(
        run_id,
        status="completed",
        progress_percent=100,
        progress_message=msg,
        completed_at=utc_now_iso(),
    )
    return get_catalog_run_summary(run_id, user_id)


def _refresh_run_totals(run_id: str) -> Dict[str, int]:
    with db_session() as conn:
        counts = conn.execute(
            """
            SELECT
                COUNT(*) AS total_cnt,
                SUM(CASE WHEN analyzed_status IN ('matched', 'unprofitable', 'no_match') THEN 1 ELSE 0 END) AS synced_cnt,
                SUM(CASE WHEN analyzed_status = 'matched' AND estimated_net_profit > 0 THEN 1 ELSE 0 END) AS prof_cnt,
                SUM(CASE WHEN analyzed_status = 'matched' AND competition_level = 'Low' AND estimated_net_profit > 0 THEN 1 ELSE 0 END) AS low_win_cnt,
                SUM(CASE WHEN analyzed_status = 'pending' THEN 1 ELSE 0 END) AS pending_cnt
            FROM supplier_catalog_items
            WHERE run_id = ?
            """,
            (run_id,),
        ).fetchone()
        total_cnt = int((counts["total_cnt"] if counts else 0) or 0)
        synced_cnt = int((counts["synced_cnt"] if counts else 0) or 0)
        prof_cnt = int((counts["prof_cnt"] if counts else 0) or 0)
        low_win_cnt = int((counts["low_win_cnt"] if counts else 0) or 0)
        pending_cnt = int((counts["pending_cnt"] if counts else 0) or 0)
        conn.execute(
            """
            UPDATE supplier_catalog_runs
            SET ebay_matched_count = ?, profitable_count = ?, low_comp_winners_count = ?
            WHERE id = ?
            """,
            (synced_cnt, prof_cnt, low_win_cnt, run_id),
        )
    return {
        "unique_rows_count": total_cnt,
        "ebay_matched_count": synced_cnt,
        "profitable_count": prof_cnt,
        "low_comp_winners_count": low_win_cnt,
        "pending_count": pending_cnt,
    }


def get_catalog_run_summary(run_id: str, user_id: str) -> Optional[Dict[str, Any]]:
    with db_session() as conn:
        row = row_to_dict(
            conn.execute(
                "SELECT * FROM supplier_catalog_runs WHERE id = ? AND user_id = ?",
                (run_id, user_id),
            ).fetchone()
        )
    if not row:
        return None
    row["summary"] = json.loads(row.pop("summary_json", "{}") or "{}")
    return row


def list_catalog_runs(user_id: str, limit: int = 15) -> List[Dict[str, Any]]:
    with db_session() as conn:
        rows = rows_to_dicts(
            conn.execute(
                """
                SELECT id, supplier_name, file_name, total_uploaded_rows, unique_rows_count,
                       ebay_matched_count, profitable_count, low_comp_winners_count,
                       status, progress_percent, progress_message, created_at, completed_at
                FROM supplier_catalog_runs
                WHERE user_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        )
    return rows


def get_catalog_run_page(
    run_id: str,
    user_id: str,
    page: int = 1,
    page_size: int = 50,
    filter_mode: str = "all",
    sort_by: str = "rank_desc",
    search: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    run_meta = get_catalog_run_summary(run_id, user_id)
    if not run_meta:
        return None

    clauses = ["run_id = ?"]
    params: List[Any] = [run_id]

    if filter_mode == "winners":
        clauses.append("analyzed_status = 'matched' AND estimated_net_profit > 0")
    elif filter_mode == "low_comp":
        clauses.append("competition_level = 'Low' AND estimated_net_profit > 0")
    elif filter_mode == "matched":
        clauses.append("analyzed_status IN ('matched', 'unprofitable')")
    elif filter_mode == "unprofitable":
        clauses.append("analyzed_status = 'unprofitable'")
    elif filter_mode == "pending":
        clauses.append("analyzed_status = 'pending'")

    if search and search.strip():
        q_like = f"%{search.strip().lower()}%"
        clauses.append("(LOWER(title) LIKE ? OR LOWER(sku) LIKE ? OR LOWER(upc) LIKE ? OR LOWER(brand) LIKE ?)")
        params.extend([q_like, q_like, q_like, q_like])

    where_sql = " AND ".join(clauses)
    order_map = {
        "rank_desc": "rank_score DESC, estimated_net_profit DESC, row_index ASC",
        "low_comp": "CASE WHEN ebay_active_listings IS NULL THEN 9999999 ELSE ebay_active_listings END ASC, rank_score DESC",
        "profit_desc": "CASE WHEN estimated_net_profit IS NULL THEN -999999 ELSE estimated_net_profit END DESC, rank_score DESC",
        "roi_desc": "CASE WHEN roi_pct IS NULL THEN -999999 ELSE roi_pct END DESC, rank_score DESC",
        "cost_asc": "landed_cost ASC, row_index ASC",
        "row_asc": "row_index ASC",
    }
    order_sql = order_map.get(sort_by, order_map["rank_desc"])

    p_size = max(10, min(int(page_size), 200))
    with db_session() as conn:
        tot_row = conn.execute(f"SELECT COUNT(*) AS cnt FROM supplier_catalog_items WHERE {where_sql}", params).fetchone()
        total_items = int((tot_row["cnt"] if tot_row else 0) or 0)
        total_pages = max(1, (total_items + p_size - 1) // p_size)
        safe_page = min(max(1, int(page)), total_pages)
        offset = (safe_page - 1) * p_size
        items = rows_to_dicts(
            conn.execute(
                f"SELECT * FROM supplier_catalog_items WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                params + [p_size, offset],
            ).fetchall()
        )

    for it in items:
        it["profit_breakdown"] = json.loads(it.pop("profit_breakdown_json", "{}") or "{}")

    return {
        **run_meta,
        "items": items,
        "pagination": {
            "page": safe_page,
            "page_size": p_size,
            "total_items": total_items,
            "total_pages": total_pages,
        },
    }


def export_catalog_run_bytes(
    run_id: str,
    user_id: str,
    fmt: str = "csv",
    filter_mode: str = "all",
) -> Tuple[bytes, str, str]:
    run_meta = get_catalog_run_summary(run_id, user_id)
    if not run_meta:
        raise ValueError("Supplier catalog run not found.")

    clauses = ["run_id = ?"]
    params: List[Any] = [run_id]
    if filter_mode == "winners":
        clauses.append("analyzed_status = 'matched' AND estimated_net_profit > 0")
    elif filter_mode == "low_comp":
        clauses.append("competition_level = 'Low' AND estimated_net_profit > 0")
    where_sql = " AND ".join(clauses)

    with db_session() as conn:
        rows = rows_to_dicts(
            conn.execute(
                f"SELECT * FROM supplier_catalog_items WHERE {where_sql} ORDER BY rank_score DESC, row_index ASC LIMIT 50000",
                params,
            ).fetchall()
        )

    if fmt == "xlsx":
        wb = Workbook()
        ws = wb.active
        ws.title = "Supplier Catalog Rank"
        header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        body_font = Font(name="Calibri", size=10, color="1E293B")
        link_font = Font(name="Calibri", size=10, color="2563EB", underline="single")
        ws.append([label for _, label in CATALOG_EXPORT_COLUMNS])
        for c_idx in range(1, len(CATALOG_EXPORT_COLUMNS) + 1):
            cell = ws.cell(row=1, column=c_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for r_idx, row in enumerate(rows, start=2):
            for c_idx, (key, _) in enumerate(CATALOG_EXPORT_COLUMNS, start=1):
                val = row.get(key)
                cell = ws.cell(row=r_idx, column=c_idx, value=val if val is not None else "")
                cell.font = body_font
                if key == "ebay_match_url" and isinstance(val, str) and val.startswith("http"):
                    cell.hyperlink = val
                    cell.font = link_font
        ws.freeze_panes = "A2"
        buf = io.BytesIO()
        wb.save(buf)
        return (
            buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            f"supplier_catalog_{run_id[:8]}.xlsx",
        )

    buf_csv = io.StringIO()
    writer = csv.writer(buf_csv)
    writer.writerow([label for _, label in CATALOG_EXPORT_COLUMNS])
    for row in rows:
        writer.writerow([row.get(key) if row.get(key) is not None else "" for key, _ in CATALOG_EXPORT_COLUMNS])
    return (
        buf_csv.getvalue().encode("utf-8-sig"),
        "text/csv; charset=utf-8",
        f"supplier_catalog_{run_id[:8]}.csv",
    )
