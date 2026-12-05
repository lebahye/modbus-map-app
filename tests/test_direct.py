"""Direct connect: serial auto-detect, link-local advice, and a one-cable scan."""

from __future__ import annotations

import os
import sys

import pytest
import serial

from modbus_map.direct import (
    BAUD_ORDER,
    FACTORY_HOSTS,
    LINE_ORDER,
    SearchStopped,
    autodetect_serial,
    classify_ipv4,
    describe_line,
    direct_hosts_for,
    ethernet_status,
    factory_hosts_on,
    interfaces_from_darwin,
    interfaces_from_windows,
    line_settings,
    scan_direct_hosts,
    subnet_hosts,
    unit_search_order,
)
from modbus_map.discover import DiscoveredDevice
from modbus_map.linksim import LinkSimulator
from modbus_map.simulator import AirHandler, Simulator
from modbus_map.store import Store


def test_slave_order_tries_likely_ids_and_never_broadcast():
    order = unit_search_order()
    assert order[:3] == [1, 2, 247]
    assert 0 not in order
    assert order == list(dict.fromkeys(order))
    assert set(order) == set(range(1, 248))
    lines = line_settings()
    assert [item["baud"] for item in lines[:8]] == [9600] * 8
    assert lines[0]["parity"] == "N" and lines[0]["framing"] == "rtu"
    assert lines[1]["framing"] == "ascii"
    assert BAUD_ORDER[:2] == (9600, 19200)
    assert LINE_ORDER[1] == (8, "E", 1.0)
    with pytest.raises(ValueError):
        unit_search_order((0,))


def test_autodetect_stops_at_a_nondefault_serial_device():
    """A simulated device answers only at 19200 8E1 RTU, slave 17."""
    calls = []

    def probe(**kwargs):
        calls.append((kwargs["baud"], kwargs["parity"], kwargs["stopbits"], kwargs["framing"], kwargs["unit"]))
        if (
            kwargs["baud"] == 19200
            and kwargs["parity"] == "E"
            and kwargs["stopbits"] == 1
            and kwargs["framing"] == "rtu"
            and kwargs["unit"] == 17
        ):
            return DiscoveredDevice(
                transport="rs485_2",
                host="",
                port=0,
                serial_port=kwargs["serial_port"],
                baud=19200,
                parity="E",
                stopbits=1,
                bytesize=8,
                framing="rtu",
                rts_mode="toggle",
                unit_id=17,
                probe_note="simulated",
            )
        return None

    found = autodetect_serial(
        serial_port="COM3",
        kind="rs485_2",
        delay=0,
        probe=probe,
        units=[1, 2, 247, 17],
        bauds=(9600, 19200),
        lines=((8, "N", 1.0), (8, "E", 1.0)),
        framings=("rtu", "ascii"),
    )
    assert found is not None
    assert found.unit_id == 17
    assert found.baud == 19200
    assert found.parity == "E"
    assert found.framing == "rtu"
    assert found.rts_mode == "toggle"
    assert (19200, "E", 1.0, "rtu", 17) in calls
    assert calls[0] == (9600, "N", 1.0, "rtu", 1)
    assert all(unit != 0 for *_rest, unit in calls)
    assert calls.index((19200, "E", 1.0, "rtu", 17)) < len(calls) - 0
    assert (19200, "E", 1.0, "ascii", 1) not in calls


def test_autodetect_can_be_cancelled_before_the_next_probe():
    def probe(**_kwargs):
        return None

    cancelled = {"n": 0}

    def cancel():
        cancelled["n"] += 1
        return cancelled["n"] > 2

    found = autodetect_serial(serial_port="COM4", delay=0, probe=probe, cancel=cancel, units=[1, 2, 3])
    assert found is None
    assert cancelled["n"] >= 2


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no pseudo-terminal for a virtual serial pair")
def test_real_serial_device_at_an_unusual_baud_and_id():
    """The virtual port answers only at 19200, and only slave 17 exists.

    A PTY rejects an exclusive open at 8E1, so even parity is covered by the
    simulated-device test above. This one uses the real RTU client.
    """
    import pty

    master, slave = pty.openpty()
    name = os.ttyname(slave)
    device = AirHandler()
    device.unit_id = 17
    sim = LinkSimulator(medium="fd", framing="rtu", serial_fd=master, simulator=Simulator(units=[device]))
    sim.start()
    real = serial.serial_for_url

    def gated(url, *args, **kwargs):
        port = real(url, *args, **kwargs)
        if int(kwargs.get("baudrate") or 0) == 19200 and kwargs.get("parity") == "N":
            return port

        class Silent:
            def write(self, data):
                return len(data)

            def read(self, _size=1):
                return b""

            def close(self):
                port.close()

            def __getattr__(self, item):
                return getattr(port, item)

        return Silent()

    serial.serial_for_url = gated
    try:
        found = autodetect_serial(
            serial_port=name,
            kind="rs232",
            timeout=0.2,
            delay=0,
            bauds=(9600, 19200),
            lines=((8, "N", 1.0),),
            framings=("rtu",),
            units=[1, 17],
        )
    finally:
        serial.serial_for_url = real
        sim.stop()
        os.close(master)
        os.close(slave)
    assert found is not None
    assert (found.baud, found.parity, found.unit_id, found.framing) == (19200, "N", 17, "rtu")


def test_link_local_is_not_scanned_and_static_ip_steps_are_guidance_only():
    status = ethernet_status(
        [
            {
                "name": "Ethernet",
                "description": "Ethernet",
                "kind": "ethernet",
                "up": True,
                "ip": "169.254.42.8",
                "prefix": 16,
                "state": "link-local",
                "mac": "",
            }
        ]
    )
    assert status["state"] == "link-local"
    assert status["can_scan_subnet"] is False
    assert status["changes_network_settings"] is False
    assert "169.254" in status["detail"]
    assert "will not change" in status["detail"].lower()
    assert any("Manual" in step for step in status["static_ip"]["windows"])
    assert any("Manually" in step for step in status["static_ip"]["macos"])
    assert status["wiring"]["rs232"]["points"]
    assert "pin 2" in " ".join(status["wiring"]["rs232"]["points"]).lower()
    assert "null-modem" in " ".join(status["wiring"]["rs232"]["points"]).lower()
    assert "swap" in " ".join(status["wiring"]["rs485"]["points"]).lower()
    assert "crossover" in " ".join(status["wiring"]["ethernet"]["points"]).lower()
    with pytest.raises(ValueError, match="169.254|static|subnet"):
        direct_hosts_for("subnet", status=status)
    assert subnet_hosts("169.254.42.8", 16) == []
    assert classify_ipv4("169.254.1.1") == "link-local"
    assert classify_ipv4("") == "none"
    assert classify_ipv4("127.0.0.1") == "loopback"


def test_direct_subnet_lists_the_cable_and_a_scan_finds_the_simulator():
    hosts = subnet_hosts("192.168.1.20", 24)
    assert "192.168.1.1" in hosts
    assert "192.168.1.20" not in hosts
    assert "192.168.1.0" not in hosts
    assert "192.168.1.255" not in hosts
    assert len(hosts) == 253
    assert factory_hosts_on("192.168.1.20", 24)[0] == "192.168.1.1"
    assert "10.0.0.1" in FACTORY_HOSTS
    assert "10.0.0.1" not in factory_hosts_on("192.168.1.20", 24)
    status = ethernet_status(
        [
            {
                "name": "Ethernet",
                "kind": "ethernet",
                "up": True,
                "ip": "192.168.1.20",
                "prefix": 24,
                "state": "usable",
                "mac": "",
                "description": "Ethernet",
            }
        ]
    )
    assert status["can_scan_subnet"] is True
    assert status["host_count"] == 253
    assert status["changes_network_settings"] is False
    sim = Simulator(host="127.0.0.1", port=0)
    sim.start()
    try:
        found = scan_direct_hosts([sim.host], port=sim.port, timeout=0.4, connect_timeout=0.4, delay=0)
    finally:
        sim.stop()
    assert any(device.unit_id == 1 and device.transport == "tcp" for device in found)
    assert all(device.unit_id != 0 for device in found)


def test_no_address_and_parsed_os_listings():
    empty = ethernet_status(
        [{"name": "en0", "kind": "ethernet", "up": True, "ip": "", "prefix": 0, "state": "none", "description": "Ethernet", "mac": ""}]
    )
    assert empty["state"] == "none"
    assert empty["can_scan_subnet"] is False
    darwin = interfaces_from_darwin(
        "Hardware Port: Ethernet\nDevice: en0\nEthernet Address: aa:bb:cc:dd:ee:ff\n\n"
        "Hardware Port: Wi-Fi\nDevice: en1\nEthernet Address: 11:22:33:44:55:66\n",
        "en0: flags=8863<UP,BROADCAST,RUNNING> mtu 1500\n\tinet 10.0.0.20 netmask 0xffffff00 broadcast 10.0.0.255\n"
        "en1: flags=8863<UP,BROADCAST,RUNNING> mtu 1500\n\tinet 192.168.0.20 netmask 0xffffff00 broadcast 192.168.0.255\n",
    )
    ethernet = next(item for item in darwin if item["kind"] == "ethernet")
    assert ethernet["ip"] == "10.0.0.20" and ethernet["prefix"] == 24 and ethernet["up"] is True
    assert any(item["kind"] == "wifi" for item in darwin)
    windows = interfaces_from_windows(
        [{"name": "Ethernet", "description": "USB Ethernet", "status": "Up", "virtual": False, "media": "802.3", "ip": "192.168.0.20", "prefix": 24, "mac": "aa"}]
    )
    assert windows[0]["kind"] == "ethernet"
    assert windows[0]["state"] == "usable"


def test_port_memory_survives_and_a_missing_port_stops_the_search(tmp_path):
    store = Store(tmp_path / "modbus_map.db")
    store.remember_port(
        "COM7",
        {
            "kind": "rs232",
            "framing": "rtu",
            "baud": 19200,
            "parity": "E",
            "stopbits": 1,
            "bytesize": 8,
            "unit_id": 17,
            "rts_mode": "off",
            "echo_suppress": False,
        },
    )
    remembered = store.recall_port("COM7")
    assert remembered["baud"] == 19200
    assert remembered["unit_id"] == 17
    assert store.recall_port("COM8") is None
    with pytest.raises(SearchStopped):
        autodetect_serial(serial_port="COM399-does-not-exist", timeout=0.1, delay=0, bauds=(9600,), lines=((8, "N", 1.0),), framings=("rtu",), units=[1])
    assert "9600" in describe_line({"baud": 9600, "bytesize": 8, "parity": "N", "stopbits": 1, "framing": "rtu"})
