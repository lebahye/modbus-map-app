"""Plain-language install steps placed at the top of a GitHub Release."""

from __future__ import annotations

import argparse
from pathlib import Path


def how_to_install(version: str) -> str:
    return (
        "How to install\n"
        f"Windows: Double-click ModbusMAP-Setup-{version}.exe. "
        "If Windows says it protected your PC, click More info, then Run anyway.\n"
        f"Mac: Open ModbusMAP-{version}.dmg and drag Modbus MAP onto Applications. "
        "The first time, right-click the app, choose Open, then Open again.\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    Path(args.out).write_text(how_to_install(args.version), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
