"""Non-interactive check that a running Modbus MAP serves the UI and can export.

The process under test is already listening. This is what CI runs after the
launcher starts `python run.py --no-browser`.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path


def request(method: str, url: str, body: dict | None = None, timeout: float = 60) -> tuple[int, bytes, str]:
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"} if data else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            return response.status, raw, response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Content-Type", "")


def wait_healthy(base: str) -> None:
    deadline = time.time() + 40
    last = ""
    while time.time() < deadline:
        try:
            status, raw, _type = request("GET", base + "/api/health", timeout=2)
            if status == 200 and b"ok" in raw:
                return
            last = raw.decode("utf-8", errors="replace")
        except Exception as exc:
            last = str(exc)
        time.sleep(0.4)
    raise SystemExit(f"UI did not answer on {base}: {last}")


def wait_job(base: str, job_id: str) -> dict:
    deadline = time.time() + 90
    last: dict = {}
    while time.time() < deadline:
        status, raw, _type = request("GET", f"{base}/api/jobs/{job_id}")
        last = json.loads(raw)
        if status != 200:
            raise SystemExit(f"Job poll failed: {raw!r}")
        if last.get("status") != "running":
            return last
        time.sleep(0.3)
    raise SystemExit(f"Job {job_id} did not finish: {last}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8765")
    parser.add_argument("--out", default="ci-artifacts")
    args = parser.parse_args()
    base = args.base.rstrip("/")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    wait_healthy(base)
    status, page, _type = request("GET", base + "/")
    if status != 200 or b"Modbus MAP" not in page:
        raise SystemExit(f"UI page failed: HTTP {status}")
    (out / "index.html").write_bytes(page)

    status, raw, _type = request("GET", base + "/api/simulator")
    simulator = json.loads(raw)
    if status != 200 or not simulator.get("running"):
        raise SystemExit(f"Simulator is not running: {raw!r}")

    status, raw, _type = request(
        "POST",
        base + "/api/discover",
        {
            "transport": "tcp",
            "hosts": "127.0.0.1",
            "port": simulator["port"],
            "unit_start": 1,
            "unit_end": 8,
            "timeout": 1,
            "delay_ms": 0,
            "stop_after_timeouts": 0,
            "then_scan": False,
        },
    )
    if status != 200:
        raise SystemExit(f"Discover failed: {raw!r}")
    finished = wait_job(base, json.loads(raw)["id"])
    if finished.get("status") != "done":
        raise SystemExit(f"Discover job failed: {finished}")

    status, raw, _type = request("GET", base + "/api/devices")
    devices = json.loads(raw)
    air = next(device for device in devices if device.get("product_code") == "AHU-100")
    status, raw, _type = request(
        "POST",
        f"{base}/api/devices/{air['id']}/scan",
        {"ranges": [{"function": "holding", "start": 0, "count": 16}], "chunk": 16, "timeout": 1, "delay_ms": 0},
    )
    if wait_job(base, json.loads(raw)["id"]).get("status") != "done":
        raise SystemExit("Scan failed")
    status, raw, _type = request("POST", f"{base}/api/devices/{air['id']}/auto-match")
    if json.loads(raw).get("status") != "matched":
        raise SystemExit(f"Template match failed: {raw!r}")
    status, raw, _type = request("GET", f"{base}/api/devices/{air['id']}/map")
    supply = next(row for row in json.loads(raw)["rows"] if row["name"] == "Supply Air Temp")
    status, raw, _type = request(
        "POST",
        base + "/api/profiles",
        {"name": "CI mechanical points", "points": [{**supply, "device_id": air["id"]}]},
    )
    profile = json.loads(raw)
    report = {
        "title": "CI mechanical points",
        "site_name": "CI site",
        "prepared_by": "CI",
        "read_first": True,
        "delay_ms": 0,
    }
    status, pdf, content_type = request("POST", f"{base}/api/profiles/{profile['id']}/pdf", report)
    if status != 200 or not pdf.startswith(b"%PDF") or len(pdf) < 1000:
        raise SystemExit(f"PDF export failed: HTTP {status} {content_type} {len(pdf)} bytes")
    (out / "ci-report.pdf").write_bytes(pdf)
    status, csv, _type = request("POST", f"{base}/api/profiles/{profile['id']}/csv", {**report, "read_first": False})
    if status != 200 or b"Supply Air Temp" not in csv:
        raise SystemExit(f"CSV export failed: HTTP {status}")
    (out / "ci-report.csv").write_bytes(csv)
    print(f"UI, discover, scan, template, PDF, and CSV ok ({len(pdf)} byte PDF)")


if __name__ == "__main__":
    main()
