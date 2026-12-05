"""A small Modbus TCP gateway with a few building-systems devices.

Values move a little with time so a live read is obviously live. Nothing in
here accepts a write. Function codes 5, 6, 15, 16, 20, 21, 22, and 23 return
illegal function, and the register image is unchanged. Those codes are named
only in this module, so the simulator can refuse a frame a test client sends.
The survey client never sends them.
"""

from __future__ import annotations

import math
import socket
import struct
import threading
import time
from dataclasses import dataclass, field

from modbus_map.decode import encode_f32, encode_u32

# Writes, mask write, read/write multiple, and file records. All refused.
REFUSED_FUNCTIONS = {5, 6, 15, 16, 20, 21, 22, 23}
_MAX_RTU_FRAME = 256


def refused_rtu_frame_length(buffer: bytes) -> int | None:
    """How many bytes a refused RTU request needs, or 0 if the count byte is still missing.

    Returns None for function codes this helper does not refuse. Read lengths
    stay in the framer. The survey client does not build these frames; the
    link simulator uses the length only to answer illegal function.
    """
    if len(buffer) < 2:
        return None
    function = buffer[1]
    if function in (5, 6):
        return 8
    if function == 22:
        return 10
    if function in (15, 16):
        if len(buffer) < 7:
            return 0
        length = 9 + buffer[6]
    elif function == 23:
        if len(buffer) < 11:
            return 0
        length = 13 + buffer[10]
    elif function in (20, 21):
        if len(buffer) < 3:
            return 0
        length = 5 + buffer[2]
    else:
        return None
    if length > _MAX_RTU_FRAME:
        return None
    return length


def _wave(t: float, period: float, center: float, amplitude: float) -> float:
    return center + amplitude * math.sin(t / period)


def _tenths(value: float) -> int:
    return int(round(value * 10.0)) & 0xFFFF


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _identity(
    vendor: str,
    product: str,
    revision: str,
    product_name: str,
    model: str,
    application: str,
    url: str,
) -> dict[int, str]:
    return {
        0: vendor,
        1: product,
        2: revision,
        3: url,
        4: product_name,
        5: model,
        6: application,
    }


@dataclass
class SimUnit:
    unit_id: int
    label: str
    identity: dict[int, str] | None
    holding_addrs: set[int] = field(default_factory=set)
    input_addrs: set[int] = field(default_factory=set)
    coil_addrs: set[int] = field(default_factory=set)
    discrete_addrs: set[int] = field(default_factory=set)

    def addresses(self, function: str) -> set[int]:
        return {
            "holding": self.holding_addrs,
            "input": self.input_addrs,
            "coil": self.coil_addrs,
            "discrete": self.discrete_addrs,
        }[function]

    def holding(self, address: int, t: float) -> int | None:
        return None

    def inputs(self, address: int, t: float) -> int | None:
        return None

    def coil(self, address: int, t: float) -> int | None:
        return None

    def discrete(self, address: int, t: float) -> int | None:
        return None

    def value(self, function: str, address: int, t: float) -> int | None:
        if address not in self.addresses(function):
            return None
        reader = {
            "holding": self.holding,
            "input": self.inputs,
            "coil": self.coil,
            "discrete": self.discrete,
        }[function]
        return reader(address, t)


class AirHandler(SimUnit):
    def __init__(self) -> None:
        super().__init__(
            unit_id=1,
            label="AHU-1 East",
            identity=_identity(
                "Northline Controls",
                "AHU-100",
                "2.4.1",
                "Air Handling Unit Controller",
                "AHU-100",
                "AHU-1 East",
                "https://northline.example/ahu-100",
            ),
            holding_addrs=set(range(0, 16)),
            input_addrs=set(range(0, 5)),
            coil_addrs={0, 1, 2, 3},
            discrete_addrs={0, 1, 2, 3, 4},
        )

    def _plant(self, t: float) -> dict[str, float]:
        outside = _wave(t, 40, 52, 8)
        supply = _wave(t, 15, 55.2, 0.8)
        return_air = _wave(t, 22, 73.6, 0.6)
        return {
            "outside": outside,
            "supply": supply,
            "return": return_air,
            "cooling": _clamp((return_air - 72.0) * 12, 0, 100),
            "heating": _clamp((50.0 - outside) * 4, 0, 100),
            "fan": _clamp(_wave(t, 25, 72, 8), 40, 100),
            "airflow": _wave(t, 18, 8400, 180),
            "static": _wave(t, 12, 1.18, 0.04),
            "co2": _wave(t, 28, 640, 35),
            "current": _wave(t, 25, 8.6, 0.3),
        }

    def holding(self, address: int, t: float) -> int | None:
        plant = self._plant(t)
        airflow = encode_f32(plant["airflow"])
        static = encode_f32(plant["static"])
        status = 0x0003  # fan command + occupied
        if plant["cooling"] > 5:
            status |= 1 << 2
        if plant["heating"] > 5:
            status |= 1 << 3
        values = {
            0: _tenths(plant["supply"]),
            1: _tenths(plant["return"]),
            2: _tenths(55.0),
            3: int(round(plant["cooling"] * 10)),
            4: int(round(plant["heating"] * 10)),
            5: int(round(plant["fan"])),
            6: status,
            7: 1,
            8: 20,
            9: 45 if 48 < plant["outside"] < 68 else 0,
            10: airflow[0],
            11: airflow[1],
            12: static[0],
            13: static[1],
            14: 800,
            15: 241,
        }
        return values[address]

    def inputs(self, address: int, t: float) -> int | None:
        plant = self._plant(t)
        mixed = (plant["supply"] + plant["outside"]) / 2
        values = {
            0: _tenths(plant["outside"]),
            1: _tenths(mixed),
            2: 42,
            3: _tenths(plant["current"]),
            4: int(round(plant["co2"])),
        }
        return values[address]

    def coil(self, address: int, t: float) -> int | None:
        plant = self._plant(t)
        values = {
            0: 1,
            1: 1 if plant["outside"] < 68 else 0,
            2: 1 if plant["heating"] > 1 else 0,
            3: 1 if plant["cooling"] > 1 else 0,
        }
        return values[address]

    def discrete(self, address: int, t: float) -> int | None:
        return {0: 1, 1: 0, 2: 0, 3: 0, 4: 0}[address]


class Chiller(SimUnit):
    def __init__(self) -> None:
        super().__init__(
            unit_id=2,
            label="Chiller-1",
            identity=_identity(
                "Northline Controls",
                "CH-400",
                "1.8.0",
                "Chiller Interface",
                "CH-400",
                "Chiller-1",
                "https://northline.example/ch-400",
            ),
            holding_addrs={0, 1, 2, 3, 4, 10, 11, 12, 13},
            input_addrs={0, 1, 2, 3},
            coil_addrs={0},
            discrete_addrs={0, 1, 2, 3, 4},
        )

    def holding(self, address: int, t: float) -> int | None:
        kilowatts = _wave(t, 16, 92, 14)
        power = encode_f32(kilowatts)
        capacity = encode_f32(_wave(t, 16, 248, 18))
        status = 0x0001 | 0x0008  # running, remote
        values = {
            0: _tenths(_wave(t, 20, 44.2, 0.25)),
            1: _tenths(_wave(t, 20, 54.6, 0.4)),
            2: _tenths(44.0),
            3: 80,
            4: status,
            10: power[0],
            11: power[1],
            12: capacity[0],
            13: capacity[1],
        }
        return values[address]

    def inputs(self, address: int, t: float) -> int | None:
        hours = encode_u32(15240 + int(t // 30) % 500)
        values = {
            0: _tenths(85.4),
            1: _tenths(_wave(t, 20, 74.8, 0.5)),
            2: hours[0],
            3: hours[1],
        }
        return values[address]

    def coil(self, address: int, t: float) -> int | None:
        return 1

    def discrete(self, address: int, t: float) -> int | None:
        kilowatts = _wave(t, 16, 92, 14)
        return {0: 1, 1: 0, 2: 1, 3: 1, 4: 1 if kilowatts > 90 else 0}[address]


class PowerMeter(SimUnit):
    def __init__(self) -> None:
        super().__init__(
            unit_id=3,
            label="Main Switchboard",
            identity=_identity(
                "Helio Metering",
                "PM-800",
                "3.2.0",
                "Power Meter",
                "PM-800",
                "Main Switchboard",
                "https://heliometer.example/pm-800",
            ),
            holding_addrs=set(range(0, 14)),
            input_addrs=set(),
            coil_addrs=set(),
            discrete_addrs={0, 1},
        )

    def holding(self, address: int, t: float) -> int | None:
        power = encode_f32(_wave(t, 9, 148, 16))
        reactive = encode_f32(_wave(t, 11, 28, 4))
        energy = encode_u32(8_420_150 + int(t) % 40_000)
        amps = (
            _wave(t, 9, 176, 8),
            _wave(t, 9, 169, 7),
            _wave(t, 9, 181, 8),
        )
        values = {
            0: power[0],
            1: power[1],
            2: reactive[0],
            3: reactive[1],
            4: energy[0],
            5: energy[1],
            6: _tenths(480.4),
            7: _tenths(479.2),
            8: _tenths(481.1),
            9: _tenths(amps[0]),
            10: _tenths(amps[1]),
            11: _tenths(amps[2]),
            12: 962,
            13: 6001,
        }
        return values[address]

    def discrete(self, address: int, t: float) -> int | None:
        return {0: 1, 1: 0}[address]


class VavBox(SimUnit):
    def __init__(self, unit_id: int, label: str, zone_center: float, reheat: int) -> None:
        super().__init__(
            unit_id=unit_id,
            label=label,
            identity=_identity(
                "Northline Controls",
                "VAV-20",
                "1.3.4",
                "VAV Controller",
                "VAV-20",
                label,
                "https://northline.example/vav-20",
            ),
            holding_addrs=set(range(0, 9)),
            input_addrs=set(),
            coil_addrs={0},
            discrete_addrs={0, 1},
        )
        self.zone_center = zone_center
        self.reheat = reheat

    def holding(self, address: int, t: float) -> int | None:
        zone = _wave(t, 30, self.zone_center, 0.35)
        damper = int(round(_clamp(_wave(t, 14, 28 if self.reheat else 48, 7), 0, 100)))
        status = 0x0001  # occupied
        if zone > 72.3 and not self.reheat:
            status |= 1 << 1
        if self.reheat:
            status |= 1 << 2
        values = {
            0: _tenths(zone),
            1: _tenths(72.0),
            2: _tenths(74.0),
            3: _tenths(70.0),
            4: damper,
            5: 220 + damper,
            6: 320,
            7: self.reheat,
            8: status,
        }
        return values[address]

    def coil(self, address: int, t: float) -> int | None:
        return 0

    def discrete(self, address: int, t: float) -> int | None:
        damper = self.holding(4, t) or 0
        return {0: 1 if damper > 5 else 0, 1: 1 if self.reheat else 0}[address]


class IoModule(SimUnit):
    """A dumb field module: no register tables and no device identification."""

    def __init__(self) -> None:
        super().__init__(
            unit_id=4,
            label="Roof IO",
            identity=None,
            coil_addrs={0, 1, 2, 3, 10, 11},
            discrete_addrs={0, 1, 2, 5},
        )

    def coil(self, address: int, t: float) -> int | None:
        return {0: 1, 1: 0, 2: 1, 3: 0, 10: 1, 11: 0}[address]

    def discrete(self, address: int, t: float) -> int | None:
        return {0: 1, 1: 0, 2: 1, 5: 0}[address]


def default_units() -> list[SimUnit]:
    return [
        AirHandler(),
        Chiller(),
        PowerMeter(),
        IoModule(),
        VavBox(7, "VAV Open Office", 72.4, 0),
        VavBox(8, "VAV Conference", 70.2, 18),
    ]


class Simulator:
    """Modbus TCP server. Bind port 0 to let the OS pick a free port."""

    def __init__(self, host: str = "127.0.0.1", port: int = 1502, units: list[SimUnit] | None = None):
        self.host = host
        self.port = port
        self.units = units if units is not None else default_units()
        self._by_id = {unit.unit_id: unit for unit in self.units}
        self.writes_rejected = 0
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._clients: set[socket.socket] = set()
        self._clients_lock = threading.Lock()

    def catalog(self) -> list[dict]:
        rows = []
        for unit in self.units:
            identity = unit.identity or {}
            rows.append(
                {
                    "unit_id": unit.unit_id,
                    "label": unit.label,
                    "vendor": identity.get(0, ""),
                    "product_code": identity.get(1, ""),
                    "model": identity.get(5, ""),
                    "revision": identity.get(2, ""),
                    "identity": unit.identity is not None,
                }
            )
        return rows

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        self.port = sock.getsockname()[1]
        sock.listen(16)
        sock.settimeout(0.4)
        self._sock = sock
        self._thread = threading.Thread(target=self._serve, name="modbus-map-sim", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        with self._clients_lock:
            clients = list(self._clients)
        for conn in clients:
            try:
                conn.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def _serve(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with self._clients_lock:
                self._clients.add(conn)
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn: socket.socket) -> None:
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.settimeout(0.5)
        buffer = b""
        try:
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(4096)
                except TimeoutError:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buffer += chunk
                while len(buffer) >= 7:
                    _tid, protocol, length = struct.unpack(">HHH", buffer[:6])
                    if protocol != 0 or not 2 <= length <= 260:
                        buffer = b""
                        break
                    total = 6 + length
                    if len(buffer) < total:
                        break
                    frame = buffer[:total]
                    buffer = buffer[total:]
                    unit_id = frame[6]
                    pdu = frame[7:total]
                    response = self._handle_pdu(unit_id, pdu)
                    header = struct.pack(">HHHB", _tid, 0, len(response) + 1, unit_id)
                    try:
                        conn.sendall(header + response)
                    except OSError:
                        return
        finally:
            with self._clients_lock:
                self._clients.discard(conn)
            try:
                conn.close()
            except OSError:
                pass

    def _handle_pdu(self, unit_id: int, pdu: bytes) -> bytes:
        if not pdu:
            return _exception(0, 3)
        function = pdu[0]
        if function in REFUSED_FUNCTIONS:
            self.writes_rejected += 1
            return _exception(function, 1)
        device = self._by_id.get(unit_id)
        if device is None:
            return _exception(function, 0x0B)
        if function == 0x2B:
            return self._identity_pdu(device, pdu)
        if function in (1, 2, 3, 4):
            return self._read_pdu(device, function, pdu)
        return _exception(function, 1)

    def _identity_pdu(self, device: SimUnit, pdu: bytes) -> bytes:
        if device.identity is None:
            return _exception(0x2B, 1)
        if len(pdu) < 4 or pdu[1] != 0x0E:
            return _exception(0x2B, 1)
        read_code = pdu[2]
        object_id = pdu[3]
        if read_code not in (1, 2, 3, 4):
            return _exception(0x2B, 3)
        if read_code == 1:
            object_ids = [0, 1, 2]
        elif read_code in (2, 3):
            object_ids = [index for index in range(7) if index in device.identity]
        elif object_id not in device.identity:
            return _exception(0x2B, 2)
        else:
            object_ids = [object_id]
        body = b""
        for index in object_ids:
            text = device.identity[index].encode("utf-8")[:240]
            body += bytes((index, len(text))) + text
        header = struct.pack(">BBBBBB", 0x0E, read_code, 0x83, 0x00, 0x00, len(object_ids))
        return bytes((0x2B,)) + header + body

    def _read_pdu(self, device: SimUnit, function: int, pdu: bytes) -> bytes:
        table = {1: "coil", 2: "discrete", 3: "holding", 4: "input"}[function]
        if not device.addresses(table):
            return _exception(function, 1)
        if len(pdu) < 5:
            return _exception(function, 3)
        start, quantity = struct.unpack(">HH", pdu[1:5])
        ceiling = 2000 if table in ("coil", "discrete") else 125
        if not 1 <= quantity <= ceiling or start + quantity > 65536:
            return _exception(function, 3)
        now = time.time()
        values: list[int] = []
        for address in range(start, start + quantity):
            value = device.value(table, address, now)
            if value is None:
                return _exception(function, 2)
            values.append(int(value) & 0xFFFF)
        if table in ("coil", "discrete"):
            packed = _pack_bits(values)
            return bytes((function, len(packed))) + packed
        payload = b"".join(struct.pack(">H", value) for value in values)
        return bytes((function, len(payload))) + payload


def _exception(function: int, code: int) -> bytes:
    return bytes((function | 0x80, code))


def _pack_bits(values: list[int]) -> bytes:
    packed = bytearray((len(values) + 7) // 8)
    for index, value in enumerate(values):
        if value:
            packed[index // 8] |= 1 << (index % 8)
    return bytes(packed)
