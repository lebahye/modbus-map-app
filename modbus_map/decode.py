"""Decode Modbus registers into engineering values.

32-bit layouts use the names facilities software usually prints in the
manual:

- ABCD: high word first, each word big-endian (the Modbus default)
- CDAB: the two words swapped
- BADC: the bytes inside each word swapped
- DCBA: words and bytes both swapped
"""

from __future__ import annotations

import math
import struct

from modbus_map.errors import DecodeError

WORD_ORDERS = ("ABCD", "CDAB", "BADC", "DCBA")
DATA_TYPES = ("bool", "bit", "int16", "uint16", "int32", "uint32", "float32")
REGISTER_FUNCTIONS = ("holding", "input")
BIT_FUNCTIONS = ("coil", "discrete")


def register_width(data_type: str) -> int:
    if data_type in ("int32", "uint32", "float32"):
        return 2
    if data_type in ("bool", "bit", "int16", "uint16"):
        return 1
    raise DecodeError(f"Unknown data type: {data_type}")


def _canonical_bytes(reg0: int, reg1: int, word_order: str) -> bytes:
    """Return the 4-byte big-endian value hidden in two Modbus registers."""
    order = (word_order or "ABCD").upper()

    def be(reg: int) -> bytes:
        return bytes([(reg >> 8) & 0xFF, reg & 0xFF])

    def le(reg: int) -> bytes:
        return bytes([reg & 0xFF, (reg >> 8) & 0xFF])

    hi = int(reg0) & 0xFFFF
    lo = int(reg1) & 0xFFFF
    if order == "ABCD":
        return be(hi) + be(lo)
    if order == "CDAB":
        return be(lo) + be(hi)
    if order == "BADC":
        return le(hi) + le(lo)
    if order == "DCBA":
        return le(lo) + le(hi)
    raise DecodeError(f"Unknown word order: {word_order}")


def registers_from_bytes(raw: bytes, word_order: str) -> tuple[int, int]:
    """Inverse of `_canonical_bytes`. Used by the simulator and tests."""
    if len(raw) != 4:
        raise DecodeError("32-bit values are 4 bytes")
    a, b, c, d = raw
    order = (word_order or "ABCD").upper()
    if order == "ABCD":
        return (a << 8 | b, c << 8 | d)
    if order == "CDAB":
        return (c << 8 | d, a << 8 | b)
    if order == "BADC":
        return (b << 8 | a, d << 8 | c)
    if order == "DCBA":
        return (d << 8 | c, b << 8 | a)
    raise DecodeError(f"Unknown word order: {word_order}")


def encode_u32(value: int, word_order: str = "ABCD") -> tuple[int, int]:
    return registers_from_bytes(struct.pack(">I", int(value) & 0xFFFFFFFF), word_order)


def encode_i32(value: int, word_order: str = "ABCD") -> tuple[int, int]:
    return registers_from_bytes(struct.pack(">i", int(value)), word_order)


def encode_f32(value: float, word_order: str = "ABCD") -> tuple[int, int]:
    return registers_from_bytes(struct.pack(">f", float(value)), word_order)


def to_register(value: int) -> int:
    """Pack a signed or unsigned 16-bit number into a Modbus register."""
    return int(value) & 0xFFFF


def decode_raw(
    registers: list[int],
    data_type: str,
    word_order: str = "ABCD",
    bit: int | None = None,
) -> int | float:
    if not registers:
        raise DecodeError("No registers to decode")
    kind = data_type.lower()
    if kind == "bool":
        return 1 if registers[0] else 0
    if kind == "bit":
        if bit is None or not 0 <= int(bit) <= 15:
            raise DecodeError("Bit index must be 0..15")
        return (int(registers[0]) >> int(bit)) & 1
    if kind == "uint16":
        return int(registers[0]) & 0xFFFF
    if kind == "int16":
        raw = int(registers[0]) & 0xFFFF
        return raw - 0x10000 if raw & 0x8000 else raw
    if kind in ("int32", "uint32", "float32"):
        if len(registers) < 2:
            raise DecodeError(f"{kind} needs two registers")
        raw = _canonical_bytes(registers[0], registers[1], word_order)
        if kind == "uint32":
            return struct.unpack(">I", raw)[0]
        if kind == "int32":
            return struct.unpack(">i", raw)[0]
        value = struct.unpack(">f", raw)[0]
        if not math.isfinite(value):
            raise DecodeError("Non-finite float")
        return float(value)
    raise DecodeError(f"Unknown data type: {data_type}")


def apply_scale(value: int | float, scale: float = 1.0, offset: float = 0.0) -> int | float:
    if float(scale) == 1.0 and float(offset) == 0.0 and isinstance(value, int):
        return value
    return float(value) * float(scale) + float(offset)


def decode_point(
    registers: list[int],
    data_type: str,
    word_order: str = "ABCD",
    bit: int | None = None,
    scale: float = 1.0,
    offset: float = 0.0,
) -> int | float:
    raw = decode_raw(registers, data_type, word_order, bit)
    if data_type in ("bool", "bit") and float(scale) == 1.0 and float(offset) == 0.0:
        return int(raw)
    return apply_scale(raw, scale, offset)


def format_engineering(value: int | float | None, data_type: str) -> str:
    if value is None:
        return ""
    if data_type == "bool":
        return "On" if value else "Off"
    if data_type == "bit":
        return "1" if value else "0"
    if isinstance(value, float):
        magnitude = abs(value)
        digits = 1 if magnitude >= 100 else 2 if magnitude >= 1 else 3
        text = f"{value:,.{digits}f}".rstrip("0").rstrip(".")
        return text if text not in ("", "-", ".") else "0"
    return str(int(value))


def modbus_reference(function: str, address: int) -> str:
    """Modicon-style reference. 40001 is holding register protocol address 0."""
    if not 0 <= int(address) <= 65535:
        raise DecodeError(f"Address out of range: {address}")
    address = int(address)
    if address <= 9998:
        base = {"coil": 1, "discrete": 10001, "input": 30001, "holding": 40001}[function]
        return f"{base + address:05d}"
    base = {"coil": 1, "discrete": 100001, "input": 300001, "holding": 400001}[function]
    return f"{base + address:06d}"


FUNCTION_CODES = {"coil": 1, "discrete": 2, "holding": 3, "input": 4}
FUNCTION_NAMES = {1: "coil", 2: "discrete", 3: "holding", 4: "input"}
