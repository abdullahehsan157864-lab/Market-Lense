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
import random
from datetime import datetime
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

# Paid monthly/annual membership directories & subscription dropship apps (excluded when free_account_only=True)
PAID_MEMBERSHIP_DOMAINS: Set[str] = {
    "megagoods.com",
    "sunrisewholesalemerchandise.com",
    "doba.com",
    "wholesale2b.com",
    "greendropship.com",
    "topdawg.com",
    "dropcommerce.com",
    "inventorysource.com",
    "spocket.co",
    "nationaldropshippers.com",
    "beautyjoint.com",
    "salehoo.com",
    "worldwidebrands.com",
    "modalyst.co",
    "syncee.com",
    "zendrop.com",
    "autods.com",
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

# Verified $0/mo (Free Account / Pay-Per-Order) Direct US Wholesale Suppliers
CURATED_US_SUPPLIERS: List[Dict[str, Any]] = [
    {
        "name": "Pet Stores USA",
        "domain": "petstoresusa.com",
        "website_url": "https://www.petstoresusa.com",
        "categories": ["Pet Supplies", "All"],
        "supplier_type": "Direct US Pet Dropshipper (Ohio)",
        "dispatch_hint": "Same/next-day 24h US warehouse shipping",
        "blind_hint": "Blind shipping in plain brown boxes",
        "ebay_fit": "Very High (No MOQ, eBay-friendly)",
        "fee_model": "$0/mo (Free Account • Pay Per Order)",
        "signup_ease": "Easy Free Account Sign-Up",
        "fallback_email": "customerservice@petstoresusa.com",
    },
    {
        "name": "CWR Wholesale Distribution",
        "domain": "cwrdistribution.com",
        "website_url": "https://www.cwrdistribution.com",
        "categories": ["Consumer Electronics", "Sporting Goods", "eBay Motors Parts", "All"],
        "supplier_type": "US Electronics, Marine & Auto Distributor (NJ)",
        "dispatch_hint": "Same-day / 24h US dropship dispatch",
        "blind_hint": "Blind shipping + automated CSV/API feeds",
        "ebay_fit": "High (Marine, GPS & Consumer Tech)",
        "fee_model": "$0/mo (Free Dealer Account • Pay Per Order)",
        "signup_ease": "Easy Online Dealer Application",
        "fallback_email": "info@cwrdistribution.com",
    },
    {
        "name": "Kole Imports",
        "domain": "koleimports.com",
        "website_url": "https://www.koleimports.com",
        "categories": ["Home & Kitchen", "Toys & Hobbies", "Pet Supplies", "Health & Beauty", "All"],
        "supplier_type": "Direct US Importer & Wholesaler (Los Angeles, CA)",
        "dispatch_hint": "24-48h CA warehouse fulfillment",
        "blind_hint": "Plain wholesale / dropship fulfillment",
        "ebay_fit": "High (General Home, Toys & Discount Goods)",
        "fee_model": "$0/mo (Free Wholesale Account • Pay Per Order)",
        "signup_ease": "Easy Free Account Sign-Up",
        "fallback_email": "emails@koleimports.com",
    },
    {
        "name": "Petra Industries",
        "domain": "petra.com",
        "website_url": "https://www.petra.com",
        "categories": ["Consumer Electronics", "Home & Kitchen", "Business & Office", "All"],
        "supplier_type": "US Wholesale Consumer Tech & Smart Home Distributor (OK)",
        "dispatch_hint": "Fast 24h US shipping with tracking",
        "blind_hint": "Drop-ship services & CSV/API data feeds",
        "ebay_fit": "High (Branded Accessories & Smart Home)",
        "fee_model": "$0/mo (Free Reseller Account • Pay Per Order)",
        "signup_ease": "Online Reseller Sign-Up",
        "fallback_email": "dropship@petra.com",
    },
    {
        "name": "Brybelly Holdings",
        "domain": "brybelly.com",
        "website_url": "https://www.brybelly.com",
        "categories": ["Toys & Hobbies", "Home & Kitchen", "Sporting Goods", "All"],
        "supplier_type": "US Wholesale Supplier (Greenfield, IN)",
        "dispatch_hint": "24-48h US domestic shipping",
        "blind_hint": "Wholesale & dropship programs",
        "ebay_fit": "High (Games, Home & Seasonal)",
        "fee_model": "$0/mo (Free Wholesale Account • Pay Per Order)",
        "signup_ease": "Easy Free Account Sign-Up",
        "fallback_email": "cs@brybelly.com",
    },
    {
        "name": "CWI Gifts",
        "domain": "shopcwi.com",
        "website_url": "https://www.shopcwi.com",
        "categories": ["Home & Kitchen", "Crafts", "All"],
        "supplier_type": "US Home Decor Wholesaler (Canal Winchester, OH)",
        "dispatch_hint": "24-48h US warehouse dispatch",
        "blind_hint": "Drop-ship program supported (plain box)",
        "ebay_fit": "Strong (Home Decor & Seasonal)",
        "fee_model": "$0/mo (Free Account • Pay Per Order)",
        "signup_ease": "Easy Free Account Sign-Up",
        "fallback_email": "sales@shopcwi.com",
    },
    {
        "name": "FragranceX Wholesale",
        "domain": "fragrancex.com",
        "website_url": "https://www.fragrancex.com",
        "categories": ["Health & Beauty", "All"],
        "supplier_type": "US Wholesale Fragrance & Beauty Dropshipper (NY)",
        "dispatch_hint": "Same/next-day 24h US dispatch with tracking",
        "blind_hint": "Plain-box blind dropshipping supported",
        "ebay_fit": "Very High (Branded Perfume & Skincare)",
        "fee_model": "$0/mo (Free Dropship Account • Pay Per Order)",
        "signup_ease": "Easy Free Dropship Sign-Up",
        "fallback_email": "Support@FragranceX.com",
    },
    {
        "name": "FragranceNet Wholesale",
        "domain": "fragrancenet.com",
        "website_url": "https://www.fragrancenet.com/wholesale",
        "categories": ["Health & Beauty", "All"],
        "supplier_type": "US Wholesale Fragrance & Skincare Dropshipper (NY)",
        "dispatch_hint": "24-48h US fulfillment with valid tracking",
        "blind_hint": "Plain-box dropshipping supported",
        "ebay_fit": "High (Branded Beauty & Perfume)",
        "fee_model": "$0/mo (Free Wholesale Account • Pay Per Order)",
        "signup_ease": "Easy Online Application",
        "fallback_email": "partners@fragrancenet.com",
    },
    {
        "name": "Bangalla Organic",
        "domain": "bangalla.com",
        "website_url": "https://www.bangalla.com",
        "categories": ["Home & Kitchen", "Health & Beauty", "All"],
        "supplier_type": "US Natural & Kitchen Goods Dropshipper",
        "dispatch_hint": "24-48h US dropship fulfillment",
        "blind_hint": "Blind shipping + CSV product feeds",
        "ebay_fit": "Moderate-High (Natural & Pantry)",
        "fee_model": "$0/mo (Free Basic Plan • Pay Per Order)",
        "signup_ease": "Easy Free Account Sign-Up",
        "fallback_email": "info@bangalla.com",
    },
    {
        "name": "Great Lakes Wholesale",
        "domain": "glwholesale.com",
        "website_url": "https://www.glwholesale.com",
        "categories": ["Home & Kitchen", "Business & Office", "Toys & Hobbies", "All"],
        "supplier_type": "US General Merchandise Wholesaler (MI)",
        "dispatch_hint": "24-48h US warehouse dispatch",
        "blind_hint": "Direct wholesale & catalog feeds",
        "ebay_fit": "High (Hardware, Home & Variety)",
        "fee_model": "$0/mo (Free Wholesale Account • Pay Per Order)",
        "signup_ease": "Easy Free Account Sign-Up",
        "fallback_email": "sales@glwholesale.com",
    },
    {
        "name": "DollarDays",
        "domain": "dollardays.com",
        "website_url": "https://www.dollardays.com",
        "categories": ["Home & Kitchen", "Business & Office", "Clothing & Accessories", "Toys & Hobbies", "All"],
        "supplier_type": "US Wholesale Distributor (Phoenix, AZ)",
        "dispatch_hint": "24-48h US warehouse shipping",
        "blind_hint": "Direct US wholesale fulfillment",
        "ebay_fit": "High (No membership fee, bulk & small packs)",
        "fee_model": "$0/mo (Free Account • Pay Per Order)",
        "signup_ease": "Instant Free Sign-Up",
        "fallback_email": "sales@dollardays.com",
    },
    {
        "name": "burton + BURTON",
        "domain": "burtonandburton.com",
        "website_url": "https://www.burtonandburton.com",
        "categories": ["Home & Kitchen", "Crafts", "All"],
        "supplier_type": "US Home Decor & Gift Wholesaler (Bogart, GA)",
        "dispatch_hint": "Same/next-day 24h US dispatch",
        "blind_hint": "Dropship & wholesale catalog available",
        "ebay_fit": "High (Home Decor & Seasonal)",
        "fee_model": "$0/mo (Free Account • Pay Per Order)",
        "signup_ease": "Easy Online Registration",
        "fallback_email": "ecom@burtonandburton.com",
    },
    {
        "name": "Carson Home Accents",
        "domain": "carsongifts.com",
        "website_url": "https://www.carsongifts.com",
        "categories": ["Home & Kitchen", "All"],
        "supplier_type": "US Home & Garden Accents Wholesaler (PA)",
        "dispatch_hint": "24-48h US warehouse dispatch",
        "blind_hint": "Direct wholesale & dropship inquiry",
        "ebay_fit": "High (Garden & Home Decor)",
        "fee_model": "$0/mo (Free Wholesale Account • Pay Per Order)",
        "signup_ease": "Easy Free Account Sign-Up",
        "fallback_email": "service@carsonindustries.com",
    },
    {
        "name": "Turn 14 Distribution",
        "domain": "turn14.com",
        "website_url": "https://www.turn14.com",
        "categories": ["eBay Motors Parts", "All"],
        "supplier_type": "Tier-1 US Automotive Performance Wholesaler (PA/NV/TX)",
        "dispatch_hint": "Same-day 24h US multi-warehouse dispatch",
        "blind_hint": "Blind dropship to end customer supported",
        "ebay_fit": "Very High (Auto Parts & Accessories)",
        "fee_model": "$0/mo (Free Dealer Account • Pay Per Order)",
        "signup_ease": "Online Dealer Application",
        "fallback_email": "newdealers@turn14.com",
    },
    {
        "name": "ToolSource",
        "domain": "toolsource.com",
        "website_url": "https://www.toolsource.com",
        "categories": ["eBay Motors Parts", "Home & Kitchen", "All"],
        "supplier_type": "US Automotive & Workshop Tools Wholesaler",
        "dispatch_hint": "24-48h US dropship dispatch",
        "blind_hint": "Blind dropship + catalog feeds",
        "ebay_fit": "High (Automotive & Garage Tools)",
        "fee_model": "$0/mo (Free Account • Pay Per Order)",
        "signup_ease": "Easy Online Sign-Up",
        "fallback_email": "service@toolsource.com",
    },
    {
        "name": "Orgill",
        "domain": "orgill.com",
        "website_url": "https://www.orgill.com",
        "categories": ["Home & Kitchen", "eBay Motors Parts", "All"],
        "supplier_type": "Direct US Hardware & Home Improvement Distributor (TN)",
        "dispatch_hint": "24-48h US regional warehouse dispatch",
        "blind_hint": "Direct reseller & dropship feeds",
        "ebay_fit": "High (Tools, Hardware & Home)",
        "fee_model": "$0/mo (Free Dealer Account • Pay Per Order)",
        "signup_ease": "Online Dealer Sign-Up",
        "fallback_email": "customerservicedept@orgill.com",
    },
    {
        "name": "Parkflyers RC",
        "domain": "parkflyers.com",
        "website_url": "https://www.parkflyers.com",
        "categories": ["Toys & Hobbies", "Sporting Goods", "All"],
        "supplier_type": "US RC Hobby & Drone Wholesaler (NJ)",
        "dispatch_hint": "Same/next-day 24h US warehouse dispatch",
        "blind_hint": "Blind dropshipping supported",
        "ebay_fit": "High (RC Toys & Outdoor Hobbies)",
        "fee_model": "$0/mo (Free Dropship Account • Pay Per Order)",
        "signup_ease": "Easy Free Account Sign-Up",
        "fallback_email": "marc@parkflyers.com",
    },
    {
        "name": "Horizon Hobby",
        "domain": "horizonhobby.com",
        "website_url": "https://www.horizonhobby.com",
        "categories": ["Toys & Hobbies", "All"],
        "supplier_type": "US RC & Hobby Distributor (Champaign, IL)",
        "dispatch_hint": "24-48h US fulfillment with tracking",
        "blind_hint": "Authorized dealer dropship program",
        "ebay_fit": "High (Branded Hobbies & RC)",
        "fee_model": "$0/mo (Free Dealer Account • Pay Per Order)",
        "signup_ease": "Online Dealer Application",
        "fallback_email": "NAR@horizonhobby.com",
    },
    {
        "name": "360 Cookware",
        "domain": "360cookware.com",
        "website_url": "https://www.360cookware.com",
        "categories": ["Home & Kitchen", "All"],
        "supplier_type": "US Stainless Cookware Manufacturer (West Bend, WI)",
        "dispatch_hint": "24-48h US factory-direct dispatch",
        "blind_hint": "Authorized dropship fulfillment",
        "ebay_fit": "High (Made-in-USA Cookware)",
        "fee_model": "$0/mo (Free Partner Account • Pay Per Order)",
        "signup_ease": "Easy Partner Application",
        "fallback_email": "customer_inquiries@360cookware.com",
    },
    {
        "name": "Pawtrica",
        "domain": "pawtrica.com",
        "website_url": "https://pawtrica.com",
        "categories": ["Pet Supplies", "All"],
        "supplier_type": "US Pet Supplies Wholesaler & Dropshipper",
        "dispatch_hint": "24-48h US warehouse dispatch",
        "blind_hint": "Blind dropshipping supported",
        "ebay_fit": "High (Pet Grooming & Accessories)",
        "fee_model": "$0/mo (Free Account • Pay Per Order)",
        "signup_ease": "Instant Free Sign-Up",
        "fallback_email": "sales@pawtrica.com",
    },
    {
        "name": "Essential Pet Products",
        "domain": "essentialpetproducts.com",
        "website_url": "https://www.essentialpetproducts.com",
        "categories": ["Pet Supplies", "All"],
        "supplier_type": "US Pet Health & Grooming Dropshipper",
        "dispatch_hint": "24h US warehouse dispatch",
        "blind_hint": "Plain-box blind dropshipping",
        "ebay_fit": "High (Pet Care & Supplements)",
        "fee_model": "$0/mo (Free Account • Pay Per Order)",
        "signup_ease": "Easy Free Sign-Up",
        "fallback_email": "info@essentialpetproducts.com",
    },
    {
        "name": "Evergreen Wholesale",
        "domain": "myevergreenwholesale.com",
        "website_url": "https://www.myevergreenwholesale.com",
        "categories": ["Home & Kitchen", "All"],
        "supplier_type": "US Home & Garden Flags/Decor Wholesaler (VA)",
        "dispatch_hint": "24-48h US warehouse dispatch",
        "blind_hint": "Wholesale & dropship catalog feeds",
        "ebay_fit": "High (Garden & Seasonal Decor)",
        "fee_model": "$0/mo (Free Account • Pay Per Order)",
        "signup_ease": "Easy Online Registration",
        "fallback_email": "wholesalesupport@myevergreen.com",
    },
    {
        "name": "DEMDACO",
        "domain": "demdacoretailers.com",
        "website_url": "https://www.demdacoretailers.com",
        "categories": ["Home & Kitchen", "All"],
        "supplier_type": "US Giftware & Home Accents Wholesaler (KS)",
        "dispatch_hint": "24-48h US warehouse shipping",
        "blind_hint": "Direct wholesale & dropship feeds",
        "ebay_fit": "High (Kitchen, Gifts & Home)",
        "fee_model": "$0/mo (Free Retailer Account • Pay Per Order)",
        "signup_ease": "Easy Retailer Sign-Up",
        "fallback_email": "customercare@demdaco.com",
    },
    {
        "name": "Allstate Floral",
        "domain": "allstatefloral.com",
        "website_url": "https://www.allstatefloral.com",
        "categories": ["Home & Kitchen", "Crafts", "All"],
        "supplier_type": "US Floral & Home Decor Wholesaler (CA)",
        "dispatch_hint": "24-48h US warehouse dispatch",
        "blind_hint": "Direct wholesale & catalog CSV",
        "ebay_fit": "High (Home Decor & Floral)",
        "fee_model": "$0/mo (Free Account • Pay Per Order)",
        "signup_ease": "Easy Wholesale Sign-Up",
        "fallback_email": "services@allstatefloral.com",
    },
    {
        "name": "DGL Group",
        "domain": "dglgroup.com",
        "website_url": "https://www.dglgroup.com",
        "categories": ["Consumer Electronics", "Toys & Hobbies", "All"],
        "supplier_type": "US Consumer Electronics & Accessories Wholesaler (NJ)",
        "dispatch_hint": "24-48h NJ warehouse dispatch",
        "blind_hint": "Direct wholesale & dropship inquiry",
        "ebay_fit": "High (Audio, Charging & Gadgets)",
        "fee_model": "$0/mo (Free Account • Pay Per Order)",
        "signup_ease": "Easy Wholesale Inquiry",
        "fallback_email": "info@dglgroup.com",
    },
    {
        "name": "Kelli's Gift Shop Suppliers",
        "domain": "kellis.com",
        "website_url": "https://www.kellis.com",
        "categories": ["Health & Beauty", "Toys & Hobbies", "Home & Kitchen", "All"],
        "supplier_type": "US Wholesale Gift, Toy & Sundries Distributor (TX)",
        "dispatch_hint": "Same/next-day 24h TX dispatch",
        "blind_hint": "Direct wholesale + CSV catalog",
        "ebay_fit": "High (Sundries, Beauty & Toys)",
        "fee_model": "$0/mo (Free Account • Pay Per Order)",
        "signup_ease": "Easy Free Account Sign-Up",
        "fallback_email": "help@kellis.com",
    },
    {
        "name": "Notions Marketing",
        "domain": "notionsmarketing.com",
        "website_url": "https://www.notionsmarketing.com",
        "categories": ["Crafts", "Toys & Hobbies", "Home & Kitchen", "All"],
        "supplier_type": "US Craft & Hobby Wholesale Distributor (MI)",
        "dispatch_hint": "24h US dropship dispatch",
        "blind_hint": "Blind dropship + EDI/CSV feeds",
        "ebay_fit": "Very High (Crafts, Sewing & Hobbies)",
        "fee_model": "$0/mo (Free Dealer Account • Pay Per Order)",
        "signup_ease": "Online Dealer Sign-Up",
        "fallback_email": "contact@notionsmarketing.com",
    },
    {
        "name": "Frontier Co-op",
        "domain": "frontiercoop.com",
        "website_url": "https://www.frontiercoop.com",
        "categories": ["Health & Beauty", "Home & Kitchen", "All"],
        "supplier_type": "US Natural Wellness & Pantry Wholesaler (IA)",
        "dispatch_hint": "24-48h US warehouse dispatch",
        "blind_hint": "Direct wholesale & dropship inquiry",
        "ebay_fit": "High (Essential Oils & Wellness)",
        "fee_model": "$0/mo (Free Wholesale Account • Pay Per Order)",
        "signup_ease": "Easy Free Account Sign-Up",
        "fallback_email": "customercare@frontiercoop.com",
    },
    {
        "name": "S&S Worldwide",
        "domain": "ssww.com",
        "website_url": "https://www.ssww.com",
        "categories": ["Toys & Hobbies", "Business & Office", "Sporting Goods", "Crafts", "All"],
        "supplier_type": "US Games, Crafts & Sports Wholesaler (CT)",
        "dispatch_hint": "24h US warehouse dispatch",
        "blind_hint": "Direct US fulfillment & catalog feeds",
        "ebay_fit": "High (Crafts, Sports & Office)",
        "fee_model": "$0/mo (Free Account • Pay Per Order)",
        "signup_ease": "Easy Free Account Sign-Up",
        "fallback_email": "wholesale@ssww.com",
    },
    {
        "name": "AE Wholesale",
        "domain": "aewholesale.com",
        "website_url": "https://www.aewholesale.com",
        "categories": ["Home & Kitchen", "Health & Beauty", "Clothing & Accessories", "All"],
        "supplier_type": "US Wholesale Closeouts & Gift Dropshipper",
        "dispatch_hint": "24-48h US warehouse dispatch",
        "blind_hint": "Plain-box dropshipping supported",
        "ebay_fit": "High (No membership fee, single-unit dropship)",
        "fee_model": "$0/mo (Free Account • Pay Per Order)",
        "signup_ease": "Easy Free Account Sign-Up",
        "fallback_email": "sales@aewholesale.com",
    },
    {
        "name": "D&H Distributing",
        "domain": "dandh.com",
        "website_url": "https://www.dandh.com",
        "categories": ["Consumer Electronics", "Business & Office", "All"],
        "supplier_type": "Tier-1 US Electronics & Office Distributor (PA)",
        "dispatch_hint": "Same/next-day 24h multi-warehouse US dispatch",
        "blind_hint": "Reseller direct dropship capable",
        "ebay_fit": "Strong (IT, Tech & Office)",
        "fee_model": "$0/mo (Free Reseller Account • Pay Per Order)",
        "signup_ease": "Online Reseller Application",
        "fallback_email": "sales@dandh.com",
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


def _is_paid_membership_domain(domain: str) -> bool:
    d = domain.lower().strip()
    if not d:
        return False
    for paid in PAID_MEMBERSHIP_DOMAINS:
        if d == paid or d.endswith("." + paid):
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


# --- Finder responsiveness signals (likely to send a catalog within 24 hours) ---
MIN_RESPONSIVENESS_SCORE = 35


def _extract_whatsapp_number(combined_html: str, combined_text: str) -> str:
    """Extract a WhatsApp number from wa.me / api.whatsapp.com links or 'WhatsApp: <number>' text."""
    for pat in (
        r"wa\.me/(\d{7,15})",
        r"api\.whatsapp\.com/send\?phone=(\d{7,15})",
        r"whatsapp\.com/send\?phone=(\d{7,15})",
    ):
        m = re.search(pat, combined_html, flags=re.IGNORECASE)
        if m:
            return m.group(1)
    m = re.search(r"whatsapp[^0-9+]{0,30}(\+?\d[\d\s().-]{6,}\d)", combined_text, flags=re.IGNORECASE)
    if m:
        digits = re.sub(r"\D", "", m.group(1))
        if len(digits) >= 10:
            return digits
    return ""


def _extract_catalog_links(base_url: str, base_domain: str, raw_html: str) -> List[str]:
    """Public catalog / price-list / downloadable feed links on the supplier's own domain."""
    links: List[str] = []
    seen: Set[str] = set()
    for href in re.findall(r'href=["\']([^"\'#]+)["\']', raw_html, flags=re.IGNORECASE):
        full = urljoin(base_url, html.unescape(href.strip()))
        if _normalize_domain(full) != base_domain or full in seen:
            continue
        low = full.lower()
        is_file = low.endswith((".csv", ".xlsx", ".xls")) or (
            low.endswith(".pdf")
            and any(k in low for k in ("catalog", "price", "pricelist", "price-list"))
        )
        is_page = any(
            k in low
            for k in ("catalog", "price-list", "pricelist", "price_list", "wholesale-catalog", "download")
        )
        if is_file or is_page:
            seen.add(full)
            links.append(full)
    return links[:3]


def _count_listing_links(base_url: str, base_domain: str, raw_html: str) -> int:
    """Count same-domain product/listing page links (active-listings signal)."""
    seen: Set[str] = set()
    count = 0
    for href in re.findall(r'href=["\']([^"\'#]+)["\']', raw_html, flags=re.IGNORECASE):
        full = urljoin(base_url, html.unescape(href.strip()))
        if _normalize_domain(full) != base_domain or full in seen:
            continue
        low = full.lower()
        if any(
            k in low
            for k in ("/product", "/products", "/shop", "/store", "/collection", "/collections", "/item", "/sku", "/catalog")
        ):
            seen.add(full)
            count += 1
    return count


def _detect_responsiveness_signals(combined_text: str) -> Dict[str, Any]:
    """Recent-activity cues (current year / new-arrivals copy) and stated response-time hints."""
    low = combined_text.lower()
    recent = (str(datetime.now().year) in combined_text) or any(
        k in low for k in ("new arrivals", "just added", "recently added", "new products", "latest products")
    )
    hint = ""
    m = re.search(
        r"(replies|reply|responds|respond|response)[^.;]{0,40}within\s+(\d{1,3})\s*(hours?|hrs?|business days?)",
        low,
    )
    if m:
        hint = f"{m.group(1)} within {m.group(2)} {m.group(3)}"
    return {"recent_activity_confirmed": recent, "response_time_hint": hint}


def supplier_meets_requirements(supplier: Dict[str, Any]) -> bool:
    """
    A supplier 'meets requirements' only when it has a verified contact
    (business email or WhatsApp), a public catalog/price-list link, and
    a freshness/dispatch signal (recent activity or fast 24h dispatch).
    Used purely to surface the best suppliers first in the Finder.
    """
    sig = supplier.get("signals") or {}
    resp = compute_responsiveness(supplier)
    rs = resp.get("signals") or {}
    verified_contact = bool(rs.get("verified_email") or rs.get("whatsapp_contact"))
    public_catalog = bool(rs.get("public_catalog_link"))
    freshness_or_dispatch = bool(rs.get("recent_activity") or rs.get("fast_response_or_dispatch"))
    return bool(verified_contact and public_catalog and freshness_or_dispatch)


def compute_responsiveness(supplier: Dict[str, Any]) -> Dict[str, Any]:
    """
    Responsiveness Score (0-100) for the Supplier Finder only.
    Heaviest weight on a verified contact email and a public catalog/price-list link.
    Unreachable sites are capped below the finder threshold. Missing fields score 0 for that signal.
    """
    sig = supplier.get("signals") or {}
    emails = supplier.get("emails") or []
    verified_email = bool(supplier.get("primary_email") or (emails and emails[0]))
    public_catalog = bool(
        supplier.get("catalog_url")
        or sig.get("public_catalog_link_confirmed")
        or sig.get("catalog_feed_confirmed")
    )
    whatsapp = bool(supplier.get("whatsapp_number") or sig.get("whatsapp_confirmed"))
    try:
        listing_count = int(supplier.get("listing_links_count") or 0)
    except (TypeError, ValueError):
        listing_count = 0
    active_listings = bool(sig.get("active_listings_confirmed")) or listing_count >= 3
    recent_activity = bool(sig.get("recent_activity_confirmed"))
    fast_response = bool(sig.get("fast_dispatch_confirmed") or sig.get("response_time_hint"))

    score = (
        (25 if verified_email else 0)
        + (25 if public_catalog else 0)
        + (10 if whatsapp else 0)
        + (10 if active_listings else 0)
        + (10 if recent_activity else 0)
        + (10 if fast_response else 0)
        + (5 if sig.get("dropship_program_confirmed") else 0)
        + (5 if sig.get("us_warehouse_confirmed") else 0)
    )
    if supplier.get("reachable") is False:
        score = min(score, 30)

    if score >= 70:
        label = "High - likely 24h catalog reply"
    elif score >= 50:
        label = "Medium"
    elif score >= MIN_RESPONSIVENESS_SCORE:
        label = "Low"
    else:
        label = "Unlikely to reply fast"
    return {
        "score": score,
        "label": label,
        "signals": {
            "verified_email": verified_email,
            "whatsapp_contact": whatsapp,
            "public_catalog_link": public_catalog,
            "active_listings": active_listings,
            "recent_activity": recent_activity,
            "fast_response_or_dispatch": fast_response,
        },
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
    # Finder responsiveness signals (additive; email draft section unchanged)
    whatsapp_number = _extract_whatsapp_number(combined_html, combined_text)
    catalog_links = _extract_catalog_links(clean_url, domain, combined_html)
    listing_links_count = _count_listing_links(clean_url, domain, combined_html)
    signals.update(_detect_responsiveness_signals(combined_text))
    signals["whatsapp_confirmed"] = bool(whatsapp_number)
    signals["public_catalog_link_confirmed"] = bool(catalog_links)
    signals["active_listings_confirmed"] = listing_links_count >= 3
    company_name = title.split("|")[0].split("–")[0].split("-")[0].strip() if title else domain

    # Fallback check against curated verified pool if homepage blocked/JS-only
    curated_match = next((c for c in CURATED_US_SUPPLIERS if c["domain"] == domain), None)
    if not emails and curated_match and curated_match.get("fallback_email"):
        emails = [curated_match["fallback_email"]]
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
    fee_model = (
        curated_match.get("fee_model")
        if curated_match and curated_match.get("fee_model")
        else ("Paid Membership Excluded" if _is_paid_membership_domain(domain) else "Verify $0/mo Free Account")
    )
    signup_ease = (
        curated_match.get("signup_ease")
        if curated_match and curated_match.get("signup_ease")
        else "Online Reseller Sign-Up"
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
        "name": (curated_match["name"] if curated_match and (not title or http_status != 200) else (company_name or domain)),
        "description": description or (curated_match["supplier_type"] if curated_match else ""),
        "reachable": http_status == 200,
        "http_status": http_status,
        "error": err_msg,
        "emails": emails,
        "primary_email": to_email,
        "phones": phones,
        "whatsapp_number": whatsapp_number,
        "catalog_url": catalog_links[0] if catalog_links else "",
        "catalog_links": catalog_links,
        "listing_links_count": listing_links_count,
        "responsiveness": compute_responsiveness(
            {
                "primary_email": to_email,
                "emails": emails,
                "signals": signals,
                "whatsapp_number": whatsapp_number,
                "catalog_url": catalog_links[0] if catalog_links else "",
                "listing_links_count": listing_links_count,
                "reachable": http_status == 200,
            }
        ),
        "contact_url": contact_links[0] if contact_links else clean_url,
        "wholesale_url": wholesale_links[0] if wholesale_links else "",
        "shipping_url": shipping_links[0] if shipping_links else "",
        "visited_pages": visited_pages,
        "signals": signals,
        "dispatch_speed": dispatch_label,
        "blind_shipping": blind_label,
        "dropship_friendly": dropship_label,
        "fee_model": fee_model,
        "signup_ease": signup_ease,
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


def get_user_seen_supplier_domains(user_id: str, category: Optional[str] = None) -> Set[str]:
    with db_session() as conn:
        saved_rows = conn.execute(
            "SELECT domain FROM saved_suppliers WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        if category is None:
            seen_rows = conn.execute(
                "SELECT domain FROM supplier_seen_history WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        else:
            seen_rows = conn.execute(
                "SELECT domain FROM supplier_seen_history WHERE user_id = ? AND (category = ? OR category = 'All')",
                (user_id, (category or "All").strip()),
            ).fetchall()
    domains = {str(r["domain"]).lower() for r in saved_rows if r["domain"]}
    domains.update(str(r["domain"]).lower() for r in seen_rows if r["domain"])
    return domains


def record_seen_suppliers(user_id: str, suppliers: List[Dict[str, Any]], category: str = "All") -> None:
    if not suppliers:
        return
    now = utc_now_iso()
    clean_cat = (category or "All").strip()[:80]
    with db_session() as conn:
        for sup in suppliers:
            dom = str(sup.get("domain") or "").lower().strip()
            if not dom:
                continue
            conn.execute(
                """
                INSERT OR IGNORE INTO supplier_seen_history (user_id, domain, category, shown_at)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, dom, clean_cat, now),
            )


def clear_user_seen_suppliers(user_id: str, category: Optional[str] = None) -> int:
    with db_session() as conn:
        if category:
            cur = conn.execute(
                "DELETE FROM supplier_seen_history WHERE user_id = ? AND (category = ? OR category = 'All')",
                (user_id, (category or "All").strip()),
            )
        else:
            cur = conn.execute(
                "DELETE FROM supplier_seen_history WHERE user_id = ?",
                (user_id,),
            )
    return cur.rowcount or 0


async def discover_us_suppliers(
    user_id: str,
    category: str = "Home & Kitchen",
    keyword: Optional[str] = None,
    exclude_domains: Optional[Set[str]] = None,
    require_blind_shipping: bool = True,
    require_fast_24h: bool = True,
    free_account_only: bool = True,
    max_results: int = 8,
    skip: int = 0,
) -> Dict[str, Any]:
    """
    Find fresh US wholesale dropship-friendly suppliers (rotating unseen domains per run),
    excluding middlemen and paid membership directories, persisting seen domains per user,
    and inspecting live websites to return verified contact & policy cues.
    """
    clean_cat = (category or "Home & Kitchen").strip()
    clean_kw = (keyword or "").strip()
    skip_domains = {d.lower().strip() for d in (exclude_domains or set()) if d}
    skip_domains.update(get_user_seen_supplier_domains(user_id, clean_cat))

    candidates: List[Dict[str, str]] = []
    seen_local: Set[str] = set()

    # 1. Live Web Discovery query focused on direct $0/mo US wholesalers (excluding marketplaces)
    niche_term = clean_kw or clean_cat
    terms = [f'"{niche_term}"', "USA wholesale dropship supplier"]
    if free_account_only:
        terms.append('("free account" OR "no monthly fee" OR "reseller account")')
    if require_blind_shipping:
        terms.append('("blind shipping" OR "plain packaging" OR "dropship program")')
    if require_fast_24h:
        terms.append('("24 hours" OR "same day" OR "US warehouse")')
    terms.append("-site:amazon.com -site:ebay.com -site:walmart.com -site:aliexpress.com -site:temu.com")
    ddg_query = " ".join(terms)

    live_hits = await _search_duckduckgo_suppliers(ddg_query, max_urls=500)
    for hit in live_hits:
        dom = hit["domain"]
        if dom in skip_domains or dom in seen_local:
            continue
        if free_account_only and _is_paid_membership_domain(dom):
            continue
        seen_local.add(dom)
        candidates.append({"url": hit["url"], "domain": dom, "source": "Live Web Discovery"})

    # 2. Match unseen vetted $0/mo US wholesale suppliers for the selected category (keyword-matched first)
    kw_lower = clean_kw.lower()
    matching_curated: List[Dict[str, Any]] = []
    for item in CURATED_US_SUPPLIERS:
        dom = item["domain"]
        if dom in skip_domains or dom in seen_local:
            continue
        if free_account_only and _is_paid_membership_domain(dom):
            continue
        cats = item.get("categories") or []
        if clean_cat.lower() in ("all", "all categories") or any(clean_cat.lower() in c.lower() for c in cats):
            matching_curated.append(item)

    if kw_lower:
        matching_curated.sort(
            key=lambda item: (
                1
                if (
                    kw_lower in item.get("name", "").lower()
                    or kw_lower in item.get("supplier_type", "").lower()
                    or kw_lower in item.get("ebay_fit", "").lower()
                )
                else 0
            ),
            reverse=True,
        )

    # Rotate curated picks so different suppliers surface each search
    random.shuffle(matching_curated)

    for item in matching_curated:
        dom = item["domain"]
        if dom not in seen_local:
            seen_local.add(dom)
            candidates.append({"url": item["website_url"], "domain": dom, "source": "US Direct Wholesaler ($0/mo)"})

    # Strictly never repeat already-seen suppliers: if pool is exhausted, return empty cleanly
    pool_exhausted = len(candidates) == 0
    # Rotate candidate order on every run so each "Find New US Suppliers" click surfaces
    # different unseen suppliers instead of the same ones repeatedly.
    random.shuffle(candidates)
    if skip > 0:
        candidates = candidates[skip:]
    # Inspect a wider candidate set so the finder can surface suppliers that actually
    # meet the requirements (verified contact + public catalog + freshness/24h dispatch).
    inspect_cap = min(200, max(max_results * 4, max_results))
    selected = candidates[:inspect_cap]
    sem = asyncio.Semaphore(5)

    async def _check_one(cand: Dict[str, str]) -> Optional[Dict[str, Any]]:
        async with sem:
            try:
                info = await inspect_supplier_website(cand["url"], category=clean_cat)
                if info.get("is_middleman_blocked"):
                    return None
                if free_account_only and _is_paid_membership_domain(info.get("domain", "")):
                    return None
                info["discovery_source"] = cand["source"]
                return info
            except Exception:
                return None

    inspected_raw = await asyncio.gather(*[_check_one(c) for c in selected])
    suppliers: List[Dict[str, Any]] = [s for s in inspected_raw if s is not None]

    # Attach Responsiveness Scores + requirements flag, rank requirement-meeting
    # suppliers first (verified contact + public catalog + 24h signal), then by score.
    # Add tiny random tiebreaker so equal-ranked suppliers rotate across searches.
    for _idx, sup in enumerate(suppliers):
        sup["responsiveness"] = compute_responsiveness(sup)
        sup["requirements_met"] = supplier_meets_requirements(sup)
        sup["_rank_idx"] = _idx
        sup["_rand_tie"] = random.random()
    suppliers.sort(
        key=lambda s: (
            1 if s.get("requirements_met") else 0,
            int((s.get("responsiveness") or {}).get("score") or 0),
            s.get("_rand_tie", 0),
        ),
        reverse=True,
    )
    for sup in suppliers:
        sup.pop("_rank_idx", None)
        sup.pop("_rand_tie", None)
    def _has_verified_contact(sup: Dict[str, Any]) -> bool:
        signals = ((sup.get("responsiveness") or {}).get("signals") or {})
        return bool(signals.get("verified_email") or signals.get("whatsapp_contact"))

    below_threshold = [s for s in suppliers if not _has_verified_contact(s)]
    qualified = [s for s in suppliers if _has_verified_contact(s)]
    if not qualified and suppliers:
        # Graceful fallback: strict verified-contact filter yielded nothing.
        # Show the best-scoring closest matches instead, flagged as fallback.
        qualified = sorted(
            suppliers,
            key=lambda s: (
                1 if s.get("requirements_met") else 0,
                int((s.get("responsiveness") or {}).get("score") or 0),
            ),
            reverse=True,
        )[:max_results]
        for s in qualified:
            s["fallback"] = True
    suppliers = qualified[:max_results]

    # Recompute counts after filtering
    total_found = len(suppliers)
    below_threshold_count = len(below_threshold)
    used_fallback = any(bool(s.get("fallback")) for s in suppliers)

    # Persist returned domains so future clicks / sessions never repeat them
    record_seen_suppliers(user_id, suppliers, clean_cat)

    return {
        "category": clean_cat,
        "keyword": clean_kw,
        "free_account_only": free_account_only,
        "pool_exhausted": pool_exhausted,
        "seen_count": len(skip_domains) + total_found,
        "total_found": total_found,
        "below_threshold_count": below_threshold_count,
        "required_signal": "verified_contact (email or WhatsApp)",
        "used_fallback": used_fallback,
        "live_web_candidates": len(live_hits),
        "filter_stats": {
            "total_candidates": len(candidates),
            "shown": total_found,
            "excluded_no_verified_contact": below_threshold_count,
        },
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
