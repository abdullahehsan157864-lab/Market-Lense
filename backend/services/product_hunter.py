"""
Market Lens — Product Hunter eBay Browse Service

Official eBay Buy Browse API v1 only (no scraping):
- OAuth client-credentials token via EbayOAuthManager (https://api.ebay.com/oauth/api_scope),
  cached until shortly before expiry and refreshed automatically.
- Search: GET /buy/browse/v1/item_summary/search with `q` or `category_ids` (one is required),
  plus `filter` for sellers / conditions / price / buyingOptions.
- Sold quantity: GET /buy/browse/v1/item/{id} ->
  estimatedAvailabilities[0].estimatedSoldQuantity (TOTAL sold on the listing,
  explicitly NOT a last-30-days figure). Missing value stays None -> UI shows "n/a", never 0.
- At most 8 parallel getItem requests; search results cached ~10 min, item details ~30 min.
- Every request sends X-EBAY-C-MARKETPLACE-ID for the requested marketplace.
"""
import asyncio
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from backend.config import EBAY_ENDPOINTS, EBAY_MAX_RETRIES, EBAY_TIMEOUT_SECONDS
from backend.services.ebay_auth import (
    EbayAuthError,
    EbayOAuthManager,
    SCOPE_PUBLIC,
)
from backend.services.ebay_marketplace import _log_api_call, _make_cache_key, _read_cache, _write_cache

SEARCH_CACHE_TTL_SECONDS = 600  # ~10 minutes
ITEM_CACHE_TTL_SECONDS = 1800  # ~30 minutes
MAX_PARALLEL_ITEM_REQUESTS = 8

MARKETPLACES: Dict[str, Dict[str, str]] = {
    "US": {"marketplace_id": "EBAY_US", "currency": "USD", "language": "en-US"},
    "UK": {"marketplace_id": "EBAY_GB", "currency": "GBP", "language": "en-GB"},
    "AU": {"marketplace_id": "EBAY_AU", "currency": "AUD", "language": "en-AU"},
    "DE": {"marketplace_id": "EBAY_DE", "currency": "EUR", "language": "de-DE"},
    "CA": {"marketplace_id": "EBAY_CA", "currency": "CAD", "language": "en-CA"},
}

_SELLER_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")


class ProductHunterError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def normalize_marketplace(value: Optional[str]) -> Tuple[str, Dict[str, str]]:
    """Accept US/UK/AU/DE/CA (or EBAY_US-style IDs) and return (code, config)."""
    raw = (value or "US").strip().upper()
    if raw.startswith("EBAY_"):
        raw = raw[len("EBAY_"):]
    if raw == "GB":
        raw = "UK"
    if raw not in MARKETPLACES:
        raise ValueError("Marketplace must be one of US, UK, AU, DE or CA.")
    return raw, MARKETPLACES[raw]


def normalize_hunter_summary(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Map a Browse itemSummary into the Product Hunter table schema."""
    price_obj = raw.get("price") or {}
    try:
        price = round(float(price_obj.get("value") or 0.0), 2)
    except (TypeError, ValueError):
        price = 0.0
    currency = str(price_obj.get("currency") or "USD")

    shipping_cost = 0.0
    ship_opts = raw.get("shippingOptions") or []
    if ship_opts and isinstance(ship_opts, list) and isinstance(ship_opts[0], dict):
        try:
            shipping_cost = round(float((ship_opts[0].get("shippingCost") or {}).get("value") or 0.0), 2)
        except (TypeError, ValueError):
            shipping_cost = 0.0

    seller = raw.get("seller") or {}
    feedback_pct = seller.get("feedbackPercentage")
    try:
        feedback_pct = float(feedback_pct) if feedback_pct is not None else None
    except (TypeError, ValueError):
        feedback_pct = None

    image_url = (raw.get("image") or {}).get("imageUrl") or ""
    if not image_url and raw.get("thumbnailImages"):
        image_url = (raw["thumbnailImages"][0] or {}).get("imageUrl") or ""

    return {
        "ebay_item_id": str(raw.get("itemId") or ""),
        "title": str(raw.get("title") or "").strip(),
        "image_url": image_url,
        "item_url": str(raw.get("itemWebUrl") or ""),
        "price": price,
        "shipping_cost": shipping_cost,
        "total_price": round(price + shipping_cost, 2),
        "currency": currency,
        "sold_qty": None,  # filled by getItem enrichment; None renders as "n/a"
        "seller_name": seller.get("username"),
        "seller_feedback_percent": feedback_pct,
        "condition": raw.get("condition") or "Unknown",
    }


def parse_sold_qty(raw_detail: Dict[str, Any]) -> Optional[int]:
    """estimatedAvailabilities[0].estimatedSoldQuantity — total sold on this listing."""
    avails = raw_detail.get("estimatedAvailabilities") or []
    if avails and isinstance(avails[0], dict):
        sold = avails[0].get("estimatedSoldQuantity")
        if sold is not None:
            try:
                return int(sold)
            except (TypeError, ValueError):
                return None
    return None


class ProductHunterService:
    """Thin, mockable Browse API client scoped to Product Hunter."""

    def __init__(self, auth: Optional[EbayOAuthManager] = None) -> None:
        self.auth = auth or EbayOAuthManager()

    async def _get_json(
        self,
        url: str,
        params: Dict[str, Any],
        marketplace_id: str,
        language: str,
        cache_prefix: str,
        ttl_seconds: int,
        user_id: Optional[str] = None,
        api_name: str = "Product Hunter Browse API",
    ) -> Dict[str, Any]:
        cache_key = _make_cache_key(
            cache_prefix, {"url": url, "params": params, "env": self.auth.env, "mkt": marketplace_id}
        )
        cached = _read_cache(cache_key)
        if cached:
            _log_api_call(user_id, api_name, url, 200, 1, cache_hit=True)
            return cached["payload"]

        last_err: Optional[Exception] = None
        for attempt in range(max(1, EBAY_MAX_RETRIES)):
            t0 = time.time()
            try:
                token = await self.auth.get_access_token(
                    scope=SCOPE_PUBLIC, force_refresh=(attempt > 0)
                )
                headers = {
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                    "Accept-Language": language,
                    "X-EBAY-C-MARKETPLACE-ID": marketplace_id,
                }
                async with httpx.AsyncClient(timeout=EBAY_TIMEOUT_SECONDS) as client:
                    resp = await client.get(url, params=params, headers=headers)
                latency_ms = int((time.time() - t0) * 1000)

                if resp.status_code == 200:
                    data = resp.json()
                    _write_cache(cache_key, data, api_name, ttl_seconds=ttl_seconds)
                    _log_api_call(user_id, api_name, url, 200, latency_ms, cache_hit=False)
                    return data

                if resp.status_code == 429:
                    _log_api_call(user_id, api_name, url, 429, latency_ms, error_message=resp.text[:300])
                    last_err = ProductHunterError(
                        "eBay is rate-limiting requests right now. Please wait a moment and try again.",
                        status_code=429,
                    )
                    if attempt < EBAY_MAX_RETRIES - 1:
                        await asyncio.sleep(0.6 * (2 ** attempt))
                        continue
                    raise last_err

                if resp.status_code >= 500:
                    _log_api_call(user_id, api_name, url, resp.status_code, latency_ms, error_message=resp.text[:300])
                    last_err = ProductHunterError(
                        "eBay is temporarily unavailable. Please try again in a few moments.",
                        status_code=502,
                    )
                    if attempt < EBAY_MAX_RETRIES - 1:
                        await asyncio.sleep(0.5 * (attempt + 1))
                        continue
                    raise last_err

                _log_api_call(user_id, api_name, url, resp.status_code, latency_ms, error_message=resp.text[:300])
                raise ProductHunterError(
                    f"eBay returned an error (HTTP {resp.status_code}). Check your search filters and try again.",
                    status_code=502,
                )
            except (ProductHunterError, EbayAuthError):
                raise
            except httpx.HTTPError as exc:
                latency_ms = int((time.time() - t0) * 1000)
                _log_api_call(user_id, api_name, url, None, latency_ms, error_message=str(exc))
                last_err = ProductHunterError(
                    "Could not reach eBay. Check your connection and try again.",
                    status_code=504,
                )
                if attempt < EBAY_MAX_RETRIES - 1:
                    await asyncio.sleep(0.4 * (attempt + 1))
                    continue
                raise last_err from exc

        raise last_err or ProductHunterError("eBay request failed. Please try again.")

    async def get_sold_qty(
        self, ebay_item_id: str, marketplace_id: str, language: str, user_id: Optional[str] = None
    ) -> Optional[int]:
        """Total sold on this listing via Browse getItem. None when eBay does not expose it."""
        base = EBAY_ENDPOINTS[self.auth.env]["browse_item"]
        url = f"{base}/{ebay_item_id}"
        raw = await self._get_json(
            url,
            {},
            marketplace_id,
            language,
            cache_prefix=f"ph_item:{marketplace_id}",
            ttl_seconds=ITEM_CACHE_TTL_SECONDS,
            user_id=user_id,
            api_name="Product Hunter getItem",
        )
        return parse_sold_qty(raw)

    async def _enrich_sold_qty(
        self, items: List[Dict[str, Any]], marketplace_id: str, language: str, user_id: Optional[str]
    ) -> None:
        sem = asyncio.Semaphore(MAX_PARALLEL_ITEM_REQUESTS)

        async def _fetch(item: Dict[str, Any]) -> None:
            async with sem:
                try:
                    item["sold_qty"] = await self.get_sold_qty(
                        str(item["ebay_item_id"]), marketplace_id, language, user_id=user_id
                    )
                except Exception:
                    item["sold_qty"] = None  # never fabricate 0

        await asyncio.gather(*[_fetch(it) for it in items if it.get("ebay_item_id")])

    async def search(
        self,
        query: Optional[str] = None,
        category_id: Optional[str] = None,
        seller_username: Optional[str] = None,
        marketplace: str = "US",
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        condition: Optional[str] = None,
        sort_by: str = "best_match",
        limit: int = 50,
        offset: int = 0,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        code, cfg = normalize_marketplace(marketplace)
        clean_q = (query or "").strip()
        clean_cat = (category_id or "").strip()
        if not clean_q and not clean_cat:
            raise ValueError("Enter a keyword or a category ID to search.")

        filters: List[str] = ["buyingOptions:{FIXED_PRICE|AUCTION}"]
        clean_seller = (seller_username or "").strip()
        if clean_seller:
            if not _SELLER_RE.match(clean_seller):
                raise ValueError("Seller username contains unsupported characters.")
            filters.append(f"sellers:{{{clean_seller}}}")
        if condition and condition.strip().upper() in {"NEW", "USED"}:
            filters.append(f"conditions:{{{condition.strip().upper()}}}")
        if min_price is not None or max_price is not None:
            lo = f"{float(min_price):.2f}" if min_price is not None else ""
            hi = f"{float(max_price):.2f}" if max_price is not None else ""
            filters.append(f"price:[{lo}..{hi}]")
            filters.append(f"priceCurrency:{cfg['currency']}")

        sort_map = {
            "best_match": None,
            "price_asc": "price",
            "price_desc": "-price",
            "newly_listed": "newlyListed",
        }
        params: Dict[str, Any] = {
            "limit": min(max(1, int(limit)), 200),
            "offset": max(0, int(offset)),
            "filter": ",".join(filters),
        }
        if clean_q:
            params["q"] = clean_q
        if clean_cat:
            params["category_ids"] = clean_cat
        sort_param = sort_map.get(sort_by or "best_match")
        if sort_param:
            params["sort"] = sort_param

        url = EBAY_ENDPOINTS[self.auth.env]["browse_search"]
        payload = await self._get_json(
            url,
            params,
            cfg["marketplace_id"],
            cfg["language"],
            cache_prefix=f"ph_search:{cfg['marketplace_id']}",
            ttl_seconds=SEARCH_CACHE_TTL_SECONDS,
            user_id=user_id,
            api_name="Product Hunter Browse Search",
        )
        items = [
            normalize_hunter_summary(it)
            for it in (payload.get("itemSummaries") or [])
            if isinstance(it, dict) and it.get("itemId")
        ]
        await self._enrich_sold_qty(items, cfg["marketplace_id"], cfg["language"], user_id)
        return {
            "items": items,
            "total": int(payload.get("total") or len(items)),
            "marketplace": code,
            "marketplace_id": cfg["marketplace_id"],
            "currency": cfg["currency"],
        }
