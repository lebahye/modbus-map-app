"""Modbus RTU silent-interval timing from the serial-line specification.

Modbus over Serial Line V1.02: at 19200 baud and below, the gap between
frames is 3.5 character times and the inter-character timeout is 1.5
character times. Above 19200 baud those intervals are fixed at 1.750 ms
and 0.750 ms. A character is one start bit, the data bits, a parity bit
when parity is used, and the stop bits.
"""

from __future__ import annotations

BAUD_RATES = (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200)


def character_bits(bytesize: int, parity: str, stopbits: float) -> float:
    parity_bits = 0 if str(parity).upper() == "N" else 1
    return 1 + int(bytesize) + parity_bits + float(stopbits)


def rtu_delays(baud: int, bytesize: int = 8, parity: str = "N", stopbits: float = 1) -> tuple[float, float]:
    """Return (inter-character timeout, inter-frame silence) in seconds."""
    if int(baud) > 19200:
        return 0.000750, 0.001750
    character = character_bits(bytesize, parity, stopbits) / float(baud)
    return 1.5 * character, 3.5 * character
