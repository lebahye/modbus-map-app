import pytest

from modbus_map.hosts import parse_hosts


def test_host_ranges():
    assert parse_hosts("127.0.0.1") == ["127.0.0.1"]
    assert parse_hosts("10.0.0.10-10.0.0.12") == ["10.0.0.10", "10.0.0.11", "10.0.0.12"]
    assert parse_hosts("10.0.0.10-12") == ["10.0.0.10", "10.0.0.11", "10.0.0.12"]
    assert parse_hosts("10.0.0.1, 10.0.0.1, 10.0.0.2") == ["10.0.0.1", "10.0.0.2"]
    assert parse_hosts("192.168.1.0/30") == ["192.168.1.1", "192.168.1.2"]


def test_host_range_is_capped():
    with pytest.raises(ValueError):
        parse_hosts("10.0.0.0/16", limit=512)
    with pytest.raises(ValueError):
        parse_hosts("10.0.0.20-10.0.0.10")
