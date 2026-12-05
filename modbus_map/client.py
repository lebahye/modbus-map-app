"""Read-only Modbus client.

This module intentionally has no write methods. Function codes 5, 6, 15, and 16
are never built. The simulator also rejects them, and the tests check both.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from pymodbus.client import ModbusSerialClient, ModbusTcpClient
from pymodbus.exceptions import ConnectionException, ModbusIOException
from pymodbus.framer import FramerType

from modbus_map.errors import ReadFailure
from modbus_map.guard import install_guard
from modbus_map.timing import rtu_delays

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


SERIAL_TRANSPORTS = {"rtu", "rs232", "rs485_2", "rs485_4"}
TCP_TRANSPORTS = {"tcp", "rtu_tcp"}


class ReadOnlyClient:
    """A read-only session: Modbus TCP, RTU-over-TCP, or serial RTU/ASCII.

    `transport` is the wire. `framing` is socket (MBAP), rtu, or ascii.
    RS-485 2-wire defaults are applied by the caller via `rts_mode`.
    """

    def __init__(
        self,
        *,
        transport: str,
        host: str | None = None,
        port: int = 502,
        serial_port: str | None = None,
        baudrate: int = 9600,
        parity: str = "N",
        stopbits: float = 1,
        bytesize: int = 8,
        timeout: float = 1.0,
        framing: str = "",
        rts_mode: str = "off",
        echo_suppress: bool = False,
    ) -> None:
        self.transport = transport
        self.framing = framing or ("socket" if transport == "tcp" else "rtu")
        self.serial_port = serial_port or ""
        self.baudrate = int(baudrate)
        self.parity = parity
        self.stopbits = float(stopbits)
        self.bytesize = int(bytesize)
        self.rts_mode = rts_mode if rts_mode in ("off", "toggle") else "off"
        self.echo_suppress = bool(echo_suppress)
        self.rx_chunks: list[bytes] = []
        if transport == "tcp":
            if not host:
                raise ValueError("TCP needs a host")
            self._client: Any = ModbusTcpClient(
                host,
                port=int(port),
                framer=FramerType.SOCKET,
                timeout=float(timeout),
                retries=0,
                trace_packet=self._trace,
            )
        elif transport == "rtu_tcp":
            if not host:
                raise ValueError("RTU-over-TCP needs a host")
            self._client = ModbusTcpClient(
                host,
                port=int(port),
                framer=FramerType.RTU,
                timeout=float(timeout),
                retries=0,
                trace_packet=self._trace,
            )
        elif transport in SERIAL_TRANSPORTS:
            if not serial_port:
                raise ValueError("A serial connection needs a port")
            framer = FramerType.ASCII if self.framing == "ascii" else FramerType.RTU
            self._client = ModbusSerialClient(
                serial_port,
                framer=framer,
                baudrate=self.baudrate,
                parity=parity,
                stopbits=stopbits,
                bytesize=self.bytesize,
                handle_local_echo=self.echo_suppress,
                timeout=float(timeout),
                retries=0,
                trace_packet=self._trace,
            )
        else:
            raise ValueError(f"Unknown transport: {transport}")
        # A long sweep of missing unit IDs must not make pymodbus drop the socket.
        self._client.set_max_no_responses(10_000)
        # Every later request, including a write_* call on the wrapped client,
        # is checked inside pdu_send before a frame is built or transmitted.
        install_guard(self._client)

    def _trace(self, sending: bool, data: bytes) -> bytes:
        if not sending and data:
            self.rx_chunks.append(bytes(data))
        return data

    def connect(self) -> None:
        if self.transport in SERIAL_TRANSPORTS:
            _preflight_serial(self)
        try:
            ok = self._client.connect()
        except Exception as exc:  # serial ports raise rather than return False
            raise _serial_failure(exc) from exc
        if not ok:
            if self.transport in SERIAL_TRANSPORTS:
                raise _serial_failure(_open_error(self) or Exception("Could not open the Modbus connection"))
            raise ReadFailure("connection", "Could not open the Modbus connection")
        if self.transport in SERIAL_TRANSPORTS and self.framing != "ascii":
            _arm_rtu_timing(self._client.socket, self)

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


def _open_error(client: ReadOnlyClient) -> Exception | None:
    import serial

    try:
        probe = serial.serial_for_url(
            client.serial_port,
            baudrate=client.baudrate,
            bytesize=client.bytesize,
            parity=client.parity,
            stopbits=client.stopbits,
            timeout=0.1,
            exclusive=True,
        )
    except Exception as exc:
        return exc
    probe.close()
    return None


def _preflight_serial(client: ReadOnlyClient) -> None:
    """Open the port once ourselves so a busy or missing port has a clear cause.

    pymodbus swallows the serial exception and only reports that connect failed.
    """
    import serial

    try:
        probe = serial.Serial(
            client.serial_port,
            baudrate=client.baudrate,
            bytesize=client.bytesize,
            parity=client.parity,
            stopbits=client.stopbits,
            timeout=0.1,
            exclusive=True,
        )
    except Exception as exc:
        raise _serial_failure(exc) from exc
    probe.close()


def _error_codes(exc: BaseException | None) -> tuple[int | None, int | None]:
    """Return (winerror, errno), including a chained cause that still has them."""
    winerror = None
    errno_no = None
    current: BaseException | None = exc
    for _ in range(4):
        if current is None:
            break
        if winerror is None:
            value = getattr(current, "winerror", None)
            if isinstance(value, int):
                winerror = value
        if errno_no is None:
            value = getattr(current, "errno", None)
            if not isinstance(value, int):
                args = getattr(current, "args", ())
                value = args[0] if args and isinstance(args[0], int) else None
            if isinstance(value, int):
                errno_no = value
        current = current.__cause__
    return winerror, errno_no


def _port_is_locked(exc: Exception) -> bool:
    """True when the open failed because another holder already has the port.

    pyserial takes the lock with flock(LOCK_EX | LOCK_NB). The failure is
    EAGAIN, which is 11 on Linux and 35 on macOS, and the macOS text is
    "Resource temporarily unavailable" rather than "busy". Hard-coding 11
    therefore reports a locked macOS pseudo-terminal as a generic connect error.
    """
    import errno

    text = str(exc) or ""
    lowered = text.lower()
    winerror, errno_no = _error_codes(exc)
    if winerror in (32, 33):  # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION
        return True
    if errno_no in (errno.EBUSY, errno.EAGAIN, errno.EWOULDBLOCK):
        return True
    if any(phrase in lowered for phrase in ("busy", "in use", "being used")):
        return True
    # Wrapper dropped the numeric errno and kept pyserial's flock message.
    if ("exclusively lock" in lowered or "exclusive lock" in lowered) and (
        "unavailable" in lowered or "would block" in lowered or "busy" in lowered
    ):
        return True
    return False


def _serial_failure(exc: Exception) -> ReadFailure:
    text = str(exc) or exc.__class__.__name__
    lowered = text.lower()
    winerror, errno_no = _error_codes(exc)
    if _port_is_locked(exc):
        return ReadFailure(
            "busy",
            "That serial port is already open in another program. Close the other tool and try again.",
        )
    if winerror == 5 or "access is denied" in lowered:
        return ReadFailure(
            "busy",
            "Access to that serial port was denied. On Windows this usually means another program has the COM port open.",
        )
    if errno_no in (1, 13) or "permission denied" in lowered:
        return ReadFailure(
            "connection",
            "This user cannot open that serial port. On Linux the account usually needs the dialout group. "
            "On macOS, open the /dev/cu.* port rather than /dev/tty.*, and confirm the USB serial driver is installed.",
        )
    if errno_no == 2 or any(
        phrase in lowered for phrase in ("no such file", "cannot find the file", "filenotfound", "file not found")
    ):
        return ReadFailure(
            "connection",
            "That serial port does not exist. Windows names look like COM3. "
            "macOS callout ports look like /dev/cu.usbserial-xxxx. Linux is often /dev/ttyUSB0 or /dev/ttyACM0.",
        )
    return ReadFailure("connection", text)


def _arm_rtu_timing(ser: Any, client: ReadOnlyClient) -> None:
    """Apply the RTU 1.5 / 3.5 character gaps, and optional RTS direction control."""
    if ser is None or getattr(ser, "_modbus_map_armed", False):
        return
    inter_character, inter_frame = rtu_delays(client.baudrate, client.bytesize, client.parity, client.stopbits)
    try:
        ser.inter_byte_timeout = inter_character
    except Exception:
        pass
    character = inter_character / 1.5
    state = {"last": 0.0}
    original = ser.write

    def write(data: bytes) -> int:
        if state["last"]:
            wait = inter_frame - (time.monotonic() - state["last"])
            if wait > 0:
                time.sleep(wait)
        toggle = client.rts_mode == "toggle"
        if toggle:
            _set_rts(ser, True)
        try:
            count = original(data)
            try:
                ser.flush()
            except Exception:
                pass
            nbytes = len(data) if isinstance(data, (bytes, bytearray)) else int(count or 0)
            if nbytes:
                time.sleep(nbytes * character)
            return int(count or 0)
        finally:
            if toggle:
                _set_rts(ser, False)
            state["last"] = time.monotonic()

    ser.write = write
    ser._modbus_map_armed = True
    if client.rts_mode == "toggle":
        _set_rts(ser, False)


def _set_rts(ser: Any, value: bool) -> None:
    """Some USB adapters and pseudo-terminals have no RTS pin. Skipping it beats failing the read."""
    try:
        ser.rts = value
    except Exception:
        return
