"""
Market Lens — Dashboard, Settings, Subscription, API Monitoring & Backup Router
"""
import json
import os
import re
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
import httpx
from pydantic import BaseModel, Field

from backend.config import (
    BASE_DIR,
    DEFAULT_EBAY_FEE_CONFIG,
    EBAY_ENDPOINTS,
    EBAY_TIMEOUT_SECONDS,
    SUBSCRIPTION_PLANS,
    get_apify_config,
    get_ebay_runtime_config,
    get_rapidapi_config,
    reload_ebay_env,
    reload_ebay_notification_env,
)
from backend.database import (
    create_database_backup,
    db_session,
    is_postgres_configured,
    rows_to_dicts,
    utc_now_iso,
)
from backend.models import SettingsUpdateRequest, SubscriptionChangeRequest
from backend.security import get_current_user
from backend.services.ebay_auth import (
    SCOPE_MARKETPLACE_INSIGHTS,
    SCOPE_PUBLIC,
    EbayAuthError,
    EbayCredentialsMissingError,
    EbayOAuthManager,
)
from backend.services.ebay_notifications import (
    generate_verification_token,
    list_deletion_audit_logs,
    validate_verification_token,
)
from backend.services.subscription import get_plan_details, get_user_daily_usage

router = APIRouter(prefix="/api/account", tags=["Account & Settings"])


def _require_admin_config_unlocked() -> None:
    """
    Lock server-side eBay credentials, notification tokens, logs, and backups
    in public multi-user SaaS deployments unless explicitly enabled for local admin setup.
    """
    if os.getenv("ENABLE_ADMIN_API_CONFIG", "false").strip().lower() != "true":
        raise HTTPException(
            status_code=403,
            detail="eBay API credentials and server compliance settings are locked and managed securely server-side.",
        )


def _sanitized_public_api_status() -> Dict[str, Any]:
    raw = EbayOAuthManager().get_status()
    rapid_cfg = get_rapidapi_config()
    apify_cfg = get_apify_config()
    return {
        "configured": bool(raw.get("configured")),
        "environment": raw.get("environment", "production"),
        "marketplace": raw.get("marketplace", "EBAY_US"),
        "browse_api_ready": bool(raw.get("browse_api_ready")),
        "taxonomy_api_ready": bool(raw.get("taxonomy_api_ready")),
        "marketplace_insights_enabled": bool(raw.get("marketplace_insights_enabled")),
        "apify_sold_configured": bool(apify_cfg.get("token")),
        "rapidapi_sold_configured": bool(rapid_cfg.get("api_key")),
        "rapidapi_ebay_host": rapid_cfg.get("host"),
    }


class EbayCredentialsRequest(BaseModel):
    ebay_env: str = Field(default="production")
    ebay_client_id: str = Field(default="", max_length=256)
    ebay_client_secret: str = Field(default="", max_length=256)
    enable_marketplace_insights: bool = False


class EbayNotificationTokenRequest(BaseModel):
    verification_token: str = Field(default="", max_length=80)
    notification_endpoint: str = Field(default="", max_length=512)
    generate_new: bool = False
    token_length: int = Field(default=48, ge=32, le=80)


def _upsert_env_file(updates: Dict[str, str]) -> None:
    env_path = BASE_DIR / ".env"
    example_path = BASE_DIR / ".env.example"
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()
    elif example_path.exists():
        lines = example_path.read_text(encoding="utf-8").splitlines()
    else:
        lines = []

    remaining = dict(updates)
    new_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in line:
            key = line.split("=", 1)[0].strip()
            if key in remaining:
                new_lines.append(f"{key}={remaining.pop(key)}")
                continue
        new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


@router.get("/dashboard")
def get_dashboard_overview(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = current_user["id"]
    usage = get_user_daily_usage(uid)
    plan = get_plan_details(current_user["subscription_plan"])
    api_status = _sanitized_public_api_status()

    with db_session() as conn:
        total_sessions = conn.execute(
            "SELECT COUNT(*) AS cnt FROM research_sessions WHERE user_id = ?", (uid,)
        ).fetchone()["cnt"]
        total_winning_runs = conn.execute(
            "SELECT COUNT(*) AS cnt FROM winning_discovery_runs WHERE user_id = ?", (uid,)
        ).fetchone()["cnt"]
        unique_discovered = conn.execute(
            "SELECT COUNT(DISTINCT ebay_item_id) AS cnt FROM winning_discovery_history WHERE user_id = ?",
            (uid,),
        ).fetchone()["cnt"]
        recent_sessions = rows_to_dicts(
            conn.execute(
                """
                SELECT id, module, query_text, result_count, data_source, status, created_at
                FROM research_sessions
                WHERE user_id = ?
                ORDER BY created_at DESC
                LIMIT 6
                """,
                (uid,),
            ).fetchall()
        )
        # Activity counts by module for dashboard chart
        module_counts = rows_to_dicts(
            conn.execute(
                """
                SELECT module, COUNT(*) AS count
                FROM research_sessions
                WHERE user_id = ?
                GROUP BY module
                """,
                (uid,),
            ).fetchall()
        )

    return {
        "marketplace_scope": "eBay USA → Home & Kitchen",
        "database_mode": "postgresql" if is_postgres_configured() else "sqlite",
        "api_status": api_status,
        "plan": plan,
        "daily_usage": usage,
        "totals": {
            "research_sessions": total_sessions,
            "winning_runs": total_winning_runs,
            "unique_products_discovered": unique_discovered,
            "saved_products": usage["saved_products_total"],
        },
        "module_activity": module_counts,
        "recent_sessions": recent_sessions,
    }


@router.get("/api-status")
def get_api_status(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return {
        "ebay": _sanitized_public_api_status(),
        "notes": [
            "Connected to official eBay USA market data services.",
        ],
    }


@router.get("/api-logs")
def get_api_usage_logs(
    limit: int = 30,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    _require_admin_config_unlocked()
    with db_session() as conn:
        rows = rows_to_dicts(
            conn.execute(
                """
                SELECT api_name, endpoint, http_status, latency_ms, cache_hit, error_message, created_at
                FROM api_usage_logs
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (current_user["id"], min(limit, 100)),
            ).fetchall()
        )
    return {"logs": rows}


@router.put("/settings")
def update_settings(
    req: SettingsUpdateRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    new_theme = req.theme_preference or current_user["theme_preference"]
    current_fees = json.loads(current_user.get("fee_settings_json") or "{}") or dict(DEFAULT_EBAY_FEE_CONFIG)
    if req.fee_settings is not None:
        current_fees.update(req.fee_settings)

    with db_session() as conn:
        conn.execute(
            """
            UPDATE users
            SET theme_preference = ?, fee_settings_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_theme, json.dumps(current_fees), utc_now_iso(), current_user["id"]),
        )
    return {
        "status": "updated",
        "theme_preference": new_theme,
        "fee_settings": current_fees,
    }


@router.get("/subscription")
def get_subscription_info(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return {
        "current_plan": get_plan_details(current_user["subscription_plan"]),
        "subscription_status": current_user["subscription_status"],
        "daily_usage": get_user_daily_usage(current_user["id"]),
        "available_plans": list(SUBSCRIPTION_PLANS.values()),
        "billing_notice": (
            "Payment gateway integration (e.g., Stripe or Paddle) is intentionally not mocked. "
            "Plan switching below updates account tier limits for testing and commercial staging."
        ),
    }


@router.post("/subscription/change")
def change_subscription_plan(
    req: SubscriptionChangeRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    if req.plan_code not in SUBSCRIPTION_PLANS:
        raise HTTPException(status_code=400, detail="Invalid subscription plan code.")
    with db_session() as conn:
        conn.execute(
            "UPDATE users SET subscription_plan = ?, updated_at = ? WHERE id = ?",
            (req.plan_code, utc_now_iso(), current_user["id"]),
        )
    return {
        "status": "updated",
        "plan": SUBSCRIPTION_PLANS[req.plan_code],
        "message": f"Account switched to {SUBSCRIPTION_PLANS[req.plan_code]['name']} tier (no payment charged).",
    }


@router.post("/ebay-credentials")
def save_ebay_credentials(
    req: EbayCredentialsRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """Persist official eBay Developer credentials to .env and reload runtime OAuth config."""
    _require_admin_config_unlocked()
    clean_env = req.ebay_env.strip().lower()
    if clean_env not in ("production", "sandbox"):
        raise HTTPException(status_code=400, detail="ebay_env must be 'production' or 'sandbox'.")
    client_id = req.ebay_client_id.strip()
    client_secret = req.ebay_client_secret.strip()
    if (client_id and not client_secret) or (client_secret and not client_id):
        raise HTTPException(status_code=400, detail="Provide both eBay Client ID and Client Secret.")
    if re.search(r"[\r\n]", client_id) or re.search(r"[\r\n]", client_secret):
        raise HTTPException(status_code=400, detail="Invalid characters in credentials.")

    _upsert_env_file(
        {
            "EBAY_ENV": clean_env,
            "EBAY_CLIENT_ID": client_id,
            "EBAY_CLIENT_SECRET": client_secret,
            "EBAY_ENABLE_MARKETPLACE_INSIGHTS": "true" if req.enable_marketplace_insights else "false",
        }
    )
    reload_ebay_env(
        ebay_env=clean_env,
        client_id=client_id,
        client_secret=client_secret,
        enable_marketplace_insights=req.enable_marketplace_insights,
    )
    oauth = EbayOAuthManager()
    oauth.clear_cache()
    return {
        "status": "saved",
        "ebay": oauth.get_status(),
        "message": (
            f"Saved eBay {clean_env} credentials to .env."
            if oauth.is_configured
            else "Cleared eBay credentials in .env."
        ),
    }


@router.post("/ebay-test")
async def test_ebay_connection(
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """Verify live eBay OAuth2 Client Credentials & Browse API connectivity."""
    _require_admin_config_unlocked()
    oauth = EbayOAuthManager()
    if not oauth.is_configured:
        raise HTTPException(
            status_code=400,
            detail="eBay Client ID and Client Secret are not configured yet.",
        )
    try:
        token = await oauth.get_access_token(scope=SCOPE_PUBLIC, force_refresh=True)
        browse_url = EBAY_ENDPOINTS[oauth.env]["browse_search"]
        async with httpx.AsyncClient(timeout=EBAY_TIMEOUT_SECONDS) as client:
            resp = await client.get(
                browse_url,
                params={"q": "kitchen", "category_ids": "20625", "limit": "1"},
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
                },
            )
        insights_status = "disabled"
        if oauth.get_status()["marketplace_insights_enabled"]:
            try:
                await oauth.get_access_token(scope=SCOPE_MARKETPLACE_INSIGHTS, force_refresh=True)
                insights_status = "approved"
            except EbayAuthError:
                insights_status = "not_approved_by_ebay"

        return {
            "status": "connected" if resp.status_code == 200 else "warning",
            "environment": oauth.env,
            "oauth_public_scope": "ok",
            "browse_api_http_status": resp.status_code,
            "marketplace_insights_status": insights_status,
            "message": (
                f"Connected to eBay {oauth.env} Browse API (HTTP {resp.status_code})."
                if resp.status_code == 200
                else f"OAuth succeeded, Browse API returned HTTP {resp.status_code}."
            ),
        }
    except (EbayCredentialsMissingError, EbayAuthError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Connection test failed: {exc}")


@router.get("/ebay-notification-config")
def get_ebay_notification_config(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    """Return eBay Account Deletion webhook configuration status and anonymized audit logs."""
    _require_admin_config_unlocked()
    cfg = get_ebay_runtime_config()
    tok = cfg.get("verification_token", "")
    valid = False
    try:
        if tok:
            validate_verification_token(tok)
            valid = True
    except ValueError:
        valid = False

    return {
        "token_configured": bool(tok),
        "token_valid": valid,
        "token_preview": f"{tok[:6]}...{tok[-4:]}" if len(tok) >= 12 else ("configured" if tok else "not_configured"),
        "token_length": len(tok),
        "notification_endpoint_override": cfg.get("notification_endpoint", ""),
        "endpoint_path": "/api/ebay/notifications",
        "recent_deletion_logs": list_deletion_audit_logs(limit=20),
    }


@router.post("/ebay-notification-token")
def configure_ebay_notification_token(
    req: EbayNotificationTokenRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """Generate (32-80 chars) or save an eBay Marketplace Account Deletion verification token into .env."""
    _require_admin_config_unlocked()
    if req.generate_new or not req.verification_token.strip():
        token = generate_verification_token(req.token_length)
    else:
        try:
            token = validate_verification_token(req.verification_token)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    endpoint_override = req.notification_endpoint.strip()
    if endpoint_override and not (endpoint_override.startswith("https://") or endpoint_override.startswith("http://")):
        raise HTTPException(
            status_code=400,
            detail="notification_endpoint must start with https:// (required by eBay in production).",
        )

    _upsert_env_file(
        {
            "EBAY_VERIFICATION_TOKEN": token,
            "EBAY_NOTIFICATION_ENDPOINT": endpoint_override,
        }
    )
    reload_ebay_notification_env(verification_token=token, notification_endpoint=endpoint_override)
    return {
        "status": "saved",
        "verification_token": token,
        "token_length": len(token),
        "notification_endpoint_override": endpoint_override,
        "endpoint_path": "/api/ebay/notifications",
        "message": "eBay Account Deletion verification token saved securely to .env.",
    }


@router.get("/ebay-deletion-logs")
def get_ebay_deletion_logs(
    limit: int = 20,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    _require_admin_config_unlocked()
    return {"logs": list_deletion_audit_logs(limit=limit)}


@router.post("/backup")
def trigger_backup(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    _require_admin_config_unlocked()
    try:
        info = create_database_backup()
        return {"status": "backup_created", **info}
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Backup failed: {exc}")
