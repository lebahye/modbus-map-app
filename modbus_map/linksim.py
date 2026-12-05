"""Serve the built-in devices over RTU-on-TCP or a serial port (RTU or ASCII).

Modbus TCP uses an MBAP header. A lot of Ethernet-to-serial gateways do not:
they carry the raw RTU frame on a TCP socket. This speaks that, and the same
frames on a serial device node, so the app can be tested without a COM port.
"""

from __future__ import annotations

import os
import select
import socket
import threading

from modbus_map.framing import (
    ascii_frame,
    pop_ascii,
    pop_rtu,
    rtu_frame,
    rtu_request_length,
    split_ascii,
    split_rtu,
)
from modbus_map.simulator import Simulator, refused_rtu_frame_length


def _incoming_rtu_length(buffer: bytes) -> int | None:
    """Read-request length, or the length of a request the simulator will refuse."""
    read_length = rtu_request_length(buffer)
    if read_length is not None:
        return read_length
    return refused_rtu_frame_length(buffer)


class LinkSimulator:
    def __init__(
        self,
        *,
        medium: str,
        framing: str = "rtu",
        host: str = "127.0.0.1",
        port: int = 0,
        serial_fd: int | None = None,
        echo: bool = False,
        corrupt_crc: bool = False,
        simulator: Simulator | None = None,
    ) -> None:
        if medium not in ("tcp", "fd"):
            raise ValueError("medium must be tcp or fd")
        if framing not in ("rtu", "ascii"):
            raise ValueError("framing must be rtu or ascii")
        self.medium = medium
        self.framing = framing
        self.host = host
        self.port = port
        self.serial_fd = serial_fd
        self.echo = echo
        self.corrupt_crc = corrupt_crc
        self.simulator = simulator if simulator is not None else Simulator()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None

    def start(self) -> None:
        if self.medium == "tcp":
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.host, self.port))
            self.port = sock.getsockname()[1]
            sock.listen(8)
            sock.settimeout(0.4)
            self._sock = sock
            self._thread = threading.Thread(target=self._accept, name="modbus-link", daemon=True)
        else:
            if self.serial_fd is None:
                raise ValueError("A serial link needs a file descriptor")
            self._thread = threading.Thread(target=self._serve_fd, args=(self.serial_fd,), name="modbus-serial", daemon=True)
        self._stop.clear()
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def _accept(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve_socket, args=(conn,), daemon=True).start()

    def _serve_socket(self, conn: socket.socket) -> None:
        conn.settimeout(0.4)
        buffer = b""
        try:
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(512)
                except TimeoutError:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                if self.echo:
                    conn.sendall(chunk)
                buffer += chunk
                buffer = self._drain(buffer, conn.sendall)
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _serve_fd(self, fd: int) -> None:
        buffer = b""
        while not self._stop.is_set():
            ready, _, _ = select.select([fd], [], [], 0.3)
            if not ready:
                continue
            try:
                chunk = os.read(fd, 512)
            except OSError:
                break
            if not chunk:
                break
            if self.echo:
                os.write(fd, chunk)
            buffer += chunk
            buffer = self._drain(buffer, lambda data: os.write(fd, data))

    def _drain(self, buffer: bytes, send) -> bytes:
        while True:
            if self.framing == "rtu":
                frame, buffer = pop_rtu(buffer, _incoming_rtu_length)
                if frame is None:
                    return buffer
                unit, pdu = split_rtu(frame)
                wire = rtu_frame(unit, self.simulator._handle_pdu(unit, pdu), corrupt=self.corrupt_crc)
            else:
                frame, buffer = pop_ascii(buffer)
                if frame is None:
                    return buffer
                unit, pdu = split_ascii(frame)
                wire = ascii_frame(unit, self.simulator._handle_pdu(unit, pdu), corrupt=self.corrupt_crc)
            try:
                send(wire)
            except OSError:
                return b""
