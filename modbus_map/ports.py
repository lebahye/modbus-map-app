"""List serial ports the operating system is currently offering.

Windows reports COMx, Linux /dev/ttyUSB* and /dev/ttyACM*, macOS both
/dev/cu.* (the one to open) and /dev/tty.*. Descriptions come from the
USB adapter, so an FTDI or CP210x dongle is recognizable without guessing.
"""

from __future__ import annotations


def list_serial_ports() -> list[dict]:
    try:
        from serial.tools.list_ports import comports
    except Exception:
        return []
    ports = []
    for port in comports():
        ports.append(
            {
                "device": port.device,
                "description": port.description or "",
                "hwid": port.hwid or "",
                "manufacturer": getattr(port, "manufacturer", None) or "",
            }
        )
    ports.sort(key=lambda item: item["device"])
    return ports
