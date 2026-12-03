# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [('C:\\Users\\aware\\bots\\pushkey\\providers.json', '.'), ('C:\\Users\\aware\\bots\\pushkey\\pushkey.ico', '.'), ('C:\\Users\\aware\\bots\\pushkey\\pushkey_logo.png', '.')]
binaries = []
hiddenimports = ['pushkey_shared', 'pushkey_crypto', 'pushkey_vault', 'pushkey_tiers', 'pushkey_providers', 'pushkey_icons', 'pushkey_env', 'pushkey_local_api', 'pushkey_mcp', 'pushkey_agent_tokens', 'pushkey_projectfs', 'pushkey_connect', 'pushkey_connect_migrate', 'pushkey_timedinput', 'pushkey_winmenu']
tmp_ret = collect_all('cryptography')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('customtkinter')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['C:\\Users\\aware\\bots\\pushkey\\pushkey.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Pushkey',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version='C:\\Users\\aware\\bots\\pushkey\\build\\Pushkey-version.txt',
    icon=['C:\\Users\\aware\\bots\\pushkey\\pushkey.ico'],
)
