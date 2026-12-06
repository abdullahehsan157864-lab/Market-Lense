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
    currentWinningRunId: null,
    currentWinningPage: 1,
    currentWinningProducts: [],
    winningPollTimer: null,
  };

  const SECTION_META = {
    dashboard: ["Dashboard", "Real-time eBay USA product & store intelligence"],
    "product-research": ["Product Research", "Search & analyze eBay USA listings across categories"],
    "competitor-research": ["Competitor Research", "Analyze any eBay seller store — active listings, 7d/15d/30d/90d velocity & top performers"],
    "title-builder": ["Title Builder", "SEO-optimized eBay titles grounded in marketplace research (max 80 chars)"],
    "profit-calculator": ["Profit Calculator", "Real-time eBay USA 2026 fee, margin, ROI & break-even calculator"],
    "winning-products": ["100 Winning Products", "Category & subcategory winning product discovery with 30d velocity & private-label filter"],
    "research-history": ["Research History", "Your private, user-isolated research sessions"],
    "saved-products": ["Saved Products", "Your curated shortlist (auto-excluded from future winning runs)"],
    settings: ["Settings", "Theme, default fee schedule, eBay API status & database backups"],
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
    if (state.winningPollTimer) {
      clearTimeout(state.winningPollTimer);
      state.winningPollTimer = null;
    }
    state.user = null;
    state.currentResearchSessionId = null;
    state.currentResearchProducts = [];
    state.currentCompetitorSessionId = null;
    state.currentCompetitorData = null;
    state.currentWinningRunId = null;
    state.currentWinningPage = 1;
    state.currentWinningProducts = [];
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
    if (sectionId === "winning-products") loadWinningRunsList();
    if (sectionId === "research-history") loadHistory();
    if (sectionId === "saved-products") loadSavedProducts();
    if (sectionId === "settings") loadSettings();
    if (sectionId === "account") loadAccount();
    if (sectionId === "profit-calculator") runProfitCalculation();
  }

  // ---- Auth ----
  function showAuth() {
    $("auth-overlay").classList.remove("hidden");
    $("app-shell").classList.add("hidden");
  }

  function showApp() {
    $("auth-overlay").classList.add("hidden");
    $("app-shell").classList.remove("hidden");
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
      $("kpi-winning").textContent = d.daily_usage.winning_runs_today;
      $("kpi-winning-limit").textContent = `Limit: ${d.plan.daily_winning_runs}/day`;
      $("kpi-discovered").textContent = d.totals.unique_products_discovered;
      $("kpi-saved").textContent = d.totals.saved_products;
      $("kpi-saved-limit").textContent = `Limit: ${d.plan.max_saved_products}`;
      $("plan-badge").textContent = d.plan.name;

      const apiPill = $("api-status-pill");
      const banner = $("dashboard-api-banner");
      if (d.api_status.configured) {
        apiPill.className = "status-pill ok";
        apiPill.textContent = `eBay API: Connected (${d.api_status.environment})`;
        banner.classList.add("hidden");
      } else {
        apiPill.className = "status-pill warn";
        apiPill.textContent = "eBay API: Awaiting Credentials";
        banner.className = "alert-banner warn";
        banner.innerHTML = `<strong>Official eBay API Setup Needed for Live Searches:</strong> Set <code>EBAY_CLIENT_ID</code> and <code>EBAY_CLIENT_SECRET</code> in your <code>.env</code> file (free tier at <a href="https://developer.ebay.com/" target="_blank" rel="noopener">developer.ebay.com</a>). Title Builder (with competitor titles), Profit Calculator, Accounts, History &amp; Exports work immediately.`;
      }

      const chartItems = (d.module_activity || []).map((m) => ({
        label: m.module === "product_research" ? "Product Research" : "Title Builder",
        value: m.count,
      }));
      if (d.totals.winning_runs > 0) {
        chartItems.push({ label: "100 Winning Runs", value: d.totals.winning_runs });
      }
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

      const wpCat = $("wp-category");
      if (wpCat && state.categoryTree.length) {
        wpCat.innerHTML = `<option value="all">All eBay USA Categories</option>` + state.categoryTree.map((c) =>
          `<option value="${esc(c.category_id)}" ${c.category_id === "11700" ? "selected" : ""}>${esc(c.name)}</option>`
        ).join("");
        populateSubcategoriesFor("wp-category", "wp-subcategory");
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
    $("pr-stat-active").textContent = res.summary.total_active_listings.toLocaleString();
    $("pr-stat-avg").textContent = `$${res.summary.average_price_usd.toFixed(2)}`;
    $("pr-stat-comp").textContent = res.summary.competition_level;
    $("pr-stat-opp").textContent = `${res.summary.average_opportunity_score}/100`;
    $("pr-results-title").textContent = `Results for "${res.query}" (${res.products.length} Home & Kitchen listings)`;
    $("pr-results-meta").textContent = `Source: ${res.data_source} • Fetched: ${res.fetched_at}`;

    const tbody = $("pr-table-body");
    tbody.innerHTML = res.products.map((p, idx) => `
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
        <td>${p.verified_sales_30d != null ? `<span class="badge ok">${p.verified_sales_30d} verified</span>` : `<span class="badge neutral">Unavailable</span>`}</td>
        <td>${p.active_listings_count ?? "-"}</td>
        <td><span class="badge ${p.competition_level === "Low" ? "ok" : p.competition_level === "Medium" ? "info" : "warn"}">${esc(p.competition_level || "-")}</span></td>
        <td><strong>${p.opportunity_score ?? "-"}</strong></td>
        <td>${esc(p.seller_username || "N/A")} ${p.seller_feedback_percent ? `(${p.seller_feedback_percent}%)` : ""}</td>
        <td>
          <div class="btn-row">
            <button class="btn btn-secondary btn-sm" data-detail-pr="${idx}">Details</button>
            <button class="btn btn-ghost btn-sm" data-save-pr="${idx}">Save</button>
          </div>
        </td>
      </tr>
    `).join("");

    tbody.querySelectorAll("[data-detail-pr]").forEach((btn) => {
      btn.addEventListener("click", () => openProductModal(state.currentResearchProducts[Number(btn.dataset.detailPr)]));
    });
    tbody.querySelectorAll("[data-save-pr]").forEach((btn) => {
      btn.addEventListener("click", () => saveProductToAccount(state.currentResearchProducts[Number(btn.dataset.savePr)]));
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

    $("cr-stat-sold-label").textContent = `Sold Items (${wKey}d Verified)`;
    $("cr-stat-sold").textContent = win.verified_sold_items != null ? Number(win.verified_sold_items).toLocaleString() : "Unavailable";
    $("cr-stat-lifetime").textContent = `getItem Lifetime Tracked: ${Number(win.lifetime_tracked_sold_qty || 0).toLocaleString()}`;

    $("cr-stat-rev-label").textContent = `Sales Earnings (${wKey}d)`;
    $("cr-stat-revenue").textContent = win.verified_revenue_usd != null ? `$${Number(win.verified_revenue_usd).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : "Unavailable";
    $("cr-stat-avg").textContent = `Avg Price: $${Number(win.average_price_usd || 0).toFixed(2)}`;

    $("cr-stat-velocity").textContent = `${win.top_performers_count || 0} High / ${win.low_performers_count || 0} Low`;
    $("cr-stat-pl").textContent = `Private Label Flagged: ${win.private_label_count || 0}`;

    const banner = $("cr-honesty-banner");
    if (res.verified_sales_available) {
      banner.className = "alert-banner ok";
      banner.textContent = `Verified ${wKey}-day sales & earnings from eBay Marketplace Insights API (checked via lastSoldDate), combined with Browse getItem lifetime sold tracking.`;
    } else {
      banner.className = "alert-banner warn";
      banner.textContent = `Store active catalog & getItem lifetime sold counts are live from eBay Browse API. Exact ${wKey}-day earnings require eBay Marketplace Insights approval (buy.marketplace.insights) — never fabricated.`;
    }
    banner.classList.remove("hidden");

    $("cr-results-title").textContent = `Store "${res.seller_username}" — ${(res.products || []).length} Listings (${res.category_label})`;
    $("cr-results-meta").textContent = `Source: ${res.data_source} • Fetched: ${res.fetched_at}`;
    $("cr-col-window-sold").textContent = `Sold (${wKey}d)`;

    // Re-sort client-side by selected window so switching 7d/15d/30d/90d keeps top performers on top
    const sortedProducts = [...(res.products || [])].sort((a, b) => {
      const aw = (a.sales_by_window && a.sales_by_window[wKey] != null) ? a.sales_by_window[wKey] : -1;
      const bw = (b.sales_by_window && b.sales_by_window[wKey] != null) ? b.sales_by_window[wKey] : -1;
      if (bw !== aw) return bw - aw;
      const al = a.total_listing_sold_qty != null ? a.total_listing_sold_qty : -1;
      const bl = b.total_listing_sold_qty != null ? b.total_listing_sold_qty : -1;
      if (bl !== al) return bl - al;
      return (b.opportunity_score || 0) - (a.opportunity_score || 0);
    });

    const tbody = $("cr-table-body");
    if (!sortedProducts.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="meta-text">No active listings matched this seller and filter.</td></tr>`;
      return;
    }

    tbody.innerHTML = sortedProducts.map((p, idx) => {
      const wSold = p.sales_by_window ? p.sales_by_window[wKey] : p.verified_sales_30d;
      const plBadge = p.is_private_label
        ? `<span class="badge warn" title="${esc(p.private_label_reason || "")}">Private Label</span>`
        : `<span class="badge neutral">${esc(p.brand_type || "Standard")}</span>`;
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
          <td>${wSold != null ? `<span class="badge ok">${wSold} sold</span>` : `<span class="badge neutral">Unavailable</span>`}</td>
          <td>${p.total_listing_sold_qty != null ? `<strong>${p.total_listing_sold_qty}</strong> <span class="meta-text">total</span>` : `<span class="meta-text">Not exposed</span>`}</td>
          <td>$${Number(p.estimated_unit_profit || 0).toFixed(2)}</td>
          <td><strong>${p.opportunity_score ?? "-"}</strong></td>
          <td class="meta-text">${p.last_sold_date ? esc(String(p.last_sold_date).slice(0, 10)) : "-"}</td>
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
      const res = await MarketLensAPI.post("/api/title-builder/analyze", {
        seed_input: seed,
        reference_titles: refs.length ? refs : null,
        use_live_ebay_data: $("tb-live").checked,
        max_variations: 5,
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

  // ---- Module 4: 100 Winning Products ----
  async function loadWinningRunsList(autoLoadLatest = true) {
    try {
      const data = await MarketLensAPI.get("/api/winning-products/runs");
      const runs = data.runs || [];
      const wrap = $("wp-past-runs-wrap");
      const sel = $("wp-past-runs-select");
      if (!runs.length) {
        wrap.classList.add("hidden");
        return;
      }
      wrap.classList.remove("hidden");
      sel.innerHTML = runs.map((r) => {
        const dt = (r.created_at || "").slice(0, 16).replace("T", " ");
        return `<option value="${esc(r.id)}" ${r.id === state.currentWinningRunId ? "selected" : ""}>${dt} UTC — ${r.qualifying_count} items (${r.status})</option>`;
      }).join("");

      if (autoLoadLatest && !state.currentWinningRunId) {
        const latestDone = runs.find((r) => r.status === "completed");
        if (latestDone) {
          state.currentWinningRunId = latestDone.id;
          state.currentWinningPage = 1;
          sel.value = latestDone.id;
          pollWinningRun(latestDone.id);
        }
      }
    } catch (_) {}
  }

  async function startWinningProducts() {
    $("wp-notice").classList.add("hidden");
    $("wp-progress-card").classList.remove("hidden");
    $("wp-progress-bar").style.width = "5%";
    $("wp-progress-pct").textContent = "5%";
    $("wp-progress-msg").textContent = "Launching Category & Subcategory discovery...";
    $("btn-winning-search").disabled = true;

    const payload = {
      category_id: $("wp-category") ? $("wp-category").value : "11700",
      subcategory_id: ($("wp-subcategory") && $("wp-subcategory").value !== "all") ? $("wp-subcategory").value : null,
      min_sales_30d: $("wp-min-sales") ? Math.max(1, parseInt($("wp-min-sales").value, 10) || 15) : 15,
      exclude_private_label: $("wp-exclude-pl") ? $("wp-exclude-pl").checked : true,
      strict_30d_sales: $("wp-strict-30d") ? $("wp-strict-30d").checked : false,
    };

    try {
      const start = await MarketLensAPI.post("/api/winning-products/run", payload);
      state.currentWinningRunId = start.run_id;
      state.currentWinningPage = 1;
      pollWinningRun(start.run_id);
    } catch (err) {
      $("btn-winning-search").disabled = false;
      $("wp-progress-card").classList.add("hidden");
      $("wp-notice").className = "alert-banner error";
      $("wp-notice").textContent = err.message;
      $("wp-notice").classList.remove("hidden");
    }
  }

  async function pollWinningRun(runId) {
    if (state.winningPollTimer) clearTimeout(state.winningPollTimer);
    try {
      const data = await MarketLensAPI.get(`/api/winning-products/runs/${runId}?page=${state.currentWinningPage}&page_size=20`);
      $("wp-progress-bar").style.width = `${data.progress_percent}%`;
      $("wp-progress-pct").textContent = `${data.progress_percent}%`;
      $("wp-progress-msg").textContent = data.progress_message;

      if (data.status === "queued" || data.status === "running") {
        $("wp-progress-card").classList.remove("hidden");
        $("btn-winning-search").disabled = true;
        state.winningPollTimer = setTimeout(() => pollWinningRun(runId), 1200);
        return;
      }

      $("btn-winning-search").disabled = false;
      $("wp-progress-card").classList.add("hidden");

      if (data.status === "failed") {
        $("wp-notice").className = "alert-banner error";
        $("wp-notice").textContent = data.error_message || "Discovery failed.";
        $("wp-notice").classList.remove("hidden");
        $("wp-grid").innerHTML = "";
        $("wp-pagination").classList.add("hidden");
        $("wp-results-meta-bar").classList.add("hidden");
        loadWinningRunsList(false);
        return;
      }

      $("wp-notice").className = data.verified_sales_available ? "alert-banner ok" : "alert-banner warn";
      $("wp-notice").textContent = data.progress_message;
      $("wp-notice").classList.remove("hidden");
      renderWinningGrid(data);
      loadWinningRunsList(false);
    } catch (err) {
      $("btn-winning-search").disabled = false;
      toast(err.message, "error");
    }
  }

  function renderWinningGrid(data) {
    state.currentWinningProducts = data.products || [];
    $("wp-results-meta-bar").classList.remove("hidden");
    $("wp-freshness").textContent = `Found ${data.qualifying_count} qualifying products • Source: ${data.data_source} • Freshness Timestamp: ${data.completed_at || data.created_at}`;

    const grid = $("wp-grid");
    if (!state.currentWinningProducts.length) {
      grid.innerHTML = `<div class="empty-state card" style="grid-column: 1 / -1;"><h3>No Qualifying Products Found</h3><p>No unseen Home &amp; Kitchen products met the criteria on this run. Never padded with fake items.</p></div>`;
      $("wp-pagination").classList.add("hidden");
      return;
    }

    grid.innerHTML = state.currentWinningProducts.map((p, idx) => `
      <article class="product-card">
        <div class="product-card-img-wrap">
          <img src="${esc(p.image_url || "")}" alt="${esc(p.title)}" onerror="this.style.visibility='hidden'" />
        </div>
        <div class="product-card-body">
          <a class="prod-title-link" href="${esc(p.item_web_url)}" target="_blank" rel="noopener">${esc(p.title)}</a>
          <div class="badge-row">
            <span class="badge neutral">${esc(p.category_name || "eBay USA")}</span>
            <span class="badge ${p.is_private_label ? "warn" : "ok"}">${esc(p.brand_type || "Standard")}</span>
          </div>
          <div class="product-card-metrics">
            <div class="metric-kv"><span>Price</span><strong>$${Number(p.price_usd).toFixed(2)}</strong></div>
            <div class="metric-kv"><span>Verified Sales (30d)</span><strong>${p.verified_sales_30d != null ? p.verified_sales_30d : "Unavailable"}</strong></div>
            <div class="metric-kv"><span>Lifetime Sold (getItem)</span><strong>${p.total_listing_sold_qty != null ? p.total_listing_sold_qty : "Not exposed"}</strong></div>
            <div class="metric-kv"><span>Competition</span><strong>${esc(p.competition_level || "-")}</strong></div>
            <div class="metric-kv"><span>Est. Monthly Rev</span><strong>${p.estimated_monthly_revenue != null ? "$" + Number(p.estimated_monthly_revenue).toFixed(0) : "Unavailable"}</strong></div>
            <div class="metric-kv"><span>Est. Profit</span><strong>$${Number(p.estimated_unit_profit || 0).toFixed(2)}</strong></div>
            <div class="metric-kv"><span>Opportunity</span><strong>${p.opportunity_score ?? "-"}/100</strong></div>
            <div class="metric-kv"><span>Researched</span><strong>${esc((p.last_researched_at || "").slice(0, 10))}</strong></div>
          </div>
          <div class="product-card-actions">
            <button class="btn btn-primary btn-sm" style="flex:1" data-detail-wp="${idx}">Research View</button>
            <button class="btn btn-secondary btn-sm" data-save-wp="${idx}">Save</button>
          </div>
        </div>
      </article>
    `).join("");

    grid.querySelectorAll("[data-detail-wp]").forEach((b) =>
      b.addEventListener("click", () => openProductModal(state.currentWinningProducts[Number(b.dataset.detailWp)]))
    );
    grid.querySelectorAll("[data-save-wp]").forEach((b) =>
      b.addEventListener("click", () => saveProductToAccount(state.currentWinningProducts[Number(b.dataset.saveWp)]))
    );

    const pg = data.pagination;
    $("wp-pagination").classList.remove("hidden");
    $("wp-page-info").textContent = `Page ${pg.page} of ${pg.total_pages} (${pg.total_items} items)`;
    $("btn-wp-prev").disabled = pg.page <= 1;
    $("btn-wp-next").disabled = pg.page >= pg.total_pages;
  }

  // ---- Product Detail Modal ----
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
          <div class="breakdown-item"><span>Verified Sales (30d)</span><strong>${p.verified_sales_30d != null ? p.verified_sales_30d : "Unavailable"}</strong></div>
          <div class="breakdown-item"><span>Lifetime Listing Sold Qty</span><strong id="modal-sold-qty">${p.total_listing_sold_qty != null ? p.total_listing_sold_qty : "Unavailable"}</strong></div>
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

  async function saveProductToAccount(p) {
    try {
      await MarketLensAPI.post("/api/research/saved", {
        ebay_item_id: p.ebay_item_id,
        notes: "",
        product_snapshot: p,
      });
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
        grid.innerHTML = `<div class="empty-inline">No saved products yet. Save items from Product Research or 100 Winning Products.</div>`;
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

  // ---- Settings & Account ----
  async function loadSettings() {
    try {
      const [me, status, logs, notifCfg] = await Promise.all([
        MarketLensAPI.get("/api/auth/me"),
        MarketLensAPI.get("/api/account/api-status"),
        MarketLensAPI.get("/api/account/api-logs"),
        MarketLensAPI.get("/api/account/ebay-notification-config"),
      ]);
      state.user = me;
      applyTheme(me.theme_preference);
      applyFeeSettingsToUI(me.fee_settings);

      const e = status.ebay;
      if ($("ebay-env")) $("ebay-env").value = e.environment || "production";
      if ($("ebay-insights")) $("ebay-insights").checked = Boolean(e.marketplace_insights_enabled);

      $("settings-api-status").innerHTML = `
        <div class="breakdown-list">
          <div class="breakdown-item"><span>Credentials Status</span><strong>${e.configured ? `Configured (${esc(e.client_id_preview)})` : "Not Configured (.env)"}</strong></div>
          <div class="breakdown-item"><span>Environment</span><strong>${esc(e.environment)}</strong></div>
          <div class="breakdown-item"><span>Browse &amp; Taxonomy APIs</span><strong>${e.browse_api_ready ? "Ready" : "Awaiting Keys"}</strong></div>
          <div class="breakdown-item"><span>Marketplace Insights (30d Sold)</span><strong>${e.marketplace_insights_enabled ? "Enabled" : "Disabled (Requires Approval)"}</strong></div>
        </div>
        <ul class="plan-features" style="margin-top:10px;">${status.notes.map((n) => `<li>&bull; ${esc(n)}</li>`).join("")}</ul>
      `;

      const tbody = $("api-logs-body");
      tbody.innerHTML = logs.logs.length
        ? logs.logs.map((l) => `
          <tr>
            <td>${esc(l.api_name)}</td>
            <td>${l.http_status ?? "ERR"}</td>
            <td>${l.latency_ms}ms</td>
            <td>${l.cache_hit ? "HIT" : "LIVE"}</td>
            <td class="meta-text">${esc(l.created_at.slice(11, 19))}</td>
          </tr>`).join("")
        : `<tr><td colspan="5" class="meta-text">No external eBay API calls logged yet.</td></tr>`;

      if ($("ebay-notif-badge")) {
        const ok = Boolean(notifCfg && notifCfg.token_valid);
        $("ebay-notif-badge").className = ok ? "badge ok" : "badge warn";
        $("ebay-notif-badge").textContent = ok ? `Token Ready (${notifCfg.token_length} chars)` : "Token Not Set";
      }
      if ($("ebay-notif-endpoint") && notifCfg) {
        $("ebay-notif-endpoint").value = notifCfg.notification_endpoint_override || "";
      }
      if ($("ebay-notif-status-box") && notifCfg) {
        const originUrl = window.location.origin;
        $("ebay-notif-status-box").innerHTML = `
          <div><strong>Current Origin Endpoint:</strong> <code>${esc(originUrl + notifCfg.endpoint_path)}</code></div>
          <div><strong>Token Status:</strong> ${notifCfg.token_valid ? `Configured (${esc(notifCfg.token_preview)})` : "Not configured — click Generate 48-Char Token"}</div>
        `;
      }
      if ($("ebay-deletion-logs-body") && notifCfg) {
        const dlogs = notifCfg.recent_deletion_logs || [];
        $("ebay-deletion-logs-body").innerHTML = dlogs.length
          ? dlogs.map((d) => `
            <tr>
              <td>${esc((d.notification_id || "").slice(0, 14))}</td>
              <td>${esc(d.topic)}</td>
              <td>${d.records_scrubbed}</td>
              <td class="meta-text">${esc((d.processed_at || "").slice(0, 19).replace("T", " "))}</td>
            </tr>`).join("")
          : `<tr><td colspan="4" class="meta-text">No account deletion notifications received yet.</td></tr>`;
      }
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
        ["100 Winning Runs Today", u.winning_runs_today, p.daily_winning_runs],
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

  // ---- Wire Events ----
  function initEvents() {
    function activateAuthTab(mode) {
      const isReg = mode === "register";
      $("tab-login").classList.toggle("active", !isReg);
      $("tab-register").classList.toggle("active", isReg);
      $("login-form").classList.toggle("hidden", isReg);
      $("register-form").classList.toggle("hidden", !isReg);
    }

    $("tab-login").addEventListener("click", () => activateAuthTab("login"));
    $("tab-register").addEventListener("click", () => activateAuthTab("register"));
    if ($("hero-btn-signin")) {
      $("hero-btn-signin").addEventListener("click", () => {
        activateAuthTab("login");
        $("login-email").focus();
      });
    }
    if ($("hero-btn-signup")) {
      $("hero-btn-signup").addEventListener("click", () => {
        activateAuthTab("register");
        $("reg-name").focus();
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
    if ($("pr-root-category")) {
      $("pr-root-category").addEventListener("change", () => populateSubcategoriesFor("pr-root-category", "pr-category"));
    }
    if ($("competitor-form")) {
      $("competitor-form").addEventListener("submit", handleCompetitorSearch);
    }
    if ($("cr-category")) {
      $("cr-category").addEventListener("change", () => populateSubcategoriesFor("cr-category", "cr-subcategory"));
    }
    if ($("wp-category")) {
      $("wp-category").addEventListener("change", () => populateSubcategoriesFor("wp-category", "wp-subcategory"));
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

    $("btn-winning-search").addEventListener("click", startWinningProducts);
    $("btn-wp-load-run").addEventListener("click", () => {
      const runId = $("wp-past-runs-select").value;
      if (runId) {
        state.currentWinningRunId = runId;
        state.currentWinningPage = 1;
        pollWinningRun(runId);
      }
    });
    $("btn-winning-reset").addEventListener("click", async () => {
      try {
        const res = await MarketLensAPI.del("/api/winning-products/history");
        toast(`Cleared ${res.cleared_product_ids} previously seen product IDs.`);
      } catch (err) {
        toast(err.message, "error");
      }
    });
    $("btn-wp-prev").addEventListener("click", () => {
      if (state.currentWinningPage > 1 && state.currentWinningRunId) {
        state.currentWinningPage--;
        pollWinningRun(state.currentWinningRunId);
      }
    });
    $("btn-wp-next").addEventListener("click", () => {
      if (state.currentWinningRunId) {
        state.currentWinningPage++;
        pollWinningRun(state.currentWinningRunId);
      }
    });
    $("btn-wp-export-csv").addEventListener("click", async () => {
      if (!state.currentWinningRunId) return toast("Run or load a discovery run first.", "error");
      try {
        await MarketLensAPI.downloadGet(
          `/api/winning-products/runs/${encodeURIComponent(state.currentWinningRunId)}/export?format=csv`,
          `market_lens_winning_${state.currentWinningRunId.slice(0, 8)}.csv`
        );
      } catch (err) { toast(err.message, "error"); }
    });
    $("btn-wp-export-xlsx").addEventListener("click", async () => {
      if (!state.currentWinningRunId) return toast("Run or load a discovery run first.", "error");
      try {
        await MarketLensAPI.downloadGet(
          `/api/winning-products/runs/${encodeURIComponent(state.currentWinningRunId)}/export?format=xlsx`,
          `market_lens_winning_${state.currentWinningRunId.slice(0, 8)}.xlsx`
        );
      } catch (err) { toast(err.message, "error"); }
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

    $("ebay-creds-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await MarketLensAPI.post("/api/account/ebay-credentials", {
          ebay_env: $("ebay-env").value,
          ebay_client_id: $("ebay-client-id").value,
          ebay_client_secret: $("ebay-client-secret").value,
          enable_marketplace_insights: $("ebay-insights").checked,
        });
        $("ebay-client-secret").value = "";
        toast(res.message);
        await Promise.all([loadSettings(), loadDashboard()]);
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("btn-ebay-test").addEventListener("click", async () => {
      const box = $("settings-api-test-result");
      box.className = "alert-banner";
      box.textContent = "Testing live eBay OAuth & Browse API connection...";
      box.classList.remove("hidden");
      try {
        const res = await MarketLensAPI.post("/api/account/ebay-test", {});
        box.className = res.status === "connected" ? "alert-banner ok" : "alert-banner warn";
        box.textContent = `${res.message} (Insights scope: ${res.marketplace_insights_status})`;
      } catch (err) {
        box.className = "alert-banner error";
        box.textContent = err.message;
      }
    });

    $("btn-verify-taxonomy").addEventListener("click", async () => {
      const box = $("settings-api-test-result");
      box.className = "alert-banner";
      box.textContent = "Verifying EBAY_US Commerce Taxonomy category tree...";
      box.classList.remove("hidden");
      try {
        const res = await MarketLensAPI.get("/api/research/verify-categories");
        box.className = "alert-banner ok";
        box.textContent = `Verified Tree ${res.category_tree_id} (v${res.category_tree_version || "?"}): ${res.verified_root.categoryName || "Kitchen, Dining & Bar"} — ${res.child_subcategories_count} direct subcategories.`;
      } catch (err) {
        box.className = "alert-banner error";
        box.textContent = err.message;
      }
    });

    $("btn-gen-notif-token").addEventListener("click", async () => {
      try {
        const res = await MarketLensAPI.post("/api/account/ebay-notification-token", {
          generate_new: true,
          token_length: 48,
          notification_endpoint: $("ebay-notif-endpoint").value.trim(),
        });
        $("ebay-notif-token").value = res.verification_token;
        toast(`Generated & saved ${res.token_length}-char verification token!`);
        loadSettings();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("btn-copy-notif-token").addEventListener("click", async () => {
      const val = $("ebay-notif-token").value.trim();
      if (!val) return toast("Generate or enter a verification token first.", "error");
      await navigator.clipboard.writeText(val);
      toast("Verification token copied to clipboard!");
    });

    $("ebay-notif-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await MarketLensAPI.post("/api/account/ebay-notification-token", {
          verification_token: $("ebay-notif-token").value.trim(),
          notification_endpoint: $("ebay-notif-endpoint").value.trim(),
          generate_new: !$("ebay-notif-token").value.trim(),
        });
        $("ebay-notif-token").value = res.verification_token;
        toast(res.message);
        loadSettings();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("btn-db-backup").addEventListener("click", async () => {
      try {
        const res = await MarketLensAPI.post("/api/account/backup", {});
        toast(`Backup created: ${res.backup_filename}`);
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
