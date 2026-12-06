"""
Market Lens — Private Label Detection & Exclusion Filter
Identifies single-seller / brand-owner exclusive listings so resellers/arbitrage
users can exclude private-label products cleanly.
"""
import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

GENERIC_BRAND_VALUES: Set[str] = {
    "",
    "unbranded",
    "generic",
    "does not apply",
    "n/a",
    "na",
    "none",
    "no brand",
    "unknown",
    "universal",
    "oem",
    "aftermarket",
    "unbranded/generic",
    "not applicable",
}

SELLER_NOISE_SUFFIXES = (
    "officialstore",
    "official",
    "direct",
    "store",
    "shop",
    "outlet",
    "usa",
    "inc",
    "llc",
    "ltd",
    "co",
    "supply",
    "goods",
    "deals",
    "mart",
    "warehouse",
)

PRIVATE_LABEL_PHRASES = (
    "official store",
    "private label",
    "manufacturer direct",
    "brand direct",
    "factory direct",
    "our brand",
    "exclusive patent",
)


def _norm_token(value: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def _strip_seller_noise(norm_seller: str) -> str:
    s = norm_seller
    for suffix in SELLER_NOISE_SUFFIXES:
        if s.endswith(suffix) and len(s) > len(suffix) + 2:
            s = s[: -len(suffix)]
    return s


def extract_item_brand(item: Dict[str, Any]) -> str:
    """Extract brand string from normalized item fields or Browse/getItem aspects."""
    direct = (item.get("brand") or "").strip()
    if direct:
        return direct

    for key in ("localizedAspects", "aspects"):
        aspects = item.get(key)
        if isinstance(aspects, list):
            for asp in aspects:
                if isinstance(asp, dict) and str(asp.get("name", "")).strip().lower() == "brand":
                    val = asp.get("value")
                    if isinstance(val, list) and val:
                        return str(val[0]).strip()
                    if val:
                        return str(val).strip()
        elif isinstance(aspects, dict):
            for k, v in aspects.items():
                if str(k).strip().lower() == "brand":
                    if isinstance(v, list) and v:
                        return str(v[0]).strip()
                    if v:
                        return str(v).strip()

    return ""


def build_batch_brand_seller_map(items: List[Dict[str, Any]]) -> Dict[str, Tuple[int, Set[str]]]:
    """
    Aggregate (listing_count, {distinct_sellers}) per normalized non-generic brand across a candidate batch.
    Multi-seller brands are wholesale/arbitrage friendly; single-seller multi-listing brands suggest private label.
    """
    counts: Dict[str, int] = defaultdict(int)
    sellers_by_brand: Dict[str, Set[str]] = defaultdict(set)
    for item in items:
        brand = extract_item_brand(item)
        norm_b = _norm_token(brand)
        if not norm_b or brand.strip().lower() in GENERIC_BRAND_VALUES:
            continue
        counts[norm_b] += 1
        seller = _norm_token(item.get("seller_username"))
        if seller:
            sellers_by_brand[norm_b].add(seller)
    return {b: (counts[b], sellers_by_brand[b]) for b in counts}


def analyze_private_label(
    item: Dict[str, Any],
    batch_brand_sellers: Optional[Dict[str, Tuple[int, Set[str]]]] = None,
) -> Dict[str, Any]:
    """
    Evaluate whether an item is likely a Private Label / brand-owner exclusive listing.
    Returns:
        is_private_label (bool), reason (str), brand (str), brand_type (str)
    """
    brand = extract_item_brand(item)
    brand_lower = brand.strip().lower()
    norm_brand = _norm_token(brand)
    seller_raw = (item.get("seller_username") or "").strip()
    norm_seller = _norm_token(seller_raw)
    seller_core = _strip_seller_noise(norm_seller)
    title_lower = (item.get("title") or "").lower()

    if item.get("is_private_label") is True:
        return {
            "is_private_label": True,
            "reason": item.get("private_label_reason") or "Marked as private label",
            "brand": brand or "Private Brand",
            "brand_type": "Private Label",
        }

    is_generic = not norm_brand or brand_lower in GENERIC_BRAND_VALUES

    # Signal 1: Brand matches seller store username (classic eBay private label store)
    if not is_generic and norm_seller and len(norm_brand) >= 3:
        if (
            norm_brand == norm_seller
            or norm_brand == seller_core
            or (len(norm_brand) >= 4 and (norm_brand in norm_seller or (seller_core and seller_core in norm_brand)))
        ):
            return {
                "is_private_label": True,
                "reason": f"Brand '{brand}' matches seller store '{seller_raw}'",
                "brand": brand,
                "brand_type": "Private Label",
            }

    # Signal 2: Explicit private-label / official brand-store language with a named brand
    for phrase in PRIVATE_LABEL_PHRASES:
        if phrase in title_lower or phrase.replace(" ", "") in norm_seller:
            return {
                "is_private_label": True,
                "reason": f"Exclusive brand indicator ('{phrase}') detected",
                "brand": brand or "Exclusive Brand",
                "brand_type": "Private Label",
            }

    # Signal 3: Registered trademark (® / ™) + single-seller exclusivity or seller-owned brand cue
    has_trademark_symbol = ("®" in (item.get("title") or "")) or ("™" in (item.get("title") or ""))
    if batch_brand_sellers and not is_generic and norm_brand in batch_brand_sellers:
        cnt, distinct_sellers = batch_brand_sellers[norm_brand]
        if cnt >= 2 and len(distinct_sellers) == 1:
            return {
                "is_private_label": True,
                "reason": f"Single-seller exclusive brand '{brand}' ({cnt} listings from 1 store)",
                "brand": brand,
                "brand_type": "Private Label",
            }
        if len(distinct_sellers) >= 2:
            return {
                "is_private_label": False,
                "reason": f"Sold by {len(distinct_sellers)} distinct sellers",
                "brand": brand,
                "brand_type": "Multi-Seller Brand",
            }

    if has_trademark_symbol and not is_generic and norm_seller and norm_brand[:4] in norm_seller:
        return {
            "is_private_label": True,
            "reason": f"Trademarked brand '{brand}' tied to seller '{seller_raw}'",
            "brand": brand,
            "brand_type": "Private Label",
        }

    if is_generic:
        return {
            "is_private_label": False,
            "reason": "Generic / Unbranded item",
            "brand": brand or "Unbranded",
            "brand_type": "Generic / Unbranded",
        }

    return {
        "is_private_label": False,
        "reason": "No single-seller private-label conflict detected",
        "brand": brand,
        "brand_type": "Branded (Non-Exclusive)",
    }


def annotate_and_filter_private_label(
    items: List[Dict[str, Any]],
    exclude_private_label: bool = True,
) -> Tuple[List[Dict[str, Any]], int]:
    """Annotate every item with brand / private-label metadata and optionally filter PL items out."""
    batch_map = build_batch_brand_seller_map(items)
    output: List[Dict[str, Any]] = []
    excluded_count = 0

    for item in items:
        pl = analyze_private_label(item, batch_brand_sellers=batch_map)
        enriched_item = dict(item)
        enriched_item["brand"] = pl["brand"]
        enriched_item["brand_type"] = pl["brand_type"]
        enriched_item["is_private_label"] = pl["is_private_label"]
        enriched_item["private_label_reason"] = pl["reason"]

        if exclude_private_label and pl["is_private_label"]:
            excluded_count += 1
            continue
        output.append(enriched_item)

    return output, excluded_count
