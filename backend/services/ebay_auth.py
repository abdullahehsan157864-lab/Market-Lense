"""
Market Lens — Official eBay OAuth 2.0 Client Credentials Manager
Supports:
- Standard public scope: https://api.ebay.com/oauth/api_scope (Browse API, Taxonomy API)
- Limited-release scope: https://api.ebay.com/oauth/api_scope/buy.marketplace.insights
"""
import base64
import time
from typing import Dict, Optional, Tuple

import httpx

from backend.config import (
    EBAY_ENDPOINTS,
    EBAY_TIMEOUT_SECONDS,
    get_ebay_runtime_config,
)

SCOPE_PUBLIC = "https://api.ebay.com/oauth/api_scope"
SCOPE_MARKETPLACE_INSIGHTS = "https://api.ebay.com/oauth/api_scope/buy.marketplace.insights"

# Process-wide token cache keyed by (env, client_id, scope) -> (access_token, expires_at_epoch)
_SHARED_TOKEN_CACHE: Dict[Tuple[str, str, str], Tuple[str, float]] = {}


class EbayCredentialsMissingError(RuntimeError):
    """Raised when EBAY_CLIENT_ID or EBAY_CLIENT_SECRET is not configured."""


class EbayAuthError(RuntimeError):
    """Raised when eBay OAuth token minting fails."""


class EbayOAuthManager:
    """Thread-safe / async-friendly OAuth2 Client Credentials token cache."""

    def __init__(
        self,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        env: Optional[str] = None,
    ) -> None:
        runtime = get_ebay_runtime_config()
        self.client_id = (client_id if client_id is not None else runtime["client_id"]).strip()
        self.client_secret = (client_secret if client_secret is not None else runtime["client_secret"]).strip()
        self.env = (env or runtime["env"]).lower()
        if self.env not in EBAY_ENDPOINTS:
            self.env = "production"
        self._enable_insights = runtime["enable_marketplace_insights"]

    @property
    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def get_status(self) -> Dict[str, object]:
        return {
            "configured": self.is_configured,
            "environment": self.env,
            "marketplace": "EBAY_US",
            "browse_api_ready": self.is_configured,
            "taxonomy_api_ready": self.is_configured,
            "marketplace_insights_enabled": self.is_configured and self._enable_insights,
            "client_id_preview": (
                f"{self.client_id[:6]}...{self.client_id[-4:]}"
                if len(self.client_id) > 12
                else ("configured" if self.client_id else "not_configured")
            ),
        }

    def _basic_auth_header(self) -> str:
        raw = f"{self.client_id}:{self.client_secret}".encode("utf-8")
        return "Basic " + base64.b64encode(raw).decode("ascii")

    async def get_access_token(self, scope: str = SCOPE_PUBLIC, force_refresh: bool = False) -> str:
        if not self.is_configured:
            raise EbayCredentialsMissingError(
                "eBay API credentials are not configured. Set EBAY_CLIENT_ID and "
                "EBAY_CLIENT_SECRET in Settings or your .env file (obtain free keys at https://developer.ebay.com/)."
            )

        now = time.time()
        cache_key = (self.env, self.client_id, scope)
        cached = _SHARED_TOKEN_CACHE.get(cache_key)
        if not force_refresh and cached and cached[1] > now + 60:
            return cached[0]

        token_url = EBAY_ENDPOINTS[self.env]["oauth_token"]
        headers = {
            "Authorization": self._basic_auth_header(),
            "Content-Type": "application/x-www-form-urlencoded",
        }
        data = {
            "grant_type": "client_credentials",
            "scope": scope,
        }

        async with httpx.AsyncClient(timeout=EBAY_TIMEOUT_SECONDS) as client:
            resp = await client.post(token_url, headers=headers, data=data)

        if resp.status_code != 200:
            detail = resp.text[:400]
            raise EbayAuthError(
                f"eBay OAuth token request failed (HTTP {resp.status_code}) for scope '{scope}': {detail}"
            )

        payload = resp.json()
        access_token = payload.get("access_token")
        expires_in = int(payload.get("expires_in", 7200))
        if not access_token:
            raise EbayAuthError("eBay OAuth response did not include an access_token.")

        _SHARED_TOKEN_CACHE[cache_key] = (access_token, now + expires_in)
        return access_token

    def clear_cache(self) -> None:
        _SHARED_TOKEN_CACHE.clear()
