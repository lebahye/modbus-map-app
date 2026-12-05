from io import BytesIO

from pypdf import PdfReader

from modbus_map.reports import build_csv, build_pdf


def _point(index, device_id=1, quality="good"):
    return {
        "device_id": device_id,
        "device_label": "AHU-1 East" if device_id == 1 else "Chiller-1",
        "host": "127.0.0.1",
        "port": 1502,
        "serial_port": "",
        "transport": "tcp",
        "unit_id": device_id,
        "vendor": "Northline Controls",
        "product_code": "AHU-100" if device_id == 1 else "CH-400",
        "product_name": "Air Handling Unit Controller",
        "model": "AHU-100" if device_id == 1 else "CH-400",
        "revision": "2.4.1",
        "name": f"Point {index}",
        "function": "holding",
        "address": index,
        "data_type": "int16",
        "word_order": "ABCD",
        "scale": 0.1,
        "offset": 0,
        "units": "°F",
        "bit": None,
        "description": "Survey point",
        "last_value": "55.2" if quality == "good" else "",
        "last_raw": "552",
        "last_quality": quality,
        "last_error": "" if quality == "good" else "timed out",
        "last_read_at": "2026-12-05T14:22:03-05:00",
    }


def _png(width=48, height=24, rgb=(14, 92, 69)):
    import struct
    import zlib

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def test_pdf_contains_the_survey_and_page_numbers(tmp_path):
    logo = tmp_path / "logo.png"
    logo.write_bytes(_png())
    points = [_point(0, quality="good"), _point(1, device_id=2, quality="timeout")]
    points[0]["name"] = "Supply Air Temp"
    pdf = build_pdf(
        site_name="Harbor Tower",
        prepared_by="Facilities Engineering",
        title="December mechanical points",
        notes="East wing only.",
        points=points,
        logo_path=str(logo),
    )
    reader = PdfReader(BytesIO(pdf))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Harbor Tower" in text
    assert "Facilities Engineering" in text
    assert "Supply Air Temp" in text
    assert "55.2" in text
    assert "timeout" in text
    assert "Page 1 of" in text
    assert "do not publish a register map" in text
    assert "Read-only" in text or "read-only" in text


def test_pdf_paginates(tmp_path):
    points = [_point(index % 40, device_id=1 if index < 30 else 2) for index in range(48)]
    for index, point in enumerate(points):
        point["address"] = index
        point["name"] = f"Point {index}"
    pdf = build_pdf(
        site_name="Harbor Tower",
        prepared_by="Facilities Engineering",
        title="Long survey",
        points=points,
    )
    reader = PdfReader(BytesIO(pdf))
    assert len(reader.pages) >= 2
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Page 1 of" in text
    assert "Page 2 of" in text


def test_csv_has_the_same_points():
    points = [_point(0)]
    points[0]["name"] = "Supply Air Temp"
    text = build_csv(site_name="Harbor Tower", prepared_by="Facilities Engineering", points=points)
    assert text.splitlines()[0].startswith("site,prepared_by,device")
    assert "Harbor Tower" in text
    assert "Supply Air Temp" in text
    assert "40001" in text
    assert "55.2" in text
