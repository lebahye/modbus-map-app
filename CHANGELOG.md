# Changelog

All notable changes to Modbus MAP are listed here. The version in the app is the same number.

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
