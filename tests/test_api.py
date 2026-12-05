import time

from fastapi.testclient import TestClient

from modbus_map.server import create_app


def test_http_flow_against_the_simulator(tmp_path):
    app = create_app(data_dir=tmp_path, sim_port=0, start_simulator=True)
    with TestClient(app) as client:
        assert client.get("/api/health").json()["read_only"] is True
        assert "Modbus MAP" in client.get("/").text
        simulator = client.get("/api/simulator").json()
        assert simulator["running"] is True
        assert {device["unit_id"] for device in simulator["devices"]} == {1, 2, 3, 4, 7, 8}

        started = client.post(
            "/api/discover",
            json={
                "transport": "tcp",
                "hosts": "127.0.0.1",
                "port": simulator["port"],
                "unit_start": 1,
                "unit_end": 10,
                "timeout": 1,
                "delay_ms": 0,
                "stop_after_timeouts": 0,
                "then_scan": True,
                "then_match": True,
                "chunk": 32,
            },
        ).json()
        finished = _wait(client, started["id"])
        assert finished["status"] == "done", finished.get("error")
        devices = client.get("/api/devices").json()
        assert len(devices) == 6
        air = next(device for device in devices if device["product_code"] == "AHU-100")
        assert air["template_name"]
        mapped = client.get(f"/api/devices/{air['id']}/map").json()
        supply = next(row for row in mapped["rows"] if row["name"] == "Supply Air Temp")
        assert supply["quality"] == "good"
        assert 40 < float(supply["value"]) < 80

        profile = client.post(
            "/api/profiles",
            json={
                "name": "AHU spot check",
                "points": [{**supply, "device_id": air["id"]}],
            },
        ).json()
        report = client.post(
            f"/api/profiles/{profile['id']}/pdf",
            json={
                "title": "AHU spot check",
                "site_name": "Harbor Tower",
                "prepared_by": "Facilities Engineering",
                "read_first": True,
                "delay_ms": 0,
            },
        )
        assert report.status_code == 200
        assert report.headers["content-type"] == "application/pdf"
        assert report.content.startswith(b"%PDF")


def _wait(client, job_id):
    last = None
    for _ in range(200):
        last = client.get(f"/api/jobs/{job_id}").json()
        if last["status"] != "running":
            return last
        time.sleep(0.1)
    raise AssertionError(last)
