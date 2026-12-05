# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for a local Windows (or Linux/macOS) executable.

Build from the repository root, after `pip install pyinstaller`:

    pyinstaller packaging/ModbusMAP.spec

The database and uploaded logo are written to a `data` folder next to the
executable, not inside the bundle.
"""

from PyInstaller.utils.hooks import collect_submodules

block_cipher = None
hidden = collect_submodules("pymodbus") + ["serial", "pymodbus.client"]

a = Analysis(
    ["run.py"],
    pathex=["."],
    binaries=[],
    datas=[("modbus_map/static", "modbus_map/static")],
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="ModbusMAP",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
