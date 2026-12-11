"""
Market Lens — Generalized eBay USA Official Marketplace Service
Supports:
- Multi-category eBay Browse API v1 (`item_summary/search` with optional `sellers:{username}`, `category_ids`, `q`)
- Browse API `getItem` (`estimatedSoldQuantity` lifetime sold qty & brand extraction)
- Marketplace Insights API v1_beta (`item_sales/search` with strict `lastSoldDate` window checking)
- Commerce Taxonomy API v1 dynamic subcategory lookup
"""
import asyncio
import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

from backend.config import (
    API_CACHE_TTL_SECONDS,
    EBAY_CATEGORY_TREE_ID,
    EBAY_ENDPOINTS,
    EBAY_MARKETPLACE_ID,
    EBAY_MAX_RETRIES,
    EBAY_TIMEOUT_SECONDS,
    get_ebay_runtime_config,
)
from backend.database import db_session, utc_now_iso
from backend.services.category_catalog import get_all_root_category_ids
from backend.services.ebay_auth import (
    EbayAuthError,
    EbayCredentialsMissingError,
    EbayOAuthManager,
    SCOPE_MARKETPLACE_INSIGHTS,
    SCOPE_PUBLIC,
)
from backend.services.ebay_client import EbayAPIError, EbayScopeUnavailableError
from backend.services.private_label import extract_item_brand


def _parse_iso_datetime(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    raw = str(ts).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def is_within_days(iso_ts: Optional[str], days: int, now_dt: Optional[datetime] = None) -> bool:
    """Return True if iso_ts parses cleanly and falls within the last `days` days."""
    dt = _parse_iso_datetime(iso_ts)
    if dt is None:
        return False
    ref = now_dt or datetime.now(timezone.utc)
    return (ref - dt) <= timedelta(days=days)


def _make_cache_key(prefix: str, params: Dict[str, Any]) -> str:
    serialized = json.dumps(params, sort_keys=True, default=str)
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:24]
    return f"{prefix}:{digest}"


def _read_cache(cache_key: str) -> Optional[Dict[str, Any]]:
    now = time.time()
    try:
        with db_session() as conn:
            row = conn.execute(
                "SELECT payload_json, source_name, expires_at FROM api_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if row and float(row["expires_at"]) > now:
            return {
                "payload": json.loads(row["payload_json"]),
                "source_name": row["source_name"],
            }
    except Exception:
        return None
    return None


def _write_cache(cache_key: str, payload: Dict[str, Any], source_name: str, ttl_seconds: int = API_CACHE_TTL_SECONDS) -> None:
    try:
        with db_session() as conn:
            conn.execute(
                """
                INSERT INTO api_cache (cache_key, payload_json, source_name, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    source_name = excluded.source_name,
                    expires_at = excluded.expires_at,
                    created_at = excluded.created_at
                """,
                (cache_key, json.dumps(payload), source_name, time.time() + ttl_seconds, utc_now_iso()),
            )
    except Exception:
        pass


def _log_api_call(
    user_id: Optional[str],
    api_name: str,
    endpoint: str,
    http_status: Optional[int],
    latency_ms: int,
    cache_hit: bool = False,
    error_message: Optional[str] = None,
) -> None:
    try:
        with db_session() as conn:
            conn.execute(
                """
                INSERT INTO api_usage_logs
                    (user_id, api_name, endpoint, http_status, latency_ms, cache_hit, error_message, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, api_name, endpoint, http_status, latency_ms, 1 if cache_hit else 0, error_message, utc_now_iso()),
            )
    except Exception:
        pass


def normalize_browse_summary(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize an eBay Browse itemSummary object into Market Lens's unified schema."""
    price_obj = raw.get("price") or {}
    price_val = float(price_obj.get("value") or 0.0)
    currency = str(price_obj.get("currency") or "USD")

    shipping_cost = 0.0
    ship_opts = raw.get("shippingOptions") or []
    if ship_opts and isinstance(ship_opts, list):
        sc = (ship_opts[0] or {}).get("shippingCost") or {}
        try:
            shipping_cost = float(sc.get("value") or 0.0)
        except (TypeError, ValueError):
            shipping_cost = 0.0

    cats = raw.get("categories") or []
    cat_id = ""
    cat_name = "General"
    if cats and isinstance(cats, list):
        last_cat = cats[-1] or {}
        cat_id = str(last_cat.get("categoryId") or "")
        cat_name = str(last_cat.get("categoryName") or "General")
    elif raw.get("leafCategoryIds"):
        cat_id = str(raw["leafCategoryIds"][0])

    seller = raw.get("seller") or {}
    seller_username = seller.get("username")
    feedback_score = seller.get("feedbackScore")
    try:
        feedback_pct = float(seller.get("feedbackPercentage")) if seller.get("feedbackPercentage") is not None else None
    except (TypeError, ValueError):
        feedback_pct = None

    img = (raw.get("image") or {}).get("imageUrl") or ""
    if not img and raw.get("thumbnailImages"):
        img = (raw["thumbnailImages"][0] or {}).get("imageUrl") or ""

    buying_opts = raw.get("buyingOptions") or []
    buying_str = ", ".join(buying_opts) if isinstance(buying_opts, list) else str(buying_opts)

    item = {
        "ebay_item_id": str(raw.get("itemId") or ""),
        "legacy_item_id": raw.get("legacyItemId"),
        "marketplace_id": EBAY_MARKETPLACE_ID,
        "category_id": cat_id,
        "category_name": cat_name,
        "title": str(raw.get("title") or "").strip(),
        "item_web_url": str(raw.get("itemWebUrl") or ""),
        "image_url": img,
        "price_usd": round(price_val, 2),
        "shipping_cost_usd": round(shipping_cost, 2),
        "currency": currency,
        "condition": raw.get("condition") or "Unknown",
        "buying_options": buying_str,
        "seller_username": seller_username,
        "seller_feedback_score": int(feedback_score) if feedback_score is not None else None,
        "seller_feedback_percent": feedback_pct,
        "brand": extract_item_brand(raw),
        "top_rated_buying_experience": bool(raw.get("topRatedBuyingExperience")),
        "item_creation_date": raw.get("itemCreationDate"),
        "verified_sales_30d": None,
        "sales_data_status": "unavailable",
        "sales_data_source": "Unavailable (Requires Marketplace Insights API approval)",
        "total_listing_sold_qty": None,
        "last_sold_date": None,
    }
    return item


class EbayMarketplaceService:
    """Official eBay Browse, getItem, Taxonomy, and Marketplace Insights client."""

    def __init__(self, oauth: Optional[EbayOAuthManager] = None) -> None:
        self.auth = oauth or EbayOAuthManager()

    async def _request_json(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        scope: str = SCOPE_PUBLIC,
        api_name: str = "eBay Browse API",
        user_id: Optional[str] = None,
        cache_prefix: Optional[str] = None,
    ) -> Tuple[Dict[str, Any], bool]:
        cache_key = _make_cache_key(cache_prefix or api_name, {"url": url, "params": params or {}, "env": self.auth.env})
        cached = _read_cache(cache_key)
        if cached:
            _log_api_call(user_id, api_name, url, 200, 1, cache_hit=True)
            return cached["payload"], True

        last_err: Optional[Exception] = None
        for attempt in range(max(1, EBAY_MAX_RETRIES)):
            t0 = time.time()
            try:
                token = await self.auth.get_access_token(scope=scope, force_refresh=(attempt > 0))
                headers = {
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                    "X-EBAY-C-MARKETPLACE-ID": EBAY_MARKETPLACE_ID,
                }
                async with httpx.AsyncClient(timeout=EBAY_TIMEOUT_SECONDS) as client:
                    resp = await client.get(url, params=params, headers=headers)
                latency_ms = int((time.time() - t0) * 1000)

                if resp.status_code == 200:
                    data = resp.json()
                    _write_cache(cache_key, data, api_name)
                    _log_api_call(user_id, api_name, url, 200, latency_ms, cache_hit=False)
                    return data, False

                if resp.status_code in (401, 403) and scope == SCOPE_MARKETPLACE_INSIGHTS:
                    _log_api_call(user_id, api_name, url, resp.status_code, latency_ms, error_message=resp.text[:300])
                    raise EbayScopeUnavailableError(
                        f"Marketplace Insights API returned HTTP {resp.status_code}. Standard developer keys require eBay approval for buy.marketplace.insights."
                    )

                if resp.status_code == 429 or resp.status_code >= 500:
                    last_err = EbayAPIError(f"{api_name} HTTP {resp.status_code}: {resp.text[:280]}")
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue

                _log_api_call(user_id, api_name, url, resp.status_code, latency_ms, error_message=resp.text[:300])
                raise EbayAPIError(f"{api_name} HTTP {resp.status_code}: {resp.text[:280]}")

            except (EbayCredentialsMissingError, EbayScopeUnavailableError):
                raise
            except EbayAuthError as exc:
                if scope == SCOPE_MARKETPLACE_INSIGHTS:
                    raise EbayScopeUnavailableError(str(exc)) from exc
                raise
            except httpx.HTTPError as exc:
                last_err = EbayAPIError(f"Network error calling {api_name}: {exc}")
                await asyncio.sleep(0.4 * (attempt + 1))

        raise last_err or EbayAPIError(f"{api_name} request failed.")

    async def search_browse(
        self,
        query: Optional[str] = None,
        category_id: Optional[str] = None,
        seller_username: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        condition: Optional[str] = None,
        sort_by: str = "best_match",
        limit: int = 50,
        offset: int = 0,
        include_auctions: bool = False,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Search eBay Browse item_summary/search across any eBay USA category or specific seller."""
        url = EBAY_ENDPOINTS[self.auth.env]["browse_search"]
        clean_q = (query or "").strip()
        clean_cat = (category_id or "").strip()
        if clean_cat.lower() == "all":
            clean_cat = ""

        filters: List[str] = []
        if seller_username:
            filters.append(f"sellers:{{{seller_username.strip()}}}")
        if include_auctions or seller_username:
            filters.append("buyingOptions:{AUCTION|FIXED_PRICE}")
        else:
            filters.append("buyingOptions:{FIXED_PRICE}")

        if min_price is not None or max_price is not None:
            lo = f"{float(min_price):.2f}" if min_price is not None else ""
            hi = f"{float(max_price):.2f}" if max_price is not None else ""
            filters.append(f"price:[{lo}..{hi}]")
            filters.append("priceCurrency:USD")

        if condition:
            cond_upper = condition.strip().upper()
            if cond_upper in {"NEW", "OPEN_BOX", "USED", "REFURBISHED"}:
                filters.append(f"conditions:{{{cond_upper}}}")

        sort_map = {
            "best_match": None,
            "price_asc": "price",
            "price_desc": "-price",
            "newly_listed": "newlyListed",
            "ending_soonest": "endingSoonest",
        }

        # eBay Browse API requires either `q` or `category_ids` and caps `category_ids` to 1 per call (Error 12030).
        if not clean_q and not clean_cat:
            return await self._search_browse_all_roots(
                seller_username=seller_username,
                min_price=min_price,
                max_price=max_price,
                condition=condition,
                sort_by=sort_by,
                limit=limit,
                include_auctions=include_auctions,
                user_id=user_id,
            )

        params: Dict[str, Any] = {
            "limit": min(max(1, limit), 200),
            "offset": max(0, offset),
            "filter": ",".join(filters),
        }
        if clean_q:
            params["q"] = clean_q
        if clean_cat:
            params["category_ids"] = clean_cat
        sort_param = sort_map.get(sort_by)
        if sort_param:
            params["sort"] = sort_param

        payload, cache_hit = await self._request_json(
            url,
            params=params,
            scope=SCOPE_PUBLIC,
            api_name="eBay Browse API v1",
            user_id=user_id,
            cache_prefix="browse_search",
        )
        raw_items = payload.get("itemSummaries") or []
        items = [normalize_browse_summary(it) for it in raw_items if it.get("itemId")]
        return {
            "items": items,
            "total_marketplace_matches": int(payload.get("total") or len(items)),
            "source": "eBay Browse API v1 (Cached)" if cache_hit else "eBay Browse API v1",
        }

    async def _search_browse_all_roots(
        self,
        seller_username: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        condition: Optional[str] = None,
        sort_by: str = "best_match",
        limit: int = 100,
        include_auctions: bool = False,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Fan out Browse searches cleanly across single root categories (respecting allowedMaxCategories=1)."""
        roots = get_all_root_category_ids()
        per_cat_limit = min(50, max(15, (limit // max(1, len(roots))) + 10))
        sem = asyncio.Semaphore(4)

        async def _fetch_root(cid: str) -> Optional[Dict[str, Any]]:
            async with sem:
                return await self.search_browse(
                    query=None,
                    category_id=cid,
                    seller_username=seller_username,
                    min_price=min_price,
                    max_price=max_price,
                    condition=condition,
                    sort_by=sort_by,
                    limit=per_cat_limit,
                    include_auctions=include_auctions,
                    user_id=user_id,
                )

        results = await asyncio.gather(*[_fetch_root(cid) for cid in roots], return_exceptions=True)
        merged: List[Dict[str, Any]] = []
        seen_ids = set()
        total_matches = 0
        first_err: Optional[Exception] = None
        any_ok = False
        for res in results:
            if isinstance(res, Exception):
                if first_err is None:
                    first_err = res
                continue
            any_ok = True
            total_matches += int(res.get("total_marketplace_matches") or 0)
            for it in res.get("items") or []:
                eid = it.get("ebay_item_id")
                if eid and eid not in seen_ids:
                    seen_ids.add(eid)
                    merged.append(it)

        if not any_ok and first_err is not None:
            raise first_err

        return {
            "items": merged[:limit],
            "total_marketplace_matches": max(total_matches, len(merged)),
            "source": "eBay Browse API v1 (All Categories)",
        }

    @staticmethod
    def _parse_item_detail(raw: Dict[str, Any], fallback_item_id: str = "") -> Dict[str, Any]:
        """Normalize a Browse getItem / getItems payload into sold qty, stock, brand, and creation date."""
        lifetime_sold: Optional[int] = None
        remaining_qty: Optional[int] = None
        for avail in raw.get("estimatedAvailabilities") or []:
            if avail.get("estimatedSoldQuantity") is not None:
                try:
                    lifetime_sold = int(avail["estimatedSoldQuantity"])
                except (TypeError, ValueError):
                    pass
            if avail.get("estimatedRemainingQuantity") is not None:
                try:
                    remaining_qty = int(avail["estimatedRemainingQuantity"])
                except (TypeError, ValueError):
                    pass

        price_val = float((raw.get("price") or {}).get("value") or 0.0)
        brand = extract_item_brand(raw)
        seller = raw.get("seller") or {}
        return {
            "ebay_item_id": str(raw.get("itemId") or fallback_item_id),
            "title": raw.get("title") or "",
            "price_usd": round(price_val, 2),
            "condition": raw.get("condition"),
            "brand": brand,
            "total_listing_sold_qty": lifetime_sold,
            "estimated_remaining_qty": remaining_qty,
            "seller_username": seller.get("username"),
            "item_web_url": raw.get("itemWebUrl"),
            "item_creation_date": raw.get("itemCreationDate"),
        }

    async def get_item_detail(self, ebay_item_id: str, user_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Call eBay Browse getItem (`/buy/browse/v1/item/{item_id}`) to inspect:
        - estimatedAvailabilities[].estimatedSoldQuantity (live listing sold qty)
        - estimatedRemainingQuantity
        - brand / localizedAspects
        """
        base = EBAY_ENDPOINTS[self.auth.env]["browse_item"]
        url = f"{base}/{ebay_item_id}"
        raw, cache_hit = await self._request_json(
            url,
            params=None,
            scope=SCOPE_PUBLIC,
            api_name="eBay Browse getItem v1",
            user_id=user_id,
            cache_prefix="browse_getitem",
        )
        parsed = self._parse_item_detail(raw, fallback_item_id=ebay_item_id)
        parsed["cache_hit"] = cache_hit
        return parsed

    async def get_items_batch(self, item_ids: List[str], user_id: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        """
        Batch-fetch up to 20 items per call via Browse getItems (`GET /buy/browse/v1/item?item_ids=...`).
        Returns a mapping of ebay_item_id -> normalized detail dict.
        """
        clean_ids = [str(x).strip() for x in item_ids if x and str(x).strip()]
        if not clean_ids:
            return {}
        url = EBAY_ENDPOINTS[self.auth.env]["browse_item"]
        raw, _ = await self._request_json(
            url,
            params={"item_ids": ",".join(clean_ids[:20])},
            scope=SCOPE_PUBLIC,
            api_name="eBay Browse getItems v1",
            user_id=user_id,
            cache_prefix="browse_getitems",
        )
        out: Dict[str, Dict[str, Any]] = {}
        rows = raw.get("items") or raw.get("responses") or []
        for item_raw in rows:
            if not isinstance(item_raw, dict):
                continue
            parsed = self._parse_item_detail(item_raw)
            if parsed.get("ebay_item_id"):
                out[parsed["ebay_item_id"]] = parsed
        return out

    async def enrich_items_details(
        self,
        items: List[Dict[str, Any]],
        max_items: int = 100,
        user_id: Optional[str] = None,
    ) -> bool:
        """
        Enrich normalized product dicts with real Browse getItems / getItem live sold quantities,
        remaining stock, brand, and itemCreationDate across up to `max_items` listings.
        Returns True if any listing reported `total_listing_sold_qty`.
        """
        targets = [it for it in items if it.get("ebay_item_id")][:max_items]
        if not targets:
            return False

        def _apply_detail(it: Dict[str, Any], det: Dict[str, Any]) -> None:
            if det.get("total_listing_sold_qty") is not None:
                it["total_listing_sold_qty"] = det["total_listing_sold_qty"]
            if det.get("estimated_remaining_qty") is not None:
                it["estimated_remaining_qty"] = det["estimated_remaining_qty"]
            if det.get("brand") and not it.get("brand"):
                it["brand"] = det["brand"]
            if det.get("item_creation_date") and not it.get("item_creation_date"):
                it["item_creation_date"] = det["item_creation_date"]

        detail_method_overridden = type(self).get_item_detail is not EbayMarketplaceService.get_item_detail
        by_id: Dict[str, Dict[str, Any]] = {}

        if not detail_method_overridden and len(targets) > 1:
            chunks = [targets[i : i + 20] for i in range(0, len(targets), 20)]
            # Probe first chunk via batch getItems; if restricted or omits sold qty, fall back to concurrent getItem
            batch_ok = False
            try:
                first_ids = [str(it["ebay_item_id"]) for it in chunks[0]]
                first_map = await self.get_items_batch(first_ids, user_id=user_id)
                if first_map:
                    by_id.update(first_map)
                    batch_ok = any(d.get("total_listing_sold_qty") is not None for d in first_map.values())
            except Exception:
                batch_ok = False

            if batch_ok and len(chunks) > 1:
                batch_sem = asyncio.Semaphore(4)

                async def _fetch_chunk(chunk_items: List[Dict[str, Any]]) -> None:
                    async with batch_sem:
                        ids = [str(it["ebay_item_id"]) for it in chunk_items]
                        try:
                            res_map = await self.get_items_batch(ids, user_id=user_id)
                            by_id.update(res_map)
                        except Exception:
                            pass

                await asyncio.gather(*[_fetch_chunk(ch) for ch in chunks[1:]])

            # Concurrent single getItem fallback for any items missing sold_qty (up to 60 items cleanly)
            missing_sold = [
                it for it in targets
                if str(it["ebay_item_id"]) not in by_id
                or by_id[str(it["ebay_item_id"])].get("total_listing_sold_qty") is None
            ][:60]
            if missing_sold:
                sem = asyncio.Semaphore(10)

                async def _enrich_missing(it: Dict[str, Any]) -> None:
                    async with sem:
                        eid = str(it["ebay_item_id"])
                        try:
                            det = await self.get_item_detail(eid, user_id=user_id)
                            by_id[eid] = det
                        except Exception:
                            pass

                await asyncio.gather(*[_enrich_missing(it) for it in missing_sold])

            for it in targets:
                det = by_id.get(str(it["ebay_item_id"]))
                if det:
                    _apply_detail(it, det)
        else:
            sem = asyncio.Semaphore(8)

            async def _enrich_single(it: Dict[str, Any]) -> None:
                async with sem:
                    try:
                        det = await self.get_item_detail(str(it["ebay_item_id"]), user_id=user_id)
                        _apply_detail(it, det)
                    except Exception:
                        pass

            await asyncio.gather(*[_enrich_single(it) for it in targets[:40]])

        return any(it.get("total_listing_sold_qty") is not None for it in targets)

    async def search_marketplace_insights(
        self,
        query: Optional[str] = None,
        category_id: Optional[str] = None,
        seller_username: Optional[str] = None,
        days_window: int = 30,
        limit: int = 100,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Query eBay Marketplace Insights API (`item_sales/search`) when approved/enabled,
        strictly filtering records by `lastSoldDate` within `days_window`.
        """
        if not get_ebay_runtime_config()["enable_marketplace_insights"]:
            raise EbayScopeUnavailableError(
                "Marketplace Insights API is disabled in Settings (requires eBay buy.marketplace.insights approval)."
            )

        url = EBAY_ENDPOINTS[self.auth.env]["marketplace_insights_search"]
        filters: List[str] = []
        if seller_username:
            filters.append(f"sellers:{{{seller_username.strip()}}}")
        # ISO UTC cutoff for lastSoldDate filter hint
        cutoff_dt = datetime.now(timezone.utc) - timedelta(days=max(1, days_window))

        params: Dict[str, Any] = {
            "limit": min(max(1, limit), 200),
        }
        if query and query.strip():
            params["q"] = query.strip()
        if category_id and category_id.lower() != "all":
            params["category_ids"] = category_id.strip().split(",")[0]
        elif not params.get("q"):
            params["category_ids"] = "11700"
        if filters:
            params["filter"] = ",".join(filters)

        payload, cache_hit = await self._request_json(
            url,
            params=params,
            scope=SCOPE_MARKETPLACE_INSIGHTS,
            api_name="eBay Marketplace Insights v1_beta",
            user_id=user_id,
            cache_prefix="insights_sales",
        )

        now_dt = datetime.now(timezone.utc)
        all_sales = payload.get("itemSales") or []
        window_filtered: List[Dict[str, Any]] = []
        for s in all_sales:
            last_sold = s.get("lastSoldDate")
            if last_sold and is_within_days(last_sold, days_window, now_dt=now_dt):
                window_filtered.append(s)
            elif not last_sold and cutoff_dt is not None:
                # If API omits lastSoldDate, do not count it as verified within strict window
                continue

        return {
            "items": window_filtered,
            "raw_items": all_sales,
            "days_window": days_window,
            "source": "eBay Marketplace Insights v1_beta (Cached)" if cache_hit else "eBay Marketplace Insights v1_beta",
        }

    async def get_taxonomy_subcategories(self, category_id: str, user_id: Optional[str] = None) -> List[Dict[str, str]]:
        """Fetch direct child subcategories for a category ID from eBay Commerce Taxonomy API v1."""
        base = EBAY_ENDPOINTS[self.auth.env]["taxonomy_tree"]
        url = f"{base}/{EBAY_CATEGORY_TREE_ID}/get_category_subtree"
        payload, _ = await self._request_json(
            url,
            params={"category_id": category_id},
            scope=SCOPE_PUBLIC,
            api_name="eBay Taxonomy API v1",
            user_id=user_id,
            cache_prefix="taxonomy_subtree",
        )
        node = payload.get("categorySubtreeNode") or {}
        children = node.get("childCategoryTreeNodes") or []
        out: List[Dict[str, str]] = []
        for ch in children:
            cat = ch.get("category") or {}
            if cat.get("categoryId") and cat.get("categoryName"):
                out.append({
                    "category_id": str(cat["categoryId"]),
                    "name": str(cat["categoryName"]),
                })
        return out
