"""Version order, per-user data folders, schema migrations, and a mocked update."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from modbus_map.paths import migrate_legacy_data, prepare_data_dir, user_data_dir
from modbus_map.server import create_app
from modbus_map.store import SCHEMA_VERSION, Store
from modbus_map.updates import (
    UpdateBusy,
    UpdateFailed,
    app_is_busy,
    changelog_notes,
    check_for_updates,
    perform_source_update,
    write_lock,
)
from modbus_map.version import compare_versions, is_newer, parse_version


def test_versions_sort_in_release_order():
    assert compare_versions("1.0.0", "1.0.1") < 0
    assert compare_versions("1.2.0", "1.1.9") > 0
    assert compare_versions("1.4.0", "1.4.0") == 0
    assert is_newer("1.1.0", "1.0.0")
    assert not is_newer("1.0.0", "1.0.0")
    assert compare_versions("1.0.0-rc.1", "1.0.0") < 0
    assert compare_versions("1.0.0-rc.1", "1.0.0-rc.2") < 0
    assert parse_version(" 2.0.1 ")[0] == 2
    with pytest.raises(ValueError):
        parse_version("1.0")


def test_changelog_section_stops_at_the_next_version():
    text = "## 1.2.0\n- Fixed the map\n\n## 1.1.0\n- Older\n"
    assert changelog_notes(text, "1.2.0") == "- Fixed the map"
    assert "Older" not in changelog_notes(text, "1.2.0")


def test_data_dir_follows_the_os(monkeypatch, tmp_path):
    monkeypatch.setattr("modbus_map.paths.Path.home", lambda: tmp_path / "home")
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert user_data_dir() == tmp_path / "Roaming" / "ModbusMAP"
    monkeypatch.setattr(sys, "platform", "darwin")
    assert user_data_dir() == tmp_path / "home" / "Library" / "Application Support" / "ModbusMAP"
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert user_data_dir() == tmp_path / "xdg" / "ModbusMAP"


def test_legacy_data_is_copied_and_not_overwritten(monkeypatch, tmp_path):
    project = tmp_path / "project"
    legacy = project / "data"
    legacy.mkdir(parents=True)
    (legacy / "modbus_map.db").write_bytes(b"old-survey")
    (legacy / "logo.png").write_bytes(b"png")
    target = tmp_path / "user" / "ModbusMAP"
    monkeypatch.chdir(project)
    monkeypatch.setattr("modbus_map.paths.user_data_dir", lambda: target)
    monkeypatch.setattr("modbus_map.paths.legacy_data_dirs", lambda: [legacy])
    first = prepare_data_dir()
    assert first == target
    assert (target / "modbus_map.db").read_bytes() == b"old-survey"
    assert (target / "logo.png").read_bytes() == b"png"
    assert (legacy / "modbus_map.db").read_bytes() == b"old-survey"
    (target / "modbus_map.db").write_bytes(b"kept")
    assert migrate_legacy_data(target) == []
    assert (target / "modbus_map.db").read_bytes() == b"kept"


def test_old_database_gains_columns_and_a_schema_version(tmp_path):
    path = tmp_path / "modbus_map.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute(
        """
        CREATE TABLE devices (
            id INTEGER PRIMARY KEY,
            transport TEXT NOT NULL,
            host TEXT NOT NULL DEFAULT '',
            port INTEGER NOT NULL DEFAULT 0,
            serial_port TEXT NOT NULL DEFAULT '',
            baud INTEGER NOT NULL DEFAULT 9600,
            parity TEXT NOT NULL DEFAULT 'N',
            stopbits INTEGER NOT NULL DEFAULT 1,
            bytesize INTEGER NOT NULL DEFAULT 8,
            unit_id INTEGER NOT NULL,
            label TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()
    store = Store(path)
    version = store.get_setting("schema_version")
    assert int(version) == SCHEMA_VERSION
    conn = sqlite3.connect(path)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(devices)")}
    assert {"framing", "rts_mode", "echo_suppress"} <= columns
    indexes = [row[1] for row in conn.execute("PRAGMA index_list(scan_hits)")]
    conn.close()
    assert "idx_scan_hits_device" in indexes


def test_git_update_is_reported_and_rolls_back(tmp_path):
    root = tmp_path / "checkout"
    root.mkdir()
    (root / ".git").mkdir()
    state = {"head": "aaa111", "version": '__version__ = "1.3.0"\n'}
    calls = []

    def run_git(args):
        calls.append(list(args))
        if args[:2] == ["rev-parse", "HEAD"]:
            return state["head"] + "\n"
        if args[:2] == ["rev-parse", "--abbrev-ref"]:
            return "main\n"
        if args[0] == "show" and str(args[1]).endswith("version.py"):
            return state["version"]
        if args[0] == "show" and "CHANGELOG" in str(args[1]):
            return "## 1.3.0\n- The map remembers units\n\n## 1.2.0\n- Old\n"
        if args[0] == "pull":
            state["head"] = "bbb222"
            return ""
        if args[:2] == ["reset", "--hard"]:
            state["head"] = args[2]
            return ""
        return ""

    found = check_for_updates(root=root, run_git=run_git)
    assert found["update_available"] is True
    assert found["latest"] == "1.3.0"
    assert "remembers" in found["notes"]
    assert "Old" not in found["notes"]

    data = tmp_path / "data"
    data.mkdir()
    write_lock(data, busy=True, pid=os.getpid())
    with pytest.raises(UpdateBusy):
        perform_source_update(
            root=root, data_dir=data, run_git=run_git, run_pip=lambda: None, run_import=lambda: None
        )

    write_lock(data, busy=False, pid=os.getpid())
    pip_calls = {"n": 0}

    def run_pip():
        pip_calls["n"] += 1
        if pip_calls["n"] == 1:
            raise RuntimeError("requirements failed")

    with pytest.raises(UpdateFailed, match="rolled back"):
        perform_source_update(
            root=root, data_dir=data, run_git=run_git, run_pip=run_pip, run_import=lambda: None
        )
    assert state["head"] == "aaa111"
    assert ["reset", "--hard", "aaa111"] in calls


def test_packaged_build_reads_the_public_github_release(monkeypatch):
    from modbus_map.updates import GITHUB_RELEASES_LATEST
    from modbus_map.version import __version__

    monkeypatch.setattr("modbus_map.updates.is_frozen", lambda: True)
    monkeypatch.setattr("modbus_map.updates.is_source_checkout", lambda *_args, **_kwargs: False)
    seen = {}

    def fetch(url, token):
        seen["url"] = url
        seen["token"] = token
        return json.dumps(
            {
                "tag_name": "v9.0.0",
                "body": "- Packaged notes",
                "assets": [
                    {
                        "name": "ModbusMAP-9.0.0-windows.zip",
                        "browser_download_url": "https://github.com/lebahye/modbus-map-app/releases/download/v9.0.0/ModbusMAP-9.0.0-windows.zip",
                    },
                    {
                        "name": "ModbusMAP-9.0.0-macos-arm64.zip",
                        "browser_download_url": "https://github.com/lebahye/modbus-map-app/releases/download/v9.0.0/ModbusMAP-9.0.0-macos-arm64.zip",
                    },
                ],
            }
        )

    monkeypatch.setattr(sys, "platform", "darwin")
    found = check_for_updates(fetch_release=fetch)
    assert seen["url"] == GITHUB_RELEASES_LATEST
    assert seen["token"] == ""
    assert found["mode"] == "github"
    assert found["latest"] == "9.0.0"
    assert found["update_available"] is True
    assert "Packaged notes" in found["notes"]
    assert found["downloads"]["windows"].endswith("windows.zip")
    assert found["downloads"]["macos"].endswith("macos-arm64.zip")
    assert found["downloads"]["for_this_computer"] == found["downloads"]["macos"]

    def installers(_url, _token):
        return json.dumps(
            {
                "tag_name": "v9.0.0",
                "body": "",
                "assets": [
                    {
                        "name": "ModbusMAP-9.0.0-windows.zip",
                        "browser_download_url": "https://github.com/lebahye/modbus-map-app/releases/download/v9.0.0/ModbusMAP-9.0.0-windows.zip",
                    },
                    {
                        "name": "ModbusMAP-Setup-9.0.0.exe",
                        "browser_download_url": "https://github.com/lebahye/modbus-map-app/releases/download/v9.0.0/ModbusMAP-Setup-9.0.0.exe",
                    },
                    {
                        "name": "ModbusMAP-9.0.0-macos-universal.zip",
                        "browser_download_url": "https://github.com/lebahye/modbus-map-app/releases/download/v9.0.0/ModbusMAP-9.0.0-macos-universal.zip",
                    },
                    {
                        "name": "ModbusMAP-9.0.0.dmg",
                        "browser_download_url": "https://github.com/lebahye/modbus-map-app/releases/download/v9.0.0/ModbusMAP-9.0.0.dmg",
                    },
                ],
            }
        )

    preferred = check_for_updates(fetch_release=installers)
    assert preferred["downloads"]["windows"].endswith("ModbusMAP-Setup-9.0.0.exe")
    assert preferred["downloads"]["macos"].endswith(".dmg")

    def current_release(url, token):
        return json.dumps({"tag_name": "v" + __version__, "body": "", "assets": []})

    same = check_for_updates(fetch_release=current_release)
    assert same["update_available"] is False
    assert same["latest"] == __version__

    def missing(_url, _token):
        raise UpdateFailed("The manifest URL returned 404.")

    failed = check_for_updates(fetch_release=missing)
    assert failed["update_available"] is False
    assert failed["mode"] == "github"
    assert "surveys" in failed["message"].lower()


def test_manifest_check_uses_the_token_and_does_not_install(monkeypatch):
    seen = {}

    def fetch(url, token):
        seen["url"] = url
        seen["token"] = token
        return json.dumps(
            {"version": "3.0.0", "notes": "Packaged build", "downloads": {"windows": "https://example.invalid/ModbusMAP.exe"}}
        )

    found = check_for_updates(
        manifest_url="https://example.invalid/modbus-map.json",
        token="secret-token",
        fetch_manifest=fetch,
    )
    assert found["update_available"] is True
    assert found["downloads"]["windows"].endswith(".exe")
    assert seen["token"] == "secret-token"
    assert app_is_busy(Path("/no/such/dir")) is False


def test_settings_keep_the_token_out_of_the_response(tmp_path):
    app = create_app(data_dir=tmp_path, sim_port=0, start_simulator=False)
    with TestClient(app) as client:
        saved = client.put(
            "/api/settings",
            json={
                "update_manifest_url": "https://example.invalid/modbus-map.json",
                "update_manifest_token": "secret-token",
                "check_updates_on_startup": False,
            },
        )
        assert saved.status_code == 200
        body = saved.json()
        assert body["has_update_token"] is True
        assert body["update_manifest_url"].endswith("modbus-map.json")
        assert body["check_updates_on_startup"] is False
        assert "secret-token" not in json.dumps(body)
        again = client.get("/api/settings")
        assert "secret-token" not in again.text
        kept = client.put("/api/settings", json={"site_name": "Harbor"})
        assert kept.json()["has_update_token"] is True
        assert kept.json()["site_name"] == "Harbor"


def test_apply_is_refused_while_a_job_runs(tmp_path, monkeypatch):
    app = create_app(data_dir=tmp_path, sim_port=0, start_simulator=False)
    started = []

    def refuse(*_args, **_kwargs):
        started.append(True)
        raise AssertionError("update must not start while a scan is running")

    monkeypatch.setattr("modbus_map.server.subprocess.Popen", refuse)
    monkeypatch.setattr("modbus_map.server.os.kill", lambda *_args, **_kwargs: None)
    with TestClient(app) as client:
        app.state.jobs._jobs["scan"] = type("Job", (), {"status": "running"})()
        response = client.post("/api/updates/apply")
        assert response.status_code == 409
        assert "scan" in response.json()["detail"].lower()
    assert started == []
