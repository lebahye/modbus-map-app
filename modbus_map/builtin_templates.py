"""Register maps for the built-in simulator, and a starting library for the app.

These names are the part a real device will not tell you. They mirror a vendor
manual: protocol address, type, scale, and units.
"""

from __future__ import annotations

from dataclasses import dataclass

from modbus_map.points import PointDef


@dataclass
class TemplateDraft:
    name: str
    vendor: str
    product_code: str
    model: str
    revision: str
    source: str
    points: list[PointDef]

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "vendor": self.vendor,
            "product_code": self.product_code,
            "model": self.model,
            "revision": self.revision,
            "source": self.source,
            "points": [point.to_dict() for point in self.points],
        }


def _p(
    name: str,
    function: str,
    address: int,
    data_type: str,
    units: str = "",
    scale: float = 1.0,
    bit: int | None = None,
    description: str = "",
    offset: float = 0.0,
    word_order: str = "ABCD",
) -> PointDef:
    return PointDef(
        name=name,
        function=function,
        address=address,
        data_type=data_type,
        word_order=word_order,
        scale=scale,
        offset=offset,
        units=units,
        bit=bit,
        description=description,
    )


def builtin_templates() -> list[TemplateDraft]:
    return [
        TemplateDraft(
            name="AHU-100 Air Handler",
            vendor="Northline Controls",
            product_code="AHU-100",
            model="AHU-100",
            revision="2.4.1",
            source="builtin",
            points=[
                _p("Supply Air Temp", "holding", 0, "int16", "°F", 0.1, description="Discharge air temperature"),
                _p("Return Air Temp", "holding", 1, "int16", "°F", 0.1),
                _p("Discharge Air Setpoint", "holding", 2, "int16", "°F", 0.1),
                _p("Cooling Valve", "holding", 3, "uint16", "%", 0.1),
                _p("Heating Valve", "holding", 4, "uint16", "%", 0.1),
                _p("Supply Fan Speed", "holding", 5, "uint16", "%"),
                _p("Fan Command", "holding", 6, "bit", bit=0, description="1 = fan commanded on"),
                _p("Occupied", "holding", 6, "bit", bit=1),
                _p("Cooling Mode", "holding", 6, "bit", bit=2),
                _p("Heating Mode", "holding", 6, "bit", bit=3),
                _p("Freezestat", "holding", 6, "bit", bit=4, description="1 = freezestat tripped"),
                _p("Smoke Alarm", "holding", 6, "bit", bit=5),
                _p("Occupancy Mode", "holding", 7, "uint16", description="0 unoccupied, 1 occupied"),
                _p("Minimum OA Damper", "holding", 8, "uint16", "%"),
                _p("Economizer Output", "holding", 9, "uint16", "%"),
                _p("Supply Airflow", "holding", 10, "float32", "CFM"),
                _p("Duct Static Pressure", "holding", 12, "float32", "inWC"),
                _p("CO2 Setpoint", "holding", 14, "uint16", "ppm"),
                _p("Outside Air Temp", "input", 0, "int16", "°F", 0.1),
                _p("Mixed Air Temp", "input", 1, "int16", "°F", 0.1),
                _p("Filter Differential", "input", 2, "uint16", "inWC", 0.01),
                _p("Fan Current", "input", 3, "uint16", "A", 0.1),
                _p("Return CO2", "input", 4, "uint16", "ppm"),
                _p("Supply Fan Enable", "coil", 0, "bool"),
                _p("Economizer Enable", "coil", 1, "bool"),
                _p("Heating Enable", "coil", 2, "bool"),
                _p("Cooling Enable", "coil", 3, "bool"),
                _p("Fan Proven", "discrete", 0, "bool"),
                _p("Freezestat Trip", "discrete", 1, "bool"),
                _p("Smoke Detector", "discrete", 2, "bool"),
                _p("Filter Dirty", "discrete", 3, "bool"),
                _p("High Static Cutout", "discrete", 4, "bool"),
            ],
        ),
        TemplateDraft(
            name="CH-400 Chiller",
            vendor="Northline Controls",
            product_code="CH-400",
            model="CH-400",
            revision="1.8.0",
            source="builtin",
            points=[
                _p("CHW Supply Temp", "holding", 0, "int16", "°F", 0.1),
                _p("CHW Return Temp", "holding", 1, "int16", "°F", 0.1),
                _p("CHW Setpoint", "holding", 2, "int16", "°F", 0.1),
                _p("Demand Limit", "holding", 3, "uint16", "%"),
                _p("Running", "holding", 4, "bit", bit=0),
                _p("Fault", "holding", 4, "bit", bit=1),
                _p("Alarm", "holding", 4, "bit", bit=2),
                _p("Remote", "holding", 4, "bit", bit=3),
                _p("Power", "holding", 10, "float32", "kW"),
                _p("Cooling Capacity", "holding", 12, "float32", "tons"),
                _p("CW Supply Temp", "input", 0, "int16", "°F", 0.1),
                _p("CW Return Temp", "input", 1, "int16", "°F", 0.1),
                _p("Run Hours", "input", 2, "uint32", "h"),
                _p("Chiller Enable", "coil", 0, "bool"),
                _p("Running Status", "discrete", 0, "bool"),
                _p("Fault Status", "discrete", 1, "bool"),
                _p("Flow Proven", "discrete", 2, "bool"),
                _p("Compressor A", "discrete", 3, "bool"),
                _p("Compressor B", "discrete", 4, "bool"),
            ],
        ),
        TemplateDraft(
            name="PM-800 Power Meter",
            vendor="Helio Metering",
            product_code="PM-800",
            model="PM-800",
            revision="3.2.0",
            source="builtin",
            points=[
                _p("Active Power", "holding", 0, "float32", "kW"),
                _p("Reactive Power", "holding", 2, "float32", "kVAR"),
                _p("Energy", "holding", 4, "uint32", "kWh", 0.1),
                _p("Voltage A", "holding", 6, "uint16", "V", 0.1),
                _p("Voltage B", "holding", 7, "uint16", "V", 0.1),
                _p("Voltage C", "holding", 8, "uint16", "V", 0.1),
                _p("Current A", "holding", 9, "uint16", "A", 0.1),
                _p("Current B", "holding", 10, "uint16", "A", 0.1),
                _p("Current C", "holding", 11, "uint16", "A", 0.1),
                _p("Power Factor", "holding", 12, "uint16", scale=0.001),
                _p("Frequency", "holding", 13, "uint16", "Hz", 0.01),
                _p("Meter Online", "discrete", 0, "bool"),
                _p("Phase Loss", "discrete", 1, "bool"),
            ],
        ),
        TemplateDraft(
            name="VAV-20 Zone Controller",
            vendor="Northline Controls",
            product_code="VAV-20",
            model="VAV-20",
            revision="1.3.4",
            source="builtin",
            points=[
                _p("Zone Temperature", "holding", 0, "int16", "°F", 0.1),
                _p("Effective Setpoint", "holding", 1, "int16", "°F", 0.1),
                _p("Occupied Cooling Setpoint", "holding", 2, "int16", "°F", 0.1),
                _p("Occupied Heating Setpoint", "holding", 3, "int16", "°F", 0.1),
                _p("Damper Position", "holding", 4, "uint16", "%"),
                _p("Airflow", "holding", 5, "uint16", "CFM"),
                _p("Airflow Setpoint", "holding", 6, "uint16", "CFM"),
                _p("Reheat Valve", "holding", 7, "uint16", "%"),
                _p("Occupied", "holding", 8, "bit", bit=0),
                _p("Cooling", "holding", 8, "bit", bit=1),
                _p("Heating", "holding", 8, "bit", bit=2),
                _p("Airflow Alarm", "holding", 8, "bit", bit=3),
                _p("Occupancy Override", "coil", 0, "bool"),
                _p("Damper Open", "discrete", 0, "bool"),
                _p("Reheat Active", "discrete", 1, "bool"),
            ],
        ),
    ]
