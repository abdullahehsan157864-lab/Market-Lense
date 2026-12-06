"""
Market Lens — eBay Marketplace Account Deletion / Closure Notification Service
Implements official eBay compliance specifications:
1. Secure 32-80 char verification token generation & validation.
2. GET endpoint ownership challenge verification: SHA-256(challengeCode + verificationToken + endpoint).
3. POST notification cryptographic verification via X-EBAY-SIGNATURE (Base64 JSON + ECDSA + getPublicKey cache).
4. Idempotent personal data scrubbing across Market Lens tables + anonymized compliance audit log.
"""
import argparse
import base64
import hashlib
import json
import re
import secrets
import time
from typing import Any, Awaitable, Callable, Dict, Optional, Set, Tuple

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from backend.config import EBAY_ENDPOINTS, EBAY_TIMEOUT_SECONDS, get_ebay_runtime_config
from backend.database import db_session, rows_to_dicts, utc_now_iso
from backend.services.ebay_auth import SCOPE_PUBLIC, EbayOAuthManager

TOKEN_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
TOKEN_REGEX = re.compile(r"^[A-Za-z0-9_-]{32,80}$")

# In-memory cache: (env, kid) -> (key_payload_dict, expires_at_epoch)
_PUBLIC_KEY_CACHE: Dict[Tuple[str, str], Tuple[Dict[str, Any], float]] = {}
PUBLIC_KEY_CACHE_TTL_SECONDS = 3600


class EbayNotificationSignatureError(RuntimeError):
    """Raised when an incoming eBay webhook notification fails signature verification."""


def generate_verification_token(length: int = 48) -> str:
    """Generate a cryptographically secure 32-80 char token matching eBay's allowed characters."""
    if not (32 <= length <= 80):
        raise ValueError("Verification token length must be between 32 and 80 characters.")
    return "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(length))


def validate_verification_token(token: str) -> str:
    cleaned = (token or "").strip()
    if not TOKEN_REGEX.match(cleaned):
        raise ValueError(
            "EBAY_VERIFICATION_TOKEN must be 32-80 characters containing only letters, numbers, '_' or '-'."
        )
    return cleaned


def compute_challenge_response(challenge_code: str, verification_token: str, endpoint_url: str) -> str:
    """
    Compute SHA-256 hex digest required by eBay endpoint ownership verification.
    Mandatory concatenation order: challengeCode + verificationToken + endpoint
    """
    if not challenge_code:
        raise ValueError("challenge_code must not be empty.")
    validate_verification_token(verification_token)
    if not endpoint_url:
        raise ValueError("endpoint_url must not be empty.")
    payload = f"{challenge_code}{verification_token}{endpoint_url}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _normalize_pem_public_key(raw_key: str) -> bytes:
    """Ensure PEM public key has proper BEGIN/END headers and 64-char wrapped lines."""
    key_str = raw_key.replace("\\n", "\n").strip()
    if "-----BEGIN PUBLIC KEY-----" not in key_str:
        clean_b64 = re.sub(r"\s+", "", key_str)
        wrapped = "\n".join(clean_b64[i : i + 64] for i in range(0, len(clean_b64), 64))
        key_str = f"-----BEGIN PUBLIC KEY-----\n{wrapped}\n-----END PUBLIC KEY-----"
    return key_str.encode("utf-8")


async def fetch_ebay_public_key(
    kid: str,
    env: Optional[str] = None,
    oauth_manager: Optional[EbayOAuthManager] = None,
) -> Dict[str, Any]:
    """Fetch ECDSA public key for a given `kid` from eBay Notification API with memory + DB caching."""
    if not kid or not re.match(r"^[A-Za-z0-9._-]{4,128}$", kid):
        raise EbayNotificationSignatureError("Invalid or missing 'kid' in X-EBAY-SIGNATURE.")

    runtime = get_ebay_runtime_config()
    target_env = (env or runtime["env"] or "production").lower()
    if target_env not in EBAY_ENDPOINTS:
        target_env = "production"

    now = time.time()
    mem_cached = _PUBLIC_KEY_CACHE.get((target_env, kid))
    if mem_cached and mem_cached[1] > now:
        return mem_cached[0]

    # Check persistent cache table
    cache_key = f"ebay_notif_pubkey:{target_env}:{kid}"
    try:
        with db_session() as conn:
            row = conn.execute(
                "SELECT payload_json, expires_at FROM api_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if row and float(row["expires_at"]) > now:
                parsed = json.loads(row["payload_json"])
                _PUBLIC_KEY_CACHE[(target_env, kid)] = (parsed, float(row["expires_at"]))
                return parsed
    except Exception:
        pass

    oauth = oauth_manager or EbayOAuthManager(env=target_env)
    try:
        access_token = await oauth.get_access_token(scope=SCOPE_PUBLIC)
    except Exception as exc:
        raise EbayNotificationSignatureError(f"Unable to authenticate with eBay OAuth to fetch public key: {exc}")

    url = f"{EBAY_ENDPOINTS[target_env]['notification_public_key']}/{kid}"
    async with httpx.AsyncClient(timeout=EBAY_TIMEOUT_SECONDS) as client:
        resp = await client.get(
            url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )

    if resp.status_code != 200:
        raise EbayNotificationSignatureError(
            f"eBay getPublicKey failed for kid '{kid}' (HTTP {resp.status_code})."
        )

    payload = resp.json()
    if not (payload.get("key") or payload.get("publicKey")):
        raise EbayNotificationSignatureError("eBay getPublicKey response did not contain a public key.")

    expires_at = now + PUBLIC_KEY_CACHE_TTL_SECONDS
    _PUBLIC_KEY_CACHE[(target_env, kid)] = (payload, expires_at)
    try:
        with db_session() as conn:
            conn.execute(
                """
                INSERT INTO api_cache (cache_key, payload_json, source_name, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (cache_key) DO UPDATE SET
                    payload_json = EXCLUDED.payload_json,
                    expires_at = EXCLUDED.expires_at,
                    created_at = EXCLUDED.created_at
                """,
                (cache_key, json.dumps(payload), "eBay Notification API getPublicKey", expires_at, utc_now_iso()),
            )
    except Exception:
        pass

    return payload


def _select_hash_algorithm(digest_hint: str) -> hashes.HashAlgorithm:
    upper = (digest_hint or "").upper()
    if "SHA1" in upper or "SHA-1" in upper:
        return hashes.SHA1()
    if "SHA256" in upper or "SHA-256" in upper:
        return hashes.SHA256()
    if "SHA512" in upper or "SHA-512" in upper:
        return hashes.SHA512()
    # eBay Notification API historically defaults to ECDSA with SHA1 when unspecified
    return hashes.SHA1()


async def verify_ebay_signature(
    raw_body: bytes,
    x_ebay_signature: Optional[str],
    public_key_fetcher: Optional[Callable[[str], Awaitable[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """
    Verify X-EBAY-SIGNATURE header against raw HTTP body bytes using ECDSA public key.
    Returns decoded signature envelope metadata on success, or raises EbayNotificationSignatureError.
    """
    if not x_ebay_signature or not x_ebay_signature.strip():
        raise EbayNotificationSignatureError("Missing X-EBAY-SIGNATURE header.")

    try:
        decoded_header = base64.b64decode(x_ebay_signature.strip(), validate=True)
        envelope = json.loads(decoded_header.decode("utf-8"))
    except Exception as exc:
        raise EbayNotificationSignatureError(f"Invalid X-EBAY-SIGNATURE encoding: {exc}")

    if not isinstance(envelope, dict):
        raise EbayNotificationSignatureError("Decoded X-EBAY-SIGNATURE must be a JSON object.")

    kid = str(envelope.get("kid") or "").strip()
    sig_b64 = str(envelope.get("signature") or "").strip()
    if not kid or not sig_b64:
        raise EbayNotificationSignatureError("X-EBAY-SIGNATURE missing required 'kid' or 'signature' field.")

    try:
        sig_bytes = base64.b64decode(sig_b64, validate=True)
    except Exception as exc:
        raise EbayNotificationSignatureError(f"Invalid base64 signature bytes: {exc}")

    fetcher = public_key_fetcher or (lambda k: fetch_ebay_public_key(k))
    key_payload = await fetcher(kid)

    raw_pem = str(key_payload.get("key") or key_payload.get("publicKey") or "")
    if not raw_pem:
        raise EbayNotificationSignatureError("Public key payload missing PEM key.")

    try:
        pub_key = load_pem_public_key(_normalize_pem_public_key(raw_pem))
    except Exception as exc:
        raise EbayNotificationSignatureError(f"Failed to load ECDSA public key: {exc}")

    if not isinstance(pub_key, ec.EllipticCurvePublicKey):
        raise EbayNotificationSignatureError("eBay public key is not an Elliptic Curve (ECDSA) key.")

    digest_hint = str(
        envelope.get("digest")
        or key_payload.get("digest")
        or envelope.get("alg")
        or key_payload.get("algorithm")
        or "SHA1"
    )
    hash_algo = _select_hash_algorithm(digest_hint)

    try:
        pub_key.verify(sig_bytes, raw_body, ec.ECDSA(hash_algo))
    except InvalidSignature:
        raise EbayNotificationSignatureError("Cryptographic ECDSA signature verification failed.")

    return {
        "kid": kid,
        "alg": envelope.get("alg") or key_payload.get("algorithm") or "ECDSA",
        "digest": digest_hint,
    }


def _scrub_product_dict(item: Dict[str, Any], target_usernames: Set[str]) -> bool:
    """Scrub eBay seller PII from a product dict if seller matches any deleted identifier."""
    seller = str(item.get("seller_username") or "").strip().lower()
    if not seller or seller not in target_usernames:
        return False
    item["seller_username"] = None
    item["seller_feedback_score"] = None
    item["seller_feedback_percent"] = None
    prov = item.get("data_provenance")
    if isinstance(prov, dict):
        prov["seller_data_status"] = "redacted_per_ebay_account_deletion"
    return True


def process_account_deletion(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Process a verified eBay MARKETPLACE_ACCOUNT_DELETION notification.
    Scrubs matching eBay seller PII across all database tables without affecting
    existing Market Lens SaaS accounts or unrelated analytics data.
    """
    metadata = payload.get("metadata") or {}
    notification = payload.get("notification") or {}
    topic = str(metadata.get("topic") or "MARKETPLACE_ACCOUNT_DELETION")
    notification_id = str(notification.get("notificationId") or "").strip()
    if not notification_id:
        raise ValueError("Missing notification.notificationId in payload.")

    data = notification.get("data") or {}
    username = str(data.get("username") or "").strip()
    user_id = str(data.get("userId") or "").strip()
    eias_token = str(data.get("eiasToken") or "").strip()

    identifiers_raw = [v for v in (username, user_id, eias_token) if v]
    identifiers_lower = {v.lower() for v in identifiers_raw}
    subject_seed = "|".join(sorted(identifiers_lower)) or notification_id
    subject_hash = hashlib.sha256(subject_seed.encode("utf-8")).hexdigest()

    now = utc_now_iso()
    records_scrubbed = 0

    with db_session() as conn:
        existing = conn.execute(
            "SELECT notification_id, records_scrubbed, processed_at FROM ebay_deletion_logs WHERE notification_id = ?",
            (notification_id,),
        ).fetchone()
        if existing:
            return {
                "status": "already_processed",
                "notification_id": notification_id,
                "records_scrubbed": existing["records_scrubbed"],
                "processed_at": existing["processed_at"],
            }

        if identifiers_lower:
            # 1. Scrub products table where seller_username matches
            for ident in identifiers_lower:
                cur = conn.execute(
                    """
                    UPDATE products
                    SET seller_username = NULL,
                        seller_feedback_score = NULL,
                        seller_feedback_percent = NULL
                    WHERE LOWER(COALESCE(seller_username, '')) = ?
                    """,
                    (ident,),
                )
                records_scrubbed += cur.rowcount or 0

            # 2. Scrub saved_products snapshots
            for ident in identifiers_lower:
                like_pat = f"%{ident}%"
                saved_rows = rows_to_dicts(
                    conn.execute(
                        "SELECT id, product_snapshot_json FROM saved_products WHERE LOWER(product_snapshot_json) LIKE ?",
                        (like_pat,),
                    ).fetchall()
                )
                for row in saved_rows:
                    try:
                        snap = json.loads(row["product_snapshot_json"])
                        if isinstance(snap, dict) and _scrub_product_dict(snap, identifiers_lower):
                            conn.execute(
                                "UPDATE saved_products SET product_snapshot_json = ? WHERE id = ?",
                                (json.dumps(snap), row["id"]),
                            )
                            records_scrubbed += 1
                    except Exception:
                        continue

            # 3. Scrub research_sessions cached result snapshots
            for ident in identifiers_lower:
                like_pat = f"%{ident}%"
                session_rows = rows_to_dicts(
                    conn.execute(
                        "SELECT id, results_json FROM research_sessions WHERE LOWER(results_json) LIKE ?",
                        (like_pat,),
                    ).fetchall()
                )
                for row in session_rows:
                    try:
                        items = json.loads(row["results_json"])
                        if isinstance(items, list):
                            changed = False
                            for it in items:
                                if isinstance(it, dict) and _scrub_product_dict(it, identifiers_lower):
                                    changed = True
                                    records_scrubbed += 1
                            if changed:
                                conn.execute(
                                    "UPDATE research_sessions SET results_json = ? WHERE id = ?",
                                    (json.dumps(items), row["id"]),
                                )
                    except Exception:
                        continue

            # 4. Scrub winning_discovery_runs cached result snapshots
            for ident in identifiers_lower:
                like_pat = f"%{ident}%"
                run_rows = rows_to_dicts(
                    conn.execute(
                        "SELECT id, results_json FROM winning_discovery_runs WHERE LOWER(results_json) LIKE ?",
                        (like_pat,),
                    ).fetchall()
                )
                for row in run_rows:
                    try:
                        items = json.loads(row["results_json"])
                        if isinstance(items, list):
                            changed = False
                            for it in items:
                                if isinstance(it, dict) and _scrub_product_dict(it, identifiers_lower):
                                    changed = True
                                    records_scrubbed += 1
                            if changed:
                                conn.execute(
                                    "UPDATE winning_discovery_runs SET results_json = ? WHERE id = ?",
                                    (json.dumps(items), row["id"]),
                                )
                    except Exception:
                        continue

            # 5. Purge matching raw API cache entries
            for ident in identifiers_lower:
                cur = conn.execute(
                    "DELETE FROM api_cache WHERE LOWER(payload_json) LIKE ?",
                    (f"%{ident}%",),
                )
                records_scrubbed += cur.rowcount or 0

        # 6. Write anonymized compliance audit entry (no raw deleted PII retained)
        conn.execute(
            """
            INSERT INTO ebay_deletion_logs
                (notification_id, topic, subject_hash, event_date, publish_date, records_scrubbed, status, processed_at)
            VALUES (?, ?, ?, ?, ?, ?, 'processed', ?)
            """,
            (
                notification_id,
                topic,
                subject_hash,
                notification.get("eventDate"),
                notification.get("publishDate"),
                records_scrubbed,
                now,
            ),
        )

    return {
        "status": "processed",
        "notification_id": notification_id,
        "topic": topic,
        "records_scrubbed": records_scrubbed,
        "processed_at": now,
    }


def list_deletion_audit_logs(limit: int = 20) -> list[Dict[str, Any]]:
    with db_session() as conn:
        return rows_to_dicts(
            conn.execute(
                """
                SELECT notification_id, topic, subject_hash, event_date, publish_date,
                       records_scrubbed, status, processed_at
                FROM ebay_deletion_logs
                ORDER BY processed_at DESC
                LIMIT ?
                """,
                (min(max(1, limit), 100),),
            ).fetchall()
        )


def clear_public_key_cache() -> None:
    _PUBLIC_KEY_CACHE.clear()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Market Lens eBay Notification Utilities")
    parser.add_argument("--generate-token", action="store_true", help="Generate a 48-char eBay verification token")
    parser.add_argument("--length", type=int, default=48, help="Token length (32-80)")
    args = parser.parse_args()
    if args.generate_token:
        print(generate_verification_token(args.length))
