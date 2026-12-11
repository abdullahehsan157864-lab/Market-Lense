"""
Market Lens — RapidAPI eBay Completed/Sold Listings Integration
Supports official RapidAPI eBay sold-history APIs to retrieve actual sold transactions
with exact sold dates (`date_sold` / `endedAt`) across 7, 15, 30, 60, and 90 day windows
when Marketplace Insights (`buy.marketplace.insights`) is unavailable.

Supported providers (configured via RAPIDAPI_KEY & RAPIDAPI_EBAY_HOST):
1. ebay-average-selling-price.p.rapidapi.com (`POST /findCompletedItems`)
2. real-time-ebay-data.p.rapidapi.com (`GET /search_more?query=...&show_only=sold_items`)
"""
import hashlib
import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

import httpx

from backend.config import API_CACHE_TTL_SECONDS, EBAY_TIMEOUT_SECONDS, SALES_WINDOWS, get_rapidapi_config
from backend.database import db_session, utc_now_iso

_DATE_FORMATS = (
    "%b %d, %Y",
    "%B %d, %Y",
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%d %b %Y",
    "%b %d %Y",
)


def extract_legacy_item_id(val: Optional[str]) -> str:
    """Extract numeric legacy eBay item ID from v1|<id>|0, https://www.ebay.com/itm/<id>, or plain ID."""
    raw = str(val or "").strip()
    if not raw:
        return ""
    if raw.startswith("v1|"):
        parts = raw.split("|")
        if len(parts) >= 2 and parts[1].isdigit():
            return parts[1]
    m_url = re.search(r"/itm/(?:[^/]+/)?(\d{9,15})", raw)
    if m_url:
        return m_url.group(1)
    m_num = re.search(r"\b(\d{9,15})\b", raw)
    if m_num:
        return m_num.group(1)
    return ""


def parse_sold_date(raw_ts: Optional[str]) -> Optional[datetime]:
    """Parse RapidAPI sold date strings (e.g. 'Dec 01, 2026', 'Sold Jun 11, 2022', or ISO-8601)."""
    if not raw_ts:
        return None
    s = str(raw_ts).strip()
    if not s:
        return None
    # Strip optional leading 'Sold ' label
    s = re.sub(r"^sold\s+", "", s, flags=re.IGNORECASE).strip()

    # Try ISO first
    iso_candidate = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass

    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(s, fmt)
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _normalize_title_tokens(title: str) -> Set[str]:
    return {t for t in re.findall(r"[a-z0-9]{3,}", (title or "").lower())}


def _titles_match(t1: str, t2: str) -> bool:
    s1 = _normalize_title_tokens(t1)
    s2 = _normalize_title_tokens(t2)
    if not s1 or not s2:
        return False
    overlap = len(s1 & s2)
    ratio = overlap / max(1, min(len(s1), len(s2)))
    return overlap >= 3 and ratio >= 0.72


def _make_cache_key(prefix: str, params: Dict[str, Any]) -> str:
    digest = hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:24]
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
            return json.loads(row["payload_json"])
    except Exception:
        return None
    return None


def _write_cache(cache_key: str, payload: Dict[str, Any], source_name: str, ttl_seconds: int = 21600) -> None:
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


def get_rapidapi_monthly_usage() -> int:
    """Return count of non-cached live RapidAPI calls logged in the current UTC month."""
    month_start = datetime.now(timezone.utc).strftime("%Y-%m-01T00:00:00Z")
    try:
        with db_session() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM api_usage_logs
                WHERE api_name LIKE 'RapidAPI%' AND cache_hit = 0 AND created_at >= ?
                """,
                (month_start,),
            ).fetchone()
        return int(row["cnt"] or 0) if row else 0
    except Exception:
        return 0


def _log_rapidapi_call(api_name: str, endpoint: str, http_status: Optional[int], latency_ms: int, cache_hit: bool = False, error_message: Optional[str] = None) -> None:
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


class RapidApiSoldError(Exception):
    """Raised when RapidAPI sold-data call fails."""


class RapidApiQuotaExceededError(RapidApiSoldError):
    """Raised when monthly safety cap (RAPIDAPI_MONTHLY_LIMIT) is reached to avoid overage charges."""


class RapidApiSoldService:
    """Async client for RapidAPI eBay Completed/Sold Listings endpoints."""

    def __init__(self) -> None:
        self.cfg = get_rapidapi_config()

    @property
    def is_configured(self) -> bool:
        return bool(self.cfg.get("api_key"))

    def detect_provider(self) -> str:
        prov = (self.cfg.get("provider") or "auto").strip().lower()
        if prov.startswith("mahmud"):
            return "mahmudul"
        if prov in ("ebay_avg_price", "realtime_ebay"):
            return prov
        host = (self.cfg.get("host") or "").strip().lower()
        if "real-time-ebay" in host or "realtime-ebay" in host:
            return "mahmudul"
        return "ebay_avg_price"

    async def _post_or_get(
        self,
        method: str,
        url: str,
        headers: Dict[str, str],
        json_body: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None,
        cache_key: Optional[str] = None,
        source_name: str = "RapidAPI eBay Sold",
    ) -> Dict[str, Any]:
        if cache_key:
            cached = _read_cache(cache_key)
            if cached is not None:
                _log_rapidapi_call(source_name, url, 200, 1, cache_hit=True)
                return cached

        monthly_limit = int(self.cfg.get("monthly_limit") or 0)
        if monthly_limit > 0:
            used = get_rapidapi_monthly_usage()
            if used >= monthly_limit:
                raise RapidApiQuotaExceededError(
                    f"RapidAPI monthly safety cap reached ({used}/{monthly_limit}); blocking call to prevent overage charges."
                )

        t0 = time.time()
        http_timeout = max(float(EBAY_TIMEOUT_SECONDS or 15.0), 20.0)
        try:
            async with httpx.AsyncClient(timeout=http_timeout) as client:
                if method.upper() == "POST":
                    resp = await client.post(url, headers=headers, json=json_body or {})
                else:
                    resp = await client.get(url, headers=headers, params=params or {})
        except httpx.HTTPError as exc:
            _log_rapidapi_call(source_name, url, None, int((time.time() - t0) * 1000), cache_hit=False, error_message=str(exc)[:200])
            raise RapidApiSoldError(f"{source_name} network/timeout error: {exc}") from exc
        latency_ms = int((time.time() - t0) * 1000)

        if resp.status_code != 200:
            raw_err = (resp.text or "").strip()
            clean_err = (
                "Cloudflare/upstream HTML error page (provider server unavailable)"
                if raw_err.lower().startswith(("<!doctype", "<html"))
                else raw_err[:240]
            )
            _log_rapidapi_call(source_name, url, resp.status_code, latency_ms, cache_hit=False, error_message=clean_err[:200])
            raise RapidApiSoldError(f"{source_name} HTTP {resp.status_code}: {clean_err}")

        _log_rapidapi_call(source_name, url, 200, latency_ms, cache_hit=False)
        data = resp.json()
        if cache_key:
            _write_cache(cache_key, data, source_name)
        return data

    def _normalize_records(self, raw_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for row in raw_items or []:
            if not isinstance(row, dict):
                continue
            link = str(row.get("link") or row.get("url") or row.get("item_url") or "")
            legacy_id = extract_legacy_item_id(str(row.get("item_id") or row.get("itemId") or link))
            price_raw = row.get("sale_price")
            if price_raw is None:
                p_obj = row.get("price")
                if isinstance(p_obj, dict):
                    curr_obj = p_obj.get("current") if isinstance(p_obj.get("current"), dict) else {}
                    price_raw = (
                        p_obj.get("value")
                        if p_obj.get("value") is not None
                        else (curr_obj.get("from") or curr_obj.get("to") or p_obj.get("trendingPrice"))
                    )
                else:
                    price_raw = p_obj
            try:
                price_val = round(float(str(price_raw).replace("$", "").replace(",", "").strip()), 2)
            except (TypeError, ValueError):
                price_val = 0.0

            date_raw = (
                row.get("date_sold")
                or row.get("soldDate")
                or row.get("endedAt")
                or row.get("endDate")
                or row.get("ended_date")
                or row.get("sale_date")
            )
            sold_dt = parse_sold_date(str(date_raw) if date_raw else None)

            seller_raw = row.get("seller")
            if isinstance(seller_raw, dict):
                seller_name = str(seller_raw.get("username") or seller_raw.get("name") or "").strip()
            elif row.get("seller_name") or seller_raw:
                seller_name = str(row.get("seller_name") or seller_raw or "").strip()
            else:
                seller_info = str(row.get("sellerInfo") or "").strip()
                seller_name = seller_info.split()[0] if seller_info else ""

            out.append(
                {
                    "legacy_item_id": legacy_id,
                    "title": str(row.get("title") or "").strip(),
                    "sale_price": price_val,
                    "sold_at": sold_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if sold_dt else None,
                    "seller_username": seller_name or None,
                    "link": link,
                }
            )
        return out

    async def search_sold_items(
        self,
        query: Optional[str] = None,
        category_id: Optional[str] = None,
        seller_username: Optional[str] = None,
        max_results: int = 200,
    ) -> Dict[str, Any]:
        """Query RapidAPI for real eBay completed/sold transactions with dates."""
        if not self.is_configured:
            raise RapidApiSoldError("RAPIDAPI_KEY is not configured.")

        provider = self.detect_provider()
        host = self.cfg["host"]
        headers = {
            "x-rapidapi-key": self.cfg["api_key"],
            "x-rapidapi-host": host,
            "content-type": "application/json",
        }
        clean_q = (query or "").strip()
        if not clean_q and seller_username:
            clean_q = seller_username.strip()
        clean_cat = (category_id or "").strip()
        if clean_cat.lower() in ("", "all"):
            clean_cat = ""

        # Clamp allowed sizes for findCompletedItems (25, 50, 100, 200)
        allowed_max = 200 if max_results >= 150 else (100 if max_results >= 75 else (50 if max_results >= 35 else 25))

        if provider == "mahmudul":
            url = f"https://{host}/search_more"
            search_q = clean_q or (seller_username.strip() if seller_username else "kitchen")
            params_m: Dict[str, Any] = {
                "query": search_q,
                "show_only": "sold_items",
                "tld": "com",
                "page": "1",
            }
            ckey = _make_cache_key("rapidapi_mahmudul_search_more", params_m)
            payload = await self._post_or_get(
                "GET",
                url,
                headers=headers,
                params=params_m,
                cache_key=ckey,
                source_name=f"RapidAPI ({host})",
            )
            body_obj = payload.get("body") if isinstance(payload.get("body"), dict) else {}
            raw_list = (
                body_obj.get("products")
                or body_obj.get("items")
                or (payload.get("data") or {}).get("items")
                or payload.get("results")
                or payload.get("items")
                or payload.get("products")
                or []
            )
        elif provider == "realtime_ebay":
            url = f"https://{host}/search"
            params: Dict[str, Any] = {
                "q": clean_q or "kitchen",
                "show_only": "sold_items",
            }
            if clean_cat:
                params["category_id"] = clean_cat.split(",")[0]
            if seller_username:
                params["seller"] = seller_username.strip()
            if self.cfg.get("cookie"):
                params["cookie"] = self.cfg["cookie"]
            ckey = _make_cache_key("rapidapi_rt_sold", params)
            try:
                payload = await self._post_or_get(
                    "GET",
                    url,
                    headers=headers,
                    params=params,
                    cache_key=ckey,
                    source_name=f"RapidAPI ({host})",
                )
                raw_list = (payload.get("data") or {}).get("items") or payload.get("items") or payload.get("products") or []
            except RapidApiSoldError:
                raw_list = []

            # Auto-fallback to mahmudulhasandev /search_more endpoint if /search returned empty/404
            if not raw_list:
                fallback_url = f"https://{host}/search_more"
                params_m2: Dict[str, Any] = {
                    "query": clean_q or (seller_username.strip() if seller_username else "kitchen"),
                    "show_only": "sold_items",
                    "tld": "com",
                    "page": "1",
                }
                ckey2 = _make_cache_key("rapidapi_mahmudul_search_more", params_m2)
                payload2 = await self._post_or_get(
                    "GET",
                    fallback_url,
                    headers=headers,
                    params=params_m2,
                    cache_key=ckey2,
                    source_name=f"RapidAPI ({host})",
                )
                body_obj2 = payload2.get("body") if isinstance(payload2.get("body"), dict) else {}
                raw_list = (
                    body_obj2.get("products")
                    or body_obj2.get("items")
                    or (payload2.get("data") or {}).get("items")
                    or payload2.get("results")
                    or payload2.get("items")
                    or payload2.get("products")
                    or []
                )
        else:
            url = f"https://{host}/findCompletedItems"
            body: Dict[str, Any] = {
                "keywords": clean_q or "home kitchen",
                "max_search_results": allowed_max,
                "remove_outliers": False,
            }
            if clean_cat:
                body["category_id"] = clean_cat.split(",")[0]
            ckey = _make_cache_key("rapidapi_avg_sold", body)
            payload = await self._post_or_get(
                "POST",
                url,
                headers=headers,
                json_body=body,
                cache_key=ckey,
                source_name=f"RapidAPI ({host})",
            )
            raw_list = payload.get("products") or payload.get("items") or []

        normalized = self._normalize_records(raw_list)
        return {
            "items": normalized,
            "provider": provider,
            "source": f"RapidAPI eBay Sold ({host})",
            "total_results": len(normalized),
        }


def aggregate_sold_records_to_windows(
    sold_records: List[Dict[str, Any]],
    active_listings: List[Dict[str, Any]],
    seller_username: Optional[str] = None,
    windows: Tuple[int, ...] = SALES_WINDOWS,
    now_dt: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Bucket real RapidAPI sold records across 7 / 15 / 30 / 60 / 90 day windows,
    matching active listings by legacy eBay item ID (or exact seller/title match).
    """
    ref = now_dt or datetime.now(timezone.utc)
    clean_seller = (seller_username or "").strip().lower()

    # Build lookup maps from active listings
    eid_by_legacy: Dict[str, str] = {}
    title_by_eid: Dict[str, str] = {}
    price_by_eid: Dict[str, float] = {}
    for item in active_listings:
        eid = str(item.get("ebay_item_id") or "").strip()
        if not eid:
            continue
        leg = extract_legacy_item_id(eid) or extract_legacy_item_id(item.get("item_web_url"))
        if leg:
            eid_by_legacy[leg] = eid
        title_by_eid[eid] = str(item.get("title") or "")
        price_by_eid[eid] = float(item.get("price_usd") or 0.0)

    by_item_window: Dict[str, Dict[str, int]] = {
        eid: {str(w): 0 for w in windows} for eid in title_by_eid
    }
    by_item_last_sold: Dict[str, str] = {}
    window_totals: Dict[str, Dict[str, Any]] = {
        str(w): {"sold_items": 0, "sold_listings_set": set(), "revenue_usd": 0.0}
        for w in windows
    }

    for rec in sold_records:
        sold_dt = parse_sold_date(rec.get("sold_at"))
        if sold_dt is None:
            continue
        age_days = (ref - sold_dt).total_seconds() / 86400.0
        if age_days < -1:
            continue

        rec_seller = str(rec.get("seller_username") or "").strip().lower()
        leg_id = str(rec.get("legacy_item_id") or "").strip()
        matched_eid = eid_by_legacy.get(leg_id) if leg_id else None

        if matched_eid is None and rec.get("title"):
            # Fallback title match only when title tokens match strongly (and seller matches if specified)
            if not clean_seller or not rec_seller or rec_seller == clean_seller:
                for eid, t in title_by_eid.items():
                    if _titles_match(rec["title"], t):
                        matched_eid = eid
                        break

        # For competitor store scans, only count records verified against the target store's listings/seller
        if clean_seller:
            seller_matches = bool(rec_seller and rec_seller == clean_seller)
            if not matched_eid and not seller_matches:
                continue

        sale_price = float(rec.get("sale_price") or (price_by_eid.get(matched_eid or "", 0.0)))
        qty_sold = max(1, int(rec.get("quantity_sold") or 1))
        sold_iso = sold_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

        if matched_eid:
            prev_ts = by_item_last_sold.get(matched_eid)
            if not prev_ts or sold_iso > prev_ts:
                by_item_last_sold[matched_eid] = sold_iso

        for w in windows:
            if age_days <= w:
                wt = window_totals[str(w)]
                wt["sold_items"] += qty_sold
                wt["revenue_usd"] += sale_price * qty_sold
                if matched_eid:
                    by_item_window[matched_eid][str(w)] += qty_sold
                    wt["sold_listings_set"].add(matched_eid)

    matched_only_windows = {
        eid: win_map
        for eid, win_map in by_item_window.items()
        if any(int(v) > 0 for v in win_map.values())
    }

    final_totals: Dict[str, Dict[str, Any]] = {}
    for w in windows:
        wt = window_totals[str(w)]
        final_totals[str(w)] = {
            "sold_items": int(wt["sold_items"]),
            "sold_listings": len(wt["sold_listings_set"]),
            "revenue_usd": round(float(wt["revenue_usd"]), 2),
        }

    return {
        "by_item_window": matched_only_windows,
        "by_item_last_sold": by_item_last_sold,
        "window_totals": final_totals,
    }
