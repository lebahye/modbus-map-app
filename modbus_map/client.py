"""Read-only Modbus client.

This module intentionally has no write methods. Function codes 5, 6, 15, and 16
are never built. The simulator also rejects them, and the tests check both.
"""

from __future__ import annotations

import logging
from typing import Any

from pymodbus.client import ModbusSerialClient, ModbusTcpClient
from pymodbus.exceptions import ConnectionException, ModbusIOException

from modbus_map.errors import ReadFailure

logging.getLogger("pymodbus").setLevel(logging.CRITICAL)

_IDENTITY_OBJECTS = {
    0: "vendor",
    1: "product_code",
    2: "revision",
    3: "vendor_url",
    4: "product_name",
    5: "model",
    6: "user_application",
}

_GATEWAY_CODES = {0x0A, 0x0B}


class ReadOnlyClient:
    """A Modbus TCP or RTU session that can only read."""

    def __init__(
        self,
        *,
        transport: str,
        host: str | None = None,
        port: int = 502,
        serial_port: str | None = None,
        baudrate: int = 9600,
        parity: str = "N",
        stopbits: int = 1,
        bytesize: int = 8,
        timeout: float = 1.0,
    ) -> None:
        self.transport = transport
        if transport == "tcp":
            if not host:
                raise ValueError("TCP needs a host")
            self._client: Any = ModbusTcpClient(
                host, port=int(port), timeout=float(timeout), retries=0
            )
        elif transport == "rtu":
            if not serial_port:
                raise ValueError("RTU needs a serial port")
            self._client = ModbusSerialClient(
                serial_port,
                baudrate=int(baudrate),
                parity=parity,
                stopbits=int(stopbits),
                bytesize=int(bytesize),
                timeout=float(timeout),
                retries=0,
            )
        else:
            raise ValueError(f"Unknown transport: {transport}")
        # A long sweep of missing unit IDs must not make pymodbus drop the socket.
        self._client.set_max_no_responses(10_000)

    def connect(self) -> None:
        try:
            ok = self._client.connect()
        except Exception as exc:  # serial ports raise rather than return False
            raise ReadFailure("connection", str(exc)) from exc
        if not ok:
            raise ReadFailure("connection", "Could not open the Modbus connection")

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass

    def __enter__(self) -> "ReadOnlyClient":
        self.connect()
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def read(self, function: str, unit_id: int, address: int, count: int) -> list[int]:
        """Read coils, discrete inputs, holding registers, or input registers.

        Returns 0/1 for bits and raw uint16 values for registers.
        """
        try:
            return self._read_once(function, unit_id, address, count)
        except ReadFailure as exc:
            if exc.kind != "connection":
                raise
            self.connect()
            return self._read_once(function, unit_id, address, count)

    def read_identity(self, unit_id: int) -> dict[str, str] | None:
        """FC 43/14 Read Device Identification.

        Returns None when the device does not implement it. Raises ReadFailure
        on timeout or a dropped connection.
        """
        last_unsupported = False
        for read_code in (2, 1):
            try:
                response = self._client.read_device_information(
                    read_code=read_code, device_id=int(unit_id)
                )
            except (ConnectionException, ModbusIOException, OSError) as exc:
                raise _map_io(exc) from exc
            if getattr(response, "isError", lambda: False)():
                code = int(getattr(response, "exception_code", 0) or 0)
                if code in _GATEWAY_CODES:
                    raise ReadFailure("gateway", _exception_text(response), code)
                if code in (1, 2, 3):
                    last_unsupported = True
                    continue
                raise ReadFailure("exception", _exception_text(response), code or None)
            parsed = _parse_identity(response)
            if parsed:
                return parsed
        if last_unsupported:
            return None
        return None

    def _read_once(self, function: str, unit_id: int, address: int, count: int) -> list[int]:
        method = {
            "coil": self._client.read_coils,
            "discrete": self._client.read_discrete_inputs,
            "holding": self._client.read_holding_registers,
            "input": self._client.read_input_registers,
        }.get(function)
        if method is None:
            raise ValueError(f"Unknown function: {function}")
        try:
            response = method(int(address), count=int(count), device_id=int(unit_id))
        except (ConnectionException, ModbusIOException, OSError) as exc:
            raise _map_io(exc) from exc
        if getattr(response, "isError", lambda: False)():
            code = int(getattr(response, "exception_code", 0) or 0)
            kind = "gateway" if code in _GATEWAY_CODES else "exception"
            raise ReadFailure(kind, _exception_text(response), code or None)
        if function in ("coil", "discrete"):
            bits = list(getattr(response, "bits", []) or [])
            if len(bits) < count:
                raise ReadFailure("protocol", f"{function} read returned {len(bits)} of {count}")
            return [1 if bit else 0 for bit in bits[:count]]
        registers = list(getattr(response, "registers", []) or [])
        if len(registers) < count:
            raise ReadFailure("protocol", f"{function} read returned {len(registers)} of {count}")
        return [int(value) & 0xFFFF for value in registers[:count]]


def _map_io(exc: Exception) -> ReadFailure:
    text = str(exc) or exc.__class__.__name__
    lowered = text.lower()
    if isinstance(exc, ConnectionException) or "connect" in lowered or "broken pipe" in lowered:
        return ReadFailure("connection", text)
    if "decode" in lowered or "transaction" in lowered or "device id" in lowered:
        return ReadFailure("protocol", text)
    return ReadFailure("timeout", text)


def _exception_text(response: object) -> str:
    code = int(getattr(response, "exception_code", 0) or 0)
    names = {
        1: "illegal function",
        2: "illegal data address",
        3: "illegal data value",
        4: "device failure",
        6: "device busy",
        10: "gateway path unavailable",
        11: "gateway target failed to respond",
    }
    label = names.get(code, "exception")
    return f"Modbus {label} ({code})" if code else str(response)


def _parse_identity(response: object) -> dict[str, str]:
    information = getattr(response, "information", {}) or {}
    parsed: dict[str, str] = {}
    for object_id, field in _IDENTITY_OBJECTS.items():
        if object_id not in information:
            continue
        parsed[field] = _as_text(information[object_id])
    return parsed


def _as_text(value: object) -> str:
    if isinstance(value, list):
        return _as_text(value[0]) if value else ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace").strip("\x00").strip()
    return str(value).strip()
