"""Parse the host ranges a facilities tech actually types."""

from __future__ import annotations

import ipaddress


def _ipv4_to_int(text: str) -> int:
    parts = text.strip().split(".")
    if len(parts) != 4:
        raise ValueError(f"Not an IPv4 address: {text}")
    numbers = []
    for part in parts:
        if not part.isdigit():
            raise ValueError(f"Not an IPv4 address: {text}")
        value = int(part)
        if not 0 <= value <= 255:
            raise ValueError(f"Not an IPv4 address: {text}")
        numbers.append(value)
    return (numbers[0] << 24) | (numbers[1] << 16) | (numbers[2] << 8) | numbers[3]


def _int_to_ipv4(value: int) -> str:
    return ".".join(str((value >> shift) & 255) for shift in (24, 16, 8, 0))


def _expand_token(token: str) -> list[str]:
    token = token.strip()
    if not token:
        return []
    if "/" in token:
        try:
            network = ipaddress.ip_network(token, strict=False)
        except ValueError as exc:
            raise ValueError(f"Not a network: {token}") from exc
        if not isinstance(network, ipaddress.IPv4Network):
            raise ValueError("Only IPv4 ranges are supported")
        hosts = [str(host) for host in network.hosts()]
        return hosts or [str(network.network_address)]
    if "-" in token:
        left, right = token.split("-", 1)
        left = left.strip()
        right = right.strip()
        start = _ipv4_to_int(left)
        if "." in right:
            end = _ipv4_to_int(right)
        else:
            if not right.isdigit():
                raise ValueError(f"Not a host range: {token}")
            last = int(right)
            if not 0 <= last <= 255:
                raise ValueError(f"Not a host range: {token}")
            end = (start & 0xFFFFFF00) | last
        if end < start:
            raise ValueError(f"Range goes backwards: {token}")
        return [_int_to_ipv4(value) for value in range(start, end + 1)]
    _ipv4_to_int(token)
    return [token]


def parse_hosts(text: str, *, limit: int = 512) -> list[str]:
    """Accept a single IP, comma list, `10.0.0.10-10.0.0.20`, `10.0.0.10-20`, or CIDR."""
    if not text or not text.strip():
        raise ValueError("Enter at least one host")
    hosts: list[str] = []
    seen: set[str] = set()
    for token in text.split(","):
        for host in _expand_token(token):
            if host not in seen:
                seen.add(host)
                hosts.append(host)
            if len(hosts) > limit:
                raise ValueError(
                    f"That range is {len(hosts)} hosts, above the limit of {limit}. "
                    "Split the scan so a timeout cannot stall the building network for hours."
                )
    if not hosts:
        raise ValueError("Enter at least one host")
    return hosts
