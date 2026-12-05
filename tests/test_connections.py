"""Ethernet, RTU-over-TCP, and serial RTU/ASCII, including a bad CRC and a busy port."""

from __future__ import annotations

import os
import sys
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from modbus_map.client import ReadOnlyClient, _arm_rtu_timing
from modbus_map.diagnose import probe_connection
from modbus_map.discover import discover_rtu_tcp, discover_serial, discover_tcp
from modbus_map.engine import auto_match_device, device_map, read_profile, scan_device
from modbus_map.framing import ascii_frame, rtu_frame, rtu_ok
from modbus_map.linksim import LinkSimulator
from modbus_map.ports import list_serial_ports
from modbus_map.reports import build_csv, build_pdf
from modbus_map.server import create_app
from modbus_map.simulator import Simulator
from modbus_map.store import Store
from modbus_map.timing import rtu_delays


def test_rtu_gaps_follow_the_serial_line_spec():
    _t15, t35 = rtu_delays(9600, 8, "N", 1)
    assert t35 == pytest.approx(3.5 * 10 / 9600)
    _t15, even = rtu_delays(9600, 8, "E", 1)
    assert even == pytest.approx(3.5 * 11 / 9600)
    assert rtu_delays(38400, 8, "N", 1)[1] == pytest.approx(0.001750)
    assert rtu_delays(115200)[0] == pytest.approx(0.000750)


def test_frames_round_trip_and_corruption_is_visible():
    frame = rtu_frame(1, bytes((3, 0, 0, 0, 1)))
    assert rtu_ok(frame)
    assert not rtu_ok(rtu_frame(1, bytes((3, 0, 0, 0, 1)), corrupt=True))
    text = ascii_frame(1, bytes((3, 0, 0, 0, 1)))
    assert text.startswith(b":") and text.endswith(b"\r\n")


def test_rts_toggle_is_raised_only_while_bytes_are_leaving():
    class Port:
        def __init__(self):
            self.rts = False
            self.during = None

        def write(self, data):
            self.during = self.rts
            return len(data)

        def flush(self):
            return None

    port = Port()
    client = ReadOnlyClient.__new__(ReadOnlyClient)
    client.baudrate = 115200
    client.bytesize = 8
    client.parity = "N"
    client.stopbits = 1
    client.rts_mode = "toggle"
    _arm_rtu_timing(port, client)
    port.write(b"\x01\x03")
    assert port.during is True
    assert port.rts is False


def test_serial_port_list_is_a_list():
    ports = list_serial_ports()
    assert isinstance(ports, list)
    for port in ports:
        assert port["device"]


def test_missing_port_is_explained():
    result = probe_connection(
        {
            "transport": "rs232",
            "serial_port": "COM399" if sys.platform == "win32" else "/dev/ttyUSB-modbus-map-missing",
            "baud": 9600,
            "test_unit": 1,
            "timeout": 0.2,
        }
    )
    assert result["ok"] is False
    assert result["link"] == "down"
    assert "does not exist" in result["message"].lower() or "cannot" in result["message"].lower() or "denied" in result["message"].lower()


def _open_raises(monkeypatch, exc: BaseException):
    import serial

    def fail(*_args, **_kwargs):
        raise exc

    monkeypatch.setattr(serial, "Serial", fail)


def test_macos_exclusive_lock_is_port_busy(monkeypatch):
    """macOS flock(LOCK_NB) is EAGAIN 35 and the text never says "busy".

    Linux uses EAGAIN 11 for the same lock, which the old check happened to
    list. 35 must still be reported as a held port when this runs on Linux,
    where 35 is a different errno.
    """
    import serial

    _open_raises(
        monkeypatch,
        serial.SerialException(
            35,
            "Could not exclusively lock port /dev/ttys005: [Errno 35] Resource temporarily unavailable",
        ),
    )
    result = probe_connection(
        {"transport": "rs232", "serial_port": "/dev/ttys005", "baud": 9600, "test_unit": 1, "timeout": 0.2}
    )
    assert result["title"] == "Port is busy", result
    assert result["ok"] is False and result["link"] == "down"
    assert "another program" in result["message"].lower()


def test_platform_eagain_on_open_is_port_busy(monkeypatch):
    """The numeric code is the platform's EAGAIN: 11 on Linux, 35 on macOS."""
    import errno
    import serial

    _open_raises(monkeypatch, serial.SerialException(errno.EAGAIN, "open failed"))
    result = probe_connection(
        {"transport": "rs232", "serial_port": "/dev/ttys005", "baud": 9600, "test_unit": 1, "timeout": 0.2}
    )
    assert result["title"] == "Port is busy", result


def test_lock_message_without_errno_is_port_busy(monkeypatch):
    _open_raises(
        monkeypatch,
        Exception(
            "[Errno 35] Could not exclusively lock port /dev/ttys005: "
            "[Errno 35] Resource temporarily unavailable"
        ),
    )
    result = probe_connection(
        {"transport": "rs232", "serial_port": "/dev/ttys005", "baud": 9600, "test_unit": 1, "timeout": 0.2}
    )
    assert result["title"] == "Port is busy", result


def test_dead_pty_is_not_reported_as_busy(monkeypatch):
    """ENXIO is a missing device, not a lock held by another program."""
    import serial

    _open_raises(
        monkeypatch,
        serial.SerialException(6, "Could not configure port: [Errno 6] Device not configured"),
    )
    result = probe_connection(
        {"transport": "rs232", "serial_port": "/dev/ttys005", "baud": 9600, "test_unit": 1, "timeout": 0.2}
    )
    assert result["title"] == "Could not connect", result
    assert "device not configured" in result["message"].lower()


def test_windows_sharing_violation_is_port_busy(monkeypatch):
    """pyserial on Windows stringifies WinError, and the OSError itself carries winerror."""
    import serial

    share = OSError("sharing violation")
    share.winerror = 32
    _open_raises(monkeypatch, share)
    numeric = probe_connection(
        {"transport": "rs232", "serial_port": "COM3", "baud": 9600, "test_unit": 1, "timeout": 0.2}
    )
    assert numeric["title"] == "Port is busy", numeric

    wrapped = serial.SerialException(
        "could not open port 'COM3': OSError(22, 'The process cannot access the file "
        "because it is being used by another process.', None, 32)"
    )
    _open_raises(monkeypatch, wrapped)
    textual = probe_connection(
        {"transport": "rs232", "serial_port": "COM3", "baud": 9600, "test_unit": 1, "timeout": 0.2}
    )
    assert textual["title"] == "Port is busy", textual


def test_modbus_tcp_still_reaches_the_simulator():
    simulator = Simulator(port=0)
    simulator.start()
    try:
        found = discover_tcp(
            hosts="127.0.0.1", port=simulator.port, unit_start=1, unit_end=4,
            timeout=1, delay=0, stop_after_timeouts=0,
        )
        assert 1 in {device.unit_id for device in found}
        result = probe_connection(
            {"transport": "tcp", "host": "127.0.0.1", "port": simulator.port, "test_unit": 1, "timeout": 1}
        )
        assert result["ok"] is True
        illegal = probe_connection(
            {
                "transport": "tcp", "host": "127.0.0.1", "port": simulator.port,
                "test_unit": 1, "test_address": 400, "timeout": 1,
            }
        )
        assert illegal["link"] == "up"
        assert illegal["title"] == "Illegal address"
        wrong = probe_connection(
            {"transport": "tcp", "host": "127.0.0.1", "port": simulator.port, "test_unit": 50, "timeout": 1}
        )
        assert wrong["title"] == "Wrong unit ID"
    finally:
        simulator.stop()


def test_rtu_over_tcp_full_survey(tmp_path):
    link = LinkSimulator(medium="tcp", framing="rtu", port=0)
    link.start()
    try:
        _survey(tmp_path / "survey.db", discover_rtu_tcp, {"hosts": "127.0.0.1", "port": link.port})
        bad = LinkSimulator(medium="tcp", framing="rtu", port=0, corrupt_crc=True)
        bad.start()
        try:
            result = probe_connection(
                {"transport": "rtu_tcp", "host": "127.0.0.1", "port": bad.port, "test_unit": 1, "timeout": 0.4}
            )
            assert result["title"] == "CRC error"
        finally:
            bad.stop()
    finally:
        link.stop()


def test_serial_rtu_and_ascii_full_survey(tmp_path):
    pty = pytest.importorskip(
        "pty",
        reason="POSIX pseudo-terminal required. Windows has no virtual COM pair the simulator can serve.",
    )

    master, slave = pty.openpty()
    try:
        name = os.ttyname(slave)
        link = LinkSimulator(medium="fd", framing="rtu", serial_fd=master)
        link.start()
        try:
            _survey(
                tmp_path / "rtu.db",
                discover_serial,
                {"kind": "rs485_2", "framing": "rtu", "serial_port": name, "rts_mode": "toggle", "baud": 9600},
            )
            held = __import__("serial").Serial(name, baudrate=9600, timeout=0.1, exclusive=True)
            try:
                busy = probe_connection(
                    {"transport": "rs232", "serial_port": name, "baud": 9600, "test_unit": 1, "timeout": 0.3}
                )
            finally:
                held.close()
            assert busy["title"] == "Port is busy", busy
            assert busy["ok"] is False and busy["link"] == "down"
            assert "another program" in busy["message"].lower()
        finally:
            link.stop()
    finally:
        os.close(master)
        os.close(slave)

    master, slave = pty.openpty()
    try:
        name = os.ttyname(slave)
        link = LinkSimulator(medium="fd", framing="ascii", serial_fd=master, echo=True)
        link.start()
        try:
            _survey(
                tmp_path / "ascii.db",
                discover_serial,
                {
                    "kind": "rs232",
                    "framing": "ascii",
                    "serial_port": name,
                    "baud": 9600,
                    "bytesize": 8,
                    "parity": "N",
                    "echo_suppress": True,
                },
            )
        finally:
            link.stop()
    finally:
        os.close(master)
        os.close(slave)


def test_http_flow_over_rtu_tcp(tmp_path):
    link = LinkSimulator(medium="tcp", framing="rtu", port=0)
    link.start()
    try:
        app = create_app(data_dir=tmp_path, sim_port=0, start_simulator=False)
        with TestClient(app) as client:
            started = client.post(
                "/api/discover",
                json={
                    "transport": "rtu_tcp",
                    "hosts": "127.0.0.1",
                    "port": link.port,
                    "unit_start": 1,
                    "unit_end": 4,
                    "timeout": 1,
                    "delay_ms": 0,
                    "stop_after_timeouts": 0,
                    "then_scan": False,
                },
            ).json()
            finished = _wait(client, started["id"])
            assert finished["status"] == "done", finished.get("error")
            devices = client.get("/api/devices").json()
            air = next(device for device in devices if device["product_code"] == "AHU-100")
            assert air["transport"] == "rtu_tcp"
            checked = client.post(
                "/api/connections/test",
                json={"transport": "rtu_tcp", "hosts": "127.0.0.1", "port": link.port, "test_unit": 1, "timeout": 1},
            ).json()
            assert checked["ok"] is True
            _finish_through_pdf(client, air["id"])
    finally:
        link.stop()


def _survey(db_path, discover, kwargs):
    found = discover(unit_start=1, unit_end=4, timeout=1, delay=0, stop_after_timeouts=0, **kwargs)
    assert any(device.product_code == "AHU-100" for device in found)
    store = Store(db_path)
    store.seed_builtins()
    for device in found:
        store.upsert_device(device)
    air = next(device for device in store.list_devices() if device["product_code"] == "AHU-100")
    scan_device(
        store, air["id"],
        ranges=[{"function": "holding", "start": 0, "count": 16}],
        chunk=16, timeout=1, delay=0,
    )
    assert auto_match_device(store, air["id"])["status"] == "matched"
    row = next(item for item in device_map(store, air["id"])["rows"] if item["name"] == "Supply Air Temp")
    assert row["quality"] == "good"
    profile_id = store.create_profile("Link check", [{**row, "device_id": air["id"]}])
    profile = read_profile(store, profile_id, timeout=1, delay=0)
    assert profile["points"][0]["last_quality"] == "good"
    pdf = build_pdf(site_name="Harbor Tower", prepared_by="Facilities Engineering", title="Link check", points=profile["points"])
    text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(pdf)).pages)
    assert "Supply Air Temp" in text
    assert "Supply Air Temp" in build_csv(site_name="Harbor Tower", prepared_by="Facilities Engineering", points=profile["points"])


def _finish_through_pdf(client, device_id):
    job = client.post(
        f"/api/devices/{device_id}/scan",
        json={"ranges": [{"function": "holding", "start": 0, "count": 16}], "chunk": 16, "timeout": 1, "delay_ms": 0},
    ).json()
    assert _wait(client, job["id"])["status"] == "done"
    assert client.post(f"/api/devices/{device_id}/auto-match").json()["status"] == "matched"
    mapped = client.get(f"/api/devices/{device_id}/map").json()
    supply = next(row for row in mapped["rows"] if row["name"] == "Supply Air Temp")
    profile = client.post("/api/profiles", json={"name": "RTU TCP check", "points": [{**supply, "device_id": device_id}]}).json()
    pdf = client.post(
        f"/api/profiles/{profile['id']}/pdf",
        json={"title": "RTU TCP check", "site_name": "Harbor Tower", "prepared_by": "Facilities Engineering", "read_first": True, "delay_ms": 0},
    )
    assert pdf.status_code == 200
    assert b"Supply" in pdf.content or pdf.content.startswith(b"%PDF")
    text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(pdf.content)).pages)
    assert "Supply Air Temp" in text
    csv = client.post(
        f"/api/profiles/{profile['id']}/csv",
        json={"site_name": "Harbor Tower", "prepared_by": "Facilities Engineering", "read_first": False},
    )
    assert csv.status_code == 200
    assert b"Supply Air Temp" in csv.content


def _wait(client, job_id):
    import time

    last = None
    for _ in range(200):
        last = client.get(f"/api/jobs/{job_id}").json()
        if last["status"] != "running":
            return last
        time.sleep(0.05)
    raise AssertionError(last)
