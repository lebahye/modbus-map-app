"""INSTALL.txt shipped inside each GitHub Release zip.

The file is short on purpose. A friend opening the zip should see how to get
past an unsigned-app warning, where surveys are kept, and that the app only reads.
"""

from __future__ import annotations

import argparse
from pathlib import Path


def install_text(*, platform: str, arch: str = "") -> str:
    if platform not in ("windows", "macos"):
        raise ValueError("platform must be windows or macos")
    machine = arch.strip() or "this runner"
    if platform == "macos":
        cpu = _cpu_sentence(machine)
        universal = "Apple Silicon and Intel" in cpu
        extra = "This build runs on Apple Silicon and Intel.\n" if universal else f"This build is for {cpu} It is not a universal app.\n"
        lead = (
            "Modbus MAP for macOS\n"
            "This zip contains ModbusMAP.app. You do not need Python or a GitHub account.\n"
            + extra
        )
    else:
        lead = (
            "Modbus MAP for Windows\n"
            "This zip contains ModbusMAP.exe (one file). You do not need Python or a GitHub account.\n"
            "It is a 64-bit Windows program.\n"
        )
    return (
        lead
        + "\n"
        + "Windows SmartScreen\n"
        + 'Windows may say "Windows protected your PC" because this build is not signed.\n'
        + "Click More info, then Run anyway.\n"
        + "\n"
        + "macOS unsigned app\n"
        + "macOS may say the app cannot be opened because the developer cannot be verified.\n"
        + "Right-click ModbusMAP.app (or Control-click it), choose Open, then choose Open again.\n"
        + "\n"
        + "Your surveys\n"
        + "Surveys, templates, and settings stay in your user folder, not next to the program.\n"
        + "Windows: %APPDATA%\\ModbusMAP\n"
        + "(usually C:\\Users\\<you>\\AppData\\Roaming\\ModbusMAP).\n"
        + "macOS: ~/Library/Application Support/ModbusMAP\n"
        + "Replacing the program does not delete that folder.\n"
        + "\n"
        + "Read-only\n"
        + "Modbus MAP only reads devices. It does not write coils, registers, or device settings.\n"
    )


def _cpu_sentence(arch: str) -> str:
    lowered = arch.lower()
    if lowered in ("universal", "universal2"):
        return "Apple Silicon and Intel."
    if lowered in ("arm64", "aarch64"):
        return "Apple Silicon (arm64)."
    if lowered in ("x86_64", "amd64"):
        return "Intel (x86_64)."
    return f"CPU {arch}."


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", required=True, choices=("windows", "macos"))
    parser.add_argument("--arch", default="")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(install_text(platform=args.platform, arch=args.arch), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
