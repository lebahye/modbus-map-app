# -*- mode: python ; coding: utf-8 -*-
"""Build a Windows executable or a macOS app. Run PyInstaller on that OS.

Windows and Linux produce dist/ModbusMAP (on Windows, ModbusMAP.exe).
macOS produces dist/ModbusMAP.app. The packaged app has no console window.
PyInstaller cannot cross-compile either one.
"""

import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

block_cipher = None
ROOT = Path(SPECPATH).resolve().parent
_version_text = (ROOT / "modbus_map" / "version.py").read_text(encoding="utf-8")
_version = re.search(r'__version__ = "([^"]+)"', _version_text).group(1)
hidden = collect_submodules("pymodbus") + ["serial", "serial.tools.list_ports", "pymodbus.client"]
datas = [(str(ROOT / "modbus_map" / "static"), "modbus_map/static")]

a = Analysis(
    [str(ROOT / "run.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

if sys.platform == "darwin":
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="ModbusMAP",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name="ModbusMAP",
    )
    app = BUNDLE(
        coll,
        name="ModbusMAP.app",
        icon=None,
        bundle_identifier="local.modbusmap.app",
        info_plist={
            "CFBundleName": "Modbus MAP",
            "CFBundleDisplayName": "Modbus MAP",
            "CFBundleShortVersionString": _version,
            "CFBundleVersion": _version,
            "NSHighResolutionCapable": True,
        },
    )
else:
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
        console=False,
    )
