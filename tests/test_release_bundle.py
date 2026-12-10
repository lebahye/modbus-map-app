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
    universal = notes.install_text(platform="macos", arch="universal2")
    assert "Apple Silicon and Intel" in universal
    assert "not a universal" not in universal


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
        if binary.stat().st_mode & 0o111:
            assert (app_info.external_attr >> 16) & 0o111
        assert stat.S_ISLNK(exe_info.external_attr >> 16) is False
        alias = archive.getinfo("ModbusMAP.app/Contents/Resources/alias")
        assert stat.S_ISLNK(alias.external_attr >> 16)
        assert archive.read("ModbusMAP.app/Contents/Resources/alias") == os.fsencode(os.readlink(link / "alias"))


def test_how_to_install_is_three_plain_lines():
    notes = _load("release_notes", "packaging/release_notes.py")
    text = notes.how_to_install("1.2.2")
    lines = text.strip().splitlines()
    assert lines[0] == "How to install"
    assert len(lines) == 3
    assert "ModbusMAP-Setup-1.2.2.exe" in lines[1]
    assert "More info" in lines[1] and "Run anyway" in lines[1]
    assert "ModbusMAP-1.2.2.dmg" in lines[2]
    assert "right-click" in lines[2].lower()
    assert "Open" in lines[2]


def test_windows_setup_is_per_user_and_keeps_surveys():
    from modbus_map.version import __version__

    script = Path(__file__).resolve().parents[1].joinpath("packaging", "ModbusMAP.iss").read_text(encoding="utf-8")
    assert f'#define MyAppVersion "{__version__}"' in script
    assert "PrivilegesRequired=lowest" in script
    assert "{localappdata}\\ModbusMAP" in script
    assert "{userdesktop}\\Modbus MAP" in script
    assert "uninstalldelete" not in script.lower()


def test_universal_app_joins_mach_o_and_rejects_a_different_text_file(tmp_path):
    merger = _load("make_universal_app", "packaging/make_universal_app.py")
    arm = tmp_path / "arm"
    intel = tmp_path / "intel"
    dest = tmp_path / "out"
    for root, payload in ((arm, b"\xcf\xfa\xed\xfeARM"), (intel, b"\xcf\xfa\xed\xfeX64")):
        binary = root / "ModbusMAP.app" / "Contents" / "MacOS" / "ModbusMAP"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(payload)
        (root / "ModbusMAP.app" / "Contents" / "Info.plist").write_text("same\n", encoding="utf-8")

    def fake_lipo(arm_path, intel_path, dest_path):
        assert arm_path.read_bytes().endswith(b"ARM")
        assert intel_path.read_bytes().endswith(b"X64")
        dest_path.write_bytes(b"UNIVERSAL")

    merger.merge_apps(arm, intel, dest, lipo=fake_lipo)
    assert (dest / "ModbusMAP.app" / "Contents" / "MacOS" / "ModbusMAP").read_bytes() == b"UNIVERSAL"
    assert (dest / "ModbusMAP.app" / "Contents" / "Info.plist").read_text(encoding="utf-8") == "same\n"

    signature = "ModbusMAP.app/Contents/_CodeSignature/CodeResources"
    (arm / signature).parent.mkdir(parents=True)
    (intel / signature).parent.mkdir(parents=True)
    (arm / signature).write_text("arm-sign\n", encoding="utf-8")
    (intel / signature).write_text("intel-sign\n", encoding="utf-8")
    signed = tmp_path / "signed"
    merger.merge_apps(arm, intel, signed, lipo=fake_lipo)
    assert not (signed / signature).exists()

    (intel / "ModbusMAP.app" / "Contents" / "Info.plist").write_text("other\n", encoding="utf-8")
    try:
        merger.merge_apps(arm, intel, tmp_path / "bad", lipo=fake_lipo)
    except SystemExit as exc:
        assert "Info.plist" in str(exc)
    else:
        raise AssertionError("different text files were merged")
