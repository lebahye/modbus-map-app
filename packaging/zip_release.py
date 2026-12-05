"""Zip a staged release folder, keeping Unix modes and symlinks.

The zip root is the folder's contents (ModbusMAP.exe or ModbusMAP.app, plus INSTALL.txt).
"""

from __future__ import annotations

import argparse
import os
import stat
import zipfile
from pathlib import Path


def zip_tree(source: Path, destination: Path) -> None:
    source = Path(source)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w") as archive:
        for path in sorted(source.rglob("*")):
            _add(archive, source, path)
        install = source / "INSTALL.txt"
        if install.is_file() and not any(info.filename == "INSTALL.txt" for info in archive.infolist()):
            _add(archive, source, install)


def _add(archive: zipfile.ZipFile, source: Path, path: Path) -> None:
    arcname = path.relative_to(source).as_posix()
    info = zipfile.ZipInfo(arcname)
    info.create_system = 3
    mode = path.lstat().st_mode
    info.external_attr = (mode & 0xFFFF) << 16
    if stat.S_ISLNK(mode):
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, os.readlink(path))
        return
    if path.is_dir():
        info.filename = arcname + "/"
        info.external_attr = (stat.S_IFDIR | (mode & 0o777)) << 16
        archive.writestr(info, b"")
        return
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (stat.S_IFREG | (mode & 0o777)) << 16
    with path.open("rb") as handle:
        archive.writestr(info, handle.read())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source")
    parser.add_argument("destination")
    args = parser.parse_args()
    zip_tree(Path(args.source), Path(args.destination))


if __name__ == "__main__":
    main()
