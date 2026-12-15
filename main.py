# -*- coding: utf-8 -*-
"""
Revs Hub v1.0 — Evrensel Revs Masaüstü Ekosistem Yöneticisi
PyWebView + Edge Chromium WebView2 + Yerel HTTP Sunucusu

Standart Yollar (Kurulu Mod):
  - Kurulu Dizinler : C:\\Program Files\\Revs\\<App>
  - Ortak Araçlar   : C:\\Program Files\\Revs\\Shared\\bin
  - Manifestler     : C:\\ProgramData\\Revs\\installed\\*.json
  - Hub Verisi      : C:\\ProgramData\\Revs\\Hub\\

Dağıtım Modeli (Evrensel):
  - Uzak katalog (`catalog_url`, varsayılan GitHub raw `revs-releases/main/catalog.json`)
  - SHA256 doğrulamalı indirme ve yerel doğrulanmış paket önbelleği
  - Hub öz-güncelleme (`update_self`) ve 3 temiz sekme: Uygulamalar, Sağlık & Motorlar, Ayarlar
"""

import os
import re
import sys
import json
import time
import copy
import shutil
import hashlib
import secrets
import zipfile
import tempfile
import threading
import subprocess
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn

try:
    import webview
except Exception:
    webview = None


# =============================================================================
# 1. UYGULAMA KİMLİĞİ & EKOSİSTEM STANDART YOLLARI
# =============================================================================

APP_ID = "revs_hub"
APP_NAME = "Revs Hub"
APP_VERSION = "1.1.0"
APP_TITLE = "Revs Hub v1.1"
APP_GUID = "{7A3E91F0-4C2B-4F81-9E14-6D2C98A0F301}"

DEFAULT_CATALOG_URL = "https://raw.githubusercontent.com/Revelliuss/revs-releases/main/catalog.json"

REVS_PF_ROOT = r"C:\Program Files\Revs"
REVS_PROGRAMDATA_ROOT = r"C:\ProgramData\Revs"

if getattr(sys, "frozen", False):
    RUNTIME_DIR = os.path.dirname(os.path.abspath(sys.executable))
    RESOURCE_DIR = getattr(sys, "_MEIPASS", RUNTIME_DIR)
else:
    RUNTIME_DIR = os.path.dirname(os.path.abspath(__file__))
    RESOURCE_DIR = RUNTIME_DIR

WEB_DIR = os.path.join(RESOURCE_DIR, "web")
CATALOG_DEFAULT_FILE = os.path.join(RESOURCE_DIR, "catalog_default.json")


def _detect_installed_mode():
    """Kurulu mod tespiti: C:\\Program Files\\Revs\\Revs_Hub veya installed_mode.flag."""
    try:
        if os.path.isfile(os.path.join(RUNTIME_DIR, "installed_mode.flag")):
            return True
        norm_rt = os.path.normcase(os.path.abspath(RUNTIME_DIR))
        norm_pf = os.path.normcase(os.path.abspath(os.path.join(REVS_PF_ROOT, "Revs_Hub")))
        if norm_rt.startswith(norm_pf):
            return True
    except Exception:
        pass
    return False


IS_INSTALLED_MODE = _detect_installed_mode()

# Testlerde geçici dizine yönlendirilebilir standart yol sabitleri
SHARED_BIN_DIR = os.path.join(REVS_PF_ROOT, "Shared", "bin")
MANIFEST_DIR = os.path.join(REVS_PROGRAMDATA_ROOT, "installed")
ECOSYSTEM_PREFS_FILE = os.path.join(REVS_PROGRAMDATA_ROOT, "ecosystem_prefs.json")
CONFIG_DIR = (
    os.path.join(REVS_PROGRAMDATA_ROOT, "Hub")
    if IS_INSTALLED_MODE
    else os.path.join(RUNTIME_DIR, "data")
)
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")
HEALTH_CACHE_FILE = os.path.join(CONFIG_DIR, "health_cache.json")
WEBVIEW_DATA_DIR = os.path.join(CONFIG_DIR, "WebView2_Data")

# Testlerde Windows Registry / varsayılan Program Files yedek taramasını kontrol etmek için
ALLOW_REGISTRY_FALLBACK = True
ALLOW_DEFAULT_DIR_FALLBACK = True

# Ortak motor indirme URL'leri
YTDLP_DOWNLOAD_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
FFMPEG_DOWNLOAD_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"

SELF_UPDATE_INNO_ARGS = "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS"

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
DETACHED_PROCESS = 0x00000008 if sys.platform == "win32" else 0
CREATE_NEW_PROCESS_GROUP = 0x00000200 if sys.platform == "win32" else 0

_LOCAL_SESSION_TOKEN = secrets.token_urlsafe(24)
_MAIN_WIN = None
_LOCAL_HTTP_SERVER = None
_SERVER_PORT = 0
_SHUTTING_DOWN = False
_API_INSTANCE = None
_IO_LOCK = threading.RLock()


# =============================================================================
# 2. YARDIMCI FONKSİYONLAR (DOSYA, SÜRÜM, REGISTRY, SÜREÇ)
# =============================================================================

def _now_iso():
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _get_package_cache_dir():
    """Doğrulanmış kurulum paketleri için SETTINGS_FILE yanında izole önbellek dizini."""
    return os.path.join(os.path.dirname(os.path.abspath(SETTINGS_FILE)), "package_cache")


def _safe_read_json(path, default=None):
    try:
        if path and os.path.isfile(path):
            with open(path, "r", encoding="utf-8-sig") as f:
                return json.load(f)
    except Exception:
        pass
    return copy.deepcopy(default) if default is not None else None


def _safe_write_json(path, data):
    with _IO_LOCK:
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)


def _format_bytes(num_bytes):
    if num_bytes is None or num_bytes < 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    val = float(num_bytes)
    idx = 0
    while val >= 1024.0 and idx < len(units) - 1:
        val /= 1024.0
        idx += 1
    if idx == 0:
        return f"{int(val)} B"
    return f"{val:.1f} {units[idx]}"


def parse_version_tuple(version_str):
    """'v5.0.1-beta' -> (5, 0, 1) biçiminde normalleştirilmiş sayı demeti üretir."""
    if not version_str:
        return ()
    s = str(version_str).strip().lstrip("vV")
    nums = re.findall(r"\d+", s)
    if not nums:
        return ()
    return tuple(int(x) for x in nums[:4])


def compare_versions(v1, v2):
    """Semantik sürüm karşılaştırması: v1 > v2 -> 1, v1 == v2 -> 0, v1 < v2 -> -1."""
    t1 = parse_version_tuple(v1)
    t2 = parse_version_tuple(v2)
    if not t1 and not t2:
        return 0
    max_len = max(len(t1), len(t2), 3)
    p1 = t1 + (0,) * (max_len - len(t1))
    p2 = t2 + (0,) * (max_len - len(t2))
    if p1 > p2:
        return 1
    if p1 < p2:
        return -1
    return 0


def is_update_available(installed_version, catalog_version):
    if not installed_version or not catalog_version:
        return False
    return compare_versions(catalog_version, installed_version) > 0


def _append_cache_buster(url):
    """Uzak katalog yenilemelerinde CDN/GitHub raw önbelleğini atlamak için ?t=<epoch> ekler."""
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}t={int(time.time())}"


def _dir_size_fast(path, max_files=6000):
    """Kütüphane klasörü boyutunu hızlıca hesaplar (çok büyük klasörlerde sınırlı tarama)."""
    if not path or not os.path.isdir(path):
        return 0, False
    total = 0
    count = 0
    truncated = False
    try:
        stack = [path]
        while stack:
            cur = stack.pop()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        count += 1
                        if count > max_files:
                            truncated = True
                            return total, truncated
                        try:
                            if entry.is_symlink():
                                continue
                            if entry.is_file(follow_symlinks=False):
                                total += entry.stat(follow_symlinks=False).st_size
                            elif entry.is_dir(follow_symlinks=False):
                                stack.append(entry.path)
                        except OSError:
                            pass
            except OSError:
                pass
    except Exception:
        pass
    return total, truncated


def _test_dir_writable(dir_path):
    """Dizinin oluşturulup yazılabilir olduğunu geçici dosya ile yan etkisiz doğrular."""
    if not dir_path:
        return False, "Yol tanımlı değil"
    existed = os.path.isdir(dir_path)
    try:
        os.makedirs(dir_path, exist_ok=True)
        probe = os.path.join(dir_path, f".revs_write_probe_{os.getpid()}_{secrets.token_hex(4)}.tmp")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        if not existed:
            try:
                os.rmdir(dir_path)
            except OSError:
                pass
        return True, ""
    except Exception as e:
        return False, str(e)


def _extract_json_object(raw_text):
    """stdout içinde gürültülü log satırları olsa bile son geçerli JSON nesnesini ayrıştırır."""
    if not raw_text:
        return None
    s = raw_text.strip()
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass

    starts = [m.start() for m in re.finditer(r"\{", s)]
    for start in reversed(starts):
        candidate = s[start:]
        last_end = candidate.rfind("}")
        if last_end == -1:
            continue
        snippet = candidate[: last_end + 1]
        try:
            obj = json.loads(snippet)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    return None


def _get_webview2_info():
    """Windows Registry üzerinden Microsoft Edge WebView2 Runtime kurulum ve sürüm bilgisi."""
    if sys.platform != "win32":
        return {"installed": True, "version": "non-windows"}
    try:
        import winreg

        guid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
        reg_paths = [
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}"),
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"),
            (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{guid}"),
        ]
        for hive, subkey in reg_paths:
            try:
                with winreg.OpenKey(hive, subkey) as k:
                    pv, _ = winreg.QueryValueEx(k, "pv")
                    pv_s = str(pv or "").strip()
                    if pv_s and pv_s != "0.0.0.0":
                        return {"installed": True, "version": pv_s}
            except OSError:
                continue
    except Exception:
        pass
    return {"installed": False, "version": ""}


def is_webview2_installed():
    return bool(_get_webview2_info().get("installed"))


def _read_uninstall_registry_entry(app_guid):
    """Inno Setup 6 Uninstall Registry kaydını (<GUID>_is1) okur."""
    if sys.platform != "win32" or not app_guid or not ALLOW_REGISTRY_FALLBACK:
        return None
    try:
        import winreg

        key_name = f"{app_guid}_is1"
        candidates = [
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{key_name}"),
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\{key_name}"),
            (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{key_name}"),
        ]
        for hive, subkey in candidates:
            try:
                with winreg.OpenKey(hive, subkey) as k:
                    def _q(name):
                        try:
                            val, _ = winreg.QueryValueEx(k, name)
                            return str(val or "").strip()
                        except OSError:
                            return ""

                    install_loc = _q("InstallLocation").rstrip("\\/")
                    display_ver = _q("DisplayVersion")
                    uninstall_str = _q("UninstallString").strip().strip('"')
                    quiet_uninstall = _q("QuietUninstallString")
                    display_name = _q("DisplayName")
                    if install_loc or uninstall_str or display_ver:
                        return {
                            "install_dir": install_loc,
                            "version": display_ver,
                            "uninstaller_path": uninstall_str,
                            "quiet_uninstall": quiet_uninstall,
                            "display_name": display_name,
                        }
            except OSError:
                continue
    except Exception:
        pass
    return None


def _probe_cli_version(exe_path, args, timeout=4.0):
    """CLI aracının sürüm bilgisini gizli pencerede hızlıca okur."""
    if not exe_path or not os.path.isfile(exe_path):
        return ""
    try:
        res = subprocess.run(
            [exe_path] + list(args),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        out = (res.stdout or res.stderr or "").strip()
        if not out:
            return ""
        first_line = out.splitlines()[0].strip()
        m_ff = re.search(r"version\s+([^\s]+)", first_line, re.IGNORECASE)
        if m_ff:
            return m_ff.group(1)
        return first_line[:64]
    except Exception:
        return ""


def _compute_sha256(file_path):
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(1024 * 256)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _download_file_with_progress(url, dest_path, progress_cb=None, cancel_event=None, timeout=60):
    """HTTP/HTTPS dosyasını akışlı indirir ve ilerleme geri çağrısı bildirir."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"RevsHub/{APP_VERSION} (Windows)",
            "Accept": "*/*",
        },
    )
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        total_hdr = resp.headers.get("Content-Length")
        total_bytes = int(total_hdr) if (total_hdr and total_hdr.isdigit()) else 0
        downloaded = 0
        last_report = 0.0
        with open(dest_path, "wb") as out:
            while True:
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError("İndirme kullanıcı tarafından iptal edildi.")
                chunk = resp.read(1024 * 128)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                now = time.time()
                if progress_cb and (now - last_report >= 0.15 or (total_bytes and downloaded >= total_bytes)):
                    pct = int(min(100, (downloaded * 100) / total_bytes)) if total_bytes > 0 else 0
                    progress_cb(downloaded, total_bytes, pct)
                    last_report = now
        if progress_cb:
            progress_cb(downloaded, total_bytes or downloaded, 100)
    return dest_path


def _run_elevated_and_wait(exe_path, params="", working_dir="", show_cmd=1):
    """Windows ShellExecuteExW(runas) ile UAC yükseltmeli süreç başlatır ve bitimini bekler."""
    if sys.platform != "win32":
        return False, -1, "UAC kurulumu yalnızca Windows ortamında desteklenir."
    try:
        import ctypes
        from ctypes import wintypes

        SEE_MASK_NOCLOSEPROCESS = 0x00000040
        INFINITE = 0xFFFFFFFF

        class SHELLEXECUTEINFOW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("fMask", wintypes.ULONG),
                ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR),
                ("lpFile", wintypes.LPCWSTR),
                ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR),
                ("nShow", ctypes.c_int),
                ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p),
                ("lpClass", wintypes.LPCWSTR),
                ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD),
                ("hIcon", wintypes.HANDLE),
                ("hProcess", wintypes.HANDLE),
            ]

        sei = SHELLEXECUTEINFOW()
        sei.cbSize = ctypes.sizeof(SHELLEXECUTEINFOW)
        sei.fMask = SEE_MASK_NOCLOSEPROCESS
        sei.hwnd = None
        sei.lpVerb = "runas"
        sei.lpFile = exe_path
        sei.lpParameters = params or ""
        sei.lpDirectory = working_dir or os.path.dirname(exe_path) or None
        sei.nShow = show_cmd

        shell32 = ctypes.windll.shell32
        kernel32 = ctypes.windll.kernel32
        ok = shell32.ShellExecuteExW(ctypes.byref(sei))
        if not ok:
            err_code = ctypes.get_last_error() or kernel32.GetLastError()
            if err_code == 1223:
                return False, 1223, "Yönetici izni (UAC) kullanıcı tarafından iptal edildi."
            return False, int(err_code), f"ShellExecuteExW başarısız (kod: {err_code})."

        exit_code = wintypes.DWORD(0)
        if sei.hProcess:
            try:
                kernel32.WaitForSingleObject(sei.hProcess, INFINITE)
                kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(exit_code))
            finally:
                kernel32.CloseHandle(sei.hProcess)
        return (exit_code.value == 0), int(exit_code.value), "" if exit_code.value == 0 else f"Kurulum/kaldırma çıkış kodu: {exit_code.value}"
    except Exception as e:
        return False, -1, f"Yükseltilmiş süreç başlatılamadı: {e}"


def _launch_elevated_detached(exe_path, params="", working_dir="", show_cmd=1):
    """Hub öz-güncelleme için UAC yükseltmeli kurulumu beklemeden başlatır."""
    if sys.platform != "win32":
        return False, "Öz-güncelleme yalnızca Windows ortamında desteklenir."
    try:
        import ctypes

        rc = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            exe_path,
            params or "",
            working_dir or os.path.dirname(exe_path) or None,
            show_cmd,
        )
        if rc <= 32:
            if rc == 5:
                return False, "Yönetici izni (UAC) reddedildi veya iptal edildi."
            return False, f"Kurulum başlatılamadı (ShellExecuteW kodu: {rc})."
        return True, ""
    except Exception as e:
        return False, f"Öz-güncelleme başlatılamadı: {e}"


# =============================================================================
# 3. AYARLAR & KATALOG (SCHEMA v2)
# =============================================================================

DEFAULT_SETTINGS = {
    "theme": "purple",
    "bg_style": "aurora",
    "language": "auto",
    "catalog_url": DEFAULT_CATALOG_URL,
    "silent_install_default": True,
}

THEME_BG_COLORS = {
    "oled": "#000000",
    "cyan": "#081018",
    "emerald": "#06120E",
    "purple": "#0C0A14",
}


def _get_windows_ui_lcid():
    """Windows kullanıcı arayüzü LCID değerini döndürür (testlerde mock'lanabilir)."""
    if sys.platform != "win32":
        return 0x0409
    try:
        import ctypes
        return int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    except Exception:
        return 0x0409


def resolve_effective_language(lang_pref):
    """'tr' veya 'en' ise doğrudan döndürür; 'auto' ise Windows UI dilini algılar (0x1F -> 'tr', diğerleri -> 'en')."""
    pref = str(lang_pref or "auto").strip().lower()
    if pref in ("tr", "en"):
        return pref
    lcid = _get_windows_ui_lcid()
    return "tr" if (int(lcid) & 0x3FF) == 0x1F else "en"


def write_ecosystem_language_pref(lang_pref):
    """Ortak ekosistem dil tercihini C:\\ProgramData\\Revs\\ecosystem_prefs.json dosyasına atomik yazar."""
    pref = str(lang_pref or "auto").strip().lower()
    if pref not in ("auto", "tr", "en"):
        pref = "auto"
    eff = resolve_effective_language(pref)
    payload = {
        "language": pref,
        "effective_language": eff,
        "updated_at": _now_iso(),
    }
    try:
        _safe_write_json(ECOSYSTEM_PREFS_FILE, payload)
        return True, payload
    except Exception:
        return False, payload


def load_settings():
    saved = _safe_read_json(SETTINGS_FILE, default={})
    if not isinstance(saved, dict):
        saved = {}
    cfg = copy.deepcopy(DEFAULT_SETTINGS)
    for k in DEFAULT_SETTINGS:
        if k in saved and saved[k] is not None:
            cfg[k] = saved[k]
    if cfg.get("theme") not in ("purple", "cyan", "oled", "emerald"):
        cfg["theme"] = "purple"
    if cfg.get("bg_style") not in ("aurora", "solid"):
        cfg["bg_style"] = "aurora"
    if str(cfg.get("language") or "auto").strip().lower() not in ("auto", "tr", "en"):
        cfg["language"] = "auto"
    else:
        cfg["language"] = str(cfg.get("language") or "auto").strip().lower()
    cfg["effective_language"] = resolve_effective_language(cfg["language"])
    # Eski sürümden boş catalog_url kalmışsa varsayılan resmi URL'yi koru
    if not str(cfg.get("catalog_url") or "").strip():
        cfg["catalog_url"] = DEFAULT_CATALOG_URL
    return cfg


def save_settings_dict(cfg):
    clean = load_settings()
    clean.pop("effective_language", None)
    lang_changed = False
    if isinstance(cfg, dict):
        if cfg.get("theme") in ("purple", "cyan", "oled", "emerald"):
            clean["theme"] = cfg["theme"]
        if cfg.get("bg_style") in ("aurora", "solid"):
            clean["bg_style"] = cfg["bg_style"]
        if "language" in cfg:
            lang_val = str(cfg.get("language") or "auto").strip().lower()
            if lang_val in ("auto", "tr", "en"):
                clean["language"] = lang_val
                lang_changed = True
        if "catalog_url" in cfg:
            val = str(cfg.get("catalog_url") or "").strip()
            clean["catalog_url"] = val or DEFAULT_CATALOG_URL
        if "silent_install_default" in cfg:
            clean["silent_install_default"] = bool(cfg["silent_install_default"])
    _safe_write_json(SETTINGS_FILE, clean)
    if lang_changed or not os.path.isfile(ECOSYSTEM_PREFS_FILE):
        write_ecosystem_language_pref(clean["language"])
    clean["effective_language"] = resolve_effective_language(clean["language"])
    return clean


def load_default_catalog():
    data = _safe_read_json(CATALOG_DEFAULT_FILE, default={"schema_version": 2, "hub": {}, "apps": []})
    if not isinstance(data, dict) or not isinstance(data.get("apps"), list):
        return {"schema_version": 2, "hub": {}, "apps": []}
    if not isinstance(data.get("hub"), dict):
        data["hub"] = {}
    return data


def _merge_catalogs(base_cat, remote_cat):
    """Gömülü varsayılan katalog ile uzak catalog.json (v2) verisini birleştirir."""
    merged = copy.deepcopy(base_cat)
    if not isinstance(remote_cat, dict):
        return merged

    if isinstance(remote_cat.get("hub"), dict):
        merged_hub = copy.deepcopy(merged.get("hub") or {})
        for k, v in remote_cat["hub"].items():
            if v is not None and v != "":
                merged_hub[k] = copy.deepcopy(v)
        merged["hub"] = merged_hub

    if isinstance(remote_cat.get("apps"), list):
        by_id = {app["id"]: idx for idx, app in enumerate(merged["apps"]) if isinstance(app, dict) and app.get("id")}
        for r_app in remote_cat["apps"]:
            if not isinstance(r_app, dict) or not r_app.get("id"):
                continue
            aid = r_app["id"]
            if aid in by_id:
                target = merged["apps"][by_id[aid]]
                for k, v in r_app.items():
                    if v is not None and v != "":
                        target[k] = copy.deepcopy(v)
            else:
                merged["apps"].append(copy.deepcopy(r_app))
                by_id[aid] = len(merged["apps"]) - 1

    if remote_cat.get("updated_at"):
        merged["updated_at"] = remote_cat["updated_at"]
    if remote_cat.get("schema_version"):
        merged["schema_version"] = remote_cat["schema_version"]
    return merged


# =============================================================================
# 4. REVS HUB BACKEND API (AppApi)
# =============================================================================

class AppApi:
    def __init__(self):
        self._main_window = None
        self._jobs = {}
        self._job_cancel_events = {}
        self._jobs_lock = threading.RLock()
        self._launch_lock = threading.Lock()
        self._last_launch_ts = {}
        self._lib_size_cache = {}
        self._tool_ver_cache = {}
        self._remote_catalog_cache = None
        self._remote_catalog_url = ""
        self._remote_catalog_at = 0.0
        self._remote_catalog_error = ""

    # -------------------------------------------------------------------------
    # Pencere Kontrolleri (Frameless WebView2)
    # -------------------------------------------------------------------------
    def minimize_window(self):
        if _MAIN_WIN is not None:
            try:
                _MAIN_WIN.minimize()
            except Exception:
                pass
        return {"success": True}

    def maximize_window(self):
        if _MAIN_WIN is not None:
            try:
                if hasattr(_MAIN_WIN, "maximize") and hasattr(_MAIN_WIN, "restore"):
                    if getattr(self, "_is_maximized", False):
                        _MAIN_WIN.restore()
                        self._is_maximized = False
                    else:
                        _MAIN_WIN.maximize()
                        self._is_maximized = True
                else:
                    _MAIN_WIN.toggle_fullscreen()
            except Exception:
                try:
                    _MAIN_WIN.toggle_fullscreen()
                except Exception:
                    pass
        return {"success": True}

    def close_window(self):
        force_app_shutdown()
        return {"success": True}

    def resize_and_move_main_window(self, x, y, width, height):
        if _MAIN_WIN is not None:
            try:
                w = max(960, int(width))
                h = max(640, int(height))
                _MAIN_WIN.resize(w, h)
                _MAIN_WIN.move(int(x), int(y))
                return {"success": True}
            except Exception:
                pass
        return {"success": False}

    def get_window_rect(self):
        if _MAIN_WIN is not None:
            try:
                return {
                    "x": int(getattr(_MAIN_WIN, "x", 0) or 0),
                    "y": int(getattr(_MAIN_WIN, "y", 0) or 0),
                    "width": int(getattr(_MAIN_WIN, "width", 1280) or 1280),
                    "height": int(getattr(_MAIN_WIN, "height", 800) or 800),
                }
            except Exception:
                pass
        return {"x": 0, "y": 0, "width": 1280, "height": 800}

    # -------------------------------------------------------------------------
    # Katalog & Ayarlar
    # -------------------------------------------------------------------------
    def _get_effective_catalog(self, force_remote=False, allow_network=True):
        base_cat = load_default_catalog()
        settings = load_settings()
        url = (settings.get("catalog_url") or "").strip()
        if not url or not re.match(r"^https?://", url, re.IGNORECASE):
            self._remote_catalog_cache = None
            self._remote_catalog_url = ""
            self._remote_catalog_error = ""
            return base_cat

        now = time.time()
        if (
            not force_remote
            and self._remote_catalog_cache is not None
            and self._remote_catalog_url == url
            and (now - self._remote_catalog_at) < 120
        ):
            return _merge_catalogs(base_cat, self._remote_catalog_cache)

        if not allow_network:
            if self._remote_catalog_cache is not None and self._remote_catalog_url == url:
                return _merge_catalogs(base_cat, self._remote_catalog_cache)
            return base_cat

        fetch_url = _append_cache_buster(url) if force_remote else url
        try:
            req = urllib.request.Request(
                fetch_url,
                headers={
                    "User-Agent": f"RevsHub/{APP_VERSION}",
                    "Accept": "application/json",
                    "Cache-Control": "no-cache",
                },
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                raw = resp.read().decode("utf-8-sig", errors="replace")
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and isinstance(parsed.get("apps"), list):
                self._remote_catalog_cache = parsed
                self._remote_catalog_url = url
                self._remote_catalog_at = now
                self._remote_catalog_error = ""
                return _merge_catalogs(base_cat, parsed)
            self._remote_catalog_error = "Uzak katalog JSON formatı geçersiz ('apps' listesi eksik)."
        except Exception as e:
            self._remote_catalog_error = str(e)
        return base_cat

    def refresh_catalog(self):
        cat = self._get_effective_catalog(force_remote=True, allow_network=True)
        return {
            "success": not bool(self._remote_catalog_error),
            "apps_count": len(cat.get("apps", [])),
            "remote_error": self._remote_catalog_error,
            "updated_at": cat.get("updated_at", ""),
            "hub_version": str((cat.get("hub") or {}).get("version") or APP_VERSION),
        }

    def get_settings(self):
        cfg = load_settings()
        cfg["remote_catalog_error"] = self._remote_catalog_error
        cfg["default_catalog_url"] = DEFAULT_CATALOG_URL
        return cfg

    def save_settings(self, payload):
        saved = save_settings_dict(payload or {})
        self._remote_catalog_at = 0.0
        return {"success": True, "settings": self.get_settings(), "saved": saved}

    def get_hub_info(self):
        return {
            "app_id": APP_ID,
            "name": APP_NAME,
            "version": APP_VERSION,
            "guid": APP_GUID,
            "installed_mode": IS_INSTALLED_MODE,
            "runtime_dir": os.path.abspath(RUNTIME_DIR),
            "config_dir": os.path.abspath(os.path.dirname(SETTINGS_FILE)),
            "settings_file": os.path.abspath(SETTINGS_FILE),
            "manifest_dir": os.path.abspath(MANIFEST_DIR),
            "shared_bin_dir": os.path.abspath(SHARED_BIN_DIR),
            "package_cache_dir": os.path.abspath(_get_package_cache_dir()),
            "catalog_url": load_settings().get("catalog_url", DEFAULT_CATALOG_URL),
            "python_version": sys.version.split()[0],
            "webview2": _get_webview2_info(),
        }

    # -------------------------------------------------------------------------
    # Evrensel Kurulum Kaynağı Çözümleme & Ekosistem Keşfi
    # -------------------------------------------------------------------------
    def resolve_installer_source(self, app_cfg):
        """
        Evrensel kurulum kaynağı:
        1) Doğrulanmış yerel paket önbelleği (SHA256 eşleşiyorsa)
        2) Uzak katalog download_url (HTTP/HTTPS + SHA256 doğrulama)
        """
        setup_name = str(app_cfg.get("setup_filename") or "").strip()
        expected_sha = str(app_cfg.get("sha256") or "").strip().lower()
        dl_url = str(app_cfg.get("download_url") or "").strip()
        cat_size = int(app_cfg.get("size_bytes") or 0)

        # 1. Doğrulanmış yerel önbellek paketi
        if setup_name and expected_sha:
            cached_path = os.path.join(_get_package_cache_dir(), setup_name)
            if os.path.isfile(cached_path):
                try:
                    if _compute_sha256(cached_path) == expected_sha:
                        sz = os.path.getsize(cached_path)
                        return {
                            "available": True,
                            "source_type": "cached",
                            "label": "Doğrulanmış Önbellek",
                            "path_or_url": os.path.abspath(cached_path),
                            "download_url": dl_url,
                            "sha256": expected_sha,
                            "size_bytes": sz,
                            "size_human": _format_bytes(sz),
                        }
                except Exception:
                    pass

        # 2. Uzak katalog indirme bağlantısı
        if dl_url and re.match(r"^https?://", dl_url, re.IGNORECASE):
            return {
                "available": True,
                "source_type": "remote",
                "label": "Resmi İndirme",
                "path_or_url": dl_url,
                "download_url": dl_url,
                "sha256": expected_sha,
                "size_bytes": cat_size,
                "size_human": _format_bytes(cat_size) if cat_size > 0 else "İndirilecek",
            }

        return {
            "available": False,
            "source_type": "none",
            "label": "Paket Kaynağı Yok",
            "path_or_url": "",
            "download_url": "",
            "sha256": "",
            "size_bytes": 0,
            "size_human": "",
        }

    def _get_health_cache(self):
        data = _safe_read_json(HEALTH_CACHE_FILE, default={})
        return data if isinstance(data, dict) else {}

    def _save_health_cache_entry(self, app_id, entry):
        cache = self._get_health_cache()
        cache[app_id] = entry
        try:
            _safe_write_json(HEALTH_CACHE_FILE, cache)
        except Exception:
            pass

    def _discover_single_app(self, app_cfg, health_cache, fast=False):
        app_id = app_cfg["id"]
        manifest_path = os.path.join(MANIFEST_DIR, f"{app_id}.json")
        manifest = _safe_read_json(manifest_path, default=None)
        if manifest is None:
            alt_manifest = str(app_cfg.get("manifest_path") or "").strip()
            if alt_manifest:
                # Test izolasyonu: önce MANIFEST_DIR'in üst Revs dizinindeki göreceli eşleniği dene
                try:
                    revs_root = os.path.dirname(os.path.abspath(MANIFEST_DIR))
                    norm_alt = alt_manifest.replace("/", "\\")
                    marker = "\\Revs\\"
                    idx = norm_alt.lower().find(marker.lower())
                    if idx != -1:
                        rel_tail = norm_alt[idx + len(marker):]
                        scoped_alt = os.path.join(revs_root, rel_tail)
                        manifest = _safe_read_json(scoped_alt, default=None)
                except Exception:
                    manifest = None
                if manifest is None and ALLOW_DEFAULT_DIR_FALLBACK:
                    manifest = _safe_read_json(alt_manifest, default=None)

        discovery_source = "none"
        installed = False
        installed_version = ""
        install_dir = app_cfg.get("default_install_dir", "")
        exe_name = app_cfg.get("exe_name", "")
        exe_path = os.path.join(install_dir, exe_name) if (install_dir and exe_name) else ""
        uninstaller_path = os.path.join(install_dir, "unins000.exe") if install_dir else ""
        silent_uninstall_args = "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART"
        data_dir = app_cfg.get("default_data_dir", "")
        library_dir = app_cfg.get("default_library_dir", "")
        installed_at = ""

        # 1. Öncelik: Manifest JSON
        if isinstance(manifest, dict) and manifest.get("id") == app_id:
            discovery_source = "manifest"
            installed_version = str(manifest.get("version") or "").strip()
            install_dir = str(manifest.get("install_dir") or install_dir).strip()
            manifest_exe_name = str(manifest.get("exe_name") or exe_name).strip()
            exe_path = str(manifest.get("exe_path") or (os.path.join(install_dir, manifest_exe_name) if (install_dir and manifest_exe_name) else "")).strip()
            uninstaller_path = str(manifest.get("uninstaller_path") or (os.path.join(install_dir, "unins000.exe") if install_dir else "")).strip()
            silent_uninstall_args = str(manifest.get("silent_uninstall_args") or silent_uninstall_args).strip()
            data_dir = str(manifest.get("data_dir") or data_dir).strip()
            library_dir = str(manifest.get("library_dir") or library_dir).strip()
            installed_at = str(manifest.get("installed_at") or "").strip()
            installed = True
        else:
            # 2. Yedek: Windows Uninstall Registry (<GUID>_is1)
            reg_entry = _read_uninstall_registry_entry(app_cfg.get("app_id_guid", ""))
            if reg_entry:
                discovery_source = "registry"
                installed_version = reg_entry.get("version", "")
                if reg_entry.get("install_dir"):
                    install_dir = reg_entry["install_dir"]
                    exe_path = os.path.join(install_dir, exe_name) if exe_name else ""
                if reg_entry.get("uninstaller_path"):
                    uninstaller_path = reg_entry["uninstaller_path"]
                elif install_dir:
                    uninstaller_path = os.path.join(install_dir, "unins000.exe")
                installed = True
            elif ALLOW_DEFAULT_DIR_FALLBACK and exe_path and os.path.isfile(exe_path):
                # 3. Yedek: Varsayılan Program Files\Revs\<App> yolu
                discovery_source = "default_dir"
                installed = True
                flag_p = os.path.join(install_dir, "installed_mode.flag")
                if os.path.isfile(flag_p):
                    try:
                        with open(flag_p, "r", encoding="utf-8", errors="replace") as f:
                            m = re.search(r"version\s*=\s*([^\r\n]+)", f.read())
                            if m:
                                installed_version = m.group(1).strip()
                    except Exception:
                        pass

        exe_exists = bool(installed and exe_path and os.path.isfile(exe_path))
        uninstaller_exists = bool(installed and uninstaller_path and os.path.isfile(uninstaller_path))

        data_dir_exists = bool(data_dir and os.path.isdir(data_dir))
        library_exists = bool(library_dir and os.path.isdir(library_dir))
        lib_bytes, lib_trunc = 0, False
        lib_size_human = "Yok"
        if library_exists:
            lib_key = os.path.normcase(os.path.abspath(library_dir))
            if fast:
                cached_lib = self._lib_size_cache.get(lib_key)
                if cached_lib is not None:
                    lib_bytes, lib_trunc = cached_lib
                    lib_size_human = _format_bytes(lib_bytes) + ("+" if lib_trunc else "")
                else:
                    lib_size_human = "Hesaplanıyor..."
            else:
                lib_bytes, lib_trunc = _dir_size_fast(library_dir)
                self._lib_size_cache[lib_key] = (lib_bytes, lib_trunc)
                lib_size_human = _format_bytes(lib_bytes) + ("+" if lib_trunc else "")

        setup_source = self.resolve_installer_source(app_cfg)
        catalog_version = str(app_cfg.get("version") or "").strip()
        update_avail = is_update_available(installed_version, catalog_version) if installed else False

        return {
            "id": app_id,
            "name": app_cfg.get("name", app_id),
            "tagline": app_cfg.get("tagline", ""),
            "tagline_en": app_cfg.get("tagline_en", ""),
            "icon": app_cfg.get("icon", "app"),
            "accent": app_cfg.get("accent", "#A855F7"),
            "app_id_guid": app_cfg.get("app_id_guid", ""),
            "setup_filename": app_cfg.get("setup_filename", ""),
            "requires_shared_bin": bool(app_cfg.get("requires_shared_bin", False)),
            "notes": str(app_cfg.get("notes") or "").strip(),
            "notes_en": str(app_cfg.get("notes_en") or "").strip(),
            "installed": installed,
            "discovery_source": discovery_source,
            "installed_version": installed_version,
            "catalog_version": catalog_version,
            "update_available": update_avail,
            "install_dir": install_dir,
            "exe_path": exe_path,
            "exe_exists": exe_exists,
            "uninstaller_path": uninstaller_path,
            "uninstaller_exists": uninstaller_exists,
            "silent_uninstall_args": silent_uninstall_args,
            "data_dir": data_dir,
            "data_dir_exists": data_dir_exists,
            "library_dir": library_dir,
            "library_exists": library_exists,
            "library_size_bytes": lib_bytes,
            "library_size_human": lib_size_human,
            "installed_at": installed_at,
            "setup_source": setup_source,
            "last_health_check": health_cache.get(app_id),
        }

    def get_ecosystem_status(self, fast=False):
        """Tüm katalog uygulamalarının keşif, sürüm, Hub öz-güncelleme, sağlık ve ortak motor özetini döndürür."""
        catalog = self._get_effective_catalog(force_remote=False, allow_network=(not fast))
        health_cache = self._get_health_cache()

        apps_out = []
        installed_count = 0
        healthy_count = 0
        degraded_count = 0
        broken_count = 0
        update_count = 0

        for app_cfg in catalog.get("apps", []):
            info = self._discover_single_app(app_cfg, health_cache, fast=fast)
            apps_out.append(info)
            if info["installed"]:
                installed_count += 1
            if info["update_available"]:
                update_count += 1
            hc = info.get("last_health_check")
            if isinstance(hc, dict):
                st = hc.get("status")
                if st == "healthy":
                    healthy_count += 1
                elif st == "degraded":
                    degraded_count += 1
                elif st == "broken":
                    broken_count += 1

        shared = self.get_shared_engine_status(fast=fast)
        tools = shared.get("tools", {})
        shared_ok = sum(1 for k in ("yt-dlp", "ffmpeg", "ffprobe") if tools.get(k, {}).get("installed"))

        hub_cfg = catalog.get("hub") if isinstance(catalog.get("hub"), dict) else {}
        hub_latest_version = str(hub_cfg.get("version") or APP_VERSION).strip()
        hub_update_available = is_update_available(APP_VERSION, hub_latest_version)

        return {
            "timestamp": _now_iso(),
            "fast": bool(fast),
            "apps": apps_out,
            "shared": shared,
            "hub_current_version": APP_VERSION,
            "hub_latest_version": hub_latest_version,
            "hub_update_available": hub_update_available,
            "hub_update_notes": str(hub_cfg.get("notes") or "").strip(),
            "hub_update_notes_en": str(hub_cfg.get("notes_en") or "").strip(),
            "hub_download_url": str(hub_cfg.get("download_url") or "").strip(),
            "hub_sha256": str(hub_cfg.get("sha256") or "").strip().lower(),
            "hub_size_bytes": int(hub_cfg.get("size_bytes") or 0),
            "summary": {
                "total_apps": len(apps_out),
                "installed_count": installed_count,
                "healthy_count": healthy_count,
                "degraded_count": degraded_count,
                "broken_count": broken_count,
                "update_count": update_count,
                "shared_ok_count": shared_ok,
                "shared_total_count": 3,
                "webview2_ok": bool(shared.get("webview2", {}).get("installed")),
                "programdata_writable": bool(shared.get("programdata", {}).get("writable")),
            },
            "remote_catalog_error": self._remote_catalog_error,
        }

    def get_boot_payload(self):
        """İlk karede anında (<50 ms) çizim için hızlı başlangıç veri paketi üretir."""
        settings = self.get_settings()
        return {
            "language": settings.get("language", "auto"),
            "effective_language": settings.get("effective_language", "tr"),
            "ecosystem": self.get_ecosystem_status(fast=True),
            "settings": settings,
            "hubInfo": self.get_hub_info(),
        }

    # -------------------------------------------------------------------------
    # Sağlık Denetimi (--health-check & Ortak Motorlar)
    # -------------------------------------------------------------------------
    def get_shared_engine_status(self, fast=False):
        """Shared\\bin (yt-dlp, ffmpeg, ffprobe), WebView2 Runtime ve ProgramData\\Revs iznini denetler."""
        bin_dir = os.path.abspath(SHARED_BIN_DIR)
        tool_specs = [
            ("yt-dlp", "yt-dlp.exe", ["--version"], True),
            ("ffmpeg", "ffmpeg.exe", ["-version"], True),
            ("ffprobe", "ffprobe.exe", ["-version"], False),
        ]
        tools = {}
        for key, filename, ver_args, updatable in tool_specs:
            fpath = os.path.join(bin_dir, filename)
            exists = os.path.isfile(fpath)
            size_b = 0
            version = ""
            if exists:
                try:
                    st = os.stat(fpath)
                    size_b = st.st_size
                    sig = (os.path.normcase(fpath), st.st_mtime, size_b)
                except OSError:
                    sig = None
                cached_v = self._tool_ver_cache.get(key)
                if sig is not None and cached_v is not None and cached_v[0] == sig:
                    version = cached_v[1]
                elif not fast:
                    version = _probe_cli_version(fpath, ver_args, timeout=3.5)
                    if sig is not None:
                        self._tool_ver_cache[key] = (sig, version)
            tools[key] = {
                "name": key,
                "filename": filename,
                "path": fpath,
                "installed": exists,
                "version": version or ("Kurulu" if exists else "Eksik"),
                "size_bytes": size_b,
                "size_human": _format_bytes(size_b) if exists else "—",
                "updatable": updatable,
            }

        wv2 = _get_webview2_info()
        pd_root = os.path.dirname(os.path.abspath(MANIFEST_DIR)) or REVS_PROGRAMDATA_ROOT
        pd_writable, pd_err = _test_dir_writable(pd_root)
        sb_writable, sb_err = _test_dir_writable(bin_dir) if os.path.isdir(bin_dir) else (False, "Klasör henüz oluşturulmadı")

        all_bins_ok = all(tools[k]["installed"] for k in ("yt-dlp", "ffmpeg", "ffprobe"))
        if all_bins_ok and wv2["installed"] and pd_writable:
            overall = "healthy"
        elif (not wv2["installed"]) or (not pd_writable):
            overall = "broken"
        else:
            overall = "degraded"

        return {
            "status": overall,
            "shared_bin_dir": bin_dir,
            "shared_bin_exists": os.path.isdir(bin_dir),
            "shared_bin_writable": sb_writable,
            "shared_bin_error": sb_err,
            "tools": tools,
            "webview2": wv2,
            "programdata": {
                "path": pd_root,
                "writable": pd_writable,
                "error": pd_err,
            },
            "checked_at": _now_iso(),
        }

    def run_app_health_check(self, app_id):
        """Kurulu uygulamanın --health-check CLI bayrağını gizli pencerede (15 sn zaman aşımı) çalıştırır."""
        eco = self.get_ecosystem_status(fast=True)
        target = next((a for a in eco["apps"] if a["id"] == app_id), None)
        if not target:
            return {"success": False, "error": f"Uygulama bulunamadı: {app_id}"}

        if not target["exe_exists"]:
            result = {
                "app_id": app_id,
                "status": "broken",
                "mode": "none",
                "elapsed_ms": 0,
                "issues": ["Uygulama henüz kurulu değil."],
                "payload": None,
                "checked_at": _now_iso(),
            }
            self._save_health_cache_entry(app_id, result)
            return {"success": True, "result": result}

        t0 = time.perf_counter()
        issues = []
        status = "broken"
        payload = None
        returncode = -1
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"

        try:
            proc = subprocess.run(
                [target["exe_path"], "--health-check"],
                cwd=target["install_dir"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                creationflags=CREATE_NO_WINDOW,
                env=env,
            )
            returncode = proc.returncode
            raw_stderr = (proc.stderr or "").strip()
            payload = _extract_json_object(proc.stdout or "")
            if payload is None:
                issues.append("Geçerli --health-check JSON çıktısı alınamadı.")
                if raw_stderr:
                    issues.append(raw_stderr[:300])
                status = "broken"
            else:
                st = str(payload.get("status") or "").lower().strip()
                if st in ("healthy", "degraded", "broken"):
                    status = st
                else:
                    status = "healthy" if returncode == 0 else "broken"
                raw_issues = payload.get("issues")
                if isinstance(raw_issues, list):
                    issues = [str(x) for x in raw_issues]
        except subprocess.TimeoutExpired:
            issues.append("Sağlık denetimi zaman aşımına uğradı (15 sn).")
            status = "broken"
        except Exception as e:
            issues.append(f"Sağlık denetimi çalıştırılamadı: {e}")
            status = "broken"

        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        result = {
            "app_id": app_id,
            "status": status,
            "mode": "installed",
            "elapsed_ms": elapsed_ms,
            "returncode": returncode,
            "issues": issues,
            "payload": payload,
            "checked_at": _now_iso(),
        }
        self._save_health_cache_entry(app_id, result)
        return {"success": True, "result": result}

    def run_all_health_checks(self):
        """Katalogdaki tüm uygulamaları ve ortak motorları tarar."""
        catalog = self._get_effective_catalog(force_remote=False, allow_network=False)
        results = {}
        for app_cfg in catalog.get("apps", []):
            aid = app_cfg["id"]
            res = self.run_app_health_check(aid)
            results[aid] = res.get("result")
        shared = self.get_shared_engine_status(fast=False)
        return {
            "success": True,
            "results": results,
            "shared": shared,
            "ecosystem": self.get_ecosystem_status(fast=False),
        }

    def run_self_health_check(self):
        """Revs Hub'ın kendi sağlık denetimini döndürür."""
        t0 = time.perf_counter()
        payload = compute_self_health_payload()
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        return {"success": True, "elapsed_ms": elapsed_ms, "payload": payload}

    # -------------------------------------------------------------------------
    # Arka Plan İş Yöneticisi (Kurulum, Kaldırma, Ortak Motor, Öz-Güncelleme)
    # -------------------------------------------------------------------------
    def _create_job(self, kind, app_id, title, meta=None):
        job_id = f"job_{int(time.time() * 1000)}_{secrets.token_hex(3)}"
        now = time.time()
        job = {
            "job_id": job_id,
            "kind": kind,  # "install" | "uninstall" | "shared_update" | "self_update"
            "app_id": app_id,
            "title": title,
            "status": "running",  # "running" | "passed" | "failed" | "cancelled"
            "progress_pct": 0,
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "stage": "Başlatılıyor...",
            "summary": "",
            "error": "",
            "returncode": None,
            "started_at": _now_iso(),
            "finished_at": "",
            "started_ts": now,
            "elapsed_sec": 0.0,
            "lines": [],
            "meta": meta or {},
        }
        with self._jobs_lock:
            self._jobs[job_id] = job
            self._job_cancel_events[job_id] = threading.Event()
        return job_id

    def _append_job_line(self, job_id, line):
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job["lines"].append(str(line).rstrip("\r\n"))
            if len(job["lines"]) > 1000:
                job["lines"] = job["lines"][-800:]

    def _update_job(self, job_id, **kwargs):
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job.update(kwargs)
            job["elapsed_sec"] = round(max(0.0, time.time() - job["started_ts"]), 2)

    def _finish_job(self, job_id, status, summary="", error="", returncode=None):
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job["status"] = status
            if summary:
                job["summary"] = summary
            if error:
                job["error"] = error
            if returncode is not None:
                job["returncode"] = returncode
            job["finished_at"] = _now_iso()
            job["elapsed_sec"] = round(max(0.0, time.time() - job["started_ts"]), 2)
            if status == "passed":
                job["progress_pct"] = 100

    def get_job_status(self, job_id, since=0):
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if not job:
                return {"success": False, "error": f"İş bulunamadı: {job_id}"}
            if job["status"] == "running":
                job["elapsed_sec"] = round(max(0.0, time.time() - job["started_ts"]), 2)
            total_lines = len(job["lines"])
            start_idx = max(0, int(since or 0))
            new_lines = job["lines"][start_idx:]
            return {
                "success": True,
                "job": {
                    "job_id": job["job_id"],
                    "kind": job["kind"],
                    "app_id": job["app_id"],
                    "title": job["title"],
                    "status": job["status"],
                    "progress_pct": job["progress_pct"],
                    "downloaded_bytes": job["downloaded_bytes"],
                    "total_bytes": job["total_bytes"],
                    "stage": job["stage"],
                    "summary": job["summary"],
                    "error": job["error"],
                    "returncode": job["returncode"],
                    "started_at": job["started_at"],
                    "finished_at": job["finished_at"],
                    "elapsed_sec": job["elapsed_sec"],
                    "total_lines": total_lines,
                    "next_since": total_lines,
                    "lines": new_lines,
                    "meta": job["meta"],
                },
            }

    def cancel_job(self, job_id):
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if not job:
                return {"success": False, "error": f"İş bulunamadı: {job_id}"}
            ev = self._job_cancel_events.get(job_id)
            if ev:
                ev.set()
        self._append_job_line(job_id, "[REVS HUB] İşlem kullanıcı tarafından iptal edildi.")
        self._finish_job(job_id, status="cancelled", summary="İPTAL EDİLDİ", error="Kullanıcı tarafından iptal edildi.")
        return {"success": True, "job_id": job_id}

    # -------------------------------------------------------------------------
    # Ortak Motor İndirme / Güncelleme (yt-dlp, FFmpeg)
    # -------------------------------------------------------------------------
    def update_shared_tool(self, tool_name):
        tname = str(tool_name or "").strip().lower()
        if tname not in ("yt-dlp", "ffmpeg"):
            return {"success": False, "error": f"Desteklenmeyen ortak araç: {tool_name}"}

        job_id = self._create_job("shared_update", "shared", f"{tname} İndir / Güncelle", meta={"tool": tname})
        cancel_ev = self._job_cancel_events[job_id]

        def _worker():
            tmp_dir = tempfile.mkdtemp(prefix=f"revs_shared_{tname}_")
            try:
                bin_dir = os.path.abspath(SHARED_BIN_DIR)
                staged_files = []

                def _on_prog(dl, tot, pct):
                    self._update_job(
                        job_id,
                        downloaded_bytes=dl,
                        total_bytes=tot,
                        progress_pct=min(90, int(pct * 0.85)),
                        stage=f"İndiriliyor... {_format_bytes(dl)}" + (f" / {_format_bytes(tot)}" if tot else ""),
                    )

                if tname == "yt-dlp":
                    self._append_job_line(job_id, f"[1/2] yt-dlp indiriliyor: {YTDLP_DOWNLOAD_URL}")
                    dst_tmp = os.path.join(tmp_dir, "yt-dlp.exe")
                    _download_file_with_progress(YTDLP_DOWNLOAD_URL, dst_tmp, _on_prog, cancel_ev)
                    staged_files.append((dst_tmp, "yt-dlp.exe"))
                else:
                    self._append_job_line(job_id, f"[1/3] FFmpeg Essentials indiriliyor: {FFMPEG_DOWNLOAD_URL}")
                    zip_tmp = os.path.join(tmp_dir, "ffmpeg-release-essentials.zip")
                    _download_file_with_progress(FFMPEG_DOWNLOAD_URL, zip_tmp, _on_prog, cancel_ev)
                    self._update_job(job_id, progress_pct=88, stage="Arşiv açılıyor (ffmpeg.exe, ffprobe.exe)...")
                    with zipfile.ZipFile(zip_tmp, "r") as zf:
                        for member in zf.infolist():
                            base = os.path.basename(member.filename).lower()
                            if base in ("ffmpeg.exe", "ffprobe.exe") and not member.is_dir():
                                out_f = os.path.join(tmp_dir, base)
                                with zf.open(member, "r") as src_f, open(out_f, "wb") as dst_f:
                                    shutil.copyfileobj(src_f, dst_f)
                                staged_files.append((out_f, base))
                    if len(staged_files) < 2:
                        raise RuntimeError("FFmpeg arşivinde ffmpeg.exe veya ffprobe.exe bulunamadı.")

                self._update_job(job_id, progress_pct=93, stage=f"Hedefe kopyalanıyor: {bin_dir}")

                try:
                    os.makedirs(bin_dir, exist_ok=True)
                    for src_p, fname in staged_files:
                        shutil.copy2(src_p, os.path.join(bin_dir, fname))
                except PermissionError:
                    self._update_job(job_id, stage="Yönetici (UAC) onayı bekleniyor...")
                    ps_lines = [f"New-Item -ItemType Directory -Force -Path '{bin_dir}' | Out-Null"]
                    for src_p, fname in staged_files:
                        dst_p = os.path.join(bin_dir, fname)
                        ps_lines.append(f"Copy-Item -LiteralPath '{src_p}' -Destination '{dst_p}' -Force")
                    ps_script = "; ".join(ps_lines)
                    ok, code, err = _run_elevated_and_wait(
                        "powershell.exe",
                        f'-NoProfile -ExecutionPolicy Bypass -Command "{ps_script}"',
                        working_dir=tmp_dir,
                        show_cmd=0,
                    )
                    if not ok:
                        raise PermissionError(f"Shared\\bin klasörüne yazmak için Yönetici yetkisi gerekli. {err}")

                self._tool_ver_cache.pop(tname, None)
                if tname == "ffmpeg":
                    self._tool_ver_cache.pop("ffprobe", None)
                self._finish_job(job_id, "passed", summary=f"{tname} GÜNCELLENDİ")
            except Exception as e:
                if cancel_ev.is_set():
                    self._finish_job(job_id, "cancelled", summary="İPTAL EDİLDİ", error=str(e))
                else:
                    self._finish_job(job_id, "failed", summary="HATA", error=str(e))
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)

        threading.Thread(target=_worker, daemon=True).start()
        return {"success": True, "job_id": job_id}

    # -------------------------------------------------------------------------
    # Başlatma, Kurulum / Güncelleme, Öz-Güncelleme, Kaldırma & Klasör Açma
    # -------------------------------------------------------------------------
    def launch_app(self, app_id):
        """Kurulu uygulamanın .exe dosyasını bağımsız süreç olarak başlatır (2 sn debounce korumalı)."""
        now_m = time.monotonic()
        with self._launch_lock:
            last_m = self._last_launch_ts.get(app_id, 0.0)
            if last_m > 0.0 and (now_m - last_m) < 2.0:
                return {"success": True, "debounced": True}
            self._last_launch_ts[app_id] = now_m

        eco = self.get_ecosystem_status(fast=True)
        target = next((a for a in eco["apps"] if a["id"] == app_id), None)
        if not target:
            with self._launch_lock:
                self._last_launch_ts.pop(app_id, None)
            return {"success": False, "error": f"Uygulama bulunamadı: {app_id}"}
        if not target["exe_exists"]:
            with self._launch_lock:
                self._last_launch_ts.pop(app_id, None)
            return {"success": False, "error": f"{target['name']} kurulu değil veya çalıştırılabilir dosya eksik."}

        try:
            subprocess.Popen(
                [target["exe_path"]],
                cwd=target["install_dir"],
                creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
                close_fds=True,
            )
            return {"success": True, "exe_path": target["exe_path"]}
        except Exception as e:
            with self._launch_lock:
                self._last_launch_ts.pop(app_id, None)
            return {"success": False, "error": f"Uygulama başlatılamadı: {e}"}

    def install_or_update_app(self, app_id, silent=True):
        """Doğrulanmış önbellek veya uzak katalog URL'sinden (SHA256 doğrulamalı) kurulum başlatır."""
        catalog = self._get_effective_catalog(force_remote=False, allow_network=True)
        app_cfg = next((a for a in catalog.get("apps", []) if a["id"] == app_id), None)
        if not app_cfg:
            return {"success": False, "error": f"Katalogda uygulama bulunamadı: {app_id}"}

        src = self.resolve_installer_source(app_cfg)
        if not src.get("available"):
            return {
                "success": False,
                "error": f"{app_cfg['name']} için geçerli bir indirme bağlantısı bulunamadı. Ayarlar'dan kataloğu yenileyin.",
            }

        job_id = self._create_job(
            "install",
            app_id,
            f"{app_cfg['name']} Kurulumu",
            meta={"app_name": app_cfg["name"], "silent": bool(silent), "source": src},
        )
        cancel_ev = self._job_cancel_events[job_id]

        def _worker():
            tmp_dir = None
            try:
                setup_name = app_cfg.get("setup_filename") or f"{app_id}_Setup.exe"
                expected_sha = (src.get("sha256") or "").strip().lower()
                setup_path = src["path_or_url"]

                if src["source_type"] == "remote":
                    tmp_dir = tempfile.mkdtemp(prefix=f"revs_dl_{app_id}_")
                    setup_path = os.path.join(tmp_dir, setup_name)

                    def _on_prog(dl, tot, pct):
                        self._update_job(
                            job_id,
                            downloaded_bytes=dl,
                            total_bytes=tot,
                            progress_pct=min(75, int(pct * 0.75)),
                            stage=f"İndiriliyor... {_format_bytes(dl)}" + (f" / {_format_bytes(tot)}" if tot else ""),
                        )

                    _download_file_with_progress(src["path_or_url"], setup_path, _on_prog, cancel_ev)

                    if expected_sha:
                        self._update_job(job_id, progress_pct=78, stage="SHA256 bütünlüğü doğrulanıyor...")
                        actual_sha = _compute_sha256(setup_path)
                        if actual_sha != expected_sha:
                            raise RuntimeError(
                                f"SHA256 doğrulaması başarısız! Beklenen: {expected_sha[:16]}..., Gelen: {actual_sha[:16]}..."
                            )
                        # Doğrulanan paketi yerel önbelleğe sakla
                        try:
                            cache_dir = _get_package_cache_dir()
                            os.makedirs(cache_dir, exist_ok=True)
                            shutil.copy2(setup_path, os.path.join(cache_dir, setup_name))
                        except Exception:
                            pass
                elif expected_sha:
                    self._update_job(job_id, progress_pct=78, stage="Önbellek SHA256 doğrulanıyor...")
                    if _compute_sha256(setup_path) != expected_sha:
                        raise RuntimeError("Önbellekteki kurulum paketinin SHA256 doğrulaması başarısız!")

                args = "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART" if silent else ""
                mode_label = "Sessiz Kurulum" if silent else "Etkileşimli Kurulum"
                self._update_job(job_id, progress_pct=85, stage=f"{mode_label} başlatılıyor (UAC onayı)...")

                ok, code, err = _run_elevated_and_wait(setup_path, args, working_dir=os.path.dirname(setup_path), show_cmd=1)
                if not ok:
                    raise RuntimeError(err or f"Kurulum tamamlanamadı (kod: {code}).")

                self._finish_job(job_id, "passed", summary="KURULDU", returncode=code)
            except Exception as e:
                if cancel_ev.is_set():
                    self._finish_job(job_id, "cancelled", summary="İPTAL EDİLDİ", error=str(e))
                else:
                    self._finish_job(job_id, "failed", summary="KURULUM HATASI", error=str(e))
            finally:
                if tmp_dir:
                    shutil.rmtree(tmp_dir, ignore_errors=True)

        threading.Thread(target=_worker, daemon=True).start()
        return {"success": True, "job_id": job_id, "source": src}

    def _trigger_self_shutdown(self):
        """Öz-güncelleme kurulumu başladıktan sonra mevcut Hub sürecini temizce kapatır."""
        threading.Timer(0.6, force_app_shutdown).start()

    def update_self(self):
        """
        Revs Hub öz-güncelleme:
        Uzak katalogdaki hub.download_url üzerinden Revs_Hub_Setup.exe indirir,
        SHA256 doğrulamasını yapar ve sessiz kurulum + otomatik yeniden başlatma ile çalıştırıp Hub'ı kapatır.
        """
        catalog = self._get_effective_catalog(force_remote=False, allow_network=True)
        hub_cfg = catalog.get("hub") if isinstance(catalog.get("hub"), dict) else {}
        dl_url = str(hub_cfg.get("download_url") or "").strip()
        expected_sha = str(hub_cfg.get("sha256") or "").strip().lower()
        target_ver = str(hub_cfg.get("version") or "").strip()
        setup_name = str(hub_cfg.get("setup_filename") or "Revs_Hub_Setup.exe").strip()

        if not dl_url or not re.match(r"^https?://", dl_url, re.IGNORECASE):
            return {"success": False, "error": "Revs Hub için geçerli indirme bağlantısı bulunamadı."}

        job_id = self._create_job(
            "self_update",
            APP_ID,
            f"Revs Hub v{target_ver or APP_VERSION} Güncellemesi",
            meta={"version": target_ver, "download_url": dl_url},
        )
        cancel_ev = self._job_cancel_events[job_id]

        def _worker():
            try:
                tmp_dir = tempfile.mkdtemp(prefix="revs_hub_selfupdate_")
                setup_path = os.path.join(tmp_dir, setup_name)

                def _on_prog(dl, tot, pct):
                    self._update_job(
                        job_id,
                        downloaded_bytes=dl,
                        total_bytes=tot,
                        progress_pct=min(80, int(pct * 0.80)),
                        stage=f"Revs Hub indiriliyor... {_format_bytes(dl)}" + (f" / {_format_bytes(tot)}" if tot else ""),
                    )

                _download_file_with_progress(dl_url, setup_path, _on_prog, cancel_ev)

                if expected_sha:
                    self._update_job(job_id, progress_pct=86, stage="SHA256 bütünlüğü doğrulanıyor...")
                    actual_sha = _compute_sha256(setup_path)
                    if actual_sha != expected_sha:
                        shutil.rmtree(tmp_dir, ignore_errors=True)
                        raise RuntimeError(
                            f"Revs Hub SHA256 doğrulaması başarısız! Beklenen: {expected_sha[:16]}..., Gelen: {actual_sha[:16]}..."
                        )

                self._update_job(job_id, progress_pct=94, stage="Kurulum başlatılıyor (Hub yeniden başlayacak)...")
                ok, err = _launch_elevated_detached(
                    setup_path,
                    SELF_UPDATE_INNO_ARGS,
                    working_dir=tmp_dir,
                    show_cmd=1,
                )
                if not ok:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    raise RuntimeError(err or "Öz-güncelleme kurulumu başlatılamadı.")

                self._finish_job(job_id, "passed", summary="GÜNCELLENİYOR")
                self._trigger_self_shutdown()
            except Exception as e:
                if cancel_ev.is_set():
                    self._finish_job(job_id, "cancelled", summary="İPTAL EDİLDİ", error=str(e))
                else:
                    self._finish_job(job_id, "failed", summary="GÜNCELLEME HATASI", error=str(e))

        threading.Thread(target=_worker, daemon=True).start()
        return {"success": True, "job_id": job_id}

    def uninstall_app(self, app_id, silent=False):
        """Manifestteki uninstaller_path (unins000.exe) üzerinden kaldırmayı başlatır."""
        eco = self.get_ecosystem_status(fast=True)
        target = next((a for a in eco["apps"] if a["id"] == app_id), None)
        if not target:
            return {"success": False, "error": f"Uygulama bulunamadı: {app_id}"}
        if not target["uninstaller_exists"]:
            return {
                "success": False,
                "error": f"{target['name']} için kaldırıcı (unins000.exe) bulunamadı: {target['uninstaller_path']}",
            }

        job_id = self._create_job(
            "uninstall",
            app_id,
            f"{target['name']} Kaldırılıyor",
            meta={"app_name": target["name"], "silent": bool(silent)},
        )

        def _worker():
            try:
                uninst = target["uninstaller_path"]
                args = (target.get("silent_uninstall_args") or "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART") if silent else ""
                self._update_job(job_id, progress_pct=40, stage="Kaldırma işlemi çalışıyor (UAC onayı)...")
                ok, code, err = _run_elevated_and_wait(uninst, args, working_dir=os.path.dirname(uninst), show_cmd=1)
                if not ok:
                    raise RuntimeError(err or f"Kaldırma başarısız (kod: {code}).")
                self._finish_job(job_id, "passed", summary="KALDIRILDI", returncode=code)
            except Exception as e:
                self._finish_job(job_id, "failed", summary="KALDIRMA HATASI", error=str(e))

        threading.Thread(target=_worker, daemon=True).start()
        return {"success": True, "job_id": job_id}

    def open_app_folder(self, app_id, kind="install"):
        """Uygulamaya ait klasörü (install | data | library | shared_bin | hub_data) Explorer'da açar."""
        kind_s = str(kind or "install").strip().lower()
        target_path = ""
        if kind_s == "shared_bin":
            target_path = os.path.abspath(SHARED_BIN_DIR)
        elif kind_s == "hub_data":
            target_path = os.path.abspath(os.path.dirname(SETTINGS_FILE))
        elif kind_s == "manifests":
            target_path = os.path.abspath(MANIFEST_DIR)
        else:
            eco = self.get_ecosystem_status(fast=True)
            app_info = next((a for a in eco["apps"] if a["id"] == app_id), None)
            if not app_info:
                return {"success": False, "error": f"Uygulama bulunamadı: {app_id}"}
            mapping = {
                "install": app_info.get("install_dir", ""),
                "data": app_info.get("data_dir", ""),
                "library": app_info.get("library_dir", ""),
            }
            target_path = mapping.get(kind_s, "")

        if not target_path or not os.path.isdir(target_path):
            return {"success": False, "error": f"Klasör mevcut değil: {target_path or '(tanımsız)'}"}

        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer.exe", os.path.normpath(target_path)], close_fds=True)
            else:
                subprocess.Popen(["xdg-open", target_path], close_fds=True)
            return {"success": True, "path": target_path}
        except Exception as e:
            return {"success": False, "error": f"Klasör açılamadı: {e}"}


# =============================================================================
# 5. YEREL HTTP SUNUCUSU (Statik Arayüz + İsteğe Bağlı /api Köprüsü)
# =============================================================================

_ALLOWED_HTTP_API_METHODS = {
    "get_ecosystem_status",
    "get_shared_engine_status",
    "run_app_health_check",
    "run_all_health_checks",
    "run_self_health_check",
    "update_shared_tool",
    "launch_app",
    "install_or_update_app",
    "update_self",
    "uninstall_app",
    "open_app_folder",
    "get_job_status",
    "cancel_job",
    "get_settings",
    "save_settings",
    "refresh_catalog",
    "get_hub_info",
    "minimize_window",
    "maximize_window",
    "close_window",
    "resize_and_move_main_window",
    "get_window_rect",
}

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}


class _ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        pass


class _HubHTTPHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        rel_path = urllib.parse.unquote(parsed.path).lstrip("/")
        if not rel_path:
            rel_path = "index.html"

        web_root = os.path.abspath(WEB_DIR)
        cand = os.path.abspath(os.path.join(web_root, rel_path))
        if not os.path.normcase(cand).startswith(os.path.normcase(web_root)):
            self.send_error(403)
            return

        if not os.path.isfile(cand):
            if rel_path in ("app_icon.png", "app_icon.ico"):
                alt = os.path.join(RESOURCE_DIR, rel_path)
                if os.path.isfile(alt):
                    cand = alt
                else:
                    self.send_error(404)
                    return
            else:
                self.send_error(404)
                return

        ext = os.path.splitext(cand)[1].lower()
        ctype = _CONTENT_TYPES.get(ext, "application/octet-stream")
        try:
            if rel_path.lower() == "index.html":
                with open(cand, "r", encoding="utf-8") as f:
                    html_txt = f.read()
                cfg = load_settings()
                theme = cfg.get("theme", "purple")
                bg_style = cfg.get("bg_style", "aurora")
                eff_lang = cfg.get("effective_language", "tr")
                html_txt = re.sub(r'<html\s+lang="[^"]*"', f'<html lang="{eff_lang}"', html_txt, count=1)
                html_txt = re.sub(r'data-theme="[^"]*"', f'data-theme="{theme}"', html_txt, count=1)
                html_txt = re.sub(r'data-bg-style="[^"]*"', f'data-bg-style="{bg_style}"', html_txt, count=1)

                boot_payload = {}
                try:
                    if _API_INSTANCE is not None:
                        boot_payload = _API_INSTANCE.get_boot_payload()
                except Exception:
                    boot_payload = {}

                token_js = json.dumps(_LOCAL_SESSION_TOKEN)
                boot_js = json.dumps(boot_payload, ensure_ascii=False).replace("</", "<\\/")
                inject_script = (
                    f"<script>window.__REVS_TOKEN__={token_js};"
                    f"window.__REVS_BOOT__={boot_js};</script>\n</head>"
                )
                if "</head>" in html_txt:
                    html_txt = html_txt.replace("</head>", inject_script, 1)

                data = html_txt.encode("utf-8")
                cache_hdr = "no-store"
            else:
                with open(cand, "rb") as f:
                    data = f.read()
                cache_hdr = "no-cache"

            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache_hdr)
            self.end_headers()
            self.wfile.write(data)
        except Exception:
            self.send_error(500)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            self.send_error(404)
            return

        token = self.headers.get("X-Revs-Token", "")
        if token != _LOCAL_SESSION_TOKEN:
            self._send_json(403, {"success": False, "error": "Yetkisiz yerel API isteği."})
            return

        method_name = parsed.path[len("/api/"):].strip("/")
        if method_name not in _ALLOWED_HTTP_API_METHODS or _API_INSTANCE is None:
            self._send_json(404, {"success": False, "error": f"Bilinmeyen API yöntemi: {method_name}"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            body = {}

        fn = getattr(_API_INSTANCE, method_name)
        try:
            if isinstance(body, dict) and "args" in body and isinstance(body["args"], list):
                res = fn(*body["args"])
            elif isinstance(body, dict) and body:
                res = fn(**body)
            else:
                res = fn()
            self._send_json(200, res)
        except Exception as e:
            self._send_json(500, {"success": False, "error": str(e)})


def start_local_server(api_instance=None):
    global _LOCAL_HTTP_SERVER, _SERVER_PORT, _API_INSTANCE
    if api_instance is not None:
        _API_INSTANCE = api_instance
    elif _API_INSTANCE is None:
        _API_INSTANCE = AppApi()

    if _LOCAL_HTTP_SERVER is not None and _SERVER_PORT > 0:
        return _SERVER_PORT

    server = _ThreadingHTTPServer(("127.0.0.1", 0), _HubHTTPHandler)
    _LOCAL_HTTP_SERVER = server
    _SERVER_PORT = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return _SERVER_PORT


def stop_local_server():
    global _LOCAL_HTTP_SERVER, _SERVER_PORT
    if _LOCAL_HTTP_SERVER is not None:
        try:
            _LOCAL_HTTP_SERVER.shutdown()
            _LOCAL_HTTP_SERVER.server_close()
        except Exception:
            pass
    _LOCAL_HTTP_SERVER = None
    _SERVER_PORT = 0


def force_app_shutdown(*args):
    global _SHUTTING_DOWN, _MAIN_WIN
    if _SHUTTING_DOWN:
        return
    _SHUTTING_DOWN = True
    try:
        if _API_INSTANCE is not None:
            with _API_INSTANCE._jobs_lock:
                running_ids = [
                    jid for jid, j in _API_INSTANCE._jobs.items() if j.get("status") == "running"
                ]
            for jid in running_ids:
                try:
                    _API_INSTANCE.cancel_job(jid)
                except Exception:
                    pass
    except Exception:
        pass
    try:
        stop_local_server()
    except Exception:
        pass
    try:
        if _MAIN_WIN is not None:
            win = _MAIN_WIN
            _MAIN_WIN = None
            win.destroy()
    except Exception:
        pass


# =============================================================================
# 6. STANDART --health-check CLI
# =============================================================================

def compute_self_health_payload():
    """Revs Hub'ın kendi standart JSON sağlık raporunu oluşturur."""
    issues = []
    data_dir = os.path.abspath(os.path.dirname(SETTINGS_FILE))
    data_dir_writable, write_err = _test_dir_writable(data_dir)
    if not data_dir_writable:
        issues.append(f"data_dir_not_writable: {write_err}")

    webview2_ok = bool(is_webview2_installed() and webview is not None)
    web_assets_ok = os.path.isfile(os.path.join(WEB_DIR, "index.html"))
    catalog = load_default_catalog()
    managed_apps_count = len(catalog.get("apps", []))

    installed_manifests = 0
    try:
        if os.path.isdir(MANIFEST_DIR):
            installed_manifests = len([f for f in os.listdir(MANIFEST_DIR) if f.lower().endswith(".json")])
    except Exception:
        pass

    if not web_assets_ok:
        issues.append("web_assets_missing")
    if not webview2_ok:
        issues.append("webview2_or_pywebview_missing")

    critical_fail = (not data_dir_writable) or (not webview2_ok) or (not web_assets_ok)
    if critical_fail:
        status = "broken"
    elif issues:
        status = "degraded"
    else:
        status = "healthy"

    exe_path = os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__)
    return {
        "app_id": APP_ID,
        "name": APP_NAME,
        "version": APP_VERSION,
        "exe_path": exe_path,
        "data_dir": data_dir,
        "data_dir_writable": data_dir_writable,
        "manifest_dir": os.path.abspath(MANIFEST_DIR),
        "shared_bin_dir": os.path.abspath(SHARED_BIN_DIR),
        "webview2_ok": webview2_ok,
        "web_assets_ok": web_assets_ok,
        "managed_apps_count": managed_apps_count,
        "installed_manifests_count": installed_manifests,
        "status": status,
        "issues": issues,
    }


def run_health_check():
    """GUI açmadan hızlı (<1 sn) standart JSON sağlık raporu üretir."""
    payload = compute_self_health_payload()
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    return 1 if payload.get("status") == "broken" else 0


# =============================================================================
# 7. PYWEBVIEW ANA BAŞLATICI
# =============================================================================

def main():
    global _MAIN_WIN, _API_INSTANCE
    if webview is None:
        print("[HATA] pywebview yüklü değil. Kurmak için: py -3 -m pip install pywebview", file=sys.stderr)
        sys.exit(1)

    os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
    os.makedirs(WEBVIEW_DATA_DIR, exist_ok=True)

    api = AppApi()
    _API_INSTANCE = api
    port = start_local_server(api)
    app_url = f"http://127.0.0.1:{port}/index.html"

    if sys.platform == "win32":
        try:
            import webview.platforms.edgechromium as ec

            orig_notify = ec.EdgeChrome.on_script_notify

            def _safe_notify(self, sender, args):
                if _SHUTTING_DOWN:
                    return
                return orig_notify(self, sender, args)

            ec.EdgeChrome.on_script_notify = _safe_notify
        except Exception:
            pass

    init_cfg = load_settings()
    win_bg_color = THEME_BG_COLORS.get(init_cfg.get("theme", "purple"), "#0C0A14")

    _MAIN_WIN = webview.create_window(
        title=APP_TITLE,
        url=app_url,
        js_api=api,
        width=1280,
        height=800,
        min_size=(960, 640),
        frameless=True,
        easy_drag=False,
        resizable=True,
        background_color=win_bg_color,
    )
    api._main_window = _MAIN_WIN

    try:
        _MAIN_WIN.events.closed += force_app_shutdown
        _MAIN_WIN.events.closing += force_app_shutdown
    except Exception:
        pass

    def _startup_watchdog():
        for attempt in range(12):
            if _SHUTTING_DOWN or _MAIN_WIN is None:
                return
            time.sleep(0.6 if attempt < 4 else 1.0)
            try:
                ok = _MAIN_WIN.evaluate_js("Boolean(document && document.getElementById('tab-apps'))")
                if ok:
                    try:
                        _MAIN_WIN.evaluate_js(f"window.__REVS_TOKEN__ = '{_LOCAL_SESSION_TOKEN}';")
                    except Exception:
                        pass
                    break
                elif attempt in (2, 5):
                    _MAIN_WIN.load_url(app_url)
            except Exception:
                if attempt in (3, 6):
                    try:
                        _MAIN_WIN.load_url(app_url)
                    except Exception:
                        pass

        if sys.platform == "win32":
            try:
                import ctypes

                my_pid = os.getpid()
                found_hwnd = None
                for _ in range(15):
                    if _SHUTTING_DOWN:
                        return
                    hwnd = ctypes.windll.user32.FindWindowW(None, APP_TITLE)
                    if hwnd:
                        win_pid = ctypes.c_ulong(0)
                        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
                        if win_pid.value == my_pid:
                            found_hwnd = hwnd
                            break
                    time.sleep(0.5)
                while found_hwnd and not _SHUTTING_DOWN:
                    time.sleep(1.0)
                    if not ctypes.windll.user32.IsWindow(found_hwnd):
                        force_app_shutdown()
                        break
            except Exception:
                pass

    try:
        try:
            webview.start(
                _startup_watchdog,
                debug=False,
                private_mode=False,
                storage_path=WEBVIEW_DATA_DIR,
            )
        except TypeError:
            webview.start(_startup_watchdog, debug=False)
    finally:
        force_app_shutdown()
        os._exit(0)


if __name__ == "__main__":
    if "--health-check" in sys.argv:
        sys.exit(run_health_check())
    main()
