# Official eBay Developer API Research & Activation Guide

This document summarizes our verified research of the official eBay Developers Program (`https://developer.ebay.com/`) as of 2026 and explains exactly how to activate live eBay USA data inside Market Lens.

## 1. Official eBay API Matrix

| Official eBay API | Purpose in Market Lens | Free Tier? | Auth / OAuth Flow | Default Rate Limit | Historical 30d Sold Data? | Approval Required? | Commercial Use |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Buy Browse API (`v1`)** | Active eBay USA Home & Kitchen search, prices, images, seller info, item details (`getItem`) | **Yes** | OAuth 2.0 Client Credentials (`https://api.ebay.com/oauth/api_scope`) | 5,000 calls/day (expandable via free Application Growth Check) | **No** (active listings only; `getItem` returns lifetime `estimatedSoldQuantity` where available, not a 30-day window) | Standard eBay Developer account | Permitted under eBay API License Agreement |
| **Commerce Taxonomy API (`v1`)** | Verify official `EBAY_US` (Tree `0`) Home & Garden (`11700`) and Kitchen, Dining & Bar (`20625`) category trees | **Yes** | OAuth 2.0 Client Credentials (`https://api.ebay.com/oauth/api_scope`) | Standard free developer tier | No | Standard eBay Developer account | Permitted |
| **Buy Marketplace Insights API (`v1_beta`)** | Verified historical sold listings (`itemSales` over last 90 days, `lastSoldDate`, `totalSoldQuantity`) | Free if approved | OAuth 2.0 Client Credentials (`.../buy.marketplace.insights`) | Assigned upon approval | **Yes** (only official Buy API with verified historical sales) | **Yes — Limited Release** (requires formal eBay business approval & Application Growth Check) | Requires approved commercial use case |
| **Buy Feed API (`v1_beta`)** | Daily/weekly category bootstrap & hourly snapshot item feeds | Partner/Affiliate | OAuth 2.0 Client Credentials | High-volume bulk download | No (active catalog feeds) | **Yes — Limited Release** + eBay Partner Network (EPN) affiliate approval | Affiliate/approved partners |
| **Buy Marketing API (`v1_beta`)** | Best-selling / merchandised product recommendations by category | Partner/Limited | OAuth 2.0 Client Credentials | Assigned upon approval | Aggregated best-seller signals only | **Yes — Limited Release** | Requires approval |
| **Finding API & Shopping API (Legacy)** | **DO NOT USE** | Decommissioned | N/A | N/A | N/A | **Decommissioned Feb 5, 2025** | Replaced by Browse API |

## 2. Critical Technical Limitation: Verified 30-Day Sales

Because eBay decommissioned the legacy Finding API on February 5, 2025 and restricts the **Buy Marketplace Insights API (`v1_beta`)** to Limited Release partners:
- With a standard free eBay Developer account (**Browse API v1**), Market Lens retrieves **100% live, verified active listings, prices, images, seller feedback, shipping costs, and active listing competition counts** in `EBAY_US` Home & Kitchen.
- Market Lens **never invents or fabricates 30-day sold counts**. When Marketplace Insights API approval is not active on your credentials, Market Lens explicitly labels `Verified Sales (30d)` and `Estimated Monthly Revenue` as **Unavailable (Requires Marketplace Insights API Approval)**.
- As soon as your eBay Developer keyset receives approval for `buy.marketplace.insights`, set `EBAY_ENABLE_MARKETPLACE_INSIGHTS=true` in `.env` — the integration is already implemented in `backend/services/ebay_client.py` and `backend/services/winning_products.py`.

## 3. Step-by-Step Activation Instructions

1. **Create a Free eBay Developer Account**: Register at [https://developer.ebay.com/](https://developer.ebay.com/) and link your eBay member account.
2. **Create an Application Keyset**:
   - In the Developer Portal, go to **Application Keysets** and generate **Sandbox** and **Production** keysets.
   - Copy your **App ID (Client ID)** and **Cert ID (Client Secret)**.
3. **Configure Market Lens (`.env`)**:
   ```env
   EBAY_ENV=production
   EBAY_CLIENT_ID=your-real-ebay-client-id
   EBAY_CLIENT_SECRET=your-real-ebay-client-secret
   EBAY_ENABLE_MARKETPLACE_INSIGHTS=false
   ```
4. **Restart Market Lens**: Visit **Settings** in the Market Lens sidebar to verify `eBay API: Connected (production)`.
5. **(Optional) Apply for Higher Limits & Marketplace Insights**:
   - Submit an **Application Growth Check** via your eBay Developer Portal to increase Browse API daily quotas beyond 5,000 calls/day (free of charge).
   - Submit a formal business-case ticket to request **Buy Marketplace Insights API** production access for verified 30-day sales history.
