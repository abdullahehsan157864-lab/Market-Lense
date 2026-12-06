"""
Market Lens — SaaS Subscription & Usage Quota Service
"""
from datetime import datetime, timezone
from typing import Any, Dict

from fastapi import HTTPException, status

from backend.config import SUBSCRIPTION_PLANS
from backend.database import db_session


def get_plan_details(plan_code: str) -> Dict[str, Any]:
    return SUBSCRIPTION_PLANS.get(plan_code, SUBSCRIPTION_PLANS["free_trial"])


def get_user_daily_usage(user_id: str) -> Dict[str, Any]:
    today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with db_session() as conn:
        searches_today = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM research_sessions
            WHERE user_id = ? AND module = 'product_research' AND created_at LIKE ?
            """,
            (user_id, f"{today_prefix}%"),
        ).fetchone()["cnt"]

        titles_today = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM research_sessions
            WHERE user_id = ? AND module = 'title_builder' AND created_at LIKE ?
            """,
            (user_id, f"{today_prefix}%"),
        ).fetchone()["cnt"]

        winning_today = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM winning_discovery_runs
            WHERE user_id = ? AND created_at LIKE ?
            """,
            (user_id, f"{today_prefix}%"),
        ).fetchone()["cnt"]

        saved_total = conn.execute(
            "SELECT COUNT(*) AS cnt FROM saved_products WHERE user_id = ?",
            (user_id,),
        ).fetchone()["cnt"]

        api_calls_today = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM api_usage_logs
            WHERE user_id = ? AND created_at LIKE ?
            """,
            (user_id, f"{today_prefix}%"),
        ).fetchone()["cnt"]

    return {
        "date_utc": today_prefix,
        "product_searches_today": searches_today,
        "title_analyses_today": titles_today,
        "winning_runs_today": winning_today,
        "saved_products_total": saved_total,
        "api_calls_today": api_calls_today,
    }


def enforce_quota(user: Dict[str, Any], action: str) -> None:
    plan = get_plan_details(user.get("subscription_plan", "free_trial"))
    usage = get_user_daily_usage(user["id"])

    if action == "product_search" and usage["product_searches_today"] >= plan["daily_product_searches"]:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Daily product search limit ({plan['daily_product_searches']}) reached for your {plan['name']} plan.",
        )
    if action == "winning_run" and usage["winning_runs_today"] >= plan["daily_winning_runs"]:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Daily 100 Winning Products run limit ({plan['daily_winning_runs']}) reached for your {plan['name']} plan.",
        )
    if action == "title_analysis" and usage["title_analyses_today"] >= plan["daily_title_analyses"]:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Daily Title Builder limit ({plan['daily_title_analyses']}) reached for your {plan['name']} plan.",
        )
    if action == "save_product" and usage["saved_products_total"] >= plan["max_saved_products"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Saved products limit ({plan['max_saved_products']}) reached for your {plan['name']} plan.",
        )
