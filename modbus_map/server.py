"""Local HTTP API and the browser UI. Nothing here writes to a Modbus device."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from modbus_map import __version__
from modbus_map.diagnose import probe_connection
from modbus_map.direct import (
    SearchStopped,
    autodetect_serial,
    direct_hosts_for,
    ethernet_status,
    scan_direct_hosts,
)
from modbus_map.engine import (
    DEFAULT_RANGES,
    all_points,
    auto_match_all,
    auto_match_device,
    connection_text,
    device_map,
    discover_and_save,
    points_for_template,
    read_profile,
    scan_device,
)
from modbus_map.library import parse_template_csv, parse_template_xlsx, template_to_csv, template_to_xlsx
from modbus_map.paths import static_dir
from modbus_map.ports import list_serial_ports
from modbus_map.timing import BAUD_RATES
from modbus_map.updates import (
    app_root,
    check_for_updates,
    clear_lock,
    is_frozen,
    write_lock,
)
from modbus_map.reports import build_csv, build_pdf
from modbus_map.simulator import Simulator
from modbus_map.store import Store


class Job:
    def __init__(self, kind: str) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.status = "running"
        self.message = "Starting"
        self.logs: list[str] = []
        self.result = None
        self.error = None
        self.cancel_event = threading.Event()

    def log(self, message: str) -> None:
        self.logs.append(message)
        del self.logs[:-200]
        self.message = message

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "message": self.message,
            "logs": list(self.logs),
            "result": self.result,
            "error": self.error,
        }


class Jobs:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def start(self, kind: str, target) -> Job:
        job = Job(kind)
        with self._lock:
            self._jobs[job.id] = job
        self._notify()

        def run() -> None:
            self._notify()
            try:
                job.result = target(job)
                job.status = "cancelled" if job.cancel_event.is_set() else "done"
                if job.status == "done":
                    job.message = job.message if job.message != "Starting" else "Done"
            except Exception as exc:
                job.status = "error"
                job.error = str(exc)
                job.log(str(exc))
            finally:
                self._notify()

        threading.Thread(target=run, name=f"modbus-map-{kind}", daemon=True).start()
        return job

    def _notify(self) -> None:
        listener = getattr(self, "_listener", None)
        if listener is not None:
            listener(self.any_running())

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def any_running(self) -> bool:
        with self._lock:
            return any(job.status == "running" for job in self._jobs.values())

    def set_listener(self, listener) -> None:
        self._listener = listener


class SettingsIn(BaseModel):
    site_name: str | None = None
    prepared_by: str | None = None
    check_updates_on_startup: bool | None = None
    update_manifest_url: str | None = None
    update_manifest_token: str | None = None


class DirectSerialIn(BaseModel):
    kind: str = "rs232"
    serial_port: str
    mode: str = "auto"
    baud: int = 9600
    parity: str = "N"
    stopbits: float = 1
    bytesize: int = 8
    framing: str = "rtu"
    rts_mode: str = ""
    echo_suppress: bool = False
    unit_id: int = Field(default=1, ge=1, le=247)
    timeout: float = Field(default=0.2, ge=0.05, le=2)
    delay_ms: int = Field(default=40, ge=0, le=500)


class DirectEthernetIn(BaseModel):
    mode: str = "host"
    host: str = ""
    port: int = Field(default=502, ge=1, le=65535)
    timeout: float = Field(default=0.4, ge=0.05, le=3)
    connect_timeout: float = Field(default=0.3, ge=0.05, le=2)
    delay_ms: int = Field(default=40, ge=0, le=500)


class DiscoverIn(BaseModel):
    transport: str = "tcp"
    framing: str = ""
    hosts: str = ""
    port: int = 502
    serial_port: str = ""
    baud: int = 9600
    parity: str = "N"
    stopbits: float = 1
    bytesize: int = 8
    rts_mode: str = "off"
    echo_suppress: bool = False
    unit_start: int = Field(default=1, ge=1, le=247)
    unit_end: int = Field(default=32, ge=1, le=247)
    timeout: float = Field(default=0.8, ge=0.05, le=30)
    connect_timeout: float = Field(default=0.4, ge=0.05, le=10)
    retries: int = Field(default=0, ge=0, le=5)
    delay_ms: int = Field(default=50, ge=0, le=5000)
    stop_after_timeouts: int = Field(default=0, ge=0, le=247)
    then_scan: bool = False
    then_match: bool = True
    chunk: int = Field(default=32, ge=1, le=125)
    ranges: list[dict] | None = None
    test_unit: int = Field(default=1, ge=1, le=247)
    test_address: int = Field(default=0, ge=0, le=65535)
    test_function: str = "holding"


class ScanIn(BaseModel):
    ranges: list[dict] = Field(default_factory=lambda: [dict(item) for item in DEFAULT_RANGES])
    chunk: int = Field(default=32, ge=1, le=125)
    timeout: float = Field(default=1.0, ge=0.05, le=30)
    retries: int = Field(default=0, ge=0, le=5)
    delay_ms: int = Field(default=50, ge=0, le=5000)


class DevicePatch(BaseModel):
    label: str | None = None
    template_id: int | None = None
    clear_template: bool = False


class TemplateIn(BaseModel):
    name: str
    vendor: str = ""
    product_code: str = ""
    model: str = ""
    revision: str = ""
    points: list[dict]


class SaveMapIn(TemplateIn):
    assign: bool = True


class PreviewIn(BaseModel):
    points: list[dict]


class ProfileIn(BaseModel):
    name: str
    points: list[dict]


class ReadIn(BaseModel):
    timeout: float = Field(default=1.0, ge=0.05, le=30)
    retries: int = Field(default=0, ge=0, le=5)
    delay_ms: int = Field(default=40, ge=0, le=5000)


class ReportIn(ReadIn):
    title: str = ""
    site_name: str = ""
    prepared_by: str = ""
    notes: str = ""
    read_first: bool = False


def create_app(
    *,
    data_dir: Path,
    sim_host: str = "127.0.0.1",
    sim_port: int = 1502,
    start_simulator: bool = True,
) -> FastAPI:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    store = Store(data_dir / "modbus_map.db")
    store.seed_builtins()
    simulator = Simulator(host=sim_host, port=sim_port)
    jobs = Jobs()

    def _sync_lock(busy: bool | None = None) -> None:
        write_lock(data_dir, busy=jobs.any_running() if busy is None else busy)

    jobs.set_listener(lambda _busy: _sync_lock())
    _sync_lock(False)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if start_simulator:
            simulator.start()
        yield
        clear_lock(data_dir)
        simulator.stop()

    app = FastAPI(title="Modbus MAP", version=__version__, lifespan=lifespan)
    app.state.store = store
    app.state.simulator = simulator
    app.state.jobs = jobs
    app.state.data_dir = data_dir
    app.state.jobs = jobs

    static = static_dir()
    app.mount("/static", StaticFiles(directory=static), name="static")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(static / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__, "read_only": True}

    @app.get("/api/settings")
    def get_settings() -> dict:
        current = store.settings()
        return {
            "site_name": current.get("site_name", ""),
            "prepared_by": current.get("prepared_by", ""),
            "has_logo": bool(current.get("logo_path")) and Path(current.get("logo_path", "")).is_file(),
            "data_dir": str(data_dir),
            "check_updates_on_startup": current.get("check_updates_on_startup", "1") != "0",
            "update_manifest_url": current.get("update_manifest_url", ""),
            "has_update_token": bool(current.get("update_manifest_token", "").strip()),
        }

    @app.put("/api/settings")
    def put_settings(body: SettingsIn) -> dict:
        provided = body.model_dump(exclude_unset=True)
        if "site_name" in provided:
            store.set_setting("site_name", (body.site_name or "").strip())
        if "prepared_by" in provided:
            store.set_setting("prepared_by", (body.prepared_by or "").strip())
        if "check_updates_on_startup" in provided:
            store.set_setting("check_updates_on_startup", "1" if body.check_updates_on_startup else "0")
        if "update_manifest_url" in provided:
            store.set_setting("update_manifest_url", (body.update_manifest_url or "").strip())
        if "update_manifest_token" in provided and body.update_manifest_token is not None:
            store.set_setting("update_manifest_token", body.update_manifest_token.strip())
        return get_settings()

    @app.get("/api/updates")
    def updates_status() -> dict:
        current = store.settings()
        status = check_for_updates(
            manifest_url=current.get("update_manifest_url", ""),
            token=current.get("update_manifest_token", ""),
        )
        status["busy"] = jobs.any_running()
        status["data_dir"] = str(data_dir)
        return status

    @app.post("/api/updates/apply")
    def updates_apply() -> dict:
        if jobs.any_running():
            raise HTTPException(
                409,
                "A discovery or scan is still running. Let it finish, or cancel it, before updating.",
            )
        current = store.settings()
        if is_frozen():
            status = check_for_updates(
                manifest_url=current.get("update_manifest_url", ""),
                token=current.get("update_manifest_token", ""),
            )
            return {
                "started": False,
                "mode": "packaged",
                "downloads": status.get("downloads") or {},
                "message": (
                    "Quit this app and install the new build. "
                    "Your surveys stay in the user data folder and are not replaced."
                ),
            }
        script = app_root() / ("update.bat" if sys.platform == "win32" else "update.sh")
        if not script.is_file():
            raise HTTPException(400, "The update script is not in this folder.")
        environment = os.environ.copy()
        environment["MODBUS_MAP_WAIT_PID"] = str(os.getpid())
        environment["MODBUS_MAP_DATA_DIR"] = str(data_dir)
        subprocess.Popen(  # noqa: S603 - the script is the one shipped with this checkout
            [str(script)],
            cwd=app_root(),
            env=environment,
            start_new_session=True,
        )

        def _stop() -> None:
            time.sleep(0.6)
            os.kill(os.getpid(), signal.SIGTERM)

        threading.Thread(target=_stop, name="modbus-map-update", daemon=True).start()
        return {
            "started": True,
            "mode": "source",
            "message": "The app will close, update, and open again. Surveys stay in your user folder.",
        }

    @app.post("/api/logo")
    async def upload_logo(file: UploadFile = File(...)) -> dict:
        payload = await file.read()
        if len(payload) > 2_000_000:
            raise HTTPException(400, "Logo must be under 2 MB")
        suffix = Path(file.filename or "logo.png").suffix.lower()
        if suffix not in {".png", ".jpg", ".jpeg"}:
            raise HTTPException(400, "Logo must be a PNG or JPEG")
        for old in data_dir.glob("logo.*"):
            old.unlink()
        path = data_dir / f"logo{suffix}"
        path.write_bytes(payload)
        store.set_setting("logo_path", str(path))
        return {"ok": True}

    @app.get("/api/logo")
    def get_logo() -> FileResponse:
        path = store.get_setting("logo_path")
        if not path or not Path(path).is_file():
            raise HTTPException(404, "No logo uploaded")
        return FileResponse(path)

    @app.get("/api/simulator")
    def simulator_status() -> dict:
        return {
            "running": simulator.running,
            "host": simulator.host,
            "port": simulator.port,
            "devices": simulator.catalog(),
            "writes_rejected": simulator.writes_rejected,
        }

    @app.post("/api/simulator/start")
    def simulator_start() -> dict:
        simulator.start()
        return simulator_status()

    @app.post("/api/simulator/stop")
    def simulator_stop() -> dict:
        simulator.stop()
        return simulator_status()

    @app.get("/api/serial-ports")
    def serial_ports() -> dict:
        return {"ports": list_serial_ports()}

    @app.get("/api/direct")
    def direct_status() -> dict:
        return ethernet_status()

    @app.get("/api/direct/serial-memory")
    def direct_serial_memory(port: str) -> dict:
        remembered = store.recall_port(port)
        return {"port": port, "remembered": remembered}

    @app.post("/api/direct/serial")
    def direct_serial(body: DirectSerialIn) -> dict:
        if body.kind not in ("rs232", "rs485_2", "rs485_4"):
            raise HTTPException(400, "Direct serial is RS-232, RS-485 2-wire, or RS-485 4-wire")
        if not body.serial_port.strip():
            raise HTTPException(400, "Choose a serial port")
        if body.framing not in ("rtu", "ascii"):
            raise HTTPException(400, "Framing is RTU or ASCII")
        if body.mode not in ("auto", "manual"):
            raise HTTPException(400, "Mode is auto or manual")

        def target(job: Job) -> dict:
            try:
                if body.mode == "auto":
                    found = autodetect_serial(
                        serial_port=body.serial_port.strip(),
                        kind=body.kind,
                        timeout=body.timeout,
                        delay=body.delay_ms / 1000.0,
                        rts_mode=body.rts_mode or None,
                        echo_suppress=body.echo_suppress,
                        on_log=job.log,
                        cancel=job.cancel_event.is_set,
                    )
                    devices = [] if found is None else [found]
                else:
                    from modbus_map.discover import discover_serial

                    devices = discover_serial(
                        kind=body.kind,
                        framing=body.framing,
                        serial_port=body.serial_port.strip(),
                        baud=body.baud,
                        parity=body.parity,
                        stopbits=body.stopbits,
                        bytesize=body.bytesize,
                        rts_mode=body.rts_mode or ("toggle" if body.kind == "rs485_2" else "off"),
                        echo_suppress=body.echo_suppress,
                        unit_start=body.unit_id,
                        unit_end=body.unit_id,
                        timeout=body.timeout,
                        retries=0,
                        delay=body.delay_ms / 1000.0,
                        stop_after_timeouts=0,
                        on_log=job.log,
                        cancel=job.cancel_event.is_set,
                    )
            except SearchStopped as exc:
                raise RuntimeError(str(exc)) from exc
            ids = [store.upsert_device(device) for device in devices]
            for device in devices:
                _remember_port(store, device)
            job.log(f"Saved {len(ids)} device{'s' if len(ids) != 1 else ''}")
            return {"device_ids": ids, "count": len(ids)}

        return jobs.start("direct-serial", target).to_dict()

    @app.post("/api/direct/ethernet")
    def direct_ethernet(body: DirectEthernetIn) -> dict:
        try:
            hosts = direct_hosts_for(body.mode, host=body.host)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        def target(job: Job) -> dict:
            found = scan_direct_hosts(
                hosts,
                port=body.port,
                timeout=body.timeout,
                connect_timeout=body.connect_timeout,
                delay=body.delay_ms / 1000.0,
                on_log=job.log,
                cancel=job.cancel_event.is_set,
            )
            ids = [store.upsert_device(device) for device in found]
            job.log(f"Saved {len(ids)} device{'s' if len(ids) != 1 else ''}")
            return {"device_ids": ids, "count": len(ids)}

        return jobs.start("direct-ethernet", target).to_dict()

    @app.post("/api/connections/test")
    def connection_test(body: DiscoverIn) -> dict:
        _validate_discover(body, single_host=True)
        host = ""
        if body.transport in {"tcp", "rtu_tcp"}:
            from modbus_map.hosts import parse_hosts

            hosts = parse_hosts(body.hosts)
            if len(hosts) != 1:
                raise HTTPException(400, "Test connection checks one host. Enter a single IP address.")
            host = hosts[0]
        try:
            return probe_connection(
                {
                    **body.model_dump(),
                    "host": host,
                    "unit_start": body.test_unit,
                }
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/discover")
    def start_discover(body: DiscoverIn) -> dict:
        _validate_discover(body)
        params = body.model_dump()

        def target(job: Job) -> dict:
            return discover_and_save(store, params, job.log, job.cancel_event.is_set)

        job = jobs.start("discover", target)
        return job.to_dict()

    @app.post("/api/devices/{device_id}/scan")
    def start_scan(device_id: int, body: ScanIn) -> dict:
        if store.get_device(device_id) is None:
            raise HTTPException(404, "Device not found")

        def target(job: Job) -> dict:
            return scan_device(
                store,
                device_id,
                ranges=body.ranges,
                chunk=body.chunk,
                timeout=body.timeout,
                retries=body.retries,
                delay=body.delay_ms / 1000.0,
                log=job.log,
                cancel=job.cancel_event.is_set,
            )

        return jobs.start("scan", target).to_dict()

    @app.post("/api/devices/scan-all")
    def start_scan_all(body: ScanIn) -> dict:
        devices = store.list_devices()

        def target(job: Job) -> dict:
            done = []
            for device in devices:
                if job.cancel_event.is_set():
                    break
                job.log(f"Scanning {device['label']} unit {device['unit_id']}")
                summary = scan_device(
                    store,
                    device["id"],
                    ranges=body.ranges,
                    chunk=body.chunk,
                    timeout=body.timeout,
                    retries=body.retries,
                    delay=body.delay_ms / 1000.0,
                    log=job.log,
                    cancel=job.cancel_event.is_set,
                )
                done.append({"id": device["id"], "requests": summary["requests"], "good": summary["good"]})
            return {"devices": done}

        return jobs.start("scan-all", target).to_dict()

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        return job.to_dict()

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        job.cancel_event.set()
        job.log("Cancel requested — stopping after the current request")
        return job.to_dict()

    @app.get("/api/devices")
    def list_devices() -> list[dict]:
        return [_public_device(device) for device in store.list_devices()]

    @app.get("/api/devices/{device_id}")
    def get_device(device_id: int) -> dict:
        device = store.get_device(device_id)
        if device is None:
            raise HTTPException(404, "Device not found")
        return _public_device(device)

    @app.patch("/api/devices/{device_id}")
    def patch_device(device_id: int, body: DevicePatch) -> dict:
        if store.get_device(device_id) is None:
            raise HTTPException(404, "Device not found")
        if body.template_id is not None and store.get_template(body.template_id) is None:
            raise HTTPException(400, "Template not found")
        try:
            store.update_device(
                device_id,
                label=body.label,
                template_id=None if body.clear_template else body.template_id,
                template_set=body.clear_template or body.template_id is not None,
            )
        except KeyError:
            raise HTTPException(404, "Device not found") from None
        return _public_device(store.get_device(device_id))

    @app.delete("/api/devices/{device_id}")
    def delete_device(device_id: int) -> dict:
        store.delete_device(device_id)
        return {"ok": True}

    @app.post("/api/devices/{device_id}/auto-match")
    def match_one(device_id: int) -> dict:
        try:
            return auto_match_device(store, device_id)
        except KeyError:
            raise HTTPException(404, "Device not found") from None

    @app.post("/api/devices/auto-match")
    def match_all() -> dict:
        return auto_match_all(store)

    @app.get("/api/devices/{device_id}/map")
    def get_map(device_id: int) -> dict:
        try:
            mapped = device_map(store, device_id)
        except KeyError:
            raise HTTPException(404, "Device not found") from None
        mapped["device"] = _public_device(mapped["device"])
        return mapped

    @app.post("/api/devices/{device_id}/preview")
    def preview_map(device_id: int, body: PreviewIn) -> dict:
        try:
            points = [dict(point) for point in body.points]
            # Preview should tolerate a blank name while the user is still typing.
            for point in points:
                if not str(point.get("name") or "").strip():
                    point["name"] = "Point"
            cleaned = []
            for point in points:
                cleaned.append(_clean_or_400(point))
            mapped = device_map(store, device_id, cleaned, include_unlabeled=False, sort=False)
        except KeyError:
            raise HTTPException(404, "Device not found") from None
        mapped["device"] = _public_device(mapped["device"])
        return mapped

    @app.post("/api/devices/{device_id}/save-template")
    def save_template_from_map(device_id: int, body: SaveMapIn) -> dict:
        device = store.get_device(device_id)
        if device is None:
            raise HTTPException(404, "Device not found")
        try:
            points = points_for_template(body.points)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        template_id = store.create_template(
            {
                "name": body.name.strip() or device["label"],
                "vendor": body.vendor.strip() or device.get("vendor") or "",
                "product_code": body.product_code.strip() or device.get("product_code") or "",
                "model": body.model.strip() or device.get("model") or "",
                "revision": body.revision.strip() or device.get("revision") or "",
                "source": "user",
                "points": points,
            }
        )
        if body.assign:
            store.update_device(device_id, template_id=template_id, template_set=True)
        return store.get_template(template_id)

    @app.get("/api/points")
    def get_points() -> list[dict]:
        return all_points(store)

    @app.get("/api/templates")
    def list_templates() -> list[dict]:
        return store.list_templates()

    @app.post("/api/templates")
    def create_template(body: TemplateIn) -> dict:
        try:
            template_id = store.create_template({**body.model_dump(), "source": "user"})
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return store.get_template(template_id)

    @app.get("/api/templates/{template_id}")
    def get_template(template_id: int) -> dict:
        template = store.get_template(template_id)
        if template is None:
            raise HTTPException(404, "Template not found")
        return template

    @app.put("/api/templates/{template_id}")
    def update_template(template_id: int, body: TemplateIn) -> dict:
        try:
            store.update_template(template_id, {**body.model_dump(), "source": "user"})
        except KeyError:
            raise HTTPException(404, "Template not found") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return store.get_template(template_id)

    @app.delete("/api/templates/{template_id}")
    def delete_template(template_id: int) -> dict:
        store.delete_template(template_id)
        return {"ok": True}

    @app.post("/api/templates/import")
    async def import_template(
        file: UploadFile = File(...),
        name: str = Form(""),
        vendor: str = Form(""),
        product_code: str = Form(""),
        model: str = Form(""),
        revision: str = Form(""),
    ) -> dict:
        payload = await file.read()
        if len(payload) > 5_000_000:
            raise HTTPException(400, "File must be under 5 MB")
        overrides = {
            "name": name,
            "vendor": vendor,
            "product_code": product_code,
            "model": model,
            "revision": revision,
        }
        filename = (file.filename or "").lower()
        try:
            if filename.endswith((".xlsx", ".xlsm")):
                draft = parse_template_xlsx(payload, overrides)
            else:
                draft = parse_template_csv(payload.decode("utf-8-sig"), overrides)
            template_id = store.create_template(draft)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return store.get_template(template_id)

    @app.get("/api/templates/{template_id}/export")
    def export_template(template_id: int, fmt: str = "csv") -> Response:
        template = store.get_template(template_id)
        if template is None:
            raise HTTPException(404, "Template not found")
        stem = _safe_name(template["name"])
        if fmt == "xlsx":
            return Response(
                content=template_to_xlsx(template),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f'attachment; filename="{stem}.xlsx"'},
            )
        if fmt != "csv":
            raise HTTPException(400, "Format must be csv or xlsx")
        return Response(
            content=template_to_csv(template).encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{stem}.csv"'},
        )

    @app.get("/api/profiles")
    def list_profiles() -> list[dict]:
        return store.list_profiles()

    @app.post("/api/profiles")
    def create_profile(body: ProfileIn) -> dict:
        try:
            profile_id = store.create_profile(body.name, body.points)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return store.get_profile(profile_id)

    @app.get("/api/profiles/{profile_id}")
    def get_profile(profile_id: int) -> dict:
        profile = store.get_profile(profile_id)
        if profile is None:
            raise HTTPException(404, "Profile not found")
        return profile

    @app.delete("/api/profiles/{profile_id}")
    def delete_profile(profile_id: int) -> dict:
        store.delete_profile(profile_id)
        return {"ok": True}

    @app.post("/api/profiles/{profile_id}/read")
    def read_live(profile_id: int, body: ReadIn) -> dict:
        try:
            return read_profile(
                store,
                profile_id,
                timeout=body.timeout,
                retries=body.retries,
                delay=body.delay_ms / 1000.0,
            )
        except KeyError:
            raise HTTPException(404, "Profile not found") from None
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/profiles/{profile_id}/pdf")
    def report_pdf(profile_id: int, body: ReportIn) -> Response:
        profile = _report_profile(profile_id, body)
        settings = get_settings()
        site = body.site_name.strip() or settings["site_name"] or "Untitled site"
        prepared = body.prepared_by.strip() or settings["prepared_by"]
        store.set_setting("site_name", site)
        store.set_setting("prepared_by", prepared)
        pdf = build_pdf(
            site_name=site,
            prepared_by=prepared,
            title=body.title.strip() or profile["name"],
            notes=body.notes,
            points=profile["points"],
            logo_path=store.get_setting("logo_path"),
        )
        return Response(
            content=pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{_safe_name(profile["name"])}.pdf"'},
        )

    @app.post("/api/profiles/{profile_id}/csv")
    def report_csv(profile_id: int, body: ReportIn) -> Response:
        profile = _report_profile(profile_id, body)
        settings = get_settings()
        site = body.site_name.strip() or settings["site_name"] or "Untitled site"
        prepared = body.prepared_by.strip() or settings["prepared_by"]
        text = build_csv(site_name=site, prepared_by=prepared, points=profile["points"])
        return Response(
            content=("\ufeff" + text).encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{_safe_name(profile["name"])}.csv"'},
        )

    def _report_profile(profile_id: int, body: ReportIn) -> dict:
        if body.read_first:
            try:
                return read_profile(
                    store,
                    profile_id,
                    timeout=body.timeout,
                    retries=body.retries,
                    delay=body.delay_ms / 1000.0,
                )
            except KeyError:
                raise HTTPException(404, "Profile not found") from None
        profile = store.get_profile(profile_id)
        if profile is None:
            raise HTTPException(404, "Profile not found")
        return profile

    return app


def _validate_discover(body: DiscoverIn, single_host: bool = False) -> None:
    if body.unit_end < body.unit_start:
        raise HTTPException(400, "Unit ID range goes backwards")
    serial = body.transport in {"rtu", "rs232", "rs485_2", "rs485_4"}
    if body.transport in {"tcp", "rtu_tcp"} and not body.hosts.strip():
        raise HTTPException(400, "Enter a host, range, or CIDR")
    if serial and not body.serial_port.strip():
        raise HTTPException(400, "Choose a serial port")
    if body.parity.upper() not in {"N", "E", "O"}:
        raise HTTPException(400, "Parity must be N, E, or O")
    if body.transport not in {"tcp", "rtu_tcp", "rtu", "rs232", "rs485_2", "rs485_4"}:
        raise HTTPException(400, "Unknown connection type")
    if body.baud not in BAUD_RATES:
        raise HTTPException(400, "Baud must be 1200, 2400, 4800, 9600, 19200, 38400, 57600, or 115200")
    if body.bytesize not in (7, 8):
        raise HTTPException(400, "Data bits must be 7 or 8")
    if body.stopbits not in (1, 1.5, 2):
        raise HTTPException(400, "Stop bits must be 1, 1.5, or 2")
    if body.framing not in {"", "socket", "rtu", "ascii"}:
        raise HTTPException(400, "Framing must be RTU or ASCII")
    if body.framing == "ascii" and not serial:
        raise HTTPException(400, "Modbus ASCII is a serial framing. Use RTU over TCP for an Ethernet-to-serial gateway.")
    if body.rts_mode not in {"off", "toggle"}:
        raise HTTPException(400, "RTS mode must be off or toggle")
    _ = single_host


def _remember_port(store: Store, device) -> None:
    if not getattr(device, "serial_port", ""):
        return
    store.remember_port(
        device.serial_port,
        {
            "kind": device.transport,
            "framing": device.framing or "rtu",
            "baud": device.baud,
            "parity": device.parity,
            "stopbits": device.stopbits,
            "bytesize": device.bytesize,
            "unit_id": device.unit_id,
            "rts_mode": device.rts_mode,
            "echo_suppress": device.echo_suppress,
        },
    )


def _public_device(device: dict) -> dict:
    item = dict(device)
    item["connection"] = connection_text(device)
    return item


def _clean_or_400(point: dict) -> dict:
    from modbus_map.points import clean_point

    try:
        return clean_point(point)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _safe_name(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in "-_" else "-" for char in value.strip())
    cleaned = cleaned.strip("-")[:60]
    return cleaned or "modbus-map"
