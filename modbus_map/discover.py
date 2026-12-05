"""Find Modbus units on TCP or RTU without writing to them."""

from __future__ import annotations

import socket
import time
from collections.abc import Callable
from dataclasses import dataclass

from modbus_map.client import ReadOnlyClient
from modbus_map.errors import ReadFailure
from modbus_map.hosts import parse_hosts

Log = Callable[[str], None]
Cancel = Callable[[], bool]


@dataclass
class DiscoveredDevice:
    transport: str
    host: str
    port: int
    serial_port: str
    baud: int
    parity: str
    stopbits: int
    bytesize: int
    unit_id: int
    framing: str = ""
    rts_mode: str = "off"
    echo_suppress: bool = False
    vendor: str = ""
    product_code: str = ""
    revision: str = ""
    product_name: str = ""
    model: str = ""
    vendor_url: str = ""
    user_application: str = ""
    identity_supported: bool = False
    probe_note: str = ""

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def tcp_port_open(host: str, port: int, timeout: float) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((host, int(port)))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def unit_answered(client: ReadOnlyClient, unit_id: int) -> tuple[bool, str]:
    """A unit is present when it answers, including with an exception.

    Gateway exception 0x0A/0x0B and a timeout mean this unit id is not there.
    A timeout on the first function is checked once more with a coil read,
    because a coil-only device is still a device. A gateway 'target failed'
    is trusted and not asked twice.
    """
    saw_timeout = False
    for function in ("holding", "coil"):
        try:
            client.read(function, unit_id, 0, 1)
            return True, f"Responded to {function} read"
        except ReadFailure as exc:
            if exc.kind == "connection":
                raise
            if exc.kind == "gateway":
                return False, exc.message
            if exc.kind == "exception":
                return True, f"Answered {function} read with {exc.message}"
            if exc.kind == "timeout":
                saw_timeout = True
                continue
            return False, exc.message
    if saw_timeout:
        # Raised so the sweep can retry a timeout before calling the unit absent.
        raise ReadFailure("timeout", "timeout")
    return False, "no response"


def discover_tcp(
    *,
    hosts: str,
    port: int = 502,
    unit_start: int = 1,
    unit_end: int = 32,
    timeout: float = 0.8,
    connect_timeout: float = 0.4,
    retries: int = 0,
    delay: float = 0.05,
    stop_after_timeouts: int = 0,
    on_log: Log | None = None,
    cancel: Cancel | None = None,
) -> list[DiscoveredDevice]:
    found: list[DiscoveredDevice] = []
    log = on_log or (lambda _message: None)
    host_list = parse_hosts(hosts)
    units = _unit_range(unit_start, unit_end)
    for host in host_list:
        if cancel and cancel():
            log("Cancelled")
            break
        if not tcp_port_open(host, port, connect_timeout):
            log(f"{host}:{port} closed")
            continue
        log(f"{host}:{port} open — sweeping unit IDs {units[0]}–{units[-1]}")
        try:
            with ReadOnlyClient(transport="tcp", host=host, port=port, timeout=timeout, framing="socket") as client:
                found.extend(
                    _sweep(
                        client,
                        units,
                        transport="tcp",
                        host=host,
                        port=port,
                        serial_port="",
                        baud=0,
                        parity="N",
                        stopbits=1,
                        bytesize=8,
                        framing="socket",
                        retries=retries,
                        delay=delay,
                        stop_after_timeouts=stop_after_timeouts,
                        log=log,
                        cancel=cancel,
                    )
                )
        except ReadFailure as exc:
            log(f"{host}:{port} connection failed: {exc.message}")
    return found


def discover_rtu_tcp(
    *,
    hosts: str,
    port: int = 4001,
    unit_start: int = 1,
    unit_end: int = 32,
    timeout: float = 0.8,
    connect_timeout: float = 0.4,
    retries: int = 0,
    delay: float = 0.05,
    stop_after_timeouts: int = 0,
    on_log: Log | None = None,
    cancel: Cancel | None = None,
) -> list[DiscoveredDevice]:
    """Raw RTU frames on a TCP socket. This is not Modbus TCP."""
    found: list[DiscoveredDevice] = []
    log = on_log or (lambda _message: None)
    host_list = parse_hosts(hosts)
    units = _unit_range(unit_start, unit_end)
    for host in host_list:
        if cancel and cancel():
            log("Cancelled")
            break
        if not tcp_port_open(host, port, connect_timeout):
            log(f"{host}:{port} closed")
            continue
        log(f"{host}:{port} open (RTU over TCP) — sweeping unit IDs {units[0]}–{units[-1]}")
        try:
            with ReadOnlyClient(transport="rtu_tcp", host=host, port=port, timeout=timeout, framing="rtu") as client:
                found.extend(
                    _sweep(
                        client,
                        units,
                        transport="rtu_tcp",
                        host=host,
                        port=port,
                        serial_port="",
                        baud=0,
                        parity="N",
                        stopbits=1,
                        bytesize=8,
                        framing="rtu",
                        retries=retries,
                        delay=delay,
                        stop_after_timeouts=stop_after_timeouts,
                        log=log,
                        cancel=cancel,
                    )
                )
        except ReadFailure as exc:
            log(f"{host}:{port} connection failed: {exc.message}")
    return found


def discover_serial(
    *,
    kind: str = "rs232",
    framing: str = "rtu",
    serial_port: str,
    baud: int = 9600,
    parity: str = "N",
    stopbits: float = 1,
    bytesize: int = 8,
    rts_mode: str = "off",
    echo_suppress: bool = False,
    unit_start: int = 1,
    unit_end: int = 32,
    timeout: float = 0.4,
    retries: int = 0,
    delay: float = 0.05,
    stop_after_timeouts: int = 8,
    on_log: Log | None = None,
    cancel: Cancel | None = None,
) -> list[DiscoveredDevice]:
    log = on_log or (lambda _message: None)
    units = _unit_range(unit_start, unit_end)
    frame = "ASCII" if framing == "ascii" else "RTU"
    log(
        f"{serial_port} {kind} {frame} @ {baud} {bytesize}{parity.upper()}{stopbits} — "
        f"sweeping slave IDs {units[0]}–{units[-1]}"
    )
    with ReadOnlyClient(
        transport=kind,
        serial_port=serial_port,
        baudrate=baud,
        parity=parity,
        stopbits=stopbits,
        bytesize=bytesize,
        timeout=timeout,
        framing=framing,
        rts_mode=rts_mode,
        echo_suppress=echo_suppress,
    ) as client:
        return _sweep(
            client,
            units,
            transport=kind,
            host="",
            port=0,
            serial_port=serial_port,
            baud=baud,
            parity=parity,
            stopbits=int(stopbits) if float(stopbits) == int(stopbits) else stopbits,
            bytesize=bytesize,
            framing=framing,
            rts_mode=rts_mode,
            echo_suppress=echo_suppress,
            retries=retries,
            delay=delay,
            stop_after_timeouts=stop_after_timeouts,
            log=log,
            cancel=cancel,
        )


def discover_rtu(
    *,
    serial_port: str,
    baud: int = 9600,
    parity: str = "N",
    stopbits: int = 1,
    bytesize: int = 8,
    unit_start: int = 1,
    unit_end: int = 247,
    timeout: float = 0.4,
    retries: int = 0,
    delay: float = 0.05,
    stop_after_timeouts: int = 8,
    on_log: Log | None = None,
    cancel: Cancel | None = None,
) -> list[DiscoveredDevice]:
    return discover_serial(
        kind="rs232",
        framing="rtu",
        serial_port=serial_port,
        baud=baud,
        parity=parity,
        stopbits=stopbits,
        bytesize=bytesize,
        unit_start=unit_start,
        unit_end=unit_end,
        timeout=timeout,
        retries=retries,
        delay=delay,
        stop_after_timeouts=stop_after_timeouts,
        on_log=on_log,
        cancel=cancel,
    )


def _sweep(
    client: ReadOnlyClient,
    units: list[int],
    *,
    transport: str,
    host: str,
    port: int,
    serial_port: str,
    baud: int,
    parity: str,
    stopbits: int,
    bytesize: int,
    framing: str = "",
    rts_mode: str = "off",
    echo_suppress: bool = False,
    retries: int,
    delay: float,
    stop_after_timeouts: int,
    log: Log,
    cancel: Cancel | None,
) -> list[DiscoveredDevice]:
    found: list[DiscoveredDevice] = []
    consecutive_timeouts = 0
    for unit_id in units:
        if cancel and cancel():
            log("Cancelled")
            break
        present, note = _probe(client, unit_id, retries, delay)
        if delay:
            time.sleep(delay)
        if not present:
            if note == "timeout":
                consecutive_timeouts += 1
                log(f"Unit {unit_id}: no response")
                if stop_after_timeouts and consecutive_timeouts >= stop_after_timeouts:
                    log(
                        f"Stopped after {consecutive_timeouts} consecutive timeouts. "
                        "Raise the limit, or turn it off when unit IDs are sparse "
                        "(a gateway often is)."
                    )
                    break
            else:
                consecutive_timeouts = 0
                log(f"Unit {unit_id}: not present ({note})")
            continue
        consecutive_timeouts = 0
        identity: dict[str, str] | None = None
        try:
            identity = _identify(client, unit_id, retries, delay)
        except ReadFailure as exc:
            note = f"{note}; device identification {exc.kind}"
            log(f"Unit {unit_id}: present, identification {exc.kind}")
        if delay:
            time.sleep(delay)
        device = DiscoveredDevice(
            transport=transport,
            host=host,
            port=port,
            serial_port=serial_port,
            baud=baud,
            parity=parity,
            stopbits=stopbits,
            bytesize=bytesize,
            framing=framing,
            rts_mode=rts_mode,
            echo_suppress=echo_suppress,
            unit_id=unit_id,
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
        found.append(device)
        label = " ".join(
            part
            for part in (device.vendor, device.product_code or device.model, device.user_application)
            if part
        )
        if device.identity_supported:
            log(f"Unit {unit_id}: {label or 'present, no identity strings'}")
        else:
            log(f"Unit {unit_id}: present, no Read Device Identification")
    return found


def _probe(client: ReadOnlyClient, unit_id: int, retries: int, delay: float) -> tuple[bool, str]:
    last: ReadFailure | None = None
    attempts = max(1, retries + 1)
    for attempt in range(attempts):
        try:
            return unit_answered(client, unit_id)
        except ReadFailure as exc:
            last = exc
            if exc.kind != "timeout" or attempt + 1 >= attempts:
                break
            if delay:
                time.sleep(delay)
    if last and last.kind == "connection":
        raise last
    if last and last.kind != "timeout":
        return False, last.message
    return False, "timeout"


def _identify(
    client: ReadOnlyClient, unit_id: int, retries: int, delay: float
) -> dict[str, str] | None:
    last: ReadFailure | None = None
    attempts = max(1, retries + 1)
    for attempt in range(attempts):
        try:
            return client.read_identity(unit_id)
        except ReadFailure as exc:
            last = exc
            if exc.kind not in ("timeout", "connection") or attempt + 1 >= attempts:
                raise
            if delay:
                time.sleep(delay)
            if exc.kind == "connection":
                client.connect()
    if last:
        raise last
    return None


def _unit_range(start: int, end: int) -> list[int]:
    if not 1 <= int(start) <= 247 or not 1 <= int(end) <= 247:
        raise ValueError("Unit IDs must be 1..247 (0 is broadcast and is not read)")
    if int(end) < int(start):
        raise ValueError("Unit ID range goes backwards")
    return list(range(int(start), int(end) + 1))
