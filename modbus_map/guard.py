"""The only door an outgoing Modbus request can leave through.

Every request the pymodbus client is about to frame is checked here, before
any bytes are written to the socket or the serial port. The allowlist is the
reads this app actually uses:

- 01 Read Coils
- 02 Read Discrete Inputs
- 03 Read Holding Registers
- 04 Read Input Registers
- 43/14 Read Device Identification (function 0x2B, MEI type 0x0E)

Anything else is refused. That includes writes (05, 06, 15, 16, 22, 23),
file writes, and function 08 diagnostics, including the sub-functions that
restart a device, force listen-only, or clear counters. Unit 0 is the
broadcast address and is refused even for an otherwise allowed read.
"""

from __future__ import annotations

import logging

log = logging.getLogger("modbus_map.readonly")

READ_FUNCTION_CODES = frozenset({0x01, 0x02, 0x03, 0x04})
DEVICE_IDENTIFICATION = 0x2B
DEVICE_IDENTIFICATION_MEI = 0x0E


class ReadOnlyViolation(RuntimeError):
    """A request was refused before it could be transmitted."""


def check_outgoing(pdu: object) -> None:
    """Raise unless this PDU is an allowed read addressed to one device."""
    unit = int(getattr(pdu, "dev_id", 0) or 0)
    function = int(getattr(pdu, "function_code", 0) or 0) & 0x7F
    if unit == 0:
        _refuse(unit, function, "unit 0 is the broadcast address and is never used")
    if function in READ_FUNCTION_CODES:
        return
    if function == DEVICE_IDENTIFICATION and _mei_type(pdu) == DEVICE_IDENTIFICATION_MEI:
        return
    _refuse(unit, function, "only function codes 01, 02, 03, 04, and 43/14 may be sent")


def install_guard(client: object) -> None:
    """Wrap the pymodbus transaction so every send passes through check_outgoing."""
    transaction = getattr(client, "transaction", None)
    if transaction is None or getattr(transaction, "_modbus_map_guarded", False):
        return
    original = transaction.pdu_send

    def pdu_send(pdu, addr=None):
        check_outgoing(pdu)
        return original(pdu, addr)

    transaction.pdu_send = pdu_send
    transaction._modbus_map_guarded = True


def _mei_type(pdu: object) -> int:
    value = getattr(pdu, "sub_function_code", -1)
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def _refuse(unit: int, function: int, reason: str) -> None:
    message = f"Refused Modbus function {function} to unit {unit}: {reason}"
    log.error(message)
    raise ReadOnlyViolation(message)
