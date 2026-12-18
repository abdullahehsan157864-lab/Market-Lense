/**
 * Market Lens — Main Commercial SaaS Controller
 * Connects all 9 sidebar modules to live FastAPI endpoints.
 */
(() => {
  const state = {
    user: null,
    categoryTree: [],
    currentResearchSessionId: null,
    currentResearchProducts: [],
    currentCompetitorSessionId: null,
    currentCompetitorData: null,
    competitorWindowDays: 30,

    supplierDiscovered: [],
    supplierSeenDomains: [],
    supplierInspected: null,
    currentCatalogRunId: null,
    currentCatalogPage: 1,
    currentCatalogItems: [],
    catalogPollTimer: null,

    hunterResults: [],
    hunterWatchlist: [],
    hunterSortKey: null,
    hunterSortDir: 1,
    hunterCurrency: "USD",
  };

  const SECTION_META = {
    dashboard: ["Dashboard", "Real-time eBay USA product & store intelligence"],
    "product-research": ["Product Research", "Search & analyze eBay USA listings across categories"],
    "product-hunter": ["Product Hunter", "Hunt live eBay listings by keyword, category or competitor seller (US/UK/AU/DE/CA)"],
    "competitor-research": ["Competitor Research", "Analyze any eBay seller store — active listings, 7d/15d/30d/90d velocity & top performers"],
    "title-builder": ["Title Builder", "SEO-optimized eBay titles grounded in marketplace research (max 80 chars)"],
    "profit-calculator": ["Profit Calculator", "Real-time eBay USA 2026 fee, margin, ROI & break-even calculator"],

    "supplier-intelligence": ["Supplier Intelligence", "Find US blind-shipping suppliers, draft catalog emails & rank up to 100,000 SKUs by eBay demand & profit"],
    "research-history": ["Research History", "Your private, user-isolated research sessions"],
    "saved-products": ["Saved Products", "Your curated shortlist of researched products"],
    settings: ["Settings", "Theme, default fee schedule & research workspace options"],
    account: ["Account & Subscription", "Profile security, daily quotas & commercial subscription tiers"],
  };

  function $(id) { return document.getElementById(id); }

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function toast(msg, type = "ok") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    $("toast-container").appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme === "light" ? "light" : "dark");
    if ($("set-theme")) $("set-theme").value = theme === "light" ? "light" : "dark";
  }

  function applyFeeSettingsToUI(feeSettings) {
    const f = feeSettings || {};
    const fvf = Number.isFinite(Number(f.no_store_fvf_percent))
      ? Number(f.no_store_fvf_percent)
      : (Number.isFinite(Number(f.ebay_fvf_percent)) ? Number(f.ebay_fvf_percent) : 13.6);
    const tax = Number.isFinite(Number(f.default_sales_tax_percent)) ? Number(f.default_sales_tax_percent) : 6.0;
    const store = Boolean(f.default_store_subscriber);

    if ($("set-fvf")) $("set-fvf").value = fvf;
    if ($("set-tax")) $("set-tax").value = tax;
    if ($("set-store")) $("set-store").checked = store;

    if ($("pc-fvf")) $("pc-fvf").value = fvf;
    if ($("pc-tax")) $("pc-tax").value = tax;
    if ($("pc-store")) $("pc-store").checked = store;
  }

  function clearAppState() {

    if (state.catalogPollTimer) {
      clearTimeout(state.catalogPollTimer);
      state.catalogPollTimer = null;
    }
    state.user = null;
    state.currentResearchSessionId = null;
    state.currentResearchProducts = [];
    state.currentCompetitorSessionId = null;
    state.currentCompetitorData = null;

    state.supplierDiscovered = [];
    state.supplierSeenDomains = [];
    state.supplierInspected = null;
    state.currentCatalogRunId = null;
    state.currentCatalogPage = 1;
    state.currentCatalogItems = [];
  }

  function switchSection(sectionId) {
    document.querySelectorAll(".nav-item").forEach((b) => {
      b.classList.toggle("active", b.dataset.section === sectionId);
    });
    document.querySelectorAll(".module-section").forEach((s) => {
      s.classList.toggle("active", s.id === `sec-${sectionId}`);
    });
    const sidebar = document.querySelector(".sidebar");
    if (sidebar) sidebar.classList.remove("mobile-open");

    const meta = SECTION_META[sectionId] || ["Market Lens", ""];
    $("page-title").textContent = meta[0];
    $("page-subtitle").textContent = meta[1];

    if (sectionId === "dashboard") loadDashboard();
    if (sectionId === "supplier-intelligence") {
      loadSavedSuppliers();
      loadCatalogRunsList();
    }
    if (sectionId === "research-history") loadHistory();
    if (sectionId === "saved-products") loadSavedProducts();
    if (sectionId === "product-hunter") loadHunterWatchlist();
    if (sectionId === "settings") loadSettings();
    if (sectionId === "account") loadAccount();
    if (sectionId === "profit-calculator") runProfitCalculation();
  }

  // ---- Auth & Public Front Page ----
  function showAuth() {
    $("auth-overlay").classList.remove("hidden");
    $("app-shell").classList.add("hidden");
    if ($("auth-modal")) $("auth-modal").classList.add("hidden");
  }

  function showApp() {
    $("auth-overlay").classList.add("hidden");
    if ($("auth-modal")) $("auth-modal").classList.add("hidden");
    $("app-shell").classList.remove("hidden");
  }

  function openAuthModal(mode = "login") {
    const isReg = mode === "register";
    $("tab-login").classList.toggle("active", !isReg);
    $("tab-register").classList.toggle("active", isReg);
    $("login-form").classList.toggle("hidden", isReg);
    $("register-form").classList.toggle("hidden", !isReg);
    if ($("auth-modal")) $("auth-modal").classList.remove("hidden");
    const targetInput = isReg ? $("reg-name") : $("login-email");
    if (targetInput) setTimeout(() => targetInput.focus(), 50);
  }

  async function bootstrapApp() {
    if (!MarketLensAPI.getToken()) {
      showAuth();
      return;
    }
    try {
      const me = await MarketLensAPI.get("/api/auth/me");
      state.user = me;
      $("user-chip").textContent = me.full_name;
      $("plan-badge").textContent = me.plan.name;
      applyTheme(me.theme_preference);
      applyFeeSettingsToUI(me.fee_settings);
      showApp();
      await Promise.all([loadCategories(), loadDashboard()]);
      runProfitCalculation();
    } catch (err) {
      MarketLensAPI.setToken(null);
      showAuth();
    }
  }

  // ---- Dashboard ----
  async function loadDashboard() {
    try {
      const d = await MarketLensAPI.get("/api/account/dashboard");
      $("kpi-searches").textContent = d.daily_usage.product_searches_today;
      $("kpi-searches-limit").textContent = `Limit: ${d.plan.daily_product_searches}/day`;

      $("kpi-discovered").textContent = d.totals.unique_products_discovered;
      $("kpi-saved").textContent = d.totals.saved_products;
      $("kpi-saved-limit").textContent = `Limit: ${d.plan.max_saved_products}`;
      $("plan-badge").textContent = d.plan.name;

      const apiPill = $("api-status-pill");
      const banner = $("dashboard-api-banner");
      if (d.api_status.configured) {
        apiPill.className = "status-pill ok";
        apiPill.textContent = "Market Data: Live (EBAY_US)";
        banner.classList.add("hidden");
      } else {
        apiPill.className = "status-pill warn";
        apiPill.textContent = "Market Data: Standby";
        banner.className = "alert-banner warn";
        banner.textContent = "Live market data search is temporarily in standby. Title Builder, Profit Calculator, Saved Shortlist & Exports remain available.";
      }

      const chartItems = (d.module_activity || []).map((m) => ({
        label: m.module === "product_research" ? "Product Research" : "Title Builder",
        value: m.count,
      }));

      MarketLensCharts.drawBarChart("dashboard-activity-chart", chartItems);

      const recent = $("dashboard-recent-list");
      if (!d.recent_sessions.length) {
        recent.innerHTML = `<div class="empty-inline">No research sessions yet.</div>`;
      } else {
        recent.innerHTML = d.recent_sessions.map((s) => `
          <div class="mini-list-item">
            <span><strong>${esc(s.query_text || s.module)}</strong> (${s.result_count} items)</span>
            <span class="meta-text">${esc(s.created_at.slice(0, 16).replace("T", " "))}</span>
          </div>
        `).join("");
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // ---- Categories (Strict Parent -> Child Dynamic Filtering) ----
  function populateSubcategoriesFor(catSelectId, subSelectId, defaultSubId = null) {
    const catSel = $(catSelectId);
    const subSel = $(subSelectId);
    if (!catSel || !subSel) return;
    const chosenCat = catSel.value;
    if (!chosenCat || chosenCat === "all") {
      subSel.innerHTML = `<option value="all">Select a Category First...</option>`;
      subSel.value = "all";
      subSel.disabled = true;
      return;
    }
    const catObj = (state.categoryTree || []).find((c) => c.category_id === chosenCat);
    const subs = catObj ? (catObj.subcategories || []) : [];
    subSel.disabled = false;
    subSel.innerHTML = `<option value="all">All ${esc(catObj ? catObj.name : "Subcategories")}</option>` + subs.map((s) =>
      `<option value="${esc(s.category_id)}" ${defaultSubId && s.category_id === defaultSubId ? "selected" : ""}>${esc(s.name)}</option>`
    ).join("");
  }

  async function loadCategories() {
    try {
      const data = await MarketLensAPI.get("/api/research/categories");
      state.categoryTree = data.category_tree || [];

      const prRoot = $("pr-root-category");
      if (prRoot && state.categoryTree.length) {
        prRoot.innerHTML = `<option value="all">All eBay USA Categories</option>` + state.categoryTree.map((c) =>
          `<option value="${esc(c.category_id)}" ${c.category_id === "11700" ? "selected" : ""}>${esc(c.name)}</option>`
        ).join("");
        populateSubcategoriesFor("pr-root-category", "pr-category", "20625");
      }
const crCat = $("cr-category");
      if (crCat && state.categoryTree.length) {
        crCat.innerHTML = `<option value="all">All Store Categories</option>` + state.categoryTree.map((c) =>
          `<option value="${esc(c.category_id)}">${esc(c.name)}</option>`
        ).join("");
        populateSubcategoriesFor("cr-category", "cr-subcategory");
      }
    } catch (_) {}
  }

  // ---- Module 1: Product Research ----
  async function handleProductSearch(e) {
    e.preventDefault();
    const query = $("pr-query").value.trim();
    if (!query) return;
    $("pr-error").classList.add("hidden");
    $("pr-empty").classList.add("hidden");
    $("pr-loading").classList.remove("hidden");

    const rootCat = $("pr-root-category") ? $("pr-root-category").value : "11700";
    const subCat = $("pr-category") ? $("pr-category").value : "all";
    const effectiveCat = (subCat && subCat !== "all") ? subCat : (rootCat || "all");

    const payload = {
      query,
      category_id: effectiveCat,
      min_price: $("pr-min-price").value ? parseFloat($("pr-min-price").value) : null,
      max_price: $("pr-max-price").value ? parseFloat($("pr-max-price").value) : null,
      condition: $("pr-condition").value || null,
      sort_by: $("pr-sort").value,
      limit: 30,
    };

    try {
      const res = await MarketLensAPI.post("/api/research/search", payload);
      state.currentResearchSessionId = res.session_id;
      state.currentResearchProducts = res.products || [];
      renderProductResearchResults(res);
    } catch (err) {
      $("pr-error").textContent = err.message;
      $("pr-error").classList.remove("hidden");
      $("pr-results-wrap").classList.add("hidden");
    } finally {
      $("pr-loading").classList.add("hidden");
    }
  }

  function renderProductResearchResults(res) {
    $("pr-results-wrap").classList.remove("hidden");
    const prBanner = $("pr-sold-windows-banner");
    if (prBanner) {
      if (res.market_sold_windows) {
        const mw = res.market_sold_windows;
        const summaryStr = ["7", "15", "30", "60", "90"]
          .map((d) => `${d}d: ${mw[d] ? mw[d].sold_items : 0} sold ($${Number(mw[d] ? mw[d].revenue_usd : 0).toLocaleString()})`)
          .join(" • ");
        prBanner.className = "alert-banner ok";
        prBanner.textContent = `Live Sold History (${res.historical_sold_source || "RapidAPI"}): ${summaryStr}`;
        prBanner.classList.remove("hidden");
      } else if (res.historical_sold_error) {
        prBanner.className = "alert-banner warn";
        prBanner.textContent = `Sold-date API limit/error (${res.historical_sold_error}) — showing live eBay Browse & getItem Sold Qty.`;
        prBanner.classList.remove("hidden");
      } else if (!res.apify_configured && !res.rapidapi_configured && !res.historical_sold_source) {
        prBanner.className = "alert-banner info";
        prBanner.textContent = "Showing live eBay Browse & getItem Sold Qty. Add APIFY_TOKEN ($5/mo free, no card) or RAPIDAPI_KEY in Render Environment to unlock 7/15/30/60/90d sold-date windows.";
        prBanner.classList.remove("hidden");
      } else {
        prBanner.classList.add("hidden");
      }
    }
    $("pr-stat-active").textContent = res.summary.total_active_listings.toLocaleString();
    $("pr-stat-avg").textContent = `$${res.summary.average_price_usd.toFixed(2)}`;
    $("pr-stat-comp").textContent = res.summary.competition_level;
    $("pr-stat-opp").textContent = `${res.summary.average_opportunity_score}/100`;
    $("pr-results-title").textContent = `Results for "${res.query}" (${res.products.length} listings • ${res.category_scope || "eBay USA"})`;
    $("pr-results-meta").textContent = `Source: ${res.data_source} • Fetched: ${res.fetched_at}`;

    const tbody = $("pr-table-body");
    tbody.innerHTML = res.products.map((p, idx) => {
      let salesCell = `<span class="badge neutral">Not exposed</span>`;
      if (p.sales_by_window && (p.sales_by_window["30"] != null || p.sales_by_window["90"] != null)) {
        const w = p.sales_by_window;
        const winLine = `<div class="meta-text">7d:${w["7"] ?? 0} • 15d:${w["15"] ?? 0} • 60d:${w["60"] ?? 0} • 90d:${w["90"] ?? 0}</div>`;
        const totalLine = p.total_listing_sold_qty != null ? `<div class="meta-text">eBay Total: ${p.total_listing_sold_qty}</div>` : "";
        const revLine = p.total_sales_value_usd != null ? `<div class="meta-text">$${Number(p.total_sales_value_usd).toLocaleString()} value (30d)</div>` : "";
        salesCell = `<span class="badge ok">${w["30"] ?? 0} sold (30d)</span>${winLine}${totalLine}${revLine}`;
      } else if (p.verified_sales_30d != null) {
        const lifeLine = p.total_listing_sold_qty != null ? `<div class="meta-text">${p.total_listing_sold_qty} total sold</div>` : "";
        const revLine = p.total_sales_value_usd != null ? `<div class="meta-text">$${Number(p.total_sales_value_usd).toLocaleString()} value (30d)</div>` : "";
        salesCell = `<span class="badge ok">${p.verified_sales_30d} sold (30d)</span>${lifeLine}${revLine}`;
      } else if (p.total_listing_sold_qty != null) {
        const subLine = p.tracked_delta_qty > 0
          ? `<div class="meta-text">+${p.tracked_delta_qty} new (${p.tracked_delta_days || 0}d)</div>`
          : ((p.total_sales_value_usd ?? p.estimated_monthly_revenue ?? p.lifetime_revenue_usd) != null ? `<div class="meta-text">$${Number(p.total_sales_value_usd ?? p.estimated_monthly_revenue ?? p.lifetime_revenue_usd).toLocaleString()} total value</div>` : "");
        salesCell = `<span class="badge info">${p.total_listing_sold_qty} sold</span>${subLine}`;
      }
      return `
      <tr>
        <td>
          <div class="prod-cell">
            <img class="prod-thumb" src="${esc(p.image_url || "")}" alt="" onerror="this.style.visibility='hidden'" />
            <div>
              <a class="prod-title-link" href="${esc(p.item_web_url)}" target="_blank" rel="noopener">${esc(p.title)}</a>
              <div class="meta-text">${esc(p.category_name)}</div>
            </div>
          </div>
        </td>
        <td><strong>$${Number(p.price_usd).toFixed(2)}</strong></td>
        <td>${salesCell}</td>
        <td>${p.active_listings_count ?? "-"}</td>
        <td><span class="badge ${p.competition_level === "Low" ? "ok" : p.competition_level === "Medium" ? "info" : "warn"}">${esc(p.competition_level || "-")}</span></td>
        <td><strong>${p.opportunity_score ?? "-"}</strong></td>
        <td>${esc(p.seller_username || "N/A")} ${p.seller_feedback_percent != null ? `(${p.seller_feedback_percent}%)` : ""}</td>
        <td>
          <div class="btn-row">
            <button class="btn btn-secondary btn-sm" data-detail-pr="${idx}">Details</button>
            <button class="btn btn-ghost btn-sm" data-save-pr="${idx}">Save</button>
          </div>
        </td>
      </tr>
    `;
    }).join("");

    tbody.querySelectorAll("[data-detail-pr]").forEach((btn) => {
      btn.addEventListener("click", () => openProductModal(state.currentResearchProducts[Number(btn.dataset.detailPr)]));
    });
    tbody.querySelectorAll("[data-save-pr]").forEach((btn) => {
      btn.addEventListener("click", () => saveProductToAccount(state.currentResearchProducts[Number(btn.dataset.savePr)], btn));
    });
  }

  // ---- Module 1B: Competitor Research (Zik Analytics Style) ----
  async function handleCompetitorSearch(e) {
    e.preventDefault();
    const seller = $("cr-seller").value.trim();
    if (!seller) return;
    $("cr-error").classList.add("hidden");
    $("cr-empty").classList.add("hidden");
    $("cr-loading").classList.remove("hidden");

    const payload = {
      seller_username: seller,
      category_id: $("cr-category") ? $("cr-category").value : "all",
      subcategory_id: ($("cr-subcategory") && $("cr-subcategory").value !== "all") ? $("cr-subcategory").value : null,
      query: $("cr-query") ? ($("cr-query").value.trim() || null) : null,
      window_days: state.competitorWindowDays || 30,
      exclude_private_label: $("cr-exclude-pl") ? $("cr-exclude-pl").checked : false,
      limit: 100,
    };

    try {
      const res = await MarketLensAPI.post("/api/competitor/analyze", payload);
      state.currentCompetitorSessionId = res.session_id;
      state.currentCompetitorData = res;
      renderCompetitorResults(res);
    } catch (err) {
      $("cr-error").textContent = err.message;
      $("cr-error").classList.remove("hidden");
      $("cr-results-wrap").classList.add("hidden");
    } finally {
      $("cr-loading").classList.add("hidden");
    }
  }

  function renderCompetitorResults(res) {
    if (!res) return;
    $("cr-results-wrap").classList.remove("hidden");
    const wKey = String(state.competitorWindowDays || res.selected_window_days || 30);
    const win = (res.windows && res.windows[wKey]) || res.summary || {};

    $("cr-stat-active").textContent = Number(win.active_listings || 0).toLocaleString();
    $("cr-stat-catalog").textContent = `Fetched ${win.fetched_listings || 0} • Catalog Value: $${Number(win.catalog_value_usd || 0).toFixed(2)}`;

    $("cr-stat-sold-label").textContent = win.verified_sold_items != null
      ? `Sold Items (${wKey}d Verified)`
      : `Live Sold Qty (eBay getItem)`;
    if (win.verified_sold_items != null) {
      $("cr-stat-sold").textContent = Number(win.verified_sold_items).toLocaleString();
      $("cr-stat-lifetime").textContent = `Live Listing Sold Total: ${Number(win.lifetime_tracked_sold_qty || 0).toLocaleString()}`;
    } else {
      $("cr-stat-sold").textContent = Number(win.lifetime_tracked_sold_qty || 0).toLocaleString();
      const deltaNote = win.tracked_snapshot_delta_qty > 0 ? `+${win.tracked_snapshot_delta_qty} New Observed • ` : "";
      $("cr-stat-lifetime").textContent = `${deltaNote}Exact ${wKey}d requires eBay Insights`;
    }

    $("cr-stat-rev-label").textContent = win.verified_revenue_usd != null
      ? `Sales Earnings (${wKey}d Verified)`
      : `Total Sold Value (Live)`;
    if (win.verified_revenue_usd != null) {
      $("cr-stat-revenue").textContent = `$${Number(win.verified_revenue_usd).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    } else {
      $("cr-stat-revenue").textContent = `$${Number(win.lifetime_tracked_revenue_usd || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    }
    $("cr-stat-avg").textContent = `Avg Price: $${Number(win.average_price_usd || 0).toFixed(2)}`;

    $("cr-stat-velocity").textContent = `${win.top_performers_count || 0} High / ${win.low_performers_count || 0} Low`;
    $("cr-stat-pl").textContent = `Private Label Flagged: ${win.private_label_count || 0}`;

    const banner = $("cr-honesty-banner");
    if (res.verified_sales_available) {
      banner.className = "alert-banner ok";
      const srcLabel = res.historical_sold_source || "eBay Marketplace Insights API";
      banner.textContent = `Live ${wKey}-day sales & earnings from ${srcLabel} across 7 / 15 / 30 / 60 / 90d windows, combined with Browse getItems sold counts.`;
    } else if (res.historical_sold_error) {
      banner.className = "alert-banner warn";
      banner.textContent = `Third-party sold API paused/error: ${res.historical_sold_error}. Showing live eBay Browse & getItem Sold Qty (${Number(win.lifetime_tracked_sold_qty || 0).toLocaleString()} units sold, $${Number(win.lifetime_tracked_revenue_usd || 0).toLocaleString()} total value).`;
    } else if (res.apify_configured || res.rapidapi_configured) {
      banner.className = "alert-banner info";
      banner.textContent = `APIFY_TOKEN is active — showing 100% live eBay Browse catalog & getItem Sold Qty (${Number(win.lifetime_tracked_sold_qty || 0).toLocaleString()} units sold, $${Number(win.lifetime_tracked_revenue_usd || 0).toLocaleString()} total value). No 90d sold transactions matched this store's sampled items.`;
    } else {
      banner.className = "alert-banner info";
      banner.textContent = `Showing 100% live eBay Browse catalog & getItem/getItems real Sold Qty (${Number(win.lifetime_tracked_sold_qty || 0).toLocaleString()} units sold, $${Number(win.lifetime_tracked_revenue_usd || 0).toLocaleString()} total value) — zero estimates. For 7/15/30/60/90d sold dates, add APIFY_TOKEN ($5/mo free, no card) or RAPIDAPI_KEY in Render Environment.`;
    }
    banner.classList.remove("hidden");

    $("cr-results-title").textContent = `Store "${res.seller_username}" — ${(res.products || []).length} Listings (${res.category_label})`;
    $("cr-results-meta").textContent = `Source: ${res.data_source} • Fetched: ${res.fetched_at}`;
    $("cr-col-window-sold").textContent = res.verified_sales_available ? `Sold (${wKey}d)` : ((res.apify_configured || res.rapidapi_configured) ? `Sold (${wKey}d)` : `Sold (${wKey}d Key Needed)`);

    // Re-sort client-side so top-selling live items stay on top
    const sortedProducts = [...(res.products || [])].sort((a, b) => {
      const aw = (a.sales_by_window && a.sales_by_window[wKey] != null) ? a.sales_by_window[wKey] : -1;
      const bw = (b.sales_by_window && b.sales_by_window[wKey] != null) ? b.sales_by_window[wKey] : -1;
      if (bw !== aw) return bw - aw;
      const al = a.total_listing_sold_qty != null ? a.total_listing_sold_qty : -1;
      const bl = b.total_listing_sold_qty != null ? b.total_listing_sold_qty : -1;
      if (bl !== al) return bl - al;
      const ad = a.tracked_delta_qty != null ? a.tracked_delta_qty : -1;
      const bd = b.tracked_delta_qty != null ? b.tracked_delta_qty : -1;
      if (bd !== ad) return bd - ad;
      return (b.opportunity_score || 0) - (a.opportunity_score || 0);
    });

    const tbody = $("cr-table-body");
    if (!sortedProducts.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="meta-text">No active listings matched this seller and filter.</td></tr>`;
      return;
    }

    tbody.innerHTML = sortedProducts.map((p, idx) => {
      const wSold = p.sales_by_window ? p.sales_by_window[wKey] : p.verified_sales_30d;
      let soldBadge = `<span class="badge neutral">${res.verified_sales_available ? "0 in 100-sample" : (res.historical_sold_error ? "See Total →" : ((res.apify_configured || res.rapidapi_configured) ? "See Total →" : "Insights Key Req."))}</span>`;
      if (wSold != null) {
        soldBadge = `<span class="badge ok">${wSold} verified</span>`;
      } else if (p.tracked_delta_qty != null && p.tracked_delta_qty > 0) {
        soldBadge = `<span class="badge ok" title="${esc(p.velocity_source || "")}">+${p.tracked_delta_qty} (${p.tracked_delta_days || 0}d obs.)</span>`;
      }
      const plBadge = p.is_private_label
        ? `<span class="badge warn" title="${esc(p.private_label_reason || "")}">Private Label</span>`
        : `<span class="badge neutral">${esc(p.brand_type || "Standard")}</span>`;
      const deltaTag = p.tracked_delta_qty != null ? ` <span class="badge ok">+${p.tracked_delta_qty} new</span>` : "";
      return `
        <tr>
          <td>
            <div class="prod-cell">
              <img class="prod-thumb" src="${esc(p.image_url || "")}" alt="" onerror="this.style.visibility='hidden'" />
              <div>
                <a class="prod-title-link" href="${esc(p.item_web_url)}" target="_blank" rel="noopener">${esc(p.title)}</a>
                <div class="badge-row" style="margin-top:4px;">
                  <span class="meta-text">${esc(p.category_name)}</span>
                  ${plBadge}
                </div>
              </div>
            </div>
          </td>
          <td><strong>$${Number(p.price_usd || 0).toFixed(2)}</strong></td>
          <td>${soldBadge}</td>
          <td>${p.total_listing_sold_qty != null ? `<strong>${p.total_listing_sold_qty}</strong> <span class="meta-text">total</span>${deltaTag}` : `<span class="meta-text">Not exposed</span>`}</td>
          <td>$${Number(p.estimated_unit_profit || 0).toFixed(2)}</td>
          <td><strong>${p.opportunity_score ?? "-"}</strong></td>
          <td class="meta-text">${p.last_sold_date ? esc(String(p.last_sold_date).slice(0, 10)) : (p.listing_age_days ? `${p.listing_age_days}d active` : "-")}</td>
          <td>
            <div class="btn-row">
              <button class="btn btn-secondary btn-sm" data-detail-cr="${idx}">Details</button>
              <button class="btn btn-ghost btn-sm" data-save-cr="${idx}">Save</button>
            </div>
          </td>
        </tr>
      `;
    }).join("");

    tbody.querySelectorAll("[data-detail-cr]").forEach((btn) => {
      btn.addEventListener("click", () => openProductModal(sortedProducts[Number(btn.dataset.detailCr)]));
    });
    tbody.querySelectorAll("[data-save-cr]").forEach((btn) => {
      btn.addEventListener("click", () => saveProductToAccount(sortedProducts[Number(btn.dataset.saveCr)]));
    });
  }

  // ---- Module 2: Title Builder ----
  function updateTitleCharCounter() {
    const len = $("tb-seed").value.length;
    $("tb-char-count").textContent = len;
    const badge = $("tb-char-status");
    if (len <= 80) {
      badge.className = "badge ok";
      badge.textContent = `${80 - len} chars remaining`;
    } else {
      badge.className = "badge danger";
      badge.textContent = `${len - 80} chars over eBay limit`;
    }
  }

  async function handleTitleBuilder(e) {
    e.preventDefault();
    const seed = $("tb-seed").value.trim();
    if (!seed) return;
    const refs = $("tb-refs").value.split("\n").map((s) => s.trim()).filter(Boolean);
    try {
      const secondary = ($("tb-secondary")?.value || "").split(",").map((s) => s.trim()).filter(Boolean);
      const features = ($("tb-features")?.value || "").split(",").map((s) => s.trim()).filter(Boolean);
      const res = await MarketLensAPI.post("/api/title-builder/analyze", {
        seed_input: seed,
        reference_titles: refs.length ? refs : null,
        use_live_ebay_data: $("tb-live").checked,
        max_variations: 5,
        primary_keyword: ($("tb-primary")?.value || "").trim() || null,
        secondary_keywords: secondary.length ? secondary : null,
        brand: ($("tb-brand")?.value || "").trim() || null,
        product_type: ($("tb-product-type")?.value || "").trim() || null,
        key_features: features.length ? features : null,
        material: ($("tb-material")?.value || "").trim() || null,
        size: ($("tb-size")?.value || "").trim() || null,
        color: ($("tb-color")?.value || "").trim() || null,
        target_buyer: ($("tb-buyer-intent")?.value || "").trim() || null,
      });

      $("tb-empty-intel").classList.add("hidden");
      $("tb-source-badge").textContent = `${res.analyzed_titles_count} titles analyzed`;
      if (res.api_notice) {
        $("tb-notice").textContent = res.api_notice;
        $("tb-notice").classList.remove("hidden");
      } else {
        $("tb-notice").classList.add("hidden");
      }

      if (res.removed_unnecessary_words.length) {
        $("tb-removed-wrap").classList.remove("hidden");
        $("tb-removed-chips").innerHTML = res.removed_unnecessary_words.map((w) => `<span class="chip removed">${esc(w)}</span>`).join("");
      } else {
        $("tb-removed-wrap").classList.add("hidden");
      }

      $("tb-keywords-wrap").classList.remove("hidden");
      $("tb-keyword-chips").innerHTML = res.top_keywords.map((k) =>
        `<span class="chip">${esc(k.keyword)} <strong>(${k.frequency})</strong></span>`
      ).join("");

      $("tb-suggestions-card").classList.remove("hidden");
      $("tb-suggestions-list").innerHTML = res.suggestions.map((s) => `
        <div class="suggestion-item">
          <div>
            <div class="suggestion-title">${esc(s.title)}</div>
            <div class="suggestion-meta">
              <span>${esc(s.strategy)}</span>
              <span>Length: <strong>${s.character_count}/80</strong></span>
              <span>SEO Score: <strong>${s.seo_score}/100</strong></span>
            </div>
          </div>
          <button class="btn btn-secondary btn-sm" data-copy-title="${esc(s.title)}">Copy Title</button>
        </div>
      `).join("");

      $("tb-suggestions-list").querySelectorAll("[data-copy-title]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          await navigator.clipboard.writeText(btn.dataset.copyTitle);
          toast("Title copied to clipboard!");
        });
      });
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // ---- Module 3: Profit Calculator ----
  async function runProfitCalculation() {
    const selling = parseFloat($("pc-selling").value) || 0;
    if (selling <= 0) return;
    const store = $("pc-store").checked;
    const payload = {
      selling_price: selling,
      buyer_paid_shipping: parseFloat($("pc-buyer-ship").value) || 0,
      supplier_cost: parseFloat($("pc-supplier").value) || 0,
      shipping_cost: parseFloat($("pc-shipping").value) || 0,
      ebay_fvf_percent: parseFloat($("pc-fvf").value) || 0,
      per_order_fee: $("pc-order-fee").value !== "" ? parseFloat($("pc-order-fee").value) : null,
      payment_processing_percent: parseFloat($("pc-pay-pct").value) || 0,
      advertising_percent: parseFloat($("pc-ads").value) || 0,
      buyer_sales_tax_percent: parseFloat($("pc-tax").value) || 0,
      additional_expenses: parseFloat($("pc-extra").value) || 0,
      international_fee_enabled: $("pc-intl").checked,
      store_subscriber: store,
    };

    try {
      const r = await MarketLensAPI.post("/api/profit/calculate", payload);
      $("pc-net-profit").textContent = `$${r.estimated_net_profit.toFixed(2)}`;
      $("pc-net-profit").style.color = r.is_profitable ? "#10b981" : "#ef4444";
      $("pc-margin").textContent = `${r.profit_margin_percent.toFixed(1)}%`;
      $("pc-roi").textContent = `${r.roi_percent.toFixed(1)}%`;
      $("pc-breakeven").textContent = `$${r.breakeven_selling_price.toFixed(2)}`;

      const status = $("pc-status-badge");
      status.className = r.is_profitable ? "badge ok" : "badge danger";
      status.textContent = r.is_profitable ? "Profitable" : "Loss / Below Break-Even";

      $("pc-breakdown-list").innerHTML = `
        <div class="breakdown-item"><span>Gross Revenue</span><strong>$${r.gross_revenue.toFixed(2)}</strong></div>
        <div class="breakdown-item"><span>Total Product Cost (Supplier + Ship)</span><strong>$${r.total_product_cost.toFixed(2)}</strong></div>
        <div class="breakdown-item"><span>eBay Final Value Fee (${r.inputs.effective_fvf_percent}%)</span><strong>$${r.ebay_final_value_fee.toFixed(2)}</strong></div>
        <div class="breakdown-item"><span>eBay Per-Order Fee</span><strong>$${r.ebay_per_order_fee.toFixed(2)}</strong></div>
        <div class="breakdown-item"><span>Advertising Fee (${r.inputs.advertising_percent}%)</span><strong>$${r.advertising_fee.toFixed(2)}</strong></div>
        <div class="breakdown-item"><span>Other Fees (Payment/Intl/Extra)</span><strong>$${(r.payment_processing_fee + r.international_fee + r.additional_expenses).toFixed(2)}</strong></div>
        <div class="breakdown-item"><span>Total Selling Expenses</span><strong>$${r.total_selling_expenses.toFixed(2)}</strong></div>
      `;

      MarketLensCharts.drawDonutChart(
        "profit-donut-chart",
        [
          { value: r.total_product_cost, color: "#3b82f6" },
          { value: r.total_selling_expenses, color: "#f59e0b" },
          { value: Math.max(0, r.estimated_net_profit), color: "#10b981" },
        ],
        `${r.profit_margin_percent.toFixed(1)}%`
      );
    } catch (_) {}
  }

  // ---- Module 5B: Supplier Intelligence (3-Part US Sourcing & 100k Catalog Suite) ----
  function switchSupplierTab(tabName) {
    document.querySelectorAll(".si-subtab").forEach((b) => {
      const active = b.dataset.siTab === tabName;
      b.classList.toggle("active", active);
      b.classList.toggle("btn-primary", active);
      b.classList.toggle("btn-secondary", !active && tabName !== "saved" && b.dataset.siTab !== "saved");
    });
    document.querySelectorAll(".si-panel").forEach((p) => {
      p.classList.toggle("hidden", p.id !== `si-panel-${tabName}`);
    });
    if (tabName === "saved") loadSavedSuppliers();
    if (tabName === "catalog") loadCatalogRunsList();
  }

  async function handleFindUsSuppliers(e) {
    e.preventDefault();
    const btn = $("btn-si-find");
    const notice = $("si-finder-notice");
    const loadMoreBtn = $("btn-si-load-more");
    btn.disabled = true;
    btn.textContent = "Scanning US Suppliers...";
    if (loadMoreBtn) loadMoreBtn.classList.add("hidden");
    notice.className = "alert-banner info";
    notice.textContent = "Discovering & live-inspecting direct US dropship-friendly suppliers (excluding marketplaces)...";
    notice.classList.remove("hidden");

    try {
      const res = await MarketLensAPI.post("/api/suppliers/discover", {
        category: $("si-find-category").value,
        keyword: $("si-find-keyword").value.trim() || null,
        require_blind_shipping: $("si-find-blind").checked,
        require_fast_24h: $("si-find-24h").checked,
        free_account_only: $("si-find-free") ? $("si-find-free").checked : true,
        max_results: 8,
      });
      state.supplierDiscovered = res.suppliers || [];
      state.supplierDiscovered.forEach((s) => {
        if (s.domain && !state.supplierSeenDomains.includes(s.domain)) {
          state.supplierSeenDomains.push(s.domain);
        }
      });

      if (res.pool_exhausted || !state.supplierDiscovered.length) {
        if (!res.pool_exhausted && (res.below_threshold_count || 0) > 0) {
          notice.className = "alert-banner warn";
          notice.textContent = `Found ${res.below_threshold_count} supplier(s) but none have a verified contact (email or WhatsApp), so they cannot be contacted by email. Try another category, or click "Find New US Suppliers" again for the next best matches.`;
        } else {
          notice.className = "alert-banner warn";
          notice.textContent = `All unseen $0/mo US suppliers in "${res.category}" have already been shown. Click "Reset Seen Suppliers" to view them again or choose another category.`;
        }
      } else {
        notice.className = "alert-banner ok";
        notice.textContent = `Discovered & live-checked ${res.total_found} fresh $0/mo US suppliers for ${res.category}, ranked by Responsiveness Score (most likely to send a catalog within 24 hours first; never repeats previously shown). Click "Inspect & Email" to request their catalog CSV/XLSX.`;
      }
      renderDiscoveredSuppliers(state.supplierDiscovered);
      if (loadMoreBtn) loadMoreBtn.classList.toggle("hidden", !(state.supplierDiscovered.length > 0 && !res.pool_exhausted));
    } catch (err) {
      notice.className = "alert-banner error";
      notice.textContent = err.message;
    } finally {
      btn.disabled = false;
      btn.innerHTML = "&#128269; Find New US Suppliers";
    }
  }

  async function handleLoadMoreSuppliers() {
    const btn = $("btn-si-load-more");
    const notice = $("si-finder-notice");
    if (!btn) return;
    btn.disabled = true;
    btn.textContent = "Loading more suppliers...";
    notice.className = "alert-banner info";
    notice.textContent = "Finding more fresh suppliers...";
    notice.classList.remove("hidden");
    try {
      const res = await MarketLensAPI.post("/api/suppliers/discover", {
        category: $("si-find-category").value,
        keyword: $("si-find-keyword").value.trim() || null,
        require_blind_shipping: $("si-find-blind").checked,
        require_fast_24h: $("si-find-24h").checked,
        free_account_only: $("si-find-free") ? $("si-find-free").checked : true,
        max_results: 8,
      });
      const newSuppliers = (res.suppliers || []).filter(s => !state.supplierDiscovered.some(x => x.domain === s.domain));
      state.supplierDiscovered = state.supplierDiscovered.concat(newSuppliers);
      newSuppliers.forEach((s) => {
        if (s.domain && !state.supplierSeenDomains.includes(s.domain)) {
          state.supplierSeenDomains.push(s.domain);
        }
      });
      if (!newSuppliers.length) {
        notice.className = "alert-banner warn";
        notice.textContent = res.pool_exhausted
          ? `All unseen $0/mo US suppliers in "${res.category}" have already been shown. Click "Reset Seen Suppliers" to view them again or choose another category.`
          : `No more new suppliers passed the verified-contact filter right now. Try again or change category.`;
        btn.classList.add("hidden");
      } else {
        notice.className = "alert-banner ok";
        notice.textContent = `Loaded ${newSuppliers.length} more fresh suppliers (total ${state.supplierDiscovered.length}).`;
        btn.classList.toggle("hidden", !!res.pool_exhausted);
      }
      renderDiscoveredSuppliers(state.supplierDiscovered);
    } catch (err) {
      notice.className = "alert-banner error";
      notice.textContent = err.message;
    } finally {
      btn.disabled = false;
      btn.textContent = "Load More Suppliers";
    }
  }

  async function handleResetSupplierHistory() {
    const notice = $("si-finder-notice");
    try {
      const cat = $("si-find-category") ? $("si-find-category").value : "";
      const q = cat ? `?category=${encodeURIComponent(cat)}` : "";
      const res = await MarketLensAPI.del(`/api/suppliers/history${q}`);
      state.supplierSeenDomains = [];
      state.supplierDiscovered = [];
      const loadMoreBtn = $("btn-si-load-more");
      if (loadMoreBtn) loadMoreBtn.classList.add("hidden");
      notice.className = "alert-banner info";
      notice.textContent = `Cleared ${res.cleared_count || 0} seen supplier(s) for ${cat || "all categories"}. Click "Find New US Suppliers" to discover fresh suppliers again.`;
      notice.classList.remove("hidden");
      renderDiscoveredSuppliers([]);
    } catch (err) {
      notice.className = "alert-banner error";
      notice.textContent = err.message;
      notice.classList.remove("hidden");
    }
  }

  function renderDiscoveredSuppliers(suppliers) {
    const grid = $("si-finder-grid");
    if (!suppliers.length) {
      grid.innerHTML = `<div class="empty-state card" style="grid-column:1/-1;"><h3>No Suppliers Found</h3><p>Try a broader category or keyword.</p></div>`;
      return;
    }
    grid.innerHTML = suppliers.map((s, idx) => {
      const sig = s.signals || {};
      const resp = s.responsiveness || {};
      const rs = resp.signals || {};
      const score = resp.score != null ? Number(resp.score) : null;
      const scoreBadge = score == null ? "" : `<span class="badge ${score >= 70 ? "ok" : score >= 50 ? "info" : score >= 35 ? "warn" : "neutral"}">Responsiveness: ${score}/100${resp.label ? ` (${esc(resp.label)})` : ""}</span>`;
      const mark = (on) => on ? '<span style="color:#10b981;">&#10003;</span>' : '<span class="meta-text">&#8212;</span>';
      return `
        <article class="card" style="display:flex;flex-direction:column;gap:10px;">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
            <div>
              <h4 style="margin:0;">${esc(s.name || s.domain)}</h4>
              <a class="meta-text" href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.domain)} &nearr;</a>
            </div>
            <span class="badge ${s.reachable ? "ok" : "warn"}">${s.reachable ? "Live Verified" : "Check Link"}</span>
            ${s.requirements_met ? '<span class="badge ok" title="Verified contact + public catalog + freshness/24h dispatch">Meets Requirements</span>' : ''}
            ${s.fallback ? '<span class="badge warn" title="Fallback: no verified contact, closest match shown">Fallback</span>' : ''}
          </div>
          <p class="meta-text" style="margin:0;">${esc(s.description || s.dropship_friendly || "US Wholesale Supplier")}</p>
          <div class="badge-row">
            <span class="badge ok">${esc(s.fee_model || "$0/mo Free Account")}</span>
            <span class="badge ${sig.blind_shipping_confirmed ? "ok" : "neutral"}">${esc(s.blind_shipping || "Confirm blind box")}</span>
            <span class="badge ${sig.fast_dispatch_confirmed ? "ok" : "neutral"}">${esc(s.dispatch_speed || "Verify dispatch")}</span>
            <span class="badge info">${esc(s.signup_ease || s.discovery_source || "US Direct")}</span>
          </div>
          <div class="meta-text">
            <strong>Email:</strong> ${s.primary_email ? `<span style="color:#10b981;">${esc(s.primary_email)}</span>` : "Check contact / wholesale form"}
          </div>
          ${scoreBadge ? `<div>${scoreBadge}</div>` : ""}
          <div class="meta-text" style="line-height:1.7;">
            ${mark(rs.verified_email)} Verified business email<br/>
            ${mark(rs.whatsapp_contact)} WhatsApp number${s.whatsapp_number ? `: ${esc(s.whatsapp_number)}` : ""}<br/>
            ${mark(rs.public_catalog_link)} Public catalog / price-list link${s.catalog_url ? ` <a href="${esc(s.catalog_url)}" target="_blank" rel="noopener">Open &nearr;</a>` : ""}<br/>
            ${mark(rs.active_listings)} Active listings on website<br/>
            ${mark(rs.recent_activity)} Recent website activity<br/>
            ${mark(rs.fast_response_or_dispatch)} Fast response / 24h dispatch${sig.response_time_hint ? ` <span class="meta-text">(${esc(sig.response_time_hint)})</span>` : ""}
          </div>
          <div class="btn-row" style="margin-top:auto;">
            <button class="btn btn-primary btn-sm" style="flex:1" data-si-inspect-idx="${idx}">Inspect &amp; Email &rarr;</button>
            <button class="btn btn-secondary btn-sm" data-si-save-idx="${idx}">Save</button>
          </div>
        </article>
      `;
    }).join("");

    grid.querySelectorAll("[data-si-inspect-idx]").forEach((b) => {
      b.addEventListener("click", () => {
        const sup = state.supplierDiscovered[Number(b.dataset.siInspectIdx)];
        if (!sup) return;
        $("si-inspect-url").value = sup.url;
        $("si-inspect-cat").value = $("si-find-category").value;
        switchSupplierTab("inspector");
        renderInspectedSupplier(sup);
      });
    });
    grid.querySelectorAll("[data-si-save-idx]").forEach((b) => {
      b.addEventListener("click", async () => {
        const sup = state.supplierDiscovered[Number(b.dataset.siSaveIdx)];
        if (!sup) return;
        await saveSupplierRecordUI(sup, "saved", b);
      });
    });
  }

  async function handleInspectSupplierLink(e) {
    e.preventDefault();
    const url = $("si-inspect-url").value.trim();
    if (!url) return;
    const btn = $("btn-si-inspect");
    const errBox = $("si-inspect-error");
    errBox.classList.add("hidden");
    btn.disabled = true;
    btn.textContent = "Inspecting site...";
    try {
      const res = await MarketLensAPI.post("/api/suppliers/inspect", {
        url,
        category: $("si-inspect-cat").value.trim() || "Home & Kitchen",
      });
      if (res.is_middleman_blocked) {
        errBox.textContent = res.warning || "Marketplace/middleman domain blocked.";
        errBox.classList.remove("hidden");
        $("si-inspect-result").classList.add("hidden");
        return;
      }
      renderInspectedSupplier(res);
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "Inspect Website & Emails";
    }
  }

  function updateOutreachLinks() {
    const to = ($("si-email-to").value || "").trim();
    const sub = $("si-email-subject").value || "";
    const body = $("si-email-body").value || "";
    $("btn-si-mailto").href = `mailto:${encodeURIComponent(to)}?subject=${encodeURIComponent(sub)}&body=${encodeURIComponent(body)}`;
    $("btn-si-gmail").href = `https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(to)}&su=${encodeURIComponent(sub)}&body=${encodeURIComponent(body)}`;
  }

  function renderInspectedSupplier(sup) {
    state.supplierInspected = sup;
    $("si-inspect-result").classList.remove("hidden");
    $("si-insp-name").textContent = sup.name || sup.domain;
    $("si-insp-domain").innerHTML = `<a href="${esc(sup.url)}" target="_blank" rel="noopener">${esc(sup.url)} &nearr;</a> &bull; HTTP ${sup.http_status || "Checked"}`;

    const sig = sup.signals || {};
    $("si-insp-details").innerHTML = `
      <div class="breakdown-item"><span>US Warehouse Signals</span><strong>${sig.us_warehouse_confirmed ? "Confirmed on Site" : "Verify via Email"}</strong></div>
      <div class="breakdown-item"><span>Blind / Plain Packaging</span><strong>${esc(sup.blind_shipping || "-")}</strong></div>
      <div class="breakdown-item"><span>Dispatch Speed</span><strong>${esc(sup.dispatch_speed || "-")}</strong></div>
      <div class="breakdown-item"><span>Dropship Program</span><strong>${esc(sup.dropship_friendly || "-")}</strong></div>
      <div class="breakdown-item"><span>Catalog Feed Format</span><strong>${esc(sup.catalog_formats || "Request CSV/XLSX")}</strong></div>
      <div class="breakdown-item"><span>Detected Phones</span><strong>${(sup.phones && sup.phones.length) ? esc(sup.phones.join(", ")) : "Not listed on page"}</strong></div>
      <div class="breakdown-item"><span>Wholesale Application</span><strong>${sup.wholesale_url ? `<a href="${esc(sup.wholesale_url)}" target="_blank" rel="noopener">Open Wholesale Page &nearr;</a>` : `<a href="${esc(sup.contact_url || sup.url)}" target="_blank" rel="noopener">Open Contact Page &nearr;</a>`}</strong></div>
      <div class="breakdown-item"><span>eBay USA Fit</span><strong>${esc(sup.ebay_fit || "US Direct Check")}</strong></div>
    `;

    const emailDraft = sup.outreach_email || {};
    $("si-email-to").value = sup.primary_email || "";
    $("si-email-subject").value = emailDraft.subject || "";
    $("si-email-body").value = emailDraft.body || "";
    updateOutreachLinks();
  }

  async function saveSupplierRecordUI(sup, statusLabel = "saved", btnEl = null) {
    try {
      await MarketLensAPI.post("/api/suppliers/saved", {
        name: sup.name || sup.domain,
        website_url: sup.url || sup.website_url,
        category: $("si-inspect-cat")?.value || $("si-find-category")?.value || "Home & Kitchen",
        emails: sup.emails || [],
        primary_email: sup.primary_email || "",
        phone: (sup.phones && sup.phones[0]) || sup.phone || "",
        contact_url: sup.contact_url || "",
        wholesale_url: sup.wholesale_url || "",
        dispatch_speed: sup.dispatch_speed || "",
        blind_shipping: sup.blind_shipping || "",
        dropship_friendly: sup.dropship_friendly || "",
        catalog_formats: sup.catalog_formats || "",
        signals: sup.signals || {},
        status: statusLabel,
      });
      if (btnEl) {
        btnEl.textContent = statusLabel === "emailed" ? "Emailed ✓" : "Saved ✓";
        btnEl.disabled = true;
      }
      toast(`Supplier "${sup.name || sup.domain}" saved to database!`);
      loadSavedSuppliers();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function loadSavedSuppliers() {
    try {
      const res = await MarketLensAPI.get("/api/suppliers/saved");
      const items = res.suppliers || [];
      if ($("si-saved-count")) $("si-saved-count").textContent = items.length;
      const tbody = $("si-saved-tbody");
      if (!tbody) return;
      if (!items.length) {
        tbody.innerHTML = `<tr><td colspan="6" class="meta-text">No saved US suppliers yet. Discover or inspect a supplier first.</td></tr>`;
        return;
      }
      tbody.innerHTML = items.map((s) => `
        <tr>
          <td>
            <a class="prod-title-link" href="${esc(s.website_url)}" target="_blank" rel="noopener">${esc(s.name)}</a>
            <div class="meta-text">${esc(s.domain)}</div>
          </td>
          <td>${esc(s.category)}</td>
          <td>${s.primary_email ? esc(s.primary_email) : (s.contact_url ? `<a href="${esc(s.contact_url)}" target="_blank" rel="noopener">Contact Page</a>` : "-")}</td>
          <td><div class="meta-text">${esc(s.blind_shipping)}<br/>${esc(s.dispatch_speed)}</div></td>
          <td><span class="badge ${s.status === "emailed" ? "ok" : "info"}">${esc(s.status)}</span></td>
          <td>
            <div class="btn-row">
              <button class="btn btn-secondary btn-sm" data-load-sup="${esc(s.website_url)}">Inspect</button>
              <button class="btn btn-ghost btn-sm" data-del-sup="${esc(s.id)}">Remove</button>
            </div>
          </td>
        </tr>
      `).join("");

      tbody.querySelectorAll("[data-load-sup]").forEach((b) => {
        b.addEventListener("click", () => {
          $("si-inspect-url").value = b.dataset.loadSup;
          switchSupplierTab("inspector");
          $("si-inspect-form").dispatchEvent(new Event("submit", { cancelable: true }));
        });
      });
      tbody.querySelectorAll("[data-del-sup]").forEach((b) => {
        b.addEventListener("click", async () => {
          try {
            await MarketLensAPI.del(`/api/suppliers/saved/${encodeURIComponent(b.dataset.delSup)}`);
            loadSavedSuppliers();
          } catch (err) { toast(err.message, "error"); }
        });
      });
    } catch (_) {}
  }

  async function handleCatalogUpload(e) {
    e.preventDefault();
    const fileInput = $("si-cat-file");
    const file = fileInput && fileInput.files ? fileInput.files[0] : null;
    const paste = ($("si-cat-paste").value || "").trim();
    const supplierName = ($("si-cat-supplier").value || "US Wholesale Supplier").trim();
    const limit = Number($("si-cat-limit").value) || 50;

    if (!file && !paste) {
      return toast("Upload a CSV/Excel (.xlsx) file or paste catalog rows first.", "error");
    }

    $("si-cat-notice").classList.add("hidden");
    $("si-cat-progress-card").classList.remove("hidden");
    $("si-cat-progress-bar").style.width = "10%";
    $("si-cat-progress-pct").textContent = "10%";
    $("si-cat-progress-msg").textContent = file ? `Streaming ${file.name} (supports up to 100,000 SKUs)...` : "Parsing catalog rows...";
    $("btn-si-analyze-cat").disabled = true;

    try {
      let start;
      if (file) {
        const qs = `supplier_name=${encodeURIComponent(supplierName)}&file_name=${encodeURIComponent(file.name)}&analyze_limit=${limit}`;
        start = await MarketLensAPI.uploadRaw(`/api/suppliers/catalog/upload-raw?${qs}`, file);
      } else {
        start = await MarketLensAPI.post("/api/suppliers/catalog/analyze", {
          supplier_name: supplierName,
          file_name: "pasted_catalog.csv",
          pasted_text: paste,
          analyze_limit: limit,
        });
      }
      state.currentCatalogRunId = start.run_id;
      state.currentCatalogPage = 1;
      pollCatalogRun(start.run_id);
    } catch (err) {
      $("btn-si-analyze-cat").disabled = false;
      $("si-cat-progress-card").classList.add("hidden");
      $("si-cat-notice").className = "alert-banner error";
      $("si-cat-notice").textContent = err.message;
      $("si-cat-notice").classList.remove("hidden");
    }
  }

  async function pollCatalogRun(runId) {
    if (state.catalogPollTimer) clearTimeout(state.catalogPollTimer);
    try {
      const filterMode = $("si-filter-mode")?.value || "all";
      const sortBy = $("si-sort-by")?.value || "rank_desc";
      const searchQ = ($("si-search-box")?.value || "").trim();
      const qs = `page=${state.currentCatalogPage}&page_size=50&filter_mode=${encodeURIComponent(filterMode)}&sort_by=${encodeURIComponent(sortBy)}&search=${encodeURIComponent(searchQ)}`;
      const data = await MarketLensAPI.get(`/api/suppliers/catalog/runs/${encodeURIComponent(runId)}?${qs}`);

      $("si-cat-progress-bar").style.width = `${data.progress_percent}%`;
      $("si-cat-progress-pct").textContent = `${data.progress_percent}%`;
      $("si-cat-progress-msg").textContent = data.progress_message || "Syncing catalog with eBay...";

      if (data.status === "queued" || data.status === "running") {
        $("si-cat-progress-card").classList.remove("hidden");
        state.catalogPollTimer = setTimeout(() => pollCatalogRun(runId), 1200);
        return;
      }

      $("btn-si-analyze-cat").disabled = false;
      $("si-cat-progress-card").classList.add("hidden");

      if (data.status === "failed") {
        $("si-cat-notice").className = "alert-banner error";
        $("si-cat-notice").textContent = data.error_message || "Catalog sync failed.";
        $("si-cat-notice").classList.remove("hidden");
        renderCatalogResults(data);
        loadCatalogRunsList();
        return;
      }

      $("si-cat-notice").className = "alert-banner ok";
      $("si-cat-notice").textContent = data.progress_message;
      $("si-cat-notice").classList.remove("hidden");
      renderCatalogResults(data);
      loadCatalogRunsList();
    } catch (err) {
      $("btn-si-analyze-cat").disabled = false;
      toast(err.message, "error");
    }
  }

  function renderCatalogResults(data) {
    state.currentCatalogItems = data.items || [];
    $("si-cat-results-wrap").classList.remove("hidden");
    $("si-kpi-total").textContent = Number(data.unique_rows_count || 0).toLocaleString();
    $("si-kpi-synced").textContent = Number(data.ebay_matched_count || 0).toLocaleString();
    $("si-kpi-profitable").textContent = Number(data.profitable_count || 0).toLocaleString();
    $("si-kpi-lowcomp").textContent = Number(data.low_comp_winners_count || 0).toLocaleString();

    $("si-cat-title").textContent = `${data.supplier_name} — ${data.file_name}`;
    $("si-cat-meta").textContent = `Uploaded: ${Number(data.total_uploaded_rows || 0).toLocaleString()} rows • Loaded: ${Number(data.unique_rows_count || 0).toLocaleString()} SKUs`;

    const hasPending = (data.unique_rows_count || 0) > (data.ebay_matched_count || 0);
    if ($("btn-si-sync-next")) $("btn-si-sync-next").style.display = hasPending ? "" : "none";

    const tbody = $("si-cat-tbody");
    if (!state.currentCatalogItems.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="meta-text">No catalog items matched the current filter.</td></tr>`;
    } else {
      tbody.innerHTML = state.currentCatalogItems.map((it, idx) => {
        let tierCls = "neutral";
        if ((it.opportunity_tier || "").includes("Top Winner")) tierCls = "ok";
        else if ((it.opportunity_tier || "").includes("Strong")) tierCls = "info";
        else if ((it.opportunity_tier || "").includes("High Competition") || (it.opportunity_tier || "").includes("Low Margin")) tierCls = "warn";
        else if ((it.opportunity_tier || "").includes("Unprofitable")) tierCls = "danger";

        const profitVal = it.estimated_net_profit;
        const profitColor = profitVal == null ? "inherit" : (profitVal > 0 ? "#10b981" : "#ef4444");
        const recHtml = it.recommended_list_price != null
          ? `<strong style="color:#3b82f6;">$${Number(it.recommended_list_price).toFixed(2)}</strong><div class="meta-text">BE: $${Number(it.breakeven_price || 0).toFixed(2)}</div>`
          : `<span class="meta-text">Min BE: $${Number(it.breakeven_price || 0).toFixed(2)}</span>`;
        const profitHtml = profitVal != null
          ? `<strong style="color:${profitColor};">$${Number(profitVal).toFixed(2)}</strong><div class="meta-text">${Number(it.profit_margin_pct || 0).toFixed(1)}% Mgn • ${Number(it.roi_pct || 0).toFixed(0)}% ROI</div>`
          : `<span class="meta-text">Pending eBay Sync</span>`;
        const compCls = it.competition_level === "Low" ? "ok" : (it.competition_level === "Medium" ? "info" : (it.competition_level === "Pending" ? "neutral" : "warn"));
        const compHtml = it.ebay_active_listings != null
          ? `<span class="badge ${compCls}">${esc(it.competition_level)} (${it.ebay_active_listings})</span>`
          : `<span class="badge neutral">Pending</span>`;
        const demandHtml = it.ebay_sold_qty != null
          ? `<strong>${it.ebay_sold_qty} sold</strong><div class="meta-text">${esc(it.demand_level)}</div>`
          : `<span class="meta-text">${esc(it.demand_level || "Pending")}</span>`;

        return `
          <tr>
            <td>
              <span class="badge ${tierCls}">${esc(it.opportunity_tier || "Pending")}</span>
              <div class="meta-text" style="margin-top:4px;">Score: ${it.rank_score >= 0 ? Number(it.rank_score).toFixed(1) : "-"}</div>
            </td>
            <td>
              <div style="font-weight:600;">${it.ebay_match_url ? `<a class="prod-title-link" href="${esc(it.ebay_match_url)}" target="_blank" rel="noopener">${esc(it.title)}</a>` : esc(it.title)}</div>
              <div class="meta-text">${it.sku ? `SKU: ${esc(it.sku)} • ` : ""}${it.brand ? `${esc(it.brand)} • ` : ""}${esc(it.category_name || "")}</div>
            </td>
            <td><strong>$${Number(it.landed_cost || 0).toFixed(2)}</strong><div class="meta-text">Cost $${Number(it.supplier_cost || 0).toFixed(2)} + Ship $${Number(it.supplier_shipping || 0).toFixed(2)}</div></td>
            <td>${recHtml}</td>
            <td>${profitHtml}</td>
            <td>${compHtml}</td>
            <td>${demandHtml}</td>
            <td>
              <div class="btn-row">
                <button class="btn btn-secondary btn-sm" data-si-calc="${idx}">Calc</button>
                <button class="btn btn-ghost btn-sm" data-si-title="${idx}">Title</button>
              </div>
            </td>
          </tr>
        `;
      }).join("");

      tbody.querySelectorAll("[data-si-calc]").forEach((b) => {
        b.addEventListener("click", () => {
          const it = state.currentCatalogItems[Number(b.dataset.siCalc)];
          if (!it) return;
          $("pc-selling").value = Number(it.recommended_list_price || it.breakeven_price || 25).toFixed(2);
          $("pc-supplier").value = Number(it.supplier_cost || 0).toFixed(2);
          $("pc-shipping").value = Number(it.supplier_shipping || 0).toFixed(2);
          switchSection("profit-calculator");
        });
      });
      tbody.querySelectorAll("[data-si-title]").forEach((b) => {
        b.addEventListener("click", () => {
          const it = state.currentCatalogItems[Number(b.dataset.siTitle)];
          if (!it) return;
          $("tb-seed").value = it.title;
          updateTitleCharCounter();
          switchSection("title-builder");
        });
      });
    }

    const pg = data.pagination || { page: 1, total_pages: 1, total_items: 0 };
    $("si-page-info").textContent = `Page ${pg.page} of ${pg.total_pages} (${Number(pg.total_items).toLocaleString()} items)`;
    $("btn-si-prev").disabled = pg.page <= 1;
    $("btn-si-next").disabled = pg.page >= pg.total_pages;
  }

  async function loadCatalogRunsList() {
    try {
      const res = await MarketLensAPI.get("/api/suppliers/catalog/runs");
      const runs = res.runs || [];
      const row = $("si-past-runs-row");
      const sel = $("si-past-runs-select");
      if (!runs.length) {
        if (row) row.classList.add("hidden");
        return;
      }
      row.classList.remove("hidden");
      sel.innerHTML = runs.map((r) =>
        `<option value="${esc(r.id)}">${esc(r.supplier_name)} — ${Number(r.unique_rows_count).toLocaleString()} SKUs (${r.profitable_count} winners)</option>`
      ).join("");
      if (state.currentCatalogRunId) sel.value = state.currentCatalogRunId;
    } catch (_) {}
  }

  function initSupplierIntelligenceEvents() {
    document.querySelectorAll(".si-subtab").forEach((b) => {
      b.addEventListener("click", () => switchSupplierTab(b.dataset.siTab));
    });
    if ($("si-finder-form")) $("si-finder-form").addEventListener("submit", handleFindUsSuppliers);
    if ($("btn-si-reset-history")) $("btn-si-reset-history").addEventListener("click", handleResetSupplierHistory);
    if ($("btn-si-load-more")) $("btn-si-load-more").addEventListener("click", handleLoadMoreSuppliers);
    if ($("si-inspect-form")) $("si-inspect-form").addEventListener("submit", handleInspectSupplierLink);
    if ($("si-email-to")) $("si-email-to").addEventListener("input", updateOutreachLinks);
    if ($("si-email-subject")) $("si-email-subject").addEventListener("input", updateOutreachLinks);
    if ($("si-email-body")) $("si-email-body").addEventListener("input", updateOutreachLinks);
    if ($("btn-si-copy-email")) {
      $("btn-si-copy-email").addEventListener("click", async () => {
        const txt = `Subject: ${$("si-email-subject").value}\n\n${$("si-email-body").value}`;
        await navigator.clipboard.writeText(txt);
        toast("Outreach email copied to clipboard!");
      });
    }
    if ($("btn-si-save-supplier")) {
      $("btn-si-save-supplier").addEventListener("click", () => {
        if (state.supplierInspected) saveSupplierRecordUI(state.supplierInspected, "saved", $("btn-si-save-supplier"));
      });
    }
    if ($("btn-si-mark-emailed")) {
      $("btn-si-mark-emailed").addEventListener("click", () => {
        if (state.supplierInspected) saveSupplierRecordUI(state.supplierInspected, "emailed", $("btn-si-mark-emailed"));
      });
    }
    if ($("btn-si-refresh-saved")) $("btn-si-refresh-saved").addEventListener("click", loadSavedSuppliers);
    if ($("si-catalog-form")) $("si-catalog-form").addEventListener("submit", handleCatalogUpload);
    if ($("btn-si-sample")) {
      $("btn-si-sample").addEventListener("click", () => {
        $("si-cat-supplier").value = "US Kitchen Direct Sample";
        $("si-cat-paste").value = [
          "SKU,Title,Brand,Cost,Shipping",
          "US-101,Stainless Steel Garlic Press Rocker Heavy Duty,KitchenPro,4.85,1.95",
          "US-102,Gooseneck Electric Pour Over Coffee Kettle 0.8L,BrewCraft,18.50,4.50",
          "US-103,Portable Mini USB Blender Bottle 380ml,HydroBlend,7.90,2.80",
          "US-104,Bamboo Magnetic Knife Block Countertop Holder,ChefStand,11.20,3.25",
          "US-105,Digital Instant Read Meat Thermometer Waterproof,ThermoFast,5.10,1.75",
        ].join("\n");
        toast("Sample US catalog loaded — click 'Upload & Match on eBay'!");
      });
    }
    if ($("btn-si-download-sample")) {
      $("btn-si-download-sample").addEventListener("click", () => {
        MarketLensAPI.downloadGet("/api/suppliers/catalog/sample", "us_supplier_sample_catalog.csv").catch((e) => toast(e.message, "error"));
      });
    }
    if ($("btn-si-load-run")) {
      $("btn-si-load-run").addEventListener("click", () => {
        const rid = $("si-past-runs-select").value;
        if (!rid) return;
        state.currentCatalogRunId = rid;
        state.currentCatalogPage = 1;
        pollCatalogRun(rid);
      });
    }
    if ($("btn-si-sync-next")) {
      $("btn-si-sync-next").addEventListener("click", async () => {
        if (!state.currentCatalogRunId) return;
        try {
          $("si-cat-progress-card").classList.remove("hidden");
          await MarketLensAPI.post(`/api/suppliers/catalog/runs/${encodeURIComponent(state.currentCatalogRunId)}/sync-next`, { analyze_limit: 50 });
          pollCatalogRun(state.currentCatalogRunId);
        } catch (err) { toast(err.message, "error"); }
      });
    }
    ["si-filter-mode", "si-sort-by"].forEach((id) => {
      if ($(id)) $(id).addEventListener("change", () => {
        state.currentCatalogPage = 1;
        if (state.currentCatalogRunId) pollCatalogRun(state.currentCatalogRunId);
      });
    });
    if ($("si-search-box")) {
      let sTimer = null;
      $("si-search-box").addEventListener("input", () => {
        clearTimeout(sTimer);
        sTimer = setTimeout(() => {
          state.currentCatalogPage = 1;
          if (state.currentCatalogRunId) pollCatalogRun(state.currentCatalogRunId);
        }, 350);
      });
    }
    if ($("btn-si-prev")) {
      $("btn-si-prev").addEventListener("click", () => {
        if (state.currentCatalogPage > 1 && state.currentCatalogRunId) {
          state.currentCatalogPage -= 1;
          pollCatalogRun(state.currentCatalogRunId);
        }
      });
    }
    if ($("btn-si-next")) {
      $("btn-si-next").addEventListener("click", () => {
        if (state.currentCatalogRunId) {
          state.currentCatalogPage += 1;
          pollCatalogRun(state.currentCatalogRunId);
        }
      });
    }
    if ($("btn-si-export-csv")) {
      $("btn-si-export-csv").addEventListener("click", () => {
        if (!state.currentCatalogRunId) return;
        const fm = $("si-filter-mode")?.value || "all";
        MarketLensAPI.downloadGet(
          `/api/suppliers/catalog/runs/${encodeURIComponent(state.currentCatalogRunId)}/export?format=csv&filter_mode=${encodeURIComponent(fm)}`,
          `supplier_catalog_${state.currentCatalogRunId.slice(0, 8)}.csv`
        ).catch((e) => toast(e.message, "error"));
      });
    }
    if ($("btn-si-export-xlsx")) {
      $("btn-si-export-xlsx").addEventListener("click", () => {
        if (!state.currentCatalogRunId) return;
        const fm = $("si-filter-mode")?.value || "all";
        MarketLensAPI.downloadGet(
          `/api/suppliers/catalog/runs/${encodeURIComponent(state.currentCatalogRunId)}/export?format=xlsx&filter_mode=${encodeURIComponent(fm)}`,
          `supplier_catalog_${state.currentCatalogRunId.slice(0, 8)}.xlsx`
        ).catch((e) => toast(e.message, "error"));
      });
    }
  }

  function openProductModal(p) {
    if (!p) return;
    $("modal-title").textContent = p.title;
    const prov = p.data_provenance || {};
    $("modal-body").innerHTML = `
      <div class="grid-2">
        <div>
          <img src="${esc(p.image_url || "")}" alt="" style="width:100%;max-height:260px;object-fit:contain;background:var(--surface-2);border-radius:10px;padding:10px;" />
          <div class="btn-row" style="margin-top:12px;">
            <a class="btn btn-primary btn-sm" href="${esc(p.item_web_url)}" target="_blank" rel="noopener">Open on eBay USA</a>
            <button id="modal-to-calc" class="btn btn-secondary btn-sm" type="button">Load in Profit Calculator</button>
            <button id="modal-to-title" class="btn btn-secondary btn-sm" type="button">Optimize Title</button>
            <button id="modal-live-detail" class="btn btn-ghost btn-sm" type="button">Fetch Live Detail</button>
          </div>
          <div id="modal-live-box" class="alert-banner hidden" style="margin-top:10px;"></div>
        </div>
        <div class="breakdown-list">
          <div class="breakdown-item"><span>eBay Item ID</span><strong>${esc(p.ebay_item_id)}</strong></div>
          <div class="breakdown-item"><span>Category</span><strong>${esc(p.category_name)} (${esc(p.category_id)})</strong></div>
          <div class="breakdown-item"><span>Current Price</span><strong>$${Number(p.price_usd).toFixed(2)}</strong></div>
          <div class="breakdown-item"><span>Verified Sales (30d)</span><strong>${p.verified_sales_30d != null ? p.verified_sales_30d : "Requires RAPIDAPI_KEY / Insights"}</strong></div>
          ${p.sales_by_window ? `<div class="breakdown-item"><span>Timeframe Sales (7/15/30/60/90d)</span><strong>7d:${p.sales_by_window["7"] ?? "-"} • 15d:${p.sales_by_window["15"] ?? "-"} • 30d:${p.sales_by_window["30"] ?? "-"} • 60d:${p.sales_by_window["60"] ?? "-"} • 90d:${p.sales_by_window["90"] ?? "-"}</strong></div>` : ""}
          <div class="breakdown-item"><span>Live Listing Sold Qty (getItem)</span><strong id="modal-sold-qty">${p.total_listing_sold_qty != null ? p.total_listing_sold_qty : "Not exposed"}</strong></div>
          <div class="breakdown-item"><span>Total Sales Value (Live)</span><strong>${p.lifetime_revenue_usd != null ? `$${Number(p.lifetime_revenue_usd).toFixed(2)}` : "N/A"}</strong></div>
          <div class="breakdown-item"><span>Snapshot Tracked Delta</span><strong>${p.tracked_delta_qty != null ? `+${p.tracked_delta_qty} (${p.tracked_delta_days || 0}d)` : "First Snapshot Logged"}</strong></div>
          <div class="breakdown-item"><span>Active Listings</span><strong>${p.active_listings_count ?? "-"}</strong></div>
          <div class="breakdown-item"><span>Competition / Demand</span><strong>${esc(p.competition_level || "-")} / ${esc(p.demand_level || "-")}</strong></div>
          <div class="breakdown-item"><span>Opportunity Score</span><strong>${p.opportunity_score ?? "-"}/100</strong></div>
          <div class="breakdown-item"><span>Seller</span><strong>${esc(p.seller_username || "N/A")} (${p.seller_feedback_percent ?? "-"}%)</strong></div>
        </div>
      </div>
      <div class="divider-line"></div>
      <h4>Data Source Provenance</h4>
      <div class="meta-text" style="margin-top:6px;">
        <div><strong>Price &amp; Listing:</strong> ${esc(prov.price_and_listing || "eBay Browse API v1")}</div>
        <div><strong>30-Day Verified Sales:</strong> ${esc(p.sales_data_source || prov.verified_sales_30d || "Unavailable")}</div>
        <div><strong>Estimated Profit:</strong> ${esc(p.estimated_unit_profit_provenance || "Calculated Estimate")}</div>
      </div>
    `;
    $("product-modal").classList.remove("hidden");

    $("modal-to-calc").addEventListener("click", () => {
      $("pc-selling").value = Number(p.price_usd).toFixed(2);
      $("product-modal").classList.add("hidden");
      switchSection("profit-calculator");
    });
    $("modal-to-title").addEventListener("click", () => {
      $("tb-seed").value = p.title;
      updateTitleCharCounter();
      $("product-modal").classList.add("hidden");
      switchSection("title-builder");
    });
    $("modal-live-detail").addEventListener("click", async () => {
      const box = $("modal-live-box");
      box.className = "alert-banner";
      box.textContent = "Querying live eBay getItem details...";
      box.classList.remove("hidden");
      try {
        const res = await MarketLensAPI.get(`/api/research/item/${encodeURIComponent(p.ebay_item_id)}`);
        const d = res.product || {};
        if (d.total_listing_sold_qty != null && $("modal-sold-qty")) {
          $("modal-sold-qty").textContent = d.total_listing_sold_qty;
        }
        box.className = "alert-banner ok";
        box.textContent = `Source: ${res.source} • Live Price: $${Number(d.price_usd ?? p.price_usd).toFixed(2)} • Condition: ${d.condition || p.condition || "N/A"} • Lifetime Sold Qty: ${d.total_listing_sold_qty ?? "Not exposed by seller"}`;
      } catch (err) {
        box.className = "alert-banner error";
        box.textContent = err.message;
      }
    });
  }

  async function saveProductToAccount(p, btn = null) {
    try {
      await MarketLensAPI.post("/api/research/saved", {
        ebay_item_id: p.ebay_item_id,
        notes: "",
        product_snapshot: p,
      });
      if (btn) {
        btn.textContent = "Saved ✓";
        btn.disabled = true;
      }
      toast("Product saved to your shortlist!");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // ---- History & Saved ----
  async function loadHistory() {
    try {
      const data = await MarketLensAPI.get("/api/research/history");
      const tbody = $("history-table-body");
      if (!data.history.length) {
        tbody.innerHTML = `<tr><td colspan="6" class="meta-text">No research history recorded yet.</td></tr>`;
        return;
      }
      tbody.innerHTML = data.history.map((h) => `
        <tr>
          <td>${esc(h.created_at.slice(0, 19).replace("T", " "))}</td>
          <td><span class="badge info">${esc(h.module)}</span></td>
          <td><strong>${esc(h.query_text || "-")}</strong></td>
          <td>${h.result_count}</td>
          <td class="meta-text">${esc(h.data_source)}</td>
          <td>
            <div class="btn-row">
              <button class="btn btn-primary btn-sm" data-view-hist="${esc(h.id)}">View</button>
              ${(h.module === "product_research" || h.module === "competitor_research") ? `<button class="btn btn-secondary btn-sm" data-exp-hist="${esc(h.id)}" data-fmt="csv">CSV</button><button class="btn btn-secondary btn-sm" data-exp-hist="${esc(h.id)}" data-fmt="xlsx">Excel</button>` : ""}
              <button class="btn btn-ghost btn-sm" data-del-hist="${esc(h.id)}">Delete</button>
            </div>
          </td>
        </tr>
      `).join("");

      tbody.querySelectorAll("[data-view-hist]").forEach((b) =>
        b.addEventListener("click", async () => {
          try {
            const session = await MarketLensAPI.get(`/api/research/history/${b.dataset.viewHist}`);
            if (session.module === "product_research") {
              state.currentResearchSessionId = session.id;
              state.currentResearchProducts = session.results || [];
              $("pr-query").value = session.query_text || "";
              $("pr-empty").classList.add("hidden");
              switchSection("product-research");
              renderProductResearchResults({
                query: session.query_text || "",
                data_source: session.data_source,
                fetched_at: session.created_at,
                summary: Object.assign(
                  { total_active_listings: 0, average_price_usd: 0, competition_level: "-", average_opportunity_score: 0 },
                  session.summary || {}
                ),
                products: state.currentResearchProducts,
              });
            } else if (session.module === "competitor_research") {
              state.currentCompetitorSessionId = session.id;
              const sum = session.summary || {};
              const wDays = sum.window_days || 30;
              state.competitorWindowDays = wDays;
              const fakeRes = {
                session_id: session.id,
                seller_username: session.query_text || "",
                category_label: session.category_scope || "All Store Categories",
                selected_window_days: wDays,
                verified_sales_available: Boolean(sum.verified_sales_available),
                data_source: session.data_source,
                fetched_at: session.created_at,
                windows: { [String(wDays)]: sum },
                summary: sum,
                products: session.results || [],
              };
              state.currentCompetitorData = fakeRes;
              $("cr-seller").value = session.query_text || "";
              $("cr-empty").classList.add("hidden");
              switchSection("competitor-research");
              renderCompetitorResults(fakeRes);
            } else if (session.module === "title_builder") {
              $("tb-seed").value = session.query_text || "";
              updateTitleCharCounter();
              $("tb-suggestions-card").classList.remove("hidden");
              $("tb-suggestions-list").innerHTML = (session.results || []).map((s) => `
                <div class="suggestion-item">
                  <div>
                    <div class="suggestion-title">${esc(s.title)}</div>
                    <div class="suggestion-meta">
                      <span>${esc(s.strategy)}</span>
                      <span>Length: <strong>${s.character_count}/80</strong></span>
                      <span>SEO Score: <strong>${s.seo_score}/100</strong></span>
                    </div>
                  </div>
                  <button class="btn btn-secondary btn-sm" data-copy-title="${esc(s.title)}">Copy Title</button>
                </div>
              `).join("");
              $("tb-suggestions-list").querySelectorAll("[data-copy-title]").forEach((btn) => {
                btn.addEventListener("click", async () => {
                  await navigator.clipboard.writeText(btn.dataset.copyTitle);
                  toast("Title copied to clipboard!");
                });
              });
              switchSection("title-builder");
            }
          } catch (err) {
            toast(err.message, "error");
          }
        })
      );
      tbody.querySelectorAll("[data-exp-hist]").forEach((b) =>
        b.addEventListener("click", async () => {
          try {
            const fmt = b.dataset.fmt || "csv";
            await MarketLensAPI.downloadExport(
              { session_id: b.dataset.expHist, format: fmt },
              `market_lens_${b.dataset.expHist.slice(0, 8)}.${fmt}`
            );
          } catch (err) {
            toast(err.message, "error");
          }
        })
      );
      tbody.querySelectorAll("[data-del-hist]").forEach((b) =>
        b.addEventListener("click", async () => {
          try {
            await MarketLensAPI.del(`/api/research/history/${b.dataset.delHist}`);
            toast("Session deleted.");
            loadHistory();
          } catch (err) {
            toast(err.message, "error");
          }
        })
      );
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function loadSavedProducts() {
    try {
      const data = await MarketLensAPI.get("/api/research/saved");
      const grid = $("saved-grid");
      if (!data.saved_products.length) {
        grid.innerHTML = `<div class="empty-inline">No saved products yet. Save items from Product Research.</div>`;
        return;
      }
      grid.innerHTML = data.saved_products.map((s, idx) => {
        const p = s.product;
        return `
          <article class="product-card">
            <div class="product-card-img-wrap">
              <img src="${esc(p.image_url || "")}" alt="" onerror="this.style.visibility='hidden'" />
            </div>
            <div class="product-card-body">
              <a class="prod-title-link" href="${esc(p.item_web_url)}" target="_blank" rel="noopener">${esc(p.title)}</a>
              <div class="meta-text">Price: <strong>$${Number(p.price_usd || 0).toFixed(2)}</strong> &bull; Score: <strong>${p.opportunity_score ?? "-"}</strong></div>
              <div class="saved-notes-row">
                <input type="text" value="${esc(s.notes || "")}" placeholder="Add sourcing/profit note..." data-note-input="${idx}" />
                <button class="btn btn-secondary btn-sm" data-save-note="${idx}" type="button">Save</button>
              </div>
              <div class="product-card-actions">
                <button class="btn btn-primary btn-sm" style="flex:1" data-detail-saved="${idx}" type="button">Details</button>
                <button class="btn btn-ghost btn-sm" data-rm-saved="${esc(s.ebay_item_id)}" type="button">Remove</button>
              </div>
            </div>
          </article>
        `;
      }).join("");

      grid.querySelectorAll("[data-detail-saved]").forEach((b) =>
        b.addEventListener("click", () => openProductModal(data.saved_products[Number(b.dataset.detailSaved)].product))
      );
      grid.querySelectorAll("[data-save-note]").forEach((b) =>
        b.addEventListener("click", async () => {
          const idx = Number(b.dataset.saveNote);
          const item = data.saved_products[idx];
          const noteVal = grid.querySelector(`[data-note-input="${idx}"]`).value;
          try {
            await MarketLensAPI.post("/api/research/saved", {
              ebay_item_id: item.ebay_item_id,
              notes: noteVal,
              product_snapshot: item.product,
            });
            toast("Saved product note updated.");
          } catch (err) {
            toast(err.message, "error");
          }
        })
      );
      grid.querySelectorAll("[data-rm-saved]").forEach((b) =>
        b.addEventListener("click", async () => {
          try {
            await MarketLensAPI.del(`/api/research/saved/${encodeURIComponent(b.dataset.rmSaved)}`);
            toast("Removed from saved products.");
            loadSavedProducts();
          } catch (err) {
            toast(err.message, "error");
          }
        })
      );
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // ---- Settings & Account (Tool Settings Only — Server Credentials Hidden) ----
  async function loadSettings() {
    try {
      const me = await MarketLensAPI.get("/api/auth/me");
      state.user = me;
      applyTheme(me.theme_preference);
      applyFeeSettingsToUI(me.fee_settings);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function loadAccount() {
    try {
      const [me, sub] = await Promise.all([
        MarketLensAPI.get("/api/auth/me"),
        MarketLensAPI.get("/api/account/subscription"),
      ]);
      $("account-profile-info").innerHTML = `
        <div class="breakdown-list">
          <div class="breakdown-item"><span>Full Name</span><strong>${esc(me.full_name)}</strong></div>
          <div class="breakdown-item"><span>Email</span><strong>${esc(me.email)}</strong></div>
          <div class="breakdown-item"><span>Active Plan</span><strong>${esc(sub.current_plan.name)}</strong></div>
          <div class="breakdown-item"><span>Member Since</span><strong>${esc(me.created_at.slice(0, 10))}</strong></div>
        </div>
      `;

      const u = sub.daily_usage;
      const p = sub.current_plan;
      $("account-usage-bars").innerHTML = [
        ["Product Searches Today", u.product_searches_today, p.daily_product_searches],
        ["Title Builder Analyses Today", u.title_analyses_today, p.daily_title_analyses],
        ["Saved Products Total", u.saved_products_total, p.max_saved_products],
      ].map(([label, cur, max]) => {
        const pct = Math.min(100, Math.round((cur / Math.max(1, max)) * 100));
        return `
          <div style="margin-bottom:14px;">
            <div class="progress-header"><span>${label}</span><strong>${cur} / ${max}</strong></div>
            <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
          </div>
        `;
      }).join("");

      $("sub-billing-notice").textContent = sub.billing_notice;
      $("subscription-plans-grid").innerHTML = sub.available_plans.map((pl) => {
        const isCurrent = pl.code === sub.current_plan.code;
        return `
          <div class="plan-card ${isCurrent ? "current" : ""}">
            <h4>${esc(pl.name)}</h4>
            <div class="plan-price">$${pl.price_monthly_usd}<span class="meta-text">/mo</span></div>
            <ul class="plan-features">${pl.features.map((f) => `<li>&#10003; ${esc(f)}</li>`).join("")}</ul>
            <button class="btn ${isCurrent ? "btn-secondary" : "btn-primary"} btn-sm" ${isCurrent ? "disabled" : ""} data-switch-plan="${esc(pl.code)}">
              ${isCurrent ? "Current Plan" : `Switch to ${pl.name}`}
            </button>
          </div>
        `;
      }).join("");

      $("subscription-plans-grid").querySelectorAll("[data-switch-plan]").forEach((b) =>
        b.addEventListener("click", async () => {
          try {
            const res = await MarketLensAPI.post("/api/account/subscription/change", { plan_code: b.dataset.switchPlan });
            toast(res.message);
            loadAccount();
            loadDashboard();
          } catch (err) {
            toast(err.message, "error");
          }
        })
      );
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // ---- Product Hunter ----
  function hunterMoney(value, currency) {
    if (value == null || !Number.isFinite(Number(value))) return "n/a";
    return `${currency ? esc(currency) + " " : ""}${Number(value).toFixed(2)}`;
  }

  function hunterVisibleProducts() {
    let items = [...state.hunterResults];
    const minSoldRaw = $("ph-min-sold") ? $("ph-min-sold").value : "";
    if (minSoldRaw !== "") {
      const minSold = Number(minSoldRaw);
      if (Number.isFinite(minSold)) {
        items = items.filter((p) => p.sold_30d != null && Number(p.sold_30d) >= minSold);
      }
    }
    const key = state.hunterSortKey;
    if (key) {
      const dir = state.hunterSortDir || 1;
      const numeric = ["price", "shipping_cost", "total_price", "sold_qty", "sold_30d", "competition_listings", "hunter_score"].includes(key);
      items.sort((a, b) => {
        const av = a[key];
        const bv = b[key];
        if (av == null && bv == null) return 0;
        if (av == null) return 1;
        if (bv == null) return -1;
        if (numeric) return (Number(av) - Number(bv)) * dir;
        return String(av).localeCompare(String(bv)) * dir;
      });
    }
    return items;
  }

  async function handleHunterSearch(e) {
    e.preventDefault();
    const query = $("ph-query").value.trim();
    const categoryId = $("ph-category").value.trim();
    if (!query && !categoryId) {
      $("ph-error").textContent = "Enter a keyword or a category ID to hunt listings.";
      $("ph-error").classList.remove("hidden");
      return;
    }
    $("ph-error").classList.add("hidden");
    $("ph-empty").classList.add("hidden");
    $("ph-loading").classList.remove("hidden");

    const payload = {
      query: query || null,
      category_id: categoryId || null,
      seller_username: $("ph-seller").value.trim() || null,
      marketplace: $("ph-marketplace").value,
      min_price: $("ph-min-price").value ? parseFloat($("ph-min-price").value) : null,
      max_price: $("ph-max-price").value ? parseFloat($("ph-max-price").value) : null,
      condition: $("ph-condition").value,
      limit: Number($("ph-limit").value) || 50,
      offset: 0,
    };

    try {
      const res = await MarketLensAPI.post("/api/product-hunter/search", payload);
      state.hunterResults = res.products || [];
      state.hunterCurrency = res.currency || "USD";
      state.hunterSortKey = "hunter_score"; // best products first
      state.hunterSortDir = -1;
      renderHunterResults(res);
    } catch (err) {
      $("ph-error").textContent = err.message;
      $("ph-error").classList.remove("hidden");
      $("ph-results-wrap").classList.add("hidden");
    } finally {
      $("ph-loading").classList.add("hidden");
    }
  }

  function renderHunterResults(res) {
    const items = hunterVisibleProducts();
    $("ph-results-wrap").classList.remove("hidden");
    $("ph-empty").classList.add("hidden");
    $("ph-results-title").textContent = `Hunted Listings (${items.length} shown${res && res.total ? ` of ${Number(res.total).toLocaleString()} matches` : ""})`;
    $("ph-results-meta").textContent = res
      ? `Marketplace: ${esc(res.marketplace_id || "")} • Source: Official eBay Browse API • Winning = 15+ sold last 30 days • ${res.sold_30d_source === "ebay_insights" ? "Sold (30d): Real (eBay Marketplace Insights)" : (res.sold_30d_source && res.sold_30d_source !== "unavailable") ? `Sold (30d): Est. (${esc(res.sold_30d_source)})` : "Sold (30d): n/a — no 30-day source data for these listings"} • Total sold = all-time (NOT last 30 days).`
      : "";

    const tbody = $("ph-table-body");
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="11" class="meta-text">No listings matched. Try a broader keyword, category, price range, or clear the Min Sold (30d) filter.</td></tr>`;
      return;
    }

    const sold30Cell = (p) => {
      if (p.sold_30d == null) return `<span class="meta-text">n/a</span>`;
      const src = p.sold_30d_source || "unavailable";
      const tag = src === "ebay_insights"
        ? `<span class="badge ok">Real</span>`
        : (p.sold_30d_is_estimate || src === "apify" || src === "rapidapi")
          ? `<span class="badge info">Est. ${esc(src)}</span>`
          : `<span class="meta-text">${esc(src)}</span>`;
      return `<strong>${Number(p.sold_30d).toLocaleString()}</strong> ${tag}`;
    };

    tbody.innerHTML = items.map((p, idx) => `
      <tr>
        <td>
          <div class="prod-cell">
            <img class="prod-thumb" src="${esc(p.image_url || "")}" alt="" onerror="this.style.visibility='hidden'" />
            <a class="prod-title-link" href="${esc(p.item_url || "")}" target="_blank" rel="noopener">${esc(p.title)}</a>
          </div>
        </td>
        <td><strong>${hunterMoney(p.price, p.currency)}</strong></td>
        <td>${hunterMoney(p.shipping_cost, p.currency)}</td>
        <td><strong>${hunterMoney(p.total_price, p.currency)}</strong></td>
        <td>${p.sold_qty != null ? `<strong>${Number(p.sold_qty).toLocaleString()}</strong>` : `<span class="meta-text">n/a</span>`}</td>
        <td>${sold30Cell(p)}</td>
        <td>${p.competition_listings != null ? Number(p.competition_listings).toLocaleString() : `<span class="meta-text">n/a</span>`}</td>
        <td>${p.hunter_score != null ? `<strong>${esc(String(p.hunter_score))}</strong>` : `<span class="meta-text">n/a</span>`}${p.is_winning ? ` <span class="badge ok">Winning${p.sold_30d_is_estimate ? " (est.)" : ""}</span>` : ""}</td>
        <td>${esc(p.seller_name || "N/A")}${p.seller_feedback_percent != null ? ` <span class="meta-text">(${esc(String(p.seller_feedback_percent))}%)</span>` : ""}</td>
        <td>${esc(p.condition || "Unknown")}</td>
        <td>
          <div class="btn-row">
            <button class="btn btn-secondary btn-sm" data-ph-watch="${idx}">Watchlist</button>
            <button class="btn btn-ghost btn-sm" data-ph-draft="${idx}">Import as draft</button>
          </div>
        </td>
      </tr>
    `).join("");

    tbody.querySelectorAll("[data-ph-watch]").forEach((btn) => {
      btn.addEventListener("click", () => saveHunterWatchlist(items[Number(btn.dataset.phWatch)]));
    });
    tbody.querySelectorAll("[data-ph-draft]").forEach((btn) => {
      btn.addEventListener("click", () => importHunterDraft(items[Number(btn.dataset.phDraft)]));
    });
  }

  async function saveHunterWatchlist(p) {
    if (!p || !p.ebay_item_id) return;
    const notes = window.prompt("Notes for this watchlist item (optional):", "");
    if (notes === null) return;
    try {
      await MarketLensAPI.post("/api/product-hunter/watchlist", {
        ebay_item_id: p.ebay_item_id,
        title: p.title,
        image_url: p.image_url || null,
        item_url: p.item_url || null,
        price: p.price != null ? Number(p.price) : null,
        currency: p.currency || null,
        seller: p.seller_name || null,
        sold_qty: p.sold_qty != null ? Number(p.sold_qty) : null,
        notes,
      });
      toast("Added to your Product Hunter watchlist.");
      loadHunterWatchlist();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function loadHunterWatchlist() {
    try {
      const res = await MarketLensAPI.get("/api/product-hunter/watchlist");
      state.hunterWatchlist = res.watchlist || [];
      renderHunterWatchlist();
    } catch (_) {}
  }

  function renderHunterWatchlist() {
    const items = state.hunterWatchlist || [];
    const tbody = $("ph-watchlist-body");
    if (!tbody) return;
    $("ph-watchlist-empty").classList.toggle("hidden", items.length > 0);
    tbody.innerHTML = items.map((p, idx) => `
      <tr>
        <td>
          <div class="prod-cell">
            <img class="prod-thumb" src="${esc(p.image_url || "")}" alt="" onerror="this.style.visibility='hidden'" />
            ${p.item_url ? `<a class="prod-title-link" href="${esc(p.item_url)}" target="_blank" rel="noopener">${esc(p.title)}</a>` : esc(p.title)}
          </div>
        </td>
        <td><strong>${hunterMoney(p.price, p.currency)}</strong></td>
        <td>${p.sold_qty != null ? `<strong>${Number(p.sold_qty).toLocaleString()}</strong>` : `<span class="meta-text">n/a</span>`}</td>
        <td>${esc(p.seller || "N/A")}</td>
        <td><input class="ph-note-input" id="ph-note-${idx}" type="text" value="${esc(p.notes || "")}" placeholder="Add a note..." /></td>
        <td>
          <div class="btn-row">
            <button class="btn btn-secondary btn-sm" data-ph-note-save="${idx}">Save Note</button>
            <button class="btn btn-secondary btn-sm" data-ph-wdraft="${idx}">Import as draft</button>
            <button class="btn btn-ghost btn-sm" data-ph-del="${esc(p.ebay_item_id)}">Delete</button>
          </div>
        </td>
      </tr>
    `).join("");

    tbody.querySelectorAll("[data-ph-note-save]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const item = items[Number(btn.dataset.phNoteSave)];
        if (!item) return;
        const input = $(`ph-note-${btn.dataset.phNoteSave}`);
        try {
          await MarketLensAPI.post("/api/product-hunter/watchlist", {
            ebay_item_id: item.ebay_item_id,
            title: item.title,
            image_url: item.image_url || null,
            item_url: item.item_url || null,
            price: item.price != null ? Number(item.price) : null,
            currency: item.currency || null,
            seller: item.seller || null,
            sold_qty: item.sold_qty != null ? Number(item.sold_qty) : null,
            notes: input ? input.value : "",
          });
          toast("Watchlist note saved.");
          loadHunterWatchlist();
        } catch (err) { toast(err.message, "error"); }
      });
    });
    tbody.querySelectorAll("[data-ph-wdraft]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = items[Number(btn.dataset.phWdraft)];
        if (item) importHunterDraft({ title: item.title, image_url: item.image_url, price: item.price, currency: item.currency });
      });
    });
    tbody.querySelectorAll("[data-ph-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await MarketLensAPI.del(`/api/product-hunter/watchlist/${encodeURIComponent(btn.dataset.phDel)}`);
          toast("Removed from watchlist.");
          loadHunterWatchlist();
        } catch (err) { toast(err.message, "error"); }
      });
    });
  }

  async function importHunterDraft(p) {
    if (!p) return;
    try {
      const res = await MarketLensAPI.post("/api/product-hunter/import-as-draft", {
        title: p.title,
        image_url: p.image_url || null,
        price: p.price != null ? Number(p.price) : null,
        currency: p.currency || null,
      });
      const d = res.draft || p;
      $("ph-draft-wrap").classList.remove("hidden");
      $("ph-draft-title").textContent = d.title || "";
      $("ph-draft-price").textContent = d.price != null ? `${d.currency || ""} ${Number(d.price).toFixed(2)}` : "";
      const img = $("ph-draft-image");
      img.src = d.image_url || "";
      img.style.visibility = d.image_url ? "" : "hidden";
      $("ph-draft-wrap").scrollIntoView({ behavior: "smooth", block: "nearest" });
      toast("Draft preview ready — not published. Review in eBay Seller Hub.");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function downloadHunterCsv() {
    const items = hunterVisibleProducts();
    if (!items.length) return toast("Run a hunt first — there is nothing to download yet.", "error");
    const header = ["Title", "eBay URL", "Price", "Currency", "Shipping", "Total Price", "Total sold on this listing", "Sold last 30 days", "Sold 30d source", "Competing listings", "Hunter Score", "Winning", "Seller", "Seller feedback %", "Condition", "eBay Item ID"];
    const escCsv = (v) => `"${String(v == null ? "" : v).replace(/"/g, '""')}"`;
    const rows = items.map((p) => [
      p.title, p.item_url, p.price, p.currency, p.shipping_cost, p.total_price,
      p.sold_qty != null ? p.sold_qty : "n/a",
      p.sold_30d != null ? p.sold_30d : "n/a",
      p.sold_30d_source || "unavailable",
      p.competition_listings != null ? p.competition_listings : "n/a",
      p.hunter_score != null ? p.hunter_score : "n/a",
      p.is_winning ? "yes" : "no",
      p.seller_name || "", p.seller_feedback_percent ?? "", p.condition || "", p.ebay_item_id,
    ].map(escCsv).join(","));
    const blob = new Blob([[header.map(escCsv).join(","), ...rows].join("\n")], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "product_hunter_results.csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  // ---- Wire Events ----
  function initEvents() {
    $("tab-login").addEventListener("click", () => openAuthModal("login"));
    $("tab-register").addEventListener("click", () => openAuthModal("register"));
    if ($("hero-btn-signin")) $("hero-btn-signin").addEventListener("click", () => openAuthModal("login"));
    if ($("hero-btn-signup")) $("hero-btn-signup").addEventListener("click", () => openAuthModal("register"));
    if ($("cta-btn-signin")) $("cta-btn-signin").addEventListener("click", () => openAuthModal("login"));
    if ($("cta-btn-signup")) $("cta-btn-signup").addEventListener("click", () => openAuthModal("register"));
    if ($("auth-modal-close")) {
      $("auth-modal-close").addEventListener("click", () => $("auth-modal").classList.add("hidden"));
    }
    if ($("auth-modal")) {
      $("auth-modal").addEventListener("click", (e) => {
        if (e.target.id === "auth-modal") $("auth-modal").classList.add("hidden");
      });
    }

    $("login-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await MarketLensAPI.post("/api/auth/login", {
          email: $("login-email").value,
          password: $("login-password").value,
        });
        MarketLensAPI.setToken(res.access_token);
        toast("Signed in successfully.");
        bootstrapApp();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("register-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await MarketLensAPI.post("/api/auth/register", {
          full_name: $("reg-name").value,
          email: $("reg-email").value,
          password: $("reg-password").value,
        });
        MarketLensAPI.setToken(res.access_token);
        toast("Account created! Welcome to Market Lens.");
        bootstrapApp();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("btn-logout").addEventListener("click", async () => {
      try { await MarketLensAPI.post("/api/auth/logout", {}); } catch (_) {}
      MarketLensAPI.setToken(null);
      clearAppState();
      showAuth();
      toast("Signed out securely.");
    });

    if ($("btn-mobile-nav")) {
      $("btn-mobile-nav").addEventListener("click", () => {
        const sb = document.querySelector(".sidebar");
        if (sb) sb.classList.toggle("mobile-open");
      });
    }

    document.querySelectorAll(".nav-item").forEach((b) =>
      b.addEventListener("click", () => switchSection(b.dataset.section))
    );
    document.querySelectorAll("[data-jump]").forEach((b) =>
      b.addEventListener("click", () => switchSection(b.dataset.jump))
    );

    $("btn-theme-toggle").addEventListener("click", async () => {
      const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      applyTheme(next);
      try { await MarketLensAPI.put("/api/account/settings", { theme_preference: next }); } catch (_) {}
    });

    $("research-form").addEventListener("submit", handleProductSearch);
    if ($("ph-form")) {
      $("ph-form").addEventListener("submit", handleHunterSearch);
    }
    if ($("ph-min-sold")) {
      $("ph-min-sold").addEventListener("input", () => {
        if (state.hunterResults.length) renderHunterResults(null);
      });
    }
    document.querySelectorAll("[data-ph-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const key = th.dataset.phSort;
        if (state.hunterSortKey === key) {
          state.hunterSortDir = state.hunterSortDir === 1 ? -1 : 1;
        } else {
          state.hunterSortKey = key;
          state.hunterSortDir = 1;
        }
        if (state.hunterResults.length) renderHunterResults(null);
      });
    });
    if ($("btn-ph-csv")) $("btn-ph-csv").addEventListener("click", downloadHunterCsv);
    if ($("btn-ph-refresh-watchlist")) $("btn-ph-refresh-watchlist").addEventListener("click", loadHunterWatchlist);
    if ($("pr-root-category")) {
      $("pr-root-category").addEventListener("change", () => populateSubcategoriesFor("pr-root-category", "pr-category"));
    }
    if ($("competitor-form")) {
      $("competitor-form").addEventListener("submit", handleCompetitorSearch);
    }
    if ($("cr-category")) {
      $("cr-category").addEventListener("change", () => populateSubcategoriesFor("cr-category", "cr-subcategory"));
    }
    document.querySelectorAll("[data-cr-window]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const w = Number(btn.dataset.crWindow) || 30;
        state.competitorWindowDays = w;
        document.querySelectorAll("[data-cr-window]").forEach((b) =>
          b.classList.toggle("active", Number(b.dataset.crWindow) === w)
        );
        if (state.currentCompetitorData) {
          renderCompetitorResults(state.currentCompetitorData);
        }
      });
    });
    if ($("btn-cr-export-csv")) {
      $("btn-cr-export-csv").addEventListener("click", async () => {
        if (!state.currentCompetitorSessionId) return toast("Scan a seller store first.", "error");
        try {
          await MarketLensAPI.downloadExport({ session_id: state.currentCompetitorSessionId, format: "csv" }, "market_lens_competitor.csv");
        } catch (err) { toast(err.message, "error"); }
      });
    }
    if ($("btn-cr-export-xlsx")) {
      $("btn-cr-export-xlsx").addEventListener("click", async () => {
        if (!state.currentCompetitorSessionId) return toast("Scan a seller store first.", "error");
        try {
          await MarketLensAPI.downloadExport({ session_id: state.currentCompetitorSessionId, format: "xlsx" }, "market_lens_competitor.xlsx");
        } catch (err) { toast(err.message, "error"); }
      });
    }
    $("btn-pr-export-csv").addEventListener("click", async () => {
      if (!state.currentResearchSessionId) return toast("Run a search first before exporting.", "error");
      try {
        await MarketLensAPI.downloadExport({ session_id: state.currentResearchSessionId, format: "csv" }, "market_lens_research.csv");
      } catch (err) { toast(err.message, "error"); }
    });
    $("btn-pr-export-xlsx").addEventListener("click", async () => {
      if (!state.currentResearchSessionId) return toast("Run a search first before exporting.", "error");
      try {
        await MarketLensAPI.downloadExport({ session_id: state.currentResearchSessionId, format: "xlsx" }, "market_lens_research.xlsx");
      } catch (err) { toast(err.message, "error"); }
    });

    $("tb-seed").addEventListener("input", updateTitleCharCounter);
    $("tb-form").addEventListener("submit", handleTitleBuilder);

    $("pc-form").querySelectorAll("input").forEach((inp) => {
      inp.addEventListener("input", runProfitCalculation);
      inp.addEventListener("change", runProfitCalculation);
    });
    $("btn-pc-reset").addEventListener("click", () => {
      $("pc-selling").value = "39.99";
      $("pc-buyer-ship").value = "0.00";
      $("pc-supplier").value = "14.50";
      $("pc-shipping").value = "5.25";
      $("pc-order-fee").value = "";
      $("pc-pay-pct").value = "0.0";
      $("pc-ads").value = "3.0";
      $("pc-extra").value = "0.50";
      $("pc-intl").checked = false;
      applyFeeSettingsToUI(state.user ? state.user.fee_settings : null);
      runProfitCalculation();
      toast("Profit Calculator reset to defaults.");
    });


    $("btn-refresh-history").addEventListener("click", loadHistory);
    $("btn-refresh-saved").addEventListener("click", loadSavedProducts);
    $("btn-saved-export-csv").addEventListener("click", async () => {
      try {
        await MarketLensAPI.downloadGet("/api/research/saved/export?format=csv", "market_lens_saved_products.csv");
      } catch (err) { toast(err.message, "error"); }
    });
    $("btn-saved-export-xlsx").addEventListener("click", async () => {
      try {
        await MarketLensAPI.downloadGet("/api/research/saved/export?format=xlsx", "market_lens_saved_products.xlsx");
      } catch (err) { toast(err.message, "error"); }
    });

    $("settings-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const theme = $("set-theme").value;
        const parsedFvf = parseFloat($("set-fvf").value);
        const parsedTax = parseFloat($("set-tax").value);
        const feePayload = {
          no_store_fvf_percent: Number.isFinite(parsedFvf) ? parsedFvf : 13.6,
          default_sales_tax_percent: Number.isFinite(parsedTax) ? parsedTax : 6.0,
          default_store_subscriber: $("set-store").checked,
        };
        const res = await MarketLensAPI.put("/api/account/settings", {
          theme_preference: theme,
          fee_settings: feePayload,
        });
        if (state.user) state.user.fee_settings = res.fee_settings;
        applyTheme(theme);
        applyFeeSettingsToUI(res.fee_settings);
        runProfitCalculation();
        toast("Settings saved.");
      } catch (err) {
        toast(err.message, "error");
      }
    });


    $("password-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await MarketLensAPI.post("/api/auth/change-password", {
          current_password: $("pw-current").value,
          new_password: $("pw-new").value,
        });
        $("pw-current").value = "";
        $("pw-new").value = "";
        toast("Password updated securely.");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("modal-close").addEventListener("click", () => $("product-modal").classList.add("hidden"));
    $("product-modal").addEventListener("click", (e) => {
      if (e.target.id === "product-modal") $("product-modal").classList.add("hidden");
    });

    initSupplierIntelligenceEvents();

    window.addEventListener("ml:unauthorized", () => {
      clearAppState();
      showAuth();
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    initEvents();
    bootstrapApp();
  });
})();
