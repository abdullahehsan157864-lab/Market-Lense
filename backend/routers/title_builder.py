"""
Market Lens â€” Intelligent eBay Title Builder Router
"""
import json
import uuid
from typing import Any, Dict, List

from fastapi import APIRouter, Depends

from backend.database import db_session, utc_now_iso
from backend.models import TitleBuilderRequest
from backend.security import get_current_user
from backend.services.ebay_auth import EbayAuthError, EbayCredentialsMissingError
from backend.services.ebay_client import EbayAPIClient, EbayAPIError
from backend.services.subscription import enforce_quota
from backend.services.title_builder import analyze_and_build_titles

router = APIRouter(prefix="/api/title-builder", tags=["Title Builder"])


@router.post("/analyze")
async def analyze_title(
    req: TitleBuilderRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    enforce_quota(current_user, "title_analysis")
    corpus_titles: List[str] = []
    source_parts: List[str] = []
    api_notice = None

    if req.reference_titles:
        clean_refs = [t.strip() for t in req.reference_titles if t and t.strip()]
        corpus_titles.extend(clean_refs)
        if clean_refs:
            source_parts.append(f"User-supplied reference titles ({len(clean_refs)})")

    if req.use_live_ebay_data:
        client = EbayAPIClient()
        if client.auth.is_configured:
            try:
                res = await client.search_active_home_kitchen(
                    query=req.seed_input.strip(),
                    limit=40,
                    user_id=current_user["id"],
                )
                live_titles = [it["title"] for it in res["items"] if it.get("title")]
                corpus_titles.extend(live_titles)
                source_parts.append(f"Live eBay Browse API Home & Kitchen ({len(live_titles)} listings)")
            except (EbayCredentialsMissingError, EbayAuthError, EbayAPIError) as exc:
                api_notice = f"Live eBay API unavailable ({exc}); analyzed available titles only."
        else:
            api_notice = (
                "eBay API credentials are not configured. Analyzed your input and any supplied "
                "competitor titles. Configure EBAY_CLIENT_ID & EBAY_CLIENT_SECRET to pull live "
                "eBay USA Home & Kitchen competitor titles automatically."
            )

    if not corpus_titles:
        corpus_titles = [req.seed_input.strip()]
        source_parts.append("Direct seed input optimization (no external competitor titles)")

    result = analyze_and_build_titles(
        seed_input=req.seed_input.strip(),
        corpus_titles=corpus_titles,
        data_source_label=" + ".join(source_parts),
        max_variations=req.max_variations,
        primary_keyword=(req.primary_keyword or "").strip(),
        secondary_keywords=req.secondary_keywords or [],
        brand=(req.brand or "").strip(),
        product_type=(req.product_type or "").strip(),
        key_features=req.key_features or [],
        material=(req.material or "").strip(),
        size=(req.size or "").strip(),
        color=(req.color or "").strip(),
        target_buyer=(req.target_buyer or "").strip(),
    )
    if api_notice:
        result["api_notice"] = api_notice

    # Log to user's research history
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO research_sessions
                (id, user_id, module, query_text, marketplace_id, category_scope,
                 result_count, data_source, status, summary_json, results_json, created_at)
            VALUES (?, ?, 'title_builder', ?, 'EBAY_US', 'Home & Kitchen', ?, ?, 'completed', ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                current_user["id"],
                req.seed_input.strip(),
                len(result["suggestions"]),
                result["data_source"],
                json.dumps({"analyzed_titles": result["analyzed_titles_count"]}),
                json.dumps(result["suggestions"]),
                utc_now_iso(),
            ),
        )

    return result

