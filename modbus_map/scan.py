"""Chunked register scans that shrink a block only when the device exceptions.

Timeouts are not binary-searched. Splitting a timeout into dozens of single
reads is how a survey tool takes down a busy gateway, so a timed-out block is
retried a few times and then recorded as an error.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from modbus_map.errors import ReadFailure

Sleep = Callable[[float], None]
Reader = Callable[[int, int], list[int]]


@dataclass
class ScanHit:
    function: str
    address: int
    raw: int


@dataclass
class BlockSummary:
    function: str
    start: int
    count: int
    good: int = 0
    absent: int = 0
    unsupported: int = 0
    errors: int = 0
    requests: int = 0
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "function": self.function,
            "start": self.start,
            "count": self.count,
            "good": self.good,
            "absent": self.absent,
            "unsupported": self.unsupported,
            "errors": self.errors,
            "requests": self.requests,
            "notes": list(self.notes),
        }


@dataclass
class ScanResult:
    hits: list[ScanHit] = field(default_factory=list)
    blocks: list[BlockSummary] = field(default_factory=list)

    @property
    def requests(self) -> int:
        return sum(block.requests for block in self.blocks)

    @property
    def good(self) -> int:
        return sum(block.good for block in self.blocks)


def max_chunk(function: str, requested: int) -> int:
    """Modbus allows 125 registers or 2000 bits in one read."""
    ceiling = 2000 if function in ("coil", "discrete") else 125
    return max(1, min(int(requested), ceiling))


def scan_range(
    reader: Reader,
    function: str,
    start: int,
    count: int,
    *,
    chunk: int = 32,
    retries: int = 0,
    delay: float = 0.0,
    cancel: Callable[[], bool] | None = None,
    sleep: Sleep = time.sleep,
) -> tuple[list[ScanHit], BlockSummary]:
    """Scan `[start, start+count)`.

    `reader(address, count)` returns raw values or raises ReadFailure.
    Illegal-address and illegal-value exceptions split the block in half.
    Illegal function does not: the device does not implement that table.
    """
    if count < 1:
        raise ValueError("Scan count must be at least 1")
    if not 0 <= start <= 65535 or start + count > 65536:
        raise ValueError("Scan range is outside 0..65535")
    summary = BlockSummary(function=function, start=start, count=count)
    hits: list[ScanHit] = []
    pending: list[tuple[int, int]] = []
    size = max_chunk(function, chunk)
    cursor = start
    remaining = count
    while remaining:
        take = min(size, remaining)
        pending.append((cursor, take))
        cursor += take
        remaining -= take

    while pending:
        if cancel and cancel():
            summary.notes.append("Cancelled")
            break
        address, length = pending.pop(0)
        values, failure, sent = _attempt(reader, address, length, retries, delay, cancel, sleep)
        summary.requests += sent
        if values is not None:
            for offset, raw in enumerate(values):
                hits.append(ScanHit(function, address + offset, int(raw) & 0xFFFF))
            summary.good += length
            continue
        assert failure is not None
        if failure.kind == "exception" and failure.code == 1:
            summary.unsupported += length
            summary.notes.append(
                f"{function} {address}..{address + length - 1}: function not supported"
            )
            continue
        if failure.kind == "exception" and failure.code in (2, 3) and length > 1:
            mid = length // 2
            pending.insert(0, (address + mid, length - mid))
            pending.insert(0, (address, mid))
            continue
        if failure.kind == "exception" and failure.code in (2, 3):
            summary.absent += 1
            continue
        summary.errors += length
        summary.notes.append(
            f"{function} {address}..{address + length - 1}: {failure.kind} — {failure.message}"
        )
    # The same "function not supported" note would repeat for every original chunk.
    deduped: list[str] = []
    for note in summary.notes:
        if note not in deduped:
            deduped.append(note)
    summary.notes = deduped
    return hits, summary


def _attempt(
    reader: Reader,
    address: int,
    length: int,
    retries: int,
    delay: float,
    cancel: Callable[[], bool] | None,
    sleep: Sleep,
) -> tuple[list[int] | None, ReadFailure | None, int]:
    failure: ReadFailure | None = None
    sent = 0
    attempts = max(1, int(retries) + 1)
    for attempt in range(attempts):
        if cancel and cancel():
            return None, ReadFailure("protocol", "Cancelled"), sent
        sent += 1
        try:
            values = reader(address, length)
        except ReadFailure as exc:
            failure = exc
            retry = exc.kind == "timeout" or (exc.kind == "exception" and exc.code == 6)
            if retry and attempt + 1 < attempts:
                if delay:
                    sleep(delay)
                continue
            if delay:
                sleep(delay)
            return None, failure, sent
        if delay:
            sleep(delay)
        if len(values) != length:
            return None, ReadFailure("protocol", f"Short response ({len(values)} of {length})"), sent
        return list(values), None, sent
    return None, failure or ReadFailure("timeout", "No response"), sent
