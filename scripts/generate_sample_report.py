"""Regenerate docs/sample-report.pdf and examples/ahu-100.csv from the simulator."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modbus_map.builtin_templates import builtin_templates
from modbus_map.discover import discover_tcp
from modbus_map.engine import DEFAULT_RANGES, auto_match_device, device_map, read_profile, scan_device
from modbus_map.library import template_to_csv
from modbus_map.reports import build_pdf
from modbus_map.simulator import Simulator
from modbus_map.store import Store

WANTED = {
    1: [
        "Supply Air Temp",
        "Return Air Temp",
        "Discharge Air Setpoint",
        "Cooling Valve",
        "Supply Fan Speed",
        "Fan Command",
        "Occupied",
        "Supply Airflow",
        "Duct Static Pressure",
        "Outside Air Temp",
        "Supply Fan Enable",
        "Fan Proven",
    ],
    2: [
        "CHW Supply Temp",
        "CHW Return Temp",
        "CHW Setpoint",
        "Power",
        "Cooling Capacity",
        "Run Hours",
        "Running Status",
        "Flow Proven",
    ],
    3: [
        "Active Power",
        "Energy",
        "Voltage A",
        "Voltage B",
        "Voltage C",
        "Current A",
        "Power Factor",
        "Frequency",
        "Meter Online",
    ],
    7: ["Zone Temperature", "Damper Position", "Airflow", "Reheat Valve", "Occupied"],
    8: ["Zone Temperature", "Damper Position", "Airflow", "Reheat Valve"],
}


def main() -> None:
    examples = ROOT / "examples"
    docs = ROOT / "docs"
    docs.mkdir(exist_ok=True)
    ahu = next(item for item in builtin_templates() if item.product_code == "AHU-100")
    (examples / "ahu-100.csv").write_text(template_to_csv(ahu.to_dict()), encoding="utf-8")

    simulator = Simulator(port=15020)
    simulator.start()
    try:
        found = discover_tcp(
            hosts="127.0.0.1",
            port=simulator.port,
            unit_start=1,
            unit_end=10,
            timeout=1,
            delay=0,
            stop_after_timeouts=0,
        )
        store = Store(docs / ".sample.db")
        store.seed_builtins()
        for device in found:
            store.upsert_device(device)
        selected = []
        for device in store.list_devices():
            names = WANTED.get(device["unit_id"])
            if not names:
                continue
            scan_device(store, device["id"], ranges=DEFAULT_RANGES, chunk=32, timeout=1, delay=0)
            assert auto_match_device(store, device["id"])["status"] == "matched"
            rows = {row["name"]: row for row in device_map(store, device["id"])["rows"]}
            for name in names:
                selected.append({**rows[name], "device_id": device["id"]})
        profile_id = store.create_profile("December mechanical points", selected)
        profile = read_profile(store, profile_id, timeout=1, delay=0)
        pdf = build_pdf(
            site_name="Harbor Tower",
            prepared_by="Facilities Engineering",
            title="December mechanical points",
            notes="East mechanical room. Values are one read from the built-in simulator, for the sample report.",
            points=profile["points"],
        )
        out = docs / "sample-report.pdf"
        out.write_bytes(pdf)
        print(f"Wrote {out} ({len(pdf)} bytes, {len(profile['points'])} points)")
    finally:
        simulator.stop()
        db = docs / ".sample.db"
        if db.exists():
            db.unlink()


if __name__ == "__main__":
    main()
