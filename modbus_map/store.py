"""SQLite persistence for devices, templates, scans, and report profiles."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from modbus_map.builtin_templates import builtin_templates
from modbus_map.discover import DiscoveredDevice
from modbus_map.points import clean_point

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY,
    transport TEXT NOT NULL,
    host TEXT NOT NULL DEFAULT '',
    port INTEGER NOT NULL DEFAULT 0,
    serial_port TEXT NOT NULL DEFAULT '',
    baud INTEGER NOT NULL DEFAULT 9600,
    parity TEXT NOT NULL DEFAULT 'N',
    stopbits INTEGER NOT NULL DEFAULT 1,
    bytesize INTEGER NOT NULL DEFAULT 8,
    framing TEXT NOT NULL DEFAULT '',
    rts_mode TEXT NOT NULL DEFAULT 'off',
    echo_suppress INTEGER NOT NULL DEFAULT 0,
    unit_id INTEGER NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    vendor TEXT NOT NULL DEFAULT '',
    product_code TEXT NOT NULL DEFAULT '',
    revision TEXT NOT NULL DEFAULT '',
    product_name TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    vendor_url TEXT NOT NULL DEFAULT '',
    user_application TEXT NOT NULL DEFAULT '',
    identity_supported INTEGER NOT NULL DEFAULT 0,
    probe_note TEXT NOT NULL DEFAULT '',
    template_id INTEGER,
    scan_status TEXT NOT NULL DEFAULT 'idle',
    last_seen TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(transport, host, port, serial_port, unit_id)
);
CREATE TABLE IF NOT EXISTS scan_hits (
    device_id INTEGER NOT NULL,
    function TEXT NOT NULL,
    address INTEGER NOT NULL,
    raw_value INTEGER NOT NULL,
    PRIMARY KEY (device_id, function, address)
);
CREATE TABLE IF NOT EXISTS scan_summaries (
    device_id INTEGER PRIMARY KEY,
    summary_json TEXT NOT NULL,
    scanned_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS templates (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    vendor TEXT NOT NULL DEFAULT '',
    product_code TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    revision TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS template_points (
    id INTEGER PRIMARY KEY,
    template_id INTEGER NOT NULL,
    sort_index INTEGER NOT NULL,
    name TEXT NOT NULL,
    function TEXT NOT NULL,
    address INTEGER NOT NULL,
    data_type TEXT NOT NULL,
    word_order TEXT NOT NULL,
    scale REAL NOT NULL,
    offset REAL NOT NULL,
    units TEXT NOT NULL DEFAULT '',
    bit INTEGER,
    description TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS port_memory (
    serial_port TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    framing TEXT NOT NULL,
    baud INTEGER NOT NULL,
    parity TEXT NOT NULL,
    stopbits REAL NOT NULL,
    bytesize INTEGER NOT NULL,
    unit_id INTEGER NOT NULL,
    rts_mode TEXT NOT NULL,
    echo_suppress INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS profile_points (
    id INTEGER PRIMARY KEY,
    profile_id INTEGER NOT NULL,
    device_id INTEGER NOT NULL,
    sort_index INTEGER NOT NULL,
    name TEXT NOT NULL,
    function TEXT NOT NULL,
    address INTEGER NOT NULL,
    data_type TEXT NOT NULL,
    word_order TEXT NOT NULL,
    scale REAL NOT NULL,
    offset REAL NOT NULL,
    units TEXT NOT NULL DEFAULT '',
    bit INTEGER,
    description TEXT NOT NULL DEFAULT '',
    last_value TEXT NOT NULL DEFAULT '',
    last_raw TEXT NOT NULL DEFAULT '',
    last_quality TEXT NOT NULL DEFAULT 'not read',
    last_error TEXT NOT NULL DEFAULT '',
    last_read_at TEXT NOT NULL DEFAULT ''
);
"""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


SCHEMA_VERSION = 3


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _schema_version(conn: sqlite3.Connection) -> int:
    if "settings" not in {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        return 0
    row = conn.execute("SELECT value FROM settings WHERE key = 'schema_version'").fetchone()
    if row is None:
        return 0
    try:
        return int(row["value"])
    except (TypeError, ValueError):
        return 0


def _set_schema_version(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(
        "INSERT INTO settings(key, value) VALUES('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(version),),
    )


def _migrate_v1_connection_columns(conn: sqlite3.Connection) -> None:
    have = _column_names(conn, "devices")
    for name, ddl in (
        ("framing", "ALTER TABLE devices ADD COLUMN framing TEXT NOT NULL DEFAULT ''"),
        ("rts_mode", "ALTER TABLE devices ADD COLUMN rts_mode TEXT NOT NULL DEFAULT 'off'"),
        ("echo_suppress", "ALTER TABLE devices ADD COLUMN echo_suppress INTEGER NOT NULL DEFAULT 0"),
    ):
        if name not in have:
            conn.execute(ddl)


def _migrate_v2_scan_index(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE INDEX IF NOT EXISTS idx_scan_hits_device ON scan_hits(device_id)")


def _migrate_v3_port_memory(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS port_memory (
            serial_port TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            framing TEXT NOT NULL,
            baud INTEGER NOT NULL,
            parity TEXT NOT NULL,
            stopbits REAL NOT NULL,
            bytesize INTEGER NOT NULL,
            unit_id INTEGER NOT NULL,
            rts_mode TEXT NOT NULL,
            echo_suppress INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )


MIGRATIONS = (
    (1, _migrate_v1_connection_columns),
    (2, _migrate_v2_scan_index),
    (3, _migrate_v3_port_memory),
)


class Store:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            self._migrate(conn)
            conn.commit()

    def _migrate(self, conn: sqlite3.Connection) -> None:
        version = _schema_version(conn)
        for number, step in MIGRATIONS:
            if version < number:
                step(conn)
                _set_schema_version(conn, number)
                version = number

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _with(self, fn):
        with self._lock:
            conn = self._connect()
            try:
                result = fn(conn)
                conn.commit()
                return result
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def get_setting(self, key: str, default: str = "") -> str:
        def op(conn):
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return default if row is None else row["value"]

        return self._with(op)

    def set_setting(self, key: str, value: str) -> None:
        def op(conn):
            conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

        self._with(op)

    def remember_port(self, serial_port: str, settings: dict) -> None:
        def op(conn):
            conn.execute(
                """
                INSERT INTO port_memory (
                    serial_port, kind, framing, baud, parity, stopbits, bytesize,
                    unit_id, rts_mode, echo_suppress, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(serial_port) DO UPDATE SET
                    kind = excluded.kind,
                    framing = excluded.framing,
                    baud = excluded.baud,
                    parity = excluded.parity,
                    stopbits = excluded.stopbits,
                    bytesize = excluded.bytesize,
                    unit_id = excluded.unit_id,
                    rts_mode = excluded.rts_mode,
                    echo_suppress = excluded.echo_suppress,
                    updated_at = excluded.updated_at
                """,
                (
                    serial_port,
                    settings["kind"],
                    settings["framing"],
                    int(settings["baud"]),
                    settings["parity"],
                    float(settings["stopbits"]),
                    int(settings["bytesize"]),
                    int(settings["unit_id"]),
                    settings.get("rts_mode") or "off",
                    1 if settings.get("echo_suppress") else 0,
                    now_iso(),
                ),
            )

        self._with(op)

    def recall_port(self, serial_port: str) -> dict | None:
        def op(conn):
            row = conn.execute(
                "SELECT * FROM port_memory WHERE serial_port = ?",
                (serial_port,),
            ).fetchone()
            if row is None:
                return None
            item = dict(row)
            item["echo_suppress"] = bool(item["echo_suppress"])
            return item

        return self._with(op)

    def settings(self) -> dict:
        def op(conn):
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            return {row["key"]: row["value"] for row in rows}

        return self._with(op)

    def seed_builtins(self) -> None:
        if self.get_setting("builtins_seeded") == "1":
            return
        existing = {
            (item["vendor"], item["product_code"], item["model"]) for item in self.list_templates()
        }
        for draft in builtin_templates():
            key = (draft.vendor, draft.product_code, draft.model)
            if key in existing:
                continue
            self.create_template(draft.to_dict())
        self.set_setting("builtins_seeded", "1")

    def upsert_device(self, device: DiscoveredDevice) -> int:
        def op(conn):
            row = conn.execute(
                """
                SELECT * FROM devices
                WHERE transport = ? AND host = ? AND port = ? AND serial_port = ? AND unit_id = ?
                """,
                (device.transport, device.host, device.port, device.serial_port, device.unit_id),
            ).fetchone()
            seen = now_iso()
            if row is None:
                label = device.user_application or f"Unit {device.unit_id}"
                cursor = conn.execute(
                    """
                    INSERT INTO devices (
                        transport, host, port, serial_port, baud, parity, stopbits, bytesize,
                        framing, rts_mode, echo_suppress,
                        unit_id, label, vendor, product_code, revision, product_name, model,
                        vendor_url, user_application, identity_supported, probe_note, last_seen, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        device.transport,
                        device.host,
                        device.port,
                        device.serial_port,
                        device.baud,
                        device.parity,
                        device.stopbits,
                        device.bytesize,
                        device.framing,
                        device.rts_mode,
                        1 if device.echo_suppress else 0,
                        device.unit_id,
                        label,
                        device.vendor,
                        device.product_code,
                        device.revision,
                        device.product_name,
                        device.model,
                        device.vendor_url,
                        device.user_application,
                        1 if device.identity_supported else 0,
                        device.probe_note,
                        seen,
                        seen,
                    ),
                )
                return int(cursor.lastrowid)
            label = row["label"]
            default_label = f"Unit {row['unit_id']}"
            if label in ("", row["user_application"], default_label):
                label = device.user_application or label or default_label
            conn.execute(
                """
                UPDATE devices SET
                    baud = ?, parity = ?, stopbits = ?, bytesize = ?,
                    framing = ?, rts_mode = ?, echo_suppress = ?, label = ?,
                    vendor = ?, product_code = ?, revision = ?, product_name = ?, model = ?,
                    vendor_url = ?, user_application = ?, identity_supported = ?, probe_note = ?,
                    last_seen = ?
                WHERE id = ?
                """,
                (
                    device.baud,
                    device.parity,
                    device.stopbits,
                    device.bytesize,
                    device.framing,
                    device.rts_mode,
                    1 if device.echo_suppress else 0,
                    label,
                    device.vendor,
                    device.product_code,
                    device.revision,
                    device.product_name,
                    device.model,
                    device.vendor_url,
                    device.user_application,
                    1 if device.identity_supported else 0,
                    device.probe_note,
                    seen,
                    row["id"],
                ),
            )
            return int(row["id"])

        return self._with(op)

    def list_devices(self) -> list[dict]:
        def op(conn):
            rows = conn.execute(
                """
                SELECT d.*, t.name AS template_name
                FROM devices d
                LEFT JOIN templates t ON t.id = d.template_id
                ORDER BY d.host, d.serial_port, d.port, d.unit_id
                """
            ).fetchall()
            return [self._device_dict(conn, row) for row in rows]

        return self._with(op)

    def get_device(self, device_id: int) -> dict | None:
        def op(conn):
            row = conn.execute(
                """
                SELECT d.*, t.name AS template_name
                FROM devices d
                LEFT JOIN templates t ON t.id = d.template_id
                WHERE d.id = ?
                """,
                (device_id,),
            ).fetchone()
            return None if row is None else self._device_dict(conn, row)

        return self._with(op)

    def update_device(self, device_id: int, *, label: str | None = None, template_id: int | None = None, template_set: bool = False) -> None:
        def op(conn):
            if conn.execute("SELECT 1 FROM devices WHERE id = ?", (device_id,)).fetchone() is None:
                raise KeyError(device_id)
            if label is not None:
                conn.execute("UPDATE devices SET label = ? WHERE id = ?", (label.strip() or f"Unit {device_id}", device_id))
            if template_set:
                conn.execute("UPDATE devices SET template_id = ? WHERE id = ?", (template_id, device_id))

        self._with(op)

    def set_scan_status(self, device_id: int, status: str) -> None:
        def op(conn):
            conn.execute("UPDATE devices SET scan_status = ? WHERE id = ?", (status, device_id))

        self._with(op)

    def delete_device(self, device_id: int) -> None:
        def op(conn):
            conn.execute("DELETE FROM scan_hits WHERE device_id = ?", (device_id,))
            conn.execute("DELETE FROM scan_summaries WHERE device_id = ?", (device_id,))
            conn.execute("DELETE FROM profile_points WHERE device_id = ?", (device_id,))
            conn.execute("DELETE FROM devices WHERE id = ?", (device_id,))

        self._with(op)

    def replace_scan(self, device_id: int, hits: list[dict], summary: dict, status: str) -> None:
        def op(conn):
            conn.execute("DELETE FROM scan_hits WHERE device_id = ?", (device_id,))
            conn.executemany(
                "INSERT INTO scan_hits(device_id, function, address, raw_value) VALUES(?, ?, ?, ?)",
                [(device_id, hit["function"], hit["address"], hit["raw"]) for hit in hits],
            )
            stamped = dict(summary)
            stamped["scanned_at"] = now_iso()
            conn.execute(
                """
                INSERT INTO scan_summaries(device_id, summary_json, scanned_at) VALUES(?, ?, ?)
                ON CONFLICT(device_id) DO UPDATE SET summary_json = excluded.summary_json, scanned_at = excluded.scanned_at
                """,
                (device_id, json.dumps(stamped), stamped["scanned_at"]),
            )
            conn.execute("UPDATE devices SET scan_status = ? WHERE id = ?", (status, device_id))

        self._with(op)

    def scan_hits(self, device_id: int) -> list[dict]:
        def op(conn):
            rows = conn.execute(
                "SELECT function, address, raw_value FROM scan_hits WHERE device_id = ? ORDER BY function, address",
                (device_id,),
            ).fetchall()
            return [{"function": row["function"], "address": row["address"], "raw": row["raw_value"]} for row in rows]

        return self._with(op)

    def scan_summary(self, device_id: int) -> dict | None:
        def op(conn):
            row = conn.execute("SELECT summary_json FROM scan_summaries WHERE device_id = ?", (device_id,)).fetchone()
            return None if row is None else json.loads(row["summary_json"])

        return self._with(op)

    def list_templates(self) -> list[dict]:
        def op(conn):
            rows = conn.execute("SELECT * FROM templates ORDER BY name").fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["point_count"] = conn.execute(
                    "SELECT COUNT(*) AS n FROM template_points WHERE template_id = ?", (row["id"],)
                ).fetchone()["n"]
                result.append(item)
            return result

        return self._with(op)

    def get_template(self, template_id: int) -> dict | None:
        def op(conn):
            row = conn.execute("SELECT * FROM templates WHERE id = ?", (template_id,)).fetchone()
            if row is None:
                return None
            item = dict(row)
            item["points"] = self._template_points(conn, template_id)
            return item

        return self._with(op)

    def create_template(self, draft: dict) -> int:
        points = [clean_point(point) for point in draft.get("points") or []]
        if not points:
            raise ValueError("A template needs at least one point")

        def op(conn):
            stamped = now_iso()
            cursor = conn.execute(
                """
                INSERT INTO templates(name, vendor, product_code, model, revision, source, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    draft.get("name") or "Untitled template",
                    draft.get("vendor") or "",
                    draft.get("product_code") or "",
                    draft.get("model") or "",
                    draft.get("revision") or "",
                    draft.get("source") or "user",
                    stamped,
                    stamped,
                ),
            )
            self._insert_points(conn, int(cursor.lastrowid), points)
            return int(cursor.lastrowid)

        return self._with(op)

    def update_template(self, template_id: int, draft: dict) -> None:
        points = [clean_point(point) for point in draft.get("points") or []]
        if not points:
            raise ValueError("A template needs at least one point")

        def op(conn):
            if conn.execute("SELECT 1 FROM templates WHERE id = ?", (template_id,)).fetchone() is None:
                raise KeyError(template_id)
            conn.execute(
                """
                UPDATE templates SET name = ?, vendor = ?, product_code = ?, model = ?, revision = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    draft.get("name") or "Untitled template",
                    draft.get("vendor") or "",
                    draft.get("product_code") or "",
                    draft.get("model") or "",
                    draft.get("revision") or "",
                    now_iso(),
                    template_id,
                ),
            )
            conn.execute("DELETE FROM template_points WHERE template_id = ?", (template_id,))
            self._insert_points(conn, template_id, points)

        self._with(op)

    def delete_template(self, template_id: int) -> None:
        def op(conn):
            conn.execute("UPDATE devices SET template_id = NULL WHERE template_id = ?", (template_id,))
            conn.execute("DELETE FROM template_points WHERE template_id = ?", (template_id,))
            conn.execute("DELETE FROM templates WHERE id = ?", (template_id,))

        self._with(op)

    def list_profiles(self) -> list[dict]:
        def op(conn):
            rows = conn.execute("SELECT * FROM profiles ORDER BY updated_at DESC").fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["point_count"] = conn.execute(
                    "SELECT COUNT(*) AS n FROM profile_points WHERE profile_id = ?", (row["id"],)
                ).fetchone()["n"]
                result.append(item)
            return result

        return self._with(op)

    def get_profile(self, profile_id: int) -> dict | None:
        def op(conn):
            row = conn.execute("SELECT * FROM profiles WHERE id = ?", (profile_id,)).fetchone()
            if row is None:
                return None
            item = dict(row)
            item["points"] = self._profile_points(conn, profile_id)
            return item

        return self._with(op)

    def create_profile(self, name: str, points: list[dict]) -> int:
        cleaned = [_profile_point(point) for point in points]
        if not cleaned:
            raise ValueError("Select at least one point")

        def op(conn):
            for point in cleaned:
                if conn.execute("SELECT 1 FROM devices WHERE id = ?", (point["device_id"],)).fetchone() is None:
                    raise ValueError(f"Device {point['device_id']} is not in the survey")
            stamped = now_iso()
            cursor = conn.execute(
                "INSERT INTO profiles(name, created_at, updated_at) VALUES(?, ?, ?)",
                (name.strip() or "Point survey", stamped, stamped),
            )
            profile_id = int(cursor.lastrowid)
            for index, point in enumerate(cleaned):
                conn.execute(
                    """
                    INSERT INTO profile_points (
                        profile_id, device_id, sort_index, name, function, address, data_type,
                        word_order, scale, offset, units, bit, description
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        profile_id,
                        point["device_id"],
                        index,
                        point["name"],
                        point["function"],
                        point["address"],
                        point["data_type"],
                        point["word_order"],
                        point["scale"],
                        point["offset"],
                        point["units"],
                        point["bit"],
                        point["description"],
                    ),
                )
            return profile_id

        return self._with(op)

    def delete_profile(self, profile_id: int) -> None:
        def op(conn):
            conn.execute("DELETE FROM profile_points WHERE profile_id = ?", (profile_id,))
            conn.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))

        self._with(op)

    def save_readings(self, profile_id: int, readings: list[dict]) -> None:
        def op(conn):
            conn.execute("UPDATE profiles SET updated_at = ? WHERE id = ?", (now_iso(), profile_id))
            for reading in readings:
                conn.execute(
                    """
                    UPDATE profile_points SET
                        last_value = ?, last_raw = ?, last_quality = ?, last_error = ?, last_read_at = ?
                    WHERE id = ? AND profile_id = ?
                    """,
                    (
                        reading.get("value") or "",
                        reading.get("raw") or "",
                        reading.get("quality") or "",
                        reading.get("error") or "",
                        reading.get("read_at") or "",
                        reading["id"],
                        profile_id,
                    ),
                )

        self._with(op)

    def _device_dict(self, conn, row: sqlite3.Row) -> dict:
        item = dict(row)
        item["identity_supported"] = bool(item["identity_supported"])
        summary = conn.execute(
            "SELECT summary_json FROM scan_summaries WHERE device_id = ?", (item["id"],)
        ).fetchone()
        item["scan"] = None if summary is None else json.loads(summary["summary_json"])
        return item

    def _template_points(self, conn, template_id: int) -> list[dict]:
        rows = conn.execute(
            "SELECT * FROM template_points WHERE template_id = ? ORDER BY sort_index, address, bit",
            (template_id,),
        ).fetchall()
        return [_point_from_row(row) for row in rows]

    def _profile_points(self, conn, profile_id: int) -> list[dict]:
        rows = conn.execute(
            """
            SELECT p.*, d.label AS device_label, d.host, d.port, d.serial_port, d.unit_id,
                   d.vendor, d.product_code, d.model, d.revision, d.product_name, d.transport,
                   d.user_application
            FROM profile_points p
            JOIN devices d ON d.id = p.device_id
            WHERE p.profile_id = ?
            ORDER BY d.host, d.serial_port, d.unit_id, p.sort_index
            """,
            (profile_id,),
        ).fetchall()
        points = []
        for row in rows:
            point = _point_from_row(row)
            point["id"] = row["id"]
            point["device_id"] = row["device_id"]
            point["device_label"] = row["device_label"]
            point["host"] = row["host"]
            point["port"] = row["port"]
            point["serial_port"] = row["serial_port"]
            point["unit_id"] = row["unit_id"]
            point["vendor"] = row["vendor"]
            point["product_code"] = row["product_code"]
            point["model"] = row["model"]
            point["revision"] = row["revision"]
            point["product_name"] = row["product_name"]
            point["transport"] = row["transport"]
            point["user_application"] = row["user_application"]
            point["last_value"] = row["last_value"]
            point["last_raw"] = row["last_raw"]
            point["last_quality"] = row["last_quality"]
            point["last_error"] = row["last_error"]
            point["last_read_at"] = row["last_read_at"]
            points.append(point)
        return points

    def _insert_points(self, conn, template_id: int, points: list[dict]) -> None:
        for index, point in enumerate(points):
            conn.execute(
                """
                INSERT INTO template_points (
                    template_id, sort_index, name, function, address, data_type, word_order,
                    scale, offset, units, bit, description
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    template_id,
                    index,
                    point["name"],
                    point["function"],
                    point["address"],
                    point["data_type"],
                    point["word_order"],
                    point["scale"],
                    point["offset"],
                    point["units"],
                    point["bit"],
                    point["description"],
                ),
            )


def _point_from_row(row: sqlite3.Row) -> dict:
    return {
        "name": row["name"],
        "function": row["function"],
        "address": row["address"],
        "data_type": row["data_type"],
        "word_order": row["word_order"],
        "scale": row["scale"],
        "offset": row["offset"],
        "units": row["units"],
        "bit": row["bit"],
        "description": row["description"],
    }


def _profile_point(raw: dict) -> dict:
    point = clean_point(raw)
    try:
        point["device_id"] = int(raw.get("device_id"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{point['name']} is missing a device") from exc
    return point
