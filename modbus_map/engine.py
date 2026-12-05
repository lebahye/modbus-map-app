"""Survey steps shared by the API and the tests.

Discovery, scanning, template matching, and live reads all go through here so
the pacing rules live in one place.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from modbus_map.client import ReadOnlyClient
from modbus_map.decode import decode_point, format_engineering, modbus_reference, register_width
from modbus_map.discover import discover_rtu, discover_rtu_tcp, discover_serial, discover_tcp
from modbus_map.errors import DecodeError, ReadFailure
from modbus_map.library import match_templates
from modbus_map.points import clean_point
from modbus_map.scan import ScanHit, scan_range
from modbus_map.store import Store, now_iso

Log = Callable[[str], None]
Cancel = Callable[[], bool]

DEFAULT_RANGES = [
    {"function": "coil", "start": 0, "count": 32},
    {"function": "discrete", "start": 0, "count": 32},
    {"function": "input", "start": 0, "count": 32},
    {"function": "holding", "start": 0, "count": 48},
]

_ORDER = {"coil": 0, "discrete": 1, "input": 2, "holding": 3}


def discover_and_save(store: Store, params: dict, log: Log, cancel: Cancel) -> dict:
    transport = params.get("transport") or "tcp"
    kwargs = dict(
        unit_start=int(params.get("unit_start") or 1),
        unit_end=int(params.get("unit_end") or 32),
        timeout=float(params.get("timeout") or 0.8),
        retries=int(params.get("retries") or 0),
        delay=float(params.get("delay_ms") or 0) / 1000.0,
        stop_after_timeouts=int(params.get("stop_after_timeouts") or 0),
        on_log=log,
        cancel=cancel,
    )
    if transport == "tcp":
        found = discover_tcp(
            hosts=str(params.get("hosts") or ""),
            port=int(params.get("port") or 502),
            connect_timeout=float(params.get("connect_timeout") or 0.4),
            **kwargs,
        )
    elif transport == "rtu_tcp":
        found = discover_rtu_tcp(
            hosts=str(params.get("hosts") or ""),
            port=int(params.get("port") or 4001),
            connect_timeout=float(params.get("connect_timeout") or 0.4),
            **kwargs,
        )
    elif transport in ("rtu", "rs232", "rs485_2", "rs485_4"):
        kind = "rs232" if transport == "rtu" else transport
        framing = str(params.get("framing") or "rtu")
        rts_mode = str(params.get("rts_mode") or ("toggle" if kind == "rs485_2" else "off"))
        found = discover_serial(
            kind=kind,
            framing=framing,
            serial_port=str(params.get("serial_port") or ""),
            baud=int(params.get("baud") or 9600),
            parity=str(params.get("parity") or "N"),
            stopbits=float(params.get("stopbits") or 1),
            bytesize=int(params.get("bytesize") or 8),
            rts_mode=rts_mode,
            echo_suppress=bool(params.get("echo_suppress")),
            **kwargs,
        )
    else:
        raise ValueError("Unknown connection type")
    ids = [store.upsert_device(device) for device in found]
    log(f"Saved {len(ids)} device{'s' if len(ids) != 1 else ''}")
    if params.get("then_scan") and ids and not (cancel and cancel()):
        ranges = params.get("ranges") or DEFAULT_RANGES
        for device_id in ids:
            if cancel and cancel():
                break
            device = store.get_device(device_id)
            log(f"Scanning {device['label']} (unit {device['unit_id']})")
            scan_device(
                store,
                device_id,
                ranges=ranges,
                chunk=int(params.get("chunk") or 32),
                timeout=float(params.get("timeout") or 0.8),
                retries=int(params.get("retries") or 0),
                delay=float(params.get("delay_ms") or 0) / 1000.0,
                log=log,
                cancel=cancel,
            )
        if params.get("then_match", True):
            matched = auto_match_all(store)
            log(f"Auto-matched {matched['matched']} device{'s' if matched['matched'] != 1 else ''}")
    return {"device_ids": ids, "count": len(ids)}


def scan_device(
    store: Store,
    device_id: int,
    *,
    ranges: list[dict],
    chunk: int = 32,
    timeout: float = 1.0,
    retries: int = 0,
    delay: float = 0.05,
    log: Log | None = None,
    cancel: Cancel | None = None,
) -> dict:
    device = store.get_device(device_id)
    if device is None:
        raise KeyError(device_id)
    ranges = [_clean_range(item) for item in ranges]
    if not ranges:
        raise ValueError("Choose at least one address range")
    speak = log or (lambda _message: None)
    store.set_scan_status(device_id, "scanning")
    hits: list[ScanHit] = []
    blocks = []
    try:
        with _client_for(device, timeout) as client:
            for spec in ranges:
                if cancel and cancel():
                    speak("Cancelled")
                    break
                speak(
                    f"{spec['function']} {spec['start']}..{spec['start'] + spec['count'] - 1}"
                )

                def reader(address: int, count: int, function=spec["function"]) -> list[int]:
                    return client.read(function, device["unit_id"], address, count)

                found, summary = scan_range(
                    reader,
                    spec["function"],
                    spec["start"],
                    spec["count"],
                    chunk=chunk,
                    retries=retries,
                    delay=delay,
                    cancel=cancel,
                )
                hits.extend(found)
                blocks.append(summary.to_dict())
                speak(
                    f"  {summary.good} responding, {summary.absent} empty, "
                    f"{summary.unsupported} unsupported, {summary.errors} errors, "
                    f"{summary.requests} requests"
                )
    except ReadFailure as exc:
        store.set_scan_status(device_id, "error")
        raise
    good = sum(block["good"] for block in blocks)
    errors = sum(block["errors"] for block in blocks)
    status = "error" if errors and good == 0 else "scanned"
    summary = {
        "requests": sum(block["requests"] for block in blocks),
        "good": good,
        "absent": sum(block["absent"] for block in blocks),
        "unsupported": sum(block["unsupported"] for block in blocks),
        "errors": errors,
        "blocks": blocks,
    }
    stored = [{"function": hit.function, "address": hit.address, "raw": hit.raw} for hit in hits]
    store.replace_scan(device_id, stored, summary, status)
    return summary


def auto_match_device(store: Store, device_id: int) -> dict:
    device = store.get_device(device_id)
    if device is None:
        raise KeyError(device_id)
    templates = []
    for brief in store.list_templates():
        full = store.get_template(brief["id"])
        if full:
            templates.append(full)
    result = match_templates(device, templates)
    if result["status"] == "matched":
        store.update_device(device_id, template_id=result["template"]["id"], template_set=True)
    return {
        "status": result["status"],
        "template_id": None if result["template"] is None else result["template"]["id"],
        "template_name": None if result["template"] is None else result["template"]["name"],
        "candidates": [
            {"id": item["id"], "name": item["name"], "product_code": item["product_code"]}
            for item in result["candidates"]
        ],
    }


def auto_match_all(store: Store) -> dict:
    matched = 0
    ambiguous = 0
    none = 0
    for device in store.list_devices():
        result = auto_match_device(store, device["id"])
        if result["status"] == "matched":
            matched += 1
        elif result["status"] == "ambiguous":
            ambiguous += 1
        else:
            none += 1
    return {"matched": matched, "ambiguous": ambiguous, "none": none}


def device_map(
    store: Store,
    device_id: int,
    points: list[dict] | None = None,
    *,
    include_unlabeled: bool | None = None,
    sort: bool = True,
) -> dict:
    device = store.get_device(device_id)
    if device is None:
        raise KeyError(device_id)
    template = store.get_template(device["template_id"]) if device.get("template_id") else None
    if points is not None:
        chosen = points
        if include_unlabeled is None:
            include_unlabeled = False
    else:
        chosen = template["points"] if template else []
        if include_unlabeled is None:
            include_unlabeled = True
    rows = merge_map(
        store.scan_hits(device_id),
        chosen,
        include_unlabeled=include_unlabeled,
        sort=sort,
    )
    return {
        "device": device,
        "template": template,
        "summary": store.scan_summary(device_id),
        "rows": rows,
    }


def all_points(store: Store) -> list[dict]:
    rows = []
    for device in store.list_devices():
        mapped = device_map(store, device["id"])
        for row in mapped["rows"]:
            item = dict(row)
            item["device_id"] = device["id"]
            item["device_label"] = device["label"]
            item["unit_id"] = device["unit_id"]
            item["host"] = device["host"]
            item["port"] = device["port"]
            item["serial_port"] = device["serial_port"]
            item["transport"] = device["transport"]
            rows.append(item)
    return rows


def merge_map(
    hits: list[dict],
    points: list[dict],
    *,
    include_unlabeled: bool = True,
    sort: bool = True,
) -> list[dict]:
    """Label scanned addresses with a template, and keep unlabeled hits visible."""
    by_address = {(hit["function"], hit["address"]): hit["raw"] for hit in hits}
    consumed: set[tuple[str, int]] = set()
    rows: list[dict] = []
    for point in points or []:
        width = register_width(point["data_type"])
        keys = [(point["function"], point["address"] + offset) for offset in range(width)]
        consumed.update(keys)
        raw_regs = []
        missing = False
        for key in keys:
            if key not in by_address:
                missing = True
            else:
                raw_regs.append(by_address[key])
        rows.append(_labeled_row(point, raw_regs, missing))
    if include_unlabeled:
        for (function, address), raw in sorted(by_address.items(), key=lambda item: (_ORDER[item[0][0]], item[0][1])):
            if (function, address) in consumed:
                continue
            data_type = "bool" if function in ("coil", "discrete") else "uint16"
            rows.append(
                _labeled_row(
                    {
                        "name": "",
                        "function": function,
                        "address": address,
                        "data_type": data_type,
                        "word_order": "ABCD",
                        "scale": 1,
                        "offset": 0,
                        "units": "",
                        "bit": None,
                        "description": "",
                    },
                    [raw],
                    False,
                    labeled=False,
                )
            )
    if sort:
        rows.sort(
            key=lambda row: (
                _ORDER[row["function"]],
                row["address"],
                -1 if row["bit"] is None else row["bit"],
                row["name"],
            )
        )
    return rows


def read_profile(store: Store, profile_id: int, *, timeout: float = 1.0, retries: int = 0, delay: float = 0.05) -> dict:
    profile = store.get_profile(profile_id)
    if profile is None:
        raise KeyError(profile_id)
    by_device: dict[int, list[dict]] = {}
    for point in profile["points"]:
        by_device.setdefault(point["device_id"], []).append(point)
    readings = []
    for device_id, points in by_device.items():
        device = store.get_device(device_id)
        if device is None:
            continue
        try:
            with _client_for(device, timeout) as client:
                values = read_points(
                    client, device["unit_id"], points, retries=retries, delay=delay
                )
        except ReadFailure as exc:
            values = [_failure_reading(exc) for _point in points]
        for point, value in zip(points, values):
            value["id"] = point["id"]
            readings.append(value)
    store.save_readings(profile_id, readings)
    return store.get_profile(profile_id)


def read_points(client: ReadOnlyClient, unit_id: int, points: list[dict], *, retries: int, delay: float) -> list[dict]:
    results: dict[int, dict] = {}
    read_at = now_iso()
    for group in _groups(points):
        length = group["end"] - group["start"]
        try:
            values = _read_retry(client, group["function"], unit_id, group["start"], length, retries, delay)
        except ReadFailure:
            for index in group["indexes"]:
                point = points[index]
                width = register_width(point["data_type"])
                try:
                    values = _read_retry(
                        client, point["function"], unit_id, point["address"], width, retries, delay
                    )
                    results[index] = _decode_reading(point, values, read_at)
                except ReadFailure as exc:
                    results[index] = _failure_reading(exc, read_at)
            continue
        for index in group["indexes"]:
            point = points[index]
            width = register_width(point["data_type"])
            offset = point["address"] - group["start"]
            results[index] = _decode_reading(point, values[offset : offset + width], read_at)
    return [results[index] for index in range(len(points))]


def _groups(points: list[dict]) -> list[dict]:
    order = sorted(
        range(len(points)),
        key=lambda index: (points[index]["function"], points[index]["address"], points[index].get("bit") or 0),
    )
    groups: list[dict] = []
    current: dict | None = None
    for index in order:
        point = points[index]
        width = register_width(point["data_type"])
        ceiling = 2000 if point["function"] in ("coil", "discrete") else 120
        if (
            current
            and current["function"] == point["function"]
            and point["address"] <= current["end"]
            and point["address"] + width - current["start"] <= ceiling
        ):
            current["end"] = max(current["end"], point["address"] + width)
            current["indexes"].append(index)
            continue
        current = {
            "function": point["function"],
            "start": point["address"],
            "end": point["address"] + width,
            "indexes": [index],
        }
        groups.append(current)
    return groups


def _read_retry(client, function, unit_id, address, count, retries, delay) -> list[int]:
    attempts = max(1, int(retries) + 1)
    last: ReadFailure | None = None
    for attempt in range(attempts):
        try:
            values = client.read(function, unit_id, address, count)
        except ReadFailure as exc:
            last = exc
            retry = exc.kind == "timeout" or (exc.kind == "exception" and exc.code == 6)
            if retry and attempt + 1 < attempts:
                if delay:
                    time.sleep(delay)
                continue
            if delay:
                time.sleep(delay)
            raise
        if delay:
            time.sleep(delay)
        return values
    if last:
        raise last
    raise ReadFailure("timeout", "No response")


def _decode_reading(point: dict, registers: list[int], read_at: str) -> dict:
    try:
        value = decode_point(
            registers,
            point["data_type"],
            point.get("word_order") or "ABCD",
            point.get("bit"),
            point.get("scale") if point.get("scale") is not None else 1,
            point.get("offset") or 0,
        )
    except DecodeError as exc:
        return {
            "value": "",
            "raw": ",".join(str(item) for item in registers),
            "quality": "decode error",
            "error": str(exc),
            "read_at": read_at,
        }
    return {
        "value": format_engineering(value, point["data_type"]),
        "raw": ",".join(str(item) for item in registers),
        "quality": "good",
        "error": "",
        "read_at": read_at,
    }


def _failure_reading(exc: ReadFailure, read_at: str | None = None) -> dict:
    if exc.kind == "exception" and exc.code == 2:
        quality = "no response"
    elif exc.kind == "exception" and exc.code == 1:
        quality = "unsupported"
    elif exc.kind == "gateway":
        quality = "gateway"
    elif exc.kind in ("timeout", "connection", "protocol", "exception"):
        quality = exc.kind
    else:
        quality = "exception"
    return {
        "value": "",
        "raw": "",
        "quality": quality,
        "error": exc.message,
        "read_at": read_at or now_iso(),
    }


def _labeled_row(point: dict, raw_regs: list[int], missing: bool, labeled: bool = True) -> dict:
    row = {
        "name": point.get("name") or "",
        "function": point["function"],
        "address": point["address"],
        "reference": modbus_reference(point["function"], point["address"]),
        "data_type": point["data_type"],
        "word_order": point.get("word_order") or "ABCD",
        "scale": point.get("scale") if point.get("scale") is not None else 1,
        "offset": point.get("offset") or 0,
        "units": point.get("units") or "",
        "bit": point.get("bit"),
        "description": point.get("description") or "",
        "labeled": labeled,
        "raw": raw_regs,
        "value": "",
        "quality": "no response" if missing else "good",
        "error": "",
    }
    if missing:
        return row
    try:
        value = decode_point(
            raw_regs,
            row["data_type"],
            row["word_order"],
            row["bit"],
            row["scale"],
            row["offset"],
        )
        row["value"] = format_engineering(value, row["data_type"])
    except DecodeError as exc:
        row["quality"] = "decode error"
        row["error"] = str(exc)
    return row


def _clean_range(item: dict) -> dict:
    function = str(item.get("function") or "")
    if function not in _ORDER:
        raise ValueError(f"Unknown function '{function}'")
    try:
        start = int(item.get("start"))
        count = int(item.get("count"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Range start and count must be integers") from exc
    if count < 1 or start < 0 or start + count > 65536:
        raise ValueError("Range must sit inside addresses 0..65535")
    return {"function": function, "start": start, "count": count}


def _client_for(device: dict, timeout: float) -> ReadOnlyClient:
    transport = device.get("transport") or "tcp"
    framing = device.get("framing") or ""
    if transport == "tcp":
        return ReadOnlyClient(
            transport="tcp",
            host=device["host"],
            port=int(device["port"]),
            timeout=timeout,
            framing="socket",
        )
    if transport == "rtu_tcp":
        return ReadOnlyClient(
            transport="rtu_tcp",
            host=device["host"],
            port=int(device["port"]),
            timeout=timeout,
            framing="rtu",
        )
    return ReadOnlyClient(
        transport=transport if transport != "rtu" else "rs232",
        serial_port=device["serial_port"],
        baudrate=int(device["baud"] or 9600),
        parity=device["parity"] or "N",
        stopbits=float(device["stopbits"] or 1),
        bytesize=int(device["bytesize"] or 8),
        timeout=timeout,
        framing=framing or "rtu",
        rts_mode=device.get("rts_mode") or "off",
        echo_suppress=bool(device.get("echo_suppress")),
    )


def points_for_template(rows: list[dict]) -> list[dict]:
    """Turn map rows into template points, naming anything the user left blank."""
    points = []
    for row in rows:
        name = str(row.get("name") or "").strip()
        if not name:
            if not row.get("labeled", True) or row.get("quality") == "no response":
                # Unlabeled scan hits still deserve a name if the user is saving them.
                pass
            label = {"coil": "Coil", "discrete": "Discrete", "input": "Input", "holding": "Holding"}[
                row["function"]
            ]
            name = f"{label} {row['address']}"
            if row.get("bit") is not None:
                name = f"{label} {row['address']}.{row['bit']}"
        item = dict(row)
        item["name"] = name
        points.append(clean_point(item))
    if not points:
        raise ValueError("Nothing to save — scan the device or add points first")
    return points


def connection_text(device: dict) -> str:
    transport = device.get("transport") or ""
    if transport in ("rtu", "rs232", "rs485_2", "rs485_4") or (
        not device.get("host") and device.get("serial_port")
    ):
        return f"{device.get('serial_port')} unit {device.get('unit_id')}"
    label = " RTU/TCP" if transport == "rtu_tcp" else ""
    return f"{device.get('host')}:{device.get('port')}{label} unit {device.get('unit_id')}"
