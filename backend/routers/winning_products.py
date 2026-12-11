"""
Market Lens â€” 100 Winning Products Automated Discovery Router
"""
import json
from typing import Any, Dict, Optional

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from backend.database import db_session
from backend.security import get_current_user
from backend.services.category_catalog import resolve_category_label
from backend.config import DEFAULT_MIN_VERIFIED_SALES_30D, DEFAULT_WINNING_TARGET_COUNT
from backend.services.exporter import generate_csv_bytes, generate_xlsx_bytes
from backend.services.subscription import enforce_quota
from backend.services.winning_products import (
    create_discovery_run,
    execute_winning_products_run,
    get_discovery_run,
    list_discovery_runs,
)

router = APIRouter(prefix="/api/winning-products", tags=["100 Winning Products"])


class WinningRunRequest(BaseModel):
    category_id: Optional[str] = Field(default="11700", description="Root eBay USA category ID or 'all'")
    subcategory_id: Optional[str] = Field(default=None, description="Subcategory ID or None for all subcategories")
    min_sales_30d: int = Field(default=DEFAULT_MIN_VERIFIED_SALES_30D, ge=1, le=500)
    exclude_private_label: bool = Field(default=True)
    strict_30d_sales: bool = Field(default=False)


@router.post("/run")
async def start_winning_products_discovery(
    background_tasks: BackgroundTasks,
    req: WinningRunRequest = Body(default_factory=WinningRunRequest),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Automated discovery across selected eBay USA Category & Subcategory.
    Runs asynchronously in the background so the UI stays responsive with live progress updates.
    """
    enforce_quota(current_user, "winning_run")
    cat_label = resolve_category_label(req.category_id, req.subcategory_id)
    run_id = create_discovery_run(
        user_id=current_user["id"],
        min_verified_sales_30d=req.min_sales_30d,
        target_count=DEFAULT_WINNING_TARGET_COUNT,
        category_label=cat_label,
    )
    fee_settings = json.loads(current_user.get("fee_settings_json") or "{}")
    background_tasks.add_task(
        execute_winning_products_run,
        run_id,
        current_user["id"],
        None,
        fee_settings,
        req.category_id,
        req.subcategory_id,
        req.min_sales_30d,
        req.exclude_private_label,
        req.strict_30d_sales,
    )
    return {
        "run_id": run_id,
        "status": "queued",
        "category_label": cat_label,
        "min_verified_sales_30d": req.min_sales_30d,
        "target_count": DEFAULT_WINNING_TARGET_COUNT,
        "message": f"Automated eBay USA discovery started ({cat_label}, >= {req.min_sales_30d} verified 30d sales, target 100).",
    }


@router.get("/runs")
def get_runs_history(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return {"runs": list_discovery_runs(current_user["id"])}


@router.get("/runs/{run_id}")
def get_run_status_and_results(
    run_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=4, le=100),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    run = get_discovery_run(run_id, current_user["id"])
    if not run:
        raise HTTPException(status_code=404, detail="Discovery run not found.")

    all_results = run["results"]
    total = len(all_results)
    start = (page - 1) * page_size
    end = start + page_size
    page_items = all_results[start:end]

    return {
        "id": run["id"],
        "status": run["status"],
        "progress_percent": run["progress_percent"],
        "progress_message": run["progress_message"],
        "target_count": run["target_count"],
        "qualifying_count": run["qualifying_count"],
        "min_verified_sales_30d": run["min_verified_sales_30d"],
        "verified_sales_available": run["verified_sales_available"],
        "data_source": run["data_source"],
        "error_message": run["error_message"],
        "created_at": run["created_at"],
        "completed_at": run["completed_at"],
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_items": total,
            "total_pages": max(1, (total + page_size - 1) // page_size),
        },
        "products": page_items,
    }


@router.get("/runs/{run_id}/export")
def export_winning_run(
    run_id: str,
    format: str = Query("csv"),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Response:
    """Export all qualifying products from a discovery run (up to 100, not just the active page)."""
    run = get_discovery_run(run_id, current_user["id"])
    if not run:
        raise HTTPException(status_code=404, detail="Discovery run not found.")
    products = run["results"]
    short_id = run_id[:8]
    if format.lower() == "xlsx":
        data = generate_xlsx_bytes(products, sheet_title="100 Winning Products")
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="market_lens_winning_{short_id}.xlsx"'},
        )
    data = generate_csv_bytes(products)
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="market_lens_winning_{short_id}.csv"'},
    )


@router.delete("/history")
def reset_discovery_seen_history(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    """Clear local run-display history only. Global permanent duplicate-memory is preserved to prevent repeats."""
    with db_session() as conn:
        cur = conn.execute(
            "DELETE FROM winning_discovery_history WHERE user_id = ?",
            (current_user["id"],),
        )
    # Intentionally do NOT clear winning_discovery_seen (global permanent dedupe memory).
    return {
        "status": "cleared",
        "cleared_product_ids": cur.rowcount,
        "global_dedupe_memory_preserved": True,
        "message": "Run display history cleared. Global duplicate-prevention memory was preserved.",
    }


