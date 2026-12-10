"""Find a newer version, and apply a source update only when nothing is scanning.

Source installs use the git remote the user already cloned. That works for a
private Origin or GitHub repo because git already has their credentials.

Packaged .exe/.app builds have no git checkout. With no manifest URL they
read the latest public GitHub Release. A manifest URL in settings still wins,
and an optional token is sent only to that URL. The app does not ship a token.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from modbus_map.version import __version__, is_newer

GITHUB_REPO = "lebahye/modbus-map-app"
GITHUB_RELEASES_LATEST = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"

class UpdateBusy(RuntimeError):
    """A discovery or scan is still running."""


class UpdateFailed(RuntimeError):
    """The update was rolled back, or it could not start."""


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def is_source_checkout(root: Path | None = None) -> bool:
    if is_frozen():
        return False
    return (root or app_root()).joinpath(".git").exists()


def changelog_notes(text: str, version: str) -> str:
    """The section of CHANGELOG.md for one version, without the heading."""
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.startswith("## ") and version in line:
            start = index + 1
            break
    if start is None:
        return ""
    collected = []
    for line in lines[start:]:
        if line.startswith("## "):
            break
        collected.append(line)
    return "\n".join(collected).strip()


def read_lock(data_dir: Path) -> dict | None:
    path = Path(data_dir) / "app.lock"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def write_lock(data_dir: Path, *, busy: bool, pid: int | None = None) -> None:
    path = Path(data_dir) / "app.lock"
    path.write_text(
        json.dumps({"pid": os.getpid() if pid is None else pid, "busy": bool(busy)}),
        encoding="utf-8",
    )


def clear_lock(data_dir: Path) -> None:
    path = Path(data_dir) / "app.lock"
    try:
        path.unlink()
    except OSError:
        pass


def pid_alive(pid: object) -> bool:
    try:
        number = int(pid)
    except (TypeError, ValueError):
        return False
    if number <= 0:
        return False
    try:
        os.kill(number, 0)
    except OSError:
        return False
    except SystemError:
        return False
    else:
        return True


def app_is_busy(data_dir: Path, alive=pid_alive) -> bool:
    """True only when this app is still running and a scan or discovery is in progress."""
    lock = read_lock(data_dir)
    if not lock or not lock.get("busy"):
        return False
    return bool(alive(lock.get("pid")))


def check_for_updates(
    *,
    manifest_url: str = "",
    token: str = "",
    root: Path | None = None,
    run_git=None,
    fetch_manifest=None,
    fetch_release=None,
) -> dict:
    """Look for a newer version. Never downloads or installs."""
    current = __version__
    root = root or app_root()
    if manifest_url.strip():
        return _from_manifest(current, manifest_url.strip(), token, fetch_manifest)
    if is_source_checkout(root):
        return _from_git(current, root, run_git)
    if is_frozen():
        return _from_github(current, fetch_release or _fetch)
    return {
        "current": current,
        "latest": current,
        "update_available": False,
        "mode": "unknown",
        "notes": "",
        "downloads": {},
        "message": "This folder is not a git checkout, and no version manifest is set.",
    }


def perform_source_update(
    *,
    root: Path,
    data_dir: Path,
    run_git,
    run_pip,
    run_import,
    alive=pid_alive,
) -> dict:
    """Fast-forward the checkout. Roll back the commit if install or import fails.

    `run_git` takes a list of git arguments and returns stdout.
    """
    if app_is_busy(data_dir, alive):
        raise UpdateBusy(
            "A discovery or scan is still running. Let it finish, or cancel it, before updating."
        )
    previous = run_git(["rev-parse", "HEAD"]).strip()
    branch = run_git(["rev-parse", "--abbrev-ref", "HEAD"]).strip() or "main"
    run_git(["fetch", "origin", branch])
    run_git(["pull", "--ff-only", "origin", branch])
    try:
        run_pip()
        run_import()
    except Exception as exc:
        run_git(["reset", "--hard", previous])
        try:
            run_pip()
        except Exception:
            pass
        raise UpdateFailed(f"Update failed and was rolled back to {previous[:7]}: {exc}") from exc
    version = _version_in(run_git(["show", "HEAD:modbus_map/version.py"]))
    return {"previous": previous, "version": version or __version__, "rolled_back": False}


def _from_git(current: str, root: Path, run_git) -> dict:
    git = run_git or (lambda args: _git(args, root))
    try:
        branch = git(["rev-parse", "--abbrev-ref", "HEAD"]).strip() or "main"
        git(["fetch", "origin", branch])
        remote_text = git(["show", f"origin/{branch}:modbus_map/version.py"])
        changelog = git(["show", f"origin/{branch}:CHANGELOG.md"])
    except Exception as exc:
        return {
            "current": current,
            "latest": current,
            "update_available": False,
            "mode": "source",
            "notes": "",
            "downloads": {},
            "message": f"Could not read the git remote. Your surveys were not changed. {exc}",
        }
    latest = _version_in(remote_text) or current
    return _result(current, latest, "source", changelog_notes(changelog, latest), {}, "")


def _version_from_tag(tag: str) -> str:
    text = str(tag or "").strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    return text


def _downloads_from_assets(assets: object) -> dict:
    downloads: dict[str, str] = {}
    if not isinstance(assets, list):
        return downloads
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "").lower()
        url = str(asset.get("browser_download_url") or "")
        if not url:
            continue
        # The setup program and the disk image are the files a person should open.
        # A zip is only the fallback when those are not on the release.
        if name.endswith(".exe"):
            downloads["windows"] = url
        elif ("windows" in name or name.endswith(".zip")) and name.endswith(".zip") and "windows" in name:
            if not str(downloads.get("windows", "")).endswith(".exe"):
                downloads["windows"] = url
        elif name.endswith(".dmg"):
            downloads["macos"] = url
        elif "macos" in name or "darwin" in name or name.endswith(".app.zip"):
            if not str(downloads.get("macos", "")).endswith(".dmg"):
                downloads["macos"] = url
    if sys.platform == "win32" and downloads.get("windows"):
        downloads["for_this_computer"] = downloads["windows"]
    elif sys.platform == "darwin" and downloads.get("macos"):
        downloads["for_this_computer"] = downloads["macos"]
    return downloads


def _from_github(current: str, fetch) -> dict:
    """Latest public GitHub Release. The tag is the version (v1.2.1 or 1.2.1)."""
    try:
        payload = json.loads(fetch(GITHUB_RELEASES_LATEST, ""))
    except Exception as exc:
        return {
            "current": current,
            "latest": current,
            "update_available": False,
            "mode": "github",
            "notes": "",
            "downloads": {},
            "message": f"Could not read the GitHub release. Your surveys were not changed. {exc}",
        }
    if not isinstance(payload, dict):
        payload = {}
    latest = _version_from_tag(str(payload.get("tag_name") or "")) or current
    notes = str(payload.get("body") or "")
    downloads = _downloads_from_assets(payload.get("assets"))
    return _result(current, latest, "github", notes, downloads, "")


def _from_manifest(current: str, url: str, token: str, fetch_manifest) -> dict:
    fetch = fetch_manifest or _fetch
    try:
        payload = json.loads(fetch(url, token))
    except Exception as exc:
        return {
            "current": current,
            "latest": current,
            "update_available": False,
            "mode": "manifest",
            "notes": "",
            "downloads": {},
            "message": f"Could not read the version manifest. Your surveys were not changed. {exc}",
        }
    latest = str(payload.get("version") or current)
    downloads = payload.get("downloads") if isinstance(payload.get("downloads"), dict) else {}
    notes = str(payload.get("notes") or "")
    return _result(current, latest, "manifest", notes, downloads, "")


def _result(current: str, latest: str, mode: str, notes: str, downloads: dict, message: str) -> dict:
    available = False
    try:
        available = is_newer(latest, current)
    except ValueError:
        message = f"The remote version {latest!r} is not a version number."
    if not message:
        message = (
            f"Version {latest} is available."
            if available
            else f"You are on the latest version ({current})."
        )
    return {
        "current": current,
        "latest": latest,
        "update_available": available,
        "mode": mode,
        "notes": notes,
        "downloads": downloads,
        "message": message,
    }


def _version_in(text: str) -> str:
    for line in text.splitlines():
        if "__version__" in line and "=" in line:
            raw = line.split("=", 1)[1].strip().strip("\"'")
            return raw
    return ""


def _git(args: list[str], root: Path) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "git failed").strip()
        raise UpdateFailed(detail)
    return completed.stdout


def _fetch(url: str, token: str) -> str:
    headers = {"Accept": "application/json", "User-Agent": f"ModbusMAP/{__version__}"}
    if token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 404):
            raise UpdateFailed(
                f"The manifest URL returned {exc.code}. A private repo is not visible without a token."
            ) from exc
        raise
