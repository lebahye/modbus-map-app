"""One read, explained in plain language.

This is the Test connection button. It does not scan and it does not write.
"""

from __future__ import annotations

from modbus_map.client import SERIAL_TRANSPORTS, ReadOnlyClient
from modbus_map.errors import ReadFailure
from modbus_map.framing import buffer_has_valid_rtu


def probe_connection(params: dict) -> dict:
    transport = str(params.get("transport") or "tcp")
    framing = str(params.get("framing") or "")
    unit = int(params.get("test_unit") or params.get("unit_start") or 1)
    address = int(params.get("test_address") or 0)
    function = str(params.get("test_function") or "holding")
    if function not in ("holding", "input", "coil", "discrete"):
        raise ValueError("Test read must be holding, input, coil, or discrete")
    if not 1 <= unit <= 247:
        raise ValueError("Unit ID must be 1..247")
    if not 0 <= address <= 65535:
        raise ValueError("Address must be 0..65535")
    client = _client(params, transport, framing)
    serial = transport in SERIAL_TRANSPORTS or transport == "rtu"
    try:
        with client:
            try:
                values = client.read(function, unit, address, 1)
            except ReadFailure as exc:
                return _explain(exc, client, unit, address, function, serial, framing)
    except ReadFailure as exc:
        return _explain(exc, client, unit, address, function, serial, framing)
    return {
        "ok": True,
        "link": "up",
        "title": "Connection works",
        "message": (
            f"Unit {unit} answered one {function} read at address {address}. "
            f"The raw value was {values[0]}."
        ),
        "hint": "",
    }


def _client(params: dict, transport: str, framing: str) -> ReadOnlyClient:
    return ReadOnlyClient(
        transport=transport,
        host=str(params.get("host") or params.get("hosts") or "") or None,
        port=int(params.get("port") or (502 if transport == "tcp" else 4001)),
        serial_port=str(params.get("serial_port") or "") or None,
        baudrate=int(params.get("baud") or params.get("baudrate") or 9600),
        parity=str(params.get("parity") or "N"),
        stopbits=float(params.get("stopbits") or 1),
        bytesize=int(params.get("bytesize") or 8),
        timeout=float(params.get("timeout") or 1),
        framing=framing,
        rts_mode=str(params.get("rts_mode") or "off"),
        echo_suppress=bool(params.get("echo_suppress")),
    )


def _explain(
    exc: ReadFailure,
    client: ReadOnlyClient,
    unit: int,
    address: int,
    function: str,
    serial: bool,
    framing: str,
) -> dict:
    received = b"".join(client.rx_chunks)
    if exc.kind == "busy":
        return _down("Port is busy", exc.message, "Only one program can hold a serial port at a time.")
    if exc.kind == "timeout" and received and framing != "ascii" and not buffer_has_valid_rtu(received):
        return _down(
            "CRC error",
            "Bytes came back, but they were not a valid Modbus RTU frame. The CRC did not match.",
            "This usually means the baud rate, parity, or stop bits do not match the device, or the line is noisy. "
            "On RS-485, also check that A and B are not swapped.",
        )
    if exc.kind == "timeout":
        if serial:
            return _down(
                "No response",
                f"Unit {unit} did not answer before the timeout.",
                "Check the unit ID, baud, parity, and stop bits. On RS-232, confirm TX/RX and ground. "
                "On RS-485, confirm A/B, that exactly one pair of termination resistors is fitted, and that the shield is grounded at one end.",
            )
        return _down(
            "No response",
            f"Unit {unit} did not answer before the timeout.",
            "The TCP connection may be up while the unit ID is wrong, or the gateway is pointed at a serial line that is not talking. "
            "For RTU-over-TCP the gateway must send raw RTU frames, not Modbus TCP.",
        )
    if exc.kind == "exception" and exc.code == 2:
        return {
            "ok": False,
            "link": "up",
            "title": "Illegal address",
            "message": (
                f"The device at unit {unit} answered, but {function} address {address} is not valid "
                "(illegal data address)."
            ),
            "hint": "The connection itself is working. Pick another address, or run a register scan.",
        }
    if exc.kind == "exception" and exc.code == 1:
        return {
            "ok": False,
            "link": "up",
            "title": "Function not supported",
            "message": f"Unit {unit} answered, but it rejected a {function} read (illegal function).",
            "hint": "Try a different table. Coils, discrete inputs, input registers, and holding registers are separate.",
        }
    if exc.kind == "gateway" or (exc.kind == "exception" and exc.code in (10, 11)):
        return _down(
            "Wrong unit ID",
            f"Something answered, but unit {unit} is not there (gateway target failed, or no device at that id).",
            "On a gateway or an RS-485 bus, each device has its own unit ID from 1 to 247. Try the ID printed on the device.",
        )
    if exc.kind == "protocol" and "device id" in exc.message.lower():
        return _down(
            "Wrong unit ID",
            f"A device answered, but not as unit {unit}.",
            "The unit ID in the response did not match the one that was asked. Check the ID and, on a bus, that only one device uses it.",
        )
    if exc.kind == "connection":
        return _down("Could not connect", exc.message, "")
    return _down("Read failed", exc.message or "The read did not succeed.", "")


def _down(title: str, message: str, hint: str) -> dict:
    return {"ok": False, "link": "down", "title": title, "message": message, "hint": hint}
