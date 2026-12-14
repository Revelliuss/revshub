/* ==========================================================================
   REVS HUB v1.0 — EVRENSEL FRONTEND CONTROLLER
   3 Temiz Sekme (Uygulamalar R-E-V, Sağlık & Motorlar, Ayarlar)
   PyWebView API + /api HTTP fallback, Hub Öz-Güncelleme, Özel Modal & Toast
   ========================================================================== */

(function () {
  "use strict";

  let _booted = false;
  let _eventsBound = false;
  let _windowControlsInit = false;
  const launchingApps = new Set();

  const state = {
    ecosystem: null,
    settings: null,
    hubInfo: null,
    activeTab: "tab-apps",
    activeAppJobs: {},   // app_id -> { job_id, stage, progress_pct, status }
    activeToolJobs: {},  // tool_name -> { job_id, stage, progress_pct, status }
    selfUpdateJob: null, // { job_id, stage, progress_pct, status }
    pollingTimer: null,
    openFolderMenuAppId: null,
  };

  // =========================================================================
  // 1. BACKEND API KÖPRÜSÜ (pywebview.api -> HTTP /api fallback)
  // =========================================================================
  async function callApi(method, ...args) {
    if (window.pywebview && window.pywebview.api && typeof window.pywebview.api[method] === "function") {
      return await window.pywebview.api[method](...args);
    }
    const headers = { "Content-Type": "application/json" };
    if (window.__REVS_TOKEN__) {
      headers["X-Revs-Token"] = window.__REVS_TOKEN__;
    }
    const resp = await fetch(`/api/${encodeURIComponent(method)}`, {
      method: "POST",
      headers,
      body: JSON.stringify({ args }),
    });
    if (!resp.ok) {
      let msg = `API hatası (${resp.status})`;
      try {
        const errObj = await resp.json();
        if (errObj && errObj.error) msg = errObj.error;
      } catch (_) {}
      throw new Error(msg);
    }
    return await resp.json();
  }

  // =========================================================================
  // 2. TOAST & ÖZEL ONAY MODALI (Asla alert/confirm/prompt kullanılmaz)
  // =========================================================================
  function showToast(message, type = "info", durationMs = 3400) {
    const box = document.getElementById("toast-container");
    if (!box) return;
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    box.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transform = "translateY(8px)";
      el.style.transition = "all 0.2s ease";
      setTimeout(() => el.remove(), 220);
    }, durationMs);
  }

  function openConfirmModal({
    title = "Onay",
    message = "",
    okText = "Onayla",
    okDanger = false,
    optionLabel = "",
    optionChecked = false,
  }) {
    return new Promise((resolve) => {
      const backdrop = document.getElementById("confirm-modal");
      const titleEl = document.getElementById("confirm-modal-title");
      const msgEl = document.getElementById("confirm-modal-message");
      const optWrap = document.getElementById("confirm-modal-opt-wrap");
      const optCheck = document.getElementById("confirm-modal-opt-check");
      const optLbl = document.getElementById("confirm-modal-opt-label");
      const btnOk = document.getElementById("confirm-modal-ok");
      const btnCancel = document.getElementById("confirm-modal-cancel");
      const btnX = document.getElementById("confirm-modal-x");

      titleEl.textContent = title;
      msgEl.textContent = message;
      btnOk.textContent = okText;
      btnOk.className = okDanger ? "btn btn-danger" : "btn btn-primary";

      if (optionLabel) {
        optWrap.hidden = false;
        optLbl.textContent = optionLabel;
        optCheck.checked = Boolean(optionChecked);
      } else {
        optWrap.hidden = true;
        optCheck.checked = false;
      }

      backdrop.hidden = false;

      const cleanup = (confirmed) => {
        backdrop.hidden = true;
        btnOk.removeEventListener("click", onOk);
        btnCancel.removeEventListener("click", onCancel);
        btnX.removeEventListener("click", onCancel);
        backdrop.removeEventListener("click", onBackdrop);
        document.removeEventListener("keydown", onKey);
        resolve({ confirmed, optionValue: optCheck.checked });
      };
      const onOk = () => cleanup(true);
      const onCancel = () => cleanup(false);
      const onBackdrop = (ev) => {
        if (ev.target === backdrop) cleanup(false);
      };
      const onKey = (ev) => {
        if (ev.key === "Escape") cleanup(false);
      };

      btnOk.addEventListener("click", onOk);
      btnCancel.addEventListener("click", onCancel);
      btnX.addEventListener("click", onCancel);
      backdrop.addEventListener("click", onBackdrop);
      document.addEventListener("keydown", onKey);
    });
  }

  // =========================================================================
  // 3. YARDIMCILAR (HTML ESCAPE, TEMA, SEKME GEÇİŞİ)
  // =========================================================================
  function esc(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatTimestamp(isoStr) {
    if (!isoStr) return "—";
    return String(isoStr).replace("T", " ").slice(0, 19);
  }

  function applyTheme(theme, bgStyle) {
    const root = document.documentElement;
    if (theme && ["purple", "cyan", "oled", "emerald"].includes(theme)) {
      root.setAttribute("data-theme", theme);
      document.querySelectorAll(".theme-swatch").forEach((b) => {
        b.classList.toggle("active", b.dataset.themeVal === theme);
      });
      try {
        localStorage.setItem("revs_hub_theme", theme);
      } catch (_) {}
    }
    if (bgStyle && ["aurora", "solid"].includes(bgStyle)) {
      root.setAttribute("data-bg-style", bgStyle);
      document.querySelectorAll("#bg-style-group .seg-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.bgVal === bgStyle);
      });
      try {
        localStorage.setItem("revs_hub_bg_style", bgStyle);
      } catch (_) {}
    }
  }

  function switchTab(tabId) {
    state.activeTab = tabId;
    document.querySelectorAll(".nav-item").forEach((el) => {
      el.classList.toggle("active", el.dataset.tab === tabId);
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === tabId);
    });
    closeAllFolderMenus();
  }

  function closeAllFolderMenus() {
    state.openFolderMenuAppId = null;
    document.querySelectorAll(".folder-menu").forEach((m) => {
      m.hidden = true;
    });
  }

  function setSidebarStatus(title, sub, busy = false) {
    const t = document.getElementById("sidebar-status-title");
    const s = document.getElementById("sidebar-status-sub");
    const d = document.getElementById("sidebar-status-dot");
    if (t) t.textContent = title;
    if (s) s.textContent = sub;
    if (d) d.classList.toggle("busy", busy);
  }

  // =========================================================================
  // 4. VERİ YÜKLEME & RENDER
  // =========================================================================
  function applyBootOrState(eco, settings, hubInfo) {
    if (eco) state.ecosystem = eco;
    if (settings) state.settings = settings;
    if (hubInfo) state.hubInfo = hubInfo;

    if (state.settings) {
      applyTheme(state.settings.theme, state.settings.bg_style);
    }
    renderTitlebarAndSidebar();
    renderHubUpdateBanner();
    renderAppsTab();
    renderHealthTab();
    renderSettingsTab();
  }

  async function refreshAll(silent = false, forceCatalog = false) {
    try {
      if (forceCatalog) {
        await callApi("refresh_catalog").catch(() => null);
      }
      const [eco, settings, hubInfo] = await Promise.all([
        callApi("get_ecosystem_status"),
        callApi("get_settings"),
        callApi("get_hub_info"),
      ]);
      applyBootOrState(eco, settings, hubInfo);

      if (!silent) {
        showToast("Ekosistem durumu ve katalog güncellendi.", "success", 2200);
      }
    } catch (err) {
      showToast(`Durum yüklenemedi: ${err.message}`, "error");
    }
  }

  function renderHubUpdateBanner() {
    const banner = document.getElementById("hub-update-banner");
    if (!banner || !state.ecosystem) return;
    const eco = state.ecosystem;
    const hasUpdate = Boolean(eco.hub_update_available);
    banner.hidden = !hasUpdate;
    if (!hasUpdate) return;

    const titleEl = document.getElementById("hub-update-title");
    const notesEl = document.getElementById("hub-update-notes");
    const progEl = document.getElementById("hub-update-progress");
    const btnEl = document.getElementById("btn-update-self");

    titleEl.textContent = `Revs Hub v${eco.hub_latest_version} Hazır — Güncelle`;
    notesEl.textContent = eco.hub_update_notes ? `• ${eco.hub_update_notes}` : "";

    if (state.selfUpdateJob && state.selfUpdateJob.status === "running") {
      progEl.hidden = false;
      progEl.textContent = `${state.selfUpdateJob.stage || "İndiriliyor..."} (${state.selfUpdateJob.progress_pct || 0}%)`;
      btnEl.disabled = true;
    } else {
      progEl.hidden = true;
      progEl.textContent = "";
      btnEl.disabled = !eco.hub_download_url;
    }
  }

  function renderTitlebarAndSidebar() {
    const eco = state.ecosystem;
    if (eco && eco.summary) {
      const sum = eco.summary;
      const updBadge = document.getElementById("badge-updates");
      if (updBadge) {
        const totalUpd = (sum.update_count || 0) + (eco.hub_update_available ? 1 : 0);
        if (totalUpd > 0) {
          updBadge.style.display = "inline-flex";
          updBadge.textContent = String(totalUpd);
        } else {
          updBadge.style.display = "none";
        }
      }
      const hDot = document.getElementById("dot-health-state");
      if (hDot) {
        hDot.className = "nav-dot";
        const sh = eco.shared ? eco.shared.status : "degraded";
        if (sum.broken_count > 0 || sh === "broken") hDot.classList.add("err");
        else if (sum.degraded_count > 0 || sh === "degraded") hDot.classList.add("warn");
        else hDot.classList.add("ok");
      }
      const hasBusy =
        Boolean(state.selfUpdateJob) ||
        Object.keys(state.activeAppJobs).length > 0 ||
        Object.keys(state.activeToolJobs).length > 0;
      if (!hasBusy) {
        setSidebarStatus(
          `${sum.installed_count}/${sum.total_apps} Uygulama Kurulu`,
          `Son yenileme: ${formatTimestamp(eco.timestamp).slice(11)}`,
          false
        );
      }
    }
  }

  // -------------------------------------------------------------------------
  // SEKME 1 RENDER: UYGULAMALAR (R · E · V)
  // -------------------------------------------------------------------------
  function getHealthPillHtml(hc) {
    if (!hc) return `<span class="pill pill-muted">Taranmadı</span>`;
    const st = hc.status;
    if (st === "healthy") return `<span class="pill pill-success">Sağlıklı (${hc.elapsed_ms} ms)</span>`;
    if (st === "degraded") return `<span class="pill pill-warning">Kısmi (${hc.elapsed_ms} ms)</span>`;
    return `<span class="pill pill-danger">Sorunlu</span>`;
  }

  function renderAppIconHtml(iconKey) {
    if (iconKey === "media") {
      return `<svg class="app-svg-icon" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#C084FC" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="5 3 19 12 5 21 5 3"/></svg>`;
    }
    if (iconKey === "novel") {
      return `<svg class="app-svg-icon" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#22D3EE" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>`;
    }
    if (iconKey === "clipper") {
      return `<svg class="clipper-v-icon" width="26" height="26" viewBox="0 0 28 28" fill="none" aria-hidden="true"><path d="M5.5 6.5L14 22.5L22.5 6.5" stroke="#10B981" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/><path d="M9.5 6.5L14 15.2L18.5 6.5" stroke="#34D399" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" opacity="0.88"/></svg>`;
    }
    return `<svg class="app-svg-icon" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="4"/></svg>`;
  }

  function renderAppsTab() {
    const eco = state.ecosystem;
    if (!eco) return;
    const sum = eco.summary;

    document.getElementById("metric-installed").textContent = `${sum.installed_count} / ${sum.total_apps}`;
    document.getElementById("metric-healthy").textContent = `${sum.healthy_count} / ${sum.total_apps}`;
    document.getElementById("metric-updates").textContent = String(sum.update_count);
    document.getElementById("metric-shared").textContent = `${sum.shared_ok_count} / ${sum.shared_total_count}`;

    const grid = document.getElementById("apps-grid");
    if (!eco.apps || eco.apps.length === 0) {
      grid.innerHTML = `<div class="empty-state">Katalogda kayıtlı uygulama yok.</div>`;
      return;
    }

    grid.innerHTML = eco.apps
      .map((app) => {
        const iconHtml = renderAppIconHtml(app.icon);
        const clipperBadge =
          app.icon === "clipper"
            ? `<span class="pill pill-clipper" title="Revs Clipper Studio (V)">V · 0 FPS</span>`
            : "";
        const verText = app.installed
          ? app.update_available
            ? `v${esc(app.installed_version || "?")} → v${esc(app.catalog_version)}`
            : `v${esc(app.installed_version || app.catalog_version)}`
          : `v${esc(app.catalog_version)}`;

        const installPill = app.installed
          ? app.update_available
            ? `<span class="pill pill-warning">Güncelleme Var</span>`
            : `<span class="pill pill-success">Kurulu</span>`
          : `<span class="pill pill-muted">Kurulu Değil</span>`;

        const activeJob = state.activeAppJobs[app.id];
        const progressHtml = activeJob
          ? `
            <div class="progress-box">
              <div class="progress-head">
                <span>${esc(activeJob.stage || "İşleniyor...")}</span>
                <span>${activeJob.progress_pct || 0}%</span>
              </div>
              <div class="progress-track">
                <div class="progress-fill" style="width:${Math.max(6, activeJob.progress_pct || 0)}%"></div>
              </div>
            </div>
          `
          : "";

        const installBtnLabel = app.installed
          ? app.update_available
            ? "Güncelle"
            : "Yeniden Kur"
          : "Kur";
        const installBtnClass = !app.installed || app.update_available ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
        const busyDisabled = activeJob ? "disabled" : "";
        const shaPill = app.setup_source && app.setup_source.sha256 ? "SHA256 Doğrulamalı" : "Resmi Kanal";

        return `
          <article class="app-card" data-app-id="${esc(app.id)}">
            <div class="app-card-top">
              <div class="app-identity">
                <div class="app-avatar ${app.icon === "clipper" ? "app-avatar-clipper" : ""}" style="border-color:${esc(app.accent)}55; background:${esc(app.accent)}22;">${iconHtml}</div>
                <div class="app-title-block">
                  <div class="app-title-row">
                    <h3>${esc(app.name)}</h3>
                    <span class="pill pill-accent">${verText}</span>
                    ${clipperBadge}
                  </div>
                  <p class="app-tagline">${esc(app.tagline)}</p>
                </div>
              </div>
            </div>

            <div class="app-badges-row">
              ${installPill}
              ${getHealthPillHtml(app.last_health_check)}
              <span class="pill pill-muted">${shaPill}</span>
            </div>

            <div class="app-meta-grid">
              <div class="meta-cell">
                <span>Paket Kaynağı</span>
                <strong title="${esc(app.setup_source.path_or_url)}">${esc(app.setup_source.label)}${app.setup_source.size_human ? ` (${esc(app.setup_source.size_human)})` : ""}</strong>
              </div>
              <div class="meta-cell">
                <span>Kütüphane</span>
                <strong title="${esc(app.library_dir)}">${app.library_exists ? esc(app.library_size_human) : "Yok"}</strong>
              </div>
              <div class="meta-cell">
                <span>Ortak Motor</span>
                <strong>${app.requires_shared_bin ? "FFmpeg + yt-dlp" : "Bağımsız"}</strong>
              </div>
            </div>

            ${progressHtml}

            <div class="app-actions-row">
              <button class="btn btn-success btn-sm" type="button" data-action="launch" data-app-id="${esc(app.id)}" ${!app.exe_exists || activeJob || launchingApps.has(app.id) ? "disabled" : ""}>
                ▶ Başlat
              </button>
              <button class="${installBtnClass}" type="button" data-action="install" data-app-id="${esc(app.id)}" ${!app.setup_source.available || activeJob ? "disabled" : ""}>
                ⬇ ${installBtnLabel}
              </button>
              <button class="btn btn-danger btn-sm" type="button" data-action="uninstall" data-app-id="${esc(app.id)}" ${!app.uninstaller_exists || activeJob ? "disabled" : ""}>
                Kaldır
              </button>
              <button class="btn btn-secondary btn-sm" type="button" data-action="health" data-app-id="${esc(app.id)}" ${busyDisabled}>
                🩺 Tara
              </button>
              <div class="folder-dropdown">
                <button class="btn btn-ghost btn-sm" type="button" data-action="folder-menu" data-app-id="${esc(app.id)}">
                  📁 Klasör ▾
                </button>
                <div class="folder-menu" id="folder-menu-${esc(app.id)}" ${state.openFolderMenuAppId === app.id ? "" : "hidden"}>
                  <button class="folder-menu-item" type="button" data-action="open-folder" data-app-id="${esc(app.id)}" data-kind="install" ${app.exe_exists || app.installed ? "" : "disabled"}>Kurulum Klasörü</button>
                  <button class="folder-menu-item" type="button" data-action="open-folder" data-app-id="${esc(app.id)}" data-kind="data" ${app.data_dir_exists ? "" : "disabled"}>Veri Klasörü</button>
                  <button class="folder-menu-item" type="button" data-action="open-folder" data-app-id="${esc(app.id)}" data-kind="library" ${app.library_exists ? "" : "disabled"}>Kütüphane Klasörü</button>
                </div>
              </div>
            </div>
          </article>
        `;
      })
      .join("");
  }

  // -------------------------------------------------------------------------
  // SEKME 2 RENDER: SAĞLIK & MOTORLAR
  // -------------------------------------------------------------------------
  function renderHealthTab() {
    const eco = state.ecosystem;
    if (!eco || !eco.shared) return;
    const shared = eco.shared;
    const tools = shared.tools || {};

    const engineCards = [];
    for (const key of ["yt-dlp", "ffmpeg", "ffprobe"]) {
      const t = tools[key] || { name: key, installed: false, version: "Eksik", path: "", size_human: "—", updatable: false };
      const toolJob = state.activeToolJobs[key];
      const badge = t.installed
        ? `<span class="pill pill-success">Kurulu</span>`
        : `<span class="pill pill-warning">Eksik</span>`;

      const progHtml = toolJob
        ? `
          <div class="progress-box">
            <div class="progress-head">
              <span>${esc(toolJob.stage || "İndiriliyor...")}</span>
              <span>${toolJob.progress_pct || 0}%</span>
            </div>
            <div class="progress-track"><div class="progress-fill" style="width:${Math.max(6, toolJob.progress_pct || 0)}%"></div></div>
          </div>
        `
        : "";

      const actionHtml = t.updatable
        ? `<button class="btn btn-primary btn-sm" type="button" data-action="update-tool" data-tool="${esc(key)}" ${toolJob ? "disabled" : ""}>${t.installed ? "Güncelle" : "İndir & Kur"}</button>`
        : `<span class="field-hint">FFmpeg paketi ile birlikte kurulur</span>`;

      engineCards.push(`
        <div class="engine-card">
          <div class="engine-top">
            <span class="engine-name">${esc(key)}</span>
            ${badge}
          </div>
          <div class="engine-meta">Sürüm: <strong>${esc(t.version)}</strong> • Boyut: ${esc(t.size_human)}</div>
          <div class="engine-meta">${esc(t.path)}</div>
          ${progHtml}
          <div class="engine-actions">${actionHtml}</div>
        </div>
      `);
    }

    const wv2 = shared.webview2 || {};
    engineCards.push(`
      <div class="engine-card">
        <div class="engine-top">
          <span class="engine-name">WebView2 Runtime</span>
          ${wv2.installed ? `<span class="pill pill-success">Kurulu</span>` : `<span class="pill pill-danger">Eksik</span>`}
        </div>
        <div class="engine-meta">Sürüm: <strong>${esc(wv2.version || "Bulunamadı")}</strong></div>
        <div class="engine-meta">Edge Chromium WebView2 masaüstü motoru</div>
      </div>
    `);

    const pd = shared.programdata || {};
    engineCards.push(`
      <div class="engine-card">
        <div class="engine-top">
          <span class="engine-name">ProgramData\\Revs İzni</span>
          ${pd.writable ? `<span class="pill pill-success">Yazılabilir</span>` : `<span class="pill pill-danger">Yazılamıyor</span>`}
        </div>
        <div class="engine-meta">${esc(pd.path || "C:\\ProgramData\\Revs")}</div>
        <div class="engine-meta">${pd.writable ? "Manifest ve merkezi veri yazma izni doğrulandı." : esc(pd.error || "Erişim izni gerekli")}</div>
      </div>
    `);

    document.getElementById("shared-engines-grid").innerHTML = engineCards.join("");

    const reportsEl = document.getElementById("health-reports-list");
    reportsEl.innerHTML = (eco.apps || [])
      .map((app) => {
        const hc = app.last_health_check;
        const issuesHtml =
          hc && Array.isArray(hc.issues) && hc.issues.length > 0
            ? `<ul class="issues-list">${hc.issues.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`
            : hc
            ? `<span class="pill pill-success">Sorun tespit edilmedi</span>`
            : `<p class="field-hint">Henüz sağlık taraması çalıştırılmadı.</p>`;

        const jsonHtml =
          hc && hc.payload
            ? `<pre class="json-preview">${esc(JSON.stringify(hc.payload, null, 2))}</pre>`
            : "";

        return `
          <div class="health-report-card">
            <div class="card-top-row">
              <div>
                <h3>${esc(app.name)}</h3>
                <p class="field-hint">${
                  hc
                    ? `${hc.mode === "installed" ? "Kurulu EXE" : "Kurulu Değil"} • ${hc.elapsed_ms} ms • ${formatTimestamp(hc.checked_at)}`
                    : "Tarama bekleniyor"
                }</p>
              </div>
              <div class="header-actions">
                ${getHealthPillHtml(hc)}
                <button class="btn btn-secondary btn-sm" type="button" data-action="health" data-app-id="${esc(app.id)}">Tara</button>
              </div>
            </div>
            ${issuesHtml}
            ${jsonHtml}
          </div>
        `;
      })
      .join("");
  }

  // -------------------------------------------------------------------------
  // SEKME 3 RENDER: AYARLAR
  // -------------------------------------------------------------------------
  function renderSettingsTab() {
    const cfg = state.settings;
    const info = state.hubInfo;
    if (!cfg) return;

    document.getElementById("input-catalog-url").value = cfg.catalog_url || "";
    document.getElementById("chk-silent-install").checked = cfg.silent_install_default !== false;

    const urlStatus = document.getElementById("catalog-url-status");
    if (cfg.remote_catalog_error) {
      urlStatus.textContent = `Çevrimdışı / yedek katalog etkin (${cfg.remote_catalog_error})`;
      urlStatus.style.color = "#FCD34D";
    } else {
      urlStatus.textContent = "Resmi güncelleme kataloğu bağlı ve güncel.";
      urlStatus.style.color = "#6EE7B7";
    }

    if (info) {
      document.getElementById("hub-info-grid").innerHTML = `
        <div class="info-kv"><span>Sürüm</span><strong>v${esc(info.version)}</strong></div>
        <div class="info-kv"><span>WebView2 Runtime</span><strong>${info.webview2 && info.webview2.installed ? esc(info.webview2.version) : "Eksik"}</strong></div>
        <div class="info-kv"><span>Hub Veri Klasörü</span><strong>${esc(info.config_dir)}</strong></div>
        <div class="info-kv"><span>Manifest Dizini</span><strong>${esc(info.manifest_dir)}</strong></div>
        <div class="info-kv"><span>Ortak Araçlar (Shared\\bin)</span><strong>${esc(info.shared_bin_dir)}</strong></div>
        <div class="info-kv"><span>Paket Önbelleği</span><strong>${esc(info.package_cache_dir)}</strong></div>
      `;
    }
  }

  // =========================================================================
  // 5. CANLI İŞ TAKİBİ (KURULUM, KALDIRMA, ORTAK MOTOR, HUB ÖZ-GÜNCELLEME)
  // =========================================================================
  function ensurePolling() {
    if (state.pollingTimer) return;
    state.pollingTimer = setInterval(pollActiveJobs, 450);
  }

  function stopPollingIfIdle() {
    const hasWork =
      Boolean(state.selfUpdateJob) ||
      Object.keys(state.activeAppJobs).length > 0 ||
      Object.keys(state.activeToolJobs).length > 0;
    if (!hasWork && state.pollingTimer) {
      clearInterval(state.pollingTimer);
      state.pollingTimer = null;
    }
  }

  async function pollActiveJobs() {
    let needsRefresh = false;

    // 1. Hub Öz-Güncelleme İşi
    if (state.selfUpdateJob) {
      try {
        const res = await callApi("get_job_status", state.selfUpdateJob.job_id, 0);
        if (res && res.success && res.job) {
          const job = res.job;
          state.selfUpdateJob = {
            job_id: job.job_id,
            stage: job.stage,
            progress_pct: job.progress_pct,
            status: job.status,
          };
          setSidebarStatus(job.title, job.stage || "Güncelleniyor...", true);
          if (job.status !== "running") {
            state.selfUpdateJob = null;
            if (job.status === "passed") {
              showToast("Revs Hub kurulumu başlatıldı; uygulama yeniden başlayacak.", "success", 5000);
            } else {
              showToast(`Revs Hub güncellenemedi: ${job.error || "Hata"}`, "error", 5500);
            }
          }
          renderHubUpdateBanner();
        }
      } catch (_) {}
    }

    // 2. Uygulama Kurulum / Kaldırma İşleri
    for (const [appId, entry] of Object.entries({ ...state.activeAppJobs })) {
      try {
        const res = await callApi("get_job_status", entry.job_id, 0);
        if (res && res.success && res.job) {
          const job = res.job;
          state.activeAppJobs[appId] = {
            job_id: job.job_id,
            stage: job.stage,
            progress_pct: job.progress_pct,
            status: job.status,
          };
          setSidebarStatus(job.title, job.stage || "Çalışıyor...", true);
          if (job.status !== "running") {
            delete state.activeAppJobs[appId];
            if (job.status === "passed") {
              showToast(`${job.title} tamamlandı.`, "success");
            } else {
              showToast(`${job.title}: ${job.error || "İşlem başarısız"}`, "error", 5000);
            }
            needsRefresh = true;
          }
          renderAppsTab();
        }
      } catch (_) {}
    }

    // 3. Ortak Motor İndirme İşleri (yt-dlp, ffmpeg)
    for (const [toolName, entry] of Object.entries({ ...state.activeToolJobs })) {
      try {
        const res = await callApi("get_job_status", entry.job_id, 0);
        if (res && res.success && res.job) {
          const job = res.job;
          state.activeToolJobs[toolName] = {
            job_id: job.job_id,
            stage: job.stage,
            progress_pct: job.progress_pct,
            status: job.status,
          };
          setSidebarStatus(`${toolName} Güncelleniyor`, job.stage || "İndiriliyor...", true);
          if (job.status !== "running") {
            delete state.activeToolJobs[toolName];
            if (job.status === "passed") {
              showToast(`${toolName} başarıyla güncellendi.`, "success");
            } else {
              showToast(`${toolName} güncellenemedi: ${job.error || "Hata"}`, "error", 5500);
            }
            needsRefresh = true;
          }
          renderHealthTab();
        }
      } catch (_) {}
    }

    if (needsRefresh) {
      await refreshAll(true, false);
    }
    stopPollingIfIdle();
  }

  // =========================================================================
  // 6. KULLANICI EYLEMLERİ
  // =========================================================================
  async function handleScanAll() {
    setSidebarStatus("Ekosistem Taranıyor...", "--health-check çalışıyor", true);
    const btn1 = document.getElementById("btn-scan-all");
    const btn2 = document.getElementById("btn-health-scan-all");
    if (btn1) btn1.disabled = true;
    if (btn2) btn2.disabled = true;
    try {
      const res = await callApi("run_all_health_checks");
      if (res && res.ecosystem) {
        state.ecosystem = res.ecosystem;
        renderTitlebarAndSidebar();
        renderHubUpdateBanner();
        renderAppsTab();
        renderHealthTab();
      } else {
        await refreshAll(true, false);
      }
      showToast("Tüm uygulamalar ve ortak motorlar tarandı.", "success");
    } catch (err) {
      showToast(`Tarama hatası: ${err.message}`, "error");
    } finally {
      if (btn1) btn1.disabled = false;
      if (btn2) btn2.disabled = false;
      renderTitlebarAndSidebar();
    }
  }

  async function handleAppHealthCheck(appId) {
    setSidebarStatus("Sağlık Denetimi...", appId, true);
    try {
      const res = await callApi("run_app_health_check", appId);
      await refreshAll(true, false);
      if (res && res.result) {
        const st = res.result.status;
        showToast(
          `${appId}: ${st.toUpperCase()} (${res.result.elapsed_ms} ms)`,
          st === "healthy" ? "success" : st === "degraded" ? "warning" : "error"
        );
      }
    } catch (err) {
      showToast(`Sağlık denetimi hatası: ${err.message}`, "error");
    }
  }

  async function handleLaunchApp(appId) {
    if (!appId || launchingApps.has(appId)) return;
    launchingApps.add(appId);
    const btns = Array.from(document.querySelectorAll(`button[data-action="launch"][data-app-id="${CSS.escape(appId)}"]`));
    btns.forEach((b) => { b.disabled = true; });
    try {
      const res = await callApi("launch_app", appId);
      if (res && res.success) {
        if (!res.debounced) {
          showToast("Uygulama başlatıldı.", "success");
        }
      } else {
        showToast((res && res.error) || "Uygulama başlatılamadı.", "error");
      }
    } catch (err) {
      showToast(`Başlatma hatası: ${err.message}`, "error");
    } finally {
      setTimeout(() => {
        launchingApps.delete(appId);
        const app = (state.ecosystem?.apps || []).find((a) => a.id === appId);
        const canLaunch = Boolean(app && app.exe_exists && !state.activeAppJobs[appId]);
        document.querySelectorAll(`button[data-action="launch"][data-app-id="${CSS.escape(appId)}"]`).forEach((b) => {
          b.disabled = !canLaunch;
        });
      }, 2000);
    }
  }

  async function handleInstallApp(appId) {
    const app = (state.ecosystem?.apps || []).find((a) => a.id === appId);
    if (!app) return;
    const defaultSilent = state.settings ? state.settings.silent_install_default !== false : true;
    const confirm = await openConfirmModal({
      title: `${app.name} Kurulumu`,
      message: `${app.name} v${app.catalog_version} paketi "${app.setup_source.label}" kaynağından indirip SHA256 doğrulaması sonrası kurulacak. Windows Yönetici (UAC) onayı gerekebilir.`,
      okText: app.installed ? "Güncelle / Kur" : "Kurulumu Başlat",
      optionLabel: "Sessiz kurulum (/VERYSILENT /SUPPRESSMSGBOXES /NORESTART)",
      optionChecked: defaultSilent,
    });
    if (!confirm.confirmed) return;

    try {
      const res = await callApi("install_or_update_app", appId, confirm.optionValue);
      if (!res || !res.success) {
        showToast(res?.error || "Kurulum başlatılamadı.", "error", 4500);
        return;
      }
      state.activeAppJobs[appId] = {
        job_id: res.job_id,
        stage: "Kurulum hazırlanıyor...",
        progress_pct: 10,
        status: "running",
      };
      renderAppsTab();
      ensurePolling();
      showToast(`${app.name} kurulumu başlatıldı.`, "info");
    } catch (err) {
      showToast(`Kurulum hatası: ${err.message}`, "error");
    }
  }

  async function handleSelfUpdate() {
    const eco = state.ecosystem;
    if (!eco || !eco.hub_update_available) return;
    const confirm = await openConfirmModal({
      title: `Revs Hub v${eco.hub_latest_version} Güncellemesi`,
      message: `Revs Hub v${eco.hub_latest_version} indirilip SHA256 doğrulamasından sonra sessizce kurulacak ve Hub otomatik yeniden başlatılacaktır.`,
      okText: "Şimdi Güncelle",
    });
    if (!confirm.confirmed) return;

    try {
      const res = await callApi("update_self");
      if (!res || !res.success) {
        showToast(res?.error || "Revs Hub güncellemesi başlatılamadı.", "error", 5000);
        return;
      }
      state.selfUpdateJob = {
        job_id: res.job_id,
        stage: "İndiriliyor...",
        progress_pct: 8,
        status: "running",
      };
      renderHubUpdateBanner();
      ensurePolling();
      showToast("Revs Hub güncellemesi indiriliyor...", "info");
    } catch (err) {
      showToast(`Öz-güncelleme hatası: ${err.message}`, "error");
    }
  }

  async function handleUninstallApp(appId) {
    const app = (state.ecosystem?.apps || []).find((a) => a.id === appId);
    if (!app) return;
    const confirm = await openConfirmModal({
      title: `${app.name} Kaldır`,
      message: `${app.name} sistemden kaldırılacak. Kaldırıcı (unins000.exe) çalıştırılacak; kütüphane dosyalarınız varsayılan olarak korunur.`,
      okText: "Kaldırmayı Başlat",
      okDanger: true,
      optionLabel: "Sessiz kaldırma uygula (/VERYSILENT)",
      optionChecked: false,
    });
    if (!confirm.confirmed) return;

    try {
      const res = await callApi("uninstall_app", appId, confirm.optionValue);
      if (!res || !res.success) {
        showToast(res?.error || "Kaldırma başlatılamadı.", "error");
        return;
      }
      state.activeAppJobs[appId] = {
        job_id: res.job_id,
        stage: "Kaldırıcı başlatılıyor...",
        progress_pct: 25,
        status: "running",
      };
      renderAppsTab();
      ensurePolling();
      showToast(`${app.name} kaldırma işlemi başlatıldı.`, "warning");
    } catch (err) {
      showToast(`Kaldırma hatası: ${err.message}`, "error");
    }
  }

  async function handleUpdateSharedTool(toolName) {
    const confirm = await openConfirmModal({
      title: `${toolName} İndir / Güncelle`,
      message: `${toolName} en güncel sürümü indirilip C:\\Program Files\\Revs\\Shared\\bin klasörüne yerleştirilecek. Program Files yazma yetkisi için UAC onayı istenebilir.`,
      okText: "İndir & Güncelle",
    });
    if (!confirm.confirmed) return;

    try {
      const res = await callApi("update_shared_tool", toolName);
      if (!res || !res.success) {
        showToast(res?.error || "Güncelleme başlatılamadı.", "error");
        return;
      }
      state.activeToolJobs[toolName] = {
        job_id: res.job_id,
        stage: "İndirme başlatılıyor...",
        progress_pct: 5,
        status: "running",
      };
      renderHealthTab();
      ensurePolling();
      showToast(`${toolName} indiriliyor...`, "info");
    } catch (err) {
      showToast(`Motor güncelleme hatası: ${err.message}`, "error");
    }
  }

  async function handleSaveSettings() {
    const activeThemeBtn = document.querySelector(".theme-swatch.active");
    const activeBgBtn = document.querySelector("#bg-style-group .seg-btn.active");

    const payload = {
      theme: activeThemeBtn ? activeThemeBtn.dataset.themeVal : "purple",
      bg_style: activeBgBtn ? activeBgBtn.dataset.bgVal : "aurora",
      catalog_url: document.getElementById("input-catalog-url").value.trim(),
      silent_install_default: document.getElementById("chk-silent-install").checked,
    };

    try {
      const res = await callApi("save_settings", payload);
      if (res && res.success) {
        showToast("Ayarlar kaydedildi.", "success");
        await refreshAll(true, false);
      } else {
        showToast(res?.error || "Ayarlar kaydedilemedi.", "error");
      }
    } catch (err) {
      showToast(`Kayıt hatası: ${err.message}`, "error");
    }
  }

  // =========================================================================
  // 7. FRAMELESS KENAR BOYUTLANDIRMA & PENCERE BUTONLARI
  // =========================================================================
  function initWindowControls() {
    if (_windowControlsInit) return;
    _windowControlsInit = true;
    document.getElementById("win-btn-min").addEventListener("click", () => callApi("minimize_window").catch(() => {}));
    document.getElementById("win-btn-max").addEventListener("click", () => callApi("maximize_window").catch(() => {}));
    document.getElementById("win-btn-close").addEventListener("click", () => callApi("close_window").catch(() => {}));

    document.querySelectorAll(".win-resize-handle").forEach((handle) => {
      handle.addEventListener("mousedown", async (ev) => {
        if (ev.button !== 0 || !(window.pywebview && window.pywebview.api)) return;
        ev.preventDefault();
        const dir = handle.dataset.resize;
        const startX = ev.screenX;
        const startY = ev.screenY;
        const rect = await callApi("get_window_rect").catch(() => null);
        if (!rect) return;

        const onMove = (mEv) => {
          const dx = mEv.screenX - startX;
          const dy = mEv.screenY - startY;
          let { x, y, width, height } = rect;
          if (dir.includes("r")) width = Math.max(960, rect.width + dx);
          if (dir.includes("b")) height = Math.max(640, rect.height + dy);
          if (dir.includes("l")) {
            const nw = Math.max(960, rect.width - dx);
            x = rect.x + (rect.width - nw);
            width = nw;
          }
          if (dir.includes("t")) {
            const nh = Math.max(640, rect.height - dy);
            y = rect.y + (rect.height - nh);
            height = nh;
          }
          callApi("resize_and_move_main_window", x, y, width, height).catch(() => {});
        };
        const onUp = () => {
          window.removeEventListener("mousemove", onMove);
          window.removeEventListener("mouseup", onUp);
        };
        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
      });
    });
  }

  // =========================================================================
  // 8. OLAY DİNLEYİCİLERİ & BAŞLANGIÇ
  // =========================================================================
  function bindEvents() {
    if (_eventsBound) return;
    _eventsBound = true;

    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    document.getElementById("btn-sidebar-refresh").addEventListener("click", () => refreshAll(false, true));
    document.getElementById("btn-apps-refresh").addEventListener("click", () => refreshAll(false, true));
    document.getElementById("btn-scan-all").addEventListener("click", handleScanAll);
    document.getElementById("btn-health-scan-all").addEventListener("click", handleScanAll);
    document.getElementById("btn-update-self").addEventListener("click", handleSelfUpdate);
    document.getElementById("btn-open-shared-bin").addEventListener("click", async () => {
      const res = await callApi("open_app_folder", "", "shared_bin");
      if (!res.success) showToast(res.error || "Klasör açılamadı.", "warning");
    });

    document.querySelectorAll(".theme-swatch").forEach((btn) => {
      btn.addEventListener("click", async () => {
        applyTheme(btn.dataset.themeVal, null);
        await callApi("save_settings", { theme: btn.dataset.themeVal }).catch(() => {});
        showToast(`Tema: ${btn.textContent.trim()}`, "info", 1600);
      });
    });
    document.querySelectorAll("#bg-style-group .seg-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        applyTheme(null, btn.dataset.bgVal);
        await callApi("save_settings", { bg_style: btn.dataset.bgVal }).catch(() => {});
      });
    });

    document.getElementById("btn-save-settings").addEventListener("click", handleSaveSettings);
    document.getElementById("btn-refresh-catalog").addEventListener("click", async () => {
      await handleSaveSettings();
      const res = await callApi("refresh_catalog");
      await refreshAll(true, false);
      if (res && res.success) {
        showToast(`Katalog yenilendi (${res.apps_count} uygulama).`, "success");
      } else {
        showToast(res?.remote_error || "Uzak katalog okunamadı, yerleşik katalog aktif.", "warning", 4500);
      }
    });
    document.getElementById("btn-reset-catalog-url").addEventListener("click", async () => {
      const defUrl = (state.settings && state.settings.default_catalog_url) || "";
      if (defUrl) {
        document.getElementById("input-catalog-url").value = defUrl;
        await handleSaveSettings();
      }
    });
    document.getElementById("btn-open-hub-data").addEventListener("click", async () => {
      const res = await callApi("open_app_folder", "", "hub_data");
      if (!res.success) showToast(res.error || "Klasör açılamadı.", "warning");
    });
    document.getElementById("btn-run-self-hc").addEventListener("click", async () => {
      const res = await callApi("run_self_health_check");
      const pre = document.getElementById("self-hc-json");
      if (res && res.payload) {
        pre.style.display = "block";
        pre.textContent = JSON.stringify(res.payload, null, 2);
        showToast(`Revs Hub: ${String(res.payload.status).toUpperCase()} (${res.elapsed_ms} ms)`, res.payload.status === "healthy" ? "success" : "warning");
      }
    });

    document.addEventListener("click", async (ev) => {
      const target = ev.target.closest("[data-action]");
      if (!target) {
        if (!ev.target.closest(".folder-dropdown")) {
          closeAllFolderMenus();
        }
        return;
      }

      const action = target.dataset.action;
      const appId = target.dataset.appId;

      if (action === "folder-menu") {
        const menu = document.getElementById(`folder-menu-${appId}`);
        const isCurrentlyOpen = state.openFolderMenuAppId === appId;
        closeAllFolderMenus();
        if (!isCurrentlyOpen && menu) {
          menu.hidden = false;
          state.openFolderMenuAppId = appId;
        }
        return;
      }

      if (action === "open-folder") {
        closeAllFolderMenus();
        const kind = target.dataset.kind;
        const res = await callApi("open_app_folder", appId, kind);
        if (!res.success) showToast(res.error || "Klasör açılamadı.", "warning");
        return;
      }

      if (action === "launch") return handleLaunchApp(appId);
      if (action === "install") return handleInstallApp(appId);
      if (action === "uninstall") return handleUninstallApp(appId);
      if (action === "health") return handleAppHealthCheck(appId);
      if (action === "update-tool") return handleUpdateSharedTool(target.dataset.tool);
    });
  }

  async function boot() {
    if (_booted) return;
    _booted = true;

    const bootData = window.__REVS_BOOT__;
    if (bootData && bootData.ecosystem) {
      applyBootOrState(bootData.ecosystem, bootData.settings, bootData.hubInfo);
    } else {
      try {
        const cachedTheme = localStorage.getItem("revs_hub_theme");
        const cachedBg = localStorage.getItem("revs_hub_bg_style");
        if (cachedTheme || cachedBg) applyTheme(cachedTheme, cachedBg);
      } catch (_) {}
    }

    initWindowControls();
    bindEvents();

    // Tam veriyi (uzak katalog + kütüphane boyutları + CLI sürümleri) arka planda sessizce güncelle
    refreshAll(true, false);
  }

  function scheduleBoot() {
    if (_booted) return;
    if (window.__REVS_BOOT__ && window.__REVS_BOOT__.ecosystem) {
      boot();
      return;
    }
    if (window.pywebview) {
      boot();
    } else {
      window.addEventListener("pywebviewready", boot, { once: true });
      setTimeout(() => {
        if (!_booted) boot();
      }, 120);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", scheduleBoot, { once: true });
  } else {
    scheduleBoot();
  }
})();
