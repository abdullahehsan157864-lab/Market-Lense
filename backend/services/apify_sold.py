"""
Market Lens — Apify eBay Sold Listings Integration (No Credit Card Required: $5/mo Free Credit)
Calls official Apify v2 `run-sync-get-dataset-items` endpoint for eBay sold history
with exact sold dates (`soldAt`) across 7, 15, 30, 60, and 90 day windows.

Default Actor: `caffein.dev~ebay-sold-listings` (override via APIFY_EBAY_ACTOR_ID).
Also exposes `search_third_party_sold_items()` so Competitor Research, Product Research,
and Winning Products share a single unified fallback path (Apify -> RapidAPI).
"""
import json
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

import httpx

from backend.config import API_CACHE_TTL_SECONDS, get_apify_config
from backend.database import db_session, utc_now_iso
from backend.services.rapidapi_sold import (
    RapidApiSoldError,
    RapidApiSoldService,
    _make_cache_key,
    _read_cache,
    _write_cache,
    extract_legacy_item_id,
    parse_sold_date,
)

APIFY_TIMEOUT_SECONDS = 45.0


class ApifySoldError(Exception):
    """Raised when Apify eBay Sold Actor call fails."""


def _log_apify_call(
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
                (None, api_name, endpoint, http_status, latency_ms, 1 if cache_hit else 0, error_message, utc_now_iso()),
            )
    except Exception:
        pass


class ApifySoldService:
    """Async client for Apify v2 eBay Sold Listings Actor (`run-sync-get-dataset-items`)."""

    def __init__(self) -> None:
        self.cfg = get_apify_config()

    @property
    def is_configured(self) -> bool:
        return bool(self.cfg.get("token"))

    def _build_actor_input(
        self,
        query: Optional[str],
        category_id: Optional[str],
        seller_username: Optional[str],
        max_results: int,
        item_urls: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        actor_id = (self.cfg.get("actor_id") or "caffein.dev~ebay-sold-listings").replace("/", "~")
        clean_q = (query or "").strip()
        clean_cat = (category_id or "").strip()
        if clean_cat.lower() in ("", "all"):
            clean_cat = ""

        # URL-based actors (e.g. memo23/ebay-search-scraper-ppe) accept startUrls
        if "memo23" in actor_id or "search-scraper" in actor_id:
            if item_urls:
                return {
                    "startUrls": [{"url": u} for u in item_urls[:20]],
                    "maxItems": min(max(10, max_results), 100),
                    "proxyConfiguration": {"useApifyProxy": True},
                }
            url = f"https://www.ebay.com/sch/i.html?_nkw={quote_plus(clean_q or 'home kitchen')}&LH_Sold=1&LH_Complete=1"
            if clean_cat:
                url += f"&_sacat={clean_cat.split(',')[0]}"
            if seller_username:
                url += f"&_ssn={quote_plus(seller_username.strip())}"
            return {
                "startUrls": [{"url": url}],
                "maxItems": min(max(10, max_results), 100),
                "proxyConfiguration": {"useApifyProxy": True},
            }

        # Direct itemUrls mode for caffein.dev~ebay-sold-listings (ideal for Competitor Research items)
        if item_urls:
            return {
                "itemUrls": [u for u in item_urls if u][:20],
                "ebaySite": "ebay.com",
                "daysToScrape": 90,
                "sort": "endedRecently",
                "includeDescription": False,
                "proxyConfiguration": {"useApifyProxy": True},
            }

        payload: Dict[str, Any] = {
            "ebaySite": "ebay.com",
            "daysToScrape": 90,
            "count": min(max(10, max_results), 100),
            "sort": "endedRecently",
            "includeDescription": False,
            "proxyConfiguration": {"useApifyProxy": True},
        }
        if clean_q:
            payload["keywords"] = [clean_q]
        elif seller_username:
            # Do NOT pass seller username as a product keyword; use pure seller store mode
            payload["seller"] = seller_username.strip()
        else:
            payload["keywords"] = ["home kitchen"]

        if clean_cat:
            payload["categoryId"] = clean_cat.split(",")[0]
        if seller_username and clean_q:
            payload["seller"] = seller_username.strip()
        return payload

    def _normalize_records(self, raw_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for row in raw_items or []:
            if not isinstance(row, dict):
                continue
            link = str(row.get("url") or row.get("link") or row.get("itemUrl") or "")
            legacy_id = extract_legacy_item_id(str(row.get("itemId") or row.get("item_id") or link))
            price_raw = row.get("soldPrice") if row.get("soldPrice") is not None else row.get("totalPrice")
            if price_raw is None:
                price_raw = row.get("sale_price") or row.get("price")
            if isinstance(price_raw, dict):
                price_raw = price_raw.get("value")
            try:
                price_val = round(float(str(price_raw).replace("$", "").replace(",", "").strip()), 2)
            except (TypeError, ValueError):
                price_val = 0.0

            date_raw = (
                row.get("soldAt")
                or row.get("soldDate")
                or row.get("saleDate")
                or row.get("dateSold")
                or row.get("date_sold")
                or row.get("endedAt")
                or row.get("endedDate")
            )
            sold_dt = parse_sold_date(str(date_raw) if date_raw else None)

            qty_raw = row.get("quantitySold") or row.get("qtySold") or row.get("quantity")
            try:
                qty_val = max(1, int(qty_raw)) if qty_raw is not None else 1
            except (TypeError, ValueError):
                qty_val = 1

            seller_raw = row.get("seller") or row.get("sellerUsername") or row.get("seller_name")
            if isinstance(seller_raw, dict):
                seller_name = str(seller_raw.get("username") or seller_raw.get("name") or "").strip()
            else:
                seller_name = str(seller_raw or "").strip()

            out.append(
                {
                    "legacy_item_id": legacy_id,
                    "title": str(row.get("title") or "").strip(),
                    "sale_price": price_val,
                    "quantity_sold": qty_val,
                    "sold_at": sold_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if sold_dt else None,
                    "seller_username": seller_name or None,
                    "link": link,
                }
            )
        return out

    async def _run_actor_sync(
        self,
        actor_id: str,
        actor_input: Dict[str, Any],
        cache_key: str,
        source_name: str,
    ) -> List[Dict[str, Any]]:
        cached = _read_cache(cache_key)
        if isinstance(cached, list):
            _log_apify_call(source_name, f"apify://{actor_id}", 200, 1, cache_hit=True)
            return cached

        url = f"https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items"
        headers = {
            "Authorization": f"Bearer {self.cfg['token']}",
            "Content-Type": "application/json",
        }
        t0 = time.time()
        try:
            async with httpx.AsyncClient(timeout=APIFY_TIMEOUT_SECONDS) as client:
                resp = await client.post(url, headers=headers, json=actor_input)
        except httpx.HTTPError as exc:
            _log_apify_call(source_name, url, None, int((time.time() - t0) * 1000), cache_hit=False, error_message=str(exc)[:200])
            raise ApifySoldError(f"{source_name} network/timeout error: {exc}") from exc
        latency_ms = int((time.time() - t0) * 1000)

        if resp.status_code not in (200, 201):
            _log_apify_call(source_name, url, resp.status_code, latency_ms, cache_hit=False, error_message=resp.text[:200])
            raise ApifySoldError(f"{source_name} HTTP {resp.status_code}: {resp.text[:240]}")

        data = resp.json()
        if not isinstance(data, list):
            data = data.get("items") if isinstance(data, dict) and isinstance(data.get("items"), list) else []

        _log_apify_call(source_name, url, resp.status_code, latency_ms, cache_hit=False)
        try:
            # Cache third-party sold calls for 6 hours (21600s) to conserve user credits
            cache_ttl = max(API_CACHE_TTL_SECONDS, 21600)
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
                    (cache_key, json.dumps(data), source_name, time.time() + cache_ttl, utc_now_iso()),
                )
        except Exception:
            pass
        return data

    async def search_sold_items(
        self,
        query: Optional[str] = None,
        category_id: Optional[str] = None,
        seller_username: Optional[str] = None,
        max_results: int = 80,
        item_urls: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Execute Apify eBay Sold Actor synchronously and return normalized sold items."""
        if not self.is_configured:
            raise ApifySoldError("APIFY_TOKEN is not configured.")

        actor_id = (self.cfg.get("actor_id") or "caffein.dev~ebay-sold-listings").replace("/", "~")
        actor_input = self._build_actor_input(query, category_id, seller_username, max_results, item_urls=item_urls)
        ckey = _make_cache_key("apify_ebay_sold", {"actor": actor_id, "input": actor_input})
        source_name = f"Apify ({actor_id})"
        raw_items = await self._run_actor_sync(actor_id, actor_input, ckey, source_name)
        normalized = self._normalize_records(raw_items)
        return {
            "items": normalized,
            "provider": "apify",
            "source": source_name,
            "total_results": len(normalized),
        }


async def search_third_party_sold_items(
    query: Optional[str] = None,
    category_id: Optional[str] = None,
    seller_username: Optional[str] = None,
    max_results: int = 100,
    for_winning_run: bool = False,
    item_urls: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Unified sold-history fallback helper:
    1. Try Apify (`APIFY_TOKEN`, $5/mo free with no credit card) when configured.
    2. Else try RapidAPI (`RAPIDAPI_KEY`, guarded by monthly hard limit) when configured.
    When a provider raises an error (e.g. HTTP 402 usage limit or quota cap), returns {"items": [], "error": "..."}
    so callers surface the exact API reason instead of silently claiming 0 matches.
    """
    errors: List[str] = []
    apify_svc = ApifySoldService()
    if apify_svc.is_configured:
        try:
            res = await apify_svc.search_sold_items(
                query=query,
                category_id=category_id,
                seller_username=seller_username,
                max_results=max_results,
                item_urls=item_urls,
            )
            if res.get("items"):
                return res
        except ApifySoldError as exc:
            errors.append(str(exc))

    if item_urls:
        return {"items": [], "error": " | ".join(errors)} if errors else None

    rapid_svc = RapidApiSoldService()
    if rapid_svc.is_configured:
        if for_winning_run and not rapid_svc.cfg.get("allow_winning_runs"):
            return {"items": [], "error": " | ".join(errors)} if errors else None
        try:
            res = await rapid_svc.search_sold_items(
                query=query,
                category_id=category_id,
                seller_username=seller_username,
                max_results=max_results,
            )
            if res.get("items"):
                return res
        except RapidApiSoldError as exc:
            errors.append(str(exc))

    return {"items": [], "error": " | ".join(errors)} if errors else None
