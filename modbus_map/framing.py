"""RTU CRC and ASCII LRC helpers shared by the link simulator and diagnostics.

The byte order matches pymodbus, which is what the read-only client speaks.
"""

from __future__ import annotations

from collections.abc import Callable

from pymodbus.framer.ascii import FramerAscii
from pymodbus.framer.rtu import FramerRTU


def rtu_frame(unit_id: int, pdu: bytes, *, corrupt: bool = False) -> bytes:
    body = bytes((int(unit_id) & 0xFF,)) + pdu
    crc = FramerRTU.compute_CRC(body).to_bytes(2, "big")
    if corrupt and crc:
        crc = bytes((crc[0] ^ 0xFF, crc[1]))
    return body + crc


def rtu_ok(frame: bytes) -> bool:
    if len(frame) < 4:
        return False
    return frame[-2:] == FramerRTU.compute_CRC(frame[:-2]).to_bytes(2, "big")


def rtu_request_length(buffer: bytes) -> int | None:
    """Byte length of a read request: FC 1, 2, 3, 4, or 43.

    Write requests are not sized here. The simulator owns those lengths so it
    can refuse the frame. Returns None for any other function code.
    """
    if len(buffer) < 2:
        return None
    function = buffer[1]
    if function in (1, 2, 3, 4):
        return 8
    if function == 0x2B:
        return 7
    return None


def pop_rtu(
    buffer: bytes,
    length_of: Callable[[bytes], int | None] | None = None,
) -> tuple[bytes | None, bytes]:
    """Pull one RTU request off the front of a byte stream.

    `length_of` returns the full frame length, 0 when the function is known
    but the byte count is not in the buffer yet, or None when the function is
    not accepted (the first byte is then discarded).
    """
    if len(buffer) < 4:
        return None, buffer
    measure = length_of or rtu_request_length
    length = measure(buffer)
    if not length:
        if length is None:
            return None, buffer[1:]
        return None, buffer
    if len(buffer) < length:
        return None, buffer
    frame = buffer[:length]
    if not rtu_ok(frame):
        return None, buffer[1:]
    return frame, buffer[length:]


def split_rtu(frame: bytes) -> tuple[int, bytes]:
    return frame[0], frame[1:-2]


def ascii_frame(unit_id: int, pdu: bytes, *, corrupt: bool = False) -> bytes:
    body = bytes((int(unit_id) & 0xFF,)) + pdu
    checksum = FramerAscii.compute_LRC(body)
    if corrupt:
        checksum = (checksum + 1) & 0xFF
    return (b":" + body.hex().encode() + f"{checksum:02x}".encode() + b"\r\n").upper()


def pop_ascii(buffer: bytes) -> tuple[bytes | None, bytes]:
    start = buffer.find(b":")
    if start < 0:
        return None, b""
    end = buffer.find(b"\r\n", start)
    if end < 0:
        return None, buffer[start:]
    frame = buffer[start : end + 2]
    try:
        raw = bytes.fromhex(frame[1:-4].decode())
        lrc = int(frame[-4:-2], 16)
    except ValueError:
        return None, buffer[end + 2 :]
    if FramerAscii.compute_LRC(raw) != lrc:
        return None, buffer[end + 2 :]
    return frame, buffer[end + 2 :]


def split_ascii(frame: bytes) -> tuple[int, bytes]:
    raw = bytes.fromhex(frame[1:-4].decode())
    return raw[0], raw[1:]


def buffer_has_valid_rtu(data: bytes) -> bool:
    for start in range(len(data)):
        length = rtu_request_length(data[start:])
        if length and start + length <= len(data) and rtu_ok(data[start : start + length]):
            return True
        for size in range(4, min(64, len(data) - start) + 1):
            if rtu_ok(data[start : start + size]):
                return True
    return False
