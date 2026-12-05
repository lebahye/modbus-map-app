"""INSTALL.txt wording and the zip layout used by the release workflow."""

from __future__ import annotations

import importlib.util
import os
import stat
import zipfile
from pathlib import Path


def _load(name: str, relative: str):
    path = Path(__file__).resolve().parents[1] / relative
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_install_text_covers_unsigned_launch_data_and_read_only():
    notes = _load("write_install_txt", "packaging/write_install_txt.py")
    windows = notes.install_text(platform="windows", arch="x86_64")
    macos = notes.install_text(platform="macos", arch="arm64")
    for text in (windows, macos):
        assert "More info" in text and "Run anyway" in text
        assert "Right-click" in text and "Open" in text
        assert "%APPDATA%\\ModbusMAP" in text
        assert "Application Support/ModbusMAP" in text
        assert "only reads" in text
        assert "does not write" in text
    assert "Apple Silicon (arm64)" in macos
    assert "not a universal" in macos
    assert "ModbusMAP.exe" in windows


def test_zip_keeps_the_exe_the_app_and_install_text(tmp_path):
    bundle = _load("zip_release", "packaging/zip_release.py")
    stage = tmp_path / "stage"
    app = stage / "ModbusMAP.app" / "Contents" / "MacOS"
    app.mkdir(parents=True)
    binary = app / "ModbusMAP"
    binary.write_bytes(b"#!/bin/sh\n")
    binary.chmod(0o755)
    link = stage / "ModbusMAP.app" / "Contents" / "Resources"
    link.mkdir()
    (link / "alias").symlink_to(Path("../MacOS/ModbusMAP"))
    (stage / "INSTALL.txt").write_text("More info\n", encoding="utf-8", newline="\n")
    (stage / "ModbusMAP.exe").write_bytes(b"MZ")
    destination = tmp_path / "out.zip"
    bundle.zip_tree(stage, destination)
    with zipfile.ZipFile(destination) as archive:
        names = set(archive.namelist())
        assert "INSTALL.txt" in names
        assert "ModbusMAP.exe" in names
        assert "ModbusMAP.app/Contents/MacOS/ModbusMAP" in names
        exe_info = archive.getinfo("ModbusMAP.exe")
        app_info = archive.getinfo("ModbusMAP.app/Contents/MacOS/ModbusMAP")
        assert archive.read("INSTALL.txt") == b"More info\n"
        assert archive.read("ModbusMAP.exe") == b"MZ"
        assert (app_info.external_attr >> 16) & 0o111
        assert stat.S_ISLNK(exe_info.external_attr >> 16) is False
        alias = archive.getinfo("ModbusMAP.app/Contents/Resources/alias")
        assert stat.S_ISLNK(alias.external_attr >> 16)
        assert archive.read("ModbusMAP.app/Contents/Resources/alias") == os.fsencode("../MacOS/ModbusMAP") or archive.read(
            "ModbusMAP.app/Contents/Resources/alias"
        ) == b"../MacOS/ModbusMAP"
