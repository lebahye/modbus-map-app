"""PDF and CSV exports of a saved point selection."""

from __future__ import annotations

import csv
import io
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    Image,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from modbus_map.decode import FUNCTION_CODES, modbus_reference

INK = colors.HexColor("#1C1914")
GREEN = colors.HexColor("#0E5C45")
RULE = colors.HexColor("#CABA9E")
ALT = colors.HexColor("#F3EEE4")
MUTED = colors.HexColor("#5F594E")
BAD = colors.HexColor("#8D2C2C")

CSV_COLUMNS = (
    "site",
    "prepared_by",
    "device",
    "connection",
    "unit_id",
    "vendor",
    "product_code",
    "model",
    "revision",
    "name",
    "function",
    "function_code",
    "address",
    "reference",
    "data_type",
    "word_order",
    "scale",
    "offset",
    "bit",
    "units",
    "value",
    "raw",
    "quality",
    "error",
    "timestamp",
    "description",
)


def build_csv(*, site_name: str, prepared_by: str, points: list[dict]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(CSV_COLUMNS), lineterminator="\n")
    writer.writeheader()
    for point in _ordered(points):
        writer.writerow(
            {
                "site": site_name,
                "prepared_by": prepared_by,
                "device": point.get("device_label") or "",
                "connection": _connection(point),
                "unit_id": point.get("unit_id"),
                "vendor": point.get("vendor") or "",
                "product_code": point.get("product_code") or "",
                "model": point.get("model") or "",
                "revision": point.get("revision") or "",
                "name": point.get("name") or "",
                "function": point.get("function") or "",
                "function_code": f"{FUNCTION_CODES[point['function']]:02d}",
                "address": point.get("address"),
                "reference": modbus_reference(point["function"], point["address"]),
                "data_type": _type_label(point),
                "word_order": point.get("word_order") or "",
                "scale": point.get("scale"),
                "offset": point.get("offset"),
                "bit": "" if point.get("bit") is None else point.get("bit"),
                "units": point.get("units") or "",
                "value": point.get("last_value") or "",
                "raw": point.get("last_raw") or "",
                "quality": point.get("last_quality") or "not read",
                "error": point.get("last_error") or "",
                "timestamp": point.get("last_read_at") or "",
                "description": point.get("description") or "",
            }
        )
    return buffer.getvalue()


def build_pdf(
    *,
    site_name: str,
    prepared_by: str,
    title: str,
    notes: str = "",
    points: list[dict],
    logo_path: str | None = None,
    generated_at: datetime | None = None,
) -> bytes:
    generated = generated_at or datetime.now().astimezone()
    ordered = _ordered(points)
    groups: OrderedDict[int, list[dict]] = OrderedDict()
    for point in ordered:
        groups.setdefault(point["device_id"], []).append(point)

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=0.65 * inch,
        rightMargin=0.65 * inch,
        topMargin=0.72 * inch,
        bottomMargin=0.68 * inch,
        title=title or "Modbus point survey",
        author=prepared_by or "Modbus MAP",
    )
    styles = _styles()
    story = []
    story.extend(_title_page(styles, site_name, prepared_by, title, notes, ordered, groups, logo_path, generated))
    story.append(Spacer(1, 8))
    story.append(Paragraph("Devices", styles["section"]))
    story.append(Spacer(1, 6))
    story.append(_summary_table(styles, groups))
    story.append(Spacer(1, 16))
    for device_points in groups.values():
        story.append(Paragraph(_device_heading(device_points[0]), styles["section"]))
        identity = _device_subhead(device_points[0])
        story.append(Paragraph(identity, styles["sub"]))
        story.append(Spacer(1, 6))
        story.append(_point_table(styles, device_points))
        story.append(Spacer(1, 14))
    doc.build(story, canvasmaker=_numbered_canvas(site_name or "Modbus MAP"))
    return buffer.getvalue()


def _title_page(styles, site_name, prepared_by, title, notes, points, groups, logo_path, generated):
    story = []
    logo = _logo(logo_path)
    wordmark = [
        Paragraph("MODBUS MAP", styles["mark"]),
        Paragraph("Read-only point survey", styles["kicker"]),
    ]
    if logo is not None:
        header = Table([[wordmark, logo]], colWidths=[5.4 * inch, 1.8 * inch])
        header.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ]
            )
        )
        story.append(header)
    else:
        story.extend(wordmark)
    story.append(Spacer(1, 16))
    story.append(Paragraph(escape(title or "Point survey"), styles["title"]))
    story.append(Spacer(1, 8))
    facts = [
        ["Site", site_name or "—"],
        ["Prepared by", prepared_by or "—"],
        ["Generated", generated.strftime("%Y-%m-%d %H:%M %Z").strip()],
        ["Devices", str(len(groups))],
        ["Points", str(len(points))],
    ]
    fact_table = Table(facts, colWidths=[1.3 * inch, 5.5 * inch])
    fact_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (0, -1), "Times-Bold"),
                ("FONTNAME", (1, 0), (1, -1), "Times-Roman"),
                ("FONTSIZE", (0, 0), (-1, -1), 11),
                ("TEXTCOLOR", (0, 0), (0, -1), GREEN),
                ("TEXTCOLOR", (1, 0), (1, -1), INK),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("LINEBELOW", (0, 0), (-1, -2), 0.25, RULE),
            ]
        )
    )
    story.append(fact_table)
    story.append(Spacer(1, 14))
    story.append(
        Paragraph(
            "Modbus devices do not publish a register map. Names, units, scaling, and "
            "data types in this report come from the template assigned to each device "
            "(a vendor table, or labels entered on site). Addresses with no template "
            "are raw. Values are a single read at the timestamp shown — not a trend, "
            "and not a commanded setpoint.",
            styles["body"],
        )
    )
    story.append(Spacer(1, 8))
    story.append(
        Paragraph(
            "This survey is read-only. Modbus MAP sends only function codes 1, 2, 3, 4, "
            "and 43/14. It does not send write function codes. "
            "Requests were paced so the scan would not flood live equipment.",
            styles["body"],
        )
    )
    if notes.strip():
        story.append(Spacer(1, 8))
        story.append(Paragraph(escape(notes.strip()).replace("\n", "<br/>"), styles["body"]))
    story.append(Spacer(1, 18))
    return story


def _summary_table(styles, groups):
    header = ["Device", "Connection", "Unit", "Identity", "Points"]
    data = [[Paragraph(escape(cell), styles["th"]) for cell in header]]
    for device_points in groups.values():
        device = device_points[0]
        identity = " ".join(
            part for part in (device.get("vendor") or "", device.get("product_code") or device.get("model") or "") if part
        ) or "No device identification"
        revision = device.get("revision") or ""
        if revision:
            identity = f"{identity}  rev {revision}"
        row = [
            device.get("device_label") or "",
            _connection(device),
            str(device.get("unit_id")),
            identity,
            str(len(device_points)),
        ]
        data.append([Paragraph(escape(cell), styles["td"]) for cell in row])
    table = Table(data, colWidths=[1.35 * inch, 1.7 * inch, 0.55 * inch, 2.55 * inch, 0.65 * inch], repeatRows=1)
    table.setStyle(_grid_style(len(data)))
    return table


def _point_table(styles, points):
    header = ["Name", "Address", "FC", "Type", "Value", "Units", "Time", "Quality"]
    data = [[Paragraph(escape(cell), styles["th"]) for cell in header]]
    for point in points:
        quality = point.get("last_quality") or "not read"
        when = _clock(point.get("last_read_at") or "")
        value = point.get("last_value") or "—"
        quality_text = quality if not point.get("last_error") else f"{quality}"
        cells = [
            Paragraph(escape(point.get("name") or ""), styles["td"]),
            Paragraph(
                f"{escape(modbus_reference(point['function'], point['address']))}<br/>{escape(str(point['address']))}",
                styles["td"],
            ),
            Paragraph(escape(f"{FUNCTION_CODES[point['function']]:02d}"), styles["td"]),
            Paragraph(escape(_type_label(point)), styles["td"]),
            Paragraph(escape(value), styles["td"]),
            Paragraph(escape(point.get("units") or ""), styles["td"]),
            Paragraph(escape(when), styles["td"]),
            Paragraph(escape(quality_text), styles["good"] if quality == "good" else styles["bad"]),
        ]
        data.append(cells)
    widths = [1.35 * inch, 0.72 * inch, 0.38 * inch, 0.85 * inch, 0.72 * inch, 0.55 * inch, 0.72 * inch, 0.91 * inch]
    table = Table(data, colWidths=widths, repeatRows=1)
    table.setStyle(_grid_style(len(data)))
    return table


def _grid_style(rows: int) -> TableStyle:
    commands = [
        ("BACKGROUND", (0, 0), (-1, 0), GREEN),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Times-Bold"),
        ("BACKGROUND", (0, 1), (-1, -1), colors.white),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("GRID", (0, 0), (-1, -1), 0.3, RULE),
        ("LINEBELOW", (0, 0), (-1, 0), 1, GREEN),
    ]
    for index in range(1, rows):
        if index % 2 == 0:
            commands.append(("BACKGROUND", (0, index), (-1, index), ALT))
    return TableStyle(commands)


def _styles():
    return {
        "mark": ParagraphStyle(
            "mark", fontName="Times-Bold", fontSize=12, leading=14, textColor=GREEN, tracking=1.2
        ),
        "kicker": ParagraphStyle(
            "kicker", fontName="Times-Roman", fontSize=9, leading=12, textColor=MUTED
        ),
        "title": ParagraphStyle(
            "title", fontName="Times-Bold", fontSize=22, leading=26, textColor=INK
        ),
        "section": ParagraphStyle(
            "section", fontName="Times-Bold", fontSize=13, leading=16, textColor=INK, spaceBefore=4
        ),
        "sub": ParagraphStyle(
            "sub", fontName="Times-Roman", fontSize=9, leading=12, textColor=MUTED
        ),
        "body": ParagraphStyle(
            "body", fontName="Times-Roman", fontSize=10, leading=14, textColor=INK, alignment=TA_LEFT
        ),
        "th": ParagraphStyle(
            "th", fontName="Times-Bold", fontSize=8, leading=10, textColor=colors.white
        ),
        "td": ParagraphStyle(
            "td", fontName="Times-Roman", fontSize=8, leading=10, textColor=INK
        ),
        "good": ParagraphStyle(
            "good", fontName="Times-Bold", fontSize=8, leading=10, textColor=GREEN
        ),
        "bad": ParagraphStyle(
            "bad", fontName="Times-Bold", fontSize=8, leading=10, textColor=BAD
        ),
        "footer": ParagraphStyle(
            "footer", fontName="Times-Roman", fontSize=8, leading=10, textColor=MUTED, alignment=TA_RIGHT
        ),
    }


def _logo(path: str | None):
    if not path or not Path(path).is_file():
        return None
    try:
        image = Image(str(path))
    except Exception:
        return None
    max_w, max_h = 1.7 * inch, 0.72 * inch
    scale = min(max_w / float(image.imageWidth), max_h / float(image.imageHeight))
    image.drawWidth = float(image.imageWidth) * scale
    image.drawHeight = float(image.imageHeight) * scale
    return image


def _ordered(points: list[dict]) -> list[dict]:
    order = {"coil": 0, "discrete": 1, "input": 2, "holding": 3}
    return sorted(
        points,
        key=lambda point: (
            point.get("host") or "",
            point.get("serial_port") or "",
            point.get("unit_id") or 0,
            order.get(point.get("function"), 9),
            point.get("address") or 0,
            -1 if point.get("bit") is None else point.get("bit"),
        ),
    )


def _connection(point: dict) -> str:
    if point.get("transport") in ("rtu", "rs232", "rs485_2", "rs485_4") or (
        not point.get("host") and point.get("serial_port")
    ):
        return str(point.get("serial_port") or "")
    return f"{point.get('host')}:{point.get('port')}"


def _device_heading(point: dict) -> str:
    return escape(point.get("device_label") or f"Unit {point.get('unit_id')}")


def _device_subhead(point: dict) -> str:
    identity = " ".join(
        part
        for part in (
            point.get("vendor") or "",
            point.get("product_name") or "",
            point.get("model") or point.get("product_code") or "",
        )
        if part
    )
    revision = f"rev {point['revision']}" if point.get("revision") else ""
    where = _connection(point)
    bits = [where, f"unit {point.get('unit_id')}", identity, revision]
    return escape("  ·  ".join(bit for bit in bits if bit))


def _type_label(point: dict) -> str:
    kind = point.get("data_type") or ""
    if kind == "bit" and point.get("bit") is not None:
        kind = f"bit {point['bit']}"
    order = point.get("word_order") or "ABCD"
    if kind in ("int32", "uint32", "float32") and order != "ABCD":
        kind = f"{kind} {order}"
    return kind


def _clock(stamp: str) -> str:
    if not stamp:
        return ""
    text = stamp.replace("T", " ")
    # 2026-12-05 14:22:03-05:00 → keep the clock, date is on the title page
    if len(text) >= 19:
        return text[11:19]
    return text


def _numbered_canvas(site_name: str):
    from reportlab.pdfgen import canvas

    class NumberedCanvas(canvas.Canvas):
        def __init__(self, *args, **kwargs):
            canvas.Canvas.__init__(self, *args, **kwargs)
            self._saved_page_states = []

        def showPage(self):
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            page_count = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self._draw_footer(page_count)
                canvas.Canvas.showPage(self)
            canvas.Canvas.save(self)

        def _draw_footer(self, page_count: int):
            page = self._pageNumber
            width, _height = letter
            self.saveState()
            self.setStrokeColor(RULE)
            self.setLineWidth(0.4)
            self.line(0.65 * inch, 0.48 * inch, width - 0.65 * inch, 0.48 * inch)
            self.setFillColor(MUTED)
            self.setFont("Times-Roman", 8)
            self.drawString(
                0.65 * inch,
                0.32 * inch,
                "Modbus MAP  ·  read-only survey  ·  names come from the assigned template",
            )
            self.drawRightString(width - 0.65 * inch, 0.32 * inch, f"Page {page} of {page_count}")
            if page > 1:
                self.setFillColor(GREEN)
                self.setFont("Times-Bold", 8)
                self.drawString(0.65 * inch, letter[1] - 0.48 * inch, "MODBUS MAP")
                self.setFillColor(MUTED)
                self.setFont("Times-Roman", 8)
                self.drawRightString(width - 0.65 * inch, letter[1] - 0.48 * inch, site_name[:80])
                self.setStrokeColor(RULE)
                self.line(0.65 * inch, letter[1] - 0.56 * inch, width - 0.65 * inch, letter[1] - 0.56 * inch)
            self.restoreState()

    return NumberedCanvas
