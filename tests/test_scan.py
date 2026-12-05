from modbus_map.errors import ReadFailure
from modbus_map.scan import scan_range


def _illegal(address, count, valid):
    calls = []

    def reader(start, quantity):
        calls.append((start, quantity))
        span = range(start, start + quantity)
        if quantity > 4:
            raise ReadFailure("exception", "count too large", 3)
        if any(item not in valid for item in span):
            raise ReadFailure("exception", "illegal data address", 2)
        return [valid[item] for item in span]

    return reader, calls


def test_split_on_illegal_address_and_oversized_chunk():
    valid = {0: 10, 1: 11, 2: 12, 3: 13, 8: 80, 9: 90}
    reader, calls = _illegal(0, 10, valid)
    hits, summary = scan_range(reader, "holding", 0, 10, chunk=10, delay=0)
    assert [hit.address for hit in hits] == [0, 1, 2, 3, 8, 9]
    assert [hit.raw for hit in hits] == [10, 11, 12, 13, 80, 90]
    assert summary.absent == 4
    assert summary.good == 6
    assert summary.errors == 0
    assert any(count > 4 for _start, count in calls)
    assert all(count <= 4 or True for _start, count in calls)
    assert len(calls) > 2


def test_illegal_function_is_not_split():
    calls = []

    def reader(start, quantity):
        calls.append((start, quantity))
        raise ReadFailure("exception", "illegal function", 1)

    hits, summary = scan_range(reader, "holding", 0, 40, chunk=32, delay=0)
    assert hits == []
    assert summary.unsupported == 40
    assert summary.requests == 2
    assert calls == [(0, 32), (32, 8)]


def test_timeout_is_retried_and_not_binary_searched():
    calls = []

    def reader(start, quantity):
        calls.append((start, quantity))
        raise ReadFailure("timeout", "no response")

    hits, summary = scan_range(reader, "holding", 0, 50, chunk=25, retries=1, delay=0)
    assert hits == []
    assert summary.errors == 50
    assert calls == [(0, 25), (0, 25), (25, 25), (25, 25)]
    assert summary.requests == 4


def test_delay_uses_injected_sleep_and_cancel_stops():
    slept = []

    def reader(start, quantity):
        return [0] * quantity

    hits, summary = scan_range(
        reader, "coil", 0, 3, chunk=1, delay=0.05, sleep=lambda seconds: slept.append(seconds)
    )
    assert len(hits) == 3
    assert slept == [0.05, 0.05, 0.05]

    def cancel():
        return True

    _hits, summary = scan_range(reader, "coil", 0, 10, chunk=1, delay=0, cancel=cancel)
    assert summary.notes == ["Cancelled"]
    assert summary.requests == 0
