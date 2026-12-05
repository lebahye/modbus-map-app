"""Command used by update.bat and update.sh. Safe to run while the app is closed.

Exit 0 after a successful update, 2 if a scan is still running, 1 otherwise.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from modbus_map.paths import user_data_dir
from modbus_map.updates import UpdateBusy, UpdateFailed, app_is_busy, perform_source_update
from modbus_map.version import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Update a Modbus MAP source checkout.")
    parser.add_argument("--apply", action="store_true", help="Fast-forward this checkout and reinstall requirements")
    args = parser.parse_args(argv)
    if not args.apply:
        print(f"Modbus MAP {__version__}")
        print("Run with --apply to update. Your surveys are not in this folder.")
        return 0
    data_dir = _data_dir()
    if app_is_busy(data_dir):
        print("A discovery or scan is still running. Let it finish, or cancel it, before updating.")
        return 2
    _wait_for_parent()
    root = _checkout_root()
    try:
        result = perform_source_update(
            root=root,
            data_dir=data_dir,
            run_git=lambda git_args: _git(root, git_args),
            run_pip=lambda: _pip(root),
            run_import=lambda: _import_check(),
        )
    except UpdateBusy as exc:
        print(exc)
        return 2
    except UpdateFailed as exc:
        print(exc)
        return 1
    print(f"Updated to {result['version']}. Previous commit {result['previous'][:7]}.")
    return 0


def _data_dir() -> Path:
    raw = os.environ.get("MODBUS_MAP_DATA_DIR", "").strip()
    if raw:
        return Path(raw)
    return user_data_dir()


def _checkout_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _wait_for_parent() -> None:
    raw = os.environ.get("MODBUS_MAP_WAIT_PID", "").strip()
    if not raw:
        return
    try:
        pid = int(raw)
    except ValueError:
        return
    for _ in range(40):
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.25)


def _git(root, args: list[str]) -> str:
    import subprocess

    completed = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if completed.returncode != 0:
        raise UpdateFailed((completed.stderr or completed.stdout or "git failed").strip())
    return completed.stdout


def _pip(root) -> None:
    import subprocess

    requirements = root / "requirements.txt"
    completed = subprocess.run(
        [sys.executable, "-m", "pip", "install", "-r", str(requirements)],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if completed.returncode != 0:
        raise UpdateFailed((completed.stderr or "pip install failed").strip())


def _import_check() -> None:
    import importlib

    import modbus_map

    importlib.reload(modbus_map)


if __name__ == "__main__":
    sys.exit(main())
