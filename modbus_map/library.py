"""Import, export, and match register-map templates.

A template is a vendor manual turned into rows. Matching uses the strings from
FC 43/14 (vendor, product code, model), never the scanned register values.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from openpyxl import Workbook, load_workbook

from modbus_map.points import clean_point

META_KEYS = ("name", "vendor", "product_code", "model", "revision")
POINT_COLUMNS = (
    "name",
    "function",
    "address",
    "data_type",
    "word_order",
    "scale",
    "offset",
    "units",
    "bit",
    "description",
)


def _same(left: object, right: object) -> bool:
    return str(left or "").strip().casefold() == str(right or "").strip().casefold()


def match_templates(device: dict, templates: list[dict]) -> dict:
    """Return status matched, ambiguous, or none.

    Product code is required. Vendor must agree when both sides have one.
    A template whose model equals the device model wins over a generic one.
    """
    product = str(device.get("product_code") or "").strip()
    if not product:
        return {"status": "none", "template": None, "candidates": []}
    scored: list[tuple[int, dict]] = []
    for template in templates:
        if not str(template.get("product_code") or "").strip():
            continue
        if not _same(template.get("product_code"), product):
            continue
        if (
            str(template.get("vendor") or "").strip()
            and str(device.get("vendor") or "").strip()
            and not _same(template.get("vendor"), device.get("vendor"))
        ):
            continue
        score = 1
        if str(template.get("vendor") or "").strip() and _same(template.get("vendor"), device.get("vendor")):
            score += 2
        device_model = str(device.get("model") or "").strip()
        template_model = str(template.get("model") or "").strip()
        if device_model and template_model:
            score += 4 if _same(device_model, template_model) else -1
        scored.append((score, template))
    if not scored:
        return {"status": "none", "template": None, "candidates": []}
    best = max(score for score, _template in scored)
    top = [template for score, template in scored if score == best]
    if len(top) == 1:
        return {"status": "matched", "template": top[0], "candidates": top}
    return {"status": "ambiguous", "template": None, "candidates": top}


def template_to_csv(template: dict) -> str:
    buffer = io.StringIO()
    for key in META_KEYS:
        value = template.get(key) or ""
        if value:
            buffer.write(f"# {key}: {value}\n")
    writer = csv.DictWriter(buffer, fieldnames=list(POINT_COLUMNS), lineterminator="\n")
    writer.writeheader()
    for point in template.get("points") or []:
        writer.writerow({column: "" if point.get(column) is None else point.get(column) for column in POINT_COLUMNS})
    return buffer.getvalue()


def template_to_xlsx(template: dict) -> bytes:
    book = Workbook()
    meta = book.active
    meta.title = "Meta"
    meta.append(["key", "value"])
    for key in META_KEYS:
        meta.append([key, template.get(key) or ""])
    sheet = book.create_sheet("Points")
    sheet.append(list(POINT_COLUMNS))
    for point in template.get("points") or []:
        sheet.append(["" if point.get(column) is None else point.get(column) for column in POINT_COLUMNS])
    payload = io.BytesIO()
    book.save(payload)
    return payload.getvalue()


def parse_template_csv(text: str, overrides: dict | None = None) -> dict:
    meta: dict[str, str] = {}
    rows: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            body = stripped[1:].strip()
            if ":" in body:
                key, value = body.split(":", 1)
                key = key.strip().lower().replace(" ", "_")
                if key in META_KEYS:
                    meta[key] = value.strip()
            continue
        rows.append(line)
    if not rows:
        raise ValueError("The CSV has no point rows")
    reader = csv.DictReader(io.StringIO("\n".join(rows)))
    if not reader.fieldnames:
        raise ValueError("The CSV needs a header row")
    points = [_row_to_point(raw, index) for index, raw in enumerate(reader, start=2)]
    if not points:
        raise ValueError("The CSV has no point rows")
    return _assemble(meta, points, overrides)


def parse_template_xlsx(payload: bytes, overrides: dict | None = None) -> dict:
    try:
        book = load_workbook(io.BytesIO(payload), data_only=True)
    except Exception as exc:
        raise ValueError(f"Could not read that Excel file: {exc}") from exc
    meta: dict[str, str] = {}
    for name in book.sheetnames:
        if name.strip().lower() == "meta":
            sheet = book[name]
            for row in sheet.iter_rows(min_row=2, values_only=True):
                if not row or row[0] is None:
                    continue
                key = str(row[0]).strip().lower().replace(" ", "_")
                if key in META_KEYS:
                    meta[key] = "" if row[1] is None else str(row[1]).strip()
    points_sheet = None
    for name in book.sheetnames:
        if name.strip().lower() == "points":
            points_sheet = book[name]
            break
    if points_sheet is None:
        points_sheet = book[book.sheetnames[0]]
    rows = list(points_sheet.iter_rows(values_only=True))
    if not rows:
        raise ValueError("The workbook has no point rows")
    header = [str(cell).strip().lower() if cell is not None else "" for cell in rows[0]]
    points = []
    for offset, row in enumerate(rows[1:], start=2):
        if row is None or all(cell is None or str(cell).strip() == "" for cell in row):
            continue
        raw = {header[index]: row[index] for index in range(min(len(header), len(row))) if header[index]}
        points.append(_row_to_point(raw, offset))
    if not points:
        raise ValueError("The workbook has no point rows")
    return _assemble(meta, points, overrides)


def _row_to_point(raw: dict, line_number: int) -> dict:
    normalized = {(key or "").strip().lower(): value for key, value in raw.items() if key}
    try:
        return clean_point(normalized)
    except ValueError as exc:
        raise ValueError(f"Row {line_number}: {exc}") from exc


def _assemble(meta: dict, points: list[dict], overrides: dict | None) -> dict:
    merged = dict(meta)
    for key, value in (overrides or {}).items():
        if key in META_KEYS and value not in (None, ""):
            merged[key] = str(value).strip()
    if not merged.get("name"):
        merged["name"] = merged.get("product_code") or f"Imported {datetime.now(timezone.utc).strftime('%Y-%m-%d')}"
    return {
        "name": merged.get("name") or "Imported template",
        "vendor": merged.get("vendor") or "",
        "product_code": merged.get("product_code") or "",
        "model": merged.get("model") or "",
        "revision": merged.get("revision") or "",
        "source": "import",
        "points": points,
    }
