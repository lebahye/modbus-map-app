"""Combine an Apple Silicon app and an Intel app into one universal app.

Every Mach-O file is joined with lipo. Other files must match. The result
runs on either kind of Mac.
"""

from __future__ import annotations

import argparse
import filecmp
import os
import shutil
import subprocess
from pathlib import Path

_MACHO_MAGICS = (
    b"\xfe\xed\xfa\xce",
    b"\xfe\xed\xfa\xcf",
    b"\xce\xfa\xed\xfe",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"\xbe\xba\xfe\xca",
)


def is_macho(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(4) in _MACHO_MAGICS
    except OSError:
        return False


def _relative_files(root: Path) -> set[str]:
    found: set[str] = set()
    for path in root.rglob("*"):
        if path.is_dir() and not path.is_symlink():
            continue
        found.add(path.relative_to(root).as_posix())
    return found


def _default_lipo(arm: Path, intel: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["lipo", "-create", str(arm), str(intel), "-output", str(dest)], check=True)


def merge_apps(arm_root: Path, intel_root: Path, dest_root: Path, lipo=_default_lipo) -> None:
    arm_root = Path(arm_root)
    intel_root = Path(intel_root)
    dest_root = Path(dest_root)
    if dest_root.exists():
        shutil.rmtree(dest_root)
    dest_root.mkdir(parents=True)
    names = {
        name
        for name in _relative_files(arm_root) | _relative_files(intel_root)
        if "/_CodeSignature/" not in f"/{name}" and not name.endswith("/_CodeSignature")
    }
    for name in sorted(names):
        arm = arm_root / name
        intel = intel_root / name
        dest = dest_root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not arm.exists() or not intel.exists():
            raise SystemExit(f"Universal build is missing {name} on one architecture")
        if arm.is_symlink() or intel.is_symlink():
            arm_target = os.readlink(arm) if arm.is_symlink() else None
            intel_target = os.readlink(intel) if intel.is_symlink() else None
            if arm_target != intel_target:
                raise SystemExit(f"Symlink {name} differs: {arm_target} vs {intel_target}")
            os.symlink(arm_target, dest)
            continue
        if is_macho(arm) or is_macho(intel):
            if not (is_macho(arm) and is_macho(intel)):
                raise SystemExit(f"{name} is a Mach-O on only one architecture")
            lipo(arm, intel, dest)
            continue
        # Bytecode archives are not tied to one CPU. PyInstaller hashes can still differ.
        if _is_zip(arm) and _is_zip(intel):
            shutil.copy2(arm, dest)
            continue
        if not filecmp.cmp(arm, intel, shallow=False):
            raise SystemExit(f"Non-binary file {name} differs between architectures")
        shutil.copy2(arm, dest)


def _is_zip(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(2) == b"PK"
    except OSError:
        return False


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("arm")
    parser.add_argument("intel")
    parser.add_argument("dest")
    args = parser.parse_args()
    merge_apps(Path(args.arm), Path(args.intel), Path(args.dest))


if __name__ == "__main__":
    main()
