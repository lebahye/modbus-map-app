# Changelog

All notable changes to Modbus MAP are listed here. The version in the app is the same number.

## 1.2.2 — 2026-12-10

- Windows setup is one file, ModbusMAP-Setup. It installs for the current user, adds a desktop icon and a Start menu entry, and opens the survey in the browser. Uninstalling removes the program and leaves surveys in `%APPDATA%\ModbusMAP`.
- Mac setup is a disk image. Drag Modbus MAP onto Applications. The app runs on Apple Silicon and Intel.
- The program window has no console. Leave the small Modbus MAP message open while you work, then click OK or Quit to stop it.
- The app still only reads. It does not write to a device.

## 1.2.1 — 2026-12-05

- Test connection reports "Port is busy" when macOS says the serial port lock is "resource temporarily unavailable". That lock is the same exclusive-open failure Linux calls "busy".
- The test suite collects on Windows. Serial checks that need a pseudo-terminal are skipped there. TCP and RTU-over-TCP read-only checks still run.
- A packaged Windows or macOS build checks the latest public GitHub Release when no manifest URL is set. It shows the notes and a download link. It does not install the new build itself.

## 1.2.0 — 2026-12-05

- Direct connect, for a laptop plugged into one device. Serial auto-detect sweeps common baud rates, 8N1/8E1/8O1/8N2, RTU and ASCII, and slave IDs (1, 2, and 247 first). It stops at the first answer, shows progress, and can be cancelled. The last working settings are remembered per port. Newly plugged ports are highlighted.
- Ethernet direct connect reads the wired adapter, explains a 169.254 link-local address or a missing address, and shows how to set a static IP on Windows and macOS. It does not change the computer's network settings. It can scan that subnet, try common factory addresses on port 502, or take one IP you type.
- Wiring notes for RS-232 (TX/RX/GND, null-modem, DB9), RS-485 (A/B naming, termination, bias, 2-wire and 4-wire, shared ground), and Ethernet (a crossover cable is not required).
- Still read-only. Every outgoing request passes through one allowlist (function codes 01, 02, 03, 04, and 43/14). Writes, function 08, and unit 0 are refused before any byte is sent.

## 1.1.0 — 2026-12-05

- Surveys, templates, report profiles, settings, and logos now live in a per-user folder (`%APPDATA%\ModbusMAP` on Windows, `~/Library/Application Support/ModbusMAP` on macOS) so an update does not wipe them. An older `data` folder next to the app is copied across on first launch.
- Check for updates from the app. It reports the new version and the changelog notes. It does not install while a discovery or scan is running.
- Source installs update with `update.bat` (Windows) or `update.command` / `update.sh` (macOS). If the new code fails to import, the script puts the previous commit back.
- Packaged builds can check a version manifest you configure. The repository is private, so the app does not guess a download URL.

## 1.0.0 — 2026-12-05

- First release. Discover Modbus TCP and serial devices, probe registers, label them from a template, and export a PDF or CSV.
- Read-only. Requests are paced, and timeouts are not split into a flood of single reads.
- Built-in simulator for a full survey without hardware.
- Connections for Modbus TCP, RTU over TCP, RS-232, and RS-485 (2-wire and 4-wire), including Modbus ASCII on serial.
