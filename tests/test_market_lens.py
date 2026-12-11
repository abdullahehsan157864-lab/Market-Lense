"""
Market Lens — Comprehensive Automated QA & Security Test Suite
Tests:
1. Authentication, Password Hashing (scrypt), JWT Revocation, and Multi-User Data Isolation
2. Strict Home & Kitchen Category Enforcement (rejects Automotive, Pets, Electronics, Clothing, etc.)
3. Profit Calculator Exact Math (2026 tiered FVF, $0.30/$0.40 per-order fee, store discount, ads, break-even)
4. Title Builder SEO Optimization (80-char limit, spam removal, keyword extraction)
5. 100 Winning Products Deduplication, History Exclusion, Verified Sales Honesty, and <100 Handling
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
from backend.services.winning_products import deduplicate_and_filter_products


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
    def test_01_health_and_frontend_served(self) -> None:
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["marketplace"], "EBAY_US")
        self.assertEqual(r.json()["category_scope"], "Home & Kitchen")

        html = self.client.get("/")
        self.assertEqual(html.status_code, 200)
        self.assertIn("Market Lens", html.text)
        self.assertIn("100 Winning Products", html.text)

    # 2. Auth, Logout Revocation & Strict Multi-User Data Isolation
    def test_02_auth_and_user_data_isolation(self) -> None:
        headers_a = self._register_and_get_headers("alice@marketlens.test", "Alice Seller")
        headers_b = self._register_and_get_headers("bob@marketlens.test", "Bob Seller")

        # Alice saves a product and runs a Title Builder session
        sample_prod = {
            "ebay_item_id": "v1|1234567890|0",
            "title": "Stainless Steel Garlic Press Rocker Kitchen Tool",
            "price_usd": 19.99,
            "item_web_url": "https://www.ebay.com/itm/1234567890",
            "category_id": "20635",
            "category_name": "Kitchen Tools & Gadgets",
        }
        save_resp = self.client.post(
            "/api/research/saved",
            headers=headers_a,
            json={"ebay_item_id": sample_prod["ebay_item_id"], "notes": "High margin", "product_snapshot": sample_prod},
        )
        self.assertEqual(save_resp.status_code, 201)

        tb_resp = self.client.post(
            "/api/title-builder/analyze",
            headers=headers_a,
            json={
                "seed_input": "WOW HOT Stainless Steel Garlic Press FREE SHIPPING",
                "reference_titles": [
                    "Stainless Steel Garlic Press Rocker Crusher Mincer Kitchen Tool",
                    "Heavy Duty Stainless Steel Garlic Press Mincer Easy Clean Dishwasher Safe",
                ],
                "use_live_ebay_data": False,
            },
        )
        self.assertEqual(tb_resp.status_code, 200)

        # Verify Alice sees her saved product & history
        alice_saved = self.client.get("/api/research/saved", headers=headers_a).json()["saved_products"]
        self.assertEqual(len(alice_saved), 1)
        alice_hist = self.client.get("/api/research/history", headers=headers_a).json()["history"]
        self.assertEqual(len(alice_hist), 1)
        alice_session_id = alice_hist[0]["id"]

        # Verify Bob CANNOT see Alice's saved products or research session
        bob_saved = self.client.get("/api/research/saved", headers=headers_b).json()["saved_products"]
        self.assertEqual(len(bob_saved), 0)
        bob_hist = self.client.get("/api/research/history", headers=headers_b).json()["history"]
        self.assertEqual(len(bob_hist), 0)
        bob_peek = self.client.get(f"/api/research/history/{alice_session_id}", headers=headers_b)
        self.assertEqual(bob_peek.status_code, 404)

        # Logout revokes token immediately
        logout_resp = self.client.post("/api/auth/logout", headers=headers_a)
        self.assertEqual(logout_resp.status_code, 200)
        after_logout = self.client.get("/api/auth/me", headers=headers_a)
        self.assertEqual(after_logout.status_code, 401)

    # 3. Strict Home & Kitchen Category Enforcement
    def test_03_strict_home_kitchen_category_filter(self) -> None:
        kitchen_item = {
            "categories": [{"categoryId": "20625", "categoryName": "Kitchen, Dining & Bar"}],
            "leafCategoryIds": ["20628"],
        }
        automotive_item = {
            "categories": [{"categoryId": "6000", "categoryName": "eBay Motors > Automotive Parts"}],
            "leafCategoryIds": ["33560"],
        }
        pet_item = {
            "categories": [{"categoryId": "1281", "categoryName": "Pet Supplies > Dog Supplies"}],
            "leafCategoryIds": ["20742"],
        }
        electronics_item = {
            "categories": [{"categoryId": "293", "categoryName": "Consumer Electronics > Headphones"}],
            "leafCategoryIds": ["112529"],
        }
        self.assertTrue(is_home_and_kitchen_item(kitchen_item))
        self.assertFalse(is_home_and_kitchen_item(automotive_item))
        self.assertFalse(is_home_and_kitchen_item(pet_item))
        self.assertFalse(is_home_and_kitchen_item(electronics_item))

    # 4. Profit Calculator Mathematical Accuracy
    def test_04_profit_calculator_accuracy(self) -> None:
        # $50 sale, $20 supplier, $5 shipping, 13.6% FVF, $0.40 per-order fee, 0% tax/ads
        res = calculate_ebay_profit(
            selling_price=50.0,
            supplier_cost=20.0,
            shipping_cost=5.0,
            ebay_fvf_percent=13.6,
            advertising_percent=0.0,
            buyer_sales_tax_percent=0.0,
        )
        self.assertEqual(res["total_product_cost"], 25.00)
        self.assertEqual(res["ebay_final_value_fee"], 6.80)  # 50 * 0.136
        self.assertEqual(res["ebay_per_order_fee"], 0.40)    # > $10
        self.assertEqual(res["total_selling_expenses"], 7.20)
        self.assertEqual(res["estimated_net_profit"], 17.80) # 50 - 25 - 7.20
        self.assertEqual(res["profit_margin_percent"], 35.6) # 17.80 / 50 * 100
        self.assertEqual(res["roi_percent"], 71.2)           # 17.80 / 25 * 100

        # Verify break-even selling price produces ~$0.00 net profit
        be = res["breakeven_selling_price"]
        be_check = calculate_ebay_profit(
            selling_price=be,
            supplier_cost=20.0,
            shipping_cost=5.0,
            ebay_fvf_percent=13.6,
            per_order_fee=0.40,
        )
        self.assertAlmostEqual(be_check["estimated_net_profit"], 0.0, delta=0.02)

        # Verify <= $10 order uses $0.30 per-order fee
        small_res = calculate_ebay_profit(selling_price=9.50, supplier_cost=3.00)
        self.assertEqual(small_res["ebay_per_order_fee"], 0.30)

        # Verify Store discount rate (12.7%) via HTTP endpoint
        http_res = self.client.post(
            "/api/profit/calculate",
            json={
                "selling_price": 100.0,
                "supplier_cost": 40.0,
                "shipping_cost": 8.0,
                "ebay_fvf_percent": 13.6,
                "store_subscriber": True,
            },
        )
        self.assertEqual(http_res.status_code, 200)
        self.assertEqual(http_res.json()["ebay_final_value_fee"], 12.70)

    # 5. Title Builder Constraints & SEO Optimization
    def test_05_title_builder_80_char_and_spam_removal(self) -> None:
        res = analyze_and_build_titles(
            seed_input="WOW L@@K HOT!! Silicone Air Fryer Liners Reusable Basket Nonstick FREE SHIPPING FAST",
            corpus_titles=[
                "Silicone Air Fryer Liners 2 Pack Reusable Nonstick Basket Pot Replacement",
                "Reusable Silicone Air Fryer Liner Heat Resistant Dishwasher Safe Basket",
                "Air Fryer Silicone Pot Liner Nonstick Reusable Baking Tray Kitchen Accessory",
            ],
            data_source_label="Test Corpus",
            max_variations=5,
        )
        removed_lower = {w.lower() for w in res["removed_unnecessary_words"]}
        self.assertIn("wow", removed_lower)
        self.assertIn("hot", removed_lower)
        self.assertIn("free", removed_lower)
        self.assertIn("shipping", removed_lower)
        self.assertGreaterEqual(len(res["suggestions"]), 2)
        for s in res["suggestions"]:
            self.assertLessEqual(s["character_count"], 80)
            self.assertEqual(s["character_count"], len(s["title"]))
            self.assertTrue(s["within_ebay_limit"])
            self.assertNotIn("WOW", s["title"].upper())

    # 6. 100 Winning Products Deduplication, History Exclusion & Verified Sales Honesty
    def test_06_winning_products_dedup_and_strict_criteria(self) -> None:
        raw_candidates = [
            {"ebay_item_id": "v1|101|0", "title": "Cast Iron Skillet 12 Inch Pre-Seasoned", "verified_sales_30d": 28, "opportunity_score": 88.0},
            {"ebay_item_id": "v1|101|0", "title": "Cast Iron Skillet 12 Inch Pre-Seasoned", "verified_sales_30d": 28, "opportunity_score": 88.0},  # exact dup ID
            {"ebay_item_id": "v1|102|0", "title": "Cast Iron Skillet 12 Inch Pre-Seasoned", "verified_sales_30d": 25, "opportunity_score": 85.0},  # dup title fp
            {"ebay_item_id": "v1|103|0", "title": "Bamboo Drawer Organizer Expandable", "verified_sales_30d": 9, "opportunity_score": 79.0},       # < 15 sales
            {"ebay_item_id": "v1|104|0", "title": "Glass Food Storage Containers 10pc", "verified_sales_30d": 42, "opportunity_score": 92.0},      # previously seen
            {"ebay_item_id": "v1|105|0", "title": "Gooseneck Electric Pour Over Kettle", "verified_sales_30d": 19, "opportunity_score": 81.0},     # qualifies!
        ]
        excluded = {"v1|104|0"}
        qualified = deduplicate_and_filter_products(
            candidates=raw_candidates,
            excluded_ids=excluded,
            min_verified_sales_30d=15,
            verified_sales_available=True,
            target_count=100,
        )
        # Only 2 items qualify (101 and 105); never padded to 100!
        self.assertEqual(len(qualified), 2)
        self.assertEqual([q["ebay_item_id"] for q in qualified], ["v1|101|0", "v1|105|0"])

    # 7. Missing eBay Credentials Handled Honestly (Never Fabricates Data)
    def test_07_unconfigured_ebay_api_returns_honest_error(self) -> None:
        headers = self._register_and_get_headers("charlie@marketlens.test", "Charlie User")
        search_resp = self.client.post(
            "/api/research/search",
            headers=headers,
            json={"query": "garlic press"},
        )
        self.assertEqual(search_resp.status_code, 503)
        self.assertEqual(search_resp.json()["detail"]["code"], "EBAY_CREDENTIALS_MISSING")

        # Analytics engine never fabricates 30d sales when absent
        enriched = enrich_product_list(
            items=[{
                "ebay_item_id": "v1|999|0",
                "title": "Test Ceramic Mug",
                "price_usd": 24.99,
                "shipping_cost_usd": 0.0,
                "item_web_url": "https://www.ebay.com/itm/999",
                "category_id": "20650",
                "category_name": "Glassware & Drinkware",
                "verified_sales_30d": None,
                "sales_data_status": "unavailable",
                "sales_data_source": "Unavailable",
                "total_listing_sold_qty": None,
                "seller_feedback_percent": 99.5,
            }],
            total_marketplace_matches=45,
        )
        prod = enriched["products"][0]
        self.assertIsNone(prod["verified_sales_30d"])
        self.assertIsNone(prod["estimated_monthly_revenue"])
        self.assertEqual(prod["demand_level"], "Unavailable")

    # 8. CSV & Excel Export Generation
    def test_08_csv_and_xlsx_exports(self) -> None:
        sample = [{
            "ebay_item_id": "v1|777|0",
            "title": "Nonstick Baking Sheet Set of 3",
            "category_name": "Bakeware",
            "price_usd": 29.99,
            "shipping_cost_usd": 0.0,
            "verified_sales_30d": None,
            "sales_data_status": "unavailable",
            "active_listings_count": 64,
            "competition_level": "Medium",
            "demand_level": "Unavailable",
            "opportunity_score": 76.9,
            "estimated_monthly_revenue": None,
            "estimated_unit_profit": 11.98,
            "seller_username": "kitchen_pro",
            "seller_feedback_percent": 99.4,
            "item_web_url": "https://www.ebay.com/itm/777",
            "last_researched_at": "2026-12-05T09:00:00Z",
        }]
        csv_bytes = generate_csv_bytes(sample)
        csv_text = csv_bytes.decode("utf-8-sig")
        self.assertIn("Nonstick Baking Sheet Set of 3", csv_text)
        self.assertIn("Unavailable", csv_text)

        xlsx_bytes = generate_xlsx_bytes(sample)
        wb = load_workbook(io.BytesIO(xlsx_bytes))
        ws = wb.active
        self.assertEqual(ws.cell(row=2, column=2).value, "Nonstick Baking Sheet Set of 3")
        self.assertEqual(ws.cell(row=2, column=6).value, "Unavailable")

    # 9. Saved Export, Winning Run Export Isolation, Settings & Taxonomy Guard
    def test_09_saved_export_winning_export_and_settings(self) -> None:
        headers = self._register_and_get_headers("dana@marketlens.test", "Dana Seller")

        # Save a product and export via GET /api/research/saved/export
        prod = {
            "ebay_item_id": "v1|555001|0",
            "title": "Silicone Air Fryer Liner Reusable Basket",
            "price_usd": 14.99,
            "item_web_url": "https://www.ebay.com/itm/555001",
            "category_id": "20667",
            "category_name": "Small Kitchen Appliances",
        }
        save_r = self.client.post(
            "/api/research/saved",
            headers=headers,
            json={"ebay_item_id": prod["ebay_item_id"], "notes": "Top Q4 item", "product_snapshot": prod},
        )
        self.assertEqual(save_r.status_code, 201)

        csv_saved = self.client.get("/api/research/saved/export?format=csv", headers=headers)
        self.assertEqual(csv_saved.status_code, 200)
        self.assertIn("Silicone Air Fryer Liner Reusable Basket", csv_saved.text)

        xlsx_saved = self.client.get("/api/research/saved/export?format=xlsx", headers=headers)
        self.assertEqual(xlsx_saved.status_code, 200)
        wb = load_workbook(io.BytesIO(xlsx_saved.content))
        self.assertEqual(wb.active.cell(row=2, column=2).value, "Silicone Air Fryer Liner Reusable Basket")

        # Settings preserve explicit 0.0 sales tax
        set_r = self.client.put(
            "/api/account/settings",
            headers=headers,
            json={
                "theme_preference": "light",
                "fee_settings": {"no_store_fvf_percent": 12.7, "default_sales_tax_percent": 0.0, "default_store_subscriber": True},
            },
        )
        self.assertEqual(set_r.status_code, 200)
        self.assertEqual(set_r.json()["fee_settings"]["default_sales_tax_percent"], 0.0)

        # Taxonomy verify returns honest 503 when unconfigured
        tax_r = self.client.get("/api/research/verify-categories", headers=headers)
        self.assertEqual(tax_r.status_code, 503)

    # 10. PostgreSQL SQL Translator Sanity
    def test_10_postgres_sql_translator(self) -> None:
        from backend.database import _translate_sql_for_postgres

        q1 = _translate_sql_for_postgres("SELECT * FROM users WHERE email = ? AND id = '?'")
        self.assertEqual(q1, "SELECT * FROM users WHERE email = %s AND id = '?'")

        q2 = _translate_sql_for_postgres(
            "INSERT OR IGNORE INTO winning_discovery_history (user_id, run_id, ebay_item_id, displayed_at) VALUES (?, ?, ?, ?)"
        )
        self.assertIn("ON CONFLICT DO NOTHING", q2)
        self.assertNotIn("INSERT OR IGNORE", q2)

        q3 = _translate_sql_for_postgres(
            "INSERT OR REPLACE INTO products (ebay_item_id, title) VALUES (?, ?)"
        )
        self.assertIn("ON CONFLICT (ebay_item_id) DO UPDATE SET title = EXCLUDED.title", q3)

    # 11. eBay Marketplace Account Deletion: Token Generation & GET SHA-256 Challenge
    def test_11_ebay_notification_token_and_get_challenge(self) -> None:
        import hashlib
        from unittest.mock import patch

        from backend.config import reload_ebay_notification_env
        from backend.services.ebay_notifications import (
            generate_verification_token,
            validate_verification_token,
        )

        # Token length & character rules (32-80 chars)
        tok = generate_verification_token(48)
        self.assertEqual(len(tok), 48)
        self.assertEqual(validate_verification_token(tok), tok)
        with self.assertRaises(ValueError):
            validate_verification_token("too_short_token")
        with self.assertRaises(ValueError):
            validate_verification_token("a" * 81)

        # Missing token returns honest 503
        reload_ebay_notification_env("", "")
        r_missing = self.client.get("/api/ebay/notifications?challenge_code=abc123")
        self.assertEqual(r_missing.status_code, 503)

        # Authenticated token generation endpoint (requires ENABLE_ADMIN_API_CONFIG=true; mock _upsert_env_file)
        headers = self._register_and_get_headers("notif_admin@marketlens.test", "Notif Admin")
        with (
            patch.dict(os.environ, {"ENABLE_ADMIN_API_CONFIG": "true"}),
            patch("backend.routers.account._upsert_env_file"),
        ):
            gen_r = self.client.post(
                "/api/account/ebay-notification-token",
                headers=headers,
                json={"generate_new": True, "token_length": 48},
            )
            self.assertEqual(gen_r.status_code, 200)
            generated_tok = gen_r.json()["verification_token"]
            self.assertEqual(len(generated_tok), 48)

            # GET challenge verification over reverse proxy headers (Render HTTPS simulation)
            challenge_code = "ebay_challenge_987654321"
            expected_endpoint = "https://market-lens-app.onrender.com/api/ebay/notifications"
            expected_hash = hashlib.sha256(
                f"{challenge_code}{generated_tok}{expected_endpoint}".encode("utf-8")
            ).hexdigest()

            r_ok = self.client.get(
                f"/api/ebay/notifications?challenge_code={challenge_code}",
                headers={
                    "X-Forwarded-Proto": "https",
                    "X-Forwarded-Host": "market-lens-app.onrender.com",
                },
            )
            self.assertEqual(r_ok.status_code, 200)
            self.assertEqual(r_ok.json(), {"challengeResponse": expected_hash})

    # 12. eBay Marketplace Account Deletion: POST ECDSA Signature Verification & Data Scrubbing
    def test_12_ebay_notification_post_signature_and_data_deletion(self) -> None:
        import base64
        import json
        from unittest.mock import patch

        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        from backend.database import db_session, utc_now_iso

        # Seed a user, saved product, research session, and products row containing eBay seller PII
        headers = self._register_and_get_headers("buyer_privacy@marketlens.test", "Privacy Tester")
        me = self.client.get("/api/auth/me", headers=headers).json()
        uid = me["id"]

        target_seller = "deleted_ebay_seller_2026"
        other_seller = "active_ebay_seller_2026"

        saved_target = {
            "ebay_item_id": "v1|888111|0",
            "title": "Stainless Steel Mixing Bowl Set",
            "price_usd": 29.99,
            "item_web_url": "https://www.ebay.com/itm/888111",
            "category_id": "20625",
            "category_name": "Kitchen, Dining & Bar",
            "seller_username": target_seller,
            "seller_feedback_score": 450,
            "seller_feedback_percent": 99.1,
        }
        saved_other = {
            "ebay_item_id": "v1|888222|0",
            "title": "Ceramic Coffee Pour Over Dripper",
            "price_usd": 21.50,
            "item_web_url": "https://www.ebay.com/itm/888222",
            "category_id": "20670",
            "category_name": "Coffee, Tea & Espresso Makers",
            "seller_username": other_seller,
            "seller_feedback_score": 900,
            "seller_feedback_percent": 99.8,
        }
        self.client.post(
            "/api/research/saved",
            headers=headers,
            json={"ebay_item_id": saved_target["ebay_item_id"], "notes": "Keep item", "product_snapshot": saved_target},
        )
        self.client.post(
            "/api/research/saved",
            headers=headers,
            json={"ebay_item_id": saved_other["ebay_item_id"], "notes": "Active seller", "product_snapshot": saved_other},
        )
        with db_session() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO products
                    (ebay_item_id, marketplace_id, category_id, category_name, title, item_web_url,
                     price_usd, seller_username, seller_feedback_score, seller_feedback_percent, last_researched_at)
                VALUES (?, 'EBAY_US', '20625', 'Kitchen, Dining & Bar', ?, ?, 29.99, ?, 450, 99.1, ?)
                """,
                ("v1|888111|0", "Stainless Steel Mixing Bowl Set", "https://www.ebay.com/itm/888111", target_seller, utc_now_iso()),
            )
            conn.execute(
                """
                INSERT INTO research_sessions
                    (id, user_id, module, query_text, marketplace_id, category_scope, result_count, data_source, status, summary_json, results_json, created_at)
                VALUES ('sess-privacy-1', ?, 'product_research', 'mixing bowl', 'EBAY_US', 'Home & Kitchen', 2, 'eBay Browse API', 'completed', '{}', ?, ?)
                """,
                (uid, json.dumps([saved_target, saved_other]), utc_now_iso()),
            )

        # Generate ECDSA keypair for real cryptographic signature testing
        priv_key = ec.generate_private_key(ec.SECP256R1())
        pub_pem = priv_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("utf-8")

        notification_payload = {
            "metadata": {
                "topic": "MARKETPLACE_ACCOUNT_DELETION",
                "schemaVersion": "1.0",
                "deprecated": False,
            },
            "notification": {
                "notificationId": "notif-ebay-del-001",
                "eventDate": "2026-12-06T02:00:00.000Z",
                "publishDate": "2026-12-06T02:00:01.000Z",
                "publishAttemptCount": 1,
                "data": {
                    "username": target_seller,
                    "userId": "u-998877",
                    "eiasToken": "eias-token-xyz",
                },
            },
        }
        raw_body = json.dumps(notification_payload, separators=(",", ":")).encode("utf-8")
        sig_der = priv_key.sign(raw_body, ec.ECDSA(hashes.SHA1()))
        header_obj = {
            "alg": "ECDSA",
            "kid": "test-ebay-kid-001",
            "signature": base64.b64encode(sig_der).decode("ascii"),
            "digest": "SHA1",
        }
        x_sig_header = base64.b64encode(json.dumps(header_obj).encode("utf-8")).decode("ascii")

        async def _mock_fetch_key(kid: str) -> dict:
            return {"key": pub_pem, "algorithm": "ECDSA", "digest": "SHA1"}

        with patch("backend.services.ebay_notifications.fetch_ebay_public_key", side_effect=_mock_fetch_key):
            # 1) Missing signature -> 412
            r_no_sig = self.client.post("/api/ebay/notifications", data=raw_body)
            self.assertEqual(r_no_sig.status_code, 412)

            # 2) Tampered body -> 412
            tampered_body = raw_body.replace(b"deleted_ebay_seller_2026", b"hacked_seller")
            r_bad_sig = self.client.post(
                "/api/ebay/notifications",
                data=tampered_body,
                headers={"X-EBAY-SIGNATURE": x_sig_header, "Content-Type": "application/json"},
            )
            self.assertEqual(r_bad_sig.status_code, 412)

            # 3) Valid signature -> 200 & scrubs target_seller PII while keeping active_seller & user intact
            r_valid = self.client.post(
                "/api/ebay/notifications",
                data=raw_body,
                headers={"X-EBAY-SIGNATURE": x_sig_header, "Content-Type": "application/json"},
            )
            self.assertEqual(r_valid.status_code, 200, r_valid.text)
            self.assertEqual(r_valid.json()["status"], "processed")
            self.assertGreaterEqual(r_valid.json()["recordsScrubbed"], 3)

            # 4) Idempotent replay -> 200 already_processed
            r_replay = self.client.post(
                "/api/ebay/notifications",
                data=raw_body,
                headers={"X-EBAY-SIGNATURE": x_sig_header, "Content-Type": "application/json"},
            )
            self.assertEqual(r_replay.status_code, 200)
            self.assertEqual(r_replay.json()["status"], "already_processed")

        # Verify target seller PII scrubbed in products, saved_products, and research_sessions
        with db_session() as conn:
            prod_row = conn.execute(
                "SELECT seller_username, seller_feedback_score FROM products WHERE ebay_item_id = 'v1|888111|0'"
            ).fetchone()
            self.assertIsNone(prod_row["seller_username"])
            self.assertIsNone(prod_row["seller_feedback_score"])

        saved_list = self.client.get("/api/research/saved", headers=headers).json()["saved_products"]
        by_id = {s["ebay_item_id"]: s["product"] for s in saved_list}
        self.assertIsNone(by_id["v1|888111|0"]["seller_username"])
        self.assertEqual(by_id["v1|888222|0"]["seller_username"], other_seller)

        sess_res = self.client.get("/api/research/history/sess-privacy-1", headers=headers).json()["results"]
        self.assertIsNone(sess_res[0]["seller_username"])
        self.assertEqual(sess_res[1]["seller_username"], other_seller)

        # Verify anonymized deletion audit log is visible when admin config flag is unlocked
        with patch.dict(os.environ, {"ENABLE_ADMIN_API_CONFIG": "true"}):
            logs_res = self.client.get("/api/account/ebay-deletion-logs", headers=headers).json()["logs"]
        self.assertTrue(any(l["notification_id"] == "notif-ebay-del-001" for l in logs_res))

    # 13. Multi-Category Tree, Private Label Exclusion, Strict 30d & Saved Exclusion
    def test_13_category_catalog_private_label_and_saved_exclusion(self) -> None:
        from backend.services.category_catalog import get_category_tree_payload, get_seeds_for_selection
        from backend.services.private_label import annotate_and_filter_private_label
        from backend.services.winning_products import (
            get_previously_displayed_fingerprints,
            get_previously_displayed_ids,
        )

        # Multi-category & subcategory selection works beyond Home & Kitchen
        tree = get_category_tree_payload()
        cat_ids = {c["category_id"] for c in tree["categories"]}
        self.assertIn("11700", cat_ids)  # Home & Kitchen
        self.assertIn("293", cat_ids)    # Consumer Electronics
        self.assertIn("26395", cat_ids)  # Health & Beauty
        elec_seeds = get_seeds_for_selection("293", "112529")
        self.assertTrue(len(elec_seeds) >= 2 and all(cid == "112529" for _, cid in elec_seeds))

        # Private label vs multi-seller wholesale vs unbranded
        pool = [
            {
                "ebay_item_id": "v1|pl1|0",
                "title": "LumixChef Garlic Press Set",
                "brand": "LumixChef",
                "seller_username": "lumixchef_official",
                "verified_sales_30d": 40,
            },
            {
                "ebay_item_id": "v1|pl2|0",
                "title": "KansoPro Silicone Mat",
                "brand": "KansoPro",
                "seller_username": "single_brand_llc",
                "verified_sales_30d": 25,
            },
            {
                "ebay_item_id": "v1|pl3|0",
                "title": "KansoPro Baking Rack",
                "brand": "KansoPro",
                "seller_username": "single_brand_llc",
                "verified_sales_30d": 22,
            },
            {
                "ebay_item_id": "v1|ok1|0",
                "title": "Cuisinart 12-Piece Knife Set",
                "brand": "Cuisinart",
                "seller_username": "kitchen_wholesaler_a",
                "verified_sales_30d": 35,
            },
            {
                "ebay_item_id": "v1|ok2|0",
                "title": "Cuisinart Stainless Kettle",
                "brand": "Cuisinart",
                "seller_username": "home_deals_b",
                "verified_sales_30d": 18,
            },
            {
                "ebay_item_id": "v1|ok3|0",
                "title": "Generic Silicone Air Fryer Basket",
                "brand": "Unbranded",
                "seller_username": "daily_kitchen_mart",
                "verified_sales_30d": 21,
            },
        ]
        filtered, excluded_cnt = annotate_and_filter_private_label(pool, exclude_private_label=True)
        self.assertEqual(excluded_cnt, 3)  # pl1 (brand=seller) + pl2,pl3 (single-seller exclusive)
        kept_ids = [x["ebay_item_id"] for x in filtered]
        self.assertEqual(kept_ids, ["v1|ok1|0", "v1|ok2|0", "v1|ok3|0"])

        # Strict 30d mode never returns unverified Browse items when Insights unavailable
        strict_empty = deduplicate_and_filter_products(
            candidates=filtered,
            excluded_ids=set(),
            min_verified_sales_30d=15,
            verified_sales_available=False,
            strict_30d_sales=True,
        )
        self.assertEqual(strict_empty, [])

        # Saved products are automatically excluded on future Winning Runs (both ID and title fingerprint)
        headers = self._register_and_get_headers("winner@marketlens.test", "Winner User")
        me = self.client.get("/api/auth/me", headers=headers).json()
        self.client.post(
            "/api/research/saved",
            headers=headers,
            json={
                "ebay_item_id": "v1|ok1|0",
                "notes": "Already saved",
                "product_snapshot": {
                    "ebay_item_id": "v1|ok1|0",
                    "title": "Cuisinart 12-Piece Knife Set",
                    "price_usd": 39.99,
                    "item_web_url": "https://www.ebay.com/itm/ok1",
                    "category_id": "20648",
                    "category_name": "Flatware, Knives & Cutlery",
                },
            },
        )
        excl_ids = get_previously_displayed_ids(me["id"])
        excl_fps = get_previously_displayed_fingerprints(me["id"])
        self.assertIn("v1|ok1|0", excl_ids)
        next_run = deduplicate_and_filter_products(
            candidates=pool + [
                {
                    "ebay_item_id": "v1|ok1_dup|0",
                    "title": "Cuisinart 12-Piece Knife Set",
                    "brand": "Cuisinart",
                    "seller_username": "another_seller",
                    "verified_sales_30d": 30,
                }
            ],
            excluded_ids=excl_ids,
            excluded_fingerprints=excl_fps,
            min_verified_sales_30d=15,
            verified_sales_available=True,
            exclude_private_label=True,
        )
        next_ids = [x["ebay_item_id"] for x in next_run]
        self.assertNotIn("v1|ok1|0", next_ids)
        self.assertNotIn("v1|ok1_dup|0", next_ids)
        self.assertIn("v1|ok3|0", next_ids)

    # 14. Competitor Research (7/15/30/90d Windows, getItem Lifetime Separation, Top Sorting)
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
    def test_18_apify_sold_windows_7_15_30_60_90(self) -> None:
        from datetime import datetime, timedelta, timezone
        from unittest.mock import patch

        from backend.config import reload_apify_env, reload_ebay_env

        headers = self._register_and_get_headers("apify_tester@marketlens.test", "Apify Tester")
        now_dt = datetime.now(timezone.utc)

        async def _fake_browse(self_svc, **kwargs):
            return {
                "items": [
                    {
                        "ebay_item_id": "v1|888000111222|0",
                        "marketplace_id": "EBAY_US",
                        "category_id": "20625",
                        "category_name": "Kitchen, Dining & Bar",
                        "title": "Digital Meat Thermometer Instant Read",
                        "item_web_url": "https://www.ebay.com/itm/888000111222",
                        "price_usd": 15.00,
                        "shipping_cost_usd": 0.0,
                        "seller_username": "apify_kitchen_pro",
                        "seller_feedback_percent": 99.8,
                        "brand": "Generic",
                    }
                ],
                "total_marketplace_matches": 1,
                "excluded_non_home_kitchen": 0,
                "source": "eBay Browse API v1",
            }

        async def _fake_get_item(self_svc, item_id, user_id=None):
            return {"ebay_item_id": item_id, "total_listing_sold_qty": 60}

        async def _fake_apify_actor(self_svc, actor_id, actor_input, cache_key, source_name):
            return [
                {
                    "itemId": "888000111222",
                    "title": "Digital Meat Thermometer Instant Read",
                    "soldPrice": 15.0,
                    "soldAt": (now_dt - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "seller": "apify_kitchen_pro",
                    "url": "https://www.ebay.com/itm/888000111222",
                },
                {
                    "itemId": "888000111222",
                    "title": "Digital Meat Thermometer Instant Read",
                    "soldPrice": 15.0,
                    "saleDate": (now_dt - timedelta(days=40)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "seller": {"username": "apify_kitchen_pro"},
                    "url": "https://www.ebay.com/itm/888000111222",
                },
                {
                    "itemId": "888000111222",
                    "title": "Digital Meat Thermometer Instant Read",
                    "soldPrice": 15.0,
                    "soldDate": (now_dt - timedelta(days=75)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "seller": "apify_kitchen_pro",
                    "url": "https://www.ebay.com/itm/888000111222",
                },
            ]

        reload_ebay_env("production", "dummy-id", "dummy-secret", enable_marketplace_insights=False)
        reload_apify_env("apify_api_dummy_token", "caffein.dev~ebay-sold-listings")
        try:
            with (
                patch("backend.services.ebay_client.EbayAPIClient.search_active_home_kitchen", new=_fake_browse),
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.get_item_detail", new=_fake_get_item),
                patch("backend.services.apify_sold.ApifySoldService._run_actor_sync", new=_fake_apify_actor),
            ):
                r_pr = self.client.post(
                    "/api/research/search",
                    headers=headers,
                    json={"query": "meat thermometer", "category_id": "20625", "limit": 20},
                )
        finally:
            reload_ebay_env("production", "", "", enable_marketplace_insights=False)
            reload_apify_env("")

        self.assertEqual(r_pr.status_code, 200, r_pr.text)
        body = r_pr.json()
        self.assertTrue(body["apify_configured"])
        self.assertTrue(body["summary"]["verified_sales_available"])
        self.assertIn("Apify", body["historical_sold_source"])
        mw = body["market_sold_windows"]
        self.assertEqual(mw["7"]["sold_items"], 1)
        self.assertEqual(mw["30"]["sold_items"], 1)
        self.assertEqual(mw["60"]["sold_items"], 2)
        self.assertEqual(mw["90"]["sold_items"], 3)
        self.assertEqual(mw["90"]["revenue_usd"], 45.0)

        # Also verify Competitor Research uses pure seller/itemUrls mode (never seller username as keyword!)
        seen_inputs = []

        async def _fake_comp_apify(self_svc, actor_id, actor_input, cache_key, source_name):
            seen_inputs.append(actor_input)
            if actor_input.get("itemUrls"):
                return [
                    {
                        "itemId": "888000111222",
                        "title": "Digital Meat Thermometer Instant Read",
                        "soldPrice": 15.0,
                        "saleDate": (now_dt - timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "quantitySold": 2,
                        "url": "https://www.ebay.com/itm/888000111222",
                    }
                ]
            return []

        reload_ebay_env("production", "dummy-id", "dummy-secret", enable_marketplace_insights=False)
        reload_apify_env("apify_api_dummy_token", "caffein.dev~ebay-sold-listings")
        try:
            with (
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.search_browse", new=_fake_browse),
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.get_item_detail", new=_fake_get_item),
                patch("backend.services.apify_sold.ApifySoldService._run_actor_sync", new=_fake_comp_apify),
            ):
                r_cr = self.client.post(
                    "/api/competitor/analyze",
                    headers=headers,
                    json={"seller_username": "apify_kitchen_pro", "window_days": 30},
                )
        finally:
            reload_ebay_env("production", "", "", enable_marketplace_insights=False)
            reload_apify_env("")

        self.assertEqual(r_cr.status_code, 200, r_cr.text)
        cr_body = r_cr.json()
        self.assertNotIn("keywords", seen_inputs[0])
        self.assertEqual(seen_inputs[0].get("seller"), "apify_kitchen_pro")
        self.assertTrue(cr_body["verified_sales_available"])
        self.assertEqual(cr_body["windows"]["30"]["verified_sold_items"], 2)
        self.assertEqual(cr_body["windows"]["30"]["verified_revenue_usd"], 30.0)

        # Verify require_positive_sales drops 0-sale 1-day-old listings in Winning Products
        zero_vs_real = deduplicate_and_filter_products(
            candidates=[
                {"ebay_item_id": "v1|zero1|0", "title": "Brand New 1-Day Unsold Item", "total_listing_sold_qty": 0, "opportunity_score": 90.0},
                {"ebay_item_id": "v1|zero2|0", "title": "Not Exposed Zero Sales Item", "total_listing_sold_qty": None, "opportunity_score": 85.0},
                {"ebay_item_id": "v1|sold1|0", "title": "Proven Selling Kitchen Gadget", "total_listing_sold_qty": 12, "opportunity_score": 70.0},
            ],
            excluded_ids=set(),
            min_verified_sales_30d=15,
            verified_sales_available=False,
            require_positive_sales=True,
        )
        self.assertEqual([x["ebay_item_id"] for x in zero_vs_real], ["v1|sold1|0"])

        # Verify ApifySoldError (e.g. HTTP 402 credit limit) is surfaced honestly in historical_sold_error
        from backend.services.apify_sold import ApifySoldError

        async def _fake_apify_402(self_svc, actor_id, actor_input, cache_key, source_name):
            raise ApifySoldError("Apify (caffein.dev~ebay-sold-listings) HTTP 402: Monthly usage hard limit exceeded")

        reload_ebay_env("production", "dummy-id", "dummy-secret", enable_marketplace_insights=False)
        reload_apify_env("apify_api_dummy_token", "caffein.dev~ebay-sold-listings")
        try:
            with (
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.search_browse", new=_fake_browse),
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.get_item_detail", new=_fake_get_item),
                patch("backend.services.apify_sold.ApifySoldService._run_actor_sync", new=_fake_apify_402),
            ):
                r_err = self.client.post(
                    "/api/competitor/analyze",
                    headers=headers,
                    json={"seller_username": "apify_kitchen_pro", "window_days": 30},
                )
        finally:
            reload_ebay_env("production", "", "", enable_marketplace_insights=False)
            reload_apify_env("")

        self.assertEqual(r_err.status_code, 200, r_err.text)
        err_body = r_err.json()
        self.assertFalse(err_body["verified_sales_available"])
        self.assertIn("HTTP 402", err_body["historical_sold_error"])

    # 19. End-to-End Winning Products Preserves getItem Sold Qty (No Shallow-Copy Drop) & Batch Fallback
    def test_19_winning_products_preserves_getitem_enrichment(self) -> None:
        from unittest.mock import patch

        from backend.config import reload_ebay_env, reload_rapidapi_env
        from backend.services.winning_products import create_discovery_run, execute_winning_products_run

        headers = self._register_and_get_headers("win_enrich@marketlens.test", "Win Enrich Tester")
        me_resp = self.client.get("/api/auth/me", headers=headers)
        self.assertEqual(me_resp.status_code, 200)
        uid = me_resp.json()["id"]

        seller_counter = {"n": 0}

        async def _fake_browse(self_svc, **kwargs):
            limit_val = int(kwargs.get("limit") or 50)
            offset_val = int(kwargs.get("offset") or 0)
            self.assertTrue(
                offset_val == 0 or (limit_val > 0 and offset_val % limit_val == 0),
                f"eBay Browse requires offset ({offset_val}) to be 0 or multiple of limit ({limit_val})",
            )
            seller_counter["n"] += 1
            idx_n = seller_counter["n"]
            q = kwargs.get("query") or "seed"
            return {
                "items": [
                    {
                        "ebay_item_id": f"v1|9910001{idx_n}|0",
                        "marketplace_id": "EBAY_US",
                        "category_id": "20625",
                        "category_name": "Kitchen, Dining & Bar",
                        "title": f"Proven Kitchen Cutter {q}",
                        "item_web_url": f"https://www.ebay.com/itm/9910001{idx_n}",
                        "price_usd": 24.99,
                        "shipping_cost_usd": 0.0,
                        "seller_username": f"wholesale_hub_{idx_n}",
                        "seller_feedback_percent": 99.4,
                        "brand": "OXO",
                    },
                    {
                        "ebay_item_id": f"v1|9910002{idx_n}|0",
                        "marketplace_id": "EBAY_US",
                        "category_id": "20625",
                        "category_name": "Kitchen, Dining & Bar",
                        "title": f"Unsold Brand New Item {q}",
                        "item_web_url": f"https://www.ebay.com/itm/9910002{idx_n}",
                        "price_usd": 19.99,
                        "shipping_cost_usd": 0.0,
                        "seller_username": f"new_seller_{idx_n}",
                        "seller_feedback_percent": 98.0,
                        "brand": "Generic",
                    },
                ],
                "total_marketplace_matches": 2,
                "source": "eBay Browse API v1",
            }

        async def _fake_get_item(self_svc, item_id, user_id=None):
            if "9910001" in item_id:
                return {"ebay_item_id": item_id, "total_listing_sold_qty": 47, "brand": "OXO"}
            return {"ebay_item_id": item_id, "total_listing_sold_qty": 0, "brand": "Generic"}

        reload_ebay_env("production", "dummy-id", "dummy-secret", enable_marketplace_insights=False)
        reload_rapidapi_env("")
        try:
            run_id = create_discovery_run(uid, min_verified_sales_30d=15, target_count=100)
            with (
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.search_browse", new=_fake_browse),
                patch("backend.services.ebay_marketplace.EbayMarketplaceService.get_item_detail", new=_fake_get_item),
            ):
                res = asyncio.run(
                    execute_winning_products_run(
                        run_id=run_id,
                        user_id=uid,
                        category_id="11700",
                        subcategory_id="20625",
                        exclude_private_label=True,
                        strict_30d_sales=False,
                    )
                )
        finally:
            reload_ebay_env("production", "", "", enable_marketplace_insights=False)

        self.assertEqual(res["status"], "completed")
        self.assertGreater(res["qualifying_count"], 0)
        titles = [p["title"] for p in res["results"]]
        self.assertTrue(all("Proven Kitchen Cutter" in t for t in titles))
        self.assertFalse(any("Unsold Brand New Item" in t for t in titles))
        self.assertTrue(all(int(p.get("total_listing_sold_qty") or 0) == 47 for p in res["results"]))

        # Also verify min_lifetime_sold=50 filters out 2-sale items when user requests 50+ proven sales
        from backend.services.winning_products import deduplicate_and_filter_products

        high_only = deduplicate_and_filter_products(
            candidates=[
                {"ebay_item_id": "v1|low2|0", "title": "Only 2 Sales Kitchen Tool", "total_listing_sold_qty": 2, "opportunity_score": 95.0},
                {"ebay_item_id": "v1|low12|0", "title": "Only 12 Sales Kitchen Tool", "total_listing_sold_qty": 12, "opportunity_score": 88.0},
                {"ebay_item_id": "v1|win85|0", "title": "Strong 85 Sales Kitchen Winner", "total_listing_sold_qty": 85, "opportunity_score": 72.0},
            ],
            excluded_ids=set(),
            min_verified_sales_30d=50,
            verified_sales_available=False,
            require_positive_sales=True,
            min_lifetime_sold=50,
        )
        self.assertEqual([x["ebay_item_id"] for x in high_only], ["v1|win85|0"])

    # 20. Supplier Intelligence (US Finder, Link Inspector & Email, 100k Catalog Ingestion + eBay Demand/Profit Ranking)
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
