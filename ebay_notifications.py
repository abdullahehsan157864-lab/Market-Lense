"""
Market Lens — eBay Marketplace Account Deletion / Closure Notification Router
Public webhook endpoint required by eBay Developers Program for GDPR/CCPA compliance.
"""
import json
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Query, Request, status

from backend.config import get_ebay_runtime_config
from backend.services.ebay_notifications import (
    EbayNotificationSignatureError,
    compute_challenge_response,
    process_account_deletion,
    validate_verification_token,
    verify_ebay_signature,
)

router = APIRouter(tags=["eBay Compliance Notifications"])


def _resolve_endpoint_url(request: Request) -> str:
    """
    Resolve the exact public endpoint URL eBay hashed against.
    Respects EBAY_NOTIFICATION_ENDPOINT if configured, otherwise reconstructs
    scheme/host using reverse-proxy headers (X-Forwarded-Proto / X-Forwarded-Host).
    """
    configured = get_ebay_runtime_config().get("notification_endpoint", "")
    if configured:
        return configured.split("?", 1)[0].strip()

    fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    fwd_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    scheme = fwd_proto or request.url.scheme
    host = fwd_host or request.headers.get("host") or request.url.netloc
    if host:
        return f"{scheme}://{host}{request.url.path}"
    return str(request.url).split("?", 1)[0]


@router.get("/api/ebay/notifications")
def verify_ebay_challenge(
    request: Request,
    challenge_code: str = Query(..., min_length=1, description="Challenge code sent by eBay"),
) -> Dict[str, str]:
    """
    Respond to eBay's GET challenge verification with:
    SHA-256(challengeCode + verificationToken + endpoint)
    """
    token = get_ebay_runtime_config().get("verification_token", "")
    try:
        validate_verification_token(token)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Notification verification token is not configured properly: {exc}",
        )

    endpoint_url = _resolve_endpoint_url(request)
    challenge_response = compute_challenge_response(
        challenge_code=challenge_code,
        verification_token=token,
        endpoint_url=endpoint_url,
    )
    return {"challengeResponse": challenge_response}


@router.post("/api/ebay/notifications", status_code=status.HTTP_200_OK)
async def receive_ebay_account_deletion(request: Request) -> Dict[str, Any]:
    """
    Receive eBay Marketplace Account Deletion POST notifications, cryptographically
    verify X-EBAY-SIGNATURE via eBay's ECDSA public key, and scrub matching PII.
    """
    raw_body = await request.body()
    x_ebay_signature = request.headers.get("X-EBAY-SIGNATURE")

    try:
        sig_meta = await verify_ebay_signature(
            raw_body=raw_body,
            x_ebay_signature=x_ebay_signature,
        )
    except EbayNotificationSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_412_PRECONDITION_FAILED,
            detail=f"eBay signature verification failed: {exc}",
        )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Payload must be a JSON object.")
        result = process_account_deletion(payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid eBay deletion notification payload: {exc}",
        )

    return {
        "status": result["status"],
        "notificationId": result["notification_id"],
        "recordsScrubbed": result["records_scrubbed"],
        "signatureKeyId": sig_meta["kid"],
    }
