"""The survey client is read-only, and the source has to stay that way.

Production modules (everything under the repo except tests and the simulator)
may not name a pymodbus write helper or build a write / file-record function
code. The simulator is excluded because it has to recognize those requests in
order to answer illegal function. Tests are excluded because they send the
refused frames at the simulator.
"""

from __future__ import annotations

import ast
import io
import tokenize
from pathlib import Path

import pytest
from pymodbus.client import ModbusTcpClient

from modbus_map.client import FORWARDED_CLIENT_ATTRS, ReadOnlyClient
from modbus_map.errors import ReadFailure
from modbus_map.simulator import Simulator

ROOT = Path(__file__).resolve().parents[1]
SKIP_PARTS = {".venv", "build", "dist", "__pycache__", ".git"}

# pymodbus helpers that send something other than FC 1, 2, 3, 4, or 43/14.
BANNED_METHODS = frozenset(
    {
        "write_coil",
        "write_coils",
        "write_register",
        "write_registers",
        "mask_write_register",
        "readwrite_registers",
        "read_write_registers",
        "write_file_record",
        "read_file_record",
        "read_exception_status",
        "read_fifo_queue",
        "report_device_id",
        "report_slave_id",
    }
)
READ_FUNCTION_CODES = frozenset({1, 2, 3, 4, 43})
# 5/6/15/16 writes, 20/21 file records, 22 mask write, 23 read/write multiple.
BANNED_FUNCTION_CODES = frozenset({5, 6, 15, 16, 20, 21, 22, 23})
_FUNCTION_CODE_UNIVERSE = READ_FUNCTION_CODES | BANNED_FUNCTION_CODES
_CLIENT_RECEIVERS = frozenset({"client", "_client", "inner", "_raw", "session"})
_HEX_BANNED = {
    "0x5",
    "0x05",
    "0x6",
    "0x06",
    "0xf",
    "0x0f",
    "0x10",
    "0x14",
    "0x15",
    "0x16",
    "0x17",
}

ALLOWED_TRANSPORT = frozenset(
    {
        "connect",
        "close",
        "set_max_no_responses",
        "socket",
        "read_coils",
        "read_discrete_inputs",
        "read_holding_registers",
        "read_input_registers",
        "read_device_information",
    }
)


def test_forwarded_client_attrs_are_only_reads():
    assert FORWARDED_CLIENT_ATTRS == ALLOWED_TRANSPORT
    assert FORWARDED_CLIENT_ATTRS.isdisjoint(BANNED_METHODS)


def test_transport_refuses_write_and_other_function_codes():
    client = ReadOnlyClient(transport="tcp", host="127.0.0.1", port=9, timeout=0.2)
    refused = sorted(BANNED_METHODS | {"execute", "diag_query_data"})
    for name in refused:
        with pytest.raises(ReadFailure):
            getattr(client._client, name)


def test_a_live_read_does_not_call_a_pymodbus_write(monkeypatch):
    called: list[str] = []

    def boom(name: str):
        def inner(self, *args, **kwargs):
            called.append(name)
            raise AssertionError(name)

        return inner

    for name in BANNED_METHODS:
        if hasattr(ModbusTcpClient, name):
            monkeypatch.setattr(ModbusTcpClient, name, boom(name))

    simulator = Simulator(port=0)
    simulator.start()
    try:
        with ReadOnlyClient(transport="tcp", host="127.0.0.1", port=simulator.port, timeout=1) as client:
            assert client.read("holding", 1, 0, 1)
            assert client.read_identity(1)
        assert called == []
        assert simulator.writes_rejected == 0
    finally:
        simulator.stop()


def test_scanner_flags_a_write_and_ignores_lookalike_numbers():
    hit = violations_in_source(
        "def build(client):\n"
        "    client.write_register(0, 1, device_id=1)\n"
        "    if function in (1, 2, 3, 4, 6):\n"
        "        return bytes((16, 0))\n"
    )
    assert any("write_register" in item for item in hit)
    assert any("function code" in item for item in hit)

    clean = violations_in_source(
        "def explain(function, errno_no):\n"
        "    '''write_coil'''\n"
        "    if function in (1, 2, 3, 4):\n"
        "        return 'read'\n"
        "    if errno_no in (16, 11):\n"
        "        return 'busy'\n"
        "    values = {0: 'vendor', 5: 'model', 6: 'application'}\n"
        "    path.write_text('saved')\n"
    )
    assert clean == []
    sneak = violations_in_source('getattr(client, "write_coil")\n')
    assert any("string write_coil" in item for item in sneak)


def test_production_modules_do_not_send_writes():
    problems: list[str] = []
    for path in _production_files():
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(ROOT).as_posix()
        for item in violations_in_source(text):
            problems.append(f"{relative}: {item}")
        for item in _hex_function_codes(text):
            problems.append(f"{relative}: {item}")
    assert problems == []


def violations_in_source(source: str) -> list[str]:
    tree = ast.parse(source)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if node.attr in BANNED_METHODS or node.attr.startswith("diag_"):
                found.append(f"line {node.lineno}: calls {node.attr}")
            elif node.attr.startswith("write_") and _is_client_receiver(node.value):
                found.append(f"line {node.lineno}: calls {node.attr}")
            elif node.attr == "execute" and _is_client_receiver(node.value):
                found.append(f"line {node.lineno}: calls execute on the Modbus client")
        elif isinstance(node, ast.Name) and node.id in BANNED_METHODS:
            found.append(f"line {node.lineno}: names {node.id}")
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in BANNED_METHODS or (alias.asname and alias.asname in BANNED_METHODS):
                    found.append(f"line {node.lineno}: imports {alias.name}")
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id == "function"
                    and isinstance(node.value, ast.Constant)
                    and node.value.value in BANNED_FUNCTION_CODES
                ):
                    found.append(f"line {node.lineno}: assigns function code {node.value.value}")
        elif isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "function":
            for comparator in node.comparators:
                if isinstance(comparator, ast.Constant) and comparator.value in BANNED_FUNCTION_CODES:
                    found.append(f"line {node.lineno}: compares function code {comparator.value}")
        elif isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            values = _int_collection(node)
            if values and _is_banned_function_code_set(values):
                found.append(f"line {node.lineno}: function code set {values}")
        elif isinstance(node, ast.Call):
            found.extend(_call_violations(node))
    found.extend(_string_violations(tree))
    return found


def _string_violations(tree: ast.AST) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            if (
                isinstance(child, ast.Constant)
                and isinstance(child.value, str)
                and child.value in BANNED_METHODS
                and not isinstance(node, ast.Expr)
            ):
                found.append(f"line {child.lineno}: string {child.value}")
    return found


def _call_violations(node: ast.Call) -> list[str]:
    found: list[str] = []
    func = node.func
    name = func.id if isinstance(func, ast.Name) else ""
    if name in {"bytes", "bytearray"} and node.args:
        first = _first_int(node.args[0])
        if first in BANNED_FUNCTION_CODES:
            found.append(f"line {node.lineno}: function code {first} opens a byte string")
    if name == "pack" or (isinstance(func, ast.Attribute) and func.attr == "pack"):
        for arg in node.args[1:]:
            if isinstance(arg, ast.Constant) and arg.value in BANNED_FUNCTION_CODES:
                found.append(f"line {node.lineno}: function code {arg.value} is packed into a frame")
    return found


def _int_collection(node: ast.Tuple | ast.List | ast.Set) -> list[int] | None:
    values: list[int] = []
    for elt in node.elts:
        if isinstance(elt, ast.Constant) and isinstance(elt.value, int) and not isinstance(elt.value, bool):
            values.append(elt.value)
        else:
            return None
    return values


def _is_banned_function_code_set(values: list[int]) -> bool:
    if not values or not set(values) <= _FUNCTION_CODE_UNIVERSE:
        return False
    return any(value in BANNED_FUNCTION_CODES for value in values)


def _first_int(node: ast.AST) -> int | None:
    if isinstance(node, (ast.Tuple, ast.List)) and node.elts:
        elt = node.elts[0]
        if isinstance(elt, ast.Constant) and isinstance(elt.value, int) and not isinstance(elt.value, bool):
            return elt.value
    return None


def _is_client_receiver(node: ast.AST) -> bool:
    if isinstance(node, ast.Name) and node.id in _CLIENT_RECEIVERS:
        return True
    if isinstance(node, ast.Attribute) and node.attr in _CLIENT_RECEIVERS:
        return True
    return False


def _hex_function_codes(source: str) -> list[str]:
    found: list[str] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
    except tokenize.TokenError:
        return found
    for token in tokens:
        if token.type == tokenize.NUMBER and token.string.lower() in _HEX_BANNED:
            found.append(f"line {token.start[0]}: hex function code {token.string}")
    return found


def _production_files() -> list[Path]:
    files: list[Path] = []
    for path in ROOT.rglob("*.py"):
        if any(part in SKIP_PARTS for part in path.parts):
            continue
        relative = path.relative_to(ROOT)
        if relative.parts[0] == "tests":
            continue
        if relative.as_posix() == "modbus_map/simulator.py":
            continue
        files.append(path)
    return files
