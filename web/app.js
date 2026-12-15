/* ==========================================================================
   REVS HUB v1.0 — EVRENSEL ÇİFT DİLLİ FRONTEND CONTROLLER (TR / EN)
   3 Temiz Sekme (Uygulamalar R-E-V, Sağlık & Motorlar, Ayarlar)
   PyWebView API + /api HTTP fallback, Hub Öz-Güncelleme, Özel Modal & Toast
   ========================================================================== */

(function () {
  "use strict";

  const i18n = window.RevsI18n;
  const t = (key, vars) => (i18n ? i18n.t(key, vars) : key);
  const getLang = () => (i18n ? i18n.getLang() : "tr");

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
      let msg = `API (${resp.status})`;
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
    title = "",
    message = "",
    okText = "",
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

      titleEl.textContent = title || t("common.confirm");
      msgEl.textContent = message;
      btnOk.textContent = okText || t("common.ok");
      btnCancel.textContent = t("common.cancel");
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
  // 3. YARDIMCILAR (HTML ESCAPE, FORMAT, TEMA, DİL, SEKME GEÇİŞİ)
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

  function formatBytes(num) {
    if (num == null || num < 0) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let val = Number(num);
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    return idx === 0 ? `${Math.round(val)} B` : `${val.toFixed(1)} ${units[idx]}`;
  }

  function localizedSourceLabel(src) {
    if (!src) return t("source.none");
    if (src.source_type === "cached") return t("source.cached");
    if (src.source_type === "remote") return t("source.remote");
    return t("source.none");
  }

  function localizedSourceSize(src) {
    if (!src || !src.available) return "";
    if (src.size_bytes && src.size_bytes > 0) return formatBytes(src.size_bytes);
    if (src.source_type === "remote") return t("source.toDownload");
    return "";
  }

  function localizedLibrarySize(app) {
    if (!app.library_exists) return t("common.none");
    if (app.library_size_bytes > 0) return formatBytes(app.library_size_bytes);
    if (state.ecosystem && state.ecosystem.fast) return t("common.calculating");
    return "0 B";
  }

  function localizedToolVersion(tool) {
    if (!tool || !tool.installed) return t("common.missing");
    const v = String(tool.version || "").trim();
    if (!v || v === "Kurulu" || v === "Eksik") return t("card.status.installed");
    return v;
  }

  function localizedIssue(issue) {
    const s = String(issue || "");
    if (getLang() === "en" && s === "Uygulama henüz kurulu değil.") {
      return t("health.issue.notInstalled");
    }
    return s;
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

  function applyLanguage(langPref, effectiveLang) {
    const eff = effectiveLang || (langPref === "en" || langPref === "tr" ? langPref : getLang());
    if (i18n) {
      i18n.setLang(eff);
    }
    if (langPref) {
      document.querySelectorAll("#lang-selector-group .lang-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.langVal === langPref);
      });
    }
    const statusEl = document.getElementById("lang-active-status");
    if (statusEl) {
      statusEl.textContent = t("settings.langActive", { lang: eff === "en" ? "English" : "Türkçe" });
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
    const tEl = document.getElementById("sidebar-status-title");
    const sEl = document.getElementById("sidebar-status-sub");
    const dEl = document.getElementById("sidebar-status-dot");
    if (tEl) tEl.textContent = title;
    if (sEl) sEl.textContent = sub;
    if (dEl) dEl.classList.toggle("busy", busy);
  }

  // =========================================================================
  // 4. VERİ YÜKLEME & RENDER
  // =========================================================================
  function renderAllSections() {
    renderTitlebarAndSidebar();
    renderHubUpdateBanner();
    renderAppsTab();
    renderHealthTab();
    renderSettingsTab();
  }

  function applyBootOrState(eco, settings, hubInfo) {
    if (eco) state.ecosystem = eco;
    if (settings) state.settings = settings;
    if (hubInfo) state.hubInfo = hubInfo;

    if (state.settings) {
      applyTheme(state.settings.theme, state.settings.bg_style);
      applyLanguage(state.settings.language || "auto", state.settings.effective_language);
    }
    renderAllSections();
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
        showToast(t("toast.refreshed"), "success", 2200);
      }
    } catch (err) {
      showToast(t("toast.loadError", { error: err.message }), "error");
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

    titleEl.textContent = t("hubUpdate.title", { version: eco.hub_latest_version });
    const noteText =
      getLang() === "en"
        ? eco.hub_update_notes_en || eco.hub_update_notes || ""
        : eco.hub_update_notes || eco.hub_update_notes_en || "";
    notesEl.textContent = noteText ? `• ${noteText}` : "";

    if (state.selfUpdateJob && state.selfUpdateJob.status === "running") {
      progEl.hidden = false;
      progEl.textContent = `${t("hubUpdate.downloading")} (${state.selfUpdateJob.progress_pct || 0}%)`;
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
          t("sidebar.installedCount", { installed: sum.installed_count, total: sum.total_apps }),
          t("sidebar.lastRefresh", { time: formatTimestamp(eco.timestamp).slice(11) }),
          false
        );
      }
    }
  }

  // -------------------------------------------------------------------------
  // SEKME 1 RENDER: UYGULAMALAR (R · E · V)
  // -------------------------------------------------------------------------
  function getHealthPillHtml(hc) {
    if (!hc) return `<span class="pill pill-muted">${esc(t("card.health.unchecked"))}</span>`;
    const st = hc.status;
    if (st === "healthy") return `<span class="pill pill-success">${esc(t("card.health.healthy", { ms: hc.elapsed_ms }))}</span>`;
    if (st === "degraded") return `<span class="pill pill-warning">${esc(t("card.health.degraded", { ms: hc.elapsed_ms }))}</span>`;
    return `<span class="pill pill-danger">${esc(t("card.health.broken"))}</span>`;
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
    if (iconKey === "vault") {
      return `<svg class="vault-s-icon" width="26" height="26" viewBox="0 0 28 28" fill="none" aria-hidden="true"><path d="M14 3.5L22.5 7V14.2C22.5 19.3 18.8 22.8 14 24.5C9.2 22.8 5.5 19.3 5.5 14.2V7L14 3.5Z" stroke="#F59E0B" stroke-width="2" stroke-linejoin="round" fill="rgba(245, 158, 11, 0.12)"/><path d="M17.4 10.2H12.2C10.9 10.2 10.2 11 10.2 12C10.2 13 11 13.7 12.4 14L15.6 14.7C17 15 17.8 15.7 17.8 16.8C17.8 17.9 16.9 18.7 15.6 18.7H10.6" stroke="#FCD34D" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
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
      grid.innerHTML = `<div class="empty-state">${esc(t("apps.empty"))}</div>`;
      return;
    }

    const isEn = getLang() === "en";

    grid.innerHTML = eco.apps
      .map((app) => {
        const iconHtml = renderAppIconHtml(app.icon);
        const specialBadge =
          app.icon === "clipper"
            ? `<span class="pill pill-clipper" title="Revs Clipper Studio (V)">V · 0 FPS</span>`
            : app.icon === "vault"
            ? `<span class="pill pill-vault" title="Revs Vault Studio (S)">S · AES-256</span>`
            : "";
        const avatarExtraClass =
          app.icon === "clipper"
            ? "app-avatar-clipper"
            : app.icon === "vault"
            ? "app-avatar-vault"
            : "";
        const verText = app.installed
          ? app.update_available
            ? `v${esc(app.installed_version || "?")} → v${esc(app.catalog_version)}`
            : `v${esc(app.installed_version || app.catalog_version)}`
          : `v${esc(app.catalog_version)}`;

        const installPill = app.installed
          ? app.update_available
            ? `<span class="pill pill-warning">${esc(t("card.status.updateAvailable"))}</span>`
            : `<span class="pill pill-success">${esc(t("card.status.installed"))}</span>`
          : `<span class="pill pill-muted">${esc(t("card.status.notInstalled"))}</span>`;

        const activeJob = state.activeAppJobs[app.id];
        const progressHtml = activeJob
          ? `
            <div class="progress-box">
              <div class="progress-head">
                <span>${esc(t("common.processing"))}</span>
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
            ? t("card.btn.update")
            : t("card.btn.reinstall")
          : t("card.btn.install");
        const installBtnClass = !app.installed || app.update_available ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
        const busyDisabled = activeJob ? "disabled" : "";
        const shaPill = app.setup_source && app.setup_source.sha256 ? t("card.sha.verified") : t("card.sha.official");
        const tagline = isEn ? (app.tagline_en || app.tagline) : (app.tagline || app.tagline_en);
        const srcLabel = localizedSourceLabel(app.setup_source);
        const srcSize = localizedSourceSize(app.setup_source);
        const libSize = localizedLibrarySize(app);

        return `
          <article class="app-card" data-app-id="${esc(app.id)}">
            <div class="app-card-top">
              <div class="app-identity">
                <div class="app-avatar ${avatarExtraClass}" style="border-color:${esc(app.accent)}55; background:${esc(app.accent)}22;">${iconHtml}</div>
                <div class="app-title-block">
                  <div class="app-title-row">
                    <h3>${esc(app.name)}</h3>
                    <span class="pill pill-accent">${verText}</span>
                    ${specialBadge}
                  </div>
                  <p class="app-tagline">${esc(tagline)}</p>
                </div>
              </div>
            </div>

            <div class="app-badges-row">
              ${installPill}
              ${getHealthPillHtml(app.last_health_check)}
              <span class="pill pill-muted">${esc(shaPill)}</span>
            </div>

            <div class="app-meta-grid">
              <div class="meta-cell">
                <span>${esc(t("card.meta.source"))}</span>
                <strong title="${esc(app.setup_source.path_or_url)}">${esc(srcLabel)}${srcSize ? ` (${esc(srcSize)})` : ""}</strong>
              </div>
              <div class="meta-cell">
                <span>${esc(t("card.meta.library"))}</span>
                <strong title="${esc(app.library_dir)}">${esc(libSize)}</strong>
              </div>
              <div class="meta-cell">
                <span>${esc(t("card.meta.sharedEngine"))}</span>
                <strong>${esc(app.requires_shared_bin ? t("card.meta.sharedRequired") : t("card.meta.standalone"))}</strong>
              </div>
            </div>

            ${progressHtml}

            <div class="app-actions-row">
              <button class="btn btn-success btn-sm" type="button" data-action="launch" data-app-id="${esc(app.id)}" ${!app.exe_exists || activeJob || launchingApps.has(app.id) ? "disabled" : ""}>
                ${esc(t("card.btn.launch"))}
              </button>
              <button class="${installBtnClass}" type="button" data-action="install" data-app-id="${esc(app.id)}" ${!app.setup_source.available || activeJob ? "disabled" : ""}>
                ${esc(installBtnLabel)}
              </button>
              <button class="btn btn-danger btn-sm" type="button" data-action="uninstall" data-app-id="${esc(app.id)}" ${!app.uninstaller_exists || activeJob ? "disabled" : ""}>
                ${esc(t("card.btn.uninstall"))}
              </button>
              <button class="btn btn-secondary btn-sm" type="button" data-action="health" data-app-id="${esc(app.id)}" ${busyDisabled}>
                ${esc(t("card.btn.scan"))}
              </button>
              <div class="folder-dropdown">
                <button class="btn btn-ghost btn-sm" type="button" data-action="folder-menu" data-app-id="${esc(app.id)}">
                  ${esc(t("card.btn.folder"))}
                </button>
                <div class="folder-menu" id="folder-menu-${esc(app.id)}" ${state.openFolderMenuAppId === app.id ? "" : "hidden"}>
                  <button class="folder-menu-item" type="button" data-action="open-folder" data-app-id="${esc(app.id)}" data-kind="install" ${app.exe_exists || app.installed ? "" : "disabled"}>${esc(t("card.folder.install"))}</button>
                  <button class="folder-menu-item" type="button" data-action="open-folder" data-app-id="${esc(app.id)}" data-kind="data" ${app.data_dir_exists ? "" : "disabled"}>${esc(t("card.folder.data"))}</button>
                  <button class="folder-menu-item" type="button" data-action="open-folder" data-app-id="${esc(app.id)}" data-kind="library" ${app.library_exists ? "" : "disabled"}>${esc(t("card.folder.library"))}</button>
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
      const tool = tools[key] || { name: key, installed: false, version: "", path: "", size_human: "—", updatable: false };
      const toolJob = state.activeToolJobs[key];
      const badge = tool.installed
        ? `<span class="pill pill-success">${esc(t("card.status.installed"))}</span>`
        : `<span class="pill pill-warning">${esc(t("common.missing"))}</span>`;

      const progHtml = toolJob
        ? `
          <div class="progress-box">
            <div class="progress-head">
              <span>${esc(t("hubUpdate.downloading"))}</span>
              <span>${toolJob.progress_pct || 0}%</span>
            </div>
            <div class="progress-track"><div class="progress-fill" style="width:${Math.max(6, toolJob.progress_pct || 0)}%"></div></div>
          </div>
        `
        : "";

      const actionHtml = tool.updatable
        ? `<button class="btn btn-primary btn-sm" type="button" data-action="update-tool" data-tool="${esc(key)}" ${toolJob ? "disabled" : ""}>${esc(tool.installed ? t("health.btn.update") : t("health.btn.downloadInstall"))}</button>`
        : `<span class="field-hint">${esc(t("health.ffprobeHint"))}</span>`;

      const verLabel = localizedToolVersion(tool);
      const sizeLabel = tool.installed && tool.size_bytes > 0 ? formatBytes(tool.size_bytes) : "—";

      engineCards.push(`
        <div class="engine-card">
          <div class="engine-top">
            <span class="engine-name">${esc(key)}</span>
            ${badge}
          </div>
          <div class="engine-meta">${esc(t("health.versionSize", { version: verLabel, size: sizeLabel }))}</div>
          <div class="engine-meta">${esc(tool.path)}</div>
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
          ${wv2.installed ? `<span class="pill pill-success">${esc(t("card.status.installed"))}</span>` : `<span class="pill pill-danger">${esc(t("common.missing"))}</span>`}
        </div>
        <div class="engine-meta">${esc(t("health.versionOnly", { version: wv2.version || t("common.notFound") }))}</div>
        <div class="engine-meta">${esc(t("health.wv2Desc"))}</div>
      </div>
    `);

    const pd = shared.programdata || {};
    engineCards.push(`
      <div class="engine-card">
        <div class="engine-top">
          <span class="engine-name">${esc(t("health.pdTitle"))}</span>
          ${pd.writable ? `<span class="pill pill-success">${esc(t("health.pdWritable"))}</span>` : `<span class="pill pill-danger">${esc(t("health.pdNotWritable"))}</span>`}
        </div>
        <div class="engine-meta">${esc(pd.path || "C:\\ProgramData\\Revs")}</div>
        <div class="engine-meta">${esc(pd.writable ? t("health.pdOkDesc") : t("health.pdErrDesc"))}</div>
      </div>
    `);

    document.getElementById("shared-engines-grid").innerHTML = engineCards.join("");

    const reportsEl = document.getElementById("health-reports-list");
    reportsEl.innerHTML = (eco.apps || [])
      .map((app) => {
        const hc = app.last_health_check;
        const issuesHtml =
          hc && Array.isArray(hc.issues) && hc.issues.length > 0
            ? `<ul class="issues-list">${hc.issues.map((x) => `<li>${esc(localizedIssue(x))}</li>`).join("")}</ul>`
            : hc
            ? `<span class="pill pill-success">${esc(t("health.noIssues"))}</span>`
            : `<p class="field-hint">${esc(t("health.noScan"))}</p>`;

        const jsonHtml =
          hc && hc.payload
            ? `<pre class="json-preview">${esc(JSON.stringify(hc.payload, null, 2))}</pre>`
            : "";

        const metaText = hc
          ? t("health.scanMeta", {
              mode: hc.mode === "installed" ? t("health.modeInstalled") : t("health.modeNotInstalled"),
              ms: hc.elapsed_ms,
              time: formatTimestamp(hc.checked_at),
            })
          : t("health.scanPending");

        return `
          <div class="health-report-card">
            <div class="card-top-row">
              <div>
                <h3>${esc(app.name)}</h3>
                <p class="field-hint">${esc(metaText)}</p>
              </div>
              <div class="header-actions">
                ${getHealthPillHtml(hc)}
                <button class="btn btn-secondary btn-sm" type="button" data-action="health" data-app-id="${esc(app.id)}">${esc(t("health.btn.scan"))}</button>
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

    const langPref = cfg.language || "auto";
    document.querySelectorAll("#lang-selector-group .lang-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.langVal === langPref);
    });
    const statusEl = document.getElementById("lang-active-status");
    if (statusEl) {
      statusEl.textContent = t("settings.langActive", { lang: getLang() === "en" ? "English" : "Türkçe" });
    }

    const urlStatus = document.getElementById("catalog-url-status");
    if (cfg.remote_catalog_error) {
      urlStatus.textContent = t("settings.catalogOffline", { error: cfg.remote_catalog_error });
      urlStatus.style.color = "#FCD34D";
    } else {
      urlStatus.textContent = t("settings.catalogOnline");
      urlStatus.style.color = "#6EE7B7";
    }

    if (info) {
      document.getElementById("hub-info-grid").innerHTML = `
        <div class="info-kv"><span>${esc(t("settings.info.version"))}</span><strong>v${esc(info.version)}</strong></div>
        <div class="info-kv"><span>${esc(t("settings.info.wv2"))}</span><strong>${info.webview2 && info.webview2.installed ? esc(info.webview2.version) : esc(t("common.missing"))}</strong></div>
        <div class="info-kv"><span>${esc(t("settings.info.dataDir"))}</span><strong>${esc(info.config_dir)}</strong></div>
        <div class="info-kv"><span>${esc(t("settings.info.manifestDir"))}</span><strong>${esc(info.manifest_dir)}</strong></div>
        <div class="info-kv"><span>${esc(t("settings.info.sharedDir"))}</span><strong>${esc(info.shared_bin_dir)}</strong></div>
        <div class="info-kv"><span>${esc(t("settings.info.cacheDir"))}</span><strong>${esc(info.package_cache_dir)}</strong></div>
      `;
    }
  }

  // =========================================================================
  // 5. CANLI İŞ TAKİBİ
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
          setSidebarStatus(job.title, t("hubUpdate.downloading"), true);
          if (job.status !== "running") {
            state.selfUpdateJob = null;
            if (job.status === "passed") {
              showToast(t("hubUpdate.done"), "success", 5000);
            } else {
              showToast(t("hubUpdate.failed", { error: job.error || "Error" }), "error", 5500);
            }
          }
          renderHubUpdateBanner();
        }
      } catch (_) {}
    }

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
          setSidebarStatus(job.title, t("common.processing"), true);
          if (job.status !== "running") {
            delete state.activeAppJobs[appId];
            if (job.status === "passed") {
              showToast(t("toast.jobDone", { title: job.title }), "success");
            } else {
              showToast(t("toast.jobFailed", { title: job.title, error: job.error || "Error" }), "error", 5000);
            }
            needsRefresh = true;
          }
          renderAppsTab();
        }
      } catch (_) {}
    }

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
          setSidebarStatus(t("sidebar.updatingTool", { tool: toolName }), t("hubUpdate.downloading"), true);
          if (job.status !== "running") {
            delete state.activeToolJobs[toolName];
            if (job.status === "passed") {
              showToast(t("toast.toolDone", { tool: toolName }), "success");
            } else {
              showToast(t("toast.toolUpdateFailed", { tool: toolName, error: job.error || "Error" }), "error", 5500);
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
    setSidebarStatus(t("sidebar.scanning"), t("sidebar.scanningSub"), true);
    const btn1 = document.getElementById("btn-scan-all");
    const btn2 = document.getElementById("btn-health-scan-all");
    if (btn1) btn1.disabled = true;
    if (btn2) btn2.disabled = true;
    try {
      const res = await callApi("run_all_health_checks");
      if (res && res.ecosystem) {
        state.ecosystem = res.ecosystem;
        renderAllSections();
      } else {
        await refreshAll(true, false);
      }
      showToast(t("toast.scanAllDone"), "success");
    } catch (err) {
      showToast(t("toast.scanError", { error: err.message }), "error");
    } finally {
      if (btn1) btn1.disabled = false;
      if (btn2) btn2.disabled = false;
      renderTitlebarAndSidebar();
    }
  }

  async function handleAppHealthCheck(appId) {
    setSidebarStatus(t("sidebar.healthCheck"), appId, true);
    try {
      const res = await callApi("run_app_health_check", appId);
      await refreshAll(true, false);
      if (res && res.result) {
        const st = res.result.status;
        showToast(
          t("toast.healthResult", { app: appId, status: st.toUpperCase(), ms: res.result.elapsed_ms }),
          st === "healthy" ? "success" : st === "degraded" ? "warning" : "error"
        );
      }
    } catch (err) {
      showToast(t("toast.healthError", { error: err.message }), "error");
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
          showToast(t("toast.launched"), "success");
        }
      } else {
        showToast((res && res.error) || t("toast.launchFailed"), "error");
      }
    } catch (err) {
      showToast(t("toast.launchError", { error: err.message }), "error");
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
      title: t("modal.install.title", { name: app.name }),
      message: t("modal.install.body", {
        name: app.name,
        version: app.catalog_version,
        source: localizedSourceLabel(app.setup_source),
      }),
      okText: app.installed ? t("modal.install.okUpdate") : t("modal.install.okInstall"),
      optionLabel: t("modal.install.optSilent"),
      optionChecked: defaultSilent,
    });
    if (!confirm.confirmed) return;

    try {
      const res = await callApi("install_or_update_app", appId, confirm.optionValue);
      if (!res || !res.success) {
        showToast(res?.error || t("toast.installFailed"), "error", 4500);
        return;
      }
      state.activeAppJobs[appId] = {
        job_id: res.job_id,
        stage: t("common.processing"),
        progress_pct: 10,
        status: "running",
      };
      renderAppsTab();
      ensurePolling();
      showToast(t("toast.installStarted", { name: app.name }), "info");
    } catch (err) {
      showToast(t("toast.installError", { error: err.message }), "error");
    }
  }

  async function handleSelfUpdate() {
    const eco = state.ecosystem;
    if (!eco || !eco.hub_update_available) return;
    const confirm = await openConfirmModal({
      title: t("hubUpdate.modalTitle", { version: eco.hub_latest_version }),
      message: t("hubUpdate.modalBody", { version: eco.hub_latest_version }),
      okText: t("hubUpdate.modalOk"),
    });
    if (!confirm.confirmed) return;

    try {
      const res = await callApi("update_self");
      if (!res || !res.success) {
        showToast(res?.error || t("hubUpdate.startFailed"), "error", 5000);
        return;
      }
      state.selfUpdateJob = {
        job_id: res.job_id,
        stage: t("hubUpdate.downloading"),
        progress_pct: 8,
        status: "running",
      };
      renderHubUpdateBanner();
      ensurePolling();
      showToast(t("hubUpdate.started"), "info");
    } catch (err) {
      showToast(t("hubUpdate.failed", { error: err.message }), "error");
    }
  }

  async function handleUninstallApp(appId) {
    const app = (state.ecosystem?.apps || []).find((a) => a.id === appId);
    if (!app) return;
    const confirm = await openConfirmModal({
      title: t("modal.uninstall.title", { name: app.name }),
      message: t("modal.uninstall.body", { name: app.name }),
      okText: t("modal.uninstall.ok"),
      okDanger: true,
      optionLabel: t("modal.uninstall.optSilent"),
      optionChecked: false,
    });
    if (!confirm.confirmed) return;

    try {
      const res = await callApi("uninstall_app", appId, confirm.optionValue);
      if (!res || !res.success) {
        showToast(res?.error || t("toast.uninstallFailed"), "error");
        return;
      }
      state.activeAppJobs[appId] = {
        job_id: res.job_id,
        stage: t("common.processing"),
        progress_pct: 25,
        status: "running",
      };
      renderAppsTab();
      ensurePolling();
      showToast(t("toast.uninstallStarted", { name: app.name }), "warning");
    } catch (err) {
      showToast(t("toast.uninstallError", { error: err.message }), "error");
    }
  }

  async function handleUpdateSharedTool(toolName) {
    const confirm = await openConfirmModal({
      title: t("modal.tool.title", { tool: toolName }),
      message: t("modal.tool.body", { tool: toolName }),
      okText: t("modal.tool.ok"),
    });
    if (!confirm.confirmed) return;

    try {
      const res = await callApi("update_shared_tool", toolName);
      if (!res || !res.success) {
        showToast(res?.error || t("toast.toolFailed"), "error");
        return;
      }
      state.activeToolJobs[toolName] = {
        job_id: res.job_id,
        stage: t("hubUpdate.downloading"),
        progress_pct: 5,
        status: "running",
      };
      renderHealthTab();
      ensurePolling();
      showToast(t("toast.toolDownloading", { tool: toolName }), "info");
    } catch (err) {
      showToast(t("toast.toolError", { error: err.message }), "error");
    }
  }

  async function handleLanguageSelect(langPref) {
    try {
      const res = await callApi("save_settings", { language: langPref });
      if (res && res.success && res.settings) {
        state.settings = res.settings;
        applyLanguage(res.settings.language, res.settings.effective_language);
        renderAllSections();
        showToast(
          t("toast.langChanged", { lang: res.settings.effective_language === "en" ? "English" : "Türkçe" }),
          "info",
          1800
        );
      }
    } catch (err) {
      showToast(t("toast.saveError", { error: err.message }), "error");
    }
  }

  async function handleSaveSettings() {
    const activeThemeBtn = document.querySelector(".theme-swatch.active");
    const activeBgBtn = document.querySelector("#bg-style-group .seg-btn.active");
    const activeLangBtn = document.querySelector("#lang-selector-group .lang-btn.active");

    const payload = {
      theme: activeThemeBtn ? activeThemeBtn.dataset.themeVal : "purple",
      bg_style: activeBgBtn ? activeBgBtn.dataset.bgVal : "aurora",
      language: activeLangBtn ? activeLangBtn.dataset.langVal : "auto",
      catalog_url: document.getElementById("input-catalog-url").value.trim(),
      silent_install_default: document.getElementById("chk-silent-install").checked,
    };

    try {
      const res = await callApi("save_settings", payload);
      if (res && res.success) {
        if (res.settings) {
          state.settings = res.settings;
          applyLanguage(res.settings.language, res.settings.effective_language);
        }
        showToast(t("toast.settingsSaved"), "success");
        await refreshAll(true, false);
      } else {
        showToast(res?.error || t("toast.settingsFailed"), "error");
      }
    } catch (err) {
      showToast(t("toast.saveError", { error: err.message }), "error");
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
      if (!res.success) showToast(res.error || t("toast.folderError"), "warning");
    });

    document.querySelectorAll("#lang-selector-group .lang-btn").forEach((btn) => {
      btn.addEventListener("click", () => handleLanguageSelect(btn.dataset.langVal));
    });

    document.querySelectorAll(".theme-swatch").forEach((btn) => {
      btn.addEventListener("click", async () => {
        applyTheme(btn.dataset.themeVal, null);
        await callApi("save_settings", { theme: btn.dataset.themeVal }).catch(() => {});
        showToast(t("toast.themeChanged", { theme: btn.textContent.trim() }), "info", 1600);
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
        showToast(t("toast.catalogRefreshed", { count: res.apps_count }), "success");
      } else {
        showToast(t("toast.catalogFallback"), "warning", 4500);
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
      if (!res.success) showToast(res.error || t("toast.folderError"), "warning");
    });
    document.getElementById("btn-run-self-hc").addEventListener("click", async () => {
      const res = await callApi("run_self_health_check");
      const pre = document.getElementById("self-hc-json");
      if (res && res.payload) {
        pre.style.display = "block";
        pre.textContent = JSON.stringify(res.payload, null, 2);
        showToast(
          t("toast.selfHc", { status: String(res.payload.status).toUpperCase(), ms: res.elapsed_ms }),
          res.payload.status === "healthy" ? "success" : "warning"
        );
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
        if (!res.success) showToast(res.error || t("toast.folderError"), "warning");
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
      applyLanguage(bootData.language || "auto", bootData.effective_language);
      applyBootOrState(bootData.ecosystem, bootData.settings, bootData.hubInfo);
    } else {
      if (i18n) i18n.applyTranslations(document);
      try {
        const cachedTheme = localStorage.getItem("revs_hub_theme");
        const cachedBg = localStorage.getItem("revs_hub_bg_style");
        if (cachedTheme || cachedBg) applyTheme(cachedTheme, cachedBg);
      } catch (_) {}
    }

    initWindowControls();
    bindEvents();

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
