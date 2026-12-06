"""
Market Lens — Official eBay REST API Client
Integrates:
1. eBay Buy Browse API v1 (Active listings, prices, images, seller info, item details)
2. eBay Buy Marketplace Insights API v1_beta (Verified historical sold data — Limited Release)
3. eBay Commerce Taxonomy API v1 (Official EBAY_US category tree verification)

Enforces:
- Strict eBay USA (EBAY_US) marketplace restriction
- Strict Home & Kitchen category allowlist & exclusion filter
- SQLite response caching, exponential backoff retries, rate-limit handling, and API usage logging
- Zero fabricated data when credentials or limited-release scopes are absent
"""
import asyncio
import hashlib
import json
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from backend.config import (
    ALLOWED_CATEGORY_IDS,
    API_CACHE_TTL_SECONDS,
    EBAY_CATEGORY_TREE_ID,
    EBAY_ENABLE_MARKETPLACE_INSIGHTS,
    EBAY_ENDPOINTS,
    EBAY_ENV,
    EBAY_MARKETPLACE_ID,
    EBAY_MAX_RETRIES,
    EBAY_TIMEOUT_SECONDS,
    EXCLUDED_CATEGORY_KEYWORDS,
    HOME_AND_KITCHEN_CATEGORIES,
)
from backend.database import db_session, utc_now_iso
from backend.services.ebay_auth import (
    EbayAuthError,
    EbayCredentialsMissingError,
    EbayOAuthManager,
    SCOPE_MARKETPLACE_INSIGHTS,
    SCOPE_PUBLIC,
)


class EbayAPIError(RuntimeError):
    def __init__(self, message: str, status_code: Optional[int] = None, error_code: Optional[str] = None):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


class EbayScopeUnavailableError(EbayAPIError):
    """Raised when a Limited Release API (such as Marketplace Insights) is not approved for the keyset."""


def is_home_and_kitchen_item(item: Dict[str, Any]) -> bool:
    """
    Strictly enforce eBay USA -> Home & Kitchen scope.
    Rejects any item whose categories fall outside allowed Home & Kitchen IDs
    or whose category names contain excluded vertical keywords.
    """
    categories = item.get("categories") or []
    leaf_ids = item.get("leafCategoryIds") or []
    all_ids = set(str(cid) for cid in leaf_ids if cid)
    cat_names: List[str] = []

    for cat in categories:
        if isinstance(cat, dict):
            if cat.get("categoryId"):
                all_ids.add(str(cat["categoryId"]))
            if cat.get("categoryName"):
                cat_names.append(str(cat["categoryName"]).lower())

    # Reject if any category name matches explicitly excluded verticals
    combined_names = " | ".join(cat_names)
    for bad_kw in EXCLUDED_CATEGORY_KEYWORDS:
        if bad_kw in combined_names:
            return False

    # Accept if at least one category ID is in our official Home & Kitchen allowlist
    if all_ids & ALLOWED_CATEGORY_IDS:
        return True

    # Also accept if a subcategory name clearly indicates Home/Kitchen/Garden and no excluded keyword matched
    positive_markers = (
        "kitchen", "dining", "cookware", "bakeware", "home & garden", "home decor",
        "home décor", "bedding", "bath", "household", "storage", "lamps", "lighting",
        "coffee", "flatware", "glassware", "cutlery", "cleaning", "appliance",
    )
    if any(marker in combined_names for marker in positive_markers):
        return True

    return False


def _extract_category_info(item: Dict[str, Any]) -> Tuple[str, str]:
    categories = item.get("categories") or []
    for cat in categories:
        cid = str(cat.get("categoryId", ""))
        if cid in HOME_AND_KITCHEN_CATEGORIES:
            return cid, HOME_AND_KITCHEN_CATEGORIES[cid]
    if categories and isinstance(categories[0], dict):
        return str(categories[0].get("categoryId", "20625")), str(
            categories[0].get("categoryName", "Kitchen, Dining & Bar")
        )
    return "20625", "Kitchen, Dining & Bar"


class EbayAPIClient:
    """Official eBay API integration client with caching, retries, and telemetry."""

    def __init__(self, auth_manager: Optional[EbayOAuthManager] = None) -> None:
        self.auth = auth_manager or EbayOAuthManager()
        self.env = self.auth.env
        self.endpoints = EBAY_ENDPOINTS[self.env]

    def _cache_key(self, api_name: str, params: Dict[str, Any]) -> str:
        raw = json.dumps({"api": api_name, "env": self.env, "params": params}, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _get_cached(self, key: str) -> Optional[Dict[str, Any]]:
        now = time.time()
        with db_session() as conn:
            row = conn.execute(
                "SELECT payload_json, expires_at FROM api_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
            if row and row["expires_at"] > now:
                return json.loads(row["payload_json"])
        return None

    def _set_cached(self, key: str, source_name: str, payload: Dict[str, Any]) -> None:
        now = time.time()
        with db_session() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO api_cache (cache_key, payload_json, source_name, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (key, json.dumps(payload), source_name, now + API_CACHE_TTL_SECONDS, utc_now_iso()),
            )

    def _log_usage(
        self,
        user_id: Optional[str],
        api_name: str,
        endpoint: str,
        http_status: Optional[int],
        latency_ms: int,
        cache_hit: bool = False,
        error_message: Optional[str] = None,
    ) -> None:
        with db_session() as conn:
            conn.execute(
                """
                INSERT INTO api_usage_logs
                    (user_id, api_name, endpoint, http_status, latency_ms, cache_hit, error_message, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    api_name,
                    endpoint,
                    http_status,
                    latency_ms,
                    1 if cache_hit else 0,
                    error_message,
                    utc_now_iso(),
                ),
            )

    async def _request_json(
        self,
        api_name: str,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        scope: str = SCOPE_PUBLIC,
        user_id: Optional[str] = None,
        use_cache: bool = True,
    ) -> Dict[str, Any]:
        params = params or {}
        cache_key = self._cache_key(f"{api_name}:{url}", params)
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                self._log_usage(user_id, api_name, url, 200, 0, cache_hit=True)
                return cached

        token = await self.auth.get_access_token(scope=scope)
        headers = {
            "Authorization": f"Bearer {token}",
            "X-EBAY-C-MARKETPLACE-ID": EBAY_MARKETPLACE_ID,
            "Accept": "application/json",
            "Accept-Language": "en-US",
        }

        last_err: Optional[Exception] = None
        for attempt in range(1, EBAY_MAX_RETRIES + 1):
            t0 = time.monotonic()
            try:
                async with httpx.AsyncClient(timeout=EBAY_TIMEOUT_SECONDS) as client:
                    resp = await client.get(url, headers=headers, params=params)
                latency_ms = int((time.monotonic() - t0) * 1000)

                if resp.status_code == 200:
                    data = resp.json()
                    self._log_usage(user_id, api_name, url, 200, latency_ms, cache_hit=False)
                    if use_cache:
                        self._set_cached(cache_key, api_name, data)
                    return data

                if resp.status_code == 401 and attempt == 1:
                    # Refresh token once and retry
                    token = await self.auth.get_access_token(scope=scope, force_refresh=True)
                    headers["Authorization"] = f"Bearer {token}"
                    continue

                if resp.status_code in (403,):
                    msg = f"Access denied by eBay {api_name} (HTTP 403). Your developer keyset may require approval for this scope."
                    self._log_usage(user_id, api_name, url, 403, latency_ms, error_message=msg)
                    raise EbayScopeUnavailableError(msg, status_code=403, error_code="FORBIDDEN")

                if resp.status_code in (429, 500, 502, 503, 504):
                    self._log_usage(
                        user_id, api_name, url, resp.status_code, latency_ms,
                        error_message=f"Transient HTTP {resp.status_code} (attempt {attempt})"
                    )
                    if attempt < EBAY_MAX_RETRIES:
                        await asyncio.sleep(0.6 * (2 ** (attempt - 1)))
                        continue
                    raise EbayAPIError(
                        f"eBay {api_name} rate-limited or temporarily unavailable (HTTP {resp.status_code}).",
                        status_code=resp.status_code,
                    )

                err_text = resp.text[:400]
                self._log_usage(user_id, api_name, url, resp.status_code, latency_ms, error_message=err_text)
                raise EbayAPIError(
                    f"eBay {api_name} returned HTTP {resp.status_code}: {err_text}",
                    status_code=resp.status_code,
                )
            except (EbayScopeUnavailableError, EbayAPIError, EbayCredentialsMissingError, EbayAuthError):
                raise
            except httpx.HTTPError as exc:
                latency_ms = int((time.monotonic() - t0) * 1000)
                last_err = exc
                self._log_usage(user_id, api_name, url, None, latency_ms, error_message=str(exc))
                if attempt < EBAY_MAX_RETRIES:
                    await asyncio.sleep(0.5 * attempt)
                    continue
                raise EbayAPIError(f"Network error calling eBay {api_name}: {exc}") from exc

        raise EbayAPIError(f"eBay {api_name} failed after retries: {last_err}")

    async def search_active_home_kitchen(
        self,
        query: str,
        category_id: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        condition: Optional[str] = "NEW",
        sort_by: str = "best_match",
        limit: int = 25,
        offset: int = 0,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Query eBay Browse API v1 strictly scoped to EBAY_US -> Home & Kitchen.
        """
        target_category = category_id if (category_id and category_id in ALLOWED_CATEGORY_IDS) else "20625"
        filters = [
            "buyingOptions:{FIXED_PRICE}",
            "itemLocationCountry:US",
            "deliveryCountry:US",
        ]
        if condition and condition.upper() in {"NEW", "USED"}:
            filters.append(f"conditions:{{{condition.upper()}}}")
        if min_price is not None and max_price is not None:
            filters.append(f"price:[{min_price:.2f}..{max_price:.2f}],priceCurrency:USD")
        elif min_price is not None:
            filters.append(f"price:[{min_price:.2f}..],priceCurrency:USD")
        elif max_price is not None:
            filters.append(f"price:[..{max_price:.2f}],priceCurrency:USD")

        sort_map = {
            "best_match": None,
            "price_asc": "price",
            "price_desc": "-price",
            "newly_listed": "newlyListed",
        }
        params: Dict[str, Any] = {
            "q": query,
            "category_ids": target_category,
            "limit": min(max(limit, 1), 200),
            "offset": max(offset, 0),
            "filter": ",".join(filters),
        }
        if sort_map.get(sort_by):
            params["sort"] = sort_map[sort_by]

        raw = await self._request_json(
            api_name="eBay Browse API v1",
            url=self.endpoints["browse_search"],
            params=params,
            scope=SCOPE_PUBLIC,
            user_id=user_id,
        )

        summaries = raw.get("itemSummaries") or []
        filtered_items = [item for item in summaries if is_home_and_kitchen_item(item)]

        return {
            "total_marketplace_matches": int(raw.get("total", len(filtered_items))),
            "returned_count": len(filtered_items),
            "excluded_non_home_kitchen": len(summaries) - len(filtered_items),
            "items": [self.normalize_browse_item(it) for it in filtered_items],
            "source": "eBay Browse API v1 (Live Active Listings)",
            "fetched_at": utc_now_iso(),
        }

    async def get_item_details(self, ebay_item_id: str, user_id: Optional[str] = None) -> Dict[str, Any]:
        """Fetch full item details from Browse API GET /item/{item_id}."""
        url = f"{self.endpoints['browse_item']}/{ebay_item_id}"
        raw = await self._request_json(
            api_name="eBay Browse API v1 (getItem)",
            url=url,
            params={},
            scope=SCOPE_PUBLIC,
            user_id=user_id,
        )
        return self.normalize_browse_item(raw, is_detail=True)

    async def search_verified_sold_items(
        self,
        query: str,
        category_id: str = "20625",
        limit: int = 50,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Query eBay Marketplace Insights API v1_beta for verified historical sold items (last 90 days).
        Limited Release API: requires approved OAuth scope buy.marketplace.insights.
        """
        if not EBAY_ENABLE_MARKETPLACE_INSIGHTS:
            raise EbayScopeUnavailableError(
                "Marketplace Insights API is disabled in configuration. "
                "Apply for Limited Release approval at developer.ebay.com and set "
                "EBAY_ENABLE_MARKETPLACE_INSIGHTS=true to enable verified 30-day historical sales."
            )
        target_category = category_id if category_id in ALLOWED_CATEGORY_IDS else "20625"
        params = {
            "q": query,
            "category_ids": target_category,
            "limit": min(max(limit, 1), 200),
            "filter": "buyingOptions:{FIXED_PRICE}",
        }
        raw = await self._request_json(
            api_name="eBay Marketplace Insights API v1_beta",
            url=self.endpoints["marketplace_insights_search"],
            params=params,
            scope=SCOPE_MARKETPLACE_INSIGHTS,
            user_id=user_id,
        )
        sales = raw.get("itemSales") or []
        filtered = [it for it in sales if is_home_and_kitchen_item(it)]
        return {
            "total_sold_matches": int(raw.get("total", len(filtered))),
            "items": filtered,
            "source": "eBay Marketplace Insights API v1_beta (Historical Verified)",
            "fetched_at": utc_now_iso(),
        }

    async def get_taxonomy_subtree(
        self, category_id: str = "20625", user_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Verify official EBAY_US Home & Kitchen category subtree via Commerce Taxonomy API v1."""
        url = f"{self.endpoints['taxonomy_tree']}/{EBAY_CATEGORY_TREE_ID}/get_category_subtree"
        return await self._request_json(
            api_name="eBay Commerce Taxonomy API v1",
            url=url,
            params={"category_id": category_id},
            scope=SCOPE_PUBLIC,
            user_id=user_id,
        )

    @staticmethod
    def normalize_browse_item(item: Dict[str, Any], is_detail: bool = False) -> Dict[str, Any]:
        """Map official eBay Browse API payload into Market Lens's verified product schema."""
        price_obj = item.get("price") or {}
        price_val = float(price_obj.get("value", 0.0) or 0.0)
        currency = price_obj.get("currency", "USD")

        shipping_cost = 0.0
        shipping_options = item.get("shippingOptions") or []
        if shipping_options and isinstance(shipping_options[0], dict):
            ship_obj = shipping_options[0].get("shippingCost") or {}
            shipping_cost = float(ship_obj.get("value", 0.0) or 0.0)

        seller = item.get("seller") or {}
        image = item.get("image") or {}
        cat_id, cat_name = _extract_category_info(item)

        # Check estimatedAvailabilities from getItem (total listing sold qty, NOT 30-day rolling)
        total_listing_sold_qty: Optional[int] = None
        if is_detail:
            avails = item.get("estimatedAvailabilities") or []
            if avails and isinstance(avails[0], dict):
                sold_q = avails[0].get("estimatedSoldQuantity")
                if sold_q is not None:
                    total_listing_sold_qty = int(sold_q)

        return {
            "ebay_item_id": str(item.get("itemId", "")),
            "legacy_item_id": str(item.get("legacyItemId", "")) if item.get("legacyItemId") else None,
            "marketplace_id": EBAY_MARKETPLACE_ID,
            "category_id": cat_id,
            "category_name": cat_name,
            "title": str(item.get("title", "")).strip(),
            "item_web_url": str(item.get("itemWebUrl", "")),
            "image_url": image.get("imageUrl"),
            "price_usd": round(price_val, 2),
            "shipping_cost_usd": round(shipping_cost, 2),
            "currency": currency,
            "condition": item.get("condition", "Unknown"),
            "buying_options": ", ".join(item.get("buyingOptions") or ["FIXED_PRICE"]),
            "seller_username": seller.get("username"),
            "seller_feedback_score": (
                int(seller["feedbackScore"]) if seller.get("feedbackScore") is not None else None
            ),
            "seller_feedback_percent": (
                float(seller["feedbackPercentage"]) if seller.get("feedbackPercentage") is not None else None
            ),
            "verified_sales_30d": None,
            "sales_data_status": "unavailable",
            "sales_data_source": "Unavailable (Browse API provides active listings only; 30-day verified sales require Marketplace Insights API approval)",
            "total_listing_sold_qty": total_listing_sold_qty,
            "data_provenance": {
                "price_and_listing": "Live Verified (eBay Browse API v1)",
                "seller_metrics": "Live Verified (eBay Browse API v1)" if seller.get("username") else "Unavailable",
                "verified_sales_30d": "Unavailable (Requires Marketplace Insights API Approval)",
                "total_listing_sold_qty": (
                    "Live Verified (eBay Browse API getItem)" if total_listing_sold_qty is not None else "Unavailable"
                ),
            },
            "last_researched_at": utc_now_iso(),
        }
