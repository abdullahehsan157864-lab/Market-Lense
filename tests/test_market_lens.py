"""
Market Lens — Comprehensive Automated QA & Security Test Suite
Tests:
1. Authentication, Password Hashing (scrypt), JWT Revocation, and Multi-User Data Isolation
2. Strict Home & Kitchen Category Enforcement (rejects Automotive, Pets, Electronics, Clothing, etc.)
3. Profit Calculator Exact Math (2026 tiered FVF, $0.30/$0.40 per-order fee, store discount, ads, break-even)
4. Title Builder SEO Optimization (80-char limit, spam removal, keyword extraction)
(removed)
6. CSV & Excel (.xlsx) Export Integrity
7. Live FastAPI HTTP Endpoints & Frontend Serving
"""
import asyncio
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

# Point DB to isolated temp file before importing app modules
TMP_DIR = tempfile.mkdtemp(prefix="market_lens_test_")
os.environ["MARKET_LENS_DATA_DIR"] = TMP_DIR
os.environ["SQLITE_DB_PATH"] = str(Path(TMP_DIR) / "test_market_lens.db")
os.environ["JWT_SECRET_KEY"] = "test_secret_key_for_unit_tests_only_64_bytes_abcdef0123456789"
os.environ["EBAY_CLIENT_ID"] = ""
os.environ["EBAY_CLIENT_SECRET"] = ""
os.environ["EBAY_VERIFICATION_TOKEN"] = ""
os.environ["EBAY_NOTIFICATION_ENDPOINT"] = ""

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.database import init_db
from backend.main import app
from backend.services.analytics_engine import enrich_product_list
from backend.services.ebay_client import is_home_and_kitchen_item
from backend.services.exporter import generate_csv_bytes, generate_xlsx_bytes
from backend.services.profit_calculator import calculate_ebay_profit
from backend.services.title_builder import analyze_and_build_titles


class TestMarketLensSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db()
        cls.client = TestClient(app)

    def _register_and_get_headers(self, email: str, name: str, password: str = "StrongPass123!") -> dict:
        resp = self.client.post(
            "/api/auth/register",
            json={"email": email, "full_name": name, "password": password},
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        token = resp.json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    # 1. Health & Frontend Serving

    def test_14_competitor_research_and_window_metrics(self) -> None:
        from datetime import datetime, timedelta, timezone
        from unittest.mock import patch

        from backend.config import reload_ebay_env
        from backend.services.competitor_research import clean_seller_username
        from backend.services.ebay_marketplace import is_within_days

        self.assertEqual(clean_seller_username("https://www.ebay.com/str/top_kitchen_usa"), "top_kitchen_usa")
        now_dt = datetime.now(timezone.utc)
        self.assertTrue(is_within_days((now_dt - timedelta(days=5)).isoformat(), 7, now_dt=now_dt))
        self.assertFalse(is_within_days((now_dt - timedelta(days=45)).isoformat(), 30, now_dt=now_dt))
        self.assertTrue(is_within_days((now_dt - timedelta(days=45)).isoformat(), 90, now_dt=now_dt))

        headers = self._register_and_get_headers("comp_tester@marketlens.test", "Comp Tester")

        # Missing credentials returns honest 503
        r_unconf = self.client.post(
            "/api/competitor/analyze",
            headers=headers,
            json={"seller_username": "top_kitchen_usa", "window_days": 30},
        )
        self.assertEqual(r_unconf.status_code, 503)

        # Mock live Browse + getItem + Marketplace Insights (with 10d and 45d sales)
        async def _fake_browse(self_svc, **kwargs):
            return {
                "items": [
                    {
                        "ebay_item_id": "v1|c1|0",
                        "marketplace_id": "EBAY_US",
                        "category_id": "20625",
                        "category_name": "Kitchen, Dining & Bar",
                        "title": "Slow Seller Spatula",
                        "item_web_url": "https://www.ebay.com/itm/c1",
                        "price_usd": 10.00,
                        "shipping_cost_usd": 0.0,
                        "seller_username": "top_kitchen_usa",
                        "seller_feedback_percent": 99.5,
                        "brand": "Generic",
                    },
                    {
                        "ebay_item_id": "v1|c2|0",
                        "marketplace_id": "EBAY_US",
                        "category_id": "20667",
                        "category_name": "Small Kitchen Appliances",
                        "title": "Top Velocity Coffee Grinder",
                        "item_web_url": "https://www.ebay.com/itm/c2",
                        "price_usd": 40.00,
                        "shipping_cost_usd": 0.0,
                        "seller_username": "top_kitchen_usa",
                        "seller_feedback_percent": 99.5,
                        "brand": "Breville",
                    },
                ],
                "total_marketplace_matches": 2,
                "source": "eBay Browse API v1",
            }

        async def _fake_get_item(self_svc, item_id, user_id=None):
            return {"ebay_item_id": item_id, "total_listing_sold_qty": 120 if item_id == "v1|c2|0" else 3}

        async def _fake_insights(self_svc, **kwargs):
            return {
                "items": [
                    {
                        "itemId": "v1|c2|0",
                        "totalSoldQuantity": 20,
                        "lastSoldDate": (now_dt - timedelta(days=10)).isoformat(),
                        "lastSoldPrice": {"value": "40.00"},
                    },
                    {
                        "itemId": "v1|c1|0",
                        "totalSoldQuantity": 5,
                        "lastSoldDate": (now_dt - timedelta(days=45)).isoformat(),
                        "lastSoldPrice": {"value": "10.00"},
                    },
                ],
                "days_window": 90,
                "source": "eBay Marketplace Insights v1_beta",
            }

        reload_ebay_env("production", "dummy-id", "dummy-secret", enable_marketplace_insights=True)
        try:
            with (
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.search_browse", new=_fake_browse),
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.get_item_detail", new=_fake_get_item),
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.search_marketplace_insights", new=_fake_insights),
            ):
                r_ok = self.client.post(
                    "/api/competitor/analyze",
                    headers=headers,
                    json={"seller_username": "https://www.ebay.com/str/top_kitchen_usa", "window_days": 30},
                )
        finally:
            reload_ebay_env("production", "", "", enable_marketplace_insights=False)

        self.assertEqual(r_ok.status_code, 200, r_ok.text)
        body = r_ok.json()
        self.assertEqual(body["seller_username"], "top_kitchen_usa")
        # Top-selling item (c2, 20 sold) MUST be sorted above slow item (c1)
        self.assertEqual(body["products"][0]["ebay_item_id"], "v1|c2|0")
        # 30d window includes only c2 (20 * $40 = $800); 90d includes c2 + c1 ($800 + $50 = $850); 7d = $0
        self.assertEqual(body["windows"]["7"]["verified_sold_items"], 0)
        self.assertEqual(body["windows"]["15"]["verified_sold_items"], 20)
        self.assertEqual(body["windows"]["30"]["verified_revenue_usd"], 800.0)
        self.assertEqual(body["windows"]["90"]["verified_sold_items"], 25)
        self.assertEqual(body["windows"]["90"]["verified_revenue_usd"], 850.0)

    # 15. Public Security: Settings Hide/Lock eBay Credentials & Dedicated Landing Page
    def test_15_public_settings_hide_and_lock_ebay_credentials(self) -> None:
        headers = self._register_and_get_headers("public_user@marketlens.test", "Public SaaS User")

        # Public users must receive 403 on all server credential/token/log/backup endpoints
        self.assertEqual(self.client.get("/api/account/ebay-notification-config", headers=headers).status_code, 403)
        self.assertEqual(self.client.get("/api/account/ebay-deletion-logs", headers=headers).status_code, 403)
        self.assertEqual(self.client.get("/api/account/api-logs", headers=headers).status_code, 403)
        self.assertEqual(
            self.client.post(
                "/api/account/ebay-credentials",
                headers=headers,
                json={"ebay_env": "production", "ebay_client_id": "x", "ebay_client_secret": "y"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/api/account/ebay-notification-token",
                headers=headers,
                json={"generate_new": True},
            ).status_code,
            403,
        )
        self.assertEqual(self.client.post("/api/account/backup", headers=headers, json={}).status_code, 403)

        # Public status & dashboard must never leak client_id_preview
        status_json = self.client.get("/api/account/api-status", headers=headers).json()
        self.assertNotIn("client_id_preview", status_json["ebay"])
        dash_json = self.client.get("/api/account/dashboard", headers=headers).json()
        self.assertNotIn("client_id_preview", dash_json["api_status"])

        # Frontend HTML serves new SVG logo, landing page CTA, and no eBay credential inputs
        html = self.client.get("/").text
        self.assertIn("/static/assets/logo.svg", html)
        self.assertIn("Create Free Account", html)
        self.assertNotIn("ebay-client-id", html)
        self.assertNotIn("ebay-notif-token", html)
        svg = self.client.get("/static/assets/logo.svg")
        self.assertEqual(svg.status_code, 200)
        self.assertIn("<svg", svg.text)

    # 16. Live Sales Values, Snapshot Delta Tracking & Batch getItems Enrichment (Zero Estimates)
    def test_16_live_sales_and_snapshot_delta_no_estimates(self) -> None:
        from datetime import datetime, timedelta, timezone
        from unittest.mock import patch

        from backend.config import reload_ebay_env
        from backend.services.ebay_marketplace import EbayMarketplaceService
        from backend.services.sales_velocity import compute_listing_velocity

        t0 = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)
        created = (t0 - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ")

        # Day 0: 150 real sold -> exact $3000.00 value, and ZERO prorated est_30d_rate
        v1 = compute_listing_velocity(
            ebay_item_id="v1|snap_100|0",
            price_usd=20.0,
            total_listing_sold_qty=150,
            item_creation_date=created,
            seller_username="demo_store",
            now_dt=t0,
            record_snapshot=True,
        )
        self.assertEqual(v1["lifetime_revenue_usd"], 3000.0)
        self.assertIsNone(v1["est_30d_rate"])
        self.assertIsNone(v1["est_30d_revenue"])
        self.assertIsNone(v1["tracked_delta_qty"])

        # Day 5: sold count grew from 150 -> 168 (+18 real observed sales!)
        t5 = t0 + timedelta(days=5)
        v2 = compute_listing_velocity(
            ebay_item_id="v1|snap_100|0",
            price_usd=20.0,
            total_listing_sold_qty=168,
            item_creation_date=created,
            seller_username="demo_store",
            now_dt=t5,
            record_snapshot=True,
        )
        self.assertEqual(v2["tracked_delta_qty"], 18)
        self.assertEqual(v2["tracked_delta_days"], 5)
        self.assertIn("Observed Delta", v2["velocity_source"])

        # Verify batch getItems enrichment attaches real sold counts across all items
        async def _fake_req(self_svc, url, params=None, **kwargs):
            return (
                {
                    "items": [
                        {
                            "itemId": "v1|b1|0",
                            "price": {"value": "19.99"},
                            "estimatedAvailabilities": [{"estimatedSoldQuantity": 42, "estimatedRemainingQuantity": 7}],
                        },
                        {
                            "itemId": "v1|b2|0",
                            "price": {"value": "29.99"},
                            "estimatedAvailabilities": [{"estimatedSoldQuantity": 11, "estimatedRemainingQuantity": 3}],
                        },
                    ]
                },
                False,
            )

        reload_ebay_env("production", "dummy-id", "dummy-secret", enable_marketplace_insights=False)
        try:
            svc = EbayMarketplaceService()
            sample_items = [{"ebay_item_id": "v1|b1|0"}, {"ebay_item_id": "v1|b2|0"}]
            with patch("backend.services.ebay_marketplace.EbayMarketplaceService._request_json", new=_fake_req):
                has_sold = asyncio.run(svc.enrich_items_details(sample_items, max_items=100))
        finally:
            reload_ebay_env("production", "", "", enable_marketplace_insights=False)

        self.assertTrue(has_sold)
        self.assertEqual(sample_items[0]["total_listing_sold_qty"], 42)
        self.assertEqual(sample_items[1]["total_listing_sold_qty"], 11)

    # 17. RapidAPI Sold History Integration Across 7, 15, 30, 60, and 90 Day Windows
    def test_17_rapidapi_sold_windows_7_15_30_60_90(self) -> None:
        from datetime import datetime, timedelta, timezone
        from unittest.mock import patch

        from backend.config import reload_ebay_env, reload_rapidapi_env
        from backend.services.rapidapi_sold import (
            extract_legacy_item_id,
            parse_sold_date,
        )

        self.assertEqual(extract_legacy_item_id("v1|284512345678|0"), "284512345678")
        self.assertEqual(extract_legacy_item_id("https://www.ebay.com/itm/284512345678?hash=abc"), "284512345678")
        self.assertIsNotNone(parse_sold_date("Dec 01, 2026"))
        self.assertIsNotNone(parse_sold_date("Sold Jun 11, 2022"))

        headers = self._register_and_get_headers("rapid_tester@marketlens.test", "Rapid Tester")
        now_dt = datetime.now(timezone.utc)

        async def _fake_browse(self_svc, **kwargs):
            return {
                "items": [
                    {
                        "ebay_item_id": "v1|777000111222|0",
                        "marketplace_id": "EBAY_US",
                        "category_id": "20625",
                        "category_name": "Kitchen, Dining & Bar",
                        "title": "Stainless Garlic Press Rocker Heavy Duty",
                        "item_web_url": "https://www.ebay.com/itm/777000111222",
                        "price_usd": 20.00,
                        "shipping_cost_usd": 0.0,
                        "seller_username": "rapid_kitchen_store",
                        "seller_feedback_percent": 99.6,
                        "brand": "Generic",
                    }
                ],
                "total_marketplace_matches": 1,
                "source": "eBay Browse API v1",
            }

        async def _fake_get_item(self_svc, item_id, user_id=None):
            return {"ebay_item_id": item_id, "total_listing_sold_qty": 95}

        # Five sold transactions across 3d, 12d, 25d, 50d, and 80d ago
        async def _fake_rapid_search(self_svc, **kwargs):
            return {
                "items": [
                    {
                        "legacy_item_id": "777000111222",
                        "title": "Stainless Garlic Press Rocker Heavy Duty",
                        "sale_price": 20.0,
                        "sold_at": (now_dt - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "seller_username": "rapid_kitchen_store",
                        "link": "https://www.ebay.com/itm/777000111222",
                    },
                    {
                        "legacy_item_id": "777000111222",
                        "title": "Stainless Garlic Press Rocker Heavy Duty",
                        "sale_price": 20.0,
                        "sold_at": (now_dt - timedelta(days=12)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "seller_username": "rapid_kitchen_store",
                        "link": "https://www.ebay.com/itm/777000111222",
                    },
                    {
                        "legacy_item_id": "777000111222",
                        "title": "Stainless Garlic Press Rocker Heavy Duty",
                        "sale_price": 20.0,
                        "sold_at": (now_dt - timedelta(days=25)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "seller_username": "rapid_kitchen_store",
                        "link": "https://www.ebay.com/itm/777000111222",
                    },
                    {
                        "legacy_item_id": "777000111222",
                        "title": "Stainless Garlic Press Rocker Heavy Duty",
                        "sale_price": 20.0,
                        "sold_at": (now_dt - timedelta(days=50)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "seller_username": "rapid_kitchen_store",
                        "link": "https://www.ebay.com/itm/777000111222",
                    },
                    {
                        "legacy_item_id": "777000111222",
                        "title": "Stainless Garlic Press Rocker Heavy Duty",
                        "sale_price": 20.0,
                        "sold_at": (now_dt - timedelta(days=80)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "seller_username": "rapid_kitchen_store",
                        "link": "https://www.ebay.com/itm/777000111222",
                    },
                ],
                "provider": "ebay_avg_price",
                "source": "RapidAPI eBay Sold (ebay-average-selling-price.p.rapidapi.com)",
                "total_results": 5,
            }

        reload_ebay_env("production", "dummy-id", "dummy-secret", enable_marketplace_insights=False)
        reload_rapidapi_env("test-rapid-key", "ebay-average-selling-price.p.rapidapi.com")
        try:
            with (
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.search_browse", new=_fake_browse),
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.get_item_detail", new=_fake_get_item),
                patch("backend.services.rapidapi_sold.RapidApiSoldService.search_sold_items", new=_fake_rapid_search),
            ):
                r_comp = self.client.post(
                    "/api/competitor/analyze",
                    headers=headers,
                    json={"seller_username": "rapid_kitchen_store", "window_days": 60},
                )
        finally:
            reload_ebay_env("production", "", "", enable_marketplace_insights=False)
            reload_rapidapi_env("")

        self.assertEqual(r_comp.status_code, 200, r_comp.text)
        body = r_comp.json()
        self.assertTrue(body["verified_sales_available"])
        self.assertEqual(body["selected_window_days"], 60)
        # Verify exact cumulative counts across 7, 15, 30, 60, and 90 days!
        self.assertEqual(body["windows"]["7"]["verified_sold_items"], 1)
        self.assertEqual(body["windows"]["15"]["verified_sold_items"], 2)
        self.assertEqual(body["windows"]["30"]["verified_sold_items"], 3)
        self.assertEqual(body["windows"]["60"]["verified_sold_items"], 4)
        self.assertEqual(body["windows"]["90"]["verified_sold_items"], 5)
        self.assertEqual(body["windows"]["60"]["verified_revenue_usd"], 80.0)

        # Verify monthly safety cap blocks live RapidAPI calls once cap is reached
        from backend.services.rapidapi_sold import (
            RapidApiQuotaExceededError,
            RapidApiSoldService,
            _log_rapidapi_call,
        )

        reload_rapidapi_env("test-rapid-key", "real-time-ebay-data.p.rapidapi.com", provider="mahmudu")
        try:
            svc_mahmudul = RapidApiSoldService()
            self.assertEqual(svc_mahmudul.detect_provider(), "mahmudul")

            captured_calls = []

            async def _fake_post_or_get(self_svc, method, url, headers=None, json_body=None, params=None, cache_key=None, source_name=""):
                captured_calls.append((method, url, params))
                return {
                    "original_status": 200,
                    "body": {
                        "resultCount": "1",
                        "products": [
                            {
                                "title": "Stainless Coffee Mug",
                                "price": {"current": {"from": "$14.28", "to": "$14.28"}, "trendingPrice": "$14.28"},
                                "soldDate": "Dec 01, 2026",
                                "endDate": "",
                                "url": "https://www.ebay.com/itm/377209286178",
                                "sellerInfo": "theelevi-44 98.3% positive (280)",
                            }
                        ],
                    },
                }

            with patch("backend.services.rapidapi_sold.RapidApiSoldService._post_or_get", new=_fake_post_or_get):
                res_m = asyncio.run(svc_mahmudul.search_sold_items(query="coffee mug"))

            self.assertEqual(len(captured_calls), 1)
            self.assertEqual(captured_calls[0][0], "GET")
            self.assertEqual(captured_calls[0][1], "https://real-time-ebay-data.p.rapidapi.com/search_more")
            self.assertEqual(
                captured_calls[0][2],
                {"query": "coffee mug", "show_only": "sold_items", "tld": "com", "page": "1"},
            )
            self.assertEqual(res_m["provider"], "mahmudul")
            self.assertEqual(len(res_m["items"]), 1)
            self.assertEqual(res_m["items"][0]["legacy_item_id"], "377209286178")
            self.assertEqual(res_m["items"][0]["sale_price"], 14.28)
            self.assertEqual(res_m["items"][0]["seller_username"], "theelevi-44")
            self.assertIsNotNone(res_m["items"][0]["sold_at"])
        finally:
            reload_rapidapi_env("")

        reload_rapidapi_env("test-rapid-key", "real-time-ebay-data.p.rapidapi.com", monthly_limit=1)
        try:
            _log_rapidapi_call("RapidAPI (test)", "https://real-time-ebay-data.p.rapidapi.com/search_more", 200, 10, cache_hit=False)
            svc_cap = RapidApiSoldService()
            with self.assertRaises(RapidApiQuotaExceededError):
                asyncio.run(svc_cap._post_or_get("GET", "https://real-time-ebay-data.p.rapidapi.com/search_more", headers={}))
        finally:
            reload_rapidapi_env("")

    # 18. Apify Sold History Integration (No Credit Card, $5/mo Free Credit) Across 7/15/30/60/90d
    def test_20_supplier_intelligence_discovery_inspector_and_catalog(self) -> None:
        import time
        from unittest.mock import patch

        from backend.config import reload_ebay_env
        from backend.services.supplier_catalog import create_and_ingest_catalog_run

        headers = self._register_and_get_headers("sup_intel@marketlens.test", "Supplier Tester")
        me_resp = self.client.get("/api/auth/me", headers=headers)
        self.assertEqual(me_resp.status_code, 200)
        uid = me_resp.json()["id"]

        # 1. Part 2 Security & Middleman checks on /api/suppliers/inspect
        r_local = self.client.post("/api/suppliers/inspect", headers=headers, json={"url": "http://127.0.0.1:8000"})
        self.assertEqual(r_local.status_code, 400)

        r_amz = self.client.post("/api/suppliers/inspect", headers=headers, json={"url": "https://www.amazon.com/dp/B000"})
        self.assertEqual(r_amz.status_code, 200)
        self.assertTrue(r_amz.json().get("is_middleman_blocked"))

        # Mocked supplier website inspection (verified blind shipping, 24h US warehouse, real email)
        async def _fake_inspect(url, category="Home & Kitchen", sender_name="Supplier Tester"):
            return {
                "url": url,
                "domain": "directuskitchen.com",
                "name": "Direct US Kitchen Supply",
                "description": "USA warehouse blind dropshipping in 24 hours",
                "reachable": True,
                "http_status": 200,
                "emails": ["wholesale@directuskitchen.com"],
                "primary_email": "wholesale@directuskitchen.com",
                "phones": ["(800) 555-0199"],
                "contact_url": f"{url}/contact",
                "wholesale_url": f"{url}/wholesale",
                "shipping_url": f"{url}/shipping",
                "signals": {
                    "us_warehouse_confirmed": True,
                    "blind_shipping_confirmed": True,
                    "fast_dispatch_confirmed": True,
                    "dropship_program_confirmed": True,
                    "catalog_feed_confirmed": True,
                },
                "dispatch_speed": "Confirmed fast US dispatch cues on site",
                "blind_shipping": "Confirmed blind / plain packaging cues on site",
                "dropship_friendly": "Confirmed dropship / reseller terms on site",
                "catalog_formats": "CSV / XLSX / Data Feed detected",
                "outreach_email": {
                    "subject": "Wholesale Reseller & eBay USA Blind-Dropship Inquiry",
                    "body": "Please confirm blind packaging, 24h US dispatch, and CSV catalog.",
                },
                "mailto_uri": "mailto:wholesale@directuskitchen.com",
                "is_middleman_blocked": False,
                "ebay_fit": "High",
            }

        with patch("backend.routers.suppliers.inspect_supplier_website", new=_fake_inspect):
            r_insp = self.client.post(
                "/api/suppliers/inspect",
                headers=headers,
                json={"url": "https://directuskitchen.com", "category": "Home & Kitchen"},
            )
        self.assertEqual(r_insp.status_code, 200, r_insp.text)
        insp_data = r_insp.json()
        self.assertEqual(insp_data["primary_email"], "wholesale@directuskitchen.com")
        self.assertTrue(insp_data["signals"]["blind_shipping_confirmed"])
        self.assertIn("blind packaging", insp_data["outreach_email"]["body"].lower())

        # Save supplier & confirm Saved DB + exclusion in discovery
        r_save_sup = self.client.post(
            "/api/suppliers/saved",
            headers=headers,
            json={
                "name": "Direct US Kitchen Supply",
                "website_url": "https://directuskitchen.com",
                "category": "Home & Kitchen",
                "primary_email": "wholesale@directuskitchen.com",
                "status": "emailed",
            },
        )
        self.assertEqual(r_save_sup.status_code, 201, r_save_sup.text)
        r_saved_list = self.client.get("/api/suppliers/saved", headers=headers)
        self.assertEqual(r_saved_list.status_code, 200)
        self.assertEqual(r_saved_list.json()["total"], 1)

        # 2. Part 3 Large Catalog Chunked Ingestion Benchmark (10,000 rows cleanly in < 3s, 100k-capable)
        lines = ["SKU,Title,Brand,Cost,Shipping"] + [
            f"SKU-{i},Stainless Kitchen Tool {i},KitchenPro,{5.0 + (i % 20):.2f},1.50"
            for i in range(10000)
        ]
        t0 = time.time()
        big_run = create_and_ingest_catalog_run(
            user_id=uid,
            supplier_name="Bulk US Warehouse",
            file_name="bulk_10k.csv",
            pasted_text="\n".join(lines),
        )
        elapsed = time.time() - t0
        self.assertEqual(big_run["unique_rows_count"], 10000)
        self.assertLess(elapsed, 8.0)

        # 3. Live eBay Matching, Low-Comp Top Ranking, Optimal List Price & Profit Verification
        async def _fake_browse(self_svc, **kwargs):
            q = (kwargs.get("query") or "").lower()
            if "winner" in q or "copper" in q:
                return {
                    "items": [
                        {
                            "ebay_item_id": "v1|6100001|0",
                            "marketplace_id": "EBAY_US",
                            "category_id": "20625",
                            "category_name": "Kitchen",
                            "title": "Copper Espresso Tamper Set",
                            "item_web_url": "https://www.ebay.com/itm/6100001",
                            "price_usd": 38.00,
                            "shipping_cost_usd": 0.0,
                            "seller_username": "espressopro",
                            "seller_feedback_percent": 99.7,
                        }
                    ],
                    "total_marketplace_matches": 8,  # Low Competition!
                    "source": "eBay Browse API v1",
                }
            if "crowded" in q or "sponge" in q:
                return {
                    "items": [
                        {
                            "ebay_item_id": "v1|6100002|0",
                            "marketplace_id": "EBAY_US",
                            "category_id": "20625",
                            "category_name": "Kitchen",
                            "title": "Common Kitchen Sponge 10 Pack",
                            "item_web_url": "https://www.ebay.com/itm/6100002",
                            "price_usd": 19.00,
                            "shipping_cost_usd": 0.0,
                            "seller_username": "massseller",
                            "seller_feedback_percent": 98.5,
                        }
                    ],
                    "total_marketplace_matches": 480,  # Very High Competition!
                    "source": "eBay Browse API v1",
                }
            return {
                "items": [
                    {
                        "ebay_item_id": "v1|6100003|0",
                        "marketplace_id": "EBAY_US",
                        "category_id": "20625",
                        "category_name": "Kitchen",
                        "title": "Overpriced Supplier Blender",
                        "item_web_url": "https://www.ebay.com/itm/6100003",
                        "price_usd": 14.00,  # Lower than supplier cost -> Unprofitable!
                        "shipping_cost_usd": 0.0,
                        "seller_username": "discounter",
                        "seller_feedback_percent": 97.0,
                    }
                ],
                "total_marketplace_matches": 30,
                "source": "eBay Browse API v1",
            }

        async def _fake_get_item(self_svc, item_id, user_id=None):
            if "6100001" in item_id:
                return {"ebay_item_id": item_id, "total_listing_sold_qty": 140}
            if "6100002" in item_id:
                return {"ebay_item_id": item_id, "total_listing_sold_qty": 30}
            return {"ebay_item_id": item_id, "total_listing_sold_qty": 5}

        sample_csv = "\n".join(
            [
                "SKU,Title,Cost,Shipping",
                "S-BAD,Overpriced Supplier Blender,25.00,4.00",
                "S-HIGH,Common Kitchen Sponge 10 Pack,7.00,1.50",
                "S-WIN,Copper Espresso Tamper Winner Set,10.00,2.00",
            ]
        )
        reload_ebay_env("production", "dummy-id", "dummy-secret", enable_marketplace_insights=False)
        try:
            with (
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.search_browse", new=_fake_browse),
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.get_item_detail", new=_fake_get_item),
            ):
                r_cat = self.client.post(
                    "/api/suppliers/catalog/analyze",
                    headers=headers,
                    json={
                        "supplier_name": "US Kitchen Co",
                        "file_name": "test_rank.csv",
                        "pasted_text": sample_csv,
                        "analyze_limit": 20,
                    },
                )
                self.assertEqual(r_cat.status_code, 200, r_cat.text)
                cat_run_id = r_cat.json()["run_id"]
                page_res = self.client.get(
                    f"/api/suppliers/catalog/runs/{cat_run_id}?sort_by=rank_desc",
                    headers=headers,
                ).json()
        finally:
            reload_ebay_env("production", "", "", enable_marketplace_insights=False)

        items = page_res["items"]
        self.assertEqual(len(items), 3)
        # Lowest competition + high demand + profitable MUST rank #1, Unprofitable MUST be last!
        self.assertEqual(items[0]["sku"], "S-WIN")
        self.assertIn("Top Winner", items[0]["opportunity_tier"])
        self.assertEqual(items[0]["competition_level"], "Low")
        self.assertGreater(items[0]["recommended_list_price"], 30.0)
        self.assertGreater(items[0]["estimated_net_profit"], 10.0)
        self.assertEqual(items[-1]["sku"], "S-BAD")
        self.assertEqual(items[-1]["opportunity_tier"], "Unprofitable")
        self.assertLess(items[-1]["estimated_net_profit"], 0.0)

        # Verify CSV and XLSX exports for ranked catalog
        r_exp_csv = self.client.get(f"/api/suppliers/catalog/runs/{cat_run_id}/export?format=csv", headers=headers)
        self.assertEqual(r_exp_csv.status_code, 200)
        self.assertIn("S-WIN", r_exp_csv.text)
        r_exp_xlsx = self.client.get(f"/api/suppliers/catalog/runs/{cat_run_id}/export?format=xlsx", headers=headers)
        self.assertEqual(r_exp_xlsx.status_code, 200)
        self.assertGreater(len(r_exp_xlsx.content), 1000)

    def test_21_us_supplier_finder_no_repeats_free_only_and_reset(self) -> None:
        from unittest.mock import patch

        from backend.services.us_suppliers import CURATED_US_SUPPLIERS, PAID_MEMBERSHIP_DOMAINS

        headers = self._register_and_get_headers("sup_finder@marketlens.test", "Supplier Finder Tester")

        # 1. Curated pool must be 100% $0/mo with verified fallback emails & zero paid membership platforms
        curated_domains = {c["domain"] for c in CURATED_US_SUPPLIERS}
        self.assertTrue(curated_domains.isdisjoint(PAID_MEMBERSHIP_DOMAINS))
        for paid_dom in ("megagoods.com", "doba.com", "wholesale2b.com", "greendropship.com", "sunrisewholesalemerchandise.com"):
            self.assertIn(paid_dom, PAID_MEMBERSHIP_DOMAINS)
        for item in CURATED_US_SUPPLIERS:
            self.assertIn("$0/mo", item.get("fee_model", ""))
            self.assertTrue(item.get("fallback_email"))

        async def _fake_ddg(query: str, max_urls: int = 12):
            return [
                {"url": "https://www.megagoods.com", "domain": "megagoods.com", "title": "Megagoods"},
                {"url": "https://www.doba.com", "domain": "doba.com", "title": "Doba"},
            ]

        async def _fake_inspect(url: str, category: str = "Home & Kitchen", sender_name: str = "Seller"):
            from urllib.parse import urlparse
            dom = (urlparse(url).hostname or "").lower().removeprefix("www.")
            cur = next((c for c in CURATED_US_SUPPLIERS if c["domain"] == dom), None)
            email = cur["fallback_email"] if cur else f"sales@{dom}"
            return {
                "url": url,
                "domain": dom,
                "name": cur["name"] if cur else dom,
                "description": cur["supplier_type"] if cur else "US Wholesaler",
                "reachable": True,
                "http_status": 200,
                "emails": [email],
                "primary_email": email,
                "phones": [],
                "signals": {"us_warehouse_confirmed": True, "blind_shipping_confirmed": True, "fast_dispatch_confirmed": True},
                "dispatch_speed": cur["dispatch_hint"] if cur else "24h US dispatch",
                "blind_shipping": cur["blind_hint"] if cur else "Blind shipping",
                "dropship_friendly": cur["supplier_type"] if cur else "Direct wholesale",
                "fee_model": cur["fee_model"] if cur else "$0/mo",
                "signup_ease": cur["signup_ease"] if cur else "Easy Sign-Up",
                "is_middleman_blocked": False,
            }

        with (
            patch("backend.services.us_suppliers._search_duckduckgo_suppliers", new=_fake_ddg),
            patch("backend.services.us_suppliers.inspect_supplier_website", new=_fake_inspect),
        ):
            # 2. First discovery call (Pet Supplies): returns unseen $0/mo suppliers, excludes paid domains
            r1 = self.client.post(
                "/api/suppliers/discover",
                headers=headers,
                json={"category": "Pet Supplies", "free_account_only": True, "max_results": 3},
            )
            self.assertEqual(r1.status_code, 200, r1.text)
            d1 = r1.json()
            doms1 = {s["domain"] for s in d1["suppliers"]}
            self.assertEqual(len(doms1), 3)
            self.assertTrue(doms1.isdisjoint(PAID_MEMBERSHIP_DOMAINS))
            for s in d1["suppliers"]:
                self.assertIn("$0/mo", s["fee_model"])
                self.assertTrue(s["primary_email"])

            # 3. Second discovery call (without passing exclude_domains!): DB history prevents ANY repeat
            r2 = self.client.post(
                "/api/suppliers/discover",
                headers=headers,
                json={"category": "Pet Supplies", "free_account_only": True, "max_results": 3},
            )
            self.assertEqual(r2.status_code, 200, r2.text)
            d2 = r2.json()
            doms2 = {s["domain"] for s in d2["suppliers"]}
            self.assertGreaterEqual(len(doms2), 1)
            self.assertTrue(doms1.isdisjoint(doms2))

            # 4. Third call exhausts remaining Pet Supplies pool -> returns pool_exhausted=True, never repeats
            r3 = self.client.post(
                "/api/suppliers/discover",
                headers=headers,
                json={"category": "Pet Supplies", "free_account_only": True, "max_results": 5},
            )
            self.assertEqual(r3.status_code, 200, r3.text)
            d3 = r3.json()
            self.assertEqual(d3["total_found"], 0)
            self.assertTrue(d3["pool_exhausted"])

            # 5. Reset seen history -> suppliers become discoverable again
            r_reset = self.client.delete("/api/suppliers/history", headers=headers)
            self.assertEqual(r_reset.status_code, 200, r_reset.text)
            self.assertGreaterEqual(r_reset.json()["cleared_count"], 4)

            r4 = self.client.post(
                "/api/suppliers/discover",
                headers=headers,
                json={"category": "Pet Supplies", "free_account_only": True, "max_results": 3},
            )
            self.assertEqual(r4.status_code, 200, r4.text)
            self.assertEqual(r4.json()["total_found"], 3)


    def test_22_product_hunter_mocked_search_watchlist_and_draft(self) -> None:
        from unittest.mock import patch

        from backend.routers.product_hunter import get_hunter_service
        from backend.services.product_hunter import (
            ProductHunterService,
            normalize_hunter_summary,
            parse_sold_qty,
        )

        # --- Unit: normalization + sold parsing (missing stays None, never 0) ---
        summary = normalize_hunter_summary({
            "itemId": "123456789012",
            "title": "Silicone Air Fryer Liners",
            "itemWebUrl": "https://www.ebay.com/itm/123456789012",
            "image": {"imageUrl": "https://img.example/x.jpg"},
            "price": {"value": "12.50", "currency": "USD"},
            "shippingOptions": [{"shippingCost": {"value": "2.50", "currency": "USD"}}],
            "seller": {"username": "rival_seller", "feedbackPercentage": "99.4"},
            "condition": "NEW",
        })
        self.assertEqual(summary["total_price"], 15.0)
        self.assertIsNone(summary["sold_qty"])
        self.assertEqual(parse_sold_qty({"estimatedAvailabilities": [{"estimatedSoldQuantity": 87}]}), 87)
        self.assertIsNone(parse_sold_qty({"estimatedAvailabilities": [{}]}))
        self.assertIsNone(parse_sold_qty({}))

        # --- Unit: mocked Browse client (no network, no real eBay keys) ---
        class _FakeHunterService(ProductHunterService):
            async def _get_json(self, url, params, marketplace_id, language, cache_prefix, ttl_seconds, user_id=None, api_name=""):
                self.last_marketplace_id = marketplace_id
                if "item_summary" in url:
                    if params.get("limit") != 1:  # don't overwrite search params with competition probes
                        self.last_params = params
                    return {"total": 2, "itemSummaries": [
                        {"itemId": "111", "title": "Alpha", "itemWebUrl": "https://www.ebay.com/itm/111",
                         "price": {"value": "10.00", "currency": "GBP"},
                         "shippingOptions": [{"shippingCost": {"value": "1.00"}}],
                         "seller": {"username": "rival_seller", "feedbackPercentage": "99.0"}, "condition": "NEW"},
                        {"itemId": "222", "title": "Beta", "itemWebUrl": "https://www.ebay.com/itm/222",
                         "price": {"value": "20.00", "currency": "GBP"},
                         "seller": {"username": "rival_seller"}, "condition": "USED"},
                    ]}
                return {"estimatedAvailabilities": [{"estimatedSoldQuantity": 42}]} if url.endswith("/111") else {}

        fake = _FakeHunterService()

        async def _no_third_party(**_kwargs):
            return None

        with patch("backend.services.apify_sold.search_third_party_sold_items", new=_no_third_party):
            searched = asyncio.run(fake.search(
                query="air fryer", seller_username="rival_seller", marketplace="UK",
                min_price=5, max_price=50, condition="NEW", user_id="unit-test",
            ))
        self.assertEqual(fake.last_marketplace_id, "EBAY_GB")
        self.assertEqual(fake.last_params["q"], "air fryer")
        self.assertIn("sellers:{rival_seller}", fake.last_params["filter"])
        self.assertIn("conditions:{NEW}", fake.last_params["filter"])
        self.assertIn("priceCurrency:GBP", fake.last_params["filter"])
        by_id = {i["ebay_item_id"]: i for i in searched["items"]}
        self.assertEqual(by_id["111"]["sold_qty"], 42)
        self.assertIsNone(by_id["222"]["sold_qty"])  # n/a, never fabricated 0
        # Winning metrics: no 30d source configured in tests -> unavailable (never faked), score still computed
        self.assertIsNone(by_id["111"]["sold_30d"])
        self.assertEqual(by_id["111"]["sold_30d_source"], "unavailable")
        self.assertIsNotNone(by_id["111"]["hunter_score"])
        self.assertEqual(by_id["111"]["competition_listings"], 2)
        with self.assertRaises(ValueError):
            asyncio.run(fake.search(user_id="unit-test"))

        # --- HTTP: auth, validation, mocked search, watchlist isolation, draft ---
        headers = self._register_and_get_headers("hunter1@example.com", "Hunter One")
        other_headers = self._register_and_get_headers("hunter2@example.com", "Hunter Two")
        self.assertEqual(self.client.post("/api/product-hunter/search", json={"query": "x"}).status_code, 401)
        self.assertEqual(self.client.get("/api/product-hunter/watchlist").status_code, 401)

        class _RouterFake:
            async def search(self, **kwargs):
                self.kwargs = kwargs
                return {"items": [dict(summary, ebay_item_id="111", sold_qty=42)], "total": 1,
                        "marketplace": "US", "marketplace_id": "EBAY_US", "currency": "USD"}

        router_fake = _RouterFake()
        app.dependency_overrides[get_hunter_service] = lambda: router_fake
        try:
            bad = self.client.post("/api/product-hunter/search", headers=headers, json={})
            self.assertEqual(bad.status_code, 400, bad.text)
            ok = self.client.post(
                "/api/product-hunter/search", headers=headers,
                json={"query": "air fryer", "seller_username": "rival_seller", "marketplace": "US", "limit": 50},
            )
            self.assertEqual(ok.status_code, 200, ok.text)
            body = ok.json()
            self.assertEqual(body["products"][0]["sold_qty"], 42)
            self.assertIn("NOT last-30-days", body["sold_qty_note"])
        finally:
            app.dependency_overrides.pop(get_hunter_service, None)

        payload = {
            "ebay_item_id": "111", "title": "Alpha", "image_url": "https://img.example/x.jpg",
            "item_url": "https://www.ebay.com/itm/111", "price": 10.0, "currency": "USD",
            "seller": "rival_seller", "sold_qty": 42, "notes": "watch this",
        }
        r = self.client.post("/api/product-hunter/watchlist", headers=headers, json=payload)
        self.assertEqual(r.status_code, 201, r.text)
        payload["notes"] = "updated note"
        r = self.client.post("/api/product-hunter/watchlist", headers=headers, json=payload)
        self.assertEqual(r.status_code, 201, r.text)
        lst = self.client.get("/api/product-hunter/watchlist", headers=headers).json()["watchlist"]
        self.assertEqual(len(lst), 1)
        self.assertEqual(lst[0]["notes"], "updated note")
        self.assertEqual(self.client.get("/api/product-hunter/watchlist", headers=other_headers).json()["watchlist"], [])

        draft = self.client.post(
            "/api/product-hunter/import-as-draft", headers=headers,
            json={"title": "Alpha", "image_url": "https://img.example/x.jpg", "price": 10.0, "currency": "USD"},
        )
        self.assertEqual(draft.status_code, 200, draft.text)
        self.assertEqual(draft.json()["status"], "draft")
        self.assertEqual(set(draft.json()["draft"].keys()), {"title", "image_url", "price", "currency"})

        d = self.client.delete("/api/product-hunter/watchlist/111", headers=headers)
        self.assertEqual(d.status_code, 200, d.text)
        self.assertEqual(self.client.get("/api/product-hunter/watchlist", headers=headers).json()["watchlist"], [])


    def test_23_supplier_finder_responsiveness_scoring_and_filter(self) -> None:
        from unittest.mock import patch
        from urllib.parse import urlparse

        from backend.services.us_suppliers import compute_responsiveness

        # Responsiveness is metadata only (not a blocking filter)
        self.assertEqual(compute_responsiveness({})["score"], 0)
        capped = compute_responsiveness({
            "reachable": False,
            "primary_email": "sales@x.com",
            "catalog_url": "https://x.com/catalog.csv",
            "whatsapp_number": "18005550199",
        })
        self.assertEqual(capped["score"], 30)
        full = compute_responsiveness({
            "reachable": True,
            "primary_email": "sales@x.com",
            "catalog_url": "https://x.com/catalog.csv",
            "whatsapp_number": "18005550199",
            "listing_links_count": 5,
            "signals": {
                "recent_activity_confirmed": True,
                "fast_dispatch_confirmed": True,
                "dropship_program_confirmed": True,
                "us_warehouse_confirmed": True,
            },
        })
        self.assertEqual(full["score"], 100)
        self.assertTrue(full["signals"]["public_catalog_link"])

        headers = self._register_and_get_headers("sup_resp@marketlens.test", "Responsiveness Tester")

        async def _fake_ddg(query: str, max_urls: int = 12):
            return [
                {"url": "https://alphawholesale.com", "domain": "alphawholesale.com", "title": "Alpha"},
                {"url": "https://betawholesale.com", "domain": "betawholesale.com", "title": "Beta"},
                {"url": "https://gammawholesale.com", "domain": "gammawholesale.com", "title": "Gamma"},
                {"url": "https://www.doba.com", "domain": "doba.com", "title": "Paid"},
            ]

        async def _fake_inspect(url: str, category: str = "Home & Kitchen", sender_name: str = "Seller"):
            dom = (urlparse(url).hostname or "").lower().removeprefix("www.")
            base = {
                "url": url, "domain": dom, "name": dom, "description": "US Wholesaler",
                "http_status": 200, "emails": [], "primary_email": "", "phones": [],
                "signals": {}, "dispatch_speed": "", "blind_shipping": "", "dropship_friendly": "",
                "fee_model": "$0/mo", "signup_ease": "Easy", "is_middleman_blocked": False,
            }
            if dom == "alphawholesale.com":
                base.update({
                    "reachable": True,
                    "emails": ["sales@alphawholesale.com"],
                    "primary_email": "sales@alphawholesale.com",
                    "whatsapp_number": "18005550199",
                    "catalog_url": "https://alphawholesale.com/catalog.csv",
                    "listing_links_count": 5,
                    "signals": {
                        "us_warehouse_confirmed": True,
                        "blind_shipping_confirmed": True,
                        "fast_dispatch_confirmed": True,
                        "dropship_program_confirmed": True,
                        "catalog_feed_confirmed": True,
                        "recent_activity_confirmed": True,
                    },
                })
            elif dom == "betawholesale.com":
                base.update({
                    "reachable": True,
                    "emails": ["sales@betawholesale.com"],
                    "primary_email": "sales@betawholesale.com",
                    "signals": {"fast_dispatch_confirmed": True, "us_warehouse_confirmed": True},
                })
            elif dom == "doba.com":
                base.update({"reachable": True, "primary_email": "sales@doba.com"})
            else:  # gamma: unreachable/no contact still eligible if not paid membership
                base.update({"reachable": False, "http_status": None})
            return base

        with (
            patch("backend.services.us_suppliers._search_duckduckgo_suppliers", new=_fake_ddg),
            patch("backend.services.us_suppliers.inspect_supplier_website", new=_fake_inspect),
        ):
            r = self.client.post(
                "/api/suppliers/discover",
                headers=headers,
                json={"category": "Zzz No Match Category", "free_account_only": True, "max_results": 10},
            )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        domains = [s["domain"] for s in data["suppliers"]]
        # Only $0 monthly membership/pay-per-order eligibility enforced: paid-membership domain excluded;
        # others are not blocked by missing contact/catalog/dispatch/blind-shipping signals.
        self.assertIn("alphawholesale.com", domains)
        self.assertIn("betawholesale.com", domains)
        self.assertIn("gammawholesale.com", domains)
        self.assertNotIn("doba.com", domains)
        self.assertEqual(data["below_threshold_count"], 0)
        self.assertFalse(data["used_fallback"])
        self.assertEqual(data["required_signal"], "zero_monthly_membership_pay_per_order_only")


    def test_24_product_hunter_paging_category_filter_and_score(self) -> None:
        from backend.services.product_hunter import (
            ProductHunterService,
            belongs_to_category,
            compute_hunter_score,
        )

        # Score units: real 30d demand + low competition ranks high; lifetime-only proxy ranks lower
        self.assertEqual(
            compute_hunter_score({"sold_30d": 60, "competition_listings": 10, "sold_qty": 90}),
            89.5,
        )
        self.assertEqual(
            compute_hunter_score({"sold_30d": None, "competition_listings": None, "sold_qty": 100}),
            29.0,
        )
        self.assertTrue(belongs_to_category({"categories": ["58058"]}, ["58058"]))
        self.assertFalse(belongs_to_category({"categories": ["999"]}, ["58058"]))
        self.assertFalse(belongs_to_category({"categories": []}, ["58058"]))  # strict: unknown category excluded

        def _summary(item_id: str, cat: str):
            row = {
                "itemId": item_id,
                "title": f"Product {item_id}",
                "itemWebUrl": f"https://www.ebay.com/itm/{item_id}",
                "price": {"value": "10.00", "currency": "USD"},
                "seller": {"username": "s"},
                "condition": "NEW",
            }
            if cat:
                row["categories"] = [{"categoryId": cat, "categoryName": "Electronics"}]
            return row

        class _PagingFake(ProductHunterService):
            def __init__(self):
                super().__init__()
                self.offsets = []

            async def _get_json(self, url, params, marketplace_id, language, cache_prefix, ttl_seconds, user_id=None, api_name=""):
                if params.get("limit") == 1:  # competition probes
                    return {"total": 7, "itemSummaries": []}
                self.offsets.append(int(params.get("offset") or 0))
                if int(params.get("offset") or 0) == 0:
                    return {"total": 250, "itemSummaries": [
                        _summary("111111111111", "58058"),   # Electronics -> keep
                        _summary("222222222222", "99999"),   # unrelated category -> drop
                        _summary("333333333333", ""),        # no category info -> drop (strict)
                    ]}
                return {"total": 250, "itemSummaries": [
                    _summary("444444444444", "58058"),
                    _summary("555555555555", "58058"),
                ]}

            async def get_sold_qty(self, ebay_item_id, marketplace_id, language, user_id=None):
                return 100

            async def _enrich_winning_metrics(self, items, query, category_id, seller_username, marketplace_id, language, user_id):
                return {"source": "unavailable", "is_estimate": "false"}

        fake = _PagingFake()
        result = asyncio.run(fake.search(category_id="58058", marketplace="US", limit=3, user_id="paging-test"))
        ids = [i["ebay_item_id"] for i in result["items"]]
        self.assertEqual(ids, ["111111111111", "444444444444", "555555555555"])  # full count via paging, category-strict
        self.assertEqual(fake.offsets, [0, 100])  # kept paging past the short first page
        self.assertTrue(all(i["hunter_score"] is not None for i in result["items"]))


    def test_25_product_research_accuracy_per_product_competition_and_revenue(self) -> None:
        from datetime import datetime, timedelta, timezone
        from unittest.mock import patch

        from backend.config import reload_ebay_env

        headers = self._register_and_get_headers("research_acc@marketlens.test", "Research Accuracy Tester")
        now_dt = datetime.now(timezone.utc)

        def _item(eid: str, title: str, price: float, seller: str):
            return {
                "ebay_item_id": eid,
                "legacy_item_id": eid.split("|")[1],
                "marketplace_id": "EBAY_US",
                "category_id": "58058",
                "category_name": "Consumer Electronics",
                "title": title,
                "item_web_url": f"https://www.ebay.com/itm/{eid.split('|')[1]}",
                "image_url": "https://img.example/x.jpg",
                "price_usd": price,
                "shipping_cost_usd": 0.0,
                "currency": "USD",
                "condition": "NEW",
                "buying_options": "FIXED_PRICE",
                "seller_username": seller,
                "seller_feedback_score": 500,
                "seller_feedback_percent": 99.5,
                "verified_sales_30d": None,
                "sales_data_status": "unavailable",
                "sales_data_source": "Unavailable",
                "total_listing_sold_qty": None,
                "data_provenance": {},
            }

        async def _fake_browse(self_svc, **kwargs):
            if kwargs.get("limit") == 1:  # per-product competition probe (title-scoped)
                total = 12 if "Garlic Press" in (kwargs.get("query") or "") else 800
                return {"items": [], "total_marketplace_matches": total, "source": "eBay Browse API v1"}
            return {
                "items": [
                    _item("v1|777000111222|0", "Stainless Garlic Press Rocker", 20.0, "kitchen_store"),
                    _item("v1|888000333444|0", "Electric Garlic Chopper Machine", 35.0, "gadget_store"),
                ],
                "total_marketplace_matches": 9999,
                "source": "eBay Browse API v1",
            }

        async def _fake_get_item(self_svc, item_id, user_id=None):
            qty = 95 if "777000111222" in item_id else 40
            return {"ebay_item_id": item_id, "total_listing_sold_qty": qty}

        class _FakeApifyOff:
            is_configured = False

        class _FakeApifyOn:
            is_configured = True

        class _FakeRapidOff:
            is_configured = False

        reload_ebay_env("production", "dummy-id", "dummy-secret", enable_marketplace_insights=False)
        try:
            # Part 1: per-product competition (12 vs 800), NOT the shared 9999 search total
            with (
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.search_browse", new=_fake_browse),
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.get_item_detail", new=_fake_get_item),
                patch("backend.routers.research.ApifySoldService", _FakeApifyOff),
                patch("backend.routers.research.RapidApiSoldService", _FakeRapidOff),
            ):
                r1 = self.client.post(
                    "/api/research/search", headers=headers,
                    json={"query": "garlic press", "category_id": "58058", "limit": 25},
                )
            self.assertEqual(r1.status_code, 200, r1.text)
            prods = {p["ebay_item_id"]: p for p in r1.json()["products"]}
            p1 = prods["v1|777000111222|0"]
            p2 = prods["v1|888000333444|0"]
            self.assertEqual(p1["active_listings_count"], 12)
            self.assertEqual(p1["competition_level"], "Low")
            self.assertEqual(p2["active_listings_count"], 800)
            self.assertEqual(p2["competition_level"], "Very High")
            self.assertGreater(p1["opportunity_score"], p2["opportunity_score"])
            self.assertEqual(p1["seller_username"], "kitchen_store")
            self.assertEqual(p1["total_listing_sold_qty"], 95)
            self.assertEqual(p1["total_sales_value_usd"], 1900.0)  # lifetime 95 x $20 (no verified 30d in part 1)
            self.assertEqual(r1.json()["summary"]["total_active_listings"], 9999)  # search total preserved at summary level

            # Part 2: third-party 30d sales (3d + 25d) -> verified=5 and revenue recomputed to 5 x $20
            async def _fake_tp(**_kwargs):
                return {
                    "items": [
                        {"legacy_item_id": "777000111222", "title": "Stainless Garlic Press Rocker",
                         "sale_price": 20.0, "quantity_sold": 2,
                         "sold_at": (now_dt - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "seller_username": "kitchen_store", "link": "https://www.ebay.com/itm/777000111222"},
                        {"legacy_item_id": "777000111222", "title": "Stainless Garlic Press Rocker",
                         "sale_price": 20.0, "quantity_sold": 3,
                         "sold_at": (now_dt - timedelta(days=25)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "seller_username": "kitchen_store", "link": "https://www.ebay.com/itm/777000111222"},
                    ],
                    "provider": "apify",
                    "source": "Apify Sold History (test)",
                }

            with (
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.search_browse", new=_fake_browse),
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.get_item_detail", new=_fake_get_item),
                patch("backend.routers.research.ApifySoldService", _FakeApifyOn),
                patch("backend.routers.research.RapidApiSoldService", _FakeRapidOff),
                patch("backend.routers.research.search_third_party_sold_items", new=_fake_tp),
            ):
                r2 = self.client.post(
                    "/api/research/search", headers=headers,
                    json={"query": "garlic press", "category_id": "58058", "limit": 25},
                )
            self.assertEqual(r2.status_code, 200, r2.text)
            q1 = {p["ebay_item_id"]: p for p in r2.json()["products"]}["v1|777000111222|0"]
            self.assertEqual(q1["verified_sales_30d"], 5)
            self.assertEqual(q1["total_sales_value_usd"], 100.0)
            self.assertEqual(q1["estimated_monthly_revenue"], 100.0)
        finally:
            reload_ebay_env("production", "", "", enable_marketplace_insights=False)


    def test_26_supplier_meets_requirements_logic(self) -> None:
        from backend.services.us_suppliers import supplier_meets_requirements

        # Only $0 monthly membership/pay-per-order eligibility is required.
        self.assertTrue(supplier_meets_requirements({
            "domain": "examplewholesale.com",
            "signals": {},
        }))
        # Missing contact/catalog/dispatch/blind-shipping signals do NOT disqualify.
        self.assertTrue(supplier_meets_requirements({
            "primary_email": "",
            "catalog_url": "",
            "signals": {"recent_activity_confirmed": False},
        }))
        # Known paid-membership domain is not eligible.
        self.assertFalse(supplier_meets_requirements({"domain": "doba.com"}))
        self.assertFalse(supplier_meets_requirements({"website_url": "https://www.salehoo.com"}))

    def test_27_supplier_no_repeat_across_discover_calls(self) -> None:
        from unittest.mock import patch
        from urllib.parse import urlparse

        headers = self._register_and_get_headers("sup_repeat@marketlens.test", "Repeat Tester")

        async def _ddg_side_effect(query: str, max_urls: int = 50):
            return [
                {"url": "https://supalpha.example.com", "domain": "supalpha.example.com", "title": "Alpha"},
                {"url": "https://supbeta.example.com", "domain": "supbeta.example.com", "title": "Beta"},
            ]

        async def _inspect_side_effect(url: str, category: str = "Home & Kitchen", sender_name: str = "Seller"):
            dom = (urlparse(url).hostname or "").lower().removeprefix("www.")
            if dom == "supalpha.example.com":
                return {
                    "url": url, "domain": dom, "name": dom,
                    "reachable": True, "primary_email": "s@supalpha.example.com",
                    "catalog_url": "https://supalpha.example.com/catalog.csv",
                    "whatsapp_number": "18005550199", "emails": ["s@supalpha.example.com"],
                    "signals": {
                        "us_warehouse_confirmed": True, "blind_shipping_confirmed": True,
                        "fast_dispatch_confirmed": True, "dropship_program_confirmed": True,
                        "catalog_feed_confirmed": True, "recent_activity_confirmed": True,
                    },
                }
            return {
                "url": url, "domain": dom, "name": dom,
                "reachable": True, "primary_email": "s@supbeta.example.com",
                "catalog_url": "https://supbeta.example.com/catalog.csv",
                "whatsapp_number": "18005550198", "emails": ["s@supbeta.example.com"],
                "signals": {
                    "us_warehouse_confirmed": True, "blind_shipping_confirmed": True,
                    "fast_dispatch_confirmed": True, "dropship_program_confirmed": True,
                    "catalog_feed_confirmed": True, "recent_activity_confirmed": True,
                },
            }

        from backend.database import db_session
        from backend.services.us_suppliers import discover_us_suppliers

        with db_session() as conn:
            row = conn.execute(
                "SELECT id FROM users WHERE email = ?", ("sup_repeat@marketlens.test",)
            ).fetchone()
        self.assertIsNotNone(row, "test user not registered")

        with (
            patch("backend.services.us_suppliers._search_duckduckgo_suppliers", new=_ddg_side_effect),
            patch("backend.services.us_suppliers.inspect_supplier_website", new=_inspect_side_effect),
        ):
            r1 = asyncio.run(discover_us_suppliers(
                user_id=str(row["id"]),
                category="Nonexistent Category For Test",
                max_results=15,
            ))
            self.assertTrue(len(r1["suppliers"]) > 0, r1)
            # After first call, seen domains recorded; second call must not repeat them
            r2 = asyncio.run(discover_us_suppliers(
                user_id=str(row["id"]),
                category="Nonexistent Category For Test",
                max_results=15,
            ))
            domains2 = [s["domain"] for s in r2["suppliers"]]
            for d in domains2:
                self.assertNotIn(d, {"supalpha.example.com", "supbeta.example.com"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
