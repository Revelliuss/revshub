# -*- coding: utf-8 -*-
"""
Revs Hub v1.0 — Evrensel Mimari Birim ve Entegrasyon Test Paketi
Çalıştırmak için: py -3 test_suite.py

Tüm testler geçici dizinlere (tempfile.mkdtemp) yönlendirilir;
gerçek ProgramData, Program Files veya yerel data/ klasörüne dokunulmaz.
"""

import os
import sys
import copy
import json
import time
import shutil
import hashlib
import zipfile
import tempfile
import unittest
import importlib.util
import threading
import subprocess
import urllib.request
import urllib.error
import urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
from unittest import mock

WORKSPACE_DIR = os.path.dirname(os.path.abspath(__file__))
if WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, WORKSPACE_DIR)

import main as hub


class _IsolatedHubTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_root = tempfile.mkdtemp(prefix="revshub_unit_")
        self.orig_settings = hub.SETTINGS_FILE
        self.orig_manifest = hub.MANIFEST_DIR
        self.orig_shared = hub.SHARED_BIN_DIR
        self.orig_health = hub.HEALTH_CACHE_FILE
        self.orig_config = hub.CONFIG_DIR
        self.orig_eco_prefs = hub.ECOSYSTEM_PREFS_FILE
        self.orig_reg_fb = hub.ALLOW_REGISTRY_FALLBACK
        self.orig_def_fb = hub.ALLOW_DEFAULT_DIR_FALLBACK

        hub.CONFIG_DIR = os.path.join(self.tmp_root, "Hub")
        hub.SETTINGS_FILE = os.path.join(hub.CONFIG_DIR, "settings.json")
        hub.HEALTH_CACHE_FILE = os.path.join(hub.CONFIG_DIR, "health_cache.json")
        hub.MANIFEST_DIR = os.path.join(self.tmp_root, "Revs", "installed")
        hub.ECOSYSTEM_PREFS_FILE = os.path.join(self.tmp_root, "Revs", "ecosystem_prefs.json")
        hub.SHARED_BIN_DIR = os.path.join(self.tmp_root, "Shared", "bin")
        hub.ALLOW_REGISTRY_FALLBACK = False
        hub.ALLOW_DEFAULT_DIR_FALLBACK = False

        os.makedirs(hub.CONFIG_DIR, exist_ok=True)
        os.makedirs(hub.MANIFEST_DIR, exist_ok=True)
        os.makedirs(hub.SHARED_BIN_DIR, exist_ok=True)

        self.api = hub.AppApi()
        # Varsayılan testlerde dış ağ çağrısı yapmasın
        self.api.save_settings({"catalog_url": "http://127.0.0.1:9/offline.json"})

    def tearDown(self):
        hub.SETTINGS_FILE = self.orig_settings
        hub.MANIFEST_DIR = self.orig_manifest
        hub.SHARED_BIN_DIR = self.orig_shared
        hub.HEALTH_CACHE_FILE = self.orig_health
        hub.CONFIG_DIR = self.orig_config
        hub.ECOSYSTEM_PREFS_FILE = self.orig_eco_prefs
        hub.ALLOW_REGISTRY_FALLBACK = self.orig_reg_fb
        hub.ALLOW_DEFAULT_DIR_FALLBACK = self.orig_def_fb
        shutil.rmtree(self.tmp_root, ignore_errors=True)


class TestCatalogV2AndVersioning(_IsolatedHubTestCase):
    def test_default_catalog_v2_hub_and_three_apps(self):
        cat = hub.load_default_catalog()
        self.assertEqual(cat["schema_version"], 2)
        self.assertIn("hub", cat)
        self.assertEqual(cat["hub"]["version"], "1.0.0")
        self.assertEqual(cat["hub"]["setup_filename"], "Revs_Hub_Setup.exe")
        self.assertIn("/revs-releases/releases/download/hub-v1.0.0/Revs_Hub_Setup.exe", cat["hub"]["download_url"])

        apps = {a["id"]: a for a in cat["apps"]}
        self.assertEqual(set(apps.keys()), {"revs_media_studio", "revs_novel_studio", "revs_clipper_studio"})

        ms = apps["revs_media_studio"]
        self.assertEqual(ms["version"], "5.0.0")
        self.assertEqual(ms["app_id_guid"], "{8E4A6F12-9B3C-4D7E-A512-7C8F9012B401}")

        ns = apps["revs_novel_studio"]
        self.assertEqual(ns["version"], "0.9.0")
        self.assertEqual(ns["app_id_guid"], "{5B9C2D41-7E18-4A63-9F20-3D4E8120A702}")

        cs = apps["revs_clipper_studio"]
        self.assertEqual(cs["name"], "Revs Clipper Studio")
        self.assertEqual(cs["version"], "1.0.0")
        self.assertEqual(cs["icon"], "clipper")
        self.assertEqual(cs["accent"], "#10B981")
        self.assertEqual(cs["setup_filename"], "Revs_Clipper_Studio_Setup.exe")
        self.assertEqual(cs["app_id_guid"], "{3F8B1C92-6A4D-4E70-B215-9E4A7301C804}")
        self.assertEqual(cs["exe_name"], "Revs_Clipper_Studio.exe")
        self.assertTrue(cs["requires_shared_bin"])

        # Evrensel katalogda yerel geliştirici anahtarları olmamalı ve çift dilli alanlar bulunmalı
        self.assertIn("tagline_en", cat["hub"])
        self.assertIn("notes_en", cat["hub"])
        for app in cat["apps"]:
            self.assertTrue(bool(app.get("tagline_en")), f"tagline_en eksik: {app['id']}")
            self.assertIn("notes_en", app)
            for forbidden in ("dev_folder_hint", "build_script", "tests"):
                self.assertNotIn(forbidden, app)

        # Varsayılan ayarlarda resmi GitHub raw catalog_url tanımlı olmalı
        self.assertIn("raw.githubusercontent.com/", hub.DEFAULT_SETTINGS["catalog_url"])
        self.assertTrue(hub.DEFAULT_SETTINGS["catalog_url"].endswith("/revs-releases/main/catalog.json"))

    def test_semver_comparison_and_update_flag(self):
        self.assertEqual(hub.compare_versions("5.0", "5.0.0"), 0)
        self.assertEqual(hub.compare_versions("0.9", "0.9.0"), 0)
        self.assertEqual(hub.compare_versions("1.1.0", "1.0.0"), 1)
        self.assertEqual(hub.compare_versions("4.9.9", "5.0.0"), -1)
        self.assertFalse(hub.is_update_available("5.0.0", "5.0.0"))
        self.assertTrue(hub.is_update_available("4.9.0", "5.0.0"))
        self.assertTrue(hub.is_update_available("0.8.5", "0.9.0"))


class TestUniversalDiscoveryAndCatalogSync(_IsolatedHubTestCase):
    def test_manifest_discovery_and_library_size(self):
        app_dir = os.path.join(self.tmp_root, "PF", "Revs_Media_Studio")
        lib_dir = os.path.join(self.tmp_root, "Lib", "Media")
        data_dir = os.path.join(self.tmp_root, "Data", "MediaStudio")
        os.makedirs(app_dir, exist_ok=True)
        os.makedirs(lib_dir, exist_ok=True)
        os.makedirs(data_dir, exist_ok=True)

        exe_p = os.path.join(app_dir, "Revs_Media_Studio.exe")
        uninst_p = os.path.join(app_dir, "unins000.exe")
        with open(exe_p, "wb") as f:
            f.write(b"MZ_FAKE_EXE")
        with open(uninst_p, "wb") as f:
            f.write(b"MZ_FAKE_UNINST")
        with open(os.path.join(lib_dir, "clip.mp4"), "wb") as f:
            f.write(b"x" * 2048)

        manifest = {
            "id": "revs_media_studio",
            "name": "Revs Media Studio",
            "version": "4.8.0",
            "install_dir": app_dir,
            "exe_path": exe_p,
            "uninstaller_path": uninst_p,
            "data_dir": data_dir,
            "library_dir": lib_dir,
            "installed_at": "2026-12-14T10:00:00",
        }
        with open(os.path.join(hub.MANIFEST_DIR, "revs_media_studio.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f)

        eco = self.api.get_ecosystem_status(fast=False)
        ms = next(a for a in eco["apps"] if a["id"] == "revs_media_studio")
        self.assertTrue(ms["installed"])
        self.assertEqual(ms["discovery_source"], "manifest")
        self.assertEqual(ms["installed_version"], "4.8.0")
        self.assertTrue(ms["update_available"])
        self.assertTrue(ms["exe_exists"])
        self.assertTrue(ms["uninstaller_exists"])
        self.assertTrue(ms["library_exists"])
        self.assertEqual(ms["library_size_bytes"], 2048)
        self.assertEqual(eco["summary"]["installed_count"], 1)
        self.assertEqual(eco["summary"]["update_count"], 1)

    def test_registry_fallback_discovery(self):
        reg_dir = os.path.join(self.tmp_root, "RegApp")
        os.makedirs(reg_dir, exist_ok=True)
        exe_p = os.path.join(reg_dir, "Revs_Novel_Studio.exe")
        with open(exe_p, "wb") as f:
            f.write(b"MZ")

        fake_reg = {
            "install_dir": reg_dir,
            "version": "0.9.0",
            "uninstaller_path": os.path.join(reg_dir, "unins000.exe"),
        }
        with mock.patch.object(hub, "_read_uninstall_registry_entry", side_effect=lambda g: fake_reg if "5B9C2D41" in g else None):
            eco = self.api.get_ecosystem_status(fast=True)
        ns = next(a for a in eco["apps"] if a["id"] == "revs_novel_studio")
        self.assertTrue(ns["installed"])
        self.assertEqual(ns["discovery_source"], "registry")
        self.assertFalse(ns["update_available"])
        self.assertTrue(ns["exe_exists"])

    def test_universal_installer_source_cached_and_remote(self):
        app_cfg = copy.deepcopy(hub.load_default_catalog()["apps"][0])
        payload = b"VERIFIED_SETUP_BINARY"
        good_sha = hashlib.sha256(payload).hexdigest().lower()
        app_cfg["sha256"] = good_sha

        # 1) Önbellek yok -> remote
        r1 = self.api.resolve_installer_source(app_cfg)
        self.assertTrue(r1["available"])
        self.assertEqual(r1["source_type"], "remote")

        # 2) Doğrulanmış önbellek var -> cached
        cache_dir = hub._get_package_cache_dir()
        os.makedirs(cache_dir, exist_ok=True)
        cached_file = os.path.join(cache_dir, app_cfg["setup_filename"])
        with open(cached_file, "wb") as f:
            f.write(payload)
        r2 = self.api.resolve_installer_source(app_cfg)
        self.assertEqual(r2["source_type"], "cached")

        # 3) Bozuk/eski önbellek (SHA256 uyuşmaz) -> yeniden remote'a düşmeli
        with open(cached_file, "wb") as f:
            f.write(b"CORRUPTED_OLD_FILE")
        r3 = self.api.resolve_installer_source(app_cfg)
        self.assertEqual(r3["source_type"], "remote")

    def test_remote_catalog_v2_cache_buster_and_hub_update(self):
        seen_paths = []
        remote_payload = {
            "schema_version": 2,
            "updated_at": "2026-12-14T12:00:00",
            "hub": {
                "id": "revs_hub",
                "name": "Revs Hub",
                "version": "1.2.0",
                "setup_filename": "Revs_Hub_Setup.exe",
                "download_url": "http://127.0.0.1/Revs_Hub_Setup.exe",
                "sha256": "a" * 64,
                "size_bytes": 14000000,
                "notes": "Performans iyileştirmeleri",
            },
            "apps": [
                {"id": "revs_media_studio", "version": "5.1.0", "download_url": "http://127.0.0.1/ms.exe"},
            ],
        }

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                seen_paths.append(self.path)
                body = json.dumps(remote_payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = HTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            self.api.save_settings({"catalog_url": f"http://127.0.0.1:{port}/catalog.json"})
            ref = self.api.refresh_catalog()
            self.assertTrue(ref["success"])
            self.assertEqual(ref["apps_count"], 3)
            self.assertEqual(ref["hub_version"], "1.2.0")
            # Cache-buster ?t=<epoch> zorunlu kontrolü
            self.assertTrue(any("?t=" in p for p in seen_paths), f"Seen paths: {seen_paths}")

            eco = self.api.get_ecosystem_status(fast=True)
            self.assertTrue(eco["hub_update_available"])
            self.assertEqual(eco["hub_latest_version"], "1.2.0")
            self.assertEqual(eco["hub_update_notes"], "Performans iyileştirmeleri")
            ms = next(a for a in eco["apps"] if a["id"] == "revs_media_studio")
            self.assertEqual(ms["catalog_version"], "5.1.0")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_hub_self_update_sha256_and_launch(self):
        setup_bytes = b"REVS_HUB_SETUP_V1_2_0"
        good_sha = hashlib.sha256(setup_bytes).hexdigest().lower()

        class HubAssetHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.startswith("/catalog.json"):
                    cat = {
                        "schema_version": 2,
                        "hub": {
                            "id": "revs_hub",
                            "version": "1.2.0",
                            "setup_filename": "Revs_Hub_Setup.exe",
                            "download_url": f"http://127.0.0.1:{port}/Revs_Hub_Setup.exe",
                            "sha256": expected_holder["sha"],
                            "size_bytes": len(setup_bytes),
                            "notes": "Self update test",
                        },
                        "apps": [],
                    }
                    body = json.dumps(cat).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(setup_bytes)))
                    self.end_headers()
                    self.wfile.write(setup_bytes)

        expected_holder = {"sha": good_sha}
        srv = HTTPServer(("127.0.0.1", 0), HubAssetHandler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            self.api.save_settings({"catalog_url": f"http://127.0.0.1:{port}/catalog.json"})
            self.api.refresh_catalog()

            # 1) Geçerli SHA256 -> indir, doğrula, Inno Setup parametreleriyle başlat, kapatmayı tetikle
            with mock.patch.object(hub, "_launch_elevated_detached", return_value=(True, "")) as m_launch, \
                 mock.patch.object(self.api, "_trigger_self_shutdown") as m_shut:
                res = self.api.update_self()
                self.assertTrue(res["success"])
                jid = res["job_id"]
                deadline = time.time() + 10
                st = None
                while time.time() < deadline:
                    st = self.api.get_job_status(jid)["job"]
                    if st["status"] != "running":
                        break
                    time.sleep(0.05)
                self.assertEqual(st["status"], "passed", st.get("error"))
                m_launch.assert_called_once()
                _, launch_args = m_launch.call_args[0][0], m_launch.call_args[0][1]
                self.assertIn("/CLOSEAPPLICATIONS", launch_args)
                self.assertIn("/RESTARTAPPLICATIONS", launch_args)
                m_shut.assert_called_once()

            # 2) Bozuk SHA256 -> başlatılmamalı ve failed olmalı
            expected_holder["sha"] = "f" * 64
            self.api.refresh_catalog()
            with mock.patch.object(hub, "_launch_elevated_detached", return_value=(True, "")) as m_launch2, \
                 mock.patch.object(self.api, "_trigger_self_shutdown") as m_shut2:
                res2 = self.api.update_self()
                jid2 = res2["job_id"]
                deadline = time.time() + 10
                st2 = None
                while time.time() < deadline:
                    st2 = self.api.get_job_status(jid2)["job"]
                    if st2["status"] != "running":
                        break
                    time.sleep(0.05)
                self.assertEqual(st2["status"], "failed")
                self.assertIn("SHA256", st2["error"])
                m_launch2.assert_not_called()
                m_shut2.assert_not_called()
        finally:
            srv.shutdown()
            srv.server_close()


class TestHealthCheckAndSharedTools(_IsolatedHubTestCase):
    def test_own_cli_health_check_json(self):
        proc = subprocess.run(
            [sys.executable, os.path.join(WORKSPACE_DIR, "main.py"), "--health-check"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            creationflags=hub.CREATE_NO_WINDOW,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["app_id"], "revs_hub")
        self.assertEqual(data["status"], "healthy")
        self.assertTrue(data["webview2_ok"])
        self.assertTrue(data["data_dir_writable"])
        self.assertEqual(data["managed_apps_count"], 3)

    def test_installed_app_health_check(self):
        app_dir = os.path.join(self.tmp_root, "PF", "Revs_Clipper_Studio")
        os.makedirs(app_dir, exist_ok=True)
        exe_p = os.path.join(app_dir, "Revs_Clipper_Studio.exe")
        with open(exe_p, "wb") as f:
            f.write(b"MZ")
        with open(os.path.join(hub.MANIFEST_DIR, "revs_clipper_studio.json"), "w", encoding="utf-8") as f:
            json.dump({
                "id": "revs_clipper_studio",
                "name": "Revs Clipper Studio",
                "version": "1.0.0",
                "install_dir": app_dir,
                "exe_path": exe_p,
            }, f)

        fake_proc = mock.MagicMock(
            returncode=0,
            stdout='noisy line\n{"app_id": "revs_clipper_studio", "status": "healthy", "issues": []}\n',
            stderr="",
        )
        with mock.patch.object(hub.subprocess, "run", return_value=fake_proc):
            res = self.api.run_app_health_check("revs_clipper_studio")
        self.assertTrue(res["success"])
        self.assertEqual(res["result"]["status"], "healthy")
        self.assertEqual(res["result"]["mode"], "installed")

    def test_shared_engine_update_with_local_http(self):
        zip_path = os.path.join(self.tmp_root, "fake_ff.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("ffmpeg-7.1/bin/ffmpeg.exe", b"FAKE_FFMPEG_BIN")
            zf.writestr("ffmpeg-7.1/bin/ffprobe.exe", b"FAKE_FFPROBE_BIN")
        with open(zip_path, "rb") as f:
            zip_bytes = f.read()

        class AssetHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                data = b"FAKE_YTDLP_BIN" if self.path.endswith("yt-dlp.exe") else zip_bytes
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        srv = HTTPServer(("127.0.0.1", 0), AssetHandler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with mock.patch.object(hub, "YTDLP_DOWNLOAD_URL", f"http://127.0.0.1:{port}/yt-dlp.exe"), \
                 mock.patch.object(hub, "FFMPEG_DOWNLOAD_URL", f"http://127.0.0.1:{port}/ffmpeg.zip"):
                r1 = self.api.update_shared_tool("yt-dlp")
                r2 = self.api.update_shared_tool("ffmpeg")
                self.assertTrue(r1["success"] and r2["success"])

                for jid in (r1["job_id"], r2["job_id"]):
                    deadline = time.time() + 10
                    while time.time() < deadline:
                        st = self.api.get_job_status(jid)["job"]
                        if st["status"] != "running":
                            break
                        time.sleep(0.05)
                    self.assertEqual(st["status"], "passed", st.get("error"))

            self.assertTrue(os.path.isfile(os.path.join(hub.SHARED_BIN_DIR, "yt-dlp.exe")))
            self.assertTrue(os.path.isfile(os.path.join(hub.SHARED_BIN_DIR, "ffmpeg.exe")))
            self.assertTrue(os.path.isfile(os.path.join(hub.SHARED_BIN_DIR, "ffprobe.exe")))
        finally:
            srv.shutdown()
            srv.server_close()


class TestSecurityBootAndExternalTools(_IsolatedHubTestCase):
    def test_universal_api_has_no_dev_methods(self):
        for removed in ("run_dev_test", "run_dev_build", "get_test_history", "clear_test_history", "auto_detect_dev_dirs"):
            self.assertFalse(hasattr(self.api, removed), f"Geliştirici metodu kaldırılmalıydı: {removed}")

    def test_launch_app_debounce_2s(self):
        app_dir = os.path.join(self.tmp_root, "PF", "Revs_Media_Studio")
        os.makedirs(app_dir, exist_ok=True)
        exe_p = os.path.join(app_dir, "Revs_Media_Studio.exe")
        with open(exe_p, "wb") as f:
            f.write(b"MZ")
        with open(os.path.join(hub.MANIFEST_DIR, "revs_media_studio.json"), "w", encoding="utf-8") as f:
            json.dump({
                "id": "revs_media_studio",
                "name": "Revs Media Studio",
                "version": "5.0.0",
                "install_dir": app_dir,
                "exe_path": exe_p,
            }, f)

        with mock.patch.object(hub.subprocess, "Popen") as m_popen:
            r1 = self.api.launch_app("revs_media_studio")
            r2 = self.api.launch_app("revs_media_studio")
            self.assertTrue(r1["success"] and not r1.get("debounced", False))
            self.assertTrue(r2["success"] and r2.get("debounced", False))
            self.assertEqual(m_popen.call_count, 1)

    def test_ssr_oled_theme_and_boot_injection(self):
        self.api.save_settings({"theme": "oled", "bg_style": "solid"})
        port = hub.start_local_server(self.api)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                html = resp.read().decode("utf-8")
            self.assertIn('data-theme="oled"', html)
            self.assertIn('data-bg-style="solid"', html)
            self.assertIn("window.__REVS_TOKEN__=", html)
            self.assertIn("window.__REVS_BOOT__=", html)
            m = hub.re.search(r"window\.__REVS_BOOT__=(\{.*?\});</script>", html, hub.re.DOTALL)
            self.assertIsNotNone(m)
            boot_obj = json.loads(m.group(1).replace("<\\/", "</"))
            self.assertEqual(boot_obj["settings"]["theme"], "oled")
            self.assertTrue(boot_obj["ecosystem"]["fast"])
            self.assertEqual(boot_obj["hubInfo"]["app_id"], "revs_hub")
        finally:
            hub.stop_local_server()

    def test_auto_language_resolution_tr_and_en(self):
        self.assertEqual(hub.resolve_effective_language("tr"), "tr")
        self.assertEqual(hub.resolve_effective_language("en"), "en")
        with mock.patch.object(hub, "_get_windows_ui_lcid", return_value=0x041F):
            self.assertEqual(hub.resolve_effective_language("auto"), "tr")
        with mock.patch.object(hub, "_get_windows_ui_lcid", return_value=0x0409):
            self.assertEqual(hub.resolve_effective_language("auto"), "en")
        with mock.patch.object(hub, "_get_windows_ui_lcid", return_value=0x0407):
            self.assertEqual(hub.resolve_effective_language("auto"), "en")

    def test_ssr_html_lang_en_and_ecosystem_prefs_write(self):
        self.api.save_settings({"language": "en"})
        self.assertTrue(os.path.isfile(hub.ECOSYSTEM_PREFS_FILE))
        with open(hub.ECOSYSTEM_PREFS_FILE, "r", encoding="utf-8") as f:
            prefs = json.load(f)
        self.assertEqual(prefs["language"], "en")
        self.assertEqual(prefs["effective_language"], "en")
        self.assertTrue(bool(prefs.get("updated_at")))

        port = hub.start_local_server(self.api)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html", timeout=5) as resp:
                html = resp.read().decode("utf-8")
            self.assertIn('<html lang="en"', html)
            m = hub.re.search(r"window\.__REVS_BOOT__=(\{.*?\});</script>", html, hub.re.DOTALL)
            self.assertIsNotNone(m)
            boot_obj = json.loads(m.group(1).replace("<\\/", "</"))
            self.assertEqual(boot_obj["language"], "en")
            self.assertEqual(boot_obj["effective_language"], "en")
        finally:
            hub.stop_local_server()

    def test_i18n_js_tr_and_en_key_parity(self):
        i18n_path = os.path.join(WORKSPACE_DIR, "web", "i18n.js")
        js_code = (
            "const fs=require('fs');"
            "global.window={};"
            "global.document={documentElement:{getAttribute:()=> 'tr', setAttribute:()=>{}}, querySelectorAll:()=>[]};"
            f"eval(fs.readFileSync({json.dumps(i18n_path)}, 'utf8'));"
            "const d=global.window.RevsI18n.DICT;"
            "const trK=Object.keys(d.tr).sort(), enK=Object.keys(d.en).sort();"
            "const missEn=trK.filter(k=>!Object.prototype.hasOwnProperty.call(d.en,k));"
            "const missTr=enK.filter(k=>!Object.prototype.hasOwnProperty.call(d.tr,k));"
            "const empty=trK.filter(k=>!d.tr[k]||!d.en[k]);"
            "console.log(JSON.stringify({trCount:trK.length,enCount:enK.length,missEn,missTr,empty}));"
        )
        proc = subprocess.run(["node", "-e", js_code], capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res = json.loads(proc.stdout)
        self.assertGreater(res["trCount"], 100)
        self.assertEqual(res["trCount"], res["enCount"])
        self.assertEqual(res["missEn"], [])
        self.assertEqual(res["missTr"], [])
        self.assertEqual(res["empty"], [])

    def test_fast_ecosystem_status_skips_cli_and_dir_walk(self):
        app_dir = os.path.join(self.tmp_root, "PF", "Revs_Media_Studio")
        lib_dir = os.path.join(self.tmp_root, "Lib", "Media")
        os.makedirs(app_dir, exist_ok=True)
        os.makedirs(lib_dir, exist_ok=True)
        exe_p = os.path.join(app_dir, "Revs_Media_Studio.exe")
        with open(exe_p, "wb") as f:
            f.write(b"MZ")
        with open(os.path.join(hub.SHARED_BIN_DIR, "yt-dlp.exe"), "wb") as f:
            f.write(b"MZ")
        with open(os.path.join(hub.MANIFEST_DIR, "revs_media_studio.json"), "w", encoding="utf-8") as f:
            json.dump({
                "id": "revs_media_studio",
                "name": "Revs Media Studio",
                "version": "5.0.0",
                "install_dir": app_dir,
                "exe_path": exe_p,
                "library_dir": lib_dir,
            }, f)

        with mock.patch.object(hub, "_probe_cli_version") as m_cli, \
             mock.patch.object(hub, "_dir_size_fast") as m_dir:
            eco = self.api.get_ecosystem_status(fast=True)
            m_cli.assert_not_called()
            m_dir.assert_not_called()
            self.assertTrue(eco["fast"])
            ms = next(a for a in eco["apps"] if a["id"] == "revs_media_studio")
            self.assertTrue(ms["installed"] and ms["exe_exists"])
            self.assertTrue(eco["shared"]["tools"]["yt-dlp"]["installed"])

    def test_settings_roundtrip_and_http_token_guard(self):
        self.api.save_settings({
            "theme": "cyan",
            "bg_style": "solid",
            "silent_install_default": False,
        })
        loaded = self.api.get_settings()
        self.assertEqual(loaded["theme"], "cyan")
        self.assertEqual(loaded["bg_style"], "solid")
        self.assertFalse(loaded["silent_install_default"])

        port = hub.start_local_server(self.api)
        try:
            req_no_tok = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/get_hub_info",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_no_tok, timeout=5)
            self.assertEqual(ctx.exception.code, 403)

            req_ok = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/get_hub_info",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-Revs-Token": hub._LOCAL_SESSION_TOKEN},
                method="POST",
            )
            with urllib.request.urlopen(req_ok, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                info = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(info["app_id"], "revs_hub")
        finally:
            hub.stop_local_server()

    def test_external_backup_leak_scanner(self):
        backup_script = r"C:\Revs_Git\tools\backup_sources.py"
        self.assertTrue(os.path.isfile(backup_script), "C:\\Revs_Git\\tools\\backup_sources.py eksik")
        spec = importlib.util.spec_from_file_location("backup_sources_mod", backup_script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        scan_dir = os.path.join(self.tmp_root, "leak_proj")
        os.makedirs(scan_dir, exist_ok=True)
        with open(os.path.join(scan_dir, "clean.py"), "w", encoding="utf-8") as f:
            f.write("print('hello revshub')\n")
        with open(os.path.join(scan_dir, "bad_key.py"), "w", encoding="utf-8") as f:
            f.write('API = "AIza' + ("A" * 35) + '"\n')
        with open(os.path.join(scan_dir, "bad_gh.py"), "w", encoding="utf-8") as f:
            f.write('TOK = "ghp_' + ("B" * 36) + '"\n')
        with open(os.path.join(scan_dir, "settings.json"), "w", encoding="utf-8") as f:
            f.write("{}\n")
        with open(os.path.join(scan_dir, "app.exe"), "wb") as f:
            f.write(b"MZ")
        with open(os.path.join(scan_dir, "mobile.apk"), "wb") as f:
            f.write(b"PK")
        with open(os.path.join(scan_dir, "huge.bin"), "wb") as f:
            f.seek(11 * 1024 * 1024)
            f.write(b"\0")

        findings = mod.scan_files_for_leaks(
            scan_dir,
            ["clean.py", "bad_key.py", "bad_gh.py", "settings.json", "app.exe", "mobile.apk", "huge.bin"],
        )
        flagged = {item["path"] for item in findings}
        self.assertNotIn("clean.py", flagged)
        self.assertEqual(flagged, {"bad_key.py", "bad_gh.py", "settings.json", "app.exe", "mobile.apk", "huge.bin"})


if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    total = result.testsRun
    failed = len(result.failures) + len(result.errors)
    passed = total - failed
    print(f"\n=== REVS HUB TEST SONUCU: {passed}/{total} {'PASS' if failed == 0 else 'FAIL'} ===")
    sys.exit(0 if result.wasSuccessful() else 1)
