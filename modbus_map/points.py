"""Point definitions shared by templates, scans, and reports."""

from __future__ import annotations

from dataclasses import dataclass

from modbus_map.decode import DATA_TYPES, WORD_ORDERS, register_width

FUNCTION_ALIASES = {
    "coil": "coil",
    "coils": "coil",
    "0x": "coil",
    "fc1": "coil",
    "fc01": "coil",
    "discrete": "discrete",
    "discrete input": "discrete",
    "discrete inputs": "discrete",
    "1x": "discrete",
    "fc2": "discrete",
    "fc02": "discrete",
    "input": "input",
    "inputs": "input",
    "input register": "input",
    "input registers": "input",
    "ir": "input",
    "3x": "input",
    "fc4": "input",
    "fc04": "input",
    "holding": "holding",
    "holdings": "holding",
    "holding register": "holding",
    "holding registers": "holding",
    "hr": "holding",
    "4x": "holding",
    "fc3": "holding",
    "fc03": "holding",
}

DATA_TYPE_ALIASES = {
    "bool": "bool",
    "boolean": "bool",
    "bit": "bit",
    "bitfield": "bit",
    "int16": "int16",
    "sint16": "int16",
    "short": "int16",
    "uint16": "uint16",
    "word": "uint16",
    "int32": "int32",
    "dint": "int32",
    "uint32": "uint32",
    "dword": "uint32",
    "udint": "uint32",
    "float32": "float32",
    "float": "float32",
    "real": "float32",
    "single": "float32",
}

WORD_ALIASES = {
    "abcd": "ABCD",
    "big": "ABCD",
    "be": "ABCD",
    "big-endian": "ABCD",
    "cdab": "CDAB",
    "wordswap": "CDAB",
    "word-swap": "CDAB",
    "badc": "BADC",
    "byteswap": "BADC",
    "byte-swap": "BADC",
    "dcba": "DCBA",
    "little": "DCBA",
    "le": "DCBA",
    "little-endian": "DCBA",
}


@dataclass
class PointDef:
    name: str
    function: str
    address: int
    data_type: str
    word_order: str = "ABCD"
    scale: float = 1.0
    offset: float = 0.0
    units: str = ""
    bit: int | None = None
    description: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "function": self.function,
            "address": self.address,
            "data_type": self.data_type,
            "word_order": self.word_order,
            "scale": self.scale,
            "offset": self.offset,
            "units": self.units,
            "bit": self.bit,
            "description": self.description,
        }


def normalize_function(value: object) -> str:
    key = str(value or "").strip().lower()
    if key not in FUNCTION_ALIASES:
        raise ValueError(
            f"Unknown function '{value}'. Use coil, discrete, input, holding, or fc01–fc04."
        )
    return FUNCTION_ALIASES[key]


def normalize_data_type(value: object) -> str:
    key = str(value or "").strip().lower()
    if key not in DATA_TYPE_ALIASES:
        raise ValueError(f"Unknown data type '{value}'")
    return DATA_TYPE_ALIASES[key]


def normalize_word_order(value: object) -> str:
    if value is None or str(value).strip() == "":
        return "ABCD"
    key = str(value).strip().lower()
    if key not in WORD_ALIASES:
        raise ValueError(f"Unknown word order '{value}'. Use ABCD, CDAB, BADC, or DCBA.")
    return WORD_ALIASES[key]


def clean_point(raw: dict) -> dict:
    """Validate one template or profile point. Raises ValueError with a useful message."""
    name = str(raw.get("name") or "").strip()
    if not name:
        raise ValueError("Every point needs a name")
    function = normalize_function(raw.get("function"))
    data_type = normalize_data_type(raw.get("data_type"))
    word_order = normalize_word_order(raw.get("word_order"))
    if word_order not in WORD_ORDERS or data_type not in DATA_TYPES:
        raise ValueError("Point type is not supported")
    try:
        address = int(raw.get("address"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name}: address must be an integer") from exc
    if not 0 <= address <= 65535:
        raise ValueError(f"{name}: address must be 0..65535")
    if register_width(data_type) == 2 and address > 65534:
        raise ValueError(f"{name}: a 32-bit value does not fit at address {address}")
    bit_raw = raw.get("bit")
    bit: int | None
    if bit_raw is None or bit_raw == "":
        bit = None
    else:
        try:
            bit = int(bit_raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name}: bit must be 0..15") from exc
        if not 0 <= bit <= 15:
            raise ValueError(f"{name}: bit must be 0..15")
    if function in ("coil", "discrete") and data_type != "bool":
        raise ValueError(f"{name}: coils and discrete inputs are bool")
    if data_type == "bool" and function not in ("coil", "discrete"):
        raise ValueError(f"{name}: bool is only for coils and discrete inputs")
    if data_type == "bit":
        if function not in ("holding", "input"):
            raise ValueError(f"{name}: bit fields are read from registers")
        if bit is None:
            raise ValueError(f"{name}: a bit field needs a bit index (0 = least significant)")
    else:
        bit = None
    try:
        scale = 1.0 if raw.get("scale") in (None, "") else float(raw.get("scale"))
        offset = 0.0 if raw.get("offset") in (None, "") else float(raw.get("offset"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name}: scale and offset must be numbers") from exc
    return {
        "name": name,
        "function": function,
        "address": address,
        "data_type": data_type,
        "word_order": word_order,
        "scale": scale,
        "offset": offset,
        "units": str(raw.get("units") or "").strip(),
        "bit": bit,
        "description": str(raw.get("description") or "").strip(),
    }
