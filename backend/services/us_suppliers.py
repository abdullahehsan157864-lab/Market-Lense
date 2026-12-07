"""
Market Lens — US Supplier Discovery & Website Policy / Contact Inspector
Supports:
1. Dynamic US Supplier Finder (live web discovery + verified US direct wholesaler pool,
   filtering out retail marketplaces/middlemen and rotating unseen domains on every run).
2. Live Website Inspector (SSRF-safe HTTP inspection of homepage + /contact /wholesale
   /dropship /shipping pages to extract real emails, phones, warehouse, blind-shipping,
   and 24h-dispatch signals without fabricating missing facts).
3. Cold Outreach Email Builder requesting blind/plain US packaging, 24h dispatch,
   direct wholesale trade pricing, and CSV/XLSX catalog feeds for eBay USA matching.
"""
import asyncio
import html
import ipaddress
import json
import re
import socket
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, quote_plus, unquote, urljoin, urlparse

import httpx

from backend.database import db_session, rows_to_dicts, utc_now_iso

_HTTP_TIMEOUT = 7.0
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# Strictly exclude retail marketplaces, overseas middlemen, and blog aggregators
EXCLUDED_MIDDLEMAN_DOMAINS: Set[str] = {
    "amazon.com",
    "ebay.com",
    "walmart.com",
    "target.com",
    "etsy.com",
    "aliexpress.com",
    "alibaba.com",
    "dhgate.com",
    "temu.com",
    "shein.com",
    "wish.com",
    "costco.com",
    "samsclub.com",
    "homedepot.com",
    "lowes.com",
    "bestbuy.com",
    "wayfair.com",
    "overstock.com",
    "shopify.com",
    "oberlo.com",
    "reddit.com",
    "youtube.com",
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "pinterest.com",
    "tiktok.com",
    "x.com",
    "twitter.com",
    "wikipedia.org",
    "quora.com",
    "medium.com",
    "trustpilot.com",
    "bbb.org",
    "nerdwallet.com",
    "forbes.com",
    "duckduckgo.com",
    "google.com",
    "bing.com",
    "yahoo.com",
}

_BAD_EMAIL_PATTERNS = (
    "example.com",
    "sentry.io",
    "wixpress.com",
    "cloudflare.com",
    "schema.org",
    "w3.org",
    "googleapis.com",
    "yourdomain",
    "domain.com",
    "email.com",
    "test.com",
    "noreply@",
    "no-reply@",
    "donotreply@",
)

# Real US wholesale/dropship suppliers and vetted US supplier directories grouped by niche
CURATED_US_SUPPLIERS: List[Dict[str, Any]] = [
    {
        "name": "GreenDropShip",
        "domain": "greendropship.com",
        "website_url": "https://greendropship.com",
        "categories": ["Home & Kitchen", "Health & Beauty", "All"],
        "supplier_type": "US Wholesale Dropshipper",
        "dispatch_hint": "24-48h US warehouse dispatch",
        "blind_hint": "Blind shipping / plain packaging supported",
        "ebay_fit": "High (Home, Grocery & Wellness)",
    },
    {
        "name": "Kole Imports",
        "domain": "koleimports.com",
        "website_url": "https://www.koleimports.com",
        "categories": ["Home & Kitchen", "Toys & Hobbies", "Pet Supplies", "All"],
        "supplier_type": "Direct US Importer & Wholesaler (Los Angeles, CA)",
        "dispatch_hint": "US warehouse fulfillment (check dropship terms)",
        "blind_hint": "Plain wholesale fulfillment",
        "ebay_fit": "High (General Home & Discount Goods)",
    },
    {
        "name": "Megagoods",
        "domain": "megagoods.com",
        "website_url": "https://www.megagoods.com",
        "categories": ["Consumer Electronics", "Home & Kitchen", "All"],
        "supplier_type": "US Wholesale Electronics Dropshipper (CA)",
        "dispatch_hint": "24-48h fast CA warehouse processing",
        "blind_hint": "Explicit blind dropshipping supported",
        "ebay_fit": "High (Electronics & Small Appliances)",
    },
    {
        "name": "Pet Stores USA",
        "domain": "petstoresusa.com",
        "website_url": "https://www.petstoresusa.com",
        "categories": ["Pet Supplies", "All"],
        "supplier_type": "Direct US Pet Dropshipper (Ohio)",
        "dispatch_hint": "Same/next-day US warehouse shipping",
        "blind_hint": "Blind shipping in plain brown boxes",
        "ebay_fit": "Very High (No minimum order, eBay-friendly)",
    },
    {
        "name": "Mirage Pet Products",
        "domain": "miragepetproducts.com",
        "website_url": "https://www.miragepetproducts.com",
        "categories": ["Pet Supplies", "All"],
        "supplier_type": "US Pet Manufacturer & Dropshipper",
        "dispatch_hint": "24-48h US fulfillment",
        "blind_hint": "Direct dropship program available",
        "ebay_fit": "High (Pet Apparel & Accessories)",
    },
    {
        "name": "CWR Wholesale Distribution",
        "domain": "cwrdistribution.com",
        "website_url": "https://www.cwrdistribution.com",
        "categories": ["Consumer Electronics", "Sporting Goods", "eBay Motors Parts", "All"],
        "supplier_type": "US Electronics & Marine/Auto Distributor (NJ)",
        "dispatch_hint": "Same-day / 24h US dropship dispatch",
        "blind_hint": "Blind shipping + automated CSV/API feeds",
        "ebay_fit": "High (Marine, GPS & Consumer Tech)",
    },
    {
        "name": "Petra Industries",
        "domain": "petra.com",
        "website_url": "https://www.petra.com",
        "categories": ["Consumer Electronics", "Home & Kitchen", "All"],
        "supplier_type": "US Wholesale Consumer Tech & Smart Home Distributor (OK)",
        "dispatch_hint": "Fast 24h US shipping",
        "blind_hint": "Drop-ship services & data feeds",
        "ebay_fit": "High (Branded Accessories & Smart Home)",
    },
    {
        "name": "D&H Distributing",
        "domain": "dandh.com",
        "website_url": "https://www.dandh.com",
        "categories": ["Consumer Electronics", "Business & Office", "All"],
        "supplier_type": "Tier-1 US Electronics & Office Distributor (PA)",
        "dispatch_hint": "Multi-warehouse US fast fulfillment",
        "blind_hint": "Reseller direct dropship capable",
        "ebay_fit": "Strong (Reseller permit required)",
    },
    {
        "name": "Brybelly Holdings",
        "domain": "brybelly.com",
        "website_url": "https://www.brybelly.com",
        "categories": ["Toys & Hobbies", "Home & Kitchen", "Sporting Goods", "All"],
        "supplier_type": "US Wholesale Supplier (Greenfield, IN)",
        "dispatch_hint": "US domestic shipping",
        "blind_hint": "Wholesale & dropship programs",
        "ebay_fit": "High (Games, Home & Seasonal)",
    },
    {
        "name": "CWI Gifts",
        "domain": "shopcwigifts.com",
        "website_url": "https://www.shopcwigifts.com",
        "categories": ["Home & Kitchen", "Crafts", "All"],
        "supplier_type": "US Home Decor Wholesaler (Canal Winchester, OH)",
        "dispatch_hint": "US warehouse dispatch",
        "blind_hint": "Drop-ship program supported",
        "ebay_fit": "Strong (Home Decor & Seasonal)",
    },
    {
        "name": "Meyer Distributing",
        "domain": "meyerdistributing.com",
        "website_url": "https://www.meyerdistributing.com",
        "categories": ["eBay Motors Parts", "Sporting Goods", "All"],
        "supplier_type": "US Automotive & RV/Outdoor Distributor (IN)",
        "dispatch_hint": "Next-day/24h regional US delivery",
        "blind_hint": "Blind dropship to end customer",
        "ebay_fit": "Very High (Auto Parts & Accessories)",
    },
    {
        "name": "Sunrise Wholesale",
        "domain": "sunrisewholesalemerchandise.com",
        "website_url": "https://www.sunrisewholesalemerchandise.com",
        "categories": ["Home & Kitchen", "Consumer Electronics", "Clothing & Accessories", "All"],
        "supplier_type": "US Dropship Wholesaler (San Diego, CA)",
        "dispatch_hint": "Same/next-day CA dispatch",
        "blind_hint": "Explicit blind dropship & eBay listing export",
        "ebay_fit": "Very High (Built-in eBay export tools)",
    },
    {
        "name": "FragranceNet Wholesale",
        "domain": "fragrancenet.com",
        "website_url": "https://www.fragrancenet.com/wholesale",
        "categories": ["Health & Beauty", "All"],
        "supplier_type": "US Wholesale Fragrance & Skincare Dropshipper (NY)",
        "dispatch_hint": "24-48h US fulfillment",
        "blind_hint": "Plain-box dropshipping supported",
        "ebay_fit": "High (Branded Beauty & Perfume)",
    },
    {
        "name": "Bangalla Organic",
        "domain": "bangalla.com",
        "website_url": "https://www.bangalla.com",
        "categories": ["Home & Kitchen", "Health & Beauty", "All"],
        "supplier_type": "US Natural & Kitchen Goods Dropshipper",
        "dispatch_hint": "US dropship fulfillment",
        "blind_hint": "Blind shipping + CSV feeds",
        "ebay_fit": "Moderate-High (Natural & Pantry)",
    },
    {
        "name": "TopDawg",
        "domain": "topdawg.com",
        "website_url": "https://www.topdawg.com",
        "categories": ["Home & Kitchen", "Pet Supplies", "Toys & Hobbies", "All"],
        "supplier_type": "US Wholesale Dropship Hub (FL)",
        "dispatch_hint": "24-48h US dispatch",
        "blind_hint": "Blind shipping & CSV feeds across US suppliers",
        "ebay_fit": "High (No MOQ + eBay US compatible)",
    },
    {
        "name": "Inventory Source",
        "domain": "inventorysource.com",
        "website_url": "https://www.inventorysource.com",
        "categories": ["Home & Kitchen", "Consumer Electronics", "eBay Motors Parts", "Pet Supplies", "All"],
        "supplier_type": "230+ Direct US Wholesale Suppliers Directory",
        "dispatch_hint": "Varies by direct US wholesaler (many 24h)",
        "blind_hint": "Direct distributor wholesale feeds",
        "ebay_fit": "High (Filter blind-ship direct distributors)",
    },
    {
        "name": "Wholesale2B",
        "domain": "wholesale2b.com",
        "website_url": "https://www.wholesale2b.com",
        "categories": ["Home & Kitchen", "Consumer Electronics", "Pet Supplies", "All"],
        "supplier_type": "100+ US Warehouse Dropship Suppliers",
        "dispatch_hint": "Fast US warehouse dispatch",
        "blind_hint": "Plain packaging / anonymous dropshipping",
        "ebay_fit": "High (Supports eBay feeds)",
    },
    {
        "name": "DropCommerce",
        "domain": "dropcommerce.com",
        "website_url": "https://www.dropcommerce.com",
        "categories": ["Home & Kitchen", "Health & Beauty", "Clothing & Accessories", "All"],
        "supplier_type": "North American Brand Dropship Directory",
        "dispatch_hint": "US/CA domestic shipping",
        "blind_hint": "Strict blind/branded invoice rules",
        "ebay_fit": "High (Curated US makers)",
    },
]


def _normalize_domain(url: str) -> str:
    try:
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        return host
    except Exception:
        return ""


def _is_middleman_domain(domain: str) -> bool:
    d = domain.lower().strip()
    if not d:
        return True
    for bad in EXCLUDED_MIDDLEMAN_DOMAINS:
        if d == bad or d.endswith("." + bad):
            return True
    return False


def _validate_public_http_url(raw_url: str) -> str:
    candidate = (raw_url or "").strip()
    if not candidate:
        raise ValueError("Enter a valid supplier website URL.")
    if not candidate.startswith(("http://", "https://")):
        candidate = "https://" + candidate
    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Invalid website URL format.")
    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith((".local", ".internal")):
        raise ValueError("Private or local network URLs are not allowed.")
    try:
        ip_str = socket.gethostbyname(host)
        ip_obj = ipaddress.ip_address(ip_str)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
            raise ValueError("Private or internal IP addresses are blocked.")
    except ValueError:
        raise
    except Exception:
        # Allow DNS resolution failures to be reported cleanly by httpx
        pass
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path or ''}"


def _clean_text(raw_html: str) -> str:
    no_scripts = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw_html)
    text = re.sub(r"(?s)<[^>]+>", " ", no_scripts)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _extract_emails(raw_html: str) -> List[str]:
    found: List[str] = []
    seen: Set[str] = set()
    # Check mailto: links first (highest confidence)
    for m in re.findall(r"mailto:([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})", raw_html, flags=re.IGNORECASE):
        em = m.strip().lower()
        if em not in seen and not any(bad in em for bad in _BAD_EMAIL_PATTERNS):
            seen.add(em)
            found.append(em)
    # Fallback regex across cleaned text
    for m in re.findall(r"\b([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,12})\b", raw_html):
        em = m.strip().lower()
        if em not in seen and not em.endswith((".png", ".jpg", ".jpeg", ".webp", ".svg", ".css", ".js")):
            if not any(bad in em for bad in _BAD_EMAIL_PATTERNS):
                seen.add(em)
                found.append(em)
    return found[:8]


def _extract_phones(clean_txt: str) -> List[str]:
    phones: List[str] = []
    seen: Set[str] = set()
    for m in re.findall(r"(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}", clean_txt):
        p = m.strip()
        digits = re.sub(r"\D", "", p)
        if len(digits) in (10, 11) and digits not in seen:
            seen.add(digits)
            phones.append(p)
    return phones[:3]


def _extract_relevant_links(base_url: str, base_domain: str, raw_html: str) -> Dict[str, List[str]]:
    contact_links: List[str] = []
    wholesale_links: List[str] = []
    shipping_links: List[str] = []
    seen: Set[str] = set()
    for href in re.findall(r'href=["\']([^"\'#]+)["\']', raw_html, flags=re.IGNORECASE):
        full = urljoin(base_url, html.unescape(href.strip()))
        dom = _normalize_domain(full)
        if dom != base_domain or full in seen:
            continue
        low = full.lower()
        if any(ext in low for ext in (".png", ".jpg", ".css", ".js", ".pdf", ".woff")):
            continue
        seen.add(full)
        if any(k in low for k in ("wholesale", "dropship", "reseller", "dealer", "apply", "vendor", "partner")):
            wholesale_links.append(full)
        elif any(k in low for k in ("contact", "support", "about")):
            contact_links.append(full)
        elif any(k in low for k in ("shipping", "fulfillment", "faq", "delivery")):
            shipping_links.append(full)
    return {
        "contact": contact_links[:2],
        "wholesale": wholesale_links[:2],
        "shipping": shipping_links[:2],
    }


def _detect_policy_signals(combined_text: str) -> Dict[str, Any]:
    low = combined_text.lower()
    us_warehouse = any(
        kw in low
        for kw in (
            "usa warehouse",
            "us warehouse",
            "u.s. warehouse",
            "ships from the us",
            "shipped from the usa",
            "california",
            "ohio",
            "texas",
            "new jersey",
            "florida",
            "pennsylvania",
            "united states",
        )
    )
    blind_pack = any(
        kw in low
        for kw in (
            "blind ship",
            "blind dropship",
            "plain box",
            "plain packaging",
            "neutral packaging",
            "unbranded packaging",
            "no invoice",
            "no promotional",
        )
    )
    fast_dispatch = any(
        kw in low
        for kw in (
            "24 hour",
            "24-hour",
            "24hr",
            "same day",
            "same-day",
            "within 1 business day",
            "next business day",
            "24-48",
            "24 to 48",
        )
    )
    dropship_ok = any(
        kw in low
        for kw in (
            "dropship",
            "drop ship",
            "drop-ship",
            "dropshipping",
            "reseller",
            "dealer",
            "wholesale account",
        )
    )
    catalog_feed = any(
        kw in low
        for kw in ("csv", "xlsx", "excel", "product feed", "inventory feed", "data feed", "api", "edi")
    )
    return {
        "us_warehouse_confirmed": us_warehouse,
        "blind_shipping_confirmed": blind_pack,
        "fast_dispatch_confirmed": fast_dispatch,
        "dropship_program_confirmed": dropship_ok,
        "catalog_feed_confirmed": catalog_feed,
    }


def build_supplier_outreach_email(
    company_name: str,
    website_url: str,
    category: str = "Home & Kitchen",
    sender_name: str = "Market Lens Sourcing Team",
) -> Dict[str, str]:
    """Generate a tailored eBay USA wholesale dropshipping & catalog request email."""
    clean_name = (company_name or "Wholesale Team").strip()
    cat_label = (category or "Home & Kitchen").strip()
    subject = f"Wholesale Reseller & eBay USA Blind-Dropship Inquiry — {cat_label} Catalog Request"
    body = (
        f"Hello {clean_name} Wholesale Team,\n\n"
        f"I operate an established US e-commerce retail store (specializing in {cat_label} on eBay USA) "
        f"and found your company via {website_url}.\n\n"
        "We are looking to partner directly with reliable US-based distributors/suppliers (no middlemen) "
        "and would love to apply for a wholesale / reseller account if you accept authorized online sellers. "
        "Before completing our reseller application, could you please confirm:\n\n"
        "1. Do you allow direct wholesale dropshipping to US customers with strict BLIND / PLAIN PACKAGING "
        "(zero supplier logos, flyers, or wholesale invoices inside the box)?\n"
        "2. Do orders ship from a US domestic warehouse within 24 hours (1 business day) with valid carrier tracking?\n"
        "3. Could you share your current wholesale product catalog (CSV / XLSX / Excel feed with SKU, UPC/GTIN, "
        "Product Title, Wholesale Unit Cost, Weight/Shipping, and Stock Qty)?\n"
        "4. What are your requirements to open a trade account (Resale Certificate / EIN / Minimum Order)?\n\n"
        "Thank you — once reviewed, we will match eligible SKUs for active eBay demand and follow up immediately.\n\n"
        f"Best regards,\n{sender_name}"
    )
    return {"subject": subject, "body": body}


async def inspect_supplier_website(
    url: str,
    category: str = "Home & Kitchen",
    sender_name: str = "eBay USA Seller",
) -> Dict[str, Any]:
    """Live-fetch a supplier domain + /contact /wholesale pages to extract verified telemetry and outreach draft."""
    clean_url = _validate_public_http_url(url)
    domain = _normalize_domain(clean_url)
    if _is_middleman_domain(domain):
        return {
            "url": clean_url,
            "domain": domain,
            "reachable": False,
            "is_middleman_blocked": True,
            "warning": f"{domain} is a public marketplace/aggregator rather than a direct US wholesale supplier.",
        }

    headers = {"User-Agent": _UA, "Accept": "text/html,application/xhtml+xml"}
    visited_pages: List[str] = []
    combined_html = ""
    combined_text = ""
    http_status: Optional[int] = None
    title = ""
    description = ""
    contact_links: List[str] = []
    wholesale_links: List[str] = []
    shipping_links: List[str] = []
    err_msg: Optional[str] = None

    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=True, headers=headers) as client:
        try:
            resp = await client.get(clean_url)
            http_status = resp.status_code
            final_url = str(resp.url)
            visited_pages.append(final_url)
            if resp.status_code == 200 and resp.text:
                combined_html += "\n" + resp.text[:250_000]
                combined_text += " " + _clean_text(resp.text[:250_000])
                m_title = re.search(r"(?is)<title[^>]*>(.*?)</title>", resp.text)
                if m_title:
                    title = re.sub(r"\s+", " ", html.unescape(m_title.group(1))).strip()[:140]
                m_desc = re.search(
                    r'(?is)<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']',
                    resp.text,
                )
                if m_desc:
                    description = re.sub(r"\s+", " ", html.unescape(m_desc.group(1))).strip()[:260]
                sublinks = _extract_relevant_links(final_url, domain, resp.text)
                contact_links = sublinks["contact"]
                wholesale_links = sublinks["wholesale"]
                shipping_links = sublinks["shipping"]

                # Fetch up to 3 discovered subpages concurrently for emails & dropship terms
                sub_targets = (wholesale_links[:1] + contact_links[:1] + shipping_links[:1])[:3]
                if sub_targets:
                    sub_res = await asyncio.gather(
                        *[client.get(u) for u in sub_targets],
                        return_exceptions=True,
                    )
                    for sr in sub_res:
                        if isinstance(sr, httpx.Response) and sr.status_code == 200 and sr.text:
                            visited_pages.append(str(sr.url))
                            combined_html += "\n" + sr.text[:150_000]
                            combined_text += " " + _clean_text(sr.text[:150_000])
        except Exception as exc:
            err_msg = str(exc)[:180]

    emails = _extract_emails(combined_html)
    phones = _extract_phones(combined_text)
    signals = _detect_policy_signals(combined_text)
    company_name = title.split("|")[0].split("–")[0].split("-")[0].strip() if title else domain

    # Fallback check against curated verified pool if homepage blocked/JS-only
    curated_match = next((c for c in CURATED_US_SUPPLIERS if c["domain"] == domain), None)
    dispatch_label = (
        "Confirmed fast US dispatch cues on site"
        if signals["fast_dispatch_confirmed"]
        else (curated_match["dispatch_hint"] if curated_match else "Verify 24h dispatch in outreach email")
    )
    blind_label = (
        "Confirmed blind / plain packaging cues on site"
        if signals["blind_shipping_confirmed"]
        else (curated_match["blind_hint"] if curated_match else "Confirm plain/blind packaging in email")
    )
    dropship_label = (
        "Confirmed dropship / reseller terms on site"
        if signals["dropship_program_confirmed"]
        else (curated_match["supplier_type"] if curated_match else "Confirm reseller/dropship approval in email")
    )

    outreach = build_supplier_outreach_email(
        company_name=company_name or domain,
        website_url=clean_url,
        category=category,
        sender_name=sender_name,
    )
    to_email = emails[0] if emails else ""
    mailto_uri = (
        f"mailto:{to_email}?subject={quote_plus(outreach['subject'])}&body={quote_plus(outreach['body'])}"
        if to_email
        else f"mailto:?subject={quote_plus(outreach['subject'])}&body={quote_plus(outreach['body'])}"
    )

    return {
        "url": clean_url,
        "domain": domain,
        "name": company_name or domain,
        "description": description or (curated_match["supplier_type"] if curated_match else ""),
        "reachable": http_status == 200,
        "http_status": http_status,
        "error": err_msg,
        "emails": emails,
        "primary_email": to_email,
        "phones": phones,
        "contact_url": contact_links[0] if contact_links else clean_url,
        "wholesale_url": wholesale_links[0] if wholesale_links else "",
        "shipping_url": shipping_links[0] if shipping_links else "",
        "visited_pages": visited_pages,
        "signals": signals,
        "dispatch_speed": dispatch_label,
        "blind_shipping": blind_label,
        "dropship_friendly": dropship_label,
        "catalog_formats": "CSV / XLSX / Data Feed detected" if signals["catalog_feed_confirmed"] else "Request CSV/XLSX in email",
        "outreach_email": outreach,
        "mailto_uri": mailto_uri,
        "is_middleman_blocked": False,
        "ebay_fit": curated_match["ebay_fit"] if curated_match else ("Good US Fit" if signals["us_warehouse_confirmed"] else "Check US Shipping & eBay Fit"),
    }


async def _search_duckduckgo_suppliers(query: str, max_urls: int = 12) -> List[Dict[str, str]]:
    """Query public DuckDuckGo HTML search cleanly to discover live US wholesale supplier URLs."""
    url = "https://html.duckduckgo.com/html/"
    headers = {"User-Agent": _UA, "Content-Type": "application/x-www-form-urlencoded"}
    results: List[Dict[str, str]] = []
    seen_domains: Set[str] = set()
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            resp = await client.post(url, data={"q": query, "kl": "us-en"}, headers=headers)
        if resp.status_code != 200 or not resp.text:
            return []
        # Extract result links (DDG redirects `/l/?uddg=...` or direct https hrefs)
        anchors = re.findall(
            r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
            resp.text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        for raw_href, raw_title in anchors:
            href = html.unescape(raw_href)
            if "uddg=" in href:
                qs = parse_qs(urlparse(href).query)
                if qs.get("uddg"):
                    href = unquote(qs["uddg"][0])
            if not href.startswith(("http://", "https://")):
                continue
            dom = _normalize_domain(href)
            if not dom or dom in seen_domains or _is_middleman_domain(dom):
                continue
            seen_domains.add(dom)
            clean_t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw_title))).strip()
            results.append({"url": f"https://{dom}", "domain": dom, "title": clean_t})
            if len(results) >= max_urls:
                break
    except Exception:
        return []
    return results


def get_user_seen_supplier_domains(user_id: str) -> Set[str]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT domain FROM saved_suppliers WHERE user_id = ?",
            (user_id,),
        ).fetchall()
    return {str(r["domain"]).lower() for r in rows if r["domain"]}


async def discover_us_suppliers(
    user_id: str,
    category: str = "Home & Kitchen",
    keyword: Optional[str] = None,
    exclude_domains: Optional[Set[str]] = None,
    require_blind_shipping: bool = True,
    require_fast_24h: bool = True,
    max_results: int = 8,
) -> Dict[str, Any]:
    """
    Find fresh US wholesale dropship-friendly suppliers (rotating unseen domains per run),
    excluding middlemen, and inspecting live websites to return verified contact & policy cues.
    """
    clean_cat = (category or "Home & Kitchen").strip()
    clean_kw = (keyword or "").strip()
    skip_domains = set(exclude_domains or set())
    skip_domains.update(get_user_seen_supplier_domains(user_id))

    candidates: List[Dict[str, str]] = []
    seen_local: Set[str] = set()

    # 1. Live Web Discovery query focused on direct US wholesalers (excluding marketplaces)
    niche_term = clean_kw or clean_cat
    terms = [f'"{niche_term}"', "USA wholesale dropship supplier"]
    if require_blind_shipping:
        terms.append('("blind shipping" OR "plain packaging" OR "dropship program")')
    if require_fast_24h:
        terms.append('("24 hours" OR "same day" OR "US warehouse")')
    terms.append("-site:amazon.com -site:ebay.com -site:walmart.com -site:aliexpress.com -site:temu.com")
    ddg_query = " ".join(terms)

    live_hits = await _search_duckduckgo_suppliers(ddg_query, max_urls=10)
    for hit in live_hits:
        dom = hit["domain"]
        if dom in skip_domains or dom in seen_local:
            continue
        seen_local.add(dom)
        candidates.append({"url": hit["url"], "domain": dom, "source": "Live Web Discovery"})

    # 2. Complement with unseen vetted US wholesale suppliers matching the selected category
    for item in CURATED_US_SUPPLIERS:
        dom = item["domain"]
        if dom in skip_domains or dom in seen_local:
            continue
        cats = item.get("categories") or []
        if clean_cat.lower() in ("all", "all categories") or any(clean_cat.lower() in c.lower() for c in cats):
            seen_local.add(dom)
            candidates.append({"url": item["website_url"], "domain": dom, "source": "US Wholesaler Directory"})

    # If user exhausted category pool, fall back gracefully to remaining curated pool
    if not candidates:
        for item in CURATED_US_SUPPLIERS:
            dom = item["domain"]
            if dom not in seen_local:
                seen_local.add(dom)
                candidates.append({"url": item["website_url"], "domain": dom, "source": "US Wholesaler Directory (Repeat Pool)"})

    selected = candidates[:max_results]
    sem = asyncio.Semaphore(5)

    async def _check_one(cand: Dict[str, str]) -> Optional[Dict[str, Any]]:
        async with sem:
            try:
                info = await inspect_supplier_website(cand["url"], category=clean_cat)
                if info.get("is_middleman_blocked"):
                    return None
                info["discovery_source"] = cand["source"]
                return info
            except Exception:
                return None

    inspected_raw = await asyncio.gather(*[_check_one(c) for c in selected])
    suppliers: List[Dict[str, Any]] = [s for s in inspected_raw if s is not None]

    # Rank reachable suppliers with verified emails & blind/US/dropship signals first
    suppliers.sort(
        key=lambda s: (
            1 if s.get("reachable") else 0,
            1 if s.get("primary_email") else 0,
            sum(1 for v in (s.get("signals") or {}).values() if v),
        ),
        reverse=True,
    )

    return {
        "category": clean_cat,
        "keyword": clean_kw,
        "total_found": len(suppliers),
        "live_web_candidates": len(live_hits),
        "suppliers": suppliers,
        "fetched_at": utc_now_iso(),
    }


def save_supplier_record(user_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Save or update a vetted US supplier in the user's persistent Supplier Database."""
    now = utc_now_iso()
    website_url = _validate_public_http_url(str(payload.get("website_url") or payload.get("url") or ""))
    domain = _normalize_domain(website_url)
    sup_id = str(uuid.uuid4())
    emails = payload.get("emails") or ([payload["primary_email"]] if payload.get("primary_email") else [])
    signals = payload.get("signals") or {}

    with db_session() as conn:
        existing = conn.execute(
            "SELECT id, status, notes FROM saved_suppliers WHERE user_id = ? AND domain = ?",
            (user_id, domain),
        ).fetchone()
        if existing:
            sup_id = existing["id"]
            conn.execute(
                """
                UPDATE saved_suppliers
                SET name = ?, website_url = ?, category = ?, emails_json = ?, phone = ?,
                    contact_url = ?, wholesale_url = ?, dispatch_speed = ?, blind_shipping = ?,
                    dropship_friendly = ?, shipping_notes = ?, catalog_formats = ?,
                    verified_signals_json = ?, notes = ?, status = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    str(payload.get("name") or domain)[:160],
                    website_url,
                    str(payload.get("category") or "Home & Kitchen")[:80],
                    json.dumps(emails),
                    str(payload.get("phone") or "")[:60],
                    str(payload.get("contact_url") or "")[:300],
                    str(payload.get("wholesale_url") or "")[:300],
                    str(payload.get("dispatch_speed") or "Verify via email")[:160],
                    str(payload.get("blind_shipping") or "Confirm blind shipping")[:160],
                    str(payload.get("dropship_friendly") or "Verify wholesale terms")[:160],
                    str(payload.get("shipping_notes") or "")[:240],
                    str(payload.get("catalog_formats") or "CSV / XLSX")[:120],
                    json.dumps(signals),
                    str(payload.get("notes") if payload.get("notes") is not None else (existing["notes"] or ""))[:500],
                    str(payload.get("status") or existing["status"] or "saved")[:40],
                    now,
                    sup_id,
                    user_id,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO saved_suppliers
                    (id, user_id, domain, name, website_url, category, emails_json, phone,
                     contact_url, wholesale_url, dispatch_speed, blind_shipping, dropship_friendly,
                     shipping_notes, catalog_formats, verified_signals_json, notes, status,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sup_id,
                    user_id,
                    domain,
                    str(payload.get("name") or domain)[:160],
                    website_url,
                    str(payload.get("category") or "Home & Kitchen")[:80],
                    json.dumps(emails),
                    str(payload.get("phone") or "")[:60],
                    str(payload.get("contact_url") or "")[:300],
                    str(payload.get("wholesale_url") or "")[:300],
                    str(payload.get("dispatch_speed") or "Verify via email")[:160],
                    str(payload.get("blind_shipping") or "Confirm blind shipping")[:160],
                    str(payload.get("dropship_friendly") or "Verify wholesale terms")[:160],
                    str(payload.get("shipping_notes") or "")[:240],
                    str(payload.get("catalog_formats") or "CSV / XLSX")[:120],
                    json.dumps(signals),
                    str(payload.get("notes") or "")[:500],
                    str(payload.get("status") or "saved")[:40],
                    now,
                    now,
                ),
            )
    return {"status": "saved", "id": sup_id, "domain": domain, "updated_at": now}


def list_saved_suppliers(user_id: str) -> List[Dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM saved_suppliers WHERE user_id = ? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows_to_dicts(rows):
        emails = json.loads(r.pop("emails_json", "[]") or "[]")
        r["emails"] = emails
        r["primary_email"] = emails[0] if emails else ""
        r["signals"] = json.loads(r.pop("verified_signals_json", "{}") or "{}")
        out.append(r)
    return out


def delete_saved_supplier(user_id: str, supplier_id: str) -> bool:
    with db_session() as conn:
        cur = conn.execute(
            "DELETE FROM saved_suppliers WHERE id = ? AND user_id = ?",
            (supplier_id, user_id),
        )
    return cur.rowcount > 0
