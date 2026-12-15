"""
Market Lens — Product Research, History, Saved Products & Export Router
Supports eBay USA category-scoped research with real API data only (no fabricated sales).
"""
import asyncio
import json
import statistics
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
import httpx

from backend.config import (
    ALLOWED_CATEGORY_IDS,
    EBAY_CATEGORY_TREE_ID,
    EBAY_ENDPOINTS,
    EBAY_TIMEOUT_SECONDS,
    HOME_AND_KITCHEN_CATEGORIES,
    SALES_WINDOWS,
    get_ebay_runtime_config,
)
from backend.database import db_session, row_to_dict, rows_to_dicts, utc_now_iso
from backend.models import ExportRequest, ProductSearchRequest, SaveProductRequest
from backend.security import get_current_user
from backend.services.analytics_engine import classify_competition, compute_opportunity_score, enrich_product_list
from backend.services.apify_sold import ApifySoldService, search_third_party_sold_items
from backend.services.category_catalog import get_category_tree_payload, resolve_category_label
from backend.services.ebay_auth import EbayAuthError, EbayCredentialsMissingError, EbayOAuthManager
from backend.services.ebay_client import EbayAPIClient, EbayAPIError, EbayScopeUnavailableError
from backend.services.ebay_marketplace import EbayMarketplaceService
from backend.services.exporter import generate_csv_bytes, generate_xlsx_bytes
from backend.services.private_label import annotate_and_filter_private_label
from backend.services.rapidapi_sold import (
    RapidApiSoldService,
    aggregate_sold_records_to_windows,
)
from backend.services.sales_velocity import apply_sales_velocity_to_list
from backend.services.subscription import enforce_quota

router = APIRouter(prefix="/api/research", tags=["Product Research"])


@router.get("/categories")
def list_home_kitchen_categories() -> Dict[str, Any]:
    tree = get_category_tree_payload()
    return {
        "marketplace": "EBAY_US",
        "vertical": "All eBay USA Categories",
        "categories": [
            {"category_id": cid, "name": name}
            for cid, name in sorted(HOME_AND_KITCHEN_CATEGORIES.items(), key=lambda x: x[1])
        ],
        "category_tree": tree["categories"],
        "subcategories_flat": tree["subcategories_flat"],
    }


@router.get("/categories/tree")
async def get_full_category_tree(
    parent_id: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    """Return all supported eBay USA categories & subcategories (enriched live if parent_id & eBay configured)."""
    payload = get_category_tree_payload()
    if parent_id and parent_id != "all":
        svc = EbayMarketplaceService()
        if svc.auth.is_configured:
            try:
                live_children = await svc.get_taxonomy_subcategories(parent_id)
                if live_children:
                    payload["live_subcategories"] = live_children
            except Exception:
                pass
    return payload


@router.post("/search")
async def search_products(
    req: ProductSearchRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    enforce_quota(current_user, "product_search")
    client = EbayAPIClient()
    fee_settings = json.loads(current_user.get("fee_settings_json") or "{}")
    session_id = str(uuid.uuid4())
    now = utc_now_iso()

    try:
        cat_id_clean = (req.category_id or "").strip()
        use_general_catalog = bool(cat_id_clean and cat_id_clean not in ALLOWED_CATEGORY_IDS)
        if use_general_catalog:
            svc = EbayMarketplaceService()
            browse_res = await svc.search_browse(
                query=req.query.strip(),
                category_id=None if cat_id_clean.lower() == "all" else cat_id_clean,
                min_price=req.min_price,
                max_price=req.max_price,
                condition=req.condition,
                sort_by=req.sort_by,
                limit=req.limit,
                user_id=current_user["id"],
            )
            browse_res["excluded_non_home_kitchen"] = 0
        else:
            browse_res = await client.search_active_home_kitchen(
                query=req.query.strip(),
                category_id=req.category_id,
                min_price=req.min_price,
                max_price=req.max_price,
                condition=req.condition,
                sort_by=req.sort_by,
                limit=req.limit,
                user_id=current_user["id"],
            )
    except EbayCredentialsMissingError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "EBAY_CREDENTIALS_MISSING",
                "message": str(exc),
                "setup_url": "https://developer.ebay.com/",
            },
        )
    except (EbayAuthError, EbayAPIError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "EBAY_API_ERROR", "message": str(exc)},
        )

    # Optionally check Marketplace Insights API for verified 30-day sales if enabled
    verified_sales_map: Dict[str, int] = {}
    data_source = browse_res["source"]
    if get_ebay_runtime_config()["enable_marketplace_insights"]:
        try:
            sold_res = await client.search_verified_sold_items(
                query=req.query.strip(),
                category_id=req.category_id or "20625",
                limit=50,
                user_id=current_user["id"],
            )
            for s_item in sold_res.get("items", []):
                sid = str(s_item.get("itemId", ""))
                qty = s_item.get("totalSoldQuantity")
                if sid and qty is not None:
                    verified_sales_map[sid] = int(qty)
            data_source = f"{browse_res['source']} + {sold_res['source']}"
        except EbayScopeUnavailableError:
            pass

    # Enrich results concurrently with Browse getItems / getItem (`estimatedSoldQuantity` & listing age)
    if browse_res["items"]:
        svc_detail = EbayMarketplaceService()
        has_sold = await svc_detail.enrich_items_details(
            browse_res["items"],
            max_items=100,
            user_id=current_user["id"],
        )
        if has_sold:
            data_source = f"{data_source} + getItem"

    enriched = enrich_product_list(
        items=browse_res["items"],
        total_marketplace_matches=browse_res["total_marketplace_matches"],
        verified_sales_map=verified_sales_map,
        fee_settings=fee_settings,
    )

    # Optional Apify / RapidAPI sold-history fallback for 7 / 15 / 30 / 60 / 90 day dates when Insights is unavailable
    market_sold_windows: Optional[Dict[str, Dict[str, Any]]] = None
    apify_svc = ApifySoldService()
    rapid_svc = RapidApiSoldService()
    historical_sold_source: Optional[str] = "eBay Marketplace Insights v1_beta" if verified_sales_map else None
    historical_sold_error: Optional[str] = None
    if not verified_sales_map and (apify_svc.is_configured or rapid_svc.is_configured) and enriched["products"]:
        fb_res = await search_third_party_sold_items(
            query=req.query.strip(),
            category_id=None if cat_id_clean.lower() in ("", "all") else cat_id_clean,
            max_results=200,
        )
        if (fb_res or {}).get("error"):
            historical_sold_error = (fb_res or {})["error"]
        r_items = (fb_res or {}).get("items") or []
        if r_items:
            agg = aggregate_sold_records_to_windows(
                sold_records=r_items,
                active_listings=enriched["products"],
                windows=SALES_WINDOWS,
            )
            market_sold_windows = agg["window_totals"]
            historical_sold_source = (fb_res or {}).get("source") or "Third-Party eBay Sold API"
            data_source = f"{data_source} + {historical_sold_source}"
            enriched["summary"]["verified_sales_available"] = True
            enriched["summary"]["total_verified_30d_sales"] = int((market_sold_windows.get("30") or {}).get("sold_items") or 0)
            for p in enriched["products"]:
                eid = str(p.get("ebay_item_id") or "")
                win_map = agg["by_item_window"].get(eid)
                if win_map:
                    p["sales_by_window"] = win_map
                    p["verified_sales_30d"] = int(win_map.get("30") or 0)
                    p["sales_data_status"] = f"Live ({historical_sold_source})"
                    p["sales_data_source"] = historical_sold_source
                    if isinstance(p.get("data_provenance"), dict):
                        p["data_provenance"]["verified_sales_30d"] = f"Live Sold Dates via {historical_sold_source}"
                    # Revenue must follow the verified 30d count, not the pre-enrichment lifetime estimate.
                    _price = float(p.get("price_usd") or 0.0)
                    if _price > 0:
                        _rev = round(_price * int(p["verified_sales_30d"]), 2)
                        p["estimated_monthly_revenue"] = _rev
                        p["total_sales_value_usd"] = _rev
                        p["total_sales_value_provenance"] = "Calculated from verified 30-day sales count x current price (verified period)"
                if eid in agg["by_item_last_sold"]:
                    p["last_sold_date"] = agg["by_item_last_sold"][eid]

    enriched["products"], _ = annotate_and_filter_private_label(
        enriched["products"],
        exclude_private_label=False,
    )
    enriched["products"] = apply_sales_velocity_to_list(enriched["products"], record_snapshot=True)

    # Per-product competition: title-scoped Browse totals instead of one shared query total.
    # Each row gets its own competing-listings count, level, and recomputed opportunity score.
    svc_comp = EbayMarketplaceService()
    if enriched["products"] and svc_comp.auth.is_configured:
        comp_sem = asyncio.Semaphore(8)

        async def _enrich_competition(prod: Dict[str, Any]) -> None:
            async with comp_sem:
                core_title = " ".join(str(prod.get("title") or "").split()[:6])
                if not core_title:
                    return
                try:
                    cres = await svc_comp.search_browse(
                        query=core_title,
                        category_id=(prod.get("category_id") or None),
                        limit=1,
                        user_id=current_user["id"],
                    )
                    cnt = int(cres.get("total_marketplace_matches") or 0)
                except Exception:
                    return
                prod["active_listings_count"] = cnt
                prod["competition_listings"] = cnt
                prod["competition_level"] = classify_competition(cnt)
                opp = compute_opportunity_score(
                    price_usd=float(prod.get("price_usd") or 0.0),
                    active_listings=cnt,
                    verified_sales_30d=prod.get("verified_sales_30d"),
                    seller_feedback_percent=prod.get("seller_feedback_percent"),
                    total_listing_sold_qty=prod.get("total_listing_sold_qty"),
                )
                prod["opportunity_score"] = opp["score"]
                prod["opportunity_details"] = opp

        await asyncio.gather(*[_enrich_competition(p) for p in enriched["products"]])
        _scores = [float(p.get("opportunity_score") or 0) for p in enriched["products"]]
        if _scores:
            enriched["summary"]["average_opportunity_score"] = round(statistics.mean(_scores), 1)
        _counts = [int(p.get("active_listings_count") or 0) for p in enriched["products"]]
        if _counts:
            enriched["summary"]["competition_level"] = classify_competition(int(statistics.median(_counts)))

    with db_session() as conn:
        # Upsert researched products
        for p in enriched["products"]:
            conn.execute(
                """
                INSERT OR REPLACE INTO products
                    (ebay_item_id, legacy_item_id, marketplace_id, category_id, category_name,
                     title, item_web_url, image_url, price_usd, shipping_cost_usd, currency,
                     condition, buying_options, seller_username, seller_feedback_score,
                     seller_feedback_percent, verified_sales_30d, sales_data_status,
                     sales_data_source, total_listing_sold_qty, active_listings_count,
                     competition_level, demand_level, opportunity_score,
                     estimated_monthly_revenue, estimated_unit_profit, data_provenance_json,
                     last_researched_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    p["ebay_item_id"],
                    p.get("legacy_item_id"),
                    p["marketplace_id"],
                    p["category_id"],
                    p["category_name"],
                    p["title"],
                    p["item_web_url"],
                    p.get("image_url"),
                    p["price_usd"],
                    p.get("shipping_cost_usd", 0.0),
                    p.get("currency", "USD"),
                    p.get("condition"),
                    p.get("buying_options"),
                    p.get("seller_username"),
                    p.get("seller_feedback_score"),
                    p.get("seller_feedback_percent"),
                    p.get("verified_sales_30d"),
                    p["sales_data_status"],
                    p["sales_data_source"],
                    p.get("total_listing_sold_qty"),
                    p.get("active_listings_count"),
                    p.get("competition_level"),
                    p.get("demand_level"),
                    p.get("opportunity_score"),
                    p.get("estimated_monthly_revenue"),
                    p.get("estimated_unit_profit"),
                    json.dumps(p.get("data_provenance", {})),
                    now,
                ),
            )

        scope_label = resolve_category_label(req.category_id, None) if req.category_id else "All eBay USA Categories"
        conn.execute(
            """
            INSERT INTO research_sessions
                (id, user_id, module, query_text, marketplace_id, category_scope,
                 result_count, data_source, status, summary_json, results_json, created_at)
            VALUES (?, ?, 'product_research', ?, 'EBAY_US', ?, ?, ?, 'completed', ?, ?, ?)
            """,
            (
                session_id,
                current_user["id"],
                req.query.strip(),
                scope_label,
                len(enriched["products"]),
                data_source,
                json.dumps(enriched["summary"]),
                json.dumps(enriched["products"]),
                now,
            ),
        )

    return {
        "session_id": session_id,
        "query": req.query.strip(),
        "marketplace": "EBAY_US",
        "category_scope": scope_label,
        "data_source": data_source,
        "fetched_at": now,
        "excluded_non_home_kitchen": browse_res["excluded_non_home_kitchen"],
        "historical_sold_source": historical_sold_source,
        "historical_sold_error": historical_sold_error,
        "apify_configured": apify_svc.is_configured,
        "rapidapi_configured": rapid_svc.is_configured,
        "market_sold_windows": market_sold_windows,
        "summary": enriched["summary"],
        "products": enriched["products"],
    }


@router.get("/item/{ebay_item_id:path}")
async def get_product_detail(
    ebay_item_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """Fetch live item detail (including estimatedSoldQuantity if available) from Browse API."""
    client = EbayAPIClient()
    if client.auth.is_configured:
        try:
            detail = await client.get_item_details(ebay_item_id, user_id=current_user["id"])
            return {"source": "eBay Browse API v1 (Live getItem)", "product": detail}
        except EbayAPIError as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    # Fallback to user's own stored snapshot if already researched
    with db_session() as conn:
        row = row_to_dict(
            conn.execute("SELECT * FROM products WHERE ebay_item_id = ?", (ebay_item_id,)).fetchone()
        )
    if row:
        row["data_provenance"] = json.loads(row.pop("data_provenance_json", "{}"))
        return {"source": "Local Research Cache", "product": row}
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Product not found in cache and eBay API credentials are not configured.",
    )


@router.get("/history")
def get_research_history(
    limit: int = 30,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    with db_session() as conn:
        rows = rows_to_dicts(
            conn.execute(
                """
                SELECT id, module, query_text, marketplace_id, category_scope,
                       result_count, data_source, status, summary_json, created_at
                FROM research_sessions
                WHERE user_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (current_user["id"], min(limit, 100)),
            ).fetchall()
        )
    for r in rows:
        r["summary"] = json.loads(r.pop("summary_json", "{}"))
    return {"history": rows}


@router.get("/history/{session_id}")
def get_research_session(
    session_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    with db_session() as conn:
        row = row_to_dict(
            conn.execute(
                "SELECT * FROM research_sessions WHERE id = ? AND user_id = ?",
                (session_id, current_user["id"]),
            ).fetchone()
        )
    if not row:
        raise HTTPException(status_code=404, detail="Research session not found.")
    row["summary"] = json.loads(row.pop("summary_json", "{}"))
    row["results"] = json.loads(row.pop("results_json", "[]"))
    return row


@router.delete("/history/{session_id}")
def delete_research_session(
    session_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    with db_session() as conn:
        cur = conn.execute(
            "DELETE FROM research_sessions WHERE id = ? AND user_id = ?",
            (session_id, current_user["id"]),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Research session not found.")
    return {"status": "deleted", "session_id": session_id}


@router.get("/saved")
def list_saved_products(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db_session() as conn:
        rows = rows_to_dicts(
            conn.execute(
                """
                SELECT id, ebay_item_id, notes, product_snapshot_json, created_at
                FROM saved_products
                WHERE user_id = ?
                ORDER BY created_at DESC
                """,
                (current_user["id"],),
            ).fetchall()
        )
    items = []
    for r in rows:
        items.append({
            "id": r["id"],
            "ebay_item_id": r["ebay_item_id"],
            "notes": r["notes"],
            "created_at": r["created_at"],
            "product": json.loads(r["product_snapshot_json"]),
        })
    return {"saved_products": items}


@router.post("/saved", status_code=status.HTTP_201_CREATED)
def save_product(
    req: SaveProductRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    enforce_quota(current_user, "save_product")
    saved_id = str(uuid.uuid4())
    now = utc_now_iso()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO saved_products (id, user_id, ebay_item_id, notes, product_snapshot_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, ebay_item_id) DO UPDATE SET
                notes = excluded.notes,
                product_snapshot_json = excluded.product_snapshot_json
            """,
            (saved_id, current_user["id"], req.ebay_item_id, req.notes, json.dumps(req.product_snapshot), now),
        )
    return {"status": "saved", "ebay_item_id": req.ebay_item_id, "created_at": now}


@router.delete("/saved/{ebay_item_id:path}")
def remove_saved_product(
    ebay_item_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    with db_session() as conn:
        cur = conn.execute(
            "DELETE FROM saved_products WHERE user_id = ? AND ebay_item_id = ?",
            (current_user["id"], ebay_item_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Saved product not found.")
    return {"status": "removed", "ebay_item_id": ebay_item_id}


@router.post("/export")
def export_research(
    req: ExportRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Response:
    products: List[Dict[str, Any]] = []
    if req.session_id:
        with db_session() as conn:
            row = conn.execute(
                "SELECT results_json FROM research_sessions WHERE id = ? AND user_id = ?",
                (req.session_id, current_user["id"]),
            ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Research session not found.")
        products = json.loads(row["results_json"])
    elif req.products is not None:
        products = req.products
    else:
        raise HTTPException(status_code=400, detail="Provide either session_id or products to export.")

    safe_prefix = "".join(c for c in req.filename_prefix if c.isalnum() or c in ("_", "-")) or "market_lens"
    if req.format.lower() == "xlsx":
        data = generate_xlsx_bytes(products)
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{safe_prefix}.xlsx"'},
        )
    data = generate_csv_bytes(products)
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{safe_prefix}.csv"'},
    )


@router.get("/saved/export")
def export_saved_products(
    format: str = Query("csv"),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Response:
    """Export all saved products belonging to the authenticated user."""
    with db_session() as conn:
        rows = rows_to_dicts(
            conn.execute(
                """
                SELECT product_snapshot_json
                FROM saved_products
                WHERE user_id = ?
                ORDER BY created_at DESC
                """,
                (current_user["id"],),
            ).fetchall()
        )
    products = [json.loads(r["product_snapshot_json"]) for r in rows]
    if format.lower() == "xlsx":
        data = generate_xlsx_bytes(products, sheet_title="Saved Products")
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="market_lens_saved_products.xlsx"'},
        )
    data = generate_csv_bytes(products)
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="market_lens_saved_products.csv"'},
    )


@router.get("/verify-categories")
async def verify_taxonomy_categories(
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """Verify official EBAY_US Home & Garden / Kitchen category tree via eBay Commerce Taxonomy API v1."""
    oauth = EbayOAuthManager()
    if not oauth.is_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "EBAY_CREDENTIALS_MISSING",
                "message": "Configure EBAY_CLIENT_ID and EBAY_CLIENT_SECRET to verify live eBay Taxonomy categories.",
            },
        )
    try:
        token = await oauth.get_access_token()
        base = EBAY_ENDPOINTS[oauth.env]["taxonomy_tree"]
        url = f"{base}/{EBAY_CATEGORY_TREE_ID}/get_category_subtree"
        async with httpx.AsyncClient(timeout=EBAY_TIMEOUT_SECONDS) as client:
            resp = await client.get(
                url,
                params={"category_id": "20625"},
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
        if resp.status_code != 200:
            raise HTTPException(
                status_code=502,
                detail={"code": "EBAY_TAXONOMY_ERROR", "message": f"eBay Taxonomy API HTTP {resp.status_code}: {resp.text[:300]}"},
            )
        payload = resp.json()
        node = payload.get("categorySubtreeNode", {})
        cat = node.get("category", {})
        children = node.get("childCategoryTreeNodes", [])
        return {
            "status": "verified",
            "environment": oauth.env,
            "category_tree_id": payload.get("categoryTreeId", EBAY_CATEGORY_TREE_ID),
            "category_tree_version": payload.get("categoryTreeVersion"),
            "verified_root": cat,
            "child_subcategories_count": len(children),
            "sample_subcategories": [
                c.get("category", {}) for c in children[:10] if c.get("category")
            ],
        }
    except (EbayCredentialsMissingError, EbayAuthError) as exc:
        raise HTTPException(status_code=502, detail={"code": "EBAY_AUTH_ERROR", "message": str(exc)})
