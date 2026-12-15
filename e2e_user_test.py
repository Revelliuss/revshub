# -*- coding: utf-8 -*-
"""
Revs Hub v1.0 — Evrensel 3-Sekmeli Playwright Uçtan Uca (E2E) Test Paketi
Çalıştırmak için: py -3 e2e_user_test.py

Doğrulananlar:
- Statik HTML yinelenen DOM ID taraması (0 yinelenen ID)
- Tarayıcı alert()/confirm()/prompt() yasak denetimi
- Test & Derleme sekmesinin / geliştirici öğelerinin tamamen kaldırılmış olması (yalnızca 3 sekme)
- İlk karede OLED tema ve 3 uygulama kartı (Media, Novel, Clipper V) anında render (sıfır mor parlama)
- Uzak catalog.json v2 ile Hub öz-güncelleme şeridi ("Revs Hub v1.1.0 Hazır — Güncelle") + özel onay modalı
- Çift pywebviewready sonrası Başlat'a 1 tıkta yalnızca 1 kez launch_app çağrılması
- 1280x800 ve 2560x1440 çözünürlüklerde 0px taşma ve sıfır konsol/JS hatası
"""

import os
import re
import sys
import json
import time
import shutil
import tempfile
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from collections import defaultdict
from html.parser import HTMLParser
from unittest import mock as _mock
from playwright.sync_api import sync_playwright

WORKSPACE_DIR = os.path.dirname(os.path.abspath(__file__))
if WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, WORKSPACE_DIR)

import main as hub


class _DuplicateIdScanner(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = defaultdict(list)

    def handle_starttag(self, tag, attrs):
        for k, v in attrs:
            if k == "id" and v:
                self.ids[v].append((tag, self.getpos()[0]))


def _run_e2e():
    passed = 0
    failed = 0

    def record(name, ok, detail=""):
        nonlocal passed, failed
        if ok:
            passed += 1
            print(f"[PASS] {name}" + (f" — {detail}" if detail else ""))
        else:
            failed += 1
            print(f"[FAIL] {name}" + (f" — {detail}" if detail else ""))

    # 1. Statik HTML Duplicate ID & geliştirici kalıntısı kontrolü
    html_path = os.path.join(WORKSPACE_DIR, "web", "index.html")
    with open(html_path, "r", encoding="utf-8") as f:
        html_src = f.read()
    scanner = _DuplicateIdScanner()
    scanner.feed(html_src)
    dups = {k: v for k, v in scanner.ids.items() if len(v) > 1}
    record("Statik HTML yinelenen DOM ID kontrolü", len(dups) == 0, f"Toplam ID: {len(scanner.ids)}, Yinelenen: {dups}")

    no_dev_tab_in_html = (
        "tab-tests" not in html_src
        and "tab-dev" not in html_src
        and "Test &amp; Derleme" not in html_src
        and "dev-terminal" not in html_src
    )
    record("HTML içinde Test & Derleme sekmesi yok (evrensel 3 sekme)", no_dev_tab_in_html)

    # 2. Tarayıcı alert/confirm/prompt yasak kontrolü
    js_path = os.path.join(WORKSPACE_DIR, "web", "app.js")
    with open(js_path, "r", encoding="utf-8") as f:
        js_src = f.read()
    native_dialog_hits = re.findall(r"(?<![.\w])(alert|confirm|prompt)\s*\(", js_src)
    record("Tarayıcı alert/confirm/prompt kullanılmıyor", len(native_dialog_hits) == 0, f"Bulunan: {native_dialog_hits}")

    # 3. İzole geçici ekosistem + sahte uzak catalog.json v2 sunucusu
    tmp_root = tempfile.mkdtemp(prefix="revshub_e2e_")
    orig_paths = (
        hub.CONFIG_DIR,
        hub.SETTINGS_FILE,
        hub.HEALTH_CACHE_FILE,
        hub.MANIFEST_DIR,
        hub.ECOSYSTEM_PREFS_FILE,
        hub.SHARED_BIN_DIR,
        hub.ALLOW_REGISTRY_FALLBACK,
        hub.ALLOW_DEFAULT_DIR_FALLBACK,
    )

    remote_catalog = {
        "schema_version": 2,
        "updated_at": "2026-12-14T12:00:00",
        "hub": {
            "id": "revs_hub",
            "name": "Revs Hub",
            "version": "1.1.0",
            "setup_filename": "Revs_Hub_Setup.exe",
            "download_url": "https://example.invalid/Revs_Hub_Setup.exe",
            "sha256": "a" * 64,
            "size_bytes": 13900000,
            "notes": "Yeni hız iyileştirmeleri",
            "notes_en": "Speed and stability improvements",
        },
        "apps": [
            {
                "id": "revs_media_studio",
                "version": "5.1.0",
                "download_url": "https://example.invalid/Revs_Media_Studio_Setup.exe",
                "sha256": "b" * 64,
                "size_bytes": 35900000,
            },
        ],
    }

    class MockCatalogHandler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = json.dumps(remote_catalog).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    cat_srv = HTTPServer(("127.0.0.1", 0), MockCatalogHandler)
    cat_port = cat_srv.server_address[1]
    threading.Thread(target=cat_srv.serve_forever, daemon=True).start()

    try:
        hub.CONFIG_DIR = os.path.join(tmp_root, "Hub")
        hub.SETTINGS_FILE = os.path.join(hub.CONFIG_DIR, "settings.json")
        hub.HEALTH_CACHE_FILE = os.path.join(hub.CONFIG_DIR, "health_cache.json")
        hub.MANIFEST_DIR = os.path.join(tmp_root, "Revs", "installed")
        hub.ECOSYSTEM_PREFS_FILE = os.path.join(tmp_root, "Revs", "ecosystem_prefs.json")
        hub.SHARED_BIN_DIR = os.path.join(tmp_root, "Shared", "bin")
        hub.ALLOW_REGISTRY_FALLBACK = False
        hub.ALLOW_DEFAULT_DIR_FALLBACK = False
        os.makedirs(hub.CONFIG_DIR, exist_ok=True)
        os.makedirs(hub.MANIFEST_DIR, exist_ok=True)
        os.makedirs(hub.SHARED_BIN_DIR, exist_ok=True)

        # Kurulu 1 sahte uygulama (Revs Media Studio v5.0.0 -> katalogda 5.1.0 güncelleme var)
        pf_media = os.path.join(tmp_root, "PF_Media")
        os.makedirs(pf_media, exist_ok=True)
        media_exe = os.path.join(pf_media, "Revs_Media_Studio.exe")
        with open(media_exe, "wb") as f:
            f.write(b"MZ")
        with open(os.path.join(hub.MANIFEST_DIR, "revs_media_studio.json"), "w", encoding="utf-8") as f:
            json.dump({
                "id": "revs_media_studio",
                "name": "Revs Media Studio",
                "version": "5.0.0",
                "install_dir": pf_media,
                "exe_path": media_exe,
                "installed_at": "2026-12-14T10:00:00",
            }, f)

        api = hub.AppApi()
        api.save_settings({
            "theme": "oled",
            "bg_style": "solid",
            "catalog_url": f"http://127.0.0.1:{cat_port}/catalog.json",
        })
        port = hub.start_local_server(api)
        url = f"http://127.0.0.1:{port}/index.html"

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            page = context.new_page()

            console_errors = []
            page_errors = []
            native_dialogs = []

            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("dialog", lambda d: (native_dialogs.append(d.message), d.dismiss()))

            # SSR token + tema + __REVS_BOOT__ ilk karede (domcontentloaded) hazır olmalı
            page.goto(url, wait_until="domcontentloaded")
            instant_state = page.evaluate("""() => ({
                theme: document.documentElement.getAttribute('data-theme'),
                bg: document.documentElement.getAttribute('data-bg-style'),
                hasBoot: Boolean(window.__REVS_BOOT__ && window.__REVS_BOOT__.ecosystem),
                cards: document.querySelectorAll('#apps-grid .app-card').length,
                navCount: document.querySelectorAll('.nav-menu .nav-item').length,
                installedMetric: document.getElementById('metric-installed').textContent.trim(),
            })""")
            record(
                "İlk karede OLED tema, 3 sekme ve 3 kart anında görünür (sıfır mor parlama)",
                instant_state["theme"] == "oled"
                and instant_state["bg"] == "solid"
                and instant_state["hasBoot"]
                and instant_state["cards"] == 3
                and instant_state["navCount"] == 3
                and instant_state["installedMetric"] == "1 / 3",
                str(instant_state),
            )
            page.wait_for_load_state("networkidle")

            # Uzak katalog yüklendikten sonra Hub Öz-Güncelleme Şeridi görünmeli
            page.wait_for_selector("#hub-update-banner:not([hidden])", timeout=8000)
            banner_txt = page.locator("#hub-update-title").text_content()
            record("Hub öz-güncelleme şeridi görünüyor", "v1.1.0" in banner_txt, banner_txt)

            # Revs Clipper Studio (V) kartı & özel çizgisel SVG ikonu
            clipper_ok = (
                page.locator('.app-card[data-app-id="revs_clipper_studio"] .clipper-v-icon').count() == 1
                and page.locator('.app-card[data-app-id="revs_clipper_studio"] .pill-clipper').count() == 1
            )
            record("Revs Clipper Studio (V) kartı ve özel SVG ikonu görünüyor", clipper_ok)

            # 1280x800 taşma kontrolü
            overflow_1280 = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
            record("1280x800 yatay taşma yok", not overflow_1280)

            # Toast container pointer-events: none kontrolü
            toast_pe = page.evaluate("getComputedStyle(document.getElementById('toast-container')).pointerEvents")
            record("Toast katmanı pointer-events: none", toast_pe == "none", f"pointer-events={toast_pe}")

            # Hub Güncelle butonu -> Özel Onay Modalı (asla native dialog değil)
            page.click("#btn-update-self")
            record("Hub öz-güncelleme özel onay modalı açılıyor", page.locator("#confirm-modal").is_visible() and len(native_dialogs) == 0)
            page.click("#confirm-modal-cancel")
            record("Onay modalı Vazgeç ile kapanıyor", not page.locator("#confirm-modal").is_visible())

            # Sekme 2: Sağlık & Motorlar
            page.click("#nav-health")
            page.wait_for_selector("#tab-health.active")
            eng_cnt = page.locator("#shared-engines-grid .engine-card").count()
            rep_cnt = page.locator("#health-reports-list .health-report-card").count()
            record("Sağlık & Motorlar sekmesi tam render", eng_cnt == 5 and rep_cnt == 3, f"Motor: {eng_cnt}, Uygulama kartı: {rep_cnt}")

            # Sekme 3: Ayarlar — 4 tema + Aurora/Sade + Hub --health-check + geliştirici alanı yok
            page.click("#nav-settings")
            page.wait_for_selector("#tab-settings.active")
            themes_ok = True
            for th in ("cyan", "oled", "emerald", "purple"):
                page.click(f'.theme-swatch[data-theme-val="{th}"]')
                cur_th = page.evaluate("document.documentElement.getAttribute('data-theme')")
                if cur_th != th:
                    themes_ok = False
            page.click('#bg-style-group .seg-btn[data-bg-val="solid"]')
            bg_solid = page.evaluate("document.documentElement.getAttribute('data-bg-style')") == "solid"
            page.click('#bg-style-group .seg-btn[data-bg-val="aurora"]')
            no_dev_inputs = page.locator(".dev-dir-input").count() == 0
            record("4 Tema, Aurora/Sade ve temiz Ayarlar sekmesi çalışıyor", themes_ok and bg_solid and no_dev_inputs)

            page.click("#btn-run-self-hc")
            page.wait_for_selector("#self-hc-json", state="visible", timeout=5000)
            self_hc_txt = page.locator("#self-hc-json").text_content()
            record("Hub --health-check önizlemesi çalışıyor", '"revs_hub"' in self_hc_txt and '"managed_apps_count": 3' in self_hc_txt)

            # 2560x1440 çözünürlük testi (tüm 3 sekme)
            page.set_viewport_size({"width": 2560, "height": 1440})
            all_2560_ok = True
            for nav_id in ("#nav-apps", "#nav-health", "#nav-settings"):
                page.click(nav_id)
                time.sleep(0.15)
                ov = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
                if ov:
                    all_2560_ok = False
            record("2560x1440 tüm 3 sekmede taşma yok", all_2560_ok)

            # İngilizce (en) moda geçiş, ecosystem_prefs.json kaydı, 0 Türkçe karakter ve taşma denetimi
            page.click("#nav-settings")
            page.wait_for_selector("#tab-settings.active")
            page.click('#lang-selector-group .lang-btn[data-lang-val="en"]')
            page.wait_for_function("document.documentElement.getAttribute('lang') === 'en'", timeout=5000)
            time.sleep(0.25)

            # ecosystem_prefs.json doğrulaması
            prefs_ok = False
            if os.path.isfile(hub.ECOSYSTEM_PREFS_FILE):
                with open(hub.ECOSYSTEM_PREFS_FILE, "r", encoding="utf-8") as pf:
                    pdata = json.load(pf)
                    prefs_ok = pdata.get("language") == "en" and pdata.get("effective_language") == "en"
            record("İngilizce (en) geçişi ve ecosystem_prefs.json kaydı", prefs_ok)

            # 1280x800 ve 2560x1440 çözünürlüklerde tüm 3 sekmede 0 Türkçe karakter & 0px taşma
            tr_leaks = []
            en_overflows = []
            tr_regex = re.compile(r"[ğĞşŞıİöÖüÜçÇ]")
            for vw, vh in ((1280, 800), (2560, 1440)):
                page.set_viewport_size({"width": vw, "height": vh})
                for nav_id in ("#nav-apps", "#nav-health", "#nav-settings"):
                    page.click(nav_id)
                    time.sleep(0.12)
                    if page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"):
                        en_overflows.append(f"{vw}x{vh}:{nav_id}")
                    visible_txt = page.evaluate("""() => {
                        const clone = document.body.cloneNode(true);
                        clone.querySelectorAll('pre.json-preview, .toast-container, [hidden]').forEach(el => el.remove());
                        clone.querySelectorAll('.lang-btn[data-lang-val="tr"]').forEach(el => el.remove());
                        return clone.innerText || '';
                    }""")
                    for line in visible_txt.splitlines():
                        cleaned = line.strip()
                        if cleaned and tr_regex.search(cleaned):
                            tr_leaks.append(f"{vw}x{vh}:{nav_id} -> {cleaned}")
            record(
                "İngilizce (en) modda 1280x800 & 2560x1440 0px taşma ve 0 Türkçe karakter",
                len(en_overflows) == 0 and len(tr_leaks) == 0,
                f"overflow={en_overflows}, tr_leaks={tr_leaks[:5]}",
            )

            # Çift pywebviewready sonrası Başlat 1 tıkta yalnızca 1 kez çağrılmalı
            page.click("#nav-apps")
            page.evaluate("""() => {
                window.dispatchEvent(new Event('pywebviewready'));
                window.dispatchEvent(new Event('pywebviewready'));
            }""")
            launch_calls = []
            orig_launch = api.launch_app

            def _spy_launch(aid):
                launch_calls.append(aid)
                return orig_launch(aid)

            api.launch_app = _spy_launch
            try:
                with _mock.patch.object(hub.subprocess, "Popen") as m_popen:
                    page.locator('.app-card[data-app-id="revs_media_studio"] button[data-action="launch"]').click()
                    time.sleep(0.35)
                    record(
                        "Çift pywebviewready sonrası Başlat 1 tıkta yalnızca 1 kez çağrılıyor",
                        len(launch_calls) == 1 and m_popen.call_count == 1,
                        f"launch_calls={len(launch_calls)}, popen={m_popen.call_count}",
                    )
            finally:
                api.launch_app = orig_launch

            record(
                "Sıfır tarayıcı konsol/JS hatası",
                len(console_errors) == 0 and len(page_errors) == 0 and len(native_dialogs) == 0,
                f"console={console_errors}, page={page_errors}",
            )

            browser.close()
    finally:
        hub.stop_local_server()
        cat_srv.shutdown()
        cat_srv.server_close()
        (
            hub.CONFIG_DIR,
            hub.SETTINGS_FILE,
            hub.HEALTH_CACHE_FILE,
            hub.MANIFEST_DIR,
            hub.ECOSYSTEM_PREFS_FILE,
            hub.SHARED_BIN_DIR,
            hub.ALLOW_REGISTRY_FALLBACK,
            hub.ALLOW_DEFAULT_DIR_FALLBACK,
        ) = orig_paths
        shutil.rmtree(tmp_root, ignore_errors=True)

    total = passed + failed
    print(f"\n=== REVS HUB E2E SONUCU: {passed}/{total} {'PASS' if failed == 0 else 'FAIL'} ===")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(_run_e2e())
