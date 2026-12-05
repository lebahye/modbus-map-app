"""One device on a cable: serial auto-detect, and Ethernet with no DHCP.

The app never changes the computer's network settings and never sends a
Modbus write. Unit 0 is the broadcast address, so it is not queried.
"""

from __future__ import annotations

import ipaddress
import json
import socket
import struct
import sys
import time
from collections.abc import Callable
from pathlib import Path

from modbus_map.client import SERIAL_TRANSPORTS, ReadOnlyClient
from modbus_map.discover import DiscoveredDevice, _identify, _probe
from modbus_map.errors import ReadFailure

Log = Callable[[str], None]
Cancel = Callable[[], bool]
Probe = Callable[..., DiscoveredDevice | None]

# Common baud rates, most likely first. 1200 is left out of the sweep on purpose:
# it is still available when the technician sets it by hand.
BAUD_ORDER = (9600, 19200, 38400, 57600, 115200, 4800, 2400)
LINE_ORDER = (
    (8, "N", 1.0),
    (8, "E", 1.0),
    (8, "O", 1.0),
    (8, "N", 2.0),
)
FRAMING_ORDER = ("rtu", "ascii")
LIKELY_UNITS = (1, 2, 247)

# Specific factory addresses inside the families technicians meet, not every host.
FACTORY_HOSTS = (
    "192.168.1.1",
    "192.168.1.2",
    "192.168.1.10",
    "192.168.1.100",
    "192.168.1.101",
    "192.168.1.254",
    "192.168.0.1",
    "192.168.0.2",
    "192.168.0.10",
    "192.168.0.100",
    "192.168.0.254",
    "10.0.0.1",
    "10.0.0.2",
    "10.0.0.10",
    "10.0.0.100",
    "10.1.1.1",
    "192.168.100.1",
    "172.16.0.1",
)

WINDOWS_STATIC_IP = (
    "Open Settings, then Network & internet, then Ethernet.",
    "Select the adapter that is plugged into the device. It may say Unidentified network.",
    "Next to IP assignment, choose Edit, then Manual.",
    "Turn IPv4 on. Enter an address on the device's subnet, for example 192.168.1.20, and mask 255.255.255.0. Leave the gateway blank unless the device manual names one. Do not use the address printed on the device; that address belongs to the device, not the laptop.",
    "Save, then come back here and refresh. Modbus MAP does not change these settings.",
)
MACOS_STATIC_IP = (
    "Open System Settings, then Network.",
    "Select the Ethernet or USB Ethernet service for the cable that is plugged into the device. If it is missing, the adapter driver is not loaded.",
    "Open Details (older macOS calls this Advanced), then TCP/IP.",
    "Set Configure IPv4 to Manually. Enter an address on the device's subnet, for example 192.168.1.20, and subnet mask 255.255.255.0. Leave Router empty unless the manual names one.",
    "Click OK, then Apply if macOS asks. Come back here and refresh. Modbus MAP does not change these settings.",
)

WIRING = {
    "rs232": {
        "title": "RS-232",
        "points": (
            "Three wires are the usual minimum. On a PC serial port (DB9, wired as DTE) pin 2 is receive (RXD), pin 3 is transmit (TXD), and pin 5 is signal ground (GND).",
            "A straight cable connects pin 2 to pin 2 and pin 3 to pin 3. A null-modem cable swaps them, so the laptop's TX lands on the device's RX. Many field devices are also DTE and need the swap. If the baud rate is right and nothing answers, swap TX and RX.",
            "Leave out the ground and the link looks like a timeout or a CRC error even when the baud rate matches.",
            "RS-232 signal levels are not RS-485. Do not land an RS-232 TX on an RS-485 A/B terminal.",
        ),
    },
    "rs485": {
        "title": "RS-485",
        "points": (
            "The data pair is differential. Vendors do not agree on names: A may be the same pin another drawing calls D+ or +. If the baud rate is already right and the line is silent, swap the two data wires at one end and try again.",
            "2-wire is one pair, half duplex: both ends talk on the same wires, one at a time. 4-wire is a separate transmit pair and receive pair. Do not mix the two on one cable.",
            "Termination is a resistor of about 120 ohms across the pair at each end of the cable, two resistors total, not one on every device. A short bench lead often works with none.",
            "Biasing is a pull-up and a pull-down, usually in one place, so the pair sits idle when nobody is transmitting. A second bias network fights the first.",
            "Share a signal ground between the adapter and the device. The shield is not that ground. Ground the shield at one end only.",
            "On 2-wire, a USB adapter often needs RTS toggled to turn its driver on. 4-wire usually leaves RTS alone.",
        ),
    },
    "ethernet": {
        "title": "Ethernet",
        "points": (
            "A modern laptop port and a modern device port auto-negotiate. A straight patch cable is the right cable. A crossover cable is not required.",
            "A cable from the laptop straight into the device has no DHCP server in the middle. The laptop needs an address on the device's subnet. A 169.254 address means the computer made one up because nobody offered a lease.",
            "Set that address yourself in the operating system. This app does not change network settings.",
            "Modbus TCP on a device is usually port 502. The unit ID is often 1. The app tries 1, then 2, then 247, and does not write.",
        ),
    },
}


class SearchStopped(RuntimeError):
    """The port is missing, busy, or not permitted. Further baud rates will not help."""


def unit_search_order(preferred: tuple[int, ...] | None = None) -> list[int]:
    """Likely slave IDs first. Unit 0 is broadcast and is never included."""
    first = LIKELY_UNITS if preferred is None else preferred
    ordered: list[int] = []
    seen: set[int] = set()
    for unit in first:
        number = int(unit)
        if number == 0 or not 1 <= number <= 247:
            raise ValueError("Slave IDs are 1..247. Unit 0 is broadcast and is not read.")
        if number in seen:
            continue
        seen.add(number)
        ordered.append(number)
    for number in range(1, 248):
        if number not in seen:
            ordered.append(number)
    return ordered


def line_settings(
    *,
    bauds: tuple[int, ...] | None = None,
    lines: tuple[tuple[int, str, float], ...] | None = None,
    framings: tuple[str, ...] | None = None,
) -> list[dict]:
    chosen_bauds = bauds or BAUD_ORDER
    chosen_lines = lines or LINE_ORDER
    chosen_frames = framings or FRAMING_ORDER
    rows = []
    for baud in chosen_bauds:
        for bytesize, parity, stopbits in chosen_lines:
            for framing in chosen_frames:
                if framing not in ("rtu", "ascii"):
                    raise ValueError("Framing is rtu or ascii")
                rows.append(
                    {
                        "baud": int(baud),
                        "bytesize": int(bytesize),
                        "parity": str(parity).upper(),
                        "stopbits": float(stopbits),
                        "framing": framing,
                    }
                )
    return rows


def describe_line(line: dict) -> str:
    stop = line["stopbits"]
    stop_text = str(int(stop)) if float(stop) == int(stop) else str(stop)
    frame = "ASCII" if line["framing"] == "ascii" else "RTU"
    return f"{line['baud']} {line['bytesize']}{line['parity']}{stop_text} {frame}"


def autodetect_serial(
    *,
    serial_port: str,
    kind: str = "rs232",
    timeout: float = 0.2,
    delay: float = 0.04,
    rts_mode: str | None = None,
    echo_suppress: bool = False,
    bauds: tuple[int, ...] | None = None,
    lines: tuple[tuple[int, str, float], ...] | None = None,
    framings: tuple[str, ...] | None = None,
    units: list[int] | None = None,
    probe: Probe | None = None,
    on_log: Log | None = None,
    cancel: Cancel | None = None,
) -> DiscoveredDevice | None:
    """Try common line settings and slave IDs. Stop at the first answer.

    `probe`, when set, replaces the serial open. Tests use it to simulate a
    device that answers only at one baud, parity, and slave ID.
    """
    if kind not in SERIAL_TRANSPORTS or kind == "rtu":
        if kind not in ("rs232", "rs485_2", "rs485_4"):
            raise ValueError("Direct serial is RS-232, RS-485 2-wire, or RS-485 4-wire")
    if not serial_port:
        raise ValueError("Choose a serial port")
    if rts_mode is None:
        rts_mode = "toggle" if kind == "rs485_2" else "off"
    log = on_log or (lambda _message: None)
    wanted = units if units is not None else unit_search_order()
    for unit in wanted:
        if int(unit) == 0 or not 1 <= int(unit) <= 247:
            raise ValueError("Slave IDs are 1..247. Unit 0 is broadcast and is not read.")
    settings = line_settings(bauds=bauds, lines=lines, framings=framings)
    log(
        f"Auto-detect on {serial_port}. Read-only. "
        f"{len(settings)} line settings, slave IDs {wanted[0]} first. Unit 0 is not queried."
    )
    for index, line in enumerate(settings, start=1):
        if cancel and cancel():
            log("Cancelled")
            return None
        label = describe_line(line)
        log(f"Trying {label} ({index} of {len(settings)})")
        if probe is not None:
            found = _probe_with(probe, wanted, line, kind, serial_port, rts_mode, echo_suppress, delay, log, cancel)
        else:
            try:
                found = _probe_open_line(
                    serial_port=serial_port,
                    kind=kind,
                    line=line,
                    units=wanted,
                    timeout=timeout,
                    delay=delay,
                    rts_mode=rts_mode,
                    echo_suppress=echo_suppress,
                    log=log,
                    cancel=cancel,
                )
            except _LineRejected as exc:
                log(f"  skipped {label}: {exc}")
                continue
        if found is not None:
            log(f"Answer at {label}, unit {found.unit_id}. {found.probe_note}")
            return found
    log("No answer. Check the cable, then try the other wiring notes, or set the baud and unit ID by hand.")
    return None


def _probe_with(probe, units, line, kind, serial_port, rts_mode, echo_suppress, delay, log, cancel):
    for unit in units:
        if cancel and cancel():
            log("Cancelled")
            return None
        hit = probe(
            serial_port=serial_port,
            kind=kind,
            unit=int(unit),
            rts_mode=rts_mode,
            echo_suppress=echo_suppress,
            **line,
        )
        if delay:
            time.sleep(delay)
        if hit is not None:
            return hit
    return None


class _LineRejected(Exception):
    pass


def _probe_open_line(
    *,
    serial_port: str,
    kind: str,
    line: dict,
    units: list[int],
    timeout: float,
    delay: float,
    rts_mode: str,
    echo_suppress: bool,
    log: Log,
    cancel: Cancel | None,
) -> DiscoveredDevice | None:
    client = ReadOnlyClient(
        transport=kind,
        serial_port=serial_port,
        baudrate=line["baud"],
        parity=line["parity"],
        stopbits=line["stopbits"],
        bytesize=line["bytesize"],
        timeout=timeout,
        framing=line["framing"],
        rts_mode=rts_mode,
        echo_suppress=echo_suppress,
    )
    try:
        client.connect()
    except ReadFailure as exc:
        if _port_unusable(exc):
            raise SearchStopped(exc.message) from exc
        raise _LineRejected(exc.message) from exc
    try:
        for index, unit in enumerate(units):
            if cancel and cancel():
                log("Cancelled")
                return None
            if index == 0 or index == len(LIKELY_UNITS) or index % 40 == 0:
                log(f"  slave {unit}")
            try:
                present, note = _probe(client, int(unit), 0, 0)
            except ReadFailure as exc:
                if _port_unusable(exc):
                    raise SearchStopped(exc.message) from exc
                log(f"  slave {unit}: {exc.message}")
                break
            if delay:
                time.sleep(delay)
            if not present:
                continue
            identity = None
            try:
                identity = _identify(client, int(unit), 0, 0)
            except ReadFailure as exc:
                note = f"{note}; identification {exc.kind}"
            stop = line["stopbits"]
            return DiscoveredDevice(
                transport=kind,
                host="",
                port=0,
                serial_port=serial_port,
                baud=line["baud"],
                parity=line["parity"],
                stopbits=int(stop) if float(stop) == int(stop) else stop,
                bytesize=line["bytesize"],
                framing=line["framing"],
                rts_mode=rts_mode,
                echo_suppress=echo_suppress,
                unit_id=int(unit),
                vendor=(identity or {}).get("vendor", ""),
                product_code=(identity or {}).get("product_code", ""),
                revision=(identity or {}).get("revision", ""),
                product_name=(identity or {}).get("product_name", ""),
                model=(identity or {}).get("model", ""),
                vendor_url=(identity or {}).get("vendor_url", ""),
                user_application=(identity or {}).get("user_application", ""),
                identity_supported=identity is not None,
                probe_note=note,
            )
    finally:
        client.close()
    return None


def _port_unusable(exc: ReadFailure) -> bool:
    if exc.kind == "busy":
        return True
    text = exc.message.lower()
    return any(
        phrase in text
        for phrase in ("does not exist", "permission", "cannot open that serial", "access to that serial")
    )


def classify_ipv4(address: str, prefix: int = 0) -> str:
    """none, loopback, link-local, or usable."""
    text = (address or "").strip()
    if not text:
        return "none"
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return "none"
    if not isinstance(ip, ipaddress.IPv4Address):
        return "none"
    if ip.is_loopback:
        return "loopback"
    if ip.is_link_local or text.startswith("169.254."):
        return "link-local"
    if prefix and int(prefix) < 0:
        return "none"
    return "usable"


def subnet_hosts(address: str, prefix: int) -> list[str]:
    """Hosts on a directly attached IPv4 subnet, excluding this computer.

    Prefixes wider than /24 are refused. A /16 has tens of thousands of
    addresses and is not a cable to one device.
    """
    if classify_ipv4(address, prefix) != "usable":
        return []
    if int(prefix) < 24 or int(prefix) > 30:
        return []
    network = ipaddress.ip_network(f"{address}/{int(prefix)}", strict=False)
    own = ipaddress.ip_address(address)
    return [str(host) for host in network.hosts() if host != own]


def factory_hosts_on(address: str, prefix: int) -> list[str]:
    if classify_ipv4(address, prefix) != "usable":
        return []
    try:
        network = ipaddress.ip_network(f"{address}/{int(prefix)}", strict=False)
    except ValueError:
        return []
    own = ipaddress.ip_address(address)
    return [host for host in FACTORY_HOSTS if ipaddress.ip_address(host) in network and ipaddress.ip_address(host) != own]


def ethernet_status(interfaces: list[dict] | None = None) -> dict:
    """What the wired port looks like, and what the technician should do.

    This never changes an address. `interfaces` is injected in tests.
    """
    rows = interfaces if interfaces is not None else read_interfaces()
    wired = [row for row in rows if row.get("kind") == "ethernet"]
    chosen = _pick_interface(wired)
    steps = {"windows": list(WINDOWS_STATIC_IP), "macos": list(MACOS_STATIC_IP)}
    base = {
        "interfaces": wired,
        "static_ip": steps,
        "wiring": {key: {"title": item["title"], "points": list(item["points"])} for key, item in WIRING.items()},
        "factory_hosts": list(FACTORY_HOSTS),
        "port": 502,
        "changes_network_settings": False,
    }
    if chosen is None:
        base.update(
            state="no-interface",
            headline="No wired Ethernet adapter is visible.",
            detail=(
                "A USB Ethernet adapter shows up here after its driver loads. "
                "You can still type the device IP if this computer can already reach it. "
                "Modbus MAP will not change network settings."
            ),
            can_scan_subnet=False,
            local_ip="",
            prefix=0,
            subnet="",
            host_count=0,
            factory_on_subnet=[],
        )
        return base
    state = chosen.get("state") or classify_ipv4(chosen.get("ip") or "", int(chosen.get("prefix") or 0))
    ip = chosen.get("ip") or ""
    prefix = int(chosen.get("prefix") or 0)
    name = chosen.get("name") or "Ethernet"
    if not chosen.get("up", True) and state in ("none", "no-address"):
        state = "down"
    hosts = subnet_hosts(ip, prefix) if state == "usable" else []
    factory = factory_hosts_on(ip, prefix) if state == "usable" else []
    if state == "link-local":
        headline = f"{name} has a link-local address {ip}."
        detail = (
            "The cable has a link, but this computer assigned itself an address in 169.254.0.0/16. "
            "That happens when no DHCP server answers. A device at a factory address such as 192.168.1.1 "
            "is on a different network, so this laptop cannot reach it yet. Set a static address on the "
            "device's subnet. Modbus MAP will not change network settings."
        )
        can_scan = False
    elif state == "down":
        headline = f"{name} is present and the link is down."
        detail = (
            "Check that the cable is seated at the laptop and at the device, and that the device is powered. "
            "Modbus MAP will not change network settings."
        )
        can_scan = False
    elif state != "usable":
        headline = f"{name} has no IPv4 address."
        detail = (
            "If the cable is unplugged or the device is off, connect it and power the device. "
            "If the link is up and the address is still empty, set a static address on the device's subnet. "
            "Modbus MAP will not change network settings."
        )
        can_scan = False
    elif not hosts:
        headline = f"{name} is {ip}/{prefix}, which is too wide to scan as one cable."
        detail = (
            "Enter the device IP. A direct cable is a small subnet, usually a /24. "
            "Modbus MAP will not change network settings."
        )
        can_scan = False
    else:
        network = ipaddress.ip_network(f"{ip}/{prefix}", strict=False)
        headline = f"{name} is {ip}/{prefix}."
        detail = (
            f"Scan {network} ({len(hosts)} addresses, skipping this laptop), "
            "try the factory addresses that sit on it, or enter the device IP. "
            "Port 502. Modbus MAP will not change network settings."
        )
        can_scan = True
        base["subnet"] = str(network)
    base.update(
        state=state,
        headline=headline,
        detail=detail,
        can_scan_subnet=can_scan,
        local_ip=ip,
        prefix=prefix,
        host_count=len(hosts),
        factory_on_subnet=factory,
        interface=name,
    )
    if "subnet" not in base:
        base["subnet"] = ""
    return base


def _pick_interface(wired: list[dict]) -> dict | None:
    if not wired:
        return None

    def rank(row: dict) -> tuple:
        state = row.get("state") or classify_ipv4(row.get("ip") or "", int(row.get("prefix") or 0))
        up = 0 if row.get("up", True) else 1
        order = {"usable": 0, "link-local": 1, "none": 2, "down": 3, "loopback": 4}.get(state, 5)
        return (up, order)

    return sorted(wired, key=rank)[0]


def scan_direct_hosts(
    hosts: list[str],
    *,
    port: int = 502,
    timeout: float = 0.4,
    connect_timeout: float = 0.3,
    delay: float = 0.04,
    on_log: Log | None = None,
    cancel: Cancel | None = None,
) -> list[DiscoveredDevice]:
    """Probe port 502 on each host. Try slave 1, then 2, then 247. Read-only."""
    from modbus_map.discover import discover_tcp, tcp_port_open

    log = on_log or (lambda _message: None)
    found: list[DiscoveredDevice] = []
    for host in hosts:
        if cancel and cancel():
            log("Cancelled")
            break
        if not tcp_port_open(host, port, connect_timeout):
            log(f"{host}:{port} closed")
            if delay:
                time.sleep(delay)
            continue
        log(f"{host}:{port} open — trying slave IDs 1, 2, then 247")
        hit = False
        for unit in LIKELY_UNITS:
            if cancel and cancel():
                log("Cancelled")
                return found
            devices = discover_tcp(
                hosts=host,
                port=port,
                unit_start=unit,
                unit_end=unit,
                timeout=timeout,
                connect_timeout=connect_timeout,
                retries=0,
                delay=0,
                stop_after_timeouts=0,
                on_log=log,
                cancel=cancel,
            )
            if devices:
                found.extend(devices)
                hit = True
                break
            if delay:
                time.sleep(delay)
        if not hit:
            log(f"{host}:{port} is open, but slave 1, 2, and 247 did not answer")
    return found


def read_interfaces() -> list[dict]:
    """Best-effort wired and wireless inventory. Empty when the OS call fails."""
    try:
        if sys.platform == "win32":
            return _windows_interfaces()
        if sys.platform == "darwin":
            return _darwin_interfaces()
        return _linux_interfaces()
    except Exception:
        return []


def _linux_interfaces() -> list[dict]:
    root = Path("/sys/class/net")
    if not root.is_dir():
        return []
    rows = []
    for entry in sorted(root.iterdir()):
        name = entry.name
        if name == "lo":
            continue
        wireless = (entry / "wireless").exists() or (entry / "phy80211").exists()
        virtual = not (entry / "device").exists()
        if wireless:
            kind = "wifi"
        elif virtual:
            kind = "virtual"
        else:
            kind = "ethernet"
        oper = _read_text(entry / "operstate")
        carrier = _read_text(entry / "carrier")
        up = oper == "up" or carrier == "1"
        ip, prefix = _linux_ipv4(name)
        state = classify_ipv4(ip, prefix)
        if not up and state == "none":
            state = "down"
        rows.append(
            {
                "name": name,
                "description": name,
                "kind": kind,
                "up": up,
                "ip": ip,
                "prefix": prefix,
                "state": state,
                "mac": _read_text(entry / "address"),
            }
        )
    return rows


def _linux_ipv4(name: str) -> tuple[str, int]:
    import fcntl

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        packed = struct.pack("256s", name.encode()[:15])
        try:
            addr = fcntl.ioctl(sock.fileno(), 0x8915, packed)
        except OSError:
            return "", 0
        ip = socket.inet_ntoa(addr[20:24])
        try:
            mask = fcntl.ioctl(sock.fileno(), 0x891B, packed)
            prefix = sum(bin(byte).count("1") for byte in mask[20:24])
        except OSError:
            prefix = 24
        return ip, prefix
    finally:
        sock.close()


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def parse_hardware_ports(text: str) -> list[dict]:
    """macOS `networksetup -listallhardwareports`."""
    rows = []
    current: dict = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("Hardware Port:"):
            if current.get("device"):
                rows.append(current)
            current = {"description": line.split(":", 1)[1].strip()}
        elif line.startswith("Device:"):
            current["device"] = line.split(":", 1)[1].strip()
        elif line.startswith("Ethernet Address:"):
            current["mac"] = line.split(":", 1)[1].strip()
    if current.get("device"):
        rows.append(current)
    return rows


def parse_ifconfig_inet(text: str, device: str) -> tuple[str, int, bool]:
    """Return (ipv4, prefix, up) for one interface in ifconfig output."""
    blocks = []
    current: list[str] = []
    for line in text.splitlines():
        if line and not line.startswith((" ", "\t")):
            if current:
                blocks.append(current)
            current = [line]
        else:
            current.append(line)
    if current:
        blocks.append(current)
    for block in blocks:
        head = block[0]
        name = head.split(":", 1)[0]
        if name != device:
            continue
        up = "UP" in head.split(":", 1)[-1]
        ip = ""
        prefix = 0
        for line in block[1:]:
            parts = line.split()
            if "inet" in parts and "inet6" not in parts:
                index = parts.index("inet")
                ip = parts[index + 1]
                if "netmask" in parts:
                    raw = parts[parts.index("netmask") + 1]
                    prefix = _netmask_prefix(raw)
        return ip, prefix, up
    return "", 0, False


def _netmask_prefix(raw: str) -> int:
    text = raw.lower()
    if text.startswith("0x"):
        try:
            value = int(text, 16)
        except ValueError:
            return 0
        return bin(value).count("1")
    try:
        return ipaddress.ip_network(f"0.0.0.0/{text}", strict=False).prefixlen
    except ValueError:
        return 0


def _darwin_interfaces() -> list[dict]:
    import subprocess

    ports = subprocess.run(
        ["networksetup", "-listallhardwareports"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    ifconfig = subprocess.run(
        ["ifconfig", "-a"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    return interfaces_from_darwin(ports.stdout or "", ifconfig.stdout or "")


def interfaces_from_darwin(hardware_text: str, ifconfig_text: str) -> list[dict]:
    rows = []
    for item in parse_hardware_ports(hardware_text):
        device = item["device"]
        description = item.get("description") or device
        lowered = description.lower()
        if "wi-fi" in lowered or "wifi" in lowered or "airport" in lowered:
            kind = "wifi"
        elif "ethernet" in lowered or "lan" in lowered or "usb" in lowered:
            kind = "ethernet"
        else:
            kind = "other"
        ip, prefix, up = parse_ifconfig_inet(ifconfig_text, device)
        state = classify_ipv4(ip, prefix)
        if not up and state == "none":
            state = "down"
        rows.append(
            {
                "name": device,
                "description": description,
                "kind": kind,
                "up": up,
                "ip": ip,
                "prefix": prefix,
                "state": state,
                "mac": item.get("mac") or "",
            }
        )
    return rows


def interfaces_from_windows(payload: list[dict] | dict) -> list[dict]:
    """Normalize Get-NetAdapter / Get-NetIPAddress JSON."""
    items = payload if isinstance(payload, list) else [payload]
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("Name") or "")
        if not name:
            continue
        virtual = bool(item.get("virtual") or item.get("Virtual"))
        media = str(item.get("media") or item.get("MediaType") or item.get("description") or "")
        lowered = media.lower()
        if virtual:
            kind = "virtual"
        elif "wi-fi" in lowered or "wireless" in lowered or "802.11" in lowered:
            kind = "wifi"
        elif "ethernet" in lowered or "802.3" in lowered:
            kind = "ethernet"
        else:
            kind = "other"
        status = str(item.get("status") or item.get("Status") or "")
        up = status.lower() == "up"
        ip = str(item.get("ip") or item.get("IPAddress") or "")
        prefix = int(item.get("prefix") or item.get("PrefixLength") or 0)
        state = classify_ipv4(ip, prefix)
        if not up and state == "none":
            state = "down"
        rows.append(
            {
                "name": name,
                "description": str(item.get("description") or item.get("InterfaceDescription") or name),
                "kind": kind,
                "up": up,
                "ip": ip,
                "prefix": prefix,
                "state": state,
                "mac": str(item.get("mac") or item.get("MacAddress") or ""),
            }
        )
    return rows


def _windows_interfaces() -> list[dict]:
    import subprocess

    script = (
        "Get-NetAdapter | ForEach-Object { "
        "$n = $_; "
        "$ip = Get-NetIPAddress -InterfaceIndex $n.ifIndex -AddressFamily IPv4 "
        "-ErrorAction SilentlyContinue | Select-Object -First 1; "
        "[PSCustomObject]@{ name=$n.Name; description=$n.InterfaceDescription; "
        "status=$n.Status; mac=$n.MacAddress; virtual=[bool]$n.Virtual; "
        "media=$n.MediaType; "
        "ip=$(if ($ip) { $ip.IPAddress } else { '' }); "
        "prefix=$(if ($ip) { $ip.PrefixLength } else { 0 }) } "
        "} | ConvertTo-Json -Compress"
    )
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    raw = (completed.stdout or "").strip()
    if not raw:
        return []
    return interfaces_from_windows(json.loads(raw))


def direct_hosts_for(mode: str, *, host: str = "", status: dict | None = None) -> list[str]:
    """The addresses a direct Ethernet action is allowed to probe."""
    report = status if status is not None else ethernet_status()
    if mode == "host":
        from modbus_map.hosts import parse_hosts

        hosts = parse_hosts(host, limit=8)
        if len(hosts) != 1:
            raise ValueError("Enter one device IP")
        return hosts
    if mode == "subnet":
        if not report.get("can_scan_subnet"):
            raise ValueError(report.get("detail") or "Set a static address on the device's subnet first.")
        return subnet_hosts(report.get("local_ip") or "", int(report.get("prefix") or 0))
    if mode == "factory":
        if report.get("state") != "usable":
            raise ValueError(report.get("detail") or "Set a static address on the device's subnet first.")
        hosts = list(report.get("factory_on_subnet") or [])
        if not hosts:
            raise ValueError(
                "None of the common factory addresses are on this subnet. Enter the device IP, or scan the subnet."
            )
        return hosts
    raise ValueError("Choose subnet, factory, or a single IP")

