"""
Market Lens — Product Hunter Router

Logged-in only. The browser never calls eBay directly and never sees eBay
credentials; all Browse API calls happen server-side in ProductHunterService.
Watchlist rows are strictly per-user (UNIQUE(user_id, ebay_item_id)).
"Import as draft" only returns a DRAFT payload (title/image/price) — it never
publishes anything to eBay.
"""
import re
import time
import uuid
from collections import deque
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, status

from backend.database import db_session, rows_to_dicts, utc_now_iso
from backend.models import (
    ProductHunterDraftRequest,
    ProductHunterSearchRequest,
    ProductHunterWatchlistRequest,
)
from backend.security import get_current_user
from backend.services.ebay_auth import EbayAuthError, EbayCredentialsMissingError
from backend.services.product_hunter import (
    ProductHunterError,
    ProductHunterService,
    normalize_marketplace,
)

router = APIRouter(prefix="/api/product-hunter", tags=["Product Hunter"])

# Per-user search rate limit (in-memory sliding window): 30 searches / minute.
_RATE_LIMIT_MAX = 30
_RATE_LIMIT_WINDOW_SECONDS = 60
_search_timestamps: Dict[str, deque] = {}

_ITEM_ID_RE = re.compile(r"^[A-Za-z0-9_.\-|]+$")
_CATEGORY_RE = re.compile(r"^[0-9]+(,[0-9]+)*$")


def get_hunter_service() -> ProductHunterService:
    return ProductHunterService()


def _enforce_search_rate_limit(user_id: str) -> None:
    now = time.time()
    bucket = _search_timestamps.setdefault(user_id, deque())
    while bucket and bucket[0] <= now - _RATE_LIMIT_WINDOW_SECONDS:
        bucket.popleft()
    if len(bucket) >= _RATE_LIMIT_MAX:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many Product Hunter searches. Please wait a minute and try again.",
        )
    bucket.append(now)


def _friendly_ebay_error(exc: Exception) -> HTTPException:
    if isinstance(exc, EbayCredentialsMissingError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "EBAY_CREDENTIALS_MISSING",
                "message": "Product Hunter needs eBay API keys. Set EBAY_CLIENT_ID and EBAY_CLIENT_SECRET on the server (free Production keys: https://developer.ebay.com/ -> Application Keys).",
                "setup_url": "https://developer.ebay.com/",
            },
        )
    if isinstance(exc, ProductHunterError):
        return HTTPException(status_code=exc.status_code, detail={"code": "EBAY_API_ERROR", "message": str(exc)})
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail={"code": "EBAY_API_ERROR", "message": "eBay authorization failed. Please check the server eBay credentials."},
    )


@router.post("/search")
async def hunter_search(
    req: ProductHunterSearchRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
    service: ProductHunterService = Depends(get_hunter_service),
) -> Dict[str, Any]:
    _enforce_search_rate_limit(current_user["id"])

    query = (req.query or "").strip() or None
    category_id = (req.category_id or "").strip() or None
    if not query and not category_id:
        raise HTTPException(status_code=400, detail="Enter a keyword or a category ID to search.")
    if category_id and not _CATEGORY_RE.match(category_id):
        raise HTTPException(status_code=400, detail="Category ID must be numeric (e.g. 20625).")
    if req.min_price is not None and req.max_price is not None and req.min_price > req.max_price:
        raise HTTPException(status_code=400, detail="Minimum price cannot be greater than maximum price.")

    condition = (req.condition or "").strip().upper() or None
    if condition not in (None, "NEW", "USED", "ALL"):
        raise HTTPException(status_code=400, detail="Condition must be New, Used, or All.")
    if condition == "ALL":
        condition = None

    try:
        code, _cfg = normalize_marketplace(req.marketplace)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    try:
        result = await service.search(
            query=query,
            category_id=category_id,
            seller_username=req.seller_username,
            marketplace=code,
            min_price=req.min_price,
            max_price=req.max_price,
            condition=condition,
            limit=req.limit,
            offset=req.offset,
            user_id=current_user["id"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except (EbayCredentialsMissingError, EbayAuthError, ProductHunterError) as exc:
        raise _friendly_ebay_error(exc)

    return {
        "products": result["items"],
        "total": result["total"],
        "marketplace": result["marketplace"],
        "marketplace_id": result["marketplace_id"],
        "currency": result["currency"],
        "sold_30d_source": result.get("sold_30d_source", "unavailable"),
        "sold_30d_is_estimate": bool(result.get("sold_30d_is_estimate")),
        "sold_qty_note": "Total sold on this listing (all-time) from eBay Browse getItem — NOT last-30-days sales. 'n/a' means eBay did not expose a sold quantity for that listing.",
        "sold_30d_note": "Sold in last 30 days: 'Real' = eBay Marketplace Insights when enabled/approved; 'Est.' = third-party sold-history estimate (Apify/RapidAPI); 'n/a' = no source had data for that listing. Winning = sold_30d >= 15 in the shown source. Hunter Score blends demand, competition (fewer competing listings scores higher), and lifetime momentum.",
    }


@router.get("/watchlist")
def list_watchlist(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db_session() as conn:
        rows = rows_to_dicts(
            conn.execute(
                """
                SELECT id, ebay_item_id, title, image_url, item_url, price, currency, seller, sold_qty, notes, created_at
                FROM product_hunter_watchlist
                WHERE user_id = ?
                ORDER BY created_at DESC
                """,
                (current_user["id"],),
            ).fetchall()
        )
    return {"watchlist": rows}


@router.post("/watchlist", status_code=status.HTTP_201_CREATED)
def add_to_watchlist(
    req: ProductHunterWatchlistRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    if not _ITEM_ID_RE.match(req.ebay_item_id):
        raise HTTPException(status_code=400, detail="Invalid eBay item ID.")
    watch_id = str(uuid.uuid4())
    now = utc_now_iso()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO product_hunter_watchlist
                (id, user_id, ebay_item_id, title, image_url, item_url, price, currency, seller, sold_qty, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, ebay_item_id) DO UPDATE SET
                title = excluded.title,
                image_url = excluded.image_url,
                item_url = excluded.item_url,
                price = excluded.price,
                currency = excluded.currency,
                seller = excluded.seller,
                sold_qty = excluded.sold_qty,
                notes = excluded.notes
            """,
            (
                watch_id,
                current_user["id"],
                req.ebay_item_id.strip(),
                req.title.strip(),
                (req.image_url or "").strip() or None,
                (req.item_url or "").strip() or None,
                req.price,
                (req.currency or "").strip() or None,
                (req.seller or "").strip() or None,
                req.sold_qty,
                req.notes.strip(),
                now,
            ),
        )
    return {"status": "watchlisted", "ebay_item_id": req.ebay_item_id.strip(), "created_at": now}


@router.delete("/watchlist/{ebay_item_id}")
def remove_from_watchlist(
    ebay_item_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    with db_session() as conn:
        cur = conn.execute(
            "DELETE FROM product_hunter_watchlist WHERE user_id = ? AND ebay_item_id = ?",
            (current_user["id"], ebay_item_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Watchlist item not found.")
    return {"status": "removed", "ebay_item_id": ebay_item_id}


@router.post("/import-as-draft")
def import_as_draft(
    req: ProductHunterDraftRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """Return a DRAFT payload only (title/image/price). Never publishes to eBay."""
    return {
        "status": "draft",
        "draft": {
            "title": req.title.strip(),
            "image_url": (req.image_url or "").strip() or None,
            "price": req.price,
            "currency": (req.currency or "").strip() or None,
        },
        "notice": "Draft only — review and publish manually in eBay Seller Hub. Market Lens never lists automatically.",
    }
