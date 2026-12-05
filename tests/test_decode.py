import struct

import pytest

from modbus_map.decode import (
    apply_scale,
    decode_point,
    decode_raw,
    encode_f32,
    encode_i32,
    encode_u32,
    format_engineering,
    modbus_reference,
    to_register,
)
from modbus_map.errors import DecodeError


def test_int16_and_uint16():
    assert decode_raw([0xFFFF], "int16") == -1
    assert decode_raw([0x8000], "int16") == -32768
    assert decode_raw([0xFFFF], "uint16") == 65535
    assert decode_raw([to_register(-52)], "int16") == -52


def test_float32_word_orders_round_trip():
    for order in ("ABCD", "CDAB", "BADC", "DCBA"):
        regs = encode_f32(55.25, order)
        assert decode_raw(list(regs), "float32", order) == pytest.approx(55.25)


def test_known_float_layouts():
    # 1.0 is 0x3F800000
    assert encode_f32(1.0, "ABCD") == (0x3F80, 0x0000)
    assert encode_f32(1.0, "CDAB") == (0x0000, 0x3F80)
    assert encode_f32(1.0, "BADC") == (0x803F, 0x0000)
    assert encode_f32(1.0, "DCBA") == (0x0000, 0x803F)
    assert decode_raw([0x3F80, 0x0000], "float32", "ABCD") == pytest.approx(1.0)
    assert decode_raw([0x0000, 0x3F80], "float32", "CDAB") == pytest.approx(1.0)


def test_int32_and_uint32():
    assert decode_raw(list(encode_i32(-2)), "int32") == -2
    assert decode_raw(list(encode_u32(0x01020304)), "uint32") == 0x01020304
    swapped = encode_u32(0x01020304, "CDAB")
    assert decode_raw(list(swapped), "uint32", "CDAB") == 0x01020304


def test_scale_offset_and_bits():
    assert apply_scale(752, 0.1, -40) == pytest.approx(35.2)
    assert decode_point([550], "int16", scale=0.1) == pytest.approx(55.0)
    assert decode_point([0x8001], "bit", bit=0) == 1
    assert decode_point([0x8001], "bit", bit=15) == 1
    assert decode_point([0x8001], "bit", bit=1) == 0
    assert decode_point([1], "bool") == 1
    assert format_engineering(1, "bool") == "On"
    assert format_engineering(0, "bit") == "0"


def test_non_finite_float_and_missing_bit():
    nan_regs = struct.unpack(">HH", struct.pack(">f", float("nan")))
    with pytest.raises(DecodeError):
        decode_raw(list(nan_regs), "float32")
    with pytest.raises(DecodeError):
        decode_raw([1], "bit")
    with pytest.raises(DecodeError):
        decode_raw([1], "float32")


def test_modicon_reference():
    assert modbus_reference("holding", 0) == "40001"
    assert modbus_reference("input", 4) == "30005"
    assert modbus_reference("coil", 0) == "00001"
    assert modbus_reference("discrete", 2) == "10003"
    assert modbus_reference("holding", 9999) == "410000"
