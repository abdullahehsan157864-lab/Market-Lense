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
- Paging: pages through Browse results (100/page, offset a multiple of limit) until the
  requested Result Count (50/200) of category-matching listings is collected or eBay is exhausted.
- Category strictness: when a category ID is given, listings whose Browse `categories`
  do not include that ID are excluded (never return unrelated products).
- Winning metrics (category-first hunting): top lifetime-sold candidates are enriched with
  sold-in-last-30-days from the best available source — real eBay Marketplace Insights when
  enabled/approved, otherwise the existing Apify/RapidAPI sold-history helper (labeled estimate).
  Competition = Browse title-search total for the same product. Each item gets a Hunter Score
  (demand + competition + lifetime momentum) and an is_winning flag (sold_30d >= 15).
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

    categories = [
        str(c.get("categoryId"))
        for c in (raw.get("categories") or [])
        if isinstance(c, dict) and c.get("categoryId")
    ]
    return {
        "ebay_item_id": str(raw.get("itemId") or ""),
        "title": str(raw.get("title") or "").strip(),
        "image_url": image_url,
        "item_url": str(raw.get("itemWebUrl") or ""),
        "price": price,
        "shipping_cost": shipping_cost,
        "total_price": round(price + shipping_cost, 2),
        "currency": currency,
        "sold_qty": None,  # lifetime total via getItem; None renders as "n/a"
        "sold_30d": None,  # filled by winning-metrics enrichment when a real/estimate source has data
        "sold_30d_source": "unavailable",  # ebay_insights (real) | apify/rapidapi (estimate) | unavailable
        "sold_30d_is_estimate": False,
        "competition_listings": None,  # Browse title-search total for the same product
        "hunter_score": None,
        "is_winning": False,  # sold_30d >= 15
        "seller_name": seller.get("username"),
        "seller_feedback_percent": feedback_pct,
        "condition": raw.get("condition") or "Unknown",
        "categories": categories,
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


def legacy_item_key(ebay_item_id: Any) -> str:
    """Last pipe segment digits (Browse 'v1|226|12345' -> '12345'); '' when none found."""
    raw = str(ebay_item_id or "")
    tail = raw.split("|")[-1]
    digits = re.sub(r"\D", "", tail)
    return digits


def belongs_to_category(item: Dict[str, Any], wanted_category_ids: Any) -> bool:
    """Strict category membership from the Browse summary's own categories list."""
    wanted = {str(c).strip() for c in (wanted_category_ids or []) if str(c).strip()}
    if not wanted:
        return True
    cats = {str(c) for c in (item.get("categories") or [])}
    return bool(cats & wanted)


def compute_hunter_score(item: Dict[str, Any]) -> float:
    """
    Hunter Score 0-100 from demand + competition + lifetime momentum.
    - Demand (0-50): sold_30d when available (>=50→50, >=25→42, >=15→34, >=5→20, else 6);
      otherwise lifetimesold proxy capped at 30 (marked by sold_30d_source='unavailable').
    - Competition (0-35): fewer competing listings scores higher (<=20→35 ... >400→6); unknown → 10.
    - Momentum (0-15): lifetime sold signal, min(15, lifetime/20).
    """
    sold30 = item.get("sold_30d")
    lifetime = item.get("sold_qty")
    if sold30 is not None:
        s30 = int(sold30)
        demand_pts = 50.0 if s30 >= 50 else 42.0 if s30 >= 25 else 34.0 if s30 >= 15 else 20.0 if s30 >= 5 else 6.0
    elif lifetime is not None:
        demand_pts = min(30.0, 4.0 + int(lifetime) / 10.0)
    else:
        demand_pts = 0.0

    comp = item.get("competition_listings")
    if comp is None:
        comp_pts = 10.0
    else:
        c = int(comp)
        comp_pts = 35.0 if c <= 20 else 28.0 if c <= 60 else 20.0 if c <= 150 else 12.0 if c <= 400 else 6.0

    momentum_pts = min(15.0, int(lifetime) / 20.0) if lifetime is not None else 0.0
    return round(demand_pts + comp_pts + momentum_pts, 1)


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

    async def _enrich_winning_metrics(
        self,
        items: List[Dict[str, Any]],
        query: Optional[str],
        category_id: Optional[str],
        seller_username: Optional[str],
        marketplace_id: str,
        language: str,
        user_id: Optional[str],
    ) -> Dict[str, str]:
        """
        Enrich top lifetime-sold candidates with competition counts and sold-in-last-30-days.
        Best available source wins: real eBay Marketplace Insights (when enabled) first,
        else the existing Apify/RapidAPI sold-history helper aggregated per listing (estimate).
        Returns {"source": ..., "is_estimate": "true"/"false"} describing what was assigned.
        """
        outcome = {"source": "unavailable", "is_estimate": "false"}
        if not items:
            return outcome

        ranked = sorted(
            items,
            key=lambda it: (it.get("sold_qty") is not None, int(it.get("sold_qty") or 0)),
            reverse=True,
        )
        candidates = ranked[:40]

        # --- Competition: Browse title-search total for the same product (cached) ---
        sem = asyncio.Semaphore(MAX_PARALLEL_ITEM_REQUESTS)
        search_url = EBAY_ENDPOINTS[self.auth.env]["browse_search"]

        async def _competition(item: Dict[str, Any]) -> None:
            async with sem:
                title_q = str(item.get("title") or "").strip()[:80]
                if not title_q:
                    return
                try:
                    payload = await self._get_json(
                        search_url,
                        {"q": title_q, "limit": 1, "offset": 0},
                        marketplace_id,
                        language,
                        cache_prefix=f"ph_comp:{marketplace_id}",
                        ttl_seconds=SEARCH_CACHE_TTL_SECONDS,
                        user_id=user_id,
                        api_name="Product Hunter Competition",
                    )
                    total = payload.get("total")
                    item["competition_listings"] = int(total) if total is not None else None
                except Exception:
                    item["competition_listings"] = None

        await asyncio.gather(*[_competition(it) for it in candidates])

        # --- Sold last 30 days: real Insights first, else third-party estimate ---
        sold_map: Dict[str, int] = {}
        try:
            from backend.services.ebay_marketplace import EbayMarketplaceService

            insights = await EbayMarketplaceService().search_marketplace_insights(
                query=query or None,
                category_id=(category_id or "").split(",")[0] or None,
                seller_username=seller_username or None,
                days_window=30,
                limit=200,
                user_id=user_id,
            )
            for rec in insights.get("items") or []:
                key = legacy_item_key(rec.get("itemId") or rec.get("item_id") or "")
                qty = rec.get("totalSoldQuantity")
                if key and qty is not None:
                    try:
                        sold_map[key] = int(qty)
                    except (TypeError, ValueError):
                        continue
            if sold_map:
                outcome = {"source": "ebay_insights", "is_estimate": "false"}
        except Exception:
            sold_map = {}

        if not sold_map:
            try:
                from backend.services.apify_sold import search_third_party_sold_items
                from backend.services.ebay_marketplace import is_within_days

                tp = await search_third_party_sold_items(
                    query=query or None,
                    category_id=category_id or None,
                    seller_username=seller_username or None,
                    max_results=200,
                )
                if tp and tp.get("items"):
                    for row in tp["items"]:
                        sold_at = row.get("sold_at")
                        if not sold_at or not is_within_days(sold_at, 30):
                            continue
                        key = legacy_item_key(row.get("legacy_item_id") or row.get("link") or "")
                        if not key:
                            continue
                        try:
                            qty = int(row.get("quantity_sold") or 1)
                        except (TypeError, ValueError):
                            qty = 1
                        sold_map[key] = sold_map.get(key, 0) + qty
                    if sold_map:
                        outcome = {"source": str(tp.get("provider") or "third_party"), "is_estimate": "true"}
            except Exception:
                sold_map = sold_map or {}

        is_est = outcome["is_estimate"] == "true"
        for it in candidates:
            key = legacy_item_key(it.get("ebay_item_id"))
            if key and key in sold_map:
                it["sold_30d"] = int(sold_map[key])
                it["sold_30d_source"] = outcome["source"]
                it["sold_30d_is_estimate"] = is_est
            it["is_winning"] = bool(it.get("sold_30d") is not None and int(it["sold_30d"]) >= 15)
        return outcome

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
        sort_param = sort_map.get(sort_by or "best_match")
        wanted_count = min(max(1, int(limit)), 200)
        start_offset = max(0, int(offset))
        wanted_categories = [c.strip() for c in clean_cat.split(",") if c.strip()]

        base_params: Dict[str, Any] = {"filter": ",".join(filters)}
        if clean_q:
            base_params["q"] = clean_q
        if clean_cat:
            base_params["category_ids"] = clean_cat
        if sort_param:
            base_params["sort"] = sort_param

        url = EBAY_ENDPOINTS[self.auth.env]["browse_search"]
        page_size = 100  # offset must stay a multiple of limit (eBay errorId 12515)
        items: List[Dict[str, Any]] = []
        seen_ids: set = set()
        total_found: Optional[int] = None
        raw_fetched = 0
        raw_cap = max(wanted_count * 4, wanted_count)
        current_offset = start_offset
        while len(items) < wanted_count and raw_fetched < raw_cap:
            params = dict(base_params)
            params["limit"] = page_size
            params["offset"] = current_offset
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
            if total_found is None:
                try:
                    total_found = int(payload.get("total") or 0)
                except (TypeError, ValueError):
                    total_found = 0
            page_raw = [it for it in (payload.get("itemSummaries") or []) if isinstance(it, dict) and it.get("itemId")]
            if not page_raw:
                break
            raw_fetched += len(page_raw)
            for raw_item in page_raw:
                normalized = normalize_hunter_summary(raw_item)
                if normalized["ebay_item_id"] in seen_ids:
                    continue
                # Strict category match: drop anything whose own Browse categories
                # do not include the requested category ID.
                if wanted_categories and not belongs_to_category(normalized, wanted_categories):
                    continue
                seen_ids.add(normalized["ebay_item_id"])
                items.append(normalized)
            current_offset += page_size
            if total_found and (current_offset - start_offset) >= total_found:
                break

        await self._enrich_sold_qty(items, cfg["marketplace_id"], cfg["language"], user_id)
        enrich_outcome = await self._enrich_winning_metrics(
            items,
            query=clean_q or None,
            category_id=clean_cat or None,
            seller_username=clean_seller or None,
            marketplace_id=cfg["marketplace_id"],
            language=cfg["language"],
            user_id=user_id,
        )
        for it in items:
            it["hunter_score"] = compute_hunter_score(it)
        # Best products first: verified/estimated winners (>=15 sold/30d), then Hunter Score.
        items.sort(
            key=lambda it: (
                1 if it.get("is_winning") else 0,
                float(it.get("hunter_score") or 0),
            ),
            reverse=True,
        )
        return {
            "items": items[:wanted_count],
            "total": int(total_found if total_found is not None else len(items)),
            "marketplace": code,
            "marketplace_id": cfg["marketplace_id"],
            "currency": cfg["currency"],
            "sold_30d_source": enrich_outcome.get("source", "unavailable"),
            "sold_30d_is_estimate": enrich_outcome.get("is_estimate") == "true",
        }
