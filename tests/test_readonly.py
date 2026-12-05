"""Writes are refused before any byte is transmitted."""

from __future__ import annotations

import ast
import os
import select
import socket
import sys
import threading
import time
from pathlib import Path

import pytest
from pymodbus.pdu.file_message import FileRecord

from modbus_map.client import ReadOnlyClient
from modbus_map.errors import ReadFailure
from modbus_map.guard import ReadOnlyViolation, check_outgoing


def _attempts():
    record = FileRecord(file_number=1, record_number=0, record_data=b"\x00\x01")
    return (
        lambda client: client.write_coil(0, True, device_id=1),
        lambda client: client.write_register(0, 1, device_id=1),
        lambda client: client.write_coils(0, [True, False], device_id=1),
        lambda client: client.write_registers(0, [1, 2], device_id=1),
        lambda client: client.mask_write_register(address=0, and_mask=0xFFFF, or_mask=0x0001, device_id=1),
        lambda client: client.readwrite_registers(
            read_address=0, read_count=1, write_address=0, values=[1], device_id=1
        ),
        lambda client: client.write_file_record([record], device_id=1),
        lambda client: client.diag_restart_communication(False, device_id=1),
        lambda client: client.diag_change_ascii_input_delimeter(device_id=1),
        lambda client: client.diag_force_listen_only(device_id=1),
        lambda client: client.diag_clear_counters(device_id=1),
        lambda client: client.diag_clear_overrun_counter(device_id=1),
        lambda client: client.read_holding_registers(0, count=1, device_id=0),
    )


class _Capture:
    def __init__(self) -> None:
        self.received = bytearray()
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(4)
        self._sock.settimeout(0.3)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            conn.settimeout(0.2)
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(4096)
                except TimeoutError:
                    continue
                except OSError:
                    return
                if not chunk:
                    return
                self.received.extend(chunk)

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=1)


def _refuse_all(raw) -> None:
    for call in _attempts():
        with pytest.raises(ReadOnlyViolation):
            call(raw)


def _prove_reads_then_block_writes(client: ReadOnlyClient, received: bytearray) -> None:
    try:
        client.read("holding", 1, 0, 1)
    except ReadFailure:
        pass
    time.sleep(0.15)
    after_read = len(received)
    assert after_read > 0
    try:
        client.read_identity(1)
    except ReadFailure:
        pass
    time.sleep(0.15)
    assert len(received) > after_read
    frozen = len(received)
    _refuse_all(client._client)
    time.sleep(0.2)
    assert bytes(received)[frozen:] == b""
    assert len(received) == frozen


@pytest.mark.parametrize("transport", ["tcp", "rtu_tcp"])
def test_tcp_writes_transmit_nothing(transport):
    capture = _Capture()
    try:
        client = ReadOnlyClient(transport=transport, host="127.0.0.1", port=capture.port, timeout=0.2)
        with client:
            _prove_reads_then_block_writes(client, capture.received)
    finally:
        capture.close()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no pseudo-terminal for a virtual serial pair")
@pytest.mark.parametrize("framing", ["rtu", "ascii"])
def test_serial_writes_transmit_nothing(framing):
    import pty

    master, slave = pty.openpty()
    name = os.ttyname(slave)
    received = bytearray()
    stop = threading.Event()

    def reader() -> None:
        while not stop.is_set():
            ready, _, _ = select.select([master], [], [], 0.1)
            if not ready:
                continue
            try:
                chunk = os.read(master, 512)
            except OSError:
                return
            if chunk:
                received.extend(chunk)

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    try:
        client = ReadOnlyClient(
            transport="rs232",
            serial_port=name,
            framing=framing,
            timeout=0.2,
            baudrate=9600,
        )
        with client:
            _prove_reads_then_block_writes(client, received)
    finally:
        stop.set()
        thread.join(timeout=1)
        os.close(master)
        os.close(slave)


def test_refusal_is_logged(caplog):
    class Request:
        dev_id = 1
        function_code = 6

    with caplog.at_level("ERROR", logger="modbus_map.readonly"):
        with pytest.raises(ReadOnlyViolation):
            check_outgoing(Request())
    assert any("function 6" in record.message for record in caplog.records)


def test_allowed_reads_pass_the_guard():
    class Request:
        def __init__(self, function, unit=1, mei=-1):
            self.function_code = function
            self.dev_id = unit
            self.sub_function_code = mei

    for function in (1, 2, 3, 4):
        check_outgoing(Request(function))
    check_outgoing(Request(0x2B, mei=0x0E))
    with pytest.raises(ReadOnlyViolation):
        check_outgoing(Request(3, unit=0))
    with pytest.raises(ReadOnlyViolation):
        check_outgoing(Request(0x2B, mei=0x0D))


def test_package_does_not_call_pymodbus_write_methods():
    root = Path(__file__).resolve().parents[1] / "modbus_map"
    names = {
        "write_coil",
        "write_coils",
        "write_register",
        "write_registers",
        "write_file_record",
        "mask_write_register",
        "readwrite_registers",
        "diag_restart_communication",
        "diag_change_ascii_input_delimeter",
        "diag_force_listen_only",
        "diag_clear_counters",
        "diag_clear_overrun_counter",
        "diag_getclear_modbus_response",
    }
    offenders = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            called = func.attr if isinstance(func, ast.Attribute) else ""
            if called in names:
                offenders.append(f"{path.name}:{node.lineno} {called}")
    assert offenders == []


def test_suite_does_not_import_pty_at_module_level():
    """Importing a test module on Windows must not pull in termios.

    `import pty` loads tty, which loads termios. That is a collection error
    (pytest exit 2), so the TCP read-only tests in this file would never run.
    """
    root = Path(__file__).resolve().parent
    banned = {"pty", "tty", "termios"}
    for path in sorted(root.glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module.split(".")[0]]
            found = banned.intersection(names)
            assert not found, f"{path.name} imports {sorted(found)} at module level"
