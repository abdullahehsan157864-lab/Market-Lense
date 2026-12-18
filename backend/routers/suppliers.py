"""
Market Lens — Supplier Intelligence API Router
Provides:
1. US Supplier Finder (discover verified US blind-shipping dropship suppliers, excluding middlemen)
2. Supplier Link Inspector & Outreach Email Builder
3. Saved US Suppliers Database (persistent bookmarks & email tracking)
4. Supplier Catalog Analyzer (CSV/XLSX/Paste up to 100,000 SKUs -> Live eBay Demand,
   Competition, Optimal Listing Price, 2026 Profit Calculation, Top-Winner Ranking & Export)
"""
import base64
import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from backend.security import get_current_user
from backend.services.supplier_catalog import (
    create_and_ingest_catalog_run,
    export_catalog_run_bytes,
    get_catalog_run_page,
    get_catalog_run_summary,
    list_catalog_runs,
    sync_catalog_batch_with_ebay,
)
from backend.services.us_suppliers import (
    clear_user_seen_suppliers,
    delete_saved_supplier,
    discover_us_suppliers,
    inspect_supplier_website,
    list_saved_suppliers,
    save_supplier_record,
)

router = APIRouter(prefix="/api/suppliers", tags=["Supplier Intelligence"])

_SAMPLE_SUPPLIER_CSV = """SKU,Title,Brand,UPC,Cost,Shipping,Category
US-HK-101,Stainless Steel Garlic Press Rocker Heavy Duty,KitchenPro,712345678901,4.85,1.95,Home & Kitchen
US-HK-102,Gooseneck Electric Pour Over Coffee Kettle 0.8L,BrewCraft,712345678902,18.50,4.50,Home & Kitchen
US-HK-103,Portable Mini USB Blender Bottle 380ml,HydroBlend,712345678903,7.90,2.80,Home & Kitchen
US-HK-104,Bamboo Magnetic Knife Block Countertop Holder,ChefStand,712345678904,11.20,3.25,Home & Kitchen
US-HK-105,Digital Instant Read Meat Thermometer Waterproof,ThermoFast,712345678905,5.10,1.75,Home & Kitchen
US-HK-106,Heavy Duty Silicone Baking Mat Nonstick Set of 3,BakeEase,712345678906,4.40,1.60,Home & Kitchen
"""


class SupplierDiscoverRequest(BaseModel):
    category: str = Field(default="Home & Kitchen")
    keyword: Optional[str] = Field(default=None)
    exclude_domains: List[str] = Field(default_factory=list)
    require_blind_shipping: bool = Field(default=True)
    require_fast_24h: bool = Field(default=True)
    free_account_only: bool = Field(default=True)
    max_results: int = Field(default=8, ge=1, le=15)
    skip: int = Field(default=0, ge=0)


class SupplierInspectRequest(BaseModel):
    url: str = Field(min_length=3, max_length=500)
    category: str = Field(default="Home & Kitchen")


class SaveSupplierRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    website_url: str = Field(min_length=3, max_length=500)
    category: str = Field(default="Home & Kitchen")
    emails: List[str] = Field(default_factory=list)
    primary_email: Optional[str] = Field(default=None)
    phone: Optional[str] = Field(default="")
    contact_url: Optional[str] = Field(default="")
    wholesale_url: Optional[str] = Field(default="")
    dispatch_speed: Optional[str] = Field(default="")
    blind_shipping: Optional[str] = Field(default="")
    dropship_friendly: Optional[str] = Field(default="")
    shipping_notes: Optional[str] = Field(default="")
    catalog_formats: Optional[str] = Field(default="")
    signals: Dict[str, Any] = Field(default_factory=dict)
    notes: Optional[str] = Field(default=None)
    status: str = Field(default="saved")


class CatalogAnalyzeJsonRequest(BaseModel):
    supplier_name: str = Field(default="US Wholesale Supplier", max_length=120)
    file_name: str = Field(default="supplier_catalog.csv", max_length=120)
    file_base64: Optional[str] = Field(default=None)
    pasted_text: Optional[str] = Field(default=None)
    analyze_limit: int = Field(default=30, ge=5, le=250)


class CatalogSyncNextRequest(BaseModel):
    analyze_limit: int = Field(default=40, ge=5, le=250)


@router.post("/discover")
async def discover_suppliers_endpoint(
    req: SupplierDiscoverRequest = Body(default_factory=SupplierDiscoverRequest),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    return await discover_us_suppliers(
        user_id=current_user["id"],
        category=req.category,
        keyword=req.keyword,
        exclude_domains={d.lower().strip() for d in req.exclude_domains if d},
        require_blind_shipping=req.require_blind_shipping,
        require_fast_24h=req.require_fast_24h,
        free_account_only=req.free_account_only,
        max_results=req.max_results,
        skip=req.skip,
    )


@router.delete("/history")
def reset_supplier_seen_history_endpoint(
    category: Optional[str] = Query(default=None),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    cleared = clear_user_seen_suppliers(current_user["id"], category=category)
    return {"status": "cleared", "cleared_count": cleared, "category": category}


@router.post("/inspect")
async def inspect_supplier_endpoint(
    req: SupplierInspectRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await inspect_supplier_website(
            url=req.url,
            category=req.category,
            sender_name=current_user.get("full_name") or "eBay USA Seller",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/saved")
def get_saved_suppliers_endpoint(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    items = list_saved_suppliers(current_user["id"])
    return {"total": len(items), "suppliers": items}


@router.post("/saved", status_code=201)
def save_supplier_endpoint(
    req: SaveSupplierRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return save_supplier_record(current_user["id"], req.dict())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/saved/{supplier_id}")
def delete_saved_supplier_endpoint(
    supplier_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    deleted = delete_saved_supplier(current_user["id"], supplier_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Saved supplier not found.")
    return {"status": "deleted", "id": supplier_id}


@router.get("/catalog/sample")
def download_sample_supplier_catalog() -> Response:
    return Response(
        content=_SAMPLE_SUPPLIER_CSV.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="us_supplier_sample_catalog.csv"'},
    )


@router.post("/catalog/analyze")
async def analyze_supplier_catalog_json(
    background_tasks: BackgroundTasks,
    req: CatalogAnalyzeJsonRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    file_bytes: Optional[bytes] = None
    if req.file_base64:
        try:
            raw_b64 = req.file_base64.split(",", 1)[-1]
            file_bytes = base64.b64decode(raw_b64)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid base64 catalog payload.") from exc

    fee_settings = json.loads(current_user.get("fee_settings_json") or "{}")
    try:
        run_info = create_and_ingest_catalog_run(
            user_id=current_user["id"],
            supplier_name=req.supplier_name,
            file_name=req.file_name,
            file_bytes=file_bytes,
            pasted_text=req.pasted_text,
            fee_settings=fee_settings,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    background_tasks.add_task(
        sync_catalog_batch_with_ebay,
        run_info["run_id"],
        current_user["id"],
        req.analyze_limit,
        fee_settings,
        None,
    )
    return run_info


@router.post("/catalog/upload-raw")
async def upload_raw_supplier_catalog(
    request: Request,
    background_tasks: BackgroundTasks,
    supplier_name: str = Query(default="US Wholesale Supplier"),
    file_name: str = Query(default="supplier_catalog.csv"),
    analyze_limit: int = Query(default=30, ge=5, le=250),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """Raw binary upload supporting giant 100,000-row CSV/XLSX catalogs without multipart overhead."""
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="Uploaded file body is empty.")
    if len(body) > 45 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Catalog file exceeds 45 MB limit.")

    fee_settings = json.loads(current_user.get("fee_settings_json") or "{}")
    try:
        run_info = create_and_ingest_catalog_run(
            user_id=current_user["id"],
            supplier_name=supplier_name,
            file_name=file_name,
            file_bytes=body,
            pasted_text=None,
            fee_settings=fee_settings,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    background_tasks.add_task(
        sync_catalog_batch_with_ebay,
        run_info["run_id"],
        current_user["id"],
        analyze_limit,
        fee_settings,
        None,
    )
    return run_info


@router.get("/catalog/runs")
def list_supplier_catalog_runs_endpoint(
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    return {"runs": list_catalog_runs(current_user["id"])}


@router.get("/catalog/runs/{run_id}")
def get_supplier_catalog_run_endpoint(
    run_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=10, le=200),
    filter_mode: str = Query(default="all"),
    sort_by: str = Query(default="rank_desc"),
    search: Optional[str] = Query(default=None),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    res = get_catalog_run_page(
        run_id=run_id,
        user_id=current_user["id"],
        page=page,
        page_size=page_size,
        filter_mode=filter_mode,
        sort_by=sort_by,
        search=search,
    )
    if not res:
        raise HTTPException(status_code=404, detail="Supplier catalog run not found.")
    return res


@router.post("/catalog/runs/{run_id}/sync-next")
async def sync_next_catalog_batch_endpoint(
    run_id: str,
    background_tasks: BackgroundTasks,
    req: CatalogSyncNextRequest = Body(default_factory=CatalogSyncNextRequest),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    summary = get_catalog_run_summary(run_id, current_user["id"])
    if not summary:
        raise HTTPException(status_code=404, detail="Supplier catalog run not found.")
    fee_settings = json.loads(current_user.get("fee_settings_json") or "{}")
    background_tasks.add_task(
        sync_catalog_batch_with_ebay,
        run_id,
        current_user["id"],
        req.analyze_limit,
        fee_settings,
        None,
    )
    return {"status": "running", "run_id": run_id, "message": f"Syncing next {req.analyze_limit} catalog SKUs with eBay..."}


@router.get("/catalog/runs/{run_id}/export")
def export_supplier_catalog_run_endpoint(
    run_id: str,
    format: str = Query(default="csv"),
    filter_mode: str = Query(default="all"),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Response:
    fmt = "xlsx" if format.lower() in ("xlsx", "excel") else "csv"
    try:
        content, media_type, filename = export_catalog_run_bytes(
            run_id=run_id,
            user_id=current_user["id"],
            fmt=fmt,
            filter_mode=filter_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
