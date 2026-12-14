# -*- mode: python ; coding: utf-8 -*-
# Revs Hub v1.0 — PyInstaller --onedir Paketleme (Hızlı Açılış <1 sn)
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

datas = [
    ('web', 'web'),
    ('catalog_default.json', '.'),
    ('app_icon.ico', '.'),
    ('app_icon.png', '.'),
]
binaries = []
datas += collect_data_files('webview')
binaries += collect_dynamic_libs('webview')

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=[
        'webview.platforms.winforms',
        'webview.platforms.edgechromium',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'webview.platforms.android',
        'webview.platforms.cocoa',
        'webview.platforms.gtk',
        'webview.platforms.qt',
        'pycparser.lextab',
        'pycparser.yacctab',
        'tkinter',
        'playwright',
        'pytest',
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Revs_Hub',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['app_icon.ico'],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Revs_Hub',
)
