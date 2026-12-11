"""
Market Lens — Competitor Research Router (Zik Analytics Style)
"""
import json
import uuid
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.config import SALES_WINDOWS
from backend.database import db_session, utc_now_iso
from backend.security import get_current_user
from backend.services.competitor_research import analyze_competitor_store
from backend.services.ebay_auth import EbayAuthError, EbayCredentialsMissingError
from backend.services.ebay_client import EbayAPIError
from backend.services.subscription import enforce_quota

router = APIRouter(prefix="/api/competitor", tags=["Competitor Research"])


class CompetitorAnalyzeRequest(BaseModel):
    seller_username: str = Field(..., min_length=1, max_length=120)
    category_id: Optional[str] = Field(default="all")
    subcategory_id: Optional[str] = Field(default=None)
    query: Optional[str] = Field(default=None, max_length=150)
    window_days: int = Field(default=30)
    exclude_private_label: bool = Field(default=False)
    limit: int = Field(default=100, ge=10, le=200)


@router.post("/analyze")
async def analyze_competitor(
    req: CompetitorAnalyzeRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    enforce_quota(current_user, "product_search")
    fee_settings = json.loads(current_user.get("fee_settings_json") or "{}")
    session_id = str(uuid.uuid4())
    now = utc_now_iso()

    try:
        result = await analyze_competitor_store(
            seller_username=req.seller_username,
            category_id=req.category_id,
            subcategory_id=req.subcategory_id,
            query=req.query,
            window_days=req.window_days if req.window_days in SALES_WINDOWS else 30,
            exclude_private_label=req.exclude_private_label,
            limit=req.limit,
            fee_settings=fee_settings,
            user_id=current_user["id"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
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

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO research_sessions
                (id, user_id, module, query_text, marketplace_id, category_scope,
                 result_count, data_source, status, summary_json, results_json, created_at)
            VALUES (?, ?, 'competitor_research', ?, 'EBAY_US', ?, ?, ?, 'completed', ?, ?, ?)
            """,
            (
                session_id,
                current_user["id"],
                result["seller_username"],
                result["category_label"],
                len(result["products"]),
                result["data_source"],
                json.dumps(result["summary"]),
                json.dumps(result["products"]),
                now,
            ),
        )

    return {
        "session_id": session_id,
        **result,
    }
