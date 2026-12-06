"""
Market Lens — Authentication Router
"""
import json
import uuid
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, status

from backend.config import DEFAULT_EBAY_FEE_CONFIG
from backend.database import db_session, row_to_dict, utc_now_iso
from backend.models import ChangePasswordRequest, LoginRequest, RegisterRequest
from backend.security import (
    create_access_token,
    get_current_user,
    hash_password,
    revoke_token,
    verify_password,
)
from backend.services.subscription import get_plan_details, get_user_daily_usage

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(req: RegisterRequest) -> Dict[str, Any]:
    with db_session() as conn:
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (req.email,)).fetchone()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
            )
        user_id = str(uuid.uuid4())
        pw_hash, pw_salt = hash_password(req.password)
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO users
                (id, email, full_name, password_hash, password_salt, subscription_plan,
                 subscription_status, theme_preference, fee_settings_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'free_trial', 'active', 'dark', ?, ?, ?)
            """,
            (user_id, req.email, req.full_name.strip(), pw_hash, pw_salt, json.dumps(DEFAULT_EBAY_FEE_CONFIG), now, now),
        )

    token_info = create_access_token(user_id=user_id, email=req.email)
    return {
        "access_token": token_info["access_token"],
        "token_type": "bearer",
        "expires_at": token_info["expires_at"],
        "user": {
            "id": user_id,
            "email": req.email,
            "full_name": req.full_name.strip(),
            "subscription_plan": "free_trial",
            "theme_preference": "dark",
        },
    }


@router.post("/login")
def login(req: LoginRequest) -> Dict[str, Any]:
    with db_session() as conn:
        user = row_to_dict(
            conn.execute(
                "SELECT * FROM users WHERE email = ?",
                (req.email,),
            ).fetchone()
        )
    if not user or not verify_password(req.password, user["password_hash"], user["password_salt"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    token_info = create_access_token(user_id=user["id"], email=user["email"])
    return {
        "access_token": token_info["access_token"],
        "token_type": "bearer",
        "expires_at": token_info["expires_at"],
        "user": {
            "id": user["id"],
            "email": user["email"],
            "full_name": user["full_name"],
            "subscription_plan": user["subscription_plan"],
            "theme_preference": user["theme_preference"],
        },
    }


@router.post("/logout")
def logout(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    revoke_token(current_user["jti"])
    return {"status": "logged_out", "message": "Your session has been securely terminated."}


@router.get("/me")
def get_me(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    plan = get_plan_details(current_user["subscription_plan"])
    usage = get_user_daily_usage(current_user["id"])
    fee_settings = json.loads(current_user.get("fee_settings_json") or "{}")
    if not fee_settings:
        fee_settings = DEFAULT_EBAY_FEE_CONFIG
    return {
        "id": current_user["id"],
        "email": current_user["email"],
        "full_name": current_user["full_name"],
        "subscription_plan": current_user["subscription_plan"],
        "subscription_status": current_user["subscription_status"],
        "theme_preference": current_user["theme_preference"],
        "fee_settings": fee_settings,
        "plan": plan,
        "daily_usage": usage,
        "created_at": current_user["created_at"],
    }


@router.post("/change-password")
def change_password(
    req: ChangePasswordRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    with db_session() as conn:
        row = conn.execute(
            "SELECT password_hash, password_salt FROM users WHERE id = ?",
            (current_user["id"],),
        ).fetchone()
        if not row or not verify_password(req.current_password, row["password_hash"], row["password_salt"]):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current password is incorrect.",
            )
        new_hash, new_salt = hash_password(req.new_password)
        conn.execute(
            "UPDATE users SET password_hash = ?, password_salt = ?, updated_at = ? WHERE id = ?",
            (new_hash, new_salt, utc_now_iso(), current_user["id"]),
        )
    return {"status": "updated", "message": "Password updated successfully."}
