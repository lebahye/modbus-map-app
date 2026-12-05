import socket
import struct
from io import BytesIO

from pypdf import PdfReader

from modbus_map.client import ReadOnlyClient
from modbus_map.discover import discover_tcp
from modbus_map.engine import (
    DEFAULT_RANGES,
    auto_match_device,
    device_map,
    read_profile,
    scan_device,
)
from modbus_map.framing import rtu_frame, rtu_ok
from modbus_map.linksim import LinkSimulator
from modbus_map.reports import build_csv, build_pdf
from modbus_map.simulator import REFUSED_FUNCTIONS, Simulator
from modbus_map.store import Store


def test_client_exposes_no_write_methods():
    assert [name for name in dir(ReadOnlyClient) if "write" in name.lower()] == []


def test_simulator_rejects_writes_and_keeps_the_value():
    simulator = Simulator(port=0)
    simulator.start()
    try:
        for function in sorted(REFUSED_FUNCTIONS):
            _reject_function(simulator.port, unit_id=1, function=function)
        assert simulator.writes_rejected == len(REFUSED_FUNCTIONS)
        with ReadOnlyClient(transport="tcp", host="127.0.0.1", port=simulator.port, timeout=1) as client:
            assert client.read("coil", 1, 0, 1) == [1]
    finally:
        simulator.stop()


def test_link_simulator_rejects_an_rtu_write():
    link = LinkSimulator(medium="tcp", framing="rtu", port=0)
    link.start()
    try:
        frame = rtu_frame(1, struct.pack(">BHH", 6, 0, 1))
        sock = socket.create_connection(("127.0.0.1", link.port), timeout=2)
        try:
            sock.sendall(frame)
            sock.settimeout(2)
            response = b""
            while len(response) < 5:
                chunk = sock.recv(64)
                if not chunk:
                    break
                response += chunk
        finally:
            sock.close()
        assert response[1] == 0x86
        assert response[2] == 1
        assert rtu_ok(response)
        assert link.simulator.writes_rejected == 1
        with ReadOnlyClient(transport="rtu_tcp", host="127.0.0.1", port=link.port, timeout=1) as client:
            assert client.read("coil", 1, 0, 1) == [1]
    finally:
        link.stop()


def test_discover_scan_template_read_and_pdf(tmp_path):
    simulator = Simulator(port=0)
    simulator.start()
    try:
        found = discover_tcp(
            hosts="127.0.0.1",
            port=simulator.port,
            unit_start=1,
            unit_end=10,
            timeout=1,
            connect_timeout=0.5,
            retries=0,
            delay=0,
            stop_after_timeouts=0,
        )
        assert {device.unit_id for device in found} == {1, 2, 3, 4, 7, 8}
        air_handler = next(device for device in found if device.unit_id == 1)
        assert air_handler.vendor == "Northline Controls"
        assert air_handler.product_code == "AHU-100"
        assert air_handler.model == "AHU-100"
        assert air_handler.user_application == "AHU-1 East"
        assert air_handler.identity_supported
        io_module = next(device for device in found if device.unit_id == 4)
        assert io_module.identity_supported is False

        store = Store(tmp_path / "survey.db")
        store.seed_builtins()
        for device in found:
            store.upsert_device(device)

        chiller = next(device for device in store.list_devices() if device["unit_id"] == 2)
        summary = scan_device(
            store,
            chiller["id"],
            ranges=[{"function": "holding", "start": 0, "count": 16}],
            chunk=8,
            timeout=1,
            delay=0,
        )
        assert {hit["address"] for hit in store.scan_hits(chiller["id"])} == {0, 1, 2, 3, 4, 10, 11, 12, 13}
        assert summary["requests"] > 2
        assert summary["absent"] == 7

        selected = []
        wanted = {1: "Supply Air Temp", 2: "Power", 3: "Energy", 7: "Zone Temperature", 8: "Zone Temperature"}
        for device in store.list_devices():
            if device["unit_id"] == 4:
                scan_device(
                    store,
                    device["id"],
                    ranges=[{"function": "coil", "start": 0, "count": 16}],
                    chunk=16,
                    timeout=1,
                    delay=0,
                )
                coils = {hit["address"] for hit in store.scan_hits(device["id"])}
                assert coils == {0, 1, 2, 3, 10, 11}
                assert auto_match_device(store, device["id"])["status"] == "none"
                continue
            scan_device(store, device["id"], ranges=DEFAULT_RANGES, chunk=32, timeout=1, delay=0)
            match = auto_match_device(store, device["id"])
            assert match["status"] == "matched", device
            if device["unit_id"] in wanted:
                mapped = device_map(store, device["id"])
                row = next(item for item in mapped["rows"] if item["name"] == wanted[device["unit_id"]])
                assert row["quality"] == "good"
                selected.append({**row, "device_id": device["id"]})

        air = next(device for device in store.list_devices() if device["unit_id"] == 1)
        unlabeled = [
            row
            for row in device_map(store, air["id"])["rows"]
            if row["function"] == "holding" and row["address"] == 15
        ]
        assert unlabeled and unlabeled[0]["labeled"] is False
        supply = next(point for point in selected if point["name"] == "Supply Air Temp")
        assert 40 < float(supply["value"]) < 80

        profile_id = store.create_profile("December mechanical points", selected)
        profile = read_profile(store, profile_id, timeout=1, delay=0)
        assert len(profile["points"]) == 5
        assert all(point["last_quality"] == "good" for point in profile["points"])
        assert all(point["last_read_at"] for point in profile["points"])

        pdf = build_pdf(
            site_name="Harbor Tower",
            prepared_by="Facilities Engineering",
            title=profile["name"],
            points=profile["points"],
        )
        text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(pdf)).pages)
        assert "Harbor Tower" in text
        assert "Supply Air Temp" in text
        assert "Page 1 of" in text
        csv_text = build_csv(site_name="Harbor Tower", prepared_by="Facilities Engineering", points=profile["points"])
        assert "Energy" in csv_text and "kWh" in csv_text
    finally:
        simulator.stop()


def _reject_function(port: int, unit_id: int, function: int) -> None:
    # A one-byte PDU is enough: the simulator refuses the function code
    # before it looks at a payload, so nothing in the image can change.
    pdu = bytes((function,))
    frame = struct.pack(">HHHB", function, 0, len(pdu) + 1, unit_id) + pdu
    sock = socket.create_connection(("127.0.0.1", port), timeout=2)
    try:
        sock.sendall(frame)
        response = _recv_frame(sock)
    finally:
        sock.close()
    assert response[7] == (function | 0x80) & 0xFF
    assert response[8] == 1


def _recv_frame(sock: socket.socket) -> bytes:
    header = _recv_exact(sock, 6)
    length = struct.unpack(">HHH", header)[2]
    return header + _recv_exact(sock, length)


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            break
        data += chunk
    return data
