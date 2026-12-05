from modbus_map.builtin_templates import builtin_templates
from modbus_map.library import match_templates, parse_template_csv, parse_template_xlsx, template_to_csv, template_to_xlsx
from modbus_map.simulator import default_units


def _template(**kwargs):
    base = {
        "id": 1,
        "name": "Generic",
        "vendor": "Northline Controls",
        "product_code": "AHU-100",
        "model": "",
        "points": [],
    }
    base.update(kwargs)
    return base


def test_auto_match_by_device_id_and_model_tiebreak():
    device = {"vendor": "Northline Controls", "product_code": "AHU-100", "model": "AHU-100"}
    generic = _template(id=1, name="Generic AHU", model="")
    exact = _template(id=2, name="AHU-100 Air Handler", model="AHU-100")
    other_vendor = _template(id=3, name="Other", vendor="Someone Else", model="AHU-100")
    result = match_templates(device, [generic, other_vendor, exact])
    assert result["status"] == "matched"
    assert result["template"]["id"] == 2


def test_ambiguous_and_no_match():
    device = {"vendor": "Northline Controls", "product_code": "AHU-100", "model": "AHU-100"}
    twins = [
        _template(id=1, name="A", model="AHU-100"),
        _template(id=2, name="B", model="AHU-100"),
    ]
    assert match_templates(device, twins)["status"] == "ambiguous"
    assert match_templates({"vendor": "", "product_code": "", "model": ""}, twins)["status"] == "none"
    assert match_templates({"vendor": "Northline Controls", "product_code": "NOPE", "model": ""}, twins)["status"] == "none"
    # Case and surrounding space do not matter.
    spaced = {"vendor": " northline controls ", "product_code": "ahu-100", "model": "ahu-100"}
    assert match_templates(spaced, [_template(id=9, model="AHU-100")])["status"] == "matched"


def test_csv_and_excel_round_trip():
    draft = builtin_templates()[0].to_dict()
    parsed = parse_template_csv(template_to_csv(draft))
    assert parsed["vendor"] == "Northline Controls"
    assert parsed["product_code"] == "AHU-100"
    assert len(parsed["points"]) == len(draft["points"])
    fan = next(point for point in parsed["points"] if point["name"] == "Fan Command")
    assert fan["data_type"] == "bit" and fan["bit"] == 0 and fan["function"] == "holding"
    airflow = next(point for point in parsed["points"] if point["name"] == "Supply Airflow")
    assert airflow["data_type"] == "float32" and airflow["address"] == 10

    from_excel = parse_template_xlsx(template_to_xlsx(draft))
    assert [point["name"] for point in from_excel["points"]] == [point["name"] for point in draft["points"]]
    assert from_excel["model"] == "AHU-100"


def test_csv_accepts_manual_aliases_and_reports_the_row():
    text = """# vendor: Roof Gear
# product_code: IO-16
# name: Roof IO
name,function,address,data_type,scale,units,description
Pump Run,fc01,0,boolean,1,,Command
High Level,1x,5,bool,,,Alarm
"""
    parsed = parse_template_csv(text)
    assert parsed["name"] == "Roof IO"
    assert parsed["points"][0]["function"] == "coil"
    assert parsed["points"][1]["function"] == "discrete"
    bad = "name,function,address,data_type\nNope,holding,0,bool\n"
    try:
        parse_template_csv(bad)
    except ValueError as exc:
        assert "Row 2" in str(exc)
    else:
        raise AssertionError("expected a row error")


def test_builtin_templates_fit_the_simulator():
    units = {unit.identity[1]: unit for unit in default_units() if unit.identity}
    for draft in builtin_templates():
        unit = units[draft.product_code]
        assert unit.identity[0] == draft.vendor
        for point in draft.points:
            assert point.address in unit.addresses(point.function)
            if point.data_type in ("int32", "uint32", "float32"):
                assert point.address + 1 in unit.addresses(point.function)
