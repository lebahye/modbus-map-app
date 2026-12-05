"""Locations that stay valid from a checkout and from a PyInstaller build.

Surveys live in a per-user folder, not next to the code, so an update can
replace the program without deleting templates, profiles, or the logo.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_DIR_NAME = "ModbusMAP"


def static_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS")) / "modbus_map" / "static"
    return Path(__file__).resolve().parent / "static"


def user_data_dir() -> Path:
    """Windows %APPDATA%, macOS Application Support, or the XDG data home."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_DIR_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / APP_DIR_NAME


def legacy_data_dirs() -> list[Path]:
    """Older installs kept a data folder beside the program."""
    found: list[Path] = []
    if getattr(sys, "frozen", False):
        found.append(Path(sys.executable).resolve().parent / "data")
    found.append(Path.cwd() / "data")
    return found


def prepare_data_dir(explicit: Path | str | None = None) -> Path:
    """Create the data folder and copy a legacy database in if this is the first run."""
    target = Path(explicit) if explicit else user_data_dir()
    target.mkdir(parents=True, exist_ok=True)
    if explicit is None:
        migrate_legacy_data(target)
    return target


def migrate_legacy_data(target: Path) -> list[str]:
    """Copy the old database and logo. Leave the original in place.

    A later rollback of the code can still see the old folder. If the new
    folder already has a database, it is left alone.
    """
    target = Path(target)
    if (target / "modbus_map.db").exists():
        return []
    copied: list[str] = []
    for old in legacy_data_dirs():
        try:
            if not old.is_dir() or old.resolve() == target.resolve():
                continue
        except OSError:
            continue
        database = old / "modbus_map.db"
        if not database.is_file():
            continue
        shutil.copy2(database, target / "modbus_map.db")
        copied.append(str(database))
        for extra in list(old.glob("logo.*")) + list(old.glob("*.pdf")):
            destination = target / extra.name
            if not destination.exists():
                shutil.copy2(extra, destination)
                copied.append(str(extra))
        break
    return copied


def default_data_dir() -> Path:
    return prepare_data_dir()
