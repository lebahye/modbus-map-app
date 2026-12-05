"""Locations that stay valid both from a checkout and from a PyInstaller build."""

from __future__ import annotations

import sys
from pathlib import Path


def static_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS")) / "modbus_map" / "static"
    return Path(__file__).resolve().parent / "static"


def default_data_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "data"
    return Path.cwd() / "data"
